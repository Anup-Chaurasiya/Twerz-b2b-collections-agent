"""Private, read-only control check against separately exported synthetic books."""

import argparse
import csv
import io
import re
import sys
from datetime import date
from http.client import HTTPException
from pathlib import Path
from time import monotonic
from uuid import uuid4
from xml.etree.ElementTree import ParseError

from twerz.daily import GUID, Report
from twerz.money import require
from twerz.tally_xml import snapshot

VERSION = "6.2"
HEADER = "release,guid,as_of,voucher,status,ledger,fy,reference,issued,due,original_paise,open_paise"


def compare(report: Report, raw: bytes) -> dict[str, int]:
    """Compare exact records. Never emit identities or amounts to diagnostics."""
    require(len(raw) <= 1048576, "Oversize control")
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    require(next(reader, []) == HEADER.split(","), "Invalid header")
    expected = {}
    cancelled = set()
    for n, line in enumerate(reader, 1):
        require(
            n <= 2000
            and len(line) == 12
            and line[:3] == [VERSION, report.guid, report.day.isoformat()],
            "Invalid scope",
        )
        voucher, status, *facts = line[3:]
        require(
            bool(re.fullmatch(GUID, voucher))
            and voucher not in expected
            and voucher not in cancelled,
            "Duplicate control",
        )
        if status == "cancelled":
            require(not any(facts), "Unexpected fields")
            cancelled.add(voucher)
        else:
            require(
                status == "bill"
                and all(facts)
                and all(re.fullmatch("[0-9]{1,19}", v) for v in facts[-2:]),
                "Invalid control",
            )
            expected[voucher] = tuple(facts)
    require(bool(expected or cancelled), "Empty control")
    actual = {
        x.voucher: (
            x.ledger,
            str(b.fy),
            x.reference,
            x.issued,
            x.due,
            b.original,
            b.principal,
        )
        for x, (_, b) in zip(report.bills, report.validate_rows("Control"), strict=True)
    }
    return {
        "bills": len(actual),
        "cancelled": len(report.cancellations),
        "missing": len(expected.keys() - actual.keys()),
        "unexpected": len(actual.keys() - expected.keys()),
        "different": sum(
            actual[k] != expected[k] for k in actual.keys() & expected.keys()
        ),
        "cancellation_errors": len(cancelled ^ report.cancellations.keys()),
        "total_errors": sum(
            sum(int(row[index]) for row in actual.values())
            != sum(int(row[index]) for row in expected.values())
            for index in (-2, -1)
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("control", type=Path)
    parser.add_argument("--guid", required=True)
    parser.add_argument("--day", required=True, type=date.fromisoformat)
    parser.add_argument("--xml-port", default=9000, type=int)
    args = parser.parse_args()
    start = monotonic()
    try:
        require(
            1024 <= args.xml_port <= 65535 and bool(re.fullmatch(GUID, args.guid)),
            "Check configuration",
        )
        with args.control.open("rb") as f:
            raw = f.read(1048577)
        result = compare(snapshot(args.xml_port, args.day, uuid4(), args.guid), raw)
    except (OSError, ValueError, OverflowError, csv.Error, ParseError, HTTPException):
        sys.exit("Control or source invalid. Check the profile and export.")
    print(
        f"TallyPrime {VERSION} candidate · {args.day} · {(monotonic() - start) / 60:.3f} min",
        result,
    )
    if any(value for k, value in result.items() if k not in ("bills", "cancelled")):
        sys.exit(1)


if __name__ == "__main__":
    main()
