"""Review resumes from the scoped journal. No cross-request model memory."""

import re
import subprocess
from pathlib import Path
from threading import BoundedSemaphore
from typing import TypedDict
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
    Fake,
    Language,
    Ports,
    Reply,
    Scan,
    Strict,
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
        return Scan(source=source, document=Fake().extract_document(source))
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
            r"n['’]t (?:yet )?paid|not (?:yet )?paid|payment nahi kiya|भुगतान नहीं"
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


class Proposal(Strict):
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
    @app.post("/api/v1/review/{invoice}/{key}")
    def review(request: Request, invoice: UUID, key: UUID, version: int) -> Proposal:
        with engine.begin() as c:
            bid = store.scope(c, request)
            objects.require(bid, "REVIEW")
            actor = c.scalar(text("select books_actor()"))
            source = evidence(c, bid, invoice, key)
            if version != store.revision(c, bid):
                raise HTTPException(409, "Refresh first")
        r = propose(source, Fake())
        with engine.begin() as c:
            if (
                store.scope(c, request) != bid
                or c.scalar(text("select books_actor()")) != actor
                or version != store.revision(c, bid)
            ):
                raise HTTPException(409, "Refresh first")
        a, d = exact(r) if r else (None, None)
        return Proposal(reply=r, amount=str(a) if a else None, day=d)

    @app.post("/api/v1/draft/{invoice}")
    def draft(request: Request, invoice: UUID, language: Language, version: int) -> str:
        from twerz import issues
        from twerz.today import BILLS, fresh

        with engine.begin() as c:
            bid = store.scope(c, request)
            objects.require(bid, "REVIEW")
            j = Journal.load(c, bid)
            if invoice not in j.rows:
                raise HTTPException(404, "Invoice unavailable")
            day = business_day(clock())
            facts = c.execute(
                text(
                    f"select as_of, conflict from ({BILLS}) latest where invoice=:invoice"
                ),
                {"bid": bid, "invoice": invoice},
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
            return render(Fake().draft_message(language), int(j.balance(invoice)), day)
