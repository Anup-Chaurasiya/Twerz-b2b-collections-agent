"""Local numeric observations. Never accept request fields or exception strings."""

import json
from contextvars import ContextVar
from time import perf_counter
from typing import Literal
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from twerz.wakeup import notify

trace = ContextVar("trace", default="")


def emit(
    event: Literal["api", "today", "queue", "model", "suppression"], **values: float
) -> None:
    print(
        json.dumps({"event": event, "trace": trace.get() or uuid4().hex, **values}),
        flush=True,
    )


class Observe:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = trace.set(uuid4().hex)
        start = perf_counter()
        status = 500

        async def observe(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, observe)
        finally:
            if scope["path"].startswith("/api/v1/") and 200 <= status < 400:
                notify()
            emit(
                "api",
                status=status,
                failed_access=int(status in (401, 403)),
                today=int(scope["path"] == "/api/v1/today"),
                ms=round(1000 * (perf_counter() - start), 2),
            )
            trace.reset(token)
