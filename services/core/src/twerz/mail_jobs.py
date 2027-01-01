"""Local collections adapter. This module has no network transport."""

import hashlib
import hmac
import html
import os
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import Engine, text

from twerz.adapters.database import database
from twerz.config import WorkerSettings
from twerz.intelligence import opt_out
from twerz.ledger import Clock
from twerz.mail import Callback, Data, Thread, check, latest, template_body
from twerz.money import INDIA


def rule_checks(t: Thread, i: UUID, rule: Data, d: Data, day: date) -> dict[str, bool]:
    grants = {
        e["address"]
        for e in t.events
        if e["action"] == "grant"
        and e["buyer"] == t.buyer(i)
        and t.permission(e["buyer"], e["address"]).get("action") == "grant"
    }
    standing = bool(rule.get("standing_until"))
    return {
        "incident review required": rule.get("incident")
        != latest(t.events, "pause", "resume").get("id"),
        "standing terms changed": standing and rule["version_at_review"] != t.version,
        "broken promise": standing
        and any(
            any(int(amount) > 0 for amount in t.j.position(k, day).missed.values())
            for k in t.j.rows
            if t.j.related(i, k)
        ),
        "review recipient": grants != {rule["address"]}
        or d["address"] != rule["address"]
        or rule["permission"] != d["permission"],
        "review policy": rule["policy"] != t.policy.get("id"),
        "review terms": d.get("language") != rule["language"] or bool(d.get("proof")),
        "overdue threshold": (day - t.j.rows[i].due).days < rule["overdue"],
        "exposure limit": sum(
            int(t.j.balance(k)) for k in t.j.rows if t.j.related(i, k)
        )
        > int(rule["ceiling"]),
        "holiday": day.isoformat() in rule["holidays"],
        "schedule snoozed": bool(
            rule.get("snooze") and day.isoformat() < rule["snooze"]
        ),
    }


def forecast(t: Thread, i: UUID) -> list[Data]:
    rule = latest(t.events, "rule", invoice=str(i))
    if rule.get("mode", "off") == "off":
        return []
    buyer = t.buyer(i)
    d = {
        "address": rule["address"],
        "permission": rule["permission"],
        "version": t.version,
        "expires": (t.now + timedelta(days=8)).isoformat(),
        "proof": None,
        "language": rule["language"],
        "bank_check": latest(t.events, "bank_check", buyer=buyer).get("id"),
        "last_pause": latest(t.events, "policy", enabled=False).get("id"),
        "incident": latest(t.events, "pause", "resume").get("id"),
        "rule": rule["id"],
        "forecast": True,
    }
    result = []
    original = t.now
    local = original.astimezone(INDIA)
    try:
        for offset in range(7):
            start = (local + timedelta(days=offset)).replace(
                hour=t.policy.get("start", 9), minute=0, second=0, microsecond=0
            )
            decision = max(start, local)
            t.now = decision.astimezone(UTC)
            reasons = t.reasons(i, d)
            if start.weekday() >= 5 or decision.hour >= t.policy.get("end", 18):
                reasons.append("outside window")
            day = decision.date().isoformat()
            if rule.get("standing_until") and day > rule["standing_until"]:
                reasons.append("standing approval expired")
            result.append(
                {
                    "day": day,
                    "message": template_body(
                        rule["template"],
                        rule["language"],
                        int(t.j.balance(i)),
                        decision.date(),
                    )
                    if rule.get("standing_until") and not reasons
                    else "",
                    "version": t.version,
                    "decision": t.now.isoformat(),
                    "bill": t.j.rows[i].bill,
                    "amount": str(t.j.balance(i)),
                    "address": d["address"],
                    "reasons": reasons,
                    "rule": rule["id"],
                    "mode": rule["mode"],
                }
            )
    finally:
        t.now = original
    return result


@dataclass(frozen=True)
class Envelope:
    account: UUID
    submission: UUID
    recipient: str
    subject: str
    body: str
    markup: str
    sender: str = "collections@example.test"


type Outcome = Literal["accepted", "temporary", "rejected", "unknown"]


class Transport(Protocol):
    def incident(self) -> str | None: ...
    def submit(self, message: Envelope) -> Outcome: ...
    def lookup(self, account: UUID, submission: UUID) -> Outcome: ...


class LocalSink:
    def incident(self) -> str | None:
        return None

    def submit(self, message: Envelope) -> Outcome:
        return "accepted"

    def lookup(self, account: UUID, submission: UUID) -> Outcome:
        return "unknown"


def settle(t: Thread, a: Data, outcome: Outcome) -> None:
    s = a["submission"]
    i = UUID(a["invoice"])
    if latest(t.events, "acknowledged", "rejected", "blocked", submission=s):
        return
    if latest(t.events, "unknown", submission=s):
        if outcome not in ("accepted", "rejected"):
            return
        t.add("reconciled", i, submission=s)
    if outcome == "accepted":
        t.add("accepted", i, submission=s, draft=a["draft"])
        t.add("acknowledged", i, submission=s)
    elif outcome == "temporary":
        attempts = sum(
            e["action"] == "temporary" and e.get("submission") == s for e in t.events
        )
        if attempts < 2:
            t.add(
                "temporary",
                i,
                submission=s,
                wake=(t.now + timedelta(minutes=5 * (attempts + 1))).isoformat(),
            )
        else:
            t.add("blocked", i, submission=s, reasons=["retry limit"])
    else:
        t.add(outcome, i, submission=s)
        if outcome == "unknown":
            t.add("pause", i, reasons=["Reconcile unknown delivery"])


def tick(engine: Engine, clock: Clock, transport: Transport) -> None:
    with engine.begin() as c:
        jobs = list(c.scalars(text("select pending_mail()")))
    for job in jobs:
        process(engine, job, clock, transport)


BEGIN = text("select * from begin_mail(:job,null,null)")


def process(engine: Engine, job: UUID, clock: Clock, transport: Transport) -> None:
    incident = transport.incident()
    with engine.begin() as c:
        row = c.execute(BEGIN, {"job": job}).first()
        if not row:
            return
        t = Thread(c, None, clock, job=(row.business, row.who))
        s = str(row.source_id)
        a = latest(t.events, "approved", "rule", id=s)
        i = UUID(a["invoice"])
        if incident and latest(t.events, "pause", "resume").get("action") != "pause":
            t.add(
                "pause",
                i,
                reasons=[
                    incident
                    if incident
                    in (
                        "callback outage",
                        "cost ceiling",
                        "duplicate",
                        "wrong amount",
                        "wrong recipient",
                        "evidence lag",
                    )
                    else "provider health"
                ],
            )
        if a["action"] == "rule":
            if not row.valid or latest(t.events, "rule", invoice=str(i)) != a:
                return
            plan = forecast(t, i)[0]
            if (
                a.get("standing_until")
                and "stale records" in plan["reasons"]
                and latest(t.events, "pause", "resume").get("action") != "pause"
            ):
                t.add("pause", i, reasons=["evidence lag"])
                plan = forecast(t, i)[0]
            previous = latest(t.events, "forecast", rule=s, day=plan["day"])
            if (
                not previous
                or previous["reasons"] != plan["reasons"]
                or previous["amount"] != plan["amount"]
            ):
                t.add("forecast", i, **plan)
            return
        if latest(t.events, "blocked", "rejected", "acknowledged", submission=s):
            return
        last = latest(t.events, "handoff", "temporary", "unknown", submission=s)
        lookup = last.get("action") in ("handoff", "unknown")
        if lookup:
            if t.now < datetime.fromisoformat(last["at"]) + timedelta(minutes=2):
                return
        else:
            if not row.valid:
                t.add("blocked", i, submission=s, reasons=["owner access changed"])
                return
            if last and t.now < datetime.fromisoformat(last["wake"]):
                return
            waiting = latest(t.events, "waiting", submission=s)
            if (
                waiting
                and t.now < datetime.fromisoformat(waiting["wake"])
                and t.dispatch_reasons(i, a) == ["quiet hours"]
            ):
                return
            if t.reserve(s)["action"] != "submitting":
                return
            reasons = t.dispatch_reasons(i, a)
            if reasons:
                t.add("blocked", i, submission=s, reasons=reasons)
                return
            t.add("handoff", i, submission=s)
        d = a["draft"]
        check(
            re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,48}@example\.test", d["address"])
            and not re.search(r"[\r\n]", d["subject"])
            and not d["proof"],
            "Unsafe envelope",
        )
        message = Envelope(
            t.bid,
            UUID(s),
            d["address"],
            d["subject"],
            d["body"],
            "<pre>" + html.escape(d["body"]) + "</pre>",
        )
    try:
        result = (
            transport.lookup(message.account, message.submission)
            if lookup
            else transport.submit(message)
        )
    except (TimeoutError, ConnectionError):
        result = "unknown"
    if result not in ("accepted", "rejected") and (lookup or result != "temporary"):
        result = "unknown"
    with engine.begin() as c:
        row = c.execute(BEGIN, {"job": job}).first()
        if row:
            t = Thread(c, None, clock, job=(row.business, row.who))
            settle(t, a, result)


class Event(Callback):
    kind: Literal[
        "reply",
        "delivered",
        "read",
        "accepted",
        "hard_bounce",
        "soft_bounce",
        "complaint",
        "unsubscribe",
        "rejected",
        "auto_reply",
    ]  # type: ignore[assignment]
    submission: UUID


def intake(engine: Engine, account: UUID, b: Event, fp: str, clock: Clock) -> None:
    with engine.begin() as c:
        row = c.execute(
            text("select * from begin_mail(null,:account,:ref)"),
            {"account": account, "ref": b.submission},
        ).first()
        check(row, "Unknown thread", 404)
        assert row
        t = Thread(c, None, clock, job=(row.business, row.who))
        s = str(b.submission)
        a = latest(t.events, "approved", submission=s)
        prior = next((e for e in t.events if e["id"] == str(b.event)), None)
        if prior:
            check(prior.get("fp") == fp, "Event conflict")
            return
        if not a or not latest(t.events, "handoff", submission=s):
            t.add(
                "manual review",
                None,
                b.event,
                fp=fp,
                message=b.message,
                sender=b.sender,
                reply_to=s,
            )
            t.add("pause", None, reasons=["Review unknown thread"])
            return
        i = UUID(a["invoice"])
        address = a["draft"]["address"]
        if b.sender == address and b.kind in (
            "hard_bounce",
            "complaint",
            "unsubscribe",
        ):
            t.add("stop", i, source=str(b.event))
        if b.sender != address or b.invoice != i or b.kind == "auto_reply":
            if b.sender == address and b.kind == "reply" and opt_out(b.message):
                t.add("stop", i, source=str(b.event))
            t.add(
                "manual review",
                i,
                b.event,
                fp=fp,
                message=b.message,
                sender=b.sender,
                submission=s,
            )
            t.add("pause", i, reasons=["Check mismatched or automated reply"])
            return
        if b.kind in ("complaint", "soft_bounce", "hard_bounce"):
            t.add("pause", i, reasons=[b.kind])
        if b.kind == "rejected":
            if latest(t.events, "accepted", submission=s):
                t.add("pause", i, reasons=["Conflicting receipts"])
            settle(t, a, "rejected")
        elif latest(t.events, "rejected", submission=s):
            t.add("pause", i, reasons=["Conflicting receipts"])
        elif b.kind != "read":
            settle(t, a, "accepted")
        if b.kind == "reply":
            t.inbound(Callback.model_validate(b.model_dump()), fp)
            if t.events[-1]["action"] == "manual review":
                t.add("pause", i, reasons=["Review sender permission"])
            return
        action = "duplicate" if latest(t.events, b.kind, submission=s) else b.kind
        t.add(action, i, b.event, fp=fp, submission=s)


def register(app: FastAPI, clock: Clock) -> None:
    from collections import deque
    from time import monotonic

    received: deque[float] = deque()

    @app.post("/api/v1/mail/local-events", status_code=204)
    async def callback(request: Request) -> None:
        now = monotonic()
        while received and received[0] < now - 60:
            received.popleft()
        check(len(received) < 120, "Event limit", 429)
        received.append(now)
        stamp = request.headers.get("x-mail-time", "")
        signature = request.headers.get("x-mail-signature", "")
        check(
            re.fullmatch("[0-9]{10}", stamp)
            and abs(clock().timestamp() - int(stamp)) <= 300
            and re.fullmatch("[0-9a-f]{64}", signature),
            "Invalid event",
            403,
        )
        raw = b""
        async for chunk in request.stream():
            check(len(raw) + len(chunk) <= 8192, "Event too large", 413)
            raw += chunk
        try:
            account = UUID(os.environ["TWERZ_MAIL_TEST_ACCOUNT"])
        except (KeyError, ValueError):
            raise HTTPException(403, "Unregistered account") from None
        signed = f"local.{account}.{stamp}.".encode() + raw
        keys = [
            os.getenv("TWERZ_MAIL_TEST_KEY", ""),
            os.getenv("TWERZ_MAIL_TEST_PREVIOUS", ""),
        ]
        check(
            any(
                len(k) >= 32
                and hmac.compare_digest(
                    hmac.digest(k.encode(), signed, "sha256").hex(), signature
                )
                for k in keys
            ),
            "Invalid event",
            403,
        )
        try:
            event = Event.model_validate_json(raw)
        except ValidationError:
            raise HTTPException(422, "Invalid event") from None
        engine = database(WorkerSettings())
        try:
            intake(engine, account, event, hashlib.sha256(raw).hexdigest(), clock)
        finally:
            engine.dispose()


if __name__ == "__main__":
    import argparse
    import time

    from sqlalchemy.exc import SQLAlchemyError

    parser = argparse.ArgumentParser(description="Run the local collections sink")
    parser.add_argument(
        "--watch", action="store_true", help="Check the queue every minute"
    )
    args = parser.parse_args()
    settings = WorkerSettings()
    if settings.env not in ("local", "test"):
        raise SystemExit("Local simulation only")
    engine = database(settings)
    while True:
        try:
            tick(engine, lambda: datetime.now(UTC), LocalSink())
        except SQLAlchemyError:
            if not args.watch:
                raise SystemExit("Local queue unavailable") from None
            print("Local queue unavailable. Retrying in one minute.", flush=True)
        if not args.watch:
            break
        time.sleep(60)
