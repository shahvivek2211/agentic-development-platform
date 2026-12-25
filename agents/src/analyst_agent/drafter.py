"""'Draft the plan and tickets' (one LLM call). (Splitting meeting transcripts into asks is inbox-agent's job now.)

feature -> spec, change -> impact note, bug -> bug report. Templates live in prompts/analyst-agent/templates.
The draft is only a proposal: nothing is created until a human approves it.
"""

from __future__ import annotations

import json
import logging
import re

from analyst_agent.attachments import prompt_section as attachments_section
from analyst_agent.models import PlanDraft, Request, TicketDraft
from analyst_agent.prompts import AnaPrompts, parse_json_object, untrusted
from analyst_agent.workitems import LINK_RELS, PARENT_KINDS, epic_code
from inbox_agent.llm import LLM

log = logging.getLogger(__name__)

EPIC_PREFIX = re.compile(r"^\[[^\]?]+\]\s")  # PBI titles start with "[EPIC-CODE] "

DOC_TYPE = {"feature": "spec", "change": "impact_note", "bug": "bug_report"}

DRAFT_CONTRACT = """
## Output format (required)
Respond with ONLY a JSON object, no prose, no code fences:
{
  "title": "<plan title: what the work delivers, a few words, e.g. 'PDF form download for each FORM'.
             No label in front: not 'Spec:', 'Impact note:', 'Bug report:', 'Plan:' or 'Spec & tickets:'>",
  "document_markdown": "<the full {doc_type} in markdown, following the template above; its first line is '# ' + the same title>",
  "tickets": [
    {"title": "<PBI: '[EPIC-CODE] ' + what the user can do or see; never a technical activity (API, component, table)>",
     "kind": "feature|change|bug|story_bug|task",
     "parent_id": "<existing work item to file under: feature/change/bug -> a Feature id from the Features table;
                   story_bug -> its PBI; task -> its PBI or Bug>",
     "context": "<why the change is needed, which roles it affects, what they cannot do today>",
     "expected": "<feature/change: numbered user steps and the business rules; bug: steps, current vs expected behavior
                  as the user sees it, incl. environment. Functional only>",
     "acceptance_criteria": ["<criterion a user can observe>", "...", "A test covers <the user scenarios>"],
     "out_of_scope": "<what users must not notice changing>",
     "verify": ["<step a tester follows in Product and what they should see>", "..."],
     "tags": []}
  ],
  "review_flags": ["<anything the human reviewer must check or decide>"]
}
"""

# Added to the contract only when analyst-agent found existing tickets this work builds on.
EXISTING_CONTRACT = """
## Existing tickets (see the section above)
Add to each ticket, when it builds on, depends on or follows one of the existing tickets above:
  "related": [{"id": "<id from the Existing tickets section>", "relation": "related|predecessor|successor",
               "reason": "<one sentence>"}]
relation says what THAT ticket is to this one: predecessor = it must be delivered first, successor = it comes after.
Only ids from that section. A ticket may have none. Write the new tickets as additions: say "builds on #id" in the context,
do not repeat what the existing ticket already asks for, and do not split what it covers into new tickets.
Add at the top level, only when the existing ticket itself should say something new (a new requirement, a changed rule):
  "proposed_edits": [{"id": "<id>", "add_text": "<the text to ADD to its description, never a rewrite>", "reason": "<why>"}]
Both are only proposals: a human ticks each one before anything is linked or changed.
"""

MAX_EXISTING, MAX_EDITS = 6, 3


def load_existing_tickets(provider, findings: dict | None) -> list[dict]:
    """The existing tickets analyst-agent's findings say this work builds on, each read from the work item tool: an id that does not
    exist is dropped, so nothing is ever linked to an invented ticket. [{id, title, type, state, url, description, ..., rel, reason}]"""
    out, seen = [], set()
    for x in (findings or {}).get("related_tickets") or []:
        if isinstance(x, dict):
            raw, rel, why = x.get("id"), x.get("relation"), x.get("reason")
        else:  # older findings: "#123 title"
            m = re.search(r"#?(\d+)", str(x))
            raw, rel, why = (m.group(1) if m else ""), "", ""
        tid = str(raw or "").strip().lstrip("#")
        if not tid.isdigit() or tid in seen:
            continue
        seen.add(tid)
        try:
            w = provider.get(tid)
        except Exception as e:  # noqa: BLE001 - an unreadable ticket is simply not offered
            log.warning("Could not read ticket #%s: %s", tid, e)
            continue
        if w:
            out.append({**w, "rel": rel if rel in LINK_RELS else "related", "reason": " ".join(str(why or "").split())[:300]})
        if len(out) >= MAX_EXISTING:
            break
    return out


def existing_section(existing: list[dict] | None) -> str:
    if not existing:
        return ""
    rows = []
    for e in existing:
        body = " ".join((e.get("description") or "").split())[:1200]
        ac = " ".join((e.get("acceptance_criteria") or "").split())[:600]
        rows.append(f"#{e['id']} [{e.get('state', '')}] {e['title']} ({e.get('type', '')})"
                    + (f"\n  Description: {body}" if body else "") + (f"\n  Acceptance criteria: {ac}" if ac else "")
                    + (f"\n  analyst-agent's note: {e['reason']}" if e.get("reason") else ""))
    return ("## Existing tickets this work builds on (read from Azure DevOps; they may describe features not built in Product yet)\n"
            + untrusted("EXISTING TICKETS", "\n\n".join(rows)))


def _ref(e: dict) -> dict:
    return {"title": e.get("title", ""), "url": e.get("url", ""), "state": e.get("state", ""), "type": e.get("type", "")}


def clean_related(raw, by_id: dict[str, dict]) -> list[dict]:
    """The links a ticket proposes: only ids of the existing tickets analyst-agent was given, each once."""
    out, seen = [], set()
    for x in raw if isinstance(raw, list) else []:
        if not isinstance(x, dict):
            continue
        tid = str(x.get("id") or "").strip().lstrip("#")
        if tid not in by_id or tid in seen:
            continue
        seen.add(tid)
        e = by_id[tid]
        rel = x.get("relation") if x.get("relation") in LINK_RELS else e.get("rel", "related")
        out.append({"id": tid, "rel": rel, "reason": " ".join(str(x.get("reason") or e.get("reason") or "").split())[:300], **_ref(e)})
    return out


def clean_edits(raw, by_id: dict[str, dict]) -> list[dict]:
    """Proposed additions to existing tickets: only for tickets analyst-agent was given, only text to add, at most MAX_EDITS."""
    out, seen = [], set()
    for x in raw if isinstance(raw, list) else []:
        if not isinstance(x, dict):
            continue
        tid = str(x.get("id") or "").strip().lstrip("#")
        text = str(x.get("add_text") or "").strip()[:1500]
        if tid not in by_id or tid in seen or not text:
            continue
        seen.add(tid)
        out.append({"id": tid, "add_text": text, "reason": " ".join(str(x.get("reason") or "").split())[:300], **_ref(by_id[tid])})
    return out[:MAX_EDITS]


# Labels the model sometimes puts in front of a plan title ("Spec & tickets: ...", "Spec: ...").
_TITLE_LABEL = re.compile(
    r"^\s*(?:(?:spec|plan|impact\s+note|bug\s+report)(?:\s*(?:&|and)\s*tickets?)?|tickets?)\s*[:\-\u2013\u2014]\s*",
    re.IGNORECASE,
)
_H1 = re.compile(r"^\s{0,3}#\s+(.*?)\s*#*\s*$")


def clean_plan_title(title: str) -> str:
    """Plan title without document-type labels in front. The document type is stored separately."""
    t = str(title or "").strip()
    while True:
        c = _TITLE_LABEL.sub("", t, count=1).strip()
        if c == t or not c:
            return t
        t = c


def title_heading(document_markdown: str, title: str) -> str:
    """The document starts with '# <title>' (the clean plan title), whatever heading the model wrote."""
    doc = str(document_markdown or "").strip()
    first, _, rest = doc.partition("\n")
    if _H1.match(first):
        doc = rest.lstrip("\n")
    return f"# {title}\n\n{doc}" if doc else f"# {title}"


def _strs(v) -> list[str]:
    if isinstance(v, str):
        return [v] if v.strip() else []
    return [str(x) for x in v or [] if str(x).strip()]


def epics_section(epics: list[dict] | None) -> str:
    if not epics:
        return (
            "# Epics\nThe live Epic list could not be loaded from Azure DevOps. Use the Epic hints in the ticket "
            "conventions if one clearly applies; otherwise use [EPIC?] and add a review flag."
        )
    rows = "\n".join(f"| {e.get('code') or '(no code in title)'} | #{e['id']} {e['title']} |" for e in epics)
    return (
        "# Epics in Azure DevOps (current)\nPick the Epic each PBI belongs to (use the Epic hints in the ticket "
        "conventions to map modules to Epics) and start its title with that code in square brackets. Say in the "
        "ticket's Context which Epic you chose and why. If none fits, use [EPIC?] and add a review flag.\n\n"
        "| Code | Epic |\n|---|---|\n" + rows
    )


MAX_FEATURE_ROWS = 300


def features_section(features: list[dict] | None, epics: list[dict] | None) -> str:
    if not features:
        return (
            "# Features\nThe live Feature list could not be loaded from Azure DevOps (or there are no open Features). "
            "Leave parent_id empty for PBIs and Bugs and add a review flag saying which Feature they belong under."
        )
    codes = {str(e["id"]): e.get("code") or "" for e in epics or []}
    rows = "\n".join(
        f"| {f['id']} | {f['title']} | {codes.get(f.get('parent', ''), '') or '?'} |" for f in features[:MAX_FEATURE_ROWS]
    )
    return (
        "# Features in Azure DevOps (current, open)\nEvery PBI (kind feature or change) and every Bug must be filed under "
        "one of these Features: set its parent_id to the Feature id. Pick the Feature under the Epic you chose for the "
        "title code that best matches the work, and say which Feature you chose in the ticket's Context. If no Feature "
        "fits, leave parent_id empty and add a review flag. Never invent an id.\n\n"
        "| Feature id | Feature | Epic code |\n|---|---|---|\n" + rows
    )


def assign_parents(draft: PlanDraft, features: list[dict] | None, epics: list[dict] | None) -> list[str]:
    """Plain code, after the LLM draft: every PBI and Bug gets a parent Feature that really exists.
    * The Feature the LLM named is kept only if it is in the live list of open Features.
    * Otherwise, when the ticket's Epic code has exactly one open Feature, that Feature is used.
    * Anything else leaves the ticket without a parent and adds a review flag (the reviewer can ask for rework).
    Fills `ticket.parent` ({id, title, url, type}) for the plan review. Returns review flags."""
    flags: list[str] = []
    by_id = {str(f["id"]): f for f in features or []}
    epic_codes = {str(e["id"]): (e.get("code") or "").upper() for e in epics or []}
    by_code: dict[str, list[dict]] = {}
    for f in by_id.values():
        code = epic_codes.get(str(f.get("parent") or ""), "") or epic_code(f.get("title", "")).upper()
        if code:
            by_code.setdefault(code, []).append(f)
    for t in draft.tickets:
        if t.kind not in PARENT_KINDS:
            continue
        t.parent = {}
        named = (t.parent_id or "").strip().lstrip("#")
        code = epic_code(t.title).upper()
        f = by_id.get(named) if named else None
        if named and not f:
            flags.append(f"Ticket '{t.title}': parent #{named} is not an open Feature, so it was removed.")
        if not f and code and len(by_code.get(code, [])) == 1:
            f = by_code[code][0]
        if not f:
            t.parent_id = ""
            if not features:
                flags.append(f"Ticket '{t.title}' has no parent Feature: the Feature list could not be loaded. "
                             "It will be created without a parent unless you ask for rework.")
            else:
                flags.append(f"Ticket '{t.title}' has no parent Feature. It will be created without a parent unless "
                             "you ask for rework and name the Feature.")
            continue
        t.parent_id = str(f["id"])
        t.parent = {"id": str(f["id"]), "title": f.get("title", ""), "url": f.get("url", ""), "type": "Feature"}
        f_code = epic_codes.get(str(f.get("parent") or ""), "")
        if code and f_code and code not in ("EPIC?", "EPIC-CODE") and f_code != code:
            flags.append(f"Ticket '{t.title}' is under Feature #{f['id']} of Epic [{f_code}], not [{code}]. Check the Epic or the Feature.")
    return flags


# Words that mean a ticket describes how to build something instead of what the user does and sees (coding-agent's job).
_TECH = re.compile(
    r"\b(?:APIs?|endpoints?|REST(?:ful)?|GraphQL|payloads?|JSON|SQL|schemas?|stored procedures?|"
    r"(?:database|DB|schema) (?:tables?|columns?|indexes|migrations?)|"
    r"(?:UI|web|React|front-?end) components?|React|Next\.js|FastAPI|Python|TypeScript|"
    r"back-?end|front-?end|controllers?|refactor(?:ing)?|unit tests?|pytest)\b"
    r"|\b[\w/.-]+\.(?:py|tsx?|jsx?|cs|sql)\b|(?<!\w)/api/\S+",
    re.IGNORECASE,
)


def technical_terms(t: TicketDraft) -> list[str]:
    """Technical words in a ticket's title and text (functional focus: how-to-build belongs to coding-agent, not analyst-agent)."""
    text = " ".join([t.title, t.context, t.expected, t.out_of_scope, *t.acceptance_criteria])
    seen: dict[str, str] = {}
    for m in _TECH.finditer(text):
        seen.setdefault(m.group(0).lower(), m.group(0))
    return list(seen.values())[:6]


def check_draft(draft: PlanDraft, used_reference: bool) -> list[str]:
    """Plain-code checks added to review_flags (they never block; the human decides)."""
    flags = []
    if not draft.tickets:
        flags.append("No tickets were proposed.")
    for t in draft.tickets:
        if t.kind == "story_bug" and not t.parent_id:
            flags.append(f"Story Bug '{t.title}' has no parent PBI id.")
        if not t.acceptance_criteria:
            flags.append(f"Ticket '{t.title}' has no acceptance criteria.")
        elif not any("test" in c.lower() for c in t.acceptance_criteria):
            flags.append(f"Ticket '{t.title}' has no 'A test covers …' criterion.")
        missing = [n for n, v in (("Context", t.context), ("Expected", t.expected), ("Out of scope", t.out_of_scope),
                                  ("Verify", t.verify)) if not v]
        if missing and t.kind != "task":
            flags.append(f"Ticket '{t.title}' is missing template section(s): {', '.join(missing)}.")
        tech = technical_terms(t)
        if tech:
            flags.append(f"Ticket '{t.title}' reads technical (mentions {', '.join(tech)}). analyst-agent writes what users do and see; "
                         "coding-agent decides how it is built. Ask for rework unless the term is part of what the user sees.")
        if t.title.startswith("[EPIC?]"):
            flags.append(f"PBI '{t.title}' needs its Epic code.")
        elif t.kind in ("feature", "change") and not EPIC_PREFIX.match(t.title):
            flags.append(f"PBI '{t.title}' does not start with an [EPIC-CODE] prefix.")
    blob = draft.document_markdown + json.dumps([t.__dict__ for t in draft.tickets])  # inline `code` is fine; fences are not
    if "```" in blob:
        flags.append("Contains code blocks. Clean-room rule: describe behaviour only, no code.")
    if used_reference:
        flags.append("Reference app code was consulted. Check nothing (code, names, text) was copied.")
    return flags


class PlanDrafter:
    def __init__(self, llm: LLM, prompts: AnaPrompts):
        self.llm, self.prompts = llm, prompts
        self.used: list[str] = []  # prompt files sent with the last draft

    def draft(self, r: Request, used_reference: bool = False, epics: list[dict] | None = None,
              features: list[dict] | None = None, assumptions: list[str] | None = None,
              existing: list[dict] | None = None) -> PlanDraft:
        doc_type = DOC_TYPE[r.request_type]
        guidance, self.used = self.prompts.for_request("draft", r, json.dumps(r.findings))
        system = "\n\n---\n\n".join(
            [
                guidance,
                f"# Template: {doc_type}\n\n{self.prompts.templates[doc_type]}",
                self.prompts.ticket_conventions,
                epics_section(epics),
                features_section(features, epics),
                existing_section(existing),
                DRAFT_CONTRACT.replace("{doc_type}", doc_type.replace("_", " ")) + (EXISTING_CONTRACT if existing else ""),
            ]
        )
        by_id = {str(e["id"]): e for e in existing or []}
        user = (
            f"Write the {doc_type.replace('_', ' ')} and tickets for request {r.id} ({r.request_type}).\n"
            f"Requester: {r.requester or 'unknown'} · source: {r.source} · revision: {r.revision + 1}\n"
            f"Title: {r.title}\n\n{untrusted('REQUEST', r.text)}\n\n"
            + (f"{attachments_section(r.extra)}\n\n" if r.extra.get("attachments") else "")
            + f"Findings from the planning loop:\n{untrusted('FINDINGS', json.dumps(r.findings, indent=1))}\n"
            + (f"\nTesting agent result:\n{untrusted('REPRO RESULT', json.dumps(r.repro, indent=1))}\n" if r.repro else "")
            + ("\nAssumptions to build on (the reviewer checks them; state them in the document where they matter):\n"
               + "\n".join(f"- {a}" for a in assumptions) + "\n" if assumptions else "")
            + (
                "\nReviewer comments to address:\n" + "\n".join(f"- {c['text']}" for c in r.comments if c["revision"] == r.revision)
                if r.comments
                else ""
            )
        )
        data = parse_json_object(self.llm.complete(system, user))
        if not data or not data.get("document_markdown"):
            raise ValueError("LLM did not return a usable plan draft")
        tickets = []
        for t in data.get("tickets") or []:
            if not isinstance(t, dict) or not t.get("title"):
                continue
            kind = t.get("kind") if t.get("kind") in ("feature", "change", "bug", "story_bug", "task") else r.request_type
            tickets.append(
                TicketDraft(
                    title=str(t["title"])[:255],
                    kind=kind,
                    description=str(t.get("description", "")),
                    acceptance_criteria=_strs(t.get("acceptance_criteria")),
                    tags=_strs(t.get("tags")),
                    parent_id=str(t.get("parent_id") or "").lstrip("#"),
                    context=str(t.get("context") or ""),
                    expected=str(t.get("expected") or ""),
                    out_of_scope=str(t.get("out_of_scope") or ""),
                    verify=_strs(t.get("verify")),
                    related=clean_related(t.get("related"), by_id),
                )
            )
        title = clean_plan_title(str(data.get("title") or "")) or clean_plan_title(r.title) or r.title
        draft = PlanDraft(
            document_type=doc_type,
            title=title,
            document_markdown=title_heading(str(data["document_markdown"]), title),
            tickets=tickets,
            review_flags=[str(f) for f in data.get("review_flags") or []],
            assumptions=list(assumptions or []),
            proposed_edits=clean_edits(data.get("proposed_edits"), by_id),
        )
        if tickets and by_id and not any(t.related for t in tickets):
            # analyst-agent found these tickets while researching but the draft did not link them: offer them on the first ticket.
            tickets[0].related = clean_related([{"id": i} for i in by_id], by_id)
        for e in by_id.values():
            if e.get("state") in ("Removed", "Closed", "Done") and any(r_["id"] == str(e["id"]) for t in tickets for r_ in t.related):
                draft.review_flags.append(f"Ticket #{e['id']} is {e['state']}: check that linking to it still makes sense.")
        draft.review_flags += assign_parents(draft, features, epics)
        draft.review_flags += check_draft(draft, used_reference)
        return draft
