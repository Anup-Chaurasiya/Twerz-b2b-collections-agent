"""Request-local automatic ledger builder. Never shared between transactions.

Use Ledger's posting validation and attribution rules. The journal owns the
builder and discards it on any error. Prepared receipts use a separate view.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import cast

from twerz.ledger import Event, Ledger, identity
from twerz.money import (
    Adjustment,
    Allocation,
    BankTimeEvidence,
    Opening,
    Promise,
    ReceiptKey,
    Reversal,
    VerifiedReceipt,
    business_day,
    require,
)


@dataclass(frozen=True)
class Replay(Ledger):
    _log: list[Event] = field(default_factory=list, init=False)
    _seen: dict[tuple[type[object], str | ReceiptKey], Event] = field(
        default_factory=dict, init=False
    )
    _rows_by_id: dict[str, Opening] = field(default_factory=dict, init=False)
    _balances: dict[str, int] = field(default_factory=dict, init=False)
    _available: dict[ReceiptKey, int] = field(default_factory=dict, init=False)
    _splits: dict[ReceiptKey, list[Allocation]] = field(
        default_factory=dict, init=False
    )
    _stamps: dict[ReceiptKey, datetime] = field(default_factory=dict, init=False)
    _cancelled: dict[ReceiptKey, date] = field(default_factory=dict, init=False)
    _promises: dict[str, Promise] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        super().__post_init__()
        for opening in self.openings:
            self._rows_by_id[opening.invoice] = opening
            self._balances[opening.invoice] = opening.principal.value

    def preview(self, key: ReceiptKey, invoices: list[str]) -> "Replay":
        require(key not in self._available, "conflicting_duplicate")
        draft = Replay(tuple(self._opening(i) for i in invoices))
        for i in invoices:
            draft._balances[i] = self.balance(i)
        return draft

    def _ordered(self) -> Iterable[Event]:
        return self._log

    def _opening(self, invoice: str) -> Opening:
        if invoice not in self._rows_by_id:
            raise ValueError("unknown_invoice")
        return self._rows_by_id[invoice]

    def _get[T: Event](self, cls: type[T], key: ReceiptKey | str) -> T:
        row = self._seen.get((cls, key))
        if row is None:
            raise ValueError("unknown_" + cls.__name__.lower())
        return cast(T, row)

    def _reversed(self, key: ReceiptKey, cutoff: date | None = None) -> bool:
        day = self._cancelled.get(key)
        return day is not None and (cutoff is None or day <= cutoff)

    def _bank_time(self, receipt: VerifiedReceipt) -> datetime | None:
        return receipt.bank_time or self._stamps.get(receipt.key)

    def balance(self, invoice: str) -> int:
        self._opening(invoice)
        return self._balances[invoice]

    def unapplied(self, key: ReceiptKey) -> int:
        return self._available[key]

    def _latest(self, invoice: str) -> Promise | None:
        return self._promises.get(invoice)

    def append(
        self,
        event: VerifiedReceipt
        | Allocation
        | BankTimeEvidence
        | Adjustment
        | Promise
        | Reversal,
    ) -> None:
        key = (type(event), identity(event))
        require(key not in self._seen, "conflicting_duplicate")
        self._validate(event)
        self._seen[key] = event
        self._log.append(event)
        match event:
            case Promise():
                self._promises[event.invoice] = event
            case VerifiedReceipt():
                self._available[event.key] = event.amount.value
            case Allocation():
                self._available[event.receipt] -= event.amount.value
                self._balances[event.invoice] -= event.amount.value
                self._splits.setdefault(event.receipt, []).append(event)
            case BankTimeEvidence():
                self._stamps[event.receipt] = event.bank_time
            case Reversal():
                self._available[event.receipt] = 0
                self._cancelled[event.receipt] = business_day(event.at)
                for split in self._splits.get(event.receipt, []):
                    self._balances[split.invoice] += split.amount.value
            case Adjustment():
                self._balances[event.invoice] += event.signed
