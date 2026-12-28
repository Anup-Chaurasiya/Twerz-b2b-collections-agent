"""Offline review of up to five owner exports and structured founder observations."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, NonNegativeInt, PositiveInt, model_validator

from twerz.pilot import PilotSummary


class Prior(BaseModel, extra="forbid", strict=True):
    # Relative to enrolment. The final day is start_offset + 29.
    start_offset: int = Field(le=-30)
    match_basis: Literal["similar_age_buyer_dispute", "unmatched"]
    matched: bool
    opening_paise: PositiveInt
    recovered_paise: NonNegativeInt
    invoices: PositiveInt
    paid: NonNegativeInt
    halfway_day: int | None = Field(ge=1, le=30)


class Sheet(BaseModel, extra="forbid", strict=True):
    summary: PilotSummary
    prior: Prior | None = None
    owner_minutes: NonNegativeInt | None = None
    founder_minutes: NonNegativeInt | None = None
    automated_tasks: NonNegativeInt | None = None
    corrections: NonNegativeInt | None = None
    incorrect_demands: NonNegativeInt | None = None
    failures: (
        dict[
            Literal[
                "import", "matching", "access", "documents", "review", "price", "other"
            ],
            PositiveInt,
        ]
        | None
    ) = None
    serious_harm: bool | None = None
    day21: Literal["yes", "no", "unsure"] | None = None
    verified_month_two_paise: NonNegativeInt | None = None
    support_paise: NonNegativeInt | None = None
    model_paise: NonNegativeInt | None = None
    acquisition_paise: NonNegativeInt | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        s = self.summary
        if self.prior and self.prior.matched != (self.prior.match_basis != "unmatched"):
            raise ValueError("Check match basis")
        for row in (s, self.prior):
            if row and (
                row.recovered_paise > row.opening_paise
                or row.paid > row.invoices
                or (row.paid * 2 >= row.invoices) != (row.halfway_day is not None)
                or (row.paid == row.invoices)
                != (row.recovered_paise == row.opening_paise)
                or row.paid > row.recovered_paise
            ):
                raise ValueError("Inconsistent cohort")
        if s.paid + s.partial + s.unpaid != s.invoices or bool(
            s.paid + s.partial
        ) != bool(s.recovered_paise):
            raise ValueError("Check invoice counts")
        return self


def rate(row: Prior | PilotSummary) -> Decimal:
    return Decimal(row.recovered_paise) * 100 / row.opening_paise


def common(counts: Counter[str]) -> list[str]:
    return sorted(k for k, v in counts.items() if v == max(counts.values()))


def review(sheets: list[Sheet]) -> dict[str, Any]:
    if not 1 <= len(sheets) <= 5 or len({x.summary.pilot for x in sheets}) != len(
        sheets
    ):
        raise ValueError("Expected one to five distinct pilot IDs")
    owners = []
    weekly = paid = faster = 0
    obstacles: Counter[str] = Counter()
    ready = len(sheets) == 5
    for x in sheets:
        s = x.summary
        prior = x.prior
        comparable = prior if prior and prior.matched else None
        delta = rate(s) - rate(comparable) if comparable and s.complete else None
        speed = None
        if s.complete and comparable and comparable.halfway_day and s.halfway_day:
            speed = s.halfway_day < comparable.halfway_day
        renewed = (
            None
            if not s.complete or x.verified_month_two_paise is None
            else x.verified_month_two_paise >= 149900
        )
        active = sum(n > 0 for n in s.weekly_actions)
        weekly += int(active == 4)
        paid += int(renewed is True)
        faster += int(speed is True)
        ready = ready and renewed is not None and x.serious_harm is not None
        counts: Counter[str] = Counter()
        counts.update(s.bottlenecks)
        counts.update(x.failures or {})
        obstacles.update(counts)
        owners.append(
            dict(
                **x.model_dump(mode="json"),
                active_weeks=active,
                renewed=renewed,
                faster=speed,
                recovery_pct=str(round(rate(s), 2)),
                baseline="missing"
                if not prior
                else "matched"
                if comparable
                else "unmatched",
                prior_pct=str(round(rate(comparable), 2)) if comparable else None,
                difference_pp=str(round(delta, 2)) if delta is not None else None,
                frequent_bottlenecks=common(counts),
                minutes_per_resolution=str(
                    round(Decimal(x.owner_minutes) / s.resolved, 2)
                )
                if x.owner_minutes is not None and s.resolved
                else None,
            )
        )
    decision = "insufficient evidence"
    if any(x.serious_harm for x in sheets):
        decision = "stop affected workflow"
    elif ready:
        if paid <= 1:
            decision = "revisit segment"
        elif paid == 2:
            decision = "fix most frequent obstacle"
        elif weekly >= 4 and faster >= 3:
            decision = "continue"
    costs = {}
    for field in ("support_paise", "model_paise", "acquisition_paise"):
        values = [getattr(x, field) for x in sheets]
        costs[field] = (
            round(Decimal(sum(values)) / paid)
            if paid
            and None not in values
            and all(
                x.summary.complete and x.verified_month_two_paise is not None
                for x in sheets
            )
            else None
        )
    return {
        "decision": decision,
        "owners": owners,
        "observed_renewals": paid,
        "weekly_businesses": weekly,
        "faster_businesses": faster,
        "retained_by_week": [
            sum(x.summary.weekly_actions[i] > 0 for x in sheets) for i in range(4)
        ],
        "frequent_bottlenecks": common(obstacles),
        "cost_per_payer": costs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worksheet", action="store_true")
    parser.add_argument("files", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        if args.worksheet:
            if len(args.files) != 1:
                raise ValueError()
            summary = PilotSummary.model_validate_json(args.files[0].read_bytes())
            print(Sheet(summary=summary).model_dump_json(indent=2))
        else:
            print(
                json.dumps(
                    review(
                        [Sheet.model_validate_json(p.read_bytes()) for p in args.files]
                    ),
                    indent=2,
                )
            )
    except (ValueError, OSError):
        parser.error("Check file access, fields, counts and distinct pilot IDs")


if __name__ == "__main__":
    main()
