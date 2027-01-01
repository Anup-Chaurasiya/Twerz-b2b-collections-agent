"""One separately approved batch. Never accept a path or customer input."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from functools import cached_property
from hashlib import sha256
from pathlib import Path
from typing import Any

import httpx
from langsmith import tracing_context

from twerz.assistant import amount, bounded, credentials
from twerz.evaluate import dataset, measure
from twerz.gemini_contract import InvalidProposal
from twerz.intelligence import (
    Draft,
    Gemini,
    Language,
    LocalRules,
    Strict,
    grounded,
    language_of,
)

DIGEST = "7e85897569dfe3e23b990f606897c5766f05a3ce38a8c1fc2afe129210366587"
LANGUAGES: tuple[Language, ...] = ("en", "hi", "hi-Latn")


PILOT = {"s2", "s6", "s11", "s12", "s13", "s16"}


class Evaluation(Gemini):
    stop_reason: str | None = None
    attempts = 0

    @cached_property
    def reasons(self) -> Counter[str]:
        return Counter()

    def call[T: Strict](self, s: str, schema_type: type[T]) -> T:
        # Stop the batch on service failure. Report
        # unserved rows as abstentions rather than silently dropping them.
        # Remote reserves and reconciles reported tokens under its lock.
        # Calls are sequential and no call follows a timeout.
        if not self.stop_reason and self.cost + self.rate * 16384 > self.cap:
            self.stop_reason = "budget"
        if self.stop_reason:
            raise ValueError("Batch stopped")
        self.attempts += 1
        invoke = super().call

        def attempt() -> T | InvalidProposal:
            try:
                return invoke(s, schema_type)
            except InvalidProposal as exc:
                return InvalidProposal(exc.reason)

        result = bounded(attempt)
        if isinstance(result, InvalidProposal):
            task = "draft" if schema_type is Draft else "reply"
            lang = s if task == "draft" and s in LANGUAGES else language_of(s)
            self.reasons[f"{task}.{lang}.{result.reason}"] += 1
            raise result
        if result is None:
            self.stop_reason = "provider_or_timeout"
            raise ValueError("Manual review")
        return result


def compare(
    model: str,
    key: str,
    rate: Decimal,
    cap: Decimal,
    transport: httpx.MockTransport | None = None,
    *,
    pilot: bool = False,
) -> dict[str, Any]:
    folder = Path(__file__).resolve().parents[2] / "tests/fixtures"
    rows = [
        row
        for name in ("replies", "replies-heldout", "step3")
        for row in dataset([folder / (name + ".jsonl")])
    ]
    fingerprint = sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    if fingerprint != DIGEST:
        raise ValueError("Unapproved fixtures")
    if pilot:
        rows = [row for row in rows if row["id"] in PILOT]
        if len(rows) != len(PILOT):
            raise ValueError("Invalid pilot set")
        fingerprint = sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    reserve = rate * 16384
    if not 0 < reserve <= cap:
        raise ValueError("Insufficient evaluation budget")
    ceiling = min(cap, reserve * (len(rows) + len(LANGUAGES)))
    with (
        tracing_context(enabled=False),
        httpx.Client(
            base_url="https://generativelanguage.googleapis.com/v1beta/",
            trust_env=False,
            transport=transport,
        ) as client,
    ):
        provider = Evaluation(client, model, key, cap, rate)
        local = measure(rows, fingerprint, rules=True)
        drafts = {}
        for lang in LANGUAGES:
            try:
                draft = provider.draft_message(lang)
                drafts[lang] = (
                    grounded(draft, lang)
                    and draft.wording == LocalRules().draft_message(lang).wording
                )
            except ValueError:
                drafts[lang] = False
        remote = measure(rows, fingerprint, provider=provider, split=True)
        remote["workflow_p95_ms"] = remote.pop("local_p95_ms")
        remote["workflow_median_ms"] = remote.pop("local_median_ms")
        correct = remote["actions"]["correct"]
        regressions = [
            name
            for name in (
                "macro_f1",
                "exact_paise",
                "explicit_dates",
                "useful_coverage",
                "evidence_coverage",
            )
            if local[name] is not None
            and (remote[name] is None or remote[name] < local[name])
        ]
        if correct < local["actions"]["correct"]:
            regressions.append("actions")
        return {
            "simulation": transport is not None,
            "below_local": regressions,
            "local": local,
            "candidate": remote,
            "draft_checks": drafts,
            "batch": "pilot" if pilot else "development",
            "rejected_outputs": provider.reasons.total(),
            "rejection_reasons": dict(provider.reasons),
            "workflow_rejections": None
            if provider.stop_reason
            else len(rows)
            - remote["counts"]["citations"][0]
            - sum(n for k, n in provider.reasons.items() if k.startswith("reply.")),
            "incomplete": bool(provider.stop_reason),
            "stop_reason": provider.stop_reason,
            "attempts": provider.attempts,
            "batch_ceiling_inr": str(ceiling),
            "usage_at_max_rate_inr": None
            if provider.stop_reason == "provider_or_timeout"
            else str(provider.cost),
            "upper_inr_per_correct_action_including_drafts": str(
                provider.cost / correct
            )
            if correct and not provider.stop_reason
            else None,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorized-synthetic", action="store_true", required=True)
    parser.add_argument(
        "--pilot",
        action="store_true",
        help="Only three drafts and six pinned multilingual replies",
    )
    args = parser.parse_args()
    try:
        report = compare(*credentials(), amount("TWERZ_AI_EVAL_CAP"), pilot=args.pilot)
    except Exception:  # noqa: BLE001 - no secrets or response bodies
        raise SystemExit(
            "Evaluation unavailable. Check approval, fixtures and budget."
        ) from None
    print(json.dumps(report))
    if (
        report["incomplete"]
        or report["rejected_outputs"]
        or report["workflow_rejections"]
        or report["below_local"]
        or report["candidate"]["critical_misses"]
        or report["candidate"]["unsafe_proposals"]
        or not all(report["draft_checks"].values())
    ):
        raise SystemExit(
            "Incomplete or invalid batch. Review before any further spend."
        )


if __name__ == "__main__":
    main()
