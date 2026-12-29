"""Manage one dedicated staff account from a privileged private terminal."""

import argparse
import sys
from getpass import getpass

from sqlalchemy import Connection, text

from twerz.adapters.database import database
from twerz.config import Admin


def set_role(
    c: Connection, issuer: str, subject: str, grant: bool, reason: str
) -> bool:
    if not issuer.startswith("https://") or not subject.strip():
        raise ValueError("A managed issuer and exact provider subject are required")
    if not 1 <= len(reason.strip()) <= 180:
        raise ValueError("Enter a short, non-sensitive reason")
    uid = c.scalar(
        text("select id from users where issuer=:issuer and subject=:sub for update"),
        {"issuer": issuer, "sub": subject},
    )
    if not uid:
        raise ValueError("No matching signed-in account")
    if grant and not c.scalar(
        text("""select has_factor(:issuer,:sub)
            and not exists(select from memberships where uid=:uid)"""),
        {"uid": uid, "issuer": issuer, "sub": subject},
    ):
        raise ValueError(
            "Use a dedicated staff identity with an enrolled second factor"
        )
    c.execute(
        text("select set_config('app.role_reason',:reason,true)"),
        {"reason": reason.strip()},
    )
    # Lock sessions before the role, as the API does. A new grant must never
    # elevate an already open browser session.
    c.execute(text("select 1 from sessions where uid=:uid for update"), {"uid": uid})
    result = c.execute(
        text(
            "insert into platform_admins(uid) values(:uid) on conflict do nothing"
            if grant
            else "delete from platform_admins where uid=:uid"
        ),
        {"uid": uid},
    )
    if not result.rowcount:
        return False
    c.execute(text("delete from sessions where uid=:uid"), {"uid": uid})
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("grant", "revoke"))
    args = parser.parse_args()
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("Run in a private interactive terminal")
    settings = Admin()
    if settings.local_identity or not settings.issuer:
        raise SystemExit("Use the managed identity configuration")
    subject = getpass("Provider subject (hidden): ")
    reason = getpass("Non-sensitive audit reason (hidden): ")
    if input(f"Type {args.operation} to confirm on {settings.env}: ") != args.operation:
        raise SystemExit("Cancelled")
    try:
        with database(settings).begin() as c:
            changed = set_role(
                c, settings.issuer, subject, args.operation == "grant", reason
            )
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print(
        "Access updated. Sign in again."
        if changed
        else "Role already in requested state."
    )


if __name__ == "__main__":
    main()
