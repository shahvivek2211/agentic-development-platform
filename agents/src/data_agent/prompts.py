"""Loads data-agent's prompt files (prompts/data-agent/**). All wording lives in the .md files; Python only adds the fixed JSON
output contracts and the untrusted-input wrapper.

data-agent does not send every file on every call. Each skill / knowledge file can say in its front matter when it is needed
(same mechanism as analyst-agent, see inbox_agent.prompt_files):

    ---
    use: investigate, draft      # which step needs it
    kinds: data_fix, schema      # only when the request is about these kinds of script (checked at the draft step)
    ---

A file without front matter is always sent. Editor notes and unfilled placeholders are removed. Files are read on every
use, so a prompt edit applies to the next request without a restart.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from inbox_agent.prompt_files import PromptDoc, read_doc

log = logging.getLogger(__name__)

_MARKER = re.compile(r"<<<\s*/?\s*UNTRUSTED[^>]*>>>", re.IGNORECASE)


def untrusted(label: str, text: str, limit: int = 15000) -> str:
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


class DitaPrompts:
    def __init__(self, root: Path):
        self.root = root

    def _docs(self, folder: str) -> list[PromptDoc]:
        d = self.root / folder
        return [read_doc(p, self.root) for p in sorted(d.glob("*.md"))] if d.is_dir() else []

    @property
    def system(self) -> str:
        return read_doc(self.root / "system_prompt.md", self.root).body

    def for_step(self, step: str, kind: str = "") -> tuple[str, list[str]]:
        """(prompt text, names of the files used) for one step: "investigate" or "draft". `kind` is the script kind
        at the draft step."""
        parts, used = [self.system], ["system_prompt"]
        for doc in [*self._docs("skills"), *self._docs("knowledge")]:
            if not doc.body:
                continue
            m = doc.meta
            if m.get("use") and step not in m["use"]:
                continue
            if m.get("kinds") and kind and kind not in m["kinds"]:
                continue
            parts.append(doc.body)
            used.append(doc.name)
        return "\n\n---\n\n".join(p for p in parts if p), used


def clean_questions(data: dict, max_questions: int) -> tuple[list[dict], list[str]]:
    """(questions to ask, assumptions for the ones over the limit)."""
    raw = data.get("questions")
    if not isinstance(raw, list):
        raw = [{"question": data.get("question", ""), "assumption": data.get("assumption", "")}]
    seen, out = set(), []
    for q in raw:
        if isinstance(q, str):
            q = {"question": q}
        if not isinstance(q, dict):
            continue
        text = " ".join(str(q.get("question") or "").split())[:600]
        if not text or text.lower() in seen:
            continue
        seen.add(text.lower())
        out.append({"question": text, "assumption": " ".join(str(q.get("assumption") or "").split())[:600]})
    keep, over = out[: max(0, max_questions)], out[max(0, max_questions):]
    assumed = [f"{q['assumption']} (not asked: {q['question']})" if q["assumption"]
               else f"Not asked (over the question limit), decided by data-agent: {q['question']}" for q in over]
    return keep, assumed


def qa_text(qa: list[dict]) -> str:
    lines = []
    for i, x in enumerate(qa, 1):
        if x.get("answer"):
            a = x["answer"]
        elif x.get("answered_at") and x.get("assumption"):
            a = f"(not answered: use your assumption: {x['assumption']})"
        elif x.get("answered_at"):
            a = "(not answered)"
        else:
            a = "(no answer yet)"
        lines.append(f"Q{i} (round {x.get('round') or 1}): {x['question']}\nA{i}: {a}")
    return "\n".join(lines)
