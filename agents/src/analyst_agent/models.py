"""analyst-agent's data types: the request record, plan drafts, tickets and hand-offs."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Literal

# Where the ask first came from. inbox-agent reads outlook / hubspot / teams_channel / teams_chat / meeting / excel and pushes
# them to Agentic Development Platform; "form" and "reference" are logged by a person. Older records may say email / teams / verbal.
IntakeSource = str
RequestType = Literal["feature", "change", "bug", "question"]
REQUEST_TYPES = ("feature", "change", "bug", "question")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_request_id() -> str:
    return f"REQ-{datetime.now(timezone.utc):%Y%m%d}-{uuid.uuid4().hex[:6]}"


class RequestStatus(str, Enum):
    NEW = "new"  # record created, plan not built yet
    WAITING_STAKEHOLDER = "waiting_stakeholder"  # analyst-agent has a question; a human answers it in Agentic Development Platform
    WAITING_REPRO = "waiting_repro"  # bug handed to testing-agent; resumes on `analyst-agent repro`
    REPRODUCED = "reproduced"  # testing-agent reproduced it; next run drafts the bug report
    NOT_REPRODUCED = "not_reproduced"  # needs a human decision
    AWAITING_REVIEW = "awaiting_review"  # plan + tickets drafted; a human must approve or request changes
    CHANGES_REQUESTED = "changes_requested"  # back to "Build the plan" with the comments
    TICKETS_CREATED = "tickets_created"  # approved; tickets created/linked; coding-agent hand-off queued
    ANSWERED = "answered"  # legacy question requests: the answer is shown in Agentic Development Platform
    REJECTED = "rejected"  # dismissed by a human (no longer relevant); closed, no tickets
    FAILED = "failed"


# Statuses the run loop picks up and works on.
ACTIONABLE = (RequestStatus.NEW, RequestStatus.CHANGES_REQUESTED, RequestStatus.REPRODUCED)


@dataclass
class IntakeItem:
    """One ask captured from a source, before it becomes a request record."""

    source: IntakeSource
    source_key: str  # stable id used to avoid creating the same request twice
    title: str
    text: str
    requester: str = ""
    requester_email: str = ""
    received_at: str = field(default_factory=now_iso)
    reference_app: str = ""  # for "build like app X"
    extra: dict = field(default_factory=dict)  # source details from Agentic Development Platform (label, url, inbox-agent item id)
    request_type: str = ""  # set when a human chose the type in Agentic Development Platform triage
    id: str = ""  # Agentic Development Platform's request id, so both systems use the same id


@dataclass
class TicketDraft:
    """A proposed work item, in the Platform ticket template:
    Context / Expected / Acceptance criteria / Out of scope / Verify."""

    title: str
    kind: Literal["feature", "change", "bug", "story_bug", "task"]
    description: str = ""  # legacy free text; used only when the template fields are empty
    acceptance_criteria: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    # Existing work item to file under: PBI/Bug -> its Feature (checked against the live Feature list by plain code),
    # story_bug -> its PBI, task -> its PBI/Bug.
    parent_id: str = ""
    context: str = ""  # why the change is needed and who it affects
    expected: str = ""  # feature: what should happen; bug: current vs expected behavior
    # Legacy: analyst-agent no longer writes a "Where to look" section (removed 2026-12-01; coding-agent finds the code herself).
    # Kept only so plans stored before that still load; never asked for, parsed or rendered.
    where_to_look: list[str] = field(default_factory=list)
    out_of_scope: str = ""  # what must not change
    verify: list[str] = field(default_factory=list)  # steps a tester follows in Product and what they should see
    # Set by plain code when the plan is drafted (never by the LLM): an existing work item this ticket would be
    # linked to instead of creating a new one, {"id", "title", "url", "score"}. Shown in the plan review.
    duplicate_of: dict = field(default_factory=dict)
    # Set by plain code when the plan is drafted: the parent work item, {"id", "title", "url", "type"} (shown in the
    # plan review and on the created ticket). Empty when the parent is not known.
    parent: dict = field(default_factory=dict)
    # Existing Azure DevOps tickets this one builds on, set by plain code from the drafter's suggestions after each id was
    # read from Azure DevOps (never an invented id): [{"id", "rel", "reason", "title", "url", "state", "type"}].
    # `rel` is what the OTHER ticket is to this one: related | predecessor (must come first) | successor (comes after).
    # Only suggestions: a link is made when the reviewer ticks it at approval (`AnalystAgent.approve(links=...)`).
    related: list[dict] = field(default_factory=list)
    # What approval does when `duplicate_of` is set: "comment" (default, no new ticket, a comment on the existing one) or
    # "create" (a new ticket, linked Related to the existing one). The reviewer picks it per ticket.
    duplicate_choice: str = "comment"

    def sections(self, include_ac: bool = True) -> list[tuple[str, str | list[str]]]:
        """Template sections in order, skipping empty ones."""
        if not (self.context or self.expected) and self.description:
            out: list[tuple[str, str | list[str]]] = [("Description", self.description)]
        else:
            out = [("Context", self.context), ("Expected", self.expected)]
        if include_ac:
            out.append(("Acceptance criteria", self.acceptance_criteria))
        out += [("Out of scope", self.out_of_scope), ("Verify", self.verify)]
        return [(k, v) for k, v in out if v]

    def render_text(self, include_ac: bool = True) -> str:
        parts = []
        for name, value in self.sections(include_ac):
            if isinstance(value, list):
                parts.append(f"{name}:\n" + "\n".join(f"  - {v}" for v in value))
            else:
                parts.append(f"{name}: {value}")
        return "\n\n".join(parts)


@dataclass
class PlanDraft:
    document_type: Literal["spec", "impact_note", "bug_report"]
    title: str
    document_markdown: str
    tickets: list[TicketDraft] = field(default_factory=list)
    review_flags: list[str] = field(default_factory=list)  # things the reviewer must look at
    assumptions: list[str] = field(default_factory=list)  # what analyst-agent assumed instead of asking (shown in the review)
    # Additions analyst-agent proposes to an EXISTING ticket (never applied without the reviewer's tick): [{"id", "title", "url",
    # "add_text", "reason"}]. Approval only APPENDS the text to the ticket's description; nothing is overwritten.
    proposed_edits: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> PlanDraft:
        d = dict(d)
        d["tickets"] = [TicketDraft(**t) for t in d.get("tickets", [])]
        return cls(**d)


@dataclass
class Request:
    """The request record. Created by plain code (no LLM) as soon as an ask arrives."""

    source: IntakeSource
    source_key: str
    title: str
    text: str
    requester: str = ""
    requester_email: str = ""
    received_at: str = field(default_factory=now_iso)
    reference_app: str = ""
    extra: dict = field(default_factory=dict)

    id: str = field(default_factory=new_request_id)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = ""
    status: RequestStatus = RequestStatus.NEW
    request_type: str = ""  # feature | change | bug; set by a human in triage (extra["type_confirmed"]) or by the plan loop
    findings: dict = field(default_factory=dict)  # output of "Build the plan"
    answer: str = ""  # questions only
    draft: dict = field(default_factory=dict)  # PlanDraft.to_dict()
    revision: int = 0
    comments: list[dict] = field(default_factory=list)  # reviewer "request changes" comments
    # [{question, assumption, answer, round, asked_at, answered_at}] answered in Agentic Development Platform. One round = one batch
    # of questions asked together; a blank answer means "go with analyst-agent's assumption".
    stakeholder_qa: list[dict] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)  # questions analyst-agent did not ask (over the limit), decided by her
    repro: dict = field(default_factory=dict)  # testing-agent result
    tickets: list[dict] = field(default_factory=list)  # created/linked work items
    trace: list[dict] = field(default_factory=list)  # tool calls from the last plan loop
    history: list[dict] = field(default_factory=list)  # status changes
    error: str = ""

    @classmethod
    def from_intake(cls, item: IntakeItem) -> Request:
        kw = {"id": item.id} if item.id else {}
        return cls(
            **kw,
            request_type=item.request_type,
            source=item.source,
            source_key=item.source_key,
            title=item.title,
            text=item.text,
            requester=item.requester,
            requester_email=item.requester_email,
            received_at=item.received_at,
            reference_app=item.reference_app,
            extra=item.extra,
        )

    def set_status(self, status: RequestStatus, note: str = "") -> None:
        self.status = status
        self.history.append({"at": now_iso(), "status": status.value, "note": note})

    @property
    def plan_draft(self) -> PlanDraft | None:
        return PlanDraft.from_dict(self.draft) if self.draft else None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Request:
        d = dict(d)
        d["status"] = RequestStatus(d.get("status", "new"))
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})


HandoffTarget = Literal["tess", "cora", "manual"]


@dataclass
class Handoff:
    request_id: str
    target: HandoffTarget
    kind: str  # reproduce_bug | build_tickets
    payload: dict
    status: Literal["queued", "delivered", "failed", "manual"] = "queued"
    detail: str = ""
    id: str = field(default_factory=lambda: "HO-" + uuid.uuid4().hex[:8])
    created_at: str = field(default_factory=now_iso)
    updated_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Handoff:
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class GlossaryTerm:
    """A term analyst-agent proposed for the glossary. Added to the glossary only after a human approves it."""

    term: str
    meaning: str = ""  # blank = analyst-agent couldn't confirm it; the approver must supply it
    where: str = ""  # where it lives in Product (menu path / module)
    evidence: str = ""  # where analyst-agent saw it / how she knows the meaning
    request_id: str = ""
    status: Literal["pending", "approved", "rejected"] = "pending"
    decided_by: str = ""
    decided_at: str = ""
    note: str = ""
    id: str = field(default_factory=lambda: "GT-" + uuid.uuid4().hex[:6])
    created_at: str = field(default_factory=now_iso)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> GlossaryTerm:
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class LessonProposal:
    """A rule analyst-agent proposes from a week of review feedback. It joins her rules only after a person approves it.
    A record with target "run" only notes that the weekly review ran (so it runs once a week)."""

    text: str
    why: str = ""  # what the reviewers corrected, in analyst-agent's words
    request_ids: list[str] = field(default_factory=list)  # the requests the correction was seen on
    replaces: str = ""  # id of an approved rule to retire when this one is approved (keeps the file small)
    target: Literal["rule", "run"] = "rule"
    status: Literal["pending", "approved", "rejected", "retired", "run"] = "pending"
    decided_by: str = ""
    decided_at: str = ""
    note: str = ""
    id: str = field(default_factory=lambda: "LP-" + uuid.uuid4().hex[:6])
    created_at: str = field(default_factory=now_iso)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> LessonProposal:
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})
