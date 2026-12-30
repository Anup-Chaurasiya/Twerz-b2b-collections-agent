"""Run the real Windows CLI against disposable loopback XML and TLS servers."""

import ipaddress
import socket
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from time import perf_counter, sleep
from typing import Any
from uuid import uuid4

import pytest
import test_access
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import Engine
from test_access import client, first, join
from test_bank import POST, preview
from test_bank import URL as bank_url
from test_imports import confirmation
from test_tally import URL
from test_tally_imports import approve

from twerz.api import create_app
from twerz.tally_connector import EXPORT, HOST


def certificate(root: Path) -> tuple[Path, Path]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, HOST)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(HOST))]),
            False,
        )
        .sign(key, hashes.SHA256())
    )
    pem = root / "cert.pem"
    private = root / "key.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return pem, private


@pytest.mark.skipif(sys.platform != "win32", reason="Windows user DPAPI required")
def test_windows_connector(
    admin: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 12, 22, 9, tzinfo=UTC)
    monkeypatch.setattr(test_access, "create_app", lambda: create_app(lambda: now))
    owner = client()
    bid = join(owner, first(admin))
    valid = b'<COMPANY version="fixture-v1" id="fixture-a">Demo Components</COMPANY>'
    requests = []
    xml = valid
    status = 200

    class Fixture(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            requests.append(
                (
                    self.path,
                    self.rfile.read(int(self.headers["Content-Length"])),
                    self.headers.get("Authorization"),
                )
            )
            self.send_response_only(status)
            self.send_header("Content-Length", str(len(xml)))
            self.send_header("Location", "/unexpected")
            self.end_headers()
            self.wfile.write(xml)

    pem, private = certificate(tmp_path)
    with HTTPServer((HOST, 0), Fixture) as server, socket.socket() as sock:
        sock.bind((HOST, 0))
        app = uvicorn.Server(
            uvicorn.Config(
                create_app(lambda: now),
                ssl_certfile=str(pem),
                ssl_keyfile=str(private),
                access_log=False,
                log_level="error",
            )
        )
        api = Thread(target=app.run, kwargs={"sockets": [sock]}, daemon=True)
        web = Thread(target=server.serve_forever, daemon=True)
        api.start()
        web.start()
        try:
            for _ in range(100):
                if app.started:
                    break
                sleep(0.05)
            assert app.started
            store = tmp_path / "device.dpapi"
            cmd = [
                sys.executable,
                "-B",
                "-m",
                "twerz.tally_connector",
                "--api-port",
                str(sock.getsockname()[1]),
                "--xml-port",
                str(server.server_port),
                "--certificate",
                str(pem),
                "--store",
                str(store),
                "--business",
                bid,
            ]

            def execute(code: str = "", ok: bool = True) -> None:
                n = len(requests)
                result = subprocess.run(
                    [*cmd, "pair" if code else "contact"],
                    check=False,
                    input=code,
                    text=True,
                    capture_output=True,
                    timeout=18,
                )
                assert result.returncode == (0 if ok else 1), result.stderr
                assert requests[n:] == [("/", EXPORT, None)]
                assert "COMPANY" not in result.stderr
                assert not code or code not in result.stdout + result.stderr

            def change(action: str, version: int) -> str:
                response = owner.post(
                    URL,
                    json={
                        "business": bid,
                        "company": "fixture-a",
                        "version": version,
                        "action": action,
                        "request_id": str(uuid4()),
                    },
                )
                assert response.status_code == 200
                return str(response.json()["code"])

            def scan(rev: int, device: int, expected: int = 200) -> dict[str, Any]:
                start = perf_counter()
                res = owner.post(
                    URL + "/preview",
                    json={
                        "business": bid,
                        "device": device,
                        "revision": rev,
                        "request_id": str(uuid4()),
                    },
                )
                assert res.status_code == expected
                data: dict[str, Any] = res.json()
                if expected == 200:
                    print(
                        "Mock preview minutes",
                        rev,
                        round((perf_counter() - start) / 60, 5),
                    )
                return data

            def confirm(report: dict[str, Any]) -> None:
                body = {**approve(owner, bid, report), "device": report["device"]}
                assert owner.post(URL + "/confirm", json=body).status_code == 200

            def state() -> dict[str, Any]:
                result: dict[str, Any] = owner.get(URL, params={"business": bid}).json()
                return result

            code = change("issue", 0)
            alternate = tmp_path / "other"
            alternate.mkdir()
            wrong, _ = certificate(alternate)
            cmd[cmd.index("--certificate") + 1] = str(wrong)
            execute(code, ok=False)
            assert not store.exists()
            cmd[cmd.index("--certificate") + 1] = str(pem)
            execute(code)
            assert bid.encode() not in store.read_bytes()
            execute()
            opening = scan(1, 2)
            confirm(opening)
            amended = scan(2, 2)
            assert amended["file_total"] == "31000000"
            confirm(amended)
            cancelled = scan(3, 2)
            confirm(cancelled)
            assert state()["snapshot"] == opening["observed"]
            assert state()["last_confirmed"] == cancelled["observed"]
            status = 503
            execute(ok=False)
            now += timedelta(minutes=6)
            assert state()["health"] == "offline"
            scan(3, 2, 403)
            status = 200
            execute()
            assert state()["health"] == "online"
            for xml in (
                b"<bad",
                b"\xff",
                valid.replace(b"v1", b"v2"),
                b"<!DOCTYPE x SYSTEM 'file:///no'>" + valid,
                b"<x>" * 80 + valid + b"</x>" * 80,
                b"x" * 2049,
            ):
                execute(ok=False)
            xml = valid
            status = 302
            execute(ok=False)
            status = 200
            xml = valid.replace(b"fixture-a", b"fixture-b")
            execute(ok=False)
            assert (
                owner.get(URL, params={"business": bid}).json()["health"] == "changed"
            )
            xml = valid
            execute(ok=False)
            store = tmp_path / "new.dpapi"
            cmd[cmd.index("--store") + 1] = str(store)
            execute(change("issue", 3))
            execute()
            cmd[cmd.index("--store") + 1] = str(tmp_path / "device.dpapi")
            execute(ok=False)
            cmd[cmd.index("--store") + 1] = str(store)
            change("revoke", 5)
            execute(ok=False)
            scan(3, 5, 403)
            cmd[cmd.index("--store") + 1] = str(tmp_path / "replacement.dpapi")
            execute(change("issue", 6))
            assert state()["checkpoint"] == 3
            scan(1, 8, 409)
            # Simulate a restored company that reused the current revision.
            from twerz import tally_source

            restored = tally_source.snapshot("fixture-a", 1).model_copy(
                update={"revision": 3}
            )
            with monkeypatch.context() as patch:
                patch.setattr(tally_source, "snapshot", lambda *_: restored)
                scan(3, 8, 409)
            full = scan(3, 8)
            assert full["source_hash"] == cancelled["source_hash"]
            assert full["cancelled"] == [opening["rows"][0]["invoice"]]
            assert full["file_total"] == "4000000"
            assert full["tracked_total"] == "34000000"
            assert not full["conflicts"]
            # Independent fixture control totals, including absent rows.
            assert len(full["rows"]) == 3
            assert {
                (
                    r["facts"]["buyer"],
                    r["facts"]["bill"],
                    r["status"],
                    r["current"]["principal"],
                )
                for r in full["rows"]
            } == {
                ("A", "DEMO-240", "missing", "24000000"),
                ("B", "DEMO-080", "difference", "7000000"),
                ("C", "DEMO-030", "missing", "3000000"),
            }
            assert state()["snapshot"] == opening["observed"]
            # Only bank evidence explains B. A and C must reappear in the corrected export.
            bank = preview(owner)
            assert (
                owner.post(
                    f"{bank_url}/{bank['id']}/commit", json=confirmation(bank)
                ).status_code
                == 200
            )
            invoice = opening["rows"][1]["invoice"]
            assert (
                owner.post(
                    POST,
                    json={
                        "action": "receipt",
                        "amount": "3000000",
                        "invoice": invoice,
                        "day": "2026-12-18",
                        "version": owner.get(bank_url).json()["version"],
                        "account": "TEST-ACCOUNT",
                        "transaction": "DEMO-R2",
                        "evidence": "Verified statement",
                        "request_id": str(uuid4()),
                        "splits": {invoice: "3000000"},
                    },
                ).status_code
                == 200
            )
            corrected = scan(5, 8)
            assert not corrected["conflicts"] and not corrected["cancelled"]
            assert len(corrected["rows"]) == 4
            assert {
                (r["ledger"], r["fy"], r["voucher"], r["reference"])
                for r in corrected["references"]
            } == {
                ("A", 2026, "V1", "DEMO-240"),
                ("B", 2026, "V2", "DEMO-080"),
                ("C", 2026, "V3", "DEMO-030"),
                ("B", 2025, "V0", "DEMO-080"),
            }
            control = {
                ("A", "2026-11-02"): 24000000,
                ("B", "2026-11-05"): 4000000,
                ("C", "2026-11-07"): 3000000,
                ("B", "2025-11-05"): 7000000,
            }
            assert {
                (r["facts"]["buyer"], r["facts"]["issued"]): int(
                    r["facts"]["principal"]
                )
                for r in corrected["rows"]
            } == control
            assert (
                corrected["tracked_total"]
                == corrected["file_total"]
                == str(sum(control.values()))
            )
            assert state()["snapshot"] == opening["observed"]
            confirm(corrected)
            assert state()["snapshot"] == corrected["observed"]
            repeat = scan(5, 8)
            assert all(row["status"] == "unchanged" for row in repeat["rows"])
            confirm(repeat)
            assert owner.get(bank_url).json()["allocated"] == "3000000"
            assert not any(
                b["conflict"]
                for buyer in owner.get("/api/v1/today").json()["buyers"]
                for b in buyer["bills"]
            )
            change("revoke", 8)
        finally:
            app.should_exit = True
            server.shutdown()
            api.join(5)
            web.join(5)


def test_watch_only_repeats_contact(monkeypatch: pytest.MonkeyPatch) -> None:
    from argparse import Namespace

    from twerz import tally_connector

    calls: list[str] = []

    def contact(args: Namespace) -> None:
        calls.append(args.action)
        if len(calls) > 1:
            raise OSError("Synthetic disconnect")

    monkeypatch.setattr(tally_connector, "contact", contact)
    monkeypatch.setattr(
        tally_connector, "sleep", lambda seconds: calls.append(str(seconds))
    )
    with pytest.raises(OSError, match="Synthetic disconnect"):
        tally_connector.monitor(Namespace(action="watch"))
    assert calls == ["contact", "120", "contact"]
