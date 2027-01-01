"""PostgreSQL books state. All queries run under transaction-local membership."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import Connection, Row, text

from twerz.access import allowed, session
from twerz.books import Bill, Preview
from twerz.collections import Journal, Position
from twerz.issues import Issue, IssueEvent, blocking
from twerz.issues import history as issue_history


class Summary(BaseModel):
    id: UUID
    company: str
    as_of: date
    checked: datetime
    version: int
    tracked_total: str
    file_total: str
    differences: int


class Review(BaseModel):
    batch: UUID
    as_of: date
    checked: datetime
    status: str
    reported: Bill | None
    decision: str | None


class Detail(BaseModel):
    id: UUID
    company: str
    business_date: date
    last_checked: datetime
    as_of: date
    opening_version: int
    version: int
    position: Position
    issues: list[Issue]
    members: dict[UUID, str]
    issue_hold: bool
    related_issues: list[IssueEvent]
    current: Bill
    history: list[Review]


def scope(c: Connection, r: Request, write: bool = True) -> UUID:
    profile = session(c, r, write)
    bid = profile.selected
    role = next((b.role for b in profile.choices if b.bid == bid), "")
    if not bid or not allowed(role, "import" if write else "read"):
        raise HTTPException(403, "Access denied")
    # Serialize even the first import. Keep multi-query detail reads consistent
    # with the version supplied for review while allowing concurrent readers.
    lock = "pg_advisory_xact_lock" if write else "pg_advisory_xact_lock_shared"
    c.execute(text(f"select {lock}(hashtextextended(:key,0))"), {"key": f"books/{bid}"})
    return bid


REVISION = """select count(*)+1+bank_revision(:bid)+(select count(*) from issue_events where bid=:bid and action not in ('grant','access'))+(select count(*) from unmatched_credits where bid=:bid)+(select count(*) from collection_events where bid=:bid) from import_actions
        where bid=:bid and action<>'preview'"""


def revision(c: Connection, bid: UUID) -> int:
    return int(c.execute(text(REVISION), {"bid": bid}).scalar_one())


def replay(c: Connection, bid: UUID, key: UUID, fingerprint: str) -> UUID | None:
    saved = c.execute(
        text("""select batch, fingerprint, actor=books_actor() as mine
        from import_actions where bid=:bid and request_id=:key"""),
        {"bid": bid, "key": key},
    ).first()
    if not saved:
        return None
    if not saved.mine or saved.fingerprint != fingerprint:
        raise HTTPException(409, "Request ID already used")
    return UUID(str(saved.batch))


def record(
    c: Connection,
    bid: UUID,
    key: UUID,
    fingerprint: str,
    action: str,
    preview: Preview,
    at: datetime,
    invoice: UUID | None = None,
) -> None:
    c.execute(
        text("""insert into import_actions(bid,request_id,fingerprint,action,batch,version,invoice,at)
        values(:bid,:key,:fp,:action,:batch,:version,:invoice,:at)"""),
        {
            "bid": bid,
            "key": key,
            "fp": fingerprint,
            "action": action,
            "batch": preview.id,
            "at": at,
            "version": preview.version if invoice is None else revision(c, bid),
            "invoice": invoice,
        },
    )


def load(c: Connection, bid: UUID, batch: UUID, confirmed: bool = False) -> Preview:
    stored = c.scalar(
        text("""select preview from import_batches b where bid=:bid and id=:batch
        and (not :confirmed or exists(select from import_actions
        where bid=b.bid and batch=b.id and action='commit'))"""),
        {"bid": bid, "batch": batch, "confirmed": confirmed},
    )
    if stored is None:
        raise HTTPException(404, "Batch unavailable")
    return Preview.model_validate(stored)


OPENINGS = """
    select distinct on (i.id) i.id,i.company,b.source_id as buyer,i.bill,i.buyer as buyer_id,
        s.version,m.as_of,r.issued,r.due,r.original::text,r.principal::text
    from invoices i join buyers b on b.bid=i.bid and b.id=i.buyer
    join invoice_snapshots s on s.bid=i.bid and s.invoice=i.id
    join source_rows r on (r.bid,r.invoice,r.batch)=(s.bid,s.invoice,s.batch)
    join import_batches m on m.bid=s.bid and m.id=s.batch
    where i.bid=:bid """


def bulk_rows(
    c: Connection, sql: str, bid: UUID, day: date | None = None
) -> list[Row[Any]]:
    """Protect full-book joins from quadratic plans before a new tenant has statistics.

    Leave point lookups, writes and pooled connections on their original settings.
    PostgreSQL restores transaction-local settings on rollback too.
    """
    previous = c.scalar(text("show enable_nestloop"))
    c.execute(text("set local enable_nestloop=off"))
    rows = list(c.execute(text(sql), {"bid": bid, "day": day}))
    c.execute(
        text("select set_config('enable_nestloop',:previous,true)"),
        {"previous": previous},
    )
    return rows


def balances(
    c: Connection, bid: UUID, company: str, day: date
) -> dict[tuple[str, int, str], tuple[UUID, Bill]]:
    # Preview shares the transactionally maintained principal only if all
    # movements are included at the requested cutoff. Otherwise replay as of day.
    params = {"bid": bid, "company": company, "day": day}
    if c.scalar(
        text("""
        select count(*)=(select count(*) from invoices where bid=:bid)
          and bool_and(valid and checked is not null and (last_payment is null or last_payment<=:day))
        from today_positions where bid=:bid"""),
        params,
    ):
        result: dict[tuple[str, int, str], tuple[UUID, Bill]] = {}
        # Stream the importer in bounded batches so a large preview does
        # not monopolize the interpreter while Today is fetching its rows.
        for i, buyer, bill, issued, due, original, principal in c.execute(
            text("""
            select invoice,name,bill,issued,due,original::text,(principal-paid)::text
            from today_positions where bid=:bid and company=:company order by invoice""").execution_options(
                yield_per=256
            ),
            params,
        ):
            facts = Bill(
                buyer=buyer,
                bill=bill,
                issued=issued,
                due=due,
                original=original,
                principal=principal,
            )
            result[facts.key] = (i, facts)
        return result
    journal = Journal.load(c, bid)
    result = {}
    for row in journal.rows.values():
        if row.company != company:
            continue
        facts = Bill.model_validate(row._mapping)
        facts.principal = journal.as_of(row.id, day)
        result[facts.key] = (row.id, facts)
    return result


def confirm(c: Connection, bid: UUID, p: Preview) -> None:
    new = [row for row in p.rows if row.status == "new"]
    base = {"bid": bid, "company": p.company, "batch": p.id}
    if new:
        c.execute(
            text("""insert into buyers(bid,source_company,source_id,name)
            values(:bid,:company,:buyer,:buyer) on conflict do nothing"""),
            [{**base, "buyer": name} for name in sorted({r.facts.buyer for r in new})],
        )
        c.execute(
            text("""insert into invoices(bid,id,company,buyer,fy,bill)
            select :bid,:id,:company,id,:fy,:bill from buyers
            where bid=:bid and source_company=:company and source_id=:buyer"""),
            [
                {
                    **base,
                    "id": r.invoice,
                    "buyer": r.facts.buyer,
                    "fy": r.facts.fy,
                    "bill": r.facts.bill,
                }
                for r in new
            ],
        )
    rows: list[dict[str, Any]] = []
    for row in p.rows:
        if row.status == "duplicate":
            continue
        facts = row.facts if row.status != "missing" else None
        rows.append(
            dict(
                **base,
                invoice=row.invoice,
                line=row.line,
                status=row.status,
                issued=facts.issued if facts else None,
                due=facts.due if facts else None,
                original=int(facts.original) if facts else None,
                principal=int(facts.principal) if facts else None,
            )
        )
    c.execute(
        text("""insert into source_rows(bid,company,batch,invoice,line,status,issued,due,original,principal)
        values(:bid,:company,:batch,:invoice,:line,:status,:issued,:due,:original,:principal)"""),
        rows,
    )
    c.execute(
        text("""insert into invoice_snapshots(bid,invoice,version,batch)
        select bid,invoice,1,batch from source_rows where bid=:bid and batch=:batch and status='new'"""),
        base,
    )


def history(c: Connection, bid: UUID, before: int) -> list[Summary]:
    entries = c.execute(
        text("""select b.id,b.company,b.as_of,a.at as checked,a.version,
        b.preview->>'tracked_total' as tracked_total,b.preview->>'file_total' as file_total,
        (select count(*) from source_rows r where r.bid=b.bid and r.batch=b.id
         and status in ('difference','missing')) as differences
        from import_actions a join import_batches b on b.bid=a.bid and b.id=a.batch
        where a.bid=:bid and a.action='commit' and a.version<:before order by a.version desc limit 25"""),
        {"bid": bid, "before": before},
    )
    return [Summary.model_validate(row) for row in entries.mappings()]


def detail(c: Connection, bid: UUID, invoice: UUID, today: date) -> Detail:
    params = {"bid": bid, "invoice": invoice}
    current = (
        c.execute(
            text(OPENINGS + " and i.id=:invoice order by i.id,s.version desc"), params
        )
        .mappings()
        .first()
    )
    if not current:
        raise HTTPException(404, "Invoice unavailable")
    rows = c.execute(
        text("""select r.batch,b.as_of,a.at as checked,r.status,d.action as decision,
        r.issued,r.due,r.original::text,r.principal::text
        from source_rows r join import_batches b on b.bid=r.bid and b.id=r.batch
        join import_actions a on a.bid=r.bid and a.batch=r.batch and a.action='commit'
        left join import_actions d on d.bid=r.bid and d.batch=r.batch and d.invoice=r.invoice
        where r.bid=:bid and r.invoice=:invoice order by a.version desc"""),
        params,
    )
    facts = Bill.model_validate(current)
    reviews = [
        Review(
            batch=r.batch,
            as_of=r.as_of,
            checked=r.checked,
            status=r.status,
            decision=r.decision,
            reported=Bill(
                buyer=facts.buyer,
                bill=facts.bill,
                issued=r.issued,
                due=r.due,
                original=r.original,
                principal=r.principal,
            )
            if r.status != "missing"
            else None,
        )
        for r in rows
    ]
    journal = Journal.load(c, bid)
    facts.principal = journal.balance(invoice)
    from twerz.today import team

    cases = issue_history(c, bid)
    active = blocking(cases, journal, invoice)
    held = bool(active)
    position = journal.position(invoice, today)
    position.held = position.held or held
    return Detail(
        issues=[case for case in cases.values() if case.first.invoice == invoice],
        members={m.id: m.label for m in team(c, bid)},
        issue_hold=held,
        related_issues=[case.first for case in active if case.first.invoice != invoice],
        position=position,
        id=invoice,
        company=current["company"],
        business_date=today,
        last_checked=next(x.checked for x in reviews if x.reported),
        as_of=current["as_of"],
        opening_version=current["version"],
        version=revision(c, bid),
        current=facts,
        history=reviews,
    )
