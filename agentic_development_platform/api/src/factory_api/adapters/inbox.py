"""inbox-agent (communications agent): reads email and Teams and pushes them to Agentic Development Platform (POST /api/intake/items,
handled by the platform). Here: reply drafts a Human asked for, waiting for approval. Sending happens only
through inbox-agent's approve call."""

from __future__ import annotations

import difflib

from factory_api.adapters.base import ROLE_NAMES, Adapter, AgentSpec, chip_for, seconds_between
from factory_api.clients.base import IrisClient
from factory_api.schemas.views import (
    KV,
    ApprovalDetail,
    DecisionBody,
    LogEntry,
    NextItem,
    PastRun,
    Section,
    Step,
    Task,
)

SPEC = AgentSpec(id="iris", name="inbox-agent", kind="Agent · communications", roles=["ba"])
CHANNEL = {"outlook": "Outlook", "hubspot": "HubSpot"}
PAST_RESULT = {"sent": "Sent", "rejected": "Rejected", "sent_manually": "Sent manually", "failed": "Failed"}


def _request_id(d: dict) -> str | None:
    """Drafts asked for on a request link to it; replies to plain emails (MSG-...) have no request page."""
    fid = (d.get("extra") or {}).get("factory_id") or ""
    return fid if fid.startswith("REQ-") else None


def edit_ratio(original: str, edited: str) -> float:
    return round(1 - difflib.SequenceMatcher(None, original, edited).ratio(), 4)


class InboxAdapter(Adapter):
    spec = SPEC

    def __init__(self, client: IrisClient) -> None:
        super().__init__()
        self.client = client

    def _drafts(self) -> list[dict]:
        return self.cached("drafts", lambda: self.client.list_drafts("all"))

    def healthy(self) -> bool:
        return self.client.health()

    def _pending(self) -> list[dict]:
        return [d for d in self._drafts() if d["status"] == "pending"]

    def approvals(self) -> list[ApprovalDetail]:
        out = []
        for d in self._pending():
            ch = CHANNEL.get(d["source"], d["source"])
            hub = d["source"] == "hubspot"
            out.append(ApprovalDetail(
                id=f"iris:draft:{d['id']}", agent_id=SPEC.id, agent_name=SPEC.name, initial=SPEC.initial, kind="draft", type_label="Outgoing message",
                title=f"Send reply: {d.get('original_subject') or d.get('subject') or 'No subject'}", detail=f"To {d['to']} · {ch}",
                role="ba", role_label=ROLE_NAMES["ba"], request_id=_request_id(d),
                requested_at=d["created_at"], gate="outgoing message",
                approve_label="Approve and send", send_back_label="Reject draft",
                on_approve=("inbox-agent posts the reply in HubSpot." if hub else "inbox-agent sends the draft from Outlook."),
                on_reject="The draft is discarded and nothing is sent.", note_label="Comment for inbox-agent", note_placeholder="Required when rejecting",
                editable_body=d["body"] if hub else None,
                sections=[
                    Section(heading="Message", kind="kv", kv=[KV(k="To", v=d["to"]), KV(k="Channel", v=ch), KV(k="Subject", v=d.get("subject", "")),
                                                              KV(k="Priority", v=d.get("priority", "normal").capitalize()), KV(k="Asked for by", v=d.get("reason", ""))]),
                    Section(heading="Original message", kind="kv", kv=[KV(k="From", v=d.get("original_from", "")), KV(k="Subject", v=d.get("original_subject", ""))]),
                    Section(heading="Draft", kind="message", text=d["body"]),
                    *([] if hub else [Section(heading="Editing", kind="text", text="To change the wording, edit the draft in Outlook first, then approve here.")]),
                ]))
        return out

    def decide(self, approval: ApprovalDetail, body: DecisionBody, reviewer: str) -> tuple[str, float | None]:
        ref = approval.id.split(":", 2)[2]
        original = next((d for d in self._drafts() if d["id"] == ref), None)
        try:
            if body.decision == "approve":
                edited = body.edited_body if (body.edited_body and approval.editable_body is not None) else None
                self.client.approve(ref, edited)
                ratio = edit_ratio(original["body"], edited) if edited and original else (0.0 if approval.editable_body is not None else None)
                return "approved", ratio
            self.client.reject(ref)
            return "sent_back", None
        finally:
            self.invalidate()

    def tasks(self, max_slots: int) -> list[Task]:
        out = []
        ap = {a.id for a in self.approvals()}
        for d in sorted(self._pending(), key=lambda x: x["created_at"], reverse=True)[:max_slots]:
            ch = CHANNEL.get(d["source"], d["source"])
            out.append(Task(ref=d["id"], title=f"Reply to {d.get('original_from') or d['to']}: {d.get('original_subject', '')}", started=d["created_at"], status="waiting",
                            approval_id=f"iris:draft:{d['id']}" if f"iris:draft:{d['id']}" in ap else None, at=3,
                            steps=[Step(name="Read and sort", detail=f"{ch} message: request, message or ignore"),
                                   Step(name="Triage", detail="Human, in Agentic Development Platform"),
                                   Step(name="Draft the reply", detail="Only because a Human clicked Draft reply"),
                                   Step(name="Review the message", detail="Human, before sending"),
                                   Step(name="Approve and send", detail=ch)]))
        return out

    def past(self) -> list[PastRun]:
        done = [d for d in self._drafts() if d["status"] != "pending"]
        done.sort(key=lambda d: d.get("updated_at") or d["created_at"], reverse=True)
        return [PastRun(id=d["id"], task=f"Reply: {d.get('original_subject') or d.get('subject', '')}", result=PAST_RESULT.get(d["status"], d["status"]),
                        result_kind=chip_for(PAST_RESULT.get(d["status"], d["status"])), when=d.get("updated_at") or d["created_at"],
                        took_seconds=seconds_between(d["created_at"], d.get("updated_at"))) for d in done]

    def upcoming(self) -> list[NextItem]:
        extra = sorted(self._pending(), key=lambda d: d["created_at"])[3:]
        return [NextItem(when="Waiting", task=f"Reply: {d.get('original_subject', '')}", source="Waiting for Human review") for d in extra]

    def events(self) -> list[LogEntry]:
        out = []
        for d in self._drafts():
            subj = d.get("original_subject") or d.get("subject", "")
            out.append(LogEntry(at=d["created_at"], agent_id=SPEC.id, who=SPEC.name, event=f"Drafted reply to “{subj}” ({d.get('reason') or 'on request'})",
                                result="Waiting" if d["status"] == "pending" else "Done", result_kind="waiting" if d["status"] == "pending" else "done", by="Agent"))
            if d["status"] != "pending" and d.get("updated_at"):
                res = PAST_RESULT.get(d["status"], d["status"])
                out.append(LogEntry(at=d["updated_at"], agent_id=SPEC.id, who=SPEC.name, event=f"{res} reply to “{subj}”", result=res if d["status"] != "sent" else "Done",
                                    result_kind=chip_for(res) if d["status"] != "rejected" else "waiting", by="Human approved" if d["status"] == "sent" else "Human"))
        return out

    def draft_reply(self, item_id: str, instructions: str, reviewer: str) -> dict:
        """A Human clicked Draft reply in Agentic Development Platform. inbox-agent writes a draft; nothing is sent."""
        try:
            return self.client.draft_item(item_id, instructions, reviewer)
        finally:
            self.invalidate()

    def run_now(self) -> dict:
        try:
            return self.client.run()
        finally:
            self.invalidate()

    def sent_seconds(self) -> list[tuple[str, int]]:
        out = []
        for d in self._drafts():
            if d["status"] in ("sent", "sent_manually") and d.get("updated_at"):
                s = seconds_between(d["created_at"], d["updated_at"])
                if s is not None:
                    out.append((d["updated_at"], s))
        return out
