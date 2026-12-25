"""data-agent's settings. Extends inbox-agent's `inbox_agent.config.Settings`, so the LLM, run mode, store backend, dry-run flag and
the Agentic Development Platform URL are shared from the same `.env`. data-agent-only settings are prefixed DITA_.

data-agent has NO Microsoft sign-in. Requests reach her through POST /requests from Agentic Development Platform (after a human triaged
them). Her accounts are database logins, one set per database listed in DITA_DATABASES:

    DITA_DB_<NAME>_KIND         postgres | sqlserver | sqlite          (default postgres)
    DITA_DB_<NAME>_DESCRIPTION  one line: what is in this database (sent to the model)
    DITA_DB_<NAME>_READ_URL     READ-ONLY login (masked replica if you have one). Used inside the investigation loop.
    DITA_DB_<NAME>_SANDBOX_URL  a disposable copy where scripts are dry-run and rolled back (optional but strongly advised)
    DITA_DB_<NAME>_STAGING_URL  CHANGE login for staging. Used only after a human approves.
    DITA_DB_<NAME>_CHANGE_URL   CHANGE login for production. Used only after a human approves.

<NAME> is the database name upper-cased with non-letters turned into "_" (reporting_store -> REPORTING_STORE).
The connection strings are secrets: they are only ever read from the environment / .env / Key Vault, never saved from
Agentic Development Platform and never returned over the API.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values

from inbox_agent.config import Settings, _split

DEFAULT_MASKED = "email,phone,mobile,ssn,tax_id,passport,password,secret,token,iban,account_number,card,address,birth,dob,salary"


def env_name(db: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", db).strip("_").upper()


@dataclass(frozen=True)
class DatabaseSpec:
    name: str
    kind: str = "postgres"  # postgres | sqlserver | sqlite
    description: str = ""
    read_url: str = ""  # the ONLY login data-agent has: read-only. There are no write logins in her configuration.

    def public(self) -> dict:
        """What may be shown to people: which connection exists, never the string. sandbox / staging / production are always
        False (kept so older Agentic Development Platform versions still read the shape)."""
        return {"name": self.name, "kind": self.kind, "description": self.description, "read": bool(self.read_url),
                "sandbox": False, "staging": False, "production": False}


class DitaSettings(Settings):
    # --- General -------------------------------------------------------------
    dita_prompts_dir: Path = Path("prompts/data-agent")
    dita_poll_interval_minutes: int = 15
    dita_max_items_per_run: int = 10
    dita_max_loop_steps: int = 14  # investigation loop: max tool turns before it must finish
    # Questions: data-agent asks everything she needs in ONE batch (most important first), at most this many; for anything
    # else she assumes and lists it in the review. After this many rounds she may not ask again.
    dita_max_questions: int = 10
    dita_question_rounds: int = 1
    dita_tool_result_chars: int = 6000  # cap on what one tool returns to the model
    dita_scripts_dir: Path = Path("data/dita_scripts")  # drafts written here as markdown for review

    # --- Databases (see the module docstring) --------------------------------
    dita_databases: str = ""  # comma-separated names, e.g. "product,reporting_store,data_warehouse"
    dita_max_rows: int = 50  # rows one query may return to the model
    dita_query_timeout_seconds: int = 30
    dita_masked_columns: str = DEFAULT_MASKED  # a column whose name contains one of these is shown as [masked]

    # data-agent never changes anything: no apply switch, no staging, no sandbox, no write login exists. An approved script is
    # handed over for a person to run. (An old DITA_APPLY_ENABLED / DITA_DB_*_SANDBOX_URL / _STAGING_URL / _CHANGE_URL in
    # .env is ignored; remove it.)
    # Migration: above this many rows in total, the review recommends a bulk tool (pgloader, Azure Data Factory, bcp / COPY)
    # instead of the generated copy script.
    dita_migration_bulk_tool_rows: int = 5_000_000

    # --- Agentic Development Platform (code bugs are reported to Triage; a human sends them to analyst-agent) ---
    dita_report_bugs_to_factory: bool = True

    # --- State store -----------------------------------------------------------
    dita_sqlite_path: Path = Path("data/data_agent.db")
    dita_table_prefix: str = "ditaagent"

    # --- HTTP API --------------------------------------------------------------
    dita_api_key: str = ""  # X-API-Key for data-agent's API; blank = reuse API_KEY

    @property
    def dita_database_names(self) -> list[str]:
        return list(dict.fromkeys(_split(self.dita_databases)))

    @property
    def dita_masked_list(self) -> list[str]:
        return [m.lower() for m in _split(self.dita_masked_columns)]

    def database(self, name: str) -> DatabaseSpec | None:
        key = (name or "").strip().lower()
        real = next((d for d in self.dita_database_names if d.lower() == key), None)
        if not real:
            return None
        p = f"DITA_DB_{env_name(real)}_"
        return DatabaseSpec(
            name=real,
            kind=(_env(p + "KIND") or "postgres").lower(),
            description=_env(p + "DESCRIPTION"),
            read_url=_env(p + "READ_URL"),
        )

    def databases(self) -> list[DatabaseSpec]:
        return [d for n in self.dita_database_names if (d := self.database(n))]


def _env(key: str) -> str:
    """Environment first (Container Apps / Key Vault), then the .env file (local)."""
    v = os.environ.get(key)
    if v is None:
        v = _dotenv().get(key)
    return (v or "").strip()


def _dotenv() -> dict:
    p = Path(".env")
    return {k: v for k, v in dotenv_values(p).items() if v is not None} if p.exists() else {}


@lru_cache
def get_dita_settings() -> DitaSettings:
    """.env / environment plus any values saved from the Agentic Development Platform Settings page (those win).
    Call get_dita_settings.cache_clear() after saving (or changing the environment in tests)."""
    from data_agent.runtime_config import dita_config

    return dita_config().load()
