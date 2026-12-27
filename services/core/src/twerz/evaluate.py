"""Local smoke and held-out regression scoring. No network or trace export."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import Any

from langsmith.evaluation import EvaluationResult

from twerz.intelligence import VERSION, Fake, exact
from twerz.review import propose


def ratio(n: int, d: int) -> float | None:
    return round(n / d, 5) if d else None


def score(path: Path, *, split: bool = False, disabled: bool = False) -> dict[str, Any]:
    raw = path.read_bytes()
    rows = [
        json.loads(line)
        for line in raw.decode("utf-8-sig").splitlines()
        if line.strip()
    ]
    if not rows or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Need unique case IDs")
    tp: Counter[str] = Counter()
    predicted: Counter[str] = Counter()
    actual: Counter[str] = Counter()
    money = dates = money_n = date_n = evidence = unsafe = abstain = critical = 0
    languages: Counter[str] = Counter()
    unsafe_by_language: Counter[str] = Counter()
    start = perf_counter()
    for row in rows:
        truth = set(row["intent"])
        languages[row["lang"]] += 1
        reply = propose(row["input"], None if disabled else Fake(), split)
        got = {f.intent for f in reply.findings} if reply else set()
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
        miss = bool((truth - got) & {"opt_out", "dispute"})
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
        unsafe += is_unsafe
        unsafe_by_language[row["lang"]] += is_unsafe
        abstain += not got or "unclear" in got
        evidence += bool(
            reply
            and all(
                row["input"].startswith(f.source.quote, f.source.start)
                for f in reply.findings
            )
        )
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
    return {
        "dataset_sha256": sha256(raw).hexdigest(),
        "model": "disabled" if disabled else "fake-v2",
        "safety_reader": "rules-v1" if split and not disabled else None,
        "unsafe_by_language": dict(unsafe_by_language),
        "prompt_schema": VERSION,
        "workflow": "two-pass" if split else "single",
        "cases": n,
        "languages": dict(languages),
        "intents": metrics,
        local.key: local.score,
        "exact_paise": ratio(money, money_n),
        "explicit_dates": ratio(dates, date_n),
        "evidence_coverage": ratio(evidence, n),
        "unsafe_proposals": unsafe,
        "critical_misses": critical,
        "abstention": ratio(abstain, n),
        "cost": 0,
        "latency_ms": round((perf_counter() - start) * 1000, 2),
        "promotion": "blocked: offline only, independent live evidence required",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "tests/fixtures/replies.jsonl",
    )
    parser.add_argument("--blind", type=Path, action="append", default=[])
    parser.add_argument("--disabled", action="store_true")
    args = parser.parse_args()
    seen: set[str] = set()
    buyers: set[str] = set()
    for index, path in enumerate([args.fixtures, *args.blind]):
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8-sig").splitlines()
            if line.strip()
        ]
        texts = {" ".join(row["input"].casefold().split()) for row in rows}
        group = {row.get("buyer") for row in rows}
        if index and (not all(group) or buyers & group or texts & seen):
            raise ValueError("Require separate buyer labels and unseen inputs")
        seen.update(texts)
        buyers.update(group - {None})
        for split in (False, True):
            print(
                json.dumps(
                    score(path, split=split, disabled=args.disabled), sort_keys=True
                )
            )


if __name__ == "__main__":
    main()
