"""inbox-agent: the single point of contact for incoming communication.

  read (Outlook, HubSpot, Teams channels, Teams chats, meeting transcripts, Excel intake sheet)
    -> sort each item (LLM suggestion: request + type | message | ignore)          triage.py
    -> store it and push it to Agentic Development Platform, where a human triages it          factory.py
  later, only when a human asks in Agentic Development Platform:
    -> draft a reply to an email (Outlook draft / HubSpot internal comment)        draft_reply()
    -> a human approves the draft -> send                                          approve()

SAFETY (never relaxed):
* `run_once` never drafts and never sends. It only reads, sorts, stores and pushes.
* A reply draft is written only by `draft_reply()`, called when a human asks for it.
* Sending happens only in `approve()`, triggered explicitly by a human (CLI or authenticated API).
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import chain, zip_longest

from inbox_agent.config import Settings
from inbox_agent.drafter import Drafter
from inbox_agent.llm import get_llm
from inbox_agent.models import DraftStatus, InboundEmail, InboundItem, PendingDraft
from inbox_agent.sources.hubspot import HubSpotClient
from inbox_agent.sources.outlook import DraftNotFound, OutlookClient
from inbox_agent.store import Store, get_store
from inbox_agent.triage import Triager

log = logging.getLogger(__name__)


@dataclass
class RunReport:
    fetched: int = 0
    requests: int = 0  # product work pushed for triage
    messages: int = 0  # emails that are not product work, pushed for a human to decide
    ignored: int = 0  # newsletters, notifications, small talk, duplicates
    blocked: int = 0  # senders outside ALLOWED_SENDER_DOMAINS: marked read, never sorted, stored or pushed
    pushed: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def skipped(self) -> int:  # kept for the CLI / older callers
        return self.ignored


# The same email can reach both channels, e.g. support@ is listed in OUTLOOK_MAILBOXES and is also
# connected to a HubSpot inbox. Copies are matched on sender + subject + arrival time (HubSpot may
# record it a few minutes after Outlook). Only copies on the *other* channel are compared, so
# follow-ups from the same sender on one channel are never treated as duplicates.
DUPLICATE_WINDOW_MINUTES = 10
_SUBJECT_PREFIX = re.compile(r"^\s*((re|fw|fwd|aw|wg)\s*:\s*)+", re.IGNORECASE)


def _fingerprint(email: InboundEmail, source: str, bucket: int) -> str:
    subject = _SUBJECT_PREFIX.sub("", email.subject or "").strip().lower()
    subject_hash = hashlib.sha1(" ".join(subject.split()).encode()).hexdigest()[:12]
    return f"xdup:{source}:{email.sender_email.lower()}:{subject_hash}:{bucket}"


def _bucket(email: InboundEmail) -> int:
    return int(email.received_at.timestamp() // (DUPLICATE_WINDOW_MINUTES * 60))


def _round_robin(groups: list[list]) -> list:
    """Interleave mailboxes / inboxes / sources so one busy source can't use up the whole per-run limit."""
    return [e for e in chain.from_iterable(zip_longest(*groups)) if e is not None]


class InboxAgent:
    def __init__(
        self,
        settings: Settings,
        store: Store | None = None,
        drafter: Drafter | None = None,
        outlook: OutlookClient | None = None,
        hubspot: HubSpotClient | None = None,
        triager: Triager | None = None,
        factory=None,
        sources: list | None = None,
        graph=None,
    ):
        self.s = settings
        self.store = store or get_store(settings)
        self._drafter = drafter
        self._triager = triager
        self._factory = factory
        self._graph = graph
        self.outlook = outlook or (OutlookClient(settings, graph=self.graph) if settings.outlook_enabled else None)
        self.hubspot = hubspot or (HubSpotClient(settings) if settings.hubspot_enabled else None)
        self._sources = sources
        self._seen: set[str] = set()

    # ------------------------------------------------------------ wiring
    @property
    def graph(self):
        if self._graph is None and self.s.graph_needed:
            from inbox_agent.sources.graph import GraphClient

            self._graph = GraphClient(self.s)
        return self._graph

    @property
    def drafter(self) -> Drafter:
        if self._drafter is None:
            self._drafter = Drafter(get_llm(self.s), self.s.prompts_dir)
        return self._drafter

    @property
    def triager(self) -> Triager:
        if self._triager is None:
            self._triager = Triager(get_llm(self.s), self.s.prompts_dir)
        return self._triager

    @property
    def factory(self):
        if self._factory is None and self.s.factory_push_enabled:
            from inbox_agent.factory import FactoryClient

            self._factory = FactoryClient(self.s)
        return self._factory

    @property
    def sources(self) -> list:
        """Teams channels, Teams chats, meeting transcripts, Excel sheet (whichever are turned on)."""
        if self._sources is None:
            from inbox_agent.sources import teams

            s, g = self.s, self.graph
            self._sources = [
                cls(s, g)
                for enabled, cls in (
                    (s.teams_channels_enabled, teams.ChannelSource),
                    (s.teams_chats_enabled, teams.ChatSource),
                    (s.meetings_enabled, teams.MeetingSource),
                    (s.excel_enabled, teams.ExcelSource),
                )
                if enabled
            ]
        return self._sources

    # ------------------------------------------------------------ reading
    def _collect_emails(self, report: RunReport) -> list[InboundEmail]:
        limit = self.s.max_emails_per_run
        groups: list[list[InboundEmail]] = []  # one list per Outlook mailbox / HubSpot inbox
        if self.outlook:
            for mbx in self.s.mailboxes:
                try:
                    groups.append(self.outlook.fetch_new(mbx, limit, is_processed=self.store.is_processed))
                except Exception as e:
                    log.exception("Outlook fetch failed for %s", mbx)
                    report.errors.append(f"outlook:{mbx}: {e}")
        if self.hubspot:
            try:
                by_inbox: dict[str, list[InboundEmail]] = {}
                for e in self.hubspot.fetch_new(limit, is_processed=self.store.is_processed):
                    by_inbox.setdefault(e.account, []).append(e)
                groups += by_inbox.values()
            except Exception as e:
                log.exception("HubSpot fetch failed")
                report.errors.append(f"hubspot: {e}")
        fresh = [[e for e in g if not self.store.is_processed(e.dedupe_key)] for g in groups]
        return _round_robin(fresh)[:limit]

    def _collect_other(self, report: RunReport) -> list[InboundItem]:
        groups: list[list[InboundItem]] = []
        for src in self.sources:
            name = type(src).__name__
            try:
                groups.append(src.fetch(self.store.is_processed))
            except Exception as e:
                log.exception("%s failed", name)
                report.errors.append(f"{name}: {e}")
        return _round_robin(groups)[: self.s.teams_max_items_per_run]

    def _duplicate_of_other_channel(self, email: InboundEmail) -> str | None:
        """Return the other channel's name if this email was already handled there."""
        if not email.sender_email:
            return None
        other = "hubspot" if email.source == "outlook" else "outlook"
        b = _bucket(email)
        for bucket in (b - 1, b, b + 1):
            key = _fingerprint(email, other, bucket)
            if key in self._seen or self.store.is_processed(key):
                return other
        return None

    def _remember(self, email: InboundEmail) -> None:
        """Record this email's fingerprint so a copy on the other channel is recognised."""
        if not email.sender_email:
            return
        key = _fingerprint(email, email.source, _bucket(email))
        self._seen.add(key)
        if not self.s.dry_run:
            self.store.mark_processed(key, f"fingerprint of {email.dedupe_key}")

    # ------------------------------------------------------------ run
    def run_once(self) -> RunReport:
        """Read, sort, store and push. Never drafts and never sends (see module docstring)."""
        report = RunReport()
        self._seen = set()  # fingerprints handled in this run (also works in dry-run)
        emails = self._collect_emails(report)
        others = self._collect_other(report)
        report.fetched = len(emails) + len(others)
        for email in emails:
            self._safely(email.dedupe_key, report, lambda e=email: self._handle_email(e, report))
        for item in others:
            self._safely(item.source_key, report, lambda i=item: self._handle_item(i, report))
        self.push_pending(report)
        log.info("Run complete: %s", report)
        return report

    def _safely(self, key: str, report: RunReport, fn) -> None:
        try:
            fn()
        except Exception as e:
            log.exception("Failed handling %s", key)
            report.errors.append(f"{key}: {e}")

    def _blocked(self, key: str, title: str, source: str, sender: str, report: RunReport) -> None:
        """A sender outside the allowed domains: not sorted (no model call), not stored, not pushed; just marked read."""
        report.blocked += 1
        log.info("BLOCKED %s (%s) from %s: sender domain not in ALLOWED_SENDER_DOMAINS", title, source, sender or "unknown sender")
        if not self.s.dry_run:
            self.store.mark_processed(key, f"blocked: sender {sender or 'unknown'} not in an allowed domain"[:300])

    def _handle_email(self, email: InboundEmail, report: RunReport) -> None:
        if not self.s.sender_allowed(email.sender_email):
            return self._blocked(email.dedupe_key, email.subject, email.source, email.sender_email, report)
        other = self._duplicate_of_other_channel(email)
        if other:
            report.ignored += 1
            log.info("SKIP %s (%s): same email already read via %s", email.subject, email.sender_email, other)
            if not self.s.dry_run:
                self.store.mark_processed(email.dedupe_key, f"skip: duplicate of {other} copy")
            return
        crm = self.hubspot.contact_context(email.sender_email) if self.hubspot else ""
        item = InboundItem.from_email(email)
        item.apply(self.triager.classify(item, crm))
        self._keep(item, report, [email.dedupe_key])
        self._remember(email)

    def _handle_item(self, item: InboundItem, report: RunReport) -> None:
        if not self.s.sender_allowed(item.sender_email, required=False):  # e.g. an Excel row with an outside requester
            return self._blocked(item.source_key, item.title, item.source, item.sender_email, report)
        if item.extra.get("needs_extraction"):
            asks = self.triager.extract_asks(item)
            for ask in asks:
                self._keep(ask, report, [ask.source_key])
            if not asks:
                report.ignored += 1
            if not self.s.dry_run:
                self.store.mark_processed(item.source_key, f"transcript: {len(asks)} asks")
            return
        item.apply(self.triager.classify(item))
        self._keep(item, report, list(item.extra.get("seen_keys") or [item.source_key]))

    def _keep(self, item: InboundItem, report: RunReport, keys: list[str]) -> None:
        """Store the sorted item (ignored ones only mark 'read')."""
        if item.category == "ignore":
            report.ignored += 1
            log.info("IGNORE %s (%s): %s", item.title, item.source, item.reason)
            if not self.s.dry_run:
                for k in keys:
                    self.store.mark_processed(k, f"ignore: {item.reason}"[:300])
            return
        if item.category == "request":
            report.requests += 1
        else:
            report.messages += 1
        if self.s.dry_run:
            log.info("DRY-RUN %s [%s %s] %s: %s", item.source, item.category, item.suggested_type, item.title, item.summary)
            return
        self.store.add_item(item)
        for k in keys:
            self.store.mark_processed(k, f"{item.category}: {item.id}")

    def push_pending(self, report: RunReport | None = None) -> RunReport:
        """Push stored items Agentic Development Platform has not received yet (also retries earlier failures)."""
        report = report or RunReport()
        if self.s.dry_run or not self.s.factory_push_enabled:
            return report
        try:
            factory = self.factory
        except Exception as e:
            report.errors.append(f"agentic development platform: {e}")
            return report
        for item in reversed(self.store.list_items(unpushed_only=True)):  # oldest first
            try:
                res = factory.push(item)
                item.factory_id, item.pushed_at, item.push_error = str(res.get("id", "")), datetime.now(timezone.utc).isoformat(), ""
                report.pushed += 1
            except Exception as e:
                item.push_error = str(e)[:300]
                self.store.update_item(item)
                report.errors.append(f"push {item.id}: {e}")
                if "not reachable" in str(e):
                    break  # Agentic Development Platform is down: keep the rest for the next run
                continue
            self.store.update_item(item)
        return report

    # ------------------------------------------------------------ drafting (human asked for it)
    def draft_reply(self, item_id: str, instructions: str = "", requested_by: str = "") -> PendingDraft:
        """Write a reply draft for an email item, because a human asked for it. Never sends."""
        item = self.store.get_item(item_id)
        if not item:
            raise KeyError(f"No item {item_id}")
        if not item.is_email:
            raise ValueError(f"{item_id} came from {item.source}: inbox-agent can only draft replies to emails")
        if not self.s.sender_allowed(item.sender_email):
            raise ValueError(f"{item.sender_email or 'The sender'} is not in an allowed sender domain "
                             f"({', '.join(self.s.allowed_domain_list)}); inbox-agent does not draft replies to other domains")
        if self.s.dry_run:
            raise ValueError("DRY_RUN is on: no draft is created. Turn it off to draft replies.")
        open_drafts = [d for d in (self.store.get_draft(x) for x in item.draft_ids) if d and d.status == DraftStatus.PENDING]
        if open_drafts:
            raise ValueError(f"A reply draft for this email is already waiting for review ({open_drafts[0].id})")
        email = item.to_email()
        crm = self.hubspot.contact_context(email.sender_email) if self.hubspot else ""
        decision = self.drafter.decide(email, crm, instructions, requested_by, self.s.allowed_domain_list)
        if decision.action != "draft":
            if "not about product" in (decision.reason or "").lower():
                raise ValueError("inbox-agent drafts replies only for emails about Product, and this one is not (see 'Never draft' in "
                                 "prompts/drafting_guidelines.md). Please reply to it yourself.")
            raise ValueError(f"inbox-agent did not write a draft: {decision.reason or 'no reason given'}. Add instructions and try again.")
        draft_ref = ""
        if email.source == "outlook":
            if not self.outlook:
                raise ValueError("Outlook is turned off (OUTLOOK_ENABLED=false)")
            draft_ref = self.outlook.create_reply_draft(email.account, email.message_id, decision.body)
        else:
            if not self.hubspot:
                raise ValueError("HubSpot is turned off (HUBSPOT_ENABLED=false)")
            self.hubspot.post_internal_comment(email.thread_id, f"🤖 AI draft reply (awaiting approval):\n\n{decision.body}")
        d = PendingDraft(
            source=email.source, account=email.account, message_id=email.message_id, thread_id=email.thread_id,
            draft_ref=draft_ref, to=email.sender_email, subject=decision.subject, body=decision.body,
            reason=f"Requested by {requested_by or 'a reviewer'}" + (f": {instructions.strip()[:200]}" if instructions.strip() else "")
            + (f" · {decision.reason}" if decision.reason else ""),
            priority=decision.priority, original_subject=email.subject, original_from=f"{email.sender_name} <{email.sender_email}>",
            extra={**email.extra, "item_id": item.id, "factory_id": item.factory_id},
        )
        self.store.add_draft(d)
        item.draft_ids.append(d.id)
        self.store.update_item(item)
        return d

    # ----------------------------------------------------------- approval
    def approve(self, draft_id: str, edited_body: str | None = None) -> PendingDraft:
        d = self._get_pending(draft_id)
        try:
            if d.source == "outlook":
                if edited_body:
                    raise ValueError("For Outlook drafts, edit the draft directly in Outlook, then approve.")
                self.outlook.send_draft(d.account, d.draft_ref)
            else:
                body = edited_body or d.body
                self.hubspot.send_reply(d.thread_id, d.to, d.subject, body, d.extra)
                d.body = body
            d.status = DraftStatus.APPROVED_SENT
        except DraftNotFound:
            d.status = DraftStatus.SENT_MANUALLY
            d.error = "Draft no longer in Outlook (sent or deleted manually)."
        except Exception as e:
            d.status = DraftStatus.FAILED
            d.error = str(e)
            self.store.update_draft(d)
            raise
        self.store.update_draft(d)
        return d

    def reject(self, draft_id: str) -> PendingDraft:
        d = self._get_pending(draft_id)
        if d.source == "outlook" and d.draft_ref:
            try:
                self.outlook.delete_draft(d.account, d.draft_ref)
            except DraftNotFound:
                pass
        d.status = DraftStatus.REJECTED
        self.store.update_draft(d)
        return d

    def _get_pending(self, draft_id: str) -> PendingDraft:
        d = self.store.get_draft(draft_id)
        if not d:
            raise KeyError(f"No draft with id {draft_id}")
        if d.status != DraftStatus.PENDING:
            raise ValueError(f"Draft {draft_id} is already {d.status.value}")
        return d
