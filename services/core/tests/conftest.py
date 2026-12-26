"""Run data-changing checks only in a freshly created local database."""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config

from twerz.adapters.database import database
from twerz.config import Admin


@pytest.fixture(scope="session")
def isolated_db() -> Iterator[None]:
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
                cfg = Config("alembic.ini")
                command.upgrade(cfg, "head")
                command.downgrade(cfg, "0001")
                command.upgrade(cfg, "head")
                yield
        finally:
            c.exec_driver_sql(f"drop database {name} with (force)")
    engine.dispose()
