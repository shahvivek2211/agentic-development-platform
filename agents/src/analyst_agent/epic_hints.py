"""Epic hints: which Product module / topic goes under which Epic. analyst-agent learns them from your answers.

* The table lives in prompts/analyst-agent/ticket_conventions.md under "### Epic hints" (human-editable).
* When analyst-agent cannot tell which Epic a module or topic belongs to, she asks it as one of her questions (it counts
  toward the top 10), marked `learn: {"type": "epic_hint", "topic": "<module / topic>"}`.
* A human answer naming a known Epic code is recorded on the request.
  Bundled prompts are never modified. Separate deployment prompts can also receive the hint.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from pathlib import Path

from analyst_agent.models import Request
from analyst_agent.prompts import bundled_prompt

log = logging.getLogger(__name__)

HEADING = "### Epic hints"
TABLE_HEAD = ["| Module / topic | Epic code | Notes |", "|---|---|---|"]
_SEP = re.compile(r"^\s*\|[\s:\-|]+\|\s*$")


def _cell(text: str, limit: int) -> str:
    return " ".join(str(text or "").replace("|", "/").split())[:limit]


def _norm(topic: str) -> str:
    return " ".join(re.sub(r"[→>/]+", " ", topic.lower()).split())


def epic_code_in(answer: str, known_codes: list[str], titles: dict[str, str] | None = None) -> str:
    """The first known Epic code mentioned in a free-text answer ("INC", "[INC]", "use the INC epic"), or ''.
    `titles` (code -> Epic title): an answer that names the Epic by its title ("the Purchase Orders epic") also counts,
    but only when exactly one Epic matches."""
    known = {c.upper(): c for c in known_codes if c}
    for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]{0,19}", answer or ""):
        if tok.upper() in known:
            return known[tok.upper()]
    low = " ".join((answer or "").lower().split())
    if titles and len(low) >= 4:
        hits = []
        for code, title in titles.items():
            name = " ".join(re.sub(r"^\s*\[[^\]]*\]\s*", "", title or "").lower().split())
            if len(name) >= 4 and name in low:
                hits.append(code)
        if len(hits) == 1:
            return hits[0]
    return ""


class EpicHints:
    def __init__(self, conventions_path: Path):
        self.path = conventions_path

    # ------------------------------------------------------------ reading
    def rows(self) -> list[tuple[str, str]]:
        """(topic, code) rows in the file's Epic hints table (placeholder rows left out)."""
        if not self.path.exists():
            return []
        out, inside = [], False
        for ln in self.path.read_text(encoding="utf-8").splitlines():
            if ln.strip().startswith("#"):
                inside = ln.strip() == HEADING
                continue
            if inside and ln.strip().startswith("|") and not _SEP.match(ln):
                cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                if len(cells) >= 2 and cells[0].lower() != "module / topic" and not cells[0].startswith("["):
                    out.append((cells[0], cells[1]))
        return out

    def known_topics(self) -> set[str]:
        return {_norm(t) for t, _ in self.rows()}

    def learned_section(self, requests: list[Request]) -> str:
        """Hints learned from answers that are not in the file (e.g. on Azure), as prompt text."""
        have = self.known_topics()
        extra = {}
        for r in requests:
            for h in r.extra.get("learned_epic_hints") or []:
                if _norm(h["topic"]) not in have:
                    extra[_norm(h["topic"])] = h
        if not extra:
            return ""
        rows = "\n".join(f"| {h['topic']} | {h['code']} | {h.get('note', '')} |" for h in extra.values())
        return f"{HEADING} (learned from answers)\n\n" + "\n".join(TABLE_HEAD) + "\n" + rows

    # ------------------------------------------------------------ learning (after a human's answer)
    def learn(self, r: Request, topic: str, answer: str, known_codes: list[str], by: str = "",
              titles: dict[str, str] | None = None) -> dict | None:
        """Record topic -> Epic from a human's answer. Returns the hint, or None if the answer names no known Epic."""
        topic = _cell(topic, 80)
        code = epic_code_in(answer, known_codes, titles)
        if not topic or not code:
            return None
        hint = {"topic": topic, "code": code,
                "note": _cell(f"learned from {r.id} (answered{' by ' + by if by else ''}, {date.today().isoformat()})", 120)}
        r.extra.setdefault("learned_epic_hints", []).append(hint)
        hint["where"] = self._write(hint)
        return hint

    def _write(self, hint: dict) -> str:
        if bundled_prompt(self.path):
            return "kept on the request only"
        row = f"| {hint['topic']} | {hint['code']} | {hint['note']} |"
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines() if self.path.exists() else []
            for i, ln in enumerate(lines):  # same topic already there: replace its row (the newest answer wins)
                cells = [c.strip() for c in ln.strip().strip("|").split("|")] if ln.strip().startswith("|") else []
                if cells and _norm(cells[0]) == _norm(hint["topic"]):
                    lines[i] = row
                    break
            else:
                if HEADING not in [x.strip() for x in lines]:
                    lines += ["", HEADING, *TABLE_HEAD]
                h = [x.strip() for x in lines].index(HEADING)
                end = h + 1
                while end < len(lines) and not lines[end].strip().startswith("#"):
                    end += 1
                table = [i for i in range(h + 1, end) if lines[i].strip().startswith("|")]
                placeholder = [i for i in table if lines[i].strip().strip("|").strip().startswith("[")]
                if placeholder:
                    lines[placeholder[0]] = row
                elif table:
                    lines.insert(table[-1] + 1, row)
                else:
                    lines[h + 1:h + 1] = [*TABLE_HEAD, row]
            self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return "added to ticket_conventions.md"
        except OSError as e:
            log.warning("Could not write %s (%s); the hint is kept on the request", self.path, e)
            return f"kept on the request only ({e})"
