"""Shared data types."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Literal

Source = Literal["outlook", "hubspot"]


class DraftStatus(str, Enum):
    PENDING = "pending"
    APPROVED_SENT = "sent"
    REJECTED = "rejected"
    SENT_MANUALLY = "sent_manually"  # user sent/deleted draft themselves in Outlook
    FAILED = "failed"


@dataclass
class InboundEmail:
    source: Source
    account: str  # Outlook mailbox address or HubSpot inbox id
    message_id: str
    thread_id: str
    sender_name: str
    sender_email: str
    subject: str
    body_text: str
    received_at: datetime
    to: list[str] = field(default_factory=list)
    # HubSpot-specific fields needed to send a reply
    extra: dict = field(default_factory=dict)

    @property
    def dedupe_key(self) -> str:
        return f"{self.source}:{self.account}:{self.message_id}"


@dataclass
class DraftDecision:
    action: Literal["draft", "skip"]
    reason: str
    subject: str = ""
    body: str = ""
    priority: Literal["low", "normal", "high"] = "normal"


@dataclass
class PendingDraft:
    source: Source
    account: str
    message_id: str
    thread_id: str
    draft_ref: str  # Outlook draft message id, or "" for HubSpot
    to: str
    subject: str
    body: str
    reason: str
    priority: str = "normal"
    original_subject: str = ""
    original_from: str = ""
    extra: dict = field(default_factory=dict)
    status: DraftStatus = DraftStatus.PENDING
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = ""
    error: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> PendingDraft:
        d = dict(d)
        d["status"] = DraftStatus(d.get("status", "pending"))
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})


# ----------------------------------------------------------------------------- intake (inbox-agent is the single intake)
ItemSource = Literal["outlook", "hubspot", "teams_channel", "teams_chat", "meeting", "excel"]
Category = Literal["request", "message", "ignore", ""]
REQUEST_TYPES = ("feature", "bug", "change", "data")  # data goes to data-agent; other types go to analyst-agent
EMAIL_SOURCES = ("outlook", "hubspot")


def _new_item_id() -> str:
    return f"ITM-{datetime.now(timezone.utc):%Y%m%d}-{uuid.uuid4().hex[:6]}"


@dataclass
class TriageResult:
    """inbox-agent's first look at an item. Only a suggestion: a human confirms it in Agentic Development Platform."""

    category: Category  # request = product work; message = email that is not product work; ignore = no action
    type: str = ""  # feature | bug | change | data (requests only)
    title: str = ""
    summary: str = ""
    confidence: Literal["high", "medium", "low"] = "medium"
    reason: str = ""
    question: str = ""  # what inbox-agent is unsure about; shown to the reviewer, never sent to anyone


@dataclass
class InboundItem:
    """One thing inbox-agent read: an email, a Teams channel post, a chat conversation, one ask from a meeting
    transcript, or an Excel row. Stored in inbox-agent's store and pushed to Agentic Development Platform."""

    source: ItemSource
    source_key: str  # stable id used to read each item only once
    title: str
    text: str
    sender_name: str = ""
    sender_email: str = ""
    received_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    account: str = ""  # mailbox / HubSpot inbox / team id
    message_id: str = ""
    thread_id: str = ""
    web_url: str = ""
    to: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    # triage (filled by inbox-agent)
    category: Category = ""
    suggested_type: str = ""
    summary: str = ""
    confidence: str = ""
    reason: str = ""
    question: str = ""

    # bookkeeping
    id: str = field(default_factory=_new_item_id)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    factory_id: str = ""  # id Agentic Development Platform gave it (REQ-... / MSG-...)
    pushed_at: str = ""
    push_error: str = ""
    draft_ids: list[str] = field(default_factory=list)  # reply drafts made on a human's request

    @property
    def is_email(self) -> bool:
        return self.source in EMAIL_SOURCES

    def apply(self, t: TriageResult) -> None:
        self.category, self.suggested_type = t.category, t.type if t.category == "request" else ""
        self.summary, self.confidence, self.reason, self.question = t.summary, t.confidence, t.reason, t.question
        if t.title:
            self.title = t.title

    def to_email(self) -> InboundEmail:
        received = datetime.fromisoformat(self.received_at.replace("Z", "+00:00")) if self.received_at else datetime.now(timezone.utc)
        return InboundEmail(
            source=self.source, account=self.account, message_id=self.message_id, thread_id=self.thread_id,  # type: ignore[arg-type]
            sender_name=self.sender_name, sender_email=self.sender_email, subject=self.extra.get("subject", self.title),
            body_text=self.text, received_at=received, to=list(self.to), extra=dict(self.extra.get("email_extra", {})),
        )

    @classmethod
    def from_email(cls, e: InboundEmail) -> InboundItem:
        return cls(
            source=e.source, source_key=e.dedupe_key, title=e.subject or "(no subject)", text=e.body_text,
            sender_name=e.sender_name, sender_email=e.sender_email, received_at=e.received_at.isoformat(),
            account=e.account, message_id=e.message_id, thread_id=e.thread_id, to=list(e.to),
            extra={"subject": e.subject, "email_extra": dict(e.extra)},
        )

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> InboundItem:
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})
