"""HubSpot Conversations inbox (email channel) + CRM contact lookup.

Requires a HubSpot Private App token with scopes:
  conversations.read, conversations.write, crm.objects.contacts.read

HubSpot has no "draft" concept, so the agent posts its proposed reply as an internal
COMMENT on the thread (visible to your team only) and keeps it in the approval queue.
On approval the reply is sent as a real email MESSAGE on the thread.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import httpx

from inbox_agent.config import Settings
from inbox_agent.models import InboundEmail

log = logging.getLogger(__name__)

API = "https://api.hubapi.com"


def _to_html(text: str) -> str:
    import html

    paras = [html.escape(p).replace("\n", "<br>") for p in text.split("\n\n")]
    return "".join(f"<p>{p}</p>" for p in paras)


class HubSpotClient:
    def __init__(self, settings: Settings, http: httpx.Client | None = None):
        self.s = settings
        self.http = http or httpx.Client(
            base_url=API,
            timeout=30,
            headers={"Authorization": f"Bearer {settings.hubspot_access_token}"},
        )

    def _get(self, path: str, **params) -> dict:
        r = self.http.get(path, params=params)
        r.raise_for_status()
        return r.json()

    def _post(self, path: str, body: dict) -> dict:
        r = self.http.post(path, json=body)
        r.raise_for_status()
        return r.json() if r.content else {}

    # ------------------------------------------------------------------ read
    def _threads(self, inbox_id: str | None, limit: int, after: str | None = None) -> tuple[list[dict], str | None]:
        """One page of threads in the lookback window, plus the cursor for the next page (or None)."""
        since = datetime.now(timezone.utc) - timedelta(minutes=self.s.hubspot_lookback_minutes)
        params = {
            "status": "OPEN",
            "sort": "latestMessageTimestamp",
            "latestMessageTimestampAfter": since.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "limit": limit,
        }
        if inbox_id:
            params["inboxId"] = inbox_id
        if after:
            params["after"] = after
        data = self._get("/conversations/v3/conversations/threads", **params)
        return data.get("results", []), ((data.get("paging") or {}).get("next") or {}).get("after")

    def fetch_new(
        self, limit: int, is_processed: Callable[[str], bool] | None = None, max_pages: int = 10
    ) -> list[InboundEmail]:
        """Unanswered email threads, up to `limit` per inbox.

        Pages past threads whose latest message `is_processed` reports as handled, so a busy
        lookback window can't keep returning the same already-handled threads.
        """
        inboxes = self.s.hubspot_inboxes or [None]
        out: list[InboundEmail] = []
        for inbox in inboxes:
            found: list[InboundEmail] = []
            after = None
            for _ in range(max_pages):
                threads, after = self._threads(inbox, limit, after)
                for t in threads:
                    email = self._latest_incoming_email(t)
                    if email and not (is_processed and is_processed(email.dedupe_key)):
                        found.append(email)
                if len(found) >= limit or not after:
                    break
            out += found[:limit]
        return out

    def _latest_incoming_email(self, thread: dict) -> InboundEmail | None:
        tid = thread["id"]
        msgs = self._get(f"/conversations/v3/conversations/threads/{tid}/messages").get("results", [])
        msgs = [m for m in msgs if m.get("type") == "MESSAGE"]
        if not msgs:
            return None
        msgs.sort(key=lambda m: m.get("createdAt", ""))
        last = msgs[-1]
        if last.get("direction") != "INCOMING":
            return None  # already answered
        sender = (last.get("senders") or [{}])[0]
        ident = sender.get("deliveryIdentifier") or {}
        if ident.get("type") != "HS_EMAIL_ADDRESS":
            return None  # only handle email channel (not chat/forms)
        return InboundEmail(
            source="hubspot",
            account=str(thread.get("inboxId", "")),
            message_id=last["id"],
            thread_id=tid,
            sender_name=sender.get("name", ""),
            sender_email=ident.get("value", ""),
            subject=last.get("subject") or "",
            body_text=(last.get("text") or "").strip(),
            received_at=datetime.fromisoformat(last["createdAt"].replace("Z", "+00:00")),
            extra={
                "sender_actor_id": sender.get("actorId", ""),
                "channel_id": last.get("channelId"),
                "channel_account_id": last.get("channelAccountId"),
            },
        )

    def contact_context(self, email: str) -> str:
        """Short CRM summary for the sender, used to give the LLM context."""
        if not self.s.hubspot_crm_enrichment or not email:
            return ""
        try:
            body = {
                "filterGroups": [{"filters": [{"propertyName": "email", "operator": "EQ", "value": email}]}],
                "properties": ["firstname", "lastname", "company", "jobtitle", "lifecyclestage", "hs_lead_status"],
                "limit": 1,
            }
            res = self._post("/crm/v3/objects/contacts/search", body).get("results", [])
        except httpx.HTTPError as e:
            log.warning("HubSpot contact lookup failed: %s", e)
            return ""
        if not res:
            return "Sender is not a known HubSpot contact."
        p = res[0]["properties"]
        fields = {k: v for k, v in p.items() if v and k not in ("hs_object_id", "createdate", "lastmodifieddate")}
        return "HubSpot contact: " + ", ".join(f"{k}={v}" for k, v in fields.items())

    # ----------------------------------------------------------------- write
    def post_internal_comment(self, thread_id: str, text: str) -> None:
        self._post(
            f"/conversations/v3/conversations/threads/{thread_id}/messages",
            {"type": "COMMENT", "text": text, "richText": _to_html(text)},
        )

    def send_reply(self, thread_id: str, to_email: str, subject: str, body: str, extra: dict) -> None:
        if not self.s.hubspot_sender_actor_id:
            raise RuntimeError("HUBSPOT_SENDER_ACTOR_ID is not set; cannot send HubSpot replies.")
        self._post(
            f"/conversations/v3/conversations/threads/{thread_id}/messages",
            {
                "type": "MESSAGE",
                "text": body,
                "richText": _to_html(body),
                "subject": subject,
                "senderActorId": self.s.hubspot_sender_actor_id,
                "channelId": extra.get("channel_id"),
                "channelAccountId": extra.get("channel_account_id"),
                "recipients": [
                    {
                        "actorId": extra.get("sender_actor_id"),
                        "recipientField": "TO",
                        "deliveryIdentifiers": [{"type": "HS_EMAIL_ADDRESS", "value": to_email}],
                    }
                ],
            },
        )
