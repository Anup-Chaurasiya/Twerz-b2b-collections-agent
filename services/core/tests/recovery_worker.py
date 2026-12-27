"""Explicit synthetic restore drill using pg_dump and pg_restore on loopback."""

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import test_access
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from test_access import client, first, join
from test_imports import commit, upload
from test_issues import png

from twerz import worker
from twerz.adapters.database import database
from twerz.api import create_app
from twerz.backup import backup, restore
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
    assert not state["paused"]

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
    from hashlib import sha256

    def totals(engine: Engine) -> tuple[int, bytes]:
        with engine.connect() as conn:
            paid = conn.scalar(
                text(
                    "select sum((entry->>'amount')::bigint) from collection_events where bid=:b and action='receipt'"
                ),
                {"b": bid},
            )
            proof = conn.scalar(
                text("select content from issue_proofs where bid=:b"), {"b": bid}
            )
            assert paid == 10000 and proof
            return int(paid), sha256(proof).digest()

    key = Fernet.generate_key()
    archive = backup(s, key)
    with pytest.raises(InvalidToken):
        restore(s, admin, key, archive[:-16])
    target = restore(s, admin, key, archive)
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        try:
            monkeypatch.setenv("TWERZ_DB_NAME", target)
            restored = database(Admin())
            assert before == snapshot(restored)
            assert totals(admin) == totals(restored)
            from twerz.config import Settings

            for blocked in (
                database(WorkerSettings()),
                database(Settings()),
                database(Settings(), identity=True),
            ):
                with pytest.raises(OperationalError):
                    blocked.connect()
            # Exercise a populated rollback and forward upgrade in the isolated copy.
            cfg = Config("alembic.ini")
            command.downgrade(cfg, "0013")
            command.upgrade(cfg, "head")
            command.downgrade(cfg, "0010a")
            command.upgrade(cfg, "head")
            after = snapshot(restored)
            for relation in (
                "work_controls",
                "work_attempts",
                "collection_events",
                "memberships",
                "issue_proofs",
                "audit_events",
                "outbox",
            ):
                assert before[relation] == after[relation]
            with pytest.raises(OperationalError):
                database(WorkerSettings()).connect()
            # Only a synthetic copy with an empty submission history may resume.
            with restored.begin() as copy_db:
                assert copy_db.scalar(text("select count(*) from mail_events")) == 0
                copy_db.execute(
                    text("update work_queue set due_at=now() where bid=:b"), {"b": bid}
                )
            db.exec_driver_sql(f"grant connect on database {target} to twerz_worker")
            resumed = database(WorkerSettings())
            lease = worker.claim(resumed)
            assert lease and worker.process(resumed, lease, lambda: now)
            assert totals(admin) == totals(restored)
            assert before == snapshot(admin)
        finally:
            db.exec_driver_sql(f"drop database {target} with (force)")
