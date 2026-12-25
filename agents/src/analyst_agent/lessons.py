"""Weekly learning: analyst-agent reads what reviewers corrected and proposes rules; a person approves them.

* Once a week (ANA_LESSONS_EVERY_DAYS) or on demand (`ana lessons run`, POST /lessons/run) analyst-agent reads the review
  feedback of the period: "Request changes" comments, dismissals with a reason, tickets a reviewer unticked, and the
  titles she had drafted. She never reads the request text itself, so a request cannot steer what she learns.
* She proposes short rules (`LessonProposal`, status pending). A rule needs the same correction on at least
  ANA_LESSONS_MIN_REQUESTS requests that appear in the feedback she was given; anything else is dropped.
* Nothing changes until a person approves a rule in Agentic Development Platform (Approvals). The person can edit the wording.
  Approved rules are kept in the agent store. Bundled prompt files are never modified.
  (what she reads on Azure, where the container file does not persist). The file is capped
  (ANA_LEARNED_RULES_CHARS); a proposal that does not fit says which approved rule it replaces.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analyst_agent.models import LessonProposal, Request, RequestStatus, now_iso
from analyst_agent.prompts import bundled_prompt, parse_json_object, untrusted
from analyst_agent.store import AnaStore

log = logging.getLogger(__name__)

MAX_PROPOSALS = 5
MAX_RULE_CHARS = 220
MIN_RULE_CHARS = 20
FIRST_WINDOW_DAYS = 14
DIGEST_CHARS = 12000
MAX_REQUESTS_IN_DIGEST = 25
_MARK = re.compile(r"\s*<!--\s*(LP-[0-9a-f]{6})\s*-->")
_BAD = re.compile(r"https?://|www\.|\S+@\S+\.\S+|<<<|[A-Za-z]:\\|/[\w.-]+/[\w.-]+", re.IGNORECASE)
_FILE_HEAD = """---
use: plan, draft
---
<!--
  Rules analyst-agent learned from reviewer feedback. A person approves each one in Agentic Development Platform (Approvals); you can also
  edit or delete lines here. One line per rule; the LP-… marker (an HTML comment) links a line to its approval record.
  The whole file is capped (ANA_LEARNED_RULES_CHARS) because it is sent on every turn.
-->
# Learned rules
"""


def _oneline(text: str, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())


class LearnedRules:
    """knowledge/learned_rules.md plus the approved rules kept in the store."""

    def __init__(self, path: Path, store: AnaStore, cap: int):
        self.path, self.store, self.cap = path, store, cap

    def _lines(self) -> list[str]:
        return self.path.read_text(encoding="utf-8").splitlines() if self.path.exists() else []

    def file_rules(self) -> list[str]:
        return [_MARK.sub("", ln).strip()[2:].strip() for ln in self._lines() if ln.strip().startswith("- ")]

    def _marked_ids(self) -> set[str]:
        return {m.group(1) for ln in self._lines() for m in [_MARK.search(ln)] if m}

    def approved(self) -> list[LessonProposal]:
        return self.store.list_lessons("approved")

    def all_texts(self) -> list[str]:
        """Every rule in force: the file's lines and the approved rules that are only in the store."""
        have = {_norm(t) for t in self.file_rules()}
        return self.file_rules() + [x.text for x in self.approved() if _norm(x.text) not in have]

    def used(self) -> int:
        return sum(len(t) + 3 for t in self.all_texts())

    def store_only_section(self) -> str:
        """Approved rules that are not in the file (e.g. on Azure), as prompt text."""
        have = {_norm(t) for t in self.file_rules()}
        extra = [x for x in self.approved() if _norm(x.text) not in have]
        return "# Learned rules\n\n" + "\n".join(f"- {x.text}" for x in extra) if extra else ""

    def add(self, x: LessonProposal) -> str:
        if bundled_prompt(self.path):
            return "kept in store only"
        line = f"- {x.text} <!-- {x.id} -->"
        try:
            lines = self._lines() or _FILE_HEAD.splitlines()
            while lines and not lines[-1].strip():
                lines.pop()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text("\n".join([*lines, line]) + "\n", encoding="utf-8")
            return "added to learned_rules.md"
        except OSError as e:
            log.warning("Could not write %s (%s); the rule is kept in analyst-agent's store", self.path, e)
            return f"kept in store only ({e})"

    def remove(self, lesson_id: str) -> None:
        if bundled_prompt(self.path):
            return
        try:
            lines = self._lines()
            kept = [ln for ln in lines if f"<!-- {lesson_id} -->" not in ln]
            if len(kept) != len(lines):
                self.path.write_text("\n".join(kept) + "\n", encoding="utf-8")
        except OSError as e:
            log.warning("Could not update %s (%s)", self.path, e)


# ------------------------------------------------------------------ evidence
def _since(store: AnaStore) -> datetime:
    runs = store.list_lessons("run")
    if runs:
        return datetime.fromisoformat(runs[-1].created_at)
    return datetime.now(timezone.utc) - timedelta(days=FIRST_WINDOW_DAYS)


def _after(at: str, since: datetime) -> bool:
    try:
        return datetime.fromisoformat(at) >= since
    except (TypeError, ValueError):
        return False


def collect_evidence(requests: list[Request], since: datetime) -> tuple[str, set[str]]:
    """Reviewer feedback since `since`, as text, and the ids of the requests it covers. Request text is left out."""
    blocks: list[tuple[str, str, str]] = []
    for r in requests:
        lines: list[str] = []
        drafts = {d.get("revision"): d for d in r.extra.get("drafts") or []}
        for c in r.comments:
            if _after(c.get("at", ""), since) and (c.get("text") or "").strip():
                shown = drafts.get(c.get("revision"), {}).get("tickets") or []
                lines.append(f"- Rework comment on revision {c.get('revision')}: {_oneline(c['text'], 400)}")
                if shown:
                    lines.append("  Tickets drafted then: " + "; ".join(_oneline(t.get("title", ""), 90) for t in shown[:6]))
        for h in r.history:
            note = h.get("note") or ""
            if h.get("status") == RequestStatus.REJECTED.value and note.startswith("Dismissed") and ":" in note and _after(h.get("at", ""), since):
                lines.append(f"- Dismissed: {_oneline(note.split(':', 1)[1], 300)}")
        ap = r.extra.get("approval") or {}
        if ap.get("skipped") and _after(ap.get("at", ""), since):
            lines.append("- Reviewer approved but unticked: " + "; ".join(_oneline(t, 90) for t in ap["skipped"][:6]))
        if lines:
            head = f"## {r.id} ({r.request_type or 'untyped'}): {_oneline(r.title, 100)}"
            blocks.append((r.updated_at or r.created_at, r.id, head + "\n" + "\n".join(lines)))
    blocks.sort(key=lambda b: b[0], reverse=True)
    out, ids, size = [], set(), 0
    for _, rid, text in blocks[:MAX_REQUESTS_IN_DIGEST]:
        if size + len(text) > DIGEST_CHARS:
            break
        out.append(text)
        ids.add(rid)
        size += len(text)
    return "\n\n".join(out), ids


# ------------------------------------------------------------------ the weekly review
class LessonLearner:
    def __init__(self, store: AnaStore, rules: LearnedRules, llm, system: str, min_requests: int = 2):
        self.store, self.rules, self.llm, self.system, self.min_requests = store, rules, llm, system, max(1, min_requests)

    def due(self, every_days: int) -> bool:
        if every_days <= 0:
            return False
        runs = self.store.list_lessons("run")
        return not runs or datetime.fromisoformat(runs[-1].created_at) + timedelta(days=every_days) <= datetime.now(timezone.utc)

    def run(self) -> dict:
        """One review. Returns {"proposals": [...], "requests": n, "note": text}. Records that it ran."""
        since = _since(self.store)
        digest, ids = collect_evidence(self.store.list_requests(), since)
        if not ids:
            return self._finish(since, [], 0, "No reviewer feedback in this period, so nothing to learn from.")
        raw = self.llm.complete(self.system, self._user(digest))
        data = parse_json_object(raw) or {}
        found = self._valid(data.get("proposals"), ids)
        return self._finish(since, found, len(ids), f"{len(found)} proposal{'s' if len(found) != 1 else ''} from {len(ids)} requests.")

    # -- prompt
    def _user(self, digest: str) -> str:
        approved = self.rules.approved()
        rules = "\n".join(f"- [{x.id}] {x.text}" for x in approved) or "(none yet)"
        pending = "\n".join(f"- {x.text}" for x in self.store.list_lessons("pending")) or "(none)"
        room = self.rules.cap - self.rules.used()
        return (
            f"Rules in force ({self.rules.used()} of {self.rules.cap} characters used, {room} left):\n{rules}\n\n"
            f"Proposals waiting for a person (do not repeat them):\n{pending}\n\n"
            f"Reviewer feedback since the last review (request ids are in the headings):\n{untrusted('REVIEWER FEEDBACK', digest, DIGEST_CHARS)}\n\n"
            f"Propose at most {MAX_PROPOSALS} rules. Each needs the same correction on at least {self.min_requests} requests listed above."
        )

    # -- checks on what the model returned
    def _valid(self, items, ids: set[str]) -> list[LessonProposal]:
        if not isinstance(items, list):
            return []
        taken = [_norm(t) for t in self.rules.all_texts()] + [_norm(x.text) for x in self.store.list_lessons("pending")]
        approved_ids = {x.id for x in self.rules.approved()}
        out: list[LessonProposal] = []
        for it in items[:MAX_PROPOSALS]:
            if not isinstance(it, dict):
                continue
            text = _oneline(it.get("rule", ""), MAX_RULE_CHARS + 1)
            cited = {str(i) for i in (it.get("requests") or []) if str(i) in ids}
            if not MIN_RULE_CHARS <= len(text) <= MAX_RULE_CHARS or _BAD.search(text):
                continue
            if len(cited) < self.min_requests or any(_norm(text) in t or t in _norm(text) for t in taken):
                continue
            replaces = str(it.get("replaces") or "")
            out.append(LessonProposal(text=text, why=_oneline(it.get("why", ""), 300), request_ids=sorted(cited),
                                      replaces=replaces if replaces in approved_ids else ""))
            taken.append(_norm(text))
        return out

    def _finish(self, since: datetime, found: list[LessonProposal], n: int, note: str) -> dict:
        for x in found:
            self.store.add_lesson(x)
            log.info("Lesson proposal %s: %s", x.id, x.text)
        self.store.add_lesson(LessonProposal(text=note, target="run", status="run", why=f"since {since.isoformat()[:10]}"))
        return {"proposals": [x.to_dict() for x in found], "requests": n, "note": note, "at": now_iso()}

    # -- deciding (a person)
    def _pending(self, lesson_id: str) -> LessonProposal:
        x = self.store.get_lesson(lesson_id)
        if not x or x.target != "rule":
            raise KeyError(f"No lesson proposal {lesson_id}")
        if x.status != "pending":
            raise ValueError(f"{lesson_id} is already {x.status}")
        return x

    def approve(self, lesson_id: str, text: str | None = None, by: str = "") -> LessonProposal:
        x = self._pending(lesson_id)
        if text is not None and text.strip():
            x.text = _oneline(text, MAX_RULE_CHARS + 1)
        if not MIN_RULE_CHARS <= len(x.text) <= MAX_RULE_CHARS or _BAD.search(x.text):
            raise ValueError(f"The rule must be {MIN_RULE_CHARS} to {MAX_RULE_CHARS} characters, one line, without links or file paths.")
        old = self.store.get_lesson(x.replaces) if x.replaces else None
        freed = len(old.text) + 3 if old and old.status == "approved" else 0
        if self.rules.used() - freed + len(x.text) + 3 > self.rules.cap:
            raise ValueError(f"learned_rules is full ({self.rules.used()} of {self.rules.cap} characters). Reject this rule, or "
                             "retire an older one first (POST /lessons/<id>/retire).")
        if old and old.status == "approved":
            self._retire(old, by, f"replaced by {x.id}")
        x.status, x.decided_by, x.decided_at = "approved", by, now_iso()
        x.note = self.rules.add(x)
        self.store.update_lesson(x)
        return x

    def reject(self, lesson_id: str, reason: str = "", by: str = "") -> LessonProposal:
        x = self._pending(lesson_id)
        x.status, x.decided_by, x.decided_at, x.note = "rejected", by, now_iso(), reason
        self.store.update_lesson(x)
        return x

    def retire(self, lesson_id: str, reason: str = "", by: str = "") -> LessonProposal:
        x = self.store.get_lesson(lesson_id)
        if not x or x.target != "rule" or x.status != "approved":
            raise ValueError(f"{lesson_id} is not an approved rule")
        return self._retire(x, by, reason)

    def _retire(self, x: LessonProposal, by: str, reason: str) -> LessonProposal:
        self.rules.remove(x.id)
        x.status, x.decided_by, x.decided_at, x.note = "retired", by, now_iso(), reason
        self.store.update_lesson(x)
        return x
