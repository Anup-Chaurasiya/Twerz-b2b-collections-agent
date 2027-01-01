"""Privileged maintenance. Keep invitations out of command lines and logs."""

import argparse
import re
import sys
from getpass import getpass

from sqlalchemy import Connection, text

from twerz.adapters.database import database
from twerz.config import Admin, DatabaseSettings, OperatorSettings
from twerz.identity import digest, token


def issue_owner(c: Connection, recipient: str) -> str:
    address = recipient.strip().lower()
    if len(address) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+", address):
        raise ValueError("A valid recipient address is required")
    code = token()
    if not c.scalar(
        text("select invite_first_owner(:email,:code)"),
        {"code": digest(code), "email": address},
    ):
        raise ValueError("A current first-owner invitation already exists")
    return code


def cleanup(c: Connection, batch: int = 250) -> dict[str, int]:
    """Delete a bounded number per table. Audit references use independent UUIDs."""
    if not 1 <= batch <= 1000:
        raise ValueError("Batch must be between 1 and 1000")
    counts = {}
    for table, key in (
        ("challenges", "state"),
        ("sessions", "sid"),
        ("invitations", "token"),
    ):
        days = 7 if table == "invitations" else 0
        result = c.execute(
            text(f"""
            delete from {table} where {key} in (
                select {key} from {table} where expires < now() - :days * interval '1 day'
                order by expires limit :batch for update skip locked
            )
        """),
            {"days": days, "batch": batch},
        )
        counts[table] = result.rowcount
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cleanup", action="store_true")
    args = parser.parse_args()
    settings = (
        OperatorSettings(operator_role="twerz_inviter")
        if DatabaseSettings().env in ("staging", "production")
        else Admin()
    )
    db = database(settings)
    if args.cleanup:
        if isinstance(settings, OperatorSettings):
            raise SystemExit("Use the separate maintenance procedure")
        with db.begin() as c:
            counts = cleanup(c)
        print(counts)
        return
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("Use a private interactive terminal")
    recipient = getpass("First owner email (hidden): ")
    if (
        isinstance(settings, Admin)
        and settings.local_identity
        and recipient.strip().lower()
        not in {
            "owner@example.test",
            "accounts@example.test",
            "viewer@example.test",
        }
    ):
        raise SystemExit("Use a local fixture address")
    try:
        with db.begin() as c:
            code = issue_owner(c, recipient)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print(code)


if __name__ == "__main__":
    main()
