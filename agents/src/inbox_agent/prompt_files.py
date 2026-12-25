"""Reading the agents' prompt files (prompts/**/*.md) so the model gets only what matters.

* **Notes for editors are removed**: HTML comments (`<!-- ✏️ … -->`) are for the people who edit the files.
* **Unfilled placeholders are removed**: a line that is only a placeholder ("- [Product name] — [description]",
  "Support hours: [e.g. 9–18 IST]", "- [Add your own…]") is dropped, a heading left with nothing under it is
  dropped, and a table without rows is dropped. A file that is only placeholders sends nothing. Placeholders
  the model must USE stay (`[CONFIRM: …]`, `[EPIC?]`, `[EPIC-CODE]`, markdown links).
* **Front matter says when a file is needed** (optional; a file without it is always used):

      ---
      use: plan, draft          # analyst-agent's steps: plan = research loop, draft = writing the plan and tickets
      types: feature, change    # only for these request types
      when: reference           # reference = reference asks only; unconfirmed_type = only when no human chose the type
      filter: terms_in_request  # glossary: send only the rows whose term appears in the request
      ---

Files are read fresh on every use, so an edit applies to the next request without a restart.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_FRONT = re.compile(r"\A\s*---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_BRACKET = re.compile(r"\[[^\]\n]*\]")
_LINK = re.compile(r"\[[^\]\n]*\]\([^)\n]*\)")
_HINT = re.compile(r"\s*\[(?:e\.g\.|list |add |optional)[^\]\n]*\]", re.IGNORECASE)  # "[e.g. …]" inside a real line
_KEEP = ("CONFIRM", "EPIC")  # placeholders the model is told to write itself
_HEADING = re.compile(r"^(#{1,6})\s")


def _placeholder_only(line: str) -> bool:
    if "[" not in line or any(k in line for k in _KEEP):
        return False
    rest = _BRACKET.sub("", _LINK.sub("LINK", line))
    if rest == line:
        return False
    rest = re.sub(r"[*_`>]", "", rest).strip()
    rest = re.sub(r"^(?:[-+]|\d+\.)\s*", "", rest).strip()
    if re.fullmatch(r"[|\s:\-—–.,;/()…]*", rest):
        return True  # only punctuation / empty table cells were left
    return bool(re.fullmatch(r"[^:]{1,40}:\s*", rest))  # only a label was left ("Support hours:", "Q:")


def _drop_empty_sections(lines: list[str]) -> list[str]:
    changed = True
    while changed:
        changed = False
        out: list[str] = []
        for i, ln in enumerate(lines):
            m = _HEADING.match(ln)
            if m:
                nxt = next((x for x in lines[i + 1:] if x.strip()), None)
                n = _HEADING.match(nxt) if nxt else None
                if nxt is None or (n and len(n.group(1)) <= len(m.group(1))):
                    changed = True
                    continue
            out.append(ln)
        lines = out
    return lines


def _drop_empty_tables(lines: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("|") and i + 1 < len(lines) and re.fullmatch(r"\s*\|[\s:\-|]+\|\s*", lines[i + 1]):
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            if j == i + 2:  # header and separator only
                i = j
                continue
            out += lines[i:j]
            i = j
            continue
        out.append(ln)
        i += 1
    return out


def clean_prompt(text: str) -> str:
    """Prompt text without editor notes and unfilled placeholders (see module docstring)."""
    text = _COMMENT.sub("", _FRONT.sub("", text or "", count=1))
    lines = []
    for ln in text.splitlines():
        if _placeholder_only(ln):
            continue
        if "[" in ln and not any(k in ln for k in _KEEP):
            ln = _HINT.sub("", ln)
        lines.append(ln.rstrip())
    lines = _drop_empty_sections(_drop_empty_tables(lines))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def front_matter(text: str) -> dict[str, list[str]]:
    m = _FRONT.match(text or "")
    meta: dict[str, list[str]] = {}
    if not m:
        return meta
    for ln in m.group(1).splitlines():
        ln = ln.split("#", 1)[0]
        if ":" in ln:
            k, v = ln.split(":", 1)
            meta[k.strip().lower()] = [x.strip().lower() for x in v.split(",") if x.strip()]
    return meta


@dataclass
class PromptDoc:
    name: str  # e.g. "skills/clean_room"
    meta: dict[str, list[str]] = field(default_factory=dict)
    body: str = ""


def read_doc(path: Path, root: Path | None = None) -> PromptDoc:
    name = str(path.relative_to(root).with_suffix("")).replace("\\", "/") if root else path.stem
    if not path.exists():
        log.warning("Prompt file missing: %s", path)
        return PromptDoc(name)
    raw = path.read_text(encoding="utf-8")
    return PromptDoc(name, front_matter(raw), clean_prompt(raw))


def read_clean(path: Path) -> str:
    """One prompt file, cleaned ('' if missing or only placeholders)."""
    return read_doc(path).body
