"""Bounded CSV contract. Only validated business facts may leave the parser."""

import csv
import io
import re
from datetime import date
from typing import Literal, Self
from uuid import UUID, uuid4

from pydantic import BaseModel

from twerz.money import Opening, Paise, require

LIMIT = 1024 * 1024
MAX_ROWS = 1000
FIELDS = (
    "source_company",
    "buyer_ref",
    "invoice_ref",
    "issued_on",
    "due_on",
    "original_inr",
    "open_inr",
    "as_of",
)
ID = re.compile(r"[\w][\w .#/()-]{0,79}")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class Columns(BaseModel):
    headers: list[str]
    fields: tuple[str, ...] = FIELDS
    mapping: list[int]
    saved: bool


class Problem(BaseModel):
    line: int
    reason: str


class Bill(BaseModel):
    buyer: str
    bill: str
    issued: date
    due: date
    original: str
    principal: str

    @property
    def fy(self) -> int:
        return self.issued.year - int(self.issued.month < 4)

    @property
    def key(self) -> tuple[str, int, str]:
        return (self.buyer, self.fy, self.bill)

    @classmethod
    def parse(cls, values: list[str]) -> tuple[str, date, Self]:
        company, buyer, bill, issued, due, original, principal, as_of = values
        require(
            all(ID.fullmatch(s) and s == s.strip() for s in (company, buyer, bill)),
            "Invalid company, buyer or bill",
        )
        require(
            all(DAY.fullmatch(s) for s in (issued, due, as_of)), "Use YYYY-MM-DD dates"
        )
        start, end, day = map(date.fromisoformat, (issued, due, as_of))
        require(start <= end and start <= day, "Check issue, due and opening dates")
        require(max(len(original), len(principal)) <= 28, "Amount out of range")
        opening = Opening(
            bill, buyer, day, Paise.parse(original), Paise.parse(principal)
        )
        require(opening.original.value < 2**63, "Amount out of range")
        return (
            company,
            day,
            cls(
                buyer=buyer,
                bill=bill,
                issued=start,
                due=end,
                original=str(opening.original.value),
                principal=str(opening.principal.value),
            ),
        )


class Line(BaseModel):
    line: int
    invoice: UUID
    facts: Bill
    current: Bill | None
    status: Literal["new", "unchanged", "difference", "missing", "duplicate"]


class Preview(BaseModel):
    id: UUID
    company: str
    as_of: date
    version: int
    preview_hash: str
    rows: list[Line]
    file_total: str
    tracked_total: str
    source: str | None = None
    cancelled: list[UUID] | None = None
    csv_matches: list[UUID] | None = None


class Invalid(BaseModel):
    errors: list[Problem]


def read_csv(raw: bytes, *, minimum: int = 8) -> tuple[list[str], list[list[str]]]:
    try:
        content = raw.decode("utf-8-sig")
        require(
            not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", content), "Invalid CSV"
        )
        reader = csv.reader(io.StringIO(content, newline=""), strict=True)
        headers = next(reader, [])
        require(
            minimum <= len(headers) <= 32
            and len({h.casefold() for h in headers}) == len(headers)
            and all(ID.fullmatch(h) and h == h.strip() for h in headers),
            "Check CSV headings",
        )
        rows: list[list[str]] = []
        for row in reader:
            require(len(rows) < MAX_ROWS, "Limit the file to 1,000 rows")
            require(
                len(row) <= 32 and all(len(v) <= 256 for v in row),
                "Check column count and cell length",
            )
            rows.append(row)
        require(bool(rows), "No invoices found" if minimum == 8 else "No credits found")
        return headers, rows
    except (UnicodeError, csv.Error):
        raise ValueError("Choose a UTF-8 CSV file") from None


def parse(
    headers: list[str], rows: list[list[str]], mapping: list[int]
) -> Invalid | tuple[str, date, list[tuple[int, Bill]]]:
    require(
        len(mapping) == len(set(mapping)) == len(FIELDS)
        and min(mapping) >= 0
        and max(mapping) < len(headers),
        "Map each field to a different column",
    )
    source: tuple[str, date] | None = None
    seen: dict[tuple[str, int, str], Bill] = {}
    valid = []
    errors = []
    for line, row in enumerate(rows, 2):
        try:
            require(len(row) == len(headers), "Wrong number of fields")
            require(
                not any(
                    v.lstrip().startswith(("=", "+", "-", "@", "<", "\ufeff"))
                    for v in row
                ),
                "Unsafe spreadsheet cell",
            )
            company, day, item = Bill.parse([row[i] for i in mapping])
            require(
                source is None or source == (company, day),
                "Use one company and opening date",
            )
            source = company, day
            require(
                seen.setdefault(item.key, item) == item, "Conflicting duplicate bill"
            )
            valid.append((line, item))
        except ValueError as e:
            # Only return fixed messages. Parser exceptions may contain cell values.
            message = str(e)
            safe = {
                "Wrong number of fields",
                "Unsafe spreadsheet cell",
                "Conflicting duplicate bill",
                "Use one company and opening date",
                "Invalid company, buyer or bill",
                "Use YYYY-MM-DD dates",
                "Check issue, due and opening dates",
                "Amount out of range",
            }
            errors.append(
                Problem(
                    line=line,
                    reason={
                        "invalid_inr": "Invalid INR amount",
                        "invalid_opening": "Open amount exceeds original",
                        "non_positive_posting": "Original must be positive",
                    }.get(
                        message, message if message in safe else "Invalid calendar date"
                    ),
                )
            )
    if errors or source is None:
        return Invalid(errors=errors)
    return *source, valid


def compare(
    incoming: list[tuple[int, Bill]],
    existing: dict[tuple[str, int, str], tuple[UUID, Bill]],
) -> tuple[list[Line], str, str]:
    tracked = sum(int(b.principal) for _, b in existing.values())
    total = 0
    rows = []
    remaining = existing.copy()
    ids: dict[tuple[str, int, str], UUID] = {}
    for line, item in incoming:
        key = item.key
        prior = remaining.pop(key, None)
        current = prior[1] if prior else None
        status: Literal["duplicate", "new", "unchanged", "difference"]
        if key in ids:
            status = "duplicate"
        else:
            total += int(item.principal)
            if prior is None:
                ids[key] = uuid4()
                status = "new"
                tracked += int(item.principal)
            else:
                ids[key] = prior[0]
                status = "unchanged" if current == item else "difference"
        rows.append(
            Line(
                line=line, invoice=ids[key], facts=item, current=current, status=status
            )
        )
    for invoice, old in remaining.values():
        rows.append(
            Line(line=0, invoice=invoice, facts=old, current=old, status="missing")
        )
    return rows, str(total), str(tracked)
