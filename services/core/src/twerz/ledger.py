"""Pure projections over one business's ordered facts. No action authorises contact."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from enum import StrEnum

from .money import (
    Adjustment,
    Allocation,
    BankTimeEvidence,
    Fulfilment,
    Opening,
    Promise,
    ReceiptKey,
    Reversal,
    VerifiedReceipt,
    business_day,
    require,
)

type Clock = Callable[[], datetime]
type Event = (
    VerifiedReceipt
    | Allocation
    | Adjustment
    | Reversal
    | Promise
    | Fulfilment
    | BankTimeEvidence
)


class Action(StrEnum):
    REFRESH = "review_books"
    RESOLVE = "resolve_issue"
    VERIFY = "verify_claim"
    CLOSED = "closed"
    WAIT = "wait_for_commitment"
    REVIEW_MISS = "review_shortfall"
    REVIEW_INVOICE = "review_invoice"


class Reason(StrEnum):
    STALE = "stale_books"
    BUYER_HOLD = "buyer_hold"
    HOLD = "invoice_hold"
    CLAIM = "claim_pending"
    ZERO = "zero_balance"
    ACTIVE = "active_promise"
    SHORT = "promise_shortfall"
    OPEN = "open_principal"


@dataclass(frozen=True)
class Review:
    stale: bool = False
    hold: bool = False
    claim_pending: bool = False
    buyer_hold: bool = False


def identity(event: Event) -> ReceiptKey | str:
    return event.key if isinstance(event, VerifiedReceipt) else event.source


@dataclass(frozen=True)
class Ledger:
    openings: tuple[Opening, ...]
    events: tuple[Event, ...] = field(default=(), init=False)

    def __post_init__(self) -> None:
        require(
            type(self.openings) is tuple
            and all(type(o) is Opening for o in self.openings),
            "invalid_openings",
        )
        require(
            len({o.invoice for o in self.openings}) == len(self.openings),
            "duplicate_opening",
        )

    @property
    def version(self) -> int:
        return len(self.events)

    def _opening(self, invoice: str) -> Opening:
        for row in self.openings:
            if row.invoice == invoice:
                return row
        raise ValueError("unknown_invoice")

    def _rows[T: Event](self, cls: type[T]) -> tuple[T, ...]:
        return tuple(e for e in self.events if isinstance(e, cls))

    def _get[T: Event](self, cls: type[T], key: ReceiptKey | str) -> T:
        for row in self._rows(cls):
            if identity(row) == key:
                return row
        raise ValueError("unknown_" + cls.__name__.lower())

    def _reversed(self, key: ReceiptKey, cutoff: date | None = None) -> bool:
        # A linked reversal cancels cash and all its splits, without rewriting
        # assessments for business dates before the reversal.
        return any(
            r.receipt == key and (cutoff is None or business_day(r.at) <= cutoff)
            for r in self._rows(Reversal)
        )

    def unapplied(self, key: ReceiptKey) -> int:
        receipt = self._get(VerifiedReceipt, key)
        if self._reversed(key):
            return 0
        return receipt.amount.value - sum(
            a.amount.value for a in self._rows(Allocation) if a.receipt == key
        )

    def balance(self, invoice: str) -> int:
        opening = self._opening(invoice)
        changes = sum(a.signed for a in self._rows(Adjustment) if a.invoice == invoice)
        paid = sum(
            a.amount.value
            for a in self._rows(Allocation)
            if a.invoice == invoice and not self._reversed(a.receipt)
        )
        return opening.principal.value + changes - paid

    def _latest(self, invoice: str) -> Promise | None:
        return next(
            (p for p in reversed(self._rows(Promise)) if p.invoice == invoice), None
        )

    def _ordered(self) -> Iterable[Event]:
        return self.events

    def automatic_credits(
        self, cutoff: date | None = None, *, at_due: bool = False
    ) -> dict[str, tuple[str, int]]:
        """Allocate eligible cash by value date within the promise active at posting.

        This projection is for the automatic journal only. Explicit Fulfilment
        events remain a separate, manually allocated ledger mode.
        """
        active: dict[str, Promise] = {}
        receipts: dict[ReceiptKey, VerifiedReceipt] = {}
        candidates: list[tuple[date, str, Promise, int]] = []
        for event in self._ordered():
            if isinstance(event, Promise):
                active[event.invoice] = event
            elif isinstance(event, VerifiedReceipt):
                receipts[event.key] = event
            elif isinstance(event, Allocation) and event.invoice in active:
                p = active[event.invoice]
                r = receipts[event.receipt]
                limit = p.due if at_due else cutoff
                if (limit and r.value_date > limit) or self._reversed(r.key, limit):
                    continue
                if self._after_promise(r, p):
                    candidates.append(
                        (r.value_date, event.source, p, event.amount.value)
                    )
        left: dict[str, int] = {}
        credits = {}
        for _, source, p, value in sorted(candidates, key=lambda row: row[:2]):
            available = left.get(p.source, p.amount.value)
            paid = min(available, value)
            if paid:
                credits[source] = (p.source, paid)
                left[p.source] = available - paid
        return credits

    def _after_promise(self, r: VerifiedReceipt, p: Promise) -> bool:
        made = business_day(p.made)
        stamp = self._bank_time(r)
        return r.value_date > made or (
            r.value_date == made and stamp is not None and stamp > p.made
        )

    def remaining_at(self, promise: str, cutoff: date | None) -> int:
        p = self._get(Promise, promise)
        total = p.amount.value
        for f in self._rows(Fulfilment):
            if f.promise != p.source:
                continue
            key = self._get(Allocation, f.allocation).receipt
            if (
                cutoff is not None
                and self._get(VerifiedReceipt, key).value_date > cutoff
            ):
                continue
            if not self._reversed(key, cutoff):
                total -= f.amount.value
        return total

    def shortfall(self, promise: str) -> int:
        return self.remaining_at(promise, None)

    def missed(self, promise: str, clock: Clock) -> int | None:
        p = self._get(Promise, promise)
        if business_day(clock()) <= p.due:
            return None
        return self.remaining_at(promise, p.due)

    def review(self, invoice: str, state: Review, clock: Clock) -> Action:
        return self.decisions(invoice, state, clock)[0][1]

    def decisions(
        self, invoice: str, state: Review, clock: Clock
    ) -> tuple[tuple[Reason, Action], ...]:
        """Highest priority first. Keep concurrent issues visible even at zero."""
        balance = self.balance(invoice)
        issues: list[tuple[Reason, Action]] = []
        if state.stale:
            issues.append((Reason.STALE, Action.REFRESH))
        if state.buyer_hold:
            issues.append((Reason.BUYER_HOLD, Action.RESOLVE))
        if state.hold:
            issues.append((Reason.HOLD, Action.RESOLVE))
        if state.claim_pending:
            issues.append((Reason.CLAIM, Action.VERIFY))
        if balance == 0:
            issues.append((Reason.ZERO, Action.CLOSED))
        if issues:
            return tuple(issues)
        p = self._latest(invoice)
        if p and self.shortfall(p.source):
            if business_day(clock()) <= p.due:
                return ((Reason.ACTIVE, Action.WAIT),)
            return ((Reason.SHORT, Action.REVIEW_MISS),)
        return ((Reason.OPEN, Action.REVIEW_INVOICE),)

    def post(self, event: Event, *, expected_version: int | None = None) -> "Ledger":
        require(
            isinstance(
                event,
                (
                    VerifiedReceipt,
                    BankTimeEvidence,
                    Allocation,
                    Adjustment,
                    Reversal,
                    Promise,
                    Fulfilment,
                ),
            ),
            "invalid_event",
        )
        for old in self.events:
            if type(old) is type(event) and identity(old) == identity(event):
                require(old == event, "conflicting_duplicate")
                return self
        if expected_version is not None:
            require(
                type(expected_version) is int and self.version == expected_version,
                "version_conflict",
            )
        self._validate(event)
        updated = replace(self)
        object.__setattr__(updated, "events", (*self.events, event))
        return updated

    def _bank_time(self, receipt: VerifiedReceipt) -> datetime | None:
        return receipt.bank_time or next(
            (
                e.bank_time
                for e in self._rows(BankTimeEvidence)
                if e.receipt == receipt.key
            ),
            None,
        )

    def _validate(self, event: Event) -> None:
        match event:
            case BankTimeEvidence():
                receipt = self._get(VerifiedReceipt, event.receipt)
                require(
                    not self._reversed(event.receipt)
                    and self._bank_time(receipt) is None
                    and business_day(event.bank_time) == receipt.value_date,
                    "invalid_bank_evidence",
                )
            case Allocation():
                receipt = self._get(VerifiedReceipt, event.receipt)
                require(
                    receipt.value_date > self._opening(event.invoice).as_of,
                    "already_in_opening",
                )
                require(
                    event.amount.value <= self.unapplied(event.receipt),
                    "insufficient_cash",
                )
                require(
                    event.amount.value <= self.balance(event.invoice), "overallocated"
                )
            case Adjustment():
                require(
                    event.value_date > self._opening(event.invoice).as_of,
                    "already_in_opening",
                )
                require(
                    self.balance(event.invoice) + event.signed >= 0, "negative_balance"
                )
            case Reversal():
                receipt = self._get(VerifiedReceipt, event.receipt)
                require(not self._reversed(event.receipt), "already_reversed")
                bank_time = self._bank_time(receipt)
                require(
                    business_day(event.at) >= receipt.value_date
                    and (bank_time is None or event.at >= bank_time),
                    "invalid_reversal_date",
                )
            case Promise():
                require(
                    business_day(event.made) >= self._opening(event.invoice).as_of,
                    "before_opening",
                )
                require(
                    event.amount.value <= self.balance(event.invoice), "excess_promise"
                )
                prior = self._latest(event.invoice)
                if prior:
                    require(event.made >= prior.made, "out_of_order")
                    require(
                        event.supersedes == prior.source
                        or (
                            event.supersedes is None
                            and self.shortfall(prior.source) == 0
                        ),
                        "ambiguous_promise",
                    )
                else:
                    require(event.supersedes is None, "unknown_promise")
            case Fulfilment():
                self._attribute(event)

    def _attribute(self, f: Fulfilment) -> None:
        a = self._get(Allocation, f.allocation)
        p = self._get(Promise, f.promise)
        r = self._get(VerifiedReceipt, a.receipt)
        require(p == self._latest(a.invoice), "inactive_or_wrong_promise")
        require(not self._reversed(r.key), "reversed_receipt")
        require(self.events.index(r) > self.events.index(p), "prior_receipt")
        require(self._after_promise(r, p), "payment_order_unproven")
        used = sum(
            item.amount.value
            for item in self._rows(Fulfilment)
            if item.allocation == a.source
        )
        require(used + f.amount.value <= a.amount.value, "allocation_reused")
        require(f.amount.value <= self.shortfall(p.source), "excess_fulfilment")
