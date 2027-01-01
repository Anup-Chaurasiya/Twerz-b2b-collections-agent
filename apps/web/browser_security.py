"""Real browser ceremonies with a synthetic signed issuer and disposable database."""

from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from time import sleep, time
from uuid import uuid4

import pyotp
import uvicorn
from conftest import admin, isolated_db  # noqa: F401
from fastapi import Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from test_factors import managed

from twerz.api import create_app
from twerz.factor_recovery import approve
from twerz.first_owner import issue_owner
from twerz.identity import authorize


def managed_app(monkeypatch, origin, signup=True):
    monkeypatch.setenv("TWERZ_ORIGIN", origin)
    state = managed(monkeypatch)
    if signup:
        monkeypatch.setenv("TWERZ_EMAIL_ENABLED", "true")
        monkeypatch.setattr(
            "twerz.email_login.deliver", lambda s, address, code: state.update(otp=code)
        )
    if not signup:
        monkeypatch.setenv("TWERZ_PUBLIC_SIGNUP", "false")

    def redirect(*args):
        return authorize(*args).replace(
            "https://accounts.google.com/o/oauth2/v2/auth", origin + "/authorize"
        )

    monkeypatch.setattr("twerz.access.authorize", redirect)
    app = create_app()

    @app.get("/authorize")
    def provider(request: Request):
        assert "connection" not in request.query_params
        if state.pop("cancel", ""):
            return RedirectResponse(
                "/api/v1/auth/google/callback?error=access_denied&state="
                + request.query_params["state"],
                303,
            )
        state["nonce"] = request.query_params["nonce"]
        return RedirectResponse(
            "/api/v1/auth/google/callback?code=synthetic&state="
            + request.query_params["state"],
            303,
        )

    dist = Path(__file__).parent / "dist"
    for folder in ("assets", "fonts"):
        app.mount("/" + folder, StaticFiles(directory=dist / folder))

    @app.get("/{route:path}")
    def client(route: str):
        return FileResponse(dist / "index.html")

    return app, state


@contextmanager
def managed_browser(monkeypatch, signup=True):
    from playwright.sync_api import sync_playwright

    origin = "http://localhost:18769"
    app, state = managed_app(monkeypatch, origin, signup)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=18769, access_log=False)
    )
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            sleep(0.05)
        assert server.started
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(8000)

            dev = page.context.new_cdp_session(page)
            dev.send("WebAuthn.enable")
            dev.send(
                "WebAuthn.addVirtualAuthenticator",
                {
                    "options": {
                        "protocol": "ctap2",
                        "transport": "internal",
                        "hasResidentKey": True,
                        "hasUserVerification": True,
                        "isUserVerified": True,
                        "automaticPresenceSimulation": True,
                    }
                },
            )
            yield page, origin, state
            browser.close()
    finally:
        server.should_exit = True
        thread.join(6)


def test_security(admin, monkeypatch):  # noqa: F811
    with managed_browser(monkeypatch) as (page, origin, state):
        page.goto(origin + "/signup")
        page.get_by_text("Sign up with Google").click()
        page.get_by_text("Create a passkey").click()
        page.get_by_text("Set up your business").wait_for()
        assert not page.get_by_label("Invitation code").count()
        page.get_by_label("Business name").fill("Passkey Test")
        page.get_by_text("Review details").click()
        page.get_by_text("Create workspace").click()
        page.get_by_text("No invoices yet", exact=True).wait_for()

        def logout():
            page.goto(origin + "/account")
            page.get_by_text("Sign out", exact=True).click()
            page.get_by_text("Continue with Google").wait_for()

        logout()
        page.goto(origin + "/signup")
        page.get_by_text("Sign up with Google").click()
        page.get_by_text("Use passkey", exact=True).click()
        page.get_by_text("No invoices yet", exact=True).wait_for()
        logout()
        page.get_by_text("Continue with Google").click()
        page.get_by_text("Use passkey", exact=True).click()
        page.get_by_text("No invoices yet", exact=True).wait_for()
        page.goto(origin + "/account")
        page.get_by_label("Email address").fill("operator@example.test")
        page.get_by_text("Create invitation").click()
        invite = page.locator("output strong").inner_text()
        logout()
        page.goto(origin + "/signup")
        page.get_by_label("Work email").fill("operator@example.test")
        field = page.get_by_label("Work email")
        assert field.evaluate("el=>el.checkValidity()")
        with page.expect_request(origin + "/api/v1/email/start"):
            field.press("Enter")
        page.get_by_text("Verify email", exact=True).wait_for()
        page.get_by_label("Email code", exact=True).fill(state.pop("otp"))
        page.get_by_text("Verify email").click()
        page.get_by_text("Use authenticator app").click()
        page.get_by_text("Enter a setup key instead").click()
        seed = page.locator("details strong").inner_text()
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        assert page.get_by_alt_text("Authenticator setup QR code").evaluate(
            "el=>el.naturalWidth>0"
        )
        if time() % 30 > 27:
            sleep(3)
        page.get_by_label("Authenticator code").fill(pyotp.TOTP(seed).now())
        page.get_by_text("Verify code").click()
        page.get_by_label("Business name").fill("Authenticator Test")
        page.get_by_text("Review details").click()
        page.get_by_text("Your 14-day trial", exact=False).wait_for()
        page.get_by_text("Create workspace").click()
        page.get_by_text("No invoices yet", exact=True).wait_for()
        logout()
        with admin.begin() as c:
            c.execute(
                text("update email_challenges set issued=issued-interval '61 seconds'")
            )
        page.goto(origin + "/login")
        page.get_by_text("Forgot your password?").click()
        page.get_by_text("Get a sign-in code").click()
        assert page.get_by_label("Work email").evaluate(
            "e => document.activeElement === e"
        )
        page.get_by_label("Work email").fill("operator@example.test")
        page.get_by_text("Email me a code").click()
        page.get_by_text("Verify email", exact=True).wait_for()
        page.get_by_label("Email code", exact=True).fill(state.pop("otp"))
        page.get_by_text("Verify email").click()
        page.get_by_text("Use authenticator app").click()
        page.get_by_label("Authenticator code").wait_for()
        assert not page.locator("details strong").count()
        sleep(31 - time() % 30)
        page.get_by_label("Authenticator code").fill(pyotp.TOTP(seed).now())
        page.get_by_text("Verify code").click()
        page.get_by_text("No invoices yet", exact=True).wait_for()
        page.goto(origin + "/join")
        page.get_by_label("Invitation code").fill(invite)
        page.get_by_text("Accept invitation").click()
        page.wait_for_url("**/today")
        page.get_by_role("button", name="Account menu").wait_for()
        page.goto(origin + "/account")
        page.get_by_text("Passkey Test", exact=True).first.wait_for()
        assert not page.get_by_text("Create invitation").count()
        page.get_by_role("button", name="Authenticator Test", exact=False).click()
        page.wait_for_url("**/today")
        page.get_by_text("Free trial ends", exact=False).wait_for()


def test_invited_owner_and_replacement(admin, monkeypatch):  # noqa: F811
    with managed_browser(monkeypatch, signup=False) as (page, origin, state):
        page.set_viewport_size({"width": 320, "height": 640})
        api = page.context.request
        session = origin + "/api/v1/session"
        profile = api.get(session).json()
        assert profile["managed"] and not any(
            profile[key] for key in ("signup", "local", "email_enabled")
        )
        # Missing routes match only the test server's GET-only SPA fallback.
        for route in ("/api/v1/local?person=owner", "/api/v1/mail"):
            assert api.post(origin + route, headers={"origin": origin}).status == 405
        with admin.begin() as c:
            code = issue_owner(c, "team@example.test")
            wrong = issue_owner(c, "different@example.test")
        page.goto(origin + "/join")
        state["cancel"] = "once"
        page.get_by_text("Continue to sign in").click()
        page.get_by_role("alert").wait_for()
        page.get_by_text("Join your team").wait_for()
        assert not api.get(session).json()["csrf"]
        page.get_by_text("Continue to sign in").click()
        page.get_by_text("Create a passkey").click()
        page.get_by_label("Invitation code").fill(wrong)
        page.get_by_label("I’m setting up a new business").check()
        page.get_by_label("Business name").fill("Invited Synthetic")
        page.get_by_label("Preferred language").fill("Hindi")
        page.get_by_text("Accept invitation").click()
        page.get_by_role("alert").wait_for()
        assert not api.get(session).json()["choices"]
        page.get_by_label("Invitation code").fill(code)
        page.get_by_text("Accept invitation").click()
        page.wait_for_url("**/today")
        profile = api.get(session).json()
        bid = profile["selected"]
        assert bid and profile["choices"][0]["access_status"] == "existing"
        assert not profile["choices"][0]["simulated_mail"]
        page.goto(origin + "/account")
        page.get_by_text("Sign out", exact=True).click()
        page.get_by_text("Continue to sign in").click()
        page.get_by_text("Lost your security device?").click()
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        ref = page.locator("details code").inner_text()
        with admin.begin() as c:
            uid = c.scalar(
                text("select id from users where subject=:p"), {"p": state["sub"]}
            )
            assert approve(c, uid, ref, uuid4())
        page.get_by_text("Check recovery approval").click()
        page.get_by_text("Replace your security method").wait_for()
        assert not api.get(session).json()["choices"]
        page.get_by_text("Use authenticator app").click()
        page.get_by_text("Enter a setup key instead").click()
        seed = page.locator("details strong").inner_text()
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        if time() % 30 > 27:
            sleep(3)
        page.get_by_label("Authenticator code").fill(pyotp.TOTP(seed).now())
        page.get_by_text("Verify code").click()
        page.wait_for_url("**/today")
        page.get_by_role("button", name="Account menu").wait_for()
        assert api.get(session).json()["selected"] == bid
        with admin.begin() as c:
            c.execute(
                text("update memberships set active=false where bid=:b"), {"b": bid}
            )
        page.reload()
        page.get_by_text("Continue to sign in").wait_for()
        assert api.get(origin + "/api/v1/today").status == 401
