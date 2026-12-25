"""Plain-code checks on a drafted script. Nothing is executed (a query is only tried on the read-only login).
No model is involved here, so a model that is wrong
or has been talked into something cannot talk its way past these.

`check_script` sets `draft.errors` (the script cannot be approved until they are gone) and adds review flags.
`try_query_read_only` is the only test: a query is tried on the READ-ONLY login. data-agent never runs a script that changes anything.
"""

from __future__ import annotations

import hashlib

from data_agent.config import DitaSettings
from data_agent.connectors import ConnectionMissing, DataLogins
from data_agent.models import SCRIPT_KINDS, ScriptDraft
from data_agent.sqlsafe import (
    UnsafeSQL,
    check_read_only,
    classify,
    has_where,
    is_destructive_ddl,
    mask_value,
    masked_columns,
    object_kind,
    split_statements,
    strip_concurrently,
    uses_concurrently,
)

MAX_SCRIPT_CHARS = 100_000


def digest(sql: str) -> str:
    return hashlib.sha256((sql or "").encode("utf-8")).hexdigest()


def _add(lst: list[str], text: str) -> None:
    if text not in lst:
        lst.append(text)


def check_script(d: ScriptDraft, s: DitaSettings) -> ScriptDraft:
    """Fill `d.errors` and add review flags. Starts from scratch every time it is called."""
    errors: list[str] = []
    flags = [f for f in d.review_flags if not f.startswith("[check] ")]  # keep the model's own flags, redo ours
    new_flags: list[str] = []

    if d.kind not in SCRIPT_KINDS:
        errors.append(f"Unknown script kind '{d.kind}'.")
    spec = s.database(d.database)
    if not spec:
        errors.append(f"Unknown database '{d.database}'. Known: {', '.join(s.dita_database_names) or 'none'}.")
    if not (d.up_sql or "").strip():
        errors.append("The script is empty.")
    if len(d.up_sql or "") + len(d.rollback_sql or "") + len(d.backup_sql or "") > MAX_SCRIPT_CHARS:
        errors.append("The script is too long to review safely. Split the request.")

    up = split_statements(d.up_sql)
    if d.kind == "query":
        try:
            check_read_only(d.up_sql)
        except UnsafeSQL as e:
            errors.append(f"A query must be one read-only statement: {e}")
    else:
        for st in up:
            c, head = classify(st), " ".join(st.split())[:60]
            if c == "permission":
                errors.append(f"data-agent never changes permissions ({head}). Ask the database owner.")
            elif c == "destructive":
                errors.append(f"Not allowed: {head}. TRUNCATE and dropping a database, schema, user or role are never drafted.")
            elif c == "read":
                _add(new_flags, f"[check] A plain SELECT is part of the script ({head}); it changes nothing.")
            if d.kind == "index" and c in ("ddl", "dml") and object_kind(st) != "index":
                errors.append(f"An index script may only create or drop indexes, but it contains: {head}")
            if d.kind == "function" and c == "ddl" and object_kind(st) not in ("function", "view"):
                errors.append(f"A function script may only create or change functions, procedures and views, but it contains: {head}")
            if d.kind == "migration" and c == "dml":
                errors.append(f"A migration script creates the empty tables only; data-agent copies the rows herself. It contains: {head}")
            if d.kind == "data_fix":
                if c == "ddl":
                    errors.append(f"A data fix changes rows only, but it contains DDL: {head}")
                if c == "dml" and classify(st) == "dml" and st.lstrip().lower().startswith(("update", "delete")) and not has_where(st):
                    errors.append(f"UPDATE / DELETE without WHERE would touch every row: {head}")
            if is_destructive_ddl(st):
                _add(new_flags, f"[check] Drops something ({head}). Confirm that nothing uses it and that the rollback can recreate it.")
        if d.kind in ("function", "index", "schema", "pipeline") and any(classify(x) == "dml" for x in up):
            _add(new_flags, "[check] The script also changes data. Review the rows it touches.")
        # rollback
        rb = split_statements(d.rollback_sql)
        if not rb:
            errors.append("There is no rollback script. Every change needs one.")
        elif any(classify(x) in ("permission", "destructive") for x in rb):
            errors.append("The rollback script contains a statement that is never allowed (permissions, TRUNCATE, dropping a database or schema).")
        # backup
        if d.kind == "data_fix":
            bk = split_statements(d.backup_sql)
            if not bk:
                errors.append("A data fix needs a backup statement that copies the rows it will change (it runs first, in the same transaction).")
            elif any(classify(x) not in ("ddl", "dml") or (classify(x) == "dml" and x.lstrip().lower().startswith(("update", "delete"))) for x in bk):
                errors.append("The backup may only create a copy of the rows (CREATE TABLE ... AS SELECT, or INSERT ... SELECT).")
            _add(new_flags, "[check] Data change: verify the row count (data-agent cannot run it to count; verify queries should count them) "
                            "and that the backup covers all of them.")
        if uses_concurrently(d.up_sql):
            _add(new_flags, "[check] CONCURRENTLY runs outside a transaction: it cannot be rolled back automatically, "
                            "and it must be applied statement by statement.")

    for v in d.verify_sql:
        try:
            check_read_only(v)
        except UnsafeSQL as e:
            errors.append(f"A verification query must be read-only: {e}")

    d.errors = errors
    d.review_flags = [*new_flags, *flags]
    return d


def _sample(res_rows, columns, patterns, limit=5):
    hide = masked_columns(columns, patterns)
    return [[mask_value(v, i in hide) for i, v in enumerate(r)] for r in res_rows[:limit]]


NOT_RUN = ("data-agent runs nothing: she only has read-only access to the databases. The script was checked by rules, not executed. "
           "A person runs it after review, on a test copy first.")


def try_query_read_only(d: ScriptDraft, s: DitaSettings, logins: DataLogins | None = None) -> dict:
    """The only 'test' data-agent does: a QUERY (kind "query") is tried on the READ-ONLY login with a small row cap, so the reviewer
    sees that it runs and a masked sample. Everything else is not executed at all. Returns the dry_run-shaped result
    {ran, ok, reason?, up, rollback, rollback_ok, verify, error}. Never raises."""
    if d.errors:
        return {"ran": False, "ok": False, "reason": "Not checked: the script has errors that must be fixed first."}
    if d.kind != "query":
        return {"ran": False, "ok": None, "reason": NOT_RUN}
    logins = logins or DataLogins(s)
    try:
        stmt = check_read_only(d.up_sql)
        conn = logins.read(d.database)
    except UnsafeSQL as e:
        return {"ran": False, "ok": False, "reason": f"Not tried: {e}"}
    except (KeyError, ConnectionMissing) as e:
        return {"ran": False, "ok": None, "reason": f"Not tried: {str(e).strip(chr(39) + chr(34))}. {NOT_RUN}"}
    out: dict = {"ran": True, "ok": True, "mode": "read-only", "up": [], "rollback": [], "rollback_ok": None, "verify": [], "error": ""}
    try:
        res = conn.query(strip_concurrently(stmt), (), 5)
        out["up"].append({"sql": stmt[:300], "ok": True, "rowcount": len(res.rows), "error": "", "ms": 0, "columns": res.columns,
                          "rows": _sample(res.rows, res.columns, s.dita_masked_list)})
    except Exception as e:  # noqa: BLE001 - the database's message tells the reviewer what is wrong
        out["ok"], out["error"] = False, str(e).strip()[:400]
        out["up"].append({"sql": stmt[:300], "ok": False, "rowcount": None, "error": out["error"], "ms": 0})
    return out


def apply_check_to_draft(d: ScriptDraft, result: dict) -> None:
    d.dry_run = result
    if result.get("ran") and not result.get("ok"):
        d.errors.append(f"The query failed on the read-only login: {result.get('error') or 'see the details'}")
    elif not result.get("ran"):
        _add(d.review_flags, "[check] " + (result.get("reason") or NOT_RUN))
