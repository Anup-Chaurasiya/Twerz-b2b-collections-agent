from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import test_access
from sqlalchemy import Engine
from test_access import client, first, join
from test_bank import POST, URL, preview
from test_imports import CSV, commit, confirmation, teammate, upload

from twerz.api import create_app

R = "/api/v1/results"
P = R + "/pilot"


@pytest.mark.usefixtures("bucket")
def test_enrol(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 14, 9, tzinfo=UTC)
    monkeypatch.setattr(test_access, "create_app", lambda: create_app(lambda: now))
    owner = client()
    bid = join(owner, first(admin))
    op = teammate(owner, bid, "operator")
    other = client()
    join(other, first(admin))
    a = commit(owner, upload(owner))["rows"][0]["invoice"]

    def command() -> dict[str, object]:
        return {"request_id": str(uuid4()), "version": owner.get(R).json()["version"]}

    body = dict(**command(), business=bid, day="2026-12-14")
    assert owner.post(R + "/freeze", json=body).status_code == 200
    now += timedelta(days=1)
    body.update(day="2026-12-15", request_id=str(uuid4()))
    path = P + "?business=" + bid
    for denied in (other, op):
        assert denied.post(P, json=body).status_code == 403
        assert denied.get(path).status_code == 403
    assert owner.post(P, json=dict(body, version=0)).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        assert list(
            pool.map(lambda _: owner.post(P, json=body).status_code, range(2))
        ) == [200, 200]
    assert owner.post(P, json=dict(body, request_id=str(uuid4()))).status_code == 409
    assert owner.get(R).json()["frozen"].startswith("2026-12-14")
    initial = owner.get(path)
    assert initial.status_code == 200
    assert bid not in initial.text and a not in initial.text
    assert initial.json()["opening_paise"] == 35000000
    now += timedelta(days=3)
    assert owner.get(path).status_code == 409
    commit(owner, upload(owner, CSV.replace("2026-12-14", "2026-12-18")))
    bank = preview(owner)
    assert (
        owner.post(
            URL + "/" + bank["id"] + "/commit", json=confirmation(bank)
        ).status_code
        == 200
    )
    receipt = dict(
        **command(),
        action="receipt",
        invoice=a,
        day="2026-12-18",
        amount="10000000",
        splits={a: "10000000"},
        account="TEST-ACCOUNT",
        transaction="DEMO-R1",
        evidence="verified",
    )
    with ThreadPoolExecutor(2) as pool:
        posting = pool.submit(owner.post, POST, json=receipt)
        concurrent = pool.submit(owner.get, path)
        assert posting.result().status_code == 200
        observed = concurrent.result().json()
        assert (observed["recovered_paise"], observed["partial"]) in (
            (0, 0),
            (10000000, 1),
        )
    assert owner.post(POST, json=receipt).status_code == 200
    summary = owner.get(path).json()
    assert summary["recovered_paise"] == 10000000 and summary["partial"] == 1
    assert summary["weekly_actions"] == [1, 0, 0, 0]
    assert (
        owner.post(
            POST,
            json=dict(
                **command(),
                action="reverse",
                target=receipt["request_id"],
                invoice=a,
                evidence="correction",
            ),
        ).status_code
        == 200
    )
    assert owner.get(path).json()["recovered_paise"] == 0
