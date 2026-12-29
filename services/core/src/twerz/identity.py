"""Server-side authorization code flow. No provider I/O in a DB transaction."""

import base64
import hashlib
import secrets
from functools import lru_cache
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException

from twerz.config import Settings


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def token() -> str:
    return secrets.token_urlsafe(32)


CALLBACK = "/api/v1/auth/google/callback"
LEGACY_CALLBACK = "/api/v1/callback"
GOOGLE = "https://accounts.google.com"


@lru_cache(maxsize=1)
def signing_keys() -> jwt.PyJWKClient:
    return jwt.PyJWKClient("https://www.googleapis.com/oauth2/v3/certs", timeout=5)


def authorize(s: Settings, state: str, nonce: str, verifier: str) -> str:
    if (s.issuer != GOOGLE and not s.legacy_proof) or not s.factor_key:
        raise HTTPException(403, "Sign-in is disabled")
    challenge = (
        base64.urlsafe_b64encode(bytes.fromhex(digest(verifier))).decode().rstrip("=")
    )
    return (
        s.issuer + "authorize?" if s.legacy_proof else GOOGLE + "/o/oauth2/v2/auth?"
    ) + urlencode(
        {
            "response_type": "code",
            "scope": "openid email",
            "prompt": "login" if s.legacy_proof else "select_account",
            "client_id": s.client_id,
            "redirect_uri": s.origin
            + (LEGACY_CALLBACK if s.legacy_proof else CALLBACK),
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )


def claims(s: Settings, encoded: str, key: jwt.PyJWK, nonce: str) -> tuple[str, str]:
    data = jwt.decode(
        encoded,
        key,
        algorithms=["RS256"],
        audience=s.client_id,
        issuer=s.issuer if s.legacy_proof else [GOOGLE, "accounts.google.com"],
        options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce", "email"]},
    )
    if (
        data["nonce"] != nonce
        or data.get("email_verified") is not True
        or data.get("azp", s.client_id) != s.client_id
        or data["aud"] not in (s.client_id, [s.client_id])
        or not isinstance(data["sub"], str)
        or not data["sub"].strip()
        or (not s.legacy_proof and ":" in data["sub"])
        or len(data["sub"]) > 255
        or not isinstance(data["email"], str)
        or data["email"].count("@") != 1
        or not data["email"].split("@")[0]
        or len(data["email"]) > 254
        or any(ch.isspace() for ch in data["email"])
        or not (
            s.legacy_proof
            or data["email"].lower().endswith("@gmail.com")
            or (isinstance(data.get("hd"), str) and data["hd"].strip())
        )
    ):
        raise ValueError()
    return data["sub"], data["email"].lower()


def exchange(s: Settings, code: str, verifier: str, nonce: str) -> tuple[str, str]:
    if s.legacy_proof and s.factor_key:
        encoded = (
            httpx.post(
                s.issuer + "oauth/token",
                auth=(s.client_id, s.client_secret.get_secret_value()),
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "code_verifier": verifier,
                    "redirect_uri": s.origin + LEGACY_CALLBACK,
                },
                timeout=5,
            )
            .raise_for_status()
            .json()["id_token"]
        )
        legacy_key = jwt.PyJWKClient(s.issuer + ".well-known/jwks.json", timeout=5)
        return claims(s, encoded, legacy_key.get_signing_key_from_jwt(encoded), nonce)
    if s.issuer != GOOGLE or not s.factor_key:
        raise HTTPException(403, "Sign-in disabled")
    encoded = (
        httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": s.client_id,
                "client_secret": s.client_secret.get_secret_value(),
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": s.origin + CALLBACK,
            },
            timeout=5,
        )
        .raise_for_status()
        .json()["id_token"]
    )
    key = signing_keys().get_signing_key_from_jwt(encoded)
    return claims(s, encoded, key, nonce)
