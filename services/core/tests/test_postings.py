from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
import test_access
from sqlalchemy import Engine, event, text
from test_access import client, first, join, refresh
from test_imports import CSV, commit, teammate, upload

from twerz.api import create_app

URL = "/api/v1/collections"


def test_collection_race(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: create_app(lambda: datetime(2026, 12, 18, 9, tzinfo=UTC)),
    )
    cl = client()
    bid = join(cl, first(admin))
    op = teammate(cl, bid, "operator")
    second = client()
    assert second.post("/api/v1/select", json={"business": bid}).status_code == 200
    refresh(second)
    rows = commit(cl, upload(cl, CSV.replace("DEMO,B,", "DEMO,A,")))["rows"]
    a, b = [x["invoice"] for x in rows[:2]]
    path = "/api/v1/invoices/" + a

    def detail() -> dict[str, Any]:
        data: dict[str, Any] = cl.get(path).json()
        return data

    def command(action: str, **kw: Any) -> dict[str, Any]:
        return dict(
            action=action,
            request_id=str(uuid4()),
            invoice=a,
            version=detail()["version"],
            evidence="synthetic",
            **kw,
        )

    claim = command("claim", amount="10000000")
    assert op.post(URL, json=claim).status_code == 200
    receipt = command(
        "receipt",
        amount="9000000",
        day="2026-12-18",
        transaction="R1",
        account="bank",
        splits={a: "6000000", b: "2000000"},
        target=claim["request_id"],
    )
    draft: dict[str, Any] = {
        **receipt,
        "target": None,
        "request_id": str(uuid4()),
        "action": "prepare",
    }
    assert op.post(URL, json=draft).status_code == 200
    assert detail()["current"]["principal"] == "24000000"
    assert cl.post(URL, json=receipt).json()["code"] == "stale_version"
    receipt["version"] = detail()["version"]
    assert op.post(URL, json=receipt).status_code == 403
    foreign = client()
    join(foreign, first(admin))
    assert foreign.post(URL, json=receipt).status_code == 404

    def interrupt(_c: Any, _cur: Any, statement: str, *args: Any) -> None:
        if statement.startswith("insert into collection_events"):
            raise RuntimeError("After audit")

    event.listen(Engine, "after_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="After audit"):
            cl.post(URL, json=receipt)
    finally:
        event.remove(Engine, "after_cursor_execute", interrupt)
    assert detail()["current"]["principal"] == "24000000"
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda x: x.post(URL, json=receipt), [cl, second]))
    assert [r.status_code for r in results] == [200, 200]
    assert results[0].json() == results[1].json()
    assert results[0].json()["excess"] == "1000000"
    assert detail()["version"] > draft["version"] + 1
    assert detail()["position"]["remaining"][claim["request_id"]] == "4000000"
    assert detail()["current"]["principal"] == "18000000"
    assert cl.get("/api/v1/invoices/" + b).json()["current"]["principal"] == "6000000"
    assert cl.post(URL, json={**receipt, "amount": "9999999"}).status_code == 409
    assert (
        cl.post(URL, json=command("reverse", target=receipt["request_id"])).status_code
        == 200
    )
    replay = {**receipt, "request_id": str(uuid4())}
    for retry in (receipt, replay, replay):
        assert cl.post(URL, json=retry).json() == results[0].json()
    changed = {**replay, "transaction": "R-other", "version": detail()["version"]}
    conflict = cl.post(URL, json=changed)
    assert conflict.status_code == 409 and conflict.json()["code"] == "key_reused"
    assert (
        cl.post(URL, json={**replay, "evidence": "changed"}).json()["code"]
        == "key_reused"
    )
    unmatched = {
        k: changed[k]
        for k in (
            "request_id",
            "version",
            "amount",
            "day",
            "transaction",
            "account",
            "evidence",
        )
    }
    assert cl.post(URL + "/unmatched", json=unmatched).json()["code"] == "key_reused"
    assert detail()["current"]["principal"] == "24000000"
    assert (
        cl.post(URL, json=command("reject", target=claim["request_id"])).status_code
        == 200
    )
    assert not detail()["position"]["held"]
    assert (
        cl.post(URL, json=command("adjust", kind="tds", amount="10000")).status_code
        == 200
    )
    assert detail()["current"]["principal"] == "23990000"
    with admin.begin() as c:
        assert (
            c.scalar(
                text(
                    "select count(*) from audit_events join outbox using(bid,id) where bid=:bid and event='collection_receipt'"
                ),
                {"bid": bid},
            )
            == 1
        )


@pytest.mark.parametrize(
    "scenario", ["order", "reopen", "timestamp", "draft", "unknown"]
)
def test_review_cases(
    admin: Engine, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    day = [15]
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: create_app(lambda: datetime(2026, 12, day[0], 9, tzinfo=UTC)),
    )
    cl = client()
    bid = join(cl, first(admin))
    op = teammate(cl, bid, "operator")
    rows = commit(cl, upload(cl, CSV.replace("DEMO,B,", "DEMO,A,")))["rows"]
    a, b, c = [x["invoice"] for x in rows]

    def detail(i: str = b) -> dict[str, Any]:
        data: dict[str, Any] = cl.get("/api/v1/invoices/" + i).json()
        return data

    def post(action: str, i: str = b, **kw: Any) -> str:
        key = str(uuid4())
        res = cl.post(
            URL,
            json=dict(
                action=action,
                invoice=i,
                request_id=key,
                version=detail(i)["version"],
                evidence="fixture",
                **kw,
            ),
        )
        assert res.status_code == 200, res.text
        return key

    bank = {
        "account": "bank",
        "transaction": "R2",
        "day": "2026-12-15",
        "amount": "3000000",
    }
    if scenario == "unknown":
        path = URL + "/unmatched"
        body = dict(
            **bank,
            request_id=str(uuid4()),
            evidence="unknown",
            version=detail()["version"],
        )
        for _ in range(2):
            assert op.post(path, json=body).status_code == 200
        assert cl.post(path, json={**body, "amount": "1"}).status_code == 409
        assert not detail(c)["position"]["held"]
        conflict = {
            **body,
            "request_id": str(uuid4()),
            "action": "receipt",
            "invoice": b,
            "amount": "100",
            "splits": {b: "100"},
            "version": detail()["version"],
        }
        assert cl.post(URL, json=conflict).json()["code"] == "bank_conflict"
        assert detail()["current"]["principal"] == "8000000"
        with admin.begin() as conn:
            assert (
                conn.scalar(
                    text(
                        "select count(*) from audit_events join outbox using(bid,id) where bid=:bid and event='collection_unmatched'"
                    ),
                    {"bid": bid},
                )
                == 1
            )
        assert cl.get("/api/v1/today").json()["unmatched"][0]["transaction"] == "R2"
        foreign = client()
        join(foreign, first(admin))
        assert foreign.get("/api/v1/today").json()["unmatched"] == []
        post("receipt", splits={b: "3000000"}, **bank)
        assert cl.get("/api/v1/today").json()["unmatched"] == []
        return
    if scenario == "draft":
        draft = post("prepare", **bank, splits={b: "2000000", a: "1000000"})
        post("hold", c)
        assert detail()["position"]["draft"] == draft
        post("adjust", a, amount="100", kind="tds")
        assert detail()["position"]["draft"] is None
        return
    if scenario == "reopen":
        claim = post("claim", amount="3000000")
        receipt = post("receipt", **bank, splits={b: "3000000"}, target=claim)
        post("resolve", target=claim)
        assert not detail()["position"]["held"]
        draft = post(
            "prepare", a, **{**bank, "transaction": "A1"}, splits={a: "3000000"}
        )
        other = post(
            "prepare", c, **{**bank, "transaction": "C1"}, splits={c: "3000000"}
        )
        assert detail(a)["position"]["draft"] == draft
        post("reverse", target=receipt)
        assert detail(a)["position"]["draft"] is None
        assert detail(c)["position"]["draft"] == other
        assert detail()["position"]["held"] and detail(a)["position"]["held"]
        assert detail()["position"]["remaining"][claim] == "3000000"
        post("reject", target=claim)
        assert not detail()["position"]["held"]
        return
    promise = post("promise", amount="5000000", day="2026-12-18")
    day[0] = 21
    if scenario == "timestamp":
        receipt = post("receipt", **bank, splits={b: "3000000"})
        assert detail()["position"]["shortfall"] == "5000000"
        proof = {
            "action": "bank_time",
            "invoice": b,
            "target": receipt,
            "request_id": str(uuid4()),
            "version": detail()["version"],
            "evidence": "statement",
            "bank_time": "2026-12-15T10:00:00Z",
        }
        assert op.post(URL, json=proof).status_code == 403
        assert (
            cl.post(
                URL, json={**proof, "bank_time": "2026-12-16T10:00:00Z"}
            ).status_code
            == 422
        )
        for _ in range(2):
            assert cl.post(URL, json=proof).status_code == 200
        assert (
            cl.post(
                URL,
                json={
                    **proof,
                    "request_id": str(uuid4()),
                    "version": detail()["version"],
                },
            ).status_code
            == 422
        )
        assert detail()["current"]["principal"] == "5000000"
        assert detail()["position"]["shortfall"] == "2000000"
    else:
        late = post("receipt", **{**bank, "day": "2026-12-21"}, splits={b: "3000000"})
        post(
            "receipt",
            **{**bank, "day": "2026-12-18", "transaction": "Friday"},
            splits={b: "3000000"},
        )
        assert detail()["position"]["shortfall"] == "0"
        assert detail()["position"]["missed"][promise] == "2000000"
        post("reverse", target=late)
        assert detail()["position"]["shortfall"] == "2000000"
    assert detail()["position"]["missed"][promise] == "2000000"
