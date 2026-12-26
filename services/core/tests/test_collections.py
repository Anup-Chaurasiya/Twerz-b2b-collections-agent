from datetime import UTC, date, datetime

from twerz.ledger import Action, Ledger, Review
from twerz.money import Allocation, Fulfilment, Opening, Paise, Promise, VerifiedReceipt


def day(n: int) -> date:
    return date(2026, 12, n)


def instant(n: int) -> datetime:
    return datetime(2026, 12, n, 9, tzinfo=UTC)


def case(invoice: str, opening: int, promised: int) -> Ledger:
    return Ledger(
        (Opening(invoice, "buyer", day(14), Paise(opening), Paise(opening)),)
    ).post(Promise("p", invoice, Paise(promised), instant(15), day(18)))


def test_claim_hold_and_allocation() -> None:
    invoice = "DEMO-240"
    book = case(invoice, 24_000_000, 10_000_000)
    screenshot = Review(claim_pending=True)
    assert book.review(invoice, screenshot, lambda: instant(15)) == Action.VERIFY
    assert book.balance(invoice) == 24_000_000
    amount = Paise(10_000_000)
    receipt = VerifiedReceipt("DEMO-R1", "bank", day(18), amount)
    book = book.post(receipt).post(Allocation("a", receipt.key, invoice, amount))
    assert book.shortfall("p") == 10_000_000
    book = book.post(Fulfilment("f", "a", "p", amount))
    assert book.balance(invoice) == 14_000_000
    assert book.shortfall("p") == 0
    assert book.post(receipt) is book
    assert book.review(invoice, screenshot, lambda: instant(18)) == Action.VERIFY
    assert book.review(invoice, Review(), lambda: instant(18)) == Action.REVIEW_INVOICE


def test_friday_shortfall_history() -> None:
    invoice = "DEMO-080"
    book = case(invoice, 8_000_000, 5_000_000)
    amount = Paise(3_000_000)
    receipt = VerifiedReceipt("DEMO-R2", "bank", day(18), amount)
    book = (
        book.post(receipt)
        .post(Allocation("a", receipt.key, invoice, amount))
        .post(Fulfilment("f", "a", "p", amount))
    )
    assert book.balance(invoice) == 5_000_000
    assert book.review(invoice, Review(), lambda: instant(18)) == Action.WAIT
    assert (
        book.review(invoice, Review(stale=True), lambda: instant(21)) == Action.REFRESH
    )
    assert book.review(invoice, Review(), lambda: instant(21)) == Action.REVIEW_MISS
    assert book.missed("p", lambda: instant(21)) == 2_000_000
    late = Paise(2_000_000)
    extra = VerifiedReceipt("late", "bank", day(21), late)
    book = (
        book.post(extra)
        .post(Allocation("b", extra.key, invoice, late))
        .post(Fulfilment("g", "b", "p", late))
    )
    assert book.balance(invoice) == 3_000_000
    assert book.shortfall("p") == 0
    assert book.missed("p", lambda: instant(21)) == 2_000_000
