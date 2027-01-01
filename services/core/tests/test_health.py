import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError

from twerz.api import create_app
from twerz.config import Settings


def test_safe_log(capsys: pytest.CaptureFixture[str]) -> None:
    with TestClient(create_app()) as client:
        client.get("/unknown-secret?token=private-value")
    log = capsys.readouterr().out
    assert '"trace"' in log and '"status": 404' in log
    assert "unknown-secret" not in log and "private-value" not in log


def test_postgres() -> None:
    with TestClient(create_app()) as client:
        assert client.get("/health/live").json() == {"status": "live"}
        response = client.get("/health/ready")
        assert response.status_code == 200
        assert response.json() == {"status": "ready"}


def test_deployed_readiness_at_migration_head(
    admin: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Exercise the deployed schema check using only the disposable local pool.
    settings = Settings()
    monkeypatch.setattr("twerz.api.Settings", lambda: settings)
    with TestClient(create_app()) as client:
        monkeypatch.setattr(settings, "env", "staging")
        assert client.get("/health/ready").status_code == 200
        with admin.begin() as c:
            c.execute(text("update alembic_version set version_num='0031'"))
        try:
            assert client.get("/health/ready").status_code == 503
        finally:
            with admin.begin() as c:
                c.execute(text("update alembic_version set version_num='0033'"))


def test_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(self: Engine) -> None:
        raise OperationalError(None, None, Exception("private detail"))

    monkeypatch.setattr(Engine, "connect", offline)
    with TestClient(create_app()) as client:
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "unavailable"}
        assert client.get("/health/live").status_code == 200


@pytest.mark.parametrize(
    "key,value",
    [("ENV", "production"), ("INTEGRATIONS", "true"), ("RUNTIME_PASSWORD", "")],
)
def test_invalid_settings(
    monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    monkeypatch.setenv(f"TWERZ_{key}", value)
    with pytest.raises(ValidationError):
        Settings()
