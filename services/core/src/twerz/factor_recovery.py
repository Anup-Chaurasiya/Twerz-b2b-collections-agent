"""Approve one pending sign-in after independent identity and authority review."""

import re
import sys
from getpass import getpass
from uuid import UUID

from sqlalchemy import Connection, text

from twerz.adapters.database import database
from twerz.config import OperatorSettings


def approve(c: Connection, uid: UUID, reference: str, case: UUID) -> bool:
    if not re.fullmatch("[0-9a-f]{24}", reference):
        return False
    return bool(
        c.scalar(
            text("select approve_recovery(:uid,:ref,:review)"),
            {"uid": uid, "ref": reference, "review": case},
        )
    )


def main() -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("Use a private interactive terminal")
    settings = OperatorSettings(operator_role="twerz_recovery")
    try:
        uid = UUID(getpass("Independently verified customer user UUID: ").strip())
        case = UUID(getpass("Approved review UUID: ").strip())
    except ValueError:
        raise SystemExit("Check the private review record") from None
    ref = getpass("Current sign-in reference: ").strip()
    if (
        input(
            f"Type recover to revoke sessions and approve replacement on {settings.env}: "
        )
        != "recover"
    ):
        raise SystemExit("Cancelled")
    with database(settings).begin() as c:
        if not approve(c, uid, ref, case):
            raise SystemExit(
                "No eligible pending sign-in. Verify the review and restart."
            )
    print(
        "Sessions revoked. Finish setup in the original browser before sign-in expires."
    )


if __name__ == "__main__":
    main()
