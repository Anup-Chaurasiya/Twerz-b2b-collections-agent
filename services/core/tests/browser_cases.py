"""Run separately after building the case-fixture Vite mode."""

from datetime import UTC, datetime
from pathlib import Path
from threading import Thread
from time import sleep
from uuid import uuid4

import pytest
import uvicorn
from case_fixture import fixture_app, install
from conftest import disposable_db
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine
from test_access import client, first, join
from test_imports import commit, upload

# A second owner workspace changes the sign-in flow to a workspace picker.
isolated_db = pytest.fixture()(disposable_db)


def test_case_browser(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    dist = Path(__file__).resolve().parents[3] / "apps/web/dist-cases"
    install(admin)
    owner = client()
    join(owner, first(admin))
    invoice = commit(owner, upload(owner))["rows"][0]["invoice"]
    path = "/api/v1/invoices/" + invoice
    assert (
        owner.post(
            "/api/v1/collections",
            json={
                "invoice": invoice,
                "action": "claim",
                "amount": "10000000",
                "request_id": str(uuid4()),
                "evidence": "Synthetic private claim",
                "version": owner.get(path).json()["version"],
            },
        ).status_code
        == 200
    )
    origin = "http://localhost:18773"
    monkeypatch.setenv("TWERZ_ORIGIN", origin)
    app = fixture_app(lambda: datetime(2026, 12, 15, 9, tzinfo=UTC))
    app.mount("/assets", StaticFiles(directory=dist / "assets"))

    @app.get("/")
    @app.get("/today")
    def index() -> FileResponse:
        return FileResponse(dist / "index.html")

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=18773, access_log=False)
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
            page.set_default_timeout(7000)
            page.route(
                "**/*",
                lambda route: (
                    route.continue_()
                    if route.request.url.startswith(origin + "/")
                    else route.abort()
                ),
            )
            page.goto(origin + "/?local=1")
            page.get_by_text("Continue", exact=True).click()
            card = page.locator("article.task").filter(has_text="DEMO-240").first
            card.get_by_text("Verify transfer", exact=True).wait_for()
            assert "₹2,40,000" in card.inner_text()
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            page.get_by_text("हिंदी", exact=True).first.click()
            card.get_by_label("आपका निर्णय").wait_for()
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            page.get_by_text("English", exact=True).first.click()
            card.get_by_label("Your decision").select_option("accept")
            card.get_by_text("Record decision", exact=True).click()
            card.get_by_text("DEMO-240 · Accepted", exact=True).wait_for()
            page.reload()
            card.get_by_label("Later outcome").select_option("unresolved")
            card.get_by_text("Record outcome", exact=True).click()
            card.get_by_text("Unresolved", exact=True).wait_for()
            page.set_viewport_size({"width": 1280, "height": 900})
            for number, value, status in (
                ("080", "wait", "Changed"),
                ("030", "dismiss", "Dismissed"),
            ):
                item = (
                    page.locator("article.task").filter(has_text="DEMO-" + number).first
                )
                item.get_by_label("Your decision").select_option(value)
                item.get_by_text("Record decision", exact=True).click()
                item.get_by_text(
                    "DEMO-" + number + " · " + status, exact=True
                ).wait_for()
            assert page.evaluate("document.documentElement.scrollWidth") <= 1280
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
