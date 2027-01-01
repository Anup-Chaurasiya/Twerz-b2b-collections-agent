"""Run against a disposable migrated database only."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
import test_access
from conftest import disposable_db
from sqlalchemy import Engine, text
from test_access import client, first, join
from test_imports import CSV, commit, teammate, upload
from test_issues import png

# Populated case history intentionally prevents unrelated downgrade drills.
isolated_db = pytest.fixture(scope="module")(disposable_db)
URL = "/api/v1/today/decisions"


def test_decisions(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from case_fixture import fixture_app

    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: fixture_app(lambda: datetime(2026, 12, 15, 9, tzinfo=UTC)),
    )
    cl = client()
    bid = join(cl, first(admin))
    viewer = teammate(cl, bid, "viewer")
    assert viewer.get(URL).status_code == 403
    operator = teammate(cl, bid, "operator")
    rows = commit(cl, upload(cl))["rows"]
    invoice = rows[0]["invoice"]
    before = cl.get(URL).json()["cases"][0]
    path = "/api/v1/invoices/" + invoice
    claim = {
        "invoice": invoice,
        "action": "claim",
        "request_id": str(uuid4()),
        "amount": "10000000",
        "evidence": "synthetic private note",
        "version": cl.get(path).json()["version"],
    }
    assert cl.post("/api/v1/collections", json=claim).status_code == 200
    response = cl.get(URL)
    assert "synthetic private note" not in response.text
    case = response.json()["cases"][0]
    assert case["action"] == "verify_transfer"
    assert case["trusted"]["outstanding_paise"] == "24000000"
    body = {
        "request_id": str(uuid4()),
        "key": case["key"],
        "decision": "accept",
        "elapsed_ms": 1500,
    }
    assert cl.post(URL, json={**body, "key": before["key"]}).status_code == 409
    assert viewer.post(URL, json=body).status_code == 403
    with ThreadPoolExecutor(2) as pool:
        statuses = list(
            pool.map(lambda _: cl.post(URL, json=body).status_code, range(2))
        )
    assert statuses == [200, 200]
    assert cl.post(URL, json={**body, "elapsed_ms": 10}).status_code == 409
    assert (
        operator.post(URL, json={**body, "request_id": str(uuid4())}).status_code == 409
    )
    record = cl.get(URL).json()["records"][0]
    assert record["decision"] == "accept" and record["outcome"] is None
    assert record["elapsed_ms"] == 1500
    foreign = client()
    join(foreign, first(admin))
    commit(foreign, upload(foreign))
    assert foreign.get(URL).json()["records"] == []
    assert foreign.post(URL, json=body).status_code in (404, 409)
    outcome = {
        "request_id": str(uuid4()),
        "key": case["key"],
        "parent": body["request_id"],
        "outcome": "resolved",
    }
    assert operator.post(URL, json=outcome).status_code == 200
    assert operator.post(URL, json=outcome).status_code == 200
    assert cl.post(URL, json={**outcome, "request_id": str(uuid4())}).status_code == 409
    assert cl.get(URL).json()["records"][0]["outcome"] == "resolved"
    assert cl.get(path).json()["current"]["principal"] == "24000000"
    receipt = {
        "action": "receipt",
        "version": cl.get(path).json()["version"],
        "request_id": str(uuid4()),
        "invoice": invoice,
        "target": claim["request_id"],
        "account": "bank",
        "transaction": "DEMO-R1",
        "amount": "10000000",
        "day": "2026-12-15",
        "splits": {invoice: "10000000"},
        "evidence": "synthetic bank",
    }
    assert cl.post("/api/v1/collections", json=receipt).status_code == 200
    assert cl.get(path).json()["current"]["principal"] == "14000000"
    assert cl.post(URL, json={**body, "request_id": str(uuid4())}).status_code == 409
    assert cl.post(URL, json=body).status_code == 200
    assert cl.get(URL).json()["cases"][0]["key"]["version"] != case["key"]["version"]
    with admin.begin() as c:
        assert (
            c.scalar(
                text(
                    "select count(*) from audit_events join outbox using(bid,id) where bid=:b and event='case_review'"
                ),
                {"b": bid},
            )
            == 2
        )
        c.execute(
            text(
                "update memberships set active=false where bid=:b and role='operator'"
            ),
            {"b": bid},
        )
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError, match="Preserve case reviews"):
        command.downgrade(Config("alembic.ini"), "0028")
    assert operator.get(URL).status_code in (401, 403)
    assert operator.post(URL, json=outcome).status_code in (401, 403)


def test_scoped_sources(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from case_fixture import fixture_app

    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: fixture_app(lambda: datetime(2026, 12, 15, 9, tzinfo=UTC)),
    )
    cl = client()
    join(cl, first(admin))
    rows = commit(cl, upload(cl))["rows"]
    a, _, c = [r["invoice"] for r in rows]

    def detail() -> dict[str, Any]:
        data: dict[str, Any] = cl.get("/api/v1/invoices/" + c).json()
        return data

    def command(action: str, **fields: Any) -> dict[str, Any]:
        return {
            "invoice": c,
            "request_id": str(uuid4()),
            "version": detail()["version"],
            "action": action,
            **fields,
        }

    issue = command("open", reason="Missing signed challan")
    assert cl.post("/api/v1/issues", json=issue).status_code == 200
    assigned = command(
        "assign",
        issue=issue["request_id"],
        assignee=next(iter(detail()["members"])),
        deadline="2026-12-16",
        note="Internal note only",
    )
    assert cl.post("/api/v1/issues", json=assigned).status_code == 200
    attachment = command(
        "attach",
        issue=issue["request_id"],
        bill="DEMO-030",
        buyer="C",
        note="Private scan",
    )
    assert (
        cl.post(
            "/api/v1/issues/proof",
            headers={
                "Content-Type": "image/png",
                "X-Proof-Metadata": json.dumps(attachment),
            },
            content=png(),
        ).status_code
        == 200
    )
    credit = {
        "request_id": str(uuid4()),
        "version": detail()["version"],
        "account": "bank",
        "transaction": "DEMO-R3",
        "day": "2026-12-15",
        "amount": "3000000",
        "evidence": "unrelated",
    }
    assert cl.post("/api/v1/collections/unmatched", json=credit).status_code == 200
    reply = command("uncertain", evidence="Private message")
    reply["invoice"] = a
    assert cl.post("/api/v1/replies", json=reply).status_code == 200
    response = cl.get(URL)
    assert "Private" not in response.text and "Internal note" not in response.text
    cases = {s["key"]["invoice"]: s for s in response.json()["cases"]}
    assert cases[c]["action"] == "retrieve_proof"
    assert cases[c]["trusted"]["outstanding_paise"] == "3000000"
    (doc,) = cases[c]["evidence"]
    assert doc["source"]["id"] == attachment["request_id"] and doc["page"] == 1
    (span,) = cases[a]["evidence"]
    assert span["source"]["id"] == reply["request_id"] and span["span"] == [0, 15]
    join(cl, first(admin))
    commit(cl, upload(cl))
    assert all(not s["evidence"] for s in cl.get(URL).json()["cases"])


def test_friday_shortfall_and_late_payment(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from case_fixture import fixture_app

    day = 15
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: fixture_app(lambda: datetime(2026, 12, day, 9, tzinfo=UTC)),
    )
    cl = client()
    join(cl, first(admin))
    invoice = commit(cl, upload(cl))["rows"][1]["invoice"]

    def post(action: str, amount: str, when: str, **fields: Any) -> None:
        command = {
            "action": action,
            "amount": amount,
            "day": when,
            "invoice": invoice,
            "version": cl.get("/api/v1/invoices/" + invoice).json()["version"],
            "evidence": "synthetic",
            "request_id": str(uuid4()),
            **fields,
        }
        assert cl.post("/api/v1/collections", json=command).status_code == 200

    def case() -> dict[str, Any]:
        result: dict[str, Any] = next(
            s for s in cl.get(URL).json()["cases"] if s["key"]["invoice"] == invoice
        )
        return result

    post("promise", "5000000", "2026-12-18")
    day = 18
    post(
        "receipt",
        "3000000",
        "2026-12-18",
        account="demo",
        transaction="R2",
        splits={invoice: "3000000"},
    )
    day = 21
    old = case()
    assert old["action"] == "refresh"
    assert old["trusted"]["cutoff_shortfall_paise"] == "2000000"
    assert old["trusted"]["current_shortfall_paise"] == "2000000"
    assert old["trusted"]["outstanding_paise"] == "5000000"
    post(
        "receipt",
        "2000000",
        "2026-12-21",
        account="demo",
        transaction="late",
        splits={invoice: "2000000"},
    )
    current = case()
    assert current["trusted"]["cutoff_shortfall_paise"] == "2000000"
    assert current["trusted"]["current_shortfall_paise"] == "0"
    assert current["trusted"]["outstanding_paise"] == "3000000"
    assert (
        cl.post(
            URL,
            json={
                "request_id": str(uuid4()),
                "key": old["key"],
                "decision": "dismiss",
                "elapsed_ms": 12,
            },
        ).status_code
        == 409
    )


def test_payment_and_review_serialize(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from case_fixture import fixture_app

    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: fixture_app(lambda: datetime(2026, 12, 15, 9, tzinfo=UTC)),
    )
    owner = client()
    bid = join(owner, first(admin))
    op = teammate(owner, bid, "operator")
    rows = commit(owner, upload(owner, CSV.replace("DEMO,B,", "DEMO,A,")))["rows"]
    invoice = rows[0]["invoice"]
    key = op.get(URL).json()["cases"][0]["key"]
    assert key["invoice"] == invoice
    decision = {
        "key": key,
        "decision": "accept",
        "elapsed_ms": 100,
        "request_id": str(uuid4()),
    }
    payment = {
        "invoice": invoice,
        "action": "receipt",
        "account": "bank",
        "transaction": "race",
        "day": "2026-12-15",
        "amount": "24000000",
        "splits": {invoice: "24000000"},
        "evidence": "verified synthetic receipt",
        "request_id": str(uuid4()),
        "version": owner.get("/api/v1/invoices/" + invoice).json()["version"],
    }
    with ThreadPoolExecutor(2) as pool:
        posted = pool.submit(owner.post, "/api/v1/collections", json=payment)
        reviewed = pool.submit(op.post, URL, json=decision)
        assert posted.result().status_code == 200
        assert reviewed.result().status_code in (200, 409)
    assert (
        op.post(URL, json={**decision, "request_id": str(uuid4())}).status_code == 409
    )
    assert all(s["key"]["invoice"] != invoice for s in op.get(URL).json()["cases"])
    assert (
        owner.get("/api/v1/invoices/" + invoice).json()["current"]["principal"] == "0"
    )
