"""Immutable mock exports. No XML, network, credentials or live company data."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from twerz.books import Bill

type Source = Literal["fixture-a", "fixture-b"]
type Revision = Literal[1, 2, 3, 4, 5]
COMPANIES = {"fixture-a": "DEMO", "fixture-b": "DEMO-B"}


class SourceBill(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    ledger: str
    voucher: str
    reference: str
    fy: int
    alteration: int
    issued: str
    due: str
    original: str
    outstanding: str
    currency: str = "INR"
    mode: str = "bill"
    cancelled: bool = False

    def map_bill(self, company: str, as_of: str) -> Bill:
        if (
            not self.ledger
            or not self.voucher
            or not self.reference
            or self.alteration < 1
        ):
            raise ValueError("Missing source identity")
        if self.mode != "bill":
            raise ValueError(
                {
                    "on_account": "On-account receipt",
                    "advance": "Advance",
                    "credit": "Credit note",
                    "split": "Split voucher",
                }.get(self.mode, "Unsupported mode")
            )
        if self.currency != "INR":
            raise ValueError("Non-INR currency")
        if self.outstanding.startswith("-"):
            raise ValueError("Negative balance")
        try:
            _, _, bill = Bill.parse(
                [
                    company,
                    self.ledger,
                    self.reference,
                    self.issued,
                    self.due,
                    self.original,
                    self.outstanding,
                    as_of,
                ]
            )
        except ValueError:
            raise ValueError("Check amounts, precision or dates") from None
        if bill.fy != self.fy:
            raise ValueError("Financial year mismatch")
        return bill


class Export(BaseModel):
    model_config = ConfigDict(frozen=True)
    source: Source
    revision: Revision
    observed: datetime
    rows: tuple[SourceBill, ...]


def snapshot(source: Source, revision: Revision) -> Export:
    """Different versions of the same synthetic company. Source time is immutable."""
    a = SourceBill(
        ledger="A",
        voucher="V1",
        reference="DEMO-240",
        fy=2026,
        alteration=1,
        issued="2026-11-02",
        due="2026-12-02",
        original="240000.00",
        outstanding="240000.00",
    )
    b = SourceBill(
        ledger="B",
        voucher="V2",
        reference="DEMO-080",
        fy=2026,
        alteration=1,
        issued="2026-11-05",
        due="2026-12-05",
        original="80000.00",
        outstanding="70000.00",
    )
    c = SourceBill(
        ledger="C",
        voucher="V3",
        reference="DEMO-030",
        fy=2026,
        alteration=1,
        issued="2026-11-07",
        due="2026-12-07",
        original="30000.00",
        outstanding="30000.00",
    )
    rows = [a, b, c]
    if revision >= 2:
        rows[1] = b.model_copy(update={"alteration": 2, "outstanding": "40000.00"})
    if revision == 3:
        rows = [a.model_copy(update={"cancelled": True, "alteration": 2}), rows[1]]
    if revision == 4:
        for i, change in enumerate(
            [
                {"ledger": ""},
                {"mode": "on_account"},
                {"mode": "advance"},
                {"mode": "credit"},
                {"currency": "USD"},
                {"outstanding": "-1"},
                {"mode": "other"},
                {"outstanding": "3.001"},
                {"reference": "DEMO-240"},
            ]
        ):
            rows.append(
                a.model_copy(
                    update={"reference": f"TEST-{i}", "voucher": f"EX-{i}", **change}
                )
            )
        for ref in ("SPLIT-1", "SPLIT-2"):
            rows.append(c.model_copy(update={"reference": ref, "voucher": "V4"}))
    if revision == 5:
        rows[0] = a.model_copy(update={"alteration": 3})
        rows.append(
            b.model_copy(
                update={
                    "voucher": "V0",
                    "issued": "2025-11-05",
                    "due": "2025-12-05",
                    "fy": 2025,
                }
            )
        )
    return Export(
        source=source,
        revision=revision,
        observed=datetime(2026, 12, (14, 18, 19, 20, 21)[revision - 1], 8, tzinfo=UTC),
        rows=tuple(rows),
    )
