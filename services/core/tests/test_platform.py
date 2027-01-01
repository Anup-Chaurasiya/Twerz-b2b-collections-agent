"""Administrator-only access, separate from every customer membership."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from test_access import client, refresh

from twerz.access import COOKIE, context
from twerz.adapters.database import database
from twerz.config import Admin, Settings
from twerz.identity import digest
from twerz.platform_admin import set_role

API = "/api/v1/platform"
TERMS = API + "/terms"
DASH = API + "/dashboard"


def identity(db: Engine, staff: bool = False) -> tuple[TestClient, UUID]:
    cl = client("viewer")
    with db.begin() as c:
        uid = c.execute(
            text("""
            insert into users(issuer,subject) values('local-fixture',gen_random_uuid()::text)
            returning id""")
        ).scalar_one()
        c.execute(
            text("update sessions set uid=:u,email=:email where sid=:sid"),
            {
                "u": uid,
                "email": str(uid) + "@example.test",
                "sid": digest(cl.cookies[COOKIE]),
            },
        )
        if staff:
            c.execute(text("insert into platform_admins values(:u)"), {"u": uid})
    assert refresh(cl)["choices"] == []
    return cl, uid


def register(owner: TestClient, name: str) -> str:
    assert owner.post(
        "/api/v1/register",
        json={"company": name, "language": "English", "request_id": str(uuid4())},
    ).is_success
    return str(refresh(owner)["selected"])


@pytest.fixture
def accounts(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> tuple[TestClient, TestClient, str]:
    monkeypatch.setenv("TWERZ_PUBLIC_SIGNUP", "true")
    owner, _ = identity(admin)
    bid = register(owner, "Trial " + uuid4().hex)
    staff, _ = identity(admin, True)
    return owner, staff, bid


def change(bid: str, version: int = 1, **kwargs: Any) -> dict[str, Any]:
    return {
        "bid": bid,
        "action": "activate",
        "version": version,
        "months": 1,
        "request_id": str(uuid4()),
        "reason": "Synthetic approval",
        **kwargs,
    }


def test_staff_with_preexisting_membership_cannot_use_it(
    admin: Engine, accounts: tuple[TestClient, TestClient, str]
) -> None:
    # Before 0028 staff could redeem invitations, including first-owner codes.
    _, staff, bid = accounts
    sid = digest(staff.cookies[COOKIE])
    with admin.begin() as c:
        c.execute(
            text("""insert into memberships(bid,uid,role)
                select :bid,uid,'viewer' from sessions where sid=:sid"""),
            {"bid": bid, "sid": sid},
        )
    assert staff.post("/api/v1/select", json={"business": bid}).status_code == 403
    assert refresh(staff)["choices"] == []
    with admin.begin() as c:
        c.execute(
            text("update sessions set selected=:bid where sid=:sid"),
            {"bid": bid, "sid": sid},
        )
    assert staff.get("/api/v1/today").status_code == 401


def test_dedicated_staff_cannot_join_or_create_customer_workspaces(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from twerz.first_owner import issue_owner

    monkeypatch.setenv("TWERZ_PUBLIC_SIGNUP", "true")
    staff, uid = identity(admin, True)
    with admin.begin() as c:
        code = issue_owner(c, f"{uid}@example.test")
    body = {"company": "Sample", "language": "Hindi"}
    accepted = staff.post("/api/v1/accept", json={**body, "code": code})
    assert accepted.status_code == 403
    for route in ("register/review", "register"):
        result = staff.post(
            "/api/v1/" + route, json={**body, "request_id": str(uuid4())}
        )
        assert result.status_code == 403
    assert refresh(staff)["choices"] == []


def test_paid_term_cannot_become_trial(
    accounts: tuple[TestClient, TestClient, str],
) -> None:
    _, staff, bid = accounts
    assert staff.post(TERMS, json=change(bid)).is_success
    extension = change(bid, 2, months=None, action="extend", end_date="2042-01-01")
    assert staff.post(TERMS, json=extension).status_code == 409


def test_pending_renewal_requires_queue(
    accounts: tuple[TestClient, TestClient, str],
) -> None:
    owner, staff, bid = accounts
    ticket = {
        "bid": bid,
        "category": "renewal",
        "message": "Renew please",
        "ticket": str(uuid4()),
    }
    assert owner.post("/api/v1/requests", json=ticket).is_success
    assert staff.post(TERMS, json=change(bid)).status_code == 409

    url = API + "/businesses/" + bid
    assert staff.get(url).json()["renewal_pending"]
    assert len(staff.get(API + "/requests?state=renewal&business=" + bid).json()) == 1
    assert not staff.get(API + "/requests?state=support&business=" + bid).json()
    answer = {
        **ticket,
        "reply": "Activated",
        "decision": "approved",
        "version": 1,
        "months": 3,
        "request_id": str(uuid4()),
    }
    assert staff.post(API + "/requests", json=answer).is_success
    assert not staff.get(url).json()["renewal_pending"]
    assert (
        staff.get(API + "/requests?state=closed&business=" + bid).json()[0]["decision"]
        == "approved"
    )


def test_custom_renewal(accounts: tuple[TestClient, TestClient, str]) -> None:
    owner, staff, bid = accounts
    ticket = {
        "bid": bid,
        "category": "renewal",
        "message": "Custom request",
        "ticket": str(uuid4()),
    }
    assert owner.post("/api/v1/requests", json=ticket).is_success
    answer = {
        "bid": bid,
        "ticket": ticket["ticket"],
        "decision": "approved",
        "version": 1,
        "request_id": str(uuid4()),
        "end_date": "2040-01-31",
        "reply": "Through 31 January",
    }
    url = API + "/requests"
    assert staff.post(url, json={**answer, "months": 3}).status_code == 422
    assert staff.post(url, json={**answer, "decision": "declined"}).status_code == 422
    for _ in range(2):
        assert staff.post(url, json=answer).is_success
    assert staff.post(url, json={**answer, "end_date": "2041-01-31"}).status_code == 409
    business = staff.get(API + "/businesses/" + bid).json()
    assert business["status"] == "active" and business["version"] == 2
    assert datetime.fromisoformat(business["until_at"]) == datetime(
        2040, 1, 31, 18, 30, tzinfo=UTC
    )
    assert (
        owner.get("/api/v1/requests?bid=" + bid).json()[0]["reply"]
        == "Through 31 January"
    )


def test_admin_is_independent(
    admin: Engine, accounts: tuple[TestClient, TestClient, str]
) -> None:
    owner, staff, bid = accounts
    profile = refresh(staff)
    assert profile["platform"] and profile["strong"] and not profile["choices"]
    assert profile["selected"] is None
    assert staff.get("/api/v1/today").status_code == 403
    assert staff.get("/api/v1/requests?bid=" + bid).status_code == 403
    assert staff.post("/api/v1/select", json={"business": bid}).status_code == 403
    detail = API + "/businesses/" + bid
    result = staff.get(DASH)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    actor = result.json()["administrator"]
    assert staff.get(detail).json()["owner_address"].endswith("@example.test")
    with admin.begin() as c:
        c.execute(
            text(
                "insert into buyers(bid,name,source_id) values(:bid,'Private synthetic buyer','hidden')"
            ),
            {"bid": bid},
        )
    assert "Private synthetic buyer" not in staff.get(detail).text
    assert staff.get(DASH + "?search=" + bid[:8]).json()["entries"][0]["bid"] == bid
    with database(Settings()).begin() as c:
        assert not c.scalar(
            text("""select has_function_privilege(
          'set_access(uuid,bigint,uuid,text,timestamptz,text,text)','execute')""")
        )
        for table in (
            "platform_admins",
            "platform_role_events",
            "access_terms",
            "registrations",
        ):
            assert not c.scalar(
                text(
                    "select has_table_privilege(:table,'select,insert,update,delete')"
                ),
                {"table": table},
            )
        context(c, digest(owner.cookies[COOKIE]))
        assert not c.scalar(text("select count(*) from platform_directory(null)"))
        assert not c.scalar(
            text("select count(*) from platform_history(:b,0)"), {"b": bid}
        )
        assert not c.scalar(text("select count(*) from platform_queue(null,'all',0)"))
        context(c, digest(staff.cookies[COOKIE]))
        assert (
            c.scalar(text("select count(*) from platform_directory(:b)"), {"b": bid})
            == 1
        )
        assert not c.scalar(
            text("select count(*) from buyers where bid=:b"), {"b": bid}
        )
    assert all(
        "owner_address" not in row and "owner_id" not in row
        for row in result.json()["entries"]
    )
    grant = change(bid)
    assert (
        staff.post(TERMS, json=grant, headers={"x-csrf-token": "wrong"}).status_code
        == 403
    )
    assert (
        staff.post(
            TERMS, json=grant, headers={"origin": "https://other.test"}
        ).status_code
        == 403
    )

    def denied(cl: TestClient) -> None:
        for path in (API, DASH, detail, API + "/requests?business=" + bid):
            assert cl.get(path).status_code == 403
        for path in (TERMS, TERMS + "/preview"):
            assert cl.post(path, json=grant).status_code == 403

    denied(owner)
    denied(client("accounts"))
    denied(client("viewer"))
    with admin.begin() as c:
        c.execute(text("update sessions set mfa=false where uid=:uid"), {"uid": actor})
    denied(staff)
    with admin.begin() as c:
        c.execute(text("update sessions set mfa=true where uid=:uid"), {"uid": actor})
    assert staff.get(DASH).is_success
    with admin.begin() as c:
        c.execute(text("delete from platform_admins where uid=:uid"), {"uid": actor})
    denied(staff)
    assert staff.post("/api/v1/logout").is_success
    assert staff.get(DASH).status_code == 401


def test_directory_and_approval(
    admin: Engine, accounts: tuple[TestClient, TestClient, str]
) -> None:
    owner, staff, bid = accounts
    tag = uuid4().hex
    second = register(owner, tag + " Zed")
    third = register(owner, tag + " Alpha")
    dashboard = staff.get(
        DASH, params={"search": tag.upper(), "ordering": "name", "status": "pending"}
    ).json()
    assert dashboard["matches"] == 2 and dashboard["pending"] >= 2
    assert dashboard["registered"] == sum(
        dashboard[k] for k in ("active", "trial", "expired", "pending")
    )
    assert [e["bid"] for e in dashboard["entries"]] == [third, second]
    assert (
        staff.get(
            DASH, params={"search": tag, "offset": 1, "ordering": "oldest"}
        ).json()["entries"][0]["bid"]
        == third
    )
    assert staff.get(DASH + "?status=invalid").status_code == 422
    with admin.begin() as c:
        c.execute(
            text(
                "update access_terms set until_at=now()+interval '24 hours' where bid=:b"
            ),
            {"b": bid},
        )
    result = staff.get(DASH + "?status=expiring&search=" + bid).json()
    assert result["expiring"] >= 1 and result["entries"][0]["status"] == "trial"
    approval = change(second, action="approve", months=None)
    preview = staff.post(TERMS + "/preview", json=approval).json()
    assert (
        staff.post(TERMS, json={**approval, "reviewed_day": "2000-01-01"}).status_code
        == 409
    )
    approval["reviewed_day"] = preview["last_active_day"]
    other, _ = identity(admin, True)
    changes = [approval, {**approval, "request_id": str(uuid4())}]
    with ThreadPoolExecutor(2) as pool:
        statuses = list(
            pool.map(
                lambda pair: pair[0].post(TERMS, json=pair[1]).status_code,
                zip((staff, other), changes),
            )
        )
    assert sorted(statuses) == [200, 409]
    winner = statuses.index(200)
    reviewer = (staff, other)[winner]
    assert reviewer.post(TERMS, json=changes[winner]).is_success
    assert (
        reviewer.post(
            TERMS, json={**changes[winner], "reason": "Different"}
        ).status_code
        == 409
    )
    detail = API + "/businesses/" + second
    trial = staff.get(detail).json()
    assert trial["status"] == "trial" and trial["version"] == 2
    delta = datetime.fromisoformat(trial["until_at"]) - datetime.now(UTC)
    assert timedelta(days=14, minutes=-1) < delta <= timedelta(days=14)
    assert trial["history"][0]["previous_kind"] == "pending"
    extend = change(second, 2, action="extend", end_date="2040-01-31", months=None)
    date_preview = staff.post(TERMS + "/preview", json=extend).json()
    assert date_preview["last_active_day"] == "2040-01-31"
    assert staff.post(TERMS, json=extend).is_success
    assert (
        staff.post(
            TERMS, json=change(second, 3, end_date="2039-01-01", months=None)
        ).status_code
        == 422
    )
    assert staff.post(TERMS, json=change(second, 3)).is_success
    row = staff.get(detail).json()
    assert row["history"][0]["previous_until"] == date_preview["until_at"]
    assert row["history"][0]["actor"] == dashboard["administrator"]
    assert row["history"][0]["reason"] == "Synthetic approval"
    assert datetime.fromisoformat(row["until_at"]) == datetime(
        2040, 2, 29, 18, 30, tzinfo=UTC
    )
    with admin.begin() as c:
        assert (
            c.scalar(
                text("""select count(*) from audit_events join outbox using(bid,id)
            where bid=:b and event like 'access_%'"""),
                {"b": second},
            )
            == 4
        )
        c.execute(
            text("update access_terms set until_at=now() where bid=:b and version=4"),
            {"b": second},
        )
    assert staff.get(detail).json()["status"] == "expired"
    assert (
        staff.get(DASH + "?search=" + second + "&status=expired").json()["matches"] == 1
    )
    with admin.begin() as c:
        c.execute(text("select expire_access()"))
    assert (
        staff.post(
            TERMS,
            json=change(second, 5, action="extend", months=None, end_date="2043-01-01"),
        ).status_code
        == 409
    )


def test_staff_provisioning(
    admin: Engine, accounts: tuple[TestClient, TestClient, str]
) -> None:
    owner, _, bid = accounts
    issuer = "https://issuer.example.test/"
    sub = str(uuid4())
    with admin.begin() as c:
        with pytest.raises(ValueError, match="managed issuer"):
            set_role(c, "local-fixture", "viewer", True, "Synthetic")
        with pytest.raises(ValueError, match="No matching"):
            set_role(c, issuer, sub, True, "Synthetic")
        uid = c.scalar(
            text("insert into users(issuer,subject) values(:i,:s) returning id"),
            {"i": issuer, "s": sub},
        )
        with pytest.raises(ValueError, match="enrolled"):
            set_role(c, issuer, sub, True, "Synthetic")
        c.execute(
            text("""insert into login_factors(issuer,principal,enrolled)
            values(:i,:s,'passkey')"""),
            {"i": issuer, "s": sub},
        )
        c.execute(
            text("insert into memberships(bid,uid,role) values(:b,:u,'viewer')"),
            {"b": bid, "u": uid},
        )
        with pytest.raises(ValueError, match="dedicated"):
            set_role(c, issuer, sub, True, "Synthetic")
        assert not c.scalar(
            text("select count(*) from platform_admins where uid=:u"), {"u": uid}
        )
    assert not refresh(owner)["platform"]


def test_migrate_existing_access(
    empty_worker_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Admin()
    assert settings.env == "test" and settings.db_name.startswith("twerz_test_")
    cfg = Config("alembic.ini")
    command.downgrade(cfg, "0019")
    monkeypatch.setenv("TWERZ_LOCAL_IDENTITY", "true")
    monkeypatch.setenv("TWERZ_ORIGIN", "https://testserver")
    monkeypatch.setenv("TWERZ_PUBLIC_SIGNUP", "true")
    db = database(settings)
    try:
        owner, _ = identity(db)
        bid = register(owner, "Migration test")
        reviewer, uid = identity(db, True)
        command.upgrade(cfg, "0020")
        assert reviewer.get(DASH).json()["registered"] == 1
        command.upgrade(cfg, "head")
        grant = change(bid)
        assert reviewer.post(TERMS, json=grant).is_success
        command.downgrade(cfg, "0019")
        command.upgrade(cfg, "head")
        assert reviewer.post(TERMS, json=grant).is_success
        assert reviewer.get(API + "/businesses/" + bid).json()["version"] == 2
        with db.begin() as c:
            c.execute(text("delete from platform_admins where uid=:uid"), {"uid": uid})
        with pytest.raises(DBAPIError, match="Preserve administrator history"):
            command.downgrade(cfg, "0019")
        with db.begin() as c:
            assert c.scalar(text("select count(*) from platform_role_events")) == 1
    finally:
        db.dispose()


def test_long_history_preserves_replay(
    admin: Engine, accounts: tuple[TestClient, TestClient, str]
) -> None:
    _, staff, bid = accounts
    grant = change(bid)
    assert staff.post(TERMS, json=grant).is_success
    with admin.begin() as c:
        c.execute(
            text("""insert into access_terms(bid,version,kind,until_at,reason)
          select :b,n,'active',now()+n*interval '30 days','Synthetic history'
          from generate_series(3,32) as n"""),
            {"b": bid},
        )
    assert staff.post(TERMS, json=grant).is_success
    assert staff.post(TERMS, json={**grant, "months": 6}).status_code == 409
    path = API + "/businesses/" + bid
    history = staff.get(path).json()["history"]
    assert len(history) == 30 and history[-1]["previous_kind"] == "active"
    assert [
        row["version"] for row in staff.get(path + "?offset=30").json()["history"]
    ] == [2, 1]
