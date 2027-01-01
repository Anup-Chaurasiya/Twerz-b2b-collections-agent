from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import test_access
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_access import client, first, join
from test_imports import confirmation

from twerz.api import create_app

URL = "/api/v1/tally"


def paired(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, str]:
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: create_app(lambda: datetime(2026, 12, 22, 9, tzinfo=UTC)),
    )
    owner = client()
    bid = join(owner, first(admin))
    binding = {"business": bid, "company": "fixture-a"}
    issue = owner.post(
        URL,
        json={**binding, "version": 0, "action": "issue", "request_id": str(uuid4())},
    )
    with TestClient(owner.app) as device:
        assert (
            device.post(
                URL + "/device",
                headers={"Authorization": "Bearer " + issue.json()["code"]},
                json={**binding, "action": "pair", "request_id": str(uuid4())},
            ).status_code
            == 200
        )
    return owner, bid


def read(owner: TestClient, bid: str, revision: int = 1) -> dict[str, Any]:
    res = owner.post(
        URL + "/preview",
        json={
            "business": bid,
            "device": 2,
            "revision": revision,
            "request_id": str(uuid4()),
        },
    )
    assert res.status_code == 200, res.text
    data: dict[str, Any] = res.json()
    return data


def approve(owner: TestClient, bid: str, p: dict[str, Any]) -> dict[str, Any]:
    return {
        **confirmation(p),
        "business": bid,
        "device": 2,
        "batch": p["id"],
        "link_csv": True,
    }


# A populated newer module would stop the downgrade before the Tally guard.
def test_snapshot(
    empty_worker_db: None, admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import DBAPIError

    owner, bid = paired(admin, monkeypatch)
    p = read(owner, bid)
    assert p["file_total"] == "34000000"
    assert owner.get(URL, params={"business": bid}).json()["snapshot"] is None
    body = approve(owner, bid, p)
    for _ in range(2):
        assert owner.post(URL + "/confirm", json=body).status_code == 200
    assert owner.get(URL, params={"business": bid}).json()["snapshot"]
    with pytest.raises(DBAPIError, match="Preserve Tally page and import history"):
        command.downgrade(Config("alembic.ini"), "0024")
    repeat = read(owner, bid)
    assert all(row["status"] == "unchanged" for row in repeat["rows"])
    assert repeat["rows"][1]["current"]["principal"] == "7000000"
    assert (
        owner.post(URL + "/confirm", json=approve(owner, bid, repeat)).status_code
        == 200
    )
    with admin.connect() as c:
        assert (
            c.scalar(
                text("select count(*) from invoice_snapshots where bid=:b"), {"b": bid}
            )
            == 3
        )


def test_csv_overlap_and_bank(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_bank import POST, preview
    from test_bank import URL as bank_url
    from test_imports import CHANGED, commit, upload

    owner, bid = paired(admin, monkeypatch)
    opening = commit(owner, upload(owner, CHANGED))
    p = read(owner, bid)
    assert len(p["csv_overlap"]) == 3
    assert [line["invoice"] for line in p["rows"]] == [
        line["invoice"] for line in opening["rows"]
    ]
    body = approve(owner, bid, p)
    assert (
        owner.post(URL + "/confirm", json={**body, "link_csv": False}).status_code
        == 409
    )
    assert (
        owner.post(
            f"/api/v1/imports/{p['id']}/commit", json=confirmation(p)
        ).status_code
        == 409
    )
    assert owner.post(URL + "/confirm", json=body).status_code == 200
    bank = preview(owner)
    assert (
        owner.post(
            f"{bank_url}/{bank['id']}/commit", json=confirmation(bank)
        ).status_code
        == 200
    )
    stale = read(owner, bid, 2)
    assert stale["rows"][1]["status"] == "difference"
    invoice = p["rows"][1]["invoice"]
    assert (
        owner.post(
            POST,
            json={
                "action": "receipt",
                "amount": "3000000",
                "invoice": invoice,
                "day": "2026-12-18",
                "version": owner.get(bank_url).json()["version"],
                "account": "TEST-ACCOUNT",
                "transaction": "DEMO-R2",
                "evidence": "Verified statement",
                "request_id": str(uuid4()),
                "splits": {invoice: "3000000"},
            },
        ).status_code
        == 200
    )
    assert (
        owner.post(URL + "/confirm", json=approve(owner, bid, stale)).status_code == 409
    )
    for _ in range(2):
        p = read(owner, bid, 2)
        assert p["rows"][1]["status"] == "unchanged"
        assert p["tracked_total"] == "31000000"
        assert (
            owner.post(URL + "/confirm", json=approve(owner, bid, p)).status_code == 200
        )
        assert owner.get(bank_url).json()["allocated"] == "3000000"
        assert (
            owner.get(URL, params={"business": bid}).json()["snapshot"] == p["observed"]
        )
        assert not any(
            b["conflict"]
            for buyer in owner.get("/api/v1/today").json()["buyers"]
            for b in buyer["bills"]
        )
        bill = owner.get("/api/v1/invoices/" + invoice).json()
        assert bill["current"]["principal"] == "4000000"
        assert bill["opening_version"] == 1
        assert bill["history"][-1]["reported"]["principal"] == "7000000"


def test_pending_rescan_blocks_approved_simulation(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_imports import CHANGED, commit, upload
    from test_mail import URL as mail

    owner, bid = paired(admin, monkeypatch)
    opening = commit(owner, upload(owner, CHANGED.replace("2026-12-14", "2026-12-21")))
    invoice = opening["rows"][1]["invoice"]

    def act(action: str, **kw: Any) -> dict[str, Any]:
        thread = owner.post(mail + "/thread/" + invoice).json()
        response = owner.post(
            mail,
            json={
                "action": action,
                "invoice": invoice,
                "request_id": str(uuid4()),
                "version": thread["version"],
                "revision": thread["revision"],
                **kw,
            },
        )
        assert response.status_code == 200
        result: dict[str, Any] = response.json()
        return result

    act("policy", enabled=True)
    act("bank_check")
    act("grant", address="fixture@example.test")
    draft = act("preview", address="fixture@example.test", message="Hello team")
    approval = act("approve", target=draft["id"], fingerprint=draft["fingerprint"])
    assert approval["action"] == "approved"
    report = read(owner, bid, 5)
    assert report["rows"][1]["status"] == "difference"
    outcome = owner.post(mail + "/dispatch/" + approval["submission"]).json()
    assert outcome["action"] == "blocked"
    assert "stale records" in outcome["reasons"]
    assert owner.get(URL, params={"business": bid}).json()["snapshot"] is None


def test_changes_and_review(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, bid = paired(admin, monkeypatch)
    p = read(owner, bid)
    assert owner.post(URL + "/confirm", json=approve(owner, bid, p)).status_code == 200
    assert not any(
        bill["conflict"]
        for buyer in owner.get("/api/v1/today").json()["buyers"]
        for bill in buyer["bills"]
    )
    old = read(owner, bid, 2)
    assert [
        bill["bill"]
        for buyer in owner.get("/api/v1/today").json()["buyers"]
        for bill in buyer["bills"]
        if bill["conflict"]
    ] == ["DEMO-080"]
    changed = read(owner, bid, 3)
    assert (
        owner.post(URL + "/confirm", json=approve(owner, bid, old)).status_code == 409
    )
    assert changed["cancelled"] == [p["rows"][0]["invoice"]]
    assert sorted(x["status"] for x in changed["rows"]) == [
        "difference",
        "missing",
        "missing",
    ]
    assert (
        owner.post(URL + "/confirm", json=approve(owner, bid, changed)).status_code
        == 200
    )
    saved = owner.get("/api/v1/imports/" + changed["id"]).json()
    assert saved["cancelled"] == changed["cancelled"]
    assert saved["source"] == "fixture-a"
    # A confirmed observation is evidence, even when it cannot advance trust.
    assert owner.get(URL, params={"business": bid}).json()["snapshot"] == p["observed"]
    for row in p["rows"]:
        detail = owner.get("/api/v1/invoices/" + row["invoice"]).json()
        assert detail["current"]["principal"] == row["facts"]["principal"]
        assert detail["history"][0]["status"] in ("missing", "difference")
    assert (
        owner.get("/api/v1/today").json()["buyers"][0]["task"]["action"] == "reconcile"
    )
    blocked = read(owner, bid, 4)
    assert {x["reason"] for x in blocked["conflicts"]} >= {
        "Split voucher",
        "Missing source identity",
        "Credit note",
        "Negative balance",
        "Non-INR currency",
        "On-account receipt",
        "Advance",
        "Ambiguous bill reference",
        "Unsupported mode",
        "Check amounts, precision or dates",
    }
    assert (
        owner.post(URL + "/confirm", json=approve(owner, bid, blocked)).status_code
        == 409
    )
    assert owner.get(URL, params={"business": bid}).json()["snapshot"] == p["observed"]
    next_year = read(owner, bid, 5)
    assert len([r for r in next_year["rows"] if r["status"] == "new"]) == 1
    assert (
        owner.post(URL + "/confirm", json=approve(owner, bid, next_year)).status_code
        == 200
    )
    with admin.begin() as c:
        assert (
            c.scalar(
                text("select count(*) from invoices where bid=:b and bill='DEMO-080'"),
                {"b": bid},
            )
            == 2
        )


def test_checkpoint_and_revocation(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_imports import teammate

    from twerz import tally_imports

    owner, bid = paired(admin, monkeypatch)
    cmd = {"business": bid, "device": 2, "revision": 1, "request_id": str(uuid4())}
    viewer = teammate(owner, bid, "viewer")
    assert viewer.post(URL + "/preview", json=cmd).status_code == 403
    stranger = client()
    join(stranger, first(admin))
    assert stranger.post(URL + "/preview", json=cmd).status_code == 403
    original = tally_imports.stage

    def interrupt(*args: Any) -> None:
        original(*args)
        if args[3] == 1:
            raise RuntimeError("synthetic interruption")

    with monkeypatch.context() as patch:
        patch.setattr(tally_imports, "stage", interrupt)
        with pytest.raises(RuntimeError, match="synthetic interruption"):
            owner.post(URL + "/preview", json=cmd)
    with admin.connect() as c:
        assert (
            c.scalar(
                text("select count(*) from tally_pages where bid=:bid"), {"bid": bid}
            )
            == 1
        )
        assert not c.scalar(
            text("select count(*) from invoices where bid=:bid"), {"bid": bid}
        )
    p = owner.post(URL + "/preview", json=cmd).json()
    assert owner.post(URL + "/preview", json=cmd).json() == p
    with admin.connect() as c:
        assert (
            c.scalar(
                text("select count(*) from tally_pages where bid=:bid"), {"bid": bid}
            )
            == 2
        )
        assert (
            c.scalar(
                text(
                    "select count(*) from audit_events join outbox using(bid,id) where bid=:bid and event='tally_page'"
                ),
                {"bid": bid},
            )
            == 2
        )
    assert (
        owner.post(
            URL,
            json={
                "business": bid,
                "company": "fixture-a",
                "version": 2,
                "action": "revoke",
                "request_id": str(uuid4()),
            },
        ).status_code
        == 200
    )
    assert owner.post(URL + "/confirm", json=approve(owner, bid, p)).status_code == 403
    assert owner.post(URL + "/preview", json=cmd).status_code == 403


def test_concurrent_csv(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from test_imports import CHANGED, upload

    owner, bid = paired(admin, monkeypatch)
    csv = upload(owner, CHANGED)
    p = read(owner, bid)
    with ThreadPoolExecutor(2) as pool:
        one = pool.submit(owner.post, URL + "/confirm", json=approve(owner, bid, p))
        two = pool.submit(
            owner.post, f"/api/v1/imports/{csv['id']}/commit", json=confirmation(csv)
        )
        assert sorted([one.result().status_code, two.result().status_code]) == [
            200,
            409,
        ]
    with admin.connect() as c:
        assert (
            c.scalar(text("select count(*) from invoices where bid=:bid"), {"bid": bid})
            == 3
        )


def test_changed_export_and_corrupt_page(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from twerz import tally_source

    owner, bid = paired(admin, monkeypatch)
    p = read(owner, bid)
    body = approve(owner, bid, p)
    original = tally_source.snapshot("fixture-a", 1)
    amended = original.rows[1].model_copy(
        update={"alteration": 2, "outstanding": "60000.00"}
    )
    with monkeypatch.context() as patch:
        patch.setattr(
            tally_source,
            "snapshot",
            lambda *_: original.model_copy(
                update={"rows": (original.rows[0], amended, original.rows[2])}
            ),
        )
        assert owner.post(URL + "/confirm", json=body).status_code == 409
    with admin.begin() as c:
        c.execute(
            text("update tally_pages set checksum='broken' where bid=:b and part=1"),
            {"b": bid},
        )
    assert owner.post(URL + "/confirm", json=body).status_code == 409
    assert owner.get(URL, params={"business": bid}).json()["snapshot"] is None
    with admin.connect() as c:
        assert not c.scalar(
            text("select count(*) from invoices where bid=:b"), {"b": bid}
        )


def test_same_source_different_tenants(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_access import scope

    from twerz.adapters.database import database
    from twerz.config import Settings

    owner, a = paired(admin, monkeypatch)
    other, b = paired(admin, monkeypatch)
    p = read(owner, a)
    q = read(other, b)
    assert p["source_hash"] == q["source_hash"]
    assert p["rows"][0]["invoice"] != q["rows"][0]["invoice"]
    assert other.post(URL + "/confirm", json=approve(other, b, p)).status_code == 404
    assert owner.post(URL + "/confirm", json=approve(owner, a, p)).status_code == 200
    assert other.get(URL, params={"business": b}).json()["snapshot"] is None
    pool = database(Settings(), size=1)
    for cl, bid in ((owner, a), (other, b)):
        with pool.begin() as c:
            scope(c, cl, bid)
            assert [
                str(v) for v in c.scalars(text("select distinct bid from tally_pages"))
            ] == [bid]
    with pool.begin() as c:
        assert c.scalar(text("select count(*) from tally_pages")) == 0


def test_new_revision_cannot_rewind_preview_time(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from twerz import tally_source

    owner, bid = paired(admin, monkeypatch)
    read(owner, bid, 2)
    stale = tally_source.snapshot("fixture-a", 1).model_copy(update={"revision": 3})
    monkeypatch.setattr(tally_source, "snapshot", lambda *_: stale)
    assert (
        owner.post(
            URL + "/preview",
            json={
                "business": bid,
                "device": 2,
                "revision": 3,
                "request_id": str(uuid4()),
            },
        ).status_code
        == 409
    )


def test_closed_panel(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, bid = paired(admin, monkeypatch)
    p = read(owner, bid)
    assert owner.post(URL + "/confirm", json=approve(owner, bid, p)).status_code == 200
    body = {
        "business": bid,
        "device": 2,
        "revision": 1,
        "request_id": str(uuid4()),
        "schedule": True,
    }
    assert owner.post(URL + "/preview", json=body).status_code == 200

    from twerz import tally_imports

    app: Any = owner.app
    refresh = app.state.refresh
    now = refresh.clock()
    refresh.clock = lambda: now

    def count() -> int:
        with admin.connect() as c:
            return int(
                c.scalar(
                    text(
                        "select count(*) from import_actions where bid=:b and action='preview'"
                    ),
                    {"b": bid},
                )
                or 0
            )

    def state() -> dict[str, Any]:
        data: dict[str, Any] = owner.get(URL, params={"business": bid}).json()
        return data

    now += timedelta(seconds=59)
    refresh.tick()
    assert count() == 2
    now += timedelta(seconds=1)
    refresh.tick()
    assert count() == 3
    assert state()["refresh_id"] == body["request_id"]
    pause = {"business": bid, "generation": body["request_id"]}
    assert owner.post(URL + "/pause", json=pause).status_code == 200
    assert owner.post(URL + "/preview", json=body).status_code == 200
    assert not state()["refresh_id"]
    now += timedelta(minutes=1)
    refresh.tick()
    assert count() == 3
    again = {**body, "request_id": str(uuid4())}
    assert owner.post(URL + "/preview", json=again).status_code == 200
    assert owner.post(URL + "/pause", json=pause).status_code == 409
    attempts: list[UUID] = []

    def outage(*args: Any) -> None:
        attempts.append(args[-1].request_id)
        raise OSError("private")

    with monkeypatch.context() as patch:
        patch.setattr(tally_imports, "scan", outage)
        for expected, delay in enumerate((60, 5, 10, 20)):
            now += timedelta(seconds=delay - 1)
            refresh.tick()
            assert len(attempts) == expected
            now += timedelta(seconds=1)
            refresh.tick()
        assert len(attempts) == 4 and len(set(attempts)) == 1
        assert "three retries" in state()["refresh_notice"]
    assert (
        owner.post(
            URL + "/preview", json={**body, "request_id": str(uuid4())}
        ).status_code
        == 200
    )
    assert owner.post("/api/v1/logout").status_code == 200
    now += timedelta(seconds=60)
    refresh.tick()
    assert count() == 5
    assert UUID(bid) not in refresh.jobs


@pytest.mark.parametrize("stop", ["offline", "revoked", "drift"])
def test_schedule_stops_without_confirmation(
    admin: Engine, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    owner, bid = paired(admin, monkeypatch)
    opening = read(owner, bid)
    assert (
        owner.post(URL + "/confirm", json=approve(owner, bid, opening)).status_code
        == 200
    )
    body = {
        "business": bid,
        "device": 2,
        "revision": 1,
        "request_id": str(uuid4()),
        "schedule": True,
    }
    assert owner.post(URL + "/preview", json=body).status_code == 200
    app: Any = owner.app
    refresh = app.state.refresh
    due = refresh.clock() + timedelta(minutes=5 if stop == "offline" else 1)
    refresh.clock = lambda: due
    if stop == "revoked":
        assert (
            owner.post(
                URL,
                json={
                    "action": "revoke",
                    "company": "fixture-a",
                    "version": 2,
                    "business": bid,
                    "request_id": str(uuid4()),
                },
            ).status_code
            == 200
        )
    elif stop == "drift":
        read(owner, bid, 3)
    refresh.tick()
    assert UUID(bid) not in refresh.jobs
    with admin.connect() as c:
        assert (
            c.scalar(
                text(
                    "select count(*) from import_actions where bid=:bid and action='commit'"
                ),
                {"bid": bid},
            )
            == 1
        )
        assert c.scalar(
            text(
                "select count(*) from import_actions where bid=:bid and action='preview'"
            ),
            {"bid": bid},
        ) == (3 if stop == "drift" else 2)
    assert (
        owner.get(URL, params={"business": bid}).json()["snapshot"]
        == opening["observed"]
    )
