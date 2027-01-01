"""Synthetic primary login and real, database-backed second factor checks."""

from datetime import UTC, datetime
from time import sleep, time
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pyotp
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from twerz.api import create_app
from twerz.factor_recovery import approve
from twerz.identity import digest


def test_expired_pending_cookie(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    managed(monkeypatch)
    client = TestClient(create_app(), base_url="https://testserver")
    result = client.post(
        "/api/v1/security",
        headers={"origin": "https://testserver", "x-csrf-token": "stale"},
        json={"action": "confirm", "code": "000000"},
    )
    assert result.status_code == 401


def test_reviewed_recovery(
    empty_worker_db: None, admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Recovery history intentionally prevents downgrades in this database.
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import DBAPIError

    state = managed(monkeypatch)
    client = TestClient(
        create_app(),
        base_url="https://testserver",
        follow_redirects=False,
        headers={"origin": "https://testserver"},
    )
    path = "/api/v1/security"

    def primary() -> dict[str, Any]:
        url = client.get("/api/v1/login").headers["location"]
        query = parse_qs(urlsplit(url).query)
        state["nonce"] = query["nonce"][0]
        assert (
            client.get(
                "/api/v1/auth/google/callback?code=synthetic&state=" + query["state"][0]
            ).status_code
            == 303
        )
        profile: dict[str, Any] = client.get("/api/v1/session").json()
        client.headers["x-csrf-token"] = profile["csrf"]
        return profile

    def enroll() -> None:
        seed = client.post(path, json={"action": "totp"}).json()["secret"]
        assert seed
        if time() % 30 > 27:
            sleep(3)
        proof = {"action": "confirm", "code": pyotp.TOTP(seed).now()}
        assert client.post(path, json=proof).status_code == 200
        assert client.post(path, json=proof).status_code != 200

    assert primary()["factor"] == "setup"
    enroll()
    old = TestClient(client.app, base_url="https://testserver")
    old.cookies.update(client.cookies)
    with admin.begin() as c:
        uid = c.scalar(
            text("select id from users where subject=:p"), {"p": state["sub"]}
        )
    profile = primary()
    assert profile["factor"] == "totp" and profile.get("recovery_reference")
    assert not client.post(path, json={"action": "totp"}).json()["secret"]
    ref = profile["recovery_reference"]
    with admin.begin() as c:
        assert not approve(c, uuid4(), ref, uuid4())
        assert not approve(c, uid, "0" * 24, uuid4())
        assert not c.scalar(
            text(
                "select has_function_privilege('twerz_identity','approve_recovery(uuid,text,uuid)','execute')"
            )
        )
        assert approve(c, uid, ref, uuid4())
        assert not approve(c, uid, ref, uuid4())
    assert old.get("/api/v1/session").status_code == 401
    assert client.post(path, json={"action": "cancel"}).is_success
    expired = primary()
    assert expired["factor"] == "totp"
    with admin.begin() as c:
        c.execute(
            text("update login_factors set expires=now() where principal=:p"),
            {"p": state["sub"]},
        )
        assert not approve(c, uid, expired["recovery_reference"], uuid4())
    profile = primary()
    with admin.begin() as c:
        assert not approve(c, uid, ref, uuid4())
        assert approve(c, uid, profile["recovery_reference"], uuid4())
    profile = client.get("/api/v1/session").json()
    assert profile["factor"] == "setup" and not profile["strong"]
    assert client.get("/api/v1/today").status_code == 401
    enroll()
    assert client.get("/api/v1/session").json()["strong"]
    with admin.begin() as c:
        assert (
            c.scalar(
                text(
                    "select count(*) from recovery_events join recovery_outbox using(id) where uid=:u"
                ),
                {"u": uid},
            )
            == 3
        )
        assert (
            c.scalar(text("select count(*) from sessions where uid=:u"), {"u": uid})
            == 1
        )
    ref = primary()["recovery_reference"]
    with admin.begin() as c:
        c.execute(text("insert into platform_admins values(:u)"), {"u": uid})
        assert not approve(c, uid, ref, uuid4())
        c.execute(text("delete from platform_admins where uid=:u"), {"u": uid})
        assert not approve(c, uid, ref, uuid4())
    with pytest.raises(DBAPIError, match="Preserve recovery history"):
        command.downgrade(Config("alembic.ini"), "0027")


def managed(monkeypatch: pytest.MonkeyPatch, legacy: bool = False) -> dict[str, str]:
    issuer = (
        "https://previous.us.auth0.com/" if legacy else "https://accounts.google.com"
    )
    for name, value in {
        "ISSUER": issuer,
        "CLIENT_ID": "app",
        "CLIENT_SECRET": "synthetic",
        "FACTOR_KEY": Fernet.generate_key().decode(),
        "LOCAL_IDENTITY": "false",
        "PUBLIC_SIGNUP": str(not legacy),
        "LEGACY_PROOF": str(legacy),
    }.items():
        monkeypatch.setenv("TWERZ_" + name, value)
    state = {"sub": str(uuid4())}
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = jwt.PyJWK.from_json(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))

    def exchange(url: str, **kwargs: Any) -> httpx.Response:
        if legacy:
            assert url == issuer + "oauth/token"
            assert kwargs["auth"] == ("app", "synthetic")
            assert kwargs["data"]["redirect_uri"].endswith("/api/v1/callback")
        else:
            assert url == "https://oauth2.googleapis.com/token"
            assert kwargs["data"]["client_id"] == "app"
            assert kwargs["data"]["client_secret"] == "synthetic"
            assert kwargs["data"]["redirect_uri"].endswith(
                "/api/v1/auth/google/callback"
            )
        assert kwargs["data"]["code"] == "synthetic"
        now = int(datetime.now(UTC).timestamp())
        encoded = jwt.encode(
            {
                "iss": issuer,
                "sub": state["sub"],
                "aud": "app",
                "email": "team@example.test",
                "email_verified": True,
                "iat": now,
                "exp": now + 90,
                "nonce": state["nonce"],
                "hd": "example.test",
                "https://twerz.example.test/factor": "passkey",
            },
            key,
            algorithm="RS256",
        )
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"id_token": encoded}
        )

    monkeypatch.setattr(httpx, "post", exchange)
    monkeypatch.setattr(
        jwt.PyJWKClient, "get_signing_key_from_jwt", lambda self, encoded: public
    )
    return state


def test_previous_provider_requires_enrollment(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from twerz.config import Settings

    state = managed(monkeypatch, legacy=True)
    s = Settings()
    client = TestClient(
        create_app(), base_url="https://testserver", follow_redirects=False
    )

    def callback() -> int:
        url = urlsplit(client.get("/api/v1/login").headers["location"])
        assert url.hostname == "previous.us.auth0.com"
        query = parse_qs(url.query)
        state["nonce"] = query["nonce"][0]
        return client.get(
            "/api/v1/callback?code=synthetic&state=" + query["state"][0]
        ).status_code

    assert callback() == 403
    with admin.begin() as c:
        c.execute(
            text(
                "insert into login_factors(issuer,principal,enrolled) values(:i,:p,'totp')"
            ),
            {"i": s.issuer, "p": state["sub"]},
        )
    assert callback() == 303
    profile = client.get("/api/v1/session").json()
    assert profile["factor"] == "totp" and not profile["strong"]
    for flag in ["PUBLIC_SIGNUP", "MIGRATION_ENABLED", "EMAIL_ENABLED"]:
        monkeypatch.setenv("TWERZ_" + flag, "true")
        with pytest.raises(ValueError):
            Settings()
        monkeypatch.setenv("TWERZ_" + flag, "false")


def test_factors(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    state = managed(monkeypatch)
    client = TestClient(
        create_app(), base_url="https://testserver", follow_redirects=False
    )
    client.headers["origin"] = "https://testserver"
    url = "/api/v1/security"

    def primary() -> str:
        redirect = client.get("/api/v1/login?method=google")
        query = parse_qs(urlsplit(redirect.headers["location"]).query)
        state["nonce"] = query["nonce"][0]
        callback = (
            "/api/v1/auth/google/callback?code=synthetic&state=" + query["state"][0]
        )
        assert client.get(callback).status_code == 303
        assert client.get(callback).status_code == 403
        profile = client.get("/api/v1/session").json()
        assert not profile["strong"] and not profile["choices"]
        assert "__Host-vg" not in client.cookies
        client.headers["x-csrf-token"] = profile["csrf"]
        return str(profile["factor"])

    assert primary() == "setup"
    assert (
        client.post(
            url, json={"action": "totp"}, headers={"x-csrf-token": "bad"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/register",
            json={"company": "Test", "language": "Hindi", "request_id": str(uuid4())},
        ).status_code
        == 401
    )
    setup = client.post(url, json={"action": "totp"}).json()
    assert setup["qr"].startswith("data:image/png")
    seed = setup["secret"]
    if time() % 30 > 27:
        sleep(3)
    code = pyotp.TOTP(seed).now()
    proof = {"action": "confirm", "code": code}
    assert client.post(url, json={**proof, "code": "wrong"}).status_code == 403
    assert client.post(url, json=proof).status_code == 200
    assert client.post(url, json=proof).status_code == 403
    profile = client.get("/api/v1/session").json()
    assert profile["strong"]
    client.headers["x-csrf-token"] = profile["csrf"]
    assert client.post("/api/v1/logout").status_code == 200
    assert primary() == "totp"
    assert client.post(url, json={"action": "passkey"}).status_code == 403
    assert not client.post(url, json={"action": "totp"}).json()["secret"]
    for _ in range(5):
        assert client.post(url, json=proof).status_code == 403
    assert primary() == "totp"
    assert client.post(url, json={"action": "totp"}).status_code == 429
    assert client.post(url, json={"action": "cancel"}).status_code == 200
    with monkeypatch.context() as patch:
        patch.setenv("TWERZ_FACTOR_KEY", "")
        patch.setenv("TWERZ_PUBLIC_SIGNUP", "false")
        with pytest.raises(ValueError, match="factor key"):
            create_app()
    with admin.begin() as c:
        row = c.execute(
            text("select * from login_factors where principal=:p"), {"p": state["sub"]}
        ).one()
        assert seed not in row.material and row.binding is None
        assert not c.scalar(
            text("select has_table_privilege('twerz_runtime','login_factors','select')")
        )
    state["sub"] = str(uuid4())
    assert primary() == "setup"
    assert client.post(url, json={"action": "passkey"}).json()["action"] == "create"
    assert (
        client.post(
            url, json={"action": "confirm", "credential": {"id": "invalid"}}
        ).status_code
        == 403
    )
    with admin.begin() as c:
        c.execute(
            text("update login_factors set expires=now() where binding=:b"),
            {"b": digest(client.cookies["__Host-factor"])},
        )
    assert client.post(url, json={"action": "passkey"}).status_code == 401


@pytest.mark.parametrize("email_method", [False, True])
def test_transfer_preserves_account(
    admin: Engine, monkeypatch: pytest.MonkeyPatch, email_method: bool
) -> None:
    from twerz.account_transfer import issue
    from twerz.config import Settings

    state = managed(monkeypatch)
    monkeypatch.setenv("TWERZ_MIGRATION_ENABLED", "true")
    monkeypatch.setenv("TWERZ_EMAIL_ENABLED", "true")

    def deliver(s: Settings, address: str, code: str) -> None:
        state["otp"] = code

    monkeypatch.setattr("twerz.email_login.deliver", deliver)
    box = Fernet(Settings().factor_key.get_secret_value())
    old = "https://legacy.example.test/"
    subject = str(uuid4())
    address = "team@example.test"
    seed = pyotp.random_base32()
    with admin.begin() as c:
        c.execute(
            text("select start_session(:sid,:i,:p,:a,true)"),
            {"sid": subject, "i": old, "p": subject, "a": address},
        )
        uid = c.scalar(text("select uid from sessions where sid=:s"), {"s": subject})
        handle = c.scalar(
            text("""insert into login_factors(issuer,principal,enrolled,material)
            values(:i,:p,'totp',:m) returning handle"""),
            {"i": old, "p": subject, "m": box.encrypt(seed.encode()).decode()},
        )
        c.execute(
            text("insert into factor_events(handle,event) values(:h,'verified')"),
            {"h": handle},
        )
        with pytest.raises(ValueError):
            issue(c, old, subject, "different@example.test")
        ticket = issue(c, old, subject, address)
    client = TestClient(
        create_app(),
        base_url="https://testserver",
        follow_redirects=False,
        headers={"origin": "https://testserver"},
    )

    def callback(code: str) -> int:
        if email_method:
            with admin.begin() as c:
                c.execute(
                    text(
                        "update email_challenges set issued=issued-interval '61 seconds'"
                    )
                )
            assert (
                client.post("/api/v1/email/start", json={"email": address}).status_code
                == 204
            )
            result = client.post(
                "/api/v1/email/verify", json={"code": state.pop("otp"), "ticket": code}
            )
            if not code:
                assert (
                    result.json()["detail"]
                    == "Account transfer required or unavailable"
                )
            return result.status_code
        start = client.post("/api/v1/auth/google/migrate", data={"ticket": code})
        query = parse_qs(urlsplit(start.headers["location"]).query)
        state["nonce"] = query["nonce"][0]
        return client.get(
            "/api/v1/auth/google/callback?code=synthetic&state=" + query["state"][0]
        ).status_code

    if email_method:
        assert callback("") == 403
        assert not client.get("/api/v1/session").json()["factor"]
    assert callback("x" * 43) == 403
    assert callback(ticket) == (204 if email_method else 303)
    profile = client.get("/api/v1/session").json()
    assert profile["factor"] == "totp" and not profile["strong"]
    client.headers["x-csrf-token"] = profile["csrf"]
    path = "/api/v1/security"
    assert client.post(path, json={"action": "passkey"}).status_code == 403
    assert not client.post(path, json={"action": "totp"}).json()["secret"]
    with admin.begin() as c:
        assert c.scalar(text("select issuer from users where id=:u"), {"u": uid}) == old
    if time() % 30 > 27:
        sleep(3)
    assert (
        client.post(
            path, json={"action": "confirm", "code": pyotp.TOTP(seed).now()}
        ).status_code
        == 200
    )
    assert client.get("/api/v1/session").json()["strong"]
    assert callback(ticket) == 403
    with admin.begin() as c:
        assert not c.scalar(text("select 1 from sessions where sid=:s"), {"s": subject})
        assert (
            c.scalar(
                text("""select u.id from users u join login_factors f
        on f.issuer=u.issuer and f.principal=u.subject join transfer_history h on h.uid=u.id
        join transfer_outbox o on h.id=o.id
        where f.handle=:h and u.subject=:p and u.issuer='https://accounts.google.com'"""),
                {
                    "h": handle,
                    "p": "email:" + digest(address) if email_method else state["sub"],
                },
            )
            == uid
        )
