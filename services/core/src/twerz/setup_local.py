"""One-time local cluster setup. Never invoked by the application."""

from psycopg import sql
from sqlalchemy import text

from twerz.adapters.database import database
from twerz.config import Admin

if __name__ == "__main__":
    s = Admin()
    if s.env not in ("local", "test"):
        raise SystemExit("Local only")
    with database(s).begin() as c:
        for role, password in (
            ("twerz_runtime", s.runtime_password),
            ("twerz_identity", s.identity_password),
            ("twerz_worker", s.worker_password),
        ):
            if c.scalar(
                text("select 1 from pg_roles where rolname=:role"), {"role": role}
            ):
                continue
            c.exec_driver_sql(
                sql.SQL(
                    "create role {} login nosuperuser nocreatedb nocreaterole noinherit nobypassrls password {}"
                )
                .format(sql.Identifier(role), sql.Literal(password.get_secret_value()))
                .as_string()
                .replace("%", "%%")
            )
        c.exec_driver_sql("revoke create on schema public from public")
        if not c.scalar(text("select 1 from pg_roles where rolname='twerz_schema'")):
            c.exec_driver_sql(
                "create role twerz_schema nologin nosuperuser nocreatedb nocreaterole noinherit nobypassrls"
            )
        if (
            c.scalar(
                text("""select count(*) from pg_roles where rolname in ('twerz_runtime','twerz_schema','twerz_identity','twerz_worker') and
            not (rolsuper or rolcreatedb or rolcreaterole or rolbypassrls or rolreplication or rolinherit)
            and rolcanlogin=(rolname!='twerz_schema')
            and not exists(select from pg_auth_members where member=pg_roles.oid)""")
            )
            != 4
        ):
            raise RuntimeError("Unexpected database privileges")
