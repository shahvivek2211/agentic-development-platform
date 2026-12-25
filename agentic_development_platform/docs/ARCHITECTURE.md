# Architecture

```
Browser ──► web (Next.js, same-origin proxy, signed session cookie)
                │  X-API-Key + X-Reviewer (server to server only)
                ▼
            api (FastAPI "Agentic Development Platform API") ◄── inbox-agent pushes: POST /api/intake/items (FACTORY_INTAKE_API_KEY)
                │  adapters ── clients (HTTP live | in-memory demo)
                ├──► analyst-agent  (analyst agent, :8001)        /requests /requests/{id}/context /glossary /run /config
                └──► inbox-agent (communications agent, :8000) /pending /items/{id}/draft /run /config
            own store: intake (requests + emails in triage), decisions, run-log events, instructions, pause flags
            (SQLite → PostgreSQL)
```

## Principles
- **Agentic Development Platform owns a request until a Human sends it to analyst-agent.** inbox-agent pushes what she read (`intake` table, idempotent on
  inbox-agent's item id). Triage (`services/triage.py`) is the Human's quick first review: send (with the type), merge, dismiss,
  draft reply, or turn an email into a request. After "Send to analyst-agent", analyst-agent is the source of truth for the plan and tickets (same id);
  the request list joins both. Plans and drafts are read live from analyst-agent and inbox-agent. The platform also stores Human decisions
  (with a snapshot of what was decided), run-log events, instructions and pause flags.
- **Two keys.** The web app uses `FACTORY_API_KEY` for everything; inbox-agent uses `FACTORY_INTAKE_API_KEY`, accepted only on
  `/api/intake`, so inbox-agent cannot approve or triage anything.
- **One queue.** Each adapter turns its agent's waiting items into the same `ApprovalDetail` view: plan review, agent question, glossary term (analyst-agent) and outgoing message (inbox-agent).
  Decisions: approve, **rework** (stored as `send_back`; shown as "Rejected" for terms and drafts), and **dismiss** (`can_dismiss`; analyst-agent plan reviews and questions only) for work that is no longer relevant:
  analyst-agent closes the request via `reject`, no tickets are created, and the decision is kept as `dismissed` (left out of the first-time approval KPI).
- **Hard rules are untouched.** Nothing here creates tickets, drafts or sends mail by itself. A Human's click calls analyst-agent's
  `approve` / `changes` / `answer` / `reject` (dismiss), inbox-agent's `items/{id}/draft` (Draft reply) or inbox-agent's `approve` / `reject`, exactly the
  endpoints the agents guard. Questions from analyst-agent and inbox-agent are answered here; nobody is emailed.
- **Plan approval picks tickets.** Plan reviews have `selectable_tickets`; the Human unticks tickets, `DecisionBody.tickets` (0-based) goes to
  analyst-agent's approve, and `picked_tickets` is kept with the decision. Approval comments are stored but never sent to analyst-agent (the UI warns).
- **Run now.** `POST /run` on an agent starts a run in the background, or, if one is going, queues exactly one more run right
  after it (`inbox_agent/runs.py`, shared by inbox-agent and analyst-agent). `GET /run` reports `running`, `current` (the request analyst-agent is planning),
  `started_at` and `queued_next`; the overview, agent page and request page show it and poll faster while a run is going.
- **The browser never talks to the API.** The web app proxies `/api/factory/*` after checking the session, adds the API key, and stamps the reviewer name on every decision.
- **Add an agent without touching screens.** Write a client (`clients/`), an `Adapter` subclass (`adapters/`) and one entry in `services/registry.py`; enable it with `FACTORY_AGENTS=analyst,iris,cora`.

- **Agent settings live in the agent.** The Settings screen reads `GET /config` and saves with `PUT /config`
  (via `GET/POST /api/agents/{id}/config`). Each agent stores the values in its own store and they win over its `.env`;
  the platform only logs who changed what. Secrets are never sent, only whether they are set.

## Layout
```
api/src/factory_api/
  api/routers/     HTTP routes          core/      settings, auth
  schemas/         response models      db/        SQLAlchemy models + session
  services/        platform, triage (intake + first review), kpis, seed, registry
  adapters/        base, ana, iris      clients/   protocols, http (live), demo
web/
  app/(app)/       screens (overview, triage, requests, approvals, agents, releases, kpis, log, settings)
  app/api/         login, logout, factory proxy
  components/ lib/ shell, ui kit, API hooks, session, formatting
```

## Azure
Defined in the repo-level `infra/main.bicep` and deployed with `azd up` from the repo root (see `docs/DEPLOY_AZURE.md`):
`ca-factory-web` (external ingress) and `ca-factory-api` (internal ingress only) in the same Container Apps environment
as inbox-agent and analyst-agent, the shared ACR and managed identity, secrets in Key Vault. `FACTORY_DATABASE_URL` comes from the
`factory-database-url` secret: point it at Azure Database for PostgreSQL. Replace `create_all` with Alembic migrations
before the first production deploy. Put Entra ID in front of the web app when the shared password is retired.

## Known limits
- Pause only stops runs started from Agentic Development Platform; analyst-agent and inbox-agent have no pause endpoint yet.
- Instructions sent to an agent from its page are logged, not yet consumed by the agent.
- inbox-agent "Reject draft" cannot carry a comment to inbox-agent; the comment is kept in the platform log.
- analyst-agent's "not reproduced" decision and coding-agent/testing-agent/data-agent/Release screens wait for those agents.
