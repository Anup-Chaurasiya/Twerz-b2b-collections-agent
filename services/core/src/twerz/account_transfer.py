"""Privileged, interactive issuance for an independently verified account."""

import sys
from getpass import getpass

from sqlalchemy import Connection, text

from twerz.adapters.database import database
from twerz.config import MigrationSettings
from twerz.identity import digest, token


def issue(c: Connection, issuer: str, subject: str, email: str) -> str:
    ticket = token()
    uid = c.scalar(
        text("""
        insert into account_transfers(ticket,uid,legacy_sid,expires)
        select :ticket,u.id,s.sid,least(s.expires,clock_timestamp()+interval '10 minutes')
          from users u join sessions s on s.uid=u.id
          join login_factors f on f.issuer=u.issuer and f.principal=u.subject
         where u.issuer=:issuer and u.subject=:subject and lower(s.email)=:address
           and u.issuer not in ('local-fixture','https://accounts.google.com')
           and s.mfa and f.enrolled is not null
           and s.expires>clock_timestamp()
           and exists(select from factor_events e where e.handle=f.handle
                    and e.event in ('enrolled','verified')
                    and e.happened>clock_timestamp()-interval '10 minutes')
         order by s.expires desc limit 1 returning uid
    """),
        {
            "ticket": digest(ticket),
            "issuer": issuer,
            "subject": subject,
            "address": email.strip().lower(),
        },
    )
    if not uid:
        raise ValueError(
            "Require the exact legacy identity and a fresh verified sign-in"
        )
    c.execute(
        text(
            "delete from account_transfers where uid=:u and ticket<>:t and used_at is null"
        ),
        {"u": uid, "t": digest(ticket)},
    )
    return ticket


def main() -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("Use a private terminal")
    settings = MigrationSettings()
    issuer = getpass("Exact previous issuer: ").strip()
    subject = getpass("Exact previous subject: ").strip()
    email = getpass("Verified address: ")
    if (
        input(
            f"Type transfer to confirm verified account on {settings.env} port {settings.db_port}: "
        )
        != "transfer"
    ):
        raise SystemExit("Cancelled")
    try:
        with database(settings).begin() as c:
            ticket = issue(c, issuer, subject, email)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print("Single-use transfer code (private, expires within ten minutes):", ticket)


if __name__ == "__main__":
    main()
