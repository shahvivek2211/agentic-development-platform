# Architecture

| Concern | Local | Azure |
|---|---|---|
| Process | `inbox-agent run` / `watch` / `serve` | Container App running `inbox-agent serve` (1 replica) |
| Scheduling | `watch` loop or Windows Task Scheduler | APScheduler inside the API process |
| Microsoft auth (inbox-agent only) | Delegated, device-code (`inbox-agent login`): ONE sign-in for mail, Teams, meetings, Excel; MSAL cache in `data/` | App-only client credentials, secret in Key Vault |
| HubSpot auth | Private App token in `.env` | Private App token in Key Vault |
| LLM | Anthropic or Azure OpenAI (`LLM_PROVIDER`) | same |
| State | SQLite `data/inbox_agent.db` (read markers, items, drafts) | Azure Table Storage via managed identity |
| Where items go | Agentic Development Platform API `POST /api/intake/items` (`FACTORY_URL`, `FACTORY_INTAKE_API_KEY`) | same, `http://ca-factory-api` |
| Secrets | `.env` (git-ignored) | Key Vault → Container App secret refs |
| Attached files (Agentic Development Platform, for analyst-agent) | folder `agentic_development_platform/api/data/attachments` | private Blob container `attachments` via managed identity, 90-day cleanup (see [DEPLOY_AZURE.md](../../docs/DEPLOY_AZURE.md)) |
| Images in the LLM | any current Claude model | same; Azure OpenAI needs a vision-capable deployment |
| Logs | console | Log Analytics |

## Modules (inbox-agent)

- `config.py` – all settings (env vars / `.env`, plus values saved from Agentic Development Platform), one `Settings` object.
- `sources/graph.py` – Microsoft Graph sign-in shared by every Microsoft source; asks only for the enabled sources' permissions.
- `sources/outlook.py` – Graph: list inbox since lookback, `createReply` draft, send draft, delete draft.
- `sources/teams.py` – Teams channel posts, Teams chats (one conversation item per chat per run), meeting transcripts,
  Excel intake rows. Read-only.
- `sources/hubspot.py` – Conversations API: open threads whose last message is an incoming email;
  internal comment; send reply. CRM contact lookup for context.
- `triage.py` – sorting: `prompts/triage.md` + a JSON contract → request (+ type) | message | ignore; meeting transcripts →
  one request per ask (`prompts/transcript_extraction.md`). Item text is wrapped as untrusted.
- `factory.py` – push to Agentic Development Platform, idempotent on inbox-agent's item id.
- `drafter.py` – reply drafts, only when a person asks: `prompts/system_prompt.md` + `drafting_guidelines.md` +
  `knowledge_base.md` + a fixed JSON output contract; optional reviewer instructions are passed as trusted text.
- `agent.py` – `run_once`: read → dedupe (incl. Outlook/HubSpot copies) → sort → store → push (never drafts or sends).
  `draft_reply` (on request), `approve` / `reject`.
- `store.py` – `processed` (read markers), `items` (what inbox-agent read and pushed), `drafts` (approval queue).
- `api.py` / `cli.py` – the two front doors.

## Extending

- **New source** (e.g. Gmail, Slack): add a class with `fetch(is_seen) -> list[InboundItem]` (emails also need
  draft/send methods) and add it to `InboxAgent.sources`; add its permission to `delegated_scopes` if it uses Graph.
- **New LLM**: add a class with `complete(system, user) -> str` in `llm.py`; add `describe(system, user, images) -> str` if it can look at images (analyst-agent's attached files; `can_see()` checks).

## analyst-agent (analyst agent)

Separate package `src/analyst_agent`, command `analyst-agent`, own SQLite DB / tables (`anaagent*`). No Microsoft sign-in:
requests arrive only from Agentic Development Platform (`POST /requests`), Azure DevOps via PAT.
Reuses `inbox_agent.llm` and `Settings`. Flow, modules and setup: [ANA.md](ANA.md).
