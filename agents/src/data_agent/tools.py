"""The tools the investigation loop can pick from (one per turn).

Every tool is READ-ONLY toward the real databases:
* queries go through `sqlsafe.check_read_only` AND a read-only login (read-only transaction on top),
* rows are capped, long values cut, and personal columns shown as [masked] before the model sees anything,
Every tool is read-only. data-agent has no write login anywhere, so no tool (and nothing else in her code) can change a database.
Everything a tool returns is untrusted data.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from data_agent.config import DitaSettings
from data_agent.connectors import ConnectionMissing, DataLogins, QueryResult
from data_agent.sqlsafe import UnsafeSQL, check_read_only, mask_value, masked_columns

log = logging.getLogger(__name__)


class ToolError(Exception):
    pass


def render_rows(res: QueryResult, patterns: list[str]) -> str:
    """A small text table. Personal columns are masked here, before anything leaves this module."""
    hide = masked_columns(res.columns, patterns)
    lines = [" | ".join(res.columns)]
    for row in res.rows:
        lines.append(" | ".join("NULL" if v is None else str(mask_value(v, i in hide)) for i, v in enumerate(row)))
    body = "\n".join(lines)
    note = f"\n({len(res.rows)} row{'s' if len(res.rows) != 1 else ''}{', more rows exist but were not returned' if res.truncated else ''}"
    note += f"; masked: {', '.join(res.columns[i] for i in sorted(hide))})" if hide else ")"
    return body + note


@dataclass
class ToolSpec:
    fn: Callable[..., str]
    help: str


class Toolbox:
    def __init__(self, s: DitaSettings, logins: DataLogins | None = None):
        self.s = s
        self.logins = logins or DataLogins(s)
        self.specs = self._build_specs()

    # ------------------------------------------------------------------ helpers
    def _read(self, database: str):
        try:
            return self.logins.read(database)
        except KeyError as e:
            raise ToolError(str(e).strip("'\"")) from e
        except ConnectionMissing as e:
            raise ToolError(str(e)) from e

    # ------------------------------------------------------------------ tools
    def list_databases(self) -> str:
        dbs = self.s.databases()
        if not dbs:
            return "No databases are configured (DITA_DATABASES is empty)."
        return "\n".join(
            f"- {d.name} ({d.kind}): {d.description or 'no description'} | read: {'yes' if d.read_url else 'NO'} | "
            "access: read-only" for d in dbs)

    def search_schema(self, database: str, query: str) -> str:
        c = self._read(database)
        tables = c.tables(query)
        cols = c.find_columns(query) if query.strip() else []
        out = []
        if tables:
            out.append("Tables / views whose name matches:\n" + "\n".join(f"- {t.full} ({t.kind})" for t in tables[:60]))
        if cols:
            out.append("Columns whose name matches:\n" + "\n".join(f"- {t}.{col}" for t, col in cols[:60]))
        return "\n\n".join(out) or f"No tables or columns match '{query}' in {database}."

    def describe_table(self, database: str, table: str) -> str:
        c = self._read(database)
        cols = c.columns(table)
        if not cols:
            return f"No table '{table}' in {database} (or it has no columns). Use search_schema to find the name."
        lines = [f"- {x['name']} {x['type']}{' NOT NULL' if not x.get('nullable', True) else ''}"
                 f"{' PRIMARY KEY' if x.get('primary_key') else ''}{' DEFAULT ' + str(x['default']) if x.get('default') else ''}" for x in cols]
        return f"{table} in {database}:\n" + "\n".join(lines)

    def list_indexes(self, database: str, table: str) -> str:
        c = self._read(database)
        idx = c.indexes(table)
        if not idx:
            return f"No indexes on {table} in {database}."
        return "\n".join("- " + ", ".join(f"{k}={v}" for k, v in i.items()) for i in idx)

    def run_query(self, database: str, sql: str) -> str:
        try:
            stmt = check_read_only(sql)
        except UnsafeSQL as e:
            raise ToolError(str(e)) from e
        c = self._read(database)
        try:
            res = c.query(stmt, (), self.s.dita_max_rows)
        except Exception as e:  # noqa: BLE001 - the database's message helps the model fix its SQL
            raise ToolError(f"The database rejected the query: {str(e).strip()[:400]}") from e
        return render_rows(res, self.s.dita_masked_list)

    def explain_query(self, database: str, sql: str) -> str:
        try:
            stmt = check_read_only(sql)
        except UnsafeSQL as e:
            raise ToolError(str(e)) from e
        c = self._read(database)
        try:
            res = c.explain(stmt)
        except NotImplementedError as e:
            raise ToolError(str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise ToolError(f"The database rejected the query: {str(e).strip()[:400]}") from e
        return "\n".join(" | ".join(str(v) for v in row) for row in res.rows) or "(empty plan)"

    # ------------------------------------------------------------------ registry
    def _build_specs(self) -> dict[str, ToolSpec]:
        return {
            "list_databases": ToolSpec(self.list_databases, "list_databases() - the databases you may read and which logins exist."),
            "search_schema": ToolSpec(self.search_schema, "search_schema(database, query) - tables and columns whose name contains the text."),
            "describe_table": ToolSpec(self.describe_table, "describe_table(database, table) - columns, types, keys. Use schema.table when needed."),
            "list_indexes": ToolSpec(self.list_indexes, "list_indexes(database, table) - existing indexes on a table."),
            "run_query": ToolSpec(self.run_query, "run_query(database, sql) - ONE read-only SELECT on the READ login. "
                                                  "Rows are capped and personal columns masked."),
            "explain_query": ToolSpec(self.explain_query, "explain_query(database, sql) - the query plan WITHOUT running the query."),
        }

    def describe(self) -> str:
        return "\n".join(f"- {t.help}" for t in self.specs.values())

    def call(self, name: str, args: dict) -> str:
        spec = self.specs.get(name)
        if not spec:
            return f"ERROR: unknown tool '{name}'. Available: {', '.join(self.specs)}"
        try:
            out = spec.fn(**{k: v for k, v in (args or {}).items() if isinstance(k, str)})
        except TypeError as e:
            return f"ERROR: bad arguments for {name}: {e}"
        except ToolError as e:
            return f"ERROR: {e}"
        except Exception as e:  # noqa: BLE001 - never crash the loop on a tool
            log.exception("tool %s failed", name)
            return f"ERROR: {name} failed: {e}"
        limit = self.s.dita_tool_result_chars
        return out if len(out) <= limit else out[:limit] + f"\n... (cut at {limit} characters; narrow the question)"
