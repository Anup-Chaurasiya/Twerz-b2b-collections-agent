from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from twerz.access import COOKIE, allowed, context
from twerz.adapters.database import database
from twerz.api import create_app
from twerz.config import Settings
from twerz.identity import claims, digest, token


def first(db: Engine, expired: bool = False) -> str:
    code = token()
    with db.begin() as c:
        c.execute(
            text(
                "insert into invitations(token,email,role,expires) values(:t,'owner@example.test','owner',now()+:n * interval '1 hour')"
            ),
            {"t": digest(code), "n": -1 if expired else 1},
        )
    return code


def client(person: str = "owner") -> TestClient:
    cl = TestClient(
        create_app(),
        base_url="https://testserver",
        headers={"origin": "https://testserver"},
    )
    response = cl.post("/api/v1/local?person=" + person)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "domain=" not in cookie
    refresh(cl)
    return cl


def refresh(cl: TestClient) -> dict[str, Any]:
    data: dict[str, Any] = cl.get("/api/v1/session").json()
    cl.headers["x-csrf-token"] = data["csrf"]
    return data


def join(cl: TestClient, code: str) -> str:
    assert (
        cl.post(
            "/api/v1/accept",
            json={"company": "Fixture", "language": "English", "code": code},
        ).status_code
        == 200
    )
    return str(refresh(cl)["selected"])


def scope(c: Connection, cl: TestClient, bid: str) -> None:
    context(c, digest(str(cl.cookies[COOKIE])))
    c.execute(text("select set_config('app.bid',:b,true)"), {"b": bid})


def two_businesses(db: Engine) -> list[tuple[TestClient, str, UUID]]:
    result = []
    for _ in range(2):
        cl = client()
        bid = join(cl, first(db))
        with db.begin() as c:
            buyer = c.execute(
                text(
                    "insert into buyers(bid,name,source_id) values(:b,'Synthetic','42') returning id"
                ),
                {"b": bid},
            ).scalar_one()
        result.append((cl, bid, buyer))
    return result


def test_pool(admin: Engine) -> None:
    (a, x, one), (b, y, two) = two_businesses(admin)
    db = database(Settings(), size=1)
    with db.begin() as c:
        pid = c.scalar(text("select pg_backend_pid()"))
        scope(c, a, x)
        assert c.execute(text("select id from buyers")).scalars().all() == [one]
    with db.begin() as c:
        assert c.scalar(text("select pg_backend_pid()")) == pid
        assert not c.execute(text("select id from buyers")).all()
        scope(c, b, y)
        assert c.execute(text("select id from buyers")).scalars().all() == [two]
        c.rollback()
    with db.begin() as c:
        assert c.scalar(text("select pg_backend_pid()")) == pid
        assert not c.execute(text("select * from buyers")).all()
    with admin.begin() as seed:
        actor = seed.scalar(text("select uid from memberships where bid=:b"), {"b": x})
    with pytest.raises(IntegrityError, match="ForeignKeyViolation"), db.begin() as c:
        scope(c, a, x)
        c.execute(
            text(
                "insert into verified_contacts(bid,buyer,channel,destination,purpose,verified_at,verified_by) values(:business,:buyer,'test','test','test',now(),:actor)"
            ),
            {"buyer": two, "business": x, "actor": actor},
        )
    with pytest.raises(ProgrammingError), db.begin() as c:
        scope(c, a, x)
        c.execute(text("delete from audit_events"))
    assert a.post("/api/v1/select", json={"business": y}).status_code == 200
    assert refresh(a)["selected"] == y


@pytest.mark.parametrize(
    "role,person", [("viewer", "viewer"), ("operator", "accounts")]
)
def test_team(admin: Engine, role: str, person: str) -> None:
    owner = client()
    bid = join(owner, first(admin))
    body = {
        "business": bid,
        "email": person + "@example.test",
        "role": role,
        "request_id": str(uuid4()),
    }
    code = owner.post("/api/v1/invite", json=body).json()["code"]
    assert owner.post("/api/v1/invite", json=body).json()["code"] == code
    other = client(person)
    assert other.post("/api/v1/select", json={"business": bid}).status_code == 403
    assert owner.post("/api/v1/accept", json={"code": code}).status_code == 403
    assert join(other, code) == bid
    assert other.post("/api/v1/invite", json=body).status_code == 403
    if role == "viewer":
        with (
            pytest.raises(ProgrammingError, match="row-level security"),
            database(Settings()).begin() as c,
        ):
            scope(c, other, bid)
            c.execute(
                text("insert into buyers(bid,name,source_id) values(:b,'Test','42')"),
                {"b": bid},
            )
    with admin.begin() as c:
        c.execute(
            text("update memberships set active=false where bid=:b and role=:r"),
            {"b": bid, "r": role},
        )
    assert other.get("/api/v1/session").status_code == 401


def test_accept_once(admin: Engine) -> None:
    clients = [client(), client()]
    data = {"company": "Concurrent", "language": "Hindi", "code": first(admin)}
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(
                lambda cl: cl.post("/api/v1/accept", json=data).status_code, clients
            )
        )
    assert sorted(results) == [200, 403]
    assert (
        clients[0]
        .post("/api/v1/accept", json={**data, "code": first(admin, True)})
        .status_code
        == 403
    )


def test_logout(admin: Engine) -> None:
    cl = client()
    raw = cl.cookies[COOKIE]
    assert (
        cl.post("/api/v1/logout", headers={"origin": "https://wrong.test"}).status_code
        == 403
    )
    assert cl.post("/api/v1/logout", headers={"x-csrf-token": "bad"}).status_code == 403
    assert cl.post("/api/v1/logout").status_code == 200
    assert (
        cl.get("/api/v1/session", headers={"cookie": f"{COOKIE}={raw}"}).status_code
        == 401
    )


def test_rules() -> None:
    for action in ("cash", "export", "reverse"):
        assert allowed("owner", action)
        assert not any(allowed(r, action) for r in ("operator", "viewer", "unknown"))
    assert not allowed("owner", "unknown")
    with pytest.raises(ValidationError, match="Local identity forbidden"):
        Settings(
            env="production",
            local_identity=True,
            origin="https://app.test",
            issuer="https://id.test",
            client_id="app",
            client_secret="test",
            runtime_password="test",
        )


def test_oidc() -> None:
    from cryptography.fernet import Fernet

    s = Settings(
        issuer="https://accounts.google.com",
        factor_key=Fernet.generate_key().decode(),
        client_id="app",
        client_secret="test",
        local_identity=False,
    )
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = jwt.PyJWK.from_json(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    now = int(datetime.now(UTC).timestamp())
    data = {
        "iss": s.issuer,
        "aud": "app",
        "sub": "1",
        "iat": now,
        "exp": now + 60,
        "nonce": "ok",
        "email": "owner@example.test",
        "email_verified": True,
        "hd": "example.test",
    }
    assert claims(s, jwt.encode(data, key, algorithm="RS256"), public, "ok") == (
        "1",
        "owner@example.test",
    )
    for field, value in (
        ("hd", None),
        ("sub", "email:other"),
        ("azp", "other"),
        ("iss", "bad"),
        ("aud", "bad"),
        ("nonce", "bad"),
        ("exp", now - 1),
        ("email_verified", False),
    ):
        with pytest.raises((jwt.PyJWTError, ValueError)):
            claims(
                s,
                jwt.encode({**data, field: value}, key, algorithm="RS256"),
                public,
                "ok",
            )


def test_callback(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    import base64
    from urllib.parse import parse_qs, urlparse

    from test_factors import managed

    managed(monkeypatch)
    cl = TestClient(create_app(), base_url="https://testserver", follow_redirects=False)
    redirect = cl.get("/api/v1/login?method=google").headers["location"]
    params = parse_qs(urlparse(redirect).query)
    assert urlparse(redirect).hostname == "accounts.google.com"
    assert params["prompt"] == ["select_account"]
    assert "connection" not in params
    assert params["redirect_uri"] == ["https://testserver/api/v1/auth/google/callback"]
    assert cl.get("/api/v1/login?method=email").status_code == 422
    assert (
        cl.get("/api/v1/auth/google/callback?error=access_denied").headers["location"]
        == "/?auth=cancelled"
    )
    url = cl.get("/api/v1/login").headers["location"]
    args = parse_qs(urlparse(url).query)

    def exchange(_: Settings, code: str, verifier: str, nonce: str) -> tuple[str, str]:
        assert code == "test" and args["nonce"] == [nonce]
        assert args["code_challenge_method"] == ["S256"]
        assert args["code_challenge"] == [
            base64.urlsafe_b64encode(bytes.fromhex(digest(verifier)))
            .decode()
            .rstrip("=")
        ]
        return "synthetic", "first-admin@example.test"

    monkeypatch.setattr("twerz.access.exchange", exchange)
    link = "/api/v1/auth/google/callback?code=test&state=" + args["state"][0]
    assert cl.get(link + "x").status_code == 403
    stranger = TestClient(
        create_app(), base_url="https://testserver", follow_redirects=False
    )
    assert stranger.get(link).status_code == 403
    assert cl.get(link).status_code == 303
    assert cl.get(link).status_code == 403
    profile = cl.get("/api/v1/session").json()
    assert profile["factor"] == "setup" and not profile["strong"]
    assert COOKIE not in cl.cookies
    cl.headers["origin"] = "https://testserver"
    assert cl.post("/api/v1/local?person=owner").status_code == 404


def test_flag_change_revokes_access(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    cl = client()
    monkeypatch.setenv("TWERZ_LOCAL_IDENTITY", "false")
    disabled = TestClient(create_app(), base_url="https://testserver")
    assert (
        disabled.get(
            "/api/v1/session", headers={"cookie": f"{COOKIE}={cl.cookies[COOKIE]}"}
        ).status_code
        == 401
    )
    with database(Settings()).begin() as c:
        assert not c.scalar(text("select has_table_privilege('users','SELECT')"))
        assert (
            c.scalar(
                text(
                    "select pg_get_userbyid(relowner) from pg_class where oid='buyers'::regclass"
                )
            )
            == "twerz_schema"
        )
        assert c.scalar(
            text(
                "select not rolcanlogin and not rolsuper and not rolbypassrls from pg_roles where rolname='twerz_schema'"
            )
        )


def team_body(bid: str) -> dict[str, str]:
    return {
        "business": bid,
        "email": "viewer@example.test",
        "role": "viewer",
        "request_id": str(uuid4()),
    }


def test_review_scope_and_retry(admin: Engine) -> None:
    owner = client()
    bid = join(owner, first(admin))
    body = team_body(bid)
    assert (
        owner.post(
            "/api/v1/invite", json={**body, "business": str(uuid4())}
        ).status_code
        == 409
    )

    def send(_: int) -> str:
        return str(owner.post("/api/v1/invite", json=body).json()["code"])

    with ThreadPoolExecutor(2) as pool:
        codes = list(pool.map(send, range(2)))
    assert codes[0] == codes[1]
    assert (
        owner.post("/api/v1/invite", json={**body, "role": "operator"}).status_code
        == 409
    )
    with admin.begin() as c:
        assert (
            c.scalar(text("select count(*) from invitations where bid=:b"), {"b": bid})
            == 1
        )
        assert (
            c.scalar(
                text(
                    "select count(*) from audit_events where bid=:b and event='invited'"
                ),
                {"b": bid},
            )
            == 1
        )


def test_review_grants(admin: Engine) -> None:
    with database(Settings()).begin() as c:
        for table in ("challenges", "sessions", "users", "invitations", "audit_events"):
            assert not c.scalar(
                text("select has_table_privilege(:t,'INSERT,DELETE,UPDATE')"),
                {"t": table},
            )
        assert not c.scalar(text("select has_table_privilege('challenges','SELECT')"))


def test_review_unknown(admin: Engine) -> None:
    owner = client()
    bid = join(owner, first(admin))
    with admin.begin() as c:
        c.execute(text("insert into roles values('future') on conflict do nothing"))
        c.execute(text("update memberships set role='future' where bid=:b"), {"b": bid})
    owner = client()
    assert bid not in {b["bid"] for b in refresh(owner)["choices"]}
    with admin.begin() as c:
        c.execute(
            text("update sessions set selected=:b where sid=:s"),
            {"b": bid, "s": digest(str(owner.cookies[COOKIE]))},
        )
    with database(Settings()).begin() as c:
        scope(c, owner, bid)
        assert not c.execute(text("select * from businesses")).all()


def test_review_rejoin(admin: Engine) -> None:
    owner = client()
    bid = join(owner, first(admin))

    def invite() -> str:
        return str(owner.post("/api/v1/invite", json=team_body(bid)).json()["code"])

    old = invite()
    member = client("viewer")
    join(member, invite())
    with admin.begin() as c:
        c.execute(
            text("update memberships set active=false where bid=:b and role='viewer'"),
            {"b": bid},
        )
    member = client("viewer")
    assert member.post("/api/v1/accept", json={"code": old}).status_code == 403
    assert join(member, invite()) == bid
    with admin.begin() as c:
        events = set(
            c.execute(
                text("select event from audit_events where bid=:b"), {"b": bid}
            ).scalars()
        )
        assert {"removed", "reactivated", "session_revoked"} <= events
        assert (
            c.scalar(
                text(
                    "select version from memberships where bid=:b and role='viewer' and active"
                ),
                {"b": bid},
            )
            == 3
        )


def test_review_history(admin: Engine) -> None:
    owner = client()
    bid = join(owner, first(admin))
    code = owner.post("/api/v1/invite", json=team_body(bid)).json()["code"]
    member = client("viewer")
    join(member, code)
    assert owner.post("/api/v1/select", json={"business": bid}).status_code == 200
    refresh(owner)
    assert owner.post("/api/v1/logout").status_code == 200
    with admin.begin() as c:
        c.execute(
            text(
                "update memberships set role='operator' where bid=:b and role='viewer'"
            ),
            {"b": bid},
        )
        rows = (
            c.execute(
                text(
                    "select e.* from audit_events e join outbox using(bid,id) where bid=:b"
                ),
                {"b": bid},
            )
            .mappings()
            .all()
        )
        assert {
            "owner_invited",
            "invited",
            "joined",
            "selected",
            "logout",
            "role_changed",
            "session_revoked",
        } <= {r["event"] for r in rows}
        assert all(r["reason"] and r["version"] for r in rows)
        issued = next(r for r in rows if r["event"] == "invited")
        assert issued["assigned_role"] == "viewer" and issued["invitation_id"]
        assert any(
            r["event"] == "joined"
            and r["invitation_id"] == issued["invitation_id"]
            and r["target_uid"]
            for r in rows
        )


def test_review_recipient(admin: Engine) -> None:
    from twerz import first_owner

    with admin.begin() as c:
        code = first_owner.issue_owner(c, "accounts@example.test")
        with pytest.raises(ValueError, match="already exists"):
            first_owner.issue_owner(c, "Accounts@example.test")
    assert client().post("/api/v1/accept", json={"code": code}).status_code == 403
    other = client("accounts")
    bid = join(other, code)
    assert any(
        b["bid"] == bid and b["role"] == "owner" for b in refresh(other)["choices"]
    )


def test_operator_grants(admin: Engine) -> None:
    from twerz.first_owner import issue_owner

    # Roll back the temporary role and the invitation with the test transaction.
    with admin.connect() as c:
        role = "operator_" + uuid4().hex
        c.exec_driver_sql(f"create role {role} nologin noinherit")
        for name in ("twerz_runtime", "twerz_identity", "twerz_worker"):
            for signature in (
                "invite_first_owner(text,text)",
                "approve_recovery(uuid,text,uuid)",
            ):
                assert not c.scalar(
                    text("select has_function_privilege(:r,:s,'execute')"),
                    {"r": name, "s": signature},
                )
        c.exec_driver_sql(
            f"grant execute on function invite_first_owner(text,text) to {role}"
        )
        c.exec_driver_sql(f"set local role {role}")
        assert not c.scalar(text("select has_table_privilege('invitations','select')"))
        assert not c.scalar(
            text(
                "select has_function_privilege('approve_recovery(uuid,text,uuid)','execute')"
            )
        )
        issue_owner(c, "restricted@example.test")


def test_late_duplicate_does_not_erase_rotated_cookie(admin: Engine) -> None:
    owner = client()
    late = TestClient(
        owner.app, base_url="https://testserver", headers=dict(owner.headers)
    )
    late.cookies.update(owner.cookies)
    bid = join(owner, first(admin))
    response = late.post("/api/v1/select", json={"business": bid})
    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    assert refresh(owner)["selected"] == bid


def test_review_cleanup(admin: Engine) -> None:
    from twerz import first_owner

    owner = client()
    bid = join(owner, first(admin))
    expired = client("accounts")
    with admin.begin() as c:
        c.execute(
            text("update sessions set expires=now()-interval '1 day' where sid=:sid"),
            {"sid": digest(str(expired.cookies[COOKIE]))},
        )
        c.execute(
            text(
                "insert into challenges select gen_random_uuid()::text,'x','y','z',now()-interval '1 day' from generate_series(1,3)"
            )
        )
        c.execute(
            text(
                "insert into invitations(token,email,role,expires) select gen_random_uuid()::text,'seed@example.test','owner',now()-interval '30 days' from generate_series(1,2)"
            )
        )
        deleted = first_owner.cleanup(c, 2)
        assert deleted == {"sessions": 1, "invitations": 2, "challenges": 2}
        assert first_owner.cleanup(c, 2)["challenges"] == 1
        assert c.scalar(
            text("select count(*) from audit_events where bid=:b"), {"b": bid}
        )
    assert refresh(owner)["selected"] == bid


def test_separate_logins(admin: Engine) -> None:
    with database(Settings()).begin() as c:
        for fn in (
            "start_session(text,text,text,text,boolean)",
            "finish_login(text,text)",
            "begin_login(text,text,text,text)",
            "accept_invite(text,text,text)",
        ):
            assert not c.scalar(
                text("select has_function_privilege(:fn,'execute')"), {"fn": fn}
            )
    with database(Settings(), identity=True).begin() as c:
        assert c.scalar(text("select current_user")) == "twerz_identity"
        assert not c.scalar(
            text("select has_function_privilege('choices()','execute')")
        )
        for table in (
            "users",
            "challenges",
            "sessions",
            "buyers",
            "memberships",
            "businesses",
        ):
            assert not c.scalar(
                text("select has_table_privilege(:t,'SELECT,INSERT,UPDATE,DELETE')"),
                {"t": table},
            )


def test_independent_tenants(admin: Engine) -> None:
    from fastapi import Response

    from twerz.access import login
    from twerz.first_owner import issue_owner

    def separate_owner() -> tuple[TestClient, str]:
        sub = str(uuid4())
        email = sub + "@example.test"
        response = Response()
        with database(Settings(), identity=True).begin() as c:
            login(c, response, "local-fixture", sub, email, True)
        cl = TestClient(
            create_app(),
            base_url="https://testserver",
            headers={"origin": "https://testserver"},
        )
        from http.cookies import SimpleCookie

        jar = SimpleCookie()
        jar.load(response.headers["set-cookie"])
        cl.cookies.set(COOKIE, jar[COOKIE].value, domain="testserver.local", path="/")
        refresh(cl)
        with admin.begin() as c:
            code = issue_owner(c, email)
        bid = join(cl, code)
        with admin.begin() as c:
            c.execute(
                text(
                    "insert into buyers(bid,source_id,name) values(:bid,'42','Fixture')"
                ),
                {"bid": bid},
            )
        return cl, bid

    a, x = separate_owner()
    b, y = separate_owner()
    db = database(Settings(), size=1)
    for owner, own, foreign, person, role in (
        (a, x, y, "viewer", "viewer"),
        (b, y, x, "accounts", "operator"),
    ):
        assert [i["bid"] for i in refresh(owner)["choices"]] == [own]
        assert (
            owner.post("/api/v1/select", json={"business": foreign}).status_code == 403
        )
        with db.begin() as c:
            scope(c, owner, foreign)
            assert not c.execute(text("select * from buyers")).all()
            scope(c, owner, own)
            assert c.execute(
                text("select bid from buyers where source_id='42'")
            ).scalars().all() == [UUID(own)]
        body = {**team_body(own), "role": role, "email": person + "@example.test"}
        member = client(person)
        assert (
            join(member, owner.post("/api/v1/invite", json=body).json()["code"]) == own
        )
        assert (
            member.post("/api/v1/select", json={"business": foreign}).status_code == 403
        )
        with db.begin() as c:
            scope(c, member, own)
            assert c.scalar(text("select current_role_for(:bid)"), {"bid": own}) == role
            c.rollback()
        with db.begin() as c:
            assert not c.execute(text("select * from buyers")).all()
