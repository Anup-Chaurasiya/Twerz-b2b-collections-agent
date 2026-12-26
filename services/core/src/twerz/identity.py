"""Server-side authorization code flow. No provider I/O in a DB transaction."""

import base64
import hashlib
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException

from twerz.config import Settings


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def token() -> str:
    return secrets.token_urlsafe(32)


def metadata(s: Settings) -> dict[str, Any]:
    if not s.issuer:
        raise HTTPException(403, "Sign-in is disabled")
    data: dict[str, Any] = (
        httpx.get(s.issuer.rstrip("/") + "/.well-known/openid-configuration", timeout=5)
        .raise_for_status()
        .json()
    )
    if data["issuer"] != s.issuer or not all(
        str(data[k]).startswith("https://")
        for k in ("authorization_endpoint", "token_endpoint", "jwks_uri")
    ):
        raise ValueError()
    return data


def authorize(s: Settings, state: str, nonce: str, verifier: str) -> str:
    challenge = (
        base64.urlsafe_b64encode(bytes.fromhex(digest(verifier))).decode().rstrip("=")
    )
    return (
        str(metadata(s)["authorization_endpoint"])
        + "?"
        + urlencode(
            {
                "response_type": "code",
                "scope": "openid email",
                "client_id": s.client_id,
                "redirect_uri": s.origin + "/api/v1/callback",
                "state": state,
                "nonce": nonce,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
    )


def claims(
    s: Settings, encoded: str, key: jwt.PyJWK, nonce: str
) -> tuple[str, str, bool]:
    data = jwt.decode(
        encoded,
        key,
        algorithms=["RS256"],
        audience=s.client_id,
        issuer=s.issuer,
        options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce", "email"]},
    )
    if (
        data["nonce"] != nonce
        or data.get("email_verified") is not True
        or data.get("azp", s.client_id) != s.client_id
        or data["aud"] not in (s.client_id, [s.client_id])
        or not data["sub"]
        or not isinstance(data["email"], str)
        or not data["email"].strip()
    ):
        raise ValueError()
    amr = data.get("amr")
    return (
        data["sub"],
        data["email"].strip().lower(),
        isinstance(amr, list) and "mfa" in amr,
    )


def exchange(
    s: Settings, code: str, verifier: str, nonce: str
) -> tuple[str, str, bool]:
    config = metadata(s)
    encoded = (
        httpx.post(
            config["token_endpoint"],
            auth=(s.client_id, s.client_secret.get_secret_value()),
            data={
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": s.origin + "/api/v1/callback",
            },
            timeout=5,
        )
        .raise_for_status()
        .json()["id_token"]
    )
    key = jwt.PyJWKClient(config["jwks_uri"], timeout=5).get_signing_key_from_jwt(
        encoded
    )
    return claims(s, encoded, key, nonce)
