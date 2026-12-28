from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from twerz.collections import Entry
from twerz.issues import Issue, IssueEvent
from twerz.pilot import measure
from twerz.pilot_review import Prior, Sheet, review


def sample() -> Sheet:
    start = datetime(2026, 1, 1, 8, tzinfo=UTC)
    a, b, c, d, later = [uuid4() for _ in range(5)]
    opening = {a: 8000000, b: 12000000, c: 40000000, d: 40000000}

    def payment(invoice: object, amount: int, day: int) -> Entry:
        at = start + timedelta(days=day - 1)
        return Entry.model_validate(
            {
                "invoice": invoice,
                "request_id": uuid4(),
                "actor": uuid4(),
                "at": at,
                "version": 2,
                "action": "receipt",
                "amount": str(amount),
                "day": at.date(),
                "evidence": "synthetic",
                "splits": {str(invoice): str(amount)},
            }
        )

    events = [
        payment(b, 12000000, 9),
        payment(a, 5000000, 2),
        payment(a, 3000000, 7),
        payment(later, 200, 16),
        payment(later, 500, 30),
        payment(c, 100, 31),
        payment(later, 10, 23),
    ]
    s = measure(
        uuid4(),
        start,
        2,
        opening,
        set(opening),
        events,
        [],
        (start + timedelta(days=30)).date(),
    )
    assert (
        s.halfway_day == 9
        and s.paid == 2
        and s.later_paise == 710
        and s.last_two_days == 1
    )
    return Sheet(
        summary=s,
        prior=Prior(
            start_offset=-30,
            matched=True,
            match_basis="similar_age_buyer_dispute",
            invoices=4,
            paid=2,
            halfway_day=18,
            opening_paise=100000000,
            recovered_paise=17000000,
        ),
        verified_month_two_paise=149900,
        serious_harm=False,
        support_paise=1200,
        day21="yes",
    )


def test_review() -> None:
    group = [sample() for _ in range(5)]
    result = review(group)
    assert result["decision"] == "continue"
    owner = result["owners"][0]
    assert (owner["recovery_pct"], owner["prior_pct"], owner["difference_pp"]) == (
        "20.00",
        "17.00",
        "3.00",
    )
    assert result["retained_by_week"] == [5] * 4
    for sheet in group[2:]:
        sheet.verified_month_two_paise = None
    assert review(group)["decision"] == "insufficient evidence"
    assert review(group)["observed_renewals"] == 2
    for sheet in group[2:]:
        sheet.verified_month_two_paise = 0
    assert review(group)["decision"] == "fix most frequent obstacle"
    assert review(group)["cost_per_payer"]["support_paise"] == 3000
    for sheet in group:
        sheet.verified_month_two_paise = 0
    assert review(group)["decision"] == "revisit segment"
    assert review(group)["cost_per_payer"]["support_paise"] is None
    group[0].serious_harm = True
    assert review(group)["decision"] == "stop affected workflow"


def test_unknown_and_privacy() -> None:
    sheet = sample()
    assert Sheet.model_validate_json(sheet.model_dump_json()) == sheet
    with pytest.raises(ValueError):
        review([sheet, sheet])
    with pytest.raises(ValueError):
        Sheet.model_validate_json('{"name":"synthetic",' + sheet.model_dump_json()[1:])
    assert sheet.prior
    sheet.prior.paid = 1
    sheet.prior.halfway_day = None
    assert review([sheet])["owners"][0]["faster"] is None
    sheet.prior.matched = False
    sheet.prior.match_basis = "unmatched"
    assert review([sheet])["owners"][0]["difference_pp"] is None
    sheet.prior = None
    owner = review([sheet])["owners"][0]
    assert owner["baseline"] == "missing" and owner["prior_pct"] is None
    sheet.summary.complete = False
    assert review([sheet])["observed_renewals"] == 0


def test_odd_cohort_and_issue_cutoff() -> None:
    start = datetime(2026, 1, 1, 8, tzinfo=UTC)
    a, b, c = [uuid4() for _ in range(3)]
    opening = {a: 100, b: 200, c: 300}
    actor = uuid4()
    opened = IssueEvent(
        invoice=a,
        actor=actor,
        request_id=uuid4(),
        version=3,
        action="open",
        reason="GRN pending",
        at=start,
        balance="100",
    )
    released = opened.model_copy(
        update={"action": "release", "at": start + timedelta(hours=6)}
    )
    late = released.model_copy(update={"at": start + timedelta(days=30)})
    receipt = Entry(
        invoice=a,
        actor=actor,
        request_id=uuid4(),
        version=3,
        action="receipt",
        at=start,
        day=start.date(),
        evidence="test",
        amount="200",
        splits={a: "200"},
    )
    old = receipt.model_copy(update={"version": 2, "splits": {b: "200"}})
    result = measure(
        uuid4(),
        start,
        3,
        opening,
        set(opening),
        [receipt, old],
        [Issue(events=[opened, released]), Issue(events=[opened, late])],
        (start + timedelta(days=30)).date(),
    )
    assert result.recovered_paise == 100 and result.halfway_day is None
    assert result.resolved == result.unresolved == 1 and result.median_hours == 6
    assert result.bottlenecks == {"GRN pending": 2}
    group = [sample() for _ in range(5)]
    for sheet in group[:2]:
        sheet.summary.weekly_actions = [0, 0, 0, 0]
        sheet.founder_minutes = 500
        sheet.automated_tasks = 500
    assert review(group)["decision"] == "insufficient evidence"
