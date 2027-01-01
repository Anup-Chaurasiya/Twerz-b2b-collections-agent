"""Invoice evidence and issue holds are independent of the cash journal."""

import json
import re
from datetime import date, datetime, timedelta
from hashlib import sha256
from typing import Annotated, Literal
from urllib.parse import unquote
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Connection, Engine, text
from starlette.concurrency import run_in_threadpool

from twerz import objects, proof
from twerz.collections import Journal
from twerz.identity import digest
from twerz.intelligence import Scan, document_values, redact
from twerz.ledger import Clock
from twerz.money import Paise, business_day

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


type Corrections = dict[
    Literal["buyer", "invoice", "date", "amount", "challan", "received_by"], Evidence
]


class ReviewCommand(IssueCommand):
    scan_id: UUID | None = None
    corrections: Corrections = {}


class ScanReview(BaseModel):
    preview: UUID
    scan_id: UUID
    original: Scan
    corrections: Corrections


class IssueEvent(IssueCommand):
    format: Literal["png", "pdf"] = "png"
    source_reply: UUID | None = None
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

SAVE_SCAN = text("""insert into issue_scans(bid,document,event,entry)
    values(:b,:doc,:key,cast(:entry as jsonb))""")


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
        review_id: UUID | None = None,
        scan_id: UUID | None = None,
        corrections: Corrections | None = None,
        stored: bytes | None = None,
        preflight: bool = False,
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
            if review_id:
                require(body.action == "open", "Only open issues from review")
                fp = digest(str(review_id) + fp)
            if scan_id or corrections:
                require(
                    body.action == "preview" and scan_id is not None,
                    "Choose the scanned proof",
                )
                fp = digest(str(scan_id) + json.dumps(corrections, sort_keys=True) + fp)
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
            if review_id:
                from twerz.review import evidence

                evidence(c, bid, body.invoice, review_id)
            event = IssueEvent(
                format="pdf" if data and data.startswith(b"%PDF-") else "png",
                source_reply=review_id,
                **body.model_dump(),
                actor=actor,
                at=now,
                balance=journal.balance(body.invoice),
            )
            if preflight:
                return event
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
            if scan_id:
                raw = c.scalar(
                    text("""select s.entry from issue_scans s join issue_events g
                    on (g.bid,g.request_id)=(s.bid,s.event)
                    where s.bid=:b and s.document=:doc and s.event=:key
                    and cast(g.entry->>'expires' as timestamptz)>:now"""),
                    {"b": bid, "doc": body.document, "key": scan_id, "now": now},
                )
                if not raw:
                    raise HTTPException(410, "Reopen and scan the proof before saving")
                audit = ScanReview(
                    preview=key,
                    scan_id=scan_id,
                    original=Scan.model_validate(raw),
                    corrections=corrections or {},
                )
                c.execute(
                    SAVE_SCAN,
                    {
                        "b": bid,
                        "doc": body.document,
                        "key": key,
                        "entry": audit.model_dump_json(),
                    },
                )
            if data is not None:
                c.execute(
                    text(
                        "insert into issue_proofs(bid,document,content) values(:b,:key,:data)"
                    ),
                    {"b": bid, "key": key, "data": stored or data},
                )
            return event

    @app.post("/api/v1/issues")
    def change(
        request: Request, body: ReviewCommand, review_id: UUID | None = None
    ) -> IssueEvent:
        command = IssueCommand.model_validate(
            body.model_dump(exclude={"scan_id", "corrections"})
        )
        return write(
            request,
            command,
            review_id=review_id,
            scan_id=body.scan_id,
            corrections=body.corrections,
        )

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
        if data.startswith(b"%PDF-"):
            await run_in_threadpool(proof.page, data)
        if objects.enabled():
            prior = await run_in_threadpool(
                write, request, body, data, (bid, actor), preflight=True
            )
            if prior.actor != actor:
                raise HTTPException(403, "Access changed")
        stored = await run_in_threadpool(
            objects.put, bid, "proofs", body.request_id, data
        )
        return await run_in_threadpool(
            write, request, body, data, (bid, actor), stored=stored
        )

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

    def original(request: Request, ticket: Ticket) -> tuple[bytes, UUID, UUID]:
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
        content = objects.get(bid, "proofs", bytes(data))
        with engine.begin() as c:
            if store.scope(c, request) != bid or clock() >= datetime.fromisoformat(
                row.entry["expires"]
            ):
                raise HTTPException(410, "Access expired")
            return content, bid, grant(c, bid, ticket.key)

    @app.post("/api/v1/issues/read")
    def read(request: Request, ticket: Ticket, page: int = 1) -> Response:
        data, bid, doc = original(request, ticket)
        content, total = proof.page(data, page)
        with engine.begin() as c:
            if store.scope(c, request) != bid or grant(c, bid, ticket.key) != doc:
                raise HTTPException(410, "Refresh proof")
            return Response(
                content,
                media_type="image/png",
                headers={
                    "Cache-Control": "private, no-store",
                    "X-Proof-Pages": str(total),
                    "X-Content-Type-Options": "nosniff",
                    "Content-Security-Policy": "default-src 'none'; sandbox",
                },
            )

    from twerz.review import recognize

    def grant(c: Connection, bid: UUID, key: UUID) -> UUID:
        row = c.execute(
            text("""select fingerprint,entry->>'expires' as expires from issue_events
            where bid=:b and actor=books_actor() and action='grant' and request_id=:key
            and issued_at + interval '2 minutes' > clock_timestamp()"""),
            {"b": bid, "key": key},
        ).first()
        if not row or clock() >= datetime.fromisoformat(row.expires):
            raise HTTPException(410, "Access expired")
        return UUID(row.fingerprint)

    @app.post("/api/v1/issues/scan-history")
    def scan_history(
        request: Request, ticket: Ticket, response: Response
    ) -> list[ScanReview]:
        response.headers["Cache-Control"] = "private, no-store"
        with engine.begin() as c:
            bid = store.scope(c, request)
            grant(c, bid, ticket.key)
            saved = c.scalar(
                text("select scan_history(:b,:key)"), {"b": bid, "key": ticket.key}
            )
            if saved is None:
                raise HTTPException(410, "Access expired")
            return [ScanReview.model_validate(item) for item in saved]

    @app.post("/api/v1/issues/ocr")
    def ocr(request: Request, ticket: Ticket, response: Response) -> Scan:
        response.headers["Cache-Control"] = "private, no-store"
        from twerz import assistant

        data, bid, doc = original(request, ticket)
        args = {"b": bid, "key": ticket.key, "doc": doc}

        def cached(c: Connection) -> Scan | None:
            old = c.scalar(
                text(
                    "select entry from issue_scans where bid=:b and event=:key and document=:doc"
                ),
                args,
            )
            return Scan.model_validate(old) if old else None

        with engine.begin() as c:
            if store.scope(c, request) != bid or grant(c, bid, ticket.key) != doc:
                raise HTTPException(410, "Refresh proof")
            if old := cached(c):
                return old
            invoice = c.scalar(
                text(
                    "select invoice from issue_events where bid=:b and action='attach' and request_id=:doc"
                ),
                args,
            )
            row = Journal.load(c, bid, for_posting=invoice).rows[invoice]
            version = store.revision(c, bid)

        def current(c: Connection) -> UUID:
            if (
                store.scope(c, request) != bid
                or grant(c, bid, ticket.key) != doc
                or store.revision(c, bid) != version
            ):
                raise HTTPException(409, "Refresh and reopen the proof")
            return bid

        first, count = proof.page(data)
        pages = []
        for n in range(1, count + 1):
            image = first if n == 1 else proof.page(data, n)[0]
            try:
                pages.append(recognize(image).source)
            except HTTPException as exc:
                if exc.status_code != 503 or count == 1:
                    raise
                pages.append("")
        source = "\f".join(pages)
        fields, warnings = document_values(source)
        for f in fields.fields:
            value = f.source.quote.strip()
            if (
                f.field in ("invoice", "buyer")
                and value.casefold()
                != str(row.bill if f.field == "invoice" else row.buyer).casefold()
            ):
                warnings.append(
                    f"Check {f.field} against this invoice before continuing."
                )
            if f.field == "amount":
                try:
                    if Paise.parse(
                        re.sub(r"^(?:INR|₹)\s*", "", value, flags=re.IGNORECASE)
                    ).value != int(row.original):
                        warnings.append(
                            "Total differs from original invoice. Check the source."
                        )
                except ValueError:
                    warnings.append("Unclear amount. Verify manually.")
        result = Scan(source=source, document=fields, warnings=warnings)
        model, mode = assistant.assist(
            request,
            invoice,
            "document",
            str((doc, version)),
            current,
            lambda adapter: adapter.extract_document(source),
            eligible=bool(
                fields.fields
                and not warnings
                and redact(source) == source
                and len(source.encode()) <= 3600
            ),
        )
        result.mode = mode
        if model is not None:
            if model == fields:
                result.document = model
            else:
                result.mode = "manual"
                result.warnings.append(
                    "Extraction differs from the labelled fields. Verify manually."
                )
        with engine.begin() as c:
            current(c)
            if old := cached(c):
                return old
            c.execute(SAVE_SCAN, {**args, "entry": result.model_dump_json()})
        return result
