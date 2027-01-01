"""Optional local Chrome check against the built app and a disposable database."""

import json
from datetime import UTC, datetime
from os import environ
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from typing import Any
from uuid import uuid4

import pytest
import uvicorn
from conftest import disposable_db
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine
from test_access import client, first, join
from test_bank import BANK
from test_imports import CSV

from twerz.api import create_app

# A second owner workspace changes the sign-in flow to a workspace picker.
isolated_db = pytest.fixture()(disposable_db)


def test_operator_browser(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    root = Path(__file__).resolve().parents[3]
    dist = root / "apps/web/dist"
    source = root / "Twerz-Start/fixtures/invoices.csv"
    data = source.read_text(encoding="utf-8-sig") if source.exists() else CSV
    assert data.strip() == CSV.strip()
    owner = client()
    bid = join(owner, first(admin))
    invite = owner.post(
        "/api/v1/invite",
        json={
            "business": bid,
            "email": "accounts@example.test",
            "role": "operator",
            "request_id": str(uuid4()),
        },
    ).json()["code"]
    origin = "http://localhost:18765"
    monkeypatch.setenv("TWERZ_ORIGIN", origin)
    days = [15]
    api = create_app(
        lambda: datetime(2026, 12, days[0], 9, tzinfo=UTC), test_scanner=lambda _: True
    )
    api.mount("/assets", StaticFiles(directory=dist / "assets"))

    @api.get("/")
    def index() -> FileResponse:
        return FileResponse(dist / "index.html")

    @api.get("/invoices/{invoice}")
    @api.get("/account")
    @api.get("/today")
    @api.get("/results")
    @api.get("/bank")
    @api.get("/bank/{source}")
    @api.get("/imports")
    def imports() -> FileResponse:
        return index()

    server = uvicorn.Server(
        uvicorn.Config(api, host="127.0.0.1", port=18765, access_log=False)
    )
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            sleep(0.05)
        assert server.started
        with playwright.sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 360, "height": 800})
            page.set_default_timeout(6000)
            page.goto(origin + "/?local=1")
            page.get_by_label("Local test account").select_option("accounts")
            page.get_by_text("Continue", exact=True).click()
            page.get_by_label("Invitation code").fill(invite)
            page.get_by_role("button", name="Accept invitation").click()
            page.get_by_role("link", name="Import invoices", exact=True).first.click()
            for attempt in range(2):
                page.locator('input[type="file"]').set_input_files(
                    {
                        "name": "invoices.csv",
                        "mimeType": "text/csv",
                        "buffer": data.encode(),
                    }
                )
                if attempt:
                    page.get_by_text("Saved mapping applied", exact=False).wait_for()
                preview = page.get_by_role("button", name="Preview invoices")
                preview.focus()
                page.keyboard.press("Enter")
                page.get_by_role("heading", name="Verify invoices").wait_for()
                assert page.get_by_text("₹3,50,000", exact=True).count() == 2
                assert page.evaluate("document.documentElement.scrollWidth") <= 360
                if attempt:
                    assert page.get_by_text("Unchanged", exact=True).count() == 3
                page.get_by_role("button", name="Confirm import").click()
                page.get_by_role("heading", name="Confirmed import").wait_for()
                page.locator("summary").first.press("Enter")
                page.get_by_text("Open invoice", exact=False).first.click()
                page.get_by_role("heading", name="DEMO-240").wait_for()
                assert page.evaluate("document.documentElement.scrollWidth") <= 360
                page.goto(origin + "/imports")
            page.get_by_role("heading", name="Import history").wait_for()
            playwright.expect(page.locator("a.entry")).to_have_count(2)
            page.close()
            page = browser.new_context().new_page()
            page.set_default_timeout(6000)
            page.goto(origin + "/?local=1")
            page.get_by_text("Continue", exact=True).click()
            page.locator("article a.primary").first.wait_for()
            page.set_viewport_size({"width": 360, "height": 800})
            page.goto(origin + "/results")
            page.get_by_text("Review opening balances", exact=False).click()
            page.get_by_text("Confirm opening balances").click()
            page.get_by_text("recovered against ₹3,50,000", exact=False).wait_for()
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            page.locator("#contributors summary").filter(has_text="DEMO-240").click()
            page.get_by_text("Export case", exact=True).first.click()
            page.get_by_text("Preparing ZIP…", exact=False).wait_for()
            page.get_by_text("30-day pilot", exact=True).click()
            page.get_by_role("button", name="Confirm pilot enrolment").click()
            page.get_by_text("Pilot opening saved.", exact=True).wait_for()
            with page.expect_download() as pending:
                page.get_by_role("button", name="Download pilot summary").click()
            download = pending.value
            assert download.suggested_filename == "pilot.json"
            raw = download.path().read_text(encoding="utf-8")
            assert bid not in raw and "DEMO-240" not in raw
            summary = json.loads(raw)
            assert summary["opening_paise"] == 35000000
            assert summary["recovered_paise"] == 0
            assert summary["complete"] is False
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            page.goto(origin)
            journeys(page, origin, root)
            payments(page, origin, days, root)
            days[0] = 18
            reconciliation(page, origin, root, first(admin))
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def reconciliation(page: Any, origin: str, root: Path, code: str) -> None:
    shots = Path(environ.get("TWERZ_REVIEW_SHOTS", root / "private")) / "phase09"
    shots.mkdir(parents=True, exist_ok=True)
    page.set_viewport_size({"width": 360, "height": 800})
    page.goto(origin + "/account")
    page.get_by_text("Join another business").click()
    page.get_by_label("Invitation code").fill(code)
    page.get_by_label("setting up a new business").check()
    page.get_by_label("Business name").fill("Bank fixture")
    page.get_by_label("Preferred language").fill("English")
    page.get_by_text("Accept invitation", exact=True).click()
    page.get_by_text("No invoices yet", exact=True).wait_for()
    page.get_by_role("link", name="Import invoices", exact=True).first.click()
    page.locator('input[type="file"]').set_input_files(
        {"name": "invoices.csv", "mimeType": "text/csv", "buffer": CSV.encode()}
    )
    page.get_by_text("Preview invoices", exact=True).click()
    page.get_by_text("Confirm import", exact=True).click()
    page.get_by_role("heading", name="Confirmed import").wait_for()
    page.goto(origin + "/bank")
    page.get_by_text("Import bank file", exact=True).wait_for()
    if not page.locator(".bank input[type=file]").count():
        page.get_by_text("Import bank file", exact=True).click()
    source = root / "Twerz-Start/fixtures/bank.csv"
    data = source.read_text(encoding="utf-8-sig") if source.exists() else BANK
    assert data.strip() == BANK.strip()
    page.locator('input[type="file"]').set_input_files(
        {"name": "bank.csv", "mimeType": "text/csv", "buffer": data.encode()}
    )
    page.get_by_text("Preview bank credits", exact=True).click()
    page.get_by_text("₹1,60,000", exact=True).wait_for()
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    page.get_by_text("Link account and import", exact=True).click()
    page.get_by_text("For owner review (2)").wait_for()
    for n in (1, 2):
        page.locator(".credit-list button").filter(has_text=f"DEMO-R{n}").click()
        row = page.locator(".credit-detail")
        row.get_by_text("Review change", exact=True).click()
        row.get_by_text("Verify and approve", exact=True).click()
        row.get_by_text("Approved allocation", exact=True).wait_for()
        page.get_by_text("All credits", exact=True).click()
        page.get_by_text(f"Approved ({n})", exact=True).wait_for()
    page.get_by_text("₹2,20,000", exact=True).wait_for()
    page.get_by_text("₹1,30,000", exact=True).wait_for()
    page.get_by_text("Unmatched (1)", exact=True).wait_for()
    assert page.locator(".credit-list button").first.bounding_box()["width"] >= 300
    page.locator(".credit-list button").filter(has_text="DEMO-R3").click()
    assert page.get_by_label("Verify against invoice").first.input_value() == ""
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    page.screenshot(path=shots / "review.png", full_page=True, animations="disabled")
    page.get_by_text("Bank source · Row 5").click()
    page.get_by_text("unknown", exact=True).wait_for()


def journeys(page: Any, origin: str, root: Path) -> None:
    shots = Path(environ.get("TWERZ_REVIEW_SHOTS", root / "private")) / "phase06"
    shots.mkdir(parents=True, exist_ok=True)

    def fits(width: int) -> None:
        assert page.evaluate("document.documentElement.scrollWidth") <= width

    for width in (360, 390, 1280):
        page.set_viewport_size({"width": width, "height": 800})
        start = monotonic()
        page.goto(origin + "/today")
        action = page.locator("article a.primary").first
        action.wait_for()
        fits(width)
        assert action.bounding_box()["y"] < 730
        page.screenshot(path=shots / f"today-{width}.png", full_page=True)
        page.evaluate("document.body.style.zoom='2'")
        fits(width)
        page.evaluate("document.body.style.zoom='1'")
        for _ in range(12):
            page.keyboard.press("Tab")
            if action.evaluate("a=>document.activeElement===a"):
                break
        assert action.evaluate("a=>a.matches(':focus-visible')")
        page.keyboard.press("Enter")
        page.get_by_role("heading", name="DEMO-240").wait_for()
        elapsed = monotonic() - start
        print(width, round(elapsed, 2))
        assert elapsed < 60
        fits(width)
        page.get_by_role("link", name="Today", exact=True).click()
        page.get_by_text("Buyer history", exact=True).first.click()
        page.get_by_text("Outstanding by invoice").wait_for()
        fits(width)
        page.get_by_text("Manage task").click()
        page.get_by_text("हिंदी").click()
        page.get_by_text("कल तक के लिए रोकें").wait_for()
        summary = page.locator('article summary[lang="hi"]')
        label = summary.inner_text()
        summary.evaluate("(el,text)=>el.innerText=text.repeat(8)", label)
        page.evaluate("document.body.style.zoom='2'")
        fits(width)
        page.evaluate("document.body.style.zoom='1'")
        summary.evaluate("(el,text)=>el.innerText=text", label)
    page.set_viewport_size({"width": 360, "height": 800})
    page.get_by_text("English", exact=True).click()
    page.get_by_label("Internal call note").fill("Reviewed with accounts")
    page.get_by_text("Save note").click()
    page.get_by_text("Reviewed with accounts", exact=False).first.wait_for()
    page.get_by_text("Manage task").click()
    page.get_by_label("Assign to").select_option(index=1)
    page.get_by_text("Assign task").click()
    page.get_by_text("Assigned to", exact=False).first.wait_for()
    page.screenshot(path=shots / "history.png", full_page=True)
    page.get_by_text("Manage task").click()
    page.get_by_text("Snooze until tomorrow").click()
    page.get_by_text("Snoozed until tomorrow", exact=False).first.wait_for()
    page.route("**/api/v1/today", lambda r: r.fulfill(status=503), times=1)
    page.goto(origin + "/today")
    page.get_by_text("Retry").click()
    page.get_by_role("article", name="B", exact=True).wait_for()
    assert page.locator("article").count() == 2
    page.context.set_offline(True)
    page.get_by_text("Offline.", exact=False).wait_for()
    page.context.set_offline(False)
    page.get_by_role("article", name="B", exact=True).wait_for()
    page.route("**/api/v1/today", lambda r: r.fulfill(status=403), times=1)
    page.reload()
    page.get_by_text("Access denied", exact=False).wait_for()


def challan(page: Any, url: str, root: Path) -> None:
    shots = Path(environ.get("TWERZ_REVIEW_SHOTS", root / "private")) / "phase08"
    shots.mkdir(parents=True, exist_ok=True)
    sample = page.context.new_page()
    sample.set_content(
        "<h3>Synthetic challan DC-30</h3><p>Buyer C · DEMO-030</p><i>Signed by Test Receiving</i>"
    )
    proof = sample.locator("body").screenshot()
    sample.close()
    page.goto(url)
    page.get_by_text("Report an issue", exact=True).click()
    page.get_by_text("Open issue and pause reminders").click()
    page.get_by_label("Responsible member").select_option(index=1)
    page.get_by_label("Deadline").fill("2026-12-16")
    page.get_by_text("Save assignment").click()
    page.get_by_label("Buyer reference on proof").fill("C")
    page.get_by_label("Invoice number on proof").fill("DEMO-030")
    page.get_by_label("Document type and number").fill("Signed challan DC-30")
    page.locator('input[type="file"]').set_input_files(
        {"name": "proof.png", "mimeType": "image/png", "buffer": proof}
    )
    page.get_by_text("Scan and attach").click()
    page.get_by_text("Open latest proof").click()
    page.get_by_alt_text("Private document preview").wait_for()
    page.get_by_text("Read scan locally").click()
    page.locator(".issues pre").wait_for(timeout=23000)
    page.get_by_label("Corrected invoice").fill("DEMO-030")
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    page.get_by_label("Confirm matching signed challan").check()
    page.get_by_label("Proof checks").fill("Signature and references checked")
    page.get_by_text("Prepare preview", exact=True).click()
    page.get_by_text("Preview prepared", exact=True).wait_for()
    page.get_by_text("View private proof").click()
    page.get_by_text("View scan reviews").click()
    page.get_by_text("Reviewed scan ·", exact=False).click()
    page.get_by_text("Corrected invoice · DEMO-030").wait_for()
    page.get_by_label("Acknowledged by").fill("Test receiving")
    page.get_by_label("Agreed resolution").fill("Confirmed DC-30")
    page.get_by_label("Acknowledgement date").fill("2026-12-15")
    page.get_by_text("Record acknowledgement", exact=True).click()
    page.get_by_label("Owner resolution").fill("Verified acknowledgement")
    assert not page.get_by_text("Reassign issue").count()
    page.get_by_text("Approve and release this hold").click()
    page.get_by_text("Hold released", exact=True).wait_for()
    page.get_by_text("Evidence timeline", exact=True).wait_for()
    assert page.locator(".issues .record").count() == 6
    assert page.locator(".case-title .money").inner_text() == "₹30,000"
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    page.locator(".issues").screenshot(path=shots / "owner.png")


def payments(page: Any, origin: str, days: list[int], root: Path) -> None:
    shots = Path(environ.get("TWERZ_REVIEW_SHOTS", root / "private")) / "phase07"
    shots.mkdir(parents=True, exist_ok=True)
    data = page.request.get(origin + "/api/v1/today").json()
    urls = {
        x["name"]: origin + "/invoices/" + x["bills"][0]["id"] for x in data["buyers"]
    }

    def review(
        action: str, evidence: str, amount: str = "", txn: str = "", link: bool = False
    ) -> None:
        labels = {
            "promise": "Record promise",
            "claim": "Report payment",
            "receipt": "Verify bank receipt",
            "resolve": "Resolve hold or claim",
            "hold": "Place hold",
            "reverse": "Reverse receipt",
            "prepare": "Prepare receipt",
        }
        page.get_by_role("button", name=labels[action], exact=True).click()
        if amount:
            page.get_by_label("Amount (₹)").fill(amount)
        if action == "promise":
            page.get_by_label("Promise date").fill("2026-12-18")
        if txn:
            page.get_by_label("Bank value date").fill(f"2026-12-{days[0]}")
            page.get_by_label("Bank account reference").fill("Test account")
            page.get_by_label("Bank transaction ID").fill(txn)
            page.get_by_label("Allocate to").fill(amount)
        if link:
            page.get_by_label("Linked evidence").select_option(index=1)
        page.get_by_label("Evidence or reason").fill(evidence)
        page.get_by_text("Review change", exact=True).click()
        assert page.evaluate("document.documentElement.scrollWidth") <= 360

    def save(
        action: str, evidence: str, amount: str = "", txn: str = "", link: bool = False
    ) -> None:
        review(action, evidence, amount, txn, link)
        with page.expect_response("**/api/v1/collections") as result:
            page.get_by_text(
                "Verify and approve" if action == "receipt" else "Confirm change",
                exact=True,
            ).click()
        assert result.value.ok, result.value.text()
        page.locator(".record").filter(has_text=evidence).first.wait_for()

    def balance(value: str) -> None:
        assert page.locator(".case-title .money").inner_text() == value

    challan(page, urls["C"], root)
    page.goto(urls["C"])
    page.locator(".mail summary").click()
    page.get_by_text("I checked today’s bank records", exact=True).click()
    page.locator(".mail .record").get_by_text("bank_check", exact=True).wait_for()
    page.get_by_text("Enable simulated email", exact=True).click()
    page.locator(".mail legend").filter(has_text="enabled").wait_for()
    page.get_by_label("Fictional email").fill("accounts@example.test")
    page.get_by_text("Grant balance permission").click()
    page.locator(".mail .record").get_by_text("grant", exact=True).wait_for()
    page.locator(".mail select[name=mode]").select_option("shadow")
    page.get_by_text("Save schedule", exact=True).click()
    week = page.get_by_label("Seven day preview")
    week.wait_for()
    assert week.locator(".record").count() == 7
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    page.get_by_text("Stop schedule", exact=True).click()
    week.wait_for(state="hidden")
    page.get_by_label("Courtesy line").fill("Pay 500 now")
    page.get_by_text("Preview exact email").click()
    page.locator(".mail [role=alert]").wait_for()
    page.get_by_label("Courtesy line").fill("Hello team")
    page.get_by_label("Email language").select_option("hi")
    page.get_by_text("Preview exact email").click()
    page.locator(".mail .envelope").filter(has_text="कृपया").wait_for()
    page.get_by_text("Approve and queue").click()
    page.get_by_text("Dispatch or reconcile").click()
    page.get_by_text("Local inbox · accepted").wait_for()
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    page.locator(".mail summary").click()
    page.goto(urls["A"])
    save("promise", "Friday A", "100000")
    save("claim", "Screenshot A", "100000")
    balance("₹2,40,000")
    page.goto(urls["B"])
    save("promise", "Friday B", "50000")
    days[0] = 18
    page.goto(urls["A"])
    with page.expect_request("**/api/v1/collections") as posted:
        save("receipt", "Statement A", "100000", "DEMO-R1", True)
    first_receipt = posted.value
    balance("₹1,40,000")
    page.locator(".case-meta").get_by_text("Buyer on hold").wait_for()
    page.locator(".commitment").get_by_text("₹0", exact=True).first.wait_for()
    assert page.locator(".collections .decision-menu").bounding_box()["width"] > 280
    page.screenshot(path=shots / "A.png", full_page=True)
    save("resolve", "Matched A", link=True)
    assert not page.locator(".case-meta").get_by_text("Buyer on hold").count()
    page.goto(urls["B"])
    review("hold", "Stale tab")
    tab = page.context.new_page()
    tab.set_viewport_size({"width": 360, "height": 800})
    tab.goto(urls["B"])
    original = page
    page = tab
    save("receipt", "Statement B", "30000", "DEMO-R2")
    page.close()
    page = original
    page.get_by_text("Confirm change", exact=True).click()
    page.get_by_role("alert").get_by_text("Refresh").click()
    page.locator(".case-title .money").wait_for()
    balance("₹50,000")
    assert not page.get_by_text("Missed on", exact=False).count()
    days[0] = 21
    page.goto(origin + "/imports")
    refreshed = (
        CSV.replace("2026-12-14", "2026-12-21")
        .replace(",240000.00,2026", ",140000.00,2026")
        .replace(",80000.00,2026", ",50000.00,2026")
    )
    page.locator('input[type="file"]').set_input_files(
        {"name": "monday.csv", "mimeType": "text/csv", "buffer": refreshed.encode()}
    )
    page.get_by_text("Preview invoices", exact=True).click()
    page.get_by_text("Confirm import", exact=True).wait_for()
    assert page.get_by_text("Unchanged", exact=True).count() == 3
    page.get_by_text("Confirm import", exact=True).click()
    page.get_by_role("heading", name="Confirmed import").wait_for()
    page.goto(urls["B"])
    page.locator(".commitment").get_by_text("₹20,000", exact=True).first.wait_for()
    balance("₹50,000")
    page.screenshot(path=shots / "B.png", full_page=True)
    save("receipt", "Late B", "20000", "DEMO-LATE")
    balance("₹30,000")
    page.locator(".commitment").get_by_text("₹0", exact=True).first.wait_for()
    page.get_by_text("Missed on", exact=False).filter(
        has_text="₹20,000"
    ).first.wait_for()
    page.goto(origin + "/today")
    page.get_by_text("Manual bank entries").click()
    page.get_by_text("Unmatched bank credits (0)").wait_for()
    page.get_by_label("Bank account reference").fill("Test account")
    page.get_by_label("Bank transaction ID").fill("DEMO-R3")
    page.get_by_label("Credit amount").fill("30000")
    page.get_by_label("Bank value date").fill("2026-12-18")
    page.get_by_label("Source evidence").fill("Unknown origin")
    page.get_by_text("Review unmatched credit", exact=True).click()
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    page.get_by_text("Save unmatched credit", exact=True).click()
    page.get_by_text("Unmatched bank credits (1)").wait_for()
    page.get_by_text("₹30,000 · DEMO-R3", exact=True).wait_for()
    page.goto(urls["C"])
    balance("₹30,000")
    assert not page.locator(".case-meta").get_by_text("Buyer on hold").count()
    page.goto(urls["A"])
    save("reverse", "Bank reversal R1", link=True)
    balance("₹2,40,000")
    page.locator(".case-meta").get_by_text("Buyer on hold").wait_for()
    page.get_by_text("Pending review ₹1,00,000", exact=True).wait_for()
    # The original identity remains consumed even after reversal.
    replay = page.request.post(
        first_receipt.url,
        data=first_receipt.post_data_json,
        headers={
            "origin": origin,
            "x-csrf-token": first_receipt.headers["x-csrf-token"],
        },
    )
    assert replay.ok
    data = page.request.get(origin + "/api/v1/today").json()
    assert data["unmatched"][0]["transaction"] == "DEMO-R3"
    assert (
        next(x for x in data["buyers"] if x["name"] == "A")["task"]["action"]
        == "verify"
    )
    assert {x["name"]: x["amount"] for x in data["buyers"]} == {
        "A": "24000000",
        "B": "3000000",
        "C": "3000000",
    }
    # Independent same-day proof and draft check after both balances are asserted.
    page.goto(urls["C"])
    page.get_by_role("button", name="Record promise").click()
    page.get_by_label("Amount (₹)").fill("10000")
    page.get_by_label("Promise date").fill("2026-12-21")
    page.get_by_label("Evidence or reason").fill("Monday C")
    page.get_by_text("Review change", exact=True).click()
    page.get_by_text("Confirm change", exact=True).click()
    page.locator(".record").filter(has_text="Monday C").wait_for()
    save("prepare", "Prepared C", "10000", "DEMO-C")
    page.goto(urls["B"])
    save("hold", "Unrelated review")
    page.goto(urls["C"])
    page.get_by_text("Load prepared receipt", exact=True).click()
    assert page.get_by_label("Bank transaction ID").input_value() == "DEMO-C"
    page.get_by_label("Evidence or reason").fill("Verified C")
    page.get_by_text("Review change", exact=True).click()
    page.get_by_text("Verify and approve", exact=True).click()
    page.locator(".record").filter(has_text="Verified C").wait_for()
    balance("₹20,000")
    page.locator(".commitment").get_by_text("₹10,000", exact=True).first.wait_for()
    days[0] = 22
    page.get_by_role("button", name="Confirm bank time").click()
    page.get_by_label("Linked evidence").select_option(index=1)
    page.get_by_label("Verified bank time").fill("16:00:00")
    page.get_by_label("Evidence or reason").fill("Timed bank evidence")
    page.get_by_text("Review change", exact=True).click()
    page.get_by_text("Confirm change", exact=True).click()
    page.locator(".record").filter(has_text="Timed bank evidence").wait_for()
    page.locator(".commitment").get_by_text("₹0", exact=True).first.wait_for()
    balance("₹20,000")

    save("hold", "Check delivery")
    page.get_by_text("Report an issue", exact=True).click()
    page.get_by_label("Issue reason").select_option("Quality dispute")
    page.get_by_text("Open issue and pause reminders").click()
    page.get_by_text("Routine reminders paused", exact=False).wait_for()
    page.locator(".collections .notice").filter(has_text="Check delivery").wait_for()

    page.get_by_label("Buyer reply").fill("Friday tak 50 hazaar de denge")
    page.get_by_text("Log reply and pause buyer").click()
    page.get_by_text("Show local suggestions").click()
    page.locator(".reply-review mark").filter(has_text="50 hazaar").wait_for()
    page.get_by_text("Suggested amount · ₹50,000", exact=True).wait_for()
    page.get_by_text("Enter the facts manually.", exact=False).wait_for()
    assert page.get_by_label("Claim or promise").input_value() == ""
    assert page.get_by_label("Promise date").input_value() == ""
    page.get_by_label("Manual review · AI off").check()
    page.get_by_text("Review manually", exact=True).click()
    page.locator(".reply-review select[name=decision]").select_option("Missing invoice")
    page.get_by_label("Confirmation or correction").fill(
        "Manual review confirmed missing invoice"
    )
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    page.get_by_text("Record reviewed decision").click()
    page.get_by_text("Manual review confirmed missing invoice", exact=False).wait_for()
    balance("₹20,000")
