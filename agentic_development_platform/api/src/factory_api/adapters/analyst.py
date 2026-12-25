"""analyst-agent (analyst agent): requests, plan reviews, stakeholder questions and glossary terms."""

from __future__ import annotations

from typing import Any

from factory_api.adapters.base import ROLE_NAMES, Adapter, AgentSpec, chip_for, seconds_between
from factory_api.clients.base import AnaClient
from factory_api.schemas.views import (
    KV,
    ApprovalDetail,
    DecisionBody,
    Kind,
    Link,
    LogEntry,
    NextItem,
    PastRun,
    QuestionView,
    RequestView,
    RunInfo,
    Section,
    Step,
    Task,
    TicketView,
    TimelineEvent,
    WorkItemRef,
)

SPEC = AgentSpec(id="analyst", name="analyst-agent", kind="Agent · analyst", roles=["ba"])

FLOWS = {
    "feature": ["Intake", "Triage", "Plan", "Code", "Test", "Release", "Update requester"],
    "bug": ["Intake", "Triage", "Reproduce", "Plan", "Code", "Test", "Release", "Update requester"],
    "question": ["Intake", "Triage", "Answer"],
    "data": ["Intake", "Triage", "Investigate", "Human review", "Apply", "Update requester"],
}
FLOWS["change"] = FLOWS["feature"]
FLOWS["new"] = FLOWS["feature"]
TYPE_NAMES = {"feature": "Feature", "change": "Change", "bug": "Bug", "question": "Question", "data": "Data", "new": "Not classified"}
SOURCES = {"outlook": "Email (Outlook)", "hubspot": "Email (HubSpot)", "teams_channel": "Teams channel", "teams_chat": "Teams chat",
           "meeting": "Teams meeting transcript", "excel": "Excel intake sheet", "form": "Logged in Agentic Development Platform",
           "reference": "Reference ask, form", "email": "Email", "teams": "Teams messages", "verbal": "Verbal ask, form"}
TICKET_TYPES = {"feature": "PBI", "change": "PBI", "bug": "Bug", "story_bug": "Story Bug", "task": "Task"}



def is_external_reference(ref: str) -> bool:
    """Reference asks name an INTERNAL app (we have its code; one of analyst-agent's allowed reference apps) or an EXTERNAL
    app known only by its link. Same rule as analyst-agent's analyst_agent.tools.is_external_reference."""
    return (ref or "").strip().lower().startswith(("http://", "https://"))


def reference_line(ref: str) -> str:
    """The line added to a request's description."""
    if not ref:
        return ""
    return f"\nReference: external app {ref} (link only, no code)" if is_external_reference(ref) else f"\nReference: internal app {ref} (analyst-agent reads its clone)"


def reference_links(ref: str) -> list[Link]:
    return [Link(type="source", label="Open the reference app", url=ref)] if is_external_reference(ref) else []


DISMISS_TEXT = "analyst-agent closes the request. No tickets are created and nothing is sent. Use it when the request is no longer relevant."
TERMINAL = {"tickets_created", "answered", "rejected", "failed"}
STATUS_TEXT = {
    "new": "Sent to analyst-agent; queued for planning",
    "changes_requested": "analyst-agent is revising the plan with the review comments",
    "waiting_stakeholder": "analyst-agent has a question for you (Approvals)",
    "waiting_repro": "Queued for testing-agent to reproduce",
    "reproduced": "Reproduced; analyst-agent is drafting the bug report",
    "not_reproduced": "Could not be reproduced; needs a Human decision",
    "awaiting_review": "Plan waiting for Human review",
    "tickets_created": "Tickets created; ready for coding-agent",
    "answered": "Answered on this page; nothing was sent",
    "rejected": "Dismissed by a Human; no tickets were created",
    "failed": "Failed",
}
KIND_FOR: dict[str, Kind] = {
    "new": "idle", "changes_requested": "running", "waiting_stakeholder": "waiting", "waiting_repro": "waiting",
    "reproduced": "running", "not_reproduced": "waiting", "awaiting_review": "waiting", "tickets_created": "running",
    "answered": "running", "rejected": "idle", "failed": "error",
}
RESULT_FOR = {"awaiting_review": "Waiting", "waiting_stakeholder": "Waiting", "waiting_repro": "Waiting", "not_reproduced": "Waiting",
              "new": "Queued", "changes_requested": "Running", "reproduced": "Running", "failed": "Failed"}
PAST_RESULT = {"tickets_created": "Tickets created", "answered": "Answered", "rejected": "Dismissed", "failed": "Failed"}


def _source(r: dict) -> str:
    return (r.get("extra") or {}).get("source_label") or SOURCES.get(r["source"], r["source"])


def _rtype(r: dict) -> str:
    return r.get("request_type") or "new"


def _first_ts(r: dict, status: str) -> str | None:
    for h in r.get("history", []):
        if h.get("status") == status:
            return h.get("at")
    return None


def _last_ts(r: dict, status: str) -> str | None:
    hit = None
    for h in r.get("history", []):
        if h.get("status") == status:
            hit = h.get("at")
    return hit


def stage_of(r: dict) -> int:
    t, st = _rtype(r), r["status"]
    flow = FLOWS[t]
    plan = flow.index("Plan") if "Plan" in flow else 1
    if st == "new":
        return 2 if flow[1] == "Triage" else 1  # triaged and sent: next stage
    if st in ("waiting_repro", "reproduced", "not_reproduced"):
        return flow.index("Reproduce") if "Reproduce" in flow else 1
    if st in ("awaiting_review", "waiting_stakeholder", "changes_requested", "rejected", "failed"):
        return flow.index("Answer") if t == "question" else plan
    if st == "tickets_created":
        return flow.index("Code") if "Code" in flow else 2
    if st == "answered":
        return flow.index("Answer") if "Answer" in flow else len(flow) - 1
    return 0


def _steps(r: dict) -> tuple[list[Step], int]:
    st, bug = r["status"], _rtype(r) == "bug"
    if _rtype(r) == "question":
        return ([Step(name="Create request record", detail="Request store"),
                 Step(name="Build the plan", detail="Agent loop: search docs and answer"),
                 Step(name="Show the answer", detail="On the request page; nothing is sent")], 1)
    steps = [Step(name="Create request record", detail="Request store"),
             Step(name="Build the plan", detail="Agent loop: classify, search the repo, docs and ticket history")]
    if bug:
        steps.append(Step(name="Reproduce the bug", detail="testing-agent reproduces it"))
    steps += [Step(name="Draft the plan and tickets", detail="Spec, impact note or bug report with tickets"),
              Step(name="Review the plan and tickets", detail="Human, before any ticket is created"),
              Step(name="Create tickets", detail="Created only after approval")]
    off = 1 if bug else 0
    at = {"new": 1, "changes_requested": 1, "waiting_stakeholder": 1, "waiting_repro": 2, "not_reproduced": 2,
          "reproduced": 3, "awaiting_review": 3 + off}.get(st, 1)
    return steps, at


# analyst-agent's research tools in plain words (same wording as her live activity, agents/.../planner.py tool_text).
_TOOL_LINES = {
    "list_repo_dir": "Looked at the Product repo folder {path}",
    "search_repo": "Searched the Product repo for {query}",
    "read_repo_file": "Read {path}",
    "search_docs": "Searched the product docs for {query}",
    "read_doc": "Read the doc {path}",
    "search_tickets": "Searched Azure Boards ticket history for {query}",
    "list_reference_apps": "Listed the reference apps she may read",
    "search_reference": "Searched {app} for {query} (behaviour only)",
    "read_reference_file": "Read {path} in {app} (behaviour only)",
}
MAX_SOURCES = 25


def _trace_line(t: Any) -> str | None:
    """One research step of analyst-agent's plan loop in plain words, or None if it was not a source.

    analyst-agent stores each step as {"call": {"tool", "args", "thought"}, "result"}; question turns, finish and
    errors (result starts with "ERROR") are not sources."""
    if not isinstance(t, dict):
        return None
    call = t.get("call") if isinstance(t.get("call"), dict) else t
    name = str(call.get("tool") or "").strip()
    if not name or str(t.get("result") or "").startswith("ERROR"):
        return None
    args = call.get("args") if isinstance(call.get("args"), dict) else call
    path = str(args.get("path") or "").strip()
    query = str(args.get("query") or "").strip()
    if name == "list_repo_dir" and path in ("", ".", "./", "/"):
        return "Looked at the layout of the Product repo"
    tpl = _TOOL_LINES.get(name)
    if not tpl:
        detail = path or query
        return (f"Used {name}: {detail}" if detail else f"Used {name}")[:160]
    return tpl.format(path=path or ".", query=f"\u201c{query}\u201d" if query else "(no query)",
                      app=str(args.get("app") or "the reference app"))[:160]


def _source_lines(trace: Any) -> list[str]:
    """Distinct sources in the order analyst-agent used them; capped, with a "+N more" line when cut."""
    seen: list[str] = []
    for t in trace if isinstance(trace, list) else []:
        line = _trace_line(t)
        if line and line not in seen:
            seen.append(line)
    if len(seen) > MAX_SOURCES:
        return seen[:MAX_SOURCES] + [f"+{len(seen) - MAX_SOURCES} more"]
    return seen


def _parent(p: Any) -> WorkItemRef | None:
    if not isinstance(p, dict) or not p.get("id"):
        return None
    return WorkItemRef(id=str(p["id"]), title=p.get("title", ""), url=p.get("url", ""), type=p.get("type", ""))


def work_item(t: dict) -> WorkItemRef:
    """A ticket analyst-agent created or linked (an entry of the request's `tickets`)."""
    kind = t.get("kind", "")
    typ = TICKET_TYPES.get(kind, "") if t.get("action") != "linked" else (t.get("type") or "")
    return WorkItemRef(id=str(t.get("id", "")), title=t.get("title", ""), url=t.get("url", ""), type=typ or t.get("type", "") or "Work item",
                       action=t.get("action") if t.get("action") in ("created", "linked") else "", parent=_parent(t.get("parent")))


def _ticket(t: dict) -> TicketView:
    return TicketView(type=TICKET_TYPES.get(t.get("kind", ""), "Work item"), title=t.get("title", ""), tags=t.get("tags", []),
                      context=t.get("context", ""), expected=t.get("expected", ""),
                      description=t.get("description", "") if not (t.get("context") or t.get("expected")) else "",
                      criteria=t.get("acceptance_criteria", []), where_to_look=t.get("where_to_look", []),
                      out_of_scope=t.get("out_of_scope", ""), verify=t.get("verify", []), parent_id=t.get("parent_id", ""),
                      parent=_parent(t.get("parent")), duplicate_of=t.get("duplicate_of") or None,
                      duplicate_choice=(t.get("duplicate_choice") or "comment") if t.get("duplicate_of") else "",
                      related=[x for x in t.get("related") or [] if isinstance(x, dict) and x.get("id")])


class AnalystAdapter(Adapter):
    spec = SPEC

    def __init__(self, client: AnaClient) -> None:
        super().__init__()
        self.client = client

    # --- raw ---
    def _reqs(self) -> list[dict]:
        return self.cached("reqs", self.client.list_requests)

    def _terms(self) -> list[dict]:
        return self.cached("terms", lambda: self.client.list_terms("pending"))

    def _lessons(self) -> list[dict]:
        return self.cached("lessons", lambda: self.client.list_lessons("pending"))

    def healthy(self) -> bool:
        return self.client.health()

    # --- approvals ---
    def approvals(self) -> list[ApprovalDetail]:
        out: list[ApprovalDetail] = []
        for r in self._reqs():
            if r["status"] == "awaiting_review" and r.get("draft"):
                out.append(self._plan_approval(r))
            elif r["status"] == "waiting_stakeholder":
                a = self._question_approval(r)
                if a:
                    out.append(a)
        out += [self._term_approval(t) for t in self._terms()]
        out += [self._lesson_approval(x) for x in self._lessons()]
        return out

    def _base(self, **kw: Any) -> dict:
        return {"agent_id": SPEC.id, "agent_name": SPEC.name, "initial": SPEC.initial, "role": "ba", "role_label": ROLE_NAMES["ba"], **kw}

    def _plan_approval(self, r: dict) -> ApprovalDetail:
        d = r["draft"]
        tickets = [_ticket(t) for t in d.get("tickets", [])]
        sections = [Section(heading=f"{d.get('document_type', 'plan').replace('_', ' ').capitalize()}: {d.get('title', r['title'])}",
                            kind="text", text=d.get("document_markdown", ""))]
        if d.get("review_flags"):
            sections.append(Section(heading="analyst-agent flags for your review", kind="list", items=list(d["review_flags"])))
        if d.get("assumptions"):
            sections.append(Section(heading="Assumptions analyst-agent made (check these; correct them with Rework)", kind="list",
                                    items=list(d["assumptions"])))
        sections.append(Section(heading=f"Tickets to create ({len(tickets)})", kind="tickets", tickets=tickets))
        sections.append(Section(heading="Request", kind="kv", kv=[
            KV(k="Request", v=f"{r['id']} · {r['title']}"), KV(k="From", v=r.get("requester") or "Not given"),
            KV(k="Came in through", v=_source(r)), KV(k="Plan revision", v=str(r.get("revision", 0)))]))
        sources = _source_lines(r.get("trace"))
        if sources:
            sections.append(Section(heading="Sources analyst-agent used", kind="list", items=sources))
        sections.append(Section(heading="Before you approve", kind="text",
                                text="Requests are untrusted input and these tickets become coding-agent's instructions. Check the plan matches what the requester asked for. Data changes, permission changes and data entry get extra care.\n\n"
                                     "Untick any ticket you do not want: only ticked tickets are created. Suggested links to existing tickets and proposed additions to them are made only when you tick them. A comment on approval is saved but analyst-agent does not read it; to change, merge or split tickets, use Rework."))
        return ApprovalDetail(**self._base(
            id=f"analyst:plan:{r['id']}", kind="plan", type_label="Plan review", title=f"Review plan and {len(tickets)} tickets for {r['id']}",
            detail=d.get("title", r["title"]), request_id=r["id"], requested_at=_last_ts(r, "awaiting_review") or r.get("updated_at"),
            gate="plan review, never relaxed", approve_label="Approve and create tickets", send_back_label="Rework",
            on_approve=f"analyst-agent creates the tickets you tick in Azure Boards (all {len(tickets)} unless you untick some), each PBI and Bug under its Feature. analyst-agent does not read this comment.",
            on_reject="analyst-agent revises the plan with your comment.", selectable_tickets=True,
            proposed_edits=[x for x in d.get("proposed_edits") or [] if isinstance(x, dict) and x.get("id")],
            can_dismiss=True, dismiss_label="Dismiss request", on_dismiss=DISMISS_TEXT,
            note_label="Comment for analyst-agent (read when you ask for rework)", note_placeholder="Required for rework; optional reason when dismissing", sections=sections))

    def _question_approval(self, r: dict) -> ApprovalDetail | None:
        qs = [q for q in r.get("stakeholder_qa", []) if not q.get("answered_at") and not q.get("answer")]
        if not qs:
            return None
        n = len(qs)
        what = "a question" if n == 1 else f"{n} questions"
        blank_ok = all(q.get("assumption") for q in qs)
        rounds = len({q.get("round") or f"old{i}" for i, q in enumerate(r.get("stakeholder_qa", []))})
        assumed = list(r.get("assumptions") or [])
        sections = [Section(heading=f"analyst-agent's {'question' if n == 1 else f'{n} questions, asked together'}", kind="list",
                            items=[f"{i}. {q['question']}" + (f" (if blank: {q['assumption']})" if q.get("assumption") else "")
                                   for i, q in enumerate(qs, 1)])]
        if assumed:
            sections.append(Section(heading="Not asked: analyst-agent will assume these (correct them later through Rework)", kind="list", items=assumed))
        sections.append(Section(heading="Context", kind="kv", kv=[
            KV(k="Request", v=f"{r['id']} · {r['title']}"), KV(k="Question round", v=f"{rounds} (analyst-agent asks everything at once)"),
            KV(k="Who sees your answers", v="Only analyst-agent. Nothing is sent to the requester.")]))
        return ApprovalDetail(**self._base(
            id=f"analyst:question:{r['id']}", kind="question", type_label="Agent question" if n == 1 else "Agent questions",
            title=f"analyst-agent has {what} on {r['id']}", detail=qs[0].get("question", "")[:120] + (f" (+{n - 1} more)" if n > 1 else ""),
            request_id=r["id"], requested_at=_last_ts(r, "waiting_stakeholder") or r.get("updated_at"),
            gate="agent question", approve_label="Send answers" if n > 1 else "Send answer",
            on_approve="analyst-agent continues planning with your answers" + ("; for a blank answer she uses the assumption shown" if blank_ok else "")
                       + ". She does not ask again on this request: anything still open she assumes and lists in the plan.",
            on_reject="", needs_answer=True, can_send_back=False, can_dismiss=True, dismiss_label="Dismiss request", on_dismiss=DISMISS_TEXT,
            note_label="Your answer for analyst-agent", note_placeholder="Optional reason when dismissing",
            questions=[QuestionView(question=q["question"], assumption=q.get("assumption", ""),
                                    learns=f"analyst-agent saves your answer as the Epic for {q['learn'].get('topic', 'this module')}"
                                    " (in ticket_conventions.md) and uses it for later requests."
                                    if (q.get("learn") or {}).get("type") == "epic_hint" else "") for q in qs], sections=sections))

    def _term_approval(self, t: dict) -> ApprovalDetail:
        return ApprovalDetail(**self._base(
            id=f"analyst:term:{t['id']}", kind="term", type_label="Glossary term", title=f"Add “{t['term']}” to the glossary",
            detail=t.get("where") or "Where it lives in Product is not known yet", request_id=t.get("request_id") or None, requested_at=t.get("created_at"),
            gate="glossary", approve_label="Add to glossary", send_back_label="Reject term", on_approve="The term joins analyst-agent's glossary.",
            on_reject="The term is not added.", note_label="Comment for analyst-agent", note_placeholder="Required when rejecting",
            term_fields={"meaning": t.get("meaning", ""), "where": t.get("where", "")},
            sections=[Section(heading="Proposed term", kind="kv", kv=[KV(k="Term", v=t["term"]), KV(k="Meaning", v=t.get("meaning") or "analyst-agent could not confirm it. Add the meaning below."),
                                                                       KV(k="Where in Product", v=t.get("where") or "Not known"), KV(k="Evidence", v=t.get("evidence") or "—")])]))

    def _lesson_approval(self, x: dict) -> ApprovalDetail:
        evidence = ", ".join(x.get("request_ids") or []) or "—"
        return ApprovalDetail(**self._base(
            id=f"analyst:lesson:{x['id']}", kind="lesson", type_label="Proposed rule", title="Add a rule to analyst-agent's learned rules",
            detail=x["text"][:120], requested_at=x.get("created_at"), gate="learned rules", approve_label="Add rule", send_back_label="Reject rule",
            on_approve="analyst-agent follows this rule when she researches and writes, from the next request.", on_reject="The rule is not added.",
            note_label="Comment for analyst-agent", note_placeholder="Required when rejecting", editable_body=x["text"],
            edit_label="Edit the rule before it is added (one sentence, up to 220 characters)",
            sections=[Section(heading="Proposed rule", kind="kv", kv=[
                KV(k="Rule", v=x["text"]), KV(k="Why", v=x.get("why") or "—"), KV(k="Seen on requests", v=evidence),
                KV(k="Replaces", v=x.get("replaces") or "Nothing (it fits in the file)")])]))

    def decide(self, approval: ApprovalDetail, body: DecisionBody, reviewer: str) -> tuple[str, float | None]:
        ref = approval.id.split(":", 2)[2]
        try:
            if body.decision == "dismiss":  # plan or question no longer relevant: analyst-agent closes the request, no tickets
                self.client.reject(ref, body.note, reviewer)
                return "dismissed", None
            if approval.kind == "plan":
                if body.decision == "approve":
                    self.client.approve(ref, reviewer, body.tickets, body.links, body.edits, body.duplicates)
                    return "approved", None
                self.client.request_changes(ref, body.note, reviewer)
                return "sent_back", None
            if approval.kind == "question":
                if approval.questions:
                    self.client.answer(ref, "", body.answers or [], reviewer)
                else:
                    self.client.answer(ref, body.note)
                return "answered", None
            if approval.kind == "lesson":
                if body.decision == "approve":
                    self.client.approve_lesson(ref, (body.edited_body or "").strip() or None, reviewer)
                    return "approved", None
                self.client.reject_lesson(ref, body.note, reviewer)
                return "sent_back", None
            if body.decision == "approve":
                self.client.approve_term(ref, (body.meaning or "").strip() or None, (body.where or "").strip() or None, reviewer)
                return "approved", None
            self.client.reject_term(ref, body.note, reviewer)
            return "sent_back", None
        finally:
            self.invalidate()

    # --- requests ---
    def requests(self) -> list[RequestView]:
        self.run_state()  # first: if a run step just ended it drops the cached requests, so this answer is fresh
        return sorted((self._request_view(r) for r in self._reqs()), key=lambda v: v.updated_at, reverse=True)

    def _request_view(self, r: dict) -> RequestView:
        t = _rtype(r)
        flow = FLOWS[t]
        stage = stage_of(r)
        links: list[Link] = []
        for a in self.approvals():
            if a.request_id == r["id"]:
                links.append(Link(type="approval", label=a.title, ref=a.id))
        links.append(Link(type="agent", label="analyst-agent · request owner", ref=SPEC.id))
        tickets = [work_item(tk) for tk in r.get("tickets", []) if tk.get("id")]
        for w in tickets:
            links.append(Link(type="ticket", label=f"#{w.id} {w.title}".strip(), ref=w.id, url=w.url or None))
        tl = [TimelineEvent(at=r["created_at"], who=r.get("extra", {}).get("triaged_by") or "Request store",
                            what=f"Sent to analyst-agent as {TYPE_NAMES.get(t, t).lower()}" if r.get("extra", {}).get("type_confirmed")
                            else f"Created {r['id']} from {_source(r).lower()}")]
        made_at = _first_ts(r, "tickets_created")
        tl += [TimelineEvent(at=h.get("at"), who="analyst-agent", what=h.get("note") or STATUS_TEXT.get(h.get("status", ""), h.get("status", "")),
                             tickets=tickets if h.get("status") == "tickets_created" and h.get("at") == made_at else [])
               for h in r.get("history", [])]
        status = STATUS_TEXT.get(r["status"], r["status"])
        kind = KIND_FOR.get(r["status"], "idle")
        if r["status"] == "failed" and r.get("error"):
            status = f"Failed: {r['error'][:160]}"
        run = self.run_state()
        activity = [e for e in (run.activity if run else []) if e.request_id == r["id"]][-40:]
        working = bool(run and run.running and run.current == r["id"])
        if working:
            now = next((e for e in reversed(activity) if e.status == "active"), None)
            status, kind = (f"analyst-agent is working on this now: {now.text}" if now else "analyst-agent is working on this now"), "running"
        elif run and r["status"] in ("new", "changes_requested"):
            what = "Sent to analyst-agent; queued for planning" if r["status"] == "new" else "Rework requested; analyst-agent revises the plan"
            status = (f"{what}: she takes it in this run, after the request she is on" if run.running
                      else f"{what}: she takes it in her next run (Run now on analyst-agent's page starts one)")
        desc = r.get("text", "") + reference_line(r.get("reference_app", ""))
        links += reference_links(r.get("reference_app", ""))
        return RequestView(id=r["id"], title=r["title"], type=t, type_label=TYPE_NAMES.get(t, t), source=_source(r),
                           requester=r.get("requester") or "Not given", created_at=r["created_at"], updated_at=r.get("updated_at") or r["created_at"],
                           stage=stage, stage_label=flow[min(stage, len(flow) - 1)], flow=flow, complete=False, closed=r["status"] in ("rejected", "failed"), status=status,
                           kind=kind, desc=desc.strip(), links=links, timeline=tl, tickets=tickets, activity=activity, working_now=working)

    def send_request(self, row: dict, reviewer: str) -> RequestView:
        """A human triaged the request in Agentic Development Platform and sent it to analyst-agent (same id, confirmed type)."""
        extra = {"source_label": row.get("source_label", ""), "source_url": row.get("web_url", ""), "iris_item_id": row.get("iris_item_id") or "",
                 "triaged_by": reviewer, "iris_summary": row.get("summary", ""), "iris_reason": row.get("reason", "")}
        if row.get("attachments"):  # analyst-agent's own notes about the attached files (she read them just before, see digest_attachments)
            extra["attachments"] = row["attachments"]
        try:
            r = self.client.log_ask(row["title"], row.get("text") or row.get("summary", ""), row.get("requester", ""), row.get("requester_email", ""),
                                    row.get("reference_app", ""), id=row["id"], request_type=row["type"], source=row.get("source", "form"),
                                    received_at=row.get("received_at", ""), extra=extra)
        finally:
            self.invalidate()
        return self._request_view(r)

    def digest_attachments(self, files: list[tuple[str, bytes]]) -> list[dict]:
        """analyst-agent reads the attached files (once) and answers with one short note per file."""
        return self.client.digest_attachments(files)

    def attach_images(self, request_id: str, files: list[tuple[str, bytes]], by: str) -> dict:
        """After approval: analyst-agent puts these images on the tickets she created for the request."""
        try:
            return self.client.attach_images(request_id, files, by)
        finally:
            self.invalidate()

    def reference_apps(self) -> dict:
        """Internal apps for the 'Log a request' dropdown (analyst-agent's GET /reference-apps)."""
        return self.cached("reference_apps", self.client.reference_apps)

    def add_context(self, request_id: str, text: str, source: str, reviewer: str) -> None:
        try:
            self.client.add_context(request_id, text, source, reviewer)
        finally:
            self.invalidate()

    # --- agent pages ---
    def run_state(self) -> RunInfo | None:
        run = super().run_state()
        key = (run.running, run.current, len(run.activity), run.activity[-1].status if run.activity else "") if run else None
        if key != getattr(self, "_run_key", None):  # a step finished or the run ended: the requests changed too, so
            self._run_key = key                     # refetch them now instead of showing a stale status for a while
            self._cache.pop("reqs", None)
            self._cache.pop("terms", None)
            self._cache.pop("lessons", None)
        if run and run.current:
            run.current_title = next((r["title"] for r in self._reqs() if r["id"] == run.current), None)
        return run

    def tasks(self, max_slots: int) -> list[Task]:
        run = self.run_state()
        planning = run.current if run and run.running else None
        active = [r for r in self._reqs() if (r["status"] not in TERMINAL and r["status"] != "new") or r["id"] == planning]
        active.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
        active.sort(key=lambda r: r["id"] != planning)  # the request analyst-agent is planning right now comes first
        ap = {a.request_id: a.id for a in self.approvals() if a.kind in ("plan", "question")}
        out = []
        for r in active[:max_slots]:
            steps, at = _steps(r)
            st: Kind = "waiting" if r["status"] in ("awaiting_review", "waiting_stakeholder", "waiting_repro", "not_reproduced") else "running"
            ext = {"waiting_repro": "Waiting for testing-agent to reproduce the bug. analyst-agent resumes when testing-agent reports back.",
                   "not_reproduced": "testing-agent could not reproduce it. A Human decides what happens next."}.get(r["status"])
            if r["id"] == planning:
                st = "running"
            elif st == "running":  # revising or drafting, but not in a run right now: it waits for analyst-agent's next run
                st = "idle"
                ext = "Queued: analyst-agent takes it in her next run. Run now on this page starts one."
            out.append(Task(ref=r["id"], title=f"{r['id']} · {r['title']}", started=(r.get("history") or [{}])[0].get("at") or r["created_at"], status=st,
                            approval_id=ap.get(r["id"]) if st == "waiting" and not ext else None, external=ext, steps=steps, at=at))
        return out

    def past(self) -> list[PastRun]:
        done = [r for r in self._reqs() if r["status"] in TERMINAL]
        done.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
        return [PastRun(id=r["id"], task=f"{r['id']} · {r['title']}", result=PAST_RESULT[r["status"]], result_kind=chip_for(PAST_RESULT[r["status"]]),
                        when=r.get("updated_at"), took_seconds=seconds_between(r["created_at"], r.get("updated_at"))) for r in done]

    def upcoming(self) -> list[NextItem]:
        q = sorted((r for r in self._reqs() if r["status"] == "new"), key=lambda r: r["created_at"])
        return [NextItem(when="Queued", task=f"{r['id']} · {r['title']}", source="Starts on analyst-agent's next run") for r in q]

    def events(self) -> list[LogEntry]:
        out: list[LogEntry] = []
        for r in self._reqs():
            out.append(LogEntry(at=r["created_at"], agent_id=SPEC.id, who=SPEC.name, event=f"New request {r['id']}: {r['title']}", result="Queued", result_kind="waiting", by="Request store"))
            made_at = _first_ts(r, "tickets_created")
            tickets = [work_item(tk) for tk in r.get("tickets", []) if tk.get("id")]
            for h in r.get("history", []):
                res = RESULT_FOR.get(h.get("status", ""), "Done")
                out.append(LogEntry(at=h.get("at") or r["created_at"], agent_id=SPEC.id, who=SPEC.name, result=res, result_kind=chip_for(res), by="Agent",
                                    event=f"{h.get('note') or STATUS_TEXT.get(h.get('status', ''), '')} ({r['id']})",
                                    tickets=tickets if h.get("status") == "tickets_created" and h.get("at") == made_at else []))
        return out

    def run_now(self) -> dict:
        try:
            return self.client.run()
        finally:
            self.invalidate()

    # helpers for KPIs
    def plan_ready_seconds(self) -> list[tuple[str, int]]:
        """(timestamp plan was submitted, seconds from request created to first plan submitted)."""
        out = []
        for r in self._reqs():
            ts = _first_ts(r, "awaiting_review")
            s = seconds_between(r["created_at"], ts)
            if ts and s is not None:
                out.append((ts, s))
        return out
