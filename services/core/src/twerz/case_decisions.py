"""Internal feedback only. No financial posting or contact authority."""

from dataclasses import replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Connection, text

from twerz import assistant, mail, today
from twerz import book_store as store
from twerz.case_snapshot import Action, CaseKey, CaseSource, Citation, Snapshot, suggest
from twerz.collections import Journal
from twerz.identity import digest
from twerz.money import business_day

router = APIRouter(prefix="/api/v1/today/decisions")


class Command(BaseModel, extra="forbid"):
    request_id: UUID
    key: CaseKey


class CaseDecision(Command):
    decision: Literal["accept", "correct", "dismiss"]
    correction: Action | None = None
    explanation_id: UUID | None = None
    elapsed_ms: int = Field(strict=True, ge=0, le=86400000)

    @model_validator(mode="after")
    def corrected(self) -> "CaseDecision":
        if (self.decision == "correct") != (self.correction is not None):
            raise ValueError("Choose a replacement only for corrections")
        return self


class Resolution(Command):
    parent: UUID
    outcome: Literal["resolved", "unresolved", "superseded"]


class Record(CaseDecision):
    suggested: Action
    at: datetime
    outcome: Literal["resolved", "unresolved", "superseded"] | None


class Board(BaseModel):
    business: UUID
    cases: tuple[Snapshot, ...]
    records: list[Record]
    explainable: list[UUID] = Field(default_factory=list)


def board(c: Connection, bid: UUID, now: datetime, request: Request) -> Board:
    day = business_day(now)
    revision = store.revision(c, bid)
    journal = Journal.load(c, bid)
    # Reuse the same journal for ranking and cutoff amounts. Unmatched bank
    # entries, team labels and the language setting aren't suggestion inputs.
    queue = today.Queue(
        revision=revision,
        business=bid,
        day=day,
        language="",
        team=[],
        unmatched=[],
        buyers=today.ranked_buyers(c, bid, day, journal, revision),
    )
    cutoffs: dict[CaseKey, int] = {}
    refs: dict[CaseKey, list[Citation]] = {}
    grants: dict[CaseKey, set[CaseSource]] = {}
    for case in suggest(queue):
        key = case.key
        promise = journal.promises.get(key.invoice)
        if promise:
            cutoffs[key] = journal.shortfall(promise, at_due=True)
        # Only immutable attachment and inbound event identifiers. No OCR, bodies
        # or notes. The current Today version binds these rows under the books lock.
        for row in c.execute(
            text("""
            select e.request_id,e.seq from issue_events e
            join invoices i on (i.bid,i.id)=(e.bid,e.invoice)
            where e.bid=:bid and e.invoice=:invoice and i.buyer=:buyer
            and e.action='attach' and not exists (
              select from issue_events r where r.bid=e.bid and r.issue=e.issue
              and r.action='release')
            order by e.seq desc limit 1
        """),
            {"bid": bid, "invoice": key.invoice, "buyer": key.buyer},
        ):
            document = CaseSource("document", row.request_id, row.seq)
            grants.setdefault(key, set()).add(document)
            refs.setdefault(key, []).append(Citation(document, page=1))
        for event in reversed(journal.pending.values()):
            if event.invoice == key.invoice and event.inbound and event.evidence:
                reply = CaseSource("reply", event.request_id, event.version)
                grants.setdefault(key, set()).add(reply)
                refs.setdefault(key, []).append(
                    Citation(reply, span=(0, len(event.evidence)))
                )
                break
    records = [
        Record(**row.entry, at=row.at, outcome=row.outcome)
        for row in c.execute(
            text("""
            select d.entry,d.at,r.entry->>'outcome' as outcome from case_reviews d
            left join case_reviews r on (r.bid,r.parent)=(d.bid,d.request_id)
            where d.bid=:bid and d.parent is null order by d.at desc
        """),
            {"bid": bid},
        )
    ]
    owner = c.scalar(text("select current_role_for(:bid)"), {"bid": bid}) == "owner"
    thread = (
        mail.Thread(c, request, lambda: now, scoped=(bid, journal)) if owner else None
    )
    cases = []
    for snapshot in suggest(queue, grants, refs, cutoff=cutoffs):
        blocks = (
            thread.review_blocks(snapshot.key.invoice)
            if thread
            else ("owner required",)
        )
        revision_id = c.scalar(
            text("select case_contact_revision(:bid,:buyer)"),
            {"bid": bid, "buyer": snapshot.key.buyer},
        )
        safety = digest(str((revision_id, blocks)))
        key = replace(snapshot.key, safety=safety)
        cases.append(replace(snapshot, key=key, contact_blocks=blocks))
    return Board(
        business=bid,
        cases=tuple(cases),
        records=records,
        explainable=[
            s.key.invoice
            for s in cases
            if assistant.eligible(request, s)
            and sum(
                1
                for event in journal.pending.values()
                if journal.related(event.invoice, s.key.invoice)
            )
            == 1
            and all(
                0 <= (now - journal.pending[ref.source.id].at).total_seconds() < 172800
                for ref in s.evidence
                if ref.source.kind == "reply"
            )
            and not any(
                r.key.invoice == s.key.invoice and r.key.version == s.key.version
                for r in records
            )
        ],
    )


@router.post("/explain")
def explain(request: Request, body: Command) -> assistant.Explanation:
    def current(c: Connection, now: datetime) -> Snapshot:
        if store.scope(c, request) != body.key.business:
            raise HTTPException(404, "Unavailable")
        view = board(c, body.key.business, now, request)
        for case in view.cases:
            if case.key == body.key and case.key.invoice in view.explainable:
                return case
        raise HTTPException(409, "Refresh Today")

    return assistant.run(request, body.request_id, current)


@router.get("")
def read_cases(request: Request) -> Board:
    with request.app.state.case_engine.begin() as c:
        bid = store.scope(c, request, write=False)
        if c.scalar(text("select current_role_for(:bid)"), {"bid": bid}) not in (
            "owner",
            "operator",
        ):
            raise HTTPException(403, "Review unavailable")
        return board(c, bid, request.app.state.case_clock(), request)


@router.post("")
def review_case(request: Request, body: CaseDecision | Resolution) -> UUID:
    with request.app.state.case_engine.begin() as c:
        bid = store.scope(c, request)
        key = body.key
        if key.business != bid:
            raise HTTPException(404, "Review unavailable")
        args = {
            "bid": bid,
            "id": body.request_id,
            "invoice": key.invoice,
            "version": key.version,
            "fingerprint": digest(body.model_dump_json()),
        }
        previous = c.execute(
            text("""
          select actor=books_actor() and fingerprint=:fingerprint as same
          from case_reviews where bid=:bid and request_id=:id
        """),
            args,
        ).first()
        if previous:
            if previous.same:
                return body.request_id
            raise HTTPException(409, "Request already used")
        now = request.app.state.case_clock()
        day = business_day(now)
        if key.version != today.version(c, bid, key.buyer, day, store.revision(c, bid)):
            raise HTTPException(409, "Refresh Today")
        if isinstance(body, CaseDecision):
            case = next(
                (s for s in board(c, bid, now, request).cases if s.key == key), None
            )
            if case is None:
                raise HTTPException(409, "Refresh Today")
            if body.explanation_id:
                assistant.resume(c, request, case, body.explanation_id, now)
            if body.correction == case.action:
                raise HTTPException(422, "Choose a different action")
            entry = body.model_dump_json()
            args["suggested"] = case.action
            parent = None
        else:
            parent = body.parent
            if not c.scalar(
                text("""
              select 1 from case_reviews d join invoices i on (d.bid,d.invoice)=(i.bid,i.id)
              where d.bid=:bid and d.invoice=:invoice and i.buyer=:buyer
              and d.request_id=:parent and d.parent is null
            """),
                {**args, "buyer": key.buyer, "parent": parent},
            ):
                raise HTTPException(404, "Review unavailable")
            entry = body.model_dump_json()
            args["suggested"] = None
        saved = c.scalar(
            text("""
          insert into case_reviews(bid,request_id,invoice,version,parent,fingerprint,entry)
          values(:bid,:id,:invoice,:version,:parent,:fingerprint,
              cast(:entry as jsonb) || jsonb_strip_nulls(jsonb_build_object('suggested',cast(:suggested as text))))
          on conflict do nothing returning request_id
        """),
            {**args, "entry": entry, "parent": parent},
        )
        if not saved:
            raise HTTPException(409, "Decision already recorded. Refresh Today.")
        return body.request_id
