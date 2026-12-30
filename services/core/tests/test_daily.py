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
    body = {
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
    now += timedelta(days=1)
    body["day"] = "2026-12-31"
    assert send({**body, "watermark": 4}) == 422
    assert send(body) == 200
    stale = owner.post(
        URL + "/preview",
        json={**review, "day": body["day"], "request_id": str(uuid4())},
    ).json()
    assert stale["rows"][0]["status"] == "unchanged"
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
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError, match="Preserve daily device history"):
        command.downgrade(Config("alembic.ini"), "0026")
