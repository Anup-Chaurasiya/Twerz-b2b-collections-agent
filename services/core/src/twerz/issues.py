"""Invoice evidence and issue holds are independent of the cash journal."""

import json
from datetime import date, datetime, timedelta
from hashlib import sha256
from typing import Annotated, Literal
from urllib.parse import unquote
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Connection, Engine, text
from starlette.concurrency import run_in_threadpool

from twerz import proof
from twerz.collections import Journal
from twerz.identity import digest
from twerz.ledger import Clock
from twerz.money import business_day

Reason = Literal[
    "Missing invoice",
    "Missing signed challan",
    "GRN pending",
    "PO mismatch",
    "Quality dispute",
    "Unknown",
]


Evidence = Annotated[str, Field(min_length=1, max_length=400, pattern=r"^[^\x00]+$")]
RESOLUTIONS = {
    "GRN pending": ("Receipt confirmed", {"receiving_reference", "accounts_next_step"}),
    "PO mismatch": ("PO resolution accepted", {"mismatch"}),
    "Quality dispute": ("Quality resolution accepted", {"finding"}),
    "Unknown": ("Cause identified and resolved", {"finding"}),
}
EXTRA_FIELDS = {
    "decision",
    "receiving_reference",
    "accounts_next_step",
    "mismatch",
    "finding",
}


class IssueCommand(BaseModel, extra="forbid", str_strip_whitespace=True):
    invoice: UUID
    request_id: UUID
    version: int
    action: Literal["open", "assign", "attach", "preview", "acknowledge", "release"]
    issue: UUID | None = None
    reason: Reason | None = None
    scope: Literal["invoice", "buyer"] = "invoice"
    assignee: UUID | None = None
    deadline: date | None = None
    note: str = Field(default="", max_length=400, pattern=r"^[^\x00]*$")
    day: date | None = None
    buyer: str | None = Field(default=None, max_length=200)
    bill: str | None = Field(default=None, max_length=200)
    document: UUID | None = None
    check: Literal["Signed challan verified", "Document verified"] | None = None
    decision: Evidence | None = None
    receiving_reference: Evidence | None = None
    accounts_next_step: Evidence | None = None
    mismatch: Evidence | None = None
    finding: Evidence | None = None
    accepted_by: str | None = Field(
        default=None, min_length=1, max_length=100, pattern=r"^[^\x00]+$"
    )


class IssueEvent(IssueCommand):
    actor: UUID
    at: datetime
    balance: str


class Issue(BaseModel):
    events: list[IssueEvent]

    @property
    def first(self) -> IssueEvent:
        return self.events[0]

    @property
    def last(self) -> IssueEvent:
        return self.events[-1]


def history(c: Connection, bid: UUID) -> dict[UUID, Issue]:
    cases: dict[UUID, Issue] = {}
    for row in c.execute(
        text("""select issue,entry from issue_events where bid=:b
        and action not in ('grant','access') order by seq"""),
        {"b": bid},
    ):
        cases.setdefault(row.issue, Issue(events=[])).events.append(
            IssueEvent.model_validate(row.entry)
        )
    return cases


def blocking(cases: dict[UUID, Issue], journal: Journal, invoice: UUID) -> list[Issue]:
    return [
        case
        for case in cases.values()
        if case.last.action != "release"
        and (
            case.first.invoice == invoice
            or (
                case.first.scope == "buyer"
                and journal.related(invoice, case.first.invoice)
            )
        )
    ]


def require(ok: bool, message: str) -> None:
    if not ok:
        raise HTTPException(422, message)


def resolved(reason: Reason | None, ack: IssueCommand) -> bool:
    fields = set(ack.model_dump(exclude_none=True)) & EXTRA_FIELDS
    if not reason or reason not in RESOLUTIONS:
        return not fields
    decision, required = RESOLUTIONS[reason]
    return (
        ack.decision == decision
        and fields == required | {"decision"}
        and bool(ack.accepted_by and ack.note and ack.day)
    )


def validate(
    body: IssueCommand, case: Issue | None, today: date, team: set[UUID], opened: bool
) -> None:
    action = body.action
    allowed_fields = {
        "open": {"reason", "scope"},
        "assign": {"assignee", "deadline"},
        "attach": {"buyer", "bill"},
        "preview": {"document", "check"},
        "acknowledge": {"day", "accepted_by"} | EXTRA_FIELDS,
        "release": set(),
    }
    supplied = set(body.model_dump(exclude_defaults=True))
    require(
        supplied
        <= allowed_fields[action]
        | {"action", "issue", "request_id", "version", "invoice", "note"},
        "Fields do not match action",
    )
    if action == "open":
        require(body.issue is None and body.reason is not None, "Choose a reason")
        return
    if not case or case.first.invoice != body.invoice:
        raise HTTPException(404, "Issue unavailable")
    last = case.last
    require(last.action != "release", "Issue closed")
    if action == "assign":
        require(
            last.action != "acknowledge"
            and body.assignee in team
            and body.deadline is not None
            and body.deadline >= today
            and bool(body.note),
            "Select a current teammate, responsibility and deadline",
        )
    elif action == "attach":
        require(
            last.action in ("assign", "attach", "preview") and bool(body.note),
            "Assign first and identify the document",
        )
    elif action == "preview":
        require(
            last.action == "attach"
            and body.document == last.request_id
            and body.check
            == (
                "Signed challan verified"
                if case.first.reason == "Missing signed challan"
                else "Document verified"
            )
            and opened
            and bool(body.note),
            "Open and verify the linked proof first",
        )
    elif action == "acknowledge":
        require(
            (
                last.action == "preview"
                or (
                    last.action == "acknowledge"
                    and not resolved(case.first.reason, last)
                )
            )
            and resolved(case.first.reason, body)
            and bool(body.accepted_by)
            and body.day is not None
            and business_day(last.at) <= body.day <= today
            and bool(body.note),
            "Record who acknowledged the resolution and when",
        )
    else:
        require(
            last.action == "acknowledge"
            and resolved(case.first.reason, last)
            and bool(body.note),
            "Resolution and dated acknowledgement required",
        )


INSERT = text("""insert into issue_events(bid,invoice,issue,request_id,fingerprint,action,entry)
 values(:b,:i,:issue,:key,:fp,:action,cast(:entry as jsonb))""")


class Ticket(BaseModel):
    key: UUID
    expires: datetime


def routes(app: FastAPI, engine: Engine, clock: Clock, scanner: proof.Scanner) -> None:
    from twerz import book_store as store
    from twerz.today import team

    def write(
        request: Request,
        body: IssueCommand,
        data: bytes | None = None,
        identity: tuple[UUID, UUID] | None = None,
    ) -> IssueEvent:
        with engine.begin() as c:
            bid = store.scope(c, request)
            actor, role = c.execute(
                text("select books_actor(),current_role_for(:b)"), {"b": bid}
            ).one()
            if identity and identity != (bid, actor):
                raise HTTPException(403, "Context changed")
            if body.action == "release" and role != "owner":
                raise HTTPException(403, "Owner required")
            key = body.request_id
            # Keep pre-migration retries stable when no new evidence is supplied.
            omitted = {k for k in EXTRA_FIELDS if getattr(body, k) is None}
            fp = digest(
                body.model_dump_json(exclude=omitted) + sha256(data or b"").hexdigest()
            )
            prior = c.execute(
                text(
                    "select actor,fingerprint,entry from issue_events where bid=:b and request_id=:key"
                ),
                {"b": bid, "key": key},
            ).first()
            if prior:
                if prior.actor != actor or prior.fingerprint != fp:
                    raise HTTPException(409, "Request key reused")
                return IssueEvent.model_validate(prior.entry)
            journal = Journal.load(c, bid)
            row = journal.rows.get(body.invoice)
            if not row:
                raise HTTPException(404, "Invoice unavailable")
            if body.version != store.revision(c, bid):
                raise HTTPException(409, "Refresh and review the current balance")
            if body.action == "attach":
                require(
                    data is not None
                    and (body.buyer, body.bill) == (row.buyer, row.bill),
                    "Proof metadata does not match this invoice",
                )
            now = clock()
            case = history(c, bid).get(body.issue or key)
            opened = body.action == "preview" and bool(
                c.scalar(
                    text("""select 1 from issue_events where bid=:b and actor=books_actor()
                and action='access' and issue=:issue and entry->>'document'=:doc"""),
                    {"b": bid, "issue": body.issue, "doc": str(body.document)},
                )
            )
            validate(
                body, case, business_day(now), {m.id for m in team(c, bid)}, opened
            )
            event = IssueEvent(
                **body.model_dump(),
                actor=actor,
                at=now,
                balance=journal.balance(body.invoice),
            )
            c.execute(
                INSERT,
                {
                    "b": bid,
                    "i": body.invoice,
                    "issue": body.issue or key,
                    "key": key,
                    "fp": fp,
                    "action": body.action,
                    "entry": event.model_dump_json(),
                },
            )
            if data is not None:
                c.execute(
                    text(
                        "insert into issue_proofs(bid,document,content) values(:b,:key,:data)"
                    ),
                    {"b": bid, "key": key, "data": data},
                )
            return event

    @app.post("/api/v1/issues")
    def change(request: Request, body: IssueCommand) -> IssueEvent:
        return write(request, body)

    @app.post("/api/v1/issues/proof")
    async def attach(request: Request) -> IssueEvent:
        try:
            body = IssueCommand.model_validate_json(
                unquote(request.headers.get("x-proof-metadata", ""))
            )
        except ValidationError:
            raise HTTPException(422, "Invalid document metadata") from None
        require(body.action == "attach", "Attachment required")
        with engine.begin() as c:
            bid = store.scope(c, request)
            actor = c.scalar(text("select books_actor()"))
            row = Journal.load(c, bid).rows.get(body.invoice)
            if not row or (row.buyer, row.bill) != (body.buyer, body.bill):
                raise HTTPException(404, "Invoice unavailable")
        data = await proof.quarantine(request)
        await run_in_threadpool(proof.check, data, scanner)
        return await run_in_threadpool(write, request, body, data, (bid, actor))

    @app.post("/api/v1/issues/ticket/{document}")
    def ticket(request: Request, document: UUID) -> Ticket:
        with engine.begin() as c:
            bid = store.scope(c, request)
            row = c.execute(
                text(
                    "select issue,invoice from issue_events where bid=:b and action='attach' and request_id=:doc"
                ),
                {"b": bid, "doc": document},
            ).first()
            if not row:
                raise HTTPException(404, "Proof unavailable")
            result = Ticket(key=uuid4(), expires=clock() + timedelta(minutes=2))
            c.execute(
                INSERT,
                {
                    "b": bid,
                    "i": row.invoice,
                    "issue": row.issue,
                    "key": result.key,
                    "fp": str(document),
                    "action": "grant",
                    "entry": json.dumps(
                        {"action": "grant", "expires": result.expires.isoformat()}
                    ),
                },
            )
            return result

    @app.post("/api/v1/issues/read")
    def read(request: Request, ticket: Ticket) -> Response:
        with engine.begin() as c:
            bid = store.scope(c, request)
            row = c.execute(
                text("""select entry from issue_events where bid=:b and actor=books_actor()
                    and action='grant' and request_id=:key"""),
                {"b": bid, "key": ticket.key},
            ).first()
            if not row:
                raise HTTPException(404, "Proof unavailable")
            now = clock()
            if now >= datetime.fromisoformat(row.entry["expires"]):
                raise HTTPException(410, "Access expired")
            data = c.scalar(
                text("select read_issue_proof(:b,:key)"), {"b": bid, "key": ticket.key}
            )
            if data is None:
                raise HTTPException(410, "Access expired")
            return Response(
                bytes(data),
                media_type="image/png",
                headers={
                    "Cache-Control": "private, no-store",
                    "X-Content-Type-Options": "nosniff",
                    "Content-Security-Policy": "default-src 'none'; sandbox",
                },
            )
