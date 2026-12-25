"""Hand-offs to the other agents.

| Target | When                    | How                                                            |
|--------|-------------------------|----------------------------------------------------------------|
| testing-agent   | bug -> reproduce        | queued in analyst-agent's store; POSTed to ANA_TESS_WEBHOOK_URL if set   |
| coding-agent   | tickets created -> code | queued in analyst-agent's store; POSTed to ANA_CORA_WEBHOOK_URL if set   |

analyst-agent never contacts people. Her questions wait in Agentic Development Platform (Approvals > Agent question), where a
human answers them; she never creates email drafts or Teams posts.

testing-agent and coding-agent don't exist yet: until they do, their hand-offs wait in the queue
(`analyst-agent handoffs`, GET /handoffs?target=tess) and their results come back through
`analyst-agent repro` / POST /requests/{id}/repro.

DRY_RUN=true: hand-offs are recorded but nothing is delivered.
"""

from __future__ import annotations

import logging

import httpx

from analyst_agent.config import AnaSettings
from analyst_agent.models import Handoff, Request
from analyst_agent.store import AnaStore

log = logging.getLogger(__name__)


class Handoffs:
    def __init__(self, s: AnaSettings, store: AnaStore, http: httpx.Client | None = None):
        self.s, self.store = s, store
        self.http = http or httpx.Client(timeout=30)

    # ------------------------------------------------------------ helpers
    def _record(self, h: Handoff) -> Handoff:
        self.store.add_handoff(h)
        return h

    def _webhook(self, h: Handoff, url: str) -> Handoff:
        if self.s.dry_run:
            h.detail = "dry-run: not delivered"
        elif url:
            try:
                headers = {"X-Handoff-Secret": self.s.ana_handoff_secret} if self.s.ana_handoff_secret else {}
                self.http.post(url, json=h.to_dict(), headers=headers).raise_for_status()
                h.status, h.detail = "delivered", f"POST {url}"
            except Exception as e:
                h.status, h.detail = "failed", str(e)
        else:
            h.detail = "queued; no webhook configured (agent polls GET /handoffs)"
        self.store.update_handoff(h)
        return h

    # ------------------------------------------------------------ targets
    def to_tess(self, r: Request) -> Handoff:
        payload = {
            "request_id": r.id, "title": r.title, "summary": r.findings.get("summary", ""),
            "repro_steps": r.findings.get("repro_steps", []), "expected_vs_actual": r.findings.get("expected_vs_actual", ""),
            "affected_areas": r.findings.get("affected_areas", []), "report_back": f"POST /requests/{r.id}/repro",
        }
        return self._webhook(self._record(Handoff(r.id, "tess", "reproduce_bug", payload)), self.s.ana_tess_webhook_url)

    def to_cora(self, r: Request) -> Handoff:
        draft = r.plan_draft
        payload = {
            "request_id": r.id, "type": r.request_type, "plan_title": draft.title if draft else r.title,
            "plan_markdown": draft.document_markdown if draft else "", "tickets": r.tickets,
        }
        return self._webhook(self._record(Handoff(r.id, "cora", "build_tickets", payload)), self.s.ana_cora_webhook_url)
