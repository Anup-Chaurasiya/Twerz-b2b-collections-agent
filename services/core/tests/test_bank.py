from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
import test_access
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text
from test_access import client, first, join
from test_imports import CSV, commit, confirmation, teammate, upload

from twerz.adapters.database import database
from twerz.api import create_app
from twerz.config import Settings

BANK = """account_ref,external_txn_id,value_date,amount_inr,narration
TEST-ACCOUNT,DEMO-R1,2026-12-18,100000.00,A DEMO-240
TEST-ACCOUNT,DEMO-R2,2026-12-18,30000.00,B DEMO-080
TEST-ACCOUNT,DEMO-R2,2026-12-18,30000.00,B DEMO-080
TEST-ACCOUNT,DEMO-R3,2026-12-18,30000.00,unknown
"""
URL = "/api/v1/bank"
POST = "/api/v1/collections"


def preview(cl: TestClient, data: str = BANK, company: str = "DEMO") -> dict[str, Any]:
    res = cl.post(
        URL,
        params={"company": company},
        content=data.encode(),
        headers={"Content-Type": "text/csv", "Idempotency-Key": str(uuid4())},
    )
    assert res.status_code == 200, res.text
    result: dict[str, Any] = res.json()
    return result


def test_bank_reconciliation(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    day = 18
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: create_app(lambda: datetime(2026, 12, day, 9, tzinfo=UTC)),
    )
    owner = client()
    bid = join(owner, first(admin))
    op = teammate(owner, bid, "operator")
    a, b, c = [r["invoice"] for r in commit(owner, upload(owner))["rows"]]
    other = commit(owner, upload(owner, CSV.replace("DEMO,", "OTHER,")))["rows"][0][
        "invoice"
    ]
    p = preview(op)
    assert p["total"] == "16000000"
    assert [r["status"] for r in p["rows"]] == ["new", "new", "duplicate", "new"]
    assert [r["confidence"] for r in p["rows"]] == [
        "strong",
        "strong",
        "strong",
        "ambiguous",
    ]
    path = URL + "/" + p["id"] + "/commit"
    body = confirmation(p)
    assert op.post(path, json=body).status_code == 403
    assert not owner.get(URL).json()["credits"]
    with ThreadPoolExecutor(2) as pool:
        assert list(
            pool.map(lambda _: owner.post(path, json=body).status_code, range(2))
        ) == [200, 200]

    def report() -> dict[str, Any]:
        result: dict[str, Any] = owner.get(URL).json()
        return result

    def receipt(i: str, n: int) -> dict[str, Any]:
        amount = "10000000" if n == 1 else "3000000"
        return {
            "action": "receipt",
            "amount": amount,
            "invoice": i,
            "day": "2026-12-18",
            "version": report()["version"],
            "account": "TEST-ACCOUNT",
            "transaction": f"DEMO-R{n}",
            "evidence": "Checked statement",
            "splits": {i: amount},
            "request_id": str(uuid4()),
        }

    assert owner.get("/api/v1/invoices/" + a).json()["position"]["held"]
    assert owner.post(POST, json=receipt(other, 1)).status_code == 409
    first_payment = receipt(a, 1)
    assert op.post(POST, json=first_payment).status_code == 403
    with ThreadPoolExecutor(2) as pool:
        assert list(
            pool.map(
                lambda _: owner.post(POST, json=first_payment).status_code, range(2)
            )
        ) == [200, 200]
    assert owner.post(POST, json=receipt(b, 2)).status_code == 200
    r = report()
    assert (r["gross"], r["allocated"], r["unallocated"]) == (
        "16000000",
        "13000000",
        "3000000",
    )
    assert (
        sum(int(x["balance"]) for x in r["invoices"] if x["company"] == "DEMO")
        == 22000000
    )
    assert [x["state"] for x in r["credits"]] == ["approved", "approved", "unmatched"]
    assert not owner.get("/api/v1/invoices/" + a).json()["position"]["held"]
    assert len(owner.get("/api/v1/today").json()["unmatched"]) == 1
    stranger = client()
    join(stranger, first(admin))
    assert stranger.get(URL + "/" + p["id"]).status_code == 404
    assert not stranger.get(URL).json()["credits"]
    assert owner.get(URL + "/" + p["id"]).json()["rows"][0]["narration"] == "A DEMO-240"
    day = 21
    assert (
        owner.post(
            POST,
            json={
                "action": "reverse",
                "target": first_payment["request_id"],
                "invoice": a,
                "version": r["version"],
                "request_id": str(uuid4()),
                "evidence": "Bank reversal",
            },
        ).status_code
        == 200
    )
    repeat = preview(owner)
    assert (
        owner.post(
            URL + "/" + repeat["id"] + "/commit", json=confirmation(repeat)
        ).status_code
        == 200
    )
    assert report()["allocated"] == "3000000" and report()["reversed"] == "10000000"
    assert owner.get(URL + "?as_of=2026-12-18").json()["allocated"] == "13000000"
    assert {
        x["id"]: x["balance"] for x in report()["invoices"] if x["company"] == "DEMO"
    } == {a: "24000000", b: "5000000", c: "3000000"}
    conflict = preview(owner, BANK.replace("100000.00", "99999"))
    assert conflict["rows"][0]["status"] == "conflict"
    assert (
        owner.post(
            URL + "/" + conflict["id"] + "/commit", json=confirmation(conflict)
        ).status_code
        == 409
    )
    with admin.connect() as db:
        assert (
            db.scalar(
                text(
                    "select count(*) from audit_events join outbox using(bid,id) where bid=:bid and event='bank_commit'"
                ),
                {"bid": bid},
            )
            == 2
        )


def test_ambiguous_evidence_and_split(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: create_app(lambda: datetime(2026, 12, 18, 9, tzinfo=UTC)),
    )
    owner = client()
    bid = join(owner, first(admin))
    viewer = teammate(owner, bid, "viewer")
    op = teammate(owner, bid, "operator")
    a, b, c = [
        r["invoice"]
        for r in commit(owner, upload(owner, CSV.replace("DEMO,B,", "DEMO,A,")))["rows"]
    ]

    def confirm(p: dict[str, Any]) -> int:
        return owner.post(
            URL + "/" + p["id"] + "/commit", json=confirmation(p)
        ).status_code

    with admin.connect() as connection:
        assert connection.scalar(text("show timezone")) == "UTC"

    def report() -> dict[str, Any]:
        data: dict[str, Any] = owner.get(URL).json()
        return data

    base = BANK.splitlines()[0] + "\n"

    def credit(txn: str, amount: str, source: str) -> str:
        return f"TEST-ACCOUNT,{txn},2026-12-18,{amount},{source}\n"

    first_row = credit("first", "100000", "A DEMO-240")
    missing = preview(owner, base + credit("", "30000", "unknown") * 2)
    assert "Possible duplicate" in missing["rows"][0]["reasons"][-1]
    assert confirm(missing) == 409
    bad = preview(owner, base + first_row + credit("bad", "-1", "unknown"))
    assert bad["errors"][0]["line"] == 3 and confirm(bad) == 409
    clash = preview(owner, base + first_row * 2 + credit("first", "100000", "changed"))
    assert (
        all(row["status"] == "conflict" for row in clash["rows"])
        and confirm(clash) == 409
    )
    equal = preview(
        owner,
        base + credit("one", "30000", "unknown") + credit("two", "30000", "unknown"),
    )
    assert equal["total"] == "6000000" and all(
        r["confidence"] == "ambiguous" for r in equal["rows"]
    )
    p = preview(owner, base + first_row)
    assert confirm(p) == 200
    assert confirm(equal) == 409
    assert (
        viewer.get(URL).status_code == 403
        and viewer.get(URL + "/" + p["id"]).status_code == 403
    )
    assert viewer.get("/api/v1/invoices/" + b).json()["position"]["bank_hold"]
    assert (
        owner.post(
            URL,
            params={"company": "OTHER"},
            headers={"Content-Type": "text/csv", "Idempotency-Key": str(uuid4())},
            content=BANK.encode(),
        ).status_code
        == 409
    )
    second = preview(
        owner,
        base
        + credit("another", "100000", "A DEMO-240")
        + credit("near", "29900", "Unknown"),
        "",
    )
    assert second["bound"] and second["rows"][1]["confidence"] == "ambiguous"
    assert confirm(second) == 200
    r = report()
    assert all(x["confidence"] == "ambiguous" for x in r["credits"])
    assert all(
        x["task"]["action"] == "verify"
        for x in owner.get("/api/v1/today").json()["buyers"]
    )
    path = URL + "/" + r["credits"][1]["id"] + "/dismiss"
    release = {
        "request_id": str(uuid4()),
        "version": r["version"],
        "reason": "Unrelated transfer checked",
    }
    assert op.post(path, json=release).status_code == 403
    assert owner.post(path, json=release).status_code == 200
    assert owner.post(path, json=release).status_code == 200
    assert owner.get("/api/v1/invoices/" + a).json()["position"]["bank_hold"]
    split = {
        "request_id": str(uuid4()),
        "version": r["version"],
        "action": "receipt",
        "amount": "10000000",
        "day": "2026-12-18",
        "invoice": a,
        "account": "TEST-ACCOUNT",
        "transaction": "first",
        "splits": {a: "6000000", b: "3000000"},
        "evidence": "Checked two bills",
    }
    assert owner.post(POST, json=split).status_code == 409
    split["version"] = report()["version"]
    assert owner.post(POST, json={**split, "day": "2026-12-17"}).status_code == 409
    assert (
        owner.post(
            POST, json={**split, "splits": {a: "6000000", c: "3000000"}}
        ).status_code
        == 422
    )
    assert owner.post(POST, json=split).json()["excess"] == "1000000"
    assert not owner.get("/api/v1/invoices/" + b).json()["position"]["bank_hold"]
    for kind in ["tds", "fee"]:
        assert (
            owner.post(
                POST,
                json={
                    "request_id": str(uuid4()),
                    "version": report()["version"],
                    "invoice": a,
                    "action": "adjust",
                    "kind": kind,
                    "amount": "10000",
                    "evidence": "Approved deduction",
                },
            ).status_code
            == 200
        )
    r = report()
    assert r["fees"] == r["tds"] == "10000"
    assert (r["gross"], r["allocated"], r["unallocated"], r["principal"]) == (
        "22990000",
        "9000000",
        "13990000",
        "25980000",
    )
    assert owner.get(URL + "?as_of=2026-12-17").json()["principal"] == "35000000"
    assert owner.get(URL + "?as_of=2026-12-19").status_code == 422


def test_manual_credit_and_reimport(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: create_app(lambda: datetime(2026, 12, 18, 9, tzinfo=UTC)),
    )
    owner = client()
    join(owner, first(admin))
    a = commit(owner, upload(owner))["rows"][0]["invoice"]
    version = owner.get(URL).json()["version"]
    manual = {
        "request_id": str(uuid4()),
        "version": version,
        "action": "receipt",
        "amount": "10000000",
        "day": "2026-12-18",
        "invoice": a,
        "account": "TEST-ACCOUNT",
        "transaction": "DEMO-R1",
        "splits": {a: "10000000"},
        "evidence": "Manual statement verification",
    }
    assert owner.post(POST, json=manual).status_code == 200
    assert (
        preview(owner, BANK.replace("100000.00", "90000"))["rows"][0]["status"]
        == "conflict"
    )
    for _ in range(2):
        p = preview(owner)
        assert (
            owner.post(
                URL + "/" + p["id"] + "/commit", json=confirmation(p)
            ).status_code
            == 200
        )
        r = owner.get(URL).json()
        assert (r["gross"], r["allocated"], r["principal"]) == (
            "16000000",
            "10000000",
            "25000000",
        )
        assert len(owner.get("/api/v1/today").json()["unmatched"]) == 2
        assert "narration" not in r["credits"][0]


def test_bank_commit_rolls_back_and_retries(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: create_app(lambda: datetime(2026, 12, 18, 9, tzinfo=UTC)),
    )
    owner = client()
    bid = join(owner, first(admin))
    a = commit(owner, upload(owner))["rows"][0]["invoice"]
    assert (
        owner.post(
            POST,
            json={
                "action": "claim",
                "invoice": a,
                "amount": "10000000",
                "evidence": "UTR-001",
                "request_id": str(uuid4()),
                "version": owner.get(URL).json()["version"],
            },
        ).status_code
        == 200
    )
    header = BANK.splitlines()[0] + ",booked_date,reference,invoice_ref,buyer_ref\n"
    data = (
        header
        + "TEST-ACCOUNT,TXN-1,2026-12-18,100000,unknown,2026-12-17,UTR-001,DEMO-240,A\n"
    )
    p = preview(owner, data)
    assert p["rows"][0]["confidence"] == "strong"
    assert "claim reference" in p["rows"][0]["reasons"][0]
    assert (
        preview(owner, data.replace("12-17", "12-14"))["rows"][0]["confidence"]
        == "ambiguous"
    )
    path = URL + "/" + p["id"] + "/commit"
    body = confirmation(p)

    def interrupt(
        conn: Any, cursor: Any, statement: str, params: Any, context: Any, many: bool
    ) -> None:
        if statement.startswith("insert into unmatched_credits"):
            raise RuntimeError("Forced rollback")

    event.listen(Engine, "before_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="Forced rollback"):
            owner.post(path, json=body)
    finally:
        event.remove(Engine, "before_cursor_execute", interrupt)
    assert owner.get(URL).json()["credits"] == []
    with admin.connect() as c:
        assert not c.scalar(
            text("select count(*) from bank_accounts where bid=:b"), {"b": bid}
        )
        assert not c.scalar(
            text(
                "select count(*) from audit_events where bid=:b and event='bank_commit'"
            ),
            {"b": bid},
        )
    assert owner.post(path, json=body).status_code == 200
    assert owner.post(path, json={**body, "version": 999}).status_code == 409
    other = preview(owner, data.replace("TEST-ACCOUNT", "SECOND-ACCOUNT"))
    assert other["rows"][0]["status"] == "new"
    assert (
        owner.post(
            URL + "/" + other["id"] + "/commit", json=confirmation(other)
        ).status_code
        == 200
    )
    assert owner.get(URL).json()["gross"] == "20000000"
    engine = database(Settings())
    with engine.connect() as conn:
        for table in ("bank_sources", "bank_events", "bank_accounts"):
            assert not conn.scalar(text(f"select count(*) from {table}"))
    engine.dispose()
