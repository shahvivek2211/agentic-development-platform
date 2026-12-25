"""data-agent: SQL safety, read-only tools, script checks, the human-approval flow and migration planning. data-agent never executes anything
that changes a database; the tests prove it (SQLite stands in for PostgreSQL; the PostgreSQL / SQL Server drivers are not
exercised here)."""

import json
import sqlite3
from pathlib import Path

import pytest

from data_agent.agent import DataAgent
from data_agent.checks import check_script, try_query_read_only
from data_agent.config import DitaSettings
from data_agent.connectors import Connector, DataLogins
from data_agent.models import RequestStatus, ScriptDraft
from data_agent.sqlsafe import UnsafeSQL, check_read_only, classify, mask_value, masked_columns, split_statements
from data_agent.store import SqliteDitaStore
from data_agent.tools import Toolbox

PROMPTS = Path(__file__).resolve().parents[1] / "prompts" / "data-agent"


# ---------------------------------------------------------------------------------------------- helpers
def make_db(path: Path, with_data: bool = True) -> str:
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, status TEXT, created_at TEXT, contact_email TEXT);
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT);
        """
    )
    if with_data:
        con.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", [
            (1, 10, "open", "2026-11-01", "a@x.com"), (2, 10, "open", "2026-11-02", "b@x.com"),
            (3, 11, "bad_status", "2026-11-03", "c@x.com"), (4, 12, "bad_status", "2026-11-04", "d@x.com"),
        ])
        con.executemany("INSERT INTO customers VALUES (?,?)", [(10, "A"), (11, "B"), (12, "C")])
    con.commit()
    con.close()
    return str(path)


def test_sqlite_read_login_handles_uri_characters(tmp_path):
    path = tmp_path / "orders #1%.db"
    make_db(path)
    connector = Connector("sqlite", str(path), read_only=True)
    with connector.session() as session:
        assert session.select("SELECT count(*) FROM orders").rows == [(4,)]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            session.conn.execute("DELETE FROM orders")


@pytest.fixture
def env(tmp_path, monkeypatch):
    """One tiny database (plus stale sandbox / staging / write-login variables that data-agent must ignore). Returns (settings, paths)."""
    monkeypatch.chdir(tmp_path)  # so a real .env is never read
    paths = {k: make_db(tmp_path / f"{k}.db") for k in ("prod", "staging", "sandbox")}
    for k, v in {"DITA_DB_PRODUCT_KIND": "sqlite", "DITA_DB_PRODUCT_DESCRIPTION": "Test copy of Product",
                 "DITA_DB_PRODUCT_READ_URL": paths["prod"], "DITA_DB_PRODUCT_SANDBOX_URL": paths["sandbox"],
                 "DITA_DB_PRODUCT_STAGING_URL": paths["staging"], "DITA_DB_PRODUCT_CHANGE_URL": paths["prod"]}.items():
        monkeypatch.setenv(k, v)
    s = DitaSettings(_env_file=None, dita_databases="product", dita_prompts_dir=PROMPTS, dita_sqlite_path=tmp_path / "dita.db",
                     dita_scripts_dir=tmp_path / "scripts", api_key="k", factory_url="http://factory.test")
    return s, paths


class FakeLLM:
    """Answers from a list, one per call, and remembers what it was asked."""

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def complete(self, system, user):
        self.calls.append((system, user))
        if not self.replies:
            raise AssertionError("the model was called more often than the test expected")
        r = self.replies.pop(0)
        return r if isinstance(r, str) else json.dumps(r)


class FakeReporter:
    def __init__(self):
        self.sent = []

    def report(self, r):
        from data_agent.factory import bug_payload

        self.sent.append(bug_payload(r))
        return {"id": "REQ-TRIAGE-1", "status": "triage", "created": True}


def agent_for(s, replies, **kw):
    return DataAgent(s, store=SqliteDitaStore(s.dita_sqlite_path), llm=FakeLLM(replies), **kw)


def rows(path, sql):
    con = sqlite3.connect(path)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


INDEX_FINDINGS = {"action": "finish", "outcome": "script", "script_kind": "index", "database": "product", "summary": "Orders by customer are slow.",
                  "findings": ["orders has no index on customer_id"], "script_goal": "index on orders(customer_id, created_at)"}
INDEX_DRAFT = {"title": "Index on orders(customer_id, created_at)", "summary": "Adds an index so the customer screen is fast.",
               "up_sql": "CREATE INDEX idx_orders_customer_id_created_at ON orders (customer_id, created_at);",
               "rollback_sql": "DROP INDEX idx_orders_customer_id_created_at;",
               "verify_sql": ["SELECT name FROM sqlite_master WHERE type='index' AND name='idx_orders_customer_id_created_at'"],
               "risks": ["Short write lock while it builds"]}
FIX_FINDINGS = {"action": "finish", "outcome": "script", "script_kind": "data_fix", "database": "product", "summary": "Two orders have a bad status.",
                "findings": ["2 rows have status bad_status"], "script_goal": "set status to 'open' where status = 'bad_status'"}
FIX_DRAFT = {"title": "Repair bad_status orders", "summary": "Sets the two orders with a bad status back to open.",
             "backup_sql": "CREATE TABLE bak_orders_20261202 AS SELECT * FROM orders WHERE status = 'bad_status';",
             "up_sql": "UPDATE orders SET status = 'open' WHERE status = 'bad_status';",
             "rollback_sql": "UPDATE orders SET status = 'bad_status' WHERE id IN (SELECT id FROM bak_orders_20261202);",
             "verify_sql": ["SELECT count(*) FROM orders WHERE status = 'bad_status'"], "risks": ["Changes 2 rows"]}


# ---------------------------------------------------------------------------------------------- SQL safety
def test_split_keeps_function_bodies_and_quotes_together():
    sql = "CREATE FUNCTION f() RETURNS int AS $$ BEGIN RETURN 1; END; $$ LANGUAGE plpgsql; SELECT ';' ; -- done;\nSELECT 2"
    parts = split_statements(sql)
    assert len(parts) == 3 and parts[0].startswith("CREATE FUNCTION") and "RETURN 1; END;" in parts[0]
    assert parts[1] == "SELECT ';'"


@pytest.mark.parametrize("sql", ["SELECT 1", "with a as (select 1) select * from a", "EXPLAIN SELECT 1", "select comment, updated_at from t"])
def test_read_only_guard_accepts_reads(sql):
    assert check_read_only(sql)


@pytest.mark.parametrize("sql", [
    "DELETE FROM t", "SELECT 1; SELECT 2", "SELECT * INTO bak FROM t", "WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x",
    "SELECT * FROM t FOR UPDATE", "EXPLAIN ANALYZE SELECT 1", "SELECT pg_terminate_backend(1)", "SELECT nextval('s')", "", "DROP TABLE t",
    "/* hi */ UPDATE t SET a = 1", "CREATE INDEX i ON t(a)",
])
def test_read_only_guard_refuses_writes(sql):
    with pytest.raises(UnsafeSQL):
        check_read_only(sql)


def test_guard_ignores_keywords_inside_strings_and_comments():
    assert check_read_only("SELECT 'drop table x; delete from y' AS note -- insert\n")


def test_classify_and_masking():
    assert classify("UPDATE t SET a=1") == "dml" and classify("GRANT ALL ON t TO x") == "permission"
    assert classify("TRUNCATE t") == "destructive" and classify("CREATE INDEX i ON t(a)") == "ddl"
    assert classify("WITH x AS (UPDATE t SET a=1 RETURNING 1) SELECT * FROM x") == "dml"
    hide = masked_columns(["id", "Contact_Email", "phone_no"], ["email", "phone"])
    assert hide == {1, 2} and mask_value("a@x.com", True) == "[masked]" and mask_value("x" * 300, False).endswith("…")


# ---------------------------------------------------------------------------------------------- read-only tools
def test_read_login_cannot_write_and_tools_mask_personal_columns(env):
    s, paths = env
    c = DataLogins(s).read("product")
    with c.session() as sess:  # the read login is a read-only database connection, not only a keyword filter
        assert not sess.run("INSERT INTO customers VALUES (99, 'Z')")["ok"]
        sess.finish(False)
    tb = Toolbox(s)
    out = tb.call("run_query", {"database": "product", "sql": "SELECT id, contact_email FROM orders ORDER BY id"})
    assert "[masked]" in out and "a@x.com" not in out and "masked: contact_email" in out
    assert tb.call("run_query", {"database": "product", "sql": "DELETE FROM orders"}).startswith("ERROR: Only SELECT")
    assert "orders" in tb.call("search_schema", {"database": "product", "query": "ord"})
    assert "customer_id" in tb.call("describe_table", {"database": "product", "table": "orders"})
    assert tb.call("describe_table", {"database": "nope", "table": "orders"}).startswith("ERROR: Unknown database")
    assert rows(paths["prod"], "SELECT count(*) FROM customers") == [(3,)]


# ---------------------------------------------------------------------------------------------- script checks
def draft(kind, up, rollback="", backup="", verify=None):
    return ScriptDraft(kind=kind, database="product", title="t", up_sql=up, rollback_sql=rollback, backup_sql=backup, verify_sql=verify or [])


def test_checks_block_dangerous_or_incomplete_scripts(env):
    s, _ = env
    assert any("WHERE" in e for e in check_script(draft("data_fix", "UPDATE orders SET status='x'", "UPDATE orders SET status='y' WHERE 1=1",
                                                          "CREATE TABLE b AS SELECT * FROM orders"), s).errors)
    assert any("permissions" in e for e in check_script(draft("schema", "GRANT ALL ON orders TO bob", "REVOKE ALL ON orders FROM bob"), s).errors)
    assert any("TRUNCATE" in e for e in check_script(draft("schema", "TRUNCATE orders", "SELECT 1"), s).errors)
    assert any("rollback" in e.lower() for e in check_script(draft("index", "CREATE INDEX i ON orders(id)"), s).errors)
    assert any("index script" in e for e in check_script(draft("index", "CREATE TABLE x (a int)", "DROP TABLE x"), s).errors)
    assert any("backup" in e.lower() for e in check_script(draft("data_fix", "UPDATE orders SET status='x' WHERE id=1", "SELECT 1"), s).errors)
    assert any("read-only" in e for e in check_script(draft("query", "UPDATE orders SET status='x' WHERE id=1"), s).errors)
    assert any("Unknown database" in e for e in check_script(ScriptDraft("query", "other", "t", up_sql="SELECT 1"), s).errors)
    ok = check_script(draft("index", INDEX_DRAFT["up_sql"], INDEX_DRAFT["rollback_sql"], verify=INDEX_DRAFT["verify_sql"]), s)
    assert ok.errors == []


# ---------------------------------------------------------------------------------------------- the flow
def test_findings_only_changes_nothing_and_needs_no_review(env):
    s, paths = env
    a = agent_for(s, [{"action": "tool", "tool": "run_query", "args": {"database": "product", "sql": "SELECT count(*) FROM orders"}},
                      {"action": "finish", "outcome": "findings", "summary": "4 orders.", "answer": "There are 4 orders in Product."}])
    r = a.log_request("How many orders?", "How many orders exist?", "Asha", "asha@platform.example")
    a.run_once()
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.ANSWERED and "4 orders" in r.answer and not r.script
    assert any("count" in t["call"].get("args", {}).get("sql", "") for t in r.trace)


def test_query_is_delivered_and_nothing_is_run(env):
    s, paths = env
    query = "SELECT customer_id, count(*) FROM orders WHERE status = 'open' GROUP BY customer_id"
    a = agent_for(s, [{**INDEX_FINDINGS, "script_kind": "query"},
                      {"title": "Open orders per customer", "summary": "Counts open orders.", "up_sql": query}])
    r = a.log_request("Open orders per customer", "Need a query")
    a.run_once()
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.AWAITING_REVIEW and r.script["dry_run"]["mode"] == "read-only" and r.script["dry_run"]["up"][0]["rows"]
    a.approve(r.id, "Alex")
    assert a.store.get_request(r.id).status == RequestStatus.DONE
    assert [(x.stage, x.statements) for x in a.store.list_audit()] == [("handover", [])]  # recorded, nothing run


def test_a_script_with_errors_cannot_be_approved(env):
    s, paths = env
    unsafe = {**FIX_DRAFT, "up_sql": "UPDATE orders SET status = 'open'"}  # no WHERE: the model is told, tries again, gives the same
    a = agent_for(s, [FIX_FINDINGS, unsafe, unsafe, unsafe])
    r = a.log_request("Fix", "bad statuses")
    a.run_once()
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.AWAITING_REVIEW and any("WHERE" in e for e in r.script["errors"])
    assert len(a.llm.calls) == 4  # 1 investigation + 3 draft attempts, each retry shown the errors
    assert "failed these checks" in a.llm.calls[-1][1]
    with pytest.raises(ValueError, match="cannot be approved"):
        a.approve(r.id, "Alex")
    assert rows(paths["prod"], "SELECT count(*) FROM orders WHERE status='open'") == [(2,)]


def test_rework_goes_back_through_the_loop_with_the_comment(env):
    s, _ = env
    a = agent_for(s, [INDEX_FINDINGS, INDEX_DRAFT, INDEX_FINDINGS, {**INDEX_DRAFT, "title": "Second try"}])
    r = a.log_request("Slow", "slow orders")
    a.run_once()
    a.request_changes(r.id, "Make it a single-column index on customer_id", "Alex")
    assert a.store.get_request(r.id).status == RequestStatus.CHANGES_REQUESTED
    a.run_once()
    assert "single-column index" in a.llm.calls[-1][1]
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.AWAITING_REVIEW and r.script["title"] == "Second try" and r.revision == 1


def test_questions_are_asked_once_then_dita_assumes(env):
    s, _ = env
    ask = {"action": "ask_stakeholder", "questions": [{"question": "Which environment?", "assumption": "Production"},
                                                      {"question": "Since when?", "assumption": ""}]}
    a = agent_for(s, [ask, {"action": "ask_stakeholder", "questions": [{"question": "One more?"}]},
                      {"action": "finish", "outcome": "findings", "summary": "s", "answer": "done"}])
    r = a.log_request("Q", "something unclear")
    a.run_once()
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.WAITING_STAKEHOLDER and len(r.stakeholder_qa) == 2
    with pytest.raises(ValueError, match="no assumption"):
        a.record_answer(r.id, answers=["", ""])  # second question has no assumption: must be answered
    a.record_answer(r.id, answers=["", "Since 1 November"], by="Alex")
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.NEW and r.stakeholder_qa[0]["answered_at"] and r.stakeholder_qa[1]["answer"] == "Since 1 November"
    a.run_once()  # the second ask is refused (rounds used up); she must finish with assumptions
    assert a.store.get_request(r.id).status == RequestStatus.ANSWERED
    assert "NOT AVAILABLE" in a.llm.calls[1][0]


def test_code_bug_is_reported_to_triage_not_to_ana(env):
    s, _ = env
    rep = FakeReporter()
    bug = {"action": "finish", "outcome": "code_bug", "summary": "Duplicates are created on import.",
           "bug_title": "Import creates duplicate parts", "bug_details": "The part import does not check the part number.",
           "findings": ["37 duplicate part numbers"]}
    a = agent_for(s, [bug], reporter=rep)
    r = a.log_request("Duplicate parts", "Why are there duplicates?", "Asha", "asha@platform.example", request_id="REQ-20261202-aaaaaa")
    a.run_once()
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.BUG_REPORTED and "Triage" in r.outcome
    p = rep.sent[0]
    assert p["suggested_type"] == "bug" and p["source"] == "dita" and p["iris_item_id"] == "dita-REQ-20261202-aaaaaa" and "37 duplicate" in p["text"]


def test_failures_are_recorded_and_can_be_retried(env):
    s, _ = env
    a = agent_for(s, ["not json", "still not json", "nope"])
    r = a.log_request("X", "y")
    a.run_once()
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.FAILED and "non-JSON" in r.error
    assert a.retry(r.id).status == RequestStatus.NEW


def test_duplicate_request_ids_are_refused_and_dismiss_works(env):
    s, _ = env
    a = agent_for(s, [])
    a.log_request("A", "a", request_id="REQ-1")
    with pytest.raises(ValueError, match="already exists"):
        a.log_request("A", "a", request_id="REQ-1")
    assert a.reject("REQ-1", "not needed", "Alex").status == RequestStatus.REJECTED


# ---------------------------------------------------------------------------------------------- the HTTP API
def test_api_requires_the_key_and_never_shows_connection_strings(env, monkeypatch):
    from fastapi.testclient import TestClient

    from data_agent import api
    from data_agent.config import get_dita_settings

    s, paths = env
    monkeypatch.setenv("DITA_DATABASES", "product")
    monkeypatch.setenv("API_KEY", "secret")
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("DITA_SQLITE_PATH", str(s.dita_sqlite_path))
    monkeypatch.setenv("DITA_PROMPTS_DIR", str(PROMPTS))
    get_dita_settings.cache_clear()
    try:
        with TestClient(api.app) as c:
            h = {"X-API-Key": "secret"}
            assert c.get("/health").status_code == 200
            assert c.get("/requests").status_code == 401
            dbs = c.get("/databases", headers=h).json()
            assert dbs["databases"][0] == {"name": "product", "kind": "sqlite", "description": "Test copy of Product", "read": True,
                                           "sandbox": False, "staging": False, "production": False}
            assert dbs["apply_enabled"] is False and dbs["require_staging"] is False
            assert paths["prod"] not in json.dumps(dbs)
            body = {"title": "Slow screen", "text": "orders are slow", "id": "REQ-20261202-bbbbbb", "database": "product"}
            made = c.post("/requests", headers=h, json=body)
            assert made.status_code == 200 and made.json()["status"] == "new"
            assert c.post("/requests", headers=h, json={"title": "again", "text": "x", "id": "REQ-20261202-bbbbbb"}).status_code == 409
            assert c.post("/requests/REQ-20261202-bbbbbb/approve", headers=h, json={"approver": "V"}).status_code == 409  # nothing to approve yet
            assert c.get("/requests/REQ-20261202-bbbbbb?format=markdown", headers=h).json()["markdown"].startswith("# Slow screen")
            assert c.get("/requests/nope", headers=h).status_code == 404
            assert c.get("/audit", headers=h).json() == []
    finally:
        get_dita_settings.cache_clear()


def test_settings_page_endpoint_keeps_the_safety_switches_out_of_the_web(env, monkeypatch):
    from fastapi.testclient import TestClient

    from data_agent import api
    from data_agent.config import get_dita_settings

    s, paths = env
    monkeypatch.setenv("DITA_DATABASES", "product")
    monkeypatch.setenv("API_KEY", "k3y-do-not-leak")
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("DITA_SQLITE_PATH", str(s.dita_sqlite_path))
    monkeypatch.setenv("DITA_PROMPTS_DIR", str(PROMPTS))
    get_dita_settings.cache_clear()
    try:
        with TestClient(api.app) as c:
            h = {"X-API-Key": "k3y-do-not-leak"}
            assert c.get("/config").status_code == 401
            cfg = c.get("/config", headers=h).json()
            by_key = {f["key"]: f for f in cfg["fields"]}
            for k in ("dita_databases", "dita_masked_columns"):
                assert by_key[k]["kind"] == "readonly"
            assert by_key["dita_api_key"]["kind"] == "secret" and by_key["dita_api_key"]["value"] is None
            assert "k3y-do-not-leak" not in json.dumps(cfg) and paths["prod"] not in json.dumps(cfg)
            assert "dita_apply_enabled" not in by_key and "dita_require_staging" not in by_key  # there is nothing to switch on
            # what data-agent may read cannot be saved from the web, and an apply switch does not exist
            for k, v in (("dita_apply_enabled", True), ("dita_masked_columns", ""), ("dita_databases", "other")):
                r = c.put("/config", headers=h, json={"values": {k: v}, "updated_by": "V"})
                assert r.status_code == 422, k
            ok = c.put("/config", headers=h, json={"values": {"dita_max_rows": 20, "dita_max_loop_steps": 8}, "updated_by": "Alex"})
            assert ok.status_code == 200 and sorted(ok.json()["changed"]) == ["dita_max_loop_steps", "dita_max_rows"]
            assert api.agent().s.dita_max_rows == 20  # applied at once
            back = c.put("/config", headers=h, json={"values": {"dita_max_rows": None}, "updated_by": "Alex"}).json()
            assert next(f for f in back["fields"] if f["key"] == "dita_max_rows")["value"] == 50
            assert c.put("/config", headers=h, json={"values": {"dita_max_rows": "many"}, "updated_by": "V"}).status_code == 422
    finally:
        get_dita_settings.cache_clear()


# ---------------------------------------------------------------------------------------------- PostgreSQL (optional)
# Needs a throwaway PostgreSQL with a table `orders(id, customer_id, status, contact_email)` and a read-only role.
# Skipped unless set:  DITA_TEST_PG_READ_URL=... pytest tests/test_data_agent.py
@pytest.mark.skipif(not __import__("os").environ.get("DITA_TEST_PG_READ_URL"), reason="no throwaway PostgreSQL configured")
def test_postgres_read_only_login_and_masking(tmp_path, monkeypatch):
    import os

    monkeypatch.chdir(tmp_path)
    for k, v in {"DITA_DB_PRODUCT_KIND": "postgres", "DITA_DB_PRODUCT_READ_URL": os.environ["DITA_TEST_PG_READ_URL"]}.items():
        monkeypatch.setenv(k, v)
    s = DitaSettings(_env_file=None, dita_databases="product")
    tb = Toolbox(s)
    assert "[masked]" in tb.call("run_query", {"database": "product", "sql": "SELECT id, contact_email FROM orders LIMIT 2"})
    with DataLogins(s).read("product").session() as sess:
        assert "read-only" in sess.run("UPDATE orders SET status = 'x'")["error"]
        sess.finish(False)


# ---------------------------------------------------------------------------------------------- migration
@pytest.fixture
def mig(tmp_path, monkeypatch):
    """Source 'metrics' with two tables; target 'product' that has no such tables yet. Both are read-only logins for data-agent."""
    monkeypatch.chdir(tmp_path)
    src = tmp_path / "metrics.db"
    con = sqlite3.connect(src)
    con.executescript("CREATE TABLE metric (MetricId INTEGER PRIMARY KEY, Name TEXT, Score REAL, Email TEXT, Created TEXT);"
                      "CREATE TABLE tag (TagId INTEGER PRIMARY KEY, Label TEXT);")
    con.executemany("INSERT INTO metric VALUES (?,?,?,?,?)", [(i, f"m{i}", i / 4, f"u{i}@x.com", f"2026-11-0{i % 9 + 1}") for i in range(1, 251)])
    con.executemany("INSERT INTO tag VALUES (?,?)", [(1, "a"), (2, None), (3, "c")])
    con.commit()
    con.close()
    target = tmp_path / "product.db"
    sqlite3.connect(target).close()
    paths = {"metrics": str(src), "prod": str(target)}
    for k, v in {"DITA_DB_METRICS_KIND": "sqlite", "DITA_DB_METRICS_READ_URL": paths["metrics"],
                 "DITA_DB_PRODUCT_KIND": "sqlite", "DITA_DB_PRODUCT_READ_URL": paths["prod"]}.items():
        monkeypatch.setenv(k, v)
    s = DitaSettings(_env_file=None, dita_databases="metrics,product", dita_prompts_dir=PROMPTS, dita_sqlite_path=tmp_path / "dita.db",
                     dita_scripts_dir=tmp_path / "scripts", api_key="k", factory_url="http://factory.test")
    return s, paths


def _cols(names, types=("integer", "text")):
    return [{"source": n, "target": n.lower(), "source_type": "int" if i == 0 else "nvarchar(50)", "target_type": types[min(i, 1)]}
            for i, n in enumerate(names)]


MIG_FINDINGS = {"action": "finish", "outcome": "script", "script_kind": "migration", "database": "product", "source_database": "metrics",
                "summary": "Move metric and tag.", "findings": ["metric has 250 rows, tag has 3"], "script_goal": "copy metric and tag into product"}
MIG_DRAFT = {"title": "Move metric and tag to Product", "summary": "Creates metric and tag in Product and copies their rows.",
             "up_sql": "CREATE TABLE metric (metricid INTEGER PRIMARY KEY, name TEXT, email TEXT);"
                       "CREATE TABLE tag (tagid INTEGER PRIMARY KEY, label TEXT);",
             "rollback_sql": "DROP TABLE tag; DROP TABLE metric;",
             "verify_sql": ["SELECT count(*) FROM metric"],
             "migration": {"tables": [
                 {"source": "metric", "target": "metric", "columns": _cols(["MetricId", "Name", "Email"]), "verify": "checksum"},
                 {"source": "tag", "target": "tag", "columns": _cols(["TagId", "Label"]), "verify": "checksum"}]}}


def migration_script(up=None, mapping=None, **kw):
    d = ScriptDraft(title="m", summary="s", kind="migration", database="product", source_database="metrics",
                    up_sql=up or MIG_DRAFT["up_sql"], rollback_sql=MIG_DRAFT["rollback_sql"], **kw)
    d.migration = mapping or json.loads(json.dumps(MIG_DRAFT["migration"]))
    return d


def test_migration_check_refuses_bad_plans(mig):
    from data_agent.migration import check_migration

    s, _ = mig
    bad = json.loads(json.dumps(MIG_DRAFT["migration"]))
    bad["tables"][0]["source"] = "metric; DROP TABLE tag"
    d = check_migration(check_script(migration_script(mapping=bad), s), s)
    assert any("not a plain table name" in e for e in d.errors)

    bad = json.loads(json.dumps(MIG_DRAFT["migration"]))
    bad["tables"][0]["columns"][1]["source"] = "Nope"
    assert any("no column named: Nope" in e for e in check_migration(check_script(migration_script(mapping=bad), s), s).errors)

    d = check_migration(check_script(migration_script(up="CREATE TABLE metric (metricid INTEGER);"), s), s)
    assert any("does not CREATE TABLE tag" in e for e in d.errors)

    d = migration_script()
    d.source_database = "product"
    assert any("same database" in e for e in check_migration(check_script(d, s), s).errors)
    d.source_database = "nowhere"
    assert any("Unknown source database" in e for e in check_migration(check_script(d, s), s).errors)

    d = check_script(migration_script(up=MIG_DRAFT["up_sql"] + " INSERT INTO tag VALUES (9,'z');"), s)
    assert any("copies the rows herself" in e for e in d.errors)


def test_a_large_migration_recommends_a_bulk_tool(mig):
    from data_agent.migration import check_migration

    s, _ = mig
    s2 = s.model_copy(update={"dita_migration_bulk_tool_rows": 100})
    d = check_migration(check_script(migration_script(), s2), s2)
    assert d.errors == [] and any("bulk tool" in f for f in d.review_flags)


def test_migration_existing_target_is_refused(mig):
    from data_agent.migration import check_migration

    s, paths = mig
    sqlite3.connect(paths["prod"]).executescript("CREATE TABLE tag (tagid INTEGER);")
    assert any("already exists" in e for e in check_migration(check_script(migration_script(), s), s).errors)


def test_normalized_values_compare_across_types():
    from datetime import date, datetime, timezone
    from decimal import Decimal
    from uuid import UUID

    from data_agent.migration import norm, row_hash

    assert norm(Decimal("1.50")) == norm(Decimal("1.5")) and norm(True) == "1" and norm(None) != norm("")
    assert norm(datetime(2026, 1, 1, 12, tzinfo=timezone.utc)) == norm(datetime(2026, 1, 1, 12))
    assert norm(UUID("AAAAAAAA-0000-0000-0000-000000000001")) == "aaaaaaaa-0000-0000-0000-000000000001"
    assert row_hash((1, "a")) != row_hash(("a", 1)) and norm(date(2026, 1, 2)) == "2026-01-02"


# ---------------------------------------------------------------------------------------------- data-agent never runs anything
def db_fingerprint(paths):
    import hashlib

    return {k: hashlib.sha256(Path(v).read_bytes()).hexdigest() for k, v in paths.items()}


def test_there_is_no_write_login_anywhere_in_dita(env, monkeypatch):
    from data_agent.connectors import Connector

    s, paths = env  # the fixture sets stale SANDBOX / STAGING / CHANGE variables: they must be ignored
    assert not hasattr(DataLogins(s), "sandbox") and not hasattr(DataLogins(s), "change")
    spec = s.database("product")
    assert not any(hasattr(spec, a) for a in ("sandbox_url", "staging_url", "change_url")) and spec.public()["production"] is False
    assert "test_in_sandbox" not in Toolbox(s).specs
    assert Toolbox(s).call("test_in_sandbox", {"database": "product", "sql": "SELECT 1"}).startswith("ERROR")
    with pytest.raises(ValueError, match="read-only"):
        Connector("sqlite", paths["prod"], read_only=False)
    for name in ("dita_apply_enabled", "dita_require_staging", "dita_migration_max_rows", "dita_migration_sample_rows"):
        assert not hasattr(s, name)


def test_a_query_is_tried_read_only_and_everything_else_is_not_run(env):
    s, paths = env
    before = db_fingerprint(paths)
    ok = try_query_read_only(check_script(draft("query", "SELECT customer_id, contact_email FROM orders"), s), s)
    assert ok["ran"] and ok["ok"] and ok["mode"] == "read-only" and ok["up"][0]["rows"][0][1] == "[masked]"
    broken = try_query_read_only(check_script(draft("query", "SELECT nope FROM orders"), s), s)
    assert broken["ran"] and not broken["ok"] and "nope" in broken["error"]
    fix = check_script(draft("data_fix", FIX_DRAFT["up_sql"], FIX_DRAFT["rollback_sql"], FIX_DRAFT["backup_sql"], FIX_DRAFT["verify_sql"]), s)
    res = try_query_read_only(fix, s)
    assert res["ran"] is False and "runs nothing" in res["reason"]
    assert db_fingerprint(paths) == before


@pytest.mark.parametrize("replies,kind", [([INDEX_FINDINGS, INDEX_DRAFT], "index"), ([FIX_FINDINGS, FIX_DRAFT], "data_fix")])
def test_approving_hands_the_script_over_and_changes_no_database(env, replies, kind):
    s, paths = env
    before = db_fingerprint(paths)
    a = agent_for(s, list(replies))
    r = a.log_request("Change", "do it", request_type=kind, database="product")
    a.run_once()
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.AWAITING_REVIEW and r.script["errors"] == [] and r.script["dry_run"]["ran"] is False
    assert any("runs nothing" in f.lower() for f in r.script["review_flags"])
    a.approve(r.id, "Alex")
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.DONE and "runs nothing" in r.outcome and r.script["applied"] == {}
    assert [(x.stage, x.ok, x.statements) for x in a.store.list_audit(r.id)] == [("handover", True, [])]
    text = (s.dita_scripts_dir / f"{r.id}.md").read_text()
    assert "How it was checked" in text and "Rollback" in text and "Applied" not in text
    assert db_fingerprint(paths) == before  # not one byte of any database changed, through the whole flow


# ---------------------------------------------------------------------------------------------- migration: plan and copy script
def run_copy_script(script_path, src_url, tgt_url, *args):
    import subprocess
    import sys

    env_vars = {"PATH": __import__("os").environ.get("PATH", ""), "SRC_URL": src_url, "TGT_URL": tgt_url}
    return subprocess.run([sys.executable, str(script_path), *args], env=env_vars, capture_output=True, text=True, timeout=60)


def test_migration_is_planned_checked_and_handed_over_without_running_anything(mig):
    s, paths = mig
    before = db_fingerprint(paths)
    a = agent_for(s, [MIG_FINDINGS, MIG_DRAFT])
    r = a.log_request("Move metric tables", "Move metric and tag from Metrics to Product", request_type="migration", database="product",
                      source_database="metrics")
    a.run_once()
    r = a.store.get_request(r.id)
    assert r.status == RequestStatus.AWAITING_REVIEW, r.error
    d = r.script
    assert d["errors"] == [] and d["source_database"] == "metrics" and d["migration"]["source_counts"] == {"metric": 250, "tag": 3}
    assert "INSERT INTO" in d["copy_script"] and "SELECT" in d["copy_script"] and d["dry_run"]["ran"] is False
    assert any("Personal data" in f and "metric.Email" in f for f in d["review_flags"])
    assert any("runs nothing" in f.lower() and "--commit" in f for f in d["review_flags"])
    a.approve(r.id, "Alex")
    assert a.store.get_request(r.id).status == RequestStatus.DONE
    files = sorted(x.name for x in s.dita_scripts_dir.iterdir())
    assert files == [f"{r.id}.md", f"{r.id}_copy.py"]
    assert "metric -> metric" in (s.dita_scripts_dir / f"{r.id}.md").read_text()
    assert db_fingerprint(paths) == before  # data-agent changed nothing


def test_the_generated_copy_script_rehearses_by_default_and_commits_only_when_told(mig):
    s, paths = mig
    a = agent_for(s, [MIG_FINDINGS, MIG_DRAFT])
    r = a.log_request("Move", "Move tables", request_type="migration", database="product", source_database="metrics")
    a.run_once()
    a.approve(r.id, "Alex")
    script = s.dita_scripts_dir / f"{r.id}_copy.py"
    src_url, tgt_url = f"sqlite:///{paths['metrics']}", f"sqlite:///{paths['prod']}"
    sqlite3.connect(paths["prod"]).executescript(MIG_DRAFT["up_sql"])  # a person runs the SQL first
    dry = run_copy_script(script, src_url, tgt_url)
    assert dry.returncode == 0 and "250 rows, checksum match" in dry.stdout and "Rolled back" in dry.stdout, dry.stdout + dry.stderr
    assert rows(paths["prod"], "SELECT count(*) FROM metric") == [(0,)]
    done = run_copy_script(script, src_url, tgt_url, "--commit")
    assert done.returncode == 0 and "Committed" in done.stdout, done.stdout + done.stderr
    assert rows(paths["prod"], "SELECT count(*), sum(metricid) FROM metric") == [(250, sum(range(1, 251)))]
    assert rows(paths["prod"], "SELECT label FROM tag ORDER BY tagid") == [("a",), (None,), ("c",)]
    assert rows(paths["metrics"], "SELECT count(*) FROM metric") == [(250,)]  # the source is only read
    assert "tgt.commit()" in script.read_text() and "connect(SOURCE_KIND, src_url, True)" in script.read_text()


def test_the_copy_script_rolls_back_on_a_checksum_difference(mig):
    s, paths = mig
    a = agent_for(s, [MIG_FINDINGS, MIG_DRAFT])
    r = a.log_request("Move", "Move tables", request_type="migration", database="product", source_database="metrics")
    a.run_once()
    a.approve(r.id, "Alex")
    script = s.dita_scripts_dir / f"{r.id}_copy.py"
    tampered = script.with_name("tampered.py")
    text = script.read_text()
    assert text.count("    return v\n") == 1
    tampered.write_text(text.replace("    return v\n", "    return v + '!' if isinstance(v, str) else v\n"))  # the type mapping mangles text
    sqlite3.connect(paths["prod"]).executescript(MIG_DRAFT["up_sql"])
    res = run_copy_script(tampered, f"sqlite:///{paths['metrics']}", f"sqlite:///{paths['prod']}", "--commit")
    assert res.returncode == 1 and "differ from the source" in res.stdout and "Rolled back" in res.stdout
    assert rows(paths["prod"], "SELECT count(*) FROM metric") == [(0,)]
