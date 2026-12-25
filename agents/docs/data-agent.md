# data-agent, the data engineer agent

data-agent turns data asks into **reviewed SQL and code**: queries, functions, indexes, schema changes, data fixes and migrations.
She reads Product, the Reporting Store and the Data Warehouse with **read-only** logins and **never runs anything that changes a
database**: she has no write login, no sandbox and no staging access at all. She writes the script, a human reviews it, and a
**person runs it**. Package `src/data_agent`, CLI `data-agent`, API `data-agent serve` on **:8002**.

## The flow (from the "data-agent · data engineer agent flow" board in the Agentic Development Platform design canvas)

```
Request: from inbox-agent via Agentic Development Platform Triage, or logged by a person (verbal ask)      POST /requests
  -> Investigate (agent loop: query, inspect schemas, explain plans; READ-ONLY login only)
       needs information     -> her questions wait in Agentic Development Platform; a human answers (one batch, then she assumes)
       findings only         -> answer written, nothing changes                         status answered
       code bug              -> reported to Agentic Development Platform Triage; a human sends it on to analyst-agent      status bug_reported
       script                -> draft SQL + rollback (+ backup for data fixes; a migration also gets a copy script)
                                -> plain-code checks (a query is also tried on the read-only login)
                                -> HUMAN REVIEW                                          status awaiting_review
  Review: Approve and hand over | Rework (back into the loop with your comment) | Dismiss
     approve -> the script is marked reviewed and written to the review file (DITA_SCRIPTS_DIR); a PERSON runs it    done
```

## Safety, in layers (none of them depends on the model behaving)

| Layer | What it does | Where |
|---|---|---|
| Read-only by construction | data-agent has ONE kind of login: read-only. A `Connector` refuses to be built otherwise, the connection is opened read-only (SQLite `mode=ro`, PostgreSQL `default_transaction_read_only`), and no sandbox / staging / change login exists in her configuration or code. An old `DITA_DB_*_SANDBOX_URL / _STAGING_URL / _CHANGE_URL` or `DITA_APPLY_ENABLED` in `.env` is ignored | `connectors.py`, `config.py` |
| Read guard | One statement, must start with SELECT / WITH / EXPLAIN / SHOW; refuses INSERT, UPDATE, DELETE, DDL, `SELECT INTO`, `FOR UPDATE`, `EXPLAIN ANALYZE`, side-effect functions | `sqlsafe.check_read_only` |
| Masking | Columns whose name contains `email`, `phone`, `ssn`, `salary` ... (DITA_MASKED_COLUMNS) show as `[masked]` before the model sees any row | `tools.render_rows` |
| Script checks | No GRANT / REVOKE, no TRUNCATE, no DROP DATABASE / SCHEMA; every UPDATE / DELETE has a WHERE; rollback required; data fix needs a backup; an index script may only touch indexes | `checks.check_script` |
| Nothing is executed | Only a QUERY is tried, on the read-only login (small row cap, masked sample). Everything else is checked by rules and read by the reviewer; the review says "data-agent runs nothing" | `checks.try_query_read_only` |
| Human approval | `approve()` only hands the script over and writes an audit entry (who, when, SHA-256 of the exact script). Errors on a script block it | `agent.DataAgent.approve` |

Tests that guard the hard rule: `test_there_is_no_write_login_anywhere_in_dita` and
`test_approving_hands_the_script_over_and_changes_no_database` (hashes every database file before and after a full request: not one byte changes).

## Databases and logins

List the databases in `DITA_DATABASES=product,reporting_store,data_warehouse`. For each one (name upper-cased, e.g. `REPORTING_STORE`):

| Variable | Needed for | Notes |
|---|---|---|
| `DITA_DB_<NAME>_KIND` | always | `postgres` (default), `sqlserver`, `sqlite` (local trials) |
| `DITA_DB_<NAME>_DESCRIPTION` | recommended | one line, sent to the model so it knows what the database is for |
| `DITA_DB_<NAME>_READ_URL` | always | **read-only** login; a masked replica if you have one |

Connection strings are secrets: `.env` locally, Key Vault on Azure; never editable or returned over the API
(`GET /databases` only says whether the read-only login exists). PostgreSQL: `postgresql://user:password@host:5432/dbname?sslmode=require`.
SQL Server: an ODBC connection string (install `pip install ".[sqlserver]"` and the Microsoft ODBC driver).

Create the read-only user (PostgreSQL):

```sql
CREATE ROLE dita_ro LOGIN PASSWORD '...';
GRANT CONNECT ON DATABASE product TO dita_ro;
GRANT USAGE ON SCHEMA public TO dita_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO dita_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO dita_ro;
ALTER ROLE dita_ro SET default_transaction_read_only = on;
-- do NOT grant SELECT on tables with secrets (password hashes, tokens)
```

After setting up a database run `data-agent check-db product`.

## Settings (env / `.env`, `DITA_*`)

`DITA_POLL_INTERVAL_MINUTES` (15), `DITA_MAX_ITEMS_PER_RUN` (10), `DITA_MAX_LOOP_STEPS` (14), `DITA_MAX_QUESTIONS` (10),
`DITA_QUESTION_ROUNDS` (1), `DITA_MAX_ROWS` (50 rows a query may return to the model), `DITA_QUERY_TIMEOUT_SECONDS` (30),
`DITA_MASKED_COLUMNS`, `DITA_MIGRATION_BULK_TOOL_ROWS` (5,000,000: above this the review recommends a bulk tool), `DITA_REPORT_BUGS_TO_FACTORY` (true),
`DITA_SQLITE_PATH`, `DITA_TABLE_PREFIX`, `DITA_SCRIPTS_DIR` (review files as markdown), `DITA_API_KEY` (blank = `API_KEY`).
The LLM, store backend, `FACTORY_URL` and `FACTORY_INTAKE_API_KEY` are shared with inbox-agent and analyst-agent.
Most are editable from Agentic Development Platform > Settings (saved values win over `.env`; secrets show only "set" / "missing"). The databases and masked columns are shown read-only there: change them in `.env` / Key Vault.

## Prompts (`prompts/data-agent/`)

`system_prompt.md` every step. `skills/safe_data_fix.md` (the data-fix and migration playbook), `skills/personal_data.md`,
`skills/query_style.md` (drafting queries and functions only). `knowledge/product_data_model.md`, `knowledge/databases.md`,
`knowledge/data_contracts.md` hold **placeholders you fill in**: naming conventions, what each database is, source mappings.
Unfilled placeholder lines are not sent. Front matter: `use: investigate, draft` and `kinds: data_fix, schema ...`.
Prompts are read on every use; on Azure they are baked into the image (`azd deploy dita`).

## Commands

```
data-agent databases                      which databases and logins are set (never the strings)
data-agent check-db <name>                try the read-only login
data-agent log "Title" -t "details" -d product --kind index     log an ask directly
data-agent run [--dry-run]                investigate + draft; never changes a database
data-agent list / show REQ-...            the review page: findings, SQL, rollback, how it was checked
data-agent approve REQ-... --by Name      hand the reviewed script over (data-agent changes nothing)
data-agent rework REQ-... "comment"       back to the loop      data-agent dismiss REQ-...      data-agent answer REQ-... "a1" ""
data-agent audit [REQ-...]                every approval / hand-over, by whom, script digest
data-agent serve                          API on :8002
```

## API (same shapes as analyst-agent's)

`GET /health` · `POST/GET /run` · `GET /activity` · `GET /databases` · `POST/GET /requests` · `GET /requests/{id}[?format=markdown]` ·
`POST /requests/{id}/approve | changes | reject | answer | context` · `GET /audit`. Header `X-API-Key: DITA_API_KEY` (or `API_KEY`).
Request body for `POST /requests`: `title`, `text`, `requester`, `requester_email`, `database` (hint), `request_type` (hint), `id`, `source`, `extra`.

## Statuses

`new` · `waiting_stakeholder` · `awaiting_review` · `changes_requested` · `awaiting_release` (legacy, no longer used) · `answered` ·
`done` · `bug_reported` · `rejected` · `failed` (`data-agent retry`).

## Migration (copy tables from one database into another)

Example: tables from Reporting Store (SQL Server) into Product (PostgreSQL). Pick kind **Migration** in Triage or Log a request, with
the source ("Copy from") and the target ("Copy into"). **data-agent runs none of it.**

- The model drafts only the **empty target tables** (target dialect, using the type-mapping playbook `prompts/data-agent/skills/migration_mssql_to_postgres.md`),
  a rollback that drops them, and a table / column mapping. It never writes INSERT statements and never sees the rows.
- Plain code (`migration.py`) checks the plan against the real databases with READ-ONLY logins: source tables and columns exist, target tables do not
  exist yet, names are plain identifiers, source row counts are recorded, personal-data columns are flagged.
- Plain code then **generates a copy script** (Python, saved next to the review as `REQ-..._copy.py` and shown in Approvals). A person runs it:
  `SRC_URL=... TGT_URL=... python REQ-..._copy.py` (it needs `pyodbc` for SQL Server, `psycopg` for PostgreSQL). It reads the source (read-only),
  inserts into the target, compares row counts and an order-independent checksum per table, and **rolls back unless `--commit` is given**:
  try it on a test copy of the target first. Any difference rolls everything back and exits with code 1.
- Order of work for the person: (1) run the "Creates the empty target tables" SQL on the target, (2) run the copy script without `--commit`,
  (3) run it again with `--commit`. The rollback SQL drops the tables.
- Float, money, time-zone, xml and fixed-length char tables are verified by row count only (the review says which).
- Not covered: identity / sequence values (move the sequence past the highest id before the app inserts), triggers, computed columns,
  permissions. Above `DITA_MIGRATION_BULK_TOOL_ROWS` rows the review recommends a bulk tool (pgloader, Azure Data Factory, bcp / COPY).
  The copy script is tested against SQLite only; SQL Server and PostgreSQL paths are not tested against live servers.

## Limits

- Tested against SQLite and PostgreSQL 16. **SQL Server is written but not tested** against a live server; run `data-agent check-db` and try a query first.
  Databricks, Fabric and a data lake have no connector yet. `EXPLAIN` is not available for SQL Server. SQL Server `GO` batch separators are not understood.
- One script is for one database. A request that needs changes in two databases gets the main one; the other goes into the open questions.
- Because data-agent executes nothing, a script is never proven to work: the reviewer (and whoever runs it) should try it on a test copy first. Only queries are tried, on the read-only login.
- `CREATE INDEX CONCURRENTLY` (PostgreSQL) cannot run inside a transaction: it must be run statement by statement, cannot be rolled back automatically, and is flagged in the review.
- data-agent does not change permissions (GRANT / REVOKE), never TRUNCATEs, and never drops a database, schema, user or role.

## In Agentic Development Platform

- **Triage**: **Send to data-agent** (pick the database and the kind: query, function, index, schema, data fix, pipeline, migration; a migration also takes the source database). data-agent keeps the request id.
  A code bug she finds comes back to Triage; a Human sends it to analyst-agent.
- **Approvals**: the script review shows what she found, backup, SQL, rollback, checks and how it was checked (nothing is executed; a
  query shows a masked sample). A migration also shows the copy plan, type mapping and the copy script. A script with errors
  is "blocked": the Approve button is disabled (Agentic Development Platform returns 422, data-agent 409). The button says **Approve and hand over**.
- **Settings**: data-agent's non-secret settings. **Agents > data-agent**: pause, run now, past runs. **KPIs**: scripts approved first time, request to script ready.
- Agentic Development Platform reaches her only over HTTP (`FACTORY_DITA_URL`, `FACTORY_DITA_API_KEY` = her `DITA_API_KEY` or `API_KEY`) and lists her when
  `FACTORY_AGENTS` contains `data`. Approving only hands the script over: data-agent changes nothing.
- inbox-agent suggests the type **data** for asks that need SQL work (`prompts/triage.md`); Triage then highlights **Send to data-agent**. analyst-agent cannot take type data: Send to analyst-agent says to use Send to data-agent or pick feature / bug / change. A Human still decides.
- **Log a request** can send a data ask straight to data-agent ("data-agent: Data", with database and kind), or leave it in Triage.
