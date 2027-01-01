import json
import struct
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
import test_access
from fastapi import HTTPException
from sqlalchemy import Engine, event, text
from test_access import client, first, join
from test_imports import CSV, commit, teammate, upload

from twerz import issues, proof
from twerz.adapters.database import database
from twerz.api import create_app
from twerz.config import Settings

URL = "/api/v1/issues"


def png() -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(2)))
        + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize("release_first", [False, True])
def test_challan_hold_release(
    admin: Engine, monkeypatch: pytest.MonkeyPatch, release_first: bool
) -> None:
    now = datetime(2026, 12, 15, 9, tzinfo=UTC)
    verdict = "offline"

    def scan(data: bytes) -> bool:
        if verdict == "offline":
            raise OSError
        return verdict == "clean" and data == png()

    from twerz.intelligence import Fake, Scan

    sample = "Invoice 12345\nAmount 500"
    monkeypatch.setattr(
        "twerz.review.recognize",
        lambda data: Scan(source=sample, document=Fake().extract_document(sample)),
    )
    monkeypatch.setattr(
        test_access, "create_app", lambda: create_app(lambda: now, test_scanner=scan)
    )
    owner = client()
    bid = join(owner, first(admin))
    op = teammate(owner, bid, "operator")
    viewer = teammate(owner, bid, "viewer")
    rows = commit(owner, upload(owner, CSV.replace("DEMO,B,", "DEMO,C,")))["rows"]
    inv = rows[2]["invoice"]

    def detail(i: str = inv) -> dict[str, Any]:
        result: dict[str, Any] = owner.get("/api/v1/invoices/" + i).json()
        return result

    def command(action: str, **fields: Any) -> dict[str, Any]:
        return {
            "action": action,
            "invoice": inv,
            "version": detail()["version"],
            "request_id": str(uuid4()),
            **fields,
        }

    start = command("open", reason="Missing signed challan")
    assert viewer.post(URL, json=start).status_code == 403
    assert op.post(URL, json=start).status_code == 200
    issue = start["request_id"]
    assert (
        detail()["position"]["held"]
        and not detail(rows[1]["invoice"])["position"]["held"]
    )
    assert any(
        x["task"]["action"] == "dispute"
        for x in owner.get("/api/v1/today").json()["buyers"]
    )
    assert (
        owner.post(URL, json=command("release", issue=issue, note="early")).status_code
        == 422
    )
    assign = command(
        "assign",
        issue=issue,
        note="Dispatch",
        assignee=next(iter(detail()["members"])),
        deadline="2026-12-16",
    )
    assert op.post(URL, json=assign).status_code == 200
    attach = command(
        "attach", issue=issue, bill="DEMO-030", buyer="C", note="Signed challan DC-30"
    )

    def send(data: bytes = png(), **fields: str) -> int:
        return op.post(
            URL + "/proof",
            headers={
                "Content-Type": "image/png",
                "X-Proof-Metadata": json.dumps({**attach, **fields}),
            },
            content=data,
        ).status_code

    assert send(buyer="A") == send(bill="DEMO-080") == 404
    assert send(b"<svg/>") == send(png() + b"<script>") == 415
    assert send(bytes(proof.LIMIT + 1)) == 413
    assert send() == 503
    verdict = "infected"
    assert send() == 422
    verdict = "clean"
    assert send() == send() == 200
    doc = attach["request_id"]
    preview = command(
        "preview",
        issue=issue,
        document=doc,
        note="Signature checked",
        check="Signed challan verified",
    )
    assert op.post(URL, json=preview).status_code == 422
    path = URL + "/ticket/" + doc
    foreign = client()
    join(foreign, first(admin))
    commit(foreign, upload(foreign))
    assert foreign.post(path).status_code == 404
    ticket = op.post(path).json()
    with database(Settings()).begin() as c:
        test_access.scope(c, viewer, bid)
        assert not c.scalar(
            text(
                "select exists(select from information_schema.columns where table_name='issue_events' and column_name='proof')"
            )
        )
        assert not c.scalar(text("select has_table_privilege('issue_proofs','SELECT')"))
        assert (
            c.scalar(
                text("select read_issue_proof(:b,:k)"), {"b": bid, "k": ticket["key"]}
            )
            is None
        )
    assert owner.post(URL + "/read", json=ticket).status_code == 404
    stale = op.post(path).json()
    with admin.begin() as c:
        c.execute(
            text(
                "update issue_events set issued_at=clock_timestamp()-interval '3 minutes' where bid=:b and request_id=:k"
            ),
            {"b": bid, "k": stale["key"]},
        )
    assert op.post(URL + "/read", json=stale).status_code == 410
    with database(Settings()).begin() as c:
        test_access.scope(c, op, bid)
        for key in [doc, stale["key"]]:
            assert (
                c.scalar(text("select read_issue_proof(:b,:k)"), {"b": bid, "k": key})
                is None
            )
    assert op.post(URL + "/read", json=ticket).content == png()
    assert foreign.post(URL + "/ocr", json=ticket).status_code == 404
    scan_result = op.post(URL + "/ocr", json=ticket)
    assert scan_result.status_code == 200
    assert scan_result.json()["document"]["fields"][1]["source"]["quote"] == "500"
    preview.update(scan_id=ticket["key"], corrections={"amount": "550"})
    assert op.post(URL, json={**preview, "scan_id": str(uuid4())}).status_code == 410
    assert op.post(URL, json=preview).status_code == 200
    assert (
        op.post(URL, json={**preview, "corrections": {"amount": "501"}}).status_code
        == 409
    )
    audit_path = URL + "/scan-history"
    assert foreign.post(audit_path, json=ticket).status_code == 410
    assert viewer.post(audit_path, json=ticket).status_code == 403
    saved = owner.post(audit_path, json=owner.post(path).json()).json()
    assert saved == [
        {
            "preview": preview["request_id"],
            "original": scan_result.json(),
            "scan_id": ticket["key"],
            "corrections": {"amount": "550"},
        }
    ]
    assert "Invoice 12345" not in str(detail())
    now += timedelta(minutes=2)
    assert op.post(audit_path, json=ticket).status_code == 410
    assert op.post(URL + "/read", json=ticket).status_code == 410
    assert op.post(URL, json=preview).status_code == 200
    ack = command(
        "acknowledge",
        issue=issue,
        day="2026-12-15",
        accepted_by="Receiving",
        note="Receiving confirmed DC-30",
    )
    assert (
        op.post(URL, json=ack).status_code == op.post(URL, json=ack).status_code == 200
    )
    assert (
        op.post(
            URL,
            json=command(
                "acknowledge",
                issue=issue,
                day="2026-12-15",
                accepted_by="Receiving",
                note="Duplicate",
            ),
        ).status_code
        == 422
    )
    assert (
        op.post(
            URL,
            json={**assign, "request_id": str(uuid4()), "version": detail()["version"]},
        ).status_code
        == 422
    )
    release = command("release", issue=issue, note="Proof accepted")
    assert op.post(URL, json=release).status_code == 403
    receipt = command(
        "receipt",
        amount="1000000",
        day="2026-12-15",
        account="bank",
        transaction="C1",
        splits={inv: "1000000"},
        evidence="synthetic bank",
    )
    second = client()
    assert second.post("/api/v1/select", json={"business": bid}).status_code == 200
    assert test_access.refresh(second)["selected"] == bid
    collections = "/api/v1/collections"

    def race(left: dict[str, Any], right: dict[str, Any]) -> list[int]:
        # Queue independent sessions on the books lock in a known order.
        with ThreadPoolExecutor(2) as pool:
            futures = []
            with admin.begin() as c:
                c.execute(
                    text("select pg_advisory_xact_lock(hashtextextended(:key,0))"),
                    {"key": "books/" + bid},
                )
                for cl, body in [(owner, left), (second, right)]:
                    futures.append(
                        pool.submit(
                            cl.post,
                            URL if body["action"] == "release" else collections,
                            json=body,
                        )
                    )
                    until = time.monotonic() + 5
                    while c.scalar(
                        text("""select count(*) from pg_locks w join pg_locks h
                      using(locktype,database,classid,objid,objsubid) where h.pid=pg_backend_pid()
                      and h.locktype='advisory' and h.granted and not w.granted""")
                    ) != len(futures):
                        assert time.monotonic() < until, (
                            "Request did not reach books lock"
                        )
                        time.sleep(0.01)
            return [r.result().status_code for r in futures]

    def fail_release(*args: Any) -> None:
        if "insert into issue_events" in args[2]:
            raise HTTPException(503, "Synthetic rollback")

    event.listen(Engine, "after_cursor_execute", fail_release)
    try:
        assert owner.post(URL, json=release).status_code == 503
    finally:
        event.remove(Engine, "after_cursor_execute", fail_release)
    assert detail()["version"] == release["version"] and detail()["issue_hold"]
    if release_first:
        assert race(release, receipt) == [200, 409]
        assert (
            not detail()["issue_hold"] and detail()["current"]["principal"] == "3000000"
        )
        receipt["version"] = detail()["version"]
        assert owner.post(collections, json=receipt).status_code == 200
    else:
        assert race(receipt, release) == [200, 409]
        assert detail()["issue_hold"]
    assert detail()["current"]["principal"] == "2000000"

    def mail(action: str, **kw: Any) -> dict[str, Any]:
        state = owner.post("/api/v1/mail/thread/" + inv).json()
        response = owner.post(
            "/api/v1/mail",
            json={**command(action), "revision": state["revision"], **kw},
        )
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    # A new buyer dispute invalidates the previously checked attachment.
    mail("policy", enabled=True)
    mail("bank_check")
    address = "proof@example.test"
    mail("grant", address=address)
    mail("grant", address=address, purpose="documents")
    if release_first:
        draft = mail("preview", address=address, proof=doc)
        approved = mail("approve", target=draft["id"], fingerprint=draft["fingerprint"])
        assert approved["action"] == "approved", approved
    else:
        assert not owner.post("/api/v1/mail/thread/" + inv).json()["proofs"]
    other = command(
        "open", reason="Quality dispute", scope="buyer", invoice=rows[1]["invoice"]
    )
    assert op.post(URL, json=other).status_code == 200
    if release_first:
        blocked = owner.post("/api/v1/mail/dispatch/" + approved["submission"]).json()
        assert "stale proof" in blocked["reasons"]
    if not release_first:
        release["version"] = detail()["version"]
    assert race(release, release) == [200, 200]
    assert owner.post(URL, json=release).json()["balance"] == (
        "3000000" if release_first else "2000000"
    )
    assert detail()["related_issues"][0]["invoice"] == other["invoice"]
    for action in ["hold", "claim"]:
        fields = {"amount": "1000"} if action == "claim" else {}
        assert (
            owner.post(
                collections, json=command(action, evidence="Check receipt", **fields)
            ).status_code
            == 200
        )
    assert {e["action"] for e in detail()["position"]["blockers"]} == {"hold", "claim"}
    with admin.connect() as c:
        assert (
            c.scalar(
                text(
                    "select count(*) from audit_events join outbox using(bid,id) where bid=:b and event='collection_release'"
                ),
                {"b": bid},
            )
            == 1
        )
    assert detail()["issue_hold"]
    assert len(detail()["issues"][0]["events"]) == 6
    # A ticket is only usable while the original member still has access.
    live = op.post(path).json()
    with admin.begin() as c:
        c.execute(
            text(
                "update memberships set active=false where bid=:bid and role='operator'"
            ),
            {"bid": bid},
        )
    assert op.post(URL + "/read", json=live).status_code in (401, 403)
    disputed = rows[1]["invoice"]
    full = command(
        "receipt",
        invoice=disputed,
        amount="8000000",
        day="2026-12-15",
        account="bank",
        transaction="C2",
        splits={disputed: "8000000"},
        evidence="second synthetic bank receipt",
    )
    assert owner.post("/api/v1/collections", json=full).status_code == 200
    assert detail(disputed)["current"]["principal"] == "0"
    assert detail(disputed)["issue_hold"]
    task = next(
        x["task"]
        for x in owner.get("/api/v1/today").json()["buyers"]
        if x["name"] == "C"
    )
    assert task["invoice"] == disputed and task["action"] == "dispute"
    unresolved = command(
        "release", invoice=disputed, issue=other["request_id"], note="Paid"
    )
    assert owner.post(URL, json=unresolved).status_code == 422
    with admin.connect() as c:
        assert (
            c.scalar(
                text(
                    "select count(*) from audit_events join outbox using(bid,id) where bid=:bid and event='collection_access'"
                ),
                {"bid": bid},
            )
            == 3  # proof, OCR and private review history
        )


@pytest.mark.parametrize(
    ("reason", "resolution"),
    [
        (
            "GRN pending",
            {
                "receiving_reference": "GRN 42",
                "accounts_next_step": "Pay Friday",
                "decision": "Receipt confirmed",
            },
        ),
        (
            "PO mismatch",
            {"mismatch": "Line 2 rate differs", "decision": "PO resolution accepted"},
        ),
        (
            "Quality dispute",
            {"finding": "Inspection passed", "decision": "Quality resolution accepted"},
        ),
        (
            "Unknown",
            {"finding": "Duplicate query", "decision": "Cause identified and resolved"},
        ),
    ],
)
def test_specific_resolution(reason: issues.Reason, resolution: dict[str, str]) -> None:
    now = datetime(2026, 12, 15, 9, tzinfo=UTC)
    common = {"invoice": uuid4(), "request_id": uuid4(), "version": 1}
    first = issues.IssueEvent.model_validate(
        dict(
            **common, action="open", reason=reason, actor=uuid4(), at=now, balance="100"
        )
    )
    case = issues.Issue(events=[first, first.model_copy(update={"action": "preview"})])
    ack = dict(
        **common,
        action="acknowledge",
        accepted_by="Asha",
        day=now.date(),
        note="Agreed",
    )

    def check(fields: dict[str, str]) -> None:
        issues.validate(
            issues.IssueCommand.model_validate({**ack, **fields}),
            case,
            now.date(),
            set(),
            False,
        )

    with pytest.raises(HTTPException):
        check({})
    for key in resolution:
        with pytest.raises(HTTPException):
            check({k: v for k, v in resolution.items() if k != key})
    with pytest.raises(HTTPException):
        check({**resolution, "decision": "Document verified"})
    check(resolution)
    release = issues.IssueCommand.model_validate(
        {**common, "action": "release", "note": "Owner approved"}
    )
    legacy = issues.IssueEvent.model_validate(
        {**ack, "actor": first.actor, "at": now, "balance": "100"}
    )
    case.events.append(legacy)
    with pytest.raises(HTTPException):
        issues.validate(release, case, now.date(), set(), False)
    check(resolution)
    case.events.append(legacy.model_copy(update=resolution))
    issues.validate(release, case, now.date(), set(), False)
