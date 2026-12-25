"""data-agent's settings that can be changed from Agentic Development Platform. The mechanism is shared with inbox-agent and analyst-agent
(see inbox_agent/runtime_config.py); values are saved in data-agent's own store (data/data_agent.db, Azure table
`ditaagentconfig`), so they apply to data-agent only.

Safety: the settings that decide WHAT data-agent may touch are read-only here and change only in .env (Key Vault on Azure):
the list of databases and which columns are masked. (data-agent has no write access to any database at all: there is no apply
switch.) Nobody can switch those on from a web page. Connection strings (DITA_DB_<NAME>_*) are secrets and never appear.
Each field carries the tooltip shown on the Settings page: what it is, why, how data-agent uses it, impact."""

from __future__ import annotations

from inbox_agent.runtime_config import GENERAL, LLM_FIELDS, ConfigField, RuntimeConfig, connection_fields

READ, SAFETY, HAND = "Reading databases", "What data-agent may change (edit in .env)", "Reporting"

DITA_FIELDS: list[ConfigField] = [
    ConfigField(
        "dita_poll_interval_minutes", GENERAL, "Poll every (minutes)",
        what="How often data-agent works on the requests Agentic Development Platform sent her.",
        why="A request you send to data-agent should turn into findings or a reviewed script without anyone pressing Run.",
        how="The background timer runs one check every N minutes. A change applies at once, without a restart.",
        impact="Shorter = faster results, more model calls and more load on the databases she reads. Longer = the opposite.",
    ),
    ConfigField(
        "dita_max_items_per_run", GENERAL, "Max items per run",
        what="The most open requests data-agent works on in one check.",
        why="Investigating uses the model and the databases; this caps cost and run time.",
        how="data-agent takes up to this many requests per check; the rest wait for the next check.",
        impact="Too low and requests queue up; too high and one run can take long and cost more.",
    ),
    ConfigField(
        "dita_max_loop_steps", GENERAL, "Max investigation steps", "Tool turns before data-agent must finish",
        what="How many steps data-agent may take while investigating one request (look at a schema, run a query).",
        why="Stops an investigation from looping forever and keeps cost and database load predictable.",
        how="Each step is one tool call; at the limit data-agent must finish with what she has.",
        impact="Higher = more thorough, more model usage and more queries. Lower = faster, but she may miss context.",
    ),
    ConfigField(
        "dita_max_questions", GENERAL, "Max questions at once", "data-agent asks all her questions together, at most this many",
        what="The most questions data-agent asks in one go. She asks everything she needs at once, most important first.",
        why="Answering one batch is faster than a new question after every answer.",
        how="Questions beyond this number are not asked: data-agent makes an assumption for each and lists it for the reviewer.",
        impact="Higher = fewer assumptions, more for you to answer. Lower = quicker to answer, more assumptions to check.",
    ),
    ConfigField(
        "dita_question_rounds", GENERAL, "Question rounds per request", "1 = data-agent asks once; after that she assumes",
        what="How many times data-agent may come back with questions on one request.",
        why="Keeps people from being asked again and again.",
        how="After this many rounds she stops asking and writes down her assumptions.",
        impact="Higher = more back-and-forth. 1 is the recommended value.",
    ),
    ConfigField(
        "dita_report_bugs_to_factory", HAND, "Report code bugs to Triage",
        what="Report application code bugs found by data-agent to Agentic Development Platform Triage.",
        why="A person then decides whether to send it to analyst-agent. data-agent never contacts analyst-agent herself.",
        how="She pushes one item to Triage (FACTORY_URL and FACTORY_INTAKE_API_KEY in .env) and marks her request as bug reported.",
        impact="Off = the finding stays on her request and nobody is told. Nothing else changes.",
    ),
    ConfigField(
        "dita_max_rows", READ, "Max rows per query", "Rows one query may return to the model",
        what="The most rows a query may return to the model.",
        why="Limits how much data (even masked) the model sees, and keeps answers small.",
        how="Every query data-agent runs is cut to this many rows.",
        impact="Higher = more data in the model's context. Lower = less context. It never changes what a script does.",
    ),
    ConfigField(
        "dita_query_timeout_seconds", READ, "Query timeout (seconds)",
        what="How long one query may run before it is cancelled.",
        why="Protects your databases from a slow or heavy query.",
        how="Set on the read-only connection for every statement.",
        impact="Lower = safer for busy databases, but big tables may time out. Higher = the opposite.",
    ),
    # --- read-only here: these decide what data-agent may touch
    ConfigField(
        "dita_databases", SAFETY, "Databases", kind="readonly",
        what="The databases data-agent knows, e.g. product, reporting_store, data_warehouse.",
        why="She can only investigate and draft scripts for databases that are listed.",
        how=("Each name needs DITA_DB_<NAME>_READ_URL (a READ-ONLY login) in .env. "
             "Triage's 'Send to data-agent' offers these names."),
        impact="Adding or removing one is a deployment change: edit .env or Key Vault and restart data-agent.",
    ),
    ConfigField(
        "dita_masked_columns", SAFETY, "Masked column names", kind="readonly",
        what="A column whose name contains one of these words is shown to the model as [masked].",
        why="Keeps personal data (emails, phone numbers, salaries ...) away from the model.",
        how="Applied to every row a tool returns, before the model sees it.",
        impact="Removing a word would expose that data to the model, so it is edited in .env only.",
    ),
    *LLM_FIELDS,
    *connection_fields("dita_sqlite_path", "dita_api_key", microsoft=False),
]


def dita_config() -> RuntimeConfig:
    from data_agent.config import DitaSettings

    return RuntimeConfig("data", DitaSettings, DITA_FIELDS, "dita_sqlite_path", "dita_table_prefix")
