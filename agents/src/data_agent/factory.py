"""Reports a code bug to Agentic Development Platform's Triage (POST /api/intake/items), where a human sends it on to analyst-agent.

data-agent never contacts analyst-agent directly. Requests reach analyst-agent through Agentic Development Platform after human triage.
Idempotent: Agentic Development Platform keys on `iris_item_id` (here `dita-<request id>`), so a retry updates the same item.
Uses the same intake key as inbox-agent (FACTORY_INTAKE_API_KEY), which only that route accepts.
"""

from __future__ import annotations

import httpx

from data_agent.config import DitaSettings
from data_agent.models import Request

SOURCE = "dita"
SOURCE_LABEL = "Data engineer agent (data-agent)"


def bug_payload(r: Request) -> dict:
    f = r.findings
    title = " ".join(str(f.get("bug_title") or f"Data problem caused by the application: {r.title}").split())[:300]
    details = str(f.get("bug_details") or f.get("summary") or "")
    evidence = "\n".join(f"- {x}" for x in (f.get("findings") or []))
    text = (f"Reported by data-agent while looking at {r.id} ({r.title}).\n\n{details}\n\nWhat the data shows:\n{evidence}".strip())[:20000]
    return {
        "iris_item_id": f"dita-{r.id}", "category": "request", "source": SOURCE, "source_label": SOURCE_LABEL, "title": title,
        "summary": str(f.get("summary") or "")[:1000], "text": text, "requester": r.requester, "requester_email": r.requester_email,
        "received_at": r.received_at, "suggested_type": "bug", "confidence": "high",
        "reason": "data-agent found that the data is wrong because of application behavior, so fixing the data alone would not last.",
    }


class FactoryReporter:
    def __init__(self, s: DitaSettings, http: httpx.Client | None = None):
        if not s.factory_url:
            raise RuntimeError("FACTORY_URL is not set: data-agent has nowhere to report the bug")
        self.http = http or httpx.Client(base_url=s.factory_url.rstrip("/"), headers={"X-API-Key": s.factory_intake_api_key}, timeout=15)

    def report(self, r: Request) -> dict:
        try:
            resp = self.http.post("/api/intake/items", json=bug_payload(r))
        except httpx.HTTPError as e:
            raise RuntimeError(f"Agentic Development Platform is not reachable: {e}") from e
        if resp.status_code >= 400:
            raise RuntimeError(f"Agentic Development Platform answered {resp.status_code}: {resp.text[:200]}")
        return resp.json()
