"""Database connections: one small class for PostgreSQL, SQL Server and SQLite (SQLite is for local trials and tests).

data-agent has ONE kind of login: read-only (`DataLogins.read(db)`). There is no sandbox, staging or change login in this code at all:
a `Connector` refuses to be built unless it is read-only, and the database connection itself is opened read-only (SQLite
`mode=ro`, PostgreSQL `default_transaction_read_only=on` on top of a read-only user). data-agent never executes a script that changes
anything: she drafts it, and a person reviews and runs it.

Drivers are imported when first used: `psycopg` (PostgreSQL) and `pyodbc` (SQL Server, needs the Microsoft ODBC driver
on the machine). Neither is needed for SQLite. The PostgreSQL and SQL Server code paths have not been run against a live
server in this repo's tests; try each database with `dita check-db <name>` before relying on it.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from data_agent.config import DatabaseSpec, DitaSettings

log = logging.getLogger(__name__)


def _datetimeoffset(raw: bytes):
    import struct
    from datetime import datetime, timedelta, timezone

    y, mo, d, h, mi, s, ns, tzh, tzm = struct.unpack("<6hI2h", raw)
    return datetime(y, mo, d, h, mi, s, ns // 1000, tzinfo=timezone(timedelta(hours=tzh, minutes=tzm)))


class ConnectionMissing(RuntimeError):
    """The login needed is not configured (shown to the user as a plain sentence)."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool = False


@dataclass
class Table:
    schema: str
    name: str
    kind: str = "table"

    @property
    def full(self) -> str:
        return f"{self.schema}.{self.name}" if self.schema else self.name


@dataclass
class Session:
    """One transaction. `finish(commit)` ends it; use through `Connector.session()`."""

    conn: object
    kind: str
    timeout_s: int
    results: list[dict] = field(default_factory=list)
    autocommit: bool = False

    def _cursor(self):
        return self.conn.cursor()

    def run(self, statement: str) -> dict:
        """Execute one statement; returns {sql, ok, rowcount, error, rows?}. Never raises."""
        t0 = time.monotonic()
        entry: dict = {"sql": statement[:400], "ok": True, "rowcount": None, "error": ""}
        try:
            cur = self._cursor()
            cur.execute(statement)
            entry["rowcount"] = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else None
            if cur.description:
                entry["columns"] = [d[0] for d in cur.description]
                entry["rows"] = [tuple(r) for r in cur.fetchmany(5)]
        except Exception as e:  # noqa: BLE001 - the database's own message is the useful part
            entry.update(ok=False, error=str(e).strip()[:600])
        entry["ms"] = int((time.monotonic() - t0) * 1000)
        self.results.append(entry)
        return entry

    def select(self, sql: str, max_rows: int = 50) -> QueryResult:
        cur = self._cursor()
        cur.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = [tuple(r) for r in cur.fetchmany(max_rows + 1)]
        return QueryResult(cols, rows[:max_rows], len(rows) > max_rows)

    def iter_rows(self, sql: str, batch: int = 2000):
        """Yield the rows of one SELECT in batches, inside this transaction (reading a copy back)."""
        cur = self._cursor()
        cur.execute(sql)
        while True:
            part = cur.fetchmany(batch)
            if not part:
                return
            yield [tuple(r) for r in part]

    def finish(self, commit: bool) -> None:
        try:
            if self.autocommit and self.kind != "sqlite":
                pass  # every statement was already committed on its own
            elif self.kind == "sqlite":
                self.conn.execute("COMMIT" if commit else "ROLLBACK")
            elif commit:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            self.conn.close()


class Connector:
    def __init__(self, kind: str, url: str, *, read_only: bool, timeout_s: int = 30, label: str = ""):
        if not url:
            raise ConnectionMissing(f"No {label or 'database'} login is configured.")
        if not read_only:
            raise ValueError("data-agent only uses read-only database connections. She never executes scripts that change data or structure.")
        if kind not in ("postgres", "sqlserver", "sqlite"):
            raise ValueError(f"Unknown database kind '{kind}'. Use postgres, sqlserver or sqlite.")
        self.kind, self.url, self.read_only, self.timeout_s, self.label = kind, url, read_only, timeout_s, label

    # ------------------------------------------------------------------ connect
    def _connect(self):
        if self.kind == "sqlite":
            path = self.url.removeprefix("sqlite:///")
            # SQLite URI filenames need forward slashes and escaped special characters,
            # including on Windows. Keep the read-only mode under our control.
            target = Path(path).resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(target, uri=True, isolation_level=None, check_same_thread=False)
            deadline = time.monotonic() + self.timeout_s
            conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 20000)
            return conn
        if self.kind == "postgres":
            import psycopg

            options = f"-c statement_timeout={int(self.timeout_s) * 1000}"
            if self.read_only:
                options += " -c default_transaction_read_only=on"  # on top of a read-only login, not instead of it
            return psycopg.connect(self.url, autocommit=False, connect_timeout=15, options=options)
        import pyodbc

        conn = pyodbc.connect(self.url, autocommit=False, timeout=15)
        conn.timeout = self.timeout_s
        conn.add_output_converter(-155, _datetimeoffset)  # SQL Server datetimeoffset: pyodbc returns raw bytes otherwise
        return conn

    @property
    def param(self) -> str:
        return "%s" if self.kind == "postgres" else "?"

    @contextmanager
    def session(self, autocommit: bool = False):
        """One transaction. The caller ends it with `s.finish(commit=True|False)`; if the block raises, it is rolled back.
        `autocommit=True` (PostgreSQL, for CREATE INDEX CONCURRENTLY) runs each statement on its own: nothing to roll back."""
        conn = self._connect()
        if autocommit and self.kind == "postgres":
            conn.autocommit = True
        elif self.kind == "sqlite":
            conn.execute("BEGIN")
        s = Session(conn, self.kind, self.timeout_s, autocommit=autocommit)
        try:
            yield s
        except BaseException:
            try:
                s.finish(False)
            except Exception:  # noqa: BLE001
                pass
            raise

    @contextmanager
    def stream(self, sql: str, batch: int = 2000):
        """Read ALL rows of one SELECT in batches (migration copy). Yields an object with `.columns` and `.batches()`.
        Meant for READ logins: the connection is read-only (and rolled back on exit). PostgreSQL uses a server-side cursor,
        so a big table is not loaded into memory at once."""
        conn = self._connect()
        try:
            cur = conn.cursor(name="dita_copy") if self.kind == "postgres" else conn.cursor()
            cur.execute(sql)

            class _Rows:
                columns = [d[0] for d in cur.description or []]

                @staticmethod
                def batches():
                    while True:
                        part = cur.fetchmany(batch)
                        if not part:
                            return
                        yield [tuple(r) for r in part]

            yield _Rows
        finally:
            try:
                conn.rollback() if self.kind != "sqlite" else None
            finally:
                conn.close()

    def quote(self, name: str) -> str:
        """One identifier, quoted for this dialect. `name` must already be a plain identifier (migration.py checks)."""
        return f"[{name}]" if self.kind == "sqlserver" else f'"{name}"'

    # ------------------------------------------------------------------ reading
    def query(self, sql: str, params: tuple = (), max_rows: int = 50) -> QueryResult:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(sql, params) if params else cur.execute(sql)
            cols = [d[0] for d in cur.description or []]
            rows = [tuple(r) for r in cur.fetchmany(max_rows + 1)]
            return QueryResult(cols, rows[:max_rows], len(rows) > max_rows)
        finally:
            try:
                conn.rollback() if self.kind != "sqlite" else None
            finally:
                conn.close()

    def tables(self, search: str = "", limit: int = 200) -> list[Table]:
        like = f"%{search.strip()}%" if search.strip() else ""
        if self.kind == "sqlite":
            q = "SELECT name, type FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'"
            r = self.query(q + (" AND name LIKE ?" if like else "") + " ORDER BY name", (like,) if like else (), limit)
            return [Table("", n, t) for n, t in r.rows]
        ph = self.param
        op = "ILIKE" if self.kind == "postgres" else "LIKE"
        skip = "('pg_catalog','information_schema')" if self.kind == "postgres" else "('INFORMATION_SCHEMA','sys')"
        q = f"SELECT table_schema, table_name, table_type FROM information_schema.tables WHERE table_schema NOT IN {skip}"
        r = self.query(q + (f" AND table_name {op} {ph}" if like else "") + " ORDER BY 1, 2", (like,) if like else (), limit)
        return [Table(s, n, "view" if "VIEW" in str(t).upper() else "table") for s, n, t in r.rows]

    def split_name(self, table: str) -> tuple[str, str]:
        schema, _, name = table.strip().strip('"').rpartition(".")
        return schema.strip('"') or ("" if self.kind == "sqlite" else "public" if self.kind == "postgres" else "dbo"), name.strip('"')

    def columns(self, table: str) -> list[dict]:
        schema, name = self.split_name(table)
        if self.kind == "sqlite":
            r = self.query(f'PRAGMA table_info("{name.replace(chr(34), "")}")', (), 500)
            return [{"name": c[1], "type": c[2], "nullable": not c[3], "default": c[4], "primary_key": bool(c[5])} for c in r.rows]
        ph = self.param
        r = self.query(
            "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
            f"WHERE table_schema = {ph} AND table_name = {ph} ORDER BY ordinal_position", (schema, name), 500)
        return [{"name": c, "type": t, "nullable": str(n).upper() == "YES", "default": d} for c, t, n, d in r.rows]

    def indexes(self, table: str) -> list[dict]:
        schema, name = self.split_name(table)
        if self.kind == "sqlite":
            out = []
            for idx in self.query(f'PRAGMA index_list("{name}")', (), 100).rows:
                cols = [c[2] for c in self.query(f'PRAGMA index_info("{idx[1]}")', (), 50).rows]
                out.append({"name": idx[1], "unique": bool(idx[2]), "columns": cols})
            return out
        if self.kind == "postgres":
            r = self.query("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = %s AND tablename = %s ORDER BY 1", (schema, name), 100)
            return [{"name": n, "definition": d} for n, d in r.rows]
        r = self.query(
            "SELECT i.name, i.type_desc, i.is_unique, c.name FROM sys.indexes i "
            "JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id "
            "JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id "
            "WHERE i.object_id = OBJECT_ID(?) AND i.name IS NOT NULL ORDER BY i.name, ic.key_ordinal", (f"{schema}.{name}",), 200)
        merged: dict[str, dict] = {}
        for n, t, u, c in r.rows:
            merged.setdefault(n, {"name": n, "type": t, "unique": bool(u), "columns": []})["columns"].append(c)
        return list(merged.values())

    def find_columns(self, search: str, limit: int = 60) -> list[tuple[str, str]]:
        """(table, column) pairs whose column name contains `search`."""
        like = f"%{search.strip()}%"
        if self.kind == "sqlite":
            out = []
            for t in self.tables(limit=300):
                out += [(t.name, c["name"]) for c in self.columns(t.name) if search.strip().lower() in c["name"].lower()]
            return out[:limit]
        op = "ILIKE" if self.kind == "postgres" else "LIKE"
        skip = "('pg_catalog','information_schema')" if self.kind == "postgres" else "('INFORMATION_SCHEMA','sys')"
        r = self.query(f"SELECT table_schema, table_name, column_name FROM information_schema.columns WHERE table_schema NOT IN {skip} "
                       f"AND column_name {op} {self.param} ORDER BY 1, 2, 3", (like,), limit)
        return [(f"{s}.{t}", c) for s, t, c in r.rows]

    def explain(self, sql: str) -> QueryResult:
        if self.kind == "sqlite":
            return self.query("EXPLAIN QUERY PLAN " + sql, (), 200)
        if self.kind == "postgres":
            return self.query("EXPLAIN " + sql, (), 200)
        raise NotImplementedError("EXPLAIN is not supported for SQL Server here; ask for the query plan in SSMS.")


class DataLogins:
    """Builds the right Connector for a database and a purpose. The only place connection strings are read."""

    def __init__(self, s: DitaSettings):
        self.s = s

    def spec(self, db: str) -> DatabaseSpec:
        spec = self.s.database(db)
        if not spec:
            raise KeyError(f"Unknown database '{db}'. Known: {', '.join(self.s.dita_database_names) or 'none configured'}.")
        return spec

    def read(self, db: str) -> Connector:
        sp = self.spec(db)
        return Connector(sp.kind, sp.read_url, read_only=True, timeout_s=self.s.dita_query_timeout_seconds, label=f"read-only ({sp.name})")

    def has(self, db: str, purpose: str) -> bool:
        sp = self.spec(db)
        return bool({"read": sp.read_url}.get(purpose))
