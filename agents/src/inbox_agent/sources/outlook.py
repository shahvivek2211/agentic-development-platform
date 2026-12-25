"""Outlook mail via Microsoft Graph.

Sign-in is shared with every other Microsoft source inbox-agent reads (see sources/graph.py): one
`inbox-agent login` locally, app-only credentials on Azure. Access to a shared mailbox
(e.g. support@) works if the signed-in account has Full Access to it. On Azure, restrict the app
with an Exchange Application Access Policy so it can only touch your mailboxes.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import httpx

from inbox_agent.config import Settings
from inbox_agent.models import InboundEmail
from inbox_agent.sources.graph import GRAPH, GraphClient

log = logging.getLogger(__name__)


class DraftNotFound(Exception):
    """Draft no longer exists (sent or deleted by the user in Outlook)."""


class OutlookClient:
    def __init__(self, settings: Settings, http: httpx.Client | None = None, graph: GraphClient | None = None):
        self.s = settings
        self.http = http or httpx.Client(timeout=30)
        self.graph = graph or GraphClient(settings, self.http)

    # ------------------------------------------------------------------ auth
    def login_interactive(self) -> str:
        """Device-code login for ALL of inbox-agent's Microsoft sources. Returns signed-in username."""
        return self.graph.login_interactive()

    def _token(self) -> str:
        return self.graph.token()

    def _req(self, method: str, path: str, **kw) -> httpx.Response:
        headers = kw.pop("headers", {})
        headers["Authorization"] = f"Bearer {self._token()}"
        url = path if path.startswith("https://") else f"{GRAPH}{path}"  # Graph @odata.nextLink is absolute
        r = self.http.request(method, url, headers=headers, **kw)
        if r.status_code == 404:
            raise DraftNotFound(path)
        r.raise_for_status()
        return r

    # ------------------------------------------------------------------ read
    def fetch_new(
        self, mailbox: str, limit: int, is_processed: Callable[[str], bool] | None = None, max_pages: int = 20
    ) -> list[InboundEmail]:
        """Inbox messages received within OUTLOOK_LOOKBACK_MINUTES, newest first.

        Pages through the window, skipping messages `is_processed` reports as handled, until
        `limit` unprocessed messages are found. Without this, a busy 24h window would keep
        returning the same newest (already processed) messages and never reach older ones.
        """
        since = datetime.now(timezone.utc) - timedelta(minutes=self.s.outlook_lookback_minutes)
        params: dict | None = {
            "$filter": f"receivedDateTime ge {since.strftime('%Y-%m-%dT%H:%M:%SZ')}",
            "$orderby": "receivedDateTime desc",
            "$top": str(max(limit, 50)),
            "$select": "id,conversationId,subject,from,toRecipients,receivedDateTime,uniqueBody,body,isDraft",
        }
        url = f"/users/{mailbox}/mailFolders/inbox/messages"
        out: list[InboundEmail] = []
        for _ in range(max_pages):
            r = self._req("GET", url, params=params, headers={"Prefer": 'outlook.body-content-type="text"'})
            data = r.json()
            out += self._parse_messages(mailbox, data.get("value", []), is_processed)
            url, params = data.get("@odata.nextLink"), None  # nextLink already carries the query
            if len(out) >= limit or not url:
                break
        return out[:limit]

    def _parse_messages(
        self, mailbox: str, messages: list[dict], is_processed: Callable[[str], bool] | None
    ) -> list[InboundEmail]:
        out: list[InboundEmail] = []
        for m in messages:
            sender = (m.get("from") or {}).get("emailAddress") or {}
            if m.get("isDraft") or sender.get("address", "").lower() == mailbox.lower():
                continue
            if is_processed and is_processed(f"outlook:{mailbox}:{m['id']}"):
                continue
            body = (m.get("uniqueBody") or m.get("body") or {}).get("content", "")
            out.append(
                InboundEmail(
                    source="outlook",
                    account=mailbox,
                    message_id=m["id"],
                    thread_id=m.get("conversationId", ""),
                    sender_name=sender.get("name", ""),
                    sender_email=sender.get("address", ""),
                    subject=m.get("subject") or "",
                    body_text=body.strip(),
                    received_at=datetime.fromisoformat(m["receivedDateTime"].replace("Z", "+00:00")),
                    to=[t["emailAddress"]["address"] for t in m.get("toRecipients", [])],
                )
            )
        return out

    # ----------------------------------------------------------------- write
    def create_reply_draft(self, mailbox: str, message_id: str, body: str) -> str:
        """Creates a reply draft in Outlook (NOT sent). Returns the draft message id."""
        r = self._req(
            "POST", f"/users/{mailbox}/messages/{message_id}/createReply", json={"comment": body}
        )
        draft_id = r.json()["id"]
        if self.s.outlook_draft_category:
            try:
                self._req(
                    "PATCH",
                    f"/users/{mailbox}/messages/{message_id}",
                    json={"categories": [self.s.outlook_draft_category]},
                )
            except Exception as e:  # tagging is best-effort
                log.warning("Could not tag message with category: %s", e)
        return draft_id

    def send_draft(self, mailbox: str, draft_id: str) -> None:
        """Sends the draft as it currently exists in Outlook (includes any edits you made)."""
        self._req("POST", f"/users/{mailbox}/messages/{draft_id}/send")

    def delete_draft(self, mailbox: str, draft_id: str) -> None:
        self._req("DELETE", f"/users/{mailbox}/messages/{draft_id}")
