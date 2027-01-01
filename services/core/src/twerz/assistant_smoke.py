"""Explicit, single-request Gemini contract check. No database or user input."""

import argparse
import os
from decimal import Decimal, InvalidOperation
from time import monotonic
from uuid import uuid4

from twerz.assistant import Provider, interpret


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorized-synthetic", action="store_true", required=True)
    args = parser.parse_args()
    try:
        rate = Decimal(os.environ["TWERZ_AI_MAX_TOKEN_RATE"])
        cap = Decimal(os.environ["TWERZ_AI_SMOKE_CAP"])
        model = os.environ["TWERZ_AI_MODEL"].strip()
        key = os.environ["GEMINI_API_KEY"].strip()
        if not (
            args.authorized_synthetic
            and model
            and key
            and rate.is_finite()
            and cap.is_finite()
            and 0 < rate * 16384 <= cap
        ):
            raise ValueError
    except (KeyError, ValueError, InvalidOperation):
        parser.error("Missing model, key or sufficient finite synthetic budget")
    provider = Provider(uuid4(), model, key, rate, cap)
    started = monotonic()
    result = interpret(provider, "We will pay Friday", uuid4(), uuid4(), 1)
    if (
        result.mode != "gemini"
        or result.reason != "promise"
        or result.quote != "will pay"
    ):
        raise SystemExit("Manual fallback. Live contract unverified.")
    print(
        f"Gemini synthetic contract passed in {monotonic() - started:.2f}s. No quality claim."
    )


if __name__ == "__main__":
    main()
