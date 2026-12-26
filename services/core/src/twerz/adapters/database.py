from sqlalchemy import URL, Engine, create_engine

from twerz.config import Admin, Settings


def database(settings: Settings, *, size: int = 5, identity: bool = False) -> Engine:
    admin = isinstance(settings, Admin)
    password = (
        settings.db_password
        if isinstance(settings, Admin)
        else settings.runtime_password
    )
    username = "twerz" if admin else "twerz_runtime"
    if identity:
        username = "twerz_identity"
        password = settings.identity_password
    return create_engine(
        URL.create(
            "postgresql+psycopg",
            username=username,
            password=password.get_secret_value(),
            host=settings.db_host,
            port=5432 if settings.db_host == "db" else 55432,
            database=settings.db_name,
        ),
        pool_size=size,
        max_overflow=0,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 2, "options": "-c statement_timeout=3000"},
    )
