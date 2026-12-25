"""The platform's own store: incoming requests and messages (pushed by inbox-agent), decisions, run-log events,
instructions and pause flags.

Agentic Development Platform owns every request until a human sends it to analyst-agent; from then on analyst-agent is the source of truth for
its plan and tickets (same id in both). inbox-agent stays the source of truth for reply drafts.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class IntakeRow(Base):
    """One thing inbox-agent read and pushed (POST /api/intake/items), or a request logged with the form.

    category = request: product work. status: triage -> sent (to analyst-agent) | merged | dismissed
    category = message: an email that is not product work. status: new -> replying (draft asked) | dismissed | converted
    """

    __tablename__ = "intake"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # REQ-YYYYMMDD-xxxxxx / MSG-YYYYMMDD-xxxxxx
    iris_item_id: Mapped[str | None] = mapped_column(String(60), nullable=True, unique=True, index=True)
    category: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    source: Mapped[str] = mapped_column(String(30), default="form")
    source_label: Mapped[str] = mapped_column(String(80), default="")
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text, default="")
    requester: Mapped[str] = mapped_column(String(200), default="")
    requester_email: Mapped[str] = mapped_column(String(200), default="")
    account: Mapped[str] = mapped_column(String(200), default="")
    received_at: Mapped[str] = mapped_column(String(40), default="")
    web_url: Mapped[str] = mapped_column(Text, default="")
    reference_app: Mapped[str] = mapped_column(String(200), default="")
    # inbox-agent's suggestion
    suggested_type: Mapped[str] = mapped_column(String(20), default="")
    confidence: Mapped[str] = mapped_column(String(10), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    question: Mapped[str] = mapped_column(Text, default="")
    can_draft_reply: Mapped[bool] = mapped_column(Boolean, default=False)
    # the human's decision
    type: Mapped[str] = mapped_column(String(20), default="")  # feature | bug | change, set at triage
    merged_into: Mapped[str | None] = mapped_column(String(40), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    triaged_by: Mapped[str] = mapped_column(String(200), default="")
    triaged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    draft_ids: Mapped[list] = mapped_column(JSON, default=list)  # inbox-agent reply drafts asked for from here
    related: Mapped[list] = mapped_column(JSON, default=list)  # ids merged into this one
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)



class AttachmentRow(Base):
    """A file a person attached to a request with the form (image, txt, csv, pdf, docx, xlsx). The bytes live in the file store
    (a folder locally, a Blob container on Azure); this row is the record and analyst-agent's short note about the file.

    Files can be added or removed while the request is in Triage. When it is sent to analyst-agent, she reads each file once and the
    note comes back here (note, note_status); the notes travel with the request. After approval, the images a reviewer
    ticked are attached to the Azure DevOps tickets by analyst-agent (from these stored bytes)."""

    __tablename__ = "attachments"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # ATT-YYYYMMDD-xxxxxx
    request_id: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(120))
    mime: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(20))  # image | document
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(300))
    uploaded_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    note: Mapped[str] = mapped_column(Text, default="")  # analyst-agent's description of the file, set when the request is sent to her
    note_status: Mapped[str] = mapped_column(String(20), default="")  # "" = not read yet | read | not_read


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    approval_id: Mapped[str] = mapped_column(String(200), index=True)
    agent_id: Mapped[str] = mapped_column(String(50), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    request_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    title: Mapped[str] = mapped_column(Text)
    verdict: Mapped[str] = mapped_column(String(30))  # approved | sent_back | answered | dismissed
    note: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(200), default="Human")
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    edit_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)  # share of text changed, when known
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)  # ApprovalDetail as it was decided


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    agent_id: Mapped[str] = mapped_column(String(50), index=True)
    event: Mapped[str] = mapped_column(Text)
    result: Mapped[str] = mapped_column(String(30), default="Done")
    by: Mapped[str] = mapped_column(String(200), default="Human")
    comment: Mapped[str] = mapped_column(Text, default="")


class Instruction(Base):
    __tablename__ = "instructions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String(50), index=True)
    text: Mapped[str] = mapped_column(Text)
    by: Mapped[str] = mapped_column(String(200), default="Human")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentFlag(Base):
    __tablename__ = "agent_flags"
    agent_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
