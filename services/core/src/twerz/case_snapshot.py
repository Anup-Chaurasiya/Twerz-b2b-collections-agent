"""Internal, read-only projection of a freshly authorised Today queue.

The caller must scope the queue, source grants and journal cutoff values in
one server transaction. A snapshot is never a grant or a command. Rebuild it
after a version change. Only exact reference metadata crosses this boundary.
"""

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from twerz.today import BillView, Queue, Task, fresh

type Action = Literal[
    "verify_transfer",
    "retrieve_proof",
    "resolve_mismatch",
    "wait",
    "refresh",
    "review_draft",
    "ask_person",
]


@dataclass(frozen=True)
class CaseKey:
    business: UUID
    buyer: UUID
    invoice: UUID
    version: str
    safety: str = ""


@dataclass(frozen=True)
class CaseSource:
    kind: Literal["document", "reply"]
    id: UUID
    version: int


@dataclass(frozen=True)
class Citation:
    source: CaseSource
    page: int | None = None
    span: tuple[int, int] | None = None

    def __post_init__(self) -> None:
        if self.source.version < 1:
            raise ValueError("Missing source version")
        if self.source.kind == "document":
            if self.page is None or self.page < 1 or self.span is not None:
                raise ValueError("Expected a document page")
        elif (
            self.source.kind != "reply"
            or self.page is not None
            or not (self.span and 0 <= self.span[0] < self.span[1])
        ):
            raise ValueError("Expected a reply span")


@dataclass(frozen=True)
class Facts:
    invoice_number: str
    as_of: date
    checked: datetime
    outstanding_paise: str
    promise_due: date | None
    current_shortfall_paise: str | None
    cutoff_shortfall_paise: str | None
    claim: bool
    dispute: bool
    conflict: bool
    # A different top task cannot prove the absence of a buyer-wide hold.
    hold_task: bool
    assignee: UUID | None  # None routes to the owner.


@dataclass(frozen=True)
class Snapshot:
    key: CaseKey
    trusted: Facts
    action: Action
    reason: str
    evidence: tuple[Citation, ...]
    override: Literal["ask_person", "dismiss"]
    contact_blocks: tuple[str, ...] = ()
    schema: Literal["today.v1"] = "today.v1"


def _action(task: Task, bill: BillView, day: date) -> tuple[Action, str]:
    # Never echo the free-form assignment appended to an issue reason.
    if bill.conflict or task.action == "reconcile":
        return "resolve_mismatch", "The import differs or the invoice is missing."
    if not fresh(bill.as_of, day):
        return "refresh", "Refresh the books before reviewing this balance."
    if task.action == "hold":
        return "ask_person", "Ask the owner to review the hold."
    if bill.dispute:
        issue = task.reason.partition(" · ")[0]
        if issue == "Missing signed challan":
            return "retrieve_proof", "Find the missing signed challan."
        if issue == "Missing invoice":
            return "retrieve_proof", "Find the missing invoice copy."
        if issue == "PO mismatch":
            return "resolve_mismatch", "Check the invoice against the purchase order."
        return "ask_person", "An unresolved dispute needs review."
    if bill.claim or task.action == "verify":
        return "verify_transfer", "Check the reported transfer against the bank."
    if task.action == "promise":
        return "ask_person", "Review the remaining shortfall with accounts."
    if task.action == "paused":
        return "wait", "Today has paused follow-up on this invoice."
    if task.action == "review":
        return "review_draft", "The invoice is due. Review a draft internally."
    return "ask_person", "Check the case with the owner."


def suggest(
    queue: Queue,
    allowed: Mapping[CaseKey, AbstractSet[CaseSource]] | None = None,
    references: Mapping[CaseKey, Sequence[Citation]] | None = None,
    *,
    cutoff: Mapping[CaseKey, int] | None = None,
) -> tuple[Snapshot, ...]:
    """Preserve Today order. Never infer an allocation from an unmatched credit."""
    results: list[Snapshot] = []
    for buyer in queue.buyers:
        task = buyer.task
        if task.action == "closed":
            continue
        (bill,) = (b for b in buyer.bills if b.id == task.invoice)
        if not buyer.version:
            raise ValueError("Expected versioned Today facts")
        key = CaseKey(queue.business, buyer.id, bill.id, buyer.version)
        grants = allowed.get(key) if allowed else None
        evidence: tuple[Citation, ...] = ()
        if grants and references:
            evidence = tuple(
                dict.fromkeys(
                    ref for ref in references.get(key, ()) if ref.source in grants
                )
            )
        at_due = None
        if cutoff and bill.promise_due and queue.day > bill.promise_due:
            at_due = cutoff.get(key)
        facts = Facts(
            invoice_number=bill.bill,
            as_of=bill.as_of,
            checked=bill.checked,
            outstanding_paise=bill.principal,
            promise_due=bill.promise_due,
            current_shortfall_paise=str(bill.shortfall) if bill.promise_due else None,
            cutoff_shortfall_paise=str(at_due) if at_due is not None else None,
            claim=bill.claim,
            dispute=bill.dispute,
            conflict=bill.conflict,
            hold_task=task.action == "hold",
            assignee=buyer.assignee,
        )
        action, reason = _action(task, bill, queue.day)
        results.append(
            Snapshot(
                key,
                facts,
                action,
                reason,
                evidence,
                "dismiss" if action == "ask_person" else "ask_person",
            )
        )
        if len(results) == 3:
            break
    return tuple(results)
