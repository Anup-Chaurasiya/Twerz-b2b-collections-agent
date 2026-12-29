"""Temporary, loopback-only signup rehearsal using the browser test fixtures."""

from contextlib import contextmanager
from pathlib import Path
from threading import Timer

import pytest
import uvicorn
from browser_security import managed_app
from conftest import disposable_db
from fastapi import Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from twerz.config import Settings

PORT = 5175
ORIGIN = f"http://localhost:{PORT}"


def preview(patch):
    app, _ = managed_app(patch, ORIGIN)
    settings = Settings()
    if settings.env != "test" or not settings.db_name.startswith("twerz_test_"):
        raise RuntimeError("Disposable database required")
    inbox = []

    def deliver(settings, address, code):
        if address != "owner@example.test":
            raise ValueError("Use the synthetic address")
        inbox[:] = [code]

    patch.setattr("twerz.email_login.deliver", deliver)
    index = (Path(__file__).parent / "dist/index.html").read_text(encoding="utf8")
    banner = (
        '<aside style="text-align:center;background:#fff2bf;padding:8px">'
        "Temporary preview · Simulated Google and email · Use owner@example.test · "
        '<a href="/inbox" target="_blank" rel="noopener">Open test inbox</a></aside>'
    )

    @app.middleware("http")
    async def preview_pages(request: Request, call_next):
        headers = {"Cache-Control": "no-store", "X-Frame-Options": "DENY"}
        if request.url.path == "/inbox":
            return PlainTextResponse(
                "Preview only · owner@example.test · "
                + (inbox[-1] if inbox else "Request a code first.")
                + " · Refresh after requesting a new code.",
                headers=headers,
            )
        if request.url.path in ("/", "/login", "/signup") and request.method == "GET":
            return HTMLResponse(
                index.replace("<body>", "<body>" + banner), headers=headers
            )
        return await call_next(request)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost"])
    return app


if __name__ == "__main__":
    with contextmanager(disposable_db)(), pytest.MonkeyPatch.context() as patch:
        server = uvicorn.Server(
            uvicorn.Config(
                preview(patch), host="127.0.0.1", port=PORT, access_log=False
            )
        )
        timer = Timer(7200, setattr, args=(server, "should_exit", True))
        timer.daemon = True
        timer.start()
        server.run()
