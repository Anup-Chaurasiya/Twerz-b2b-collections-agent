"""Authenticated internal review. No decision grants permission to contact."""

from collections import OrderedDict
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_serializer
from pydantic_core import to_json
from sqlalchemy import Connection, Engine, RowMapping, text

from twerz import book_store as store
from twerz import issues
from twerz.access import COOKIE
from twerz.collections import Journal, Unmatched, unmatched
from twerz.identity import digest
from twerz.ledger import Clock
from twerz.money import business_day


class BillView(BaseModel):
    id: UUID
    bill: str
    principal: str
    due: date
    as_of: date
    checked: datetime
    conflict: bool
    # The server derives these facts.
    dispute: bool = False
    claim: bool = False
    promise_due: date | None = None
    shortfall: int = 0

    @field_serializer("shortfall")
    def as_paise(self, value: int) -> str:
        return str(value)


class Task(BaseModel):
    priority: int
    action: str
    reason: str
    invoice: UUID


def fresh(as_of: date, day: date) -> bool:
    return (day - as_of).days in (0, 1)


def decide(
    bill: BillView,
    day: date,
    *,
    hold: bool = False,
    limited: bool = False,
    snoozed: bool = False,
) -> Task:
    def task(rank: int, action: str, why: str) -> Task:
        return Task(priority=rank, action=action, reason=why, invoice=bill.id)

    if bill.conflict:
        return task(0, "reconcile", "Import differs or bill is missing")
    if hold:
        return task(1, "hold", "Buyer on hold")
    if bill.dispute:
        return task(1, "dispute", "Disputed invoice")
    if bill.claim:
        return task(2, "verify", "Payment claim needs bank verification")
    if not int(bill.principal):
        return task(10, "closed", "No outstanding balance")
    if not fresh(bill.as_of, day):
        return task(3, "refresh", "Books need refreshing")
    if snoozed:
        return task(8, "paused", "Snoozed until tomorrow")
    if limited:
        return task(8, "paused", "Contact limit reached")
    if bill.promise_due and bill.shortfall:
        if day <= bill.promise_due:
            return task(8, "paused", "Promise still active")
        return task(4, "promise", "Promise due date passed · check shortfall")
    overdue = (day - bill.due).days
    if overdue > 0:
        return task(5, "review", f"{overdue} day{'s' if overdue != 1 else ''} overdue")
    return (
        task(6, "review", "Due today")
        if not overdue
        else task(9, "paused", "Not yet due")
    )


class Member(BaseModel):
    id: UUID
    label: str


class Activity(BaseModel):
    at: datetime
    actor: UUID
    action: str
    note: str | None
    assignee: UUID | None
    resume_on: date | None


class BuyerView(BaseModel):
    id: UUID
    name: str
    company: str
    amount: str
    version: str
    bills: list[BillView]
    history: list[Activity]
    task: Task
    assignee: UUID | None
    snoozed: bool


class Queue(BaseModel):
    revision: int
    unmatched: list[Unmatched]
    business: UUID
    language: str
    day: date
    buyers: list[BuyerView]
    team: list[Member]


class Change(BaseModel, extra="forbid"):
    request_id: UUID
    buyer: UUID
    version: str = Field(max_length=100)
    action: Literal["snooze", "assign", "note"]
    assignee: UUID | None = None
    note: str | None = Field(default=None, max_length=1000)


def team(c: Connection, bid: UUID) -> list[Member]:
    return [
        Member(id=r.uid, label=f"{r.role.title()} · {str(r.uid)[:8]}")
        for r in c.execute(
            text("""
    select uid,role from memberships where bid=:bid and active and role in ('owner','operator')
    order by role,uid"""),
            {"bid": bid},
        )
    ]


def version(c: Connection, bid: UUID, buyer: UUID, day: date, revision: int) -> str:
    seq = c.scalar(
        text("select max(seq) from buyer_activity where bid=:bid and buyer=:buyer"),
        {"bid": bid, "buyer": buyer},
    )
    return token(buyer, day, revision, seq)


def token(buyer: UUID, day: date, revision: int, seq: int | None) -> str:
    return digest(f"{buyer}/{day}/{revision}/{seq}")


# The latest source check can be newer than the trusted opening.
BILLS = """
 select distinct on (r.invoice) r.invoice,a.at as checked,
 ((r.status in ('difference','missing') and d.action is null)
   or r.invoice in (select tally_holds(:bid,:day))) as conflict,
 max(b.as_of) filter (where r.status in ('new','unchanged') or d.action='correct')
 over (partition by r.invoice) as as_of
 from source_rows r join import_batches b on (b.bid,b.id)=(r.bid,r.batch)
 join import_actions a on a.bid=r.bid and a.batch=r.batch and a.action='commit'
 left join import_actions d on d.bid=r.bid and d.batch=r.batch and d.invoice=r.invoice
 where r.bid=:bid order by r.invoice,a.version desc
"""


POSITIONS = """
select invoice::text,buyer::text,name,company,bill,due,checked,as_of,
 (conflict or invoice in (select tally_holds(:bid,:day))) as conflict,
 (principal-paid)::text,promise_due,greatest(promised-paid,0)::text,valid
from today_positions where bid=:bid order by invoice
"""


def projected(c: Connection, bid: UUID, day: date) -> bytes | None:
    from twerz.telemetry import emit

    params = {"bid": bid}
    start = monotonic()
    meta = c.execute(
        text(f"""
       select ({store.REVISION}) as revision, language,
       (select count(*) from invoices where bid=:bid) as expected,
       (select json_agg(json_build_object('id',uid,'label',initcap(role)||' · '||left(uid::text,8)) order by role,uid)
        from memberships where bid=:bid and active and role in ('owner','operator')) as team
       from businesses where bid=:bid
       and not exists(select from buyer_activity where bid=:bid)
       and not exists(select from issue_events where bid=:bid)
       and not exists(select from unmatched_credits where bid=:bid)
       and not exists(select from bank_holds(:bid))
    """),
        params,
    ).first()
    if meta is None:
        return None
    rev, language, expected, members = meta
    middle = monotonic()
    rows = c.execute(text(POSITIONS), {**params, "day": day})
    if rows.rowcount != expected:
        return None
    loaded = monotonic()
    encoded: list[tuple[tuple[int, int, date, str], bytes]] = []
    seen: set[str] = set()
    stale = 0
    decisions: dict[tuple[date, date, bool, bool, date | None, bool], Task] = {}
    suffix = f"/{day}/{rev}/None"
    for (
        i,
        key,
        name,
        company,
        label,
        due,
        checked,
        as_of,
        conflict,
        amount,
        promise,
        short,
        valid,
    ) in rows:
        if not valid or key in seen or not checked or not as_of:
            return None
        seen.add(key)
        # Only these facts affect decide() for a single unheld invoice.
        # Never reuse the invoice identity from a previous decision.
        state = (due, as_of, conflict, amount == "0", promise, short != "0")
        task = decisions.get(state)
        if task is None:
            task = decide(
                BillView(
                    id=i,
                    bill=label,
                    due=due,
                    checked=checked,
                    as_of=as_of,
                    conflict=conflict,
                    principal=amount,
                    promise_due=promise,
                    shortfall=int(short),
                ),
                day,
            )
            decisions[state] = task
        stale += not fresh(as_of, day)
        body = to_json(
            {
                "id": key,
                "name": name,
                "company": company,
                "amount": amount,
                "version": digest(key + suffix),
                "bills": [
                    {
                        "id": i,
                        "bill": label,
                        "due": due,
                        "checked": checked,
                        "as_of": as_of,
                        "conflict": conflict,
                        "principal": amount,
                        "promise_due": promise,
                        "shortfall": short,
                        "claim": False,
                        "dispute": False,
                    }
                ],
                "history": [],
                "task": {
                    "priority": task.priority,
                    "action": task.action,
                    "reason": task.reason,
                    "invoice": i,
                },
                "assignee": None,
                "snoozed": False,
            }
        )
        encoded.append(((task.priority, -int(amount), due, name), body))
    encoded.sort(key=lambda pair: pair[0])
    emit(
        "today",
        journal_ms=round((loaded - start) * 1000),
        ranking_ms=round((monotonic() - loaded) * 1000),
        stale=stale,
        meta_ms=round((middle - start) * 1000),
    )
    header = (
        Queue(
            revision=rev,
            unmatched=[],
            business=bid,
            day=day,
            language=language,
            buyers=[],
            team=members or [],
        )
        .model_dump_json(exclude={"buyers"})
        .encode()
    )
    return header[:-1] + b',"buyers":[' + b",".join(item for _, item in encoded) + b"]}"


def queue(c: Connection, bid: UUID, day: date) -> Queue:
    params = {"bid": bid}
    rev = store.revision(c, bid)
    from twerz.telemetry import emit

    start = monotonic()
    journal = Journal.load(c, bid)
    loaded = monotonic()
    buyers = ranked_buyers(c, bid, day, journal, rev)
    emit(
        "today",
        journal_ms=round((loaded - start) * 1000),
        ranking_ms=round((monotonic() - loaded) * 1000),
        stale=sum(not fresh(b.as_of, day) for buyer in buyers for b in buyer.bills),
    )
    return Queue(
        revision=rev,
        unmatched=unmatched(c, bid),
        business=bid,
        day=day,
        language=str(
            c.scalar(text("select language from businesses where bid=:bid"), params)
        ),
        buyers=buyers,
        team=team(c, bid),
    )


def ranked_buyers(
    c: Connection, bid: UUID, day: date, journal: Journal, rev: int
) -> list[BuyerView]:
    params = {"bid": bid}
    sequences: dict[UUID, int] = {}
    histories: dict[UUID, list[Activity]] = {}
    cases = issues.history(c, bid)
    snoozed: set[UUID] = set()
    for r in c.execute(
        text("select * from buyer_activity where bid=:bid order by seq desc"),
        params,
    ).mappings():
        sequences.setdefault(r["buyer"], r["seq"])
        histories.setdefault(r["buyer"], []).append(Activity.model_validate(r))
        if r["resume_on"] and r["resume_on"] > day:
            snoozed.add(r["buyer"])
    return rank(
        [row._mapping for row in store.bulk_rows(c, BILLS, bid, day)],
        day,
        journal,
        cases,
        snoozed,
        sequences,
        histories,
        rev,
    )


def rank(
    rows: Sequence[RowMapping],
    day: date,
    journal: Journal,
    cases: dict[UUID, issues.Issue],
    snoozed: set[UUID],
    sequences: dict[UUID, int],
    histories: dict[UUID, list[Activity]],
    rev: int | None,
) -> list[BuyerView]:
    groups: dict[UUID, list[BillView]] = {}
    names: dict[UUID, tuple[str, str]] = {}
    disputes: dict[UUID, issues.Issue] = {}
    held_buyers: set[tuple[str, str]] = set()
    for case in cases.values():
        if case.last.action == "release":
            continue
        disputes.setdefault(case.first.invoice, case)
        if case.first.scope == "buyer":
            row = journal.rows[case.first.invoice]
            held_buyers.add((row.company, row.buyer))
    claims = {e.invoice for e in journal.pending.values() if e.action != "hold"}
    for event in journal.pending.values():
        if event.action == "uncertain":
            row = journal.rows[event.invoice]
            held_buyers.add((row.company, row.buyer))
    holds = {e.invoice for e in journal.pending.values() if e.action == "hold"}
    for r in rows:
        opening = journal.rows[r["invoice"]]
        key = opening.buyer_id
        bill = BillView(
            id=opening.id,
            bill=opening.bill,
            due=opening.due,
            principal=journal.balance(opening.id),
            as_of=r["as_of"],
            checked=r["checked"],
            conflict=r["conflict"],
        )
        bill.dispute = bill.id in disputes
        bill.claim = bill.id in journal.bank_holds or bill.id in claims
        promise = journal.promises.get(bill.id)
        if promise:
            bill.promise_due = promise.day
            bill.shortfall = journal.shortfall(promise)
        groups.setdefault(key, []).append(bill)
        names[key] = (opening.buyer, opening.company)
    if len(rows) != len(journal.rows):
        raise ValueError("Missing committed invoice facts")
    buyers = []
    for key, bills in groups.items():
        bills.sort(key=lambda bill: (bill.due, bill.id))
        history = histories.get(key, [])
        paused = key in snoozed
        assigned = next((h.assignee for h in history if h.assignee), None)
        candidates = [
            (
                decide(
                    b,
                    day,
                    snoozed=paused,
                    hold=(
                        not b.dispute and (names[key][1], names[key][0]) in held_buyers
                    )
                    or b.id in holds,
                ),
                b,
            )
            for b in bills
        ]
        task, _ = min(
            candidates,
            key=lambda pair: (
                pair[0].priority,
                not pair[1].dispute,
                -int(pair[1].principal),
                pair[1].due,
            ),
        )
        if task.action == "verify" and task.invoice in journal.bank_holds:
            task.reason = "Bank credit awaiting review"
        if task.action == "dispute":
            case = disputes[task.invoice]
            assignment = next(
                (e for e in reversed(case.events) if e.action == "assign"), None
            )
            assigned = assignment.assignee if assignment else None
            task.reason = str(case.first.reason)
            if assignment:
                task.reason += f" · {assignment.note} · Due {assignment.deadline}"
        name, company = names[key]
        buyers.append(
            BuyerView(
                id=key,
                name=name,
                company=company,
                amount=str(sum(int(b.principal) for b in bills)),
                version=token(key, day, rev, sequences.get(key))
                if rev is not None
                else "",
                bills=bills,
                history=history,
                task=task,
                assignee=assigned,
                snoozed=paused,
            )
        )
    buyers.sort(key=lambda b: (b.task.priority, -int(b.amount), b.bills[0].due, b.name))
    return buyers


type CacheKey = tuple[UUID, str, date, UUID]


class TodayCache:
    """Bounded API-local responses. PostgreSQL invalidates keys in the write transaction."""

    def __init__(self) -> None:
        self.lock = Lock()
        self.fills = [Lock() for _ in range(64)]
        self.rows: OrderedDict[CacheKey, tuple[float, bytes]] = OrderedDict()
        self.size = 0

    def get(self, key: CacheKey) -> bytes | None:
        with self.lock:
            while self.rows and next(iter(self.rows.values()))[0] <= monotonic():
                self.size -= len(self.rows.popitem(last=False)[1][1])
            row = self.rows.get(key)
            return row[1] if row else None

    def put(self, key: CacheKey, body: bytes) -> None:
        if len(body) > 16 * 1024 * 1024:
            return
        with self.lock:
            if key in self.rows:
                self.size -= len(self.rows.pop(key)[1])
            self.rows[key] = (monotonic() + 60, body)
            self.size += len(body)
            while self.size > 64 * 1024 * 1024 or len(self.rows) > 256:
                self.size -= len(self.rows.popitem(last=False)[1][1])


def routes(
    app: FastAPI, engine: Engine, clock: Clock = lambda: datetime.now(UTC)
) -> None:
    cache = TodayCache()
    snapshot = engine.execution_options(isolation_level="REPEATABLE READ")

    def read_key(c: Connection, request: Request) -> CacheKey:
        raw = request.cookies.get(COOKIE, "")
        row = c.execute(
            text("select * from today_access(:sid,:issuer)"),
            {"sid": digest(raw), "issuer": request.app.state.issuer},
        ).first()
        if not raw or row is None:
            raise HTTPException(401, "Sign in again")
        if not row.epoch or not row.membership:
            raise HTTPException(403, "Access denied")
        return row.business, row.membership, business_day(clock()), row.epoch

    @app.get("/api/v1/today", response_model=Queue)
    def read(request: Request) -> Response:
        # Start the fill on the first authorized snapshot. Waiters release
        # their connections and independently reauthorize after publication.
        while True:
            acquired = False
            try:
                with snapshot.begin() as c:
                    key = read_key(c, request)
                    body = cache.get(key)
                    if body is not None:
                        return Response(body, media_type="application/json")
                    fill = cache.fills[hash(key[0]) % len(cache.fills)]
                    acquired = fill.acquire(blocking=False)
                    if acquired:
                        body = projected(c, key[0], key[2])
                        if body is None:
                            body = queue(c, key[0], key[2]).model_dump_json().encode()
                if acquired:
                    with engine.begin() as c:
                        if read_key(c, request) != key:
                            raise HTTPException(409, "Books changed. Refresh Today.")
                    assert body is not None
                    cache.put(key, body)
                    return Response(body, media_type="application/json")
            finally:
                if acquired:
                    fill.release()
            with fill:
                pass

    @app.post("/api/v1/today")
    def change(request: Request, body: Change) -> Change:
        with engine.begin() as c:
            bid = store.scope(c, request)
            day = business_day(clock())
            params = {
                "bid": bid,
                "buyer": body.buyer,
                "key": body.request_id,
                "fp": digest(body.model_dump_json()),
            }
            old = c.execute(
                text(
                    "select actor=books_actor() as mine,fingerprint from buyer_activity where bid=:bid and request_id=:key"
                ),
                params,
            ).first()
            if old:
                if old.mine and old.fingerprint == params["fp"]:
                    return body
                raise HTTPException(409, "Request already used")
            if not c.scalar(
                text("select 1 from invoices where bid=:bid and buyer=:buyer"), params
            ):
                raise HTTPException(404, "Buyer unavailable")
            if body.version != version(c, bid, body.buyer, day, store.revision(c, bid)):
                raise HTTPException(409, "Refresh Today")
            if (
                (body.action == "note") != (body.note is not None)
                or (body.action == "assign") != (body.assignee is not None)
                or (
                    body.note is not None
                    and (not body.note.strip() or "\x00" in body.note)
                )
            ):
                raise HTTPException(422, "Check action")
            if body.assignee and body.assignee not in {m.id for m in team(c, bid)}:
                raise HTTPException(403, "Assignment unavailable")
            c.execute(
                text("""insert into buyer_activity(bid,buyer,request_id,fingerprint,action,note,assignee,resume_on)
            values(:bid,:buyer,:key,:fp,:action,:note,:assignee,:resume)"""),
                {
                    **params,
                    "action": body.action,
                    "note": body.note,
                    "assignee": body.assignee,
                    "resume": day + timedelta(days=1)
                    if body.action == "snooze"
                    else None,
                },
            )
            return body
