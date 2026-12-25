"""analyst-agent's orchestration.

  inbox-agent reads email / Teams / meetings / Excel -> Agentic Development Platform > Triage (a human confirms the type)
    -> "Send to analyst-agent": POST /requests creates the request record here           log_request()
    -> build the plan                   (agent loop, read-only tools)          planner.py
         needs information -> question waits in Agentic Development Platform; a human answers it there
         bug             -> testing-agent reproduces -> reproduced -> draft
         feature/change  -> draft the plan and tickets (LLM call)              drafter.py
    -> human review: approve | request changes (-> back to build the plan)
    -> create tickets (duplicate check, create or link)  ONLY in approve()     workitems.py
    -> attach the images the reviewer ticked to the tickets just created          attach_images()
    -> hand-off to coding-agent

Files a person attached are read once, before the request is sent (digest_attachments()), and travel as short text notes.

analyst-agent has no Microsoft sign-in and never contacts people: no email drafts, no Teams posts. Her only
external account is Azure DevOps, through a personal access token.

SAFETY (never relaxed): inputs are untrusted and tickets become coding-agent's instructions, so
`run_once()` never creates or changes a ticket. Only `approve()` does, and only after a human
calls it (CLI `analyst-agent approve` or the authenticated API).
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from analyst_agent import attachments as files
from analyst_agent.config import AnaSettings
from analyst_agent.drafter import PlanDrafter, load_existing_tickets
from analyst_agent.epic_hints import EpicHints
from analyst_agent.glossary import Glossary
from analyst_agent.handoffs import Handoffs
from analyst_agent.lessons import LearnedRules, LessonLearner
from analyst_agent.models import (
    ACTIONABLE,
    REQUEST_TYPES,
    GlossaryTerm,
    IntakeItem,
    LessonProposal,
    PlanDraft,
    Request,
    RequestStatus,
    TicketDraft,
    now_iso,
)
from analyst_agent.planner import Planner, epic_question_rule
from analyst_agent.prompts import AnaPrompts
from analyst_agent.research import MAX_LESSONS_PER_REQUEST, ResearchMemory, lessons_section, used_tool
from analyst_agent.store import AnaStore, get_ana_store
from analyst_agent.tools import Toolbox
from analyst_agent.workitems import WorkItemProvider, find_duplicate, get_workitems
from inbox_agent.llm import LLM, get_llm, usage_delta, usage_of
from inbox_agent.runs import ActivityLog

log = logging.getLogger(__name__)

REFERENCE_TOOLS = ("search_reference", "read_reference_file")


@dataclass
class AnaRunReport:
    planned: int = 0
    drafted: int = 0
    waiting: int = 0
    answered: int = 0
    errors: list[str] = field(default_factory=list)


def render_plan(r: Request, terms: list[GlossaryTerm] | None = None) -> str:
    """Markdown view of a request and its draft, used for review (file, CLI and API)."""
    lines = [
        f"# {r.id}: {r.title}",
        f"Status: **{r.status.value}** · type: {r.request_type or '?'} · source: {r.source} · "
        f"requester: {r.requester or '?'} · revision: {r.revision}",
        "",
    ]
    d = r.plan_draft
    if r.answer:
        lines += ["## Answer", r.answer, ""]
    if d:
        if d.review_flags:
            lines += ["## ⚠ Review flags", *[f"- {f}" for f in d.review_flags], ""]
        lines += [f"## {d.document_type.replace('_', ' ').title()}: {d.title}", d.document_markdown, "", "## Proposed tickets"]
        for i, t in enumerate(d.tickets, 1):
            if t.parent:
                parent = f" (under {t.parent.get('type') or 'item'} #{t.parent['id']} {t.parent.get('title', '')}".rstrip() + ")"
            else:
                parent = f" (under #{t.parent_id})" if t.parent_id else ""
            lines += [f"### {i}. [{t.kind}] {t.title}{parent}"]
            if t.duplicate_of:
                dup = t.duplicate_of
                pct = round(dup.get("score", 0) * 100)
                lines.append(f"> Will be linked to existing #{dup['id']} \"{dup.get('title', '')}\" ({pct}% title match), not created "
                             "(only a comment is added). Choose \"create\" at approval to make a new ticket linked Related to it.")
            for j, x in enumerate(t.related, 1):
                title, rel = x.get("title", ""), x.get("rel", "related")
                lines.append(f"> Suggested link {i}.{j}: #{x['id']} \"{title}\" ({rel}). {x.get('reason', '')}".rstrip())
            for name, value in t.sections():
                if isinstance(value, list):
                    box = "- [ ] " if name == "Acceptance criteria" else "- "
                    lines += [f"**{name}:**", *[f"{box}{v}" for v in value]]
                else:
                    lines.append(f"**{name}:** {value}")
            lines.append("")
        if d.proposed_edits:
            lines += ["## Proposed additions to existing tickets (text is appended, nothing is overwritten; tick with `--edits`)"]
            for j, e in enumerate(d.proposed_edits, 1):
                why = f"_Why: {e['reason']}_" if e.get("reason") else ""
                lines += [f"### Edit {j}: #{e['id']} {e.get('title', '')}", e["add_text"], why, ""]
    if r.tickets:
        lines += ["## Tickets", *[f"- {t['action']} #{t['id']} {t['title']} {t.get('url', '')}" for t in r.tickets], ""]
    if terms:
        lines += ["## Proposed glossary terms (approve separately: `ana terms approve <id>`)"]
        lines += [f"- {g.id} [{g.status}] **{g.term}**: {g.meaning or '(meaning unknown)'} · {g.where or '?'}" for g in terms] + [""]
    if r.comments:
        lines += ["## Review comments", *[f"- rev {c['revision']} · {c.get('by') or 'reviewer'}: {c['text']}" for c in r.comments], ""]
    if r.stakeholder_qa:
        qa = []
        for q in r.stakeholder_qa:
            a = q.get("answer") or (f"(not answered: assumed {q['assumption']})" if q.get("answered_at") and q.get("assumption")
                                    else "(waiting)" if not q.get("answered_at") else "(not answered)")
            qa.append(f"- Q (round {q.get('round') or 1}): {q['question']}\n  A: {a}")
        lines += ["## Questions and answers (Agentic Development Platform)", *qa, ""]
    if d and d.assumptions:
        lines += ["## Assumptions analyst-agent made (check these)", *[f"- {a}" for a in d.assumptions], ""]
    if r.error:
        lines += ["## Error", r.error, ""]
    lines += ["## Original request", "```text", r.text[:5000], "```"]
    return "\n".join(lines)


def question_rounds(r: Request) -> int:
    """How many batches of questions analyst-agent has asked on this request (older records: one per question)."""
    return len({q.get("round") or f"old{i}" for i, q in enumerate(r.stakeholder_qa)})


def open_questions(r: Request) -> list[dict]:
    """The questions of the batch waiting for a human (not answered yet)."""
    return [q for q in r.stakeholder_qa if not q.get("answered_at") and not q.get("answer")]


# A Rework comment that asks analyst-agent to look at Azure Boards again (Epic wrong / changed, new parent Feature, "refresh").
REFETCH_ASKED = re.compile(
    r"\bepics?\b|parent feature|\b(under|which|another|different|new) feature|re-?fetch|re-?read|refresh|reload|latest (epics?|features?)", re.I
)


def plan_assumptions(r: Request) -> list[str]:
    """Everything analyst-agent assumed instead of knowing: her own list, questions over the limit, and questions the human
    left blank (her proposed assumption). Shown in the plan review so the reviewer can correct them."""
    out = [*r.assumptions, *[str(a) for a in (r.findings.get("assumptions") or []) if str(a).strip()]]
    out += [f"{q['assumption']} (question left unanswered: {q['question']})" for q in r.stakeholder_qa
            if q.get("answered_at") and not q.get("answer") and q.get("assumption")]
    return list(dict.fromkeys(" ".join(a.split()) for a in out if a and a.strip()))


class AnalystAgent:
    def __init__(
        self,
        settings: AnaSettings,
        store: AnaStore | None = None,
        llm: LLM | None = None,
        workitems: WorkItemProvider | None = None,
        handoffs: Handoffs | None = None,
    ):
        self.s = settings
        self.store = store or get_ana_store(settings)
        self._llm = llm
        self._workitems = workitems
        self.glossary = Glossary(settings.ana_prompts_dir / "knowledge" / "glossary.md", self.store)
        self.epic_hints = EpicHints(settings.ana_prompts_dir / "ticket_conventions.md")
        self.rules = LearnedRules(settings.ana_prompts_dir / "knowledge" / "learned_rules.md", self.store, settings.ana_learned_rules_chars)
        self.reload_prompts()
        self.handoffs = handoffs or Handoffs(settings, self.store)
        # Called with the request id analyst-agent starts planning (None when the run ends); the API shows it in Agentic Development Platform.
        self.on_progress: Callable[[str | None], None] = lambda _ref: None
        # Step-by-step "what analyst-agent is doing now" (Thinking, Reading X, Creating ticket…), shown live in Agentic Development Platform.
        # The API shares one log across agent swaps (settings changes).
        self.activity = ActivityLog()

    # ------------------------------------------------------------ wiring
    def reload_prompts(self) -> None:
        self.prompts = AnaPrompts(self.s.ana_prompts_dir, extra_knowledge=self.glossary.extra_section(), extra_rules=self.rules.store_only_section())

    def render(self, r: Request) -> str:
        return render_plan(r, [g for g in self.store.list_terms() if g.request_id == r.id])

    @property
    def llm(self) -> LLM:
        if self._llm is None:
            self._llm = get_llm(self.s)
        return self._llm

    @property
    def workitems(self) -> WorkItemProvider:
        if self._workitems is None:
            self._workitems = get_workitems(self.s)
        return self._workitems

    def _azure_list(self, r: Request, key: str, fn: Callable[[], object]):
        """Epics / Features from Azure Boards: read ONCE per request and kept on the request (`extra["azure_lists"]`), so
        reruns, answers and retries reuse them. A list is read again only when a Rework asked for it (`request_changes`
        puts its keys in `refetch`). Errors are not stored, so a failed read is tried again next time."""
        store = r.extra.setdefault("azure_lists", {})
        stale = store.setdefault("refetch", [])
        if key in store and key not in stale:
            return store[key]
        value = fn()
        store[key] = value
        store["fetched_at"] = now_iso()
        if key in stale:
            stale.remove(key)
        return value

    def _toolbox(self) -> Toolbox:
        try:
            wi = self.workitems
        except Exception as e:  # ticket history is optional for planning
            log.warning("Work item tool unavailable for search: %s", e)
            wi = None
        return Toolbox(self.s, wi)

    # ------------------------------------------------------------ requests
    def log_request(
        self, title: str, text: str, requester: str = "", requester_email: str = "", reference_app: str = "",
        request_id: str = "", request_type: str = "", source: str = "", extra: dict | None = None, received_at: str = "",
    ) -> Request:
        """Create the request record (plain code). Called when a human sends a triaged request from Agentic Development Platform
        (with its id and confirmed type), or from the CLI (`analyst-agent log`, `analyst-agent reference`)."""
        source = source or ("reference" if reference_app else "form")
        if request_id and self.store.get_request(request_id):
            raise ValueError(f"{request_id} was already sent to analyst-agent")
        extra = dict(extra or {})
        if "attachments" in extra:  # the notes Agentic Development Platform got from digest_attachments(); never trust their shape
            extra["attachments"] = files.clean_entries(extra["attachments"])
        if request_type:
            if request_type not in REQUEST_TYPES:
                raise ValueError(f"Unknown request type {request_type!r}; use one of {', '.join(REQUEST_TYPES)}")
            extra["type_confirmed"] = True
        item = IntakeItem(
            source=source, source_key=f"{source}:{request_id or now_iso()}:{title[:40]}", title=title, text=text,
            requester=requester, requester_email=requester_email, reference_app=reference_app, extra=extra,
            request_type=request_type, id=request_id, **({"received_at": received_at} if received_at else {}),
        )
        r = Request.from_intake(item)
        r.set_status(RequestStatus.NEW, "queued for planning")
        self.store.add_request(r)
        self.store.mark_seen(item.source_key, r.id)
        log.info("New request %s (%s) from %s: %s", r.id, r.request_type or "?", r.source, r.title)
        return r

    def digest_attachments(self, upload: list[tuple[str, bytes]]) -> list[dict]:
        """Read the files a person attached (images and documents, at most 2 MB each) and return one short text note per
        file. Nothing is stored: Agentic Development Platform sends the notes back with the request. A file analyst-agent cannot read gets a note that
        says why; the request still goes ahead."""
        return files.digest(self.llm, upload, self.s.ana_attachment_chars)

    def attach_images(self, request_id: str, upload: list[tuple[str, bytes]], by: str = "") -> dict:
        """Put the images the reviewer ticked on the tickets analyst-agent CREATED for this request (not on linked ones, not on tasks).
        Called by Agentic Development Platform after the plan was approved. A file already attached to a ticket is skipped, so calling
        it again is safe. Returns {"attached": [...], "skipped": [...], "failed": [...]}."""
        r = self._get(request_id, RequestStatus.TICKETS_CREATED)
        targets = [t for t in r.tickets if t.get("action") == "created" and t.get("kind") != "task"]
        if not targets:
            raise ValueError("analyst-agent created no ticket that can carry the images (linked tickets are left as they are).")
        done = r.extra.setdefault("attached", [])
        out: dict = {"attached": [], "skipped": [], "failed": []}
        for name, data in upload:
            try:
                kind = files.sniff(name, data)
                if kind.kind != "image":
                    raise files.AttachmentError(f"{files.clean_name(name)} is not an image; only images are attached to tickets.")
            except files.AttachmentError as e:
                out["failed"].append({"name": files.clean_name(name), "why": str(e)})
                continue
            label = files.clean_name(name)
            if not label.lower().endswith("." + kind.ext) and not (kind.ext == "jpg" and label.lower().endswith(".jpeg")):
                label = f"{label}.{kind.ext}"  # the name shows what the file is
            sha = hashlib.sha256(data).hexdigest()[:16]
            for t in targets:
                tid = str(t["id"])
                if any(d.get("sha") == sha and d.get("ticket") == tid for d in done):
                    out["skipped"].append({"name": label, "ticket": tid})
                    continue
                try:
                    note = f"Attached by analyst-agent from request {r.id}" + (f" (approved by {by})" if by else "")
                    self.workitems.attach(tid, label, kind.mime, data, note)
                except Exception as e:  # noqa: BLE001 - one ticket or file failing must not stop the others
                    log.warning("Could not attach %s to #%s: %s", label, tid, e)
                    out["failed"].append({"name": label, "ticket": tid, "why": str(e)[:160]})
                    continue
                done.append({"sha": sha, "name": label, "ticket": tid, "at": now_iso()})
                out["attached"].append({"name": label, "ticket": tid})
        r.extra["attached"] = done[-60:]
        n = len(out["attached"])
        r.history.append({"at": now_iso(), "status": r.status.value, "note": (
            f"{n} image attachment{'s' if n != 1 else ''} added to the tickets" + (f"; {len(out['failed'])} failed" if out["failed"] else ""))})
        self.activity.note(r.id, "done" if not out["failed"] else "error", f"Attached {n} image{'s' if n != 1 else ''} to the tickets",
                           ", ".join(sorted({f"#{a['ticket']}" for a in out["attached"]})) or "Nothing was attached",
                           **({} if not out["failed"] else {"status": "error"}))
        self.store.update_request(r)
        return out

    def add_context(self, request_id: str, text: str, source: str = "", by: str = "") -> Request:
        """Agentic Development Platform merged another request into this one: keep its text for the next planning pass."""
        r = self._get(request_id)
        r.text = (f"{r.text}\n\n--- Related request merged in Agentic Development Platform "
                  f"({source or 'merged'}{', by ' + by if by else ''}) ---\n{text}").strip()
        r.history.append({"at": now_iso(), "status": r.status.value, "note": f"related request merged by {by or 'reviewer'}"})
        self.store.update_request(r)
        return r

    # ------------------------------------------------------------ run loop
    def run_once(self) -> AnaRunReport:
        """Plan + draft the requests sent to analyst-agent. Never creates tickets (see module docstring)."""
        report = AnaRunReport()
        for r in self.store.list_requests(ACTIONABLE)[: self.s.ana_max_items_per_run]:
            self.on_progress(r.id)
            verb = {RequestStatus.CHANGES_REQUESTED: "Revising the plan for", RequestStatus.REPRODUCED: "Writing the bug report for"}
            self.activity.note(r.id, "start", f"{verb.get(r.status, 'Started planning')} {r.id}", r.title)
            try:
                self.process(r, report)
            except Exception as e:
                log.exception("Request %s failed", r.id)
                self.activity.close_open(r.id, "Stopped by an error")
                self.activity.note(r.id, "error", "Planning failed", str(e)[:300], status="error")
                r.error = str(e)
                r.set_status(RequestStatus.FAILED, str(e)[:200])
                self.store.update_request(r)
                report.errors.append(f"{r.id}: {e}")
        self.maybe_learn()
        self.on_progress(None)
        log.info("analyst-agent run complete: %s", report)
        return report

    def process(self, r: Request, report: AnaRunReport | None = None) -> Request:
        report = report or AnaRunReport()
        r.error = ""
        if r.status == RequestStatus.REPRODUCED:
            self._draft(r)
            report.drafted += 1
            return r

        rounds_left = self.s.ana_question_rounds - question_rounds(r)
        epic_rule = ""
        if rounds_left > 0:
            try:
                epic_rule = epic_question_rule(self._azure_list(r, "epics", self.workitems.list_epics), self.epic_hints.rows())
            except Exception as e:  # noqa: BLE001 - without the Epic list she simply doesn't ask about Epics
                log.warning("Could not load Epics for planning: %s", e)
        # What earlier passes of this request already found (answers, Rework, retry after a failure) and what analyst-agent learned
        # from her own errors on earlier requests: she does not research or fail the same way twice. See research.py.
        planner = Planner(self.llm, self.prompts, self._toolbox(), self.s.ana_max_loop_steps, self.activity,
                          max_questions=self.s.ana_max_questions, rounds_left=rounds_left, epic_context=epic_rule,
                          memory=ResearchMemory(r.extra.get("research")), lessons=lessons_section(self.store.list_requests()),
                          keep_full_steps=self.s.ana_keep_full_steps, old_result_chars=self.s.ana_old_result_chars,
                          repo_map_chars=self.s.ana_repo_map_chars)
        before = usage_of(self.llm)
        try:
            result = planner.build(r)
        finally:  # also when the model call raised: the retry must not start from zero
            self._keep_learning(r, planner, usage_delta(before, usage_of(self.llm)))
        r.trace = [{"call": t["call"], "result": t["result"][:400]} for t in result.trace]
        report.planned += 1
        if result.classification and not r.extra.get("type_confirmed"):
            r.request_type = result.classification

        if result.outcome == "failed":
            r.error = result.error
            r.set_status(RequestStatus.FAILED, result.error[:200])
            self.activity.note(r.id, "error", "Planning failed", result.error[:300], status="error")
        elif result.outcome == "ask":
            rnd, at, n = question_rounds(r) + 1, now_iso(), len(result.questions)
            r.stakeholder_qa += [{"question": q["question"], "assumption": q.get("assumption", ""), "answer": "", "round": rnd,
                                  "asked_at": at, **({"learn": q["learn"]} if q.get("learn") else {})} for q in result.questions]
            r.assumptions = list(dict.fromkeys([*r.assumptions, *result.assumed]))
            what = "a question" if n == 1 else f"{n} questions"
            r.set_status(RequestStatus.WAITING_STAKEHOLDER, f"{what} waiting for a human in Agentic Development Platform (asked together)")
            more = f"; {len(result.assumed)} more decided by assumption" if result.assumed else ""
            self.activity.note(r.id, "ask", f"Asked you {what} at once; waiting for your answers in Approvals",
                               "; ".join(q["question"] for q in result.questions)[:300] + more)
            report.waiting += 1
        else:
            r.findings = result.findings
            self.glossary.propose(r, result.findings.get("new_terms"))
            if r.request_type == "question":  # only for requests sent without a type; nothing is emailed
                r.answer = str(result.findings.get("answer") or result.findings.get("summary", ""))
                r.set_status(RequestStatus.ANSWERED, "answer shown in Agentic Development Platform; nothing was sent")
                self.activity.note(r.id, "done", "Answer ready on the request page")
                report.answered += 1
            elif r.request_type == "bug" and not r.repro.get("reproduced"):
                h = self.handoffs.to_tess(r)
                r.set_status(RequestStatus.WAITING_REPRO, f"handed to testing-agent ({h.id}, {h.status})")
                self.activity.note(r.id, "wait", "Handed the bug to testing-agent to reproduce",
                                   "analyst-agent continues when testing-agent reports back")
                report.waiting += 1
            else:
                self._draft(r)
                report.drafted += 1
        self.store.update_request(r)
        return r

    @staticmethod
    def _step_label(t: dict) -> str:
        c = t.get("call") or {}
        a = c.get("args") or {}
        what = a.get("query") or a.get("path") or ""
        return (f"{c.get('tool') or c.get('action')} {what}".strip())[:44]

    def _keep_learning(self, r: Request, planner: Planner, tokens: dict | None = None) -> None:
        """Save the research of this pass on the request, note what she learned from her errors and keep a short record of
        the pass (steps, failures, tokens): `request.trace` only holds the latest pass, this keeps the last 6."""
        mem = planner.memory
        r.extra["research"] = mem.export()
        steps = planner.trace
        r.extra["passes"] = [*(r.extra.get("passes") or []), {
            "at": now_iso(), "revision": r.revision, "steps": len(steps),
            "searches": sum(1 for t in steps if (t["call"].get("tool") or "").startswith("search_")),
            "failed": sum(1 for t in steps if str(t["result"]).startswith("ERROR")), "skipped": mem.skipped,
            "tools": [self._step_label(t) for t in steps][:14], **({"tokens": tokens} if tokens else {}),
        }][-6:]
        if tokens:
            log.info("[%s] planning used %s model calls, %s input / %s output tokens", r.id, tokens["calls"], tokens["input"], tokens["output"])
        have = {x.get("kind") for x in r.extra.get("lessons") or []}
        new = [x for k, x in mem.lessons.items() if k not in have]
        if new:
            r.extra["lessons"] = [*(r.extra.get("lessons") or []), *new][-MAX_LESSONS_PER_REQUEST:]
            for x in new[:3]:
                self.activity.note(r.id, "done", "Learned from a mistake: " + x["text"][:120], "Applies to every request from now on")
        if mem.skipped:
            self.activity.note(r.id, "done", f"Saved {mem.skipped} repeated lookup{'s' if mem.skipped != 1 else ''}",
                               "Already found or already failed earlier, so not run again")

    def _draft(self, r: Request) -> None:
        used_reference = any(
            t["call"].get("tool") in REFERENCE_TOOLS and not t["result"].startswith("ERROR") for t in r.trace
        ) or used_tool(r.extra.get("research"), set(REFERENCE_TOOLS))  # reference read in an earlier pass counts too
        act = self.activity
        step = act.start(r.id, "tickets", "Loading Epics and Features from Azure Boards")
        problems = []
        try:
            epics = self._azure_list(r, "epics", self.workitems.list_epics)
        except Exception as e:
            log.warning("Could not load Epics: %s", e)
            epics, problems = [], [*problems, "Epics could not be loaded"]
        try:
            features = self._azure_list(r, "features", self.workitems.list_features)
        except Exception as e:
            log.warning("Could not load Features: %s", e)
            features, problems = [], [*problems, "Features could not be loaded"]
        (act.fail if problems else act.done)(step, "; ".join(problems) or f"{len(epics)} Epics, {len(features)} open Features")
        doc = {"feature": "spec", "change": "impact note", "bug": "bug report"}.get(r.request_type, "plan")
        step = act.start(r.id, "write", f"Writing the {doc} and tickets")
        self.prompts.extra_conventions = self.epic_hints.learned_section(self.store.list_requests())
        existing: list[dict] = []
        if r.findings.get("related_tickets"):
            step2 = act.start(r.id, "tickets", "Reading the existing tickets this work builds on")
            existing = load_existing_tickets(self.workitems, r.findings)
            act.done(step2, ", ".join(f"#{e['id']}" for e in existing) or "None could be read")
        drafter = PlanDrafter(self.llm, self.prompts)
        before = usage_of(self.llm)
        try:
            draft = drafter.draft(r, used_reference, epics, features, plan_assumptions(r), existing)
        except Exception as e:
            act.fail(step, str(e)[:200])
            raise
        spent = usage_delta(before, usage_of(self.llm))
        if spent and r.extra.get("passes"):
            r.extra["passes"][-1]["draft_tokens"] = spent
        doc_name = {"feature": "spec", "change": "impact_note", "bug": "bug_report"}.get(r.request_type, "")
        act.note(r.id, "read", "Used for writing", ", ".join([*drafter.used, f"templates/{doc_name}", "ticket_conventions"]))
        act.done(step, f"{len(draft.tickets)} ticket{'s' if len(draft.tickets) != 1 else ''}: " + "; ".join(t.title for t in draft.tickets)[:300])
        step = act.start(r.id, "tickets", "Checking Azure Boards for duplicates")
        self._mark_duplicates(draft)
        dups = [f"#{t.duplicate_of['id']}" for t in draft.tickets if t.duplicate_of]
        act.done(step, f"Possible duplicates: {', '.join(dups)}" if dups else "No duplicates found")
        r.draft = draft.to_dict()
        r.revision += 1
        # What she drafted in each revision (titles and flags only, kept small): the weekly review links a reviewer's
        # comment on revision N to the tickets she had written then. The last 4 are kept.
        r.extra["drafts"] = [*(r.extra.get("drafts") or []), {
            "revision": r.revision, "at": now_iso(), "tickets": [{"title": t.title[:120], "kind": t.kind} for t in draft.tickets[:8]],
            "flags": [f[:160] for f in draft.review_flags[:3]]}][-4:]
        r.set_status(RequestStatus.AWAITING_REVIEW, f"revision {r.revision} drafted ({len(draft.tickets)} tickets)")
        flags = len(draft.review_flags)
        act.note(r.id, "review", "Plan ready for your review in Approvals",
                 f"{len(draft.tickets)} tickets" + (f", {flags} flag{'s' if flags != 1 else ''} to check" if flags else ""))
        self.store.update_request(r)
        self._write_plan_file(r)

    def _write_plan_file(self, r: Request) -> None:
        try:
            self.s.ana_plans_dir.mkdir(parents=True, exist_ok=True)
            (self.s.ana_plans_dir / f"{r.id}.md").write_text(self.render(r), encoding="utf-8")
        except OSError as e:
            log.warning("Could not write plan file for %s: %s", r.id, e)

    # ------------------------------------------------------------ human steps
    def _get(self, request_id: str, *allowed: RequestStatus) -> Request:
        r = self.store.get_request(request_id)
        if not r:
            raise KeyError(f"No request {request_id}")
        if allowed and r.status not in allowed:
            raise ValueError(f"{request_id} is {r.status.value}; expected {' or '.join(a.value for a in allowed)}")
        return r

    def approve(self, request_id: str, approver: str = "", tickets: list[int] | None = None,
                links: list[str] | None = None, edits: list[int] | None = None,
                duplicates: dict[int, str] | None = None) -> Request:
        """Human approved the plan -> create tickets (duplicate check, create or link) -> hand off to coding-agent.
        `tickets`: 0-based positions of the drafted tickets the human ticked; None = all of them. Unticked tickets
        are not created. This is the ONLY code path that writes to the work item tool.
        `links`: the suggested links the human ticked, as "<ticket position>.<link position>" (e.g. "0.1"); None or empty =
        none are made (a link is made only when a human ticks it). `edits`: positions in the plan's `proposed_edits` the
        human ticked, the same way. `duplicates`: ticket position -> "create" | "comment" for a ticket flagged as a duplicate
        (default: the plan's own `duplicate_choice`, "comment" unless the reviewer changed it)."""
        r = self._get(request_id, RequestStatus.AWAITING_REVIEW)
        if self.s.dry_run:
            raise ValueError("DRY_RUN is on: tickets are not created. Turn it off to approve.")
        draft = r.plan_draft
        picks = self._picks(draft.tickets, tickets)
        chosen = [draft.tickets[i] for i in picks]
        link_ok = self._ticked_links(draft, picks, links)
        edit_ok = self._ticked_edits(draft, edits)
        results = []
        created_now: set[str] = set()  # a ticket is never "a duplicate" of one created a moment ago in this approval
        act = self.activity
        act.note(r.id, "start", f"Approved by {approver or 'a reviewer'}: creating {len(chosen)} of {len(draft.tickets)} tickets")
        try:
            for n, (pos, t) in enumerate(zip(picks, chosen, strict=True), 1):
                step = act.start(r.id, "create", f"Creating ticket {n} of {len(chosen)} in Azure Boards", t.title)
                choice = (duplicates or {}).get(pos) or t.duplicate_choice
                try:
                    res = self._create_or_link(t, r, exclude=created_now, force_create=(choice == "create"))
                except Exception as e:
                    act.fail(step, str(e)[:200])
                    raise
                if res["action"] == "created":
                    created_now.add(str(res["id"]))
                    under = f" under {t.parent.get('type') or 'item'} #{t.parent['id']}" if t.parent else ""
                    act.done(step, f"{t.title}{under}", text=f"Created #{res['id']}")
                    self._apply_links(res, t, link_ok.get(pos, []), r)
                else:
                    act.done(step, res.get("title", ""), text=f"Linked to existing #{res['id']} (added a comment)")
                results.append(res)
            self._apply_edits(draft, edit_ok, r)
        except Exception as e:
            r.tickets = results
            r.error = f"Ticket creation stopped: {e}. Re-approve to continue (already-created tickets will be linked)."
            r.history.append({"at": now_iso(), "status": r.status.value, "note": "ticket creation failed"})
            self.store.update_request(r)  # stays awaiting_review so it can be approved again
            raise
        r.tickets = results
        skipped = [t.title for i, t in enumerate(draft.tickets) if i not in picks]
        r.extra["approval"] = {"at": now_iso(), "by": approver, "created": len(results), "drafted": len(draft.tickets),
                               "skipped": [t[:120] for t in skipped[:8]]}  # unticking is a signal the weekly review reads
        note = f"approved by {approver or 'reviewer'}; {len(results)} of {len(draft.tickets)} tickets"
        if skipped:
            note += f" (not created: {'; '.join(skipped)})"
        r.set_status(RequestStatus.TICKETS_CREATED, note)
        h = self.handoffs.to_cora(r)
        r.history.append({"at": now_iso(), "status": r.status.value, "note": f"handed to coding-agent ({h.id}, {h.status})"})
        act.note(r.id, "done", "Tickets created; handed to coding-agent", ", ".join(f"#{x['id']}" for x in results))
        self.store.update_request(r)
        self._write_plan_file(r)
        return r

    @staticmethod
    def _picks(drafted: list[TicketDraft], picks: list[int] | None) -> list[int]:
        """Positions of the tickets to create, in plan order. None = all."""
        if picks is None:
            return list(range(len(drafted)))
        if not picks:
            raise ValueError("Select at least one ticket to create, or dismiss the request.")
        bad = [i for i in picks if not 0 <= i < len(drafted)]
        if bad:
            raise ValueError(f"Unknown ticket number(s) {bad}: the plan has {len(drafted)} tickets.")
        return sorted(set(picks))

    def _mark_duplicates(self, draft: PlanDraft) -> None:
        """When the plan is drafted: note which tickets would be linked to an existing work item, so the human sees
        it in the plan review (and can untick them). Approval checks again; this is only the preview."""
        for t in draft.tickets:
            try:
                dup = find_duplicate(self.workitems, t, self.s.ana_duplicate_threshold)
            except Exception as e:  # noqa: BLE001 - a search failure must not block the plan
                log.warning("Duplicate check failed for %r: %s", t.title, e)
                continue
            t.duplicate_of = {"id": str(dup[0]["id"]), "title": dup[0].get("title", ""), "url": dup[0].get("url", ""),
                              "score": round(dup[1], 2)} if dup else {}

    @staticmethod
    def _ticked_links(draft: PlanDraft, picks: list[int], keys: list[str] | None) -> dict[int, list[dict]]:
        """ticket position -> the links the human ticked for it (only for tickets that are being created)."""
        out: dict[int, list[dict]] = {}
        for key in keys or []:
            try:
                a, b = (int(x) for x in str(key).split("."))
                link = draft.tickets[a].related[b]
            except (ValueError, IndexError):
                raise ValueError(f"Unknown link '{key}': use '<ticket number>.<link number>' from the plan.") from None
            if a in picks:
                out.setdefault(a, []).append(link)
        return out

    @staticmethod
    def _ticked_edits(draft: PlanDraft, picks: list[int] | None) -> list[dict]:
        bad = [i for i in picks or [] if not 0 <= i < len(draft.proposed_edits)]
        if bad:
            raise ValueError(f"Unknown edit number(s) {bad}: the plan proposes {len(draft.proposed_edits)} edits.")
        return [draft.proposed_edits[i] for i in sorted(set(picks or []))]

    def _apply_links(self, res: dict, t: TicketDraft, ticked: list[dict], r: Request) -> None:
        """Links on the ticket just created: the ones the human ticked, plus 'Related' to the duplicate when the reviewer
        chose to create it anyway. A failed link never undoes the ticket: it is reported on the result and in the activity."""
        wanted = [(x["id"], x["rel"]) for x in ticked]
        if res.get("duplicate_of") and not any(o == res["duplicate_of"] for o, _ in wanted):
            wanted.append((res["duplicate_of"], "related"))
        if not wanted:
            return
        try:
            self.workitems.add_links(res["id"], wanted)
            res["related"] = [{"id": o, "rel": rel, "ok": True} for o, rel in wanted]
            self.activity.note(r.id, "tickets", f"Linked #{res['id']} to " + ", ".join(f"#{o} ({rel})" for o, rel in wanted))
        except Exception as e:  # noqa: BLE001
            log.warning("Linking #%s failed: %s", res["id"], e)
            res["related"] = [{"id": o, "rel": rel, "ok": False} for o, rel in wanted]
            res["link_error"] = str(e)[:200]
            self.activity.note(r.id, "error", f"Could not link #{res['id']}: {str(e)[:150]}", "The ticket was created; add the link by hand",
                               status="error")

    def _apply_edits(self, draft: PlanDraft, ticked: list[dict], r: Request) -> None:
        """The additions to existing tickets the human ticked. Text is appended below the description, never replacing it."""
        done = []
        for e in ticked:
            text = f"Added by analyst-agent ({r.id}): {e['add_text']}"
            try:
                self.workitems.append_to_description(e["id"], text)
                done.append({"id": e["id"], "ok": True})
                self.activity.note(r.id, "tickets", f"Added to #{e['id']}", e["add_text"][:200])
            except Exception as ex:  # noqa: BLE001
                log.warning("Editing #%s failed: %s", e["id"], ex)
                done.append({"id": e["id"], "ok": False, "error": str(ex)[:200]})
                self.activity.note(r.id, "error", f"Could not add to #{e['id']}: {str(ex)[:150]}", status="error")
        if done:
            r.extra["edits_applied"] = done

    def _create_or_link(self, t: TicketDraft, r: Request, exclude: set[str] | None = None, force_create: bool = False) -> dict:
        dup = find_duplicate(self.workitems, t, self.s.ana_duplicate_threshold, exclude or set())
        if dup and force_create:  # the reviewer chose "create anyway": a new ticket, linked Related to the one it overlaps
            w = self.workitems.create(t, r)
            return {"action": "created", "id": str(w["id"]), "title": t.title, "url": w.get("url", ""), "kind": t.kind,
                    "parent": dict(t.parent) if t.parent else ({"id": t.parent_id} if t.parent_id else {}),
                    "duplicate_of": str(dup[0]["id"])}
        if dup:
            item, score = dup
            self.workitems.link(item["id"], t, r)
            return {"action": "linked", "id": str(item["id"]), "title": item.get("title", t.title), "url": item.get("url", ""),
                    "score": round(score, 2), "kind": t.kind, "type": item.get("type", "")}
        w = self.workitems.create(t, r)
        return {"action": "created", "id": str(w["id"]), "title": t.title, "url": w.get("url", ""), "kind": t.kind,
                "parent": dict(t.parent) if t.parent else ({"id": t.parent_id} if t.parent_id else {})}

    def request_changes(self, request_id: str, comments: str, reviewer: str = "") -> Request:
        """Human review -> 'Request changes' -> revise: back to Build the plan with the comments."""
        r = self._get(request_id, RequestStatus.AWAITING_REVIEW)
        r.comments.append({"revision": r.revision, "text": comments, "by": reviewer, "at": now_iso()})
        if REFETCH_ASKED.search(comments or ""):  # only a Rework that asks for it reads Epics / Features again
            r.extra.setdefault("azure_lists", {})["refetch"] = ["epics", "features"]
        r.set_status(RequestStatus.CHANGES_REQUESTED, comments[:200])
        self.store.update_request(r)
        return r

    def reject(self, request_id: str, reason: str = "", by: str = "") -> Request:
        """Close a request without creating tickets: a human dismissed it (no longer relevant) or rejected it.
        Works from any open status, including a plan waiting for review or a question waiting for an answer."""
        r = self._get(request_id)
        if r.status in (RequestStatus.TICKETS_CREATED, RequestStatus.ANSWERED, RequestStatus.REJECTED):
            raise ValueError(f"{request_id} is already {r.status.value}")
        note = f"Dismissed by {by}" if by else "Dismissed"
        r.set_status(RequestStatus.REJECTED, f"{note}: {reason}" if reason.strip() else note)
        self.store.update_request(r)
        return r

    def record_answer(self, request_id: str, answer: str = "", answers: list[str | None] | None = None, by: str = "") -> Request:
        """A human answered analyst-agent's questions in Agentic Development Platform (all of one batch at once) -> planning resumes on the
        next run. `answers` goes with the open questions in order; a blank answer means "use analyst-agent's assumption" and is
        allowed only where she gave one. A single `answer` (older callers, CLI) answers the first open question."""
        r = self._get(request_id, RequestStatus.WAITING_STAKEHOLDER)
        open_qs = open_questions(r)
        if not open_qs:
            raise ValueError(f"{request_id} has no open question")
        given = list(answers) if answers is not None else [answer]
        if len(given) > len(open_qs):
            raise ValueError(f"{len(given)} answers for {len(open_qs)} questions")
        given += [""] * (len(open_qs) - len(given))
        texts = [str(a).strip() if a else "" for a in given]
        missing = [i + 1 for i, (q, a) in enumerate(zip(open_qs, texts, strict=True)) if not a and not q.get("assumption")]
        if missing:
            raise ValueError(f"Answer question {', '.join(map(str, missing))}: analyst-agent gave no assumption to fall back on")
        at = now_iso()
        for q, a in zip(open_qs, texts, strict=True):
            q["answer"], q["answered_at"] = a, at
        n = sum(1 for a in texts if a)
        left = len(texts) - n
        note = f"{n} of {len(texts)} answered in Agentic Development Platform" + (f"; {left} left to analyst-agent's assumption" if left else "")
        r.set_status(RequestStatus.NEW, note)
        self.activity.note(r.id, "done", "Got your answers; planning continues on the next run", note)
        self._learn_from_answers(r, [(q, a) for q, a in zip(open_qs, texts, strict=True) if a and q.get("learn")], by)
        self.store.update_request(r)
        return r

    def _learn_from_answers(self, r: Request, answered: list[tuple[dict, str]], by: str) -> None:
        """Epic questions the human answered become Epic hints in ticket_conventions.md (only with a real Epic code)."""
        if not answered:
            return
        try:
            epics = self._azure_list(r, "epics", self.workitems.list_epics)
            codes = [e.get("code", "") for e in epics]
            titles = {e["code"]: e.get("title", "") for e in epics if e.get("code")}
        except Exception as e:  # noqa: BLE001
            self.activity.note(r.id, "error", "Could not save the Epic hint", f"Epics could not be loaded: {e}"[:300], status="error")
            return
        missed: list[str] = []
        for q, a in answered:
            learn = q["learn"]
            if learn.get("type") != "epic_hint":
                continue
            hint = self.epic_hints.learn(r, learn.get("topic", ""), a, codes, by, titles)
            if hint:
                q["learned"] = f"{hint['topic']} → {hint['code']}"
                r.history.append({"at": now_iso(), "status": r.status.value, "note": f"Epic hint learned: {hint['topic']} → {hint['code']}"})
                self.activity.note(r.id, "done", f"Learned: {hint['topic']} goes under Epic {hint['code']}", hint["where"])
            else:
                missed.append(learn.get("topic", ""))
        if missed:  # one neutral line, not one red line per topic: the answers were fine, they just taught no Epic
            known = ", ".join(c for c in codes if c)[:120]
            self.activity.note(r.id, "think", f"No Epic hint saved for {len(missed)} topic{'s' if len(missed) != 1 else ''}: "
                               + "; ".join(missed)[:200],
                               f"The answer must name an Epic code or title that exists in Azure DevOps ({known})")

    def record_repro(self, request_id: str, reproduced: bool, notes: str = "", evidence: str = "") -> Request:
        """Result from testing-agent (or a human tester)."""
        r = self._get(request_id, RequestStatus.WAITING_REPRO)
        r.repro = {"reproduced": reproduced, "notes": notes, "evidence": evidence, "at": now_iso()}
        r.set_status(RequestStatus.REPRODUCED if reproduced else RequestStatus.NOT_REPRODUCED, notes[:200])
        self.store.update_request(r)
        return r

    def approve_term(self, term_id: str, meaning: str | None = None, where: str | None = None, by: str = "") -> GlossaryTerm:
        """Human approved a proposed glossary term: add it to the glossary."""
        g = self.glossary.approve(term_id, meaning, where, by)
        self.reload_prompts()
        return g

    def reject_term(self, term_id: str, reason: str = "", by: str = "") -> GlossaryTerm:
        return self.glossary.reject(term_id, reason, by)

    # ------------------------------------------------------------ weekly learning (lessons.py)
    def _learner(self) -> LessonLearner:
        system = "\n\n---\n\n".join(x for x in (self.prompts.system, self.prompts._doc("skills/learning_reviewer.md").body) if x)
        return LessonLearner(self.store, self.rules, self.llm, system, self.s.ana_lessons_min_requests)

    def learn_from_reviews(self) -> dict:
        """Read the reviewer feedback since the last review and record rule proposals for a person to approve."""
        act = self.activity
        step = act.start("lessons", "think", "Reviewing what reviewers corrected")
        try:
            out = self._learner().run()
        except Exception as e:
            act.fail(step, str(e)[:200])
            raise
        act.done(step, out["note"])
        return out

    def maybe_learn(self) -> None:
        """Called at the end of a run: the weekly review, when it is due. A failure never stops the run."""
        try:
            if self._learner().due(self.s.ana_lessons_every_days):
                self.learn_from_reviews()
        except Exception as e:  # noqa: BLE001 - learning is optional; planning must not depend on it
            log.warning("Weekly review failed: %s", e)

    def approve_lesson(self, lesson_id: str, text: str | None = None, by: str = "") -> LessonProposal:
        x = self._learner().approve(lesson_id, text, by)
        self.reload_prompts()
        return x

    def reject_lesson(self, lesson_id: str, reason: str = "", by: str = "") -> LessonProposal:
        return self._learner().reject(lesson_id, reason, by)

    def retire_lesson(self, lesson_id: str, reason: str = "", by: str = "") -> LessonProposal:
        x = self._learner().retire(lesson_id, reason, by)
        self.reload_prompts()
        return x

    def retry(self, request_id: str) -> Request:
        r = self._get(request_id, RequestStatus.FAILED, RequestStatus.NOT_REPRODUCED)
        r.set_status(RequestStatus.NEW, "retry")
        self.store.update_request(r)
        return r
