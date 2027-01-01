"""Review resumes from the scoped journal. No cross-request model memory."""

import re
import subprocess
from datetime import timedelta
from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal, TypedDict
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from mcp import types as mcp
from sqlalchemy import Connection, Engine, text

from twerz import book_store as store
from twerz import objects
from twerz.collections import Journal
from twerz.intelligence import (
    DATE,
    Language,
    LocalRules,
    Ports,
    Reply,
    Scan,
    Strict,
    ambiguous_link,
    document_values,
    exact,
    grounded,
    render,
)
from twerz.ledger import Clock
from twerz.money import business_day

slots = BoundedSemaphore(2)


def recognize(data: bytes) -> Scan:
    if not slots.acquire(False):
        raise HTTPException(429, "OCR busy. Review manually")
    try:
        result = subprocess.run(
            ["node", str(Path(__file__).resolve().parents[2] / "ocr/read.cjs")],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=True,
        )
        source = result.stdout.decode().strip()
        if not source:
            raise ValueError
        source = source.replace("\f", "\n")
        document, warnings = document_values(source)
        return Scan(source=source, document=document, warnings=warnings)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise HTTPException(503, "OCR unavailable. Review manually") from None
    finally:
        slots.release()


class State(TypedDict):
    source: str
    result: Reply | None


class RiskCheck(Strict):
    opt_out: bool
    dispute: bool
    denied_payment: bool


def assess_risk(source: str) -> RiskCheck:
    """Independent conservative second reader. No access to the proposal or tools."""

    def matches(pattern: str) -> bool:
        return bool(re.search(pattern, source, re.IGNORECASE))

    return RiskCheck(
        opt_out=matches(
            r"leave me alone|remove me|take me off|unsubscribe|no (?:further|more) (?:messages|calls)|do not message|संपर्क न करें|मत भेज"
        ),
        dispute=matches(
            r"disput|defect|damaged|wrong (?:bill|price)|damaged goods|खराब|गलत"
        ),
        denied_payment=matches(
            r"n['’]t (?:yet )?paid|not (?:yet )?paid|(?:payment|paid)\s+nahin?\s+kiya|भुगतान नहीं"
        ),
    )


def propose(source: str, provider: Ports | None, split: bool = False) -> Reply | None:
    if provider is None or not source or len(source) > 4000:
        return None

    def interpret(state: State) -> dict[str, Reply]:
        return {"result": provider.interpret_reply(state["source"])}

    def verify(state: State) -> dict[str, Reply | None]:
        reply = state["result"]
        if (
            not reply
            or not grounded(reply, source)
            or not reply.findings
            or any(
                not source.startswith(f.source.quote, f.source.start)
                for f in reply.findings
            )
        ):
            return {"result": None}
        return {"result": reply}

    def safety_review(state: State) -> dict[str, Reply | None]:
        # Independent pass sees only the evidence. A critical disagreement abstains.
        first = state["result"]
        if first is None:
            return {"result": None}
        risk = assess_risk(state["source"])
        intents = {f.intent for f in first.findings}
        if (
            risk.opt_out
            and "opt_out" not in intents
            or risk.dispute
            and "dispute" not in intents
            or risk.denied_payment
            and "paid_claim" in intents
        ):
            return {"result": None}
        return {"result": first}

    try:
        with tracing_context(enabled=False):
            g = StateGraph(State)
            g.add_node("interpret", interpret)
            g.add_node("verify", verify)
            g.add_edge(START, "interpret")
            if split:
                g.add_node("compare", safety_review)
                g.add_edge("interpret", "compare")
                g.add_edge("compare", "verify")
            else:
                g.add_edge("interpret", "verify")
            g.add_edge("verify", END)
            state: State = {"source": source, "result": None}
            result: Reply | None = g.compile().invoke(state, {"recursion_limit": 5})[
                "result"
            ]
            return result
    except Exception:  # noqa: BLE001 - provider boundary must fail closed
        # Never leak provider bodies or evidence into the error response.
        return None


class Wording(Strict):
    mode: Literal["local", "simulation", "gemini", "manual"]
    greeting: str
    body: str


def next_check(reply: Reply | None) -> str:
    """Internal review hints only. The pending event continues to hold the buyer."""
    if not reply:
        return "review"
    intents = {f.intent for f in reply.findings}
    if "opt_out" in intents:
        return "suppress"
    if "dispute" in intents or "missing_document" in intents:
        return "hold_and_verify" if "paid_claim" in intents else "hold"
    if "paid_claim" in intents:
        return "verify_bank"
    if intents == {"promise"} and "intent" not in reply.confirm:
        return "confirm_date" if "date" in reply.confirm else "confirm_promise"
    return "review"


class Proposal(Strict):
    check: str
    mode: Literal["local", "simulation", "gemini", "manual"] = "local"
    reply: Reply | None
    amount: str | None
    day: str | None


def read_resource(
    c: Connection, bid: UUID, invoice: UUID, key: UUID, request: mcp.ReadResourceRequest
) -> mcp.ReadResourceResult:
    # A single request-scoped resource. No listing, external transport or model tool.
    uri = f"twerz://invoice/{invoice}/reply/{key}"
    if request.params.uri != uri:
        raise HTTPException(404, "Reply unavailable")
    j = Journal.load(c, bid, for_posting=invoice)
    e = j.pending.get(key)
    if not e or not e.inbound or e.invoice != invoice:
        raise HTTPException(404, "Reply unavailable")
    return mcp.ReadResourceResult(
        contents=[mcp.TextResourceContents(uri=uri, text=e.evidence)]
    )


def evidence(c: Connection, bid: UUID, invoice: UUID, key: UUID) -> str:
    request = mcp.ReadResourceRequest.model_validate(
        {
            "method": "resources/read",
            "params": {"uri": f"twerz://invoice/{invoice}/reply/{key}"},
        }
    )
    (resource,) = read_resource(c, bid, invoice, key, request).contents
    if not isinstance(resource, mcp.TextResourceContents):
        raise HTTPException(404, "Reply unavailable")
    return resource.text


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    from twerz import assistant

    @app.post("/api/v1/review/{invoice}/{key}")
    def review(request: Request, invoice: UUID, key: UUID, version: int) -> Proposal:
        with engine.begin() as c:
            bid = store.scope(c, request)
            objects.require(bid, "REVIEW")
            actor = c.scalar(text("select books_actor()"))
            source = evidence(c, bid, invoice, key)
            if version != store.revision(c, bid):
                raise HTTPException(409, "Refresh first")
            entry = Journal.load(c, bid, for_posting=invoice).pending[key]

        def current(c: Connection) -> UUID:
            if (
                store.scope(c, request) != bid
                or c.scalar(text("select books_actor()")) != actor
                or version != store.revision(c, bid)
                or evidence(c, bid, invoice, key) != source
            ):
                raise HTTPException(409, "Refresh first")
            objects.require(bid, "REVIEW")
            return bid

        # Resolve risks locally before inference. A model never removes a hold.
        local = propose(source, LocalRules())
        allowed = assistant.safe(source) and timedelta(
            0
        ) <= clock() - entry.at < timedelta(hours=48)
        r, mode = assistant.assist(
            request,
            invoice,
            "reply",
            str((key, version)),
            current,
            lambda model: propose(source, model, True),
            eligible=allowed,
        )
        if not r:
            r = local
        with engine.begin() as c:
            current(c)
            if mode in ("simulation", "gemini") and not timedelta(
                0
            ) <= clock() - entry.at < timedelta(hours=48):
                raise HTTPException(409, "Refresh first")
        a, d = exact(r) if r else (None, None)
        if (
            r
            and r.when
            and r.when.quote.lower() in ("today", "tomorrow", "yesterday")
            and len(r.findings) == 1
            and not ambiguous_link(source)
            and len(re.findall(DATE, source, re.IGNORECASE)) == 1
            and not re.search(r"\bor\b|या|\d+/\d+", source, re.IGNORECASE)
        ):
            offset = {"today": 0, "tomorrow": 1, "yesterday": -1}[r.when.quote.lower()]
            if (r.findings[0].intent, offset) in (
                ("promise", 1),
                ("promise", 0),
                ("paid_claim", 0),
                ("paid_claim", -1),
            ):
                d = (business_day(entry.at) + timedelta(days=offset)).isoformat()
        return Proposal(
            check=next_check(r), mode=mode, reply=r, amount=str(a) if a else None, day=d
        )

    @app.post("/api/v1/draft/{invoice}")
    def draft(
        request: Request, invoice: UUID, language: Language, version: int
    ) -> Wording:
        from twerz import issues
        from twerz.today import BILLS, fresh

        day = business_day(clock())

        def facts_now(c: Connection) -> tuple[UUID, object, int]:
            bid = store.scope(c, request)
            objects.require(bid, "REVIEW")
            j = Journal.load(c, bid)
            if invoice not in j.rows:
                raise HTTPException(404, "Invoice unavailable")
            if business_day(clock()) != day:
                raise HTTPException(409, "Refresh first")
            facts = c.execute(
                text(
                    f"select as_of, conflict from ({BILLS}) latest where invoice=:invoice"
                ),
                {"bid": bid, "invoice": invoice, "day": day},
            ).first()
            if (
                version != store.revision(c, bid)
                or not facts
                or facts.conflict
                or not fresh(facts.as_of, day)
                or j.position(invoice, day).held
                or issues.blocking(issues.history(c, bid), j, invoice)
                or int(j.balance(invoice)) <= 0
            ):
                raise HTTPException(409, "Check holds and current facts")
            return bid, c.scalar(text("select books_actor()")), int(j.balance(invoice))

        with engine.begin() as c:
            initial = facts_now(c)

        def check(c: Connection) -> UUID:
            if facts_now(c) != initial:
                raise HTTPException(409, "Review again")
            return initial[0]

        proposal, mode = assistant.assist(
            request,
            invoice,
            "draft",
            str((version, language)),
            check,
            lambda model: model.draft_message(language),
        )
        with engine.begin() as c:
            check(c)
        copy = proposal or LocalRules().draft_message(language)
        return Wording(
            mode=mode, greeting=copy.greeting, body=render(copy, initial[2], day)
        )
