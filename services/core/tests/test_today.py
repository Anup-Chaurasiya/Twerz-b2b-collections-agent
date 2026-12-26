from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine, event, text
from test_access import client, first, join
from test_imports import CHANGED, CSV, commit, teammate, upload

from twerz import today
from twerz.money import business_day
from twerz.today import BillView, decide

URL = "/api/v1/today"


def test_today_first_session(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    instant = datetime(2026, 12, 15, 18, 29, tzinfo=UTC)
    monkeypatch.setattr(today, "business_day", lambda _: business_day(instant))
    cl = client()
    bid = join(cl, first(admin))
    assert cl.get(URL).status_code == 200
    commit(cl, upload(cl, CSV.replace("DEMO,B,", "DEMO,A,")))
    data = cl.get(URL).json()
    assert len(data["buyers"]) == 2
    buyer = data["buyers"][0]
    assert buyer["amount"] == "32000000"
    body = {
        "buyer": buyer["id"],
        "version": buyer["version"],
        "request_id": str(uuid4()),
        "action": "snooze",
    }
    assert cl.post(URL, json=body).status_code == 200
    assert cl.post(URL, json=body).status_code == 200
    assert cl.post(URL, json={**body, "request_id": str(uuid4())}).status_code == 409
    assert (
        cl.post(
            URL, json={**body, "action": "assign", "assignee": data["team"][0]["id"]}
        ).status_code
        == 409
    )
    paused = cl.get(URL).json()["buyers"][1]
    assert len(paused["history"]) == 1 and paused["task"]["action"] == "paused"
    instant = datetime(2026, 12, 15, 18, 30, tzinfo=UTC)
    morning = cl.get(URL).json()["buyers"][0]
    assert morning["id"] == buyer["id"] and not morning["snoozed"]
    assert morning["task"]["action"] == "refresh"
    assert join(cl, first(admin)) != bid
    assert not cl.get(URL).json()["buyers"]
    assert cl.post(URL, json=body).status_code == 404


def test_decision_boundaries() -> None:
    day = date(2026, 12, 15)
    bill = BillView(
        id=uuid4(),
        bill="A",
        principal="5000000",
        due=day,
        as_of=date(2026, 12, 14),
        checked=datetime.now(UTC),
        conflict=False,
    )
    assert decide(bill, day).action == "review"
    assert decide(bill, date(2026, 12, 16)).action == "refresh"
    assert decide(bill, day, limited=True).action == "paused"
    assert decide(bill, day, hold=True, snoozed=True).action == "hold"
    assert decide(bill, day, snoozed=True).action == "paused"
    bill.promise_due = day
    bill.shortfall = 2000000
    assert decide(bill, day).action == "paused"
    bill.as_of = day
    assert decide(bill, date(2026, 12, 16)).action == "promise"
    bill.claim = True
    assert decide(bill, day, snoozed=True).action == "verify"
    bill.principal = "0"
    bill.dispute = True
    assert decide(bill, day).action == "dispute"
    bill.dispute = bill.claim = False
    assert decide(bill, day).action == "closed"
    bill.conflict = True
    assert decide(bill, day, snoozed=True).action == "reconcile"


def test_activity_race(admin: Engine) -> None:
    cl = client()
    bid = join(cl, first(admin))
    operator = teammate(cl, bid, "operator")
    viewer = teammate(cl, bid, "viewer")
    commit(cl, upload(cl))
    result = cl.get(URL)
    assert result.headers["cache-control"] == "no-store"
    row = result.json()["buyers"][0]
    body = {
        "buyer": row["id"],
        "version": row["version"],
        "action": "note",
        "note": "Internal only",
        "request_id": str(uuid4()),
    }
    assert viewer.post(URL, json=body).status_code == 403
    assert (
        cl.post(
            URL,
            json={**body, "action": "assign", "note": None, "assignee": str(uuid4())},
        ).status_code
        == 403
    )
    with ThreadPoolExecutor(2) as pool:
        statuses = list(
            pool.map(
                lambda x: (
                    x.post(URL, json={**body, "request_id": str(uuid4())}).status_code
                ),
                [cl, operator],
            )
        )
    assert sorted(statuses) == [200, 409]
    with admin.begin() as c:
        assert (
            c.scalar(
                text(
                    "select count(*) from audit_events join outbox using(bid,id) where bid=:bid and event='buyer_note' and reason not like '%Internal only%'"
                ),
                {"bid": bid},
            )
            == 1
        )
    commit(cl, upload(cl, CHANGED))
    assert cl.get(URL).json()["buyers"][0]["task"]["action"] == "reconcile"


def test_activity_rollback(admin: Engine) -> None:
    cl = client()
    bid = join(cl, first(admin))
    commit(cl, upload(cl))
    row = cl.get(URL).json()["buyers"][0]
    body = {
        "buyer": row["id"],
        "version": row["version"],
        "action": "note",
        "note": "Call back internally",
        "request_id": str(uuid4()),
    }

    def interrupt(_c: Any, _cur: Any, statement: str, *args: Any) -> None:
        if statement.startswith("insert into buyer_activity"):
            raise RuntimeError("After audit")

    event.listen(Engine, "after_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="After audit"):
            cl.post(URL, json=body)
    finally:
        event.remove(Engine, "after_cursor_execute", interrupt)
    with admin.begin() as c:
        assert not c.scalar(
            text(
                "select count(*) from audit_events where bid=:bid and event='buyer_note'"
            ),
            {"bid": bid},
        )
    assert not cl.get(URL).json()["buyers"][0]["history"]
    assert cl.post(URL, json=body).status_code == 200
