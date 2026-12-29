from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from test_access import client, refresh

from twerz.access import COOKIE
from twerz.identity import digest


def test_signup(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    data = {"request_id": str(uuid4()), "company": "Synthetic", "language": "Hindi"}
    assert client().post("/api/v1/register", json=data).status_code == 403
    monkeypatch.setenv("TWERZ_PUBLIC_SIGNUP", "true")
    a, b = client(), client()
    with admin.begin() as c:
        uid = c.scalar(
            text(
                "insert into users(issuer,subject) values('local-fixture',gen_random_uuid()::text) returning id"
            )
        )
        for cl in (a, b):
            c.execute(
                text("update sessions set uid=:u,email=:e,mfa=false where sid=:s"),
                {
                    "s": digest(cl.cookies[COOKIE]),
                    "u": uid,
                    "e": str(uid) + "@example.test",
                },
            )
    assert a.post("/api/v1/register", json=data).status_code == 403
    with admin.begin() as c:
        c.execute(text("update sessions set mfa=true where uid=:u"), {"u": uid})
    with ThreadPoolExecutor(2) as pool:
        responses = list(
            pool.map(
                lambda cl: cl.post(
                    "/api/v1/register", json={**data, "request_id": str(uuid4())}
                ),
                [a, b],
            )
        )
    assert sorted(r.status_code for r in responses) == [200, 409]
    if responses[0].status_code != 200:
        a, b = b, a
    review = b.post(
        "/api/v1/register/review", json={**data, "company": "  sYNTHETIC "}
    ).json()
    assert review == {"matches": [refresh(a)["selected"]], "eligible": False}
    confirmed = {**data, "confirmed": review["matches"]}
    assert b.post("/api/v1/register", json=confirmed).is_success
    refresh(b)
    assert b.post("/api/v1/register", json=confirmed).is_success
    refresh(b)
    assert (
        b.post(
            "/api/v1/register", json={**confirmed, "request_id": str(uuid4())}
        ).status_code
        == 409
    )
    assert a.get("/api/v1/today").status_code == 200
    profile = refresh(a)
    states = {
        v["access_status"]: v["bid"]
        for v in profile["choices"]
        if v["name"] == "Synthetic"
    }
    assert set(states) == {"trial", "pending"}
    with admin.begin() as c:
        c.execute(
            text("update access_terms set until_at=now() where bid=:b"),
            {"b": states["trial"]},
        )
        assert not c.scalar(text("select can_process(:b)"), {"b": states["trial"]})
        lease = c.scalar(
            text(
                "update work_queue set lease=gen_random_uuid(),expires=now()+interval '30 seconds' where bid=:b returning lease"
            ),
            {"b": states["trial"]},
        )
        assert lease and not c.scalar(text("select start_work(:l)"), {"l": lease})
        c.execute(
            text("update work_queue set lease=null,expires=null where bid=:b"),
            {"b": states["trial"]},
        )
        c.execute(text("select expire_access()"))
        c.execute(text("select expire_access()"))
        assert (
            c.scalar(
                text("select count(*) from access_terms where bid=:b"),
                {"b": states["trial"]},
            )
            == 2
        )
    assert a.post("/api/v1/select", json={"business": states["trial"]}).is_success
    assert a.get("/api/v1/today").status_code == 200
    assert any(v["access_status"] == "expired" for v in refresh(a)["choices"])
    assert (
        a.post(
            "/api/v1/invite",
            json={
                "business": states["trial"],
                "role": "viewer",
                "email": "viewer@example.test",
                "request_id": str(uuid4()),
            },
        ).status_code
        == 403
    )
    assert a.post("/api/v1/logout").is_success

    api = "/api/v1/platform"
    operator = client("viewer")
    assert operator.get(api).status_code == 403
    assert b.get(api).status_code == 403
    with admin.begin() as c:
        actor = c.scalar(
            text("select uid from sessions where sid=:s"),
            {"s": digest(operator.cookies[COOKIE])},
        )
        c.execute(text("insert into platform_admins values(:uid)"), {"uid": actor})
    try:
        assert refresh(operator)["platform"]
        assert len(operator.get(api + "?search=Synthetic").json()) >= 2
        change = {
            "bid": states["trial"],
            "reason": "Synthetic activation",
            "action": "activate",
            "months": 1,
            "version": 2,
            "request_id": str(uuid4()),
        }
        assert b.post(api + "/terms", json=change).status_code == 403
        assert operator.post(api + "/terms", json=change).is_success
        assert operator.post(api + "/terms", json=change).is_success
        assert (
            operator.post(
                api + "/terms", json={**change, "request_id": str(uuid4())}
            ).status_code
            == 409
        )
        history = operator.get(api + "?bid=" + states["trial"]).json()
        assert [t["kind"] for t in history] == ["active", "expired", "trial"]
        with admin.begin() as c:
            assert (
                c.scalar(
                    text(
                        "select count(*) from audit_events a join outbox o using(bid,id) where a.bid=:b and a.event like 'access_%'"
                    ),
                    {"b": states["trial"]},
                )
                == 3
            )
        assert any(t["access_status"] == "active" for t in refresh(b)["choices"])
        assert operator.post(
            api + "/terms",
            json={
                **change,
                "request_id": str(uuid4()),
                "bid": states["pending"],
                "action": "extend",
                "end_date": "2040-01-01",
                "months": None,
                "version": 1,
            },
        ).is_success
        assert any(t["access_status"] == "trial" for t in refresh(b)["choices"])
    finally:
        with admin.begin() as c:
            c.execute(
                text("delete from platform_admins where uid=:uid"), {"uid": actor}
            )
    assert operator.get(api).status_code == 403


def test_requests(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWERZ_PUBLIC_SIGNUP", "true")
    owner, reviewer, other, alternate = client(), client("viewer"), client(), client()
    email = str(uuid4()) + "@example.test"
    with admin.begin() as c:
        for cl in (owner, alternate):
            uid = c.scalar(
                text(
                    "insert into users(issuer,subject) values('local-fixture',gen_random_uuid()::text) returning id"
                )
            )
            c.execute(
                text("update sessions set uid=:u,email=:e,mfa=true where sid=:s"),
                {
                    "u": uid,
                    "e": email.upper() if cl is alternate else email,
                    "s": digest(cl.cookies[COOKIE]),
                },
            )
        actor = c.scalar(
            text("select uid from sessions where sid=:s"),
            {"s": digest(reviewer.cookies[COOKIE])},
        )
    reg = {"request_id": str(uuid4()), "company": "Request test", "language": "English"}
    assert owner.post("/api/v1/register/review", json=reg).json()["eligible"]
    assert owner.post("/api/v1/register", json=reg).is_success
    bid = refresh(owner)["selected"]
    # A team invitation must neither grant owner privileges nor consume the invitee's trial.
    invitee = client("accounts")
    address = str(uuid4()) + "@example.test"
    with admin.begin() as c:
        invited_uid = c.scalar(
            text(
                "insert into users(issuer,subject) values('local-fixture',gen_random_uuid()::text) returning id"
            )
        )
        c.execute(
            text("update sessions set uid=:u,email=:e,mfa=true where sid=:s"),
            {"u": invited_uid, "e": address, "s": digest(invitee.cookies[COOKIE])},
        )
    invitation = {
        "business": bid,
        "email": address,
        "role": "operator",
        "request_id": str(uuid4()),
    }
    code = owner.post("/api/v1/invite", json=invitation).json()["code"]
    assert invitee.post("/api/v1/accept", json={"code": code}).is_success
    assert refresh(invitee)["selected"] == bid
    assert invitee.post("/api/v1/accept", json={"code": code}).status_code == 403
    assert invitee.get("/api/v1/requests?bid=" + bid).status_code == 403
    assert invitee.post("/api/v1/register/review", json=reg).json() == {
        "eligible": True,
        "matches": [],
    }
    assert invitee.post("/api/v1/register", json=reg).is_success
    memberships = refresh(invitee)
    assert len(memberships["choices"]) == 2
    assert memberships["selected"] != bid
    assert all(b["access_status"] == "trial" for b in memberships["choices"])
    assert invitee.post("/api/v1/select", json={"business": bid}).is_success
    assert refresh(invitee)["selected"] == bid
    assert alternate.post("/api/v1/register/review", json=reg).json() == {
        "eligible": False,
        "matches": [],
    }
    assert alternate.post("/api/v1/register", json=reg).is_success
    assert refresh(alternate)["choices"][0]["access_status"] == "pending"
    with admin.begin() as c:
        assert c.scalar(
            text(
                "select abs(extract(epoch from until_at-changed_at)-336*3600)<1 from access_terms where bid=:b"
            ),
            {"b": bid},
        )
        c.execute(
            text("update access_terms set until_at=now() where bid=:b"), {"b": bid}
        )
    api = "/api/v1/requests"
    queue = "/api/v1/platform/requests"
    url = api + "?bid=" + bid
    ticket = {
        "bid": bid,
        "ticket": str(uuid4()),
        "category": "renewal",
        "message": "Renew please",
    }
    assert owner.get(queue).status_code == 403
    assert alternate.get(url).status_code == 403
    assert alternate.post(api, json=ticket).status_code == 403
    for _ in range(2):
        assert owner.post(api, json=ticket).is_success
    assert owner.post(api, json={**ticket, "ticket": str(uuid4())}).status_code == 409
    assert owner.post(api, json={**ticket, "message": "Changed"}).status_code == 409
    help_item = {
        **ticket,
        "ticket": str(uuid4()),
        "category": "support",
        "message": "Access question",
    }
    assert owner.post(api, json=help_item).is_success
    assert refresh(owner)["choices"][0]["access_status"] == "expired"
    assert len(owner.get(url).json()) == 2
    with admin.begin() as c:
        c.execute(text("insert into platform_admins values(:uid)"), {"uid": actor})
        c.execute(
            text("update sessions set uid=:u,mfa=true where sid=:s"),
            {"u": actor, "s": digest(other.cookies[COOKIE])},
        )
    try:
        assert (
            len([row for row in reviewer.get(queue).json() if row["bid"] == bid]) == 2
        )
        answer = {
            "bid": bid,
            "ticket": ticket["ticket"],
            "decision": "approved",
            "months": 1,
            "reply": "Approved",
            "version": 1,
            "request_id": str(uuid4()),
        }
        assert owner.post(queue, json=answer).status_code == 403
        assert reviewer.post(queue, json={**answer, "version": 2}).status_code == 409
        assert (
            reviewer.post(
                queue, json={**answer, "ticket": help_item["ticket"]}
            ).status_code
            == 409
        )
        reply = {
            **answer,
            "decision": "resolved",
            "months": None,
            "ticket": help_item["ticket"],
            "reply": "Try again",
            "request_id": str(uuid4()),
        }
        assert reviewer.post(queue, json=reply).is_success
        assert refresh(owner)["choices"][0]["access_status"] == "expired"
        decisions = [answer, {**answer, "request_id": str(uuid4())}]
        with ThreadPoolExecutor(2) as pool:
            results = list(
                pool.map(
                    lambda pair: pair[0].post(queue, json=pair[1]).status_code,
                    zip([reviewer, other], decisions),
                )
            )
        assert sorted(results) == [200, 409]
        assert reviewer.post(queue, json=decisions[results.index(200)]).is_success
        assert refresh(owner)["choices"][0]["access_status"] == "active"
        assert {row["reply"] for row in owner.get(url).json()} == {
            "Approved",
            "Try again",
        }
        with admin.begin() as c:
            assert (
                c.scalar(
                    text(
                        "select count(*) from access_terms where bid=:b and kind='active'"
                    ),
                    {"b": bid},
                )
                == 1
            )
            assert (
                c.scalar(
                    text(
                        "select count(*) from audit_events join outbox using(bid,id) where bid=:b and event in ('renewal_requested','support_requested','support_resolved','renewal_approved')"
                    ),
                    {"b": bid},
                )
                == 4
            )
    finally:
        with admin.begin() as c:
            c.execute(
                text("delete from platform_admins where uid=:uid"), {"uid": actor}
            )
    assert reviewer.get(queue).status_code == 403
