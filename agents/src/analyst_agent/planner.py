"""'Build the plan': the agent loop.

Each turn the LLM picks ONE action: a read-only tool, ask a question, or finish. The loop runs
until the plan is complete or ANA_MAX_LOOP_STEPS is reached. The request type was normally chosen by a
human in Agentic Development Platform triage; the loop only classifies requests that arrive without one. It never
writes anything itself, and its questions go to a human in Agentic Development Platform, never to the requester.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from analyst_agent.attachments import prompt_section as attachments_section
from analyst_agent.models import REQUEST_TYPES, Request
from analyst_agent.prompts import AnaPrompts, parse_json_object, untrusted
from analyst_agent.research import ResearchMemory
from analyst_agent.tools import Toolbox, is_external_reference
from inbox_agent.llm import LLM
from inbox_agent.runs import ActivityLog

log = logging.getLogger(__name__)

LOOP_CONTRACT = """
## Agent loop protocol (required)
You are in a loop. Each turn, respond with ONLY one JSON object (no prose, no code fences), one of:

1. Use one read-only tool:
{"thought": "<one sentence>", "classification": "feature|change|bug|question|unknown",
 "action": "tool", "tool": "<tool name>", "args": {...}}

2. Ask your questions (pauses the request until a human answers them in Agentic Development Platform; nobody else is
   contacted). {ask_rule}
{"thought": "<one sentence>", "classification": "...",
 "action": "ask_stakeholder",
 "questions": [{"question": "<clear, self-contained question>",
                "assumption": "<what you will assume if it is left unanswered>",
                "learn": {"type": "epic_hint", "topic": "<module>"}  (only for an Epic question, see below)}, ...]}

3. Finish, when you have enough to write the plan (or answer the question):
{"action": "finish",
 "classification": "feature|change|bug|question",
 "summary": "<2-4 sentences: what is being asked and why>",
 "findings": ["<fact learned, in functional terms (what users can do, see, are told), with its source: file path, doc, ticket #>", ...],
 "affected_areas": ["<Product menu item / screen / role / process, as users know it; no files or services>", ...],
 "related_tickets": [{"id": "<existing ticket number>", "relation": "related|predecessor|successor",
                      "reason": "<one sentence: how it relates, in functional terms>"}, ...],
 "open_questions": ["<anything the reviewer should decide>", ...],
 "assumptions": ["<each thing you assumed instead of asking, and why it is a reasonable default>", ...],
 "answer": "<question only: the answer, in plain language, citing sources>",
 "repro_steps": ["<bug only: steps for the testing agent>", ...],
 "expected_vs_actual": "<bug only>",
 "reference_behaviour": "<reference asks only: behaviour of the reference app, described in your own words, no code>",
 "new_terms": [{"term": "<abbreviation or internal term used in the request that is NOT in the glossary>",
                "meaning": "<only if confirmed in the repo, docs or tickets; otherwise empty>",
                "where": "<menu path / module in Product, if known>",
                "evidence": "<where you saw it and how you know the meaning>"}]}
Only propose terms specific to Platform / Example Company (not general industry or English words). A human
approves each one before it is added to the glossary.

Existing tickets: when a request adds to, depends on or follows a feature that already has a ticket in Azure DevOps, even
if that feature is not built in Product yet, search for it (search_tickets), open it (read_ticket) and treat it as part of the
product: build on what it says instead of starting over, and list it under "related_tickets". relation says what THAT ticket is
to the new work: related (same area), predecessor (it must be delivered first) or successor (it comes after). List only
tickets you opened with read_ticket. A human decides which links are made; you never link anything yourself.

Available tools:
{tools}

Work economically: every tool result stays in "Steps so far" and is sent again on every turn, so never repeat a call
(the same tool with the same arguments is refused), and use "Already researched" notes instead of looking again. A call that
returned an ERROR will not work with the same arguments: change them or go without it.
"""


def _q(v) -> str:
    return f"“{' '.join(str(v or '').split())[:80]}”"


def tool_text(name: str, args: dict) -> tuple[str, str]:
    """(activity kind, plain-language line) for a tool call, shown live in Agentic Development Platform."""
    a = args or {}
    path = str(a.get("path") or ".").strip()
    top = path in (".", "./", "", "/")
    app = str(a.get("app") or "the reference app")
    lines = {
        "list_repo_dir": ("list", "Looking at the layout of the Product repo" if top else f"Looking at the Product repo folder {path}"),
        "search_repo": ("search", f"Searching the Product repo for {_q(a.get('query'))}"),
        "read_repo_file": ("read", f"Reading {path}"),
        "search_docs": ("search", f"Searching the product docs for {_q(a.get('query'))}"),
        "read_doc": ("read", f"Reading the doc {path}"),
        "search_tickets": ("tickets", f"Searching Azure Boards ticket history for {_q(a.get('query'))}"),
        "read_ticket": ("tickets", f"Reading Azure Boards ticket #{str(a.get('id') or '?').lstrip('#')}"),
        "list_reference_apps": ("list", "Listing the reference apps she may read"),
        "search_reference": ("search", f"Searching {app} for {_q(a.get('query'))} (behaviour only)"),
        "read_reference_file": ("read", f"Reading {path} in {app} (behaviour only)"),
    }
    return lines.get(name, ("tool", f"Using {name}"))


def result_summary(result: str) -> tuple[bool, str]:
    """(ok, short summary) of a tool result, for the live view. Never the content itself."""
    r = result or ""
    if r.startswith("ERROR"):
        return False, r[6:].strip()[:160] or "Failed"
    body = r.split("\n", 1)[1] if r.startswith("REFERENCE CODE") and "\n" in r else r
    if body.startswith("No matches"):
        return True, "No matches"
    files = sum(1 for ln in body.splitlines() if "(score " in ln)
    if files:
        return True, f"Found matches in {files} file{'s' if files != 1 else ''}"
    n = len([ln for ln in body.splitlines() if ln.strip()])
    return True, f"{n} line{'s' if n != 1 else ''}"


def ask_rule(max_questions: int, rounds_left: int) -> str:
    if rounds_left <= 0 or max_questions <= 0:
        return ("NOT AVAILABLE for this request: your questions were already asked (or asking is switched off). "
                "Do not ask again. Decide anything still unclear with a reasonable assumption and list it under "
                "'assumptions' when you finish; the reviewer checks them and can correct you through Rework.")
    return (
        "Ask only when the plan cannot be completed without information that is not in any source. Then ask "
        f"EVERYTHING you need in this ONE message, most important first, at most {max_questions} questions: you have "
        f"{rounds_left} question round{'s' if rounds_left != 1 else ''} left for this request (rework included), and "
        "a used round never comes back. Research first, so you ask once. For every question give the assumption you "
        "will use if it is left unanswered. Anything beyond the top questions, or that you can reasonably decide "
        "yourself, do not ask: assume it and list it under 'assumptions' when you finish."
    )


def epic_question_rule(epics: list[dict], hints: list[tuple[str, str]]) -> str:
    """Planning-time note: which Epics exist and which modules are already mapped, so analyst-agent can ask (and learn) the rest."""
    codes = sorted({e.get("code") for e in epics or [] if e.get("code")})
    if not codes:
        return ""
    mapped = "; ".join(f"{t} → {c}" for t, c in hints) or "none yet"
    return (
        "## Epics: ask when the module is not mapped\n"
        f"Epic codes in Azure DevOps: {', '.join(codes)}. Epic hints so far (module / topic → Epic): {mapped}.\n"
        "If the Product module or topic this request is about has no hint and the Epic titles do not make the Epic clear, "
        "ask it as one of your questions: \"Which Epic should work on <module / topic> go under? Answer with the Epic code "
        f"({', '.join(codes)}).\" with your best guess "
        "as the assumption, and add \"learn\": {\"type\": \"epic_hint\", \"topic\": \"<module / topic as in the Product menu>\"} "
        "to THAT question only: never add \"learn\" to any other question. "
        "It counts toward your question limit; if it is not among your most important questions, do not ask it: use "
        "[EPIC?] and a review flag. Ask at most ONE Epic question per request, for its main module: every other topic in the "
        "request (fields, validation, UX, endpoints, permissions, notifications) goes under the same Epic, so do not ask about them. "
        "The answer is saved as a new Epic hint for later requests."
    )


def clean_questions(data: dict, max_questions: int) -> tuple[list[dict], list[str]]:
    """(questions to ask, assumptions for the ones over the limit). Accepts the batch form and the old single form."""
    raw = data.get("questions")
    if not isinstance(raw, list):
        raw = [{"question": data.get("question", ""), "assumption": data.get("assumption", "")}]
    seen, out = set(), []
    for q in raw:
        if isinstance(q, str):
            q = {"question": q}
        if not isinstance(q, dict):
            continue
        text = " ".join(str(q.get("question") or "").split())[:600]
        if not text or text.lower() in seen:
            continue
        seen.add(text.lower())
        item = {"question": text, "assumption": " ".join(str(q.get("assumption") or "").split())[:600]}
        learn = q.get("learn")
        # `learn` counts only on a real Epic question (its text says "Epic"). The model also tags ordinary business
        # questions with it; those stay normal questions, otherwise all but the first would be dropped as "extra Epic questions".
        if (isinstance(learn, dict) and learn.get("type") == "epic_hint" and str(learn.get("topic") or "").strip()
                and "epic" in text.lower()):
            item["learn"] = {"type": "epic_hint", "topic": " ".join(str(learn["topic"]).split())[:80]}
        out.append(item)
    first_epic = next((i for i, q in enumerate(out) if q.get("learn")), None)
    epic_extra = [q for i, q in enumerate(out) if q.get("learn") and i != first_epic]
    out = [q for q in out if q not in epic_extra]  # ONE Epic question per request: the other topics share its answer
    keep, over = out[: max(0, max_questions)], [*out[max(0, max_questions):], *epic_extra]
    assumed = [f"{q['assumption']} (not asked: {q['question']})" if q["assumption"]
               else f"Not asked (over the question limit), decided by analyst-agent in the plan: {q['question']}" for q in over]
    return keep, assumed


@dataclass
class PlanResult:
    outcome: str  # finished | ask | failed
    classification: str = ""
    findings: dict = field(default_factory=dict)
    questions: list[dict] = field(default_factory=list)  # [{question, assumption}] asked together, most important first
    assumed: list[str] = field(default_factory=list)  # questions over the limit, turned into assumptions
    trace: list[dict] = field(default_factory=list)
    error: str = ""

    @property
    def question(self) -> str:  # the first question (older callers)
        return self.questions[0]["question"] if self.questions else ""


def reference_note(ref: str) -> str:
    """How analyst-agent may learn from the app a reference ask points at (see skills/clean_room.md)."""
    ref = " ".join((ref or "").split())[:300]  # typed by a person: one line, bounded
    if is_external_reference(ref):
        return (
            f"Reference ask: build like an EXTERNAL app ({ref}). We have no access to its code and you cannot open "
            "the link. Work only from what the requester described and Platform' own docs; do not call the reference "
            "tools. If that is not enough to define the behaviour, ask the stakeholder (screens, steps, rules)."
        )
    return (
        f"Reference ask: build like the INTERNAL app '{ref}'. A read-only clone may be available: study its behaviour "
        f"with search_reference / read_reference_file (app='{ref}'), clean room (behaviour only, no code or wording)."
    )


def qa_text(qa: list[dict]) -> str:
    lines = []
    for i, x in enumerate(qa, 1):
        if x.get("answer"):
            a = x["answer"]
        elif x.get("answered_at") and x.get("assumption"):
            a = f"(not answered: use your assumption: {x['assumption']})"
        elif x.get("answered_at"):
            a = "(not answered)"
        else:
            a = "(no answer yet)"
        lines.append(f"Q{i} (round {x.get('round') or 1}): {x['question']}\nA{i}: {a}")
    return "\n".join(lines)


def request_context(r: Request) -> str:
    parts = [
        f"Request {r.id} · source: {r.source} · requester: {r.requester or 'unknown'}"
        f"{' <' + r.requester_email + '>' if r.requester_email else ''} · received: {r.received_at}",
        f"Title: {r.title}",
    ]
    if r.reference_app:
        parts.append(reference_note(r.reference_app))
    if r.extra.get("type_confirmed") and r.request_type:
        parts.append(f"A human confirmed the request type in triage: {r.request_type}. Use this classification.")
    parts.append(untrusted("REQUEST", r.text))
    files = attachments_section(r.extra)
    if files:
        parts.append(files)
    if r.stakeholder_qa:
        parts.append("Your questions and the human's answers so far:\n" + untrusted("STAKEHOLDER ANSWERS", qa_text(r.stakeholder_qa)))
    if r.assumptions:
        parts.append("Assumptions already made for this request (keep them unless an answer or a reviewer comment says otherwise):\n"
                     + "\n".join(f"- {a}" for a in r.assumptions))
    if r.repro:
        parts.append("Testing agent (testing-agent) result:\n" + untrusted("REPRO RESULT", json.dumps(r.repro, indent=1)))
    if r.comments:
        c = "\n".join(f"- (rev {x['revision']}) {x['text']}" for x in r.comments)
        parts.append(
            "Reviewer comments on earlier drafts (from the human reviewer; address them in this revision):\n" + c
        )
        if r.findings:
            parts.append("Your previous findings:\n" + untrusted("PREVIOUS FINDINGS", json.dumps(r.findings, indent=1)))
    return "\n\n".join(parts)


class Planner:
    def __init__(self, llm: LLM, prompts: AnaPrompts, toolbox: Toolbox, max_steps: int, activity: ActivityLog | None = None,
                 max_questions: int = 10, rounds_left: int = 1, epic_context: str = "",
                 memory: ResearchMemory | None = None, lessons: str = "", keep_full_steps: int = 3,
                 old_result_chars: int = 600, repo_map_chars: int = 3500):
        self.llm, self.prompts, self.toolbox, self.max_steps = llm, prompts, toolbox, max_steps
        self.memory = memory or ResearchMemory()  # what earlier passes of this request already found (see research.py)
        self.keep_full_steps, self.old_result_chars = max(1, keep_full_steps), max(200, old_result_chars)
        self.trace: list[dict] = []  # the steps of the latest build(), also readable after an error
        self.activity = activity or ActivityLog()
        self.max_questions, self.rounds_left = max_questions, rounds_left
        self.can_ask = rounds_left > 0 and max_questions > 0
        self.contract = LOOP_CONTRACT.replace("{tools}", toolbox.describe()).replace("{ask_rule}", ask_rule(max_questions, rounds_left))
        if epic_context and self.can_ask:
            self.contract += "\n" + epic_context
        off = toolbox.unavailable()
        if off:
            self.contract += "\n\nNot available in this setup (do not call): " + "; ".join(f"{n} ({why})" for n, why in off.items())
        repo_map = toolbox.repo_map(repo_map_chars)
        if repo_map:
            self.contract += (
                "\n\n## Product repo map (folders only, with file counts)\nThis is the layout of the repo: do not spend a step "
                "listing it. Start with search_repo (use 'path' to search one folder) or read_repo_file; use list_repo_dir only "
                "for the inside of one folder.\n" + repo_map)
        if lessons:
            self.contract += "\n\n" + lessons
        self.system = ""  # set per request in build(): only the prompt files this request needs
        self.used: list[str] = []

    def _turn_message(self, context: str, trace: list[dict], steps_left: int) -> str:
        old = len(trace) - self.keep_full_steps  # older results are cut: they are sent again on every later turn

        def shown(i: int, result: str) -> str:
            if i >= old or len(result) <= self.old_result_chars:
                return result
            return (result[: self.old_result_chars]
                    + f"\n…[older result shortened, {len(result) - self.old_result_chars} more characters; to see more, read "
                      "another start_line or search with other words]")

        history = "\n\n".join(
            f"Step {i + 1}: {json.dumps(t['call'])}\nResult:\n{untrusted('TOOL RESULT', shown(i, t['result']))}"
            for i, t in enumerate(trace)
        )
        last = ("This is your LAST step: you must respond with action 'finish' (or 'ask_stakeholder')." if self.can_ask
                else "This is your LAST step: you must respond with action 'finish'.")
        tail = f"Steps left: {steps_left}. " + (last if steps_left <= 1 else "Pick the next action.")
        prior = self.memory.prior_text()
        return f"{context}\n\n" + (prior + "\n\n" if prior else "") + f"## Steps so far\n{history or '(none yet)'}\n\n{tail}"

    def build(self, r: Request) -> PlanResult:
        context = request_context(r)
        trace: list[dict] = []
        self.trace = trace
        classification = r.request_type
        fixed = bool(r.extra.get("type_confirmed") and r.request_type in REQUEST_TYPES)
        bad_outputs = 0
        act, rid = self.activity, r.id
        guidance, self.used = self.prompts.for_request("plan", r)
        self.system = guidance + "\n\n" + self.contract
        act.note(rid, "read", "Read her guidance for this request", ", ".join(self.used))
        for step in range(self.max_steps):
            think = act.start(rid, "think", "Thinking", f"Step {step + 1} of at most {self.max_steps}")
            try:
                raw = self.llm.complete(self.system, self._turn_message(context, trace, self.max_steps - step))
            except Exception as e:
                act.fail(think, f"The language model call failed: {e}")
                raise
            data = parse_json_object(raw)
            if data is not None:
                nxt = data.get("action")
                why = str(data.get("thought") or "")
                if nxt == "finish":
                    why = why or "She has enough to write the plan."
                elif nxt == "ask_stakeholder":
                    why = why or "She needs information that is not in any source."
                act.done(think, why or f"Step {step + 1}")
            else:
                act.fail(think, "The reply was not in the expected format; she tries again.")
            if data is None:
                bad_outputs += 1
                self.memory.learn("bad_json")
                trace.append({"call": {"action": "invalid"}, "result": "ERROR: reply was not a JSON object. Follow the protocol."})
                if bad_outputs >= 3:
                    return PlanResult("failed", classification, trace=trace, error=f"LLM kept returning non-JSON: {raw[:200]}")
                continue
            if data.get("classification") in REQUEST_TYPES and not fixed:
                classification = data["classification"]
            action = data.get("action")
            if action == "finish":
                if classification not in REQUEST_TYPES:
                    trace.append({"call": data, "result": "ERROR: finish needs classification feature|change|bug|question."})
                    continue
                findings = {k: v for k, v in data.items() if k not in ("action", "thought")}
                act.note(rid, "done", "Finished researching", str(data.get("summary") or "")[:300])
                return PlanResult("finished", classification, findings=findings, trace=trace)
            if action == "ask_stakeholder":
                if not self.can_ask:
                    trace.append({"call": {"action": "ask_stakeholder"}, "result": (
                        "ERROR: you cannot ask questions any more for this request (the question rounds are used up). "
                        "Do not ask again: decide with reasonable assumptions and list them under 'assumptions' when you finish.")})
                    act.note(rid, "think", "Wanted to ask more questions; not allowed, so she assumes instead")
                    continue
                questions, assumed = clean_questions(data, self.max_questions)
                if questions:
                    return PlanResult("ask", classification, questions=questions, assumed=assumed, trace=trace)
                trace.append({"call": {"action": "ask_stakeholder"},
                              "result": "ERROR: no question given. Use 'questions': [{question, assumption}]."})
                continue
            if action == "tool":
                name, args = data.get("tool", ""), data.get("args") or {}
                args = args if isinstance(args, dict) else {}
                kind, line = tool_text(name, args)
                call = {"tool": name, "args": args, "thought": data.get("thought", "")}
                skip = self.memory.check(name, args, step + 1)
                if skip:  # already done, already found or already failed: not run again, not a failure
                    why, text = skip
                    if why == "cached":
                        act.note(rid, kind, f"Reused what she already found: {line}", "Not looked up again")
                    else:
                        act.note(rid, "think", f"Skipped a repeat: {line}",
                                 "Already tried" + (" in an earlier pass" if why == "dead" else " in this pass"))
                    trace.append({"call": call, "result": text})
                    continue
                tid = act.start(rid, kind, line)
                result = self.toolbox.call(name, args)
                ok, summary = result_summary(result)
                (act.done if ok else act.fail)(tid, summary)
                self.memory.record(name, args, result, step + 1)
                log.info("[%s] tool %s %s -> %d chars", r.id, name, args, len(result))
                trace.append({"call": call, "result": result})
                continue
            trace.append({"call": data, "result": "ERROR: unknown action. Use tool, ask_stakeholder or finish."})
        self.memory.learn("out_of_steps", n=max(3, self.max_steps - 3))
        return PlanResult("failed", classification, trace=trace, error=f"Plan not complete after {self.max_steps} steps")
