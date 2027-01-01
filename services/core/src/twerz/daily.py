"""Read-only TallyPrime device intake. Owner review uses the normal books transaction."""

import hashlib
import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Connection, Engine, text

from twerz import book_store as store
from twerz import imports
from twerz.books import ID, Bill, Preview, compare
from twerz.identity import digest, token
from twerz.ledger import Clock
from twerz.money import business_day
from twerz.tally_source import SourceBill

URL = "/api/v1/daily"
GUID = r"^[A-Za-z0-9-]{8,80}$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class DailyControl(Strict):
    business: UUID
    expected: UUID | None
    request_id: UUID
    guid: str = Field(pattern=GUID)
    company: str = Field(min_length=1, max_length=80)
    revoke: bool


class Device(Strict):
    generation: UUID
    guid: str = Field(pattern=GUID)


class Pair(Device):
    replacement: str = Field(pattern="^[0-9a-f]{64}$")


class Pulse(Device):
    pulse: Literal[True]
    problem: Literal["offline", "invalid", "company", "unsupported"] | None = None


class Rescan(Strict):
    business: UUID
    generation: UUID
    request_id: UUID


class Report(Device):
    scan: UUID | None = None
    observed: datetime | None = None
    books_from: date | None = None
    cancellations: dict[str, int] = Field(default_factory=dict, max_length=1000)
    day: date
    watermark: int = Field(ge=1, lt=2**63)
    bills: list[SourceBill] = Field(max_length=1000)

    def validate_rows(self, company: str) -> list[tuple[int, Bill]]:
        if (
            (not self.bills and not self.cancellations)
            or (self.observed and business_day(self.observed) != self.day)
            or any(
                not re.fullmatch(GUID, k) or not 1 <= v <= self.watermark
                for k, v in self.cancellations.items()
            )
        ):
            raise ValueError("Invalid observation")
        incoming = []
        keys = set()
        vouchers = set()
        for n, x in enumerate(self.bills, 1):
            bill = x.map_bill(company, self.day.isoformat())
            if (
                bill.key in keys
                or x.voucher in vouchers
                or not re.fullmatch(GUID, x.voucher)
                or x.alteration > self.watermark
                or x.cancelled
                or x.voucher in self.cancellations
                or (self.books_from and bill.issued < self.books_from)
            ):
                raise ValueError("Invalid bill identity")
            keys.add(bill.key)
            vouchers.add(x.voucher)
            incoming.append((n, bill))
        return incoming


class DailyState(BaseModel):
    contact: datetime | None = None
    trusted: date | None = None
    problem: str | None = None
    rescan: UUID | None = None
    today: date
    offline: bool = False
    mapped: bool = False
    observed: datetime | None = None
    last_review: UUID | None = None
    drift: bool = False
    generation: UUID | None = None
    guid: str | None = None
    company: str | None = None
    expires: datetime | None = None
    received: datetime | None = None
    revoked: bool = False
    pending: date | None = None
    code: str | None = None


class DailyReview(Strict):
    business: UUID
    generation: UUID
    day: date
    request_id: UUID


def scope(c: Connection, r: Request, bid: UUID, write: bool = True) -> None:
    if (
        store.scope(c, r, write) != bid
        or c.scalar(text("select current_role_for(:b)"), {"b": bid}) != "owner"
    ):
        raise HTTPException(403, "Owner access required")


def state(c: Connection, bid: UUID, now: datetime) -> DailyState:
    row = (
        c.execute(
            text("""
    select d.generation,d.guid,company,expires,received,revoked,contact,rescan,problem,
      r.seq is not null mapped, coalesce(contact<:now - interval '15 minutes',true) as offline,
      case when r.generation=d.generation and r.reviewed is null then r.day end pending,r.observed,
      history.trusted,history.last_review,coalesce(history.drift,false) drift
    from daily_devices d
    left join lateral (select * from daily_reports where bid=d.bid order by day desc,seq desc limit 1) r on true
    left join lateral (
        select max(day) filter(where not flagged) over () trusted,reviewed last_review,flagged drift from (
          select day,seq,reviewed,exists(select from source_rows where bid=d.bid and batch=reviewed
            and status in ('missing','difference')) flagged
          from daily_reports where bid=d.bid and reviewed is not null
        ) h order by day desc,seq desc limit 1
    ) history on true where d.bid=:bid
    """),
            {"bid": bid, "now": now},
        )
        .mappings()
        .first()
    )
    return DailyState(today=business_day(now), **dict(row or {}))


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    @app.get(URL)
    def status(r: Request, business: UUID) -> DailyState:
        with engine.begin() as c:
            scope(c, r, business, False)
            return state(c, business, clock())

    @app.post(URL)
    def change(r: Request, cmd: DailyControl) -> DailyState:
        if not ID.fullmatch(cmd.company) or cmd.company.strip() != cmd.company:
            raise HTTPException(422, "Check the company reference")
        with engine.begin() as c:
            scope(c, r, cmd.business)
            code = None if cmd.revoke else token()
            if not c.scalar(
                text(
                    "select daily_configure(:business,:expected,:request_id,:guid,:company,:proof,:now)"
                ),
                {
                    **cmd.model_dump(),
                    "proof": digest(code) if code else None,
                    "now": clock(),
                },
            ):
                raise HTTPException(409, "Refresh device status")
            view = state(c, cmd.business, clock())
            view.code = code
            return view

    @app.post(URL + "/rescan")
    def rescan(r: Request, cmd: Rescan) -> DailyState:
        with engine.begin() as c:
            scope(c, r, cmd.business)
            if not c.scalar(
                text("select daily_rescan(:business,:generation,:request_id,:now)"),
                {**cmd.model_dump(), "now": clock()},
            ):
                raise HTTPException(409, "Refresh device status")
            return state(c, cmd.business, clock())

    @app.post(URL + "/device")
    async def receive(r: Request) -> dict[str, bool | str | None]:
        match = re.fullmatch(
            r"Bearer ([A-Za-z0-9_-]{43})", r.headers.get("authorization", "")
        )
        if not match or "cookie" in r.headers or "origin" in r.headers:
            raise HTTPException(403, "Device unavailable")
        try:
            raw = bytearray()
            async for part in r.stream():
                if len(raw) + len(part) > 1048576:
                    raise ValueError
                raw.extend(part)
            if len(raw) != int(r.headers["content-length"]):
                raise ValueError
            checksum = r.headers.get("x-snapshot-sha256")
            if (
                checksum is not None or r.app.state.deployed
            ) and checksum != hashlib.sha256(raw).hexdigest():
                raise ValueError
            msg: Pair | Report | Pulse
            try:
                msg = Pulse.model_validate_json(raw, strict=True)
            except ValidationError:
                try:
                    msg = Pair.model_validate_json(raw, strict=True)
                except ValidationError:
                    msg = Report.model_validate_json(raw, strict=True)
                    if r.app.state.deployed and (
                        not msg.observed
                        or not msg.books_from
                        or any(not re.fullmatch(GUID, b.ledger) for b in msg.bills)
                    ):
                        raise ValueError
                    msg.validate_rows("Source")
        except (ValueError, OverflowError):
            raise HTTPException(422, "Invalid snapshot") from None
        data = msg.model_dump_json()
        with engine.begin() as c:
            result = c.scalar(
                text(
                    "select daily_sync(:proof,:generation,:guid,cast(:data as jsonb),:fp,:now)"
                ),
                {
                    "proof": digest(match[1]),
                    "generation": msg.generation,
                    "guid": msg.guid,
                    "data": data,
                    "fp": digest(data),
                    "now": clock(),
                },
            )
        if result == "drift":
            raise HTTPException(412, "Check source history")
        if result == "refresh":
            raise HTTPException(409, "Rescan required")
        if not result:
            raise HTTPException(403, "Device or snapshot unavailable")
        if isinstance(msg, Pulse):
            return {"scan": None if result == "idle" else str(result)}
        return {"accepted": True}

    @app.post(URL + "/preview")
    def preview(r: Request, cmd: DailyReview) -> Preview:
        bid = cmd.business
        with engine.begin() as c:
            scope(c, r, bid)
            view = state(c, bid, clock())
            now = clock()
            if (
                not view.company
                or view.revoked
                or view.rescan
                or view.problem
                or view.generation != cmd.generation
                or view.pending != cmd.day
                or business_day(now) != cmd.day
            ):
                raise HTTPException(409, "Refresh the daily snapshot")
            row = c.execute(
                text("""select payload,watermark,fingerprint,cancellations from daily_reports
                where bid=:business and generation=:generation and day=:day and reviewed is null order by seq desc limit 1"""),
                cmd.model_dump(),
            ).one()
            fp = digest("daily/" + cmd.model_dump_json() + row.fingerprint)
            prior = store.replay(c, bid, cmd.request_id, fp)
            if prior:
                return store.load(c, bid, prior)
            report = Report.model_validate(
                {
                    "guid": view.guid,
                    "generation": cmd.generation,
                    "day": cmd.day,
                    "watermark": row.watermark,
                    "bills": row.payload,
                    "cancellations": row.cancellations,
                }
            )
            if c.scalar(
                text("""select exists(select from import_batches b join import_actions a
                on (a.bid,a.batch)=(b.bid,b.id) where b.bid=:bid and b.company=:company
                and a.action='commit' and b.as_of>:day)"""),
                {"bid": bid, "company": view.company, "day": cmd.day},
            ):
                raise HTTPException(409, "Snapshot predates confirmed books")
            lines, total, tracked = compare(
                report.validate_rows(view.company),
                store.balances(c, bid, view.company, cmd.day),
            )
            if not lines:
                raise HTTPException(409, "No bills to reconcile")
            csv_ids = set(
                c.scalars(
                    text("""select s.invoice from invoice_snapshots s join import_batches b
                on (b.bid,b.id)=(s.bid,s.batch) where s.bid=:bid and b.company=:company
                and b.layout not in ('daily-xml-v1','tally-v1') and s.version=1"""),
                    {"bid": bid, "company": view.company},
                )
            )
            cancelled = set()
            if row.cancellations:
                cancelled = {
                    tuple(record)
                    for record in c.execute(
                        text("""
                select distinct x->>'ledger', (x->>'fy')::int,x->>'reference'
                from daily_reports r cross join lateral jsonb_array_elements(r.payload) x
                where r.bid=:bid and x->>'voucher'=any(:ids)
                """),
                        {"bid": bid, "ids": list(row.cancellations)},
                    )
                }
            p = Preview(
                source="daily-xml-v1",
                cancelled=[
                    line.invoice
                    for line in lines
                    if line.status == "missing" and line.facts.key in cancelled
                ],
                csv_matches=[line.invoice for line in lines if line.invoice in csv_ids],
                id=uuid4(),
                company=view.company,
                as_of=cmd.day,
                version=store.revision(c, bid),
                preview_hash="",
                rows=lines,
                file_total=total,
                tracked_total=tracked,
            )
            imports.save_preview(
                c, bid, p, cmd.request_id, fp, row.fingerprint, "daily-xml-v1", [], now
            )
            return p
