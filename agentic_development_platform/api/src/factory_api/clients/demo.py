"""Demo clients: in-memory agents that speak the same JSON as analyst-agent's and inbox-agent's real APIs.

Seeded from the Agentic Development Platform prototype so every screen works without credentials.
Timestamps are relative to "now" so ages and KPIs look right whenever the demo starts.
"""

from __future__ import annotations

import copy
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from factory_api.clients.base import AgentError
from factory_api.clients.demo_intake import SOURCE_LABELS, demo_item


def _ago(**kw: float) -> str:
    return (datetime.now(UTC) - timedelta(**kw)).isoformat()


def _now() -> str:
    return datetime.now(UTC).isoformat()


DEMO_ADO = "https://dev.azure.com/platform-demo/Product/_workitems/edit/"  # demo links; open a sign-in page, nothing real


def _wi(id_: str, title: str, kind: str = "", action: str = "created", parent: dict | None = None) -> dict[str, Any]:
    """A work item as analyst-agent's request `tickets` lists it after approval."""
    return {"action": action, "id": id_, "title": title, "url": DEMO_ADO + id_, "kind": kind, "parent": parent or {}}


def _feature(id_: str, title: str) -> dict[str, str]:
    return {"id": id_, "title": title, "url": DEMO_ADO + id_, "type": "Feature"}


INVOICE_EXPORTS = _feature("2150", "Invoice exports")
ORDER_EXPORTS = _feature("2140", "Order exports")
CUSTOMER_ADMIN = _feature("2120", "Customer administration")


def _ticket(kind, title, context, expected, criteria, where, out, verify, tags=None):
    return {"title": title, "kind": kind, "description": "", "acceptance_criteria": criteria, "tags": tags or [],
            "parent_id": "", "context": context, "expected": expected, "where_to_look": where,
            "out_of_scope": out, "verify": verify}


def _req(id_, title, source, requester, text, status, rtype, created, history, **kw) -> dict[str, Any]:
    r: dict[str, Any] = {"source": source, "source_key": id_, "title": title, "text": text, "requester": requester,
                         "requester_email": "", "received_at": created, "reference_app": "", "extra": {}, "id": id_,
                         "created_at": created, "updated_at": history[-1]["at"] if history else created,
                         "status": status, "request_type": rtype, "findings": {}, "answer": "", "draft": {},
                         "revision": 0, "comments": [], "stakeholder_qa": [], "repro": {}, "tickets": [],
                         "trace": [], "history": history, "error": ""}
    r.update(kw)
    return r


class DemoAna:
    def __init__(self) -> None:
        self._config = demo_ana_config()
        self._run: dict[str, Any] = {"until": 0.0, "queued": False, "current": None, "started_at": None, "trigger": "", "last_finished_at": None}
        self.activity: list[dict[str, Any]] = []  # finished steps, like analyst-agent's in-memory activity log
        self._seq = 0
        plan_tickets = [
            _ticket("feature", "[INV] API: CSV export endpoint for invoices",
                    "Finance needs to download invoices for month-end checks in Excel.",
                    "GET /api/invoices/export takes the Invoices list filters and returns one CSV row per invoice: "
                    "number, date, customer, currency, net, tax, total, status. Stops at 50,000 rows and says so.",
                    ["A test covers: no filter returns the current month", "A test covers: the 50,000-row limit message",
                     "A test covers: totals in the file match the screen for the same filters",
                     "A test covers: a user without invoice access gets an error"],
                    ["Invoices module and its API", "Orders export in AB#2190 (similar)"],
                    "Changing the Invoices list endpoint.", ["pytest tests/invoices -q"], ["product", "invoices"]),
            _ticket("feature", "[INV] UI: Export button on the Invoices page",
                    "Users need a way to start the export from the screen.",
                    "An Export button next to Filter calls the endpoint with the filters on screen and downloads "
                    "invoices_<from>_<to>.csv. A short message appears when the limit is reached.",
                    ["A test covers: the file name includes the date range", "A test covers: the limit message appears",
                     "A test covers: the button is reachable by keyboard"],
                    ["Invoices page toolbar component"], "Other toolbar buttons.", ["npm test -- invoices"], ["product", "invoices"]),
            _ticket("task", "[INV] Tests: export totals match the screen",
                    "Automated checks that the CSV matches the Invoices page.",
                    "Totals match for 3 date ranges and 2 customers; an empty range returns headers only.",
                    ["A test covers: empty range returns a file with headers only"],
                    ["tests/invoices"], "Production data.", ["pytest tests/invoices -q"], ["product", "invoices"]),
        ]
        for t in plan_tickets[:2]:  # PBIs are filed under their Feature (checked against Azure Boards by analyst-agent)
            t["parent_id"], t["parent"] = INVOICE_EXPORTS["id"], dict(INVOICE_EXPORTS)
        # analyst-agent's duplicate check found a similar existing ticket: approving this one links to it instead of creating it
        plan_tickets[2]["duplicate_of"] = {"id": "2201", "title": "[INV] Tests: invoice export totals", "url": DEMO_ADO + "2201", "score": 0.86}
        # analyst-agent found a ticket for a feature that is not built in Product yet and suggests linking to it; the Human ticks it (or not)
        plan_tickets[0]["related"] = [{"id": "2190", "rel": "predecessor", "title": "[INV] Bulk invoice download (not built yet)",
                                       "url": DEMO_ADO + "2190", "state": "New", "type": "Product Backlog Item",
                                       "reason": "The CSV export reuses the invoice selection that the bulk download introduces."}]
        draft = {"document_type": "spec", "title": "CSV export of invoices",
                 "document_markdown": "Add a CSV export to the Invoices page. It uses the current date range and "
                                      "customer filter and is limited to 50,000 rows per export.\n\nOut of scope: other "
                                      "file formats and scheduled exports.",
                 "tickets": plan_tickets,
                 "proposed_edits": [{"id": "2190", "title": "[INV] Bulk invoice download (not built yet)", "url": DEMO_ADO + "2190",
                                     "add_text": "The invoice selection must also be usable by the CSV export (same filters, same limit).",
                                     "reason": "Keeps both features on one selection rule."}],
                 "review_flags": ["Data entry: none", "Permission change: export must honor existing invoice permissions"],
                 "assumptions": ["The export uses the filters currently on screen (no separate export filters).",
                                 "Amounts are exported as shown on screen, in the invoice currency."]}
        self.requests: list[dict[str, Any]] = [
            _req("REQ-0416", "Wrong totals on invoice PDF", "email", "Sales operations",
                 "Invoice PDFs show a total that is 1 cent higher than the screen on some invoices.",
                 "waiting_repro", "bug", _ago(minutes=40),
                 [{"at": _ago(minutes=38), "status": "waiting_repro", "note": "Classified as a bug; sent to testing-agent to reproduce"}]),
            _req("REQ-0415", "Add SSO for the partner portal", "meeting", "Partner team",
                 "Partners want to sign in with their company accounts instead of separate passwords.",
                 "new", "", _ago(hours=1, minutes=20), []),
            _req("REQ-0413", "Approval inbox like app X", "reference", "Support team",
                 "Build an approval inbox that works like app X: one list, swipe to approve.",
                 "new", "", _ago(days=1), [], reference_app="app X"),
            _req("REQ-0412", "Export invoices to CSV", "email", "Finance team",
                 "We need to download invoices for a date range as a CSV file for month-end checks.",
                 "awaiting_review", "feature", _ago(hours=1, minutes=30),
                 [{"at": _ago(hours=1, minutes=25), "status": "new", "note": "Classified as a feature; searched repo, docs and ticket history"},
                  {"at": _ago(minutes=28), "status": "awaiting_review", "note": "Spec and 3 tickets ready for Human review"}],
                 draft=draft, revision=1,
                 trace=[  # same shape analyst-agent stores: {"call": {"tool", "args", "thought"}, "result"}
                     {"call": {"tool": "list_repo_dir", "args": {"path": "src/product/invoices"}, "thought": "Find the invoice code."},
                      "result": "export.py\nmodels.py"},
                     {"call": {"tool": "search_repo", "args": {"query": "invoice export"}, "thought": "Is there an export already?"},
                      "result": "src/product/invoices/export.py (score 4)"},
                     {"call": {"tool": "read_doc", "args": {"path": "docs/invoice-export-rules.md"}, "thought": "Check the rules."},
                      "result": "Invoices export by issue date..."},
                     {"call": {"tool": "search_tickets", "args": {"query": "invoice CSV"}, "thought": "Was this asked before?"},
                      "result": "AB#2190 Invoice CSV export (score 3)"},
                     {"call": {"action": "invalid"}, "result": "ERROR: reply was not a JSON object. Follow the protocol."}]),
            _req("REQ-0410", "Show amounts in the customer's currency", "excel", "Finance team",
                 "Invoices and exports should show the customer's currency.", "waiting_stakeholder", "change", _ago(hours=5),
                 [{"at": _ago(hours=4), "status": "waiting_stakeholder", "note": "3 questions waiting for a human in Agentic Development Platform (asked together)"}],
                 stakeholder_qa=[
                     {"question": "Should existing invoices use the account's default currency, or stay blank until edited?",
                      "assumption": "Existing invoices use the account's default currency.", "answer": "", "round": 1, "asked_at": _ago(hours=4)},
                     {"question": "Should exports show amounts in the customer's currency, the company currency, or both?",
                      "assumption": "Exports show both, in two columns.", "answer": "", "round": 1, "asked_at": _ago(hours=4)},
                     {"question": "Which exchange rate applies: the rate on the invoice date or today's rate?",
                      "assumption": "The rate on the invoice date.", "answer": "", "round": 1, "asked_at": _ago(hours=4)},
                     {"question": "Which Epic should work on Supply Chain → Sales Orders go under?",
                      "assumption": "SCM (the supply chain Epic)", "answer": "", "round": 1, "asked_at": _ago(hours=4),
                      "learn": {"type": "epic_hint", "topic": "Supply Chain → Sales Orders"}}],
                 assumptions=["Currency symbols follow the customer's locale (not asked: which symbol format to use?)"]),
            _req("REQ-0409", "Bulk-edit customer tags", "email", "Account team",
                 "Let us change tags on many customers at once.", "tickets_created", "feature", _ago(days=7),
                 [{"at": _ago(days=6), "status": "tickets_created", "note": "Approved; tickets created and handed to coding-agent"}],
                 tickets=[_wi("2305", "[CUS] Bulk-edit customer tags", "feature", parent=CUSTOMER_ADMIN)]),
            _req("REQ-0414", "When do reports refresh?", "email", "Sales team",
                 "What time do the dashboards update each day?", "answered", "question", _ago(hours=2),
                 [{"at": _ago(hours=1, minutes=55), "status": "answered", "note": "Answer drafted from the docs and handed to inbox-agent"}],
                 answer="Dashboards refresh daily at 06:00 and 18:00 IST."),
            _req("REQ-0408", "Export orders to CSV", "teams", "Operations", "Download orders for a date range as CSV.",
                 "tickets_created", "feature", _ago(days=3),
                 [{"at": _ago(days=2), "status": "tickets_created", "note": "Approved; 2 of 2 tickets"}],
                 tickets=[_wi("2318", "[ORD] Orders CSV export endpoint", "feature", parent=ORDER_EXPORTS),
                          _wi("2320", "[ORD] Paginate export results", "feature", parent=ORDER_EXPORTS)]),
        ]
        self.terms: list[dict[str, Any]] = [
            {"term": "Sort & Rework Log", "meaning": "", "where": "Quality > Sort & Rework Log",
             "evidence": "Seen in the REQ-0412 meeting notes; no definition found in the docs.", "request_id": "REQ-0412",
             "status": "pending", "decided_by": "", "decided_at": "", "note": "", "id": "GT-demo01", "created_at": _ago(hours=1)}
        ]
        self.lessons: list[dict[str, Any]] = [
            {"text": "Before proposing a new screen, check whether Product already has one that does it.",
             "why": "Two reworks this week asked analyst-agent to look for an existing edit screen first.", "request_ids": ["REQ-0412", "REQ-0409"],
             "replaces": "", "target": "rule", "status": "pending", "decided_by": "", "decided_at": "", "note": "", "id": "LP-demo01",
             "created_at": _ago(hours=2)}
        ]

    def health(self): return True

    def list_requests(self):
        self._tick_run()  # like the real analyst-agent: a finished run has already updated its request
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

    def log_ask(self, title, text, requester, requester_email, reference_app, **sent):
        """sent: id, request_type, source, received_at, extra (a triaged request sent from Agentic Development Platform)."""
        rid = sent.get("id") or f"REQ-{417 + len(self.requests):04d}"
        if any(r["id"] == rid for r in self.requests):
            raise AgentError(f"{rid} was already sent to analyst-agent", 409)
        extra = dict(sent.get("extra") or {})
        if sent.get("request_type"):
            extra["type_confirmed"] = True
        note = "queued for planning"
        r = _req(rid, title, sent.get("source") or ("reference" if reference_app else "form"), requester, text, "new",
                 sent.get("request_type", ""), _now(), [{"at": _now(), "status": "new", "note": note}],
                 reference_app=reference_app, requester_email=requester_email, extra=extra)
        self.requests.insert(0, r)
        return copy.deepcopy(r)

    def digest_attachments(self, files):
        """Demo: a canned note per file (the real analyst-agent looks at images with the model and reads documents)."""
        out = []
        for name, data in files:
            image = data[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1") or data[:3] == b"\xff\xd8\xff" or data[:3] == b"GIF"
            out.append({"name": name, "kind": "image" if image else "document", "status": "read", "size": len(data),
                        "note": f"Demo note for {name}: " + ("a screenshot of the Purchase Orders list." if image else "a short document about the request.")})
        self.digested = [*getattr(self, "digested", []), *out]
        return out

    def attach_images(self, request_id, files, by):
        r = self._find(request_id)
        targets = [t for t in r["tickets"] if t.get("action") == "created" and t.get("kind") != "task"]
        if r["status"] != "tickets_created" or not targets:
            raise AgentError("analyst-agent created no ticket that can carry the images", 409)
        out = {"attached": [{"name": name, "ticket": t["id"]} for name, _ in files for t in targets], "skipped": [], "failed": []}
        self.attached = [*getattr(self, "attached", []), *out["attached"]]
        return out

    def add_context(self, request_id, text, source, by):
        r = self._find(request_id)
        r["text"] = f"{r['text']}\n\n--- Related request merged in Agentic Development Platform ({source}, by {by}) ---\n{text}"
        r["history"].append({"at": _now(), "status": r["status"], "note": f"related request merged by {by}"})
        return copy.deepcopy(r)

    def approve(self, request_id, approver, tickets=None, links=None, edits=None, duplicates=None):
        r = self._find(request_id)
        if r["status"] != "awaiting_review":
            raise AgentError("Request is not awaiting review", 409)
        drafted = r["draft"].get("tickets", [])
        picks = list(range(len(drafted))) if tickets is None else sorted(set(tickets))
        if not picks or any(not 0 <= i < len(drafted) for i in picks):
            raise AgentError("Select at least one of the drafted tickets", 409)
        out = []
        for i in picks:
            t, dup = drafted[i], drafted[i].get("duplicate_of")
            if dup and (duplicates or {}).get(i, t.get("duplicate_choice") or "comment") != "create":
                out.append({**_wi(dup["id"], dup.get("title", t["title"]), t["kind"], "linked"), "score": dup.get("score", 0)})
            else:
                w = _wi(str(2330 + i), t["title"], t["kind"], parent=t.get("parent") or None)
                made = [x for x in (f"{i}.{j}" for j in range(len(t.get("related") or []))) if x in (links or [])]
                if made or dup:
                    w["related"] = [{"id": t["related"][int(k.split('.')[1])]["id"], "ok": True} for k in made] + (
                        [{"id": dup["id"], "ok": True}] if dup else [])
                out.append(w)
        r["tickets"] = out
        self._note(r["id"], "start", f"Approved by {approver or 'a reviewer'}: creating {len(picks)} of {len(drafted)} tickets")
        for w in out:
            self._note(r["id"], "create", f"Created #{w['id']}" if w["action"] == "created" else f"Linked to existing #{w['id']} (added a comment)", w["title"])
        self._note(r["id"], "done", "Tickets created; handed to coding-agent", ", ".join(f"#{w['id']}" for w in out))
        self._set(r, "tickets_created", f"Approved by {approver or 'Human'}; {len(picks)} of {len(drafted)} tickets; handed to coding-agent")
        return copy.deepcopy(r)

    def request_changes(self, request_id, comments, reviewer):
        r = self._find(request_id)
        if r["status"] != "awaiting_review":
            raise AgentError("Request is not awaiting review", 409)
        r["comments"].append({"at": _now(), "comments": comments, "reviewer": reviewer})
        r["revision"] += 1
        self._set(r, "changes_requested", f"Changes requested by {reviewer or 'Human'}")
        return copy.deepcopy(r)

    def answer(self, request_id, answer, answers=None, by=""):
        """Like analyst-agent's record_answer: one answer per open question, in order; blank = her assumption (only if she gave one)."""
        r = self._find(request_id)
        if r["status"] != "waiting_stakeholder":
            raise AgentError("Request is not waiting for an answer", 409)
        open_qs = [q for q in r["stakeholder_qa"] if not q.get("answered_at") and not q.get("answer")]
        given = list(answers) if answers is not None else [answer]
        if len(given) > len(open_qs):
            raise AgentError(f"{len(given)} answers for {len(open_qs)} questions", 409)
        given = [str(a or "").strip() for a in given] + [""] * (len(open_qs) - len(given))
        missing = [i + 1 for i, (q, a) in enumerate(zip(open_qs, given, strict=True)) if not a and not q.get("assumption")]
        if missing:
            raise AgentError(f"Answer question {', '.join(map(str, missing))}: analyst-agent gave no assumption to fall back on", 409)
        for q, a in zip(open_qs, given, strict=True):
            q["answer"], q["answered_at"] = a, _now()
        n = sum(1 for a in given if a)
        self._set(r, "new", f"{n} of {len(given)} answered in Agentic Development Platform" + (f"; {len(given) - n} left to analyst-agent's assumption" if n < len(given) else ""))
        self._note(r["id"], "done", "Got your answers; planning continues on the next run")
        return copy.deepcopy(r)

    def reject(self, request_id, comments, reviewer):
        r = self._find(request_id)
        if r["status"] in ("tickets_created", "answered", "rejected"):
            raise AgentError(f"Request is already {r['status']}", 409)
        note = f"Dismissed by {reviewer}" if reviewer else "Dismissed"
        self._set(r, "rejected", f"{note}: {comments}" if comments.strip() else note)
        return copy.deepcopy(r)

    def list_terms(self, status="pending"):
        return copy.deepcopy([t for t in self.terms if status == "all" or t["status"] == status])

    def _term(self, tid):
        for t in self.terms:
            if t["id"] == tid:
                return t
        raise AgentError("Term not found", 404)

    def approve_term(self, term_id, meaning, where, approver):
        t = self._term(term_id)
        t.update(status="approved", meaning=meaning or t["meaning"], where=where or t["where"], decided_by=approver, decided_at=_now())
        return copy.deepcopy(t)

    def reject_term(self, term_id, comments, reviewer):
        t = self._term(term_id)
        t.update(status="rejected", note=comments, decided_by=reviewer, decided_at=_now())
        return copy.deepcopy(t)

    def list_lessons(self, status="pending"):
        return copy.deepcopy([x for x in self.lessons if status == "all" or x["status"] == status])

    def _lesson(self, lid):
        for x in self.lessons:
            if x["id"] == lid:
                return x
        raise AgentError("Rule not found", 404)

    def approve_lesson(self, lesson_id, text, approver):
        x = self._lesson(lesson_id)
        x.update(status="approved", text=text or x["text"], decided_by=approver, decided_at=_now())
        return copy.deepcopy(x)

    def reject_lesson(self, lesson_id, comments, reviewer):
        x = self._lesson(lesson_id)
        x.update(status="rejected", note=comments, decided_by=reviewer, decided_at=_now())
        return copy.deepcopy(x)

    # Run now: like the real analyst-agent, a run takes a while and Run now during a run queues one more.
    RUN_SECONDS = 14.0
    # What the demo analyst-agent "does" during a run, as (start, end) fractions of the run: the live activity view.
    SCRIPT = [
        (0.00, 0.00, "start", "Started planning {id}", "{title}"),
        (0.00, 0.14, "think", "Thinking", "Start with the repo layout to find where this belongs."),
        (0.14, 0.20, "list", "Looking at the layout of the Product repo", "38 lines"),
        (0.20, 0.32, "think", "Thinking", "Search the repo for the screen named in the request."),
        (0.32, 0.38, "search", "Searching the Product repo for “{kw}”", "Found matches in 3 files"),
        (0.38, 0.46, "read", "Reading src/product/{kw}/views.py", "200 lines"),
        (0.46, 0.52, "tickets", "Searching Azure Boards ticket history for “{kw}”", "Found matches in 2 files"),
        (0.52, 0.62, "think", "Thinking", "She has enough to write the plan."),
        (0.62, 0.62, "done", "Finished researching", ""),
        (0.62, 0.68, "tickets", "Loading Epics and Features from Azure Boards", "14 Epics, 37 open Features"),
        (0.68, 0.94, "write", "Writing the spec and tickets", "2 tickets"),
        (0.94, 1.00, "tickets", "Checking Azure Boards for duplicates", "No duplicates found"),
    ]

    def _script_events(self, final: bool = False) -> list[dict[str, Any]]:
        """The current run's steps so far (all of them, done, when `final`)."""
        st = self._run
        if not st.get("t0") or not st["current"]:
            return []
        r = self._find(st["current"])
        kw = (r["title"].split() or ["request"])[-1].lower().strip(".,")
        elapsed = 1.0 if final else (time.monotonic() - st["t0"]) / self.RUN_SECONDS
        wall0: datetime = st["wall0"]
        out = []
        for i, (a, b, kind, text, detail) in enumerate(self.SCRIPT):
            if a > elapsed:
                break
            active = elapsed < b
            out.append({"id": st["seq0"] + i, "at": (wall0 + timedelta(seconds=a * self.RUN_SECONDS)).isoformat(),
                        "ended_at": None if active else (wall0 + timedelta(seconds=b * self.RUN_SECONDS)).isoformat(),
                        "request_id": r["id"], "kind": kind, "text": text.format(id=r["id"], title=r["title"], kw=kw),
                        "detail": "" if active and kind != "think" else detail.format(id=r["id"], title=r["title"], kw=kw),
                        "status": "active" if active else "done"})
        if active_think := [e for e in out if e["status"] == "active" and e["kind"] == "think"]:
            active_think[0]["detail"] = ""  # the thought is known only when the model answers
        return out

    def _note(self, rid: str, kind: str, text: str, detail: str = "", status: str = "done") -> None:
        self._seq += 1
        self.activity.append({"id": self._seq, "at": _now(), "ended_at": _now(), "request_id": rid, "kind": kind, "text": text,
                              "detail": detail, "status": status})
        del self.activity[:-300]

    def _tick_run(self):
        st = self._run
        if st["until"] and time.monotonic() >= st["until"]:
            if st["current"]:
                self.activity += self._script_events(final=True)
                self._seq = max(self._seq, st["seq0"] + len(self.SCRIPT))
                r = self._find(st["current"])
                if r["status"] in ("new", "changes_requested"):
                    r["revision"] = r.get("revision", 0) + 1
                    r.setdefault("draft", None)
                    r["draft"] = r["draft"] or {"title": r["title"], "document_type": "spec", "review_flags": [], "tickets": [],
                                                "document_markdown": f"Demo plan for: {r['title']}"}
                    self._set(r, "awaiting_review", f"revision {r['revision']} drafted (demo)")
                    self._note(r["id"], "review", "Plan ready for your review in Approvals", "2 tickets")
            st.update(until=0.0, current=None, started_at=None, trigger="", last_finished_at=_now())
            if st["queued"]:
                st["queued"] = False
                self._start_run("manual (queued)")

    def _start_run(self, trigger):
        nxt = next((r for r in self.requests if r["status"] in ("new", "changes_requested")), None)
        self._run.update(until=time.monotonic() + self.RUN_SECONDS, current=nxt["id"] if nxt else None, started_at=_now(), trigger=trigger,
                         t0=time.monotonic(), wall0=datetime.now(UTC), seq0=self._seq + 1)
        self._seq += len(self.SCRIPT)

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
        live = self._script_events() if st["until"] else []
        return {"running": bool(st["until"]), "queued_next": st["queued"], "started_at": st["started_at"], "trigger": st["trigger"],
                "current": st["current"], "last_finished_at": st["last_finished_at"], "activity": copy.deepcopy((self.activity + live)[-80:])}

    def get_config(self): return self._config.get_config()

    def update_config(self, values, updated_by): return self._config.update_config(values, updated_by)

    def reference_apps(self):
        """Demo: every allowed app counts as cloned."""
        f = {x["key"]: x["value"] for x in self._config.fields}
        names = [" ".join(a.split()) for a in str(f.get("ana_allowed_apps") or "").split(",") if a.strip()]
        cloned = bool(f.get("ana_reference_clones_dir"))
        return {"apps": [{"name": n, "cloned": cloned, "folder": n if cloned else ""} for n in names],
                "clones_dir_set": bool(f.get("ana_reference_clones_dir"))}


class DemoIris:
    def __init__(self) -> None:
        self._config = demo_iris_config()
        def d(source, to, subject, body, reason, orig_from, orig_subject, status="pending", created=None, updated="", priority="normal"):
            return {"source": source, "account": "support@platform.example" if source == "outlook" else "hubspot-inbox-1",
                    "message_id": uuid.uuid4().hex[:8], "thread_id": uuid.uuid4().hex[:8],
                    "draft_ref": uuid.uuid4().hex[:8] if source == "outlook" else "", "to": to, "subject": subject, "body": body,
                    "reason": reason, "priority": priority, "original_subject": orig_subject, "original_from": orig_from,
                    "extra": {}, "status": status, "id": uuid.uuid4().hex[:10], "created_at": created or _now(),
                    "updated_at": updated, "error": ""}
        self.drafts = [
            d("outlook", "requester@example.com", "Re: Bulk-edit customer tags",
              "Hi,\n\nThe bulk edit for customer tags you asked for is now live. Select several customers on the Customers page and change their tags at once.\n\nReply here if anything looks wrong.",
              "Requested by Alex: tell them the bulk edit is live",
              "Account team <account@example.com>", "Bulk-edit customer tags", created=_ago(minutes=4)),
            d("hubspot", "ops@example.com", "Re: Invoice PDF total differs from screen",
              "Hello,\n\nThank you for reporting this. We have logged it as REQ-0416 and are reproducing it now. We will update you once we have a fix.",
              "Requested by Alex: acknowledge and say we are reproducing it",
              "Sales operations <ops@example.com>", "Invoice PDF total differs from screen", created=_ago(minutes=20), priority="high"),
            d("outlook", "sales@example.com", "Re: When do reports refresh?",
              "Hi,\n\nDashboards refresh daily at 06:00 and 18:00 IST.", "Requested by Alex",
              "Sales team <sales@example.com>", "When do reports refresh?", status="sent", created=_ago(hours=2), updated=_ago(hours=1, minutes=55)),
            d("outlook", "partner@example.com", "Re: Partner pricing rules", "Hi,\n\nWe will confirm pricing next week.",
              "Requested by Alex", "Partner team <partner@example.com>", "Partner pricing rules",
              status="rejected", created=_ago(days=1), updated=_ago(days=1, minutes=-10)),
        ]

    def health(self): return True

    def list_drafts(self, status="all"):
        return copy.deepcopy([x for x in self.drafts if status == "all" or x["status"] == status])

    def _find(self, did):
        for x in self.drafts:
            if x["id"] == did:
                return x
        raise AgentError("Draft not found", 404)

    def approve(self, draft_id, edited_body):
        x = self._find(draft_id)
        if x["status"] != "pending":
            raise AgentError("Draft is not pending", 409)
        if edited_body:
            x["body"] = edited_body
        x.update(status="sent", updated_at=_now())
        return copy.deepcopy(x)

    def reject(self, draft_id):
        x = self._find(draft_id)
        if x["status"] != "pending":
            raise AgentError("Draft is not pending", 409)
        x.update(status="rejected", updated_at=_now())
        return copy.deepcopy(x)

    def draft_item(self, item_id, instructions, requested_by):
        """A Human clicked Draft reply in Agentic Development Platform."""
        it = demo_item(item_id)
        if not it or not it.get("can_draft_reply"):
            raise AgentError("inbox-agent can only draft replies to emails", 409)
        if any(x["status"] == "pending" and x["extra"].get("item_id") == item_id for x in self.drafts):
            raise AgentError("A reply draft for this email is already waiting for review", 409)
        body = it.get("reply") or f"Hello {it['requester'].split()[0]}\n\nNoted, we'll add this to our to-do list.\n\nRegards\nAlex"
        if instructions:
            body = f"Hello {it['requester'].split()[0]}\n\n{instructions.strip()}\n\nRegards\nAlex"
        x = {"source": it["source"], "account": it.get("account", ""), "message_id": uuid.uuid4().hex[:8], "thread_id": uuid.uuid4().hex[:8],
             "draft_ref": uuid.uuid4().hex[:8] if it["source"] == "outlook" else "", "to": it.get("requester_email", ""),
             "subject": f"Re: {it['title']}", "body": body, "reason": f"Requested by {requested_by or 'a reviewer'}" + (f": {instructions[:120]}" if instructions else ""),
             "priority": "normal", "original_subject": it["title"], "original_from": f"{it['requester']} <{it.get('requester_email', '')}>",
             "extra": {"item_id": item_id, "source_label": SOURCE_LABELS.get(it["source"], it["source"])}, "status": "pending",
             "id": uuid.uuid4().hex[:10], "created_at": _now(), "updated_at": "", "error": ""}
        self.drafts.insert(0, x)
        return copy.deepcopy(x)

    def run(self): return {"started": True, "queued": False, "running": False, "note": "Demo mode: inbox-agent has nothing new to read."}

    def run_status(self): return {"running": False, "queued_next": False, "started_at": None, "trigger": "", "current": None, "last_finished_at": None}

    def get_config(self): return self._config.get_config()

    def update_config(self, values, updated_by): return self._config.update_config(values, updated_by)


# ---------- settings (same JSON as the agents' GET/PUT /config) ----------
# Tooltip texts copied from the agents' field lists (agents/src/*/runtime_config.py); data only, no agent code imported.
_INFO: dict[str, dict[str, str]] = json.loads((Path(__file__).with_name("demo_config_info.json")).read_text(encoding="utf-8"))


def _f(key, group, label, type_="text", value="", kind="edit", help="", options=None, source="default", restart=False, info_key=None):
    default = None if kind == "secret" else value
    return {"key": key, "env_var": key.upper(), "group": group, "label": label, "help": help, "kind": kind, "restart": restart,
            "info": _INFO.get(info_key or key, {}),
            "type": type_, "options": options or [], "source": source, "value": None if kind == "secret" else value,
            "default": default, "env_value": value if source == "env" and kind != "secret" else None,
            "is_set": bool(value), "updated_by": "", "updated_at": ""}


_CONN = "Startup and connection (edit in .env)"
_LLM = [
    _f("llm_provider", "Language model", "Provider", "choice", "anthropic", options=["anthropic", "azure_openai"], source="env"),
    _f("anthropic_model", "Language model", "Anthropic model", value="claude-sonnet-5-5", source="env"),
    _f("anthropic_api_key", "Language model", "Anthropic API key", value="set", kind="secret", source="env"),
    _f("llm_max_tokens", "Language model", "Max output tokens", "int", 16000, help="Includes reasoning tokens on thinking models"),
]


class DemoConfig:
    def __init__(self, agent: str, fields: list[dict[str, Any]]):
        self.agent = agent
        self.fields = fields
        self.groups = list(dict.fromkeys(f["group"] for f in fields))

    def get_config(self):
        return {"agent": self.agent, "overrides_enabled": True, "groups": self.groups, "fields": copy.deepcopy(self.fields)}

    def update_config(self, values, updated_by):
        by_key = {f["key"]: f for f in self.fields}
        bad = sorted(k for k in values if k not in by_key or by_key[k]["kind"] != "edit")
        if bad:
            raise AgentError(f"Demo agent answered 422: These settings cannot be changed here: {', '.join(bad)}", 422)
        changed = []
        for k, v in values.items():
            f = by_key[k]
            if v is None:
                has_env = f["env_value"] is not None
                new, source = (f["env_value"], "env") if has_env else (f["default"], "default")
            else:
                try:
                    new = {"int": int, "float": float, "bool": lambda x: x if isinstance(x, bool) else str(x).lower() in ("1", "true", "on", "yes")}.get(f["type"], str)(v)
                except (TypeError, ValueError):
                    raise AgentError(f"Demo agent answered 422: {k}: not a valid {f['type']}", 422) from None
                if f["type"] == "choice" and new not in f["options"]:
                    raise AgentError(f"Demo agent answered 422: {k}: must be one of {', '.join(f['options'])}", 422)
                source = "ui"
            if new != f["value"] or source != f["source"]:
                changed.append(k)
            f.update(value=new, source=source, is_set=new not in (None, ""), updated_by=updated_by if source == "ui" else "",
                     updated_at=_now() if source == "ui" else "")
        return {**self.get_config(), "changed": changed}


def demo_iris_config() -> DemoConfig:
    return DemoConfig("iris", [
        _f("dry_run", "General", "Dry run", "bool", False, help="On = sort and log only; nothing reaches Agentic Development Platform", info_key="dry_run_iris"),
        _f("poll_interval_minutes", "General", "Poll every (minutes)", "int", 5),
        _f("max_emails_per_run", "General", "Max emails per run", "int", 25),
        _f("log_level", "General", "Log level", value="INFO", help="DEBUG, INFO, WARNING or ERROR", restart=True),
        _f("allowed_sender_domains", "General", "Allowed sender domains", value="example.com,example.org,platform.example",
           help="Comma-separated, e.g. example.com,example.org,platform.example"),
        _f("outlook_enabled", "Outlook", "Read Outlook", "bool", True),
        _f("outlook_mailboxes", "Outlook", "Mailboxes", value="you@platform.example,support@platform.example", source="env", help="Comma-separated"),
        _f("outlook_lookback_minutes", "Outlook", "Look back (minutes)", "int", 1440),
        _f("outlook_draft_category", "Outlook", "Category for drafted emails", value="AI Draft Ready"),
        _f("teams_channels_enabled", "Teams and meetings", "Read Teams intake channels", "bool", False),
        _f("teams_intake_channels", "Teams and meetings", "Intake channels", help="teamId/channelId, comma-separated"),
        _f("teams_chats_enabled", "Teams and meetings", "Read Teams chats", "bool", True, source="env"),
        _f("meetings_enabled", "Teams and meetings", "Read meeting transcripts", "bool", True, source="env"),
        _f("meetings_organizers", "Teams and meetings", "Meeting organizers", value="you@platform.example", source="env", help="Comma-separated"),
        _f("excel_enabled", "Excel intake sheet", "Read the Excel intake sheet", "bool", False),
        _f("factory_push_enabled", "Agentic Development Platform", "Push to Agentic Development Platform", "bool", True),
        _f("factory_url", "Agentic Development Platform", "Agentic Development Platform API URL", value="http://localhost:8100", kind="readonly", source="env"),
        _f("factory_intake_api_key", "Agentic Development Platform", "Agentic Development Platform intake key", value="set", kind="secret", source="env"),
        _f("hubspot_enabled", "HubSpot", "Read HubSpot", "bool", True),
        _f("hubspot_inbox_ids", "HubSpot", "Inbox IDs", help="Comma-separated; blank = all inboxes"),
        _f("hubspot_access_token", "HubSpot", "Private App token", kind="secret"),
        *copy.deepcopy(_LLM),
        _f("store_backend", _CONN, "State store", "choice", "sqlite", kind="readonly", options=["sqlite", "azure_table"]),
        _f("api_key", _CONN, "API key (X-API-Key)", value="set", kind="secret", source="env"),
    ])


def demo_ana_config() -> DemoConfig:
    ado = "Work items (Azure DevOps)"
    return DemoConfig("analyst", [
        _f("dry_run", "General", "Dry run", "bool", False, help="On = plan only, nothing goes out (applies to analyst-agent only)", info_key="dry_run_ana"),
        _f("ana_poll_interval_minutes", "General", "Poll every (minutes)", "int", 15),
        _f("ana_max_loop_steps", "General", "Max planning steps", "int", 12),
        _f("ana_max_questions", "General", "Max questions at once", "int", 10, help="analyst-agent asks all her questions together, at most this many"),
        _f("ana_question_rounds", "General", "Question rounds per request", "int", 1, help="1 = analyst-agent asks once; after that she assumes"),
        _f("ana_product_repo_path", "Knowledge sources", "Product repo folder", "path", "C:\\Users\\HP\\Projects\\Product", source="env"),
        _f("ana_reference_clones_dir", "Knowledge sources", "Reference clones folder", "path", "C:\\Users\\HP\\Projects\\reference", source="env"),
        _f("ana_allowed_apps", "Knowledge sources", "Allowed reference apps", value="Supplier Portal,QMS Classic", source="env"),
        _f("ana_workitems_provider", ado, "Ticket tool", "choice", "local", options=["azure_devops", "local"]),
        _f("ana_ado_project", ado, "Project", value="Product", source="env"),
        _f("ana_ado_type_story_bug", ado, "Type for story bugs", value="Story Bug"),
        _f("ana_duplicate_threshold", ado, "Duplicate threshold", "float", 0.82),
        _f("ana_ado_pat", ado, "Personal access token", kind="secret"),
        *copy.deepcopy(_LLM),
        _f("store_backend", _CONN, "State store", "choice", "sqlite", kind="readonly", options=["sqlite", "azure_table"]),
    ])
