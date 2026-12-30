"""Windows device executable. Only the service account can open its DPAPI state."""

import argparse
import getpass
import hashlib
import http.client
import json
import os
import re
import ssl
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from threading import Timer
from uuid import UUID
from xml.etree.ElementTree import ParseError

from pydantic import Field, SecretStr

from twerz import tally_xml
from twerz.daily import GUID, URL, Pair, Report, Strict
from twerz.identity import digest, token
from twerz.money import INDIA, business_day
from twerz.tally_connector import protect


class Settings(Strict):
    host: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$")
    port: int = Field(default=443, ge=1, le=65535)
    pin: str = Field(pattern="^[a-f0-9]{64}$")
    xml_port: int = Field(default=9000, ge=1024, le=65535)
    hour: int = Field(default=9, ge=0, le=23)
    generation: UUID
    guid: str = Field(pattern=GUID)


class Checkpoint(Settings):
    key: SecretStr
    completed: date | None = None
    pending: Report | None = None


def save(path: Path, state: Checkpoint) -> None:
    raw = state.model_dump(mode="json")
    raw["key"] = state.key.get_secret_value()

    sealed = protect(json.dumps(raw).encode())
    tmp = path.with_suffix(".pending")
    with tmp.open("wb") as stream:
        stream.write(sealed)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


def load(path: Path) -> Checkpoint:
    return Checkpoint.model_validate_json(protect(path.read_bytes(), open_key=True))


class Refused(Exception):
    """No automatic retry after a definitive device rejection."""


def deliver(config: Settings, secret: str, message: Pair | Report) -> None:
    conn = http.client.HTTPSConnection(
        config.host, config.port, context=ssl.create_default_context(), timeout=12
    )
    try:
        conn.connect()
        cert = conn.sock.getpeercert(binary_form=True) if conn.sock else None
        if not cert or hashlib.sha256(cert).hexdigest() != config.pin:
            raise Refused
        raw = message.model_dump_json().encode()
        if len(raw) > 1048576:
            raise Refused
        conn.request(
            "POST",
            URL + "/device",
            raw,
            {"Content-Type": "application/json", "Authorization": "Bearer " + secret},
        )
        response = conn.getresponse()
        if response.status == 429 or response.status >= 500:
            raise OSError
        if response.status != 200 or response.read(256) != b'{"accepted":true}':
            raise Refused
    finally:
        conn.close()


def enrol(config: Settings, path: Path, code: str, now: datetime) -> None:
    if path.exists() or not re.fullmatch("[A-Za-z0-9_-]{43}", code):
        raise Refused
    if tally_xml.company(config.xml_port, business_day(now))[0] != config.guid:
        raise Refused
    key = token()
    state = Checkpoint(**config.model_dump(), key=SecretStr(key))
    deliver(
        config,
        code,
        Pair(generation=config.generation, guid=config.guid, replacement=digest(key)),
    )
    save(path, state)


def once(path: Path, now: datetime) -> None:
    state = load(path)
    day = business_day(now)
    if now.astimezone(INDIA).hour < state.hour or state.completed == day:
        return
    if state.completed and state.completed > day:
        raise Refused
    if not state.pending or state.pending.day != day:
        state.pending = tally_xml.snapshot(
            state.xml_port, day, state.generation, state.guid
        )
        save(path, state)
    deliver(state, state.key.get_secret_value(), state.pending)
    state.completed = day
    state.pending = None
    save(path, state)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["pair", "once", "identify"])
    parser.add_argument("path", type=Path, nargs="?")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--xml-port", type=int, default=9000)
    args = parser.parse_args()
    if sys.platform != "win32" or any(
        p and (not p.is_absolute() or p.drive.startswith("\\\\"))
        for p in (args.path, args.config)
    ):
        raise Refused
    code = getpass.getpass("Single-use device code: ") if args.mode == "pair" else ""
    deadline = Timer(75, os._exit, args=(1,))
    deadline.daemon = True
    deadline.start()
    try:
        now = datetime.now(UTC)
        if args.mode == "identify" and 1024 <= args.xml_port <= 65535:
            print(tally_xml.company(args.xml_port, business_day(now))[0])
        elif args.mode == "pair" and args.config and args.path:
            enrol(
                Settings.model_validate_json(args.config.read_bytes()),
                args.path,
                code,
                now,
            )
        elif args.mode == "once" and args.path:
            once(args.path, now)
        else:
            raise Refused
    finally:
        deadline.cancel()


if __name__ == "__main__":
    try:
        main()
    except Refused:
        sys.exit(2)
    except (OSError, ValueError, ParseError, OverflowError, http.client.HTTPException):
        sys.exit(1)
