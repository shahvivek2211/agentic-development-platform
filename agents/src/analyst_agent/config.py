"""analyst-agent's settings. Extends inbox-agent's `inbox_agent.config.Settings`, so the LLM, run mode, store backend and
dry-run flag are shared from the same `.env`. analyst-agent-only settings are prefixed ANA_ (see the "analyst-agent" section
of .env.example).

analyst-agent has NO Microsoft sign-in. inbox-agent reads mail and Teams and pushes requests to Agentic Development Platform; a human
triages them there and sends them to analyst-agent (POST /requests). analyst-agent's only external account is Azure DevOps,
reached with a personal access token (ANA_ADO_PAT).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator

from inbox_agent.config import Settings, _split


class AnaSettings(Settings):
    # --- General -------------------------------------------------------------
    ana_prompts_dir: Path = Path("prompts/analyst-agent")
    ana_poll_interval_minutes: int = 15
    ana_max_items_per_run: int = 20
    ana_max_loop_steps: int = 12  # "Build the plan" agent loop: max tool turns before it must finish
    # Questions: analyst-agent asks everything she needs in ONE batch (most important first), at most this many; for anything
    # else she makes a reasonable assumption and lists it in the plan. After this many rounds (default 1, also across
    # rework) she may not ask again and must assume.
    ana_max_questions: int = 10
    ana_question_rounds: int = 1
    ana_tool_result_chars: int = 6000  # cap on what one tool returns to the LLM
    # Every tool result is sent again on every later turn. The newest `ana_keep_full_steps` results stay whole; older
    # ones are cut to `ana_old_result_chars` characters (analyst-agent can read the part she needs again with another start_line).
    ana_keep_full_steps: int = 3
    ana_old_result_chars: int = 600
    # Files a person attached (images, documents): each is read once into a short note; the notes of one request together stay near this size.
    ana_attachment_chars: int = 4000
    ana_repo_map_chars: int = 3500  # size of the folder map of the Product repo that goes into the planning prompt (0 = off)
    # Weekly review of reviewer feedback: analyst-agent proposes rules, a person approves them (lessons.py). 0 days = no automatic run.
    ana_lessons_every_days: int = 7
    ana_lessons_min_requests: int = 2  # a rule needs the same correction on at least this many requests
    ana_learned_rules_chars: int = 1500  # size of knowledge/learned_rules.md (sent on every turn, so it stays small)
    ana_plans_dir: Path = Path("data/ana_plans")  # plan drafts written here as markdown for review

    # --- Knowledge sources (all read-only) ---------------------------------------------------
    ana_product_repo_path: Path | None = None  # local clone of the Product repo (keep it pulled)
    ana_docs_paths: str = ""  # comma-separated local folders (e.g. OneDrive-synced SharePoint docs)
    ana_reference_clones_dir: Path | None = None  # folder holding read-only clones, one subfolder per app
    ana_allowed_apps: str = ""  # comma-separated subfolder names analyst-agent may read as reference

    # --- Work item tool --------------------------------------------------------------------
    ana_workitems_provider: Literal["azure_devops", "local"] = "local"
    ana_local_workitems_dir: Path = Path("data/ana_workitems")
    ana_ado_org_url: str = ""  # https://dev.azure.com/<org>
    ana_ado_project: str = ""
    ana_ado_pat: str = ""  # Personal Access Token: Work Items (Read & write)
    ana_ado_area_path: str = ""
    # New items always go in the base (root) iteration and always get the "created-by-ana" tag (see workitems.py).
    ana_ado_tags: str = ""  # optional EXTRA tags, comma-separated
    ana_ado_type_feature: str = "Product Backlog Item"
    ana_ado_type_change: str = "Product Backlog Item"
    ana_ado_type_bug: str = "Bug"
    ana_ado_type_story_bug: str = "Story Bug"  # bug found before QA completes the PBI; filed under that PBI
    ana_ado_type_task: str = "Task"
    ana_duplicate_threshold: float = 0.82  # title similarity at/above which a ticket is linked, not created

    # --- Hand-offs ---------------------------------------------------------------------------
    ana_tess_webhook_url: str = ""  # testing agent; blank = queue only (testing-agent polls GET /handoffs)
    ana_cora_webhook_url: str = ""  # code agent; blank = queue only (coding-agent polls GET /handoffs)
    ana_handoff_secret: str = ""  # sent as X-Handoff-Secret on webhook calls

    # --- State store ---------------------------------------------------------------------------
    ana_sqlite_path: Path = Path("data/analyst_agent.db")
    ana_table_prefix: str = "anaagent"

    # --- HTTP API --------------------------------------------------------------------------------
    ana_api_key: str = ""  # X-API-Key for analyst-agent's API; blank = reuse API_KEY

    @field_validator("ana_product_repo_path", "ana_reference_clones_dir", mode="before")
    @classmethod
    def _blank_path_is_none(cls, v):
        return None if v is None or (isinstance(v, str) and not v.strip()) else v

    @property
    def ana_docs_path_list(self) -> list[Path]:
        return [Path(p) for p in _split(self.ana_docs_paths)]

    @property
    def ana_allowed_app_list(self) -> list[str]:
        """App names as written (capitals and spaces kept). Matching ignores case and treats spaces, '-' and '_'
        alike (see analyst_agent.tools.app_key). Names cannot contain commas (the list separator)."""
        return list(dict.fromkeys(" ".join(a.split()) for a in _split(self.ana_allowed_apps)))

    @property
    def ana_ado_tag_list(self) -> list[str]:
        return _split(self.ana_ado_tags)


@lru_cache
def get_ana_settings() -> AnaSettings:
    """.env plus any values saved from the Agentic Development Platform Settings page (those win).
    Call get_ana_settings.cache_clear() after saving to pick up changes."""
    from analyst_agent.runtime_config import ana_config

    return ana_config().load()
