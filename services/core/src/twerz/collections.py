"""One immutable decision per request. Projection delegates accounting to Ledger."""

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine, Row, text

from twerz.identity import digest
from twerz.ledger import Clock
from twerz.money import (
    Adjustment,
    Allocation,
    BankTimeEvidence,
    Kind,
    Opening,
    Paise,
    Promise,
    Reversal,
    VerifiedReceipt,
    business_day,
    require,
)
from twerz.replay import Replay

type Amount = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,27}$")]
type Ref = Annotated[str, Field(max_length=120)]


class Unmatched(BaseModel, extra="forbid", str_strip_whitespace=True):
    request_id: UUID
    version: int
    account: Ref = Field(min_length=1)
    transaction: Ref = Field(min_length=1)
    amount: Amount
    day: date
    evidence: str = Field(min_length=1, max_length=500)


def unmatched(c: Connection, bid: UUID) -> list[Unmatched]:
    rows = c.scalars(
        text("""
        select u.entry from unmatched_credits u where u.bid=:bid
        and not exists(select from collection_events e where e.bid=u.bid and e.account=u.account and e.txn=u.txn)
        order by u.account,u.txn"""),
        {"bid": bid},
    )
    return [Unmatched.model_validate(raw) for raw in rows]


class DecisionInput(BaseModel, extra="forbid", str_strip_whitespace=True):
    request_id: UUID
    invoice: UUID
    version: int
    action: Literal[
        "promise",
        "claim",
        "hold",
        "resolve",
        "reject",
        "prepare",
        "uncertain",
        "receipt",
        "adjust",
        "reverse",
        "bank_time",
    ]
    evidence: str = Field(min_length=1, max_length=500)
    amount: Amount | None = None
    day: date | None = None
    account: Ref = ""
    transaction: Ref = ""
    splits: dict[UUID, Amount] = Field(default_factory=dict, max_length=100)
    target: UUID | None = None
    kind: Kind | None = None
    bank_time: datetime | None = None


class Entry(DecisionInput):
    opt_out_correction: bool = False
    inbound: bool = False
    source_reply: UUID | None = None
    suppressed: bool = False
    at: datetime
    actor: UUID
    attribution: dict[UUID, tuple[str, str]] = {}
    balances: dict[UUID, str] = {}
    excess: str = "0"


class Conflict(BaseModel):
    code: Literal["stale_version", "key_reused", "bank_conflict"]
    request_id: UUID
    detail: str = "Refresh and review the latest evidence"


class Position(BaseModel):
    correctable: list[UUID] = []
    bank_hold: bool = False
    draft: UUID | None = None
    history: list[Entry]
    open_items: list[UUID]
    remaining: dict[UUID, str]
    choices: dict[UUID, tuple[str, str]]
    shortfall: str | None = None
    missed: dict[UUID, str] = {}
    due: date | None = None
    held: bool = False
    blockers: list[Entry]


@dataclass(frozen=True)
class JournalSnapshot:
    rows: dict[UUID, Row[Any]]
    bank_holds: set[UUID]
    events: list[str]

    @classmethod
    def read(
        cls,
        c: Connection,
        bid: UUID,
        *,
        for_posting: UUID | None = None,
        planning: bool = False,
    ) -> "JournalSnapshot":
        from twerz.book_store import OPENINGS, bulk_rows

        # Receipt splits and all linked corrections are confined to one buyer.
        # Idempotency, bank identity and the book revision stay business-wide.
        openings = OPENINGS
        events = "select entry::text from collection_events where bid=:bid"
        params: dict[str, object] = {"bid": bid}
        if for_posting is not None:
            params["invoice"] = for_posting
            openings += " and i.buyer=(select buyer from invoices where bid=:bid and id=:invoice)"
            events += " and invoice=any(cast(:ids as uuid[]))"
        openings += " order by i.id,s.version desc"
        data = (
            bulk_rows(c, openings, bid)
            if for_posting is None
            else list(c.execute(text(openings), params))
        )
        rows = {row.id: row for row in data}
        if for_posting is not None:
            params["ids"] = list(rows)
        bank_holds = set(
            c.scalars(text("select invoice from bank_holds(:bid)"), {"bid": bid})
        )
        if planning:
            # Drafts have no balance, promise or task effect.
            events += " and action<>'prepare'"
        return cls(
            rows, bank_holds, list(c.scalars(text(events + " order by seq"), params))
        )


class Journal:
    @classmethod
    def load(
        cls, c: Connection, bid: UUID, *, for_posting: UUID | None = None
    ) -> "Journal":
        journal = cls(JournalSnapshot.read(c, bid, for_posting=for_posting))
        if journal.drafts:
            changes = {
                row.invoice: row.version
                for row in c.execute(
                    text("""
                select r.invoice,max(a.version) as version from source_rows r
                join import_actions a on a.bid=r.bid and a.batch=r.batch
                where r.bid=:bid and a.action<>'preview' and (a.invoice is null or a.invoice=r.invoice)
                group by r.invoice"""),
                    {"bid": bid},
                )
            }
            reviews = {(u.account, u.transaction): u.version for u in unmatched(c, bid)}
            journal.drafts = {
                i: d
                for i, d in journal.drafts.items()
                if reviews.get((d.account, d.transaction), 0) <= d.version
                and all(changes.get(k, 0) <= d.version for k in d.splits)
            }

        return journal

    def __init__(self, snapshot: JournalSnapshot):
        self.rows = snapshot.rows
        self.bank_holds = snapshot.bank_holds
        self.drafts: dict[UUID, Entry] = {}
        self.entries: dict[UUID, Entry] = {}
        self.pending: dict[UUID, Entry] = {}
        self.promises: dict[UUID, Entry] = {}
        self.ledger = Replay(
            tuple(
                Opening(
                    str(i),
                    r.buyer,
                    r.as_of,
                    Paise(int(r.original)),
                    Paise(int(r.principal)),
                )
                for i, r in self.rows.items()
            )
        )
        for raw in snapshot.events:
            self.apply(Entry.model_validate_json(raw))

        # Protect unresolved legacy replies without changing committed history.
        from twerz.intelligence import opt_out

        for key, entry in self.pending.items():
            if entry.inbound and not entry.suppressed and opt_out(entry.evidence):
                self.pending[key] = entry.model_copy(update={"suppressed": True})
        self.project()

    def project(self) -> None:
        # Stored responses remain immutable. History reflects subsequent proof,
        # reversals and retrospective receipts without rewriting journal rows.
        self.credits = self.ledger.automatic_credits()
        self.paid: dict[str, int] = {}
        self.on_time: dict[str, int] = {}
        self.movements: dict[UUID, list[tuple[date, int]]] = {}
        for target, credits in (
            (self.paid, self.credits),
            (self.on_time, self.ledger.automatic_credits(at_due=True)),
        ):
            for key, value in credits.values():
                target[key] = target.get(key, 0) + value
        for event in self.entries.values():
            if event.action in ("receipt", "reverse"):
                when = (
                    event.day if event.action == "receipt" else business_day(event.at)
                )
                assert when
                for invoice, amount in event.splits.items():
                    self.movements.setdefault(invoice, []).append(
                        (when, int(amount) * (1 if event.action == "reverse" else -1))
                    )
            elif event.action == "adjust":
                self.movements.setdefault(event.invoice, []).append(
                    (
                        business_day(event.at),
                        int(event.amount or 0)
                        * (1 if event.kind == Kind.DEBIT_NOTE else -1),
                    )
                )
            if event.action == "receipt":
                event.attribution = {}
                for invoice in event.splits:
                    credit = self.credits.get(f"{event.request_id}/{invoice}")
                    if credit:
                        event.attribution[invoice] = (credit[0], str(credit[1]))

    def shortfall(self, p: Entry, *, at_due: bool = False) -> int:
        totals = self.on_time if at_due else self.paid
        return int(p.amount or 0) - totals.get(str(p.request_id), 0)

    def balance(self, i: UUID) -> str:
        return str(self.ledger.balance(str(i)))

    def related(self, i: UUID, j: UUID) -> bool:
        a, b = self.rows[i], self.rows[j]
        return (a.company, a.buyer) == (b.company, b.buyer)

    def apply(self, e: Entry, *, new: bool = False) -> None:
        reopened = False
        key, i = e.request_id, e.invoice
        source = str(key)
        day = business_day(e.at)
        amount = Paise(int(e.amount or 0))
        l = self.ledger
        if e.action in ("claim", "hold", "uncertain"):
            require(e.action != "claim" or amount.value > 0, "Claim amount required")
            self.pending[key] = e
        elif e.action in ("resolve", "reject"):
            require(
                e.target in self.pending and self.pending[e.target].invoice == i,
                "Unknown hold",
            )
            if e.target:
                require(
                    e.action != "reject" or self.pending[e.target].action == "claim",
                    "Choose a claim",
                )
                target = self.pending[e.target]
                if e.opt_out_correction:
                    from twerz.intelligence import false_stop

                    require(
                        target.suppressed
                        and target.inbound
                        and not target.source_reply
                        and (not new or false_stop(target.evidence)),
                        "Opt-out remains active",
                    )
                else:
                    require(not target.suppressed, "Opt-out remains active")
                del self.pending[e.target]
        elif e.action == "promise":
            require(e.day is not None, "Due date required")
            assert e.day
            prior = self.promises.get(i)
            l.append(
                Promise(
                    source,
                    str(i),
                    amount,
                    e.at,
                    e.day,
                    str(prior.request_id) if prior else None,
                )
            )
            self.promises[i] = e
        elif e.action == "adjust":
            require(e.kind is not None, "Choose adjustment type")
            assert e.kind
            l.append(Adjustment(source, str(i), day, amount, e.kind))
        elif e.action in ("reverse", "bank_time"):
            original = self.entries.get(e.target) if e.target else None
            require(
                original is not None
                and original.invoice == i
                and original.action == "receipt",
                "Unknown receipt",
            )
            assert original
            bank_key = (original.account, original.transaction)
            if e.action == "bank_time":
                require(
                    e.bank_time is not None and e.bank_time <= e.at, "Check bank time"
                )
                assert e.bank_time
                l.append(BankTimeEvidence(source, bank_key, e.bank_time))
            else:
                l.append(Reversal(source, bank_key, e.at, e.evidence))
                if original.target and original.target not in self.pending:
                    decision = next(
                        (
                            row
                            for row in reversed(self.entries.values())
                            if row.target == original.target
                            and row.action in ("resolve", "reject")
                        ),
                        None,
                    )
                    if decision and decision.action == "resolve":
                        reopened = True
                        self.pending[original.target] = self.entries[original.target]
            e.splits = original.splits
        elif e.action in ("prepare", "receipt"):
            require(
                e.day is not None and e.day <= day and i in e.splits,
                "Check value date and allocations",
            )
            assert e.day
            require(e.bank_time is None or e.bank_time <= e.at, "Check bank time")
            receipt = VerifiedReceipt(
                e.transaction, e.account, e.day, amount, e.bank_time
            )
            if e.action == "prepare":
                l = l.preview(receipt.key, [str(j) for j in e.splits])
            l.append(receipt)
            for j, v in e.splits.items():
                require(j in self.rows and self.related(i, j), "Check buyer")
                allocation = f"{source}/{j}"
                l.append(Allocation(allocation, receipt.key, str(j), Paise(int(v))))
            e.excess = str(l.unapplied(receipt.key))
        e.balances = {j: str(l.balance(str(j))) for j in {i, *e.splits}}
        self.entries[key] = e
        for invoice, draft in list(self.drafts.items()):
            if (
                draft.splits.keys() & e.balances.keys()
                or (draft.account, draft.transaction) == (e.account, e.transaction)
                or (
                    (
                        reopened
                        or e.action in ("claim", "uncertain", "resolve", "reject")
                    )
                    and self.related(invoice, i)
                )
            ):
                del self.drafts[invoice]
        if e.action == "prepare":
            self.drafts[i] = e
        if new:
            self.project()

    def as_of(self, i: UUID, day: date) -> str:
        return str(
            int(self.rows[i].principal)
            + sum(amount for when, amount in self.movements.get(i, []) if when <= day)
        )

    def position(self, i: UUID, day: date) -> Position:
        from twerz.intelligence import false_stop

        history = [e for e in self.entries.values() if i in e.balances]
        p = self.promises.get(i)
        active = [e for e in self.pending.values() if e.invoice == i]
        remaining = {}
        reversed_ids = {e.target for e in history if e.action == "reverse"}
        for claim in active:
            if claim.action == "claim":
                paid = sum(
                    int(e.splits.get(i, "0"))
                    for e in history
                    if e.action == "receipt"
                    and e.target == claim.request_id
                    and e.request_id not in reversed_ids
                )
                remaining[claim.request_id] = str(max(0, int(claim.amount or 0) - paid))
        blockers = [
            e
            for e in self.pending.values()
            if e.invoice == i or (e.action != "hold" and self.related(i, e.invoice))
        ]
        bank_hold = any(j in self.rows and self.related(i, j) for j in self.bank_holds)
        return Position(
            correctable=[
                e.request_id
                for e in active
                if e.suppressed
                and e.inbound
                and not e.source_reply
                and false_stop(e.evidence)
            ],
            bank_hold=bank_hold,
            history=history,
            draft=self.drafts[i].request_id if i in self.drafts else None,
            open_items=[e.request_id for e in active],
            remaining=remaining,
            choices={
                j: (r.bill, self.balance(j))
                for j, r in self.rows.items()
                if self.related(i, j)
            },
            due=p.day if p else None,
            shortfall=str(self.shortfall(p)) if p else None,
            missed={
                e.request_id: str(self.shortfall(e, at_due=True))
                for e in history
                if e.action == "promise" and e.day and e.day < day
            },
            blockers=blockers,
            held=bool(blockers) or bank_hold,
        )


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    from twerz import book_store as store

    @app.post(
        "/api/v1/collections/unmatched",
        responses={409: {"model": Conflict}},
        response_model=Unmatched,
    )
    def record_unmatched(request: Request, body: Unmatched) -> Unmatched | JSONResponse:
        with engine.begin() as c:
            bid = store.scope(c, request)
            if any(
                "\x00" in v for v in (body.evidence, body.account, body.transaction)
            ):
                raise HTTPException(422, "Invalid input")

            def conflict(
                code: Literal["key_reused", "bank_conflict", "stale_version"],
            ) -> JSONResponse:
                return JSONResponse(
                    Conflict(code=code, request_id=body.request_id).model_dump(
                        mode="json"
                    ),
                    409,
                )

            args = {
                "bid": bid,
                "id": body.request_id,
                "account": body.account,
                "txn": body.transaction,
            }
            if c.scalar(
                text("select 1 from receipt_replays where bid=:bid and request_id=:id"),
                args,
            ):
                return conflict("key_reused")
            old = c.execute(
                text("""select request_id,actor=books_actor() as mine,entry from unmatched_credits
                where bid=:bid and (request_id=:id or (account=:account and txn=:txn))
                order by (request_id=:id) desc limit 1"""),
                args,
            ).first()
            if old and old.request_id == body.request_id:
                if not old.mine or Unmatched.model_validate(old.entry) != body:
                    return conflict("key_reused")
                return body
            if old or c.scalar(
                text("""select 1 from collection_events where bid=:bid
                and (request_id=:id or (account=:account and txn=:txn))"""),
                args,
            ):
                return conflict("bank_conflict")
            if body.version != store.revision(c, bid):
                return conflict("stale_version")
            if body.day > business_day(clock()):
                raise HTTPException(422, "Check bank date")
            c.execute(
                text("""insert into unmatched_credits(bid,request_id,account,txn,entry)
                values(:bid,:id,:account,:txn,cast(:entry as jsonb))"""),
                {**args, "entry": body.model_dump_json()},
            )
            return body

    @app.post(
        "/api/v1/collections",
        responses={409: {"model": Conflict}},
        response_model=Entry,
    )
    def write(
        request: Request,
        body: DecisionInput,
        review_id: UUID | None = None,
        correct_opt_out: bool = False,
    ) -> Entry | JSONResponse:
        return record(
            request, body, review_id=review_id, correct_opt_out=correct_opt_out
        )

    def record(
        request: Request,
        body: DecisionInput,
        inbound: bool = False,
        review_id: UUID | None = None,
        correct_opt_out: bool = False,
    ) -> Entry | JSONResponse:
        from twerz.intelligence import opt_out

        def conflict(
            code: Literal["stale_version", "key_reused", "bank_conflict"],
        ) -> JSONResponse:
            return JSONResponse(
                Conflict(code=code, request_id=body.request_id).model_dump(mode="json"),
                409,
            )

        with engine.begin() as c:
            bid = store.scope(c, request)
            role, actor = c.execute(
                text("select current_role_for(:bid),books_actor()"), {"bid": bid}
            ).one()
            if (
                body.action
                in ("resolve", "reject", "receipt", "adjust", "reverse", "bank_time")
                and role != "owner"
            ):
                raise HTTPException(403, "Owner required")
            if any(
                "\x00" in value
                for value in (body.evidence, body.account, body.transaction)
            ):
                raise HTTPException(422, "Invalid input")
            fp = digest(json.dumps(body.model_dump(mode="json"), sort_keys=True))
            if correct_opt_out:
                if body.action != "resolve":
                    raise HTTPException(422, "Owner resolution required")
                fp = digest("correct-opt-out/" + fp)
            args = {
                "bid": bid,
                "id": body.request_id,
                "account": body.account,
                "txn": body.transaction,
            }
            if review_id:
                if body.action not in ("promise", "claim") and not inbound:
                    raise HTTPException(422, "Unsupported review decision")
                fp = digest(str(review_id) + fp)
            if inbound:
                fp = digest("reply-v1" + fp)
            # The tenant lock in scope serializes reservations across both routes.
            replay = c.execute(
                text("""select actor,fingerprint,receipt from receipt_replays
                where bid=:bid and request_id=:id"""),
                args,
            ).first()
            if replay and (replay.actor != actor or replay.fingerprint != fp):
                return conflict("key_reused")
            unassigned = c.execute(
                text("""select request_id,entry from unmatched_credits
                where bid=:bid and (request_id=:id or (account=:account and txn=:txn))
                order by (request_id=:id) desc limit 1"""),
                args,
            ).first()
            if unassigned:
                if unassigned.request_id == body.request_id:
                    return conflict("key_reused")
                credit = Unmatched.model_validate(unassigned.entry)
                if (credit.amount, credit.day) != (body.amount, body.day):
                    return conflict("bank_conflict")
            old = c.execute(
                text("""select request_id,actor,fingerprint,entry from collection_events
             where bid=:bid and (request_id=:id or (account=:account and txn=:txn))
             order by (request_id=:id) desc limit 1"""),
                {**args, "id": replay.receipt if replay else body.request_id},
            ).first()
            if old:
                prior = Entry.model_validate(old.entry)
                if old.request_id == body.request_id:
                    if old.actor != actor or old.fingerprint != fp:
                        return conflict("key_reused")
                elif body.action != "receipt" or prior.model_dump(
                    include=set(DecisionInput.model_fields) - {"request_id", "version"}
                ) != body.model_dump(exclude={"request_id", "version"}):
                    return conflict("bank_conflict")
                elif replay is None:
                    # Bind this retry to the original result without advancing the books revision.
                    c.execute(
                        text("""insert into receipt_replays(bid,request_id,receipt,fingerprint)
                        values(:bid,:id,:receipt,:fp)"""),
                        {**args, "receipt": old.request_id, "fp": fp},
                    )
                c.execute(
                    text("select collection_guard(:bid,array[]::uuid[],:old)"),
                    {"bid": bid, "old": old.request_id},
                )
                return prior
            j = Journal.load(c, bid, for_posting=body.invoice)
            if body.invoice not in j.rows:
                raise HTTPException(404, "Invoice unavailable")
            if body.action in ("prepare", "receipt"):
                company = c.scalar(
                    text(
                        "select company from bank_accounts where bid=:bid and account=:account"
                    ),
                    args,
                )
                if company is not None and company != j.rows[body.invoice].company:
                    return conflict("bank_conflict")
            c.execute(
                text("select collection_guard(:bid,:ids,null)"),
                {"bid": bid, "ids": [i for i in j.rows if j.related(i, body.invoice)]},
            )
            if body.version != store.revision(c, bid):
                return conflict("stale_version")
            if review_id:
                from twerz.review import evidence

                evidence(c, bid, body.invoice, review_id)
            suppressed = inbound and opt_out(body.evidence)
            e = Entry(
                **body.model_dump(),
                at=clock(),
                actor=actor,
                inbound=inbound,
                source_reply=review_id,
                suppressed=suppressed,
                opt_out_correction=correct_opt_out,
            )
            try:
                require(
                    (body.kind is not None) == (body.action == "adjust")
                    and (body.day is not None)
                    == (body.action in ("promise", "receipt", "prepare"))
                    and (body.amount is not None)
                    == (
                        body.action
                        in ("promise", "claim", "adjust", "prepare", "receipt")
                    )
                    and (
                        body.target is None
                        or body.action
                        in ("resolve", "reject", "reverse", "receipt", "bank_time")
                    ),
                    "Check fields for this action",
                )
                if body.action not in ("receipt", "prepare"):
                    require(
                        not body.splits
                        and not body.account
                        and not body.transaction
                        and (not body.bank_time or body.action == "bank_time"),
                        "Unexpected bank fields",
                    )
                if body.action == "receipt" and body.target:
                    require(
                        body.target in j.pending
                        and j.pending[body.target].invoice == body.invoice
                        and j.pending[body.target].action == "claim",
                        "Unknown claim",
                    )
                j.apply(e, new=True)
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    422, str(exc) if isinstance(exc, ValueError) else "Check bank time"
                ) from None
            c.execute(
                text("""insert into collection_events(bid,request_id,invoice,fingerprint,action,entry,account,txn)
            values(:bid,:id,:invoice,:fp,:action,cast(:entry as jsonb),:account,:txn)"""),
                {
                    **args,
                    "invoice": e.invoice,
                    "fp": fp,
                    "action": e.action,
                    "entry": e.model_dump_json(),
                    "account": e.account if e.action == "receipt" else None,
                    "txn": e.transaction if e.action == "receipt" else None,
                },
            )
            return e

    @app.post("/api/v1/replies", response_model=Entry)
    def reply(
        request: Request, body: DecisionInput, review_id: UUID | None = None
    ) -> Entry | JSONResponse:
        if body.action != "uncertain":
            raise HTTPException(422, "Review required")
        return record(request, body, True, review_id)
