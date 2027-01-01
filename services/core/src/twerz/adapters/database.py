from sqlalchemy import URL, Engine, create_engine

from twerz.config import (
    Admin,
    MigrationSettings,
    OperatorSettings,
    Settings,
    WorkerSettings,
)


def database(
    settings: Settings | WorkerSettings | MigrationSettings | OperatorSettings,
    *,
    size: int = 5,
    identity: bool = False,
) -> Engine:
    options = "-c statement_timeout=3000"
    if isinstance(settings, WorkerSettings):
        # Reads and staged publication can span thousands of rows. Keep
        # contention bounded independently of the CPU/statement budget.
        options = "-c lock_timeout=1500 -c statement_timeout=12000 -c transaction_timeout=25000"
        username, password = "twerz_worker", settings.worker_password
    elif isinstance(settings, OperatorSettings):
        username, password = settings.operator_role, settings.operator_password
    elif isinstance(settings, MigrationSettings):
        username, password = "twerz", settings.db_password
    elif identity:
        username, password = "twerz_identity", settings.identity_password
    elif isinstance(settings, Admin):
        username, password = "twerz", settings.db_password
    else:
        username, password = "twerz_runtime", settings.runtime_password
    return create_engine(
        URL.create(
            "postgresql+psycopg",
            username=username,
            password=password.get_secret_value(),
            host=settings.db_host,
            port=5432 if settings.db_host == "db" else settings.db_port,
            database=settings.db_name,
        ),
        pool_size=size,
        max_overflow=0,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "connect_timeout": 10 if settings.env == "production" else 2,
            # psycopg decodes timestamptz in the session zone. Apply IST only
            # when deriving a business day, even on a non-UTC database host.
            "options": options + " -c timezone=UTC",
            **(
                {"sslmode": "verify-full", "sslrootcert": "/run/tls/db-ca.pem"}
                if settings.env in ("staging", "production")
                else {}
            ),
        },
    )
