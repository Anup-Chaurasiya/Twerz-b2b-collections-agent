"""Authenticated internal review. No decision grants permission to contact."""

from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field, field_serializer
from sqlalchemy import Connection, Engine, text

from twerz import book_store as store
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
BILLS = (
    """
with trusted as ("""
    + store.OPENINGS
    + """ order by i.id,s.version desc),
latest as (
 select distinct on (r.invoice) r.invoice,a.at,r.status,d.action,
 max(b.as_of) filter (where r.status in ('new','unchanged') or d.action='correct')
 over (partition by r.invoice) as as_of
 from source_rows r join import_batches b on (b.bid,b.id)=(r.bid,r.batch)
 join import_actions a on a.bid=r.bid and a.batch=r.batch and a.action='commit'
 left join import_actions d on d.bid=r.bid and d.batch=r.batch and d.invoice=r.invoice
 where r.bid=:bid order by r.invoice,a.version desc
)
select t.id,t.bill,t.due,t.principal,t.company,t.buyer,i.buyer as buyer_id,
 l.as_of,l.at as checked,(l.status in ('difference','missing') and l.action is null) as conflict
from trusted t join latest l on t.id=l.invoice join invoices i on i.bid=:bid and i.id=t.id
order by t.due,t.id
"""
)


def queue(c: Connection, bid: UUID, day: date) -> Queue:
    params = {"bid": bid}
    rev = store.revision(c, bid)
    groups: dict[UUID, list[BillView]] = {}
    names: dict[UUID, tuple[str, str]] = {}
    sequences: dict[UUID, int] = {}
    histories: dict[UUID, list[Activity]] = {}
    journal = Journal(c, bid)
    for r in c.execute(text(BILLS), params).mappings():
        key = r["buyer_id"]
        bill = BillView.model_validate(r)
        bill.principal = journal.balance(bill.id)
        pending = [e for e in journal.pending.values() if e.invoice == bill.id]
        bill.claim = any(e.action != "hold" for e in pending)
        promise = journal.promises.get(bill.id)
        if promise:
            bill.promise_due = promise.day
            bill.shortfall = journal.shortfall(promise)
        groups.setdefault(key, []).append(bill)
        names[key] = (r["buyer"], r["company"])
    for r in c.execute(
        text("select * from buyer_activity where bid=:bid order by seq desc"), params
    ).mappings():
        sequences.setdefault(r["buyer"], r["seq"])
        histories.setdefault(r["buyer"], []).append(Activity.model_validate(r))
    buyers = []
    for key, bills in groups.items():
        history = histories.get(key, [])
        paused = any(h.resume_on and h.resume_on > day for h in history)
        assigned = next((h.assignee for h in history if h.assignee), None)
        candidates = [
            (
                decide(
                    b,
                    day,
                    snoozed=paused,
                    hold=any(
                        e.invoice == b.id and e.action == "hold"
                        for e in journal.pending.values()
                    ),
                ),
                b,
            )
            for b in bills
        ]
        task, _ = min(
            candidates,
            key=lambda pair: (pair[0].priority, -int(pair[1].principal), pair[1].due),
        )
        name, company = names[key]
        buyers.append(
            BuyerView(
                id=key,
                name=name,
                company=company,
                amount=str(sum(int(b.principal) for b in bills)),
                version=token(key, day, rev, sequences.get(key)),
                bills=bills,
                history=history,
                task=task,
                assignee=assigned,
                snoozed=paused,
            )
        )
    buyers.sort(key=lambda b: (b.task.priority, -int(b.amount), b.bills[0].due, b.name))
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


def routes(
    app: FastAPI, engine: Engine, clock: Clock = lambda: datetime.now(UTC)
) -> None:
    @app.get("/api/v1/today")
    def read(request: Request) -> Queue:
        with engine.begin() as c:
            bid = store.scope(c, request, False)
            return queue(c, bid, business_day(clock()))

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
