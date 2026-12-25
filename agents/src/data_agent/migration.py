"""Migration: plan the copy of tables from one database into another (for example Reporting Store on SQL Server -> Product on
PostgreSQL). data-agent NEVER runs the migration. She reads, drafts and hands over; a person reviews and runs it.

* The MODEL drafts the plan: `up_sql` (CREATE TABLE ... for the TARGET dialect, structure only, no rows), a `rollback_sql`
  (drop what up_sql created) and a table / column mapping with the type translation.
* PLAIN CODE (this module, no model, READ-ONLY login on the source only):
    - `check_migration`    checks the plan against the real source (tables and columns exist, row counts) and the target
                           (the new tables must not exist yet),
    - `render_copy_script` turns the checked plan into a standalone Python script a PERSON runs: it copies the rows, compares
                           row counts and checksums, and by default ROLLS BACK (run it first against a test copy of the
                           target; add --commit to keep the rows).
* Identifiers (table and column names) come from the model, so they are checked against a strict pattern and against the
  real schema before they are put into any SQL; values are only ever bound parameters. The model never sees the rows.
* data-agent holds no write login to any database, so nothing here can change one.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal

from data_agent.config import DitaSettings
from data_agent.connectors import ConnectionMissing, DataLogins, _datetimeoffset
from data_agent.models import ScriptDraft
from data_agent.sqlsafe import masked_columns, split_statements

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,127}$")
MAX_TABLES = 50
MAX_COLUMNS = 300
BATCH = 1000
MASK64 = (1 << 64) - 1
# Source types whose values do not compare exactly between engines (rounding, padding, time zones, text forms): such a table
# is checked by row count only, and the review says so.
NO_CHECKSUM = re.compile(
    r"float|real|double|money|datetimeoffset|with time zone|timestamptz|xml|geograph|geometr|hierarchyid|sql_variant|json|^n?char\b", re.I)
_CREATE_TABLE = re.compile(
    r"^\s*create\s+(?:or\s+replace\s+)?(?:global\s+|local\s+)?(?:temporary\s+|temp\s+|unlogged\s+)?table\s+(?:if\s+not\s+exists\s+)?([^\s(]+)", re.I)


# ------------------------------------------------------------------------------------------------ names
def split_ident(name: str) -> list[str] | None:
    """'dbo.Metrics', '[dbo].[Metrics]' or '"public"."metrics"' -> ['dbo', 'Metrics']. None when it is not a plain
    (optionally schema-qualified) name: nothing else is ever put into SQL."""
    parts = [p.strip().strip('"').strip("[]").strip('"') for p in str(name or "").strip().split(".")]
    return parts if 1 <= len(parts) <= 2 and all(IDENT.match(p) for p in parts) else None


def quote_ident(kind: str, name: str) -> str:
    return f"[{name}]" if kind == "sqlserver" else f'"{name}"'


def qualified(kind: str, parts: list[str]) -> str:
    return ".".join(quote_ident(kind, p) for p in parts)


def normalize_mapping(raw: object) -> dict:
    """The model's table / column mapping, cut down to plain strings and sane sizes. Problems are reported by check_migration."""
    tables = []
    for t in (raw.get("tables") if isinstance(raw, dict) else None) or []:
        if not isinstance(t, dict):
            continue
        cols = []
        for c in (t.get("columns") or [])[:MAX_COLUMNS]:
            if isinstance(c, dict):
                cols.append({k: str(c.get(k) or "").strip() for k in ("source", "target", "source_type", "target_type")})
            elif isinstance(c, str):
                cols.append({"source": c.strip(), "target": c.strip(), "source_type": "", "target_type": ""})
        verify = str(t.get("verify") or "checksum").strip().lower()
        tables.append({"source": str(t.get("source") or "").strip(), "target": str(t.get("target") or "").strip(), "columns": cols,
                       "verify": verify if verify in ("checksum", "count") else "checksum"})
        if len(tables) >= MAX_TABLES + 1:
            break
    return {"tables": tables}


def created_tables(up_sql: str) -> set[str]:
    out = set()
    for st in split_statements(up_sql):
        m = _CREATE_TABLE.match(st)
        parts = split_ident(m.group(1)) if m else None
        if parts:
            out.add(parts[-1].lower())
    return out


def checksum_skip_reason(t: dict) -> str:
    """Why a table is checked by row count only ('' = checksum)."""
    if t.get("verify") == "count":
        return "count only (as planned)"
    odd = sorted({c["source_type"] for c in t.get("columns", []) if c.get("source_type") and NO_CHECKSUM.search(c["source_type"])})
    return f"count only: column types that do not compare exactly between databases ({', '.join(odd)})" if odd else ""


# ------------------------------------------------------------------------------------------------ the check (plain code)
def check_migration(d: ScriptDraft, s: DitaSettings, logins: DataLogins | None = None) -> ScriptDraft:
    """Adds errors / review flags about the migration plan. Call after checks.check_script (which resets errors and flags).
    Also stores the source row counts in d.migration["source_counts"] for the review."""
    logins = logins or DataLogins(s)
    errors, flags = [], []
    d.migration = normalize_mapping(d.migration)
    tables = d.migration["tables"]
    src_name = (d.source_database or "").strip()
    if not src_name:
        errors.append("A migration needs a source database (where the rows come from).")
    elif not s.database(src_name):
        errors.append(f"Unknown source database '{src_name}'. Known: {', '.join(s.dita_database_names) or 'none'}.")
    elif src_name.lower() == (d.database or "").lower():
        errors.append("Source and target are the same database. Use a schema change (kind schema) inside one database.")
    if not tables:
        errors.append("The migration lists no tables to copy (the 'migration.tables' mapping is empty).")
    if len(tables) > MAX_TABLES:
        errors.append(f"At most {MAX_TABLES} tables per migration request. Split the request.")
    created = created_tables(d.up_sql)
    parsed: list[tuple[dict, list[str], list[str]]] = []
    seen: set[str] = set()
    for t in tables[:MAX_TABLES]:
        sp, tp = split_ident(t["source"]), split_ident(t["target"])
        if not sp:
            errors.append(f"'{t['source'] or '(blank)'}' is not a plain table name (letters, digits, _ and $; optionally schema.table).")
        if not tp:
            errors.append(f"'{t['target'] or '(blank)'}' is not a plain target table name (letters, digits, _ and $; optionally schema.table).")
        if not sp or not tp:
            continue
        if ".".join(tp).lower() in seen:
            errors.append(f"The target table {t['target']} appears twice in the mapping.")
        seen.add(".".join(tp).lower())
        if not t["columns"]:
            errors.append(f"{t['source']}: no columns are listed in the mapping.")
        bad = [c for c in t["columns"] if not IDENT.match(c["source"]) or not IDENT.match(c["target"])]
        if bad:
            errors.append(f"{t['source']}: column names must be plain (letters, digits, _ and $): "
                          f"{', '.join((c['source'] or '?') + '->' + (c['target'] or '?') for c in bad[:5])}")
        if tp[-1].lower() not in created:
            errors.append(f"The script does not CREATE TABLE {t['target']}. Every target table in the mapping must be created by up_sql.")
        parsed.append((t, sp, tp))
    if errors:
        d.errors = [*d.errors, *[e for e in errors if e not in d.errors]]
        return d

    # --- against the real databases (read-only logins)
    try:
        src = logins.read(src_name)
    except (KeyError, ConnectionMissing) as e:
        d.errors = [*d.errors, f"Cannot read the source database: {str(e).strip(chr(39) + chr(34))}"]
        return d
    try:
        tgt = logins.read(d.database)
    except (KeyError, ConnectionMissing):
        tgt = None
        flags.append(f"[check] No read-only login for {d.database}, so data-agent could not confirm that the target tables do not exist yet.")
    counts: dict[str, int] = {}
    personal: list[str] = []
    total = 0
    for t, sp, tp in parsed:
        try:
            have = {c["name"].lower() for c in src.columns(".".join(sp))}
            if not have:
                errors.append(f"Source table {t['source']} was not found in {src_name}.")
                continue
            missing = [c["source"] for c in t["columns"] if c["source"].lower() not in have]
            if missing:
                errors.append(f"{t['source']} has no column named: {', '.join(missing[:8])}.")
                continue
            n = src.query(f"SELECT COUNT(*) FROM {qualified(src.kind, sp)}", (), 1).rows[0][0]
            counts[t["source"]] = int(n)
            total += int(n)
            hide = masked_columns([c["source"] for c in t["columns"]], s.dita_masked_list)
            personal += [f"{t['source']}.{t['columns'][i]['source']}" for i in sorted(hide)]
            if tgt is not None and tgt.columns(".".join(tp)):
                errors.append(f"The target table {t['target']} already exists in {d.database}. A migration only creates new tables.")
        except Exception as e:  # noqa: BLE001 - the database's message is what the reviewer needs
            errors.append(f"Could not inspect {t['source']} in {src_name}: {str(e).strip()[:200]}")
    d.migration["source_counts"] = counts
    if total > s.dita_migration_bulk_tool_rows:
        flags.append(f"[check] {total:,} rows in total is a lot for the generated Python copy script. Consider a bulk tool "
                     "(pgloader, Azure Data Factory, bcp / COPY) for the data and use the SQL above only for the target tables.")
    if personal:
        flags.append("[check] Personal data: these source columns are copied as they are (the model never sees the values): "
                     + ", ".join(personal[:12]) + (" ..." if len(personal) > 12 else ""))
    skipped = [f"{t['target']} ({checksum_skip_reason(t)})" for t, _, _ in parsed if checksum_skip_reason(t)]
    if skipped:
        flags.append("[check] The copy script verifies by row count only for: " + "; ".join(skipped[:6]))
    flags.append(f"[check] data-agent runs nothing. A person creates the tables with the SQL above, then runs the copy script "
                 f"({total:,} row(s) from {src_name} into {d.database}). It rolls back unless --commit is given: try it on a test copy first.")
    d.errors = [*d.errors, *[e for e in errors if e not in d.errors]]
    d.review_flags = [*[f for f in flags if f not in d.review_flags], *d.review_flags]
    if not d.errors:
        d.copy_script = render_copy_script(d, parsed, s)
    return d


# ------------------------------------------------------------------------------------------------ value normalisation (the checksum)
def norm(v: object) -> str:
    """A value as one canonical string, so the same data compares equal across databases."""
    if v is None:
        return "\x00"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, Decimal):
        return format(v.normalize(), "f") if v else "0"
    if isinstance(v, float):
        return format(v, ".9g")
    if isinstance(v, datetime):
        if v.tzinfo:
            v = v.astimezone(timezone.utc).replace(tzinfo=None)
        return v.isoformat(timespec="microseconds")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, time):
        return v.isoformat(timespec="microseconds")
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    if isinstance(v, uuid.UUID):
        return str(v).lower()
    return str(v)


def row_hash(row: tuple) -> int:
    return int(hashlib.sha1("\x1f".join(norm(v) for v in row).encode("utf-8", "replace")).hexdigest()[:16], 16)


def adapt(v: object, kind: str) -> object:
    """Values the target driver cannot bind as they are (SQLite, used in tests and local trials, is the strict one)."""
    if kind == "sqlite":
        if isinstance(v, bool):
            return int(v)
        if isinstance(v, (Decimal, uuid.UUID)):
            return str(v)
        if isinstance(v, (datetime, date, time)):
            return v.isoformat()
    return v

# ------------------------------------------------------------------------------------------------ the copy script (a person runs it)
SCRIPT = r'''#!/usr/bin/env python3
"""Copy script generated by data-agent for @@REQUEST@@: @@SOURCE_DB@@ (@@SOURCE_KIND@@) -> @@TARGET_DB@@ (@@TARGET_KIND@@).
data-agent did NOT run this. Review it, create the target tables first (the SQL in the review), then run it.

    SRC_URL=<read-only connection string of the source>  TGT_URL=<connection string of the target>  python this_file.py

By default it copies and verifies, then ROLLS BACK (a rehearsal: use a test copy of the target). Add --commit to keep the rows.
SQL Server needs `pip install pyodbc` and the Microsoft ODBC driver; PostgreSQL needs `pip install "psycopg[binary]"`.
Row counts and checksums are compared per table; any difference rolls everything back and exits with code 1.
"""
import hashlib
import os
import sqlite3
import sys
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path

SOURCE_KIND, TARGET_KIND = "@@SOURCE_KIND@@", "@@TARGET_KIND@@"
TABLES = @@TABLES@@
BATCH = 1000
MASK64 = (1 << 64) - 1

@@HELPERS@@

def connect(kind, url, read_only):
    if kind == "sqlite":
        path = url.removeprefix("sqlite:///")
        uri = Path(path).resolve().as_uri()
        return sqlite3.connect(f"{uri}?mode={'ro' if read_only else 'rw'}", uri=True)
    if kind == "postgres":
        import psycopg
        conn = psycopg.connect(url, autocommit=False)
        if read_only:
            conn.read_only = True
        return conn
    import pyodbc
    conn = pyodbc.connect(url, autocommit=False)
    conn.add_output_converter(-155, _datetimeoffset)  # SQL Server datetimeoffset: pyodbc returns raw bytes otherwise
    return conn


def batches(cur, size):
    while True:
        part = cur.fetchmany(size)
        if not part:
            return
        yield [tuple(r) for r in part]


def main():
    commit = "--commit" in sys.argv
    src_url, tgt_url = os.environ.get("SRC_URL", ""), os.environ.get("TGT_URL", "")
    if not src_url or not tgt_url:
        sys.exit("Set SRC_URL (source, read-only) and TGT_URL (target) first.")
    src, tgt = connect(SOURCE_KIND, src_url, True), connect(TARGET_KIND, tgt_url, False)
    ph = "%s" if TARGET_KIND == "postgres" else "?"
    failed = False
    try:
        for t in TABLES:
            scur, tcur = src.cursor(), tgt.cursor()
            scur.execute(t["select"])
            insert = t["insert"].replace("{ph}", ph)
            n, src_sum = 0, 0
            for part in batches(scur, BATCH):
                tcur.executemany(insert, [tuple(adapt(v, TARGET_KIND) for v in r) for r in part])
                n += len(part)
                if not t["skip"]:
                    src_sum = (src_sum + sum(row_hash(r) for r in part)) & MASK64
            tcur.execute(t["count"])
            found = int(tcur.fetchone()[0])
            if found != n:
                print(f"FAILED {t['target']}: copied {n}, found {found} rows in the target")
                failed = True
                break
            note = t["skip"] or "checksum match"
            if not t["skip"]:
                tcur.execute(t["target_select"])
                tgt_sum = 0
                for part in batches(tcur, BATCH):
                    tgt_sum = (tgt_sum + sum(row_hash(r) for r in part)) & MASK64
                if tgt_sum != src_sum:
                    print(f"FAILED {t['target']}: the values in the target differ from the source (check the type mapping)")
                    failed = True
                    break
            print(f"ok {t['source']} -> {t['target']}: {n:,} rows, {note}")
    except Exception as e:
        print(f"FAILED: {e}")
        failed = True
    if failed or not commit:
        tgt.rollback()
        print("Rolled back: nothing was kept." + ("" if failed else " Everything matched. Run again with --commit to keep the rows."))
        sys.exit(1 if failed else 0)
    tgt.commit()
    print("Committed.")


if __name__ == "__main__":
    main()
'''


def render_copy_script(d: ScriptDraft, parsed: list[tuple[dict, list[str], list[str]]], s: DitaSettings) -> str:
    """The standalone copy script for a checked plan. Identifiers were validated by check_migration; here they are quoted for
    each side's dialect and embedded as data, so nothing the model wrote is ever pasted into the script as code."""
    s_kind = s.database(d.source_database).kind
    t_kind = s.database(d.database).kind
    tables = []
    for t, sp, tp in parsed:
        scols = ", ".join(quote_ident(s_kind, c["source"]) for c in t["columns"])
        tcols_list = [quote_ident(t_kind, c["target"]) for c in t["columns"]]
        tcols = ", ".join(tcols_list)
        tgt = qualified(t_kind, tp)
        tables.append({"source": t["source"], "target": t["target"], "select": f"SELECT {scols} FROM {qualified(s_kind, sp)}",
                       "insert": f"INSERT INTO {tgt} ({tcols}) VALUES ({', '.join(['{ph}'] * len(tcols_list))})",
                       "count": f"SELECT COUNT(*) FROM {tgt}", "target_select": f"SELECT {tcols} FROM {tgt}",
                       "skip": checksum_skip_reason(t)})
    helpers = "\n\n".join(inspect.getsource(f).rstrip() for f in (norm, row_hash, adapt, _datetimeoffset))
    out = SCRIPT
    for key, val in {"@@REQUEST@@": d.title.replace('"', "'")[:80], "@@SOURCE_DB@@": d.source_database, "@@TARGET_DB@@": d.database,
                     "@@SOURCE_KIND@@": s_kind, "@@TARGET_KIND@@": t_kind, "@@HELPERS@@": helpers,
                     "@@TABLES@@": json.dumps(tables, indent=2)}.items():
        out = out.replace(key, val)
    return out


def plan_lines(d: ScriptDraft) -> list[str]:
    """The migration plan as markdown lines for the review file."""
    m = d.migration or {}
    if not m.get("tables"):
        return []
    counts = m.get("source_counts", {})
    out = [f"### Migration: {d.source_database} -> {d.database}"]
    for t in m["tables"]:
        n = counts.get(t["source"])
        out.append(f"- {t['source']} -> {t['target']}" + (f" ({n:,} rows)" if n is not None else "") + f", {len(t['columns'])} columns"
                   + (f", {checksum_skip_reason(t)}" if checksum_skip_reason(t) else ", row count and checksum"))
        for c in t["columns"]:
            if c.get("source_type") or c.get("target_type"):
                out.append(f"  - {c['source']} {c.get('source_type', '')} -> {c['target']} {c.get('target_type', '')}".rstrip())
    out.append("")
    return out
