"""Pushes what inbox-agent read to Agentic Development Platform (POST /api/intake/items), where a human triages it.

Idempotent: Agentic Development Platform keys on inbox-agent's item id, so pushing the same item twice updates it instead of
creating a second request. If Agentic Development Platform is down, the item stays "not pushed" in inbox-agent's store and is
pushed again on the next run.
"""

from __future__ import annotations

import httpx

from inbox_agent.config import Settings
from inbox_agent.models import InboundItem

SOURCE_LABELS = {
    "outlook": "Email (Outlook)", "hubspot": "Email (HubSpot)", "teams_channel": "Teams channel", "teams_chat": "Teams chat",
    "meeting": "Teams meeting transcript", "excel": "Excel intake sheet",
}


def intake_payload(item: InboundItem) -> dict:
    return {
        "iris_item_id": item.id,
        "category": item.category,
        "source": item.source,
        "source_label": SOURCE_LABELS.get(item.source, item.source),
        "title": item.title,
        "summary": item.summary,
        "text": item.text[:20000],
        "requester": item.sender_name,
        "requester_email": item.sender_email,
        "account": item.account,
        "received_at": item.received_at,
        "suggested_type": item.suggested_type,
        "confidence": item.confidence,
        "reason": item.reason,
        "question": item.question,
        "web_url": item.web_url,
        "can_draft_reply": item.is_email,
    }


class FactoryClient:
    def __init__(self, s: Settings, http: httpx.Client | None = None):
        if not s.factory_url:
            raise RuntimeError("FACTORY_URL is not set: inbox-agent has nowhere to push requests")
        self.http = http or httpx.Client(
            base_url=s.factory_url.rstrip("/"), headers={"X-API-Key": s.factory_intake_api_key}, timeout=15
        )

    def push(self, item: InboundItem) -> dict:
        try:
            r = self.http.post("/api/intake/items", json=intake_payload(item))
        except httpx.HTTPError as e:
            raise RuntimeError(f"Agentic Development Platform is not reachable: {e}") from e
        if r.status_code >= 400:
            raise RuntimeError(f"Agentic Development Platform answered {r.status_code}: {r.text[:200]}")
        return r.json()
