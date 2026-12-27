"""Owner-only queue health, daily totals and audited recovery."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine, text

from twerz.access import session
from twerz.ledger import Clock
from twerz.money import business_day


class DailySummary(BaseModel):
    day: date
    outstanding: str
    reviews: int
    missed: int
    updated: datetime
    actions: dict[str, int]


class WorkerStatus(BaseModel):
    business: UUID
    version: UUID
    paused: bool
    lag_seconds: int
    attempts: int
    expires: datetime | None
    dead_at: datetime | None
    error_code: str | None
    due_at: datetime
    summary: DailySummary | None


class WorkControl(BaseModel, extra="forbid", str_strip_whitespace=True):
    request_id: UUID
    version: UUID
    action: Literal["pause", "resume", "redrive"]
    reason: str = Field(min_length=1, max_length=240, pattern=r"^[^\x00]+$")


def owner(c: Connection, request: Request, write: bool) -> UUID:
    bid = session(c, request, write).selected
    if (
        not bid
        or c.scalar(text("select current_role_for(:bid)"), {"bid": bid}) != "owner"
    ):
        raise HTTPException(403, "Access denied")
    return bid


def status(c: Connection, bid: UUID, day: date) -> WorkerStatus:
    params = {"bid": bid, "day": day}
    row = (
        c.execute(
            text("""
        select q.bid as business,q.version,q.paused,q.due_at,q.attempts,q.expires,q.error_code,q.dead_at,
          greatest(0,floor(extract(epoch from statement_timestamp()-coalesce(q.dirty_since,q.due_at))))::bigint
            as lag_seconds,
          case when d.day is not null then jsonb_build_object(
            'day',d.day,'outstanding',d.outstanding::text,'reviews',d.reviews,
            'missed',d.missed,'updated',d.updated,'actions',d.actions) end as summary
        from work_queue q left join owner_days d
          on d.bid=q.bid and d.day=:day and q.dirty_since is null
        where q.bid=:bid
    """),
            params,
        )
        .mappings()
        .one()
    )
    return WorkerStatus.model_validate(row)


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    @app.get("/api/v1/worker")
    def read(request: Request) -> WorkerStatus:
        with engine.begin() as c:
            return status(c, owner(c, request, False), business_day(clock()))

    @app.post("/api/v1/worker")
    def control(request: Request, body: WorkControl) -> WorkerStatus:
        with engine.begin() as c:
            bid = owner(c, request, True)
            if not c.scalar(
                text("""
                select control_work(:bid,:request_id,:version,:action,:reason)
            """),
                {"bid": bid, **body.model_dump()},
            ):
                raise HTTPException(409, "Queue changed. Refresh before continuing.")
            return status(c, bid, business_day(clock()))
