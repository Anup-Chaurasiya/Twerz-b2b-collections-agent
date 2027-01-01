import hmac
from collections import deque
from datetime import datetime
from time import monotonic
from typing import Any, Literal
from uuid import UUID

import httpx
import jwt
from fastapi import FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError

from twerz import email_login, factors, objects
from twerz.adapters.database import database
from twerz.config import Settings
from twerz.identity import CALLBACK, LEGACY_CALLBACK, authorize, digest, exchange, token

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


class RegistrationReview(BaseModel):
    eligible: bool
    matches: list[UUID]


class Registration(BaseModel):
    confirmed: list[UUID] = []
    request_id: UUID
    company: str = Field(min_length=1, max_length=120)
    language: str = Field(min_length=1, max_length=48)


class Switch(BaseModel):
    business: UUID


class Invite(BaseModel):
    business: UUID
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$", max_length=254)
    role: Literal["operator", "viewer"]
    request_id: UUID


class Business(BaseModel):
    access_status: str = "existing"
    access_until: datetime | None = None
    results_enabled: bool = False
    review_enabled: bool = False
    simulated_mail: bool = False
    tally_fixture: bool | None = None
    daily_xml: bool | None = None
    bid: UUID
    name: str
    role: str


class Profile(BaseModel):
    recovery_reference: str = ""
    recovering: bool = False
    factor: Literal["setup", "passkey", "totp"] | None = None
    signup: bool = False
    email_enabled: bool = False
    migration_enabled: bool = False
    strong: bool = False
    platform: bool = False
    support_email: str = ""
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
    account = c.execute(text("select * from account_info()")).one()
    if account.platform:
        # A pre-0028 invitation may have left a staff session in a workspace.
        # Require a fresh staff login before serving any tenant data.
        if row.selected:
            raise HTTPException(401, "Sign in again")
        return Profile(
            local=False,
            managed=False,
            strong=account.strong,
            platform=True,
            support_email=r.app.state.support_email,
            csrf=csrf,
        )
    terms = {t.business: t for t in c.execute(text("select * from terms_for_member()"))}
    choices = [
        Business(
            **item,
            access_status=terms[item["bid"]].status
            if item["bid"] in terms
            else "existing",
            access_until=terms[item["bid"]].ends if item["bid"] in terms else None,
            results_enabled=objects.allowed(item["bid"]),
            review_enabled=objects.allowed(item["bid"], "REVIEW"),
            simulated_mail=r.app.state.issuer == "local-fixture",
            daily_xml=r.app.state.daily_xml,
            tally_fixture=r.app.state.issuer == "local-fixture",
        )
        for item in c.execute(text("select * from choices()")).mappings()
    ]
    if row.selected:
        if (
            write
            and row.selected in terms
            and terms[row.selected].status in ("expired", "pending")
            and getattr(r.scope.get("route"), "path", "")
            != "/api/v1/results/exports/{package}/ticket"
            and r.url.path
            not in (
                "/api/v1/billing",
                "/api/v1/results/exports",
                "/api/v1/results/exports/download",
                "/api/v1/logout",
                "/api/v1/select",
                "/api/v1/register",
                "/api/v1/register/review",
                "/api/v1/requests",
                "/api/v1/platform/requests",
                "/api/v1/accept",
                "/api/v1/platform/terms",
                "/api/v1/platform/terms/preview",
            )
        ):
            raise HTTPException(403, "Workspace is read-only")
        if not any(b.bid == row.selected for b in choices):
            raise HTTPException(403, "Access denied")
        c.execute(
            text("select set_config('app.bid',:bid,true)"), {"bid": str(row.selected)}
        )
    return Profile(
        local=False,
        managed=False,
        signup=r.app.state.signup,
        strong=account.strong,
        platform=account.platform,
        support_email=r.app.state.support_email,
        csrf=csrf,
        choices=choices,
        selected=row.selected,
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


def begin_primary(
    identity_db: Engine,
    response: Response,
    s: Settings,
    principal: str,
    address: str,
    ticket: str = "",
) -> None:
    if not s.factor_key or not s.issuer or (ticket and not s.migration_enabled):
        raise HTTPException(403, "Unavailable")
    if not s.legacy_proof and principal.startswith("email:"):
        principal = "email:" + digest(address)
    raw = token()
    with identity_db.begin() as c:
        if s.legacy_proof:
            args = {"i": s.issuer, "p": principal, "a": address, "b": digest(raw)}
            if not c.scalar(text("select has_factor(:i,:p)"), args):
                raise HTTPException(403, "Existing security method required")
            c.execute(text("select pending_login(:i,:p,:b,:a)"), args)
        elif not c.scalar(
            text("select direct_primary(:p,:a,:b,:ticket)"),
            {"p": principal, "a": address, "b": digest(raw), "ticket": ticket},
        ):
            raise HTTPException(403, "Account transfer required or unavailable")
    cookie(response, COOKIE, "", 0)
    cookie(response, factors.PENDING, raw, 300)


def routes(app: FastAPI, engine: Engine, s: Settings) -> None:
    app.state.signup = s.public_signup
    app.state.support_email = s.support_email
    identity_db = database(s, identity=True)
    factors.routes(app, identity_db, s)
    email_login.routes(app, identity_db, s)
    app.state.daily_xml = s.daily_xml
    app.state.issuer = "local-fixture" if s.local_identity else s.issuer
    device_attempts: deque[float] = deque()
    callback_path = LEGACY_CALLBACK if s.legacy_proof else CALLBACK

    @app.middleware("http")
    async def protect(r: Request, call_next: Any) -> Response:
        device = r.url.path == "/api/v1/tally/device" and s.env in ("test", "local")
        if r.url.path.startswith("/api/v1/daily"):
            if not s.daily_xml:
                return Response(status_code=404)
            if r.url.path == "/api/v1/daily/device":
                device = True
                size = r.headers.get("content-length", "")
                if (
                    not size.isdecimal()
                    or len(size) > 7
                    or int(size) > 1048576
                    or "transfer-encoding" in r.headers
                ):
                    return Response(status_code=413)
        if r.url.path.startswith("/api/v1/tally") and not s.local_identity:
            return Response(status_code=403)
        if device:
            now = monotonic()
            while device_attempts and device_attempts[0] <= now - 60:
                device_attempts.popleft()
            if len(device_attempts) >= 60:
                return Response(status_code=429)
            device_attempts.append(now)
        if r.url.path.startswith("/api/v1/tally") and r.method == "POST":
            size = r.headers.get("content-length", "")
            if (
                not size.isdecimal()
                or len(size) > 4
                or int(size) > 1024
                or "transfer-encoding" in r.headers
            ):
                return Response(status_code=413)
        if (
            not device
            and r.method not in ("GET", "HEAD")
            and r.headers.get("origin") != s.origin
        ):
            return Response(status_code=403)
        response: Response = await call_next(r)
        if (
            r.url.path
            in ("/api/v1/login", callback_path, "/api/v1/auth/google/migrate")
            and response.status_code in (403, 422, 503)
            and "text/html" in r.headers.get("accept", "")
        ):
            response = RedirectResponse("/login?auth=retry", 303)
            cookie(response, FLOW, "", 0)
        # Only a session probe can retire a stale cookie. A delayed response
        # to a duplicate write must not erase a freshly rotated login.
        if response.status_code == 401 and r.url.path == "/api/v1/session":
            cookie(response, COOKIE, "", 0)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(IntegrityError)
    async def conflict(r: Request, exc: IntegrityError) -> Response:
        return Response(status_code=409)

    @app.get("/api/v1/login")
    def start(method: Literal["google", "verify"] | None = None) -> RedirectResponse:
        return begin()

    @app.post("/api/v1/auth/google/migrate")
    def migrate(ticket: str = Form(min_length=40, max_length=128)) -> RedirectResponse:
        if not s.migration_enabled:
            raise HTTPException(403, "Account transfer disabled")
        return begin(digest(ticket))

    def begin(ticket: str = "") -> RedirectResponse:
        state, nonce, verifier, binding = token(), token(), token(), token()
        url = authorize(s, state, nonce, verifier)
        with identity_db.begin() as c:
            c.execute(
                text("select begin_login(:state,:binding,:v,:n)"),
                {
                    "state": digest(state),
                    "binding": digest(binding),
                    "v": verifier,
                    "n": nonce + "." + ticket,
                },
            )
        response = RedirectResponse(url, 303)
        cookie(response, FLOW, binding, 300)
        return response

    @app.get(callback_path)
    def callback(r: Request, code: str = "", state: str = "") -> RedirectResponse:
        if not state:
            cancelled = RedirectResponse("/?auth=cancelled", 303)
            cookie(cancelled, FLOW, "", 0)
            return cancelled
        with identity_db.begin() as c:
            flow = c.execute(
                text("select * from finish_login(:state,:binding)"),
                {"state": digest(state), "binding": digest(r.cookies.get(FLOW, ""))},
            ).first()
        if not code or "error" in r.query_params:
            cancelled = RedirectResponse("/?auth=cancelled", 303)
            cookie(cancelled, FLOW, "", 0)
            return cancelled
        if not flow:
            raise HTTPException(403, "Start sign-in again")
        try:
            nonce, marker, ticket = flow.nonce.partition(".")
            if not marker or (ticket and not s.migration_enabled):
                raise HTTPException(403, "Restart sign-in")
            identity = exchange(s, code, flow.verifier, nonce)
        except (KeyError, ValueError, TypeError, httpx.HTTPError, jwt.PyJWTError):
            raise HTTPException(403, "Sign-in failed") from None
        response = RedirectResponse("/", 303)
        cookie(response, FLOW, "", 0)
        begin_primary(identity_db, response, s, *identity, ticket=ticket)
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
        pending = r.cookies.get(factors.PENDING)
        if pending and s.factor_key and not r.cookies.get(COOKIE):
            with identity_db.begin() as c:
                row = factors.lookup(c, pending, s.issuer, s.migration_enabled)
                if row:
                    return Profile(
                        local=False,
                        managed=True,
                        signup=s.public_signup,
                        support_email=s.support_email,
                        csrf=digest("factor:" + pending),
                        factor="setup" if row.recovering else row.enrolled or "setup",
                        recovering=row.recovering,
                        recovery_reference=digest(row.binding)[:24]
                        if row.enrolled
                        and row.issuer == s.issuer
                        and not s.legacy_proof
                        and not row.recovering
                        else "",
                    )
        if not r.cookies.get(COOKIE):
            return Profile(
                local=s.local_identity,
                managed=bool(s.issuer),
                email_enabled=s.email_enabled,
                migration_enabled=s.migration_enabled,
                signup=s.public_signup,
                support_email=s.support_email,
            )
        with engine.begin() as c:
            return session(c, r, False)

    @app.post("/api/v1/register/review")
    def review_registration(r: Request, body: Registration) -> RegistrationReview:
        with engine.begin() as c:
            p = session(c, r)
            if not s.public_signup or not p.strong or p.platform:
                raise HTTPException(403, "Verify owner access")
            row = (
                c.execute(
                    text("select * from registration_review(:company)"),
                    {"company": body.company.strip()},
                )
                .mappings()
                .one()
            )
            return RegistrationReview(**row)

    @app.post("/api/v1/register")
    def register(r: Request, response: Response, body: Registration) -> None:
        if not s.public_signup:
            raise HTTPException(403, "Registration disabled")
        with engine.begin() as c:
            p = session(c, r)
            if not p.strong or p.platform:
                raise HTTPException(403, "Verify with a passkey or authenticator first")
            bid = c.scalar(
                text(
                    "select register_reviewed(:request_id,:company,:language,cast(:confirmed as uuid[]))"
                ),
                {
                    **body.model_dump(),
                    "company": body.company.strip(),
                    "language": body.language.strip(),
                },
            )
            if not bid:
                raise HTTPException(409, "Check business details")
            rotate(c, response, bid)

    @app.post("/api/v1/logout")
    def logout(r: Request, response: Response) -> None:
        with engine.begin() as c:
            session(c, r)
            c.execute(text("select end_session()"))
        cookie(response, COOKIE, "", 0)

    @app.post("/api/v1/accept")
    def accept(r: Request, response: Response, body: Join) -> None:
        with engine.begin() as c:
            if session(c, r).platform:
                raise HTTPException(403, "Use a customer account")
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
            if c.scalar(
                text(
                    "select exists(select from terms_for_member() where business=:b and status in ('pending','expired'))"
                ),
                {"b": bid},
            ):
                raise HTTPException(403, "Workspace is read-only")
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
