"""Internal work only. Completion never implies communication submission."""

import json
import signal
import sys
from datetime import UTC, date, datetime, time, timedelta
from threading import Event
from time import monotonic
from types import FrameType
from typing import TypedDict
from uuid import UUID

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from twerz import book_store, issues, objects, results
from twerz.adapters.database import database
from twerz.collections import Journal, JournalSnapshot
from twerz.config import WorkerSettings
from twerz.ledger import Clock
from twerz.money import INDIA, business_day
from twerz.today import BILLS, rank
from twerz.wakeup import Idle


class Projection(TypedDict):
    token: UUID
    generation: UUID
    day: date
    wake: datetime
    tasks: str
    amount: int
    missed: int


def claim(engine: Engine) -> UUID | None:
    with engine.begin() as c:
        c.execute(text("select expire_access()"))
        token: UUID | None = c.scalar(text("select dispatch_work()"))
        return token


def plan(engine: Engine, token: UUID, clock: Clock) -> Projection | None:
    day = business_day(clock())
    # MVCC snapshot only. No books, membership or queue row locks while planning.
    with engine.begin() as c:
        c.execute(text("set transaction isolation level repeatable read"))
        bid = c.scalar(text("select start_work(:token)"), {"token": token})
        if not bid:
            return None
        generation = c.scalar(text("select work_generation()"))
        if generation is None:
            return None
        snapshot = JournalSnapshot.read(c, bid, planning=True)
        cases = issues.history(c, bid)
        snoozed = set(
            c.scalars(
                text(
                    "select buyer from buyer_activity where bid=:bid and resume_on>:day"
                ),
                {"bid": bid, "day": day},
            )
        )
        rows = [row._mapping for row in book_store.bulk_rows(c, BILLS, bid, day)]
    journal = Journal(snapshot)
    del snapshot
    buyers = rank(rows, day, journal, cases, snoozed, {}, {}, None)
    tasks = [
        {"buyer": str(b.id), "invoice": str(b.task.invoice), "action": b.task.action}
        for b in buyers
        if b.task.priority < 8
    ]
    # Historical misses use the cutoff. Live tasks use remaining shortfall,
    # so a late verified receipt can close the task without erasing a miss.
    missed = sum(
        1
        for promise in journal.promises.values()
        if promise.day
        and promise.day < day
        and journal.shortfall(promise, at_due=True) > 0
    )
    wake = datetime.combine(day + timedelta(days=1), time.min, INDIA).astimezone(UTC)
    return {
        "token": token,
        "generation": generation,
        "day": day,
        "wake": wake,
        "tasks": json.dumps(tasks),
        "amount": sum(int(b.amount) for b in buyers),
        "missed": missed,
    }


def refresh(c: Connection, projection: Projection, clock: Clock) -> bool:
    if business_day(clock()) != projection["day"]:
        raise RuntimeError("Business day changed")
    # The JSON task array has no planner statistics. Avoid probing the entire
    # array once per existing buyer when removing obsolete tasks.
    c.execute(text("set local enable_nestloop=off"))
    return bool(
        c.scalar(
            text(
                "select publish_work(:token,:generation,:day,:wake,cast(:tasks as jsonb),:amount,:missed)"
            ),
            projection,
        )
    )


def process(
    engine: Engine, token: UUID, clock: Clock = lambda: datetime.now(UTC)
) -> bool:
    try:
        projection = plan(engine, token, clock)
        if projection is None:
            return False
        with engine.begin() as c:
            return refresh(c, projection, clock)
    except Exception as exc:  # noqa: BLE001 - isolate each job, never log its payload
        # Roll back the entire projection first. The lease fences this second
        # transaction even when the previous commit's outcome was uncertain.
        code = (
            "database_error" if isinstance(exc, SQLAlchemyError) else "evaluation_error"
        )
        with engine.begin() as c:
            c.execute(
                text("select fail_work(:token,:code)"), {"token": token, "code": code}
            )
        return False


def main() -> None:
    settings = WorkerSettings()
    objects.validate(settings.env)
    objects.configure_flags(settings.env)
    engine = database(settings, size=1)
    if sys.argv[1:] == ["--health"]:
        try:
            with engine.connect() as c:
                health = dict(
                    c.execute(text("select * from queue_health()")).mappings().one()
                )
                health["dead"] += c.scalar(
                    text("select count(*) from object_cleanup where failures>=3")
                )
        except (SQLAlchemyError, objects.Unavailable):
            print('{"error":"database_unavailable"}')
            raise SystemExit(1) from None
        finally:
            engine.dispose()
        from twerz.telemetry import emit

        emit(
            "queue",
            lag_seconds=float(health["lag_seconds"]),
            dead_letters=health["dead"],
        )
        print(json.dumps(health))
        raise SystemExit(
            int(bool(health["expired"] or health["dead"] or health["lag_seconds"] > 60))
        )
    if sys.argv[1:]:
        raise SystemExit("Usage: python -m twerz.worker [--health]")
    stopped = Event()

    def stop(signum: int, frame: FrameType | None) -> None:
        stopped.set()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, stop)
    print("Worker started", flush=True)
    idle = Idle()
    while not stopped.is_set():
        try:
            exported = results.build_one(engine, lambda: datetime.now(UTC))
        except (SQLAlchemyError, objects.Unavailable):
            # A rolled-back export must not block the regular internal queue.
            print("Export transaction unavailable", flush=True)
            exported = False
            stopped.wait(1)
        try:
            token = claim(engine)
            if token:
                start = monotonic()
                published = process(engine, token)
                print(
                    json.dumps(
                        {
                            "event": "refresh",
                            "published": published,
                            "duration_ms": round((monotonic() - start) * 1000),
                        }
                    ),
                    file=sys.stderr,
                    flush=True,
                )
            elif not exported:
                idle.wait(stopped)
        except (SQLAlchemyError, objects.Unavailable):
            print("Worker database unavailable", flush=True)
            stopped.wait(5)
    engine.dispose()
    print("Worker stopped", flush=True)


if __name__ == "__main__":
    main()
