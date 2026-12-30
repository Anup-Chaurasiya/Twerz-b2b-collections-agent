"""Windows synthetic connector. Only the two reviewed fixture responses are valid."""

import argparse
import ctypes
import getpass
import http.client
import json
import os
import re
import ssl
import sys
from pathlib import Path
from threading import Timer
from time import sleep
from uuid import UUID, uuid4

HOST = "127.0.0.1"
EXPORT = (
    b"<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
    b"<TYPE>Data</TYPE><ID>Twerz Fixture Identity v1</ID></HEADER></ENVELOPE>"
)
# Exact byte grammar bounds depth and rejects declarations, entities and extra fields.
IDENTITIES = {
    b'<COMPANY version="fixture-v1" id="fixture-a">Demo Components</COMPANY>': "fixture-a",
    b'<COMPANY version="fixture-v1" id="fixture-b">Demo Components</COMPANY>': "fixture-b",
}


class Blob(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def protect(data: bytes, *, open_key: bool = False) -> bytes:
    """Current Windows user DPAPI, no machine-wide scope or plaintext fallback."""
    if sys.platform != "win32":
        raise OSError
    buffer = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.addressof(buffer))
    dst = Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptUnprotectData if open_key else crypt.CryptProtectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise OSError
    try:
        return ctypes.string_at(dst.data, dst.length)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dst.data))


def post(
    conn: http.client.HTTPConnection, path: str, body: bytes, headers: dict[str, str]
) -> bytes:
    try:
        conn.request("POST", path, body, headers)
        response = conn.getresponse()
        if response.status != 200 or response.getheader("Content-Encoding"):
            raise ValueError
        data = response.read(2049)
        if len(data) > 2048:
            raise ValueError
        return data
    finally:
        conn.close()


def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["pair", "contact", "watch"])
    parser.add_argument("--business", type=UUID, required=True)
    parser.add_argument("--xml-port", type=int, required=True)
    parser.add_argument("--api-port", type=int, required=True)
    parser.add_argument("--certificate", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32" or not all(
        1024 <= p <= 65535 for p in (args.xml_port, args.api_port)
    ):
        raise ValueError
    destinations = ((HOST, args.xml_port), (HOST, args.api_port))

    def local_only(event: str, fields: tuple[object, ...]) -> None:
        if event == "socket.connect" and fields[1] not in destinations:
            raise PermissionError

    sys.addaudithook(local_only)
    if any(path.drive.startswith("\\\\") for path in (args.store, args.certificate)):
        raise ValueError
    monitor(args)


def monitor(args: argparse.Namespace) -> None:
    watch = args.action == "watch"
    if watch:
        args.action = "contact"
    while True:
        contact(args)
        if not watch:
            return
        print("Device contact accepted. Next check in two minutes.", flush=True)
        sleep(120)


def contact(args: argparse.Namespace) -> None:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    pem = args.certificate.read_text("ascii")
    ctx.load_verify_locations(cadata=pem)
    pin = ssl.PEM_cert_to_DER_cert(pem)
    pairing = args.action == "pair"
    business = str(args.business)
    if pairing:
        if args.store.exists():
            raise ValueError
        key = (
            getpass.getpass("Single-use code: ")
            if sys.stdin.isatty()
            else sys.stdin.readline(64).strip()
        )
    else:
        saved = json.loads(protect(args.store.read_bytes(), open_key=True))
        if (
            saved["business"] != business
            or saved["pin"] != pin.hex()
            or saved["port"] != args.api_port
        ):
            raise ValueError
        key = saved["credential"]
    if not re.fullmatch("[a-zA-Z0-9_-]{43}", key):
        raise ValueError
    # Absolute deadline also covers slow-drip responses.
    timer = Timer(12, os._exit, args=(2,))
    timer.daemon = True
    timer.start()
    try:
        xml = post(
            http.client.HTTPConnection(HOST, args.xml_port, timeout=3),
            "/",
            EXPORT,
            {"Content-Type": "text/xml; charset=utf-8"},
        )
        source = IDENTITIES[xml]
        api = http.client.HTTPSConnection(HOST, args.api_port, context=ctx, timeout=3)
        api.connect()
        if api.sock is None or api.sock.getpeercert(binary_form=True) != pin:
            api.close()
            raise ValueError
        body = json.dumps(
            {
                "business": business,
                "action": args.action,
                "company": source,
                "request_id": str(uuid4()),
            }
        ).encode()
        result = json.loads(
            post(
                api,
                "/api/v1/tally/device",
                body,
                {"Content-Type": "application/json", "Authorization": "Bearer " + key},
            )
        )
        if pairing:
            credential = result["credential"]
            if not re.fullmatch("[a-zA-Z0-9_-]{43}", credential):
                raise ValueError
            sealed = protect(
                json.dumps(
                    {
                        "business": business,
                        "port": args.api_port,
                        "pin": pin.hex(),
                        "credential": credential,
                    }
                ).encode()
            )
            with args.store.open("xb") as f:
                f.write(sealed)
        elif result != {"credential": None}:
            raise ValueError
    finally:
        timer.cancel()


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        sys.exit("Device checks stopped.")
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        EOFError,
        OverflowError,
        http.client.HTTPException,
    ):
        sys.exit("Contact failed. Check fixture, pairing and device status.")
    print("Device contact accepted. No books imported.")
