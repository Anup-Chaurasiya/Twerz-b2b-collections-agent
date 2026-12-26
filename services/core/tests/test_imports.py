from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_access import client, first, join, refresh, scope

from twerz import book_store
from twerz.adapters.database import database
from twerz.config import Settings

CSV = """source_company,buyer_ref,invoice_ref,issued_on,due_on,original_inr,open_inr,as_of
DEMO,A,DEMO-240,2026-11-02,2026-12-02,240000.00,240000.00,2026-12-14
DEMO,B,DEMO-080,2026-11-05,2026-12-05,80000.00,80000.00,2026-12-14
DEMO,C,DEMO-030,2026-11-07,2026-12-07,30000.00,30000.00,2026-12-14
"""
CHANGED = CSV.replace("80000.00,80000", "80000.00,70000")
MIXED = CHANGED + "DEMO,D,D-20,2026-11-01,2026-12-01,20000,20000,2026-12-14\n"
URL = "/api/v1/imports"


def upload(
    cl: TestClient, data: str = CSV, mapping: str = "0,1,2,3,4,5,6,7"
) -> dict[str, Any]:
    res = cl.post(
        URL,
        content=data.encode(),
        headers={
            "Content-Type": "text/csv",
            "X-Columns": mapping,
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert res.status_code == 200, res.text
    result: dict[str, Any] = res.json()
    return result


def confirmation(preview: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": preview["version"],
        "preview_hash": preview["preview_hash"],
        "request_id": str(uuid4()),
    }


def commit(cl: TestClient, preview: dict[str, Any]) -> dict[str, Any]:
    res = cl.post(f"{URL}/{preview['id']}/commit", json=confirmation(preview))
    assert res.status_code == 200, res.text
    result: dict[str, Any] = res.json()
    return result


def test_opening_import_replay(admin: Engine) -> None:
    cl = client()
    bid = join(cl, first(admin))
    preview = upload(cl)
    assert preview["file_total"] == "35000000"
    assert preview["tracked_total"] == "35000000"
    stale = upload(cl)
    body = confirmation(preview)
    path = f"{URL}/{preview['id']}/commit"
    assert cl.post(path, json={**body, "version": 999}).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda _: cl.post(path, json=body), range(2))
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    assert cl.post(path, json={**body, "preview_hash": "0" * 64}).status_code == 409
    assert (
        cl.post(f"{URL}/{stale['id']}/commit", json=confirmation(stale)).status_code
        == 409
    )
    same = commit(cl, upload(cl))
    assert [r["status"] for r in same["rows"]] == ["unchanged"] * 3
    assert same["tracked_total"] == "35000000"
    diff = commit(cl, upload(cl, CHANGED))
    assert diff["file_total"] == "34000000" and diff["tracked_total"] == "35000000"
    assert diff["rows"][1]["status"] == "difference"
    removed = commit(cl, upload(cl, CSV[: CSV.index("DEMO,C")]))
    assert removed["rows"][-1]["status"] == "missing"
    assert removed["tracked_total"] == "35000000"
    mixed = commit(cl, upload(cl, MIXED))
    assert mixed["file_total"] == "36000000" and mixed["tracked_total"] == "37000000"
    assert [r["status"] for r in mixed["rows"]] == [
        "unchanged",
        "difference",
        "unchanged",
        "new",
    ]
    with admin.connect() as c:
        params = {"b": bid}
        assert (
            c.scalar(
                text("select count(*) from invoice_snapshots where bid=:b"), params
            )
            == 4
        )
        assert (
            c.scalar(
                text(
                    "select count(*) from audit_events join outbox using(bid,id) where bid=:b and event='import_commit'"
                ),
                params,
            )
            == 5
        )


def teammate(owner: TestClient, bid: str, role: str) -> TestClient:
    person = "accounts" if role == "operator" else "viewer"
    code = owner.post(
        "/api/v1/invite",
        json={
            "business": bid,
            "email": person + "@example.test",
            "role": role,
            "request_id": str(uuid4()),
        },
    ).json()["code"]
    other = client(person)
    assert join(other, code) == bid
    return other


def test_isolation_review_and_opening(admin: Engine) -> None:
    owner = client()
    bid = join(owner, first(admin))
    operator = teammate(owner, bid, "operator")
    viewer = teammate(owner, bid, "viewer")
    original = commit(operator, upload(operator, CHANGED))
    assert original["tracked_total"] == "34000000"
    inv = original["rows"][1]["invoice"]
    path = f"/api/v1/invoices/{inv}"
    assert viewer.get(path).json()["current"]["principal"] == "7000000"
    assert (
        viewer.post(
            URL + "/columns", content=CSV, headers={"Content-Type": "text/csv"}
        ).status_code
        == 403
    )
    assert commit(operator, upload(operator, CHANGED))["tracked_total"] == "34000000"
    changed = commit(operator, upload(operator))
    invoice = operator.get(path).json()
    assert invoice["current"]["principal"] == "7000000"
    assert invoice["history"][0]["reported"]["principal"] == "8000000"
    decision = {
        "version": invoice["version"],
        "batch": changed["id"],
        "action": "correct",
        "request_id": str(uuid4()),
    }
    assert operator.post(path + "/review", json=decision).status_code == 403
    for _ in range(2):
        assert owner.post(path + "/review", json=decision).status_code == 200
    corrected = viewer.get(path).json()
    assert (
        corrected["opening_version"] == 2
        and corrected["current"]["principal"] == "8000000"
    )
    assert corrected["history"][-1]["reported"]["principal"] == "7000000"
    assert (
        owner.post(
            path + "/review", json={**decision, "request_id": str(uuid4())}
        ).status_code
        == 409
    )
    later = commit(operator, upload(operator, CHANGED.replace("12-14", "12-15")))
    review = {
        **decision,
        "batch": later["id"],
        "version": operator.get(path).json()["version"],
        "request_id": str(uuid4()),
    }
    assert owner.post(path + "/review", json=review).status_code == 409
    assert (
        operator.post(path + "/review", json={**review, "action": "keep"}).status_code
        == 200
    )
    assert viewer.get(path).json()["history"][0]["decision"] == "keep"
    second = commit(operator, upload(operator, CSV.replace("DEMO,", "OTHER,")))
    assert second["tracked_total"] == "35000000"
    assert second["rows"][1]["invoice"] != inv
    pending = upload(operator, CSV.replace("DEMO,", "OTHER,"))
    dest = join(owner, first(admin))
    assert owner.get(path).status_code == 404
    assert owner.get(URL).json() == []
    assert owner.get(URL + "/" + original["id"]).status_code == 404
    assert (
        owner.post(
            f"{URL}/{pending['id']}/commit", json=confirmation(pending)
        ).status_code
        == 404
    )
    with database(Settings()).begin() as c:
        scope(c, owner, dest)
        for table in (
            "import_batches",
            "import_actions",
            "invoices",
            "source_rows",
            "invoice_snapshots",
        ):
            assert c.scalar(text(f"select count(*) from {table}")) == 0
    assert commit(owner, upload(owner))["rows"][1]["invoice"] != inv
    assert owner.post("/api/v1/select", json={"business": bid}).status_code == 200
    refresh(owner)
    assert owner.get(path).json()["company"] == "DEMO"
    with admin.begin() as c:
        c.execute(
            text(
                "update memberships set active=false where bid=:b and role='operator'"
            ),
            {"b": bid},
        )
    assert (
        operator.post(
            f"{URL}/{pending['id']}/commit", json=confirmation(pending)
        ).status_code
        == 401
    )


def test_mapping_limits_and_masking(admin: Engine) -> None:
    cl = client()
    join(cl, first(admin))
    headers = {"Content-Type": "text/csv"}
    data = (
        CSV.replace("source_company,buyer_ref", "Customer,Books")
        .replace("DEMO,A,", "A,DEMO,")
        .replace("DEMO,B,", "B,DEMO,")
        .replace("DEMO,C,", "C,DEMO,")
    )
    columns = URL + "/columns"
    first_map = cl.post(columns, headers=headers, content=data).json()
    assert not first_map["saved"] and first_map["mapping"][:2] == [-1, -1]
    mapped = upload(
        cl,
        data + "C,DEMO,DEMO-030,2026-11-07,2026-12-07,30000,30000,2026-12-14\n",
        "1,0,2,3,4,5,6,7",
    )
    assert (
        mapped["file_total"] == "35000000"
        and mapped["rows"][-1]["status"] == "duplicate"
    )
    commit(cl, mapped)
    saved = cl.post(columns, headers=headers, content=data).json()
    assert saved["saved"] and saved["mapping"][:2] == [1, 0]
    assert len(cl.get(URL).json()) == 1
    assert cl.get(URL + "/" + mapped["id"]).json() == mapped
    for bad in (
        "=HYPERLINK(secret)",
        "@secret",
        "+secret",
        "-secret",
        "2026-02-30",
        "20261201",
        "2026-2-01",
        "2026-12-02T00:00",
    ):
        error = upload(cl, CSV.replace("2026-12-02", bad))
        assert (
            error["errors"][0]["line"] == 2
            and "secret" not in str(error)
            and "DEMO" not in str(error)
        )
    for amount in (
        "1.234",
        "1e3",
        "1,3",
        "NaN",
        "0.0001",
        "240001",
        "123456789123456789",
    ):
        assert "errors" in upload(
            cl, CSV.replace("240000.00,240000.00", "240000.00," + amount)
        )
    assert "errors" in upload(cl, CSV.replace("DEMO,C", "OTHER,C"))
    assert "errors" in upload(cl, CSV + CHANGED.splitlines()[2])
    for raw in (
        b"PK\x03\x04",
        b"\xff",
        b"\x00",
        CSV.splitlines()[0] + "\n" + (CSV.splitlines()[1] + "\n") * 1001,
    ):
        assert cl.post(columns, headers=headers, content=raw).status_code == 422
    assert cl.post(columns, headers=headers, content=b"x" * 1048577).status_code == 413
    assert len(cl.get(URL).json()) == 1


def test_writer_race_and_scoped_keys(admin: Engine) -> None:
    owner = client()
    bid = join(owner, first(admin))
    other = teammate(owner, bid, "operator")
    extra = (
        CSV
        + "DEMO,A,DEMO-240,2025-11-02,2025-12-02,20,10,2026-12-14\nDEMO,B,DEMO-240,2026-11-02,2026-12-02,20,10,2026-12-14\n"
    )
    pending = [upload(cl, extra) for cl in (owner, other)]

    def submit(pair: tuple[TestClient, dict[str, Any]]) -> int:
        cl, p = pair
        return cl.post(f"{URL}/{p['id']}/commit", json=confirmation(p)).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(submit, zip((owner, other), pending, strict=True))) == [
            200,
            409,
        ]
    assert owner.get(URL).json()[0]["tracked_total"] == "35002000"
    assert len(owner.get(URL).json()) == 1


def test_rollback_retry_and_request_binding(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    cl = client()
    bid = join(cl, first(admin))
    headers = {
        "Content-Type": "text/csv",
        "X-Columns": "0,1,2,3,4,5,6,7",
        "Idempotency-Key": str(uuid4()),
    }
    preview = cl.post(URL, content=CSV, headers=headers).json()
    assert cl.post(URL, content=CSV, headers=headers).json() == preview
    assert cl.post(URL, content=CHANGED, headers=headers).status_code == 409
    path = f"{URL}/{preview['id']}/commit"
    body = confirmation(preview)
    assert cl.post(path, json={**body, "preview_hash": "0" * 64}).status_code == 409
    record = book_store.record

    def interrupt(*args: Any) -> None:
        record(*args)
        raise RuntimeError("Simulate failure after audit")

    with monkeypatch.context() as patch:
        patch.setattr(book_store, "record", interrupt)
        with pytest.raises(RuntimeError, match="after audit"):
            cl.post(path, json=body)
    with admin.begin() as c:
        for table in ("invoices", "buyers", "source_rows", "invoice_snapshots"):
            assert not c.scalar(
                text(f"select count(*) from {table} where bid=:bid"), {"bid": bid}
            )
        assert (
            c.scalar(
                text(
                    "select count(*) from audit_events join outbox using(bid,id) where bid=:bid and event like 'import_%'"
                ),
                {"bid": bid},
            )
            == 1
        )
    assert cl.get(URL).json() == []
    assert cl.post(path, json=body).json() == preview
    assert len(cl.get(URL).json()) == 1
