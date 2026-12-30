from uuid import uuid4

from sqlalchemy import Engine
from test_access import client, first, join

URL = "/api/v1/tally"


def test_revoke(admin: Engine) -> None:
    owner = client()
    bid = join(owner, first(admin))

    body = {
        "business": bid,
        "company": "fixture-a",
        "version": 0,
        "request_id": str(uuid4()),
        "action": "issue",
    }
    result = owner.post(URL, json=body)
    assert result.status_code == 200
    code = result.json()["code"]
    device = {"business": bid, "company": "fixture-a", "request_id": str(uuid4())}
    with client() as machine:
        machine.cookies.clear()
        machine.headers.pop("origin")
        pair = machine.post(
            URL + "/device",
            json={**device, "action": "pair"},
            headers={"Authorization": "Bearer " + code},
        )
        assert pair.status_code == 200
        key = pair.json()["credential"]
        assert (
            machine.post(
                URL + "/device",
                json={**device, "action": "pair"},
                headers={"Authorization": "Bearer " + code},
            ).status_code
            == 403
        )
        device["action"] = "contact"
        headers = {"Authorization": "Bearer " + key}
        device["request_id"] = str(uuid4())
        assert (
            machine.post(URL + "/device", json=device, headers=headers).status_code
            == 200
        )
        assert owner.get(URL, params={"business": bid}).json()["snapshot"] is None
        revoke = {**body, "version": 2, "request_id": str(uuid4()), "action": "revoke"}
        assert owner.post(URL, json=revoke).status_code == 200
        assert (
            machine.post(URL + "/device", json=device, headers=headers).status_code
            == 403
        )


def test_scope_and_lifetime(admin: Engine) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from datetime import UTC, datetime, timedelta

    from fastapi.testclient import TestClient
    from sqlalchemy import text
    from test_access import scope, team_body

    from twerz.adapters.database import database
    from twerz.api import create_app
    from twerz.config import Settings

    owner = client()
    bid = join(owner, first(admin))
    other = client()
    foreign = join(other, first(admin))
    viewer = client("viewer")
    join(viewer, owner.post("/api/v1/invite", json=team_body(bid)).json()["code"])
    cmd = {
        "action": "issue",
        "business": bid,
        "company": "fixture-a",
        "version": 0,
        "request_id": str(uuid4()),
    }
    for denied in (viewer, other):
        assert denied.post(URL, json=cmd).status_code == 403
        assert denied.get(URL, params={"business": bid}).status_code == 403
    result = owner.post(URL, json=cmd).json()
    assert owner.post(URL, json=cmd).json()["code"] is None
    assert owner.post(URL, json={**cmd, "company": "fixture-b"}).status_code == 409
    assert owner.post(URL, json={**cmd, "request_id": str(uuid4())}).status_code == 409
    now = datetime.now(UTC)
    with TestClient(create_app(lambda: now), base_url="https://testserver") as machine:

        def send(
            secret: str,
            action: str = "pair",
            business: str = bid,
            company: str = "fixture-a",
        ) -> int:
            payload = {
                "business": business,
                "company": company,
                "request_id": str(uuid4()),
                "action": action,
            }
            return machine.post(
                URL + "/device",
                json=payload,
                headers={"Authorization": "Bearer " + secret},
            ).status_code

        assert send(result["code"], business=foreign) == 403
        assert send(result["code"], company="fixture-b") == 403
        now += timedelta(minutes=6)
        assert send(result["code"]) == 403
        now = datetime.now(UTC)
        code = owner.post(
            URL, json={**cmd, "version": 1, "request_id": str(uuid4())}
        ).json()["code"]
        assert send(result["code"]) == 403
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(send, [code, code])) == [200, 403]
        now += timedelta(minutes=6)
        machine.cookies.update(owner.cookies)
        assert machine.get(URL, params={"business": bid}).json()["health"] == "offline"

    db = database(Settings(), size=1)
    with db.begin() as c:
        scope(c, owner, bid)
        assert str(c.scalar(text("select bid from tally_devices"))) == bid
    with db.begin() as c:
        scope(c, other, foreign)
        assert c.scalar(text("select bid from tally_devices")) is None
    with admin.begin() as c:
        assert (
            c.scalar(
                text("""select count(*) from audit_events join outbox using(bid,id)
            where bid=:b and event like 'tally_%'"""),
                {"b": bid},
            )
            == 3
        )
        assert not c.scalar(
            text("select count(*) from import_batches where bid=:b"), {"b": bid}
        )
