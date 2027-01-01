"""Owner reporting at a consistent, server-selected cutoff."""

import csv
import hashlib
import html
import json
from datetime import date, datetime, timedelta
from io import BytesIO, StringIO
from pathlib import Path
from statistics import median
from typing import Any
from uuid import UUID, uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from twerz import bank, book_store, issues, objects, today
from twerz.collections import Journal, unmatched
from twerz.ledger import Clock
from twerz.money import business_day


class ResultsCommand(BaseModel, extra="forbid"):
    business: UUID
    version: int
    request_id: UUID


class ConfirmResults(ResultsCommand):
    day: date


class ExportRequest(ResultsCommand):
    invoice: UUID


class DownloadKey(BaseModel):
    key: UUID


class Package(BaseModel):
    id: UUID
    invoice: UUID
    cutoff: datetime
    state: str
    expires: datetime | None


class Contributor(BaseModel):
    invoice: UUID
    bill: str
    buyer: str
    company: str
    due: date
    stale: bool
    principal: str
    cash: str
    week: str
    cleared_this_week: int
    open_issues: int
    held: bool
    dispute: bool
    promise: date | None
    shortfall: str
    missed: str
    group: str
    opening: str
    recovered: str
    task: today.Task


class Totals(BaseModel):
    principal: str
    cash: str
    held: str
    unresolved: str
    week: str
    recovered: str
    due: str
    missed: str
    overdue: str
    gross: str


class Results(BaseModel):
    business: UUID
    version: int
    cutoff: datetime
    day: date
    monday: date
    frozen: datetime | None
    opening: str
    rows: list[Contributor]
    totals: Totals | None
    unresolved_issues: int
    median_hours: float | None
    packages: list[Package]


def overview(c: Connection, b: UUID, now: datetime) -> Results:
    day = business_day(now)
    monday = day - timedelta(days=day.weekday())
    j = Journal.load(c, b)
    rev = book_store.revision(c, b)
    cases = issues.history(c, b)
    durations = []
    cleared: dict[UUID, int] = {}
    active: dict[UUID, int] = {}
    for case in cases.values():
        invoice = case.first.invoice
        if case.last.action == "release":
            durations.append((case.last.at - case.first.at).total_seconds() / 3600)
            if monday <= business_day(case.last.at) <= day:
                cleared[invoice] = cleared.get(invoice, 0) + 1
        else:
            active[invoice] = active.get(invoice, 0) + 1
    base = c.execute(
        text("select cutoff,items,version from result_openings where bid=:b"), {"b": b}
    ).first()
    items = base.items if base else {}
    start = business_day(base.cutoff) if base else day
    # A receipt posted before confirmation is already in opening principal.
    # Reversals cancel its contribution even if discovered after day 30.
    void = {e.target for e in j.entries.values() if e.action == "reverse"}
    cash: dict[UUID, int] = {}
    week: dict[UUID, int] = {}
    recovery: dict[UUID, int] = {}
    # Include imported and manual credits once, even when the same bank
    # identity appears through both routes. A reversal consumes the identity.
    seen = {
        (x.account, x.txn): int(x.entry["amount"])
        for x in bank.sources(c, b)
        if date.fromisoformat(x.entry["day"]) <= day
    }
    pending = sum(seen.values()) + sum(
        int(u.amount) for u in unmatched(c, b) if (u.account, u.transaction) not in seen
    )
    for e in j.entries.values():
        if e.action not in ("receipt", "reverse"):
            continue
        if e.action == "receipt":
            pending -= seen.get((e.account, e.transaction), 0)
            if e.request_id not in void:
                pending += int(e.excess)
        effective = e.day if e.action == "receipt" else business_day(e.at)
        assert effective
        for i, raw in e.splits.items():
            amount = int(raw) if e.action == "receipt" else -int(raw)
            cash[i] = cash.get(i, 0) + amount
            if monday <= effective <= day:
                week[i] = week.get(i, 0) + amount
            if (
                base
                and e.action == "receipt"
                and e.request_id not in void
                and e.version >= base.version
                and start <= effective < start + timedelta(days=30)
            ):
                recovery[i] = recovery.get(i, 0) + amount
    # Group holds once. Building a full position (including all allocation
    # choices and ledger history) for every bill is quadratic.
    held_buyers = {j.rows[i].buyer_id for i in j.bank_holds if i in j.rows}
    held_invoices = set(active)
    for case in cases.values():
        if case.last.action != "release" and case.first.scope == "buyer":
            held_buyers.add(j.rows[case.first.invoice].buyer_id)
    for entry in j.pending.values():
        if entry.action == "hold":
            held_invoices.add(entry.invoice)
        else:
            held_buyers.add(j.rows[entry.invoice].buyer_id)
    missed: dict[UUID, int] = {}
    next_promise: dict[UUID, date] = {}
    for entry in reversed(j.entries.values()):
        if entry.action != "promise" or not entry.day:
            continue
        # A replacement through the end of the due day retires the old terms.
        replaced = next_promise.get(entry.invoice)
        next_promise[entry.invoice] = business_day(entry.at)
        if entry.day < day and (replaced is None or replaced > entry.day):
            missed[entry.invoice] = missed.get(entry.invoice, 0) + j.shortfall(
                entry, at_due=True
            )
    rows = []
    for buyer in today.ranked_buyers(c, b, day, j, rev):
        for bill in buyer.bills:
            i = bill.id
            opening = items.get(str(i))
            initial = int(opening["principal"]) if opening else 0
            group = (
                "Unconfirmed"
                if not base
                else "Opening overdue"
                if initial
                else "Existing"
                if opening
                else "New"
            )
            rows.append(
                Contributor(
                    invoice=i,
                    bill=bill.bill,
                    buyer=buyer.name,
                    company=buyer.company,
                    due=bill.due,
                    stale=bill.conflict or not today.fresh(bill.as_of, day),
                    principal=bill.principal,
                    cash=str(cash.get(i, 0)),
                    week=str(week.get(i, 0)),
                    cleared_this_week=cleared.get(i, 0),
                    open_issues=active.get(i, 0),
                    held=buyer.id in held_buyers or i in held_invoices,
                    dispute=bill.dispute,
                    promise=bill.promise_due,
                    shortfall=str(bill.shortfall),
                    missed=str(missed.get(i, 0)),
                    group=group,
                    opening=str(initial),
                    recovered=str(min(initial, recovery.get(i, 0))),
                    task=buyer.task,
                )
            )
    totals = None
    if rows and not any(x.stale for x in rows):
        totals = Totals(
            principal=str(sum(int(x.principal) for x in rows)),
            cash=str(sum(cash.values())),
            held=str(sum(int(x.principal) for x in rows if x.held)),
            unresolved=str(pending),
            week=str(sum(week.values())),
            recovered=str(sum(int(x.recovered) for x in rows)),
            due=str(
                sum(int(x.shortfall) for x in rows if x.promise and x.promise <= day)
            ),
            missed=str(sum(int(x.missed) for x in rows)),
            overdue=str(sum(int(x.principal) for x in rows if x.due < day)),
            gross=str(sum(seen.values())),
        )
    packages = [
        Package.model_validate(r)
        for r in c.execute(
            text("""select id,invoice,cutoff,expires,case when expires<=:now and state in ('queued','ready') then 'expired' else state end state
    from case_packages where bid=:b order by cutoff desc"""),
            {"b": b, "now": now},
        ).mappings()
    ]
    return Results(
        business=b,
        version=rev,
        day=day,
        monday=monday,
        cutoff=now,
        frozen=base.cutoff if base else None,
        opening=str(sum(int(x["principal"]) for x in items.values())),
        rows=rows,
        totals=totals,
        unresolved_issues=len(cases) - len(durations),
        median_hours=median(durations) if durations else None,
        packages=packages,
    )


def capture(c: Connection, b: UUID, i: UUID, now: datetime) -> str:
    day = business_day(now)
    info = book_store.detail(c, b, i, day)
    events = [e for case in info.issues for e in case.events]
    mail = list(
        c.scalars(
            text(
                "select entry from mail_events where bid=:b and invoice=:i order by seq"
            ),
            {"b": b, "i": i},
        )
    )
    buyer = next(
        x for x in today.queue(c, b, day).buyers if any(y.id == i for y in x.bills)
    )
    missing = ["original import CSV (only the invoice snapshot is retained)"]
    proof_index = {}
    verified = {e.document for e in events if e.action == "preview"}
    unverified = [
        f"originals/{e.request_id}.{e.format}"
        for e in events
        if e.action == "attach" and e.request_id not in verified
    ]
    for reason, label in [
        ("Missing invoice", "invoice original"),
        ("Missing signed challan", "signed delivery challan"),
        ("PO mismatch", "purchase order"),
    ]:
        refs = [
            f"originals/{e.request_id}.{e.format}"
            for case in info.issues
            if case.first.reason == reason
            for e in case.events
            if e.action == "attach"
        ]
        proof_index[label] = refs
        if not refs:
            missing.append(label)
        elif not set(refs).isdisjoint(unverified):
            missing.append(label + " verification")
    if not mail:
        missing.append("email history")
    return json.dumps(
        {
            "cutoff": now,
            "reviewer": c.scalar(text("select books_actor()")),
            "missing": missing,
            "proof_by_reported_issue": proof_index,
            "unverified_documents": unverified,
            "events": [e.request_id for e in events],
            "documents": [e.request_id for e in events if e.action == "attach"],
            "invoice": info.model_dump(mode="json", exclude={"members", "position"}),
            "journal": [e.model_dump(mode="json") for e in info.position.history],
            "communications": mail,
            "buyer_activity": [x.model_dump(mode="json") for x in buyer.history],
            "buyer_next_step": buyer.task.model_dump(mode="json"),
            "books_need_review": any(
                y.conflict or not today.fresh(y.as_of, day)
                for y in buyer.bills
                if y.id == i
            ),
        },
        default=str,
    )


def safe_cell(value: str) -> str:
    return (
        "'" + value
        if value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
        or value.startswith(("\t", "\r", "\n"))
        else value
    )


def archive(payload: dict[str, Any], originals: dict[UUID, bytes]) -> bytes:
    if set(map(str, originals)) != set(payload["documents"]):
        raise ValueError("Missing stored bytes")
    files = {
        f"originals/{key}.{'pdf' if data.startswith(b'%PDF-') else 'png'}": data
        for key, data in originals.items()
    }
    bill = payload["invoice"]["current"]
    buf = StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow(safe_cell(x) for x in bill)
    writer.writerow(safe_cell(str(x)) for x in bill.values())
    files["invoice.csv"] = buf.getvalue().encode()
    files["case.json"] = json.dumps(payload, indent=2, ensure_ascii=False).encode()
    sections = [
        "cutoff",
        "reviewer",
        "books_need_review",
        "missing",
        "proof_by_reported_issue",
        "unverified_documents",
        "buyer_next_step",
        "invoice",
        "journal",
        "communications",
        "buyer_activity",
        "scan_reviews",
    ]
    page = """<!doctype html><meta charset="utf-8"><title>Case evidence</title>
    <style>body{margin:3em auto;padding:0 1em;max-width:48em;font:16px/1.55 system-ui;color:#173e37;overflow-wrap:anywhere}
    a{color:#075f52}pre{white-space:pre-wrap;background:#f3f6f5;padding:1em}h2{border-top:1px solid #ccc;padding-top:1em}</style>
    <header><img src="wordmark.png" width="106" height="44" alt="Twerz" style="vertical-align:middle">
    &nbsp; / &nbsp; <small>PRIVATE CASE REVIEW</small></header>"""
    step = payload["buyer_next_step"]
    page += f"<h1>{html.escape(bill['bill'])} · {html.escape(bill['buyer'])}</h1>"
    page += f"<p>Cutoff {html.escape(str(payload['cutoff']))} · Reviewer {html.escape(payload['reviewer'])}</p>"
    if payload["books_need_review"]:
        page += "<p>Refresh the books before relying on this snapshot.</p>"
    else:
        whole, fraction = divmod(int(bill["principal"]), 100)
        page += f"<p>Open principal ₹{whole:,}.{fraction:02d} · Due {html.escape(bill['due'])}</p>"
    page += f"<p>Buyer action · {html.escape(step['action'])} — {html.escape(step['reason'])}</p>"
    page += (
        "<p>Missing or unverified · "
        + html.escape(", ".join(payload["missing"]))
        + "</p>"
    )
    page += "<p>Internal review only. Legal completeness has not been assessed. Record amounts are INR paise. Attachments are grouped by reported issue. Check their contents before relying on them.</p>"
    page += '<h2>Files and records</h2><a href="manifest.json">SHA-256 manifest</a> · '
    for name in sections:
        page += f'<a href="#{name}">{name.replace("_", " ")}</a> · '
    for name in files:
        page += f'<p><a href="{name}">{name}</a></p>'
    for name in sections:
        page += (
            f'<h2 id="{name}">{name.replace("_", " ").title()}</h2><pre style="white-space:pre-wrap">'
            + html.escape(json.dumps(payload[name], indent=2, ensure_ascii=False))
            + "</pre>"
        )
    files["wordmark.png"] = Path(__file__).with_name("wordmark.png").read_bytes()
    files["index.html"] = page.encode()
    files["manifest.json"] = json.dumps(
        {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}, indent=2
    ).encode()
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def build_one(engine: Engine, clock: Clock) -> bool:
    # Commit retention independently of the next archive.
    with engine.begin() as c:
        c.execute(text("select expire_packages(:t)"), {"t": clock()})
        cleanup = c.execute(
            text("""update object_cleanup set retry_at=:now + interval '2 minutes'
                where (bid,id) in (select bid,id from object_cleanup where failures<3
                and (retry_at is null or retry_at<=:now) order by bid,id
                limit 1 for update skip locked) returning bid,id,ref,failures"""),
            {"now": clock()},
        ).all()
    for item in cleanup:
        try:
            objects.remove(item.bid, bytes(item.ref))
        except objects.Unavailable:
            with engine.begin() as c:
                c.execute(
                    text("""update object_cleanup set failures=failures+1
                        where bid=:b and id=:k and failures=:n"""),
                    {"b": item.bid, "k": item.id, "n": item.failures},
                )
            print("Export cleanup failed", flush=True)
            continue
        with engine.begin() as c:
            c.execute(
                text("delete from object_cleanup where bid=:b and id=:k"),
                {"b": item.bid, "k": item.id},
            )
    with engine.begin() as c:
        now = clock()
        job = c.execute(text("select * from next_package(:t)"), {"t": now}).first()
        if not job:
            return False
        params = {"b": job.business, "k": job.job}
        token = c.scalar(text("select reserve_export(:b,:k,:t)"), dict(params, t=now))
        if not objects.allowed(job.business):
            return False
        files = c.execute(text("select * from package_files(:b,:k)"), params).all()
    # A crashed attempt becomes claimable after two minutes. A stale token cannot publish.
    data = None
    try:
        docs = {
            r.doc: objects.get(job.business, "proofs", bytes(r.content)) for r in files
        }
        reviews = {str(r.doc): r.corrections for r in files}
        data = objects.put(
            job.business,
            "exports",
            job.job,
            archive(dict(job.payload, scan_reviews=reviews), docs),
        )
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        pass
    with engine.begin() as c:
        if not objects.allowed(job.business) or not c.scalar(
            text("select resume_export(:b,:k,:token)"), dict(params, token=token)
        ):
            return False
        try:
            with c.begin_nested():
                if data is None:
                    raise ValueError()
                c.execute(
                    text("select finish_package(:b,:k,:data,:t)"),
                    dict(params, data=data, t=clock()),
                )
        except (SQLAlchemyError, ValueError):
            c.execute(text("select retry_package(:b,:k,:t)"), dict(params, t=clock()))
        return True


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    @app.get("/api/v1/results")
    def read(request: Request, response: Response) -> Results:
        response.headers["Cache-Control"] = "private, no-store"
        with engine.begin() as c:
            b = bank.scope(c, request, write=False, owner=True)
            objects.require(b)
            return overview(c, b, clock())

    def submit(request: Request, body: ConfirmResults | ExportRequest) -> UUID:
        with engine.begin() as c:
            b = bank.scope(c, request, owner=True)
            objects.require(b)
            if b != body.business:
                raise HTTPException(403, "Business changed")
            now = clock()
            args = {"b": b, "k": body.request_id, "t": now, "v": body.version}
            if isinstance(body, ExportRequest):
                prior = c.execute(
                    text(
                        "select id,version,invoice from case_packages where bid=:b and id=:k"
                    ),
                    args,
                ).first()
            else:
                prior = c.execute(
                    text(
                        "select id,version,cutoff,null as invoice from result_openings where bid=:b"
                    ),
                    args,
                ).first()
            if prior:
                if (
                    prior.id == body.request_id
                    and prior.version == body.version
                    and prior.invoice == getattr(body, "invoice", None)
                    and (
                        isinstance(body, ExportRequest)
                        or business_day(prior.cutoff) == body.day
                    )
                ):
                    return body.request_id
                raise HTTPException(409, "Already recorded")
            if book_store.revision(c, b) != body.version:
                raise HTTPException(409, "Refresh results")
            if isinstance(body, ExportRequest):
                snapshot = capture(c, b, body.invoice, now)
                c.execute(
                    text("""insert into case_packages(bid,id,invoice,cutoff,expires,version,snapshot,membership_version)
                 values(:b,:k,:i,:t,:t + interval '168 hours',:v,cast(:s as jsonb),(select version from memberships where bid=:b and uid=books_actor()))"""),
                    dict(args, i=body.invoice, s=snapshot),
                )
            else:
                if body.day != business_day(now):
                    raise HTTPException(409, "Review today's opening balances")
                report = overview(c, b, now)
                if not report.totals or not int(report.totals.overdue):
                    raise HTTPException(409, "Check opening balances")
                items = {
                    str(x.invoice): {
                        "buyer": x.buyer,
                        "company": x.company,
                        "bill": x.bill,
                        "age": (report.day - x.due).days,
                        "dispute": x.dispute,
                        "principal": x.principal if x.due < report.day else "0",
                    }
                    for x in report.rows
                }
                c.execute(
                    text(
                        "insert into result_openings(bid,id,version,cutoff,items) values(:b,:k,:v,:t,cast(:s as jsonb))"
                    ),
                    dict(args, s=json.dumps(items)),
                )
            return body.request_id

    @app.post("/api/v1/results/freeze")
    def freeze(request: Request, body: ConfirmResults) -> UUID:
        return submit(request, body)

    @app.post("/api/v1/results/exports")
    def export(request: Request, body: ExportRequest) -> UUID:
        return submit(request, body)

    @app.post("/api/v1/results/exports/{package}/ticket")
    def ticket(request: Request, package: UUID) -> DownloadKey:
        with engine.begin() as c:
            b = bank.scope(c, request, owner=True)
            objects.require(b)
            key = uuid4()
            now = clock()
            ok = c.scalar(
                text("""insert into package_tickets(bid,id,package,expires)
             select bid,:key,id,least(expires,:until) from case_packages where bid=:b and id=:p and state='ready' and expires>:now returning true"""),
                {
                    "b": b,
                    "key": key,
                    "p": package,
                    "now": now,
                    "until": now + timedelta(minutes=2),
                },
            )
            if not ok:
                raise HTTPException(404, "Unavailable")
            return DownloadKey(key=key)

    @app.post("/api/v1/results/exports/download")
    def download(request: Request, body: DownloadKey) -> Response:
        with engine.begin() as c:
            b = bank.scope(c, request, owner=True)
            objects.require(b)
            data = c.scalar(
                text("select preview_export(:b,:k,:t)"),
                {"b": b, "k": body.key, "t": clock()},
            )
            if not data:
                raise HTTPException(404, "Unavailable")
        content = objects.get(b, "exports", bytes(data))
        with engine.begin() as c:
            if bank.scope(c, request, owner=True) != b:
                raise HTTPException(403, "Access changed")
            objects.require(b)
            current = c.scalar(
                text("select download_package(:b,:k,:t)"),
                {"b": b, "k": body.key, "t": clock()},
            )
            if not current or bytes(current) != bytes(data):
                raise HTTPException(404, "Unavailable")
            return Response(
                content,
                media_type="application/zip",
                headers={
                    "Cache-Control": "private, no-store",
                    "Content-Disposition": "attachment; filename=case.zip",
                },
            )
