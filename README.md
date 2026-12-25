# Agentic Development Platform (Platform)

| Folder | What it is | Start here |
|---|---|---|
| [`agents/`](agents/) | **inbox-agent** is the single point of contact: she reads email (Outlook, HubSpot), Teams chats and channels, meeting transcripts and the Excel intake sheet, sorts each item and pushes it to Agentic Development Platform. She drafts a reply only when you ask and sends only after you approve. **analyst-agent** turns triaged requests into reviewed plans and tickets (no Microsoft sign-in; Azure DevOps via PAT). One Python package (`platform-agents`), **data-agent** turns data asks into reviewed SQL (queries, functions, indexes, schema changes, data fixes): read-only database logins, sandbox dry-run, a human approves before anything changes (see [agents/docs/data-agent.md](agents/docs/data-agent.md)). Commands `inbox-agent`, `analyst-agent` and `data-agent`. | [agents/README.md](agents/README.md) |
| [`agentic_development_platform/`](agentic_development_platform/) | Web app + API that put every agent's work in one place: Triage (first review of everything inbox-agent read), one approval queue, requests, agent pages, KPIs, run log. | [agentic_development_platform/README.md](agentic_development_platform/README.md) |
| [`infra/`](infra/) | Bicep for Azure: all five Container Apps in one environment, plus a private Blob container for request attachments, deployed with `azd up` from this folder. | [docs/DEPLOY_AZURE.md](docs/DEPLOY_AZURE.md) |

```
Outlook · HubSpot · Teams chats/channels · meetings · Excel
        │ (one Microsoft sign-in)
        ▼
     inbox-agent (:8000) ── sorts, then POST /api/intake/items ──► factory API (:8100) ◄── factory web (:3000) ◄── Browser
        ▲                                                     │  Triage: Send to analyst-agent · Merge · Dismiss · Draft reply
        └── draft a reply (only on a Human's click) ◄─────────┤
                                                              └──► analyst-agent (:8001)  plans, questions, tickets on approve (ADO PAT)
```

## Run everything locally (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 setup   # once: venvs, npm install, agents\.env, .env.local with shared keys
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 up      # inbox-agent, analyst-agent, factory API and web, each in its own window
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 status  # which services answer
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 stop
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 demo    # Agentic Development Platform only, demo data
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 check   # no file more than 7 folders deep (see AGENTS.md)
```

Fill in only the secrets in `agents\.env` (LLM key, Microsoft app for inbox-agent, HubSpot token, ADO PAT for analyst-agent).
Then sign inbox-agent in to Microsoft once: `cd agents; .venv\Scripts\inbox-agent login` (one sign-in for mail, Teams, meetings and Excel;
run it again after turning on a new source). analyst-agent needs no sign-in. Keys, URLs and the web
password come from `.env.local` and are handed to every service, so they always match. Everything else (mailboxes,
Teams / meetings / Excel sources, ADO types, model, dry run, ...) is set in **Agentic Development Platform > Settings** and saved in each agent.

Starting each service by hand still works:

```powershell
# 1. Agents (terminal 1 and 2)
cd agents
.venv\Scripts\inbox-agent serve              # inbox-agent  on :8000
.venv\Scripts\analyst-agent serve                      # analyst-agent   on :8001 (second terminal)

# 2. Agentic Development Platform (terminal 3 and 4)
cd agentic_development_platform
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 api   # :8100 (demo mode unless agentic_development_platform\api\.env says live)
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 web   # http://localhost:3000
```

Agentic Development Platform runs on its own in demo mode, without the agents.
