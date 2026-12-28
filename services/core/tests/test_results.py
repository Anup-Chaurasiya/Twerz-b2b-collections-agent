import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Any
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
import test_access
from sqlalchemy import Engine, event, text
from test_access import client, first, join
from test_bank import POST, URL, preview
from test_imports import CSV, commit, confirmation, teammate, upload
from test_issues import png

from twerz.adapters.database import database
from twerz.api import create_app
from twerz.config import WorkerSettings
from twerz.results import build_one, safe_cell

R = "/api/v1/results"


@pytest.mark.usefixtures("bucket")
def test_results(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 14, 9, tzinfo=UTC)
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: create_app(lambda: now, test_scanner=lambda data: data == png()),
    )
    o = client()
    bid = join(o, first(admin))
    op = teammate(o, bid, "operator")
    commit(o, upload(o, CSV.splitlines()[0] + "\n" + CSV.splitlines()[1] + "\n"))
    a, b, c = [x["invoice"] for x in commit(o, upload(o))["rows"]]
    assert o.get(R).status_code == 200
    worker = database(WorkerSettings())

    def command() -> dict[str, object]:
        return {
            "request_id": str(uuid4()),
            "version": o.get(R).json()["version"],
            "business": bid,
        }

    body = dict(**command(), day="2026-12-14")
    assert op.post(R + "/freeze", json=body).status_code == 403
    now = now.replace(hour=18, minute=30)
    assert o.post(R + "/freeze", json=body).status_code == 409
    body["day"] = "2026-12-15"
    assert o.post(R + "/freeze", json=body).status_code == 200
    assert o.post(R + "/freeze", json=body).status_code == 200
    assert o.get(R).json()["opening"] == "35000000"
    now = datetime(2026, 12, 15, 9, tzinfo=UTC)
    earlier = {
        "action": "promise",
        "invoice": b,
        "amount": "5000000",
        "day": "2026-12-17",
        "version": command()["version"],
        "request_id": str(uuid4()),
        "evidence": "Original",
    }
    assert o.post(POST, json=earlier).status_code == 200
    assert (
        o.post(
            POST,
            json={
                "action": "promise",
                "invoice": b,
                "amount": "5000000",
                "day": "2026-12-18",
                "version": command()["version"],
                "request_id": str(uuid4()),
                "evidence": "Friday promise",
            },
        ).status_code
        == 200
    )
    assert o.get(R).json()["totals"]["cash"] == "0"
    now += timedelta(days=3)
    assert o.get(R).json()["totals"] is None
    commit(o, upload(o, CSV.replace("2026-12-14", "2026-12-18")))
    p = preview(o)
    assert (
        o.post(URL + "/" + p["id"] + "/commit", json=confirmation(p)).status_code == 200
    )
    for n, (i, v) in enumerate([(a, 10000000), (b, 3000000)], 1):
        key = str(uuid4())
        if n == 1:
            first_key = key
        assert (
            o.post(
                POST,
                json={
                    "action": "receipt",
                    "invoice": i,
                    "request_id": key,
                    "version": command()["version"],
                    "day": "2026-12-18",
                    "amount": str(v),
                    "splits": {i: str(v)},
                    "account": "TEST-ACCOUNT",
                    "transaction": f"DEMO-R{n}",
                    "evidence": "verified",
                },
            ).status_code
            == 200
        )
    data = o.get(R).json()
    assert (
        int(data["totals"]["cash"])
        == sum(int(x["cash"]) for x in data["rows"])
        == 13000000
    )
    assert (
        int(data["totals"]["principal"]) == sum([24000000, 8000000, 3000000]) - 13000000
    )
    assert data["totals"]["unresolved"] == "3000000"
    assert data["totals"]["recovered"] == data["totals"]["week"] == "13000000"
    assert data["totals"]["gross"] == "16000000"
    assert data["totals"]["due"] == "2000000"
    assert data["totals"]["missed"] == "0"
    other = client()
    join(other, first(admin))
    req = dict(**command(), invoice=a)
    path = R + "/exports"
    assert other.post(path, json=req).status_code in (403, 404)
    with ThreadPoolExecutor(2) as pool:
        assert list(
            pool.map(lambda _: o.post(path, json=req).status_code, range(2))
        ) == [200, 200]
    assert len(o.get(R).json()["packages"]) == 1
    assert o.post(path, json={**req, "invoice": b}).status_code == 409
    with worker.connect() as conn:
        assert conn.scalar(text("select job from next_package(:t)"), {"t": now})
        conn.rollback()
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: build_one(worker, lambda: now), range(2))) == [
            False,
            True,
        ]

    def download(k: str) -> bytes:
        ticket = o.post(path + "/" + k + "/ticket").json()
        assert other.post(path + "/download", json=ticket).status_code == 404
        res = o.post(path + "/download", json=ticket)
        assert res.status_code == 200
        assert o.post(path + "/download", json=ticket).status_code == 404
        return res.content

    k = str(req["request_id"])
    old = download(k)
    assert b"challan" in ZipFile(BytesIO(old)).read("index.html")
    assert (
        o.post(
            POST,
            json={
                "action": "reverse",
                "target": first_key,
                "invoice": a,
                "request_id": str(uuid4()),
                "version": command()["version"],
                "evidence": "reversal",
            },
        ).status_code
        == 200
    )
    assert o.get(R).json()["totals"]["principal"] == "32000000"
    assert download(k) == old
    assert o.get(R).json()["totals"]["recovered"] == "3000000"
    issue = str(uuid4())
    assert (
        o.post(
            "/api/v1/issues",
            json={
                "action": "open",
                "reason": "Missing signed challan",
                "request_id": issue,
                "invoice": a,
                "version": command()["version"],
            },
        ).status_code
        == 200
    )
    members = o.get("/api/v1/invoices/" + a).json()["members"]
    assert (
        o.post(
            "/api/v1/issues",
            json={
                "action": "assign",
                "issue": issue,
                "assignee": next(iter(members)),
                "invoice": a,
                "deadline": "2026-12-20",
                "note": "Check proof",
                "version": command()["version"],
                "request_id": str(uuid4()),
            },
        ).status_code
        == 200
    )
    meta: dict[str, object] = {
        "action": "attach",
        "issue": issue,
        "bill": "DEMO-240",
        "buyer": "A",
        "invoice": a,
        "request_id": str(uuid4()),
        "version": command()["version"],
        "note": "proof",
    }
    assert (
        o.post(
            "/api/v1/issues/proof",
            content=png(),
            headers={"Content-Type": "image/png", "X-Proof-Metadata": json.dumps(meta)},
        ).status_code
        == 200
    )
    doc = str(meta["request_id"])
    ticket = o.post("/api/v1/issues/ticket/" + doc).json()
    assert o.post("/api/v1/issues/read", json=ticket).content == png()
    assert (
        o.post(
            "/api/v1/issues",
            json={
                "action": "preview",
                "invoice": a,
                "issue": issue,
                "document": doc,
                "note": "Checked",
                "check": "Signed challan verified",
                "request_id": str(uuid4()),
                "version": command()["version"],
            },
        ).status_code
        == 200
    )
    replacement = dict(meta, request_id=str(uuid4()), version=command()["version"])
    assert (
        o.post(
            "/api/v1/issues/proof",
            content=png(),
            headers={
                "Content-Type": "image/png",
                "X-Proof-Metadata": json.dumps(replacement),
            },
        ).status_code
        == 200
    )
    req = dict(**command(), invoice=a)
    assert o.post(path, json=req).status_code == 200
    assert build_one(worker, lambda: now)
    z = ZipFile(BytesIO(download(str(req["request_id"]))))
    regenerated = json.loads(z.read("case.json"))
    assert regenerated["unverified_documents"] == [
        f"originals/{replacement['request_id']}.png"
    ]
    assert "signed delivery challan verification" in regenerated["missing"]
    assert regenerated["journal"][-1]["action"] == "reverse"
    assert regenerated["invoice"]["current"]["principal"] == "24000000"
    assert not any(".." in name or name.startswith("/") for name in z.namelist())
    assert z.read("originals/" + str(meta["request_id"]) + ".png") == png()
    manifest = json.loads(z.read("manifest.json"))
    assert manifest == {
        f: hashlib.sha256(z.read(f)).hexdigest()
        for f in z.namelist()
        if f != "manifest.json"
    }
    ticket = o.post(path + "/" + k + "/ticket").json()
    now += timedelta(minutes=2)
    assert o.post(path + "/download", json=ticket).status_code == 404
    now += timedelta(days=1)
    assert o.get(R).json()["totals"]["missed"] == "2000000"
    assert (
        o.post(
            POST,
            json=dict(
                earlier,
                day="2026-12-22",
                request_id=str(uuid4()),
                version=command()["version"],
            ),
        ).status_code
        == 200
    )
    assert o.get(R).json()["totals"]["missed"] == "2000000"
    commit(
        o, upload(o, CSV.replace("DEMO,", "OTHER,").replace("2026-12-14", "2026-12-18"))
    )
    current = o.get(R).json()
    assert current["opening"] == "35000000"
    assert len([x for x in current["rows"] if x["group"] == "New"]) == 3
    # R3 also holds C for bank review without allocating its credit.
    assert {x["invoice"] for x in current["rows"] if x["held"]} == {a, c}
    assert current["totals"]["held"] == "27000000"
    now += timedelta(days=7)
    assert o.post(path + "/" + k + "/ticket").status_code == 404
    build_one(worker, lambda: now)
    ready = dict(**command(), invoice=a)
    assert o.post(path, json=ready).status_code == 200
    assert build_one(worker, lambda: now)
    revoked_ticket = o.post(path + "/" + str(ready["request_id"]) + "/ticket").json()
    assert o.post(path, json=dict(**command(), invoice=a)).status_code == 200
    with admin.begin() as conn:
        conn.execute(
            text("update memberships set active=false where bid=:bid and role='owner'"),
            {"bid": bid},
        )
    assert o.post(path + "/download", json=revoked_ticket).status_code in (401, 403)
    build_one(worker, lambda: now)
    now += timedelta(days=7)
    build_one(worker, lambda: now)
    with admin.begin() as conn:
        assert not conn.scalar(
            text(
                "select count(*) from case_packages where bid=:bid and (artifact is not null or snapshot is not null)"
            ),
            {"bid": bid},
        )
        assert (
            conn.scalar(
                text(
                    "select count(*) from case_packages where bid=:bid and state='denied'"
                ),
                {"bid": bid},
            )
            == 1
        )


@pytest.mark.usefixtures("bucket")
def test_export_recovery(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 14, 9, tzinfo=UTC)
    monkeypatch.setattr(test_access, "create_app", lambda: create_app(lambda: now))
    o = client()
    bid = join(o, first(admin))
    invoice = commit(o, upload(o))["rows"][0]["invoice"]
    worker = database(WorkerSettings())

    def queue() -> str:
        key = str(uuid4())
        assert (
            o.post(
                R + "/exports",
                json={
                    "request_id": key,
                    "invoice": invoice,
                    "business": bid,
                    "version": o.get(R).json()["version"],
                },
            ).status_code
            == 200
        )
        return key

    old = queue()
    assert build_one(worker, lambda: now)
    with admin.begin() as c:
        c.execute(
            text("update case_packages set legal_hold=true where bid=:b and id=:k"),
            {"b": bid, "k": old},
        )
    from twerz import objects

    def present() -> bool:
        return bool(
            objects.client().list_objects_v2(
                Bucket="fictional-source",
                Prefix=f"{bid}/exports/{old.replace('-', '')}/",
            )["KeyCount"]
        )

    assert present()
    ticket = o.post(f"{R}/exports/{old}/ticket").json()
    fetch = objects.get

    def slow_get(b: UUID, kind: str, data: bytes) -> bytes:
        nonlocal now
        now += timedelta(minutes=2)
        return fetch(b, kind, data)

    with monkeypatch.context() as patch:
        patch.setattr(objects, "get", slow_get)
        assert o.post(R + "/exports/download", json=ticket).status_code == 404
    abandoned = queue()
    now += timedelta(days=7)
    assert o.post(R + "/exports/" + old + "/ticket").status_code == 404
    bad = queue()
    now += timedelta(seconds=1)
    good = queue()
    failures = 0

    @event.listens_for(worker, "before_cursor_execute", retval=True)
    def fail_write(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> tuple[str, Any]:
        nonlocal failures
        if "finish_package" in statement and str(parameters["k"]) == bad:
            failures += 1
            return "select 1/0", {}
        return statement, parameters

    foreign = uuid4()
    with admin.begin() as c:
        c.execute(
            text("insert into object_cleanup(bid,id,ref) values(:b,:k,:ref)"),
            {"b": foreign, "k": uuid4(), "ref": b"fixture"},
        )
    attempts: list[UUID] = []

    def blocked(b: UUID, ref: bytes) -> None:
        attempts.append(b)
        raise objects.Unavailable()

    with monkeypatch.context() as patch:
        patch.setattr(objects, "remove", blocked)
        assert build_one(worker, lambda: now)
        assert build_one(worker, lambda: now)
        assert attempts == [foreign]
    with admin.begin() as c:
        c.execute(text("delete from object_cleanup where bid=:b"), {"b": foreign})
    assert failures == 1
    assert not build_one(worker, lambda: now)

    def clock() -> datetime:
        return now

    for _ in range(2):
        now += timedelta(minutes=5)
        assert build_one(worker, clock)
    assert not build_one(worker, lambda: now)
    assert failures == 3
    assert present()
    with admin.begin() as c:
        assert c.scalar(
            text(
                "select artifact is not null from case_packages where bid=:b and id=:k and legal_hold"
            ),
            {"b": bid, "k": old},
        )
        assert (
            c.scalar(
                text("select state from case_packages where bid=:b and id=:k"),
                {"b": bid, "k": abandoned},
            )
            == "expired"
        )
        c.execute(
            text("update case_packages set legal_hold=false where bid=:b and id=:k"),
            {"b": bid, "k": old},
        )
    assert not build_one(worker, clock)
    assert not present()
    with admin.connect() as conn:
        states = {
            str(r.id): r.state
            for r in conn.execute(
                text(
                    "select id,state from case_packages where bid=:b and snapshot is null "
                    "and (artifact is not null)=(state='ready')"
                ),
                {"b": bid},
            )
        }
    assert states == {
        old: "expired",
        abandoned: "expired",
        bad: "failed",
        good: "ready",
    }


def test_csv_cells() -> None:
    for value in ("=1+1", "  -1", "@SUM(A1)", "\t+1", "＋1", "\n=1"):
        assert safe_cell(value) == "'" + value
    assert safe_cell("DEMO-240") == "DEMO-240"
