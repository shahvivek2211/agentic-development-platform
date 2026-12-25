# Notes for AI coding assistants

- Python 3.11+, packages in `src/inbox_agent` (inbox-agent, communications agent), `src/analyst_agent` (analyst-agent, analyst agent) and `src/data_agent` (data-agent, data engineer agent), tests in `tests/` (`pytest -q`), lint with `ruff check src tests`.
- **inbox-agent is the single point of contact.** She is the only code that reads Microsoft 365 (Outlook, Teams channels and chats,
  meeting transcripts, Excel: `sources/graph.py` = ONE sign-in, `sources/outlook.py`, `sources/teams.py`) and HubSpot.
  `run_once()` reads, sorts (`triage.py`: request + type | message | ignore), stores and pushes to Agentic Development Platform
  (`factory.py`, POST /api/intake/items). Unpushed items are retried on the next run.
- Azure DevOps notifications (pull requests, reviews, approvals, work item and pipeline alerts) are always `ignore`:
  `triage.is_azure_devops_notification()` catches ADO senders before the model, and `prompts/triage.md` covers the rest.
- **Hard rules (inbox-agent):** `run_once()` never drafts and never sends. A reply draft is written only by `InboxAgent.draft_reply()`,
  called when a Human clicks Draft reply (POST /items/{id}/draft, or `inbox-agent draft`). No code path may send email except
  `InboxAgent.approve()`. `tests/test_agent.py::test_run_sorts_and_pushes_but_never_drafts_or_sends` guards this.
- Settings come only from `config.Settings` (env / `.env`, plus values saved from Agentic Development Platform; see
  `runtime_config.py`). Always read them through `get_settings()` / `get_ana_settings()`. Never hard-code credentials or mailbox addresses.
- A new setting that people should change at runtime: add it to `IRIS_FIELDS` (inbox_agent/runtime_config.py) or
  `ANA_FIELDS` (analyst_agent/runtime_config.py) with kind `edit`; secrets get kind `secret`, startup values `readonly`.
  Every field needs its tooltip text: `what`, `why`, `how` (and `impact` where it matters); a test checks this.
- Prompt content lives in `prompts/*.md`, not in Python. Agents send only the files a task needs (table in
  `prompts/README.md`): analyst-agent's `skills/` and `knowledge/` files carry front matter (`use`, `types`, `when`, `filter`)
  read by `analyst_agent.prompts.AnaPrompts.for_request()`; a new file without front matter is always sent.
  Editor notes (`<!-- -->`) and unfilled placeholder lines are stripped (`inbox_agent/prompt_files.py`). Files are
  read on every use, so prompt edits need no restart.
- Keep local (SQLite, delegated auth) and Azure (Table Storage, app-only auth) paths both working.
- **analyst-agent hard rule:** no code path may create, edit or link tickets except `AnalystAgent.approve()` (after human
  review). Keep `run_once()` plan/draft-only and the plan-loop tools read-only. The one other write to a ticket is
  `AnalystAgent.attach_images()`: only for a request already in TICKETS_CREATED, only the images a Human ticked at plan approval,
  only on tickets analyst-agent created (never Tasks), once per image. It never creates or edits a ticket's text.
- **Attached files (analyst-agent):** `analyst_agent/attachments.py`. 2 MB and 6 files per request, checked by content (`sniff`), not by name; video,
  old Office files, macros and damaged/zip-bomb files are refused. Files are read ONCE, at Send to analyst-agent (`POST /attachments/digest`),
  into short notes that travel in `extra["attachments"]` and reach prompts only through `prompt_section()` (wrapped as untrusted).
  Never put raw file bytes or full extracted text in a request record (Azure Table rows are ~32k chars) or in later planning turns.
  The LLM Protocol's optional `describe(system, user, images)` is used for images; check `can_see(llm)`.
  `tests/test_analyst_agent.py::test_feature_flow_drafts_but_never_creates_tickets_until_approved` guards this.
- **analyst-agent has no Microsoft sign-in and never contacts people.** Requests reach her only through POST /requests, called by
  Agentic Development Platform after a Human triaged them (same id, `request_type` confirmed by the Human; the plan loop must not change it).
  Her questions set WAITING_STAKEHOLDER and are answered in Agentic Development Platform (POST /requests/{id}/answer); no email draft,
  no Teams post. Azure DevOps is reached with ANA_ADO_PAT only.
- **data-agent (data engineer agent, `src/data_agent`, CLI `data-agent`, API :8002, guide `docs/data-agent.md`)** reads databases with READ-ONLY logins and
  drafts SQL / code for a human to review and a PERSON to run.
  **data-agent hard rule:** data-agent never executes anything that changes a database. Do not add a write, sandbox, staging or change login, an apply
  switch, or any code that runs a drafted script; `connectors.DataLogins` has only `read()` and `Connector` refuses a non-read-only connection.
  `DataAgent.approve()` only hands a reviewed script over and records it. Every query the tools run goes through `sqlsafe.check_read_only`;
  personal columns are masked before rows reach the model; scripts are checked by plain code (`checks.check_script`; only a query is tried,
  on the read-only login) before a human sees them; a script with `errors` cannot be approved. A migration's copy script
  (`migration.render_copy_script`) is generated text that a person runs; data-agent never runs it. `tests/test_data_agent.py::
  test_there_is_no_write_login_anywhere_in_dita` and `test_approving_hands_the_script_over_and_changes_no_database` guard this. data-agent never changes permissions, never TRUNCATEs, never drops a
  database / schema / user / role. Connection strings are secrets (env / Key Vault only; `config.DitaSettings.database()` reads them, nothing returns them).
  She has no Microsoft sign-in and never contacts people. Code bugs she finds are pushed to Agentic Development Platform Triage (`data_agent/factory.py`,
  intake key), never straight to analyst-agent. Her settings: `data_agent.config.DitaSettings` (`DITA_*`, plus `DITA_DB_<NAME>_*` per database).
  Her prompts: `prompts/data-agent/**`. Her non-secret settings are editable in Agentic Development Platform > Settings (`data_agent/runtime_config.py`, `DITA_FIELDS`); the databases and masked-column settings are read-only there (edit in `.env`). A new data-agent setting must be added to `DITA_FIELDS`.
- analyst-agent's settings: `analyst_agent.config.AnaSettings` (extends `Settings`, `ANA_*` env vars). analyst-agent's prompts: `prompts/analyst-agent/**`.
  inbox-agent's prompts: `prompts/system_prompt.md`, `drafting_guidelines.md`, `knowledge_base.md` (drafting) and `prompts/triage.md`,
  `prompts/transcript_extraction.md` (sorting).
