"""Synthetic outbox, lease and owner recovery scenarios on disposable PostgreSQL."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
import test_access
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import ProgrammingError
from test_access import client, first, join
from test_imports import CSV, commit, teammate, upload

from twerz import worker
from twerz.adapters.database import database
from twerz.api import create_app
from twerz.config import Settings, WorkerSettings

URL = "/api/v1/worker"
BEFORE = datetime(2040, 12, 14, 18, 29, 59, tzinfo=UTC)
AFTER = datetime(2040, 12, 14, 18, 30, tzinfo=UTC)


@pytest.fixture
def jobs(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> Engine:
    # The session database may contain synthetic tenants from other tests.
    with admin.begin() as c:
        c.execute(text("update work_queue set paused=true"))
    monkeypatch.setattr(test_access, "create_app", lambda: create_app(lambda: BEFORE))
    return database(WorkerSettings())


def due(admin: Engine, bid: str) -> None:
    with admin.begin() as c:
        c.execute(text("update work_queue set due_at=now() where bid=:b"), {"b": bid})


def take(jobs: Engine) -> UUID:
    token = worker.claim(jobs)
    assert token
    return token


def test_worker_midnight_and_payment(
    admin: Engine, jobs: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = BEFORE
    monkeypatch.setattr(test_access, "create_app", lambda: create_app(lambda: now))
    cl = client()
    bid = join(cl, first(admin))
    assert cl.get(URL).status_code == 200
    rows = commit(cl, upload(cl, CSV.replace("2026", "2040")))["rows"]
    a, b, _ = [row["invoice"] for row in rows]

    def record(action: str, **fields: Any) -> dict[str, Any]:
        res = cl.post(
            "/api/v1/collections",
            json=dict(
                action=action,
                invoice=a,
                request_id=str(uuid4()),
                evidence="synthetic",
                **fields,
                version=cl.get("/api/v1/invoices/" + a).json()["version"],
            ),
        )
        assert res.status_code == 200, res.text
        return dict(res.json())

    record("promise", amount="10000000", day="2040-12-14")
    buyer = next(
        r for r in cl.get("/api/v1/today").json()["buyers"] if r["task"]["invoice"] == b
    )
    assert (
        cl.post(
            "/api/v1/today",
            json={
                "action": "snooze",
                "buyer": buyer["id"],
                "version": buyer["version"],
                "request_id": str(uuid4()),
            },
        ).status_code
        == 200
    )
    token = take(jobs)
    assert worker.process(jobs, token, lambda: now)
    assert not worker.process(jobs, token, lambda: now)
    status = cl.get(URL).json()
    assert datetime.fromisoformat(status["due_at"]) == AFTER
    assert status["summary"]["actions"] == {"review": 1}
    assert status["summary"]["missed"] == 0
    assert worker.claim(jobs) is None

    now = AFTER
    due(admin, bid)
    assert worker.process(jobs, take(jobs), lambda: now)
    day = cl.get(URL).json()["summary"]
    assert day["actions"] == {"promise": 1, "review": 2} and day["missed"] == 1
    hold = record("hold")
    assert cl.get(URL).json()["summary"] is None
    assert worker.process(jobs, take(jobs), lambda: now)
    assert cl.get(URL).json()["summary"]["actions"]["hold"] == 1
    record("resolve", target=hold["request_id"])
    leased = take(jobs)
    receipt = record(
        "receipt",
        amount="24000000",
        transaction="R1",
        account="bank",
        day="2040-12-15",
        splits={a: "24000000"},
    )
    assert worker.process(jobs, leased, lambda: now)
    assert cl.get(URL).json()["summary"]["actions"] == {"review": 2}
    # Redeliver historical notifications newest first, including a duplicate.
    with admin.begin() as c:
        c.execute(
            text("""create temp table replay (like outbox) on commit drop;
            create trigger replay after insert on replay for each row execute function schedule_work()""")
        )
        for _ in range(2):
            c.execute(
                text("""insert into replay select bid,id from audit_events
                where bid=:bid order by occurred_at desc"""),
                {"bid": bid},
            )
    assert worker.process(jobs, take(jobs), lambda: now)
    summary = cl.get(URL).json()["summary"]
    assert summary["outstanding"] == "11000000" and summary["missed"] == 1
    assert summary["actions"] == {"review": 2}
    with admin.begin() as c:
        assert (
            c.scalar(text("select count(*) from owner_days where bid=:b"), {"b": bid})
            == 2
        )
        assert (
            c.scalar(
                text("select count(*) from internal_tasks where bid=:b and invoice=:a"),
                {"b": bid, "a": a},
            )
            == 0
        )
    record("reverse", target=receipt["request_id"])
    assert worker.process(jobs, take(jobs), lambda: now)
    assert cl.get(URL).json()["summary"]["actions"]["promise"] == 1
    record("claim", amount="10000000")
    assert worker.process(jobs, take(jobs), lambda: now)
    assert cl.get(URL).json()["summary"]["actions"]["verify"] == 1
    assert worker.claim(jobs) is None


def test_worker_crash_and_scope(admin: Engine, jobs: Engine) -> None:
    cl = client()
    bid = join(cl, first(admin))
    commit(cl, upload(cl))
    script = """
import time
from twerz.worker import claim, database, WorkerSettings
assert claim(database(WorkerSettings()))
print('claimed',flush=True)
time.sleep(30)
"""
    with subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE, text=True
    ) as child:
        try:
            assert child.stdout and child.stdout.readline().strip() == "claimed"
            assert worker.claim(jobs) is None
            foreign = client()
            other = join(foreign, first(admin))
            commit(foreign, upload(foreign))
            token = take(jobs)
        finally:
            child.kill()
            child.wait(timeout=5)
    with jobs.begin() as c:
        assert not c.scalar(text("select count(*) from invoices"))
        assert c.scalar(text("select start_work(:token)"), {"token": token}) == UUID(
            other
        )
        assert set(c.scalars(text("select bid from invoices"))) == {UUID(other)}
    with jobs.begin() as c:
        assert not c.scalar(text("select count(*) from invoices"))
    with pytest.raises(ProgrammingError), jobs.begin() as c:
        c.execute(text("select * from work_queue"))
    with pytest.raises(ProgrammingError), database(Settings()).begin() as c:
        c.execute(text("select dispatch_work()"))
    assert worker.process(jobs, token, lambda: BEFORE)
    with admin.begin() as c:
        stale = c.scalar(
            text("update work_queue set expires=now() where bid=:b returning lease"),
            {"b": bid},
        )
    assert worker.claim(jobs) is None
    assert cl.get(URL).json()["error_code"] == "lease_expired"
    assert worker.claim(jobs) is None
    due(admin, bid)
    with ThreadPoolExecutor(2) as pool:
        tokens = [t for t in pool.map(worker.claim, [jobs, jobs]) if t]
    assert len(tokens) == 1
    assert not worker.process(jobs, stale, lambda: BEFORE)
    assert worker.process(jobs, tokens[0], lambda: BEFORE)
    assert cl.get(URL).json()["summary"]["reviews"] == 3
    with admin.begin() as c:
        assert list(
            c.scalars(
                text("select outcome from work_attempts where bid=:b order by started"),
                {"b": bid},
            )
        ) == ["lease_expired", "completed"]


def test_worker_dead_letter_and_controls(
    admin: Engine, jobs: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    cl = client()
    bid = join(cl, first(admin))
    for role in ("viewer", "operator"):
        other = teammate(cl, bid, role)
        assert other.get(URL).status_code == 403
        assert (
            other.post(
                URL,
                json={
                    "action": "pause",
                    "reason": "test",
                    "version": str(uuid4()),
                    "request_id": str(uuid4()),
                },
            ).status_code
            == 403
        )
    commit(cl, upload(cl))

    def command(action: str) -> dict[str, str]:
        return {
            "action": action,
            "reason": "Synthetic recovery",
            "version": cl.get(URL).json()["version"],
            "request_id": str(uuid4()),
        }

    stale = take(jobs)
    pause = command("pause")
    assert cl.post(URL, json=pause).json()["paused"]
    assert not worker.process(jobs, stale, lambda: BEFORE)
    assert worker.claim(jobs) is None
    foreign = client()
    join(foreign, first(admin))
    assert foreign.post(URL, json=pause).status_code == 409
    assert worker.process(jobs, take(jobs), lambda: BEFORE)
    assert not cl.post(URL, json=command("resume")).json()["paused"]
    assert cl.post(URL, json={**pause, "request_id": str(uuid4())}).status_code == 409
    assert cl.post(URL, json=command("redrive")).status_code == 409

    original = worker.refresh

    def fail_after_write(*args: Any) -> None:
        original(*args)
        raise ValueError("private body")

    with monkeypatch.context() as patch:
        patch.setattr(worker, "refresh", fail_after_write)
        for attempt in range(1, 6):
            due(admin, bid)
            assert not worker.process(jobs, take(jobs), lambda: BEFORE)
            assert worker.claim(jobs) is None
            state = cl.get(URL).json()
            assert state["attempts"] == attempt and state["summary"] is None
            assert state["error_code"] == "evaluation_error" and "private" not in str(
                state
            )
            assert bool(state["dead_at"]) == (attempt == 5)
            with admin.begin() as c:
                delay = c.scalar(
                    text("""select extract(epoch from q.due_at-a.ended)
                  from work_queue q join work_attempts a using(bid)
                  where bid=:b order by a.ended desc limit 1"""),
                    {"b": bid},
                )
                assert 2**attempt - 0.1 <= float(delay) <= 2 ** (attempt + 1)
                assert (
                    c.scalar(
                        text("select count(*) from internal_tasks where bid=:b"),
                        {"b": bid},
                    )
                    == 0
                )
    due(admin, bid)
    assert worker.claim(jobs) is None
    retry = command("redrive")
    assert cl.post(URL, json={**retry, "reason": " "}).status_code == 422
    for _ in range(2):
        assert cl.post(URL, json=retry).status_code == 200
    assert cl.post(URL, json={**retry, "reason": "changed"}).status_code == 409
    assert worker.process(jobs, take(jobs), lambda: BEFORE)
    assert cl.get(URL).json()["summary"]["reviews"] == 3
    assert worker.claim(jobs) is None
    with admin.begin() as c:
        assert list(
            c.scalars(
                text("""select event from audit_events join outbox using(bid,id)
            where bid=:b and event like 'work_%' order by occurred_at"""),
                {"b": bid},
            )
        ) == [
            "work_pause",
            "work_resume",
            "work_dead",
            "work_redrive",
            "work_completed",
        ]


def test_worker_rechecks_owner(admin: Engine, jobs: Engine) -> None:
    cl = client()
    bid = join(cl, first(admin))
    commit(cl, upload(cl))
    token = take(jobs)
    with admin.begin() as c:
        c.execute(text("update memberships set active=false where bid=:b"), {"b": bid})
    assert not worker.process(jobs, token, lambda: BEFORE)
    with admin.begin() as c:
        assert (
            c.scalar(text("select error_code from work_queue where bid=:b"), {"b": bid})
            == "access_changed"
        )
        assert not c.scalar(
            text("select count(*) from owner_days where bid=:b"), {"b": bid}
        )


def test_skip_expired_when_another_tenant_ready(admin: Engine, jobs: Engine) -> None:
    a = join(client(), first(admin))
    take(jobs)
    b = join(client(), first(admin))
    with admin.begin() as c:
        c.execute(
            text(
                "update work_queue set expires=clock_timestamp()-interval '1 minute' where bid=:bid"
            ),
            {"bid": a},
        )
    token = take(jobs)
    with jobs.begin() as c:
        assert c.scalar(text("select start_work(:token)"), {"token": token}) == UUID(b)
        health = c.execute(text("select * from queue_health()")).one()
        assert not health.expired
    assert worker.process(jobs, token, lambda: BEFORE)


def test_changes_during_read(admin: Engine, jobs: Engine) -> None:
    cl = client()
    bid = join(cl, first(admin))
    a = commit(
        cl, upload(cl, CSV.replace("2026", "2040").replace("2040-12-14", "2040-12-13"))
    )["rows"][0]["invoice"]
    version = cl.get("/api/v1/invoices/" + a).json()["version"]
    receipt = {
        "action": "receipt",
        "invoice": a,
        "request_id": str(uuid4()),
        "version": version,
        "day": "2040-12-14",
        "evidence": "synthetic",
        "account": "test",
        "transaction": "incoming",
        "amount": "24000000",
        "splits": {a: "24000000"},
    }
    completed = []

    def after_snapshot(_c: Any, _cur: Any, statement: str, *args: Any) -> None:
        if "select work_generation()" in statement:
            completed.append(cl.post("/api/v1/collections", json=receipt).status_code)

    event.listen(jobs, "after_cursor_execute", after_snapshot)
    try:
        assert not worker.process(jobs, take(jobs), lambda: BEFORE)
    finally:
        event.remove(jobs, "after_cursor_execute", after_snapshot)
    assert completed == [200]
    state = cl.get(URL).json()
    assert (
        state["attempts"] == 0
        and state["summary"] is None
        and state["error_code"] is None
    )
    assert worker.process(jobs, take(jobs), lambda: BEFORE)
    assert cl.get(URL).json()["summary"]["outstanding"] == "11000000"
    due(admin, bid)
    plan = worker.plan(jobs, take(jobs), lambda: BEFORE)
    assert plan
    pause = {
        "request_id": str(uuid4()),
        "reason": "Synthetic pause",
        "version": state["version"],
        "action": "pause",
    }
    assert cl.post(URL, json=pause).status_code == 200
    with jobs.begin() as c:
        assert not worker.refresh(c, plan, lambda: BEFORE)
    assert cl.get(URL).json()["paused"]


def test_note_preserves_tasks_and_status_snapshot(admin: Engine, jobs: Engine) -> None:
    cl = client()
    bid = join(cl, first(admin))
    commit(cl, upload(cl, CSV.replace("2026", "2040")))
    assert worker.process(jobs, take(jobs), lambda: BEFORE)
    buyer = cl.get("/api/v1/today").json()["buyers"][0]
    previous = cl.get(URL).json()
    note = {
        "request_id": str(uuid4()),
        "action": "note",
        "version": buyer["version"],
        "buyer": buyer["id"],
        "note": "Synthetic note",
    }
    assert cl.post("/api/v1/today", json=note).status_code == 200
    assert (
        cl.get("/api/v1/today").json()["buyers"][0]["history"][0]["note"]
        == "Synthetic note"
    )
    assert worker.claim(jobs) is None
    assert cl.get(URL).json()["summary"] == previous["summary"]
    due(admin, bid)
    token = take(jobs)

    def publish(_c: Any, _cur: Any, statement: str, *args: Any) -> None:
        if "as lag_seconds" in statement:
            assert worker.process(jobs, token, lambda: BEFORE)

    event.listen(Engine, "after_cursor_execute", publish)
    try:
        state = cl.get(URL).json()
    finally:
        event.remove(Engine, "after_cursor_execute", publish)
    assert state["expires"] and state["summary"] is None
    state = cl.get(URL).json()
    assert state["expires"] is None and state["summary"]["reviews"] == 3


def test_worker_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import ValidationError

    monkeypatch.setenv("TWERZ_ENV", "staging")
    monkeypatch.setenv("TWERZ_DB_NAME", "twerz_staging")
    monkeypatch.setenv("TWERZ_WORKER_PASSWORD", "synthetic-worker-only")
    with pytest.raises(ValidationError):
        WorkerSettings()
    monkeypatch.setenv("TWERZ_WORKER_PASSWORD", "fixture-worker")
    monkeypatch.setenv("TWERZ_DB_NAME", "twerz_local")
    with pytest.raises(ValidationError):
        WorkerSettings()
    monkeypatch.setenv("TWERZ_DB_NAME", "twerz_staging")
    worker_config = WorkerSettings()
    assert (
        not {"runtime_password", "identity_password", "client_secret"}
        & worker_config.model_dump().keys()
    )


def test_cache_revocation_and_fenced_publication(admin: Engine, jobs: Engine) -> None:
    cl = client()
    bid = join(cl, first(admin))
    commit(cl, upload(cl, CSV.replace("2026", "2040")))
    assert cl.get("/api/v1/today").json()["buyers"]
    assert cl.get("/api/v1/today").json()["buyers"]
    plan = worker.plan(jobs, take(jobs), lambda: BEFORE)
    assert plan
    with admin.begin() as c:
        c.execute(
            text("update memberships set active=false where bid=:bid"), {"bid": bid}
        )
    assert cl.get("/api/v1/today").status_code in (401, 403)
    with jobs.begin() as c:
        assert not worker.refresh(c, plan, lambda: BEFORE)
    with admin.begin() as c:
        assert (
            c.scalar(
                text("select error_code from work_queue where bid=:bid"), {"bid": bid}
            )
            == "access_changed"
        )
        assert not c.scalar(
            text("select count(*) from internal_tasks where bid=:bid"), {"bid": bid}
        )


def test_delta_publication(admin: Engine, jobs: Engine) -> None:
    cl = client()
    bid = join(cl, first(admin))
    commit(cl, upload(cl, CSV.replace("2026", "2040")))
    assert worker.process(jobs, take(jobs), lambda: BEFORE)

    def rows() -> dict[UUID, str]:
        with admin.begin() as c:
            return {
                r.buyer: r.stamp
                for r in c.execute(
                    text(
                        "select buyer,xmin::text stamp from internal_tasks where bid=:b"
                    ),
                    {"b": bid},
                )
            }

    before = rows()
    buyer = cl.get("/api/v1/today").json()["buyers"][0]
    assert (
        cl.post(
            "/api/v1/today",
            json={
                "action": "snooze",
                "request_id": str(uuid4()),
                "version": buyer["version"],
                "buyer": buyer["id"],
            },
        ).status_code
        == 200
    )
    with database(Settings()).begin() as c:
        test_access.scope(c, cl, bid)
        assert not c.scalar(
            text("select count(action) from internal_tasks where bid=:b"), {"b": bid}
        )
    assert worker.process(jobs, take(jobs), lambda: BEFORE)
    del before[UUID(buyer["id"])]
    assert len(before) == 2 and rows() == before
