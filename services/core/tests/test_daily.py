from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
import test_access
from conftest import disposable_db
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_access import client, first, join, refresh
from test_imports import confirmation

from twerz.api import create_app
from twerz.daily import URL
from twerz.identity import digest, token

GUID = "12345678-1234-1234-1234-123456789abc"


@pytest.fixture
def isolated_db() -> Iterator[None]:
    # Populated downgrade refusals must be exercised independently.
    yield from disposable_db()


def test_daily_device(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 30, 6, tzinfo=UTC)
    monkeypatch.setenv("TWERZ_DAILY_XML", "true")
    monkeypatch.setattr(test_access, "create_app", lambda: create_app(lambda: now))
    owner = client()
    bid = join(owner, first(admin))
    other = client()
    join(other, first(admin))
    g = str(uuid4())
    control = {
        "business": bid,
        "company": "North",
        "guid": GUID,
        "expected": None,
        "request_id": g,
        "revoke": False,
    }
    assert other.post(URL, json=control).status_code == 403
    result = owner.post(URL, json=control)
    assert result.status_code == 200
    code = result.json()["code"]
    key = token()
    device = TestClient(create_app(lambda: now))

    def send(body: dict[str, Any], secret: str = key) -> int:
        return device.post(
            URL + "/device",
            json={"generation": g, "guid": GUID, **body},
            headers={"Authorization": "Bearer " + secret},
        ).status_code

    assert send({"replacement": digest(key)}, code) == 200
    assert send({"replacement": digest(key)}, code) == 403
    assert owner.post("/api/v1/logout").status_code == 200
    body: dict[str, Any] = {
        "day": "2026-12-30",
        "watermark": 5,
        "bills": [
            {
                "ledger": "A",
                "voucher": "voucher-12345",
                "reference": "INV-1",
                "fy": 2026,
                "issued": "2026-12-01",
                "due": "2026-12-31",
                "original": "80000.00",
                "outstanding": "70000.00",
                "alteration": 5,
            }
        ],
    }
    assert send({**body, "guid": "other-123"}) == 403
    assert (
        device.post(
            URL + "/device",
            content=b'{"generation":',
            headers={"Authorization": "Bearer " + key},
        ).status_code
        == 422
    )
    assert (
        device.post(
            URL + "/device",
            json={"generation": g, "guid": GUID, **body},
            headers={"Authorization": "Bearer " + key, "X-Snapshot-SHA256": "0" * 64},
        ).status_code
        == 422
    )
    assert send(body) == send(body) == 200
    assert send({**body, "watermark": 6}) == 403
    with admin.connect() as c:
        assert not c.scalar(
            text("select count(*) from invoices where bid=:b"), {"b": bid}
        )
    owner = client()
    assert owner.post("/api/v1/select", json={"business": bid}).status_code == 200
    refresh(owner)
    review = {
        "business": bid,
        "day": body["day"],
        "generation": g,
        "request_id": str(uuid4()),
    }
    assert other.post(URL + "/preview", json=review).status_code == 403
    report = owner.post(URL + "/preview", json=review)
    assert report.status_code == 200, report.text
    data = report.json()
    assert data["file_total"] == "7000000"
    path = "/api/v1/imports/" + data["id"] + "/commit"
    cmd = confirmation(data)
    assert owner.post(path, json=cmd).status_code == 200
    assert owner.post(path, json=cmd).status_code == 200

    def status() -> dict[str, Any]:
        return dict(owner.get(URL, params={"business": bid}).json())

    assert status()["trusted"] == body["day"]
    assert send({"pulse": True}) == 200
    assert not status()["offline"]

    def held() -> bool:
        buyer = owner.get("/api/v1/today").json()["buyers"][0]
        assert buyer["amount"] == "7000000"
        return bool(buyer["task"]["action"] == "reconcile")

    assert not held()
    now += timedelta(days=1)
    assert held()
    assert status()["offline"]
    body["day"] = "2026-12-31"
    assert send({**body, "watermark": 4}) == 422
    assert send(body) == 200
    stale = owner.post(
        URL + "/preview",
        json={**review, "day": body["day"], "request_id": str(uuid4())},
    ).json()
    assert stale["rows"][0]["status"] == "unchanged"
    scan = {"business": bid, "generation": g, "request_id": str(uuid4())}
    assert other.post(URL + "/rescan", json=scan).status_code == 403
    assert owner.post(URL + "/rescan", json=scan).status_code == 200
    assert owner.post(URL + "/rescan", json=scan).status_code == 200
    assert status()["rescan"] == scan["request_id"]
    assert (
        owner.post(
            "/api/v1/imports/" + stale["id"] + "/commit", json=confirmation(stale)
        ).status_code
        == 409
    )
    changed = {
        **body,
        "scan": scan["request_id"],
        "watermark": 6,
        "bills": [{**body["bills"][0], "alteration": 6, "outstanding": "40000.00"}],
    }
    assert (
        send({**changed, "observed": (now - timedelta(minutes=16)).isoformat()}) == 409
    )
    assert status()["problem"] == "stale"
    assert send(changed) == send(changed) == 200
    assert (
        owner.post(
            "/api/v1/imports/" + stale["id"] + "/commit", json=confirmation(stale)
        ).status_code
        == 409
    )

    def preview() -> dict[str, Any]:
        return dict(
            owner.post(
                URL + "/preview",
                json={**review, "day": body["day"], "request_id": str(uuid4())},
            ).json()
        )

    from test_imports import commit, upload

    amendment = preview()
    assert amendment["rows"][0]["status"] == "difference"
    commit(owner, amendment)
    assert status()["trusted"] == "2026-12-30" and status()["drift"]
    scan["request_id"] = str(uuid4())
    assert owner.post(URL + "/rescan", json=scan).status_code == 200
    assert send({**body, "scan": scan["request_id"]}) == 412
    assert status()["problem"] == "drift"
    cancelled = {
        **changed,
        "scan": scan["request_id"],
        "watermark": 7,
        "cancellations": {"voucher-12345": 7},
        "bills": [{**body["bills"][0], "reference": "INV-2", "voucher": "voucher-2"}],
    }
    assert send(cancelled) == 200
    stale = preview()
    assert stale["cancelled"] == [data["rows"][0]["invoice"]]
    assert stale["tracked_total"] == "14000000"
    assert status()["trusted"] == "2026-12-30"
    assert (
        owner.post(
            URL,
            json={**control, "revoke": True, "expected": g, "request_id": str(uuid4())},
        ).status_code
        == 200
    )
    assert send(body) == 403
    assert (
        owner.post(
            "/api/v1/imports/" + stale["id"] + "/commit", json=confirmation(stale)
        ).status_code
        == 409
    )
    from test_imports import CSV

    fallback = (
        CSV.splitlines()[0]
        + "\nNorth,A,INV-1,2026-12-01,2026-12-31,80000,70000,2026-12-31\n"
    )
    committed = commit(owner, upload(owner, fallback))
    assert committed["rows"][0]["status"] == "unchanged"
    assert not held()

    # Re-pair and compare a full scan against a CSV opening. A concurrent
    # CSV commit invalidates both the earlier comparison and its approval.
    csv = fallback + "North,B,INV-3,2026-12-01,2026-12-31,80000,70000,2026-12-31\n"
    commit(owner, upload(owner, csv))
    new_id = str(uuid4())
    issue = owner.post(
        URL, json={**control, "expected": status()["generation"], "request_id": new_id}
    )
    assert issue.status_code == 200
    g = new_id
    replacement = token()
    assert send({"replacement": digest(replacement)}, issue.json()["code"]) == 200
    current = {
        **body,
        "watermark": 8,
        "bills": [
            {
                **body["bills"][0],
                "ledger": "B",
                "reference": "INV-3",
                "voucher": "voucher-3",
                "alteration": 8,
            }
        ],
        "cancellations": {"voucher-12345": 7},
    }
    assert send(current) == 403
    assert send(current, replacement) == 200
    review["generation"] = g
    overlap = preview()
    assert len(overlap["csv_matches"]) == 1
    overlap_path = "/api/v1/imports/" + overlap["id"] + "/commit"
    assert owner.post(overlap_path, json=confirmation(overlap)).status_code == 409
    commit(owner, upload(owner, csv))
    assert (
        owner.post(
            overlap_path, json={**confirmation(overlap), "link_csv": True}
        ).status_code
        == 409
    )
    overlap = preview()
    assert (
        owner.post(
            "/api/v1/imports/" + overlap["id"] + "/commit",
            json={**confirmation(overlap), "link_csv": True},
        ).status_code
        == 200
    )

    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError, match="Preserve daily device history"):
        command.downgrade(Config("alembic.ini"), "0026")
