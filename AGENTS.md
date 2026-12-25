# Notes for AI coding assistants

This repo holds two projects that deploy together but share no code. Work inside the right folder and
read its own AGENTS.md / README first.

| Folder | What | Stack | Run tests from that folder |
|---|---|---|---|
| `agents/` | **inbox-agent** (communications agent, `src/inbox_agent`), **analyst-agent** (analyst agent, `src/analyst_agent`) and **data-agent** (data engineer agent, `src/data_agent`) | Python 3.11+ | `pytest -q`, `ruff check src tests` |
| `agentic_development_platform/` | Platform that puts every agent's work in one place (`api` FastAPI, `web` Next.js) | Python + TypeScript | see `agentic_development_platform/README.md` |
| `infra/` | One Bicep for all five Container Apps (inbox-agent, analyst-agent, data-agent, factory API, factory web), used by `azd up` | Bicep | `az bicep build -f infra/main.bicep` |
| `.github/workflows/` | `agents.yml` and `platform.yml`, each runs only when its folder changes | | |
| `docs/` | Repo-wide docs (Azure deployment) | | |

## The flow (decided 2026-11-27)
```
inbox-agent reads Outlook, HubSpot, Teams channels + chats, meeting transcripts, Excel sheet  (the ONLY Microsoft sign-in)
  -> sorts each item: request (+ suggested type feature|bug|change|data; data = for data-agent) | message (email, not product work) | ignore
  -> pushes requests and messages to Agentic Development Platform: POST /api/intake/items (FACTORY_INTAKE_API_KEY)
Agentic Development Platform > Triage (Human, one click): Send to analyst-agent (type) | Send to data-agent (database + kind) | Merge | Dismiss | Draft reply | It's a request
  -> analyst-agent plans (questions wait in Approvals; Human answers there) -> Human approves the plan -> analyst-agent creates tickets (ADO PAT)
Replies: drafted by inbox-agent ONLY when a Human clicks Draft reply; sent ONLY when a Human approves the draft.

data-agent (data engineer, `agents/docs/data-agent.md`): a data ask (from Triage or logged by a person) -> she investigates with READ-ONLY database logins
  -> findings only | code bug (pushed to Triage, a Human sends it to analyst-agent) | SQL script (or code; a migration also gets a copy script) -> Human review
  -> approval only HANDS THE SCRIPT OVER: a person runs it. **data-agent never executes anything that changes a database**: she has no write,
  sandbox or staging login at all (read-only by construction, `connectors.py`). Agentic Development Platform shows her scripts in Approvals (SQL, rollback, checks; a script with errors cannot be approved).
```

## Rules that cross folders
- **Keep every file at most 7 folders below the repo root** (keep paths accessible to repository tools).
  Deepest today: `agentic_development_platform/web/app/(app)/<screen>/[id]/page.tsx` (6). Don't add `apps/` or `src/` levels back,
  and nest new routes at most one level below `[id]`. Plan new folders against this limit before creating them.
  Enforced by `scripts/check_depth.py`: run by `scripts\dev.ps1 setup` / `up` / `check`, and by the git pre-commit hook in
  `.githooks/` (enabled by `dev.ps1 setup` in a git repo, or `git config core.hooksPath .githooks`). Run
  `python scripts/check_depth.py` after adding folders and before handing over a change.
- Agentic Development Platform talks to the agents **only over their HTTP APIs** (`/requests`, `/requests/{id}/context`, `/glossary`,
  `/pending`, `/items/{id}/draft`, `/run`, approve/reject, `/attachments/digest`, `/requests/{id}/ticket-images`). It never imports agent code. The one call the other way is
  inbox-agent pushing to `POST /api/intake/items` (her own key, accepted on that route only).
  If you change an endpoint or its JSON shape, update in the same change: the agent, `agentic_development_platform/api/src/factory_api/clients/`
  (http + demo) and the matching adapter (or `services/triage.py` for intake).
- Agentic Development Platform owns a request (table `intake`) until a Human sends it to analyst-agent or data-agent; that agent then keeps the same id.
- **Attached files** (images, txt, csv, pdf, docx, xlsx; 2 MB, 6 per request; video not yet) belong to Agentic Development Platform (table `attachments`,
  bytes in `FACTORY_FILES_BACKEND` = local folder or Azure Blob). They are editable only while the request is in Triage. Send to analyst-agent calls
  analyst-agent's `POST /attachments/digest` (she reads them once, answers with notes, stores nothing); after plan approval the ticked images go to
  `POST /requests/{id}/ticket-images`. data-agent requests cannot carry files yet. Both sides check size and type by content: keep
  `factory_api/services/attachments.py` and `analyst_agent/attachments.py` in step. Local vs Azure differences:
  `docs/DEPLOY_AZURE.md` ("Attached files").
- The agents' hard rules (see `agents/AGENTS.md`) apply to everything here: no database is changed except by `DataAgent.approve()`, nothing sends email except
  `InboxAgent.approve()`, nothing drafts a reply except `InboxAgent.draft_reply()` (called only on a Human's click),
  nothing creates tickets except `AnalystAgent.approve()`. Agentic Development Platform only calls those endpoints after a Human decision.
- Only inbox-agent signs in to Microsoft 365. analyst-agent has no Microsoft sign-in and never contacts people (no drafts, no Teams posts);
  her questions are answered in Agentic Development Platform. analyst-agent reaches Azure DevOps with a personal access token only.
- Settings come from env / `.env` in each project. Never hard-code credentials or mailbox addresses.
  inbox-agent's, analyst-agent's and data-agent's non-secret runtime settings can also be saved from Agentic Development Platform > Settings; those values
  are stored in each agent's own store and win over `.env` (`agents/src/inbox_agent/runtime_config.py`).
  A new agent setting must be added to its field list there (`IRIS_FIELDS` / `ANA_FIELDS`) to appear in the UI.
  Secrets are never editable or returned over the API (only "set" / "missing").
- Localhost: `scripts\dev.ps1 setup` once, then `scripts\dev.ps1 up` starts all four services with matching keys
  (including FACTORY_URL / FACTORY_INTAKE_API_KEY for inbox-agent's push).
