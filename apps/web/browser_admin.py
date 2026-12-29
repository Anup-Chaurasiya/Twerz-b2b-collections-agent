"""Independent staff login with a signed synthetic issuer and virtual passkey."""

from os import environ
from pathlib import Path

from browser_security import managed_browser
from conftest import admin, isolated_db  # noqa: F401
from sqlalchemy import text
from test_platform import identity, register

from twerz.platform_admin import set_role


def businesses(db, monkeypatch):
    # Use the registration API, then set up different term states in the
    # disposable database. The actual staff app runs with signup disabled.
    with monkeypatch.context() as config:
        config.setenv("TWERZ_PUBLIC_SIGNUP", "true")
        owner, uid = identity(db)
        with db.begin() as c:
            c.execute(
                text("update sessions set email='owner@example.test' where uid=:u"),
                {"u": uid},
            )
        names = [
            ("Kaveri Precision Works", "trial", 3),
            ("Mango Hill Packaging", "expired", -2),
            ("Silverline Industrial Tools", "active", 76),
            ("Deccan Alloy Works", "trial", 11),
            ("Aster Electricals", "active", 45),
            ("Harbour Components", "pending", None),
        ]
        for n, (name, status, days) in enumerate(names):
            bid = register(owner, name)
            with db.begin() as c:
                c.execute(
                    text("""update access_terms set kind=:k,
                    until_at=now()+:d * interval '1 day',
                    changed_at=now()-:n * interval '1 day' where bid=:bid"""),
                    {"k": status, "d": days, "n": 20 - n * 3, "bid": bid},
                )
        return bid


def test_administrator(admin, monkeypatch):  # noqa: F811
    target = businesses(admin, monkeypatch)
    output = environ.get("TWERZ_ADMIN_SHOTS")
    with managed_browser(monkeypatch, signup=False) as (page, origin, state):
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        api = page.context.request
        panel = origin + "/api/v1/platform/dashboard"

        def capture(name, width, height):
            page.set_viewport_size({"width": width, "height": height})
            page.evaluate("document.fonts.ready")
            assert page.evaluate("document.body.scrollWidth <= innerWidth"), width
            if output:
                page.screenshot(path=Path(output) / (name + ".png"), full_page=True)

        page.goto(origin + "/admin")
        page.get_by_text("Administrator sign-in").wait_for()
        assert api.get(panel).status == 401
        page.get_by_text("Continue to sign in", exact=False).click()
        page.get_by_text("Create a passkey").click()
        page.get_by_text("Access denied").wait_for()
        assert api.get(panel).status == 403
        page.get_by_text("Sign out", exact=True).click()
        page.get_by_text("Continue to sign in", exact=False).wait_for()
        with admin.begin() as c:
            issuer = "https://accounts.google.com"
            assert set_role(c, issuer, state["sub"], True, "Synthetic grant")
            assert not set_role(c, issuer, state["sub"], True, "Synthetic retry")

        page.goto(origin + "/admin")
        page.get_by_text("Continue to sign in", exact=False).click()
        page.get_by_text("Use passkey", exact=True).wait_for()
        assert api.get(panel).status == 401
        page.get_by_text("Use passkey", exact=True).click()
        page.get_by_text("Harbour Components").wait_for()
        assert page.url == origin + "/admin"
        profile = api.get(origin + "/api/v1/session").json()
        assert profile["strong"] and profile["platform"]
        assert profile["choices"] == [] and profile["selected"] is None
        assert api.get(origin + "/api/v1/today").status == 403
        assert api.get(origin + "/api/v1/requests?bid=" + target).status == 403
        assert (
            api.post(
                origin + "/api/v1/select",
                data={"business": target},
                headers={"Origin": origin, "X-CSRF-Token": profile["csrf"]},
            ).status
            == 403
        )
        for width, height in [(1440, 900), (820, 930), (390, 844), (360, 800)]:
            capture("directory-" + str(width), width, height)
        page.get_by_role("button", name="Expiring trials").click()
        page.get_by_text("Kaveri Precision Works").wait_for()
        assert not page.get_by_text("Harbour Components").count()
        page.get_by_role("button", name="Trial approvals").click()
        page.get_by_text("Harbour Components").click()
        page.get_by_text("owner@example.test").wait_for()
        page.get_by_label("Reason for change").fill("Additional workspace approved")
        page.get_by_text("Review change").click()
        page.get_by_text("Confirm access change").wait_for()
        capture("approval-360", 360, 800)
        page.get_by_text("Confirm access change").click()
        page.get_by_text("Access updated.").wait_for()
        page.get_by_text("Additional workspace approved").wait_for()
        capture("history-1440", 1440, 900)
        page.get_by_role("combobox", name="Action", exact=True).select_option("extend")
        page.get_by_label("Last active day (IST)").fill("2040-01-31")
        page.get_by_label("Reason for change").fill("Trial extension")
        page.get_by_text("Review change").click()
        page.get_by_text("Confirm access change").click()
        page.get_by_text("Trial extension", exact=True).wait_for()
        page.get_by_role("button", name="Businesses", exact=True).click()
        page.get_by_label("Sort businesses").select_option("name")
        page.get_by_label("Business name or ID").fill(target)
        page.get_by_label("Business name or ID").press("Enter")
        page.get_by_text("Harbour Components").wait_for()
        assert not page.get_by_text("Kaveri Precision Works").count()
        page.get_by_role("button", name="Security").click()
        page.get_by_text("Second factor verified", exact=False).wait_for()
        page.get_by_role("button", name="Businesses", exact=True).click()
        page.get_by_text("Harbour Components").click()
        page.get_by_text("owner@example.test").wait_for()
        with admin.begin() as c:
            assert set_role(c, issuer, state["sub"], False, "Synthetic revocation")
            assert list(
                c.scalars(
                    text("""select e.operation from platform_role_events e
                join users u on u.id=e.uid where u.issuer=:i and u.subject=:s
                order by e.changed_at"""),
                    {"i": issuer, "s": state["sub"]},
                )
            ) == ["grant", "revoke"]
        page.get_by_role("button", name="Refresh", exact=True).click()
        page.get_by_text("Administrator sign-in").wait_for()
        assert not page.get_by_text("owner@example.test").count()
        assert api.get(panel).status == 401
        page.get_by_text("Continue to sign in", exact=False).click()
        page.get_by_text("Use passkey", exact=True).click()
        page.get_by_text("Access denied").wait_for()
        assert api.get(panel).status == 403
        page.get_by_text("Sign out", exact=True).click()
        page.get_by_text("Continue to sign in", exact=False).wait_for()
        assert api.get(panel).status == 401
        assert not errors
