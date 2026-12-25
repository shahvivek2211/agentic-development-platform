"""The investigation loop.

Each turn the model picks ONE action: a read-only tool, ask its questions, or finish. The loop runs until the
cause or the plan is clear, or DITA_MAX_LOOP_STEPS is reached. It never writes anything: its tools read through
the read-only login only (see tools.py). Its questions go to a human in Agentic Development Platform.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from data_agent.models import SCRIPT_KINDS, Request
from data_agent.prompts import DitaPrompts, clean_questions, parse_json_object, qa_text, untrusted
from data_agent.tools import Toolbox
from inbox_agent.llm import LLM
from inbox_agent.runs import ActivityLog

log = logging.getLogger(__name__)

OUTCOMES = ("findings", "script", "code_bug")

LOOP_CONTRACT = """
## Agent loop protocol (required)
You are in a loop. Each turn, respond with ONLY one JSON object (no prose, no code fences), one of:

1. Use one read-only tool:
{"thought": "<one sentence>", "action": "tool", "tool": "<tool name>", "args": {...}}

2. Ask your questions (pauses the request until a human answers them in Agentic Development Platform; nobody else is
   contacted). {ask_rule}
{"thought": "<one sentence>", "action": "ask_stakeholder",
 "questions": [{"question": "<clear, self-contained question>", "assumption": "<what you will assume if it is left unanswered>"}, ...]}

3. Finish, when the cause or the plan is clear:
{"action": "finish",
 "outcome": "findings | script | code_bug",
 "summary": "<2-4 sentences: what is being asked and what you found>",
 "findings": ["<fact learned, with its evidence: table, query, numbers>", ...],
 "answer": "<outcome findings: the answer in plain language, with the numbers and where they come from>",
 "script_kind": "<outcome script: query | function | index | schema | data_fix | pipeline | migration>",
 "database": "<outcome script: the ONE database the script is for (a migration: the TARGET database)>",
 "source_database": "<outcome script, migration only: the database the tables are copied FROM>",
 "script_goal": "<outcome script: exactly what the script must do, tables and columns by name>",
 "bug_title": "<outcome code_bug: one line>",
 "bug_details": "<outcome code_bug: what the data shows, which application behavior is wrong, how to reproduce>",
 "assumptions": ["<each thing you assumed instead of asking, and why it is a reasonable default>", ...],
 "open_questions": ["<anything the reviewer should decide>", ...]}

How to choose the outcome:
- findings: the ask only needs an answer or an explanation; nothing has to change (also: a number, a list, a check).
- script: something has to be written. query = a SELECT the person will run or schedule; function = a function / procedure /
  view; index = create or drop an index; schema = tables, columns, constraints; data_fix = UPDATE / DELETE / INSERT of wrong
  data; pipeline = a change to how data is loaded or transformed (give the SQL part); migration = copy tables from one
  database into another (for example SQL Server -> PostgreSQL): look at EVERY source table with describe_table and note its
  row count with run_query (SELECT COUNT(*)), because the target structure and the type mapping are drafted from what you saw.
- code_bug: the data is wrong BECAUSE the application or a job is wrong, so fixing the data alone would not last. Report it;
  do not fix the data in that case unless the request says to repair what is already wrong too (then it is a script and
  you also mention the bug in 'open_questions').
One script is for ONE database (a migration reads one source database and writes one target database: database = the target).
If two databases need changes, finish with the most important one and list the other in 'open_questions'.

Available tools:
{tools}
"""


def ask_rule(max_questions: int, rounds_left: int) -> str:
    if rounds_left <= 0 or max_questions <= 0:
        return ("NOT AVAILABLE for this request: your questions were already asked (or asking is switched off). Do not "
                "ask again. Decide anything unclear with a reasonable assumption and list it under 'assumptions' when you finish.")
    return (f"Ask only when the work cannot be done without information that is not in any database or doc. Ask EVERYTHING in this ONE "
            f"message, most important first, at most {max_questions} questions: you have {rounds_left} question round"
            f"{'s' if rounds_left != 1 else ''} left for this request (rework included). Look in the databases first, so you ask once. "
            "For each question give the assumption you will use if it is left unanswered.")


def tool_text(name: str, args: dict) -> tuple[str, str]:
    """(activity kind, plain-language line) for a tool call, shown live in Agentic Development Platform. Never shows SQL results."""
    a = args or {}
    db = str(a.get("database") or "the database")
    q = " ".join(str(a.get("query") or a.get("table") or "").split())[:80]
    lines = {
        "list_databases": ("list", "Listing the databases she may read"),
        "search_schema": ("search", f"Searching {db} for tables and columns named “{q}”"),
        "describe_table": ("read", f"Reading the columns of {q} in {db}"),
        "list_indexes": ("read", f"Looking at the indexes on {q} in {db}"),
        "run_query": ("query", f"Running a read-only query on {db}"),
        "explain_query": ("query", f"Checking the query plan on {db}"),
    }
    return lines.get(name, ("tool", f"Using {name}"))


def result_summary(result: str) -> tuple[bool, str]:
    r = result or ""
    if r.startswith("ERROR"):
        return False, r[6:].strip()[:160] or "Failed"
    n = len([ln for ln in r.splitlines() if ln.strip()])
    return True, f"{n} line{'s' if n != 1 else ''}"


@dataclass
class PlanResult:
    outcome: str  # finished | ask | failed
    findings: dict = field(default_factory=dict)
    questions: list[dict] = field(default_factory=list)
    assumed: list[str] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    error: str = ""


def request_context(r: Request, databases: str) -> str:
    parts = [
        f"Request {r.id} · source: {r.source} · requester: {r.requester or 'unknown'}"
        f"{' <' + r.requester_email + '>' if r.requester_email else ''} · received: {r.received_at}",
        f"Title: {r.title}",
    ]
    if r.request_type or r.database:
        hint = f"Hint from triage (a person may be wrong): kind = {r.request_type or 'not given'}, database = {r.database or 'not given'}"
        parts.append(hint + (f", source database (copy FROM) = {r.source_database}." if r.source_database else "."))
    parts.append(untrusted("REQUEST", r.text))
    parts.append("Databases you may read:\n" + databases)
    if r.stakeholder_qa:
        parts.append("Your questions and the human's answers so far:\n" + untrusted("STAKEHOLDER ANSWERS", qa_text(r.stakeholder_qa)))
    if r.assumptions:
        parts.append("Assumptions already made (keep them unless an answer or a reviewer comment says otherwise):\n"
                     + "\n".join(f"- {a}" for a in r.assumptions))
    if r.comments:
        parts.append("Reviewer comments on your earlier draft (from the human reviewer; address them now):\n"
                     + "\n".join(f"- (rev {x['revision']}) {x['text']}" for x in r.comments))
        if r.findings:
            parts.append("Your previous findings:\n" + untrusted("PREVIOUS FINDINGS", json.dumps(r.findings, indent=1)))
    return "\n\n".join(parts)


class Planner:
    def __init__(self, llm: LLM, prompts: DitaPrompts, toolbox: Toolbox, max_steps: int, activity: ActivityLog | None = None,
                 max_questions: int = 10, rounds_left: int = 1):
        self.llm, self.prompts, self.toolbox, self.max_steps = llm, prompts, toolbox, max_steps
        self.activity = activity or ActivityLog()
        self.max_questions, self.rounds_left = max_questions, rounds_left
        self.can_ask = rounds_left > 0 and max_questions > 0
        self.contract = LOOP_CONTRACT.replace("{tools}", toolbox.describe()).replace("{ask_rule}", ask_rule(max_questions, rounds_left))
        self.system = ""
        self.used: list[str] = []

    def _turn_message(self, context: str, trace: list[dict], steps_left: int) -> str:
        history = "\n\n".join(f"Step {i + 1}: {json.dumps(t['call'])}\nResult:\n{untrusted('TOOL RESULT', t['result'])}" for i, t in enumerate(trace))
        last = ("This is your LAST step: respond with action 'finish' (or 'ask_stakeholder')." if self.can_ask
                else "This is your LAST step: respond with action 'finish'.")
        tail = last if steps_left <= 1 else "Pick the next action."
        return f"{context}\n\n## Steps so far\n{history or '(none yet)'}\n\nSteps left: {steps_left}. {tail}"

    def build(self, r: Request) -> PlanResult:
        context = request_context(r, self.toolbox.list_databases())
        trace: list[dict] = []
        bad_outputs = 0
        act, rid = self.activity, r.id
        guidance, self.used = self.prompts.for_step("investigate")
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
            if data is None:
                act.fail(think, "The reply was not in the expected format; she tries again.")
                bad_outputs += 1
                trace.append({"call": {"action": "invalid"}, "result": "ERROR: reply was not a JSON object. Follow the protocol."})
                if bad_outputs >= 3:
                    return PlanResult("failed", trace=trace, error=f"The model kept returning non-JSON: {raw[:200]}")
                continue
            action = data.get("action")
            act.done(think, str(data.get("thought") or "") or ("She has what she needs." if action == "finish" else f"Step {step + 1}"))
            if action == "finish":
                outcome = str(data.get("outcome") or "").strip().lower()
                if outcome not in OUTCOMES:
                    trace.append({"call": data, "result": "ERROR: finish needs outcome findings | script | code_bug."})
                    continue
                if outcome == "script" and (str(data.get("script_kind") or "") not in SCRIPT_KINDS or not str(data.get("database") or "").strip()):
                    trace.append({"call": data, "result": f"ERROR: outcome script needs script_kind ({' | '.join(SCRIPT_KINDS)}) and database."})
                    continue
                if outcome == "script" and data.get("script_kind") == "migration" and not str(data.get("source_database") or "").strip():
                    trace.append({"call": data, "result": "ERROR: a migration needs source_database (where the tables come from) "
                                                          "and database (the target)."})
                    continue
                findings = {k: v for k, v in data.items() if k not in ("action", "thought")}
                act.note(rid, "done", "Finished investigating", str(data.get("summary") or "")[:300])
                return PlanResult("finished", findings=findings, trace=trace)
            if action == "ask_stakeholder":
                if not self.can_ask:
                    trace.append({"call": {"action": "ask_stakeholder"}, "result": (
                        "ERROR: you cannot ask questions any more for this request. Do not ask again: decide with reasonable "
                        "assumptions and list them under 'assumptions' when you finish.")})
                    act.note(rid, "think", "Wanted to ask more questions; not allowed, so she assumes instead")
                    continue
                questions, assumed = clean_questions(data, self.max_questions)
                if questions:
                    return PlanResult("ask", questions=questions, assumed=assumed, trace=trace)
                trace.append({"call": {"action": "ask_stakeholder"}, "result": "ERROR: no question given."})
                continue
            if action == "tool":
                name, args = data.get("tool", ""), data.get("args") or {}
                args = args if isinstance(args, dict) else {}
                kind, line = tool_text(name, args)
                tid = act.start(rid, kind, line)
                result = self.toolbox.call(name, args)
                ok, summary = result_summary(result)
                (act.done if ok else act.fail)(tid, summary)
                log.info("[%s] tool %s -> %d chars", r.id, name, len(result))
                trace.append({"call": {"tool": name, "args": args, "thought": data.get("thought", "")}, "result": result})
                continue
            trace.append({"call": data, "result": "ERROR: unknown action. Use tool, ask_stakeholder or finish."})
        return PlanResult("failed", trace=trace, error=f"The investigation was not complete after {self.max_steps} steps")
