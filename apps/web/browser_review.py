"""UI-12. Run from services/core with tests on PYTHONPATH, as documented in the review."""

from base64 import b64decode
from datetime import UTC, datetime
from os import environ
from pathlib import Path
from threading import Thread
from time import monotonic, sleep

import uvicorn
from conftest import admin, isolated_db  # noqa: F401
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright
from test_access import first
from test_bank import BANK
from test_imports import CSV

from twerz.adapters.database import database
from twerz.api import create_app
from twerz.config import WorkerSettings
from twerz.results import build_one

WEB = Path(__file__).resolve().parent
SHOTS = Path(environ.get("TWERZ_REVIEW_SHOTS", WEB.parents[1] / "docs/redesign/ui12"))


def test_review(admin, monkeypatch, tmp_path):  # noqa: F811
    SHOTS.mkdir(parents=True, exist_ok=True)
    origin = "http://localhost:18766"
    monkeypatch.setenv("TWERZ_ORIGIN", origin)
    day = 15

    def clock():
        return datetime(2026, 12, day, 9, tzinfo=UTC)

    api = create_app(clock, test_scanner=lambda _: True)
    dist = WEB / "dist"
    api.mount("/assets", StaticFiles(directory=dist / "assets"))

    @api.get("/{route:path}")
    def client(route: str):
        return FileResponse(dist / "index.html")

    server = uvicorn.Server(
        uvicorn.Config(api, host="127.0.0.1", port=18766, access_log=False)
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

            def login(person, code):
                p = browser.new_context(
                    viewport={"width": 360, "height": 800}, reduced_motion="reduce"
                ).new_page()
                p.set_default_timeout(4500)
                p.goto(origin + "/?local=1")
                p.get_by_label("Local test account").select_option(person)
                p.get_by_text("Continue", exact=True).click()
                p.get_by_label("Invitation code").fill(code)
                if person == "owner":
                    p.get_by_label("setting up a new business").check()
                    p.get_by_label("Business name").fill("Lotus Supplies")
                    p.get_by_label("Preferred language").fill("English")
                p.get_by_text("Accept invitation", exact=True).click()
                p.get_by_text("No invoices yet", exact=True).wait_for()
                return p

            p = login("owner", first(admin))
            shot(p, "fresh")
            p.goto(origin + "/account")
            p.get_by_label("Email address").fill("accounts@example.test")
            p.locator("select[name=role]").select_option("operator")
            p.get_by_text("Create invitation").click()
            staff = login("accounts", p.locator("output strong").inner_text())
            start = monotonic()
            staff.get_by_role("link", name="Import invoices", exact=True).first.click()
            for attempt in range(2):
                if attempt:
                    staff.goto(origin + "/imports")
                upload(staff, "invoices.csv", CSV)
                staff.get_by_text("Preview invoices", exact=True).press("Enter")
                staff.get_by_text("Verify invoices", exact=True).wait_for()
                assert staff.get_by_text("₹3,50,000", exact=True).count() == 2
                if not attempt:
                    print("Seconds to preview", round(monotonic() - start, 2))
                    shot(staff, "verify")
                staff.get_by_text("Confirm import", exact=True).click()
                staff.get_by_text("Confirmed import", exact=True).wait_for()
            staff.close()
            start = monotonic()
            p.goto(origin + "/today")
            action = p.locator("article a.primary").first
            action.wait_for()
            assert p.locator("article").count() == 3
            print("Seconds to first action", round(monotonic() - start, 2))
            shot(p, "keyboard")
            assert action.bounding_box()["y"] < 730
            for _ in range(12):
                p.keyboard.press("Tab")
                if action.evaluate("a => a.matches(':focus-visible')"):
                    break
            assert action.evaluate("a => a.matches(':focus-visible')")
            p.keyboard.press("Enter")
            p.get_by_role("heading", name="DEMO-240").wait_for()
            print("Seconds to invoice", round(monotonic() - start, 2))
            p.goto(origin + "/today")
            action.wait_for()
            for width in [360, 390, 768, 1366, 1440]:
                p.set_viewport_size({"width": width, "height": 768})
                shot(p, f"today-{width}")
            p.set_viewport_size({"width": 360, "height": 800})
            p.get_by_text("हिंदी").click()
            shot(p, "hindi")
            assert "बिल जाँचें · A · DEMO-240" in p.locator("main").aria_snapshot()
            assert not p.evaluate("document.getAnimations().length")
            p.set_viewport_size({"width": 800, "height": 360})
            shot(p, "landscape")
            p.set_viewport_size({"width": 360, "height": 800})
            p.get_by_text("English", exact=True).click()
            p.keyboard.press("Control+k")
            p.locator("dialog[open] input").wait_for()
            p.keyboard.press("Escape")
            assert not p.locator("dialog[open]").count()
            p.goto(origin + "/results")
            p.get_by_text("Review opening balances", exact=False).click()
            p.get_by_text("Confirm opening balances").click()
            p.get_by_text("recovered against ₹3,50,000", exact=False).wait_for()
            urls = {
                b["name"]: origin + "/invoices/" + b["bills"][0]["id"]
                for b in p.request.get(origin + "/api/v1/today").json()["buyers"]
            }
            for buyer, amount in [("A", "100000"), ("B", "50000")]:
                p.goto(urls[buyer])
                change(p, "Record promise", "Friday commitment", amount)
            p.goto(urls["A"])
            change(p, "Report payment", "Screenshot only", "100000")
            assert p.locator(".case-title .money").inner_text() == "₹2,40,000"
            challan(p, urls["C"])
            day = 17
            p.goto(origin + "/imports")
            upload(p, "books.csv", CSV.replace("2026-12-14", "2026-12-17"))
            p.get_by_text("Preview invoices", exact=True).click()
            p.get_by_text("Confirm import", exact=True).click()
            p.get_by_text("Confirmed import", exact=True).wait_for()
            day = 18
            p.goto(origin + "/bank")
            p.get_by_text("Import bank file", exact=True).wait_for()
            if not p.locator(".bank input[type=file]").count():
                p.get_by_text("Import bank file", exact=True).click()
            upload(p, "bank.csv", BANK)
            p.get_by_text("Preview bank credits", exact=True).click()
            p.get_by_text("Link account and import", exact=True).click()
            for n in [1, 2]:
                p.locator(".credit-list button").filter(has_text=f"DEMO-R{n}").click()
                p.get_by_text("Review change", exact=True).click()
                p.get_by_text("Verify and approve", exact=True).click()
                p.get_by_text("Approved allocation", exact=True).wait_for()
                p.get_by_text("All credits", exact=True).click()
            p.locator(".credit-list button").filter(has_text="DEMO-R3").click()
            assert p.get_by_label("Verify against invoice").input_value() == ""
            p.goto(urls["A"])
            assert p.locator(".case-title .money").inner_text() == "₹1,40,000"
            change(p, "Resolve hold or claim", "Verified against R1")
            p.goto(origin + "/results")
            amounts = p.locator(".report-totals strong")
            amounts.first.wait_for()
            assert amounts.all_inner_texts() == [
                "₹2,20,000",
                "₹1,30,000",
                "₹1,60,000",
                "₹30,000",
            ]
            shot(p, "results")
            search = p.get_by_role("searchbox", name="Find an invoice, buyer or company")
            search.fill("लंबे नाम वाली कंपनी " * 10)
            p.get_by_text("No matching invoices.").wait_for()
            assert p.evaluate("document.body.scrollWidth <= innerWidth")
            search.fill("demo-240")
            assert p.locator("#contributors summary").count() == 1
            p.get_by_role("button", name="Clear filters").click()
            p.locator("#contributors summary").filter(has_text="DEMO-240").click()
            p.get_by_role("button", name="Export case", exact=True).click()
            p.get_by_text("Preparing ZIP…").wait_for()
            worker = database(WorkerSettings())
            try:
                assert build_one(worker, clock)
            finally:
                worker.dispose()
            p.get_by_text("Refresh", exact=True).click()
            with p.expect_download() as result:
                p.get_by_text("Download ZIP").click()
            assert result.value.path().read_bytes().startswith(b"PK")

            zoom(pw, tmp_path, origin, p.context.storage_state())
            day = 21
            p.goto(origin + "/results")
            p.get_by_text("Totals hidden.", exact=False).wait_for()
            assert not p.locator(".report-totals").count()
            p.goto(origin + "/imports")
            monday = (
                CSV.replace("2026-12-14", "2026-12-21")
                .replace(",240000.00,2026", ",140000.00,2026")
                .replace(",80000.00,2026", ",50000.00,2026")
            )
            upload(p, "monday.csv", monday)
            p.get_by_text("Preview invoices", exact=True).click()
            p.get_by_text("Confirm import", exact=True).click()
            p.get_by_text("Confirmed import", exact=True).wait_for()
            p.goto(urls["B"])
            assert p.locator(".case-title .money").inner_text() == "₹50,000"
            assert p.locator(".commitment .miss").inner_text() == "₹20,000"
            shot(p, "shortfall")
            p.set_viewport_size({"width": 674, "height": 308})
            p.get_by_role("button", name="Proof", exact=True).click()
            assert 0 <= p.locator("#case-Proof").bounding_box()["y"] < 40
            p.set_viewport_size({"width": 360, "height": 800})
            p.goto(origin + "/account")
            p.get_by_text("Join another business").click()
            p.get_by_label("Invitation code").fill(first(admin))
            p.get_by_label("setting up a new business").check()
            p.get_by_label("Business name").fill("Second business")
            p.get_by_label("Preferred language").fill("English")
            p.get_by_text("Accept invitation", exact=True).click()
            p.get_by_text("No invoices yet", exact=True).wait_for()
            assert not p.get_by_text("DEMO-080", exact=False).count()
            p.goto(origin + "/account")
            p.locator("button.choice").filter(has_text="Lotus Supplies").click()
            p.locator("article").first.wait_for()
            stress(p, origin)
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def upload(page, name, data):
    page.locator('input[type="file"]').set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": data.encode()}
    )


def shot(page, name):
    page.evaluate("document.fonts.ready")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
    page.screenshot(
        path=SHOTS / f"{name}.png",
        animations="disabled",
    )


def stress(page, origin):
    def slow_history(route):
        response = route.fetch()
        data = response.json()
        for buyer in data["buyers"]:
            buyer["history"] = [
                {"note": f"{i} " + "लंबीटिप्पणी" * 18, "at": "2026-12-18T09:00:00Z"}
                for i in range(200)
            ]
        sleep(0.8)
        route.fulfill(response=response, json=data)

    page.route("**/api/v1/today", slow_history)
    page.goto(origin + "/today")
    page.get_by_text("Loading Today…").wait_for()
    page.locator("article a[href^='/buyers/']").first.click()
    page.get_by_text("199 लंबी", exact=False).wait_for()
    page.get_by_text("199 लंबी", exact=False).scroll_into_view_if_needed()
    shot(page, "history")
    page.unroute("**/api/v1/today", slow_history)
    page.context.set_offline(True)
    page.get_by_text("Offline.", exact=False).wait_for()
    assert not page.locator("article").count()
    page.context.set_offline(False)
    page.locator("article").first.wait_for()
    page.route("**/api/v1/today", lambda route: route.fulfill(status=401), times=1)
    page.route(
        "**/api/v1/session",
        lambda route: route.fulfill(
            json={
                "choices": [],
                "csrf": "",
                "selected": None,
                "local": False,
                "email_enabled": True,
                "signup": True,
            }
        ),
    )
    page.goto(origin + "/today")
    page.get_by_role("heading", name="Welcome back").wait_for()
    page.get_by_label("Work email").wait_for()
    assert not page.locator("article").count()


def zoom(pw, tmp_path, origin, state):
    # Only synthetic in-memory cookies enter this isolated, temporary Chrome profile.
    with pw.chromium.launch_persistent_context(
        tmp_path / "zoom",
        channel="chrome",
        no_viewport=True,
        args=["--window-size=1366,768"],
    ) as ctx:
        ctx.add_cookies(state["cookies"])
        page = ctx.pages[0]
        page.set_default_timeout(6000)
        page.goto("chrome://settings/appearance")
        page.get_by_role("combobox", name="Page zoom").select_option(label="200%")
        for path, selector in [
            ("today", "article"),
            ("results", ".report-totals"),
            ("bank", ".credit-list"),
            ("account", ".account-panel"),
        ]:
            page.goto(origin + "/" + path)
            page.locator(selector).first.wait_for()
            assert page.evaluate(
                "devicePixelRatio >= 2 && innerWidth < outerWidth * .55"
            )
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.evaluate("document.fonts.ready")
            session = ctx.new_cdp_session(page)
            capture = session.send("Page.captureScreenshot")
            (SHOTS / f"zoom-{path}.png").write_bytes(b64decode(capture["data"]))
            session.detach()


def change(page, name, reason, amount=None):
    page.get_by_role("button", name=name, exact=True).click()
    if amount:
        page.get_by_label("Amount (₹)").fill(amount)
    if name == "Record promise":
        page.get_by_label("Promise date").fill("2026-12-18")
    if name == "Resolve hold or claim":
        page.get_by_label("Linked evidence").select_option(index=1)
    page.get_by_label("Evidence or reason").fill(reason)
    page.get_by_text("Review change", exact=True).click()
    page.get_by_text("Confirm change", exact=True).click()
    page.locator(".collections .record").filter(has_text=reason).first.wait_for()


def challan(p, url):
    p.goto(url)
    p.get_by_text("Report an issue", exact=True).click()
    p.get_by_text("Open issue and pause reminders").click()
    p.get_by_label("Responsible member").select_option(index=1)
    p.get_by_label("Deadline").fill("2026-12-16")
    p.get_by_text("Save assignment").click()
    p.get_by_label("Buyer reference on proof").fill("C")
    p.get_by_label("Invoice number on proof").fill("DEMO-030")
    p.get_by_label("Document type and number").fill("Signed challan DC-30")
    sample = p.context.new_page()
    sample.set_content("<h2>DC-30 · C · DEMO-030</h2><i>Signed by Test Receiving</i>")
    proof = sample.locator("body").screenshot()
    sample.close()
    p.locator(".issues input[type=file]").set_input_files(
        {"name": "proof.png", "mimeType": "image/png", "buffer": proof}
    )
    p.get_by_text("Scan and attach").click()
    p.get_by_text("Open latest proof").click()
    p.get_by_alt_text("Private document preview").wait_for()
    p.get_by_label("Confirm matching signed challan").check()
    p.get_by_label("Proof checks").fill("Signature and references checked")
    p.get_by_text("Prepare preview", exact=True).click()
    p.get_by_label("Acknowledged by").fill("Test receiving")
    p.get_by_label("Agreed resolution").fill("Confirmed DC-30")
    p.get_by_label("Acknowledgement date").fill("2026-12-15")
    p.get_by_text("Record acknowledgement", exact=True).click()
    p.get_by_label("Owner resolution").fill("Verified acknowledgement")
    p.get_by_text("Approve and release this hold").click()
    p.get_by_text("Hold released", exact=True).wait_for()
    assert p.locator(".case-title .money").inner_text() == "₹30,000"
