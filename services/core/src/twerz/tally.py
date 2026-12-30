"""Local synthetic device identity only. No ledger writes or freshness updates."""

import re
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, text

from twerz.access import session
from twerz.identity import digest, token
from twerz.ledger import Clock
from twerz.tally_source import Revision

Company = Literal["fixture-a", "fixture-b"]
URL = "/api/v1/tally"


class DeviceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business: UUID
    company: Company
    request_id: UUID
    action: Literal["pair", "contact"]


class TallyCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business: UUID
    company: Company
    request_id: UUID
    action: Literal["issue", "revoke"]
    version: int = Field(ge=0, le=2**53 - 1)


class TallyStatus(BaseModel):
    company: Company | None = None
    version: int = 0
    health: Literal[
        "unpaired", "pending", "expired", "online", "offline", "changed", "revoked"
    ] = "unpaired"
    expires: datetime | None = None
    contact: datetime | None = None
    snapshot: datetime | None = None
    checkpoint: Revision | None = None
    last_confirmed: datetime | None = None
    code: str | None = None
    refresh_id: UUID | None = None
    next_refresh: datetime | None = None
    retrying: bool = False
    refresh_notice: str | None = None


class DeviceResult(BaseModel):
    credential: str | None = None


def owner(c: Connection, r: Request, write: bool) -> UUID:
    profile = session(c, r, write)
    for b in profile.choices:
        if (
            b.bid == profile.selected
            and b.role == "owner"
            and b.access_status == "existing"
        ):
            return b.bid
    raise HTTPException(403, "Access denied")


def status(c: Connection, bid: UUID, now: datetime) -> TallyStatus:
    row = c.execute(
        text(
            "select company,version,state,expires,contact from tally_devices where bid=:bid"
        ),
        {"bid": bid},
    ).first()
    if row is None:
        return TallyStatus()
    health = row.state
    if health == "paired":
        health = "offline" if now - row.contact >= timedelta(minutes=5) else "online"
    if health == "pending" and row.expires <= now:
        health = "expired"
    return TallyStatus(
        company=row.company,
        version=row.version,
        health=health,
        contact=row.contact,
        expires=row.expires,
        checkpoint=c.scalar(
            text("select revision from tally_checkpoint(:bid,:source)"),
            {"bid": bid, "source": row.company},
        ),
        last_confirmed=c.scalar(
            text("""select max((b.preview->>'observed')::timestamptz)
            from import_batches b join import_actions a on (a.bid,a.batch)=(b.bid,b.id)
            where a.action='commit' and b.bid=:bid and b.layout='tally-v1'
            and b.preview->>'source'=:source"""),
            {"bid": bid, "source": row.company},
        ),
        # Evaluate historical batches too. Equal totals can hide offsetting drift.
        snapshot=c.scalar(
            text("""select max((b.preview->>'observed')::timestamptz)
            from import_batches b join import_actions a on (a.bid,a.batch)=(b.bid,b.id)
            where a.action='commit' and b.bid=:bid and b.layout='tally-v1'
            and b.preview->>'source'=:source
            and b.preview->>'file_total'=b.preview->>'tracked_total'
            and b.preview->'conflicts'='[]'::jsonb
            and b.preview->'cancelled'='[]'::jsonb
            and jsonb_array_length(b.preview->'rows')>0
            and not exists(select from jsonb_array_elements(b.preview->'rows') item
              where coalesce(item->>'status','') not in ('new','unchanged'))"""),
            {"bid": bid, "source": row.company},
        ),
    )


def apply(
    c: Connection,
    cmd: TallyCommand | DeviceRequest,
    now: datetime,
    proof: str | None = None,
) -> tuple[str, str | None]:
    secret = token() if cmd.action in ("issue", "pair") else None
    actor = proof or str(c.scalar(text("select books_actor()")))
    result = c.execute(
        text("""select tally_step(:business,:company,:action,:request_id,:version,
        :proof,:replacement,:fp,:now)"""),
        {
            **cmd.model_dump(),
            "version": getattr(cmd, "version", None),
            "proof": proof,
            "replacement": digest(secret) if secret else None,
            "fp": digest(actor + cmd.model_dump_json()),
            "now": now,
        },
    ).scalar_one()
    if result in ("denied", "conflict"):
        raise HTTPException(
            409 if result == "conflict" and not proof else 403, "Action unavailable"
        )
    return result, secret if result == cmd.action else None


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    @app.get(URL)
    def read(r: Request, business: UUID) -> TallyStatus:
        with engine.begin() as c:
            if owner(c, r, False) != business:
                raise HTTPException(403, "Access denied")
            view = status(c, business, clock())
        r.app.state.refresh.describe(business, view)
        return view

    @app.post(URL)
    def change(r: Request, cmd: TallyCommand) -> TallyStatus:
        with engine.begin() as c:
            bid = owner(c, r, True)
            if bid != cmd.business:
                raise HTTPException(403, "Access denied")
            now = clock()
            _, code = apply(c, cmd, now)
            view = status(c, bid, now)
            view.code = code
            return view

    @app.post(URL + "/device")
    def device(r: Request, cmd: DeviceRequest) -> DeviceResult:
        match = re.fullmatch(
            r"Bearer ([A-Za-z0-9_-]{43})", r.headers.get("authorization", "")
        )
        if not match or "cookie" in r.headers or "origin" in r.headers:
            raise HTTPException(403, "Access denied")
        with engine.begin() as c:
            result, key = apply(c, cmd, clock(), digest(match[1]))
        # Commit the quarantine before denying a switched company's request.
        if result == "changed":
            raise HTTPException(403, "Access denied")
        return DeviceResult(credential=key)
