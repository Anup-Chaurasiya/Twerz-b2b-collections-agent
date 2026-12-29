"""Run data-changing checks only in a freshly created local database."""

from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine

from twerz.adapters.database import database
from twerz.config import Admin


@pytest.fixture
def admin(isolated_db: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    monkeypatch.setenv("TWERZ_LOCAL_IDENTITY", "true")
    monkeypatch.setenv("TWERZ_ORIGIN", "https://testserver")
    # Each TestClient creates runtime and identity pools. Release all of them
    # at test teardown, even when FastAPI reference cycles survive the test.
    engines: list[Engine] = []

    def tracked_engine(*args: Any, **kwargs: Any) -> Engine:
        engine = create_engine(*args, **kwargs)
        engines.append(engine)
        return engine

    monkeypatch.setattr("twerz.adapters.database.create_engine", tracked_engine)
    try:
        yield database(Admin())
    finally:
        for engine in engines:
            engine.dispose()


@pytest.fixture(scope="session")
def isolated_db() -> Iterator[None]:
    yield from disposable_db()


@pytest.fixture
def empty_worker_db() -> Iterator[None]:
    # A real worker consumes every tenant's queue, including pending export
    # cleanup from earlier tests whose mock object stores no longer exist.
    yield from disposable_db()


def disposable_db() -> Iterator[None]:
    settings = Admin()
    if settings.env not in ("local", "test"):
        pytest.fail("Requires local test cluster")
    name = "twerz_test_" + uuid4().hex
    engine = database(settings)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.exec_driver_sql(f"create database {name}")
        try:
            with pytest.MonkeyPatch.context() as patch:
                patch.setenv("TWERZ_DB_NAME", name)
                patch.setenv("TWERZ_ENV", "test")
                patch.setenv("TWERZ_ISSUER", "")
                patch.setenv("TWERZ_FACTOR_KEY", "")
                patch.setenv("TWERZ_PUBLIC_SIGNUP", "false")
                cfg = Config("alembic.ini")
                command.upgrade(cfg, "head")
                command.downgrade(cfg, "0001")
                command.upgrade(cfg, "head")
                yield
        finally:
            # Dropping a whole test database can outlast the normal API budget
            # during parallel browser checks. Only the teardown connection changes.
            c.exec_driver_sql("set statement_timeout = '30s'")
            c.exec_driver_sql(f"drop database {name} with (force)")
    engine.dispose()


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from moto import mock_aws

    from twerz import objects

    with mock_aws():
        for k, v in {
            "BUCKET": "fictional-source",
            "OBJECT_ENDPOINT": "https://s3.amazonaws.com",
            "OBJECT_KEY": "testing",
            "OBJECT_SECRET": "testing",
            "REGION": "us-east-1",
        }.items():
            monkeypatch.setenv("TWERZ_" + k, v)
        objects.client().create_bucket(Bucket="fictional-source")
        yield
