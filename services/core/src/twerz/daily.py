"""Read-only TallyPrime device intake. Owner review uses the normal books transaction."""

import re
from datetime import date, datetime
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


class Report(Device):
    day: date
    watermark: int = Field(ge=1, lt=2**63)
    bills: list[SourceBill] = Field(min_length=1, max_length=1000)

    def validate_rows(self, company: str) -> list[tuple[int, Bill]]:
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
            ):
                raise ValueError("Invalid bill identity")
            keys.add(bill.key)
            vouchers.add(x.voucher)
            incoming.append((n, bill))
        return incoming


class DailyState(BaseModel):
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


def state(c: Connection, bid: UUID) -> DailyState:
    row = (
        c.execute(
            text("""select generation,guid,company,expires,received,revoked,
        (select day from daily_reports r where r.bid=d.bid and r.generation=d.generation and reviewed is null and day=(select max(day) from daily_reports where bid=d.bid)) pending
        from daily_devices d where bid=:bid"""),
            {"bid": bid},
        )
        .mappings()
        .first()
    )
    return DailyState.model_validate(row) if row else DailyState()


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    @app.get(URL)
    def status(r: Request, business: UUID) -> DailyState:
        with engine.begin() as c:
            scope(c, r, business, False)
            return state(c, business)

    @app.post(URL)
    def change(r: Request, cmd: DailyControl) -> DailyState:
        if not ID.fullmatch(cmd.company) or cmd.company.strip() != cmd.company:
            raise HTTPException(422, "Check the company reference")
        with engine.begin() as c:
            scope(c, r, cmd.business)
            code = None if cmd.revoke else token()
            if not c.scalar(
                text(
                    "select daily_control(:business,:expected,:request_id,:guid,:company,:proof,:now)"
                ),
                {
                    **cmd.model_dump(),
                    "proof": digest(code) if code else None,
                    "now": clock(),
                },
            ):
                raise HTTPException(409, "Refresh device status")
            view = state(c, cmd.business)
            view.code = code
            return view

    @app.post(URL + "/device")
    async def receive(r: Request) -> dict[str, bool]:
        match = re.fullmatch(
            r"Bearer ([A-Za-z0-9_-]{43})", r.headers.get("authorization", "")
        )
        if not match or "cookie" in r.headers or "origin" in r.headers:
            raise HTTPException(403, "Device unavailable")
        # Never reflect a validation error containing the device's payload.
        try:
            raw = await r.body()
            if len(raw) > 1048576:
                raise ValueError
            msg: Pair | Report
            try:
                msg = Pair.model_validate_json(raw, strict=True)
            except ValidationError:
                msg = Report.model_validate_json(raw, strict=True)
                msg.validate_rows("Source")
        except (ValueError, OverflowError):
            raise HTTPException(422, "Invalid snapshot") from None
        with engine.begin() as c:
            ok = c.scalar(
                text("""select daily_receive(:proof,:generation,:guid,:replacement,:day,:mark,
                cast(:rows as jsonb)->'bills',:fp,:now)"""),
                {
                    "proof": digest(match[1]),
                    "generation": msg.generation,
                    "guid": msg.guid,
                    "replacement": msg.replacement if isinstance(msg, Pair) else None,
                    "day": msg.day if isinstance(msg, Report) else None,
                    "mark": msg.watermark if isinstance(msg, Report) else None,
                    "rows": msg.model_dump_json(include={"bills"})
                    if isinstance(msg, Report)
                    else None,
                    "fp": digest(msg.model_dump_json()),
                    "now": clock(),
                },
            )
            if not ok:
                raise HTTPException(403, "Device or snapshot unavailable")
        return {"accepted": True}

    @app.post(URL + "/preview")
    def preview(r: Request, cmd: DailyReview) -> Preview:
        bid = cmd.business
        with engine.begin() as c:
            scope(c, r, bid)
            view = state(c, bid)
            now = clock()
            if (
                not view.company
                or view.revoked
                or view.generation != cmd.generation
                or view.pending != cmd.day
                or business_day(now) != cmd.day
            ):
                raise HTTPException(409, "Refresh the daily snapshot")
            row = c.execute(
                text("""select payload,watermark,fingerprint from daily_reports
                where bid=:business and generation=:generation and day=:day and reviewed is null"""),
                cmd.model_dump(),
            ).one()
            fp = digest("daily/" + cmd.model_dump_json())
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
            p = Preview(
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
