"""Second factors. No application session exists during enrollment or verification."""

import json
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

import pyotp
import segno
import webauthn as wa
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine, Row, text
from webauthn.helpers import bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from twerz.config import Settings
from twerz.identity import digest

PENDING = "__Host-factor"
UV = UserVerificationRequirement.REQUIRED


class Proof(BaseModel):
    action: Literal["totp", "passkey", "confirm", "cancel"]
    code: str = Field(default="", max_length=6)
    credential: dict[str, Any] | None = None


class Step(BaseModel):
    action: Literal["create", "get", "code", "done"]
    options: dict[str, Any] | None = None
    secret: str = ""
    qr: str = ""


def lookup(
    c: Connection, raw: str, issuer: str, migration: bool = False
) -> Row[Any] | None:
    c.execute(text("select set_config('app.binding',:b,true)"), {"b": digest(raw)})
    return c.execute(
        text("""
        with locked as materialized (
          select * from login_factors
          where (issuer=:i or (:migration and bound_transfer(:b))) and binding=:b
            and expires>clock_timestamp() for update
        )
        select *, blocked_until>clock_timestamp() as blocked,
          case when enrolled is not null then recovery_approved(false) else false end as recovering
          from locked
    """),
        {"i": issuer, "b": digest(raw), "migration": migration},
    ).first()


def prepare(row: Row[Any], method: str, rp: str) -> tuple[Step, dict[str, str]]:
    pending = {"method": method, "recovery": str(row.recovering)}
    enrolled = row.enrolled and not row.recovering
    if method == "totp":
        if enrolled:
            return Step(action="code"), pending
        secret = pyotp.random_base32()
        uri = pyotp.TOTP(secret).provisioning_uri(row.address, issuer_name="Twerz")
        pending["seed"] = secret
        return Step(
            action="code", secret=secret, qr=segno.make_qr(uri).png_data_uri(scale=5)
        ), pending
    if not enrolled:
        creation = wa.generate_registration_options(
            rp_id=rp,
            rp_name="Twerz",
            user_id=row.handle.bytes,
            user_name=row.address,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                require_resident_key=True,
                user_verification=UV,
            ),
        )
        pending["challenge"] = bytes_to_base64url(creation.challenge)
        return Step(
            action="create", options=json.loads(wa.options_to_json(creation))
        ), pending
    return assertion(row.credential, pending, rp)


def assertion(
    credential: str, pending: dict[str, str], rp: str
) -> tuple[Step, dict[str, str]]:
    options = wa.generate_authentication_options(
        rp_id=rp,
        user_verification=UV,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=wa.base64url_to_bytes(credential))
        ],
    )
    pending["challenge"] = bytes_to_base64url(options.challenge)
    return Step(action="get", options=json.loads(wa.options_to_json(options))), pending


def verify(
    row: Row[Any], body: Proof, box: Fernet, rp: str, origin: str
) -> tuple[Step, dict[str, str]] | tuple[str, str | None, int]:
    pending = json.loads(box.decrypt(row.pending, ttl=300))
    if (
        pending["handle"] != str(row.handle)
        or pending["binding"] != row.binding
        or pending.get("recovery", "False") != str(row.recovering)
    ):
        raise ValueError()
    enrolled = row.enrolled and not row.recovering
    if pending["method"] == "totp":
        seed = box.decrypt(row.material).decode() if enrolled else pending["seed"]
        totp = pyotp.TOTP(seed)
        now = datetime.now(UTC)
        counter = totp.timecode(now)
        if (enrolled and counter <= row.counter) or not totp.verify(
            body.code, for_time=now
        ):
            raise ValueError()
        return box.encrypt(seed.encode()).decode(), None, counter
    challenge = wa.base64url_to_bytes(pending["challenge"])
    if not body.credential:
        raise ValueError()
    if not enrolled and "public" not in pending:
        registration = wa.verify_registration_response(
            credential=body.credential,
            expected_challenge=challenge,
            expected_rp_id=rp,
            expected_origin=origin,
            require_user_verification=True,
        )
        pending.update(
            public=bytes_to_base64url(registration.credential_public_key),
            credential=bytes_to_base64url(registration.credential_id),
            counter=str(registration.sign_count),
        )
        # Prove possession before committing a new credential.
        return assertion(pending["credential"], pending, rp)
    credential = row.credential if enrolled else pending["credential"]
    public = row.material if enrolled else pending["public"]
    result = wa.verify_authentication_response(
        credential=body.credential,
        expected_challenge=challenge,
        expected_rp_id=rp,
        expected_origin=origin,
        require_user_verification=True,
        credential_public_key=wa.base64url_to_bytes(public),
        credential_current_sign_count=row.counter
        if enrolled
        else int(pending["counter"]),
    )
    handle = body.credential["response"].get("userHandle")
    if bytes_to_base64url(result.credential_id) != credential or (
        handle and wa.base64url_to_bytes(handle) != row.handle.bytes
    ):
        raise ValueError()
    return public, credential, result.new_sign_count


def routes(app: FastAPI, db: Engine, settings: Settings) -> None:
    from twerz.access import COOKIE, cookie, login

    @app.post("/api/v1/security")
    def security(r: Request, response: Response, body: Proof) -> Step:
        raw = r.cookies.get(PENDING, "")
        if not raw and not r.cookies.get(COOKIE):
            raise HTTPException(401, "Start sign-in again")
        if (
            not raw
            or not settings.factor_key
            or r.headers.get("x-csrf-token") != digest("factor:" + raw)
        ):
            raise HTTPException(403, "Start sign-in again")
        box = Fernet(settings.factor_key.get_secret_value())
        rp = urlsplit(settings.origin).hostname or ""
        with db.begin() as c:
            row = lookup(c, raw, settings.issuer, settings.migration_enabled)
            if row is None or (settings.legacy_proof and not row.enrolled):
                raise HTTPException(401, "Start sign-in again")

            def record(event: str) -> None:
                c.execute(
                    text("select factor_event(:b,:e)"), {"b": row.binding, "e": event}
                )

            if body.action == "cancel":
                record("cancelled")
                cookie(response, PENDING, "", 0)
                return Step(action="done")
            if row.blocked:
                raise HTTPException(429, "Try again in 15 minutes")
            result: tuple[Step, dict[str, str]] | tuple[str, str | None, int]
            if body.action != "confirm":
                if row.enrolled and not row.recovering and body.action != row.enrolled:
                    raise HTTPException(403, "Use your enrolled method")
                result = prepare(row, body.action, rp)
            else:
                try:
                    result = verify(row, body, box, rp, settings.origin)
                except Exception:  # noqa: BLE001 - isolate third-party credential parsers
                    # Untrusted CBOR, signatures and codes must never enter logs.
                    c.execute(
                        text("""
                      update login_factors set pending=case when :retry then pending end,
                        failures=case when failures>=4 then 0 else failures+1 end,
                        blocked_until=case when failures>=4 then clock_timestamp()+interval '15 minutes' end
                      where binding=:b"""),
                        {
                            "b": row.binding,
                            "retry": bool(body.code) and not body.credential,
                        },
                    )
                    record("failed")
                    response.status_code = 403
                    return Step(action="done")
            if len(result) == 2:
                step, pending = result
                pending.update(handle=str(row.handle), binding=row.binding)
                c.execute(
                    text("update login_factors set pending=:p where binding=:b"),
                    {
                        "p": box.encrypt(json.dumps(pending).encode()).decode(),
                        "b": row.binding,
                    },
                )
                return step
            material, credential, counter = result
            if row.recovering and not c.scalar(text("select recovery_approved(true)")):
                raise HTTPException(403, "Recovery expired or unavailable")
            c.execute(
                text("""
              update login_factors set enrolled=:method,material=:m,credential=:id,
                counter=:n,failures=0,blocked_until=null where binding=:b
            """),
                {
                    "method": "passkey" if credential else "totp",
                    "m": material,
                    "id": credential,
                    "n": counter,
                    "b": row.binding,
                },
            )
            principal = row.principal
            if row.issuer != settings.issuer:
                principal = c.scalar(
                    text("select finish_transfer(:b)"), {"b": row.binding}
                )
                if not principal:
                    raise HTTPException(403, "Transfer expired or unavailable")
            record("verified" if row.enrolled and not row.recovering else "enrolled")
            login(c, response, settings.issuer, principal, row.address, True)
            cookie(response, PENDING, "", 0)
            return Step(action="done")
