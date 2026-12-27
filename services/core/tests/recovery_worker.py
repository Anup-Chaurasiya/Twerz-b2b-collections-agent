"""Explicit synthetic restore drill using pg_dump and pg_restore on loopback."""

import json
import os
import subprocess
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import test_access
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from test_access import client, first, join
from test_imports import commit, upload
from test_issues import png

from twerz import worker
from twerz.adapters.database import database
from twerz.api import create_app
from twerz.config import Admin, WorkerSettings


def test_restore(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    s = Admin()
    assert s.env == "test" and s.db_name.startswith("twerz_test_")
    assert s.db_host == "127.0.0.1" and admin.url.database == s.db_name
    now = datetime(2040, 12, 16, 8, tzinfo=UTC)
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: create_app(lambda: now, test_scanner=lambda data: data == png()),
    )
    cl = client()
    bid = join(cl, first(admin))
    inv = commit(cl, upload(cl))["rows"][2]["invoice"]

    def version() -> int:
        return int(cl.get("/api/v1/invoices/" + inv).json()["version"])

    receipt = {
        "request_id": str(uuid4()),
        "action": "receipt",
        "invoice": inv,
        "amount": "10000",
        "day": "2040-12-15",
        "evidence": "synthetic",
        "transaction": "fixture",
        "account": "bank",
        "splits": {inv: "10000"},
        "version": version(),
    }
    assert cl.post("/api/v1/collections", json=receipt).status_code == 200
    issue = str(uuid4())
    assert (
        cl.post(
            "/api/v1/issues",
            json={
                "action": "open",
                "invoice": inv,
                "reason": "Missing signed challan",
                "request_id": issue,
                "version": version(),
            },
        ).status_code
        == 200
    )
    assignee = next(iter(cl.get("/api/v1/invoices/" + inv).json()["members"]))
    assert (
        cl.post(
            "/api/v1/issues",
            json={
                "action": "assign",
                "invoice": inv,
                "issue": issue,
                "assignee": assignee,
                "note": "Synthetic",
                "deadline": "2040-12-17",
                "request_id": str(uuid4()),
                "version": version(),
            },
        ).status_code
        == 200
    )
    meta = {
        "action": "attach",
        "invoice": inv,
        "issue": issue,
        "bill": "DEMO-030",
        "buyer": "C",
        "request_id": str(uuid4()),
        "version": version(),
        "note": "synthetic",
    }
    assert (
        cl.post(
            "/api/v1/issues/proof",
            headers={"Content-Type": "image/png", "X-Proof-Metadata": json.dumps(meta)},
            content=png(),
        ).status_code
        == 200
    )
    jobs = database(WorkerSettings())
    with admin.begin() as c:
        c.execute(text("update work_queue set paused=true where bid<>:b"), {"b": bid})
    token = worker.claim(jobs)
    assert token and worker.process(jobs, token, lambda: now)
    state = cl.get("/api/v1/worker").json()
    assert state["summary"]["outstanding"] == "34990000"
    assert (
        cl.post(
            "/api/v1/worker",
            json={
                "action": "pause",
                "version": state["version"],
                "reason": "Restore test",
                "request_id": str(uuid4()),
            },
        ).status_code
        == 200
    )

    # All rows, including private proof bytes, must survive unchanged.
    def snapshot(engine: Engine) -> dict[str, list[object]]:
        with engine.connect() as db:
            return {
                name: list(
                    db.execute(
                        text(f"select * from {name} where bid=:b order by 1,2"),
                        {"b": bid},
                    )
                )
                for name in (
                    "work_queue",
                    "owner_days",
                    "internal_tasks",
                    "work_attempts",
                    "work_controls",
                    "memberships",
                    "outbox",
                    "audit_events",
                    "collection_events",
                    "issue_proofs",
                )
            }

    before = snapshot(admin)
    assert before["issue_proofs"] and before["work_attempts"]
    target = "twerz_test_" + uuid4().hex
    env = {**os.environ, "PGPASSWORD": s.db_password.get_secret_value()}
    args = ["-h", "127.0.0.1", "-p", "55432", "-U", "twerz", "-w"]
    archive = subprocess.run(
        ["pg_dump", *args, "-Fc", "-d", s.db_name],
        env=env,
        capture_output=True,
        check=True,
    ).stdout
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        db.exec_driver_sql(f"create database {target}")
        try:
            subprocess.run(
                [
                    "pg_restore",
                    *args,
                    "--exit-on-error",
                    "--single-transaction",
                    "-d",
                    target,
                ],
                input=archive,
                env=env,
                check=True,
            )
            monkeypatch.setenv("TWERZ_DB_NAME", target)
            restored = database(Admin())
            assert before == snapshot(restored)
            assert worker.claim(database(WorkerSettings())) is None
            # Exercise a populated rollback and forward upgrade in the isolated copy.
            cfg = Config("alembic.ini")
            command.downgrade(cfg, "0010")
            command.upgrade(cfg, "head")
            after = snapshot(restored)
            for key in (
                "work_controls",
                "work_attempts",
                "collection_events",
                "memberships",
                "issue_proofs",
                "audit_events",
                "outbox",
            ):
                assert before[key] == after[key]
            assert worker.claim(database(WorkerSettings())) is None
            live = cl.get("/api/v1/worker").json()
            assert live["paused"]
            # Only the isolated copy is resumed; the original stays paused.
            monkeypatch.setattr(
                test_access, "create_app", lambda: create_app(lambda: now)
            )
            copy = client()
            assert (
                copy.post("/api/v1/select", json={"business": bid}).status_code == 200
            )
            test_access.refresh(copy)
            assert (
                copy.post(
                    "/api/v1/worker",
                    json={
                        "action": "resume",
                        "version": live["version"],
                        "reason": "Synthetic verification",
                        "request_id": str(uuid4()),
                    },
                ).status_code
                == 200
            )
            copy_jobs = database(WorkerSettings())
            token = worker.claim(copy_jobs)
            assert token and worker.process(copy_jobs, token, lambda: now)
            assert (
                copy.get("/api/v1/worker").json()["summary"]["outstanding"]
                == "34990000"
            )
            assert before == snapshot(admin)
        finally:
            db.exec_driver_sql(f"drop database {target} with (force)")
