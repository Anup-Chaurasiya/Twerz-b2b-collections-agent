"""Owner-only pilot cohort and aggregate export. No buyer data leaves this module."""

import json
from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime
from statistics import median
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field, NonNegativeInt, PositiveInt
from sqlalchemy import Engine, text

from twerz import bank, book_store, issues, results
from twerz.collections import Entry, Journal
from twerz.ledger import Clock
from twerz.money import business_day


class PilotSummary(BaseModel, extra="forbid", strict=True):
    pilot: UUID
    complete: bool
    opening_paise: PositiveInt
    recovered_paise: NonNegativeInt
    later_paise: NonNegativeInt
    invoices: PositiveInt
    paid: NonNegativeInt
    partial: NonNegativeInt
    unpaid: NonNegativeInt
    halfway_day: int | None = Field(ge=1, le=30)
    weekly_actions: list[NonNegativeInt] = Field(min_length=4, max_length=4)
    last_two_days: NonNegativeInt
    resolved: NonNegativeInt
    unresolved: NonNegativeInt
    median_hours: float | None = Field(ge=0, allow_inf_nan=False)
    bottlenecks: dict[issues.Reason, NonNegativeInt]


def measure(
    alias: UUID,
    cutoff: datetime,
    version: int,
    opening: dict[UUID, int],
    existing: set[UUID],
    entries: Iterable[Entry],
    cases: Iterable[issues.Issue],
    today: date,
) -> PilotSummary:
    start = business_day(cutoff)
    actions = [0] * 5

    def activity(at: datetime) -> None:
        offset = (business_day(at) - start).days
        if at >= cutoff and 0 <= offset < 30:
            actions[offset // 7] += 1

    events = list(entries)
    void = {e.target for e in events if e.action == "reverse"}
    cash: Counter[UUID] = Counter()
    days = []
    later = 0
    for e in sorted(events, key=lambda e: e.day or start):
        if e.version < version or e.request_id in void:
            continue
        if (
            not e.inbound
            and not e.source_reply
            and e.action in ("promise", "receipt", "resolve", "reject")
        ):
            activity(e.at)
        if e.action != "receipt" or not e.day:
            continue
        day = (e.day - start).days + 1
        if not 1 <= day <= 30 or e.day > today:
            continue
        for invoice, raw in e.splits.items():
            if invoice not in existing:
                later += int(raw)
            if invoice in opening:
                limit = opening[invoice]
                before = cash[invoice]
                cash[invoice] = min(limit, before + int(raw))
                if before < limit == cash[invoice]:
                    days.append(day)
    durations = []
    pending = 0
    reasons: Counter[issues.Reason] = Counter()
    for case in cases:
        for event in case.events:
            if (
                event.version >= version
                and not event.source_reply
                and event.action in ("open", "acknowledge", "release", "attach")
            ):
                activity(event.at)
        if (
            case.first.invoice not in opening
            or (business_day(case.first.at) - start).days >= 30
        ):
            continue
        closed = case.last.action == "release"
        if closed and case.last.version < version:
            continue
        reasons[case.first.reason or "Unknown"] += 1
        if closed and (business_day(case.last.at) - start).days < 30:
            durations.append((case.last.at - case.first.at).total_seconds() / 3600)
        else:
            pending += 1
    threshold = (len(opening) + 1) // 2
    return PilotSummary(
        pilot=alias,
        complete=(today - start).days >= 30,
        opening_paise=sum(opening.values()),
        recovered_paise=sum(cash.values()),
        later_paise=later,
        invoices=len(opening),
        paid=len(days),
        partial=len(cash) - len(days),
        unpaid=len(opening) - len(cash),
        halfway_day=days[threshold - 1] if len(days) >= threshold else None,
        weekly_actions=actions[:4],
        last_two_days=actions[4],
        resolved=len(durations),
        unresolved=pending,
        median_hours=median(durations) if durations else None,
        bottlenecks=dict(reasons),
    )


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    @app.post("/api/v1/results/pilot")
    def enrol(request: Request, body: results.ConfirmResults) -> UUID:
        with engine.begin() as c:
            b = bank.scope(c, request, owner=True)
            if b != body.business:
                raise HTTPException(403, "Business changed")
            old = c.execute(
                text(
                    "select *,actor=books_actor() as mine from pilot_openings where bid=:b"
                ),
                {"b": b},
            ).first()
            if old:
                if (
                    old.mine
                    and old.id == body.request_id
                    and old.version == body.version
                    and business_day(old.cutoff) == body.day
                ):
                    return body.request_id
                raise HTTPException(409, "Already enrolled")
            now = clock()
            if (
                business_day(now) != body.day
                or book_store.revision(c, b) != body.version
            ):
                raise HTTPException(409, "Review current books")
            view = results.overview(c, b, now)
            if not view.totals or not int(view.totals.overdue):
                raise HTTPException(409, "Check overdue balances")
            buyers: dict[UUID, UUID] = dict(
                c.execute(
                    text("select id,buyer from invoices where bid=:b"), {"b": b}
                ).all()
            )
            items = {
                str(x.invoice): {
                    "buyer": str(buyers[x.invoice]),
                    "age": (body.day - x.due).days,
                    "dispute": x.dispute,
                    "principal": int(x.principal) if x.due < body.day else 0,
                }
                for x in view.rows
            }
            c.execute(
                text("""insert into pilot_openings(bid,id,cutoff,version,items)
                values(:b,:k,:t,:v,cast(:items as jsonb))"""),
                {
                    "b": b,
                    "k": body.request_id,
                    "t": now,
                    "v": body.version,
                    "items": json.dumps(items),
                },
            )
            return body.request_id

    @app.get("/api/v1/results/pilot")
    def export(request: Request, response: Response, business: UUID) -> PilotSummary:
        response.headers["Cache-Control"] = "private, no-store"
        with engine.begin() as c:
            b = bank.scope(c, request, write=False, owner=True)
            if business != b:
                raise HTTPException(403, "Business changed")
            row = c.execute(
                text("select * from pilot_openings where bid=:b"), {"b": b}
            ).first()
            if not row:
                raise HTTPException(404, "No enrolment")
            now = clock()
            if not results.overview(c, b, now).totals:
                raise HTTPException(409, "Refresh books")
            opening = {
                UUID(k): v["principal"]
                for k, v in row.items.items()
                if v["principal"] > 0
            }
            return measure(
                row.alias,
                row.cutoff,
                row.version,
                opening,
                {UUID(k) for k in row.items},
                Journal.load(c, b).entries.values(),
                issues.history(c, b).values(),
                business_day(now),
            )
