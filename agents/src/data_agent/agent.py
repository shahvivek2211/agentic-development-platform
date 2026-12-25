"""data-agent's orchestration.

  inbox-agent reads mail / Teams / meetings -> Agentic Development Platform > Triage (a human sends it to data-agent)   or   a person logs a request
    -> POST /requests creates the request record                                  log_request()
    -> investigate (agent loop: READ-ONLY login)                                   planner.py
         needs information -> questions wait in Agentic Development Platform; a human answers them
         findings only     -> the answer is written; nothing changes                ANSWERED
         code bug          -> reported to Agentic Development Platform Triage (a human sends it to analyst-agent)
         script            -> draft the SQL, check it by rules (a query is tried read-only)   drafter.py + checks.py
                              a migration also gets a copy script a person runs (migration.py)
    -> human review: approve | rework (-> back to the loop with the comments) | dismiss
    -> approve(): hands the script over (the review file) and records it. A PERSON runs it.

SAFETY (never relaxed): data-agent has NO write login to any database: the only connections she can open are read-only (connectors.py
refuses anything else). She never executes a script that changes data or structure, not in a sandbox, not in staging, not in
production. Inputs are untrusted and SQL is powerful, so people run the reviewed script themselves.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from data_agent.checks import digest
from data_agent.config import DitaSettings
from data_agent.connectors import DataLogins
from data_agent.drafter import ScriptDrafter
from data_agent.factory import FactoryReporter
from data_agent.migration import plan_lines
from data_agent.models import (
    ACTIONABLE,
    AuditEntry,
    IntakeItem,
    Request,
    RequestStatus,
    now_iso,
)
from data_agent.planner import Planner
from data_agent.prompts import DitaPrompts
from data_agent.store import DitaStore, get_dita_store
from data_agent.tools import Toolbox
from inbox_agent.llm import LLM, get_llm
from inbox_agent.runs import ActivityLog

log = logging.getLogger(__name__)

COPY_SUFFIX = "_copy.py"
WAITING_FOR_HUMAN = (RequestStatus.AWAITING_REVIEW, RequestStatus.AWAITING_RELEASE)


@dataclass
class DitaRunReport:
    investigated: int = 0
    drafted: int = 0
    answered: int = 0
    waiting: int = 0
    bugs: int = 0
    failed: int = 0


def question_rounds(r: Request) -> int:
    return len({q.get("round") or 1 for q in r.stakeholder_qa})


def open_questions(r: Request) -> list[dict]:
    return [q for q in r.stakeholder_qa if not q.get("answered_at") and not q.get("answer")]


def render_script(r: Request) -> str:
    d = r.script_draft
    if not d:
        return ""
    where = f"Source: {d.source_database} · Target: {d.database}" if d.kind == "migration" else f"Database: {d.database}"
    out = [f"## Script: {d.title}", f"Kind: {d.kind} · {where}", "", d.summary, ""]
    if d.errors:
        out += ["### Cannot be approved until fixed", *[f"- {e}" for e in d.errors], ""]
    if d.review_flags:
        out += ["### Look at these first", *[f"- {x}" for x in d.review_flags], ""]
    if d.backup_sql:
        out += ["### Backup (runs first)", "```sql", d.backup_sql, "```", ""]
    out += plan_lines(d)
    out += ["### Script" if d.kind != "migration" else "### Creates the empty target tables (run this first)", "```sql", d.up_sql, "```", ""]
    if d.copy_script:
        out += ["### Copy script (a person runs it; saved next to this file as `" + COPY_SUFFIX + "`)", "Rolls back unless --commit is given.", ""]
    if d.rollback_sql:
        out += ["### Rollback", "```sql", d.rollback_sql, "```", ""]
    if d.verify_sql:
        out += ["### Checks after the change", *[f"```sql\n{v}\n```" for v in d.verify_sql], ""]
    if d.risks:
        out += ["### Risks", *[f"- {x}" for x in d.risks], ""]
    dr = d.dry_run
    if dr:
        out.append("### How it was checked")
        out.append(dr.get("reason") or ("The query runs on the read-only login (sample below)." if dr.get("ok") else f"FAILED: {dr.get('error')}"))
        for st in dr.get("up", []):
            rows = f" ({st['rowcount']} rows)" if st.get("rowcount") not in (None, -1) else ""
            out.append(f"- {'ok' if st.get('ok') else 'FAILED'}: `{st.get('sql', '')[:80]}`{rows}")
        out.append("")
    return "\n".join(out)


def render_request(r: Request) -> str:
    out = [f"# {r.title}", f"{r.id} · {r.status.value} · requested by {r.requester or 'unknown'} via {r.source}", ""]
    if r.outcome:
        out += [f"**Outcome:** {r.outcome}", ""]
    if r.answer:
        out += ["## Answer", r.answer, ""]
    if r.findings.get("summary"):
        out += ["## What data-agent found", str(r.findings["summary"]), *[f"- {x}" for x in r.findings.get("findings", [])], ""]
    if r.assumptions:
        out += ["## Assumptions", *[f"- {a}" for a in r.assumptions], ""]
    out.append(render_script(r))
    if r.error:
        out += ["## Error", r.error]
    return "\n".join(x for x in out if x is not None).strip() + "\n"


class DataAgent:
    def __init__(self, s: DitaSettings, store: DitaStore | None = None, llm: LLM | None = None, logins: DataLogins | None = None,
                 reporter: FactoryReporter | None = None):
        self.s = s
        self.store = store or get_dita_store(s)
        self._llm = llm
        self.logins = logins or DataLogins(s)
        self._reporter = reporter
        self.prompts = DitaPrompts(s.dita_prompts_dir)
        self.activity = ActivityLog()
        self.on_progress: Callable[[str | None], None] | None = None

    # ------------------------------------------------------------------ plumbing
    @property
    def llm(self) -> LLM:
        if self._llm is None:
            self._llm = get_llm(self.s)
        return self._llm

    @property
    def reporter(self) -> FactoryReporter:
        if self._reporter is None:
            self._reporter = FactoryReporter(self.s)
        return self._reporter

    def render(self, r: Request) -> str:
        return render_request(r)

    def _get(self, request_id: str, *allowed: RequestStatus) -> Request:
        r = self.store.get_request(request_id)
        if not r:
            raise KeyError(request_id)
        if allowed and r.status not in allowed:
            raise ValueError(f"{request_id} is {r.status.value}; this needs: {', '.join(a.value for a in allowed)}.")
        return r

    # ------------------------------------------------------------------ intake
    def log_request(self, title: str, text: str, requester: str = "", requester_email: str = "", *, request_id: str = "",
                    request_type: str = "", database: str = "", source: str = "", extra: dict | None = None, received_at: str = "",
                    source_database: str = "") -> Request:
        if request_id and self.store.get_request(request_id):
            raise ValueError(f"{request_id} already exists in data-agent's store.")
        item = IntakeItem(source=source or "form", title=title.strip(), text=text.strip(), requester=requester, requester_email=requester_email,
                          extra=extra or {}, request_type=request_type, database=database, source_database=source_database, id=request_id)
        if received_at:
            item.received_at = received_at
        r = Request.from_intake(item)
        r.set_status(RequestStatus.NEW, f"received from {item.source}")
        self.store.add_request(r)
        return r

    def add_context(self, request_id: str, text: str, source: str = "", by: str = "") -> Request:
        """Agentic Development Platform merged another request into this one."""
        r = self._get(request_id)
        r.text += f"\n\n--- Added by {by or 'a human'}{' from ' + source if source else ''} ---\n{text}"
        r.history.append({"at": now_iso(), "status": r.status.value, "note": "More context was merged into this request"})
        self.store.update_request(r)
        return r

    # ------------------------------------------------------------------ the run (never changes a database)
    def run_once(self) -> DitaRunReport:
        report = DitaRunReport()
        for r in self.store.list_requests(ACTIONABLE)[: self.s.dita_max_items_per_run]:
            if self.on_progress:
                self.on_progress(f"{r.id}: {r.title[:60]}")
            try:
                self.process(r, report)
            except Exception as e:  # noqa: BLE001 - one bad request must not stop the others
                log.exception("[%s] failed", r.id)
                self.activity.close_open(r.id, f"Stopped: {e}")
                r.error = str(e)[:500]
                r.set_status(RequestStatus.FAILED, r.error)
                self.store.update_request(r)
                report.failed += 1
        if self.on_progress:
            self.on_progress(None)
        return report

    def process(self, r: Request, report: DitaRunReport | None = None) -> Request:
        report = report or DitaRunReport()
        act = self.activity
        act.note(r.id, "start", f"Started investigating {r.id}" if not r.comments else f"Revising {r.id} after review comments", r.title[:120])
        rounds_left = max(0, self.s.dita_question_rounds - question_rounds(r))
        planner = Planner(self.llm, self.prompts, Toolbox(self.s, self.logins), self.s.dita_max_loop_steps, act,
                          self.s.dita_max_questions, rounds_left)
        result = planner.build(r)
        r.trace = result.trace
        report.investigated += 1
        if result.outcome == "ask":
            n = question_rounds(r) + 1
            r.stakeholder_qa += [{"question": q["question"], "assumption": q.get("assumption", ""), "answer": "", "round": n,
                                  "asked_at": now_iso(), "answered_at": ""} for q in result.questions]
            r.assumptions = list(dict.fromkeys([*r.assumptions, *result.assumed]))
            r.set_status(RequestStatus.WAITING_STAKEHOLDER, f"{len(result.questions)} question(s) asked together")
            act.note(r.id, "ask", f"Asked {len(result.questions)} question{'s' if len(result.questions) != 1 else ''} at once")
            report.waiting += 1
        elif result.outcome == "failed":
            r.error = result.error
            r.set_status(RequestStatus.FAILED, result.error)
            act.note(r.id, "error", "Investigation failed", result.error[:200], status="error")
            report.failed += 1
        else:
            r.findings = result.findings
            r.assumptions = list(dict.fromkeys([*r.assumptions, *[str(a) for a in result.findings.get("assumptions", [])]]))
            outcome = result.findings["outcome"]
            if outcome == "findings":
                r.answer = str(result.findings.get("answer") or result.findings.get("summary") or "")
                r.outcome = "Answered. Nothing was changed."
                r.set_status(RequestStatus.ANSWERED, "findings only")
                act.note(r.id, "done", "Answer ready")
                report.answered += 1
            elif outcome == "code_bug":
                self._report_bug(r)
                report.bugs += 1
            else:
                self._draft(r)
                report.drafted += 1
        self.store.update_request(r)
        self._write_file(r)
        return r

    def _report_bug(self, r: Request) -> None:
        if self.s.dry_run or not self.s.dita_report_bugs_to_factory:
            r.outcome = "Code bug found. Not reported to Agentic Development Platform (reporting is switched off or DRY_RUN is on)."
            r.set_status(RequestStatus.BUG_REPORTED, r.outcome)
            return
        try:
            res = self.reporter.report(r)
        except RuntimeError as e:
            r.error = str(e)
            r.set_status(RequestStatus.FAILED, f"Could not report the bug: {e}")
            self.activity.note(r.id, "error", "Could not report the code bug to Agentic Development Platform", str(e)[:200], status="error")
            return
        r.outcome = f"Code bug reported to Agentic Development Platform Triage as {res.get('id', '?')}. A human sends it to analyst-agent."
        r.set_status(RequestStatus.BUG_REPORTED, r.outcome)
        self.activity.note(r.id, "done", "Reported the code bug to Triage", res.get("id", ""))

    def _draft(self, r: Request) -> None:
        drafter = ScriptDrafter(self.llm, self.prompts, self.s, Toolbox(self.s, self.logins), self.logins, self.activity)
        d = drafter.draft(r)
        r.script = d.to_dict()
        note = "script drafted" + (f" with {len(d.errors)} error(s) that block approval" if d.errors else "")
        r.set_status(RequestStatus.AWAITING_REVIEW, note)
        self.activity.note(r.id, "done", "Script ready for your review" if not d.errors else "Script drafted, but it has problems you must see",
                           "; ".join(d.errors)[:200] if d.errors else "")

    def _write_file(self, r: Request) -> None:
        if self.s.dry_run:
            return
        try:
            self.s.dita_scripts_dir.mkdir(parents=True, exist_ok=True)
            (self.s.dita_scripts_dir / f"{r.id}.md").write_text(render_request(r), encoding="utf-8")
            d = r.script_draft
            if d and d.copy_script:
                (self.s.dita_scripts_dir / f"{r.id}{COPY_SUFFIX}").write_text(d.copy_script, encoding="utf-8")
        except OSError as e:
            log.warning("could not write the review file for %s: %s", r.id, e)

    # ------------------------------------------------------------------ human decisions
    def approve(self, request_id: str, approver: str = "") -> Request:
        """A human approves the reviewed script. This only HANDS IT OVER and records the decision: data-agent changes nothing, because
        she has no write login to any database. A person runs the script (and, for a migration, the copy script)."""
        r = self._get(request_id, *WAITING_FOR_HUMAN)
        d = r.script_draft
        if not d:
            raise ValueError(f"{request_id} has no script to approve.")
        if d.errors:
            raise ValueError("This script cannot be approved yet: " + "; ".join(d.errors) + " Use Rework so data-agent fixes it.")
        by = approver or "a human"
        if d.kind == "query":
            r.outcome = "Query approved. data-agent ran nothing: copy it from the review and run it where you need it."
        else:
            r.outcome = (f"Approved by {by}. data-agent runs nothing (she only has read-only access): a person runs the script, with its backup "
                         f"and rollback, on {d.database}"
                         + (f", then the copy script that moves the rows from {d.source_database}." if d.kind == "migration" else "."))
        r.set_status(RequestStatus.DONE, f"approved by {by}; handed over, not run")
        self.store.add_audit(AuditEntry(r.id, d.database, "handover", by, True, digest(d.up_sql), [], "approved and handed over"))
        r.script = d.to_dict()
        self.store.update_request(r)
        self._write_file(r)
        self.activity.note(r.id, "done", r.outcome[:120])
        return r

    def request_changes(self, request_id: str, comments: str, reviewer: str = "") -> Request:
        r = self._get(request_id, *WAITING_FOR_HUMAN)
        text = comments.strip()
        if not text:
            raise ValueError("Say what data-agent should change.")
        r.revision += 1
        r.comments.append({"revision": r.revision, "text": text, "by": reviewer, "at": now_iso()})
        r.set_status(RequestStatus.CHANGES_REQUESTED, f"rework requested by {reviewer or 'a human'}")
        self.store.update_request(r)
        return r

    def reject(self, request_id: str, reason: str = "", by: str = "") -> Request:
        r = self._get(request_id)
        if r.status in (RequestStatus.DONE, RequestStatus.REJECTED):
            raise ValueError(f"{request_id} is already {r.status.value}.")
        r.outcome = f"Dismissed by {by or 'a human'}" + (f": {reason}" if reason else "")
        r.set_status(RequestStatus.REJECTED, r.outcome)
        self.store.update_request(r)
        return r

    def record_answer(self, request_id: str, answer: str = "", answers: list[str | None] | None = None, by: str = "") -> Request:
        r = self._get(request_id, RequestStatus.WAITING_STAKEHOLDER)
        open_q = open_questions(r)
        if not open_q:
            raise ValueError("There is no open question.")
        given = answers if answers is not None else [answer]
        given = [(g or "").strip() for g in given] + [""] * (len(open_q) - len(given))
        used_assumption = 0
        for q, a in zip(open_q, given, strict=False):
            if not a and not q.get("assumption"):
                raise ValueError(f"Answer this question, data-agent has no assumption for it: {q['question']}")
            q["answer"], q["answered_at"] = a, now_iso()
            used_assumption += 0 if a else 1
        n = len(open_q)
        note = f"{n - used_assumption} of {n} answered by {by or 'a human'}"
        r.set_status(RequestStatus.NEW, note + (f"; {used_assumption} left to data-agent's assumption" if used_assumption else ""))
        self.store.update_request(r)
        return r

    def retry(self, request_id: str) -> Request:
        r = self._get(request_id, RequestStatus.FAILED)
        r.error = ""
        r.set_status(RequestStatus.NEW, "retry")
        self.store.update_request(r)
        return r
