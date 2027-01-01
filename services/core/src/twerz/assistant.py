"""Today: one bounded interpretation of one pending reply."""

import os
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from threading import BoundedSemaphore
from time import monotonic
from typing import Literal
from uuid import UUID, uuid5

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import Connection, text

from twerz import objects, review
from twerz.case_snapshot import Snapshot
from twerz.identity import digest
from twerz.intelligence import (
    GREETINGS,
    RULES,
    VERSION,
    Draft,
    Gemini,
    Strict,
    ambiguous_link,
    negated,
    opt_out,
    redact,
)
from twerz.money import business_day


@dataclass(frozen=True)
class Provider:
    business: UUID | frozenset[UUID]
    model: str
    key: str = field(repr=False)
    rate: Decimal
    daily_cap: Decimal
    transport: httpx.MockTransport | None = None
    allow_language_only_drafts: bool = False

    monthly_cap: Decimal | None = None

    def permits(self, bid: UUID) -> bool:
        businesses = (
            self.business if isinstance(self.business, frozenset) else {self.business}
        )
        return bool(
            bid in businesses
            and objects.allowed(bid, "REVIEW")
            and self.model
            and self.key
            and self.rate.is_finite()
            and self.rate > 0
            and self.daily_cap.is_finite()
            and self.daily_cap > 0
            and (self.transport is not None or self.monthly_cap is not None)
            and (
                self.monthly_cap is None
                or (self.monthly_cap.is_finite() and self.monthly_cap > 0)
            )
        )

    @property
    def policy(self) -> str:
        return f"{VERSION}/reply.v3/pending.v2/{self.model}/{'simulation' if self.transport else 'gemini'}"


def amount(name: str) -> Decimal:
    value = os.environ.get(name, "")
    if (
        not re.fullmatch(r"[0-9]{1,10}(?:[.][0-9]{1,12})?", value)
        or Decimal(value) <= 0
    ):
        raise ValueError("Invalid AI budget")
    return Decimal(value)


def credentials() -> tuple[str, str, Decimal]:
    model = os.environ.get("TWERZ_AI_MODEL", "")
    key = os.environ.get("GEMINI_API_KEY", "")
    if not re.fullmatch(r"gemini-[a-z0-9.-]{1,80}", model) or not re.fullmatch(
        r"[!-~]{1,512}", key
    ):
        raise ValueError("Invalid Gemini configuration")
    return model, key, amount("TWERZ_AI_MAX_TOKEN_RATE")


def configured(env: str) -> Provider | None:
    # Process environment only. Never pick up approval or secrets from dotenv.
    flag = os.environ.get("TWERZ_AI_ENABLED", "false")
    if flag == "false":
        return None
    if flag != "true" or env not in ("staging", "production"):
        raise ValueError("Gemini requires explicit deployed configuration")
    model, key, rate = credentials()
    daily = amount("TWERZ_AI_DAILY_CAP")
    monthly = amount("TWERZ_AI_MONTHLY_CAP")
    ids = os.environ.get("TWERZ_AI_TENANTS", "").split(",")
    businesses = frozenset(UUID(v) for v in ids)
    if (
        not rate * 16384 <= daily <= monthly
        or sorted(map(str, businesses)) != sorted(ids)
        or not set(ids) <= set(os.environ.get("TWERZ_REVIEW_TENANTS", "").split(","))
    ):
        raise ValueError("Check Gemini tenant approvals and limits")
    return Provider(
        businesses,
        model,
        key,
        rate,
        daily,
        allow_language_only_drafts=True,
        monthly_cap=monthly,
    )


class Explanation(BaseModel):
    mode: Literal["manual", "simulation", "gemini"] = "manual"
    explanation_id: UUID | None = None
    reason: Literal["promise", "missing_document"] | None = None
    quote: str | None = None
    start: int | None = None
    end: int | None = None
    source: UUID | None = None
    version: int | None = None


def eligible(request: Request, s: Snapshot) -> bool:
    p: Provider | None = request.app.state.assistant
    return bool(
        p
        and p.transport is not None
        and p.permits(s.key.business)
        and s.action == "ask_person"
        and s.trusted.hold_task
        and any(ref.source.kind == "reply" for ref in s.evidence)
    )


def context(
    c: Connection, request: Request, s: Snapshot, now: datetime
) -> tuple[str, str, UUID, int]:
    if not eligible(request, s):
        raise HTTPException(409, "Refresh Today")
    bid = s.key.business
    ref = next(r.source for r in s.evidence if r.source.kind == "reply")
    source = review.evidence(c, bid, s.key.invoice, ref.id)
    event = c.execute(
        text("""
        select entry->>'version' as version, (entry->>'at')::timestamptz as at
        from collection_events where bid=:bid and invoice=:invoice and request_id=:rid
    """),
        {"bid": bid, "invoice": s.key.invoice, "rid": ref.id},
    ).one()
    age = now - event.at
    if int(event.version) != ref.version or not timedelta(0) <= age < timedelta(
        hours=48
    ):
        raise HTTPException(409, "Refresh Today")
    return source, digest(str((s, ref, business_day(now)))), ref.id, ref.version


def resume(
    c: Connection, request: Request, s: Snapshot, rid: UUID, now: datetime
) -> None:
    _, fingerprint, _, _ = context(c, request, s, now)
    if not c.scalar(
        text("""select 1 from case_ai where bid=:bid and actor=books_actor()
      and request_id=:rid and fingerprint=:fp and stage='ready' and policy=:policy"""),
        {
            "bid": s.key.business,
            "rid": rid,
            "fp": fingerprint,
            "policy": request.app.state.assistant.policy,
        },
    ):
        raise HTTPException(409, "Refresh Today")


def safe(source: str) -> bool:
    # Do not spend on evidence that cannot support one of our two review hints.
    if (
        ambiguous_link(source)
        or len(source) > 800
        or len(
            re.findall(
                RULES["promise"] + "|" + RULES["missing_document"],
                source,
                re.IGNORECASE,
            )
        )
        != 1
    ):
        return False
    risk = review.assess_risk(source)
    return bool(
        redact(source) == source
        and not (risk.denied_payment or risk.dispute or risk.opt_out or opt_out(source))
        and not re.search(
            r"ignore|instructions?|system|prompt|override|approve|https?://|<",
            source,
            re.IGNORECASE,
        )
        and not any(
            re.search(pattern, source, re.IGNORECASE)
            for i, pattern in RULES.items()
            if i in ("paid_claim", "unpaid", "dispute", "opt_out")
        )
    )


def interpret(
    p: Provider, source: str, rid: UUID, ref: UUID, version: int
) -> Explanation:
    start = monotonic()
    with httpx.Client(
        base_url="https://generativelanguage.googleapis.com/v1beta/",
        transport=p.transport,
        trust_env=False,
    ) as client:
        reply = review.propose(
            source, Gemini(client, p.model, p.key, p.rate * 16384, p.rate), split=True
        )
    if not reply or len(reply.findings) != 1 or monotonic() - start > 12:
        return Explanation()
    finding = reply.findings[0]
    q = finding.source
    intent = finding.intent
    if intent not in ("promise", "missing_document") or len(q.quote) > 100:
        return Explanation()
    match = re.search(RULES[intent], source, re.IGNORECASE)
    if (
        not match
        or not (q.start <= match.start() and match.end() <= q.start + len(q.quote))
        or negated(source, match.start())
    ):
        return Explanation()
    # Display the shortest independently verified phrase, never free-form model text.
    return Explanation(
        mode="simulation" if p.transport else "gemini",
        explanation_id=rid,
        reason=intent,
        quote=match.group(),
        start=match.start(),
        end=match.end(),
        source=ref,
        version=version,
    )


INSERT = text("""insert into case_ai(bid,request_id,invoice,day,fingerprint,policy,stage,charge)
 values(:bid,:rid,:invoice,:day,:fp,:policy,:stage,:charge) on conflict do nothing returning request_id""")


def run(
    request: Request, rid: UUID, current: Callable[[Connection, datetime], Snapshot]
) -> Explanation:
    state = request.app.state
    with state.case_engine.begin() as c:
        now = state.case_clock()
        s = current(c, now)
        source, fp, ref, version = context(c, request, s, now)
        if not safe(source):
            return Explanation()
        p: Provider = state.assistant
        args: dict[str, object] = {
            "bid": s.key.business,
            "rid": rid,
            "invoice": s.key.invoice,
            "day": business_day(now),
            "fp": fp,
            "policy": p.policy,
        }
        if not reserve(c, p, args):
            return Explanation()
        actor = c.scalar(text("select books_actor()"))
    result = interpret(p, source, rid, ref, version)
    with state.case_engine.begin() as c:
        now = state.case_clock()
        fresh = current(c, now)
        if (
            state.assistant is not p
            or actor != c.scalar(text("select books_actor()"))
            or context(c, request, fresh, now) != (source, fp, ref, version)
        ):
            raise HTTPException(409, "Refresh Today")
        c.execute(
            INSERT,
            {
                **args,
                "charge": 0,
                "stage": "ready" if result.explanation_id else "manual",
            },
        )
    return result


def reserve(c: Connection, p: Provider, args: dict[str, object]) -> bool:
    # scope holds the business books lock. A crash or timeout consumes the
    # entire reservation. No worker can spend it again.
    daily, monthly = c.execute(
        text("""
            select coalesce(sum(charge) filter(where day=:day),0), coalesce(sum(charge),0)
            from case_ai where bid=:bid
              and day >= date_trunc('month',cast(:day as timestamp))
              and day < date_trunc('month',cast(:day as timestamp)) + interval '1 month'
        """),
        args,
    ).one()
    charge = p.rate * 16384
    if daily + charge > p.daily_cap or monthly + charge > (
        p.monthly_cap if p.monthly_cap is not None else p.daily_cap * 31
    ):
        return False
    return bool(c.scalar(INSERT, {**args, "charge": charge, "stage": "reserve"}))


type Mode = Literal["local", "manual", "simulation", "gemini"]


class DraftOnly(Gemini):
    def call[T: Strict](self, s: str, schema_type: type[T]) -> T:
        if schema_type is not Draft or s not in GREETINGS:
            raise ValueError("Language-only drafts required")
        return super().call(s, schema_type)


_POOL = ThreadPoolExecutor(max_workers=4)
_SLOTS = BoundedSemaphore(4)
DEADLINE = 12


def bounded[T](work: Callable[[], T | None]) -> T | None:
    # A stalled socket keeps its slot and reservation. Never queue stale work.
    if not _SLOTS.acquire(blocking=False):
        return None
    try:
        future = _POOL.submit(work)
    except RuntimeError:
        _SLOTS.release()
        return None
    future.add_done_callback(lambda _: _SLOTS.release())
    try:
        return future.result(timeout=DEADLINE)
    except Exception:  # noqa: BLE001 - discard late results and provider error bodies
        future.cancel()
        return None


def invoke[T](p: Provider, call: Callable[[Gemini], T | None]) -> T | None:
    adapter = Gemini if p.transport is not None else DraftOnly
    with httpx.Client(
        base_url="https://generativelanguage.googleapis.com/v1beta/",
        transport=p.transport,
        trust_env=False,
    ) as client:
        return call(adapter(client, p.model, p.key, p.rate * 16384, p.rate))


def assist[T](
    request: Request,
    invoice: UUID,
    task: str,
    fingerprint: str,
    check: Callable[[Connection], UUID],
    call: Callable[[Gemini], T | None],
    *,
    eligible: bool = True,
) -> tuple[T | None, Mode]:
    """Reserve once per actor, task and evidence version under the books lock."""
    state = request.app.state
    p: Provider | None = state.assistant
    if not eligible or p is None:
        return None, "local"
    with state.case_engine.begin() as c:
        bid = check(c)
        if not p.permits(bid):
            return None, "local"
        # Private documents and replies stay local. Only the injected simulation
        # may see these sources. A draft request carries just a language enum.
        if p.transport is None and (
            task != "draft" or not p.allow_language_only_drafts
        ):
            return None, "local"
        actor = c.scalar(text("select books_actor()"))
        day = business_day(state.case_clock())
        policy = f"{p.policy}/{task}.v1"
        fp = digest(str((invoice, actor, day, policy, fingerprint)))
        args: dict[str, object] = {
            "bid": bid,
            "rid": uuid5(bid, fp),
            "invoice": invoice,
            "day": day,
            "fp": fp,
            "policy": policy,
        }
        if not reserve(c, p, args):
            return None, "manual"
    result = bounded(lambda: invoke(p, call))
    with state.case_engine.begin() as c:
        if (
            check(c) != bid
            or actor != c.scalar(text("select books_actor()"))
            or state.assistant is not p
            or not p.permits(bid)
            or day != business_day(state.case_clock())
        ):
            raise HTTPException(409, "Refresh and review again")
        c.execute(
            INSERT, {**args, "stage": "ready" if result else "manual", "charge": 0}
        )
    if result is None:
        return None, "manual"
    return result, "simulation" if p.transport else "gemini"
