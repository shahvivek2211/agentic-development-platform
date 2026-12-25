"""Writes the SQL for a request after the investigation: one model call, then the plain-code checks (a query is also
tried on the read-only login). If a check fails, the model gets the errors and another try (at most DRAFT_ATTEMPTS).
Nothing is ever executed here that could change a database: the result waits for a human (see agent.py)."""

from __future__ import annotations

import json
import logging

from data_agent.checks import apply_check_to_draft, check_script, try_query_read_only
from data_agent.config import DitaSettings
from data_agent.connectors import DataLogins
from data_agent.migration import check_migration, normalize_mapping
from data_agent.models import Request, ScriptDraft
from data_agent.prompts import DitaPrompts, parse_json_object, untrusted
from data_agent.tools import Toolbox
from inbox_agent.llm import LLM
from inbox_agent.runs import ActivityLog

log = logging.getLogger(__name__)

DRAFT_ATTEMPTS = 3

DRAFT_CONTRACT = """
## Output contract (required)
Respond with ONLY one JSON object (no prose, no code fences):
{"title": "<short title for the review, e.g. 'Index on orders(customer_id, created_at)'>",
 "summary": "<3-5 sentences for a reviewer: what the script does, why, and what it affects>",
 "up_sql": "<the script: the statements, separated by semicolons. For a query: the one SELECT>",
 "rollback_sql": "<statements that undo up_sql exactly. Empty only for a query>",
 "backup_sql": "<data_fix only: statements that copy the rows up_sql will change into a backup table,
                 e.g. CREATE TABLE bak_<name>_<yyyymmdd> AS SELECT ... WHERE <same condition>>",
 "verify_sql": ["<read-only SELECT that shows the result is right, e.g. counts before / after>", ...],
 "risks": ["<what could go wrong: locks, long runtime, rows affected, who is affected>", ...],
 "review_flags": ["<anything the reviewer must look at first>", ...],
 "assumptions": ["<each thing you assumed, and why>", ...]}
Rules: write for the dialect named below; use the exact table and column names you saw in the investigation; never invent a
column. Every UPDATE / DELETE has a WHERE. No GRANT / REVOKE, no TRUNCATE. For a function: CREATE OR REPLACE where the dialect
allows it. For an index: name it idx_<table>_<columns>; say in 'risks' how long it may take and whether it locks writes.
Personal columns are masked in what you saw: never copy personal data into a script or a backup name.
"""

MIGRATION_CONTRACT = """
## Migration (script kind "migration"): extra output, and what the fields mean here
You move tables from a SOURCE database into the TARGET database (the target is the one 'up_sql' runs on).
data-agent then generates, with plain code, a copy script that a PERSON runs (it copies the rows and checks counts and
checksums). Nothing runs automatically. So:
- 'up_sql' = CREATE TABLE statements (and the indexes / constraints worth having) in the TARGET dialect, STRUCTURE ONLY.
  No INSERT, UPDATE or DELETE: rows are copied by the generated copy script, not by your script. Every target table must be created new:
  never write into a table that already exists.
- 'rollback_sql' = DROP TABLE of every table 'up_sql' creates (and nothing else).
- 'migration' = the plan the copy step follows. Use the exact source names you saw with describe_table:
  {"tables": [{"source": "dbo.Metric", "target": "public.metric",
               "columns": [{"source": "MetricId", "target": "metric_id", "source_type": "int", "target_type": "integer"}, ...],
               "verify": "checksum"}]}
  List EVERY column you want copied, in the order of the target table. 'verify' is "checksum" (default) or "count" (use count
  only when values cannot compare exactly, e.g. float, money, xml, time zones). Plain names only: letters, digits, _ and $.
- Translate the types for the target dialect (see the type mapping playbook) and say each non-obvious choice in 'assumptions'.
- 'verify_sql' = read-only checks on the TARGET after the copy (for example counts, min / max of a key).
"""


def _trace_text(trace: list[dict], budget: int = 9000) -> str:
    parts, used = [], 0
    for i, t in enumerate(trace):
        call = t.get("call", {})
        if not call.get("tool"):
            continue
        res = str(t.get("result", ""))[:1500]
        block = f"Step {i + 1}: {call.get('tool')} {json.dumps(call.get('args', {}))[:300]}\n{res}"
        if used + len(block) > budget:
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts) or "(no tool results)"


class ScriptDrafter:
    def __init__(self, llm: LLM, prompts: DitaPrompts, s: DitaSettings, toolbox: Toolbox | None = None, logins: DataLogins | None = None,
                 activity: ActivityLog | None = None):
        self.llm, self.prompts, self.s = llm, prompts, s
        self.logins = logins or DataLogins(s)
        self.toolbox = toolbox
        self.activity = activity or ActivityLog()
        self.used: list[str] = []

    def draft(self, r: Request) -> ScriptDraft:
        f = r.findings
        kind, db = str(f.get("script_kind", "")), str(f.get("database", "")).strip()
        spec = self.s.database(db)
        guidance, self.used = self.prompts.for_step("draft", kind)
        src_name = str(f.get("source_database", "")).strip() or r.source_database
        src_spec = self.s.database(src_name) if src_name else None
        system = f"{guidance}\n\n{DRAFT_CONTRACT}" + (f"\n{MIGRATION_CONTRACT}" if kind == "migration" else "")
        system += f"\nDialect: {spec.kind if spec else 'unknown'}. Script kind: {kind}. Database: {db}."
        if kind == "migration":
            system += (f"\nSOURCE database: {src_name or 'unknown'} (dialect {src_spec.kind if src_spec else 'unknown'}). "
                       f"TARGET database: {db} (dialect {spec.kind if spec else 'unknown'}).")
        base = [
            f"Request {r.id}: {r.title}",
            untrusted("REQUEST", r.text),
            "What the investigation found (your own earlier notes):\n"
            + untrusted("FINDINGS", json.dumps({k: v for k, v in f.items() if k != "answer"}, indent=1)),
            "What you saw in the database:\n" + untrusted("TOOL RESULTS", _trace_text(r.trace)),
        ]
        if r.comments:
            notes = "\n".join(f"- (rev {x['revision']}) {x['text']}" for x in r.comments)
            base.append("Reviewer comments on your earlier draft (address them):\n" + notes)
        act, rid = self.activity, r.id
        errors: list[str] = []
        draft = ScriptDraft(kind, db, r.title)
        for attempt in range(1, DRAFT_ATTEMPTS + 1):
            msg = "\n\n".join(base)
            if errors:
                msg += "\n\nYour previous draft failed these checks. Fix them and answer again:\n" + "\n".join(f"- {e}" for e in errors)
            step = act.start(rid, "write", "Writing the SQL" if attempt == 1 else f"Fixing the SQL (try {attempt})")
            try:
                raw = self.llm.complete(system, msg)
            except Exception as e:
                act.fail(step, f"The language model call failed: {e}")
                raise
            data = parse_json_object(raw)
            if data is None:
                act.fail(step, "The reply was not in the expected format")
                errors = ["The reply was not a JSON object. Follow the output contract."]
                continue
            draft = ScriptDraft(
                kind=kind, database=db, title=str(data.get("title") or r.title)[:200], summary=str(data.get("summary") or ""),
                up_sql=str(data.get("up_sql") or "").strip(), rollback_sql=str(data.get("rollback_sql") or "").strip(),
                backup_sql=str(data.get("backup_sql") or "").strip(),
                verify_sql=[str(x) for x in (data.get("verify_sql") or []) if str(x).strip()][:6],
                risks=[str(x) for x in (data.get("risks") or [])][:10], review_flags=[str(x) for x in (data.get("review_flags") or [])][:10],
                assumptions=[str(x) for x in (data.get("assumptions") or [])][:10],
            )
            if kind == "migration":
                draft.source_database = src_name
                draft.migration = normalize_mapping(data.get("migration"))
            act.done(step, f"{len(draft.up_sql)} characters of SQL")
            check_script(draft, self.s)
            if kind == "migration":
                check_migration(draft, self.s, self.logins)  # plain code: real tables, columns, row counts, size limit
            if not draft.errors:
                t = act.start(rid, "check", f"Checking the script (nothing is executed on {db})")
                result = try_query_read_only(draft, self.s, self.logins)
                apply_check_to_draft(draft, result)
                (act.done if not result.get("ran") or result.get("ok") else act.fail)(
                    t, result.get("reason") or ("Query runs on the read-only login" if result.get("ok") else str(result.get("error"))[:160]))
            if not draft.errors:
                return draft
            errors = list(draft.errors)
            act.note(rid, "think", "The checks found problems; she corrects the script", "; ".join(errors)[:300], status="done")
        return draft  # still has errors: the reviewer sees them, and approval is refused until a rework fixes them
