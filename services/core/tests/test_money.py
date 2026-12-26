from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from twerz.ledger import Action, Ledger, Reason, Review
from twerz.money import (
    Adjustment,
    Allocation,
    BankTimeEvidence,
    Fulfilment,
    Kind,
    Opening,
    Paise,
    Promise,
    Reversal,
    VerifiedReceipt,
)

START = date(2026, 12, 14)
MADE = datetime(2026, 12, 15, 6, tzinfo=UTC)
DUE = date(2026, 12, 18)
MIDNIGHT = datetime(2026, 12, 18, 18, 30, tzinfo=UTC)
CASH = Paise(500)
OPEN = Opening("i", "buyer", START, Paise(800), Paise(700), Paise(20))
BASE = Ledger((OPEN,))
PROMISE = Promise("p", "i", CASH, MADE, DUE)
R = VerifiedReceipt("r", "bank", DUE, CASH)
A = Allocation("a", R.key, "i", CASH)
F = Fulfilment("f", "a", "p", CASH)
UNDO = Reversal("undo", R.key, MIDNIGHT + timedelta(days=2), "returned")


@pytest.mark.parametrize("bad", [1.0, True, False, -1, "1", None])
def test_strict_paise(bad: Any) -> None:
    with pytest.raises(ValueError):
        Paise(bad)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "1.",
        "1.000",
        "0.001",
        "1e2",
        "1,00",
        "123,456",
        "1,234,567",
        "0,123",
        "1,,234",
        " 1",
        "-1",
        "+5",
        "₹1",
        True,
        1.0,
    ],
)
def test_bad_import(bad: Any) -> None:
    with pytest.raises(ValueError):
        Paise.parse(bad)


@pytest.mark.parametrize(
    ("text", "amount", "display"),
    [
        ("0", 0, "₹0.00"),
        ("1.2", 120, "₹1.20"),
        ("1,23,45,678.09", 1234567809, "₹1,23,45,678.09"),
    ],
)
def test_inr(text: str, amount: int, display: str) -> None:
    assert Paise.parse(text) == Paise(amount)
    assert Paise(amount).display() == display


@pytest.mark.parametrize(
    "row", [R, A, F, PROMISE, Adjustment("d", "i", DUE, CASH, Kind.TDS)]
)
@pytest.mark.parametrize("bad", [Paise(0), False, 1.1, 1])
def test_non_positive_or_untyped(row: Any, bad: Any) -> None:
    with pytest.raises(ValueError):
        replace(row, amount=bad)


@given(st.integers(0, 10**22))
def test_exact_grouping(amount: int) -> None:
    assert Paise.parse(Paise(amount).display()[1:]).value == amount


@given(st.integers(1, 700), st.integers(1, 700), st.integers(0, 10**10))
def test_split_conservation_and_replay(x: int, y: int, extra: int) -> None:
    book = Ledger((OPEN, replace(OPEN, invoice="j")))
    receipt = replace(R, amount=Paise(x + y + extra))
    for event in (
        receipt,
        replace(A, amount=Paise(x)),
        Allocation("b", R.key, "j", Paise(y)),
    ):
        book = book.post(event)
        assert book.post(event) is book
    assert book.unapplied(R.key) == extra
    assert (
        1400 - book.balance("i") - book.balance("j") + book.unapplied(R.key)
        == receipt.amount.value
    )
    reversed_book = book.post(UNDO)
    assert reversed_book.balance("i") == reversed_book.balance("j") == 700
    assert reversed_book.unapplied(R.key) == 0
    rebuilt = Ledger(book.openings)
    for recorded in reversed_book.events:
        assert reversed_book.post(recorded) is reversed_book
        rebuilt = rebuilt.post(recorded)
    assert rebuilt == reversed_book


def test_prior_value_date_imported_late() -> None:
    promise = replace(PROMISE, made=MADE + timedelta(days=1))
    book = BASE.post(promise).post(replace(R, value_date=MADE.date())).post(A)
    with pytest.raises(ValueError, match="payment_order_unproven"):
        book.post(F)
    assert book.balance("i") == 200
    assert book.shortfall("p") == 500


def test_attribution_cannot_cross_invoices_or_exceed_promise() -> None:
    book = Ledger((OPEN, replace(OPEN, invoice="j")))
    book = book.post(replace(PROMISE, amount=Paise(200))).post(R).post(A)
    other = Promise("q", "j", CASH, MADE, DUE)
    with pytest.raises(ValueError, match="inactive_or_wrong_promise"):
        book.post(other).post(replace(F, promise="q"))
    with pytest.raises(ValueError, match="excess_fulfilment"):
        book.post(F)


def test_reject_unverified_and_invalid_inputs() -> None:
    screenshot: Any = Review(claim_pending=True)
    with pytest.raises(ValueError, match="invalid_event"):
        BASE.post(screenshot)
    with pytest.raises(ValueError, match="expected_utc"):
        replace(PROMISE, made=MADE.replace(tzinfo=None))
    with pytest.raises(ValueError, match="negative_balance"):
        BASE.post(Adjustment("d", "i", DUE, Paise(701), Kind.DISCOUNT))
    with pytest.raises(ValueError, match="invalid_source_id"):
        replace(UNDO, reason=" ")


@pytest.mark.parametrize("kind", list(Kind))
def test_adjustment_direction_and_opening(kind: Kind) -> None:
    delta = Adjustment("d", "i", DUE, Paise(100), kind)
    book = BASE.post(PROMISE).post(delta)
    assert book.balance("i") == (800 if kind is Kind.DEBIT_NOTE else 600)
    assert book.shortfall("p") == 500
    assert book.openings[0].statutory == Paise(20)
    with pytest.raises(ValueError, match="already_in_opening"):
        BASE.post(replace(delta, value_date=START))
    with pytest.raises(ValueError, match="already_in_opening"):
        BASE.post(replace(R, value_date=START)).post(A)


def test_zero_holds_and_excess() -> None:
    book = BASE.post(replace(R, amount=Paise(900)))
    with pytest.raises(ValueError, match="overallocated"):
        book.post(replace(A, amount=Paise(701)))
    book = book.post(replace(A, amount=Paise(700)))
    assert book.unapplied(R.key) == 200
    assert book.review("i", Review(), lambda: MIDNIGHT) == Action.CLOSED
    reasons = book.decisions(
        "i",
        Review(stale=True, buyer_hold=True, claim_pending=True, hold=True),
        lambda: MIDNIGHT,
    )
    assert [r for r, _ in reasons] == [
        Reason.STALE,
        Reason.BUYER_HOLD,
        Reason.HOLD,
        Reason.CLAIM,
        Reason.ZERO,
    ]
    assert book.balance("i") == 0


def test_reversal_identity_and_version() -> None:
    with pytest.raises(ValueError, match="unknown_verifiedreceipt"):
        BASE.post(UNDO)
    book = BASE.post(R, expected_version=0)
    assert book.post(R, expected_version=0) is book
    with pytest.raises(ValueError, match="version_conflict"):
        book.post(A, expected_version=0)
    with pytest.raises(ValueError, match="conflicting_duplicate"):
        book.post(replace(R, amount=Paise(499)))
    assert book.post(replace(R, account="other")).version == 2
    with pytest.raises(ValueError, match="insufficient_cash"):
        book.post(A).post(replace(A, source="extra", amount=Paise(1)))
    with pytest.raises(ValueError, match="already_reversed"):
        book.post(UNDO).post(replace(UNDO, source="again"))


@pytest.mark.parametrize(
    ("offset", "action", "miss"),
    [(-1, Action.WAIT, None), (0, Action.REVIEW_MISS, 500)],
)
def test_kolkata_boundary(offset: int, action: Action, miss: int | None) -> None:
    book = BASE.post(PROMISE)

    def clock() -> datetime:
        return MIDNIGHT + timedelta(microseconds=offset)

    assert book.review("i", Review(), clock) == action
    assert book.missed("p", clock) == miss


def test_reversal_preserves_friday() -> None:
    book = BASE.post(PROMISE).post(R).post(A).post(F)
    assert book.shortfall("p") == 0
    for reversal, miss in [
        (UNDO, 0),
        (replace(UNDO, at=MIDNIGHT - timedelta(seconds=1)), 500),
    ]:
        result = book.post(reversal)
        assert result.balance("i") == 700
        assert result.shortfall("p") == 500
        assert result.missed("p", lambda: UNDO.at) == miss
        assert result.post(R).post(reversal) is result


@pytest.mark.parametrize("seconds", [-1, 0, 1])
def test_same_day_evidence(seconds: int) -> None:
    receipt = replace(R, value_date=MADE.date())
    book = BASE.post(PROMISE).post(receipt).post(A)
    assert book.balance("i") == 200
    with pytest.raises(ValueError, match="payment_order_unproven"):
        book.post(F)
    proof = BankTimeEvidence("proof", R.key, MADE + timedelta(seconds=seconds))
    book = book.post(proof)
    if seconds > 0:
        assert book.post(F).shortfall("p") == 0
    else:
        with pytest.raises(ValueError, match="payment_order_unproven"):
            book.post(F)


def test_supersession_and_no_reuse() -> None:
    book = BASE.post(PROMISE).post(R).post(A).post(replace(F, amount=Paise(400)))
    with pytest.raises(ValueError, match="allocation_reused"):
        book.post(replace(F, source="double", amount=Paise(101)))
    later = Promise("q", "i", Paise(100), MADE + timedelta(days=1), DUE)
    with pytest.raises(ValueError, match="ambiguous_promise"):
        book.post(later)
    book = book.post(replace(later, supersedes="p"))
    assert PROMISE in book.events
    assert book.shortfall("p") == book.shortfall("q") == 100
    with pytest.raises(ValueError, match="prior_receipt"):
        book.post(Fulfilment("new", "a", "q", Paise(100)))
    with pytest.raises(ValueError, match="inactive_or_wrong_promise"):
        book.post(Fulfilment("old", "a", "p", Paise(100)))
