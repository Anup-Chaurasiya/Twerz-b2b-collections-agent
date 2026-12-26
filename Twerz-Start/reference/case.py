"""Single-invoice, in-memory example. Inputs already verified by a trusted caller.

Only one promise at a time. Receipts after it count toward that promise, capped
at its amount. This deliberately excludes late attribution, prior credits,
multiple invoices, persistence, authentication, messaging and statutory math.
"""
from dataclasses import dataclass, replace
from datetime import date
from enum import Enum


def positive_paise(value: int) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError("Expected a positive integer number of paise")


class Action(str, Enum):
    CLOSED = "closed"
    REVIEW_BOOKS = "review_books"
    RESOLVE = "resolve_issue"
    VERIFY = "verify_claim"
    WAIT = "wait_for_commitment"
    REVIEW_MISS = "review_shortfall"
    REVIEW_INVOICE = "review_invoice"


@dataclass(frozen=True)
class Promise:
    amount: int
    due: date
    prior_receipts: frozenset[str]


@dataclass(frozen=True)
class Receipt:
    ref: str
    amount: int
    reversed: bool = False


@dataclass(frozen=True)
class Case:
    principal: int
    receipts: tuple[Receipt, ...] = ()
    promise: Promise | None = None
    claim_pending: bool = False
    hold: bool = False
    stale: bool = False

    def __post_init__(self) -> None:
        positive_paise(self.principal)

    @property
    def outstanding(self) -> int:
        return self.principal - sum(r.amount for r in self.receipts if not r.reversed)

    @property
    def shortfall(self) -> int | None:
        if self.promise is None:
            return None
        matched = sum(
            r.amount for r in self.receipts
            if not r.reversed and r.ref not in self.promise.prior_receipts
        )
        return max(0, self.promise.amount - matched)

    def commit(self, amount: int, due: date) -> "Case":
        positive_paise(amount)
        if type(due) is not date or amount > self.outstanding or self.promise is not None:
            raise ValueError("Check date, open principal and existing promise")
        return replace(self, promise=Promise(amount, due, frozenset(r.ref for r in self.receipts)))

    def claim(self) -> "Case":
        return replace(self, claim_pending=True)

    def resolve_claim(self) -> "Case":
        """Caller has checked the claim separately, including whether it matched."""
        return replace(self, claim_pending=False)

    def verify_receipt(self, ref: str, amount: int) -> "Case":
        positive_paise(amount)
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError("Missing receipt reference")
        ref = ref.strip()
        for row in self.receipts:
            if row.ref == ref:
                if row.amount != amount:
                    raise ValueError("Conflicting duplicate")
                return self
        if amount > self.outstanding:
            raise ValueError("Requires explicit excess allocation")
        return replace(self, receipts=self.receipts + (Receipt(ref, amount),))

    def reverse(self, ref: str) -> "Case":
        if not any(r.ref == ref for r in self.receipts):
            raise ValueError("Unknown receipt")
        rows = tuple(replace(r, reversed=True) if r.ref == ref else r for r in self.receipts)
        return replace(self, receipts=rows)

    def next_action(self, today: date) -> Action:
        # Internal review only. No action here authorizes contact.
        if self.stale:
            return Action.REVIEW_BOOKS
        if self.hold:
            return Action.RESOLVE
        if self.claim_pending:
            return Action.VERIFY
        if self.outstanding == 0:
            return Action.CLOSED
        if self.promise and self.shortfall:
            return Action.WAIT if today <= self.promise.due else Action.REVIEW_MISS
        return Action.REVIEW_INVOICE


if __name__ == "__main__":
    c = Case(24_000_000).commit(10_000_000, date(2026, 12, 18)).claim()
    print("Claim received. Outstanding paise:", c.outstanding)
    c = c.verify_receipt("DEMO-1", 10_000_000).resolve_claim()
    print("Receipt verified. Outstanding paise:", c.outstanding)
    print("Promise shortfall in paise:", c.shortfall)
