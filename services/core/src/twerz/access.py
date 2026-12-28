import hmac
from typing import Any, Literal
from uuid import UUID

import httpx
import jwt
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError

from twerz import objects
from twerz.adapters.database import database
from twerz.config import Settings
from twerz.identity import authorize, digest, exchange, token

COOKIE = "__Host-vg"
FLOW = "__Host-flow"
RIGHTS = {
    "viewer": {"read"},
    "operator": {"read", "prepare", "import", "flag"},
    "owner": {
        "read",
        "prepare",
        "import",
        "flag",
        "cash",
        "reverse",
        "export",
        "invite",
        "contact_policy",
        "escalate",
    },
}


def allowed(role: str, action: str) -> bool:
    return action in RIGHTS.get(role, set())


class Join(BaseModel):
    code: str = Field(min_length=32, max_length=128)
    company: str = Field(default="", max_length=120)
    language: str = Field(default="", max_length=48)


class Switch(BaseModel):
    business: UUID


class Invite(BaseModel):
    business: UUID
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$", max_length=254)
    role: Literal["operator", "viewer"]
    request_id: UUID


class Business(BaseModel):
    results_enabled: bool = False
    review_enabled: bool = False
    simulated_mail: bool = False
    bid: UUID
    name: str
    role: str


class Profile(BaseModel):
    local: bool
    managed: bool
    csrf: str = ""
    selected: UUID | None = None
    choices: list[Business] = []


def cookie(response: Response, key: str, value: str, seconds: int) -> None:
    response.set_cookie(
        key,
        value,
        max_age=seconds,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/",
    )


def context(c: Connection, sid: str) -> None:
    c.execute(text("select set_config('app.sid',:sid,true)"), {"sid": sid})


def session(c: Connection, r: Request, write: bool = True) -> Profile:
    raw = r.cookies.get(COOKIE, "")
    context(c, digest(raw))
    row = c.execute(
        text("select * from lock_session(:issuer)"),
        {"issuer": r.app.state.issuer},
    ).first()
    if not raw or row is None:
        raise HTTPException(401, "Sign in again")
    csrf = digest("csrf:" + raw)
    if write and r.headers.get("x-csrf-token") != csrf:
        raise HTTPException(403, "Refresh before continuing")
    choices = [
        Business(
            **item,
            results_enabled=objects.allowed(item["bid"]),
            review_enabled=objects.allowed(item["bid"], "REVIEW"),
            simulated_mail=not r.app.state.deployed,
        )
        for item in c.execute(text("select * from choices()")).mappings()
    ]
    if row.selected:
        if not any(b.bid == row.selected for b in choices):
            raise HTTPException(403, "Access denied")
        c.execute(
            text("select set_config('app.bid',:bid,true)"), {"bid": str(row.selected)}
        )
    return Profile(
        local=False, managed=False, csrf=csrf, choices=choices, selected=row.selected
    )


def rotate(c: Connection, response: Response, bid: UUID) -> None:
    raw = token()
    if not c.scalar(
        text("select move_session(:bid,:sid)"), {"bid": bid, "sid": digest(raw)}
    ):
        raise HTTPException(403, "Access denied")
    cookie(response, COOKIE, raw, 28800)


def login(
    c: Connection, response: Response, issuer: str, sub: str, email: str, mfa: bool
) -> None:
    raw = token()
    c.execute(
        text("select start_session(:sid,:i,:s,:e,:m)"),
        {"i": issuer, "s": sub, "e": email, "m": mfa, "sid": digest(raw)},
    )
    cookie(response, COOKIE, raw, 28800)


def routes(app: FastAPI, engine: Engine, s: Settings) -> None:
    identity_db = database(s, identity=True)
    app.state.issuer = "local-fixture" if s.local_identity else s.issuer

    @app.middleware("http")
    async def protect(r: Request, call_next: Any) -> Response:
        if r.method not in ("GET", "HEAD") and r.headers.get("origin") != s.origin:
            return Response(status_code=403)
        response: Response = await call_next(r)
        if response.status_code == 401:
            cookie(response, COOKIE, "", 0)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(IntegrityError)
    async def conflict(r: Request, exc: IntegrityError) -> Response:
        return Response(status_code=409)

    @app.get("/api/v1/login")
    def start() -> RedirectResponse:
        state, nonce, verifier, binding = token(), token(), token(), token()
        try:
            url = authorize(s, state, nonce, verifier)
        except HTTPException:
            raise
        except (KeyError, ValueError, TypeError, httpx.HTTPError, jwt.PyJWTError):
            raise HTTPException(503, "Identity service unavailable") from None
        with identity_db.begin() as c:
            c.execute(
                text("select begin_login(:state,:binding,:v,:n)"),
                {
                    "state": digest(state),
                    "binding": digest(binding),
                    "v": verifier,
                    "n": nonce,
                },
            )
        response = RedirectResponse(url, 303)
        cookie(response, FLOW, binding, 300)
        return response

    @app.get("/api/v1/callback")
    def callback(r: Request, code: str, state: str) -> RedirectResponse:
        with identity_db.begin() as c:
            flow = c.execute(
                text("select * from finish_login(:state,:binding)"),
                {"state": digest(state), "binding": digest(r.cookies.get(FLOW, ""))},
            ).first()
        if not flow:
            raise HTTPException(403, "Start sign-in again")
        try:
            identity = exchange(s, code, flow.verifier, flow.nonce)
        except (KeyError, ValueError, TypeError, httpx.HTTPError, jwt.PyJWTError):
            raise HTTPException(403, "Sign-in failed") from None
        response = RedirectResponse("/", 303)
        cookie(response, FLOW, "", 0)
        with identity_db.begin() as c:
            login(c, response, s.issuer, *identity)
        return response

    if s.local_identity:

        @app.post("/api/v1/local", include_in_schema=False)
        def local(
            response: Response, person: Literal["owner", "accounts", "viewer"]
        ) -> None:
            with identity_db.begin() as c:
                login(
                    c, response, "local-fixture", person, person + "@example.test", True
                )

    @app.get("/api/v1/session")
    def profile(r: Request) -> Profile:
        if not r.cookies.get(COOKIE):
            return Profile(local=s.local_identity, managed=bool(s.issuer))
        with engine.begin() as c:
            return session(c, r, False)

    @app.post("/api/v1/logout")
    def logout(r: Request, response: Response) -> None:
        with engine.begin() as c:
            session(c, r)
            c.execute(text("select end_session()"))
        cookie(response, COOKIE, "", 0)

    @app.post("/api/v1/accept")
    def accept(r: Request, response: Response, body: Join) -> None:
        with engine.begin() as c:
            session(c, r)
            bid = c.scalar(
                text("select redeem(:code,:company,:lang)"),
                {
                    "code": digest(body.code),
                    "company": body.company.strip(),
                    "lang": body.language.strip(),
                },
            )
            if not bid:
                raise HTTPException(403, "Check invitation and identity")
            rotate(c, response, bid)

    @app.post("/api/v1/select")
    def select(r: Request, response: Response, body: Switch) -> None:
        with engine.begin() as c:
            p = session(c, r)
            if not any(b.bid == body.business for b in p.choices):
                raise HTTPException(403, "Access denied")
            rotate(c, response, body.business)

    @app.post("/api/v1/invite")
    def invite(r: Request, body: Invite) -> dict[str, str]:
        with engine.begin() as c:
            p = session(c, r)
            if not any(
                b.bid == p.selected and allowed(b.role, "invite") for b in p.choices
            ):
                raise HTTPException(403, "Access denied")
            if body.business != p.selected:
                raise HTTPException(409, "Business changed. Refresh and start again.")
            # Retry within this session without keeping the plaintext code in storage.
            message = f"team-invitation:{p.selected}:{body.request_id}".encode()
            code = hmac.digest(r.cookies[COOKIE].encode(), message, "sha256").hex()
            issued = c.scalar(
                text("select issue_team(:business,:email,:role,:request_id,:token)"),
                {
                    **body.model_dump(),
                    "token": digest(code),
                    "email": body.email.lower(),
                },
            )
            if not issued:
                raise HTTPException(409, "Invitation request changed or expired")
            return {"code": code}
