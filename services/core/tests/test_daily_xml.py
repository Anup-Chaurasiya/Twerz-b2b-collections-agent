"""Synthetic XML, loopback HTTPS and a real Windows service-host child process."""

import hashlib
import json
import os
import ssl
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import pytest
from test_tally_connector import certificate

from twerz import tally_daily as daily
from twerz import tally_xml as xml
from twerz.daily import Pair
from twerz.identity import token
from twerz.money import business_day

GUID = "12345678-1234-1234-1234-123456789abc"
NOW = datetime(2026, 12, 30, 6, tzinfo=UTC)
DAY = business_day(NOW)


def collection(rows: str) -> bytes:
    return (
        "<ENVELOPE><HEADER><STATUS>1</STATUS></HEADER><BODY><DATA><COLLECTION>"
        + rows
        + "</COLLECTION></DATA></BODY></ENVELOPE>"
    ).encode()


COMPANY = collection(
    f"<COMPANY><GUID>{GUID}</GUID><BOOKSFROM>20260401</BOOKSFROM><BASECURRENCYNAME>INR</BASECURRENCYNAME></COMPANY>"
)


def voucher(sale: bool) -> str:
    price = "-80000.00" if sale else "10000.00"
    return f"""<VOUCHER><TWERZCOMPANY>{GUID}</TWERZCOMPANY><GUID>voucher-{int(sale)}</GUID>
    <ALTERID>12</ALTERID><ISCANCELLED>No</ISCANCELLED><ISOPTIONAL>No</ISOPTIONAL>
    <VOUCHERTYPENAME>{"Sales" if sale else "Receipt"}</VOUCHERTYPENAME>
    <PARTYLEDGERNAME>Buyer</PARTYLEDGERNAME><TWERZLEDGER>ledger-123</TWERZLEDGER>
    <TWERZCURRENCY>INR</TWERZCURRENCY><DATE>20260401</DATE>
    <ALLLEDGERENTRIES.LIST><LEDGERNAME>Buyer</LEDGERNAME><AMOUNT>{price}</AMOUNT>
    <BILLALLOCATIONS.LIST><NAME>Sale-123</NAME><BILLTYPE>{"New Ref" if sale else "Agst Ref"}</BILLTYPE>
    <BILLCREDITPERIOD>30 Days</BILLCREDITPERIOD><AMOUNT>{price}</AMOUNT></BILLALLOCATIONS.LIST>
    </ALLLEDGERENTRIES.LIST></VOUCHER>"""


DATA = collection(voucher(True) + voucher(False))


@pytest.mark.parametrize(
    "bad",
    [
        b"<!DOCTYPE foo>" + DATA,
        b"\xff" + DATA,
        b"<a>" * 16 + DATA + b"</a>" * 16,
        DATA.replace(b"INR", b"USD"),
        DATA.replace(b"Agst Ref", b"Advance"),
        DATA.replace(b"-80000.00", b"-80000.001"),
        DATA.replace(b"30 Days", b""),
        DATA.replace(GUID.encode(), b"other-123"),
        collection(voucher(True) * 2),
    ],
)
def test_invalid_xml(bad: bytes) -> None:
    with pytest.raises(ValueError):
        xml.parse(bad, uuid4(), GUID, DAY.replace(month=4, day=1), DAY)


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows DPAPI")
def test_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pem, private = certificate(tmp_path)
    pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem.read_text("ascii"))).hexdigest()
    monkeypatch.setenv("SSL_CERT_FILE", str(pem))
    requests: list[bytes] = []
    uploads: list[bytes] = []
    scan: str | None = None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            status = 200
            if self.path == "/":
                assert not self.headers.get("Authorization")
                requests.append(raw)
                reply = COMPANY if b"TwerzCompanyV1" in raw else DATA
            else:
                assert self.path == "/api/v1/daily/device"
                assert (
                    self.headers["X-Snapshot-SHA256"] == hashlib.sha256(raw).hexdigest()
                )
                assert self.headers["Authorization"].startswith("Bearer ")
                if json.loads(raw).get("pulse"):
                    reply = json.dumps({"scan": scan}).encode()
                else:
                    uploads.append(raw)
                    status = 503 if len(uploads) == 2 else 200
                    reply = b'{"accepted":true}'
            self.send_response(status)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    with (
        HTTPServer(("127.0.0.1", 0), Handler) as source,
        HTTPServer(("127.0.0.1", 0), Handler) as api,
    ):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(pem, private)
        api.socket = ctx.wrap_socket(api.socket, server_side=True)
        for server in (source, api):
            Thread(target=server.serve_forever, daemon=True).start()
        try:
            config = daily.Settings(
                host="127.0.0.1",
                pin=pin,
                generation=uuid4(),
                guid=GUID,
                hour=0,
                port=api.server_port,
                xml_port=source.server_port,
            )
            path = tmp_path / "device.dpapi"
            now = datetime.now(UTC)
            with pytest.raises(daily.Refused):
                daily.deliver(
                    config.model_copy(update={"pin": "0" * 64}),
                    token(),
                    Pair(generation=config.generation, guid=GUID, replacement="0" * 64),
                )
            assert not uploads
            daily.enrol(config, path, token(), now)
            with pytest.raises(OSError):
                daily.once(path, now)
            assert b"Sale-123" not in path.read_bytes()
            assert len(requests) == 5
            exe = tmp_path / "TwerzDaily.exe"
            compiler = (
                Path(os.environ["WINDIR"])
                / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
            )
            subprocess.run(
                [
                    str(compiler),
                    "/nologo",
                    "/r:System.ServiceProcess.dll",
                    f"/out:{exe}",
                    str(Path("windows/TwerzDaily.cs").resolve()),
                ],
                check=True,
            )
            for _ in range(2):
                result = subprocess.run(
                    [str(exe), sys.executable, str(path), "--once"],
                    check=False,
                    capture_output=True,
                    timeout=70,
                )
                assert result.returncode == 0
                assert b"Sale-123" not in result.stdout + result.stderr
            assert len(uploads) == 3 and uploads[1] == uploads[2]
            assert len(requests) == 5
            assert json.loads(uploads[1])["bills"][0]["outstanding"] == "70000.00"
            assert daily.load(path).completed == business_day(now)
            scan = str(uuid4())
            daily.once(path, now)
            assert json.loads(uploads[-1])["scan"] == scan
            scan = None
            daily.once(path, now + timedelta(days=1))
            assert len(uploads) == 5
            assert all(b"<TALLYREQUEST>Export</TALLYREQUEST>" in r for r in requests)
        finally:
            source.shutdown()
            api.shutdown()


def test_cancellation_and_changed_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    g = uuid4()
    start = DAY.replace(month=4, day=1)
    cancelled = voucher(False).replace("<ISCANCELLED>No", "<ISCANCELLED>Yes")
    report = xml.parse(collection(voucher(True) + cancelled), g, GUID, start, DAY)
    assert report.bills[0].outstanding == "80000.00"
    assert report.bills[0].due == "2026-05-01"
    replies = iter([COMPANY, DATA, collection(voucher(True))])
    monkeypatch.setattr(xml, "read", lambda *_: next(replies))
    with pytest.raises(ValueError, match="Unstable snapshot"):
        xml.snapshot(9000, DAY, g, GUID)


def test_daily_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import SecretStr

    state = daily.Checkpoint(
        host="127.0.0.1",
        pin="0" * 64,
        generation=uuid4(),
        guid=GUID,
        key=SecretStr(token()),
    )
    monkeypatch.setattr(daily, "load", lambda _: state)
    monkeypatch.setattr(daily, "deliver", lambda *_: None)

    def offline(*args: object) -> None:
        raise OSError("due")

    monkeypatch.setattr(xml, "snapshot", offline)
    daily.once(Path("synthetic"), NOW.replace(hour=3, minute=29))
    with pytest.raises(OSError, match="due"):
        daily.once(Path("synthetic"), NOW.replace(hour=3, minute=30))


def test_annual_reference() -> None:
    old = (
        voucher(True).replace("20260401", "20250401").replace("voucher-1", "voucher-2")
    )
    result = xml.parse(
        collection(old + voucher(True)),
        uuid4(),
        GUID,
        DAY.replace(year=2025, month=4, day=1),
        DAY,
    )
    assert {b.fy for b in result.bills} == {2025, 2026}


def test_independent_control_and_receipt_identity() -> None:
    from twerz.tally_compare import HEADER, compare

    g = uuid4()
    start = DAY.replace(month=4, day=1)
    report = xml.parse(DATA, g, GUID, start, DAY)
    row = f"6.2,{GUID},{DAY},voucher-1,bill,ledger-123,2026,Sale-123,2026-04-01,2026-05-01,8000000,7000000"
    raw = (HEADER + "\n" + row + "\n").encode()
    counts = compare(report, raw)
    assert counts["bills"] == 1 and sum(counts.values()) == 1
    mismatch = compare(report, raw.replace(b"7000000", b"7000001"))
    assert mismatch["different"] == mismatch["total_errors"] == 1
    with pytest.raises(ValueError):
        compare(report, raw + row.encode())
    with pytest.raises(ValueError):
        compare(report, raw.replace(b"6.2,", b"6.1,"))
    with pytest.raises(ValueError):
        xml.parse(collection(voucher(True) + voucher(False) * 2), g, GUID, start, DAY)
    with pytest.raises(ValueError):
        xml.parse(
            DATA.replace(b"<STATUS>", b"<VERSION>2</VERSION><STATUS>"),
            g,
            GUID,
            start,
            DAY,
        )
    only = xml.parse(
        collection(voucher(True).replace("<ISCANCELLED>No", "<ISCANCELLED>Yes")),
        g,
        GUID,
        start,
        DAY,
    )
    assert not only.bills and only.cancellations == {"voucher-1": 12}
    controls = (HEADER + f"\n6.2,{GUID},{DAY},voucher-1,cancelled,,,,,,,\n").encode()
    assert compare(only, controls)["cancellation_errors"] == 0


def test_ambiguous_receipt() -> None:
    old = (
        voucher(True).replace("20260401", "20250401").replace("voucher-1", "voucher-2")
    )
    with pytest.raises(ValueError, match="Ambiguous"):
        xml.parse(
            collection(old + voucher(True) + voucher(False)),
            uuid4(),
            GUID,
            DAY.replace(year=2025, month=4, day=1),
            DAY,
        )
