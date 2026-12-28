"""Explicit synthetic restore drill using pg_dump and pg_restore on loopback."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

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

from twerz import objects, results, worker
from twerz.adapters.database import database
from twerz.api import create_app
from twerz.backup import backup, restore
from twerz.config import Admin, WorkerSettings


@pytest.mark.usefixtures("bucket")
@pytest.mark.parametrize("external", [False, True])
def test_restore(
    admin: Engine, monkeypatch: pytest.MonkeyPatch, external: bool
) -> None:
    if not external:
        monkeypatch.delenv("TWERZ_BUCKET")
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
    if external:
        package = str(uuid4())
        assert (
            cl.post(
                "/api/v1/results/exports",
                json={
                    "business": bid,
                    "invoice": inv,
                    "version": version(),
                    "request_id": package,
                },
            ).status_code
            == 200
        )
        assert results.build_one(jobs, lambda: now)
        storage = objects.client()
        storage.create_bucket(Bucket="fictional-restore")
        copies = storage.list_objects_v2(Bucket="fictional-source")["Contents"]
        assert len(copies) == 2
        for item in copies:
            storage.copy_object(
                Bucket="fictional-restore",
                Key=item["Key"],
                CopySource={"Bucket": "fictional-source", "Key": item["Key"]},
            )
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
        return int(paid), sha256(objects.get(UUID(str(bid)), "proofs", proof)).digest()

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
            if external:
                monkeypatch.setenv("TWERZ_BUCKET", "fictional-restore")
                # Rehydrate only the isolated copy before testing legacy rollback.
                with restored.connect() as conn:
                    proof_ref = conn.scalar(
                        text("select content from issue_proofs where bid=:b"),
                        {"b": bid},
                    )
                    zip_ref = conn.scalar(
                        text("select artifact from case_packages where bid=:b"),
                        {"b": bid},
                    )
                proof_bytes = objects.get(UUID(str(bid)), "proofs", proof_ref)
                zip_bytes = objects.get(UUID(str(bid)), "exports", zip_ref)
                assert proof_bytes == png() and zip_bytes.startswith(b"PK")
                # Exercise retention in a rollback-only transaction on the restored copy.
                with restored.connect() as conn:
                    params = {"b": bid, "k": package}
                    for held in (True, False):
                        conn.execute(
                            text(
                                "update case_packages set legal_hold=:held where bid=:b and id=:k"
                            ),
                            dict(params, held=held),
                        )
                        conn.execute(
                            text("select expire_packages(:t + interval '8 days')"),
                            {"t": now},
                        )
                        queued = conn.scalar(
                            text(
                                "select ref from object_cleanup where bid=:b and id=:k"
                            ),
                            params,
                        )
                        assert queued == (None if held else zip_ref)
                    assert (
                        conn.scalar(
                            text("select content from issue_proofs where bid=:b"),
                            params,
                        )
                        == proof_ref
                    )
                    conn.rollback()
                from sqlalchemy.exc import DBAPIError

                with pytest.raises(DBAPIError, match="Restore object bytes"):
                    command.downgrade(Config("alembic.ini"), "0014a")
                with restored.begin() as conn:
                    conn.execute(
                        text("update issue_proofs set content=:v where bid=:b"),
                        {"v": proof_bytes, "b": bid},
                    )
                    conn.execute(
                        text("update case_packages set artifact=:v where bid=:b"),
                        {"v": zip_bytes, "b": bid},
                    )
            hydrated = snapshot(restored)
            # Exercise a populated rollback and forward upgrade in the isolated copy.
            cfg = Config("alembic.ini")
            command.downgrade(cfg, "0013")
            command.upgrade(cfg, "head")
            if external:
                with pytest.raises(DBAPIError, match="Preserve results history"):
                    command.downgrade(cfg, "0010a")
            else:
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
                assert hydrated[relation] == after[relation]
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
            # Cleanup can wait for PostgreSQL checkpoints on a busy Docker host.
            db.exec_driver_sql("set statement_timeout='30s'")
            try:
                db.exec_driver_sql(f"drop database {target} with (force)")
            finally:
                db.exec_driver_sql("reset statement_timeout")
