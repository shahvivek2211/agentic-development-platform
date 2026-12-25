"""Intake and Triage: what inbox-agent pushes, and the Human's quick first review.

inbox-agent reads email, Teams chats and channels, meeting transcripts and the Excel intake sheet, sorts each item and
pushes it here (POST /api/intake/items). Agentic Development Platform owns the request from then on:

  request (product work)  triage --send--> sent (analyst-agent takes over, same id)
                                  --send to data-agent--> sent (data-agent takes over, same id: SQL queries, functions, indexes, data fixes)
                                  --merge-> merged (text added to the other request)
                                  --dismiss-> dismissed
  message (other email)   new --draft_reply--> replying (inbox-agent drafts; the draft waits in Approvals)
                              --make_request--> request in triage
                              --dismiss--> dismissed

Nothing here sends anything. A reply draft is written only when a Human clicks Draft reply, and sent only when
a Human approves it in Approvals (inbox-agent's approve call).
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory_api.adapters.analyst import FLOWS, TYPE_NAMES, is_external_reference, reference_line, reference_links
from factory_api.clients.base import AgentError
from factory_api.db.models import Event, IntakeRow, utcnow
from factory_api.db.session import aware
from factory_api.schemas.views import (
    AttachmentView,
    DataDatabasesView,
    IntakeBody,
    IntakeResult,
    Link,
    NewRequestBody,
    ReferenceApp,
    ReferenceAppsView,
    RequestView,
    TimelineEvent,
    TriageBody,
    TriageCounts,
    TriageInfo,
    TriageItem,
)
from factory_api.services.errors import PlatformError

log = logging.getLogger(__name__)

TYPES = ("feature", "bug", "change")
OPEN = {"request": "triage", "message": "new"}
SOURCE_LABELS = {"outlook": "Email (Outlook)", "hubspot": "Email (HubSpot)", "teams_channel": "Teams channel", "teams_chat": "Teams chat",
                 "meeting": "Teams meeting transcript", "excel": "Excel intake sheet", "form": "Logged in Agentic Development Platform",
                 "reference": "Reference ask, form"}


HUMAN_SOURCES = ("form", "reference")  # logged by a person with the form, not read by inbox-agent
DATA_TYPE = "data"  # a request a Human sent to data-agent (row.type); analyst-agent's types are feature | bug | change


def owner_name(row_type: str) -> str:
    """Who a sent request is with."""
    return "data-agent" if row_type == DATA_TYPE else "analyst-agent"

TriageError = PlatformError


def app_key(name: str) -> str:
    """Same rule as analyst-agent's analyst_agent.tools.app_key: case ignored; spaces, '-' and '_' are the same."""
    return " ".join(re.sub(r"[\s_-]+", " ", name or "").casefold().split())


def new_id(category: str) -> str:
    return f"{'REQ' if category == 'request' else 'MSG'}-{utcnow():%Y%m%d}-{uuid.uuid4().hex[:6]}"


def _iso(dt: datetime | None) -> str | None:
    dt = aware(dt)
    return dt.isoformat() if dt else None


def row_dict(r: IntakeRow) -> dict:
    return {c.name: getattr(r, c.name) for c in IntakeRow.__table__.columns}


def triage_item(r: IntakeRow, attachments: int = 0) -> TriageItem:
    return TriageItem(attachments=attachments, id=r.id, category=r.category, status=r.status, title=r.title, summary=r.summary, text=r.text, source=r.source,  # type: ignore[arg-type]
                      source_label=r.source_label or SOURCE_LABELS.get(r.source, r.source), source_url=r.web_url or None, requester=r.requester,
                      requester_email=r.requester_email, received_at=r.received_at or None, created_at=_iso(r.created_at) or "",
                      suggested_type=r.suggested_type, type=r.type, confidence=r.confidence, reason=r.reason, question=r.question,
                      can_draft_reply=r.can_draft_reply, draft_ids=list(r.draft_ids or []), note=r.note, triaged_by=r.triaged_by or None,
                      triaged_at=_iso(r.triaged_at))


def triage_info(r: IntakeRow) -> TriageInfo:
    return TriageInfo(status=r.status, suggested_type=r.suggested_type, confidence=r.confidence, reason=r.reason, question=r.question,
                      summary=r.summary, requester_email=r.requester_email, source_url=r.web_url or None, can_draft_reply=r.can_draft_reply,
                      merged_into=r.merged_into, related=list(r.related or []), triaged_by=r.triaged_by or None, triaged_at=_iso(r.triaged_at),
                      note=r.note, draft_ids=list(r.draft_ids or []))


def triage_request_view(r: IntakeRow, note: str = "", attachments: list[AttachmentView] | None = None) -> RequestView:
    """A request Agentic Development Platform still owns (not sent to analyst-agent yet, merged or dismissed)."""
    t = r.type or r.suggested_type or "feature"
    flow = FLOWS.get(t, FLOWS["feature"])
    label = TYPE_NAMES.get(t, t) + ("" if r.type else " (inbox-agent suggests)" if r.suggested_type else "")
    status = {
        "triage": "Waiting for triage",
        "merged": f"Merged into {r.merged_into}",
        "dismissed": f"Dismissed by {r.triaged_by or 'a Human'}" + (f": {r.note}" if r.note else ""),
        "sent": f"Sent to {owner_name(r.type)}" + (f" ({note})" if note else ""),
    }.get(r.status, r.status)
    human = r.source in HUMAN_SOURCES
    by_dita = r.source == "dita"  # a code bug data-agent found: she reported it here for a Human to send on to analyst-agent
    tl = [TimelineEvent(at=r.received_at or _iso(r.created_at), who=(r.requester or "Human") if human else "data-agent" if by_dita else "inbox-agent",
                        what=("Logged in Agentic Development Platform" + (" (reference ask)" if r.source == "reference" else "")) if human
                        else f"Read from {r.source_label or SOURCE_LABELS.get(r.source, r.source)}"
                        + (f"; suggested {r.suggested_type} ({r.confidence or 'medium'} confidence)" if r.suggested_type else ""))]
    if r.triaged_at:
        tl.append(TimelineEvent(at=_iso(r.triaged_at), who=r.triaged_by or "Human", what=status))
    links = ([Link(type="agent", label="data-agent · reported it", ref="data")] if by_dita else [Link(type="agent", label="inbox-agent · read and sorted it", ref="iris")]) if not human else []
    links += reference_links(r.reference_app)
    if r.web_url:
        links.append(Link(type="source", label=f"Open the original ({r.source_label or r.source})", url=r.web_url))
    return RequestView(id=r.id, title=r.title, type=t, type_label=label, source=r.source_label or SOURCE_LABELS.get(r.source, r.source),
                       requester=r.requester or "Not given", created_at=_iso(r.created_at) or "", updated_at=_iso(r.updated_at) or _iso(r.created_at) or "",
                       stage=1, stage_label="Triage", flow=flow, complete=False, closed=r.status in ("merged", "dismissed"), status=status,
                       kind="waiting" if r.status == "triage" else "idle",
                       desc=((r.text or r.summary) + reference_line(r.reference_app)).strip(), links=links, timeline=tl,
                       triage=triage_info(r), attachments=attachments or [])


class TriageMixin:
    """Mixed into Platform (services/platform.py). Needs self.sessions and self.adapters."""

    # ---------- intake (inbox-agent -> Agentic Development Platform) ----------
    def intake(self, body: IntakeBody) -> IntakeResult:
        with self.sessions() as s:
            row = s.scalars(select(IntakeRow).where(IntakeRow.iris_item_id == body.iris_item_id)).first()
            fields = body.model_dump(exclude={"iris_item_id", "category"})
            if body.category == "request" and fields["suggested_type"] not in (*TYPES, DATA_TYPE):  # inbox-agent may suggest "data" (for data-agent)
                fields["suggested_type"] = ""
            if row:  # inbox-agent pushed it again (e.g. a retry): refresh only what a Human has not acted on
                if row.status == OPEN[row.category]:
                    for k, v in fields.items():
                        setattr(row, k, v)
                    row.updated_at = utcnow()
                    s.commit()
                return IntakeResult(id=row.id, status=row.status, created=False)
            row = IntakeRow(id=new_id(body.category), iris_item_id=body.iris_item_id, category=body.category, status=OPEN[body.category], **fields)
            if not row.source_label:
                row.source_label = SOURCE_LABELS.get(row.source, row.source)
            s.add(row)
            what = "request" if body.category == "request" else "email"
            s.add(Event(agent_id="iris", event=f"New {what} {row.id} from {row.source_label}: {row.title}"[:500], result="Waiting", by="inbox-agent"))
            s.commit()
            return IntakeResult(id=row.id, status=row.status, created=True)

    def create_request(self, body: NewRequestBody, by: str) -> RequestView:
        """'Log a request' form: lands in Triage like everything else."""
        ref = self._check_reference(body) if body.kind == "reference" else ""
        with self.sessions() as s:
            row = IntakeRow(id=new_id("request"), category="request", status="triage", source="reference" if ref else "form",
                            source_label=SOURCE_LABELS["reference" if ref else "form"], title=body.title.strip(), text=body.text.strip(),
                            requester=body.requester.strip() or by, requester_email=body.requester_email.strip(), reference_app=ref,
                            received_at=utcnow().isoformat())
            s.add(row)
            s.add(Event(agent_id="iris", event=f"New request {row.id} logged with the form: {row.title}"[:500], result="Waiting", by=by))
            s.commit()
            return triage_request_view(row)  # files are added next (POST /api/requests/{id}/attachments)

    def reference_apps(self) -> ReferenceAppsView:
        """Internal apps a reference ask can point at: analyst-agent's allowed reference apps (only cloned ones can be picked)."""
        a = self.adapters.get("analyst")
        if a is None or not hasattr(a, "reference_apps"):
            return ReferenceAppsView(available=False, note="analyst-agent is not registered, so internal apps cannot be listed.")
        try:
            raw = a.reference_apps()
        except AgentError as e:
            log.warning("reference apps: %s", e)
            note = ("This version of analyst-agent does not list internal apps yet; restart analyst-agent after updating her."
                    if e.status in (404, 405) else f"Could not ask analyst-agent for internal apps: {e}")
            return ReferenceAppsView(available=False, note=note)
        apps = [ReferenceApp(name=x["name"], cloned=bool(x.get("cloned")), folder=x.get("folder", "")) for x in raw.get("apps", [])]
        note = "" if any(x.cloned for x in apps) else (
            "No internal app is set up yet. Put a read-only clone of each app in one folder, then set Settings > analyst-agent > "
            "'Reference clones folder' to that folder and list the subfolder names in 'Allowed reference apps' "
            "(or ANA_REFERENCE_CLONES_DIR and ANA_ALLOWED_APPS in agents/.env).")
        return ReferenceAppsView(apps=apps, available=True, note=note)

    def data_databases(self) -> DataDatabasesView:
        """The databases data-agent knows (for 'Send to data-agent'). Never connection strings: only which logins exist."""
        a = self.adapters.get("data")
        if a is None or not hasattr(a, "databases"):
            return DataDatabasesView(available=False, note="data-agent is not registered, so databases cannot be listed. Add data to FACTORY_AGENTS.")
        try:
            return a.databases()
        except AgentError as e:
            log.warning("data databases: %s", e)
            note = ("This version of data-agent does not list databases yet; restart data-agent after updating her."
                    if e.status in (404, 405) else f"Could not ask data-agent for her databases: {e}")
            return DataDatabasesView(available=False, note=note)

    def _check_reference(self, body: NewRequestBody) -> str:
        ref = " ".join(body.reference_app.split())
        if body.reference_kind == "external":
            u = urlparse(ref)
            if u.scheme not in ("http", "https") or not u.netloc:
                raise TriageError(422, "Give the external app's link, starting with https://")
            if len(ref) > 200:  # intake.reference_app is String(200)
                raise TriageError(422, "That link is too long (200 characters at most). Use the app's home page.")
            return ref
        if not ref:
            raise TriageError(422, "Pick the internal app to build like.")
        if is_external_reference(ref):
            raise TriageError(422, "That is a link: choose 'External app' for apps we only know by their link.")
        known = self.reference_apps()
        if not known.available:
            return ref  # analyst-agent could not be asked; she checks the name again when she plans
        match = next((x.name for x in known.apps if x.cloned and app_key(x.name) == app_key(ref)), None)
        if not match:
            raise TriageError(422, f"'{ref}' is not an internal app analyst-agent can read. Pick one from the list.")
        return match  # stored as analyst-agent lists it

    # ---------- the Triage page ----------
    def triage_items(self, category: str | None = None, state: str = "open") -> list[TriageItem]:
        with self.sessions() as s:
            q = select(IntakeRow)
            if category:
                q = q.where(IntakeRow.category == category)
            rows = s.scalars(q.order_by(IntakeRow.created_at.desc()).limit(1000)).all()
        if state == "open":
            rows = [r for r in rows if r.status == OPEN[r.category] or r.status == "replying"]
            rows.sort(key=lambda r: aware(r.created_at))  # oldest first: first in, first reviewed
        else:
            rows = [r for r in rows if not (r.status == OPEN[r.category] or r.status == "replying")][:200]
        counts = self.attachment_counts()
        return [triage_item(r, counts.get(r.id, 0)) for r in rows]

    def triage_counts(self) -> TriageCounts:
        with self.sessions() as s:
            q = select(IntakeRow.category, func.count()).where(IntakeRow.status.in_(["triage", "new"])).group_by(IntakeRow.category)
            counts = dict(s.execute(q).all())
        return TriageCounts(requests=counts.get("request", 0), messages=counts.get("message", 0))

    def _row(self, s: Session, item_id: str) -> IntakeRow:
        row = s.get(IntakeRow, item_id)
        if not row:
            raise TriageError(404, f"{item_id} not found")
        return row

    def triage(self, item_id: str, body: TriageBody, by: str) -> TriageItem:
        with self.sessions() as s:
            row = self._row(s, item_id)
            act = body.action
            if row.category == "request" and act in ("send", "merge", "dismiss") and row.status != "triage":
                raise TriageError(409, f"{row.id} was already {row.status}. Refresh the list.")
            if row.category == "message" and act in ("dismiss", "make_request") and row.status not in ("new", "replying"):
                raise TriageError(409, f"{row.id} was already {row.status}. Refresh the list.")
            if act == "make_request" and row.category != "request":
                return self._make_request(s, row, body, by)
            if act == "make_request" or (act in ("send", "merge") and row.category != "request"):
                raise TriageError(422, f"'{act}' is not possible for this item")
            handler = {"send": self._send, "merge": self._merge, "dismiss": self._dismiss, "draft_reply": self._draft_reply}[act]
            item = handler(s, row, body, by)
            item.attachments = self.attachment_counts().get(row.id, 0)
            return item

    def _decided(self, row: IntakeRow, status: str, by: str, note: str = "") -> None:
        row.status, row.triaged_by, row.triaged_at, row.updated_at = status, by, utcnow(), utcnow()
        if note:
            row.note = note

    def _send_to_data(self, s: Session, row: IntakeRow, body: TriageBody, by: str) -> TriageItem:
        """Send a request to data-agent: she investigates with read-only logins and drafts SQL; nothing changes without a Human's approval."""
        dita = self.adapters.get("data")
        if not dita:
            raise TriageError(409, "data-agent is not enabled in FACTORY_AGENTS.")
        database = body.database.strip()
        if database:
            known = self.data_databases()
            if known.available and known.databases and database not in {d.name for d in known.databases}:
                raise TriageError(422, f"data-agent does not know a database called '{database}'. Pick one from the list.")
        source_database = body.source_database.strip()
        if body.script_kind == "migration":
            if not database or not source_database:
                raise TriageError(422, "A migration needs both databases: where the tables are copied from and where they go.")
            if database.lower() == source_database.lower():
                raise TriageError(422, "A migration copies between two different databases.")
            known = self.data_databases()
            if known.available and known.databases and source_database not in {d.name for d in known.databases}:
                raise TriageError(422, f"data-agent does not know a database called '{source_database}'. Pick one from the list.")
        else:
            source_database = ""
        if self.attachment_counts().get(row.id):
            raise TriageError(422, "data-agent does not read attached files yet. Remove the files, or send the request to analyst-agent.")
        row.type = DATA_TYPE
        try:
            dita.send_request({**row_dict(row), "type": DATA_TYPE, "database": database, "script_kind": body.script_kind or "",
                               "source_database": source_database}, by)
        except AgentError as e:
            s.rollback()
            raise TriageError(409 if e.status == 409 else 502, f"data-agent did not take the request: {e}") from e
        self._decided(row, "sent", by, body.note.strip())
        what = f" ({body.script_kind.replace('_', ' ')})" if body.script_kind else ""
        s.add(Event(agent_id="data", event=f"Sent to data-agent{what}: {row.title} ({row.id})"[:500], result="Queued", by=by, comment=body.note.strip()))
        s.commit()
        return triage_item(row)

    def _send(self, s: Session, row: IntakeRow, body: TriageBody, by: str) -> TriageItem:
        if body.target == "data":
            return self._send_to_data(s, row, body, by)
        rtype = body.type or row.type or row.suggested_type  # one click keeps inbox-agent's suggestion
        if rtype == DATA_TYPE:
            raise TriageError(422, "inbox-agent suggests this is a data request: use Send to data-agent, or choose feature, bug or change to send it to analyst-agent.")
        if rtype not in TYPES:
            raise TriageError(422, "Choose a type (feature, bug or change) before sending it to analyst-agent.")
        ana = self.adapters.get("analyst")
        if not ana:
            raise TriageError(409, "analyst-agent is not enabled in FACTORY_AGENTS.")
        row.type = rtype
        try:
            notes = self.digest_for_ana(s, row.id, ana)  # analyst-agent reads the attached files once; her notes go with the request
        except TriageError:
            s.rollback()
            raise
        try:
            ana.send_request({**row_dict(row), "type": rtype, "attachments": notes}, by)
        except AgentError as e:
            s.rollback()
            raise TriageError(409 if e.status == 409 else 502, f"analyst-agent did not take the request: {e}") from e
        self._decided(row, "sent", by, body.note.strip())
        changed = f" (inbox-agent suggested {row.suggested_type})" if row.suggested_type and row.suggested_type != rtype else ""
        files = f"; {len(notes)} attached file{'s' if len(notes) != 1 else ''} read" if notes else ""
        s.add(Event(agent_id="analyst", event=f"Sent to analyst-agent as {TYPE_NAMES[rtype].lower()}{changed}: {row.title} ({row.id}){files}"[:500],
                    result="Queued", by=by, comment=body.note.strip()))
        s.commit()
        return triage_item(row)

    def _merge(self, s: Session, row: IntakeRow, body: TriageBody, by: str) -> TriageItem:
        target_id = (body.merge_into or "").strip()
        if not target_id or target_id == row.id:
            raise TriageError(422, "Choose the request to merge this one into.")
        target = s.get(IntakeRow, target_id)
        if not target or target.category != "request" or target.status not in ("triage", "sent"):
            raise TriageError(422, f"{target_id} is not an open request.")
        block = f"From {row.requester or 'unknown'} via {row.source_label}: {row.text or row.summary}".strip()
        n_files = self.attachment_counts().get(row.id, 0)
        if n_files:
            block += f"\n(The requester also attached {n_files} file{'s' if n_files != 1 else ''}; they stay on {row.id}.)"
        if target.status == "sent":
            owner = self.adapters.get("data" if target.type == DATA_TYPE else "analyst")
            try:
                if owner:
                    owner.add_context(target.id, block, row.source_label, by)
            except AgentError as e:
                raise TriageError(502, f"{owner_name(target.type)} did not take the extra text: {e}") from e
        else:
            target.text = f"{target.text}\n\n--- Merged {row.id} ---\n{block}".strip()
        target.related = [*(target.related or []), row.id]
        target.updated_at = utcnow()
        row.merged_into = target.id
        self._decided(row, "merged", by, body.note.strip())
        s.add(Event(agent_id="iris", event=f"Merged {row.id} into {target.id}: {row.title}"[:500], result="Done", by=by, comment=body.note.strip()))
        s.commit()
        return triage_item(row)

    def _dismiss(self, s: Session, row: IntakeRow, body: TriageBody, by: str) -> TriageItem:
        self._decided(row, "dismissed", by, body.note.strip())
        s.add(Event(agent_id="iris", event=f"Dismissed {row.id}: {row.title}"[:500], result="Done", by=by, comment=body.note.strip()))
        s.commit()
        return triage_item(row)

    def _draft_reply(self, s: Session, row: IntakeRow, body: TriageBody, by: str) -> TriageItem:
        if not (row.can_draft_reply and row.iris_item_id):
            raise TriageError(422, "inbox-agent can only draft replies to emails.")
        iris = self.adapters.get("iris")
        if not iris:
            raise TriageError(409, "inbox-agent is not enabled in FACTORY_AGENTS.")
        try:
            d = iris.draft_reply(row.iris_item_id, body.instructions.strip(), by)
        except AgentError as e:
            raise TriageError(409 if e.status == 409 else 502, str(e)) from e
        row.draft_ids = [*(row.draft_ids or []), d.get("id", "")]
        if row.category == "message":
            self._decided(row, "replying", by, body.note.strip())
        row.updated_at = utcnow()
        s.add(Event(agent_id="iris", event=f"Draft reply asked for: {row.title} ({row.id})"[:500], result="Waiting", by=by,
                    comment=body.instructions.strip()))
        s.commit()
        return triage_item(row)

    def _make_request(self, s: Session, row: IntakeRow, body: TriageBody, by: str) -> TriageItem:
        row.category, row.status = "request", "triage"
        row.suggested_type = body.type or row.suggested_type or "feature"
        row.updated_at = utcnow()
        s.add(Event(agent_id="iris", event=f"Email {row.id} made a request: {row.title}"[:500], result="Waiting", by=by))
        s.commit()
        return triage_item(row)

    # ---------- the request list ----------
    def intake_rows(self) -> list[IntakeRow]:
        with self.sessions() as s:
            return list(s.scalars(select(IntakeRow).where(IntakeRow.category == "request")).all())
