"""Demo data-agent: an in-memory data engineer agent that speaks the same JSON as the real one (agents/src/data_agent/api.py).

Seeded so every data-agent screen works without credentials: two scripts waiting for review, a question, a finding with no change and a delivered query. Timestamps are relative to "now".
Like the real data-agent, the demo only reads: approving a script hands it over for a person to run; nothing is applied anywhere.
"""

from __future__ import annotations

import copy
import time
from typing import Any

from factory_api.clients.base import AgentError
from factory_api.clients.demo import _CONN, _LLM, DemoConfig, _ago, _f, _now

DEMO_DATABASES = [
    {"name": "product", "kind": "postgres", "description": "The Product application database", "read": True, "sandbox": False, "staging": False, "production": False},
    {"name": "reporting_store", "kind": "postgres", "description": "Reporting Store reporting database", "read": True, "sandbox": False, "staging": False, "production": False},
    {"name": "data_warehouse", "kind": "sqlserver", "description": "Data warehouse (read only for now)", "read": True, "sandbox": False, "staging": False, "production": False},
]

INDEX_UP = "CREATE INDEX CONCURRENTLY idx_purchase_orders_supplier_status ON purchase_orders (supplier_id, status);"
INDEX_DOWN = "DROP INDEX CONCURRENTLY IF EXISTS idx_purchase_orders_supplier_status;"
FUNC_UP = """CREATE OR REPLACE FUNCTION supplier_on_time_rate(p_supplier_id integer, p_since date)
RETURNS numeric LANGUAGE sql STABLE AS $$
  SELECT round(100.0 * count(*) FILTER (WHERE received_on <= promised_on) / NULLIF(count(*), 0), 1)
  FROM shipments
  WHERE supplier_id = p_supplier_id AND promised_on >= p_since
$$;"""
FUNC_DOWN = "DROP FUNCTION IF EXISTS supplier_on_time_rate(integer, date);"


def _script(kind: str, title: str, up: str, down: str, db: str = "product", **kw: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"kind": kind, "database": db, "title": title, "summary": "", "up_sql": up, "rollback_sql": down, "backup_sql": "", "verify_sql": [],
                         "risks": [], "review_flags": [], "errors": [], "assumptions": [], "dry_run": {}, "applied": {}}
    d.update(kw)
    return d


def _req(id_: str, title: str, text: str, status: str, created: str, history: list[dict], **kw: Any) -> dict[str, Any]:
    r: dict[str, Any] = {"source": "outlook", "title": title, "text": text, "requester": "Casey Morgan", "requester_email": "priya.nair@platform.example",
                         "received_at": created, "extra": {"triaged_by": "Demo reviewer", "source_label": "Email (Outlook)"}, "request_type": "", "database": "product",
                         "id": id_, "created_at": created, "updated_at": history[-1]["at"] if history else created, "status": status, "findings": {},
                         "answer": "", "script": {}, "revision": 0, "comments": [], "stakeholder_qa": [], "assumptions": [], "trace": [], "history": history,
                         "outcome": "", "error": ""}
    r.update(kw)
    return r


class DemoDataAgent:
    RUN_SECONDS = 6.0

    def __init__(self) -> None:
        self._config = demo_data_config()
        self._run: dict[str, Any] = {"until": 0.0, "queued": False, "current": None, "started_at": None, "trigger": "", "last_finished_at": None}
        self.activity: list[dict[str, Any]] = []
        self._seq = 0
        not_run = {"ran": False, "ok": None, "reason": "data-agent runs nothing: she only has read-only access to the databases. The script was checked "
                                                        "by rules, not executed. A person runs it after review, on a test copy first."}
        idx_dry = fn_dry = not_run
        self.requests: list[dict[str, Any]] = [
            _req("REQ-DEMO-D01", "Purchase Orders list is slow when filtering by supplier",
                 "The Purchase Orders list takes 8 to 10 seconds when I filter by supplier and status. It used to be instant.", "awaiting_review",
                 _ago(hours=5), [{"at": _ago(hours=5), "status": "new", "note": "received from outlook"},
                                 {"at": _ago(hours=2), "status": "awaiting_review", "note": "script drafted and dry-run"}],
                 request_type="index", findings={"summary": "The supplier + status filter scans the whole purchase_orders table (about 2.1 million rows).",
                                                 "findings": ["EXPLAIN shows a sequential scan on purchase_orders for this filter",
                                                              "No index starts with supplier_id", "Only 3% of rows are 'open', so a composite index is selective"]},
                 script=_script("index", "Index purchase_orders by supplier and status", INDEX_UP, INDEX_DOWN,
                                summary="Adds a composite index so the supplier and status filter on the Purchase Orders list becomes an index lookup.",
                                verify_sql=["EXPLAIN SELECT id FROM purchase_orders WHERE supplier_id = 42 AND status = 'open'"],
                                risks=["Building the index takes a lock-free but heavy scan: run it outside the busiest hours",
                                       "Adds a little write cost to every insert and update on purchase_orders"],
                                review_flags=["[check] CREATE INDEX CONCURRENTLY cannot run inside a transaction: it is applied statement by statement and cannot be "
                                              "rolled back automatically. If it fails, drop the invalid index with the rollback script."],
                                assumptions=["The Purchase Orders screen is the only heavy reader of this filter"], dry_run=idx_dry)),
            _req("REQ-DEMO-D02", "Supplier on-time delivery rate for the quality report",
                 "Quality needs a reusable on-time delivery rate per supplier since a given date.", "awaiting_review", _ago(days=1, hours=3),
                 [{"at": _ago(days=1, hours=3), "status": "new", "note": "received from teams_chat"},
                  {"at": _ago(hours=1), "status": "awaiting_review", "note": "script drafted and checked"}],
                 request_type="function",
                 script=_script("function", "supplier_on_time_rate(supplier_id, since)", FUNC_UP, FUNC_DOWN,
                                summary="A reusable SQL function: percent of a supplier's shipments received on or before the promised date.",
                                verify_sql=["SELECT supplier_on_time_rate(10, '2026-01-01')"], dry_run=fn_dry,
                                risks=["Shipments with no promised date are ignored, not counted as late"]
                                )),
            _req("REQ-DEMO-D03", "Open FORMs per supplier for the board deck", "Count open FORMs per supplier for the last quarter.", "waiting_stakeholder",
                 _ago(hours=3), [{"at": _ago(hours=3), "status": "new", "note": "received from form"},
                                 {"at": _ago(hours=2), "status": "waiting_stakeholder", "note": "2 question(s) for a Human"}],
                 request_type="query",
                 stakeholder_qa=[{"question": "Should cancelled FORMs count as open?", "assumption": "No: only statuses Draft, Submitted and In review count as open", "answer": "",
                                  "round": 1, "asked_at": _ago(hours=2), "answered_at": ""},
                                 {"question": "Which quarter: the last full calendar quarter or the last 90 days?", "assumption": "The last full calendar quarter", "answer": "",
                                  "round": 1, "asked_at": _ago(hours=2), "answered_at": ""}]),
            _req("REQ-DEMO-D04", "Why do some RMAs show no customer?", "A few RMAs in the list have an empty customer column.", "answered", _ago(days=2),
                 [{"at": _ago(days=2), "status": "new", "note": "received from outlook"}, {"at": _ago(days=2), "status": "answered", "note": "findings only"}],
                 answer="14 of 5,208 RMAs have no customer. All 14 were created through the bulk import on 2026-10-02, which did not set customer_id. "
                        "The customers exist: they can be matched by the customer code in the import file. Nothing needs to change today; a data fix is possible if you want one.",
                 findings={"summary": "14 RMAs have no customer, all from one bulk import.", "findings": ["All 14 have source = 'bulk_import' and created_at on 2026-10-02"]}),
            _req("REQ-DEMO-D05", "Query: orders shipped late last month", "Which sales orders shipped after their promised date in November?", "done", _ago(days=3),
                 [{"at": _ago(days=3), "status": "new", "note": "received from form"}, {"at": _ago(days=3), "status": "awaiting_review", "note": "script drafted"},
                  {"at": _ago(days=3), "status": "done", "note": "approved by Demo reviewer"}], request_type="query",
                 outcome="Query approved. data-agent ran nothing: copy it from the review and run it where you need it.",
                 script=_script("query", "Late sales orders in November", "SELECT so.id, so.customer_id, so.promised_on, sh.shipped_on\nFROM sales_orders so\nJOIN shipments sh ON sh.order_id = so.id\n"
                                "WHERE sh.shipped_on > so.promised_on AND sh.shipped_on >= '2026-11-01' AND sh.shipped_on < '2026-12-01'\nORDER BY sh.shipped_on;",
                                "", summary="Sales orders whose shipment left after the promised date in November 2026.")),
        ]

    # ------------------------------------------------------------------ the agent's API
    def health(self): return True

    def list_requests(self):
        self._tick_run()
        return copy.deepcopy(self.requests)

    def _find(self, rid: str) -> dict[str, Any]:
        for r in self.requests:
            if r["id"] == rid:
                return r
        raise AgentError("Request not found", 404)

    def _set(self, r, status, note):
        r["status"] = status
        r["updated_at"] = _now()
        r["history"].append({"at": _now(), "status": status, "note": note})

    def _note(self, rid: str, kind: str, text: str, detail: str = "") -> None:
        self._seq += 1
        self.activity.append({"id": self._seq, "at": _now(), "ended_at": _now(), "request_id": rid, "kind": kind, "text": text, "detail": detail, "status": "done"})
        del self.activity[:-300]

    def log_ask(self, title, text, requester, requester_email, **sent):
        rid = sent.get("id") or f"REQ-DEMO-D{len(self.requests) + 1:02d}"
        if any(r["id"] == rid for r in self.requests):
            raise AgentError(f"{rid} already exists in data-agent's store.", 409)
        extra = dict(sent.get("extra") or {})
        r = _req(rid, title, text, "new", _now(), [{"at": _now(), "status": "new", "note": f"received from {sent.get('source') or 'form'}"}],
                 requester=requester, requester_email=requester_email, extra=extra, request_type=sent.get("request_type", ""), database=sent.get("database", ""), source_database=sent.get("source_database", ""),
                 source=sent.get("source") or "form")
        self.requests.insert(0, r)
        return copy.deepcopy(r)

    def add_context(self, request_id, text, source, by):
        r = self._find(request_id)
        r["text"] += f"\n\n--- Added by {by or 'a human'} from {source} ---\n{text}"
        r["history"].append({"at": _now(), "status": r["status"], "note": "More context was merged into this request"})
        return copy.deepcopy(r)

    def approve(self, request_id, approver):
        r = self._find(request_id)
        if r["status"] not in ("awaiting_review", "awaiting_release"):
            raise AgentError(f"{request_id} is {r['status']}; this needs: awaiting_review, awaiting_release.", 409)
        d = r["script"]
        if d.get("errors"):
            raise AgentError("This script cannot be approved yet: " + "; ".join(d["errors"]) + " Use Rework so data-agent fixes it.", 409)
        by = approver or "a human"
        if d["kind"] == "query":
            r["outcome"] = "Query approved. data-agent ran nothing: copy it from the review and run it where you need it."
        else:
            r["outcome"] = (f"Approved by {by}. data-agent runs nothing (she only has read-only access): a person runs the script, with its backup "
                            f"and rollback, on {d['database']}.")
        self._set(r, "done", f"approved by {by}; handed over, not run")
        self._note(r["id"], "done", r["outcome"][:120])
        return copy.deepcopy(r)

    def request_changes(self, request_id, comments, reviewer):
        r = self._find(request_id)
        if r["status"] not in ("awaiting_review", "awaiting_release"):
            raise AgentError(f"{request_id} is {r['status']}; this needs: awaiting_review, awaiting_release.", 409)
        if not comments.strip():
            raise AgentError("Say what data-agent should change.", 409)
        r["revision"] += 1
        r["comments"].append({"revision": r["revision"], "text": comments.strip(), "by": reviewer, "at": _now()})
        self._set(r, "changes_requested", f"rework requested by {reviewer or 'a human'}")
        return copy.deepcopy(r)

    def answer(self, request_id, answer, answers=None, by=""):
        r = self._find(request_id)
        if r["status"] != "waiting_stakeholder":
            raise AgentError(f"{request_id} is {r['status']}; this needs: waiting_stakeholder.", 409)
        open_qs = [q for q in r["stakeholder_qa"] if not q.get("answered_at") and not q.get("answer")]
        given = list(answers) if answers is not None else [answer]
        given = [str(a or "").strip() for a in given] + [""] * (len(open_qs) - len(given))
        for q, a in zip(open_qs, given, strict=False):
            if not a and not q.get("assumption"):
                raise AgentError(f"Answer this question, data-agent has no assumption for it: {q['question']}", 409)
            q["answer"], q["answered_at"] = a, _now()
        n = sum(1 for a in given if a)
        self._set(r, "new", f"{n} of {len(open_qs)} answered by {by or 'a human'}")
        return copy.deepcopy(r)

    def reject(self, request_id, comments, reviewer):
        r = self._find(request_id)
        if r["status"] in ("done", "rejected"):
            raise AgentError(f"{request_id} is already {r['status']}.", 409)
        r["outcome"] = f"Dismissed by {reviewer or 'a human'}" + (f": {comments}" if comments.strip() else "")
        self._set(r, "rejected", r["outcome"])
        return copy.deepcopy(r)

    def databases(self):
        return {"databases": copy.deepcopy(DEMO_DATABASES), "apply_enabled": False, "require_staging": False}

    # ------------------------------------------------------------------ runs
    def _tick_run(self):
        st = self._run
        if st["until"] and time.monotonic() >= st["until"]:
            if st["current"]:
                r = self._find(st["current"])
                if r["status"] in ("new", "changes_requested"):
                    r["revision"] = r.get("revision", 0) + (1 if r["status"] == "changes_requested" else 0)
                    kind = r.get("request_type") or "query"
                    kind = kind if kind in ("query", "function", "index", "schema", "data_fix", "pipeline") else "query"
                    r["script"] = _script(kind, r["title"], "SELECT 1;  -- demo script", "" if kind == "query" else "-- demo rollback", db=r.get("database") or "product",
                                          summary=f"Demo script for: {r['title']}", dry_run={"ran": True, "ok": True, "error": "", "rollback_ok": None,
                                                                                             "up": [{"sql": "SELECT 1", "ok": True, "rowcount": 1, "error": "", "ms": 2}],
                                                                                             "rollback": [], "verify": []})
                    self._set(r, "awaiting_review", f"script drafted and dry-run (demo), revision {r['revision']}")
                    self._note(r["id"], "review", "Script ready for your review in Approvals")
            st.update(until=0.0, current=None, started_at=None, trigger="", last_finished_at=_now())
            if st["queued"]:
                st["queued"] = False
                self._start_run("manual (queued)")

    def _start_run(self, trigger):
        nxt = next((r for r in self.requests if r["status"] in ("new", "changes_requested")), None)
        self._run.update(until=time.monotonic() + self.RUN_SECONDS, current=nxt["id"] if nxt else None, started_at=_now(), trigger=trigger)
        if nxt:
            self._note(nxt["id"], "start", f"Investigating {nxt['id']}", "read-only logins only")

    def run(self):
        self._tick_run()
        if self._run["until"]:
            self._run["queued"] = True
            return {"started": False, "queued": True, **self.run_status(), "note": "A run is already in progress. Yours starts as soon as it finishes."}
        self._start_run("manual")
        return {"started": True, "queued": False, **self.run_status(), "note": "Run started. Results appear when it finishes."}

    def run_status(self):
        self._tick_run()
        st = self._run
        return {"running": bool(st["until"]), "queued_next": st["queued"], "started_at": st["started_at"], "trigger": st["trigger"], "current": st["current"],
                "last_finished_at": st["last_finished_at"], "activity": copy.deepcopy(self.activity[-80:])}

    def get_config(self): return self._config.get_config()

    def update_config(self, values, updated_by): return self._config.update_config(values, updated_by)


def demo_data_config() -> DemoConfig:
    reading, safety, hand = "Reading databases", "What data-agent may change (edit in .env)", "Reporting"
    return DemoConfig("data", [
        _f("dita_poll_interval_minutes", "General", "Poll every (minutes)", "int", 15),
        _f("dita_max_items_per_run", "General", "Max items per run", "int", 10),
        _f("dita_max_loop_steps", "General", "Max investigation steps", "int", 14, help="Tool turns before data-agent must finish"),
        _f("dita_max_questions", "General", "Max questions at once", "int", 10, help="data-agent asks all her questions together, at most this many"),
        _f("dita_question_rounds", "General", "Question rounds per request", "int", 1, help="1 = data-agent asks once; after that she assumes"),
        _f("dita_report_bugs_to_factory", hand, "Report code bugs to Triage", "bool", True),
        _f("dita_max_rows", reading, "Max rows per query", "int", 50, help="Rows one query may return to the model"),
        _f("dita_query_timeout_seconds", reading, "Query timeout (seconds)", "int", 30),
        _f("dita_databases", safety, "Databases", value="product,reporting_store,data_warehouse", kind="readonly", source="env"),
        _f("dita_masked_columns", safety, "Masked column names", value="email,phone,mobile,ssn,tax_id,passport,password,secret,token,iban,account_number,card,address,birth,dob,salary",
           kind="readonly"),
        *copy.deepcopy(_LLM),
        _f("store_backend", _CONN, "State store", "choice", "sqlite", kind="readonly", options=["sqlite", "azure_table"]),
        _f("dita_api_key", _CONN, "API key (X-API-Key)", value="set", kind="secret", source="env", info_key="api_key"),
    ])
