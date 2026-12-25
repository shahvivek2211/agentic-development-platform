"""The platform: merges every registered agent into one queue, request list, agent pages and run log."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from factory_api.adapters.base import Adapter
from factory_api.clients.base import AgentError
from factory_api.core.config import Settings
from factory_api.db.models import AgentFlag, Decision, Event, Instruction, utcnow
from factory_api.db.session import aware
from factory_api.schemas.views import (
    AgentDetail,
    AgentSummary,
    ApprovalDetail,
    ApprovalSummary,
    DecisionBody,
    HistoryItem,
    InstructionOut,
    Link,
    LogEntry,
    Overview,
    RequestView,
    SummaryItem,
    TimelineEvent,
    WorkItemRef,
)
from factory_api.services.attachments import AttachmentMixin, make_file_store
from factory_api.services.errors import PlatformError
from factory_api.services.registry import REGISTRY
from factory_api.services.triage import HUMAN_SOURCES, TriageMixin, owner_name, triage_info, triage_request_view

log = logging.getLogger(__name__)
VERDICT = {"approved": "Approved", "sent_back": "Rework requested", "answered": "Answered", "dismissed": "Dismissed"}


def verdict_label(verdict: str, kind: str = "plan") -> str:
    """Words people see for a decision. `sent_back` is the stored value: "Rework requested" for a plan,
    "Rejected" for a glossary term, a proposed rule or a reply draft (those are discarded, not reworked)."""
    if verdict == "sent_back" and kind in ("term", "lesson", "draft"):
        return "Rejected"
    return VERDICT.get(verdict, verdict)


def event_result(verdict: str, kind: str) -> str:
    if verdict == "sent_back":
        return "Rejected" if kind in ("term", "lesson", "draft") else "Rework"
    return {"dismissed": "Dismissed"}.get(verdict, "Done")


def iso(dt: datetime | None) -> str | None:
    dt = aware(dt)
    return dt.isoformat() if dt else None


__all__ = ["Platform", "PlatformError"]


class Platform(TriageMixin, AttachmentMixin):
    def __init__(self, settings: Settings, adapters: dict[str, Adapter], sessions: sessionmaker[Session], files=None):
        self.settings, self.adapters, self.sessions = settings, adapters, sessions
        self.files = files or make_file_store(settings)  # where attached files live (folder, Blob container, or memory in demo mode)

    # ---------- helpers ----------
    def adapter(self, agent_id: str) -> Adapter:
        a = self.adapters.get(agent_id)
        if not a:
            raise PlatformError(404, f"Unknown agent '{agent_id}'")
        return a

    def _safe(self, fn, default):
        """Run an adapter call; an unreachable agent must not take the whole page down."""
        try:
            return fn()
        except AgentError as e:
            log.warning("agent call failed: %s", e)
            return default

    def _paused(self, s: Session, agent_id: str) -> bool:
        f = s.get(AgentFlag, agent_id)
        return bool(f and f.paused)

    # ---------- agents ----------
    def agent_summary(self, a: Adapter) -> AgentSummary:
        spec = a.spec
        with self.sessions() as s:
            paused = self._paused(s, spec.id)
        ok = self._safe(a.healthy, False)
        tasks = self._safe(lambda: a.tasks(self.settings.max_slots), []) if ok else []
        past = self._safe(a.past, []) if ok else []
        nxt = self._safe(a.upcoming, []) if ok else []
        run = self._safe(a.run_state, None) if ok else None
        statuses = [t.status for t in tasks]
        status = ("error" if not ok else "paused" if paused else "running" if run and run.running
                  else "waiting" if "waiting" in statuses else "running" if "running" in statuses else "idle")
        return AgentSummary(id=spec.id, name=spec.name, kind=spec.kind, initial=spec.initial, is_agent=spec.is_agent, roles=spec.roles,
                            status=status, connected=ok, paused=paused, max_slots=self.settings.max_slots, tasks=tasks,
                            last_title=past[0].task if past else None, last_at=past[0].when if past else None,
                            next_title=nxt[0].task if nxt else None, run=run)

    def agents(self) -> list[AgentSummary]:
        return [self.agent_summary(a) for a in self.adapters.values()]

    def agent_detail(self, agent_id: str) -> AgentDetail:
        a = self.adapter(agent_id)
        base = self.agent_summary(a)
        with self.sessions() as s:
            ins = s.scalars(select(Instruction).where(Instruction.agent_id == agent_id).order_by(Instruction.at.desc()).limit(50)).all()
        return AgentDetail(**base.model_dump(), past=self._safe(a.past, [])[:50] if base.connected else [],
                           upcoming=self._safe(a.upcoming, []) if base.connected else [],
                           instructions=[InstructionOut(by=i.by, text=i.text, at=iso(i.at) or "") for i in reversed(ins)])

    def set_paused(self, agent_id: str, paused: bool, by: str) -> AgentSummary:
        a = self.adapter(agent_id)
        with self.sessions() as s:
            f = s.get(AgentFlag, agent_id) or AgentFlag(agent_id=agent_id)
            f.paused = paused
            s.merge(f)
            s.add(Event(agent_id=agent_id, event="Paused from Agentic Development Platform" if paused else "Resumed from Agentic Development Platform",
                        result="Paused" if paused else "Done", by=by))
            s.commit()
        return self.agent_summary(a)

    def run_agent(self, agent_id: str, by: str) -> dict:
        a = self.adapter(agent_id)
        with self.sessions() as s:
            if self._paused(s, agent_id):
                raise PlatformError(409, f"{a.spec.name} is paused in Agentic Development Platform. Resume it first.")
        try:
            result = a.run_now()
        except AgentError as e:
            raise PlatformError(e.status if e.status in (404, 409) else 502, str(e)) from e
        queued = bool(result.get("queued")) or result.get("started") is False
        event = ("Run queued from Agentic Development Platform: starts when the current run finishes" if queued
                 else "Run started from Agentic Development Platform")
        with self.sessions() as s:
            s.add(Event(agent_id=agent_id, event=event, result="Queued" if queued else "Running", by=by))
            s.commit()
        if not result.get("note"):
            result["note"] = "Run queued" if queued else "Run started"
        return result

    def add_instruction(self, agent_id: str, text: str, by: str) -> InstructionOut:
        self.adapter(agent_id)
        with self.sessions() as s:
            row = Instruction(agent_id=agent_id, text=text.strip(), by=by)
            s.add(row)
            s.add(Event(agent_id=agent_id, event=f"Instruction logged: {text.strip()[:140]}", result="Logged", by=by, comment=text.strip()))
            s.commit()
            return InstructionOut(by=by, text=row.text, at=iso(row.at) or "")

    # ---------- settings ----------
    def _agent_call(self, fn, *args):
        try:
            return fn(*args)
        except NotImplementedError as e:
            raise PlatformError(404, str(e)) from e
        except AgentError as e:
            raise PlatformError(e.status if e.status in (404, 409, 422) else 502, str(e)) from e

    def agent_config(self, agent_id: str) -> dict:
        return self._agent_call(self.adapter(agent_id).config)

    def update_agent_config(self, agent_id: str, values: dict, by: str) -> dict:
        a = self.adapter(agent_id)
        result = self._agent_call(a.update_config, values, by)
        changed = result.get("changed") or []
        if changed:
            labels = {f["key"]: f for f in result.get("fields", [])}

            def show(key: str) -> str:
                f = labels.get(key, {})
                if f.get("kind") == "secret":
                    return f"{key.upper()} = (hidden)"
                if values.get(key) is None:
                    return f"{key.upper()} reset to .env"
                return f"{key.upper()} = {f.get('value')!r}"

            names = ", ".join(labels.get(k, {}).get("label", k) for k in changed)
            with self.sessions() as s:
                s.add(Event(agent_id=agent_id, event=f"Settings changed: {names}"[:500], result="Done", by=by,
                            comment="; ".join(show(k) for k in changed)))
                s.commit()
        return result

    # ---------- approvals ----------
    def pending_approvals(self) -> list[ApprovalDetail]:
        out: list[ApprovalDetail] = []
        for a in self.adapters.values():
            out += self._safe(a.approvals, [])
        out.sort(key=lambda x: x.requested_at or "")
        plans = [p for p in out if p.kind == "plan" and p.request_id]
        if plans:  # the files of a request are shown with its plan review (the images can go on the tickets)
            files = self.attachments_by_request(list({p.request_id for p in plans}))
            for p in plans:
                p.attachments = files.get(p.request_id, [])
        return out

    def _row_summary(self, d: Decision) -> ApprovalSummary:
        spec = REGISTRY[d.agent_id].spec if d.agent_id in REGISTRY else None
        snap = d.snapshot or {}
        return ApprovalSummary(
            id=d.approval_id, agent_id=d.agent_id, agent_name=spec.name if spec else d.agent_id, initial=spec.initial if spec else "?", kind=d.kind,  # type: ignore[arg-type]
            type_label=snap.get("type_label", d.kind.capitalize()), title=d.title, detail=snap.get("detail", ""), role=snap.get("role", "ba"),
            role_label=snap.get("role_label", "BA"), request_id=d.request_id, requested_at=iso(d.requested_at), status=d.verdict,  # type: ignore[arg-type]
            decided_at=iso(d.at), decided_by=d.by, decided_note=d.note or None)

    def approvals(self, status: str = "waiting") -> list[ApprovalSummary]:
        if status == "waiting":
            return [ApprovalSummary(**p.model_dump(include=set(ApprovalSummary.model_fields))) for p in self.pending_approvals()]
        with self.sessions() as s:
            rows = s.scalars(select(Decision).order_by(Decision.at.desc()).limit(1000)).all()
        # One row per approval: a plan sent back and approved later has two decisions; the list shows the latest,
        # the detail page shows the full history.
        latest: dict[str, Decision] = {}
        for r in rows:
            latest.setdefault(r.approval_id, r)
        return [self._row_summary(r) for r in list(latest.values())[:200]]

    def _history(self, s: Session, d: ApprovalSummary) -> list[HistoryItem]:
        q = select(Decision).where(Decision.kind == d.kind, Decision.request_id == d.request_id) if d.request_id else select(Decision).where(Decision.approval_id == d.id)
        return [HistoryItem(at=iso(r.at) or "", verdict=verdict_label(r.verdict, r.kind), by=r.by, comment=r.note) for r in s.scalars(q.order_by(Decision.at.desc())).all()]

    def approval_detail(self, approval_id: str) -> ApprovalDetail:
        for p in self.pending_approvals():
            if p.id == approval_id:
                with self.sessions() as s:
                    p.history = self._history(s, p)
                return p
        with self.sessions() as s:
            row = s.scalars(select(Decision).where(Decision.approval_id == approval_id).order_by(Decision.at.desc())).first()
            if not row:
                raise PlatformError(404, "Approval not found. It may already have been decided elsewhere.")
            summary = self._row_summary(row)
            snap = dict(row.snapshot or {})
            snap.update(summary.model_dump())
            detail = ApprovalDetail(**snap)
            detail.history = self._history(s, summary)
        if detail.kind == "plan" and detail.status == "approved" and detail.request_id:
            detail.created_tickets = self._created_tickets(detail)
        return detail

    def _created_tickets(self, detail: ApprovalDetail) -> list[WorkItemRef | None] | None:
        """The work item analyst-agent made for each ticket of an approved plan, by plan position. analyst-agent keeps them in plan order
        of the ticked tickets, so position k of the ticked list is result k."""
        made = None
        for a in self.adapters.values():
            for v in self._safe(a.requests, []):
                if v.id == detail.request_id:
                    made = v.tickets
        if not made:
            return None
        n = next((len(x.tickets) for x in detail.sections if x.kind == "tickets"), 0)
        picked = detail.picked_tickets if detail.picked_tickets is not None else list(range(n))
        out: list[WorkItemRef | None] = [None] * n
        for k, i in enumerate(picked):
            if k < len(made) and 0 <= i < n:
                out[i] = made[k]
        return out

    def decide(self, approval_id: str, body: DecisionBody, reviewer: str) -> ApprovalDetail:
        detail = next((p for p in self.pending_approvals() if p.id == approval_id), None)
        if not detail:
            raise PlatformError(409, "This approval is no longer waiting. Refresh the queue.")
        if body.decision == "approve" and detail.blocked:
            raise PlatformError(422, detail.blocked)
        note = body.note.strip()
        if body.decision == "dismiss":
            if not detail.can_dismiss:
                raise PlatformError(422, f"This item cannot be dismissed. Use “{detail.send_back_label}” instead.")
        elif body.decision == "send_back" and not detail.can_send_back:
            raise PlatformError(422, "This item can only be answered, not sent for rework.")
        if body.decision == "send_back" and not note:
            raise PlatformError(422, f"Add a comment so {detail.agent_name} knows what to change.")
        if detail.questions and body.decision != "dismiss":
            answers = [(a or "").strip() for a in (body.answers or [])]
            if len(answers) > len(detail.questions):
                raise PlatformError(422, f"{detail.agent_name} asked {len(detail.questions)} questions; refresh the page and try again.")
            answers += [""] * (len(detail.questions) - len(answers))
            missing = [str(i) for i, (q, a) in enumerate(zip(detail.questions, answers, strict=True), 1) if not a and not q.assumption]
            if missing:
                raise PlatformError(422, f"Answer question {', '.join(missing)}: {detail.agent_name} gave no assumption to fall back on.")
            body.answers = answers
            # The decision keeps a readable record of every answer (history, request timeline, run log comment).
            note = "\n".join(f"{i}. {a or f'(left to {detail.agent_name}: {q.assumption})'}"
                              for i, (q, a) in enumerate(zip(detail.questions, answers, strict=True), 1))
        elif detail.needs_answer and body.decision != "dismiss" and not note:
            raise PlatformError(422, f"Write an answer for {detail.agent_name}.")
        attach_ids = None
        if detail.kind == "plan" and body.decision == "approve" and body.attach:
            images = {a.id for a in detail.attachments if a.kind == "image"}
            attach_ids = list(dict.fromkeys(body.attach))
            if any(i not in images for i in attach_ids):
                raise PlatformError(422, "One of the chosen files is not an image of this request. Refresh the page and try again.")
            detail.attached_ids = attach_ids  # kept with the decision, so the decided view shows what was chosen
        picked = None
        if detail.kind == "plan" and body.decision == "approve" and body.tickets is not None:
            n = next((len(s.tickets) for s in detail.sections if s.kind == "tickets"), 0)
            picked = sorted({i for i in body.tickets if 0 <= i < n})
            if not picked:
                raise PlatformError(422, "Tick at least one ticket to create, or dismiss the request.")
            if len(picked) != len(set(body.tickets)):
                raise PlatformError(422, f"The plan has {n} tickets; refresh the page and try again.")
            body.tickets = picked
            detail.picked_tickets = picked  # kept with the decision, so the decided view shows what was ticked
        if detail.kind == "plan" and body.decision == "approve":
            self._check_plan_ticks(detail, body, picked)
        if detail.kind == "term" and body.decision == "approve" and not ((body.meaning or "").strip() or (detail.term_fields or {}).get("meaning")):
            raise PlatformError(422, "Add the meaning of the term before adding it to the glossary.")
        a = self.adapter(detail.agent_id)
        try:
            verdict, ratio = a.decide(detail, body, reviewer)
        except AgentError as e:
            raise PlatformError(409 if e.status == 409 else 502, str(e)) from e
        if attach_ids and verdict == "approved":  # the tickets exist now: analyst-agent puts the chosen images on them (never raises)
            detail.attach_result = self.attach_to_tickets(detail.agent_id, detail.request_id or "", attach_ids, reviewer)
        with self.sessions() as s:
            s.add(Decision(approval_id=detail.id, agent_id=detail.agent_id, kind=detail.kind, request_id=detail.request_id, title=detail.title,
                           verdict=verdict, note=note, by=reviewer, requested_at=aware(datetime.fromisoformat(detail.requested_at)) if detail.requested_at else None,
                           edit_ratio=ratio, snapshot=detail.model_dump(exclude={"history"})))
            label = verdict_label(verdict, detail.kind)
            if picked is not None:
                n = next((len(x.tickets) for x in detail.sections if x.kind == "tickets"), 0)
                if len(picked) < n:
                    label += f" ({len(picked)} of {n} tickets)"
            s.add(Event(agent_id=detail.agent_id, event=f"{label}: {detail.title}", result=event_result(verdict, detail.kind),
                        by=f"{reviewer}", comment="\n".join(x for x in (note, detail.attach_result) if x)))
            s.commit()
        return self.approval_detail(approval_id)

    @staticmethod
    def _check_plan_ticks(detail: ApprovalDetail, body: DecisionBody, picked: list[int] | None) -> None:
        """Links, additions to existing tickets and duplicate choices come from the plan the Human saw: refuse anything else
        (a stale page) and remember what was ticked, so the decided view shows it."""
        tickets = next((s.tickets for s in detail.sections if s.kind == "tickets"), [])
        for key in body.links or []:
            try:
                a, b = (int(x) for x in str(key).split("."))
                ok = 0 <= a < len(tickets) and 0 <= b < len(tickets[a].related)
            except ValueError:
                ok = False
            if not ok:
                raise PlatformError(422, "A suggested link is not in this plan any more; refresh the page and try again.")
            if picked is not None and a not in picked:
                raise PlatformError(422, "A link is ticked for a ticket that is not being created. Untick the link or tick the ticket.")
        if any(not 0 <= i < len(detail.proposed_edits) for i in body.edits or []):
            raise PlatformError(422, "A proposed addition is not in this plan any more; refresh the page and try again.")
        for pos, choice in (body.duplicates or {}).items():
            if choice not in ("create", "comment") or not 0 <= pos < len(tickets) or not tickets[pos].duplicate_of:
                raise PlatformError(422, "A duplicate choice does not match this plan; refresh the page and try again.")
        detail.picked_links = list(dict.fromkeys(body.links or []))
        detail.picked_edits = sorted(set(body.edits or []))
        detail.picked_duplicates = dict(body.duplicates or {}) or None

    # ---------- requests ----------
    def requests(self, rtype: str = "all") -> list[RequestView]:
        """Every request: the ones still in Agentic Development Platform (triage, merged, dismissed) and the ones sent to analyst-agent
        (analyst-agent's view, with the triage details added). Requests analyst-agent got another way (CLI, older data) are listed too."""
        agent_views: dict[str, RequestView] = {}
        for a in self.adapters.values():
            for v in self._safe(a.requests, []):
                agent_views[v.id] = v
        out: list[RequestView] = []
        rows = self.intake_rows()
        files = self.attachments_by_request([r.id for r in rows])
        for row in rows:
            v = agent_views.pop(row.id, None) if row.status == "sent" else None
            if v:
                v.triage = triage_info(row)
                v.attachments = files.get(row.id, [])
                if row.source not in HUMAN_SOURCES:
                    v.timeline.insert(0, triage_request_view(row).timeline[0])  # when and where inbox-agent read it
                    v.links.insert(0, Link(type="agent", label="inbox-agent · read and sorted it", ref="iris"))
                if row.web_url:
                    v.links.append(Link(type="source", label=f"Open the original ({row.source_label})", url=row.web_url))
                out.append(v)
            else:
                out.append(triage_request_view(row, f"{owner_name(row.type)} is not reachable right now" if row.status == "sent" else "",
                                               files.get(row.id)))
        out += agent_views.values()
        if rtype != "all":
            out = [r for r in out if r.type == rtype]
        return sorted(out, key=lambda r: r.updated_at, reverse=True)

    def request(self, request_id: str) -> RequestView:
        r = next((x for x in self.requests() if x.id == request_id), None)
        if not r:
            raise PlatformError(404, "Request not found")
        with self.sessions() as s:
            rows = s.scalars(select(Decision).where(Decision.request_id == request_id).order_by(Decision.at)).all()
        for d in rows:
            extra = (d.snapshot or {}).get("attach_result") or ""
            r.timeline.append(TimelineEvent(at=iso(d.at), who=d.by, what=f"{verdict_label(d.verdict, d.kind)}: {d.title}"
                                            + (f" · “{d.note}”" if d.note else "") + (f" · {extra}" if extra else "")))
            if not any(x.ref == d.approval_id for x in r.links):
                r.links.append(Link(type="approval", ref=d.approval_id, label=f"{d.title} · {verdict_label(d.verdict, d.kind).lower()}"))
        r.timeline.sort(key=lambda t: t.at or "")
        return r

    # ---------- releases ----------
    def releases(self):
        out = []
        for a in self.adapters.values():
            out += self._safe(a.releases, [])
        return out

    # ---------- log ----------
    def log(self, agent: str = "all", comments_only: bool = False, limit: int = 300) -> list[LogEntry]:
        entries: list[LogEntry] = []
        for a in self.adapters.values():
            entries += self._safe(a.events, [])
        with self.sessions() as s:
            for e in s.scalars(select(Event).order_by(Event.at.desc()).limit(500)).all():
                res = e.result
                kind = "error" if res == "Failed" else "waiting" if res in ("Rework", "Sent back", "Queued", "Waiting", "Paused", "Logged") else "running" if res == "Running" else "done"
                spec = REGISTRY.get(e.agent_id)
                entries.append(LogEntry(at=iso(e.at) or "", agent_id=e.agent_id, who=spec.spec.name if spec else e.agent_id, event=e.event, result=res,
                                        result_kind=kind, by=e.by, comment=e.comment))  # type: ignore[arg-type]
        if agent != "all":
            entries = [e for e in entries if e.agent_id == agent]
        if comments_only:
            entries = [e for e in entries if e.comment]
        entries.sort(key=lambda e: e.at, reverse=True)
        return entries[:limit]

    # ---------- overview ----------
    def overview(self) -> Overview:
        agents = [a for a in self.agents() if a.is_agent]
        tools = [a for a in self.agents() if not a.is_agent]
        pending = self.pending_approvals()
        reqs = self.requests()
        triage = self.triage_counts()
        since = utcnow() - timedelta(hours=24)
        with self.sessions() as s:
            decided = sum(1 for d in s.scalars(select(Decision)).all() if aware(d.at) >= since)
        slots = len(agents) * self.settings.max_slots
        return Overview(mode=self.settings.mode, agents=agents, tools=tools, summary=[
            SummaryItem(label="Agent task slots in use", value=f"{sum(len(a.tasks) for a in agents)} of {slots}"),
            SummaryItem(label="Waiting for triage", value=str(triage.requests + triage.messages)),
            SummaryItem(label="Waiting for Human", value=str(len(pending))),
            SummaryItem(label="Open requests", value=str(sum(1 for r in reqs if not r.closed and not r.complete))),
            SummaryItem(label="Decided in the last 24 h", value=str(decided))])


def now_utc() -> datetime:
    return datetime.now(UTC)
