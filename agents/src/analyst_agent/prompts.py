"""Loads analyst-agent's prompt files (prompts/analyst-agent/**). All wording lives in the .md files; Python only adds
the fixed JSON output contracts and the untrusted-input wrapper.

analyst-agent does not send every file on every call: each skill / knowledge file says in its front matter at which step
(plan / draft), for which request types and in which case (reference asks, unconfirmed type) it is needed, and
the glossary sends only the terms that appear in the request. Editor notes and unfilled placeholders are removed
(inbox_agent.prompt_files)."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from inbox_agent.prompt_files import PromptDoc, read_doc

log = logging.getLogger(__name__)


def bundled_prompt(path: Path) -> bool:
    """Bundled prompts are source files. Keep learned deployment data in the agent store."""
    root = Path(__file__).resolve().parents[2] / "prompts"
    return path.resolve().is_relative_to(root)

_MARKER = re.compile(r"<<<\s*/?\s*UNTRUSTED[^>]*>>>", re.IGNORECASE)


def untrusted(label: str, text: str, limit: int = 15000) -> str:
    """Wrap source content so the model treats it as data. Strips look-alike markers from the text."""
    clean = _MARKER.sub("[marker removed]", text or "")[:limit]
    return f"<<<UNTRUSTED {label} START>>>\n{clean}\n<<<UNTRUSTED {label} END>>>"


STEPS = ("plan", "draft")
_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|")


def _rows_for_terms(body: str, text: str) -> tuple[str, int, int]:
    """Glossary filter: keep table rows whose term (or its abbreviation) appears in `text`. -> (body, kept, total)."""
    low = f" {(text or '').lower()} "
    out, kept, total = [], 0, 0
    lines = body.splitlines()
    for i, ln in enumerate(lines):
        m = _ROW.match(ln.strip())
        is_row = m and i >= 2 and lines[i - 1].strip().startswith("|") and not set(m.group(1)) <= set("-: ") \
            and not re.fullmatch(r"\s*\|[\s:\-|]+\|\s*", ln)
        if is_row and m.group(1).lower() != "term":
            total += 1
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            words = [m.group(1), *re.findall(r"\(([^)]+)\)", m.group(1)), *(cells[1:2] if len(cells) > 1 else [])]
            if any(re.search(rf"(?<![\w-]){re.escape(w.strip().lower())}(?![\w-])", low) for w in words if w.strip()):
                out.append(ln)
                kept += 1
            continue
        out.append(ln)
    return "\n".join(out), kept, total


class AnaPrompts:
    """analyst-agent's prompt files. `for_request()` picks only the files a request needs at one step (see the front matter
    in each file and inbox_agent.prompt_files); files are read fresh on every call, so edits apply at once."""

    def __init__(self, root: Path, extra_knowledge: str = "", extra_rules: str = ""):
        self.root = root
        self.extra_rules = extra_rules  # approved learned rules that are only in the store (e.g. on Azure)
        self.extra_knowledge = extra_knowledge  # approved glossary terms not in glossary.md (e.g. on Azure)
        self.extra_conventions = ""  # Epic hints learned from answers that are not in ticket_conventions.md yet

    # --- single files (cleaned) ---
    def _doc(self, rel: str) -> PromptDoc:
        return read_doc(self.root / rel, self.root)

    @property
    def system(self) -> str:
        return self._doc("system_prompt.md").body

    @property
    def ticket_conventions(self) -> str:
        body = self._doc("ticket_conventions.md").body
        return f"{body}\n\n{self.extra_conventions}" if self.extra_conventions else body

    @property
    def templates(self) -> dict[str, str]:
        return {k: self._doc(f"templates/{k}.md").body for k in ("spec", "impact_note", "bug_report")}

    def _docs(self, folder: str) -> list[PromptDoc]:
        d = self.root / folder
        return [read_doc(p, self.root) for p in sorted(d.glob("*.md"))] if d.is_dir() else []

    @property
    def skills(self) -> str:
        return "\n\n---\n\n".join(d.body for d in self._docs("skills") if d.body)

    @property
    def knowledge(self) -> str:
        parts = [d.body for d in self._docs("knowledge") if d.body] + [x for x in (self.extra_knowledge, self.extra_rules) if x]
        return "\n\n---\n\n".join(parts)

    def base(self) -> str:
        """Everything (system prompt, all skills, all knowledge). Planning and drafting use for_request() instead."""
        return "\n\n---\n\n".join(p for p in (self.system, self.skills, self.knowledge) if p)

    # --- per request ---
    def wanted(self, doc: PromptDoc, step: str, r) -> bool:
        m = doc.meta
        if m.get("use") and step not in m["use"]:
            return False
        if m.get("types") and (r.request_type or "") not in m["types"]:
            return False
        for cond in m.get("when", []):
            if cond == "reference" and not r.reference_app:
                return False
            if cond == "unconfirmed_type" and r.extra.get("type_confirmed") and r.request_type:
                return False
        return True

    def for_request(self, step: str, r, extra_text: str = "") -> tuple[str, list[str]]:
        """(prompt text, names of the files used) for one request at one step ("plan" or "draft").
        `extra_text` (findings, answers…) also counts when the glossary picks the terms to send."""
        text = " ".join([r.title, r.text, *(c.get("text", "") for c in r.comments),
                         *(f"{q.get('question', '')} {q.get('answer', '')}" for q in r.stakeholder_qa), extra_text])
        parts, used = [self.system], ["system_prompt"]
        for doc in [*self._docs("skills"), *self._docs("knowledge")]:
            if not doc.body or not self.wanted(doc, step, r):
                continue
            body = doc.body
            if "terms_in_request" in doc.meta.get("filter", []):
                body, kept, total = _rows_for_terms(body, text)
                if not kept:
                    body += f"\n\n(None of the {total} known terms appear in this request; the table rows are left out.)"
                used.append(f"{doc.name} ({kept} of {total} terms)")
            else:
                used.append(doc.name)
            parts.append(body)
        if self.extra_rules and step in ("plan", "draft"):
            parts.append(self.extra_rules)
            used.append("learned rules (from the store)")
        if self.extra_knowledge:
            extra, kept, total = _rows_for_terms(self.extra_knowledge, text)
            if kept:
                parts.append(extra)
                used.append(f"approved glossary additions ({kept} of {total} terms)")
        return "\n\n---\n\n".join(p for p in parts if p), used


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
