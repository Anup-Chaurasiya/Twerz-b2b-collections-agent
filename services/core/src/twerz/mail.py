"""Owner-operated local email simulator. The append-only journal doubles as outbox."""

import hashlib
import hmac
import json
import os
import re
from datetime import date, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Connection, Engine, text

from twerz import book_store as store
from twerz import issues
from twerz.collections import Entry, Journal, JournalSnapshot
from twerz.intelligence import Language, LocalRules, opt_out, render
from twerz.ledger import Clock
from twerz.money import INDIA, business_day
from twerz.today import BILLS, fresh

type Data = dict[str, Any]


class MailCommand(BaseModel, extra="forbid"):
    request_id: UUID
    invoice: UUID
    version: int
    revision: int
    action: Literal[
        "grant",
        "revoke",
        "stop",
        "policy",
        "bank_check",
        "preview",
        "approve",
        "note",
        "reply",
        "cancel",
        "rule",
        "resume",
        "contact",
        "compare",
    ]
    address: str = Field(
        default="", pattern=r"^[a-z0-9][a-z0-9._-]{0,48}@example\.test$"
    )
    purpose: Literal["balance", "documents"] = "balance"
    language: Language = "en"
    message: str = Field(default="", max_length=500, pattern=r"^[^\x00]*$")
    proof: UUID | None = None
    target: UUID | None = None
    fingerprint: str = ""
    enabled: bool = False
    start: int = Field(default=9, ge=0, le=23)
    end: int = Field(default=18, ge=1, le=24)
    mode: Literal["off", "shadow", "review"] = "off"
    overdue: int = Field(default=1, ge=1, le=365)
    ceiling: str = Field(default="100000000", pattern=r"^[1-9][0-9]{0,13}$")
    holidays: list[date] = Field(default_factory=list, max_length=60)
    snooze: date | None = None
    standing_until: date | None = None
    template: Literal["balance-v1", "confirm-v1"] = "balance-v1"
    cap: int = Field(default=1, ge=1, le=3)


class Callback(BaseModel, extra="forbid"):
    event: UUID
    kind: Literal["reply", "delivered", "read"]
    sender: str = Field(max_length=120, pattern=r"^[^\x00]*$")
    invoice: UUID | None = None
    submission: UUID | None = None
    message: str = Field(default="", max_length=500, pattern=r"^[^\x00]*$")


def digest(data: Data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def check(ok: object, reason: str, status: int = 409) -> None:
    if not ok:
        raise HTTPException(status, reason)


# Positive vocabulary for the editable courtesy line. Facts are rendered separately.
WORDS = {
    "hello",
    "dear",
    "team",
    "accounts",
    "good",
    "morning",
    "afternoon",
    "evening",
    "please",
    "kindly",
    "could",
    "you",
    "help",
    "us",
    "review",
    "check",
    "confirm",
    "the",
    "this",
    "our",
    "your",
    "balance",
    "statement",
    "invoice",
    "records",
    "and",
    "let",
    "know",
    "if",
    "have",
    "any",
    "questions",
    "queries",
    "clarification",
    "need",
    "a",
    "copy",
    "thank",
    "thanks",
    "for",
    "time",
    "support",
    "regards",
    "best",
    "warm",
    "with",
    "hi",
    "there",
    "would",
    "appreciate",
    "it",
    "when",
    "convenient",
    "reply",
    "share",
    "feedback",
    "namaste",
    "ji",
    "kripya",
    "apna",
    "apne",
    "hisaab",
    "dekh",
    "lein",
    "batayein",
    "agar",
    "koi",
    "sawaal",
    "ho",
    "toh",
    "humein",
    "batayen",
    "dhanyavaad",
    "shukriya",
    "aap",
    "ka",
    "karein",
    "नमस्ते",
    "जी",
    "कृपया",
    "अपना",
    "अपने",
    "हिसाब",
    "देख",
    "लें",
    "बताएं",
    "अगर",
    "कोई",
    "सवाल",
    "हो",
    "तो",
    "हमें",
    "बतायें",
    "धन्यवाद",
    "आपका",
    "समय",
    "के",
    "लिए",
    "टीम",
    "पुष्टि",
    "करें",
}


def wording(line: str) -> None:
    check(
        len(line) <= 180
        and bool(re.fullmatch(r"[a-zA-Z\u0900-\u0963 ,.!?]*", line))
        and all(w in WORDS for w in re.findall(r"[a-z\u0900-\u0963]+", line.lower())),
        "Use a short courtesy line with familiar words. Leave amounts, dates and claims out.",
        422,
    )


def latest(events: list[Data], *actions: str, **fields: Any) -> Data:
    return next(
        (
            e
            for e in reversed(events)
            if e["action"] in actions and all(e.get(k) == v for k, v in fields.items())
        ),
        {},
    )


def template_body(template: str, language: Language, amount: int, day: date) -> str:
    body = render(LocalRules().draft_message(language), amount, day)
    if template == "confirm-v1":
        return (
            {
                "en": "Please confirm the balance.",
                "hi": "कृपया बकाया की पुष्टि करें।",
                "hi-Latn": "Kripya bakaya ki pushti karein.",
            }[language]
            + "\n"
            + body
        )
    return body


class Thread:
    def __init__(
        self,
        c: Connection,
        r: Request | None,
        clock: Clock,
        *,
        job: tuple[UUID, UUID] | None = None,
        scoped: tuple[UUID, Journal] | None = None,
    ):
        self.c = c
        self.review_only = scoped is not None
        self.job = job
        if job:
            self.bid = job[0]
            self.actor = str(job[1])
        else:
            assert r is not None
            self.bid = scoped[0] if scoped else store.scope(c, r)
            role, actor = c.execute(
                text("select current_role_for(:b),books_actor()"), {"b": self.bid}
            ).one()
            check(role == "owner", "Owner required", 403)
            self.actor = str(actor)
        self.now = clock()
        self.j = (
            Journal(JournalSnapshot.read(c, self.bid, planning=True))
            if job
            else scoped[1]
            if scoped
            else Journal.load(c, self.bid)
        )
        self.version = store.revision(c, self.bid)
        self.events: list[Data] = list(
            c.scalars(
                text("select entry from mail_events where bid=:b order by seq"),
                {"b": self.bid},
            )
        )
        self.policy = latest(self.events, "policy")

    def buyer(self, i: UUID) -> str:
        check(i in self.j.rows, "Invoice unavailable", 404)
        return str(self.j.rows[i].buyer_id)

    def add(
        self, action: str, i: UUID | None, key: UUID | None = None, **fields: Any
    ) -> Data:
        key = key or uuid4()
        e = dict(
            fields,
            action=action,
            id=str(key),
            invoice=str(i) if i else None,
            buyer=self.buyer(i) if i else None,
            actor=self.actor,
            at=self.now.isoformat(),
        )
        if self.job:
            self.c.execute(
                text("select record_mail(cast(:e as jsonb), :hold)"),
                {"e": json.dumps(e), "hold": False},
            )
        else:
            self.c.execute(
                text(
                    "insert into mail_events(bid,request_id,invoice,action,entry) values(:b,:k,:i,:a,cast(:v as jsonb))"
                ),
                {"b": self.bid, "k": key, "i": i, "a": action, "v": json.dumps(e)},
            )
        self.events.append(e)
        return e

    def permission(self, buyer: str, address: str, purpose: str = "balance") -> Data:
        return latest(
            self.events,
            "grant",
            "revoke",
            buyer=buyer,
            address=address,
            purpose=purpose,
        )

    def proofs(self, i: UUID) -> dict[str, str]:
        return {
            str(e.document): str(e.request_id)
            for case in issues.history(self.c, self.bid).values()
            if case.last.action == "release" and case.first.invoice == i
            for e in case.events
            if e.action == "preview" and e.document
        }

    def reasons(self, i: UUID, d: Data, current: str | None = None) -> list[str]:
        day = business_day(self.now)
        p = self.j.position(i, day)
        buyer = self.buyer(i)
        grant = self.permission(buyer, d["address"])
        related = {k for k in self.j.rows if self.j.related(i, k)}
        books = self.c.execute(
            text(f"select as_of,conflict from ({BILLS}) x where invoice=any(:ids)"),
            {"bid": self.bid, "ids": list(related), "day": day},
        ).all()
        bank = latest(self.events, "bank_check", buyer=buyer)
        paused = latest(self.events, "policy", enabled=False)
        unresolved = any(
            case.last.action != "release" and case.first.invoice in related
            for case in issues.history(self.c, self.bid).values()
        )
        recent = self.now - timedelta(hours=24)
        attempts = [
            e
            for e in self.events
            if e["buyer"] == buyer
            and e["action"] in ("accepted", "contact")
            and (current is None or e.get("submission") != current)
        ]
        rule = latest(self.events, "rule", invoice=str(i))
        active = rule.get("mode") in ("shadow", "review")
        incident = latest(self.events, "pause", "resume")
        checks = {
            "incident paused": incident.get("action") == "pause",
            "review changed": d.get("incident") != incident.get("id"),
            "schedule changed": d.get("rule") != (rule.get("id") if active else None),
            "shadow only": rule.get("mode") == "shadow" and not d.get("forecast"),
            "not overdue": day <= self.j.rows[i].due,
            "unconfirmed delivery": latest(
                self.events, "unknown", "reconciled", buyer=buyer
            ).get("action")
            == "unknown",
            "email disabled": not self.policy.get("enabled"),
            "approval predates pause": paused.get("id") != d.get("last_pause"),
            "bank check required": bank.get("day") != day.isoformat()
            or bank.get("version") != self.version,
            "bank check changed": bank.get("id") != d.get("bank_check"),
            "permission changed": grant.get("action") != "grant"
            or grant.get("id") != d["permission"],
            "opt-out": bool(latest(self.events, "stop", buyer=buyer))
            or any(e.suppressed for e in p.blockers),
            "ledger changed": d["version"] != self.version,
            "paid": int(self.j.balance(i)) <= 0,
            "bank review pending": any(k in self.j.bank_holds for k in related),
            "claim pending": any(
                e.action in ("claim", "uncertain") for e in p.blockers
            ),
            "hold": p.held
            or unresolved
            or any(e.invoice in related for e in self.j.pending.values()),
            "active promise": any(
                k in related and promise.day and promise.day >= day
                for k, promise in self.j.promises.items()
            ),
            "stale records": len(books) != len(related)
            or any(b.conflict or not b.as_of or not fresh(b.as_of, day) for b in books),
            "snoozed": self.c.scalar(
                text(
                    "select exists(select from buyer_activity where bid=:b and buyer=:u and resume_on>:d)"
                ),
                {"b": self.bid, "u": UUID(buyer), "d": day},
            ),
            "frequency limit": sum(
                datetime.fromisoformat(e["at"]) > recent for e in attempts
            )
            >= self.policy.get("cap", 1),
            "unresolved submission": any(
                e["buyer"] == buyer
                and e["action"] == "submitting"
                and e["submission"] != current
                and not latest(
                    self.events,
                    "blocked",
                    "acknowledged",
                    "rejected",
                    submission=e["submission"],
                )
                for e in self.events
            ),
            "expired": datetime.fromisoformat(d["expires"]) <= self.now,
            "stale proof": bool(
                d["proof"]
                and (
                    self.proofs(i).get(d["proof"]) != d["proof_version"]
                    or issues.blocking(issues.history(self.c, self.bid), self.j, i)
                )
            ),
            "attachment permission": bool(
                d["proof"]
                and (
                    not d.get("document_permission")
                    or self.permission(buyer, d["address"], "documents").get("id")
                    != d["document_permission"]
                )
            ),
        }
        if active:
            from twerz.mail_jobs import rule_checks

            checks.update(rule_checks(self, i, rule, d, day))
        from twerz.telemetry import emit

        if not self.review_only and not d.get("forecast") and any(checks.values()):
            emit("suppression", blocked=1, opt_out=int(bool(checks["opt-out"])))
        return [k for k, v in checks.items() if v]

    def review_blocks(self, i: UUID) -> tuple[str, ...]:
        """Explain the current owner simulation without returning private addresses."""
        preview = latest(self.events, "preview", invoice=str(i))
        approval = latest(self.events, "approved", target=preview.get("id"))
        if approval and approval["actor"] == self.actor:
            reasons = self.dispatch_reasons(i, approval)
            if latest(
                self.events,
                "blocked",
                "submitting",
                "accepted",
                "acknowledged",
                submission=approval["submission"],
            ):
                reasons.append("submission already handled")
        else:
            draft = preview.get("draft") or {
                "address": "",
                "permission": None,
                "version": self.version,
                "expires": (self.now + timedelta(seconds=1)).isoformat(),
                "proof": None,
                "bank_check": latest(
                    self.events, "bank_check", buyer=self.buyer(i)
                ).get("id"),
                "last_pause": latest(self.events, "policy", enabled=False).get("id"),
            }
            reasons = self.reasons(i, draft)
            reasons.append("approval required")
        return tuple(reasons)

    def inbound(self, b: Callback, fp: str) -> Data:
        sent = latest(self.events, "accepted", submission=str(b.submission))
        grant = latest(
            self.events, "grant", "revoke", address=b.sender, purpose="balance"
        )
        known_invoice = bool(
            b.invoice in self.j.rows
            and grant.get("action") == "grant"
            and grant["buyer"] == self.buyer(b.invoice)
        )
        linked = known_invoice and (
            not b.submission
            or (
                bool(sent)
                and sent["invoice"] == str(b.invoice)
                and sent["draft"]["address"] == b.sender
            )
        )
        if b.kind != "reply":
            check(linked and sent, "Receipt mismatch")
            prior = latest(self.events, b.kind, submission=str(b.submission))
            if prior:
                return self.add("duplicate", b.invoice, b.event, fp=fp)
            return self.add(
                b.kind, b.invoice, b.event, submission=str(b.submission), fp=fp
            )
        check(b.message.strip(), "Empty reply", 422)
        stop = opt_out(b.message)
        if not known_invoice or not b.invoice:
            if stop and grant:
                self.add("stop", UUID(grant["invoice"]), source=str(b.event))
            return self.add(
                "manual review",
                None,
                b.event,
                fp=fp,
                sender=b.sender,
                message=b.message,
                reference=str(b.invoice),
                reply_to=str(b.submission),
            )
        entry = Entry(
            request_id=uuid4(),
            invoice=b.invoice,
            version=self.version,
            action="uncertain",
            evidence=b.message,
            at=self.now,
            actor=UUID(self.actor),
            inbound=True,
            suppressed=stop,
        )
        self.j.apply(entry, new=True)
        if self.job:
            self.c.execute(
                text("select record_mail(cast(:e as jsonb), :hold)"),
                {"e": entry.model_dump_json(), "hold": True},
            )
        else:
            self.c.execute(
                text("""insert into collection_events(bid,request_id,invoice,fingerprint,action,entry)
                values(:b,:k,:i,:f,'uncertain',cast(:v as jsonb))"""),
                {
                    "b": self.bid,
                    "k": entry.request_id,
                    "i": b.invoice,
                    "f": fp,
                    "v": entry.model_dump_json(),
                },
            )
        if stop:
            self.add("stop", b.invoice, source=str(b.event))
        # A mismatched thread still needs a reversible hold for the verified
        # buyer and invoice. Never treat it as a matched reply or a payment.
        return self.add(
            "reply" if linked else "manual review",
            b.invoice,
            b.event,
            fp=fp,
            sender=b.sender,
            message=b.message,
            hold=str(entry.request_id),
            reply_to=str(b.submission),
        )

    def command(self, b: MailCommand) -> Data:
        i = b.invoice
        buyer = self.buyer(i)
        fp = digest(b.model_dump(mode="json"))
        old = next((e for e in self.events if e["id"] == str(b.request_id)), None)
        if old:
            check(old.get("fp") == fp and old["actor"] == self.actor, "Request changed")
            return old
        check(
            b.version == self.version and b.revision == len(self.events),
            "Refresh invoice and email history",
        )
        a = b.action

        def record(**fields: Any) -> Data:
            return self.add(a, i, b.request_id, fp=fp, **fields)

        if a == "resume":
            check(
                latest(self.events, "pause", "resume").get("action") == "pause"
                and b.message.strip(),
                "Document incident review",
            )
            return record(message=b.message)
        if a == "compare":
            plan = latest(self.events, "forecast", invoice=str(i))
            check(
                plan
                and plan["id"] == str(b.target)
                and plan["mode"] == "shadow"
                and plan["day"] == business_day(self.now).isoformat()
                and plan["rule"]
                == latest(self.events, "rule", invoice=str(i)).get("id"),
                "Refresh shadow forecast",
            )
            return record(
                target=plan["id"],
                message=(
                    "Agree" if b.enabled == bool(not plan["reasons"]) else "Disagree"
                )
                + " · owner would "
                + ("send" if b.enabled else "skip"),
            )
        if a == "contact":
            return record()
        if a == "rule":
            if b.mode == "off":
                return record(mode="off")
            grant = self.permission(buyer, b.address)
            check(
                self.policy.get("enabled") and grant.get("action") == "grant",
                "Enable email and verify one recipient",
            )
            if b.standing_until:
                today = business_day(self.now)
                check(
                    b.mode == "shadow"
                    and today <= b.standing_until <= today + timedelta(days=30),
                    "Standing approvals are shadow-only for up to 30 days",
                )
            return record(
                **b.model_dump(
                    mode="json",
                    include={
                        "mode",
                        "address",
                        "template",
                        "language",
                        "overdue",
                        "ceiling",
                        "holidays",
                        "snooze",
                        "standing_until",
                    },
                ),
                permission=grant["id"],
                policy=self.policy["id"],
                sender="collections@example.test",
                purpose="balance",
                cadence="daily",
                incident=latest(self.events, "pause", "resume").get("id"),
                version_at_review=self.version,
            )
        if a == "bank_check":
            return record(day=business_day(self.now).isoformat(), version=self.version)
        if a == "policy":
            check(b.start < b.end, "Check hours", 422)
            return record(enabled=b.enabled, start=b.start, end=b.end, cap=b.cap)
        if a in ("grant", "revoke"):
            check(b.address, "Choose a fictional address", 422)
            check(
                all(
                    e["buyer"] == buyer
                    for e in self.events
                    if e.get("address") == b.address
                ),
                "Address belongs to another buyer",
            )
            return record(address=b.address, purpose=b.purpose)
        if a == "stop":
            return record()
        if a == "note":
            check(b.message.strip(), "Add call notes", 422)
            return record(message=b.message)
        if a == "reply":
            return self.inbound(
                Callback(
                    kind="reply",
                    event=b.request_id,
                    sender=b.address,
                    invoice=i,
                    message=b.message,
                    submission=b.target,
                ),
                fp,
            )
        if a == "preview":
            wording(b.message)
            grant = self.permission(buyer, b.address)
            check(grant.get("action") == "grant", "Grant balance permission first")
            proof = self.proofs(i).get(str(b.proof))
            check(not b.proof or proof, "Use checked proof from a released issue")
            day = business_day(self.now)
            rule = latest(self.events, "rule", invoice=str(i))
            if rule.get("mode") == "off":
                rule = {}
            body = template_body(
                rule.get("template", "balance-v1"),
                b.language,
                int(self.j.balance(i)),
                day,
            )
            documents = self.permission(buyer, b.address, "documents")
            draft = {
                "document_permission": documents.get("id")
                if b.proof and documents.get("action") == "grant"
                else None,
                "last_pause": latest(self.events, "policy", enabled=False).get("id"),
                "bank_check": latest(self.events, "bank_check", buyer=buyer).get("id"),
                "channel": "email",
                "sender": "collections@example.test",
                "template": rule.get("template", "balance-v1"),
                "rule": rule.get("id"),
                "incident": latest(self.events, "pause", "resume").get("id"),
                "purpose": "balance",
                "address": b.address,
                "permission": grant["id"],
                "language": b.language,
                "version": self.version,
                "invoice": str(i),
                "expires": (self.now + timedelta(hours=24)).isoformat(),
                "proof": str(b.proof) if b.proof else None,
                "proof_version": proof,
                "subject": {
                    "en": "Balance review",
                    "hi": "बकाया की पुष्टि",
                    "hi-Latn": "Balance ki pushti",
                }[b.language],
                "body": (b.message.strip() + "\n\n" + body).strip(),
            }
            return record(
                draft=draft, fingerprint=digest(draft), reasons=self.reasons(i, draft)
            )
        preview = latest(self.events, "preview", invoice=str(i))
        if a == "cancel":
            check(preview.get("id") == str(b.target), "Preview changed")
            approval = latest(self.events, "approved", target=str(b.target))
            check(
                not approval
                or not latest(
                    self.events, "submitting", submission=approval["submission"]
                ),
                "Dispatch started. Reconcile the submission instead.",
            )
            return record(target=str(b.target))
        check(
            preview
            and preview["id"] == str(b.target)
            and preview["actor"] == self.actor
            and b.fingerprint == digest(preview["draft"])
            and not latest(self.events, "cancel", "approved", target=str(b.target)),
            "Preview changed",
        )
        reasons = self.reasons(i, preview["draft"])
        if reasons:
            return self.add("blocked", i, b.request_id, fp=fp, reasons=reasons)
        return self.add(
            "approved",
            i,
            b.request_id,
            fp=fp,
            target=str(b.target),
            submission=str(b.request_id),
            draft=preview["draft"],
            fingerprint=b.fingerprint,
        )

    def reserve(self, s: str) -> Data:
        a = latest(self.events, "approved", submission=s)
        check(a and a["actor"] == self.actor, "Approval unavailable", 404)
        i = UUID(a["invoice"])
        if a["draft"].get("rule") and not self.job:
            return latest(
                self.events,
                "blocked",
                "unknown",
                "acknowledged",
                "waiting",
                "rejected",
                submission=s,
            ) or {"action": "scheduled", "submission": s}
        done = latest(
            self.events,
            "blocked",
            "acknowledged",
            "submitting",
            "accepted",
            submission=s,
        )
        if done:
            if done["action"] == "accepted":
                return self.add("acknowledged", i, submission=s, reconciled=True)
            # Resume the same reservation. The fake inbox checks for a committed
            # outcome again under the tenant lock before accepting anything.
            return done
        reasons = self.dispatch_reasons(i, a)
        if reasons:
            if reasons == ["quiet hours"]:
                local = self.now.astimezone(INDIA)
                wake = local.replace(
                    hour=self.policy["start"], minute=0, second=0, microsecond=0
                )
                while wake <= local or wake.weekday() >= 5:
                    wake += timedelta(days=1)
                return self.add(
                    "waiting",
                    i,
                    submission=s,
                    reasons=reasons,
                    wake=min(
                        wake, datetime.fromisoformat(a["draft"]["expires"])
                    ).isoformat(),
                )
            return self.add("blocked", i, submission=s, reasons=reasons)
        return self.add("submitting", i, submission=s)

    def dispatch_reasons(self, i: UUID, a: Data) -> list[str]:
        reasons = self.reasons(i, a["draft"], a["submission"])
        if (
            latest(self.events, "preview", invoice=str(i))["id"] != a["target"]
            or latest(self.events, "cancel", target=a["target"])
            or digest(a["draft"]) != a["fingerprint"]
        ):
            reasons.append("approval invalidated")
        local = self.now.astimezone(INDIA)
        quiet = local.weekday() >= 5 or not self.policy.get(
            "start", 9
        ) <= local.hour < self.policy.get("end", 18)
        if quiet:
            reasons.append("quiet hours")
        return reasons


def fake_submit(
    engine: Engine, r: Request, clock: Clock, s: str, timeout: bool
) -> Data | None:
    # Independent local provider commit. No transport or external address resolution.
    with engine.begin() as c:
        t = Thread(c, r, clock)
        a = latest(t.events, "approved", submission=s)
        check(
            a
            and a["actor"] == t.actor
            and latest(t.events, "submitting", submission=s),
            "Submission unavailable",
        )
        i = UUID(a["invoice"])
        outcome = latest(t.events, "blocked", "accepted", "acknowledged", submission=s)
        if outcome:
            return outcome if outcome["action"] == "blocked" else None
        reasons = t.dispatch_reasons(i, a)
        if reasons:
            return t.add("blocked", i, submission=s, reasons=reasons)
        t.add("accepted", i, submission=s, draft=a["draft"])
    if timeout:
        raise TimeoutError
    return None


def routes(app: FastAPI, engine: Engine, clock: Clock) -> None:
    from twerz.mail_jobs import forecast, register

    register(app, clock)

    @app.post("/api/v1/mail/thread/{invoice}")
    def thread(request: Request, invoice: UUID) -> Data:
        with engine.begin() as c:
            t = Thread(c, request, clock)
            buyer = t.buyer(invoice)
            return {
                "revision": len(t.events),
                "version": t.version,
                "policy": t.policy,
                "proofs": t.proofs(invoice),
                "week": forecast(t, invoice),
                "rule": latest(t.events, "rule", invoice=str(invoice)),
                "events": [e for e in t.events if e["buyer"] in (buyer, None)],
            }

    @app.post("/api/v1/mail")
    def command(request: Request, body: MailCommand) -> Data:
        with engine.begin() as c:
            return Thread(c, request, clock).command(body)

    @app.post("/api/v1/mail/dispatch/{submission}")
    def dispatch(request: Request, submission: UUID, timeout: bool = False) -> Data:
        s = str(submission)
        with engine.begin() as c:
            result = Thread(c, request, clock).reserve(s)
        if result["action"] != "submitting":
            return result
        try:
            blocked = fake_submit(engine, request, clock, s, timeout)
            if blocked:
                return blocked
        except TimeoutError:
            return {"action": "unknown", "submission": s}
        with engine.begin() as c:
            t = Thread(c, request, clock)
            return latest(t.events, "acknowledged", submission=s) or t.add(
                "acknowledged", UUID(result["invoice"]), submission=s, reconciled=False
            )

    @app.post("/api/v1/mail/webhook")
    async def webhook(request: Request) -> Data:
        raw = await request.body()
        secret = os.getenv("TWERZ_FAKE_MAIL_SECRET", "")
        stamp = request.headers.get("x-mail-time", "")
        signature = request.headers.get("x-mail-signature", "")
        check(
            len(secret) >= 32
            and len(raw) <= 8192
            and re.fullmatch("[0-9]{10}", stamp)
            and abs(clock().timestamp() - int(stamp)) <= 300,
            "Invalid callback",
            403,
        )
        with engine.begin() as c:
            t = Thread(c, request, clock)
            expected = hmac.digest(
                secret.encode(), f"{t.bid}.{stamp}.".encode() + raw, "sha256"
            ).hex()
            check(
                signature.isascii() and hmac.compare_digest(signature, expected),
                "Invalid signature",
                403,
            )
            try:
                b = Callback.model_validate_json(raw)
            except ValidationError:
                raise HTTPException(422, "Invalid callback") from None
            check(not any(e["id"] == str(b.event) for e in t.events), "Replay")
            return t.inbound(b, hashlib.sha256(raw).hexdigest())
