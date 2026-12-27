"""Keep the indexed automatic journal equivalent to the immutable posting rules."""

from dataclasses import replace
from datetime import timedelta

from hypothesis import given
from hypothesis import strategies as st
from test_money import DUE, MADE, MIDNIGHT, OPEN

from twerz.ledger import Ledger
from twerz.money import (
    Adjustment,
    Allocation,
    BankTimeEvidence,
    Kind,
    Paise,
    Promise,
    Reversal,
    VerifiedReceipt,
)
from twerz.replay import Replay


@given(st.integers(1, 300), st.integers(1, 300), st.booleans(), st.booleans())
def test_indexed_attribution(
    first: int, second: int, reverse: bool, same_day: bool
) -> None:
    rows = (OPEN, replace(OPEN, invoice="j"))
    original = Ledger(rows)
    index = Replay(rows)
    r = VerifiedReceipt(
        "r", "account", MADE.date() if same_day else DUE, Paise(first + second)
    )
    p = Promise("one", "i", Paise(200), MADE, DUE)
    q = Promise("two", "j", Paise(300), MADE, DUE - timedelta(days=1))
    events: list[
        Promise
        | VerifiedReceipt
        | Allocation
        | Reversal
        | BankTimeEvidence
        | Adjustment
    ] = [
        p,
        q,
        r,
        Allocation("a", r.key, "i", Paise(first)),
        Allocation("b", r.key, "j", Paise(second)),
        Adjustment("fee", "j", DUE, Paise(10), Kind.FEE),
    ]
    if same_day:
        events.append(BankTimeEvidence("stamp", r.key, MADE + timedelta(minutes=10)))
    if reverse:
        events.append(Reversal("undo", r.key, MIDNIGHT, "fixture"))
    for entry in events:
        index.append(entry)
        original = original.post(entry)
        for row in rows:
            assert index.balance(row.invoice) == original.balance(row.invoice)
        assert index.automatic_credits() == original.automatic_credits()
        due = index.automatic_credits(at_due=True)
        for promise in (p, q):
            assert {k: v for k, v in due.items() if v[0] == promise.source} == {
                k: v
                for k, v in original.automatic_credits(promise.due).items()
                if v[0] == promise.source
            }
    assert index.unapplied(r.key) == original.unapplied(r.key)
