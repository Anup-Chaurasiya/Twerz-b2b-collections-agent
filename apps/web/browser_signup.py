"""Local-only browser checks against a disposable PostgreSQL database."""

from os import environ
from pathlib import Path
from threading import Thread
from time import sleep

import uvicorn
from conftest import admin, isolated_db  # noqa: F401
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright
from sqlalchemy import text

from twerz.api import create_app


def check_links(page):
    assert not page.locator('a[href="/status"]').count()
    for name, path in [("Terms of Service", "terms"), ("Privacy Policy", "privacy")]:
        link = page.get_by_role("link", name=name, exact=True)
        assert link.is_visible()
        assert link.get_attribute("href") == f"https://twerz.com/{path}/"
        assert link.get_attribute("target") == "_blank"
        assert "noreferrer" in link.get_attribute("rel")


def check_welcome(browser, origin):
    """Exercise the managed view without contacting any identity provider."""
    page = browser.new_page()
    page.set_default_timeout(5000)
    profile = {
        "choices": [],
        "managed": True,
        "email_enabled": True,
        "signup": True,
        "local": False,
        "csrf": "",
    }
    page.route("**/api/v1/session", lambda route: route.fulfill(json=profile))
    output = environ.get("TWERZ_WELCOME_SHOTS")
    for width, height in [
        (1280, 800),
        (390, 844),
        (320, 640),
        (820, 960),
        (821, 960),
        (1024, 768),
        (1440, 900),
    ]:
        page.set_viewport_size({"width": width, "height": height})
        for path in ("login", "signup"):
            page.goto(f"{origin}/{path}")
            page.get_by_label("Work email").wait_for()
            page.evaluate("document.fonts.ready")
            check_links(page)
            assert page.title() == "Twerz"
            assert page.locator(".brand").inner_text() == "Twerz"
            page.locator(".brand img").evaluate("img => img.decode()")
            assert page.locator(".gate").bounding_box()["width"] <= 380
            assert page.evaluate("document.body.scrollWidth <= innerWidth"), width
            assert not page.get_by_text("Sample workspace").count()
            if output and width in (1280, 390):
                page.screenshot(
                    path=Path(output) / f"{path}-{width}.png", full_page=True
                )
    page.route("**/api/v1/email/start", lambda route: route.fulfill(status=204))
    page.route("**/api/v1/email/verify", lambda route: route.fulfill(status=403))
    for width in (320, 390, 1280):
        page.set_viewport_size({"width": width, "height": 800})
        page.goto(origin + "/signup")
        page.get_by_label("Work email").fill(
            "long.address.for.mobile.signup@example.test"
        )
        page.get_by_text("Email me a code").click()
        page.get_by_label("Email code", exact=True).wait_for()
        assert not page.get_by_text("Sign up with Google").count()
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        if output:
            page.screenshot(path=Path(output) / f"otp-{width}.png", full_page=True)
        page.get_by_label("Email code", exact=True).fill("012345")
        page.get_by_text("Verify email").click()
        page.get_by_role("alert").wait_for()
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
    page.unroute("**/api/v1/email/start")
    page.get_by_role("button", name="Help", exact=True).click()
    page.get_by_role("dialog", name="Sign-in help").wait_for()
    page.keyboard.press("Escape")
    page.get_by_role("dialog").wait_for(state="hidden")
    assert not page.get_by_role("link", name="Join with an invitation").count()
    page.goto(origin + "/join")
    page.get_by_text("Join your team").wait_for()
    page.get_by_label("Work email").fill("wrong")
    page.get_by_text("Email me a code").click()
    assert page.get_by_label("Work email").evaluate("e => !e.validity.valid")
    page.route(
        "**/api/v1/email/start",
        lambda route: route.fulfill(status=503),
    )
    page.get_by_label("Work email").fill("owner+trial@example.test")
    with page.expect_request(origin + "/api/v1/email/start") as request:
        page.keyboard.press("Enter")
    assert request.value.method == "POST"
    assert request.value.post_data_json == {"email": "owner+trial@example.test"}
    page.get_by_role("alert").wait_for()
    page.close()


def test_signup(admin, monkeypatch):  # noqa: F811
    origin = "http://localhost:18767"
    monkeypatch.setenv("TWERZ_ORIGIN", origin)
    monkeypatch.setenv("TWERZ_PUBLIC_SIGNUP", "true")
    monkeypatch.setenv("TWERZ_SUPPORT_EMAIL", "help@example.test")
    app = create_app()
    dist = Path(__file__).parent / "dist"
    for folder in ("assets", "fonts"):
        app.mount("/" + folder, StaticFiles(directory=dist / folder))

    @app.get("/{route:path}")
    def client(route: str):
        return FileResponse(dist / "index.html")

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=18767, access_log=False)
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
            check_welcome(browser, origin)
            p = browser.new_page(viewport={"width": 375, "height": 812})
            p.set_default_timeout(6500)
            p.goto(origin + "/signup?local=1")
            p.get_by_text("Continue", exact=True).click()
            p.get_by_label("Business name").fill("Synthetic Business")
            p.get_by_text("Review details").click()
            p.get_by_text("Create workspace").click()
            p.get_by_text("No invoices yet", exact=True).wait_for()
            p.get_by_text("Free trial ends", exact=False).wait_for()
            assert not p.locator('a[href="/status"]').count()
            p.get_by_text("Skip for now").click()
            p.reload()
            p.get_by_text("Resume setup").click()
            p.get_by_text("Import your first invoice file").wait_for()
            assert not p.get_by_text("View sample").count()
            for directory in ("buyers", "invoices"):
                p.goto(origin + "/" + directory)
                p.get_by_role("heading", name=f"No {directory} yet").wait_for()
                p.get_by_role("link", name="Import invoices", exact=True).click()
                p.get_by_role("heading", name="Import history").wait_for()
            p.goto(origin + "/today")
            p.get_by_role("link", name="Renewal and support").click()
            p.get_by_text("Create invitation").wait_for()
            assert p.locator("#requests").evaluate(
                "el => el === document.activeElement && el.getBoundingClientRect().top < 150"
            )
            check_links(p)
            for width in (320, 375, 768, 1060, 1440):
                p.set_viewport_size({"width": width, "height": 812})
                p.evaluate("document.fonts.ready")
                assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert p.locator("#requests").evaluate("""panel => {
                    const box = node => node.getBoundingClientRect()
                    const form = panel.querySelector('form')
                    return box(form).top >= box(panel.querySelector('h2')).bottom &&
                        box(panel.querySelector('h3')).top >= box(form).bottom &&
                        [...form.querySelectorAll('select, textarea')].every(field =>
                            box(field).width >= panel.clientWidth * .95 &&
                            field.clientWidth >= field.scrollWidth)
                }"""), width
                if output := environ.get("TWERZ_ADMIN_SHOTS"):
                    p.evaluate("window.scrollTo(0,0)")
                    p.screenshot(
                        path=Path(output) / f"account-{width}.png", full_page=True
                    )
            p.set_viewport_size({"width": 375, "height": 812})
            p.goto(origin + "/signup")
            p.get_by_label("Business name").fill("synthetic  business")
            p.get_by_text("Review details").click()
            p.get_by_text("Open existing business", exact=False).click()
            p.get_by_text("Workspace setup").wait_for()
            p.goto(origin + "/admin")
            p.get_by_text("Access denied").wait_for()
            with admin.begin() as c:
                c.execute(
                    text("update access_terms set until_at=now() where kind='trial'")
                )
                c.execute(
                    text(
                        "insert into users(issuer,subject) values('local-fixture','viewer') on conflict do nothing"
                    )
                )
                c.execute(
                    text(
                        "insert into platform_admins select id from users where issuer='local-fixture' and subject='viewer'"
                    )
                )
            p.goto(origin + "/account")
            p.get_by_text("Access expired.", exact=False).wait_for()
            assert not p.get_by_text("Create invitation").count()
            p.get_by_label("Request type").select_option("renewal")
            p.get_by_label("Message", exact=True).fill("Please renew")
            p.get_by_text("Submit request").click()
            p.get_by_text("Access exception · pending").wait_for()
            p.get_by_label("Request type").select_option("support")
            p.get_by_label("Message", exact=True).fill("Help with access")
            p.get_by_text("Submit request").click()
            p.get_by_text("Support · pending").wait_for()
            assert p.evaluate("document.body.scrollWidth <= innerWidth")
            staff = browser.new_page()
            staff.set_default_timeout(6500)
            staff.goto(origin + "/admin?local=1")
            staff.get_by_label("Local test account").select_option("viewer")
            staff.get_by_text("Continue", exact=True).click()
            staff.get_by_text("Synthetic Business").click()
            staff.get_by_text("Review renewal", exact=True).click()
            staff.get_by_text("Please renew", exact=True).wait_for()
            staff.get_by_role("navigation", name="Administration").get_by_role(
                "button", name="Requests"
            ).click()
            support = staff.locator("article").filter(has_text="Help with access")
            support.get_by_label("Reply to owner").fill("Renewal under review")
            support.get_by_text("Reply and resolve").click()
            staff.get_by_text("Support · resolved").wait_for()
            renewal = staff.locator("article").filter(has_text="Please renew")
            renewal.get_by_label("Extend access by").select_option("custom")
            renewal.get_by_label("Last active day (IST)").fill("2041-05-10")
            renewal.get_by_label("Reply to owner").fill("Review custom period")
            renewal.get_by_text("Review renewal").click()
            renewal.get_by_text("Last active day · 10 May 2041 IST").wait_for()
            output = environ.get("TWERZ_ADMIN_SHOTS")
            if output:
                staff.set_viewport_size({"width": 1440, "height": 1300})
                staff.evaluate("window.scrollTo(0,0)")
                staff.screenshot(path=Path(output) / "renewal.png", full_page=True)
            staff.set_viewport_size({"width": 360, "height": 800})
            assert staff.evaluate("document.body.scrollWidth <= innerWidth")
            renewal.get_by_label("Extend access by").select_option("1")
            assert not renewal.get_by_text("Approve and renew").count()
            renewal.get_by_label("Reply to owner").fill("Activated for one month")
            renewal.get_by_text("Review renewal").click()
            renewal.get_by_text("Approve and renew").click()
            staff.get_by_text("Access exception · approved").wait_for()
            p.get_by_text("Refresh requests").click()
            p.get_by_text("Create invitation").wait_for()
            p.get_by_text("Activated for one month").wait_for()
            p.get_by_text("Renewal under review").wait_for()
            p.set_viewport_size({"width": 320, "height": 780})
            p.locator(".plan-action summary").first.click()
            p.get_by_role("button", name="Confirm · Approve 30 days").click()
            p.get_by_text("Paid renewal · pending").wait_for()
            assert p.evaluate("document.body.scrollWidth <= innerWidth")
            staff.get_by_text("Refresh requests").click()
            paid = staff.locator("article").filter(has_text="Paid renewal · pending")
            paid.locator("summary").click()
            paid.get_by_label("Verification ID").fill("SYNTHETIC-001")
            paid.get_by_role("button", name="Confirm · Verified").click()
            staff.get_by_text("Paid renewal · approved").wait_for()
            p.get_by_text("Refresh requests").click()
            p.get_by_text("Paid renewal · approved").wait_for()
            p.get_by_text("Cancel at period end", exact=True).click()
            p.get_by_role("button", name="Confirm · Cancel at period end").click()
            p.locator(".plan-action strong").filter(has_text="Cancelled").wait_for()
            staff.get_by_text("Refresh requests").click()
            refund = staff.locator("article").filter(has_text="Paid renewal · approved")
            refund.get_by_text("Record verified refund", exact=True).click()
            refund.get_by_label("Verification ID").fill("SYNTHETIC-002")
            refund.get_by_label("Refund in rupees").fill("499.50")
            refund.get_by_role(
                "button", name="Confirm · Record verified refund"
            ).click()
            refund.get_by_text("Refunded ₹499.50", exact=False).wait_for()
            assert staff.evaluate("document.body.scrollWidth <= innerWidth")
            staff.get_by_role("button", name="Businesses", exact=True).click()
            staff.reload()
            staff.get_by_text("Synthetic Business").click()
            staff.get_by_label("Reason for change").fill("Synthetic renewal")
            staff.get_by_text("Review change").click()
            staff.get_by_text("Confirm access change").click()
            staff.get_by_text("Access updated.").wait_for()
            p.reload()
            p.get_by_text("Create invitation").wait_for()
            assert p.evaluate("document.body.scrollWidth <= innerWidth")
            browser.close()
    finally:
        server.should_exit = True
        thread.join(6)
