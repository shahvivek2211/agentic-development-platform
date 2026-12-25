"""Runtime settings, loaded from environment variables / .env file, plus values saved from Agentic Development Platform."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- General -----------------------------------------------------------
    run_mode: Literal["local", "azure"] = "local"
    log_level: str = "INFO"
    dry_run: bool = False  # True = sort and log only: nothing stored, nothing pushed to Agentic Development Platform
    max_emails_per_run: int = 25
    poll_interval_minutes: int = 5
    # Only emails (and Excel rows with a requester email) from these sender domains reach inbox-agent; everything else is
    # marked read without being sorted, stored or pushed, and never gets a draft. Exact domains (no subdomains,
    # no look-alikes). Blank = no filter. Teams posts and meeting transcripts have no sender address: not filtered.
    allowed_sender_domains: str = "example.com,example.org,platform.example"
    prompts_dir: Path = Path("prompts")

    # --- Microsoft Graph / Outlook ------------------------------------------
    outlook_enabled: bool = True
    ms_tenant_id: str = ""
    ms_client_id: str = ""
    ms_client_secret: str = ""  # only for ms_auth_mode=app
    ms_auth_mode: Literal["delegated", "app"] = "delegated"
    ms_token_cache_path: Path = Path("data/msal_token_cache.json")  # ONE sign-in for mail, Teams, meetings, Excel
    outlook_mailboxes: str = ""  # comma-separated, e.g. "me@co.com,support@co.com"
    outlook_lookback_minutes: int = 1440  # 24 hours
    outlook_draft_category: str = "AI Draft Ready"

    # --- Teams, meetings and the Excel intake sheet (inbox-agent is the only agent that reads them) ---
    teams_channels_enabled: bool = False
    teams_intake_channels: str = ""  # comma-separated "teamId/channelId" pairs
    teams_chats_enabled: bool = False  # 1:1 and group chats of the signed-in user
    teams_chats_user: str = ""  # app sign-in mode only: whose chats to read (UPN or user id)
    teams_lookback_hours: int = 48
    teams_max_items_per_run: int = 25  # Teams posts, chat conversations, meeting asks and Excel rows per run
    meetings_enabled: bool = False
    meetings_organizers: str = ""  # comma-separated UPNs/ids whose meeting transcripts inbox-agent reads
    meetings_lookback_hours: int = 48
    excel_enabled: bool = False
    excel_drive_id: str = ""
    excel_item_id: str = ""
    excel_table: str = "Requests"
    excel_col_title: str = "Title"
    excel_col_description: str = "Description"
    excel_col_requester: str = "Requester"
    excel_col_requester_email: str = "Requester Email"

    # --- Agentic Development Platform (inbox-agent pushes every request and email here for a human to review) ---
    factory_push_enabled: bool = True
    factory_url: str = "http://localhost:8100"  # the Agentic Development Platform API
    factory_intake_api_key: str = ""  # X-API-Key for /api/intake (same value as the factory's FACTORY_INTAKE_API_KEY)

    # --- HubSpot -------------------------------------------------------------
    hubspot_enabled: bool = True
    hubspot_access_token: str = ""  # Private App token
    hubspot_inbox_ids: str = ""  # comma-separated; empty = all inboxes
    hubspot_sender_actor_id: str = ""  # e.g. "A-12345678" (the agent/user replies are sent as)
    hubspot_lookback_minutes: int = 120
    hubspot_crm_enrichment: bool = True

    # --- LLM -----------------------------------------------------------------
    llm_provider: Literal["anthropic", "azure_openai"] = "anthropic"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_deployment: str = ""
    azure_openai_api_version: str = "2024-10-21"
    llm_max_tokens: int = 16000  # includes the model's reasoning tokens on thinking/reasoning models

    # --- State store ---------------------------------------------------------
    store_backend: Literal["sqlite", "azure_table"] = "sqlite"
    sqlite_path: Path = Path("data/inbox_agent.db")
    azure_storage_table_endpoint: str = ""  # https://<acct>.table.core.windows.net
    azure_storage_connection_string: str = ""  # alternative to managed identity
    azure_table_prefix: str = "inboxagent"

    # --- HTTP API (approval endpoints) --------------------------------------
    api_key: str = ""  # required header X-API-Key for /pending/* and /run
    scheduler_enabled: bool = True  # background polling inside `serve`

    # --- Settings saved from Agentic Development Platform (see runtime_config.py) ---------
    config_overrides_enabled: bool = True  # False = ignore values saved from the UI, use .env only

    @property
    def mailboxes(self) -> list[str]:
        return _split(self.outlook_mailboxes)

    @property
    def hubspot_inboxes(self) -> list[str]:
        return _split(self.hubspot_inbox_ids)

    @property
    def allowed_domain_list(self) -> list[str]:
        return list(dict.fromkeys(d.strip().lower().lstrip("@").rstrip(".") for d in _split(self.allowed_sender_domains) if d.strip()))

    def sender_allowed(self, address: str, required: bool = True) -> bool:
        """True if `address` is at one of the allowed domains (exact match). No filter set = everyone.
        An empty address passes only when `required` is False (items that have no sender address, e.g. Excel rows)."""
        domains = self.allowed_domain_list
        if not domains:
            return True
        addr = (address or "").strip().lower()
        if not addr:
            return not required
        return "@" in addr and addr.rsplit("@", 1)[1].rstrip(".>") in domains

    @property
    def teams_channel_list(self) -> list[tuple[str, str]]:
        out = []
        for pair in _split(self.teams_intake_channels):
            team, _, channel = pair.partition("/")
            if team and channel:
                out.append((team, channel))
        return out

    @property
    def meeting_organizer_list(self) -> list[str]:
        return _split(self.meetings_organizers)

    @property
    def graph_needed(self) -> bool:
        return self.outlook_enabled or self.teams_channels_enabled or self.teams_chats_enabled or self.meetings_enabled or self.excel_enabled


@lru_cache
def get_settings() -> Settings:
    """.env plus any values saved from the Agentic Development Platform Settings page (those win).
    Call get_settings.cache_clear() after saving to pick up changes."""
    from inbox_agent.runtime_config import iris_config

    return iris_config().load()
