"""Opt-in PostgreSQL load and recovery drill. Only the disposable pytest database."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from time import perf_counter
from uuid import UUID, uuid4

import pytest
import test_access
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text
from test_access import client, first, join, scope
from test_imports import CSV, commit, upload

from twerz import worker
from twerz.adapters.database import database
from twerz.api import create_app
from twerz.config import Settings, WorkerSettings

NOW = datetime(2040, 12, 16, 8, tzinfo=UTC)


def seed(admin: Engine, cl: TestClient, bid: str, n: int) -> UUID:
    assert Settings().env == "test" and Settings().db_name.startswith("twerz_test_")
    assert 0 < n <= 10000
    # Import one real API batch to establish valid preview and commit provenance.
    preview = commit(
        cl,
        upload(
            cl,
            CSV.replace("2026", "2040").splitlines()[0]
            + "\nDEMO,B0,INV0,2040-11-02,2040-12-02,2400.00,2400.00,2040-12-14\n",
        ),
    )
    invoice = UUID(preview["rows"][0]["invoice"])
    # Bulk seed equivalent trusted openings for the worker, avoiding timing CSV parsing.
    with admin.begin() as c:
        scope(c, cl, bid)
        for lo in range(1, n, 500):
            args = {
                "b": bid,
                "lo": lo,
                "hi": min(lo + 499, n - 1),
                "batch": preview["id"],
            }
            c.execute(
                text("""insert into buyers(bid,source_company,source_id,name)
              select :b,'DEMO','B'||i,'B'||i from generate_series(cast(:lo as int),cast(:hi as int)) i"""),
                args,
            )
            c.execute(
                text("""insert into invoices(bid,id,company,buyer,fy,bill)
              select :b,gen_random_uuid(),'DEMO',id,2040,'INV'||i
              from generate_series(cast(:lo as int),cast(:hi as int)) i join buyers on bid=:b and source_id='B'||i"""),
                args,
            )
            c.execute(
                text("""insert into source_rows(bid,company,batch,invoice,line,status,issued,due,original,principal)
              select :b,'DEMO',:batch,id,i+2,'new','2040-11-02','2040-12-02',240000,240000
              from generate_series(cast(:lo as int),cast(:hi as int)) i join invoices on bid=:b and bill='INV'||i"""),
                args,
            )
            c.execute(
                text("""insert into invoice_snapshots(bid,invoice,version,batch)
              select :b,id,1,:batch from generate_series(cast(:lo as int),cast(:hi as int)) i join invoices on bid=:b and bill='INV'||i"""),
                args,
            )
        for cmd, amount in [("promise", "10000"), ("receipt", "5000")]:
            for lo in range(0, n, 500):
                c.execute(
                    text("""
            insert into collection_events(bid,request_id,invoice,actor,fingerprint,action,account,txn,entry)
            select bid,req,id,actor,req::text,cmd,case when cmd='receipt' then 'bank' end, case when cmd='receipt' then bill end,
              jsonb_build_object('invoice',id,'request_id',req,'version',1,'actor',actor,'evidence','synthetic',
                'at',case when cmd='promise' then '2040-12-14T06:00:00Z' else '2040-12-15T07:00:00Z' end,
                'action',cmd,'amount',cast(:amount as text),'day','2040-12-15',
                'account',case when cmd='receipt' then 'bank' else '' end,'transaction',case when cmd='receipt' then bill else '' end,
                'splits',case when cmd='receipt' then jsonb_build_object(id::text,cast(:amount as text)) else '{}'::jsonb end)
            from (select bid,id,bill,gen_random_uuid() req,books_actor() actor,cast(:cmd as text) cmd from invoices join generate_series(cast(:lo as int),cast(:hi as int)) i on bill='INV'||i where bid=:b) src

            """),
                    {
                        "b": bid,
                        "cmd": cmd,
                        "amount": amount,
                        "lo": lo,
                        "hi": min(lo + 499, n - 1),
                    },
                )
    return invoice


@pytest.mark.parametrize("n", [1000, 5000, 10000])
def test_scale(admin: Engine, monkeypatch: pytest.MonkeyPatch, n: int) -> None:
    app = create_app(lambda: NOW)
    monkeypatch.setattr(test_access, "create_app", lambda: app)
    cl = client()
    with admin.begin() as c:
        c.execute(text("update work_queue set paused=true"))
    bid = join(cl, first(admin))
    inv = seed(admin, cl, bid, n)
    jobs = database(WorkerSettings())
    with admin.begin() as c:
        for table in (
            "buyers",
            "invoices",
            "source_rows",
            "invoice_snapshots",
            "import_actions",
            "import_batches",
            "collection_events",
        ):
            if n != 10000:
                c.exec_driver_sql("analyze " + table)
    token = worker.claim(jobs)
    assert token
    start = perf_counter()
    plan = worker.plan(jobs, token, lambda: NOW)
    elapsed = perf_counter() - start
    assert plan
    with jobs.begin() as c:
        assert worker.refresh(c, plan, lambda: NOW)
    print(f"{n} plan={elapsed:.3f}s refresh={perf_counter() - start:.3f}s", flush=True)
    state = cl.get("/api/v1/worker").json()
    assert state["summary"]["outstanding"] == str(235000 * n)
    assert state["summary"]["missed"] == state["summary"]["reviews"] == n
    assert state["summary"]["actions"] == {"refresh": n}
    with jobs.begin() as c:
        queue_bytes = c.scalar(text("select queue_bytes from queue_health()"))
    with admin.begin() as c:
        db_bytes = c.scalar(text("select pg_database_size(current_database())"))
    print(f"fixture database={db_bytes} bytes queue={queue_bytes} bytes", flush=True)
    if n < 10000:
        if os.environ.get("TWERZ_BROKER_SMOKE") == "1":
            from compare_broker import compare

            compare(admin, jobs, bid, NOW)
        return
    start = perf_counter()
    res = cl.get("/api/v1/today")
    assert res.status_code == 200
    print(
        f"cold today={perf_counter() - start:.3f}s bytes={len(res.content)}", flush=True
    )
    assert len(res.json()["buyers"]) == n
    readers = [client() for _ in range(20)]
    for reader in readers:
        assert reader.post("/api/v1/select", json={"business": bid}).status_code == 200

    def read(reader: TestClient) -> float:
        start = perf_counter()
        result = reader.get("/api/v1/today")
        assert result.status_code == 200 and len(result.content) == len(res.content)
        return perf_counter() - start

    # Each wave starts during a full-size import preview. Keep approved books
    # unchanged until the payment race below.
    data = (
        CSV.splitlines()[0]
        + "\n"
        + "".join(
            f"DEMO,B{i},INV{i},2040-11-02,2040-12-02,2400.00,2350.00,2040-12-15\n"
            for i in range(1000)
        )
    )
    importing = Event()

    def import_started(
        _c: object, _cursor: object, statement: str, *args: object
    ) -> None:
        if "as buyer_id" in statement:
            importing.set()

    event.listen(Engine, "before_cursor_execute", import_started)
    durations: list[float] = []
    try:
        with ThreadPoolExecutor(21) as pool:
            for _ in range(3):
                importing.clear()
                preview = pool.submit(upload, cl, data)
                assert importing.wait(15)
                durations.extend(pool.map(read, readers))
                assert preview.result()["version"] == res.json()["revision"]
    finally:
        event.remove(Engine, "before_cursor_execute", import_started)
    durations.sort()
    print(
        f"3 x 20 readers during previews p95={durations[56]:.3f}s max={durations[-1]:.3f}s",
        flush=True,
    )
    with admin.begin() as c:
        c.execute(text("update work_queue set due_at=now() where bid=:b"), {"b": bid})
    token = worker.claim(jobs)
    assert token
    reading = Event()

    def read_started(
        _c: object, _cursor: object, statement: str, *args: object
    ) -> None:
        if "select work_generation()" in statement:
            reading.set()

    event.listen(jobs, "after_cursor_execute", read_started)
    revision = res.json()["revision"]
    with ThreadPoolExecutor(1) as pool:
        refresh = pool.submit(worker.process, jobs, token, lambda: NOW)
        assert reading.wait(10)
        start = perf_counter()
        response = cl.post(
            "/api/v1/collections",
            json={
                "action": "receipt",
                "invoice": str(inv),
                "amount": "3000",
                "transaction": "extra",
                "account": "bank",
                "day": "2040-12-16",
                "splits": {str(inv): "3000"},
                "version": revision,
                "request_id": str(uuid4()),
                "evidence": "synthetic",
            },
        )
        assert response.status_code == 200, response.status_code
        assert cl.get("/api/v1/worker").json()["summary"] is None
        print(f"receipt during refresh={perf_counter() - start:.3f}s", flush=True)
        assert not refresh.result()
    event.remove(jobs, "after_cursor_execute", read_started)
    assert cl.get("/api/v1/worker").json()["attempts"] == 0
    assert cl.get("/api/v1/today").json()["revision"] == res.json()["revision"] + 1
    token = worker.claim(jobs)
    assert token
    retry = worker.plan(jobs, token, lambda: NOW)
    assert retry
    with jobs.begin() as c:
        assert worker.refresh(c, retry, lambda: NOW)
    assert cl.get("/api/v1/worker").json()["summary"]["outstanding"] == str(
        235000 * n - 3000
    )
    if os.environ.get("TWERZ_COMPARE_BROKER") == "1":
        from compare_broker import compare

        compare(admin, jobs, bid, NOW)
        assert cl.get("/api/v1/worker").json()["summary"]["outstanding"] == str(
            235000 * n - 3000
        )
