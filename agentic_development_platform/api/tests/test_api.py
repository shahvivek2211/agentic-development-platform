import time

import pytest
from fastapi.testclient import TestClient

from factory_api.core.config import Settings
from factory_api.main import create_app
from factory_api.services.registry import build_adapters


def waiting(client):
    return {a["id"]: a for a in client.get("/api/approvals").json()}


def test_overview_has_ana_iris_and_dita(client):
    o = client.get("/api/overview").json()
    assert [a["id"] for a in o["agents"]] == ["analyst", "iris", "data"]
    assert o["tools"] == []
    assert {s["label"] for s in o["summary"]} >= {"Waiting for Human", "Open requests"}


def test_unified_queue_has_every_kind(client):
    kinds = {a["kind"] for a in client.get("/api/approvals").json()}
    assert kinds == {"plan", "question", "term", "lesson", "draft", "script"}  # data-agent no longer has a production-release approval


def test_approving_plan_creates_tickets_in_ana_and_is_logged(client):
    a = waiting(client)["analyst:plan:REQ-0412"]
    assert a["status"] == "waiting"
    d = client.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approve"}).json()
    assert d["status"] == "approved" and d["decided_by"] == "Alex"
    r = client.get("/api/requests/REQ-0412").json()
    assert r["status"].startswith("Tickets created")
    assert any(x["type"] == "ticket" for x in r["links"])
    assert "analyst:plan:REQ-0412" not in waiting(client)
    assert any("Approved" in e["event"] and e["by"] == "Alex" for e in client.get("/api/log").json())


def test_send_back_requires_comment_then_revises(client):
    aid = "analyst:plan:REQ-0412"
    assert client.post(f"/api/approvals/{aid}/decision", json={"decision": "send_back"}).status_code == 422
    ok = client.post(f"/api/approvals/{aid}/decision", json={"decision": "send_back", "note": "Split the UI ticket"})
    assert ok.status_code == 200 and ok.json()["status"] == "sent_back"
    assert client.get("/api/requests/REQ-0412").json()["kind"] == "running"
    assert client.get("/api/log", params={"comments_only": True}).json()[0]["comment"] == "Split the UI ticket"


def test_dismissing_plan_closes_request_without_tickets(client):
    aid = "analyst:plan:REQ-0412"
    assert client.get(f"/api/approvals/{aid}").json()["can_dismiss"] is True
    d = client.post(f"/api/approvals/{aid}/decision", json={"decision": "dismiss", "note": "Customer cancelled the change"})
    assert d.status_code == 200
    d = d.json()
    assert d["status"] == "dismissed" and d["decided_by"] == "Alex" and d["decided_note"] == "Customer cancelled the change"
    assert aid not in waiting(client)
    r = client.get("/api/requests/REQ-0412").json()
    assert r["closed"] is True and r["status"].startswith("Dismissed")
    assert not any(x["type"] == "ticket" for x in r["links"])  # nothing went to Azure Boards
    assert any(e["event"].startswith("Dismissed") and e["result"] == "Dismissed" for e in client.get("/api/log").json())
    decided = {a["id"]: a for a in client.get("/api/approvals", params={"status": "decided"}).json()}
    assert decided[aid]["status"] == "dismissed"
    assert client.post(f"/api/approvals/{aid}/decision", json={"decision": "dismiss"}).status_code == 409  # already decided


def test_question_can_be_dismissed_without_an_answer(client):
    aid = "analyst:question:REQ-0410"
    r = client.post(f"/api/approvals/{aid}/decision", json={"decision": "dismiss"})
    assert r.status_code == 200 and r.json()["status"] == "dismissed"
    assert client.get("/api/requests/REQ-0410").json()["closed"] is True


def test_terms_and_drafts_cannot_be_dismissed(client):
    q = waiting(client)
    term = next(a for a in q.values() if a["kind"] == "term")
    draft = next(a for a in q.values() if a["kind"] == "draft")
    for a in (term, draft):
        assert client.get(f"/api/approvals/{a['id']}").json()["can_dismiss"] is False
        assert client.post(f"/api/approvals/{a['id']}/decision", json={"decision": "dismiss"}).status_code == 422


def test_questions_come_together_and_are_answered_in_one_go(client):
    aid = "analyst:question:REQ-0410"
    d = client.get(f"/api/approvals/{aid}").json()
    assert d["title"] == "analyst-agent has 4 questions on REQ-0410" and d["approve_label"] == "Send answers"
    assert d["questions"][3]["learns"].startswith("analyst-agent saves your answer as the Epic for Supply Chain → Sales Orders")
    assert d["questions"][0]["learns"] == ""
    assert [q["assumption"] for q in d["questions"]][2] == "The rate on the invoice date."
    assert "does not ask again" in d["on_approve"]
    assert any(s["heading"].startswith("Not asked") for s in d["sections"])  # over-the-limit questions, as assumptions
    assert client.post(f"/api/approvals/{aid}/decision", json={"decision": "send_back", "note": "x"}).status_code == 422
    assert client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve", "answers": ["a", "b", "c", "d", "e"]}).status_code == 422
    r = client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve", "answers": ["Use the default currency", "", "Invoice date"]}).json()
    assert r["status"] == "answered" and r["history"][0]["comment"] == (
        "1. Use the default currency\n2. (left to analyst-agent: Exports show both, in two columns.)\n3. Invoice date\n"
        "4. (left to analyst-agent: SCM (the supply chain Epic))")
    req = client.get("/api/requests/REQ-0410").json()
    assert any("2 of 4 answered" in e["what"] for e in req["timeline"]) and req["activity"][-1]["text"].startswith("Got your answers")


def test_blank_answers_mean_assumptions_but_a_question_without_one_needs_an_answer(client):
    aid = "analyst:question:REQ-0410"
    ok = client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve"})  # all blank: analyst-agent uses her assumptions
    assert ok.status_code == 200 and ok.json()["status"] == "answered"

    from factory_api.adapters.analyst import AnalystAdapter

    a = AnalystAdapter.__new__(AnalystAdapter)
    detail = a._question_approval({"id": "R1", "title": "t", "stakeholder_qa": [{"question": "Which roles?", "answer": ""}], "history": []})
    assert detail.questions[0].assumption == "" and "assumption shown" not in detail.on_approve


def test_glossary_term_needs_meaning(client):
    aid = "analyst:term:GT-demo01"
    assert client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve"}).status_code == 422
    r = client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve", "meaning": "Log of sorting and rework actions"})
    assert r.status_code == 200


def test_iris_draft_approve_and_reject(client):
    drafts = [a for a in client.get("/api/approvals").json() if a["kind"] == "draft"]
    assert len(drafts) == 2
    detail = client.get(f"/api/approvals/{drafts[0]['id']}").json()
    assert detail["gate"] == "outgoing message"
    hub = next(d for d in drafts if "HubSpot" in d["detail"])
    h = client.get(f"/api/approvals/{hub['id']}").json()
    assert h["editable_body"]
    ok = client.post(f"/api/approvals/{hub['id']}/decision", json={"decision": "approve", "edited_body": "Hello, short version."})
    assert ok.json()["status"] == "approved"
    other = next(d for d in drafts if d["id"] != hub["id"])
    assert client.post(f"/api/approvals/{other['id']}/decision", json={"decision": "send_back"}).status_code == 422
    assert client.post(f"/api/approvals/{other['id']}/decision", json={"decision": "send_back", "note": "Not needed"}).json()["status"] == "sent_back"


def test_deciding_twice_conflicts(client):
    aid = "analyst:plan:REQ-0412"
    client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve"})
    assert client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve"}).status_code == 409


def test_decided_tab_and_detail_snapshot(client):
    aid = "analyst:plan:REQ-0412"
    client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve"})
    decided = client.get("/api/approvals", params={"status": "decided"}).json()
    assert decided[0]["id"] == aid and decided[0]["status"] == "approved"
    d = client.get(f"/api/approvals/{aid}").json()
    assert any(s["kind"] == "tickets" for s in d["sections"]) and d["history"][0]["verdict"] == "Approved"


def test_new_request_lands_in_triage(client):
    r = client.post("/api/requests", json={"kind": "reference", "title": "Dashboard like the supplier portal", "text": "Same layout",
                                           "reference_kind": "internal", "reference_app": "supplier-portal"})
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "Waiting for triage" and "Reference: internal app Supplier Portal" in body["desc"] and body["stage_label"] == "Triage"
    assert any(x["id"] == body["id"] for x in client.get("/api/triage", params={"category": "request"}).json())
    assert client.post("/api/requests", json={"title": ""}).status_code == 422


def test_reference_apps_lists_anas_internal_apps(client):
    v = client.get("/api/reference-apps").json()
    assert v["available"] and [a["name"] for a in v["apps"] if a["cloned"]] == ["Supplier Portal", "QMS Classic"] and v["note"] == ""


def test_external_reference_ask_needs_a_link_and_reaches_ana(client):
    bad = client.post("/api/requests", json={"kind": "reference", "title": "Inbox like Acme", "reference_kind": "external", "reference_app": "Acme"})
    assert bad.status_code == 422 and "https://" in bad.json()["detail"]
    long = client.post("/api/requests", json={"kind": "reference", "title": "x", "reference_kind": "external", "reference_app": "https://a.example/" + "x" * 200})
    assert long.status_code == 422 and "too long" in long.json()["detail"]
    r = client.post("/api/requests", json={"kind": "reference", "title": "Inbox like Acme", "text": "Same inbox",
                                           "reference_kind": "external", "reference_app": "https://acme.example/inbox"}).json()
    assert "Reference: external app https://acme.example/inbox (link only, no code)" in r["desc"]
    assert {"type": "source", "label": "Open the reference app", "ref": "", "url": "https://acme.example/inbox"} in r["links"]
    sent = client.post(f"/api/triage/{r['id']}", json={"action": "send", "type": "feature"})
    assert sent.status_code == 200
    after = client.get(f"/api/requests/{r['id']}").json()
    assert "external app https://acme.example/inbox" in after["desc"] and any(x["label"] == "Open the reference app" for x in after["links"])
    assert not any(x["label"].startswith("inbox-agent") for x in after["links"])  # logged by a person, not read by inbox-agent


def test_internal_reference_must_be_one_of_anas_apps(client):
    def post(app, kind="internal"):
        return client.post("/api/requests", json={"kind": "reference", "title": "x", "reference_kind": kind, "reference_app": app})
    assert post("unknown-app").status_code == 422
    assert post("").status_code == 422
    assert post("https://acme.example").status_code == 422  # a link belongs under External
    assert "internal app QMS Classic" in post("qms_classic").json()["desc"]  # case, '-', '_' and spaces don't matter
    client.post("/api/agents/analyst/config", json={"values": {"ana_allowed_apps": "Supplier Portal"}})
    assert post("QMS Classic").status_code == 422 and post("Supplier Portal").status_code == 201


def test_request_filters_and_flows(client):
    bugs = client.get("/api/requests", params={"type": "bug"}).json()
    assert bugs and all(r["type"] == "bug" for r in bugs)
    assert bugs[0]["flow"][:3] == ["Intake", "Triage", "Reproduce"]


ITEM = {"iris_item_id": "ITM-T-1", "category": "request", "source": "teams_chat", "title": "Bulk close RMAs", "summary": "Close many RMAs at once.",
        "text": "Sam: can we close RMAs in bulk?", "requester": "Sam", "suggested_type": "feature", "confidence": "low",
        "reason": "new capability", "question": "Or is it a change to the existing close action?"}


def test_iris_pushes_with_its_own_key_and_pushes_are_idempotent():
    from fastapi.testclient import TestClient

    from factory_api.core.config import Settings
    from factory_api.main import create_app

    s = Settings(mode="demo", database_url="sqlite:///:memory:", api_key="web", intake_api_key="iris")
    with TestClient(create_app(s)) as c:
        assert c.post("/api/intake/items", json=ITEM).status_code == 401
        assert c.post("/api/intake/items", json=ITEM, headers={"X-API-Key": "web"}).status_code == 401  # the web key can't push
        first = c.post("/api/intake/items", json=ITEM, headers={"X-API-Key": "iris"}).json()
        again = c.post("/api/intake/items", json={**ITEM, "title": "Bulk close RMAs (edited)"}, headers={"X-API-Key": "iris"}).json()
        assert first["created"] and not again["created"] and first["id"] == again["id"] and first["id"].startswith("REQ-")
        assert c.get("/api/triage", headers={"X-API-Key": "iris"}).status_code == 401  # inbox-agent's key only works on intake
        items = c.get("/api/triage", headers={"X-API-Key": "web"}).json()
        mine = next(i for i in items if i["id"] == first["id"])
        assert mine["title"] == "Bulk close RMAs (edited)" and mine["question"].startswith("Or is it")


def test_triage_send_with_changed_type_reaches_ana_with_the_same_id(client):
    rid = client.post("/api/intake/items", json=ITEM).json()["id"]
    r = client.post(f"/api/triage/{rid}", json={"action": "send"})  # inbox-agent suggested feature: one click sends it as feature
    assert r.status_code == 200 and r.json()["type"] == "feature"
    rid2 = client.post("/api/intake/items", json={**ITEM, "iris_item_id": "ITM-T-2", "suggested_type": ""}).json()["id"]
    assert client.post(f"/api/triage/{rid2}", json={"action": "send"}).status_code == 422  # no type yet
    r = client.post(f"/api/triage/{rid2}", json={"action": "send", "type": "change"})
    assert r.status_code == 200 and r.json()["status"] == "sent" and r.json()["triaged_by"] == "Alex"
    req = client.get(f"/api/requests/{rid2}").json()
    assert req["type"] == "change" and req["status"].startswith("Sent to analyst-agent") and req["triage"]["status"] == "sent"
    assert req["stage_label"] == "Plan" and req["timeline"][0]["who"] == "inbox-agent"
    assert client.post(f"/api/triage/{rid2}", json={"action": "dismiss"}).status_code == 409  # already sent
    log = client.get("/api/log", params={"agent": "analyst"}).json()
    assert any(e["event"].startswith("Sent to analyst-agent as change: Bulk close RMAs") and e["by"] == "Alex" for e in log)
    rid3 = client.post("/api/intake/items", json={**ITEM, "iris_item_id": "ITM-T-9"}).json()["id"]
    client.post(f"/api/triage/{rid3}", json={"action": "send", "type": "bug"})
    log = client.get("/api/log", params={"agent": "analyst"}).json()
    assert any("Sent to analyst-agent as bug (inbox-agent suggested feature)" in e["event"] for e in log)  # corrections are visible


def test_triage_merge_and_dismiss(client):
    a = client.post("/api/intake/items", json=ITEM).json()["id"]
    b = client.post("/api/intake/items", json={**ITEM, "iris_item_id": "ITM-T-3", "text": "Raj: same, bulk close please"}).json()["id"]
    assert client.post(f"/api/triage/{b}", json={"action": "merge"}).status_code == 422
    r = client.post(f"/api/triage/{b}", json={"action": "merge", "merge_into": a})
    assert r.status_code == 200 and r.json()["status"] == "merged"
    open_ids = [i["id"] for i in client.get("/api/triage", params={"category": "request"}).json()]
    assert a in open_ids and b not in open_ids
    target = client.get(f"/api/requests/{a}").json()
    assert "Raj: same, bulk close please" in target["desc"] and target["triage"]["related"] == [b]
    assert client.get(f"/api/requests/{b}").json()["closed"] is True
    r = client.post(f"/api/triage/{a}", json={"action": "dismiss", "note": "Not now"})
    assert r.json()["status"] == "dismissed" and r.json()["note"] == "Not now"
    done = client.get("/api/triage", params={"state": "done"}).json()
    assert {a, b} <= {i["id"] for i in done}


def test_messages_draft_only_on_request_and_can_become_requests(client):
    msgs = client.get("/api/triage", params={"category": "message"}).json()
    assert msgs and all(m["category"] == "message" for m in msgs)
    waiting_before = len(client.get("/api/approvals").json())
    m = next(x for x in msgs if x["can_draft_reply"])
    r = client.post(f"/api/triage/{m['id']}", json={"action": "draft_reply", "instructions": "Say Drew has the REVIEWER role now."})
    assert r.status_code == 200 and r.json()["status"] == "replying" and r.json()["draft_ids"]
    approvals = client.get("/api/approvals").json()
    assert len(approvals) == waiting_before + 1  # the draft now waits in Approvals; nothing was sent
    assert client.post(f"/api/triage/{m['id']}", json={"action": "draft_reply"}).status_code == 409  # one open draft at a time
    other = next(x for x in msgs if x["id"] != m["id"])
    assert client.post(f"/api/triage/{other['id']}", json={"action": "send", "type": "bug"}).status_code == 422
    r = client.post(f"/api/triage/{other['id']}", json={"action": "make_request", "type": "change"})
    assert r.json()["category"] == "request" and r.json()["suggested_type"] == "change"
    counts = client.get("/api/triage/counts").json()
    assert counts["requests"] >= 1


def test_teams_items_cannot_get_reply_drafts(client):
    req = next(i for i in client.get("/api/triage", params={"category": "request"}).json() if i["source"] == "teams_chat")
    assert client.post(f"/api/triage/{req['id']}", json={"action": "draft_reply"}).status_code == 422


def test_overview_counts_triage(client):
    labels = {x["label"]: x["value"] for x in client.get("/api/overview").json()["summary"]}
    assert int(labels["Waiting for triage"]) >= 4


def test_agent_pages_pause_run_and_instructions(client):
    a = client.get("/api/agents/analyst").json()
    assert a["tasks"] and a["past"] and a["upcoming"]
    assert client.post("/api/agents/analyst/pause", json={"paused": True}).json()["status"] == "paused"
    assert client.post("/api/agents/analyst/run").status_code == 409
    client.post("/api/agents/analyst/pause", json={"paused": False})
    assert client.post("/api/agents/analyst/run").status_code == 200
    assert client.post("/api/agents/iris/instructions", json={"text": "Keep replies short"}).status_code == 201
    assert client.get("/api/agents/iris").json()["instructions"][0]["text"] == "Keep replies short"
    assert client.get("/api/agents/cora").status_code == 404


def test_releases_empty_until_a_release_tool_is_registered(client):
    assert client.get("/api/releases").json() == []


def test_kpis_cover_every_agent_with_definitions(client):
    k = client.get("/api/kpis").json()
    assert [g["agent_id"] for g in k["by_agent"]] == ["analyst", "iris", "data"]
    assert [len(g["kpis"]) for g in k["by_agent"]] == [2, 2, 2]  # inbox-agent: triage only
    for g in k["by_agent"]:
        for x in g["kpis"]:
            assert x["formula"] and x["params"] and x["definition"]
    assert k["by_agent"][0]["kpis"][0]["value"].endswith("%")
    assert len(k["overall"]) == 3


def test_log_filter_by_agent(client):
    rows = client.get("/api/log", params={"agent": "iris"}).json()
    assert rows and {r["agent_id"] for r in rows} == {"iris"}


def test_live_mode_requires_api_key():
    s = Settings(mode="live", database_url="sqlite:///:memory:", api_key="secret", agents="iris", iris_url="http://127.0.0.1:9")
    with TestClient(create_app(s)) as c:
        assert c.get("/health").status_code == 200
        assert c.get("/api/overview").status_code == 401
        r = c.get("/api/overview", headers={"X-API-Key": "secret"})
        assert r.status_code == 200
        assert r.json()["agents"][0]["status"] == "error"  # inbox-agent unreachable must not break the page
    s2 = Settings(mode="live", database_url="sqlite:///:memory:", api_key="", agents="iris")
    with TestClient(create_app(s2)) as c:
        assert c.get("/api/overview").status_code == 503


def test_unknown_agent_in_config_fails_fast():
    with pytest.raises(ValueError):
        build_adapters(Settings(mode="demo", agents="analyst,nope"))


def test_agent_settings_round_trip_and_log(client):
    d = client.get("/api/agents/iris/config").json()
    assert d["agent"] == "iris" and "Outlook" in d["groups"]
    token = next(f for f in d["fields"] if f["key"] == "hubspot_access_token")
    assert token["kind"] == "secret" and token["value"] is None

    r = client.post("/api/agents/iris/config", json={"values": {"max_emails_per_run": "10", "dry_run": True}})
    assert r.status_code == 200, r.text
    assert sorted(r.json()["changed"]) == ["dry_run", "max_emails_per_run"]
    f = next(f for f in r.json()["fields"] if f["key"] == "max_emails_per_run")
    assert (f["value"], f["source"], f["updated_by"]) == (10, "ui", "Alex")

    log = client.get("/api/log?agent=iris").json()
    entry = next(e for e in log if e["event"].startswith("Settings changed"))
    assert entry["by"] == "Alex" and "MAX_EMAILS_PER_RUN = 10" in entry["comment"]

    reset = client.post("/api/agents/iris/config", json={"values": {"max_emails_per_run": None}}).json()
    assert next(f for f in reset["fields"] if f["key"] == "max_emails_per_run")["source"] == "default"


def test_agent_settings_rejects_secrets_and_unknown_agents(client):
    r = client.post("/api/agents/iris/config", json={"values": {"hubspot_access_token": "pat-x"}})
    assert r.status_code == 422
    assert client.post("/api/agents/iris/config", json={"values": {}}).status_code == 422
    assert client.post("/api/agents/analyst/config", json={"values": {"ana_duplicate_threshold": "high"}}).status_code == 422
    assert client.get("/api/agents/nobody/config").status_code == 404


def test_decided_list_has_one_row_per_approval(client):
    rows = client.get("/api/approvals?status=decided").json()
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids))
    # seed: REQ-DEMO-01 was sent back, then approved; the list shows the latest decision, the detail keeps both
    assert next(r for r in rows if r["id"] == "analyst:plan:REQ-DEMO-01")["status"] == "approved"
    hist = client.get("/api/approvals/analyst:plan:REQ-DEMO-01").json()["history"]
    assert [h["verdict"] for h in hist] == ["Approved", "Rework requested"]


def test_every_demo_setting_has_a_tooltip(client):
    for agent in ("iris", "analyst", "data"):
        for f in client.get(f"/api/agents/{agent}/config").json()["fields"]:
            assert f["info"].get("what") and f["info"].get("how"), f"{agent}.{f['key']} has no tooltip"


def test_run_now_during_a_run_is_queued_and_progress_is_visible(client, monkeypatch):
    from factory_api.adapters.base import Adapter
    from factory_api.clients.demo import DemoAna

    monkeypatch.setattr(DemoAna, "RUN_SECONDS", 0.3)
    monkeypatch.setattr(Adapter, "ttl", 0.0)  # no 3-second page cache: see each change at once
    rid = client.post("/api/intake/items", json={**ITEM, "iris_item_id": "ITM-RUN-1"}).json()["id"]
    client.post(f"/api/triage/{rid}", json={"action": "send"})
    assert "next run" in client.get(f"/api/requests/{rid}").json()["status"]  # idle analyst-agent: says how to start a run

    first = client.post("/api/agents/analyst/run").json()
    assert first["started"] is True and first["current"] == rid
    ana = next(a for a in client.get("/api/overview").json()["agents"] if a["id"] == "analyst")
    assert ana["status"] == "running" and ana["run"]["running"] and ana["run"]["current"] == rid
    assert ana["run"]["current_title"] == ITEM["title"] and ana["tasks"][0]["ref"] == rid and ana["tasks"][0]["status"] == "running"
    req = client.get(f"/api/requests/{rid}").json()
    assert req["status"] == "analyst-agent is working on this now: Thinking" and req["kind"] == "running" and req["working_now"] is True
    assert req["activity"][0]["text"] == f"Started planning {rid}" and req["activity"][-1]["status"] == "active"
    assert ana["run"]["activity"][-1]["request_id"] == rid

    second = client.post("/api/agents/analyst/run").json()  # clicked again while analyst-agent is busy
    assert second["started"] is False and second["queued"] is True and "starts as soon as" in second["note"]
    log = client.get("/api/log", params={"agent": "analyst"}).json()
    assert any(e["event"].startswith("Run queued") and e["result"] == "Queued" for e in log)
    assert any(e["event"] == "Run started from Agentic Development Platform" for e in log)

    time.sleep(0.35)  # first run ends; the queued run starts by itself
    run = client.get("/api/agents/analyst").json()["run"]
    assert run["running"] is True and run["trigger"] == "manual (queued)" and run["queued_next"] is False
    assert f"analyst:plan:{rid}" in waiting(client)  # the plan reached Approvals
    done = client.get(f"/api/requests/{rid}").json()
    assert done["working_now"] is False and done["activity"][-1]["text"] == "Plan ready for your review in Approvals"
    assert not [e for e in done["activity"] if e["status"] == "active"]  # finished steps stay, nothing spins


def test_plan_approval_creates_only_ticked_tickets(client):
    aid = "analyst:plan:REQ-0412"
    d = client.get(f"/api/approvals/{aid}").json()
    tickets = next(s for s in d["sections"] if s["kind"] == "tickets")["tickets"]
    assert d["selectable_tickets"] is True and len(tickets) == 3
    assert tickets[2]["duplicate_of"]["id"] == "2201" and tickets[0]["duplicate_of"] is None  # preview of a link
    assert "does not read" in d["on_approve"]
    for bad in ([], [7]):
        assert client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve", "tickets": bad}).status_code == 422
    ok = client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve", "tickets": [1], "note": "Only the UI ticket"})
    assert ok.status_code == 200 and ok.json()["status"] == "approved" and ok.json()["picked_tickets"] == [1]
    r = client.get("/api/requests/REQ-0412").json()
    links = [x["label"] for x in r["links"] if x["type"] == "ticket"]
    assert links == ["#2331 [INV] UI: Export button on the Invoices page"]
    assert any(e["event"].startswith("Approved (1 of 3 tickets)") for e in client.get("/api/log").json())


def test_ticket_ids_link_to_azure_devops_wherever_they_show(client):
    aid = "analyst:plan:REQ-0412"
    d = client.get(f"/api/approvals/{aid}").json()
    tickets = next(s for s in d["sections"] if s["kind"] == "tickets")["tickets"]
    assert tickets[0]["parent"] == {"id": "2150", "title": "Invoice exports", "url": "https://dev.azure.com/platform-demo/Product/_workitems/edit/2150",
                                    "type": "Feature", "action": "", "parent": None}
    assert tickets[2]["parent"] is None and d["created_tickets"] is None  # a task has no Feature; nothing created yet
    assert "under its Feature" in d["on_approve"]

    done = client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve", "tickets": [0, 2]}).json()
    made = done["created_tickets"]  # by plan position: #0 created, #1 not ticked, #2 linked to the existing duplicate
    assert [m and (m["id"], m["action"]) for m in made] == [("2330", "created"), None, ("2201", "linked")]
    assert made[0]["url"].endswith("/_workitems/edit/2330") and made[0]["type"] == "PBI" and made[0]["parent"]["id"] == "2150"
    assert client.get(f"/api/approvals/{aid}").json()["created_tickets"] == made  # also when the decided approval is reopened

    r = client.get("/api/requests/REQ-0412").json()
    assert [(t["id"], t["action"]) for t in r["tickets"]] == [("2330", "created"), ("2201", "linked")]
    assert [e["text"] for e in r["activity"]][-3:] == ["Created #2330", "Linked to existing #2201 (added a comment)", "Tickets created; handed to coding-agent"]
    links = {x["ref"]: x["url"] for x in r["links"] if x["type"] == "ticket"}
    assert links["2330"].endswith("/edit/2330") and links["2201"].endswith("/edit/2201")
    [step] = [e for e in r["timeline"] if e["tickets"]]  # the tickets show once, on the step that created them
    assert step["who"] == "analyst-agent" and [t["id"] for t in step["tickets"]] == ["2330", "2201"]
    assert any(e["tickets"] and e["tickets"][0]["id"] == "2330" for e in client.get("/api/log").json())

    listed = next(x for x in client.get("/api/requests").json() if x["id"] == "REQ-0408")
    assert [t["id"] for t in listed["tickets"]] == ["2318", "2320"] and listed["tickets"][0]["parent"]["title"] == "Order exports"


def test_plan_approval_without_selection_still_creates_all(client):
    aid = "analyst:plan:REQ-0412"
    assert client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve"}).json()["picked_tickets"] is None
    assert len([x for x in client.get("/api/requests/REQ-0412").json()["links"] if x["type"] == "ticket"]) == 3


def test_rework_wording_for_plans_and_rejected_for_drafts(client):
    aid = "analyst:plan:REQ-0412"
    d = client.get(f"/api/approvals/{aid}").json()
    assert d["send_back_label"] == "Rework" and "rework" in d["note_label"]
    client.post(f"/api/approvals/{aid}/decision", json={"decision": "send_back", "note": "Merge the two export tickets"})
    log = client.get("/api/log", params={"agent": "analyst"}).json()
    assert any(e["event"].startswith("Rework requested:") and e["result"] == "Rework" and e["result_kind"] == "waiting" for e in log)
    assert client.get(f"/api/approvals/{aid}").json()["history"][0]["verdict"] == "Rework requested"
    draft = next(a for a in waiting(client).values() if a["kind"] == "draft")
    client.post(f"/api/approvals/{draft['id']}/decision", json={"decision": "send_back", "note": "Not needed"})
    assert client.get(f"/api/approvals/{draft['id']}").json()["history"][0]["verdict"] == "Rejected"


def test_plan_review_lists_sources_ana_used_in_plain_words(client):
    a = client.get("/api/approvals/analyst:plan:REQ-0412").json()
    src = next(s for s in a["sections"] if s["heading"] == "Sources analyst-agent used")
    assert src["items"] == [
        "Looked at the Product repo folder src/product/invoices",
        "Searched the Product repo for “invoice export”",
        "Read the doc docs/invoice-export-rules.md",
        "Searched Azure Boards ticket history for “invoice CSV”",
    ]  # the error turn in the trace is not a source


def test_source_lines_skip_non_sources_dedupe_and_cap():
    from factory_api.adapters.analyst import MAX_SOURCES, _source_lines

    trace = [{"call": {"tool": "read_repo_file", "args": {"path": f"f{i}.py"}}, "result": "x"} for i in range(MAX_SOURCES + 3)]
    trace += [
        {"call": {"tool": "read_repo_file", "args": {"path": "f0.py"}}, "result": "x"},  # repeat
        {"call": {"action": "ask_stakeholder"}, "result": "Asked 3 questions"},
        {"call": {"tool": "search_repo", "args": {"query": "x"}}, "result": "ERROR: bad path"},
        {"call": {"tool": "list_repo_dir", "args": {"path": "."}}, "result": "src"},
        "not a dict",
    ]
    lines = _source_lines(trace)
    assert lines[0] == "Read f0.py"
    assert len(lines) == MAX_SOURCES + 1 and lines[-1] == "+4 more"  # 28 files + repo layout = 29 sources
    assert all(line != "step" for line in lines)
    assert _source_lines([{"call": {"tool": "new_tool", "args": {}}, "result": "ok"}]) == ["Used new_tool"]
    assert _source_lines(None) == []


def test_proposed_rule_can_be_edited_approved_or_rejected_but_not_dismissed(client):
    aid = "analyst:lesson:LP-demo01"
    d = client.get(f"/api/approvals/{aid}").json()
    assert d["kind"] == "lesson" and d["editable_body"].startswith("Before proposing a new screen") and "rule" in d["edit_label"]
    assert client.post(f"/api/approvals/{aid}/decision", json={"decision": "dismiss"}).status_code == 422
    assert client.post(f"/api/approvals/{aid}/decision", json={"decision": "send_back"}).status_code == 422  # a reason is required
    ok = client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve", "edited_body": "Check for an existing screen first."})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    assert all(a["id"] != aid for a in client.get("/api/approvals?status=waiting").json())


def test_rejected_rule_shows_as_rejected_not_rework(client):
    aid = "analyst:lesson:LP-demo01"
    r = client.post(f"/api/approvals/{aid}/decision", json={"decision": "send_back", "note": "Too general"})
    assert r.status_code == 200 and r.json()["status"] == "sent_back"


def test_plan_review_offers_links_edits_and_duplicate_choice_and_checks_what_was_ticked(client):
    aid = "analyst:plan:REQ-0412"
    d = client.get(f"/api/approvals/{aid}").json()
    tickets = next(s for s in d["sections"] if s["kind"] == "tickets")["tickets"]
    assert tickets[0]["related"][0]["id"] == "2190" and tickets[0]["related"][0]["rel"] == "predecessor"
    assert tickets[2]["duplicate_of"]["id"] == "2201" and tickets[2]["duplicate_choice"] == "comment" and tickets[0]["duplicate_choice"] == ""
    assert d["proposed_edits"][0]["id"] == "2190" and "Suggested links" in next(s for s in d["sections"] if s["heading"] == "Before you approve")["text"]

    def decide(**body):
        return client.post(f"/api/approvals/{aid}/decision", json={"decision": "approve", **body})

    assert decide(links=["0.7"]).status_code == 422  # a link that is not in the plan
    assert decide(tickets=[1, 2], links=["0.0"]).status_code == 422  # a link for a ticket that is not being created
    assert decide(edits=[3]).status_code == 422
    assert decide(duplicates={0: "create"}).status_code == 422  # ticket 0 is not a duplicate
    assert decide(duplicates={2: "overwrite"}).status_code == 422

    done = decide(tickets=[0, 2], links=["0.0"], edits=[0], duplicates={2: "create"})
    assert done.status_code == 200
    done = done.json()
    assert (done["picked_links"], done["picked_edits"], done["picked_duplicates"]) == (["0.0"], [0], {"2": "create"})
    r = client.get("/api/requests/REQ-0412").json()
    assert [(t["id"], t["action"]) for t in r["tickets"]] == [("2330", "created"), ("2332", "created")]  # the duplicate was created anyway
