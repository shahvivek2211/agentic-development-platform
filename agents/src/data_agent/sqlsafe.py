"""Plain-code SQL safety: nothing here calls a model.

* `split_statements` cuts a script into statements the way a database would (quotes, comments and Postgres $$ bodies
  keep their semicolons), so a function with a body is ONE statement.
* `check_read_only` is the guard in front of every query data-agent runs with her READ account. It is a second fence: the
  login itself must also be read-only (the connectors open read-only transactions as well).
* `classify` names what a statement does, so a script can be checked against what its request is supposed to do.
* `mask_row` hides personal columns before any rows reach the model.
"""

from __future__ import annotations

import re

_DOLLAR = re.compile(r"\$[A-Za-z_]*\$")


def split_statements(sql: str) -> list[str]:
    """Statements of a script, without the trailing semicolons. Comments are kept inside the statement they belong to
    (only a comment on its own is dropped)."""
    out: list[str] = []
    buf: list[str] = []
    i, n = 0, len(sql or "")
    while i < n:
        c = sql[i]
        two = sql[i:i + 2]
        if two == "--":
            j = sql.find("\n", i)
            j = n if j < 0 else j
            buf.append(sql[i:j])
            i = j
        elif two == "/*":
            j = sql.find("*/", i + 2)
            j = n if j < 0 else j + 2
            buf.append(sql[i:j])
            i = j
        elif c in ("'", '"'):
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if sql[j + 1:j + 2] == c:  # doubled quote
                        j += 2
                        continue
                    break
                j += 1
            buf.append(sql[i:j + 1])
            i = j + 1
        elif c == "$" and (m := _DOLLAR.match(sql, i)):
            tag = m.group(0)
            j = sql.find(tag, m.end())
            j = n if j < 0 else j + len(tag)
            buf.append(sql[i:j])
            i = j
        elif c == ";":
            _flush(buf, out)
            i += 1
        else:
            buf.append(c)
            i += 1
    _flush(buf, out)
    return out


def _flush(buf: list[str], out: list[str]) -> None:
    stmt = "".join(buf).strip()
    buf.clear()
    if stmt and _strip_literals(stmt).strip():  # a statement that is only comments is dropped
        out.append(stmt)


def _strip_literals(sql: str) -> str:
    """The statement with comments removed and string / quoted-identifier / $$ bodies blanked, for keyword checks."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        c, two = sql[i], sql[i:i + 2]
        if two == "--":
            j = sql.find("\n", i)
            i = n if j < 0 else j
        elif two == "/*":
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        elif c in ("'", '"'):
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if sql[j + 1:j + 2] == c:
                        j += 2
                        continue
                    break
                j += 1
            out.append(" '' ")
            i = j + 1
        elif c == "$" and (m := _DOLLAR.match(sql, i)):
            j = sql.find(m.group(0), m.end())
            i = n if j < 0 else j + len(m.group(0))
            out.append(" '' ")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def keywords(sql: str) -> list[str]:
    return re.findall(r"[a-z_][a-z0-9_]*", _strip_literals(sql).lower())


# ---------------------------------------------------------------------------------------------- read-only guard
# Only words that cannot be a plain column name matter: a read query must START with SELECT/WITH/EXPLAIN/SHOW already,
# so these catch writes hidden inside it (WITH x AS (DELETE ...), SELECT ... INTO, SELECT ... FOR UPDATE).
_WRITE_WORDS = {
    "insert", "update", "delete", "drop", "alter", "create", "truncate", "grant", "revoke", "merge", "call", "copy",
    "vacuum", "reindex", "attach", "detach", "exec", "execute", "into",
}
_BAD_FUNCS = {
    "nextval", "setval", "pg_terminate_backend", "pg_cancel_backend", "pg_sleep", "pg_reload_conf", "lo_import",
    "lo_export", "lo_unlink", "dblink", "dblink_exec", "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "set_config",
    "pg_advisory_lock", "pg_notify", "xp_cmdshell", "openrowset", "opendatasource", "sp_executesql", "load_extension",
}
_READ_START = {"select", "with", "explain", "show", "values", "table"}


class UnsafeSQL(ValueError):
    pass


def check_read_only(sql: str) -> str:
    """The query, unchanged, if it is ONE read-only statement. Raises UnsafeSQL with a plain-language reason otherwise."""
    stmts = split_statements(sql or "")
    if not stmts:
        raise UnsafeSQL("The query is empty.")
    if len(stmts) > 1:
        raise UnsafeSQL("Only one statement per query.")
    words = keywords(stmts[0])
    if not words or words[0] not in _READ_START:
        raise UnsafeSQL("Only SELECT (or WITH ... SELECT, EXPLAIN, SHOW) can be run here.")
    bad = sorted({w for w in words if w in _WRITE_WORDS})
    if bad:
        raise UnsafeSQL(f"Not read-only: the query uses {', '.join(w.upper() for w in bad)}.")
    funcs = sorted({w for w in words if w in _BAD_FUNCS})
    if funcs:
        raise UnsafeSQL(f"Not allowed in a read-only query: {', '.join(funcs)}.")
    if words[0] == "explain" and "analyze" in words:
        raise UnsafeSQL("EXPLAIN ANALYZE would run the statement; use plain EXPLAIN.")
    return stmts[0]


# ---------------------------------------------------------------------------------------------- what a statement does
def classify(stmt: str) -> str:
    """read | dml | ddl | permission | destructive | other, from the first words of one statement."""
    w = keywords(stmt)
    if not w:
        return "other"
    first = w[0]
    if first in ("select", "with", "explain", "show", "values", "table"):
        # WITH ... INSERT/UPDATE/DELETE is a write
        return "dml" if any(x in ("insert", "update", "delete", "merge") for x in w) else "read"
    if first in ("insert", "update", "delete", "merge", "upsert", "copy"):
        return "dml"
    if first in ("grant", "revoke"):
        return "permission"
    if first == "truncate" or (first == "drop" and len(w) > 1 and w[1] in ("database", "schema", "user", "role", "login")):
        return "destructive"
    if first in ("create", "alter", "drop", "comment", "reindex", "vacuum", "analyze", "rename"):
        return "ddl"
    return "other"


def has_where(stmt: str) -> bool:
    return "where" in keywords(stmt)


def is_destructive_ddl(stmt: str) -> bool:
    w = keywords(stmt)
    return bool(w) and (
        (w[0] == "drop" and len(w) > 1 and w[1] in ("table", "column", "view", "function", "procedure", "index", "constraint", "trigger", "type"))
        or (w[0] == "alter" and "drop" in w)
    )


def object_kind(stmt: str) -> str:
    """index | function | view | table | other for a CREATE / ALTER / DROP statement."""
    w = keywords(stmt)
    for x in w[:6]:
        if x == "index":
            return "index"
        if x in ("function", "procedure"):
            return "function"
        if x in ("view", "materialized"):
            return "view"
        if x == "table":
            return "table"
        if x in ("trigger", "type", "sequence", "schema", "extension", "constraint", "column"):
            return x
    return "other"


def strip_concurrently(sql: str) -> str:
    """CREATE INDEX CONCURRENTLY cannot run inside a transaction; the dry-run uses the plain form."""
    return re.sub(r"\bconcurrently\b\s*", "", sql, flags=re.IGNORECASE)


def uses_concurrently(sql: str) -> bool:
    return "concurrently" in keywords(sql)


# ---------------------------------------------------------------------------------------------- personal data
def masked_columns(columns: list[str], patterns: list[str]) -> set[int]:
    return {i for i, c in enumerate(columns) if any(p and p in str(c).lower() for p in patterns)}


def mask_value(v, hide: bool, max_chars: int = 200):
    if v is None:
        return None
    if hide:
        return "[masked]"
    if isinstance(v, (bytes, bytearray)):
        return f"<{len(v)} bytes>"
    if isinstance(v, str) and len(v) > max_chars:
        return v[:max_chars] + "…"
    return v if isinstance(v, (int, float, bool)) else str(v)[:max_chars]
