"""Private, tenant-bound object references. Raw legacy PNG/ZIP values remain readable."""

import hashlib
import os
import re
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import boto3  # type: ignore[import-untyped]
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import BotoCoreError, ClientError  # type: ignore[import-untyped]
from fastapi import HTTPException

PREFIX = b"TW15:"


class Unavailable(OSError):
    pass


def enabled() -> bool:
    return bool(os.getenv("TWERZ_BUCKET"))


def validate(env: str) -> None:
    backend = os.getenv("TWERZ_OBJECT_BACKEND", "s3")
    if backend not in ("s3", "r2"):
        raise ValueError("Unknown storage backend")
    if env in ("production", "staging"):
        url = urlsplit(os.getenv("TWERZ_OBJECT_ENDPOINT", ""))
        if backend == "r2" and not re.fullmatch(
            r"[a-f0-9]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com",
            url.netloc,
        ):
            raise ValueError("A private R2 endpoint is required")
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.path
            or url.query
            or url.fragment
            or not os.getenv("TWERZ_BUCKET", "").endswith("-" + env)
            or not all(
                os.getenv(k, "").strip()
                for k in ("TWERZ_OBJECT_KEY", "TWERZ_OBJECT_SECRET")
            )
        ):
            raise ValueError("Private environment storage required")


def client() -> Any:
    return boto3.client(
        "s3",
        endpoint_url=os.environ["TWERZ_OBJECT_ENDPOINT"],
        aws_access_key_id=os.environ["TWERZ_OBJECT_KEY"],
        aws_secret_access_key=os.environ["TWERZ_OBJECT_SECRET"],
        region_name=os.getenv("TWERZ_REGION", "us-east-1"),
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=3,
            read_timeout=8,
            retries={"max_attempts": 2},
        ),
    )


def key(b: UUID, kind: str, ref: bytes) -> str:
    value = ref.removeprefix(PREFIX).decode("ascii")
    if not ref.startswith(PREFIX) or not re.fullmatch(
        "[0-9a-f]{32}/[0-9a-f]{64}", value
    ):
        raise Unavailable()
    return f"{b}/{kind}/{value}"


def put(b: UUID, kind: str, item: UUID, data: bytes) -> bytes:
    if not enabled():
        return data
    ref = PREFIX + f"{item.hex}/{hashlib.sha256(data).hexdigest()}".encode()
    try:
        client().put_object(
            Bucket=os.environ["TWERZ_BUCKET"],
            Key=key(b, kind, ref),
            Body=data,
            IfNoneMatch="*",
            **(
                {}
                if os.getenv("TWERZ_OBJECT_BACKEND") == "r2"
                else {"ServerSideEncryption": "AES256"}
            ),
        )
    except ClientError as error:
        if (
            error.response["ResponseMetadata"]["HTTPStatusCode"] != 412
            or get(b, kind, ref) != data
        ):
            raise Unavailable() from None
    except (BotoCoreError, KeyError):
        raise Unavailable() from None
    return ref


def get(b: UUID, kind: str, data: bytes) -> bytes:
    if not data.startswith(PREFIX):
        return data
    try:
        body = (
            client()
            .get_object(Bucket=os.environ["TWERZ_BUCKET"], Key=key(b, kind, data))[
                "Body"
            ]
            .read()
        )
    except (BotoCoreError, ClientError, KeyError):
        raise Unavailable() from None
    if hashlib.sha256(body).hexdigest().encode() != data.split(b"/")[-1]:
        raise Unavailable()
    return bytes(body)


def remove(b: UUID, ref: bytes) -> None:
    try:
        client().delete_object(
            Bucket=os.environ["TWERZ_BUCKET"], Key=key(b, "exports", ref)
        )
    except (BotoCoreError, ClientError, KeyError):
        raise Unavailable() from None


def configure_flags(env: str) -> None:
    if (
        env in ("production", "staging")
        and not {"TWERZ_RESULTS_TENANTS", "TWERZ_REVIEW_TENANTS"} <= os.environ.keys()
    ):
        raise ValueError("Explicit tenant policy required")


def allowed(b: UUID, feature: str = "RESULTS") -> bool:
    flags = os.getenv(f"TWERZ_{feature}_TENANTS")
    if flags is None:
        return os.getenv("TWERZ_ENV") not in ("production", "staging")
    return str(b) in flags.split(",")


def require(b: UUID, feature: str = "RESULTS") -> None:
    if not allowed(b, feature):
        raise HTTPException(404, "Unavailable")
