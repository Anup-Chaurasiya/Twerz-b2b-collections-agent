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
from twerz.daily import GUID, URL, Pair, Pulse, Report, Strict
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


class Refresh(OSError):
    """The server confirmed this pending report was not accepted."""


class Drift(Exception):
    """Source rejected. Require intervention before a fresh read."""


class Refused(Exception):
    """No automatic retry after a definitive device rejection."""


def deliver(
    config: Settings, secret: str, message: Pair | Report | Pulse
) -> UUID | None:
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
            {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + secret,
                "X-Snapshot-SHA256": hashlib.sha256(raw).hexdigest(),
            },
        )
        response = conn.getresponse()
        if response.status == 412 and isinstance(message, Report):
            raise Drift
        if response.status == 409 and isinstance(message, Report):
            raise Refresh
        if response.status == 429 or response.status >= 500:
            raise OSError
        if response.status != 200 or response.getheader("Content-Encoding"):
            raise Refused
        reply = response.read(257)
        if isinstance(message, Pulse):
            result = json.loads(reply)
            if (
                len(reply) > 256
                or not isinstance(result, dict)
                or set(result) != {"scan"}
            ):
                raise Refused
            if result["scan"] is None:
                return None
            if not isinstance(result["scan"], str):
                raise Refused
            return UUID(result["scan"])
        if reply != b'{"accepted":true}':
            raise Refused
        return None
    except ssl.SSLCertVerificationError:
        raise Refused from None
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
    if state.completed and state.completed > day:
        raise Refused
    pulse = Pulse(generation=state.generation, guid=state.guid, pulse=True)
    secret = state.key.get_secret_value()
    scan = deliver(state, secret, pulse)
    if (
        not scan
        and not (state.pending and state.pending.day == day)
        and (now.astimezone(INDIA).hour < state.hour or state.completed == day)
    ):
        return
    if (
        not state.pending
        or state.pending.day != day
        or (scan and scan != state.pending.scan)
    ):
        try:
            report = tally_xml.snapshot(
                state.xml_port, day, state.generation, state.guid
            )
        except (OSError, http.client.HTTPException):
            pulse.problem = "offline"
            deliver(state, secret, pulse)
            raise
        except (ValueError, ParseError, OverflowError) as exc:
            pulse.problem = "company" if str(exc) == "Wrong company" else "invalid"
            deliver(state, secret, pulse)
            raise
        state.pending = report.model_copy(update={"scan": scan, "observed": now})
        save(path, state)
    try:
        deliver(state, secret, state.pending)
    except (Refresh, Drift):
        state.pending = None
        save(path, state)
        raise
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
    except (Refused, Drift):
        sys.exit(2)
    except (OSError, ValueError, ParseError, OverflowError, http.client.HTTPException):
        sys.exit(1)
