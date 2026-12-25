"""Live clients: plain httpx calls to the agents' APIs with their X-API-Key."""

from __future__ import annotations

from typing import Any

import httpx

from factory_api.clients.base import AgentError


class _Http:
    def __init__(self, base_url: str, api_key: str, timeout: float, name: str):
        self.name = name
        self._c = httpx.Client(base_url=base_url.rstrip("/"), headers={"X-API-Key": api_key}, timeout=timeout)

    def call(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = self._c.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise AgentError(f"{self.name} is not reachable: {e}") from e
        if r.status_code >= 400:
            detail = ""
            try:
                detail = r.json().get("detail", "")
            except Exception:  # noqa: BLE001
                detail = r.text[:200]
            raise AgentError(f"{self.name} answered {r.status_code}: {detail}".strip(), r.status_code)
        return r.json()

    def health(self) -> bool:
        try:
            return self._c.get("/health").status_code == 200
        except httpx.HTTPError:
            return False

    def run_status(self):
        """GET /run: is a run going, which item it is on, is another run queued."""
        return self.call("GET", "/run")

    # settings page: GET/PUT /config on the agent
    def get_config(self):
        return self.call("GET", "/config")

    def update_config(self, values, updated_by):
        return self.call("PUT", "/config", json={"values": values, "updated_by": updated_by})


class HttpAnaClient(_Http):
    def __init__(self, base_url: str, api_key: str, timeout: float = 10.0):
        super().__init__(base_url, api_key, timeout, "analyst-agent")

    def list_requests(self):
        return self.call("GET", "/requests")

    def log_ask(self, title, text, requester, requester_email, reference_app, **sent):
        """sent: id, request_type, source, received_at, extra (a triaged request sent by a human)."""
        return self.call("POST", "/requests", json={"title": title, "text": text, "requester": requester,
                                                     "requester_email": requester_email, "reference_app": reference_app, **sent})

    def add_context(self, request_id, text, source, by):
        return self.call("POST", f"/requests/{request_id}/context", json={"text": text, "source": source, "by": by})

    def approve(self, request_id, approver, tickets=None, links=None, edits=None, duplicates=None):
        """tickets: positions of the drafted tickets to create (None = all). links / edits: the suggested links and
        proposed additions the Human ticked (None = none). duplicates: ticket position -> "create" | "comment"."""
        return self.call("POST", f"/requests/{request_id}/approve", json={
            "approver": approver, "tickets": tickets, "links": links, "edits": edits, "duplicates": duplicates})

    def request_changes(self, request_id, comments, reviewer):
        return self.call("POST", f"/requests/{request_id}/changes", json={"comments": comments, "reviewer": reviewer})

    def answer(self, request_id, answer, answers=None, by=""):
        body = {"answer": answer} if answers is None else {"answer": "", "answers": answers}
        if by:
            body["answered_by"] = by
        return self.call("POST", f"/requests/{request_id}/answer", json=body)

    def reject(self, request_id, comments, reviewer):
        """Dismiss: close the request without tickets (no longer relevant)."""
        return self.call("POST", f"/requests/{request_id}/reject", json={"comments": comments, "reviewer": reviewer})

    def list_terms(self, status="pending"):
        return self.call("GET", "/glossary", params={"status": status})

    def approve_term(self, term_id, meaning, where, approver):
        return self.call("POST", f"/glossary/{term_id}/approve", json={"meaning": meaning, "where": where, "approver": approver})

    def reject_term(self, term_id, comments, reviewer):
        return self.call("POST", f"/glossary/{term_id}/reject", json={"comments": comments, "reviewer": reviewer})

    def list_lessons(self, status="pending"):
        return self.call("GET", "/lessons", params={"status": status})

    def approve_lesson(self, lesson_id, text, approver):
        return self.call("POST", f"/lessons/{lesson_id}/approve", json={"text": text, "approver": approver})

    def reject_lesson(self, lesson_id, comments, reviewer):
        return self.call("POST", f"/lessons/{lesson_id}/reject", json={"comments": comments, "reviewer": reviewer})

    def run(self):
        return self.call("POST", "/run")

    def reference_apps(self):
        """Internal apps a reference ask can point at: {apps: [{name, cloned}], clones_dir_set}."""
        return self.call("GET", "/reference-apps")

    def digest_attachments(self, files):
        """analyst-agent reads each file (images with the model, documents as text) and answers {notes: [...]}, one per file, same order.
        A vision call takes seconds per image, so this waits far longer than the usual 10 s."""
        parts = [("files", (name, data, "application/octet-stream")) for name, data in files]
        return self.call("POST", "/attachments/digest", files=parts, timeout=180)["notes"]

    def attach_images(self, request_id, files, by):
        """After approval: analyst-agent uploads the images to Azure DevOps and links them to the tickets she created."""
        parts = [("files", (name, data, "application/octet-stream")) for name, data in files]
        return self.call("POST", f"/requests/{request_id}/ticket-images", files=parts, params={"by": by}, timeout=120)


class HttpIrisClient(_Http):
    def __init__(self, base_url: str, api_key: str, timeout: float = 10.0):
        super().__init__(base_url, api_key, timeout, "inbox-agent")

    def list_drafts(self, status="all"):
        return self.call("GET", "/pending", params={"status": status})

    def approve(self, draft_id, edited_body):
        return self.call("POST", f"/pending/{draft_id}/approve", json={"edited_body": edited_body})

    def reject(self, draft_id):
        return self.call("POST", f"/pending/{draft_id}/reject")

    def draft_item(self, item_id, instructions, requested_by):
        return self.call("POST", f"/items/{item_id}/draft", json={"instructions": instructions, "requested_by": requested_by})

    def run(self):
        return self.call("POST", "/run")


class HttpDitaClient(_Http):
    def __init__(self, base_url: str, api_key: str, timeout: float = 10.0):
        super().__init__(base_url, api_key, timeout, "data-agent")

    def list_requests(self):
        return self.call("GET", "/requests")

    def log_ask(self, title, text, requester, requester_email, **sent):
        """sent: id, request_type (the kind of script), database (a migration: the target), source_database (a migration: where the
        tables come from), source, received_at, extra (a triaged request a human sent)."""
        return self.call("POST", "/requests", json={"title": title, "text": text, "requester": requester, "requester_email": requester_email, **sent})

    def add_context(self, request_id, text, source, by):
        return self.call("POST", f"/requests/{request_id}/context", json={"text": text, "source": source, "by": by})

    def approve(self, request_id, approver):
        """The one call that can change a database (and only if data-agent has applying switched on). A script with errors answers 409."""
        return self.call("POST", f"/requests/{request_id}/approve", json={"approver": approver})

    def request_changes(self, request_id, comments, reviewer):
        return self.call("POST", f"/requests/{request_id}/changes", json={"comments": comments, "reviewer": reviewer})

    def answer(self, request_id, answer, answers=None, by=""):
        body = {"answer": answer} if answers is None else {"answer": "", "answers": answers}
        if by:
            body["answered_by"] = by
        return self.call("POST", f"/requests/{request_id}/answer", json=body)

    def reject(self, request_id, comments, reviewer):
        return self.call("POST", f"/requests/{request_id}/reject", json={"comments": comments, "reviewer": reviewer})

    def databases(self):
        """The databases data-agent knows and which logins exist for each (never the connection strings)."""
        return self.call("GET", "/databases")

    def run(self):
        return self.call("POST", "/run")
