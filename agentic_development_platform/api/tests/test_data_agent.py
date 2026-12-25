"""data-agent in Agentic Development Platform: Triage 'Send to data-agent', script review, production release, questions, blocked scripts, settings."""

from __future__ import annotations

import json

import pytest

from factory_api.adapters.data import DataAgentAdapter
from factory_api.clients.base import AgentError

ITEM = {"iris_item_id": "ITM-D-1", "category": "request", "source": "outlook", "title": "Orders list is slow", "summary": "Filtering by status takes 10 s.",
        "text": "Casey: the orders list is very slow when I filter by status.", "requester": "Casey", "requester_email": "priya@platform.example",
        "suggested_type": "bug", "confidence": "low", "reason": "performance complaint"}


def dita(client):
    return client.app.state.platform.adapters["data"]


def waiting(client):
    return {a["id"]: a for a in client.get("/api/approvals").json()}


def decide(client, approval_id, body):
    return client.post(f"/api/approvals/{approval_id}/decision", json=body)


def test_dita_is_registered_with_the_data_engineer_role(client):
    a = client.get("/api/agents/data").json()
    assert a["name"] == "data-agent" and a["roles"] == ["de"] and a["connected"] is True
    assert a["tasks"] and a["past"]


def test_rework_needs_a_comment_and_goes_back_to_dita(client):
    assert decide(client, "data:script:REQ-DEMO-D01", {"decision": "send_back"}).status_code == 422
    ok = decide(client, "data:script:REQ-DEMO-D01", {"decision": "send_back", "note": "Build it on supplier_id only"})
    assert ok.status_code == 200 and ok.json()["status"] == "sent_back"
    req = client.get("/api/requests/REQ-DEMO-D01").json()
    assert "Rework requested" in req["status"] and "data:script:REQ-DEMO-D01" not in waiting(client)
    assert dita(client).client.requests[0]["comments"][0]["text"] == "Build it on supplier_id only"


def test_dismiss_closes_the_request_without_touching_a_database(client):
    assert decide(client, "data:script:REQ-DEMO-D01", {"decision": "dismiss", "note": "not needed"}).json()["status"] == "dismissed"
    req = client.get("/api/requests/REQ-DEMO-D01").json()
    assert req["closed"] and "Dismissed" in req["status"]
    assert dita(client).client.requests[0]["script"]["applied"] == {}


def test_a_script_with_errors_cannot_be_approved_but_can_be_sent_back(client):
    dita(client).client.requests[0]["script"]["errors"] = ["This UPDATE has no WHERE clause."]
    dita(client).invalidate()
    d = client.get("/api/approvals/data:script:REQ-DEMO-D01").json()
    assert "cannot be approved" in d["blocked"] and "no WHERE clause" in d["blocked"]
    r = decide(client, "data:script:REQ-DEMO-D01", {"decision": "approve"})
    assert r.status_code == 422 and "no WHERE clause" in r.json()["detail"]
    assert "data:script:REQ-DEMO-D01" in waiting(client)  # still waiting, nothing was recorded
    assert dita(client).client.requests[0]["script"]["applied"] == {}
    assert decide(client, "data:script:REQ-DEMO-D01", {"decision": "send_back", "note": "Add the WHERE clause"}).status_code == 200


def test_dita_questions_come_together_and_blank_means_her_assumption(client):
    d = client.get("/api/approvals/data:question:REQ-DEMO-D03").json()
    assert len(d["questions"]) == 2 and d["needs_answer"] and d["agent_name"] == "data-agent"
    r = decide(client, "data:question:REQ-DEMO-D03", {"decision": "approve", "answers": ["Yes, count cancelled ones too", ""]})
    assert r.status_code == 200 and r.json()["status"] == "answered"
    qa = dita(client).client.requests[2]["stakeholder_qa"]
    assert qa[0]["answer"] == "Yes, count cancelled ones too" and qa[1]["answer"] == ""
    assert "data:question:REQ-DEMO-D03" not in waiting(client)


def test_a_query_is_delivered_and_dita_runs_nothing(client):
    q = dita(client).client.requests[0]
    q["script"].update(kind="query", rollback_sql="", backup_sql="")
    dita(client).invalidate()
    d = client.get("/api/approvals/data:script:REQ-DEMO-D01").json()
    assert d["approve_label"] == "Approve query" and "runs nothing" in d["on_approve"]
    decide(client, "data:script:REQ-DEMO-D01", {"decision": "approve"})
    assert q["status"] == "done" and q["script"]["applied"] == {}


def test_findings_only_request_shows_the_answer_and_needs_no_approval(client):
    req = client.get("/api/requests/REQ-DEMO-D04").json()
    assert req["type"] == "data" and "14 of 5,208 RMAs have no customer" in req["desc"]
    assert not any(a["request_id"] == "REQ-DEMO-D04" for a in client.get("/api/approvals").json())


def test_data_databases_lists_names_and_logins_but_never_connection_strings(client):
    v = client.get("/api/data/databases").json()
    assert [d["name"] for d in v["databases"]] == ["product", "reporting_store", "data_warehouse"] and v["available"] is True
    wh = next(d for d in v["databases"] if d["name"] == "data_warehouse")
    assert wh["read"] is True and wh["sandbox"] is False and wh["production"] is False
    assert "://" not in json.dumps(v)


def test_triage_send_to_dita_keeps_the_id_and_needs_no_type(client):
    rid = client.post("/api/intake/items", json=ITEM).json()["id"]
    r = client.post(f"/api/triage/{rid}", json={"action": "send", "target": "data", "database": "product", "script_kind": "index"})
    assert r.status_code == 200 and r.json()["status"] == "sent" and r.json()["type"] == "data" and r.json()["triaged_by"] == "Alex"
    req = client.get(f"/api/requests/{rid}").json()
    assert req["type"] == "data" and req["type_label"] == "Data · index" and req["triage"]["status"] == "sent"
    assert req["status"].startswith("Sent to data-agent") and req["stage_label"] == "Investigate"
    assert req["timeline"][0]["who"] == "inbox-agent" and any(link["ref"] == "data" for link in req["links"])
    sent = dita(client).client.requests[0]
    assert sent["id"] == rid and sent["database"] == "product" and sent["request_type"] == "index" and sent["extra"]["triaged_by"] == "Alex"
    assert client.post(f"/api/triage/{rid}", json={"action": "dismiss"}).status_code == 409  # already sent
    log = client.get("/api/log", params={"agent": "data"}).json()
    assert any(e["event"].startswith("Sent to data-agent (index): Orders list is slow") and e["by"] == "Alex" for e in log)


def test_triage_send_to_dita_rejects_an_unknown_database_and_twice(client):
    rid = client.post("/api/intake/items", json=ITEM).json()["id"]
    bad = client.post(f"/api/triage/{rid}", json={"action": "send", "target": "data", "database": "payroll"})
    assert bad.status_code == 422 and "payroll" in bad.json()["detail"]
    assert client.get(f"/api/requests/{rid}").json()["triage"]["status"] == "triage"  # nothing happened
    assert client.post(f"/api/triage/{rid}", json={"action": "send", "target": "data"}).status_code == 200  # database is optional
    again = client.post("/api/intake/items", json={**ITEM, "iris_item_id": "ITM-D-2"}).json()["id"]
    dita(client).client.requests.insert(0, {**dita(client).client.requests[0], "id": again})
    assert client.post(f"/api/triage/{again}", json={"action": "send", "target": "data"}).status_code == 409  # data-agent already has that id


def test_merging_into_a_request_with_dita_adds_the_text_there(client):
    a = client.post("/api/intake/items", json=ITEM).json()["id"]
    b = client.post("/api/intake/items", json={**ITEM, "iris_item_id": "ITM-D-3", "title": "Same slowness, other user", "text": "Joe: same here"}).json()["id"]
    client.post(f"/api/triage/{a}", json={"action": "send", "target": "data"})
    assert client.post(f"/api/triage/{b}", json={"action": "merge", "merge_into": a}).status_code == 200
    assert "Joe: same here" in dita(client).client.requests[0]["text"]


def test_a_code_bug_dita_reports_lands_in_triage_labelled_as_hers(client):
    body = {**ITEM, "iris_item_id": "dita-REQ-X", "source": "dita", "source_label": "Data engineer agent (data-agent)", "title": "Import skips customer_id",
            "suggested_type": "bug", "confidence": "high"}
    rid = client.post("/api/intake/items", json=body).json()["id"]
    req = client.get(f"/api/requests/{rid}").json()
    assert req["timeline"][0]["who"] == "data-agent" and any(link["ref"] == "data" for link in req["links"]) and not any(link["ref"] == "iris" for link in req["links"])
    assert client.post(f"/api/triage/{rid}", json={"action": "send", "type": "bug"}).status_code == 200  # a Human sends it on to analyst-agent


def test_dita_run_now_and_a_new_request_becomes_a_script_to_review(client):
    rid = client.post("/api/intake/items", json=ITEM).json()["id"]
    client.post(f"/api/triage/{rid}", json={"action": "send", "target": "data", "script_kind": "query"})
    assert client.post("/api/agents/data/run").status_code == 200
    dita(client).client._run["until"] = 0.0001  # the demo run ends right away
    got = {a["request_id"] for a in client.get("/api/approvals").json()}
    assert rid in got


def test_dita_settings_keep_the_safety_switches_read_only(client):
    cfg = client.get("/api/agents/data/config").json()
    by_key = {f["key"]: f for f in cfg["fields"]}
    for k in ("dita_databases", "dita_masked_columns"):
        assert by_key[k]["kind"] == "readonly"
    assert "dita_apply_enabled" not in by_key and "dita_require_staging" not in by_key  # data-agent has no apply switch
    assert client.post("/api/agents/data/config", json={"values": {"dita_apply_enabled": True}}).status_code == 422
    ok = client.post("/api/agents/data/config", json={"values": {"dita_max_rows": 20}})
    assert ok.status_code == 200 and ok.json()["changed"] == ["dita_max_rows"]
    log = client.get("/api/log", params={"agent": "data"}).json()
    assert any(e["event"].startswith("Settings changed: Max rows per query") for e in log)


def test_unreachable_dita_does_not_take_the_page_down(client):
    def boom(*a, **k):
        raise AgentError("data-agent is not reachable: connection refused")

    ad = dita(client)
    ad.client.list_requests = boom
    ad.client.health = lambda: False
    ad.invalidate()
    o = client.get("/api/overview").json()
    assert next(a for a in o["agents"] if a["id"] == "data")["connected"] is False
    assert client.get("/api/approvals").status_code == 200


def test_dita_adapter_is_the_one_built_for_data_in_live_mode():
    from factory_api.core.config import Settings
    from factory_api.services.registry import build_adapters

    a = build_adapters(Settings(mode="live", api_key="k", agents="data", dita_url="http://dita.test", dita_api_key="d"))["data"]
    assert isinstance(a, DataAgentAdapter) and a.spec.name == "data-agent"


@pytest.mark.parametrize("status,kind", [("awaiting_review", "waiting"), ("done", "done"), ("failed", "error"), ("rejected", "idle")])
def test_request_kinds_follow_dita_statuses(client, status, kind):
    ad = dita(client)
    ad.client.requests[3]["status"] = status
    ad.client.requests[3]["error"] = "boom"
    ad.invalidate()
    assert client.get("/api/requests/REQ-DEMO-D04").json()["kind"] == kind


def test_iris_can_suggest_data_and_triage_points_at_dita(client):
    rid = client.post("/api/intake/items", json={**ITEM, "iris_item_id": "ITM-D-9", "suggested_type": "data", "confidence": "high"}).json()["id"]
    req = client.get(f"/api/requests/{rid}").json()
    assert req["triage"]["suggested_type"] == "data" and req["type"] == "data" and req["type_label"].endswith("(inbox-agent suggests)")
    # one click on Send to analyst-agent cannot use "data": it says where to go instead
    no = client.post(f"/api/triage/{rid}", json={"action": "send"})
    assert no.status_code == 422 and "Send to data-agent" in no.json()["detail"]
    assert client.get(f"/api/requests/{rid}").json()["triage"]["status"] == "triage"
    # sending it to analyst-agent with a type of the Human's choosing still works
    again = client.post("/api/intake/items", json={**ITEM, "iris_item_id": "ITM-D-10", "suggested_type": "data"}).json()["id"]
    assert client.post(f"/api/triage/{again}", json={"action": "send", "type": "bug"}).json()["type"] == "bug"
    # and to data-agent: the suggestion is kept and counts as accepted
    ok = client.post(f"/api/triage/{rid}", json={"action": "send", "target": "data"})
    assert ok.status_code == 200 and ok.json()["type"] == "data" and ok.json()["suggested_type"] == "data"
    assert "inbox-agent suggested" not in " ".join(e["event"] for e in client.get("/api/log", params={"agent": "data"}).json())


def test_an_unknown_suggested_type_is_still_dropped(client):
    rid = client.post("/api/intake/items", json={**ITEM, "iris_item_id": "ITM-D-11", "suggested_type": "banana"}).json()["id"]
    assert client.get(f"/api/requests/{rid}").json()["triage"]["suggested_type"] == ""


def test_triage_send_migration_needs_two_different_known_databases_and_passes_both(client):
    rid = client.post("/api/intake/items", json=ITEM).json()["id"]
    path = f"/api/triage/{rid}"
    base = {"action": "send", "target": "data", "script_kind": "migration"}
    only_target = client.post(path, json={**base, "database": "product"})
    assert only_target.status_code == 422 and "both databases" in only_target.json()["detail"]
    same = client.post(path, json={**base, "database": "product", "source_database": "product"})
    assert same.status_code == 422 and "two different" in same.json()["detail"]
    unknown = client.post(path, json={**base, "database": "product", "source_database": "payroll"})
    assert unknown.status_code == 422 and "payroll" in unknown.json()["detail"]
    assert client.get(f"/api/requests/{rid}").json()["triage"]["status"] == "triage"  # nothing was sent
    ok = client.post(path, json={**base, "database": "product", "source_database": "reporting_store"})
    assert ok.status_code == 200 and ok.json()["status"] == "sent"
    sent = dita(client).client.requests[0]
    assert sent["request_type"] == "migration" and sent["database"] == "product" and sent["source_database"] == "reporting_store"
    assert client.get(f"/api/requests/{rid}").json()["type_label"] == "Data · migration"


def test_source_database_is_dropped_for_other_script_kinds(client):
    rid = client.post("/api/intake/items", json=ITEM).json()["id"]
    r = client.post(f"/api/triage/{rid}", json={"action": "send", "target": "data", "database": "product", "script_kind": "index",
                                                "source_database": "reporting_store"})
    assert r.status_code == 200 and dita(client).client.requests[0]["source_database"] == ""


def test_a_migration_script_shows_the_copy_plan_counts_and_copy_script_to_the_reviewer(client):
    from factory_api.adapters.data import script_sections

    d = {"kind": "migration", "title": "Move metric", "summary": "s", "database": "product", "source_database": "reporting_store",
         "up_sql": "CREATE TABLE metric (id integer);", "rollback_sql": "DROP TABLE metric;", "errors": [], "review_flags": [],
         "migration": {"tables": [{"source": "dbo.Metric", "target": "public.metric", "verify": "checksum",
                                   "columns": [{"source": "Id", "target": "id", "source_type": "int", "target_type": "integer"}]}],
                       "source_counts": {"dbo.Metric": 12345}},
         "copy_script": "def main():\n    pass\n", "dry_run": {"ran": False, "ok": None, "reason": "data-agent runs nothing."}}
    text = json.dumps([s.model_dump() for s in script_sections({"id": "REQ-1", "title": "t"}, d)])
    assert "reporting_store -> product" in text and "12,345 rows" in text and "int -> integer" in text
    assert "Creates the empty target tables" in text and "def main" in text and "Dry-run" not in text


def test_dita_script_reviews_say_nothing_was_executed_and_approving_only_hands_over(client):
    q = waiting(client)
    assert {"data:script:REQ-DEMO-D01", "data:script:REQ-DEMO-D02", "data:question:REQ-DEMO-D03"} <= set(q)
    assert not any(k.startswith("data:release:") for k in q)
    assert q["data:script:REQ-DEMO-D01"]["role_label"] == "Data Engineer"
    d = client.get("/api/approvals/data:script:REQ-DEMO-D01").json()
    heads = {s["heading"]: s for s in d["sections"]}
    assert "CREATE INDEX CONCURRENTLY idx_purchase_orders_supplier_status" in heads["The change (SQL)"]["text"]
    assert "DROP INDEX" in heads["Rollback (undoes the change)"]["text"]
    assert "runs nothing" in heads["How it was checked (nothing was executed)"]["text"]
    assert d["approve_label"] == "Approve and hand over" and "changes nothing" in d["on_approve"] and d["blocked"] == ""
    assert not any("sandbox" in s["heading"].lower() or "staging" in s["heading"].lower() for s in d["sections"])
    r = decide(client, "data:script:REQ-DEMO-D01", {"decision": "approve"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    req = client.get("/api/requests/REQ-DEMO-D01").json()
    assert "runs nothing" in req["status"] or "handed over" in req["status"] or req["stage_label"] == "Apply"
    assert dita(client).client.requests[0]["status"] == "done" and dita(client).client.requests[0]["script"]["applied"] == {}
    assert "data:script:REQ-DEMO-D01" not in waiting(client) and not any(k.startswith("data:release:") for k in waiting(client))
