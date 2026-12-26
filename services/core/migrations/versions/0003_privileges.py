"""Confine definer rights to a NOLOGIN table owner."""

from alembic import op

revision = "0003"
down_revision = "0002"

TABLES = (
    "users",
    "roles",
    "businesses",
    "memberships",
    "sessions",
    "challenges",
    "invitations",
    "buyers",
    "verified_contacts",
    "audit_events",
    "outbox",
)
FUNCTIONS = (
    "choices()",
    "current_role_for(uuid)",
    "accept_invite(text,text,text)",
    "enqueue()",
    "remove_access()",
)


def upgrade() -> None:
    op.execute("""
 alter table users enable row level security;
 create policy identity_read on users for select using (
    (issuer=current_setting('app.issuer',true) and subject=current_setting('app.subject',true))
    or id=(select uid from sessions));
 create policy identity_insert on users for insert with check (
    issuer=current_setting('app.issuer',true) and subject=current_setting('app.subject',true));
 revoke update(sid) on sessions from twerz_runtime;
 """)
    for table in TABLES:
        op.execute(f"alter table public.{table} owner to twerz_schema")
    for function in FUNCTIONS:
        op.execute(
            f"alter function public.{function} set search_path=pg_catalog,public,pg_temp"
        )
        op.execute(f"alter function public.{function} owner to twerz_schema")


def downgrade() -> None:
    for function in FUNCTIONS:
        op.execute(f"alter function public.{function} owner to current_user")
        op.execute(
            f"alter function public.{function} set search_path=pg_catalog,public"
        )
    for table in TABLES:
        op.execute(f"alter table public.{table} owner to current_user")
    op.execute("""
 grant update(sid) on sessions to twerz_runtime;
 drop policy identity_insert on users;
 drop policy identity_read on users;
 alter table users disable row level security;
 """)
