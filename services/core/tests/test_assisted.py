from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_imports import commit, upload
from test_platform import accounts  # noqa: F401

from twerz.adapters.database import database
from twerz.config import WorkerSettings
from twerz.results import build_one

URL = "/api/v1/billing"


@pytest.mark.parametrize("late", [True, False])
def test_assisted(
    accounts: tuple[TestClient, TestClient, str],  # noqa: F811
    admin: Engine,
    late: bool,
) -> None:
    owner, staff, bid = accounts
    with admin.begin() as c:
        if late:
            c.execute(
                text(
                    "update access_terms set until_at=now()-interval '3 days' where bid=:b"
                ),
                {"b": bid},
            )
        prior = c.scalar(
            text("select until_at from access_terms where bid=:b"), {"b": bid}
        )
    order = {
        "bid": bid,
        "ticket": str(uuid4()),
        "request_id": str(uuid4()),
        "action": "order",
        "paise": 149900,
        "message": "Approve 30 days",
        "version": 0,
    }
    for _ in range(2):
        assert owner.post(URL, json=order).is_success
    path = "/api/v1/requests?bid=" + bid
    assert owner.get(path).json()[0]["plan"]["plan_version"] == 1
    payment = dict(
        order,
        action="settle",
        access_version=1,
        reference=uuid4().hex.upper(),
        version=1,
        request_id=str(uuid4()),
    )
    assert owner.post(URL, json=payment).status_code == 403
    assert staff.post(URL, json=dict(payment, reference=None)).status_code == 409
    assert (
        staff.post(
            "/api/v1/platform/requests",
            json=dict(payment, decision="approved", reply="skip", months=1),
        ).status_code
        == 409
    )
    assert staff.post(URL, json=dict(payment, access_version=999)).status_code == 409
    before = datetime.now(UTC)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: staff.post(URL, json=payment), range(2)))
    assert all(response.is_success for response in responses)
    assert (
        staff.post(URL, json=dict(payment, request_id=str(uuid4()))).status_code == 409
    )
    row = owner.get(path).json()[0]
    end = datetime.fromisoformat(row["until_at"])
    assert end == datetime.fromisoformat(row["plan"]["starts"]) + timedelta(days=30)
    if late:
        assert end >= before + timedelta(days=30)
    else:
        assert end == prior + timedelta(days=30)
    cancel = dict(order, action="cancel", request_id=str(uuid4()), version=2, paise=0)
    assert owner.post(URL, json=cancel).is_success
    for v, amount in [(3, 4900), (4, 145000)]:
        assert datetime.fromisoformat(owner.get(path).json()[0]["until_at"]) == end
        refund = dict(
            payment,
            access_version=row["version"],
            action="refund",
            request_id=str(uuid4()),
            version=v,
            paise=amount,
        )
        assert staff.post(URL, json=refund).status_code == 409
        refund["reference"] = uuid4().hex.upper()
        for _ in range(2):
            assert staff.post(URL, json=refund).is_success
    row = owner.get(path).json()[0]
    assert row["plan"]["refunded"] == 149900
    assert datetime.fromisoformat(row["until_at"]) <= max(datetime.now(UTC), prior)


@pytest.mark.usefixtures("bucket")
def test_exit_export(
    accounts: tuple[TestClient, TestClient, str],  # noqa: F811
    admin: Engine,
) -> None:
    owner, _, bid = accounts
    invoice = commit(owner, upload(owner))["rows"][0]["invoice"]
    with admin.begin() as c:
        c.execute(
            text(
                "update access_terms set until_at=now()-interval '1 day' where bid=:b"
            ),
            {"b": bid},
        )
    root = "/api/v1/results"
    report = owner.get(root).json()
    key = str(uuid4())
    body = {"business": bid, "request_id": key, "version": report["version"]}
    assert (
        owner.post(root + "/freeze", json=dict(body, day=report["day"])).status_code
        == 403
    )
    assert owner.post(root + "/exports", json=dict(body, invoice=invoice)).is_success
    worker = database(WorkerSettings())
    try:
        assert build_one(worker, lambda: datetime.now(UTC))
    finally:
        worker.dispose()
    token = owner.post(f"{root}/exports/{key}/ticket")
    assert token.is_success
    assert owner.post(root + "/exports/download", json=token.json()).content.startswith(
        b"PK"
    )
    assert not owner.post(root + "/exports/download", json=token.json()).is_success
