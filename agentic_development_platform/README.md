# Agentic Development Platform

Web app and API that put every agent's work in one place: **Triage** (the quick first review of everything inbox-agent read),
a single approval queue, all requests from triage to update, agent pages, releases, KPIs and a run log. Today it connects
**inbox-agent** (communications: she reads email and Teams and pushes them here), **analyst-agent** (analyst: plans and tickets) and
**data-agent** (data engineer: SQL queries, functions, indexes and data fixes); the others plug in later through the agent registry.

```
inbox-agent ── POST /api/intake/items ──► Triage ── Send to analyst-agent (type) ──► analyst-agent ──► plan review (Approvals) ──► tickets
                                     │  Send to data-agent (database, kind) ──► data-agent ──► script review (+ release) ──► handed over / applied
                                     │  Merge · Dismiss
                                     └─ Draft reply (emails only) ──► inbox-agent drafts ──► Approvals ──► sent
```

## Run it (demo, no credentials)
```bash
make install
make api            # terminal 1: http://localhost:8100  (FACTORY_MODE=demo)
cp web/.env.example web/.env.local   # set FACTORY_API_KEY empty or equal to the API's, set a password
make web            # terminal 2: http://localhost:3000
```
Or `docker compose up --build` and open http://localhost:3000 (password `demo`).

## Connect the real agents
In `api/.env`: `FACTORY_MODE=live`, `FACTORY_API_KEY`, `FACTORY_INTAKE_API_KEY` (the key inbox-agent pushes with; only
`/api/intake` accepts it), `FACTORY_ANA_URL/KEY`, `FACTORY_IRIS_URL/KEY`, `FACTORY_DITA_URL/KEY`, `FACTORY_AGENTS=analyst,iris,data`. Start analyst-agent (`analyst-agent serve`, :8001), data-agent (`data-agent serve`, :8002) and inbox-agent
(`inbox-agent serve`, :8000, with `FACTORY_URL` and the same `FACTORY_INTAKE_API_KEY`) from [`../agents`](../agents).
`..\scripts\dev.ps1 up` does all of this with matching keys.

## Triage
Every request and email inbox-agent reads lands here (the `intake` table; Agentic Development Platform owns a request until it is sent to analyst-agent or data-agent,
then that agent keeps the same id). Requests: pick the type (inbox-agent's suggestion is preselected) and **Send to analyst-agent**, or **Send to data-agent** (database and kind), **Merge** into
another request, or **Dismiss**. Emails that are not product work: **Draft reply** (optional instructions for inbox-agent; the draft
waits in Approvals), **It's a request**, or **Dismiss**. inbox-agent never drafts or sends on her own.

## Attached files
**Log a request** and the request page take images (png, jpg, gif, webp) and documents (txt, csv, pdf, docx, xlsx), up to 2 MB each and 6 per request.
Video is not supported yet. Files can be added or removed while the request is in Triage. **Send to analyst-agent** has analyst-agent read them once; her short notes
are saved on the file and travel with the request, and the plan review shows them under "Files attached to the request". Ticked images are put on the
Azure DevOps tickets when the plan is approved (a failure is reported in words and never undoes the approval). A request sent to data-agent cannot carry files yet.

| | Local | Azure |
|---|---|---|
| Files | `FACTORY_FILES_BACKEND=local`, folder `FACTORY_FILES_DIR` (`api/data/attachments`) | `azure_blob`, container `attachments`, managed identity (set by `infra/main.bicep`) |
| Records | SQLite | PostgreSQL |

Files are checked by content (not by name) on upload, served with `nosniff` and a sandboxing CSP, and never sent to a model by Agentic Development Platform. Full list of
what to do on Azure: `../docs/DEPLOY_AZURE.md` ("Attached files"). API: `POST/GET /api/requests/{id}/attachments`, `GET /api/attachments/{id}/file`, `DELETE /api/attachments/{id}`.

## Agent settings
**Settings** (left rail; profile menu on phones) shows every inbox-agent, analyst-agent and data-agent setting with where its value comes from
(default, `.env`, or saved here). Saving calls the agent's `PUT /config`; the agent validates, stores the value in its
own store and applies it on the next run (log level needs a restart). Secrets show only "set" / "missing" and stay in
`.env` / Key Vault. Each change is in the run log with the reviewer's name.

## Develop
`make test` (pytest, typecheck, vitest) · `make lint` · Windows: `scripts\dev.ps1 test` · see `docs/ARCHITECTURE.md`.
CI: `../.github/workflows/platform.yml` (runs when anything under `agentic_development_platform/` changes). Azure: `../infra` and `../docs/DEPLOY_AZURE.md`.

| Part | Stack |
|---|---|
| `api` | Python 3.11+, FastAPI, SQLAlchemy, httpx |
| `web` | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4, SWR |
