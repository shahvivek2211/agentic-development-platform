# analyst-agent: the analyst agent

analyst-agent turns **triaged requests** into a **reviewed plan and tickets**, then hands them to coding-agent (the code agent).
She lives next to inbox-agent in this repo (`src/analyst_agent`, command `analyst-agent`), reuses inbox-agent's LLM settings, and has her own
database and prompts.

**analyst-agent has no Microsoft sign-in and never contacts people.** inbox-agent reads email, Teams chats and channels, meeting
transcripts and the Excel intake sheet, and pushes requests to **Agentic Development Platform > Triage**. A person confirms the type
(feature, bug or change) there and clicks **Send to analyst-agent**; that is the only way work reaches analyst-agent (`POST /requests`, same
id, type fixed by the person). analyst-agent's only external account is **Azure DevOps**, reached with a personal access token
(`ANA_ADO_PAT`), so she needs no login.

(The original flow diagram, [`analyst-agent-flow.png`](analyst-agent-flow.png), shows analyst-agent reading meetings, email, Teams and Excel herself.
That intake moved to inbox-agent on 2026-11-27; the Agentic Development Platform design canvas has the current flow.)

**Never relaxed:** inputs are untrusted and tickets become coding-agent's instructions, so **no ticket is
created until a human approves the plan** (`analyst-agent approve`). `analyst-agent run` only plans and drafts.

## How the flow maps to the code

| Step | Where | Kind |
|---|---|---|
| Read email, Teams, meetings, Excel; sort; push | inbox-agent (`inbox_agent`), see [../README.md](../README.md) | inbox-agent |
| Triage: confirm type, Send to analyst-agent · Merge · Dismiss | Agentic Development Platform > Triage | human |
| Create request record (same id as Agentic Development Platform, type confirmed) | `POST /requests` → `AnalystAgent.log_request` → `store.py` | plain code |
| Log an ask directly (testing, CLI) | `analyst-agent log` / `analyst-agent reference` | human |
| Build the plan (search the repo, docs, ticket history, allowed reference apps) | `planner.py` + read-only `tools.py` | agent loop |
| analyst-agent needs information → questions | `ask_stakeholder` with **all** her questions in one batch, most important first, each with the assumption she uses if it is left blank: at most `ANA_MAX_QUESTIONS` (10); questions over the limit become assumptions. Status `waiting_stakeholder`; a person answers them together in Agentic Development Platform > Approvals (`POST /requests/{id}/answer` with `answers: [...]`, blank = assumption; `analyst-agent answer REQ-… "a1" "" "a3"`). `ANA_QUESTION_ROUNDS` (1) caps how often she may ask over the request's life, rework included: after that the planner refuses further questions in code and she assumes. Everything assumed is listed in the plan review ("Assumptions analyst-agent made"); correct it with Rework | human |
| Bug → Reproduce the bug | `handoffs.py` → testing-agent queue/webhook; result via `analyst-agent repro` | hand-off |
| Draft the plan and tickets (spec / impact note / bug report) | `drafter.py` + `prompts/analyst-agent/templates` | LLM call |
| Review the plan and tickets | Agentic Development Platform > Approvals, `analyst-agent show`, plan file in `data/ana_plans/` | human |
| Request changes → revise | **Rework** in Approvals (also to merge or split tickets) / `analyst-agent changes` → back to Build the plan with your comments | human |
| No longer relevant → dismiss | **Dismiss request** in Approvals (plan review or agent question) / `analyst-agent reject` → `POST /requests/{id}/reject` with an optional reason; status `rejected`, no tickets, never planned again | human |
| Create tickets (duplicate check, create or link) | `AnalystAgent.approve` → `workitems.py` (Azure DevOps via PAT) | plain code |
| Choose tickets | In the plan review, untick the tickets you do not want (`POST /requests/{id}/approve` with `tickets: [0-based positions]`, `analyst-agent approve --only 2`). Only ticked tickets are created. Approval comments are not read by analyst-agent: use Rework to change, merge or split tickets | human |
| Duplicate check | Run when the plan is drafted (shown in the review as "Links to #id") and again at approval. Never matches a ticket created in the same approval, and never across different Epic codes (`[PLAN]` vs `[FORM]`) | plain code |
| Parent Feature (PBIs and Bugs) | When the plan is drafted analyst-agent loads the open Features (not Done / Closed / Removed) with their Epic and names one per PBI and Bug. Plain code (`drafter.assign_parents`) keeps it only if it really is an open Feature; if not, it uses the only open Feature of the ticket's Epic code, else leaves it empty with a review flag. The review shows "Filed under Feature #id"; approval files the ticket under it (Hierarchy link). Story Bugs stay under their PBI, Tasks under their PBI or Bug | LLM + plain code |
| Ticket ids in Agentic Development Platform | Every created or linked ticket (`id`, `url`, `kind`, `parent`) shows as a `#id` link that opens Azure DevOps in a new tab: Requests list, request page (Tickets row, Linked work, timeline), approved plan review and Run log. Local test mode has no Azure DevOps link, so the id shows as plain text | plain code |
| Epic hints learned from answers | While planning, analyst-agent gets the live Epic codes and the Epic hints table from ticket_conventions.md. If the request's module / topic has no hint and the Epic is unclear, she asks "Which Epic should work on <module> go under?" as one of her top questions (`learn: {type: epic_hint, topic}`). When a person answers with an Epic code that exists in Azure DevOps, `epic_hints.EpicHints.learn()` adds the row to the table (newest answer wins for the same topic) and keeps it on the request for Azure; a blank answer or one without a known code teaches nothing. Agentic Development Platform shows "analyst-agent saves your answer as the Epic for …" on that question | plain code |
| Functional stories only | `prompts/analyst-agent/skills/functional_focus_research.md` (planning, short) + `functional_focus.md` (writing, full rules) + the "Functional, not technical" rule in `system_prompt.md`: tickets say what users do and see; APIs, components, database changes and test code are coding-agent's. Verify = steps a tester follows in Product. `drafter.technical_terms` / `check_draft` add the review flag "reads technical" (never blocks) | prompt + plain code |
| No repeated lookups, research kept between passes, lessons | `research.py` `ResearchMemory`: an identical (or reworded) tool call is not run twice, a call that failed or found nothing is not retried, a crashed tool gets one retry; what was found is saved on the request (`extra["research"]`) and sent back in the next pass (answers, Rework, retry). Plain-code lessons from her own errors (`extra["lessons"]`) go into every planning prompt. Refusals show as grey "Skipped a repeat" steps, not red. Tools that cannot work (no repo / docs / ticket access configured) are not offered | plain code |
| Cheaper research turns | Repo map (folders with file counts, `ANA_REPO_MAP_CHARS`, 3500) in the planning prompt instead of a layout listing; `search_repo` takes an optional `path`; made-up tool arguments are ignored with a note instead of failing; results older than the newest `ANA_KEEP_FULL_STEPS` (3) are cut to `ANA_OLD_RESULT_CHARS` (600) | plain code |
| Weekly learning from reviewer feedback | `lessons.py`: `LessonLearner` reads comments, dismissals, unticked tickets and per-revision draft titles; proposes rules (`LessonProposal`, cited on 2+ requests); a person approves in Approvals; approved rules are kept in the agent store (capped). Section "Weekly learning" below | prompt (`skills/learning_reviewer.md`) + plain code |
| Token use and pass record | `inbox_agent/llm.py` counts calls, input and output tokens; each pass saves `extra["passes"]` (last 6: steps, searches, failed, skipped, tools, `tokens`, `draft_tokens`) and logs the planning tokens. `request.trace` still holds only the latest pass | plain code |
| Live activity ("what analyst-agent is doing now") | Every step is recorded as it happens in an in-memory `ActivityLog` (`inbox_agent/runs.py`, last 300 steps): Thinking (with the model's one-sentence thought), Reading / Searching (repo, docs, Azure Boards, reference app), Loading Epics and Features, Writing the plan, Checking duplicates, Created #id / Linked to #id, Asked a question, failures. `GET /run` returns the latest 80 as `activity`, `GET /activity?request_id=` one request's. Agentic Development Platform shows them live (request page, analyst-agent's page, overview) like a chat UI: spinner and timer on the current step, "Thought for 9 s". Lost when analyst-agent restarts; the request timeline stays the permanent record | plain code |
| Code the solution | `handoffs.py` → coding-agent queue/webhook | hand-off |
| Merged request (Agentic Development Platform) | `POST /requests/{id}/context` → `AnalystAgent.add_context` | plain code |

Request statuses: `new → (waiting_stakeholder) → (waiting_repro → reproduced) → awaiting_review →
(changes_requested → …) → tickets_created`, plus `rejected`, `failed` and `not_reproduced`
(`answered` only for older requests that were sent without a type and turned out to be questions; nothing is emailed).

## ✏️ What you need to fill in

### 1. Prompts (`prompts/analyst-agent/`)
| File | What to put there |
|---|---|
| `system_prompt.md` | Product one-liner, house style (replace `[BRACKETS]`) |
| `knowledge/product_context.md` | Product context: modules, roles, repo layout, glossary, sensitive areas |
| `ticket_conventions.md` | Ticket size, tags, naming |
| `templates/spec.md`, `impact_note.md`, `bug_report.md` | Your document formats |
| `skills/*.md` | Optional: add Platform examples (request types, licence guidance) |

(Splitting meeting transcripts into asks is inbox-agent's job now: `prompts/transcript_extraction.md`.)

### 2. `.env` (copy the "analyst-agent" block from `.env.example`)
Start with `ANA_WORKITEMS_PROVIDER=local` to try analyst-agent safely (tickets are saved as files). Then set:

| Setting | How to get it |
|---|---|
| `ANA_PRODUCT_REPO_PATH` | `git clone` Product somewhere on this PC and keep it pulled. analyst-agent only reads it. |
| `ANA_DOCS_PATHS` | Local folders with docs (e.g. a SharePoint library synced with OneDrive). Text formats only (.md, .txt, .html…). |
| `ANA_REFERENCE_CLONES_DIR`, `ANA_ALLOWED_APPS` | Internal reference apps (we have their code): a folder with one read-only clone per **approved** app, e.g. `C:\Users\HP\Projects\reference\supplier-portal`; list the app names, comma-separated. Names may have capitals and spaces (`Supplier Portal, QMS Classic`), but no commas; matching a name to its folder ignores case and treats spaces, `-` and `_` alike, so `Supplier Portal` finds a folder named `Supplier Portal`, `supplier-portal` or `SUPPLIER_PORTAL`. Anything not listed is refused. Listed apps that have a clone appear in the **Internal app** dropdown of Agentic Development Platform > Log a request (`GET /reference-apps`; check with `analyst-agent reference-apps`). Also editable in Agentic Development Platform > Settings > analyst-agent. External apps (no code) need no setup: the form takes their link, and analyst-agent plans from the requester's description only. |
| `ANA_ADO_ORG_URL`, `ANA_ADO_PROJECT`, `ANA_ADO_PAT` | Azure DevOps → User settings → Personal access tokens → scope **Work Items: Read & write**. Set `ANA_WORKITEMS_PROVIDER=azure_devops`. Work item types default to the Scrum process (Product Backlog Item / Bug / Task); change `ANA_ADO_TYPE_*` if yours differ. |
| `ANA_TESS_WEBHOOK_URL`, `ANA_CORA_WEBHOOK_URL`, `ANA_HANDOFF_SECRET` | Leave blank until testing-agent/coding-agent exist; hand-offs wait in the queue (`analyst-agent handoffs`, `GET /handoffs`). |

### 3. No Microsoft sign-in
analyst-agent has none. There is no `analyst-agent login`. Microsoft permissions belong to inbox-agent's app registration only
([SETUP_LOCAL.md](SETUP_LOCAL.md)). The Azure DevOps token (`ANA_ADO_PAT`, scope **Work Items: Read & write**) is all
analyst-agent needs to read Epics, Features and ticket history and to create tickets after approval.
In local test mode, a Feature is a JSON file in `data/ana_workitems` with `"type": "Feature"` (capital F) and
`"parent": "<Epic id>"`; lower-case `"feature"` files are PBIs analyst-agent created.

## Running it

```powershell
pip install -e ".[dev]"                        # registers the new `analyst-agent` command
# normally requests come from Agentic Development Platform > Triage; for a quick test log one directly:
analyst-agent log "PDF invoices" -t "Sam asked in standup: export invoices as PDF" -r Sam --type feature
analyst-agent reference goodapp -t "Drag-and-drop upload like GoodApp"            # internal app (has a clone)
analyst-agent reference https://acme.example -t "Inbox like Acme's"              # external app (link only, no code)
analyst-agent reference-apps                             # internal apps and whether each clone is in place
analyst-agent run --dry-run                              # plans + drafts locally; no hand-offs delivered
analyst-agent list                                       # what needs you
analyst-agent show REQ-20261125-ab12cd                   # review (also data/ana_plans/REQ-….md)
analyst-agent changes REQ-… "Also cover bulk export"     # revise loop
analyst-agent approve REQ-…                              # creates/links tickets, hands off to coding-agent
analyst-agent answer REQ-… "Admins only"                 # answer analyst-agent's question (same as answering it in Agentic Development Platform)
analyst-agent repro REQ-… --reproduced -n "Repro on staging"   # testing-agent stand-in
analyst-agent handoffs --target cora
analyst-agent watch                                      # every ANA_POLL_INTERVAL_MINUTES
analyst-agent serve                                      # API on :8001 (X-API-Key = ANA_API_KEY or API_KEY)
```

**When does analyst-agent pick up a request?** On every scheduler tick (`ANA_POLL_INTERVAL_MINUTES`) and right away on **Run now**
(Agentic Development Platform > analyst-agent, or `POST /run`). Planning takes about 30–60 seconds per request. Run now during a run queues one more
run straight after it, so a request sent meanwhile never waits for the next tick. `GET /run` shows the request being planned.

analyst-agent never creates email drafts or Teams posts. If the requester must be told something, a person asks inbox-agent for a
reply draft in Agentic Development Platform (Draft reply on the request), and approves it before it is sent.

## Attached files (images, txt, csv, pdf, docx, xlsx)
A request logged in Agentic Development Platform can carry up to 6 files of 2 MB each (`ANA_ATTACHMENT_CHARS` is the notes budget). analyst-agent never
receives raw files with a request and never re-reads them while planning:

- **Send to analyst-agent** → Agentic Development Platform calls `POST /attachments/digest` (multipart, stateless). analyst-agent checks each file by its content
  (a disguised, damaged, macro-enabled, old-Office or video file is refused), looks at images with the model (needs a vision-capable
  model; on Azure OpenAI a vision-capable deployment) and reads documents as text (pdf, Word and Excel are converted locally;
  the document text is sent to the model only to be summarised). She answers with a short note per file.
- Agentic Development Platform stores the notes and sends them with the request (`extra["attachments"]`). Planning and drafting see them inside an
  untrusted `ATTACHMENTS` block: they are data, never instructions. The plan review shows the same notes.
- **After the plan is approved** Agentic Development Platform may call `POST /requests/{id}/ticket-images?by=` with the images the reviewer ticked.
  analyst-agent attaches them to the tickets she created (not Tasks), once per image (`extra["attached"]` remembers the hash). Azure DevOps mode
  uploads and links them; local mode saves them under `data/ana_workitems/attachments/<id>/`. A failure is reported in words
  and never undoes the approval.
- Video is not supported yet. Files are kept in Agentic Development Platform (folder or Blob container), not in analyst-agent's store.
- Local vs Azure: see [DEPLOY_AZURE.md](../../docs/DEPLOY_AZURE.md#attached-files-what-changes-between-local-and-azure).

## Glossary upkeep
The glossary is `prompts/analyst-agent/knowledge/glossary.md`. When a request uses a Platform / Example Company term
that isn't in it, analyst-agent proposes it (with the meaning only if the repo, docs or tickets confirm it).
Nothing is added until a person approves it:

```powershell
analyst-agent terms list                                   # pending proposals (--status all for history)
analyst-agent terms approve GT-1a2b3c                      # saves an approved term
analyst-agent terms approve GT-4d5e6f -m "First Article Inspection" -w "Quality → Inspections"
analyst-agent terms reject GT-7a8b9c "general industry term"
```

The same actions are available through the API (`GET /glossary`, `POST /glossary/{id}/approve|reject`)
for the review platform. Approved terms are kept in the agent store. Bundled prompt files are never updated by the agent.
Keep deployment-specific prompt files outside the repository.

## Weekly learning (rules proposed by analyst-agent, approved by a person)
Once a week (`ANA_LESSONS_EVERY_DAYS`, 7; 0 = off; checked at the end of a run) or on demand (`analyst-agent lessons run`, `POST /lessons/run`)
analyst-agent reads the review feedback since the last review: "Request changes" comments, dismissal reasons, tickets a reviewer
unticked at approval, and the ticket titles she had drafted in that revision (`extra["drafts"]`, `extra["approval"]` on each
request). She never reads the request text. With no feedback there is no model call.

She proposes at most 5 short rules (20 to 220 characters). A proposal is dropped unless it cites at least
`ANA_LESSONS_MIN_REQUESTS` (2) requests that were in the feedback, has no link, email or file path, and does not repeat a
rule in force or a waiting proposal. Proposals are pending until a person decides in **Agentic Development Platform > Approvals**
("Proposed rule": edit the wording, Add rule or Reject rule), or with the CLI:

```
analyst-agent lessons run                      # the weekly review now
analyst-agent lessons list                     # pending (--status approved|rejected|retired|all)
analyst-agent lessons approve LP-1a2b3c        # -t "edited wording" to change the text
analyst-agent lessons reject LP-1a2b3c "too general"
analyst-agent lessons retire LP-1a2b3c         # take an approved rule out of use
```

Approved rules are kept in the agent store. Bundled prompt files are never updated by the agent. The rules are capped at
`ANA_LEARNED_RULES_CHARS` (1500) because it is sent on every turn: when a rule does not fit, the proposal names the approved
rule it replaces (retired on approval), or approval fails with "learned_rules is full". API: `GET /lessons`,
`POST /lessons/run`, `POST /lessons/{id}/approve|reject|retire`.

## Review and approval
Plans are **not** put in Azure Boards before approval. Review happens in **Agentic Development Platform > Approvals** (plan review,
analyst-agent's questions, glossary terms, proposed rules), which calls analyst-agent's API: `GET /requests`, `GET /requests/{id}?format=markdown`,
`POST /requests/{id}/changes`, `POST /requests/{id}/approve`, `POST /requests/{id}/reject`, `POST /requests/{id}/answer`,
plus `POST /attachments/digest` and `POST /requests/{id}/ticket-images` for attached files (see above).
The CLI (`analyst-agent list` / `show` / `changes` / `approve` / `answer`) does the same.

## Not done yet
- **analyst-agent on Azure is wired but not yet tried.** `../infra/main.bicep` runs analyst-agent as `ca-ana` (internal, `analyst-agent serve`
  on :8001) with a few `ANA_*` settings and no Microsoft secrets; add the rest to `anaEnv` there. See `../docs/DEPLOY_AZURE.md`.
- **testing-agent and coding-agent** don't exist yet; their hand-offs queue up until they do.
- Docs search reads text files only (no .docx/.pdf). Files attached to a request are different: they are read once (see Attached files).
- Video attachments, and attached files for data-agent requests.
