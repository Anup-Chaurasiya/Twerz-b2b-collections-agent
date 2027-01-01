"""Private owner requests and a separate platform review queue."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine, text

from twerz.access import session
from twerz.platform_access import Period, authorize, expiry


class OwnerRequest(BaseModel):
    bid: UUID
    ticket: UUID
    category: Literal["renewal", "support"]
    message: str = Field(min_length=1, max_length=1000, pattern=r"\S")


class PlanChange(BaseModel):
    bid: UUID
    ticket: UUID
    request_id: UUID
    action: Literal["order", "settle", "refund", "cancel"]
    paise: int = Field(strict=True, ge=0, le=149900)
    reference: str | None = Field(None, pattern=r"^[A-Z0-9_-]{6,80}$")
    version: int = Field(ge=0)
    access_version: int | None = Field(None, ge=1)
    message: str = Field(min_length=1, max_length=1000, pattern=r"\S")


class PlanStatus(BaseModel):
    plan_version: int
    refunded: int
    cancelled: bool
    starts: datetime | None
    ends: datetime | None


class QueueItem(OwnerRequest):
    plan: PlanStatus | None = None
    name: str
    opened: datetime
    decision: str | None
    reply: str | None
    answered: datetime | None
    version: int
    until_at: datetime | None


class Answer(BaseModel):
    bid: UUID
    ticket: UUID
    request_id: UUID
    decision: Literal["approved", "declined", "resolved"]
    reply: str = Field(min_length=1, max_length=1000, pattern=r"\S")
    version: int = Field(ge=1)
    months: Literal[1, 3, 6, 12] | None = None
    end_date: date | None = None
    reviewed_day: date | None = None


def owner(c: Connection, r: Request, bid: UUID, write: bool) -> None:
    p = session(c, r, write)
    if p.selected != bid or not any(
        b.bid == bid and b.role == "owner" and b.access_status != "existing"
        for b in p.choices
    ):
        raise HTTPException(403, "Select a business you own")


def items(c: Connection, bid: UUID | None, offset: int) -> list[QueueItem]:
    rows = c.execute(
        text(
            "select r.*,to_jsonb(p) plan from access_requests(:bid,:offset) r left join lateral plan_status(r.bid,r.ticket) p on true"
        ),
        {"bid": bid, "offset": offset},
    )
    return [QueueItem(**row) for row in rows.mappings()]


def routes(app: FastAPI, engine: Engine) -> None:
    @app.post("/api/v1/billing")
    def billing(r: Request, body: PlanChange) -> None:
        with engine.begin() as c:
            if body.action in ("order", "cancel"):
                owner(c, r, body.bid, True)
            else:
                authorize(c, r, True)
            if not c.scalar(
                text("""select plan_change(:bid,:ticket,:request_id,:action,:paise,
                    :reference,:version,:access_version,:message)"""),
                body.model_dump(),
            ):
                raise HTTPException(
                    409,
                    "Check payment reference, amount and current request before retrying.",
                )

    @app.get("/api/v1/requests")
    def mine(r: Request, bid: UUID, offset: int = Query(0, ge=0)) -> list[QueueItem]:
        with engine.begin() as c:
            owner(c, r, bid, False)
            return items(c, bid, offset)

    @app.post("/api/v1/requests")
    def submit(r: Request, body: OwnerRequest) -> None:
        with engine.begin() as c:
            owner(c, r, body.bid, True)
            if not c.scalar(
                text("select submit_request(:bid,:ticket,:category,:message)"),
                body.model_dump(),
            ):
                raise HTTPException(409, "Check existing requests before retrying")

    @app.get("/api/v1/platform/requests")
    def queue(
        r: Request,
        offset: int = Query(0, ge=0, le=2147483647),
        business: UUID | None = None,
        state: Literal["all", "open", "closed", "renewal", "support"] = "all",
    ) -> list[QueueItem]:
        with engine.begin() as c:
            authorize(c, r, False)
            rows = c.execute(
                text(
                    "select r.*,to_jsonb(p) plan from platform_queue(:bid,:state,:offset) r left join lateral plan_status(r.bid,r.ticket) p on true"
                ),
                {"bid": business, "state": state, "offset": offset},
            )
            return [QueueItem(**row) for row in rows.mappings()]

    @app.post("/api/v1/platform/requests")
    def answer(r: Request, body: Answer) -> None:
        with engine.begin() as c:
            authorize(c, r, True)
            finish = None
            if (body.decision == "approved") != bool(body.months or body.end_date):
                raise HTTPException(422, "Choose a period only for approval")
            if body.decision == "approved":
                grant = Period(
                    bid=body.bid,
                    version=body.version,
                    months=body.months,
                    end_date=body.end_date,
                    action="activate",
                )
                finish = expiry(c, grant, body.reviewed_day, body.request_id).until_at
            if not c.scalar(
                text("""select platform_answer(:bid,:ticket,:request_id,:decision,:reply,
                      :version,:months,:end_date,:finish)"""),
                {**body.model_dump(), "finish": finish},
            ):
                raise HTTPException(
                    409, "Request or access changed. Refresh and review."
                )
