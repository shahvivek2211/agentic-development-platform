"""Glossary upkeep: analyst-agent proposes new terms, a human approves them.

* The glossary file is prompts/analyst-agent/knowledge/glossary.md (a markdown table, human-editable).
* While planning, analyst-agent lists terms in a request that aren't in the glossary (`new_terms`). Each becomes a
  pending proposal (`ana terms list`). Nothing changes in the glossary until someone runs
  `ana terms approve <id>` (or POST /glossary/{id}/approve).
* Approved terms are kept in the agent store. Bundled prompts are never modified.
  A separate deployment prompt directory can also receive approved terms.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from analyst_agent.models import GlossaryTerm, Request, now_iso
from analyst_agent.prompts import bundled_prompt
from analyst_agent.store import AnaStore

log = logging.getLogger(__name__)

_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|")
MAX_PROPOSALS_PER_REQUEST = 5


def _norm(term: str) -> str:
    return " ".join(term.lower().split())


def _cell(text: str, limit: int) -> str:
    """Table-safe single-line text."""
    return " ".join(str(text or "").replace("|", "/").split())[:limit]


class Glossary:
    def __init__(self, path: Path, store: AnaStore):
        self.path, self.store = path, store

    # ------------------------------------------------------------ reading
    def file_terms(self) -> set[str]:
        if not self.path.exists():
            return set()
        out = set()
        for line in self.path.read_text(encoding="utf-8").splitlines():
            m = _ROW.match(line.strip())
            if m and not set(m.group(1)) <= set("-: ") and m.group(1).lower() != "term":
                out.add(_norm(m.group(1)))
        return out

    def known_terms(self) -> set[str]:
        return self.file_terms() | {_norm(g.term) for g in self.store.list_terms("approved")}

    def extra_section(self) -> str:
        """Approved terms that aren't in the file (e.g. on Azure), as prompt text."""
        in_file = self.file_terms()
        extra = [g for g in self.store.list_terms("approved") if _norm(g.term) not in in_file]
        if not extra:
            return ""
        rows = "\n".join(f"| {g.term} | {g.meaning} | {g.where} |" for g in extra)
        return "# Glossary (approved additions)\n\n| Term | Meaning | Where it lives in Product |\n|---|---|---|\n" + rows

    # ------------------------------------------------------------ proposing (analyst-agent)
    def propose(self, r: Request, items) -> list[GlossaryTerm]:
        """Record analyst-agent's proposals as pending. Skips terms already known or already pending."""
        if not isinstance(items, list):
            return []
        taken = self.known_terms() | {_norm(g.term) for g in self.store.list_terms("pending")}
        added: list[GlossaryTerm] = []
        for it in items[:MAX_PROPOSALS_PER_REQUEST]:
            if not isinstance(it, dict):
                continue
            term = _cell(it.get("term", ""), 60)
            if not term or _norm(term) in taken:
                continue
            g = GlossaryTerm(
                term=term,
                meaning=_cell(it.get("meaning", ""), 200),
                where=_cell(it.get("where", ""), 80),
                evidence=_cell(it.get("evidence", ""), 300),
                request_id=r.id,
            )
            self.store.add_term(g)
            taken.add(_norm(term))
            added.append(g)
            log.info("Glossary proposal %s: %s", g.id, g.term)
        return added

    # ------------------------------------------------------------ deciding (human)
    def _pending(self, term_id: str) -> GlossaryTerm:
        g = self.store.get_term(term_id)
        if not g:
            raise KeyError(f"No glossary proposal {term_id}")
        if g.status != "pending":
            raise ValueError(f"{term_id} is already {g.status}")
        return g

    def approve(self, term_id: str, meaning: str | None = None, where: str | None = None, by: str = "") -> GlossaryTerm:
        g = self._pending(term_id)
        if meaning is not None:
            g.meaning = _cell(meaning, 200)
        if where is not None:
            g.where = _cell(where, 80)
        if not g.meaning:
            raise ValueError("analyst-agent didn't know the meaning: approve with --meaning \"…\"")
        g.status, g.decided_by, g.decided_at = "approved", by, now_iso()
        g.note = self._append_to_file(g)
        self.store.update_term(g)
        return g

    def reject(self, term_id: str, reason: str = "", by: str = "") -> GlossaryTerm:
        g = self._pending(term_id)
        g.status, g.decided_by, g.decided_at, g.note = "rejected", by, now_iso(), reason
        self.store.update_term(g)
        return g

    def _append_to_file(self, g: GlossaryTerm) -> str:
        if bundled_prompt(self.path):
            return "kept in store only"
        if _norm(g.term) in self.file_terms():
            return "already in glossary.md"
        row = f"| {g.term} | {g.meaning} | {g.where} |"
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines() if self.path.exists() else []
            last = max((i for i, ln in enumerate(lines) if ln.strip().startswith("|")), default=None)
            if last is None:
                lines += ["", "| Term | Meaning | Where it lives in Product |", "|---|---|---|", row]
            else:
                lines.insert(last + 1, row)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return "added to glossary.md"
        except OSError as e:
            log.warning("Could not write %s (%s); the term is kept in analyst-agent's store", self.path, e)
            return f"kept in store only ({e})"
