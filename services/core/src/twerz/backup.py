"""Local PostgreSQL recovery. The key comes from a separate mounted file."""

import argparse
import os
import subprocess
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet
from sqlalchemy import Engine

from twerz.adapters.database import database
from twerz.config import Admin


def pg(s: Admin, tool: str, name: str, *flags: str, data: bytes | None = None) -> bytes:
    if s.env not in ("local", "test") or s.db_host != "127.0.0.1":
        raise ValueError("local recovery only")
    return subprocess.run(
        [
            tool,
            "-w",
            "-h",
            "127.0.0.1",
            "-p",
            str(s.db_port),
            "-U",
            "twerz",
            "-d",
            name,
            *flags,
        ],
        input=data,
        capture_output=True,
        check=True,
        env={
            "PATH": os.environ["PATH"],
            "PGPASSWORD": s.db_password.get_secret_value(),
            **{
                k: os.environ[k]
                for k in ("SystemRoot", "TEMP", "TMP")
                if k in os.environ
            },
        },
    ).stdout


def backup(s: Admin, key: bytes) -> bytes:
    return Fernet(key).encrypt(pg(s, "pg_dump", s.db_name, "-Fc"))


def restore(s: Admin, engine: Engine, key: bytes, archive: bytes) -> str:
    data = Fernet(key).decrypt(archive)
    if s.env not in ("local", "test") or engine.url != database(s).url:
        raise ValueError("wrong source")
    target = "twerz_test_" + uuid4().hex
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        db.exec_driver_sql(
            f"create database {target} template template0 allow_connections false"
        )
        print("Quarantined destination", target, flush=True)
        db.exec_driver_sql(
            f"revoke connect on database {target} from public,twerz_worker,twerz_runtime,twerz_identity"
        )
        db.exec_driver_sql(f"alter database {target} allow_connections true")
        pg(
            s,
            "pg_restore",
            target,
            "--exit-on-error",
            "--single-transaction",
            data=data,
        )
    return target


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["backup", "restore"])
    parser.add_argument("archive", type=Path)
    parser.add_argument("key", type=Path)
    args = parser.parse_args()
    s = Admin()
    key = args.key.read_bytes().strip()
    if args.operation == "backup":
        data = backup(s, key)
        with args.archive.open("xb") as out:
            out.write(data)
    else:
        restore(s, database(s), key, args.archive.read_bytes())


if __name__ == "__main__":
    main()
