import hmac
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
import test_access
from sqlalchemy import Engine
from test_access import client, first, join
from test_imports import CSV, commit, teammate, upload

from twerz import mail
from twerz.api import create_app

URL = "/api/v1/mail"


def test_inbox(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 15, 9, tzinfo=UTC)
    monkeypatch.setattr(test_access, "create_app", lambda: create_app(lambda: now))
    secret = uuid4().hex
    monkeypatch.setenv("TWERZ_FAKE_MAIL_SECRET", secret)
    owner = client()
    bid = join(owner, first(admin))
    data = (
        CSV
        + "DEMO,D,DEMO-040,2026-11-07,2026-12-07,40000,40000,2026-12-14\nDEMO,E,DEMO-050,2026-11-07,2026-12-07,50000,50000,2026-12-14\n"
    )
    rows = commit(owner, upload(owner, data))["rows"]
    i = rows[0]["invoice"]

    def thread() -> dict[str, Any]:
        result: dict[str, Any] = owner.post(URL + "/thread/" + i).json()
        return result

    def act(action: str, status: int = 200, **kw: Any) -> dict[str, Any]:
        t = thread()
        res = owner.post(
            URL,
            json={
                "action": action,
                "invoice": i,
                "request_id": str(uuid4()),
                "revision": t["revision"],
                "version": t["version"],
                **kw,
            },
        )
        assert res.status_code == status, res.text
        data: dict[str, Any] = res.json()
        return data

    def queue() -> str:
        d = act("preview", address=address, message="Hello team, thank you.")
        a = act("approve", target=d["id"], fingerprint=d["fingerprint"])
        assert a["action"] == "approved", a
        return str(a["submission"])

    def dispatch(s: str) -> dict[str, Any]:
        data: dict[str, Any] = owner.post(URL + "/dispatch/" + s).json()
        return data

    def webhook(age: int = 0, tamper: bool = False, **fields: Any) -> int:
        raw = json.dumps(fields).encode()
        stamp = str(int(now.timestamp()) - age)
        sig = hmac.digest(
            secret.encode(), f"{bid}.{stamp}.".encode() + raw, "sha256"
        ).hex()
        return owner.post(
            URL + "/webhook",
            content=raw + (b" " if tamper else b""),
            headers={"x-mail-time": stamp, "x-mail-signature": sig},
        ).status_code

    assert (
        teammate(owner, bid, "operator").post(URL + "/thread/" + i).status_code == 403
    )
    address = "first@example.test"
    act("policy", enabled=True)
    act("grant", address=address)
    act("grant", 422, address="bad@example.org")
    act("preview", 422, address=address, message="Pay 500 by tomorrow")
    act("preview", 409, address=address, proof=str(uuid4()))
    s = queue()
    event = {
        "event": str(uuid4()),
        "invoice": i,
        "sender": address,
        "kind": "reply",
        "message": "Paid yesterday",
    }
    assert webhook(age=301, **event) == 403
    assert webhook(tamper=True, **event) == 403
    assert webhook(**event) == 200
    assert webhook(**event) == 409
    assert "claim pending" in dispatch(s)["reasons"]
    assert (
        owner.get("/api/v1/invoices/" + i).json()["current"]["principal"] == "24000000"
    )
    i = rows[1]["invoice"]
    address = "second@example.test"
    act("grant", address=address)
    s = queue()
    act("stop")
    now += timedelta(seconds=1)
    assert "opt-out" in dispatch(s)["reasons"]
    for index, action in ((3, "receipt"), (4, "uncertain")):
        i = rows[index]["invoice"]
        address = f"buyer{index}@example.test"
        act("grant", address=address)
        s = queue()
        fields = (
            {
                "amount": "4000000",
                "account": "bank",
                "transaction": "D1",
                "day": "2026-12-15",
                "splits": {i: "4000000"},
            }
            if index == 3
            else {}
        )
        res = owner.post(
            "/api/v1/collections",
            json={
                "invoice": i,
                "version": thread()["version"],
                "request_id": str(uuid4()),
                "action": action,
                "evidence": "verified bank" if index == 3 else "Contested payment",
                **fields,
            },
        )
        assert res.status_code == 200, res.text
        assert ("paid" if index == 3 else "hold") in dispatch(s)["reasons"]
    i = rows[2]["invoice"]
    address = "third@example.test"
    act("grant", address=address)
    s = queue()
    foreign = client()
    join(foreign, first(admin))
    assert foreign.post(URL + "/dispatch/" + s).status_code == 404
    act("revoke", address=address)
    assert "permission changed" in dispatch(s)["reasons"]
    act("grant", address=address)
    s = queue()
    act("preview", address=address, language="hi")
    assert "approval invalidated" in dispatch(s)["reasons"]
    s = queue()
    act("policy", enabled=False)
    assert "email disabled" in dispatch(s)["reasons"]
    act("policy", enabled=True)
    s = queue()
    act("policy", enabled=True, start=15)
    assert dispatch(s)["action"] == "waiting"
    now += timedelta(hours=1)
    preview_id = next(
        e["target"]
        for e in thread()["events"]
        if e.get("submission") == s and e["action"] == "approved"
    )
    assert (
        owner.post(URL + "/dispatch/" + s + "?timeout=true").json()["action"]
        == "unknown"
    )
    act("cancel", 409, target=preview_id)
    assert dispatch(s)["reconciled"]
    act("cancel", 409, target=preview_id)
    assert dispatch(s)["action"] == "acknowledged"
    assert "frequency limit" in act("preview", address=address)["reasons"]
    for kind in ("delivered", "read"):
        assert (
            webhook(
                event=str(uuid4()), invoice=i, sender=address, kind=kind, submission=s
            )
            == 200
        )
    act("policy", enabled=True, cap=2)
    pending = queue()
    for sender, target in (("unknown@example.test", s), (address, str(uuid4()))):
        assert (
            webhook(
                event=str(uuid4()),
                invoice=i,
                sender=sender,
                kind="reply",
                submission=target,
                message="Paid",
            )
            == 200
        )
        assert thread()["events"][-1]["action"] == "manual review"
    assert "claim pending" in dispatch(pending)["reasons"]

    def resolve(hold: str) -> None:
        res = owner.post(
            "/api/v1/collections",
            json={
                "action": "resolve",
                "invoice": i,
                "version": thread()["version"],
                "request_id": str(uuid4()),
                "target": hold,
                "evidence": "Owner verified reply",
            },
        )
        assert res.status_code == 200, res.text

    resolve(
        next(
            e["hold"]
            for e in thread()["events"]
            if e["action"] == "manual review" and e["sender"] == address
        )
    )
    visit = act(
        "reply",
        address=address,
        message="Please stop by tomorrow to collect the cheque.",
    )
    assert "opt-out" not in act("preview", address=address)["reasons"]
    resolve(visit["hold"])
    delayed = queue()
    act("policy", enabled=True, start=17, cap=2)
    assert dispatch(delayed)["action"] == "waiting"
    now += timedelta(days=1)
    assert {"expired", "stale records"} <= set(dispatch(delayed)["reasons"])
    all_events = []
    for row in rows:
        i = row["invoice"]
        all_events.extend(thread()["events"])
    inbox = [e for e in all_events if e["action"] == "accepted"]
    assert len(inbox) == 1 and inbox[0]["draft"] == next(
        e["draft"]
        for e in all_events
        if e["action"] == "approved" and e["submission"] == s
    )


@pytest.mark.parametrize("opted_out", [False, True])
def test_interrupted_submission(
    admin: Engine, monkeypatch: pytest.MonkeyPatch, opted_out: bool
) -> None:
    now = datetime(2026, 12, 15, 9, tzinfo=UTC)
    monkeypatch.setattr(test_access, "create_app", lambda: create_app(lambda: now))
    owner = client()
    join(owner, first(admin))
    invoice = commit(owner, upload(owner, CSV))["rows"][0]["invoice"]

    def thread() -> dict[str, Any]:
        return dict(owner.post(URL + "/thread/" + invoice).json())

    def act(action: str, **fields: Any) -> dict[str, Any]:
        state = thread()
        res = owner.post(
            URL,
            json={
                "action": action,
                "invoice": invoice,
                "request_id": str(uuid4()),
                "version": state["version"],
                "revision": state["revision"],
                **fields,
            },
        )
        assert res.status_code == 200, res.text
        return dict(res.json())

    act("policy", enabled=True)
    act("grant", address="retry@example.test")
    draft = act("preview", address="retry@example.test")
    approval = act("approve", target=draft["id"], fingerprint=draft["fingerprint"])
    path = URL + "/dispatch/" + approval["submission"]
    submit = mail.fake_submit

    def interrupt(*args: Any) -> None:
        raise RuntimeError("interrupted before acceptance")

    with monkeypatch.context() as patch:
        patch.setattr(mail, "fake_submit", interrupt)
        with pytest.raises(RuntimeError, match="interrupted before acceptance"):
            owner.post(path)
    assert thread()["events"][-1]["action"] == "submitting"
    if opted_out:
        act("reply", address="retry@example.test", message="Stop emailing me.")
        now += timedelta(seconds=1)
        blocked = owner.post(path).json()
        assert "opt-out" in blocked["reasons"]
        assert owner.post(path).json() == blocked
        assert not any(e["action"] == "accepted" for e in thread()["events"])
        return

    # A second request completes before the first retry enters the fake inbox.
    def overlap(*args: Any) -> Any:
        monkeypatch.setattr(mail, "fake_submit", submit)
        assert owner.post(path).json()["action"] == "acknowledged"
        return submit(*args)

    monkeypatch.setattr(mail, "fake_submit", overlap)
    assert owner.post(path).json()["action"] == "acknowledged"
    actions = [e["action"] for e in thread()["events"]]
    for action in ("submitting", "accepted", "acknowledged"):
        assert actions.count(action) == 1
    assert (
        "unresolved submission"
        not in act("preview", address="retry@example.test")["reasons"]
    )
