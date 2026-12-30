"""Owner-driven, local-only Tally snapshots through the audited books service."""

from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import Event, Lock, Thread
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from twerz import book_store as store
from twerz import imports, tally_source
from twerz.access import COOKIE
from twerz.books import Bill, Preview, compare
from twerz.identity import digest
from twerz.ledger import Clock
from twerz.money import business_day
from twerz.tally import TallyStatus, owner
from twerz.tally_source import COMPANIES, Export, Revision, Source, SourceBill

PAGE = 2
CODEC = TypeAdapter(list[SourceBill])


class ReadSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business: UUID
    device: int = Field(ge=1, le=2**53 - 1)
    revision: Revision
    request_id: UUID
    schedule: bool = False


class ConfirmSnapshot(imports.Confirmation):
    model_config = ConfigDict(extra="forbid")
    business: UUID
    device: int = Field(ge=1, le=2**53 - 1)
    batch: UUID
    link_csv: bool


class TallyConflict(BaseModel):
    buyer: str
    bill: str
    reason: str


class TallyPreview(Preview):
    device: int
    source: Source
    revision: Revision
    observed: datetime
    source_hash: str
    pages: int
    references: list[SourceBill]
    cancelled: list[UUID]
    conflicts: list[TallyConflict]
    csv_overlap: list[UUID]


def bound(
    c: Connection, r: Request | str, bid: UUID, device: int, now: datetime
) -> Source:
    if isinstance(r, str):
        # Only the process-local scheduler supplies a session digest.
        row = c.execute(
            text("select * from today_access(:sid,'local-fixture')"), {"sid": r}
        ).first()
        if not row or row.business != bid or row.membership != "owner":
            raise HTTPException(403, "Refresh access expired")
        c.execute(
            text("select pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": f"books/{bid}"},
        )
    elif store.scope(c, r) != bid:
        raise HTTPException(403, "Access denied")
    source = c.scalar(
        text("select tally_bound(:bid,:device,:now)"),
        {"bid": bid, "device": device, "now": now},
    )
    if source not in ("fixture-a", "fixture-b"):
        raise HTTPException(403, "Check owner access and device contact")
    return "fixture-a" if source == "fixture-a" else "fixture-b"


def fresh(c: Connection, bid: UUID, export: Export, now: datetime) -> None:
    latest = c.execute(
        text("select * from tally_checkpoint(:bid,:source)"),
        {"bid": bid, "source": export.source},
    ).first()
    if latest and (
        latest.revision > export.revision
        or (
            latest.revision == export.revision
            and latest.source_hash != digest(export.model_dump_json())
        )
    ):
        raise HTTPException(
            409, "Source rewound or restored. Rescan the current company"
        )
    observed = c.scalar(
        text("""select max((preview->>'observed')::timestamptz)
        from import_batches where bid=:bid and layout='tally-v1' and preview->>'source'=:source"""),
        {"bid": bid, "source": export.source},
    )
    if observed and export.observed < observed:
        raise HTTPException(409, "Source time rewound")
    cutoff = c.scalar(
        text("""select max(b.as_of) from import_batches b join import_actions a
        on (a.bid,a.batch)=(b.bid,b.id) where b.bid=:bid and b.company=:company
        and a.action='commit'"""),
        {"bid": bid, "company": COMPANIES[export.source]},
    )
    if export.observed > now or (cutoff and cutoff > business_day(export.observed)):
        raise HTTPException(409, "Choose a current snapshot")


def stage(
    c: Connection, cmd: ReadSnapshot, export: Export, part: int, now: datetime
) -> None:
    rows = export.rows[part * PAGE : (part + 1) * PAGE]
    payload = CODEC.dump_json(list(rows)).decode()
    params = {
        "bid": cmd.business,
        "device": cmd.device,
        "source": export.source,
        "rev": cmd.revision,
        "part": part,
        "hash": digest(export.model_dump_json()),
        "checksum": digest(payload),
        "data": payload,
        "now": now,
    }
    previous = c.execute(
        text("""select source_hash,checksum,payload from tally_pages
        where bid=:bid and device=:device and revision=:rev and part=:part"""),
        params,
    ).first()
    if previous:
        if tuple(previous) != (params["hash"], params["checksum"], payload):
            raise HTTPException(409, "Source changed during staging")
        return
    c.execute(
        text("""insert into tally_pages(bid,device,source,revision,part,source_hash,checksum,payload,staged_at)
        values(:bid,:device,:source,:rev,:part,:hash,:checksum,:data,:now)"""),
        params,
    )


def verified(c: Connection, bid: UUID, device: int, export: Export) -> list[SourceBill]:
    parts = c.execute(
        text("""select part,source_hash,checksum,payload from tally_pages
        where bid=:bid and device=:device and source=:source and revision=:rev order by part"""),
        {"bid": bid, "device": device, "source": export.source, "rev": export.revision},
    )
    rows: list[SourceBill] = []
    expected = digest(export.model_dump_json())
    for index, page in enumerate(parts):
        if (
            page.part != index
            or page.source_hash != expected
            or digest(page.payload) != page.checksum
        ):
            raise HTTPException(409, "Refresh incomplete snapshot")
        rows.extend(CODEC.validate_json(page.payload))
    if tuple(rows) != export.rows:
        raise HTTPException(409, "Snapshot changed. Refresh before continuing")
    return rows


def load(c: Connection, bid: UUID, batch: UUID) -> TallyPreview:
    raw = c.scalar(
        text("""select preview from import_batches where bid=:bid and id=:batch
        and layout='tally-v1'"""),
        {"bid": bid, "batch": batch},
    )
    if raw is None:
        raise HTTPException(404, "Preview unavailable")
    return TallyPreview.model_validate(raw)


def build(c: Connection, cmd: ReadSnapshot, export: Export) -> TallyPreview:
    bid = cmd.business
    company = COMPANIES[export.source]
    day = business_day(export.observed)
    records = verified(c, bid, cmd.device, export)
    existing = store.balances(c, bid, company, day)
    # Preserve identity across a missing export. Keep one copy per mock revision
    # even when the owner confirms the same snapshot more than once.
    previous = c.scalars(
        text("""select distinct on (b.preview->>'revision') b.preview from import_batches b join import_actions a
        on (b.bid,b.id)=(a.bid,a.batch) where b.bid=:bid and b.layout='tally-v1'
        and b.company=:company and a.action='commit'
        order by b.preview->>'revision',a.version desc"""),
        {"bid": bid, "company": company},
    )
    old = [x for raw in previous for x in TallyPreview.model_validate(raw).references]
    by_voucher = {(x.fy, x.voucher): x for x in old}
    by_bill = {(x.ledger, x.fy, x.reference): x.voucher for x in old}
    vouchers = Counter((x.fy, x.voucher) for x in records)
    keys = Counter((x.ledger, x.fy, x.reference) for x in records)
    incoming: list[tuple[int, Bill]] = []
    conflicts: list[TallyConflict] = []
    cancelled: list[UUID] = []
    ambiguous = set()
    for line, x in enumerate(records, 1):
        key = (x.ledger, x.fy, x.reference)
        try:
            bill = x.map_bill(company, day.isoformat())
            if vouchers[x.fy, x.voucher] > 1:
                raise ValueError("Split voucher")
            if keys[key] > 1 or by_bill.get(key, x.voucher) != x.voucher:
                raise ValueError("Ambiguous bill reference")
            prior = by_voucher.get((x.fy, x.voucher))
            if prior and (
                prior.ledger != x.ledger
                or prior.reference != x.reference
                or x.alteration < prior.alteration
                or (prior.alteration == x.alteration and prior != x)
            ):
                raise ValueError("Source identity or alteration changed")
            if x.cancelled:
                if key not in existing:
                    raise ValueError("Cancellation without an opening")
                cancelled.append(existing[key][0])
            else:
                incoming.append((line, bill))
        except ValueError as err:
            ambiguous.add(key)
            conflicts.append(
                TallyConflict(
                    buyer=x.ledger or "Unknown",
                    bill=x.reference or "Unknown",
                    reason=str(err),
                )
            )
    rows, total, tracked = compare(incoming, existing)
    # An ambiguous source reference cannot establish that an invoice vanished.
    rows = [r for r in rows if r.facts.key not in ambiguous]
    csv_ids = set(
        c.scalars(
            text("""select s.invoice from invoice_snapshots s join import_batches b
        on (b.bid,b.id)=(s.bid,s.batch) where s.bid=:bid and b.company=:company
        and b.layout<>'tally-v1' and s.version=1"""),
            {"bid": bid, "company": company},
        )
    )
    return TallyPreview(
        id=uuid4(),
        company=company,
        as_of=day,
        version=store.revision(c, bid),
        preview_hash="",
        rows=rows,
        file_total=total,
        tracked_total=tracked,
        device=cmd.device,
        source=export.source,
        revision=cmd.revision,
        observed=export.observed,
        source_hash=digest(export.model_dump_json()),
        pages=(len(records) + PAGE - 1) // PAGE,
        references=records,
        cancelled=cancelled,
        conflicts=conflicts,
        csv_overlap=[r.invoice for r in rows if r.invoice in csv_ids],
    )


def scan(
    engine: Engine, clock: Clock, r: Request | str, cmd: ReadSnapshot
) -> tuple[TallyPreview, bool]:
    fp = digest("tally-preview/" + cmd.model_dump_json(exclude_defaults=True))
    bid = cmd.business
    with engine.begin() as c:
        source = bound(c, r, bid, cmd.device, clock())
        prior = store.replay(c, bid, cmd.request_id, fp)
        if prior:
            return load(c, bid, prior), False
    # Read the immutable mock outside transactions. Each page is its own checkpoint.
    export = tally_source.snapshot(source, cmd.revision)
    if (
        export.source != source
        or export.revision != cmd.revision
        or not 0 < len(export.rows) <= 50 * PAGE
    ):
        raise HTTPException(409, "Invalid source snapshot")
    for part in range((len(export.rows) + PAGE - 1) // PAGE):
        with engine.begin() as c:
            now = clock()
            if bound(c, r, bid, cmd.device, now) != source:
                raise HTTPException(403, "Pairing changed")
            fresh(c, bid, export, now)
            stage(c, cmd, export, part, now)
    with engine.begin() as c:
        now = clock()
        if bound(c, r, bid, cmd.device, now) != source:
            raise HTTPException(403, "Pairing changed")
        fresh(c, bid, export, now)
        prior = store.replay(c, bid, cmd.request_id, fp)
        if prior:
            return load(c, bid, prior), False
        p = build(c, cmd, export)
        imports.save_preview(
            c, bid, p, cmd.request_id, fp, p.source_hash, "tally-v1", [], now
        )
        return p, True


@dataclass
class Job:
    sid: str
    generation: UUID
    cmd: ReadSnapshot
    due: datetime
    failures: int = 0


class Pause(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business: UUID
    generation: UUID


class Refresh:
    """One local fixture API process. Never persist a cookie or resume on restart."""

    def __init__(self, engine: Engine, clock: Clock) -> None:
        self.engine = engine
        self.clock = clock
        self.jobs: dict[UUID, Job] = {}
        self.stopped: dict[UUID, tuple[int, str]] = {}
        self.lock = Lock()

    @asynccontextmanager
    async def lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        stop = Event()

        def run() -> None:
            while not stop.wait(0.5):
                self.tick()

        thread = Thread(target=run, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()
            self.jobs.clear()

    def describe(self, bid: UUID, view: TallyStatus) -> None:
        with self.lock:
            job = self.jobs.get(bid)
            if job and job.cmd.device == view.version and view.health == "online":
                view.refresh_id = job.generation
                view.next_refresh = job.due
                view.retrying = bool(job.failures)
            elif bid in self.stopped and self.stopped[bid][0] == view.version:
                view.refresh_notice = self.stopped[bid][1]

    def finish(
        self, cmd: ReadSnapshot, sid: str, report: TallyPreview, generation: UUID
    ) -> None:
        bid = cmd.business
        self.jobs.pop(bid, None)
        self.stopped.pop(bid, None)
        if (
            report.conflicts
            or report.cancelled
            or not report.rows
            or any(row.status != "unchanged" for row in report.rows)
        ):
            self.stopped[bid] = (
                cmd.device,
                "Changes found. Run a full rescan to review.",
            )
        else:
            self.jobs[bid] = Job(
                sid,
                generation,
                cmd.model_copy(update={"request_id": uuid4(), "schedule": False}),
                self.clock() + timedelta(minutes=1),
            )

    def tick(self) -> None:
        with self.lock:
            for bid, job in list(self.jobs.items()):
                if job.due > self.clock():
                    continue
                try:
                    report, _ = scan(self.engine, self.clock, job.sid, job.cmd)
                    self.finish(job.cmd, job.sid, report, job.generation)
                    continue
                except (OSError, SQLAlchemyError):
                    if job.failures < 3:
                        job.due = self.clock() + timedelta(seconds=5 * 2**job.failures)
                        job.failures += 1
                        continue
                except Exception:  # noqa: BLE001 - isolate failed jobs without logging payloads
                    self.stopped[bid] = (
                        job.cmd.device,
                        "Refresh stopped. Check access and device contact, then run a full rescan.",
                    )
                    del self.jobs[bid]
                    continue
                del self.jobs[bid]
                self.stopped[bid] = (
                    job.cmd.device,
                    "Refresh unavailable after three retries. Run a full rescan.",
                )


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    refresh: Refresh = app.state.refresh

    @app.post("/api/v1/tally/pause")
    def pause(r: Request, cmd: Pause) -> None:
        with refresh.lock, engine.begin() as c:
            if owner(c, r, True) != cmd.business:
                raise HTTPException(403, "Access denied")
            job = refresh.jobs.get(cmd.business)
            if job and job.generation != cmd.generation:
                raise HTTPException(409, "Refresh changed")
            refresh.jobs.pop(cmd.business, None)

    @app.post("/api/v1/tally/preview")
    def preview(r: Request, cmd: ReadSnapshot) -> TallyPreview:
        if not cmd.schedule:
            return scan(engine, clock, r, cmd)[0]
        with refresh.lock:
            report, created = scan(engine, clock, r, cmd)
            if created:
                refresh.finish(cmd, digest(r.cookies[COOKIE]), report, cmd.request_id)
            return report

    @app.post("/api/v1/tally/confirm")
    def confirm(r: Request, cmd: ConfirmSnapshot) -> Preview:
        bid = cmd.business
        fp = digest("tally-confirm/" + cmd.model_dump_json())
        with engine.begin() as c:
            source = bound(c, r, bid, cmd.device, clock())
            p = load(c, bid, cmd.batch)
            if p.source != source or p.device != cmd.device:
                raise HTTPException(409, "Pairing changed")
            if store.replay(c, bid, cmd.request_id, fp):
                return store.load(c, bid, cmd.batch, True)
        export = tally_source.snapshot(source, p.revision)
        with engine.begin() as c:
            now = clock()
            if bound(c, r, bid, cmd.device, now) != source:
                raise HTTPException(403, "Pairing changed")
            if store.replay(c, bid, cmd.request_id, fp):
                return store.load(c, bid, cmd.batch, True)
            fresh(c, bid, export, now)
            if (
                p.conflicts
                or (p.csv_overlap and not cmd.link_csv)
                or p.source_hash != digest(export.model_dump_json())
            ):
                raise HTTPException(409, "Resolve conflicts or refresh snapshot")
            verified(c, bid, cmd.device, export)
            return imports.apply_preview(c, bid, p, cmd, fp, now)
