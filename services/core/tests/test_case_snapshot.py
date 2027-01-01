"""Offline acceptance examples for the internal Today projection."""

from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from twerz.case_snapshot import CaseKey, CaseSource, Citation, suggest
from twerz.collections import Unmatched
from twerz.today import BillView, BuyerView, Queue, decide, token

DAY = date(2026, 12, 21)
CHECKED = datetime(2026, 12, 21, 4, 30, tzinfo=UTC)


def queue(number: str = "DEMO-240", amount: str = "24000000") -> Queue:
    bill = BillView(
        id=uuid4(),
        bill=number,
        principal=amount,
        due=date(2026, 12, 2),
        checked=CHECKED,
        as_of=DAY,
        conflict=False,
    )
    buyer = uuid4()
    item = BuyerView(
        id=buyer,
        name="Demo",
        company="Demo",
        amount=amount,
        version=token(buyer, DAY, 1, None),
        bills=[bill],
        history=[],
        task=decide(bill, DAY),
        assignee=None,
        snoozed=False,
    )
    return Queue(
        revision=1,
        business=uuid4(),
        day=DAY,
        language="en",
        buyers=[item],
        team=[],
        unmatched=[],
    )


def test_claim_and_exact_evidence_scope() -> None:
    q = queue()
    buyer = q.buyers[0]
    bill = buyer.bills[0]
    bill.claim = True
    buyer.task = decide(bill, DAY)
    key = CaseKey(q.business, buyer.id, bill.id, buyer.version)
    screenshot = CaseSource("document", uuid4(), 2)
    ref = Citation(screenshot, page=1)
    allowed = {key: {screenshot}}
    refs = {key: [ref, Citation(CaseSource("document", screenshot.id, 1), page=1)]}
    (case,) = suggest(q, allowed, refs)
    assert case.action == "verify_transfer"
    assert case.trusted.outstanding_paise == "24000000"
    assert case.trusted.checked == CHECKED
    assert case.evidence == (ref,)
    assert case.trusted.assignee is None
    assert case.override == "ask_person"
    assert suggest(q)[0].evidence == ()
    for wrong in (
        replace(key, business=uuid4()),
        replace(key, buyer=uuid4()),
        replace(key, invoice=uuid4()),
        replace(key, version="old"),
    ):
        assert suggest(q, {wrong: {screenshot}}, refs)[0].evidence == ()
        assert suggest(q, allowed, {wrong: [ref]})[0].evidence == ()
    q.business = uuid4()
    assert suggest(q, allowed, refs)[0].evidence == ()


def test_missing_challan_with_equal_unmatched_credit() -> None:
    q = queue("DEMO-030", "3000000")
    q.unmatched.append(
        Unmatched(
            request_id=uuid4(),
            version=1,
            account="demo",
            transaction="R3",
            amount="3000000",
            day=DAY,
            evidence="unrelated",
        )
    )
    buyer = q.buyers[0]
    bill = buyer.bills[0]
    bill.dispute = True
    buyer.task = decide(bill, DAY)
    buyer.task.reason = "Missing signed challan · unrelated private assignment"
    (case,) = suggest(q)
    assert case.action == "retrieve_proof"
    assert "challan" in case.reason
    assert "private" not in repr(case)
    assert case.trusted.outstanding_paise == "3000000"


def test_late_allocation_changes_case_without_rewriting_friday() -> None:
    q = queue("DEMO-080", "5000000")
    buyer = q.buyers[0]
    bill = buyer.bills[0]
    bill.promise_due = date(2026, 12, 18)
    bill.shortfall = 2000000
    buyer.task = decide(bill, DAY)
    key = CaseKey(q.business, buyer.id, bill.id, buyer.version)
    (old,) = suggest(q, cutoff={key: 2000000})
    assert old.action == "ask_person"
    assert old.trusted.current_shortfall_paise == "2000000"
    assert old.trusted.outstanding_paise == "5000000"
    bill.shortfall = 0
    buyer.amount = bill.principal = "3000000"
    q.revision += 1
    buyer.version = token(buyer.id, DAY, q.revision, None)
    buyer.task = decide(bill, DAY)
    (new,) = suggest(q, cutoff={key: 2000000})
    assert old.key != new.key
    assert new.trusted.cutoff_shortfall_paise is None
    (current,) = suggest(q, cutoff={new.key: 2000000})
    assert current.trusted.cutoff_shortfall_paise == "2000000"
    assert current.trusted.current_shortfall_paise == "0"
    assert current.trusted.outstanding_paise == "3000000"


def test_stale_and_limited_queue() -> None:
    q = queue()
    buyer = q.buyers[0]
    bill = buyer.bills[0]
    bill.as_of = date(2026, 12, 18)
    buyer.task = decide(bill, DAY)
    q.buyers.extend(queue().buyers[0] for _ in range(3))
    cases = suggest(q)
    assert len(cases) == 3
    assert cases[0].action == "refresh"
    assert cases[1].action == "review_draft"
    q.buyers.clear()
    assert suggest(q) == ()


def test_invalid_span() -> None:
    with pytest.raises(ValueError):
        Citation(CaseSource("reply", uuid4(), 1), span=(5, 3))


def test_hold_and_conflict_cannot_be_overridden_by_reply() -> None:
    q = queue()
    buyer = q.buyers[0]
    buyer.assignee = uuid4()
    bill = buyer.bills[0]
    key = CaseKey(q.business, buyer.id, bill.id, buyer.version)
    reply = CaseSource("reply", uuid4(), 1)
    ref = Citation(reply, span=(0, 4))
    buyer.task = decide(bill, DAY, hold=True)
    (case,) = suggest(q, {key: {reply}}, {key: [ref]})
    assert case.evidence == (ref,)
    assert case.action == "ask_person"
    assert case.trusted.hold_task
    assert case.trusted.assignee == buyer.assignee
    bill.conflict = True
    buyer.task = decide(bill, DAY, hold=True)
    assert suggest(q)[0].action == "resolve_mismatch"


def test_wait_through_cutoff_and_reject_unversioned_input() -> None:
    q = queue()
    buyer = q.buyers[0]
    bill = buyer.bills[0]
    bill.promise_due = DAY
    bill.shortfall = 10000000
    buyer.task = decide(bill, DAY)
    key = CaseKey(q.business, buyer.id, bill.id, buyer.version)
    (case,) = suggest(q, cutoff={key: 10000000})
    assert case.action == "wait"
    assert case.trusted.cutoff_shortfall_paise is None
    buyer.version = ""
    with pytest.raises(ValueError, match="versioned"):
        suggest(q)
