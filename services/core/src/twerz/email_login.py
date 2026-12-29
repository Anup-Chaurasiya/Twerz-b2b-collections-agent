"""Browser-bound primary email verification. A local factor is still required."""

import hmac
import re
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Engine, text

from twerz.config import Settings
from twerz.identity import digest, token

DEVICE = "__Host-vg-email-device"
CHALLENGE = "__Host-vg-email"
EMAIL = r"^[a-zA-Z0-9_+'%-]+(\.[a-zA-Z0-9_+'%-]+)*@[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)+$"


class EmailStart(BaseModel):
    email: str = Field(max_length=254, pattern=EMAIL)


class EmailVerify(BaseModel):
    code: str = Field(pattern=r"^[0-9]{6}$", max_length=6)
    ticket: str = Field(default="", max_length=128)


class Sender(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TWERZ_SMTP_", hide_input_in_errors=True
    )
    host: str = Field(min_length=1)
    port: int = Field(default=465, gt=0, le=65535)
    username: str = Field(min_length=1)
    password: SecretStr = Field(min_length=1)
    sender: str = Field(pattern=EMAIL, max_length=254)


def sign_in_message(sender: str, address: str, code: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = address
    message["Subject"] = "Twerz sign-in code"
    message.set_content(
        f"Enter {code} in Twerz within five minutes. Never share this code. "
        "If you did not request it, ignore this email."
    )
    message.add_alternative(
        '<div style="max-width:420px;margin:auto;padding:24px;color:#102b27;font:16px/1.5 Arial,sans-serif">'
        '<img src="cid:twerz-mark" width="106" height="44" alt="Twerz">'
        "<h2>Your sign-in code</h2>"
        f'<p style="font-size:30px;letter-spacing:5px;font-weight:bold;color:#006653">{code}</p>'
        "<p>Enter this code in the tab where you requested it within five minutes.</p>"
        "<p>Never share this code. If you didn’t request it, ignore this email.</p></div>",
        subtype="html",
    )
    html = message.get_body(preferencelist=("html",))
    if not isinstance(html, EmailMessage):
        raise TypeError("Missing HTML email body")
    html.add_related(
        Path(__file__).with_name("wordmark.png").read_bytes(),
        maintype="image",
        subtype="png",
        cid="<twerz-mark>",
        disposition="inline",
    )
    return message


def deliver(s: Settings, address: str, code: str) -> None:
    if s.env == "test" or not s.email_enabled:
        raise RuntimeError("No test sender installed")
    sender = Sender()
    message = sign_in_message(sender.sender, address, code)
    with smtplib.SMTP_SSL(
        sender.host, sender.port, timeout=8, context=ssl.create_default_context()
    ) as smtp:
        smtp.login(sender.username, sender.password.get_secret_value())
        smtp.send_message(message)


def tag(key: bytes, value: str) -> str:
    return hmac.new(key, value.encode(), "sha256").hexdigest()


def routes(app: FastAPI, identity_db: Engine, s: Settings) -> None:
    from twerz.access import begin_primary, cookie

    if s.email_enabled and s.env in ("staging", "production"):
        Sender()  # Fail startup before advertising an unconfigured sender.

    def keys() -> tuple[Fernet, bytes]:
        if not s.email_enabled or not s.factor_key or s.local_identity or not s.issuer:
            raise HTTPException(403, "Email sign-in unavailable")
        key = s.factor_key.get_secret_value().encode()
        context = f"email-login-v1:{s.issuer}:{s.origin}".encode()
        return Fernet(key), hmac.digest(key, context, "sha256")

    @app.post("/api/v1/email/start", status_code=204)
    def start(body: EmailStart, request: Request, response: Response) -> None:
        box, key = keys()
        address = body.email.lower()
        browser = request.cookies.get(DEVICE, "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", browser):
            browser = token()
        network = request.client.host if request.client else "unknown"
        code = f"{secrets.randbelow(1_000_000):06d}"
        challenge = box.encrypt(("email-login:" + address).encode()).decode()

        with identity_db.begin() as c:
            allowed = c.scalar(
                text("select issue_email_code(:b,:m,:d,:n,:p)"),
                {
                    "b": tag(key, "binding:" + browser + challenge),
                    "m": tag(key, "mailbox:" + address),
                    "d": tag(key, "device:" + browser),
                    "n": tag(key, "network:" + network),
                    "p": tag(key, "proof:" + challenge + code),
                },
            )
        if not allowed:
            raise HTTPException(429, "Please wait before requesting another code")
        # No network I/O while holding database locks. A failed send issues no cookie.
        try:
            deliver(s, address, code)
        except (OSError, ValueError, RuntimeError, smtplib.SMTPException):
            raise HTTPException(503, "Email sign-in unavailable") from None
        cookie(response, DEVICE, browser, 3600)
        cookie(response, CHALLENGE, challenge, 300)

    @app.post("/api/v1/email/verify", status_code=204)
    def verify(body: EmailVerify, request: Request, response: Response) -> None:
        box, key = keys()
        browser = request.cookies.get(DEVICE, "")
        challenge = request.cookies.get(CHALLENGE, "")
        denied = HTTPException(403, "Invalid or expired code")
        if body.ticket and not s.migration_enabled:
            raise denied
        try:
            payload = box.decrypt(challenge, ttl=300).decode()
        except (InvalidToken, ValueError):
            raise denied from None
        if not payload.startswith("email-login:") or not browser:
            raise denied
        address = payload.removeprefix("email-login:")
        with identity_db.begin() as c:
            accepted = c.scalar(
                text("select redeem_email_code(:b,:p)"),
                {
                    "b": tag(key, "binding:" + browser + challenge),
                    "p": tag(key, "proof:" + challenge + body.code),
                },
            )
        if not accepted:
            raise denied
        cookie(response, CHALLENGE, "", 0)
        begin_primary(
            identity_db,
            response,
            s,
            "email:" + address,
            address,
            ticket=digest(body.ticket) if body.ticket else "",
        )
