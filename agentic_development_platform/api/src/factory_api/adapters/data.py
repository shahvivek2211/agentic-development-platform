"""data-agent (data engineer agent): SQL queries, functions, indexes, schema changes, data fixes and migrations.

What shows up here, in plain words:
  * a "Script review" approval: the SQL, its rollback, the backup (data fixes), how it was checked (nothing is executed), what data-agent is
    unsure about; for a migration also the copy plan and the copy script a person runs;
  * "Agent questions": data-agent asks everything at once; a Human answers in Agentic Development Platform;
  * the request itself (same id as in Triage), with data-agent's steps and the outcome.

data-agent changes NOTHING: she has read-only access to the databases and no apply switch exists. Approving here hands the reviewed
script over and records it; a person runs it. Agentic Development Platform never sees connection strings.
"""

from __future__ import annotations

from typing import Any

from factory_api.adapters.analyst import FLOWS, TYPE_NAMES
from factory_api.adapters.base import ROLE_NAMES, Adapter, AgentSpec, chip_for, seconds_between
from factory_api.clients.base import DitaClient
from factory_api.schemas.views import (
    KV,
    ApprovalDetail,
    DataDatabase,
    DataDatabasesView,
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
    TimelineEvent,
)

SPEC = AgentSpec(id="data", name="data-agent", kind="Agent · data engineer", roles=["de"])

KIND_NAMES = {"query": "Query", "function": "Function", "index": "Index", "schema": "Schema change", "data_fix": "Data fix",
              "pipeline": "Pipeline change", "migration": "Migration"}
TERMINAL = {"done", "answered", "rejected", "failed", "bug_reported"}
DISMISS_TEXT = "data-agent closes the request. Nothing is changed in any database. Use it when the request is no longer relevant."
STATUS_TEXT = {
    "new": "Sent to data-agent; queued for investigation",
    "changes_requested": "data-agent is revising the script with the review comments",
    "waiting_stakeholder": "data-agent has a question for you (Approvals)",
    "awaiting_review": "Script waiting for Human review",
    "awaiting_release": "Waiting for a Human to review the script (older request)",
    "answered": "Answered on this page; nothing was changed",
    "done": "Done",
    "bug_reported": "A code bug was reported to Triage; a Human decides whether to send it to analyst-agent",
    "rejected": "Dismissed by a Human; nothing was changed",
    "failed": "Failed",
}
KIND_FOR: dict[str, Kind] = {
    "new": "idle", "changes_requested": "running", "waiting_stakeholder": "waiting", "awaiting_review": "waiting",
    "awaiting_release": "waiting", "answered": "done", "done": "done", "bug_reported": "done", "rejected": "idle", "failed": "error",
}
RESULT_FOR = {"awaiting_review": "Waiting", "awaiting_release": "Waiting", "waiting_stakeholder": "Waiting", "new": "Queued",
              "changes_requested": "Running", "failed": "Failed"}
PAST_RESULT = {"done": "Done", "answered": "Answered", "bug_reported": "Bug reported", "rejected": "Dismissed", "failed": "Failed"}
SOURCES = {"outlook": "Email (Outlook)", "hubspot": "Email (HubSpot)", "teams_channel": "Teams channel", "teams_chat": "Teams chat",
           "meeting": "Teams meeting transcript", "excel": "Excel intake sheet", "form": "Logged in Agentic Development Platform",
           "reference": "Reference ask, form", "dita": "Reported by data-agent"}
MAX_ROWS_SHOWN = 5


def _source(r: dict) -> str:
    return (r.get("extra") or {}).get("source_label") or SOURCES.get(r["source"], r["source"])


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


def kind_name(kind: str) -> str:
    return KIND_NAMES.get(kind, "Script")


def stage_of(r: dict) -> int:
    flow = FLOWS["data"]  # Intake, Triage, Investigate, Human review, Apply (= hand over), Update requester
    st = r["status"]
    if st in ("new", "changes_requested", "waiting_stakeholder", "answered", "bug_reported"):
        return flow.index("Investigate")
    if st in ("awaiting_review", "rejected", "failed"):
        return flow.index("Human review")
    return flow.index("Apply")  # awaiting_release, done


def _steps(r: dict) -> tuple[list[Step], int]:
    steps = [Step(name="Create request record", detail="Request store"),
             Step(name="Investigate", detail="Agent loop with read-only logins: schemas, queries, plans"),
             Step(name="Draft the script", detail="SQL, rollback, backup for data fixes"),
             Step(name="Check", detail="Plain-code checks; nothing is executed (a query is tried read-only)"),
             Step(name="Review the script", detail="Human, before anything changes"),
             Step(name="Hand over", detail="After approval a person runs the script; data-agent runs nothing")]
    at = {"new": 1, "changes_requested": 1, "waiting_stakeholder": 1, "awaiting_review": 4, "awaiting_release": 5}.get(r["status"], 1)
    return steps, at


def _rows_text(columns: list[str], rows: list[list[Any]]) -> str:
    lines = [" | ".join(str(c) for c in columns)] if columns else []
    for row in rows[:MAX_ROWS_SHOWN]:
        lines.append(" | ".join("" if v is None else str(v) for v in row))
    if len(rows) > MAX_ROWS_SHOWN:
        lines.append(f"... and {len(rows) - MAX_ROWS_SHOWN} more row(s)")
    return "\n".join(lines)


def _code(heading: str, sql: str) -> Section:
    return Section(heading=heading, kind="code", text=(sql or "").strip())


def dry_run_section(d: dict) -> Section:
    """How the script was checked, in plain words. data-agent executes nothing that changes anything; only a query is tried, read-only."""
    dr = d.get("dry_run") or {}
    head = "How it was checked (nothing was executed)"
    if not dr:
        return Section(heading=head, kind="text", text="data-agent runs nothing: the script was checked by rules only.")
    if not dr.get("ran"):
        return Section(heading=head, kind="text", text=dr.get("reason") or "data-agent runs nothing: the script was checked by rules only.")
    up = dr.get("up") or []
    kv = [KV(k="Result", v="The query runs on the read-only login." if dr.get("ok") else f"Failed: {dr.get('error') or 'see below'}"),
          KV(k="Statements tried", v=str(len(up)))]
    return Section(heading="The query was tried on the read-only login", kind="kv", kv=kv)


def migration_sections(d: dict) -> list[Section]:
    """The copy plan of a migration: what goes where, how many rows, and how the copy script checks them."""
    m = d.get("migration") or {}
    if not m.get("tables"):
        return []
    counts = m.get("source_counts") or {}
    items = []
    for t in m["tables"]:
        n = counts.get(t.get("source"))
        verify = "row count only" if t.get("verify") == "count" else "row count and checksum"
        items.append(f"{t.get('source')} -> {t.get('target')}: {n:,} rows, " if isinstance(n, int) else f"{t.get('source')} -> {t.get('target')}: ")
        items[-1] += f"{len(t.get('columns') or [])} columns, {verify}"
    out = [Section(heading=f"Copy plan: {d.get('source_database') or '?'} -> {d.get('database') or '?'} (a person runs the copy script; the model never sees the rows)",
                   kind="list", items=items)]
    types = [f"{t.get('source')}.{c.get('source')}: {c.get('source_type') or '?'} -> {c.get('target_type') or '?'}"
             for t in m["tables"] for c in (t.get("columns") or []) if c.get("source_type") or c.get("target_type")]
    if types:
        out.append(Section(heading="Type mapping (check these)", kind="code", text="\n".join(types[:120])))
    return out


def _copy_lines(copies: list[dict]) -> list[str]:
    return [f"{'OK' if c.get('ok') else 'FAILED'}: {c.get('source')} -> {c.get('target')}: {int(c.get('rows') or 0):,} rows, "
            f"{c.get('checksum') or 'not verified'}" + (f" ({c['error']})" if c.get("error") else "") for c in copies]


def _result_sections(d: dict) -> list[Section]:
    """What a query returned on the read-only login (already masked by data-agent)."""
    dr = d.get("dry_run") or {}
    out: list[Section] = []
    if d.get("kind") == "query":
        for x in dr.get("up") or []:
            if x.get("rows"):
                out.append(Section(heading="Sample result from the read-only login (personal columns masked)", kind="code",
                                   text=_rows_text(x.get("columns") or [], x["rows"])))
    for v in dr.get("verify") or []:
        text = v.get("error") or _rows_text(v.get("columns") or [], v.get("rows") or [])
        out.append(Section(heading=f"Check to run afterwards: {' '.join(str(v.get('sql', '')).split())[:90]}", kind="code",
                           text=text or "(no rows)"))
    return out


def script_sections(r: dict, d: dict) -> list[Section]:
    f = r.get("findings") or {}
    out: list[Section] = []
    if f.get("summary") or f.get("findings"):
        out.append(Section(heading="What data-agent found", kind="list" if f.get("findings") else "text", text=str(f.get("summary") or ""),
                           items=[str(x) for x in f.get("findings") or []]))
    out.append(Section(heading=f"{kind_name(d.get('kind', ''))}: {d.get('title') or r['title']}", kind="text", text=d.get("summary") or ""))
    if d.get("errors"):
        out.append(Section(heading="data-agent cannot propose this yet: fix these first (use Rework)", kind="list", items=list(d["errors"])))
    if d.get("review_flags"):
        out.append(Section(heading="data-agent flags for your review", kind="list", items=list(d["review_flags"])))
    if d.get("backup_sql"):
        out.append(_code("Backup (runs first, in the same transaction as the change)", d["backup_sql"]))
    if d.get("kind") == "migration":
        out += migration_sections(d)
    out.append(_code("The query" if d.get("kind") == "query" else
                     "Creates the empty target tables (SQL, run this first)" if d.get("kind") == "migration" else "The change (SQL)", d.get("up_sql", "")))
    if d.get("copy_script"):
        out.append(_code("Copy script (Python; a person runs it. It rolls back unless --commit is given)", d["copy_script"]))
    if d.get("rollback_sql"):
        out.append(_code("Rollback (undoes the change)", d["rollback_sql"]))
    if d.get("verify_sql"):
        out.append(_code("Checks to run afterwards", ";\n\n".join(s.strip().rstrip(";") for s in d["verify_sql"]) + ";"))
    out.append(dry_run_section(d))
    out += _result_sections(d)
    if d.get("risks"):
        out.append(Section(heading="Risks", kind="list", items=list(d["risks"])))
    if d.get("assumptions") or r.get("assumptions"):
        out.append(Section(heading="Assumptions data-agent made (check these; correct them with Rework)", kind="list",
                           items=list(dict.fromkeys([*(d.get("assumptions") or []), *(r.get("assumptions") or [])]))))
    return out


class DataAgentAdapter(Adapter):
    spec = SPEC

    def __init__(self, client: DitaClient) -> None:
        super().__init__()
        self.client = client

    # --- raw ---
    def _reqs(self) -> list[dict]:
        return self.cached("reqs", self.client.list_requests)

    def healthy(self) -> bool:
        return self.client.health()

    def _info(self) -> dict:
        """data-agent's databases and whether applying is on. Empty when she cannot be asked."""
        try:
            return self.cached("databases", self.client.databases, ttl=15.0)
        except Exception:  # noqa: BLE001 - only used to word the buttons; never break an approval page for it
            return {}

    def databases(self) -> DataDatabasesView:
        """For the 'Send to data-agent' form (GET /api/data/databases)."""
        raw = self.cached("databases_view", self.client.databases, ttl=15.0)
        dbs = [DataDatabase(name=x["name"], kind=x.get("kind", ""), description=x.get("description", ""), read=bool(x.get("read")),
                            sandbox=bool(x.get("sandbox")), staging=bool(x.get("staging")), production=bool(x.get("production")))
               for x in raw.get("databases", [])]
        note = "" if dbs else "No database is set up for data-agent yet. Set DITA_DATABASES and DITA_DB_<NAME>_READ_URL in agents/.env (see agents/docs/data-agent.md)."
        return DataDatabasesView(databases=dbs, apply_enabled=bool(raw.get("apply_enabled")), require_staging=bool(raw.get("require_staging", True)),
                                 available=True, note=note)

    # --- approvals ---
    def approvals(self) -> list[ApprovalDetail]:
        out: list[ApprovalDetail] = []
        for r in self._reqs():
            if r["status"] in ("awaiting_review", "awaiting_release") and r.get("script"):
                out.append(self._script_approval(r))  # "awaiting_release" is legacy: treated like any script waiting for review
            elif r["status"] == "waiting_stakeholder":
                a = self._question_approval(r)
                if a:
                    out.append(a)
        return out

    def _base(self, **kw: Any) -> dict:
        return {"agent_id": SPEC.id, "agent_name": SPEC.name, "initial": SPEC.initial, "role": "de", "role_label": ROLE_NAMES["de"], **kw}

    def _approve_words(self, d: dict) -> tuple[str, str]:
        """(button label, what happens on approve). data-agent runs nothing, so approving always hands the script over."""
        db = d.get("database", "the database")
        if d.get("kind") == "query":
            return ("Approve query", "The query is marked as delivered. data-agent runs nothing: copy it from this page and run it where you need it.")
        extra = f", then the copy script that moves the rows from {d.get('source_database') or 'the source'}" if d.get("kind") == "migration" else ""
        return ("Approve and hand over",
                f"data-agent changes nothing: she only has read-only access. Approving marks the script as reviewed and hands it over; a person runs it "
                f"(with its backup and rollback) on {db}{extra}, on a test copy first.")

    def _script_approval(self, r: dict) -> ApprovalDetail:
        d = r["script"]
        label = kind_name(d.get("kind", ""))
        sections = script_sections(r, d)
        sections.append(Section(heading="Request", kind="kv", kv=[
            KV(k="Request", v=f"{r['id']} · {r['title']}"), KV(k="From", v=r.get("requester") or "Not given"),
            KV(k="Came in through", v=_source(r)), KV(k="Database", v=(f"{d.get('source_database') or '?'} -> {d.get('database') or '?'}" if d.get("kind") == "migration"
                                else d.get("database") or "Not given")), KV(k="Revision", v=str(r.get("revision", 0)))]))
        if d.get("kind") != "query":
            sections.append(Section(heading="Before you approve", kind="text", text=(
                "Requests are untrusted input and SQL is powerful. Read the change and the rollback, and check they match what was asked for. "
                "data-agent never changes permissions, never truncates and never drops a database, schema, user or role.\n\n"
                "data-agent executed nothing, so nobody has seen this script run: try it on a test copy before production.")))
        approve_label, on_approve = self._approve_words(d)
        errors = list(d.get("errors") or [])
        blocked = ("This script has errors, so it cannot be approved. Use Rework so data-agent fixes it: " + "; ".join(errors)) if errors else ""
        at = _last_ts(r, r["status"]) or r.get("updated_at")
        return ApprovalDetail(**self._base(
            id=f"data:script:{r['id']}", kind="script", type_label=f"Script review · {label}",
            title=f"Review {label.lower()} script for {r['id']}",
            detail=d.get("title") or r["title"], request_id=r["id"], requested_at=at,
            gate="script review, never relaxed",
            approve_label=approve_label, send_back_label="Rework", on_approve=on_approve,
            on_reject="data-agent revises the script with your comment.",
            can_dismiss=True, dismiss_label="Dismiss request", on_dismiss=DISMISS_TEXT, blocked=blocked,
            note_label="Comment for data-agent (read when you ask for rework)", note_placeholder="Required for rework; optional reason when dismissing",
            sections=sections))

    def _question_approval(self, r: dict) -> ApprovalDetail | None:
        qs = [q for q in r.get("stakeholder_qa", []) if not q.get("answered_at") and not q.get("answer")]
        if not qs:
            return None
        n = len(qs)
        what = "a question" if n == 1 else f"{n} questions"
        blank_ok = all(q.get("assumption") for q in qs)
        assumed = list(r.get("assumptions") or [])
        sections = [Section(heading=f"data-agent's {'question' if n == 1 else f'{n} questions, asked together'}", kind="list",
                            items=[f"{i}. {q['question']}" + (f" (if blank: {q['assumption']})" if q.get("assumption") else "") for i, q in enumerate(qs, 1)])]
        if assumed:
            sections.append(Section(heading="Not asked: data-agent will assume these (correct them later through Rework)", kind="list", items=assumed))
        sections.append(Section(heading="Context", kind="kv", kv=[
            KV(k="Request", v=f"{r['id']} · {r['title']}"), KV(k="Who sees your answers", v="Only data-agent. Nothing is sent to the requester.")]))
        return ApprovalDetail(**self._base(
            id=f"data:question:{r['id']}", kind="question", type_label="Agent question" if n == 1 else "Agent questions",
            title=f"data-agent has {what} on {r['id']}", detail=qs[0].get("question", "")[:120] + (f" (+{n - 1} more)" if n > 1 else ""),
            request_id=r["id"], requested_at=_last_ts(r, "waiting_stakeholder") or r.get("updated_at"),
            gate="agent question", approve_label="Send answers" if n > 1 else "Send answer",
            on_approve="data-agent continues with your answers" + ("; for a blank answer she uses the assumption shown" if blank_ok else "")
                       + ". She does not ask again on this request: anything still open she assumes and lists for the reviewer.",
            on_reject="", needs_answer=True, can_send_back=False, can_dismiss=True, dismiss_label="Dismiss request", on_dismiss=DISMISS_TEXT,
            note_label="Your answer for data-agent", note_placeholder="Optional reason when dismissing",
            questions=[QuestionView(question=q["question"], assumption=q.get("assumption", "")) for q in qs], sections=sections))

    def decide(self, approval: ApprovalDetail, body: DecisionBody, reviewer: str) -> tuple[str, float | None]:
        ref = approval.id.split(":", 2)[2]
        try:
            if body.decision == "dismiss":
                self.client.reject(ref, body.note, reviewer)
                return "dismissed", None
            if approval.kind == "question":
                self.client.answer(ref, "", body.answers or [], reviewer)
                return "answered", None
            if body.decision == "approve":
                self.client.approve(ref, reviewer)  # the only call that can change a database, and data-agent refuses a script with errors
                return "approved", None
            self.client.request_changes(ref, body.note, reviewer)
            return "sent_back", None
        finally:
            self.invalidate()

    # --- requests ---
    def requests(self) -> list[RequestView]:
        self.run_state()  # first: if a run step just ended it drops the cached requests, so this answer is fresh
        return sorted((self._request_view(r) for r in self._reqs()), key=lambda v: v.updated_at, reverse=True)

    def _desc(self, r: dict) -> str:
        parts = [r.get("text", "")]
        if r.get("answer"):
            parts.append("data-agent's answer:\n" + r["answer"])
        f = r.get("findings") or {}
        if f.get("summary") and not r.get("answer"):
            parts.append("What data-agent found:\n" + str(f["summary"]) + "".join(f"\n- {x}" for x in f.get("findings") or []))
        if r.get("outcome"):
            parts.append("Outcome: " + r["outcome"])
        return "\n\n".join(p for p in parts if p).strip()

    def _request_view(self, r: dict) -> RequestView:
        flow = FLOWS["data"]
        stage = stage_of(r)
        d = r.get("script") or {}
        hint = d.get("kind") or r.get("request_type") or ""
        type_label = TYPE_NAMES["data"] + (f" · {kind_name(hint).lower()}" if hint in KIND_NAMES else "")
        links: list[Link] = [Link(type="approval", label=a.title, ref=a.id) for a in self.approvals() if a.request_id == r["id"]]
        links.append(Link(type="agent", label="data-agent · request owner", ref=SPEC.id))
        tl = [TimelineEvent(at=r["created_at"], who=(r.get("extra") or {}).get("triaged_by") or "Request store",
                            what=f"Sent to data-agent ({r['database']})" if (r.get("extra") or {}).get("triaged_by") and r.get("database")
                            else "Sent to data-agent" if (r.get("extra") or {}).get("triaged_by") else f"Created {r['id']} from {_source(r).lower()}")]
        tl += [TimelineEvent(at=h.get("at"), who="data-agent", what=h.get("note") or STATUS_TEXT.get(h.get("status", ""), h.get("status", "")))
               for h in r.get("history", [])]
        status = STATUS_TEXT.get(r["status"], r["status"])
        if r["status"] == "done" and r.get("outcome"):
            status = r["outcome"]
        kind = KIND_FOR.get(r["status"], "idle")
        if r["status"] == "failed" and r.get("error"):
            status = f"Failed: {r['error'][:160]}"
        run = self.run_state()
        activity = [e for e in (run.activity if run else []) if e.request_id == r["id"]][-40:]
        working = bool(run and run.running and run.current == r["id"])
        if working:
            now = next((e for e in reversed(activity) if e.status == "active"), None)
            status, kind = (f"data-agent is working on this now: {now.text}" if now else "data-agent is working on this now"), "running"
        elif run and r["status"] in ("new", "changes_requested"):
            what = "Sent to data-agent; queued" if r["status"] == "new" else "Rework requested; data-agent revises the script"
            status = (f"{what}: she takes it in this run, after the request she is on" if run.running
                      else f"{what}: she takes it in her next run (Run now on data-agent's page starts one)")
        return RequestView(id=r["id"], title=r["title"], type="data", type_label=type_label, source=_source(r),
                           requester=r.get("requester") or "Not given", created_at=r["created_at"], updated_at=r.get("updated_at") or r["created_at"],
                           stage=stage, stage_label=flow[min(stage, len(flow) - 1)], flow=flow, complete=False,
                           closed=r["status"] in ("rejected", "failed"), status=status, kind=kind, desc=self._desc(r), links=links,
                           timeline=tl, activity=activity, working_now=working)

    def send_request(self, row: dict, reviewer: str) -> RequestView:
        """A human triaged the request in Agentic Development Platform and sent it to data-agent (same id)."""
        extra = {"source_label": row.get("source_label", ""), "source_url": row.get("web_url", ""), "iris_item_id": row.get("iris_item_id") or "",
                 "triaged_by": reviewer, "iris_summary": row.get("summary", ""), "iris_reason": row.get("reason", "")}
        try:
            r = self.client.log_ask(row["title"], row.get("text") or row.get("summary", ""), row.get("requester", ""), row.get("requester_email", ""),
                                    id=row["id"], request_type=row.get("script_kind") or "", database=row.get("database") or "",
                                    source_database=row.get("source_database") or "",
                                    source=row.get("source", "form"), received_at=row.get("received_at", ""), extra=extra)
        finally:
            self.invalidate()
        return self._request_view(r)

    def add_context(self, request_id: str, text: str, source: str, reviewer: str) -> None:
        try:
            self.client.add_context(request_id, text, source, reviewer)
        finally:
            self.invalidate()

    # --- agent pages ---
    def run_state(self) -> RunInfo | None:
        run = super().run_state()
        key = (run.running, run.current, len(run.activity), run.activity[-1].status if run.activity else "") if run else None
        if key != getattr(self, "_run_key", None):  # a step finished or the run ended: refetch the requests now
            self._run_key = key
            self._cache.pop("reqs", None)
        if run and run.current:
            run.current_title = next((r["title"] for r in self._reqs() if r["id"] == run.current), None)
        return run

    def tasks(self, max_slots: int) -> list[Task]:
        run = self.run_state()
        working = run.current if run and run.running else None
        active = [r for r in self._reqs() if (r["status"] not in TERMINAL and r["status"] != "new") or r["id"] == working]
        active.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
        active.sort(key=lambda r: r["id"] != working)
        ap = {a.request_id: a.id for a in self.approvals()}
        out = []
        for r in active[:max_slots]:
            steps, at = _steps(r)
            st: Kind = "waiting" if r["status"] in ("awaiting_review", "awaiting_release", "waiting_stakeholder") else "running"
            ext = None
            if r["id"] == working:
                st = "running"
            elif st == "running":
                st, ext = "idle", "Queued: data-agent takes it in her next run. Run now on this page starts one."
            out.append(Task(ref=r["id"], title=f"{r['id']} · {r['title']}", started=(r.get("history") or [{}])[0].get("at") or r["created_at"],
                            status=st, approval_id=ap.get(r["id"]) if st == "waiting" else None, external=ext, steps=steps, at=at))
        return out

    def past(self) -> list[PastRun]:
        done = [r for r in self._reqs() if r["status"] in TERMINAL]
        done.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
        return [PastRun(id=r["id"], task=f"{r['id']} · {r['title']}", result=PAST_RESULT[r["status"]], result_kind=chip_for(PAST_RESULT[r["status"]]),
                        when=r.get("updated_at"), took_seconds=seconds_between(r["created_at"], r.get("updated_at"))) for r in done]

    def upcoming(self) -> list[NextItem]:
        q = sorted((r for r in self._reqs() if r["status"] == "new"), key=lambda r: r["created_at"])
        return [NextItem(when="Queued", task=f"{r['id']} · {r['title']}", source="Starts on data-agent's next run") for r in q]

    def events(self) -> list[LogEntry]:
        out: list[LogEntry] = []
        for r in self._reqs():
            out.append(LogEntry(at=r["created_at"], agent_id=SPEC.id, who=SPEC.name, event=f"New request {r['id']}: {r['title']}",
                                result="Queued", result_kind="waiting", by="Request store"))
            for h in r.get("history", []):
                res = RESULT_FOR.get(h.get("status", ""), "Done")
                out.append(LogEntry(at=h.get("at") or r["created_at"], agent_id=SPEC.id, who=SPEC.name, result=res, result_kind=chip_for(res), by="Agent",
                                    event=f"{h.get('note') or STATUS_TEXT.get(h.get('status', ''), '')} ({r['id']})"))
        return out

    def run_now(self) -> dict:
        try:
            return self.client.run()
        finally:
            self.invalidate()

    # helper for KPIs
    def script_ready_seconds(self) -> list[tuple[str, int]]:
        """(timestamp the script was first ready for review, seconds from the request record being created to then)."""
        out = []
        for r in self._reqs():
            ts = _first_ts(r, "awaiting_review")
            s = seconds_between(r["created_at"], ts)
            if ts and s is not None:
                out.append((ts, s))
        return out
