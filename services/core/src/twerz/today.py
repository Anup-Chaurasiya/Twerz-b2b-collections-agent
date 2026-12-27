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
from sqlalchemy import Connection, Engine, RowMapping, text

from twerz import book_store as store
from twerz import issues
from twerz.access import session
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

    age = (day - bill.as_of).days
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
    if age not in (0, 1):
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
 (r.status in ('difference','missing') and d.action is null) as conflict,
 max(b.as_of) filter (where r.status in ('new','unchanged') or d.action='correct')
 over (partition by r.invoice) as as_of
 from source_rows r join import_batches b on (b.bid,b.id)=(r.bid,r.batch)
 join import_actions a on a.bid=r.bid and a.batch=r.batch and a.action='commit'
 left join import_actions d on d.bid=r.bid and d.batch=r.batch and d.invoice=r.invoice
 where r.bid=:bid order by r.invoice,a.version desc
"""


def queue(c: Connection, bid: UUID, day: date) -> Queue:
    params = {"bid": bid}
    rev = store.revision(c, bid)
    buyers = ranked_buyers(c, bid, day, Journal.load(c, bid), rev)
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
        [row._mapping for row in store.bulk_rows(c, BILLS, bid)],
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

    def read_key(c: Connection, request: Request) -> CacheKey:
        profile = session(c, request, False)
        bid = profile.selected
        if not bid:
            raise HTTPException(403, "Access denied")
        role = next(b.role for b in profile.choices if b.bid == bid)
        epoch = c.scalar(text("select today_version(:bid)"), {"bid": bid})
        if not epoch:
            raise HTTPException(403, "Access denied")
        return bid, role, business_day(clock()), epoch

    @app.get("/api/v1/today", response_model=Queue)
    def read(request: Request) -> Response:
        with engine.begin() as c:
            key = read_key(c, request)
            body = cache.get(key)
        if body is None:
            # Coalesce concurrent cold reads without reserving pool connections.
            with cache.fills[hash(key[0]) % len(cache.fills)]:
                with engine.begin() as c:
                    c.execute(text("set transaction isolation level repeatable read"))
                    key = read_key(c, request)
                    body = cache.get(key)
                    if body is None:
                        body = queue(c, key[0], key[2]).model_dump_json().encode()
                # Recheck access and freshness after a potentially expensive rebuild.
                with engine.begin() as c:
                    if read_key(c, request) != key:
                        raise HTTPException(409, "Books changed. Refresh Today.")
                cache.put(key, body)
        return Response(body, media_type="application/json")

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
