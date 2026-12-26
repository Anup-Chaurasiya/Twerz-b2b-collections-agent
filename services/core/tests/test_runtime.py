from sqlalchemy import text

from twerz.adapters.database import database
from twerz.config import Settings


def test_runtime(isolated_db: None) -> None:
    with database(Settings()).connect() as c:
        assert c.scalar(text("select current_user")) == "twerz_runtime"
        assert c.scalar(
            text(
                "select not rolsuper and not rolbypassrls from pg_roles where rolname=current_user"
            )
        )
        assert not c.execute(text("select * from buyers")).all()
