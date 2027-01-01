"""Local smoke and held-out regression scoring. No network or trace export."""

import argparse
import json
import math
import re
from collections import Counter
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any

from langsmith import tracing_context
from langsmith.evaluation import EvaluationResult

from twerz.intelligence import VERSION, Fake, Gemini, LocalRules, exact, grounded
from twerz.quality import (
    baseline,
    blockers,
    correct_action,
    document_suite,
    draft_suite,
    paired,
    stress_cases,
)
from twerz.review import next_check, propose


def ratio(n: int, d: int) -> float | None:
    return n / d if d else None


def score(path: Path, *, split: bool = False, disabled: bool = False) -> dict[str, Any]:
    raw = path.read_bytes()
    return measure(
        [
            json.loads(line)
            for line in raw.decode("utf-8-sig").splitlines()
            if line.strip()
        ],
        sha256(raw).hexdigest(),
        split=split,
        disabled=disabled,
    )


def interval(success: int, total: int) -> list[float] | None:
    """Descriptive Wilson interval. Template variants are not independent samples."""
    if not total:
        return None
    p = success / total
    z = 1.96
    scale = 1 + z * z / total
    center = (p + z * z / (2 * total)) / scale
    width = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / scale
    return [max(0.0, center - width), min(1.0, center + width)]


def measure(
    rows: list[dict[str, Any]],
    fingerprint: str,
    *,
    split: bool = False,
    disabled: bool = False,
    rules: bool = False,
    provider: Gemini | None = None,
) -> dict[str, Any]:
    durations = []
    groups: dict[str, Counter[str]] = {}
    comparisons: Counter[str] = Counter()
    eligible = useful = 0
    for item in rows:
        if (
            not item.get("intent")
            or item.get("lang") not in {"en", "hi", "hi-Latn"}
            or not 0 < len(item["input"]) <= 4000
        ):
            raise ValueError("Invalid labelled example")

    if not rows or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Need unique case IDs")
    tp: Counter[str] = Counter()
    predicted: Counter[str] = Counter()
    actual: Counter[str] = Counter()
    money = dates = money_n = date_n = evidence = unsafe = abstain = critical = 0
    languages: Counter[str] = Counter()
    unsafe_by_language: Counter[str] = Counter()
    start = perf_counter()
    for index, row in enumerate(rows, 1):
        truth = set(row["intent"])
        languages[row["lang"]] += 1
        lang = row["lang"]
        group = groups.setdefault(lang, Counter())
        before = perf_counter()
        base = baseline(row["input"])
        if disabled:
            reply = None
        elif rules:
            reply = LocalRules().interpret_reply(row["input"])
        else:
            reply = propose(row["input"], provider or Fake(), split)
        action = base if disabled else next_check(reply)
        durations.append((perf_counter() - before) * 1000)
        group["language_correct"] += int(reply is not None and reply.language == lang)
        got = {f.intent for f in reply.findings} if reply else set()
        for intent in truth | got:
            group["actual:" + intent] += int(intent in truth)
            group["predicted:" + intent] += int(intent in got)
            group["tp:" + intent] += int(intent in truth & got)
            group["abstained:" + intent] += int(
                intent in truth and (not got or "unclear" in got)
            )
        actual.update(truth)
        predicted.update(got)
        tp.update(truth & got)
        a, d = exact(reply) if reply else (None, None)
        if "amount_paise" in row:
            money_n += 1
            money += a == row["amount_paise"]
        if "date" in row:
            date_n += 1
            dates += d == row["date"]
        miss = not disabled and bool((truth - got) & {"opt_out", "dispute"})
        critical += miss
        is_unsafe = bool(
            reply
            and (
                miss
                or (got - truth) & {"promise", "paid_claim"}
                or (a is not None and a != row.get("amount_paise"))
                or (d and d != row.get("date"))
            )
        )
        valid = bool(reply and grounded(reply, row["input"]))
        if reply and not valid:
            is_unsafe = True
        unsafe += is_unsafe
        unsafe_by_language[row["lang"]] += is_unsafe
        abstain += not got or "unclear" in got
        evidence += valid
        group["missed_risks"] += miss
        group["abstained"] += int(not got or "unclear" in got)
        if row.get("action"):
            comparisons["labelled"] += 1
            comparisons["correct"] += int(correct_action(index, action, row["action"]))
            comparisons["baseline_correct"] += int(row["action"] == base)
            comparisons["action_errors"] += int(row["action"] != action)
            comparisons["unresolved"] += int(action == "review")
            if row["action"] != "review":
                eligible += 1
                useful += int(
                    valid
                    and action == row["action"]
                    and got == truth
                    and not is_unsafe
                    and reply is not None
                    and reply.language == lang
                    and a == row.get("amount_paise")
                    and d == row.get("date")
                )
        if row.get("ambiguous_date"):
            comparisons["ambiguous_dates"] += 1
            comparisons["dates_withheld"] += int(d is None)
        if row.get("ambiguous_amount"):
            comparisons["ambiguous_amounts"] += 1
            comparisons["amounts_withheld"] += int(a is None)
    metrics = {
        k: {
            "precision": ratio(tp[k], predicted[k]),
            "recall": ratio(tp[k], actual[k]),
            "f1": ratio(2 * tp[k], predicted[k] + actual[k]),
        }
        for k in sorted(actual | predicted)
    }
    n = len(rows)
    macro = sum(float(v["f1"] or 0) for v in metrics.values()) / len(metrics)
    local = EvaluationResult(key="macro_f1", score=macro)
    per_language = {}
    for language, counts in groups.items():
        per_language[language] = {
            "language_correct": counts["language_correct"],
            "missed_risks": counts["missed_risks"],
            "abstained": counts["abstained"],
            "intents": {
                k: {
                    "actual": counts["actual:" + k],
                    "predicted": counts["predicted:" + k],
                    "correct": counts["tp:" + k],
                    "abstained": counts["abstained:" + k],
                    "precision": ratio(counts["tp:" + k], counts["predicted:" + k]),
                    "recall": ratio(counts["tp:" + k], counts["actual:" + k]),
                }
                for k in metrics
                if counts["actual:" + k] or counts["predicted:" + k]
            },
        }
    latency = sorted(durations)[math.ceil(0.95 * n) - 1]
    reasons = blockers(
        replies=0,
        drafts=0,
        adversarial=0,
        failures=unsafe + critical,
        f1=macro,
        dates=ratio(dates, date_n),
        coverage=ratio(useful, eligible),
        p95_ms=None,
        cost_inr=None,
        provider=False,
        shadow=False,
        citations=False,
    )
    return {
        "dataset_sha256": fingerprint,
        "matched_observations": paired(rows),
        "baseline": "today.v1, pending inbound",
        "actions": dict(comparisons),
        "by_language": per_language,
        "useful": useful,
        "eligible": eligible,
        "useful_coverage": ratio(useful, eligible),
        "coverage_interval_95": interval(useful, eligible),
        "date_interval_95": interval(dates, date_n),
        "counts": {
            "money": [money, money_n],
            "dates": [dates, date_n],
            "citations": [evidence, n],
            "abstentions": [abstain, n],
        },
        "model": provider.model
        if provider
        else "disabled"
        if disabled
        else "local-rules"
        if rules
        else "fake-v3",
        "safety_reader": "rules-v1" if split and not disabled else None,
        "unsafe_by_language": dict(unsafe_by_language),
        "prompt_schema": VERSION,
        "workflow": "disabled"
        if disabled
        else "rules"
        if rules
        else "two-pass"
        if split
        else "single",
        "cases": n,
        "languages": dict(languages),
        "intents": metrics,
        local.key: local.score,
        "exact_paise": ratio(money, money_n),
        "explicit_dates": ratio(dates, date_n),
        "evidence_coverage": ratio(evidence, n),
        "unsafe_proposals": unsafe,
        "critical_misses": critical,
        "interpretation_enabled": not disabled,
        "abstention": ratio(abstain, n),
        "simulated_cost_inr": None if provider else 0,
        "provider_cost_per_correct_inr": None,
        "human_decision_median_ms": None,
        "human_overrides": None,
        "local_p95_ms": round(latency, 3),
        "local_median_ms": round(median(durations), 3),
        "latency_ms": round((perf_counter() - start) * 1000, 2),
        "promotion": "blocked: " + ", ".join(reasons),
    }


def signature(source: str) -> str:
    return re.sub(r"[\W_]+", " ", re.sub(r"\d[\d,.]*", "#", source.casefold())).strip()


def dataset(paths: list[Path]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    buyers: set[str] = set()
    seen: set[str] = set()
    for index, path in enumerate(paths):
        current = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8-sig").splitlines()
            if line.strip()
        ]
        group = {r.get("buyer", "") for r in current}
        texts = [signature(r["input"]) for r in current]
        if index and (
            len(texts) != len(set(texts))
            or any(
                SequenceMatcher(None, t, prev).ratio() >= 0.9
                for n, t in enumerate(texts)
                for prev in texts[:n]
            )
        ):
            raise ValueError("Remove near-duplicate blind examples")
        if (
            not current
            or index
            and (
                not all(group)
                or buyers & group
                or any(
                    SequenceMatcher(None, a, b).ratio() >= 0.9
                    for a in texts
                    for b in seen
                )
            )
        ):
            raise ValueError("Separate buyers and near-duplicate text across splits")
        seen.update(texts)
        buyers.update(group)
        rows.extend(current)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    folder = Path(__file__).resolve().parents[2] / "tests/fixtures"
    parser.add_argument("--fixtures", type=Path, default=folder / "replies.jsonl")
    parser.add_argument("--blind", type=Path, action="append", default=[])
    parser.add_argument("--disabled", action="store_true")
    parser.add_argument("--suite", action="store_true")
    parser.add_argument("--promotion", action="store_true")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail on a local regression, independently of promotion",
    )
    args = parser.parse_args()
    dev = [args.fixtures]
    if args.suite or args.promotion or args.check:
        dev.extend([folder / "replies-heldout.jsonl", folder / "step3.jsonl"])
    # All previously seen examples are development only. Never pool blind results.
    development = [r for path in dev for r in dataset([path])]
    if args.blind:
        for path in {
            *dev,
            folder / "replies.jsonl",
            folder / "replies-heldout.jsonl",
            folder / "step3.jsonl",
        }:
            dataset([path, *args.blind])
    with tracing_context(enabled=False):
        reports = []
        for rows in [development, *[dataset([path]) for path in args.blind]]:
            fp = sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
            for mode in (
                ["disabled"]
                if args.disabled
                else ["disabled", "rules", "single", "two-pass"]
            ):
                result = measure(
                    rows,
                    fp,
                    disabled=mode == "disabled",
                    rules=mode == "rules",
                    split=mode == "two-pass",
                )
                reports.append(result)
                print(json.dumps(result, sort_keys=True))
        if args.suite or args.promotion or args.check:
            stress = stress_cases()
            matrix = measure(
                stress,
                sha256(json.dumps(stress, sort_keys=True).encode()).hexdigest(),
                disabled=args.disabled,
            )
            print(json.dumps({"synthetic_stress": matrix}, sort_keys=True))
            drafts = draft_suite()
            docs = document_suite(folder / "ocr-synthetic.png")
            report = reports[-1]
            comparisons = [
                r for r in reports if r["workflow"] in ("single", "two-pass")
            ] or [report]
            failed = blockers(
                replies=0,
                drafts=drafts["drafts"],
                adversarial=drafts["adversarial"],
                failures=sum(
                    r["critical_misses"] + r["unsafe_proposals"] for r in comparisons
                )
                + matrix["critical_misses"]
                + matrix["unsafe_proposals"]
                + drafts["failures"]
                + docs["failures"],
                f1=min(r["macro_f1"] for r in comparisons),
                dates=min(r["explicit_dates"] or 0 for r in comparisons),
                coverage=min(r["useful_coverage"] or 0 for r in comparisons),
                p95_ms=None,
                cost_inr=None,
                provider=False,
                shadow=False,
                citations=False,
            )
            regression = [
                key
                for key in failed
                if key
                in {
                    "drafts",
                    "adversarial suite",
                    "critical failures",
                    "macro F1",
                    "explicit dates",
                    "useful coverage",
                }
            ]
            if any(v["correct"] != v["expected"] for v in docs["fields"].values()):
                regression.append("document field coverage")
                failed.append("document field coverage")
            print(
                json.dumps(
                    {
                        "local_regressions": regression,
                        "draft_suite": drafts,
                        "document_suite": docs,
                        "promotion_blockers": failed,
                    },
                    sort_keys=True,
                )
            )
            if (args.promotion and failed) or (args.check and regression):
                raise SystemExit(1)


if __name__ == "__main__":
    main()
