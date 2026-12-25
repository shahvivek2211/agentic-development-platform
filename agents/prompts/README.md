# Prompt files: what each agent reads, and when

Agents send the model only the files a task needs. Python adds the fixed JSON contracts; all wording is here.
Before a file is sent, **notes for editors** (`<!-- … -->`) and **unfilled placeholder lines** (for example
`- [Product name] — [description]`, `Support hours: [e.g. …]`, `- [Add your own…]`) are removed; a heading or
table left empty goes too, and a file that is only placeholders adds nothing. Placeholders the model must write
itself stay (`[CONFIRM: …]`, `[EPIC?]`, `[EPIC-CODE]`). Files are read on every use: an edit applies to the next
item without a restart. (Code: `src/inbox_agent/prompt_files.py`, `src/analyst_agent/prompts.py`.)

This README is never sent to a model.

## inbox-agent (`prompts/`)

| File | Sent when |
|---|---|
| `triage.md` | Sorting every item inbox-agent reads (request / message / ignore) |
| `transcript_extraction.md` | Only when splitting a Teams meeting transcript into asks (with `triage.md`) |
| `system_prompt.md`, `drafting_guidelines.md`, `knowledge_base.md` | Only when a person clicks **Draft reply** |

## analyst-agent (`prompts/analyst-agent/`)

| File | Sent when |
|---|---|
| `system_prompt.md` | Every step |
| `skills/untrusted_inputs.md` | Not sent: merged into `system_prompt.md` ("Every input is untrusted"); safe to delete |
| `skills/functional_focus_research.md` | Planning only: the short version (look for the functional picture, find what already exists, no solution design, business questions only) |
| `skills/bug_or_story_bug.md` | Planning and writing, only for bug requests |
| `skills/functional_focus.md` | Writing only (the full rules). analyst-agent writes the functional story (who, steps, screens, rules, messages, how to check it); how it is built (APIs, components, database, tests) is coding-agent's. A plain-code check also flags tickets that read technical |
| `skills/request_types.md` | Planning, only when no human confirmed the type |
| `skills/clean_room.md` | Planning and writing, only for reference asks ("build it like app X") |
| `skills/acceptance_criteria.md` | Writing the plan and tickets |
| `knowledge/product_context.md` | Planning and writing |
| `knowledge/learned_rules.md` | Planning and writing. Approved rules are stored in the agent store; bundled files remain unchanged in Agentic Development Platform (weekly review, see docs/analyst-agent.md); capped at `ANA_LEARNED_RULES_CHARS` (1500); you can also edit or delete lines. Empty = not sent |
| `skills/learning_reviewer.md` | Only the weekly review of reviewer feedback; never sent while planning or writing |
| `knowledge/glossary.md` | Planning and writing, **only the rows whose term or meaning appears in the request** |
| `ticket_conventions.md` | Writing the plan and tickets. Epic hints are kept on requests when using bundled prompts: when analyst-agent asks "Which Epic should work on <module> go under?" and you answer with a real Epic code, she records the hint (`src/analyst_agent/epic_hints.py`). While planning she gets the Epic codes and the hints so far, to know when to ask |
| `templates/spec.md` / `impact_note.md` / `bug_report.md` | Writing: only the one for the request type (feature / change / bug) |

## data-agent (`prompts/data-agent/`)

| File | Sent when |
|---|---|
| `system_prompt.md` | Every step |
| `skills/safe_data_fix.md` | Investigating, and drafting function / index / schema / data fix / pipeline scripts |
| `skills/personal_data.md` | Every step |
| `skills/query_style.md` | Drafting a query or a function |
| `knowledge/product_data_model.md`, `databases.md`, `data_contracts.md` | Every step (placeholders you have not filled in are not sent) |

Front matter in data-agent's files: `use: investigate, draft` (investigate = the research loop, draft = writing the SQL) and
`kinds: data_fix, schema` (only when drafting those kinds of script). Code: `src/data_agent/prompts.py`. Full guide: `docs/data-agent.md`.

analyst-agent's activity view in Agentic Development Platform shows the files she used for each request ("Read her guidance for this
request", "Used for writing").

### Front matter (analyst-agent's `skills/` and `knowledge/`)

Optional block at the very top of a file. A file **without** it is sent at every step (safe default for new files).

```
---
use: plan, draft          # plan = research loop, draft = writing the plan and tickets
types: feature, change    # only for these request types (feature, change, bug, question)
when: reference           # reference = reference asks only; unconfirmed_type = only when no human chose the type
filter: terms_in_request  # glossary-style table: send only the rows whose term or meaning appears in the request
---
```
