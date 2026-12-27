"""Deterministic evidence for review. No rule authorises an allocation."""

import re
from collections import Counter
from datetime import date
from functools import lru_cache
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from twerz.books import DAY, ID, Problem, read_csv
from twerz.collections import Journal
from twerz.money import Paise, require

FIELDS = ["account_ref", "external_txn_id", "value_date", "amount_inr", "narration"]
OPTIONAL = {"reference", "booked_date", "invoice_ref", "buyer_ref"}


class BankRow(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    line: int
    transaction: str
    day: date
    booked: date
    amount: str
    narration: str
    reference: str
    invoice_ref: str
    buyer_ref: str
    status: Literal["new", "duplicate", "existing", "conflict", "missing ID"] = "new"
    confidence: Literal["strong", "review", "ambiguous", "unmatched"] = "unmatched"
    reasons: list[str] = []
    candidates: list[UUID] = []

    def facts(self) -> tuple[object, ...]:
        return (
            self.day,
            self.booked,
            self.amount,
            self.reference,
            self.narration,
            self.invoice_ref,
            self.buyer_ref,
        )


class BankPreview(BaseModel):
    id: UUID
    version: int
    preview_hash: str
    account: str
    company: str
    bound: bool
    rows: list[BankRow]
    errors: list[Problem]
    total: str


def parse(raw: bytes, today: date) -> tuple[str, list[BankRow], list[Problem]]:
    headers, records = read_csv(raw, minimum=len(FIELDS))
    require(
        set(FIELDS) <= set(headers) <= set(FIELDS) | OPTIONAL,
        "Check the bank CSV headings",
    )
    rows = []
    errors = []
    account = ""
    for line, values in enumerate(records, 2):
        try:
            require(len(values) == len(headers), "Check column count")
            fields = dict(zip(headers, values, strict=True))
            acc = fields["account_ref"]
            txn = fields["external_txn_id"]
            require(
                bool(ID.fullmatch(acc))
                and acc == acc.strip()
                and (not account or acc == account),
                "Use one valid account per file",
            )
            require(
                all(
                    not s or (ID.fullmatch(s) and s == s.strip())
                    for s in (
                        txn,
                        fields.get("buyer_ref"),
                        fields.get("invoice_ref"),
                        fields.get("reference"),
                    )
                ),
                "Check transaction and references",
            )
            day = fields["value_date"]
            booked = fields.get("booked_date", day)
            require(
                all(DAY.fullmatch(d) for d in (day, booked)), "Use YYYY-MM-DD dates"
            )
            try:
                value, posting = map(date.fromisoformat, (day, booked))
                amount = Paise.parse(fields["amount_inr"]).value
            except ValueError:
                raise ValueError("Check dates and INR amount") from None
            require(max(value, posting) <= today, "Check future dates")
            require(0 < amount < 10**28, "Use a positive INR credit")
            account = acc
            rows.append(
                BankRow(
                    line=line,
                    transaction=txn,
                    day=value,
                    booked=posting,
                    amount=str(amount),
                    narration=fields["narration"],
                    reference=fields.get("reference", ""),
                    buyer_ref=fields.get("buyer_ref", ""),
                    invoice_ref=fields.get("invoice_ref", ""),
                )
            )
        except ValueError as exc:
            errors.append(Problem(line=line, reason=str(exc)))
    return account, rows, errors


@lru_cache(maxsize=2048)
def token(label: str) -> re.Pattern[str]:
    return re.compile(r"(?<![\w/-])" + re.escape(label) + r"(?![\w/-])", re.IGNORECASE)


def mentions(label: str, content: str) -> bool:
    return bool(label and token(label).search(content))


def suggest(row: BankRow, balances: dict[UUID, int], j: Journal) -> None:
    signals: dict[UUID, list[str]] = {}
    amounts = []
    claims = {
        e.invoice
        for e in j.pending.values()
        if e.action == "claim"
        and (
            mentions(row.reference, e.evidence) or mentions(row.transaction, e.evidence)
        )
    }
    content = f"{row.reference} {row.narration}"
    amount = int(row.amount)
    for i, balance in balances.items():
        b = j.rows[i]
        if row.day <= b.as_of or row.booked < b.issued or not balance:
            continue
        evidence = []
        if mentions(b.bill, content) or row.invoice_ref == b.bill:
            evidence.append("invoice")
        if mentions(b.buyer, content) or row.buyer_ref == b.buyer:
            evidence.append("buyer")
        if i in claims:
            evidence.append("claim reference")
        if evidence:
            signals[i] = evidence
        # A difference within 1% can only prompt a check, never a suggestion.
        if abs(balance - amount) * 100 <= balance:
            amounts.append(i)
    if not signals:
        row.candidates = amounts
        row.confidence = "ambiguous" if amounts else "unmatched"
        row.reasons = [
            "Within 1% of open balance · Amount alone cannot identify a buyer"
            if amounts
            else "No matching invoice, buyer or claim reference"
        ]
        return
    # A buyer may have several open bills. A specific invoice narrows those
    # choices only when the other evidence agrees.
    specific = [
        i for i, v in signals.items() if "invoice" in v or "claim reference" in v
    ]
    if len(specific) == 1 and all(j.related(i, specific[0]) for i in signals):
        signals = {specific[0]: signals[specific[0]]}
    row.candidates = list(signals)
    row.confidence = "review"
    for i, why in signals.items():
        bill = j.rows[i]
        row.reasons.append(f"{bill.bill} · {', '.join(why)} · after opening")
    if len(signals) > 1:
        row.confidence = "ambiguous"
        row.reasons.append("Competing invoice or buyer evidence")
        return
    i = next(iter(signals))
    bill = j.rows[i]
    inconsistent = (row.buyer_ref and row.buyer_ref != bill.buyer) or (
        row.invoice_ref and row.invoice_ref != bill.bill
    )
    if row.booked <= bill.as_of:
        row.confidence = "ambiguous"
        row.reasons.append("Booked on or before the opening snapshot")
    elif inconsistent or amount > balances[i]:
        row.confidence = "ambiguous"
        row.reasons.append("Check references or excess amount")
    else:
        row.reasons.append(
            "Exact balance" if amount == balances[i] else "Partial payment"
        )
        if (
            "invoice" in signals[i]
            and len(signals[i]) > 1
            and bill.bill.casefold() != bill.buyer.casefold()
        ):
            row.confidence = "strong"


def compare(
    rows: list[BankRow],
    existing: dict[str, BankRow],
    known: dict[str, tuple[date | None, str | None]],
    pending: list[BankRow],
) -> str:
    seen: dict[str, BankRow] = {}
    collisions = Counter(i for r in pending for i in r.candidates)
    for row in rows:
        key = row.transaction
        if not key:
            row.status = "missing ID"
            row.confidence = "ambiguous"
            row.reasons.append("Verify the stable transaction ID before importing")
            if any(
                r.facts() == row.facts()
                for r in [*existing.values(), *rows]
                if r is not row
            ):
                row.reasons.append(
                    "Possible duplicate by date, reference, amount and narration"
                )
            continue
        prior = seen.get(key)
        if prior:
            if prior.facts() != row.facts() or prior.status == "conflict":
                prior.status = row.status = "conflict"
            else:
                row.status = "duplicate"
            continue
        seen[key] = row
        if key in existing:
            row.status = (
                "existing" if existing[key].facts() == row.facts() else "conflict"
            )
        else:
            if key in known:
                if known[key] != (row.day, row.amount):
                    row.status = "conflict"
                    continue
                row.reasons.append("Already recorded manually · link evidence once")
            collisions.update(row.candidates)
    for row in rows:
        if row.transaction and seen[row.transaction].status == "conflict":
            row.status = "conflict"
            row.confidence = "ambiguous"
            row.reasons.append("Transaction ID has different evidence")
        elif row.status != "existing" and any(
            collisions[i] > 1 for i in row.candidates
        ):
            row.confidence = "ambiguous"
            row.reasons.append("Several credits point to the same invoice")
    return str(sum(int(r.amount) for r in seen.values() if r.status != "conflict"))
