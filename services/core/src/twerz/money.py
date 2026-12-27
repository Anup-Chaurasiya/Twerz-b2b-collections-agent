"""Immutable facts for a single business. The caller verifies evidence and approvals."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum
from zoneinfo import ZoneInfo

INDIA = ZoneInfo("Asia/Kolkata")
type ReceiptKey = tuple[str, str]


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise ValueError(reason)


def ids(*values: str) -> None:
    for value in values:
        require(
            type(value) is str and bool(value) and value == value.strip(),
            "invalid_source_id",
        )


def business_day(at: datetime) -> date:
    require(type(at) is datetime and at.utcoffset() == timedelta(0), "expected_utc")
    return at.astimezone(INDIA).date()


def check_key(key: ReceiptKey) -> None:
    require(type(key) is tuple and len(key) == 2, "invalid_receipt_key")
    ids(*key)


@dataclass(frozen=True)
class Paise:
    value: int

    def __post_init__(self) -> None:
        require(type(self.value) is int and self.value >= 0, "invalid_paise")

    @classmethod
    def parse(cls, rupees: str) -> "Paise":
        require(
            type(rupees) is str
            and re.fullmatch(
                r"(?:[0-9]+|[1-9][0-9]?(?:,[0-9]{2})*,[0-9]{3})(?:\.[0-9]{1,2})?",
                rupees,
            )
            is not None,
            "invalid_inr",
        )
        whole, _, fraction = rupees.partition(".")
        return cls(int(whole.replace(",", "")) * 100 + int(fraction.ljust(2, "0")))

    def display(self) -> str:
        whole, rest = divmod(self.value, 100)
        digits = str(whole)
        prefix = re.sub(r"(?<=\d)(?=(?:\d\d)+$)", ",", digits[:-3])
        return "₹" + (prefix + "," if prefix else "") + digits[-3:] + f".{rest:02d}"


def positive(amount: Paise) -> None:
    require(type(amount) is Paise and amount.value > 0, "non_positive_posting")


@dataclass(frozen=True)
class Opening:
    invoice: str
    buyer: str
    as_of: date
    original: Paise
    principal: Paise
    statutory: Paise = Paise(0)

    def __post_init__(self) -> None:
        ids(self.invoice, self.buyer)
        positive(self.original)
        require(
            type(self.as_of) is date and type(self.statutory) is Paise,
            "invalid_snapshot",
        )
        # Opening principal already reflects all payments through the snapshot.
        require(
            type(self.principal) is Paise
            and self.principal.value <= self.original.value,
            "invalid_opening",
        )


@dataclass(frozen=True)
class VerifiedReceipt:
    source: str
    account: str
    value_date: date
    amount: Paise
    bank_time: datetime | None = None

    @property
    def key(self) -> ReceiptKey:
        return self.account, self.source

    def __post_init__(self) -> None:
        ids(self.source, self.account)
        positive(self.amount)
        require(type(self.value_date) is date, "invalid_value_date")
        if self.bank_time is not None:
            require(
                business_day(self.bank_time) == self.value_date, "bank_date_mismatch"
            )


class Kind(Enum):
    # TDS reduces collectible principal as withholding, never as bank cash.
    TDS = "tds"
    FEE = "fee"
    # Discounts are commercial concessions and cannot fulfil a promise.
    DISCOUNT = "discount"
    CREDIT_NOTE = "credit_note"
    WRITE_OFF = "write_off"
    DEBIT_NOTE = "debit_note"


@dataclass(frozen=True)
class Adjustment:
    source: str
    invoice: str
    value_date: date
    amount: Paise
    kind: Kind

    def __post_init__(self) -> None:
        ids(self.source, self.invoice)
        positive(self.amount)
        require(
            type(self.value_date) is date and type(self.kind) is Kind,
            "invalid_adjustment",
        )

    @property
    def signed(self) -> int:
        return self.amount.value if self.kind is Kind.DEBIT_NOTE else -self.amount.value


@dataclass(frozen=True)
class Allocation:
    """An approved share of one verified receipt."""

    source: str
    receipt: ReceiptKey
    invoice: str
    amount: Paise

    def __post_init__(self) -> None:
        ids(self.source, self.invoice)
        check_key(self.receipt)
        positive(self.amount)


@dataclass(frozen=True)
class Reversal:
    source: str
    receipt: ReceiptKey
    at: datetime
    reason: str

    def __post_init__(self) -> None:
        ids(self.source, self.reason)
        check_key(self.receipt)
        business_day(self.at)


@dataclass(frozen=True)
class Promise:
    source: str
    invoice: str
    amount: Paise
    made: datetime
    due: date
    supersedes: str | None = None

    def __post_init__(self) -> None:
        ids(self.source, self.invoice)
        positive(self.amount)
        require(
            type(self.due) is date and self.due >= business_day(self.made),
            "invalid_due_date",
        )
        if self.supersedes is not None:
            ids(self.supersedes)


@dataclass(frozen=True)
class BankTimeEvidence:
    """Verified bank timestamp obtained after a date-only statement."""

    source: str
    receipt: ReceiptKey
    bank_time: datetime

    def __post_init__(self) -> None:
        ids(self.source)
        check_key(self.receipt)
        business_day(self.bank_time)


@dataclass(frozen=True)
class Fulfilment:
    source: str
    allocation: str
    promise: str
    amount: Paise

    def __post_init__(self) -> None:
        ids(self.source, self.allocation, self.promise)
        positive(self.amount)
