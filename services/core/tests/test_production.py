from pathlib import Path
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest

from twerz import objects, wakeup
from twerz.adapters.database import database
from twerz.config import MigrationSettings


def test_direct_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWERZ_DB_PASSWORD", "fixture")
    monkeypatch.setenv("TWERZ_ENV", "production")
    monkeypatch.setenv("TWERZ_DB_NAME", "twerz_production")
    monkeypatch.setenv("TWERZ_DB_PORT", "5432")
    monkeypatch.setenv("TWERZ_DB_HOST", "ep-demo.example.invalid")
    factory = Mock()
    monkeypatch.setattr("twerz.adapters.database.create_engine", factory)
    database(MigrationSettings())
    assert factory.call_args.args[0].host == "ep-demo.example.invalid"
    assert factory.call_args.kwargs["connect_args"]["sslmode"] == "verify-full"
    for invalid in (
        "ep-demo-pooler.example.invalid",
        "bad@host.invalid",
        "x.invalid:80",
    ):
        monkeypatch.setenv("TWERZ_DB_HOST", invalid)
        with pytest.raises(ValueError):
            MigrationSettings()


def test_storage_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    client = Mock()
    monkeypatch.setattr(objects, "client", lambda: client)
    for key, value in {
        "OBJECT_BACKEND": "r2",
        "BUCKET": "example-production",
        "OBJECT_KEY": "fixture",
        "OBJECT_SECRET": "fixture",
        "OBJECT_ENDPOINT": "https://" + "a" * 32 + ".r2.cloudflarestorage.com",
    }.items():
        monkeypatch.setenv("TWERZ_" + key, value)
    objects.validate("production")
    objects.put(uuid4(), "proofs", uuid4(), b"fixture")
    assert "ServerSideEncryption" not in client.put_object.call_args.kwargs
    assert client.put_object.call_args.kwargs["IfNoneMatch"] == "*"
    monkeypatch.setenv("TWERZ_OBJECT_ENDPOINT", "https://untrusted.invalid")
    with pytest.raises(ValueError):
        objects.validate("production")
    monkeypatch.setenv("TWERZ_OBJECT_BACKEND", "s3")
    objects.put(uuid4(), "proofs", uuid4(), b"fixture")
    assert client.put_object.call_args.kwargs["ServerSideEncryption"] == "AES256"


def test_wakeup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWERZ_WAKE_DIR", str(tmp_path))
    idle = wakeup.Idle()
    idle.active_until = 0
    stopped = Mock(spec=Event)
    stopped.wait.side_effect = [False, True]
    wakeup.notify()
    idle.wait(stopped)
    assert stopped.wait.call_count == 1
    assert idle.active_until > 0
    assert (tmp_path / "activity").read_bytes() == b""
    clock = Mock(side_effect=[0, 1801])
    monkeypatch.setattr(wakeup, "monotonic", clock)
    stopped.wait.side_effect = [False, True]
    idle.active_until = 0
    idle.wait(stopped)
    assert stopped.wait.call_count == 2
