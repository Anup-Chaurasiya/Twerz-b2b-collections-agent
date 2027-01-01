"""Exercise only temporary containers on an internal network, with no published ports."""

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

CORE = "twerz-core:readiness-0028"


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True).strip()


def certificate(path: Path, host: str, public: str, private: str) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, host)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=2))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    (path / public).write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (path / private).write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


def main() -> None:
    root = Path(__file__).resolve().parent
    with TemporaryDirectory() as temp:
        path = Path(temp).resolve()
        certificate(path, "web", "chain.pem", "key.pem")
        certificate(path, "db", "db.pem", "db.key")
        (path / "db-ca.pem").write_bytes((path / "db.pem").read_bytes())
        config = dict(
            line.split("=", 1)
            for line in (root / "staging.example").read_text().splitlines()
            if line and not line.startswith("#")
        )
        if config.keys() & os.environ.keys():
            raise SystemExit("Unset conflicting shell overrides")
        config.update(
            CORE_IMAGE=CORE,
            WEB_IMAGE="twerz-web:readiness-0028",
            SCAN_IMAGE=CORE,
            TLS_DIR=path.as_posix(),
            SCAN_DIR=(path / "definitions").as_posix(),
            ORIGIN="https://web",
            CALLBACK="https://web/api/v1/auth/google/callback",
        )
        (path / "definitions").mkdir()
        for k, v in config.items():
            config[k] = v.replace("synthetic-", "drill-")
        import base64
        import secrets

        config["FACTOR_KEY"] = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
        sql = "create role twerz_schema nologin noinherit; revoke create on schema public from public;"
        for role in ("runtime", "worker", "identity"):
            password = config[role.upper() + "_PASSWORD"]
            sql += f"create role twerz_{role} login noinherit password '{password}';"
        (path / "init.sql").write_text(sql)
        env = path / "fixture.env"
        env.write_text("\n".join(f"{k}={v}" for k, v in config.items()))
        base = (
            "compose",
            "-p",
            "fiction-" + uuid4().hex,
            "--env-file",
            str(env),
            "-f",
            str(root / "release.yaml"),
            "-f",
            str(root / "rehearsal.yaml"),
            "--profile",
            "jobs",
            "--profile",
            "migration",
        )

        def dc(*args: str) -> str:
            return docker(*base, *args)

        model = json.loads(dc("config", "--format", "json"))
        if (
            any(
                s.get("ports") or s.get("extra_hosts")
                for s in model["services"].values()
            )
            or not all(n.get("internal") for n in model["networks"].values())
            or config["ENVIRONMENT"] != "staging"
        ):
            raise SystemExit("Isolated rehearsal only")

        def up(*services: str) -> None:
            dc(
                "up",
                "-d",
                "--pull",
                "never",
                "--wait",
                "--wait-timeout",
                "90",
                *services,
            )

        try:
            up("db")
            dc("run", "--rm", "--pull", "never", "migrate")
            up("api", "scanner", "web", "worker")
            print(
                dc("exec", "-T", "worker", "python", "-m", "twerz.worker", "--health")
            )
            print(dc("exec", "-T", "api", "python", "-c", CHECK))
        finally:
            dc("down", "-v", "--timeout", "10")


CHECK = """
import ssl,urllib.request,json,time
from twerz.proof import local_scan
assert local_scan(b'fixture') is False
ctx=ssl.create_default_context(cafile='/run/tls/web-ca.pem')
def read(path):
    return urllib.request.urlopen('https://web:8443'+path,context=ctx,timeout=4).read()
for attempt in range(20):
    try:
        assert json.loads(read('/api/health/ready'))['status']=='ready'
        break
    except OSError:
        if attempt==19: raise
        time.sleep(1)
assert b'<html' in read('/')
session=json.loads(read('/api/v1/session'))
assert session['managed'] and not any(session[k] for k in (
    'local', 'signup', 'migration_enabled', 'email_enabled', 'csrf', 'choices'
))
try:
    read('/api/v1/results')
except urllib.error.HTTPError as error:
    assert error.code==401
else:
    raise AssertionError('anonymous access')
print('TLS, web, API readiness, session and anonymous denial passed')
"""

if __name__ == "__main__":
    main()
