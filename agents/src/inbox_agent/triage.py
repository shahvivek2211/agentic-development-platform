"""inbox-agent's first look at each item: is it product work (and which type), an email someone may want to answer,
or nothing to do? Also splits a meeting transcript into separate asks.

This is only a suggestion. A human confirms or changes it in Agentic Development Platform > Triage with one click.
Wording lives in prompts/triage.md and prompts/transcript_extraction.md; Python only adds the JSON contracts.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from inbox_agent.llm import LLM
from inbox_agent.models import REQUEST_TYPES, InboundItem, TriageResult
from inbox_agent.prompt_files import read_clean

log = logging.getLogger(__name__)

SOURCE_NAMES = {
    "outlook": "Outlook email", "hubspot": "HubSpot email", "teams_channel": "Teams channel post",
    "teams_chat": "Teams chat conversation", "meeting": "ask from a Teams meeting transcript", "excel": "row in the Excel intake sheet",
}

TRIAGE_CONTRACT = """
## Output format (required)
Respond with ONLY a JSON object, no prose, no code fences:
{
  "category": "request" | "message" | "ignore",
  "type": "feature" | "change" | "bug" | "data" | "",
  "title": "<short, specific title>",
  "summary": "<one or two sentences>",
  "confidence": "high" | "medium" | "low",
  "reason": "<one sentence: why this category and type>",
  "question": "<what the reviewer should check, or empty>"
}
"type" is required for "request" and empty otherwise.
"""

EXTRACT_CONTRACT = """
## Output format (required)
Respond with ONLY a JSON object:
{"asks": [{"title": "<short>", "ask": "<the request in your words, with context>", "requester": "<speaker name>",
           "type": "feature|change|bug|data"}]}
Use an empty list if nobody asked for anything to be built, changed or fixed.
"""

# Azure DevOps notifications (pull requests, reviews, approvals, work items, pipelines) are information or an
# approval given inside Azure DevOps, never a request or message. Sorted here without asking the model.
ADO_SENDER_EMAILS = ("azuredevops@microsoft.com", "vsts@microsoft.com")
ADO_SENDER_DOMAINS = ("@dev.azure.com", "@visualstudio.com")
ADO_SENDER_NAMES = ("azure devops", "azure devops notifications", "azure boards", "azure pipelines", "azure repos")


def is_azure_devops_notification(item: InboundItem) -> bool:
    """True for items sent by Azure DevOps itself (email or the Teams app). A person forwarding one is left to the model."""
    email = (item.sender_email or "").strip().lower()
    name = (item.sender_name or "").strip().lower()
    return email in ADO_SENDER_EMAILS or email.endswith(ADO_SENDER_DOMAINS) or name in ADO_SENDER_NAMES


_MARKER = re.compile(r"<<<\s*/?\s*UNTRUSTED[^>]*>>>", re.IGNORECASE)


def untrusted(label: str, text: str, limit: int = 12000) -> str:
    """Wrap source content so the model treats it as data. Strips look-alike markers from the text."""
    clean = _MARKER.sub("[marker removed]", text or "")[:limit]
    return f"<<<UNTRUSTED {label} START>>>\n{clean}\n<<<UNTRUSTED {label} END>>>"


def parse_json_object(raw: str) -> dict | None:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _read(p: Path) -> str:
    """A prompt file without editor notes and unfilled placeholders ('' if missing)."""
    return read_clean(p)


def parse_triage(raw: str, email: bool) -> TriageResult:
    """Never raises. An unreadable answer becomes a low-confidence item for the human, not a silent skip."""
    data = parse_json_object(raw)
    if data is None:
        return TriageResult(category="message" if email else "request", confidence="low",
                            reason=f"inbox-agent could not read the model's answer: {raw[:120]}", question="Please sort this item by hand.")
    category = data.get("category")
    if category not in ("request", "message", "ignore") or (category == "message" and not email):
        category = "request" if not email or category == "request" else "message"
    rtype = data.get("type") if data.get("type") in REQUEST_TYPES else ""
    if category == "request" and not rtype:
        rtype = "feature"
    conf = data.get("confidence") if data.get("confidence") in ("high", "medium", "low") else "medium"
    return TriageResult(category=category, type=rtype if category == "request" else "", title=str(data.get("title") or "")[:200],
                        summary=str(data.get("summary") or ""), confidence=conf, reason=str(data.get("reason") or ""),
                        question=str(data.get("question") or ""))


class Triager:
    def __init__(self, llm: LLM, prompts_dir: Path):
        self.llm, self.prompts_dir = llm, prompts_dir

    # Read on every use, so an edit applies without a restart. Sorting one item needs only triage.md; splitting a
    # meeting transcript into asks also needs transcript_extraction.md.
    @property
    def system(self) -> str:
        return _read(self.prompts_dir / "triage.md") + "\n\n" + TRIAGE_CONTRACT

    @property
    def extract_system(self) -> str:
        parts = [_read(self.prompts_dir / "triage.md"), _read(self.prompts_dir / "transcript_extraction.md"), EXTRACT_CONTRACT]
        return "\n\n---\n\n".join(p for p in parts if p)

    def classify(self, item: InboundItem, context: str = "") -> TriageResult:
        if is_azure_devops_notification(item):
            return TriageResult(category="ignore", title=item.title[:200], confidence="high",
                                reason="Azure DevOps notification (pull request, approval or alert); handled in Azure DevOps")
        allowed = "request, message or ignore" if item.is_email else "request or ignore (this is not an email, so never message)"
        who = f"{item.sender_name} <{item.sender_email}>" if item.sender_email else item.sender_name or "unknown"
        user = (
            f"New {SOURCE_NAMES.get(item.source, item.source)} (account {item.account or '-'}).\n"
            f"From: {who}\nReceived: {item.received_at}\nTitle / subject: {item.title}\n"
            + (f"Context: {context}\n" if context else "")
            + f"\n{untrusted('ITEM', item.text)}\n\nAllowed categories here: {allowed}."
        )
        return parse_triage(self.llm.complete(self.system, user), item.is_email)

    def extract_asks(self, item: InboundItem) -> list[InboundItem]:
        """Meeting transcript -> one request item per ask (already triaged as requests)."""
        user = f"Meeting transcript ({item.title}, organizer {item.sender_name}):\n\n{untrusted('TRANSCRIPT', item.text, limit=60000)}"
        data = parse_json_object(self.llm.complete(self.extract_system, user)) or {}
        out = []
        for i, a in enumerate(data.get("asks") or []):
            if not isinstance(a, dict) or not a.get("ask"):
                continue
            ask = InboundItem(
                source="meeting", source_key=f"{item.source_key}:ask{i}", title=str(a.get("title") or a["ask"])[:120], text=str(a["ask"]),
                sender_name=str(a.get("requester") or item.sender_name), received_at=item.received_at, account=item.account,
                message_id=item.message_id, thread_id=item.thread_id, web_url=item.web_url,
                extra={"meeting": item.title, "transcript_excerpt": item.text[:2000]},
            )
            ask.apply(TriageResult(category="request", type=a.get("type") if a.get("type") in REQUEST_TYPES else "feature",
                                   summary=str(a["ask"])[:400], confidence="medium", reason=f"Asked in {item.title}"))
            out.append(ask)
        return out
