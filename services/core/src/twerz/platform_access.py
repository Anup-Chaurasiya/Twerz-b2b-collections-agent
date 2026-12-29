"""Independent of business roles. Only a verified platform administrator can change terms."""

from calendar import monthrange
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine, text

from twerz.access import session
from twerz.money import INDIA


class Term(BaseModel):
    bid: UUID
    name: str
    version: int
    kind: str
    until_at: datetime | None
    changed_at: datetime
    actor: UUID | None
    reason: str


class Period(BaseModel):
    bid: UUID
    version: int = Field(ge=1)
    action: Literal["activate", "extend", "approve"]
    months: Literal[1, 3, 6, 12] | None = None
    end_date: date | None = None


class AccessChange(Period):
    request_id: UUID
    reason: str = Field(min_length=1, max_length=180, pattern=r"\S")
    reviewed_day: date | None = None


class Expiry(BaseModel):
    until_at: datetime
    last_active_day: date


class DirectoryEntry(BaseModel):
    bid: UUID
    name: str
    registered_at: datetime
    version: int
    status: Literal["pending", "trial", "active", "expired"]
    until_at: datetime | None
    expiring: bool
    renewal_pending: bool


class Dashboard(BaseModel):
    administrator: UUID
    session_end: datetime
    as_of: datetime
    open_requests: int
    registered: int
    trial: int
    expiring: int
    pending: int
    active: int
    expired: int
    matches: int
    entries: list[DirectoryEntry]


class AuditEntry(BaseModel):
    version: int
    kind: str
    until_at: datetime | None
    changed_at: datetime
    actor: UUID | None
    reason: str
    previous_kind: str | None
    previous_until: datetime | None


class BusinessAccess(DirectoryEntry):
    owner_id: UUID
    owner_address: str
    trial_eligible: bool
    history: list[AuditEntry]


Filter = Literal["all", "pending", "trial", "expiring", "active", "expired"]
Ordering = Literal["newest", "oldest", "name", "expiry"]


DIRECTORY = text("""
    with directory as materialized (select * from platform_directory(null)),
    matches as (
      select bid,name,registered_at,version,status,until_at,expiring,renewal_pending
      from directory
      where (strpos(lower(name),lower(:search))>0
        or (length(:search)>=8 and starts_with(bid::text,lower(:search))))
        and (:status='all' or status=:status or (:status='expiring' and expiring))
    ), page as (
      select * from matches order by
        case when :ordering='name' then lower(name) end,
        case when :ordering='expiry' then until_at end nulls last,
        case when :ordering='newest' then registered_at end desc,
        case when :ordering='oldest' then registered_at end,bid
      limit 30 offset :offset
    )
    select statement_timestamp() as as_of,count(*) as registered,
      count(*) filter(where status='trial') as trial,
      count(*) filter(where expiring) as expiring,
      count(*) filter(where status='pending') as pending,
      count(*) filter(where status='active') as active,
      count(*) filter(where status='expired') as expired,
      (select count(*) from matches) as matches,
      coalesce((select json_agg(page) from page),'[]') as entries
    from directory
""")


def authorize(c: Connection, r: Request, write: bool) -> None:
    if not session(c, r, write).platform:
        raise HTTPException(403, "Platform access required")


def end_time(body: Period, previous: datetime | None, now: datetime) -> datetime:
    base = max(previous or now, now).astimezone(INDIA)
    if body.action == "approve":
        if body.months or body.end_date or previous:
            raise HTTPException(422, "Choose a pending business for a 14-day trial")
        end = base + timedelta(days=14)
    elif body.end_date and not body.months:
        if body.end_date >= date(9999, 12, 31):
            raise HTTPException(422, "Invalid expiry")
        end = datetime.combine(body.end_date + timedelta(days=1), time.min, INDIA)
    elif (
        body.months
        and not body.end_date
        and body.action == "activate"
        and base.year < 9999
    ):
        year, m = divmod(base.year * 12 + base.month - 1 + body.months, 12)
        end = base.replace(
            year=year, month=m + 1, day=min(base.day, monthrange(year, m + 1)[1])
        )
    else:
        raise HTTPException(422, "Choose a valid period")
    if end <= base:
        raise HTTPException(422, "Choose a later end date")
    return end.astimezone(UTC)


def expiry(
    c: Connection,
    body: Period,
    reviewed_day: date | None = None,
    request_id: UUID | None = None,
) -> Expiry:
    previous = c.execute(
        text("select * from platform_basis(:bid,:version,:request_id)"),
        {"bid": body.bid, "version": body.version, "request_id": request_id},
    ).first()
    if not previous:
        raise HTTPException(409, "Refresh access history")
    # The setters still compare the actor, business, expected version, action,
    # reason and period. A replay must not recompute dates using today's clock.
    if previous.granted and (
        (body.months and body.end_date)
        or (body.action == "approve" and (body.months or body.end_date))
    ):
        raise HTTPException(409, "Change does not match the original approval")
    end = previous.granted or end_time(
        body, previous.until_at, c.scalar(text("select clock_timestamp()"))
    )
    last = (end.astimezone(INDIA) - timedelta(microseconds=1)).date()
    if reviewed_day and reviewed_day != last:
        raise HTTPException(409, "Review the new expiry date")
    return Expiry(until_at=end, last_active_day=last)


def routes(app: FastAPI, engine: Engine) -> None:
    @app.get("/api/v1/platform/dashboard")
    def dashboard(
        r: Request,
        search: str = Query("", max_length=120),
        status: Filter = "all",
        ordering: Ordering = "newest",
        offset: int = Query(0, ge=0, le=2147483647),
    ) -> Dashboard:
        with engine.begin() as c:
            authorize(c, r, False)
            info = (
                c.execute(text("select * from platform_overview()")).mappings().first()
            )
            if not info:
                raise HTTPException(403, "Platform access required")
            row = (
                c.execute(
                    DIRECTORY,
                    {
                        "search": search.strip(),
                        "status": status,
                        "ordering": ordering,
                        "offset": offset,
                    },
                )
                .mappings()
                .one()
            )
            return Dashboard(**info, **row)

    @app.get("/api/v1/platform/businesses/{bid}")
    def detail(
        r: Request, bid: UUID, offset: int = Query(0, ge=0, le=2147483647)
    ) -> BusinessAccess:
        with engine.begin() as c:
            authorize(c, r, False)
            row = (
                c.execute(text("select * from platform_directory(:bid)"), {"bid": bid})
                .mappings()
                .first()
            )
            if not row:
                raise HTTPException(404, "Business unavailable")
            history = c.execute(
                text("select * from platform_history(:bid,:offset)"),
                {"bid": bid, "offset": offset},
            ).mappings()
            return BusinessAccess(
                **row, history=[AuditEntry(**item) for item in history]
            )

    @app.post("/api/v1/platform/terms/preview")
    def preview(r: Request, body: Period) -> Expiry:
        with engine.begin() as c:
            authorize(c, r, True)
            current = c.scalar(
                text("select version from platform_directory(:bid)"), {"bid": body.bid}
            )
            if current != body.version:
                raise HTTPException(409, "Refresh access history")
            return expiry(c, body)

    @app.get("/api/v1/platform")
    def businesses(
        r: Request, search: str = "", bid: UUID | None = None, offset: int = 0
    ) -> list[Term]:
        with engine.begin() as c:
            authorize(c, r, False)
            rows = c.execute(
                text("select * from platform_terms(:search,:bid,:offset)"),
                {"search": search.strip()[:120], "bid": bid, "offset": max(0, offset)},
            )
            return [Term(**row) for row in rows.mappings()]

    @app.post("/api/v1/platform/terms")
    def change(r: Request, body: AccessChange) -> None:
        with engine.begin() as c:
            authorize(c, r, True)
            end = expiry(c, body, body.reviewed_day, body.request_id)
            ok = c.scalar(
                text(
                    """select platform_change(:bid,:version,:request_id,:action,:until,:reason,:period)"""
                ),
                {
                    **body.model_dump(),
                    "until": end.until_at,
                    "reason": body.reason.strip(),
                    "period": "14 days"
                    if body.action == "approve"
                    else str(body.months or body.end_date),
                },
            )
            if not ok:
                raise HTTPException(409, "Access changed. Refresh and review.")
