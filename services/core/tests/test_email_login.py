"""Verify OTP replay, browser binding and delivery limits without external mail."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from twerz import email_login
from twerz.api import create_app
from twerz.config import Settings

START = "/api/v1/email/start"
VERIFY = "/api/v1/email/verify"
ORIGIN = "https://testserver"


def test_sign_in_message() -> None:
    message = email_login.sign_in_message(
        "sender@example.test", "owner@example.test", "012345"
    )
    assert message["Subject"] == "Twerz sign-in code"
    parts = {part.get_content_type(): part for part in message.walk()}
    for kind in ("text/plain", "text/html"):
        assert "012345" in parts[kind].get_content()
        assert "Twerz" in parts[kind].get_content()
    assert "cid:twerz-mark" in parts["text/html"].get_content()
    assert parts["image/png"]["Content-ID"] == "<twerz-mark>"
    assert len(message.as_bytes()) < 30000


def test_email_login(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "ISSUER": "https://accounts.google.com",
        "CLIENT_ID": "app",
        "CLIENT_SECRET": "synthetic",
        "FACTOR_KEY": Fernet.generate_key().decode(),
        "LOCAL_IDENTITY": "false",
        "PUBLIC_SIGNUP": "true",
        "MIGRATION_ENABLED": "false",
        "EMAIL_ENABLED": "true",
    }.items():
        monkeypatch.setenv("TWERZ_" + name, value)
    sent: dict[str, str] = {}

    def fake(s: Settings, address: str, code: str) -> None:
        sent[address] = code

    monkeypatch.setattr(email_login, "deliver", fake)
    app = create_app()

    def browser() -> TestClient:
        return TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN})

    client = browser()
    account = uuid4().hex + "@example.test"
    body = {"email": account}
    assert (
        client.post(
            START, json=body, headers={"origin": "https://invalid.test"}
        ).status_code
        == 403
    )
    assert not sent
    assert client.post(START, json={"email": account.upper()}).status_code == 204
    assert client.post(START, json=body).status_code == 429
    code = {"code": sent[account]}
    assert client.post(VERIFY, json={**code, "ticket": "invalid"}).status_code == 403
    other = browser()
    other.cookies.set(email_login.CHALLENGE, client.cookies[email_login.CHALLENGE])
    assert other.post(VERIFY, json=code).status_code == 403

    # Both requests carry identical cookies, only one may consume the proof.
    def submit(_: int) -> int:
        copy = browser()
        copy.cookies.update(client.cookies)
        status = copy.post(VERIFY, json=code).status_code
        if status == 204:
            profile = copy.get("/api/v1/session").json()
            assert profile["factor"] == "setup" and not profile["strong"]
            assert "__Host-vg" not in copy.cookies
        return status

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, range(2))) == [204, 403]
    assert client.post(VERIFY, json=code).status_code == 403

    account = uuid4().hex + "@example.test"
    assert client.post(START, json={"email": account}).status_code == 204
    wrong = "000000" if sent[account] != "000000" else "000001"
    for _ in range(5):
        assert client.post(VERIFY, json={"code": wrong}).status_code == 403
    assert client.post(VERIFY, json={"code": sent[account]}).status_code == 403

    account = uuid4().hex + "@example.test"
    body = {"email": account}
    assert client.post(START, json=body).status_code == 204
    prior = browser()
    prior.cookies.update(client.cookies)
    old = {"code": sent[account]}
    with admin.begin() as c:
        c.execute(
            text("update email_challenges set issued=issued-interval '2 minutes'")
        )
    assert client.post(START, json=body).status_code == 204
    assert prior.post(VERIFY, json=old).status_code == 403
    with admin.begin() as c:
        c.execute(
            text("update email_challenges set issued=issued-interval '6 minutes'")
        )
    assert client.post(VERIFY, json={"code": sent[account]}).status_code == 403

    def failed(s: Settings, address: str, code: str) -> None:
        raise OSError("Synthetic delivery error")

    monkeypatch.setattr(email_login, "deliver", failed)
    fresh = browser()
    assert fresh.post(START, json=body).status_code == 503
    assert email_login.CHALLENGE not in fresh.cookies
