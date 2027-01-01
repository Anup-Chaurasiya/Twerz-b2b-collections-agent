"""Invite-only CSV imports. No payment or adjustment is created here."""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine, text

from twerz import book_store as store
from twerz.books import (
    FIELDS,
    LIMIT,
    Columns,
    Invalid,
    Preview,
    compare,
    parse,
    read_csv,
)
from twerz.identity import digest
from twerz.money import business_day


class Confirmation(BaseModel):
    request_id: UUID
    preview_hash: str = Field(pattern="^[0-9a-f]{64}$")
    version: int = Field(ge=1)


class ImportConfirmation(Confirmation):
    link_csv: bool = False


class Decision(BaseModel):
    request_id: UUID
    batch: UUID
    version: int = Field(ge=1)
    action: Literal["keep", "correct"]


async def csv_body(request: Request) -> bytes:
    if request.headers.get("content-type", "").split(";")[0] != "text/csv":
        raise HTTPException(415, "Choose a UTF-8 CSV file")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > LIMIT:
            raise HTTPException(413, "Limit the file to 1 MiB")
        data.extend(chunk)
    return bytes(data)


Csv = Annotated[bytes, Depends(csv_body)]
Key = Annotated[UUID, Header(alias="Idempotency-Key")]
UPLOAD = {
    "requestBody": {
        "required": True,
        "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
    }
}


def layout(headers: list[str]) -> str:
    return digest(json.dumps(headers))


def save_preview(
    c: Connection,
    bid: UUID,
    p: Preview,
    key: UUID,
    fp: str,
    file_hash: str,
    layout_id: str,
    mapping: list[int],
    at: datetime,
) -> None:
    p.preview_hash = digest(f"{bid}/{fp}/{p.model_dump_json()}")
    c.execute(
        text("""insert into import_batches(bid,id,company,as_of,file_hash,layout,mapping,preview)
        values(:bid,:id,:company,:day,:hash,:layout,:mapping,cast(:preview as jsonb))"""),
        {
            "bid": bid,
            "id": p.id,
            "company": p.company,
            "day": p.as_of,
            "hash": file_hash,
            "layout": layout_id,
            "mapping": mapping,
            "preview": p.model_dump_json(),
        },
    )
    store.record(c, bid, key, fp, "preview", p, at)


def apply_preview(
    c: Connection, bid: UUID, p: Preview, body: Confirmation, fp: str, at: datetime
) -> Preview:
    if (
        body.preview_hash != p.preview_hash
        or body.version != p.version
        or p.version != store.revision(c, bid)
    ):
        raise HTTPException(409, "Books changed. Preview the file again")
    store.confirm(c, bid, p)
    store.record(c, bid, body.request_id, fp, "commit", p, at)
    return p


def routes(
    app: FastAPI,
    engine: Engine,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    @app.post("/api/v1/imports/columns", openapi_extra=UPLOAD)
    def columns(request: Request, raw: Csv) -> Columns:
        with engine.begin() as c:
            bid = store.scope(c, request)
            try:
                headers, _ = read_csv(raw)
            except ValueError as e:
                raise HTTPException(422, str(e)) from None
            saved = c.scalar(
                text("""select b.mapping from import_batches b join import_actions a
                on a.bid=b.bid and a.batch=b.id and a.action='commit'
                where b.bid=:bid and b.layout=:layout order by a.version desc limit 1"""),
                {"bid": bid, "layout": layout(headers)},
            )
            return Columns(
                headers=headers,
                saved=bool(saved),
                mapping=saved
                or [headers.index(h) if h in headers else -1 for h in FIELDS],
            )

    @app.post("/api/v1/imports", openapi_extra=UPLOAD)
    def preview(
        request: Request,
        raw: Csv,
        key: Key,
        x_columns: Annotated[str, Header(max_length=96)],
    ) -> Preview | Invalid:
        with engine.begin() as c:
            bid = store.scope(c, request)
            file_hash = hashlib.sha256(raw).hexdigest()
            fp = digest(f"preview/{file_hash}/{x_columns}")
            prior = store.replay(c, bid, key, fp)
            if prior:
                return store.load(c, bid, prior)
            try:
                headers, records = read_csv(raw)
                mapping = [
                    int(v) for v in x_columns.split(",") if v.isascii() and v.isdigit()
                ]
                if len(mapping) != len(x_columns.split(",")):
                    raise ValueError("Invalid mapping")
                parsed = parse(headers, records, mapping)
            except ValueError as e:
                raise HTTPException(422, str(e)) from None
            if isinstance(parsed, Invalid):
                return parsed
            company, day, incoming = parsed
            latest = c.scalar(
                text("""select max(b.as_of) from import_batches b join import_actions a
                on a.bid=b.bid and a.batch=b.id and a.action='commit'
                where b.bid=:bid and b.company=:company"""),
                {"bid": bid, "company": company},
            )
            if latest and latest > day:
                raise HTTPException(409, "This file predates the last confirmed books")
            rows, total, tracked = compare(
                incoming, store.balances(c, bid, company, day)
            )
            p = Preview(
                id=uuid4(),
                company=company,
                as_of=day,
                version=store.revision(c, bid),
                preview_hash="",
                rows=rows,
                file_total=total,
                tracked_total=tracked,
            )
            save_preview(
                c, bid, p, key, fp, file_hash, layout(headers), mapping, clock()
            )
            return p

    @app.post("/api/v1/imports/{batch}/commit")
    def commit(request: Request, batch: UUID, body: ImportConfirmation) -> Preview:
        with engine.begin() as c:
            bid = store.scope(c, request)
            # Keep existing CSV replay fingerprints stable across the upgrade.
            fp = digest(f"commit/{batch}/{body.model_dump_json(exclude_defaults=True)}")
            if store.replay(c, bid, body.request_id, fp):
                return store.load(c, bid, batch, True)
            layout_id = c.scalar(
                text("select layout from import_batches where bid=:bid and id=:batch"),
                {"bid": bid, "batch": batch},
            )
            if layout_id == "tally-v1":
                raise HTTPException(409, "Confirm through the paired company")
            p = store.load(c, bid, batch)
            now = clock()
            if layout_id == "daily-xml-v1" and (
                not request.app.state.daily_xml
                or (p.csv_matches and not body.link_csv)
                or business_day(now) != p.as_of
                or not c.scalar(
                    text("select daily_review(:b,:id)"), {"b": bid, "id": batch}
                )
            ):
                raise HTTPException(409, "Review the current paired snapshot")
            return apply_preview(c, bid, p, body, fp, now)

    @app.get("/api/v1/imports")
    def recent(request: Request, before: int = 2**53 - 1) -> list[store.Summary]:
        with engine.begin() as c:
            return store.history(c, store.scope(c, request, False), before)

    @app.get("/api/v1/imports/{batch}")
    def report(request: Request, batch: UUID) -> Preview:
        with engine.begin() as c:
            return store.load(c, store.scope(c, request, False), batch, True)

    @app.get("/api/v1/invoices/{invoice}")
    def invoice_detail(request: Request, invoice: UUID) -> store.Detail:
        with engine.begin() as c:
            return store.detail(
                c, store.scope(c, request, False), invoice, business_day(clock())
            )

    @app.post("/api/v1/invoices/{invoice}/review")
    def review(request: Request, invoice: UUID, body: Decision) -> Decision:
        with engine.begin() as c:
            bid = store.scope(c, request)
            fp = digest(f"review/{invoice}/{body.model_dump_json()}")
            if (
                body.action == "correct"
                and c.scalar(text("select current_role_for(:bid)"), {"bid": bid})
                != "owner"
            ):
                raise HTTPException(403, "Owner review required")
            if store.replay(c, bid, body.request_id, fp):
                return body
            detail = store.detail(c, bid, invoice, business_day(clock()))
            latest = detail.history[0]
            if (
                body.version != detail.version
                or body.batch != latest.batch
                or latest.decision
                or latest.status not in ("difference", "missing")
            ):
                raise HTTPException(409, "Refresh the invoice before review")
            if body.action == "correct":
                if (
                    detail.position.history
                    or latest.status != "difference"
                    or latest.as_of != detail.as_of
                ):
                    raise HTTPException(409, "Only correct the original opening date")
                c.execute(
                    text("""insert into invoice_snapshots(bid,invoice,version,batch,previous)
                    values(:bid,:invoice,:version,:batch,:previous)"""),
                    {
                        "bid": bid,
                        "invoice": invoice,
                        "version": detail.opening_version + 1,
                        "batch": body.batch,
                        "previous": detail.opening_version,
                    },
                )
            store.record(
                c,
                bid,
                body.request_id,
                fp,
                body.action,
                store.load(c, bid, body.batch, True),
                clock(),
                invoice,
            )
            return body
