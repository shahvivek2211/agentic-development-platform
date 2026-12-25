# Agents: inbox-agent (communications) + analyst-agent (analyst) + data-agent (data engineer)

> Part of the Agentic Development Platform repo. Run every command below from this `agents/` folder.
> The Agentic Development Platform platform where a person reviews their work lives in [`../agentic_development_platform`](../agentic_development_platform).

- **inbox-agent** is the single point of contact for incoming communication. She reads email (Outlook, HubSpot), Teams
  channels and chats, Teams meeting transcripts and the Excel intake sheet, sorts every item and pushes it to
  **Agentic Development Platform > Triage**. She drafts a reply only when a person asks, and sends only after a person approves.
- **analyst-agent** turns triaged requests into reviewed plans and tickets. She has **no Microsoft sign-in** and never contacts
  people; her only external account is Azure DevOps, through a personal access token. See [docs/analyst-agent.md](docs/analyst-agent.md).

Runs **locally** (your PC, SQLite, one device-code sign-in for inbox-agent) or on **Azure** (Container Apps, Key Vault,
Table Storage) from the same code.

```
 Outlook ──────┐
 HubSpot ──────┤                                    request (feature | bug | change | data)
 Teams chats ──┼─► inbox-agent ─► sort (LLM) ─► push ─────► Agentic Development Platform > Triage ── Send to analyst-agent ──► analyst-agent ─► plan ─► tickets
 Teams channel ┤   (one Microsoft         │          message (email, not product work)   (Human)        (Human approves)
 Meetings ─────┤    sign-in)              │          ignore (newsletters, small talk: not pushed)
 Excel sheet ──┘                          │
                                          └─ Draft reply: only when a Human clicks it ─► Approvals ─► Human approves ─► sent
```

## How it works

1. Every few minutes inbox-agent reads what is new in each source that is turned on.
2. For each item the model (guided by `prompts/triage.md`) suggests: **request** with a type (feature, bug, change or data, where data = database work for data-agent),
   **message** (an email that is not product work), or **ignore**. Meeting transcripts are split into one request per ask
   (`prompts/transcript_extraction.md`). A chat's new messages are read together as one conversation.
3. Requests and messages are pushed to Agentic Development Platform (POST /api/intake/items). If Agentic Development Platform is down, they wait
   in inbox-agent's store and are pushed on the next run. Ignored items are only marked as read.
4. In **Agentic Development Platform > Triage** a person decides with one click: send the request to analyst-agent (confirming or changing the
   type), merge it into another request, dismiss it, or ask inbox-agent to draft a reply.
5. **inbox-agent writes no draft on her own.** A reply is drafted only on that click (Outlook draft / HubSpot internal comment),
   then waits in Approvals. Nothing is ever sent without an explicit approve. See [docs/APPROVAL_WORKFLOW.md](docs/APPROVAL_WORKFLOW.md).

## Quick start (local)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
copy .env.example .env      # then fill in the secrets
inbox-agent login           # inbox-agent's Microsoft sign-in: once (again after turning on a new Teams / meetings / Excel source)
inbox-agent run --dry-run   # see how inbox-agent sorts things; stores and pushes nothing
inbox-agent run             # read, sort and push to Agentic Development Platform
inbox-agent items           # what inbox-agent read and where it went
```

Normally you start everything with `..\scripts\dev.ps1 up` and work in Agentic Development Platform (http://localhost:3000).
Full guide: [docs/SETUP_LOCAL.md](docs/SETUP_LOCAL.md) · Azure: [../docs/DEPLOY_AZURE.md](../docs/DEPLOY_AZURE.md)

## Customising the agents

| File | What it controls |
|------|------------------|
| `prompts/triage.md` | How inbox-agent sorts items: request (and type), message or ignore |
| `prompts/transcript_extraction.md` | How inbox-agent finds asks in meeting transcripts |
| `prompts/system_prompt.md` | Who inbox-agent writes as, tone, sign-offs (used only when you ask for a draft) |
| `prompts/drafting_guidelines.md` | Safety rules for drafts |
| `prompts/knowledge_base.md` | Facts inbox-agent may use in drafts |
| `prompts/analyst-agent/**` | analyst-agent's role, skills, knowledge, ticket conventions, templates |
| `prompts/data-agent/**` | data-agent's role, data-fix playbook, personal-data rules, data model and database notes |
| `.env` | Accounts, credentials, LLM provider |
| Agentic Development Platform > Settings | Everything that is not a secret or a startup value (mailboxes, Teams / meetings / Excel sources, ADO types, model, dry run, ...). Saved in the agent's own store (`config_overrides` table) and wins over `.env`. `GET/PUT /config` on each agent; turn off with `CONFIG_OVERRIDES_ENABLED=false`. |

## Layout

```
src/inbox_agent/          inbox-agent
  agent.py                read -> sort -> store -> push; draft_reply() on request; approve / reject
  triage.py               sorting (request + type | message | ignore) and meeting-transcript asks
  factory.py              push to Agentic Development Platform (POST /api/intake/items)
  drafter.py              reply drafts (only when a person asks)
  llm.py                  Anthropic / Azure OpenAI providers (text, and images for analyst-agent's attached files)
  sources/graph.py        Microsoft Graph: ONE sign-in for every Microsoft source
  sources/outlook.py      Outlook mail (read, create reply draft, send draft)
  sources/teams.py        Teams channels, Teams chats, meeting transcripts, Excel intake sheet
  sources/hubspot.py      HubSpot Conversations + CRM contact lookup
  store.py                SQLite (local) / Azure Table Storage: read markers, items, drafts
  cli.py / api.py         `inbox-agent` command / FastAPI app + background scheduler
src/analyst_agent/        analyst-agent (see docs/analyst-agent.md); attachments.py reads attached images and documents once, into short notes
src/data_agent/           data-agent (see docs/data-agent.md)
prompts/                  ✏️ the agents' instructions (edit these)
docs/                     setup, architecture, approval workflow, analyst-agent
tests/
```

## Commands (inbox-agent)

| Command | Description |
|---------|-------------|
| `inbox-agent login` | Microsoft device-code sign-in (local mode): one sign-in for all of inbox-agent's Microsoft sources |
| `inbox-agent run [--dry-run]` | One pass: read, sort, push |
| `inbox-agent watch` | Run forever every `POLL_INTERVAL_MINUTES` |
| `inbox-agent items [--unpushed]` | What inbox-agent read, how she sorted it, its Agentic Development Platform id |
| `inbox-agent push` | Push items Agentic Development Platform has not received yet |
| `inbox-agent draft <item> [-i "what to say"]` | Draft a reply to an email item (same as Draft reply in Agentic Development Platform) |
| `inbox-agent pending [--all]` / `show <id>` | List / show drafts |
| `inbox-agent approve <id>` | **Send** a draft (asks for confirmation) |
| `inbox-agent reject <id>` | Discard a draft |
| `inbox-agent serve` | HTTP API + scheduler (what runs on Azure) |

## Status / TODO

- [ ] Review `prompts/triage.md` and add Platform examples
- [ ] Add the Teams / meetings / Excel permissions to the app registration ([docs/SETUP_LOCAL.md](docs/SETUP_LOCAL.md)), then `inbox-agent login` again
- [ ] Run with `DRY_RUN=true` for a few days and tune the sorting
- [ ] Deploy to Azure
