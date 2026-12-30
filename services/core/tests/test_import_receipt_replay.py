"""E02B financial boundary exercised through the existing audited imports API."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
import test_access
from sqlalchemy import Engine, text
from test_access import client, first, join
from test_bank import BANK, POST, URL, preview
from test_imports import CHANGED, commit, confirmation, upload

from twerz.api import create_app


def test_books_refresh_after_approved_receipt(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        test_access,
        "create_app",
        lambda: create_app(lambda: datetime(2026, 12, 21, 9, tzinfo=UTC)),
    )
    owner = client()
    bid = join(owner, first(admin))
    opening = commit(owner, upload(owner, CHANGED))
    invoice = opening["rows"][1]["invoice"]
    repeat = commit(owner, upload(owner, CHANGED))
    assert repeat["rows"][1]["status"] == "unchanged"
    assert repeat["rows"][1]["current"]["principal"] == "7000000"

    bank = preview(owner, BANK)
    assert (
        owner.post(f"{URL}/{bank['id']}/commit", json=confirmation(bank)).status_code
        == 200
    )
    refreshed = CHANGED.replace("2026-12-14", "2026-12-21").replace(
        "80000.00,70000", "80000.00,40000"
    )
    stale = upload(owner, refreshed)
    assert stale["rows"][1]["status"] == "difference"
    receipt = {
        "action": "receipt",
        "amount": "3000000",
        "invoice": invoice,
        "day": "2026-12-18",
        "version": owner.get(URL).json()["version"],
        "account": "TEST-ACCOUNT",
        "transaction": "DEMO-R2",
        "evidence": "Checked statement",
        "splits": {invoice: "3000000"},
        "request_id": str(uuid4()),
    }
    assert owner.post(POST, json=receipt).status_code == 200
    assert (
        owner.post(
            f"/api/v1/imports/{stale['id']}/commit", json=confirmation(stale)
        ).status_code
        == 409
    )

    for balance, status in (
        ("40000", "unchanged"),
        ("40000", "unchanged"),
        ("20000", "difference"),
    ):
        report = commit(
            owner, upload(owner, refreshed.replace(",40000.00,", f",{balance}.00,"))
        )
        row = report["rows"][1]
        assert row["invoice"] == invoice and row["status"] == status
        assert row["current"]["principal"] == "4000000"
        assert report["tracked_total"] == "31000000"
        ledger = owner.get(URL).json()
        assert ledger["allocated"] == "3000000"
        assert (
            next(x["balance"] for x in ledger["invoices"] if x["id"] == invoice)
            == "4000000"
        )

    detail = owner.get(f"/api/v1/invoices/{invoice}").json()
    assert detail["opening_version"] == 1
    assert detail["history"][-1]["reported"]["principal"] == "7000000"
    assert detail["current"]["principal"] == "4000000"
    assert detail["history"][0]["status"] == "difference"
    with admin.connect() as c:
        assert (
            c.scalar(
                text("""select count(*) from audit_events join outbox using(bid,id)
            where bid=:bid and event='import_commit'"""),
                {"bid": bid},
            )
            == 5
        )
