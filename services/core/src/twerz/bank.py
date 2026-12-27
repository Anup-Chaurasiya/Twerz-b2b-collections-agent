"""Owner-bound bank imports. Only Phase 07 posts verified receipts."""

import hashlib
from collections import Counter
from datetime import date, datetime
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine, Row, text

from twerz import book_store as store
from twerz.bank_rules import BankPreview, BankRow, compare, parse, suggest
from twerz.collections import Journal, Unmatched, unmatched
from twerz.identity import digest
from twerz.imports import UPLOAD, Confirmation, Csv, Key
from twerz.ledger import Clock
from twerz.money import Kind, business_day


class Dismiss(BaseModel, extra="forbid", str_strip_whitespace=True):
    request_id: UUID
    version: int
    reason: str = Field(min_length=1, max_length=300)


class Credit(BaseModel):
    id: UUID
    batch: UUID
    company: str
    account: str
    transaction: str
    day: date
    booked: date
    amount: str
    line: int
    confidence: str
    reasons: list[str]
    candidates: list[UUID]
    state: str
    released: bool
    splits: dict[UUID, str]
    excess: str
    approved_by: UUID | None
    approved_at: datetime | None


class BankInvoice(BaseModel):
    id: UUID
    company: str
    buyer: str
    bill: str
    balance: str
    opening: date


class BankReport(BaseModel):
    version: int
    today: date
    as_of: date
    credits: list[Credit]
    invoices: list[BankInvoice]
    gross: str
    allocated: str
    reversed: str
    unallocated: str
    fees: str
    tds: str
    principal: str


def scope(
    c: Connection, request: Request, *, write: bool = True, owner: bool = False
) -> UUID:
    bid = store.scope(c, request, write)
    role = c.scalar(text("select current_role_for(:bid)"), {"bid": bid})
    if role not in ("owner", "operator") or (owner and role != "owner"):
        raise HTTPException(403, "Access denied")
    return bid


def replay(c: Connection, bid: UUID, key: UUID, fp: str) -> bool:
    old = c.execute(
        text(
            "select actor=books_actor() as mine,fingerprint from bank_events where bid=:b and request_id=:k"
        ),
        {"b": bid, "k": key},
    ).first()
    if old and (not old.mine or old.fingerprint != fp):
        raise HTTPException(409, "Request already used")
    return bool(old)


def event(
    c: Connection,
    bid: UUID,
    key: UUID,
    fp: str,
    action: str,
    target: UUID,
    entry: BaseModel,
    at: datetime,
) -> None:
    c.execute(
        text("""insert into bank_events(bid,request_id,fingerprint,action,target,entry,at)
    values(:b,:k,:fp,:action,:target,cast(:data as jsonb),:at)"""),
        {
            "b": bid,
            "k": key,
            "fp": fp,
            "action": action,
            "target": target,
            "data": entry.model_dump_json(),
            "at": at,
        },
    )


def load(
    c: Connection, bid: UUID, batch: UUID, *, confirmed: bool = False
) -> BankPreview:
    data = c.scalar(
        text("""select entry from bank_events where bid=:b and action='preview' and request_id=:id
    and (not :confirmed or exists(select from bank_events where bid=:b and action='commit' and target=:id))"""),
        {"b": bid, "id": batch, "confirmed": confirmed},
    )
    if not data:
        raise HTTPException(404, "Bank file unavailable")
    return BankPreview.model_validate(data)


def sources(c: Connection, bid: UUID) -> list[Row[tuple[object, ...]]]:
    return list(
        c.execute(
            text("""select s.*,a.company,d.at as dismissed
        from bank_sources s join bank_accounts a using(bid,account)
        join bank_events p on p.bid=s.bid and p.request_id=s.batch
        left join bank_events d on d.bid=s.bid and d.action='dismiss' and d.target=s.source
        where s.bid=:b order by p.seq,(s.entry->>'line')::int"""),
            {"b": bid},
        )
    )


def preview_file(
    c: Connection,
    bid: UUID,
    key: UUID,
    fp: str,
    raw: bytes,
    company: str,
    now: datetime,
) -> BankPreview:
    try:
        account, rows, errors = parse(raw, business_day(now))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    j = Journal.load(c, bid)
    bound = c.scalar(
        text("select company from bank_accounts where bid=:b and account=:a"),
        {"b": bid, "a": account},
    )
    companies = {r.company for r in j.rows.values()}
    if bound and company and company != bound:
        raise HTTPException(409, "Account belongs to another company")
    company = bound or company
    if company not in companies:
        raise HTTPException(422, "Select the source company for this account")
    known: dict[str, tuple[date | None, str | None]] = {
        u.transaction: (u.day, u.amount)
        for u in unmatched(c, bid)
        if u.account == account
    }
    posted = set()
    for e in j.entries.values():
        if e.action == "receipt":
            posted.add((e.account, e.transaction))
            if e.account == account:
                if j.rows[e.invoice].company != company:
                    raise HTTPException(409, "Account has receipts in another company")
                known[e.transaction] = (e.day, e.amount)
    existing = {}
    pending = []
    for source in sources(c, bid):
        saved = BankRow.model_validate(source.entry)
        if source.account == account:
            existing[source.txn] = saved
        if not source.dismissed and (source.account, source.txn) not in posted:
            pending.append(saved)
    balances = {i: int(j.balance(i)) for i, b in j.rows.items() if b.company == company}
    for row in rows:
        suggest(row, balances, j)
    total = compare(rows, existing, known, pending)
    return BankPreview(
        id=key,
        version=store.revision(c, bid),
        preview_hash=fp,
        account=account,
        company=company,
        bound=bool(bound),
        rows=rows,
        errors=errors,
        total=total,
    )


def commit_file(
    c: Connection, bid: UUID, p: BankPreview, body: Confirmation, fp: str, now: datetime
) -> None:
    if (
        body.preview_hash != p.preview_hash
        or body.version != p.version
        or store.revision(c, bid) != p.version
        or p.errors
        or any(
            r.status in ("missing ID", "conflict")
            or max(r.day, r.booked) > business_day(now)
            for r in p.rows
        )
    ):
        raise HTTPException(409, "Check bank rows and preview again")
    event(c, bid, body.request_id, fp, "commit", p.id, body, now)
    params = {"bid": bid, "account": p.account, "batch": p.id}
    if not p.bound:
        c.execute(
            text(
                "insert into bank_accounts(bid,account,company,binding) values(:bid,:account,:company,:batch)"
            ),
            {**params, "company": p.company},
        )
    new = [r for r in p.rows if r.status == "new"]
    if not new:
        return
    c.execute(
        text("""insert into bank_sources(bid,account,txn,source,batch,entry)
    values(:bid,:account,:txn,:id,:batch,cast(:entry as jsonb))"""),
        [
            {**params, "id": r.id, "txn": r.transaction, "entry": r.model_dump_json()}
            for r in new
        ],
    )
    # Reserve every new key in the manual queue as part of this same transaction.
    # A prior manual posting (even reversed) is already a permanent reservation.
    c.execute(
        text("""insert into unmatched_credits(bid,request_id,account,txn,entry)
    select :bid,:id,:account,:txn,cast(:entry as jsonb)
    where not exists(select from collection_events where bid=:bid and account=:account and txn=:txn)
    on conflict (bid,account,txn) do nothing"""),
        [
            {
                **params,
                "id": r.id,
                "txn": r.transaction,
                "entry": Unmatched(
                    request_id=r.id,
                    account=p.account,
                    transaction=r.transaction,
                    version=p.version,
                    day=r.day,
                    amount=r.amount,
                    evidence=f"Bank file {p.id} · row {r.line}",
                ).model_dump_json(),
            }
            for r in new
        ],
    )


def report(c: Connection, bid: UUID, day: date, today: date) -> BankReport:
    if day > today:
        raise HTTPException(422, "Choose today or earlier")
    j = Journal.load(c, bid)
    posted = {
        (e.account, e.transaction): e
        for e in j.entries.values()
        if e.action == "receipt"
    }
    reversed_ids = {
        e.target
        for e in j.entries.values()
        if e.action == "reverse" and business_day(e.at) <= day
    }
    credits: list[Credit] = []
    gross = allocated = reversed_total = 0
    for s in sources(c, bid):
        r = BankRow.model_validate(s.entry)
        if r.day > day:
            continue
        receipt = posted.get((s.account, s.txn))
        gross += int(r.amount)
        released = bool(s.dismissed and business_day(s.dismissed) <= day)
        state = "review" if r.confidence == "strong" and not released else "unmatched"
        if receipt:
            if receipt.request_id in reversed_ids:
                state = "reversed"
                reversed_total += int(r.amount)
            else:
                state = "approved"
                allocated += sum(map(int, receipt.splits.values()))
        credits.append(
            Credit(
                **r.model_dump(),
                batch=s.batch,
                account=s.account,
                company=s.company,
                state=state,
                released=released,
                approved_by=receipt.actor if receipt else None,
                approved_at=receipt.at if receipt else None,
                splits=receipt.splits if receipt else {},
                excess="0"
                if state == "reversed"
                else receipt.excess
                if receipt
                else r.amount,
            )
        )
    # Recheck collisions across files, including the earlier candidate.
    pending = [x for x in credits if not x.splits and not x.released]
    counts = Counter(i for x in pending for i in x.candidates)
    for credit in pending:
        if any(counts[i] > 1 for i in credit.candidates):
            credit.state = "unmatched"
            credit.confidence = "ambiguous"
            reason = "Several credits point to the same invoice"
            if reason not in credit.reasons:
                credit.reasons.append(reason)
        elif credit.state == "review" and int(j.as_of(credit.candidates[0], day)) < int(
            credit.amount
        ):
            credit.state = "unmatched"
            credit.confidence = "ambiguous"
            credit.reasons.append("Balance changed since import")
    invoices = [
        BankInvoice(
            id=i,
            company=b.company,
            buyer=b.buyer,
            bill=b.bill,
            opening=b.as_of,
            balance=j.as_of(i, day),
        )
        for i, b in j.rows.items()
        if b.as_of <= day
    ]

    def adjustments(kind: Kind) -> str:
        return str(
            sum(
                int(e.amount or 0)
                for e in j.entries.values()
                if e.action == "adjust" and e.kind == kind and business_day(e.at) <= day
            )
        )

    return BankReport(
        version=store.revision(c, bid),
        today=today,
        as_of=day,
        credits=credits,
        invoices=invoices,
        gross=str(gross),
        allocated=str(allocated),
        reversed=str(reversed_total),
        unallocated=str(gross - allocated - reversed_total),
        fees=adjustments(Kind.FEE),
        tds=adjustments(Kind.TDS),
        principal=str(sum(int(i.balance) for i in invoices)),
    )


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    @app.post("/api/v1/bank", openapi_extra=UPLOAD)
    def preview(request: Request, raw: Csv, key: Key, company: str = "") -> BankPreview:
        with engine.begin() as c:
            bid = scope(c, request)
            fp = digest(f"preview/{hashlib.sha256(raw).hexdigest()}/{company}")
            if replay(c, bid, key, fp):
                return load(c, bid, key)
            now = clock()
            p = preview_file(c, bid, key, fp, raw, company, now)
            event(c, bid, key, fp, "preview", key, p, now)
            return p

    @app.post("/api/v1/bank/{batch}/commit")
    def commit(request: Request, batch: UUID, body: Confirmation) -> Confirmation:
        with engine.begin() as c:
            bid = scope(c, request, owner=True)
            fp = digest(f"commit/{batch}/{body.model_dump_json()}")
            if not replay(c, bid, body.request_id, fp):
                commit_file(c, bid, load(c, bid, batch), body, fp, clock())
            return body

    @app.get("/api/v1/bank")
    def read(request: Request, as_of: date | None = None) -> BankReport:
        with engine.begin() as c:
            bid = scope(c, request, write=False)
            today = business_day(clock())
            return report(c, bid, as_of or today, today)

    @app.get("/api/v1/bank/{batch}")
    def source(
        request: Request, batch: UUID, preview_only: bool = False
    ) -> BankPreview:
        with engine.begin() as c:
            return load(
                c, scope(c, request, write=False), batch, confirmed=not preview_only
            )

    @app.post("/api/v1/bank/{source_id}/dismiss")
    def dismiss(request: Request, source_id: UUID, body: Dismiss) -> Dismiss:
        with engine.begin() as c:
            bid = scope(c, request, owner=True)
            fp = digest(f"dismiss/{source_id}/{body.model_dump_json()}")
            if replay(c, bid, body.request_id, fp):
                return body
            if not c.scalar(
                text("""select 1 from bank_sources s where bid=:b and source=:id
              and not exists(select from collection_events e where (e.bid,e.account,e.txn)=(s.bid,s.account,s.txn))"""),
                {"b": bid, "id": source_id},
            ):
                raise HTTPException(404, "Credit unavailable")
            if body.version != store.revision(c, bid) or "\x00" in body.reason:
                raise HTTPException(409, "Refresh and review this credit")
            event(c, bid, body.request_id, fp, "dismiss", source_id, body, clock())
            return body
