"""Optional local Chrome check against the built app and a disposable database."""

from datetime import UTC, datetime
from pathlib import Path
from threading import Thread
from time import sleep
from uuid import uuid4

import pytest
import uvicorn
from conftest import disposable_db
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_access import client, first, join

from twerz.api import create_app

# A second owner workspace changes the sign-in flow to a workspace picker.
isolated_db = pytest.fixture()(disposable_db)


def test_tally_browser(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    root = Path(__file__).resolve().parents[3]
    dist = root / "apps/web/dist"
    owner = client()
    bid = join(owner, first(admin))
    origin = "http://localhost:18766"
    monkeypatch.setenv("TWERZ_ORIGIN", origin)
    monkeypatch.setenv("TWERZ_DAILY_XML", "true")
    minutes = [0]
    api = create_app(
        lambda: datetime(2026, 12, 22, 9, minutes[0], tzinfo=UTC),
        test_scanner=lambda _: True,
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
        with playwright.sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 360, "height": 800})
            page.set_default_timeout(6000)
            page.goto(origin + "/?local=1")
            page.get_by_text("Continue", exact=True).click()
            page.get_by_text("No invoices yet", exact=True).wait_for()
            page.goto(origin + "/imports")
            page.locator(".tally summary").filter(has_text="Local test").click()
            create = page.get_by_role("button", name="Create pairing code")
            create.wait_for()
            assert create.is_disabled()
            page.locator(".tally").filter(has_text="Local test").locator(
                "input"
            ).check()
            create.click()
            code = page.locator(".tally code").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            with TestClient(api) as device:
                path = "/api/v1/tally/device"
                payload = {
                    "business": bid,
                    "company": "fixture-a",
                    "request_id": str(uuid4()),
                }
                paired = device.post(
                    path,
                    json={**payload, "action": "pair"},
                    headers={"Authorization": "Bearer " + code},
                )
                assert paired.status_code == 200
                page.get_by_text("Refresh status", exact=True).click()
                page.get_by_text("Device · Online").wait_for()
                preview = page.get_by_role("button", name="Preview snapshot")
                preview.click()
                page.get_by_text("Added 3", exact=True).wait_for()
                page.locator(".snapshot summary").filter(has_text="Buyer B").click()
                page.locator(".snapshot p").filter(has_text="DEMO-080").wait_for()
                assert page.evaluate("document.documentElement.scrollWidth") <= 360
                confirm = page.get_by_role("button", name="Confirm snapshot")
                confirm.click()
                page.get_by_text("Snapshot confirmed.", exact=False).wait_for()
                page.get_by_text(
                    "Last trusted Tally snapshot · 14 Dec", exact=False
                ).wait_for()
                page.get_by_role("button", name="Check every minute").click()
                page.get_by_text("Unchanged 3", exact=True).wait_for()
                assert confirm.count() == 0
                pause = page.get_by_role("button", name="Pause refresh")
                pause.wait_for()
                page.locator(".tally > summary").filter(has_text="Local test").click()
                pause.wait_for(state="detached")
                minutes[0] = 1
                for _ in range(100):
                    with admin.connect() as c:
                        if (
                            c.scalar(
                                text(
                                    "select count(*) from import_actions where bid=:bid and action='preview'"
                                ),
                                {"bid": bid},
                            )
                            == 3
                        ):
                            break
                    sleep(0.05)
                else:
                    pytest.fail("No preview while panel closed")
                page.locator(".tally > summary").filter(has_text="Local test").click()
                pause.click()
                page.get_by_label("Mock snapshot").wait_for()
                page.get_by_label("Mock snapshot").select_option("3")
                preview.click()
                page.locator(".snapshot summary").filter(has_text="Buyer B").click()
                page.get_by_text("Open amounts differ.", exact=False).wait_for()
                confirm.click()
                page.get_by_text("needs reconciliation.", exact=False).wait_for()
                page.get_by_text(
                    "Last trusted Tally snapshot · 14 Dec", exact=False
                ).wait_for()
                page.get_by_role("button", name="Full rescan").click()
                page.locator(".snapshot summary").filter(
                    has_text="Cancelled 1"
                ).wait_for()
                assert page.evaluate("document.documentElement.scrollWidth") <= 360
                page.get_by_text("Change snapshot", exact=True).click()
                page.get_by_label("Mock snapshot").select_option("4")
                preview.click()
                page.get_by_text("Import blocked.", exact=False).wait_for()
                assert confirm.count() == 0
                page.set_viewport_size({"width": 1280, "height": 860})
                assert page.evaluate("document.documentElement.scrollWidth") <= 1280
                page.get_by_text("Revoke device", exact=True).click()
                page.get_by_text("Device · Access revoked").wait_for()
                assert (
                    device.post(
                        path,
                        json={
                            **payload,
                            "action": "contact",
                            "request_id": str(uuid4()),
                        },
                        headers={
                            "Authorization": "Bearer " + paired.json()["credential"]
                        },
                    ).status_code
                    == 403
                )
                from datetime import date
                from uuid import UUID

                from test_daily_xml import DATA, GUID

                from twerz.identity import digest, token
                from twerz.tally_xml import parse

                page.get_by_text("TallyPrime daily sync", exact=True).click()
                daily = page.locator(".tally").filter(has_text="TallyPrime daily sync")
                daily.get_by_label("Company GUID").fill(GUID)
                daily.get_by_label("Company reference used in CSV").fill("Daily")
                daily.get_by_role("checkbox").check()
                daily.get_by_text("Create daily pairing code").click()
                device_id = UUID(daily.locator("code").nth(0).inner_text())
                pairing = daily.locator("code").nth(1).inner_text()
                secret = token()
                path = "/api/v1/daily/device"
                assert (
                    device.post(
                        path,
                        json={
                            "generation": str(device_id),
                            "guid": GUID,
                            "replacement": digest(secret),
                        },
                        headers={"Authorization": "Bearer " + pairing},
                    ).status_code
                    == 200
                )
                upload = parse(
                    DATA, device_id, GUID, date(2026, 4, 1), date(2026, 12, 22)
                )
                assert (
                    device.post(
                        path,
                        json=upload.model_dump(mode="json"),
                        headers={"Authorization": "Bearer " + secret},
                    ).status_code
                    == 200
                )
                daily.get_by_text("Refresh sync status").click()
                daily.get_by_text("Review invoices for", exact=False).click()
                page.get_by_text("Verify invoices", exact=True).wait_for()
                page.get_by_text("Confirm import", exact=True).click()
                page.get_by_text("Confirmed import", exact=True).wait_for()
                page.goto(origin + "/imports")
                page.get_by_text("TallyPrime daily sync", exact=True).click()
                daily.get_by_text("Last trusted books · 22 Dec", exact=False).wait_for()
                daily.get_by_text("Request full rescan").click()
                daily.get_by_text("Full rescan requested", exact=False).wait_for()
                page.set_viewport_size({"width": 360, "height": 800})
                assert page.evaluate("document.documentElement.scrollWidth") <= 360
                daily.get_by_text("Revoke daily sync").click()
                daily.get_by_text("Create daily pairing code").wait_for()
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)
