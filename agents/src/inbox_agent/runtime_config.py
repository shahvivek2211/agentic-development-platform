"""Runtime settings that can be changed from Agentic Development Platform, saved in the agent's own store.

Each setting is one of three kinds:
* edit     - shown and editable in the Agentic Development Platform Settings page; a saved value overrides .env
* secret   - only "set" / "missing" is shown; the value stays in .env (Key Vault on Azure)
* readonly - startup and connection settings, shown for reference; change them in .env

Loading order: code default -> .env / environment -> value saved from the UI (wins).
Turn the UI values off with CONFIG_OVERRIDES_ENABLED=false.

inbox-agent saves to the `config_overrides` table in data/inbox_agent.db (Azure: table `inboxagentconfig`);
analyst-agent uses data/analyst_agent.db (Azure: `anaagentconfig`).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import types
import typing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import ValidationError
from pydantic_settings import BaseSettings

log = logging.getLogger(__name__)
Kind = Literal["edit", "secret", "readonly"]


@dataclass(frozen=True)
class ConfigField:
    key: str  # attribute name on the Settings class; the env var is key.upper()
    group: str
    label: str
    help: str = ""
    kind: Kind = "edit"
    restart: bool = False  # True = takes effect after the agent restarts
    # Tooltip on the Settings page: what it is, why it is needed, how the agent uses it, impact of changing it.
    what: str = ""
    why: str = ""
    how: str = ""
    impact: str = ""

    @property
    def info(self) -> dict[str, str]:
        return {k: v for k, v in (("what", self.what), ("why", self.why), ("how", self.how), ("impact", self.impact)) if v}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ----------------------------------------------------------------------------- stores
class OverrideStore(Protocol):
    def load(self) -> dict[str, dict[str, Any]]:
        """key -> {"value", "updated_by", "updated_at"}"""

    def save(self, values: dict[str, Any], by: str) -> None:
        """Set each key; a value of None removes the saved value (back to .env / default)."""


class SqliteOverrideStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE IF NOT EXISTS config_overrides (key TEXT PRIMARY KEY, value TEXT, updated_by TEXT, updated_at TEXT)")
        return db

    def load(self):
        if not self.path.exists():  # never create the database just to read settings
            return {}
        db = self._connect()
        try:
            rows = db.execute("SELECT key, value, updated_by, updated_at FROM config_overrides").fetchall()
        finally:
            db.close()
        return {k: {"value": json.loads(v), "updated_by": by, "updated_at": at} for k, v, by, at in rows}

    def save(self, values, by):
        db = self._connect()
        try:
            for k, v in values.items():
                if v is None:
                    db.execute("DELETE FROM config_overrides WHERE key=?", (k,))
                else:
                    db.execute("INSERT OR REPLACE INTO config_overrides VALUES (?,?,?,?)", (k, json.dumps(v), by, _now()))
            db.commit()
        finally:
            db.close()


class AzureTableOverrideStore:
    def __init__(self, s: BaseSettings, table_name: str):
        from azure.data.tables import TableServiceClient

        if s.azure_storage_connection_string:
            svc = TableServiceClient.from_connection_string(s.azure_storage_connection_string)
        else:
            from azure.identity import DefaultAzureCredential

            svc = TableServiceClient(endpoint=s.azure_storage_table_endpoint, credential=DefaultAzureCredential())
        self.table = svc.create_table_if_not_exists(table_name)

    def load(self):
        return {
            e["RowKey"]: {"value": json.loads(e["value"]), "updated_by": e.get("updated_by", ""), "updated_at": e.get("updated_at", "")}
            for e in self.table.query_entities("PartitionKey eq 'c'")
        }

    def save(self, values, by):
        for k, v in values.items():
            if v is None:
                self.table.delete_entity("c", k)
            else:
                self.table.upsert_entity({"PartitionKey": "c", "RowKey": k, "value": json.dumps(v), "updated_by": by, "updated_at": _now()})


# ----------------------------------------------------------------------------- the registry of one agent
def _plain(v: Any) -> Any:
    if isinstance(v, Path):
        return str(v)
    return v


def _type_info(annotation: Any) -> dict[str, Any]:
    origin = typing.get_origin(annotation)
    args = [a for a in typing.get_args(annotation) if a is not type(None)]
    if origin in (typing.Union, types.UnionType) and len(args) == 1:
        return _type_info(args[0])
    if origin is Literal:
        return {"type": "choice", "options": list(typing.get_args(annotation))}
    if annotation is bool:
        return {"type": "bool"}
    if annotation is int:
        return {"type": "int"}
    if annotation is float:
        return {"type": "float"}
    if annotation is Path:
        return {"type": "path"}
    return {"type": "text"}


class RuntimeConfig:
    """Loads a Settings class with UI overrides applied, describes it for the UI and saves changes."""

    def __init__(self, agent: str, settings_cls: type[BaseSettings], fields: list[ConfigField], sqlite_attr: str, prefix_attr: str):
        self.agent, self.cls, self.fields = agent, settings_cls, fields
        self.sqlite_attr, self.prefix_attr = sqlite_attr, prefix_attr
        missing = [f.key for f in fields if f.key not in settings_cls.model_fields]
        if missing:
            raise ValueError(f"Unknown settings in the {agent} config registry: {missing}")
        self.editable = {f.key for f in fields if f.kind == "edit"}

    def store(self, base: BaseSettings) -> OverrideStore:
        if base.store_backend == "azure_table":
            return AzureTableOverrideStore(base, f"{getattr(base, self.prefix_attr)}config")
        return SqliteOverrideStore(getattr(base, self.sqlite_attr))

    def _overrides(self, base: BaseSettings) -> dict[str, dict[str, Any]]:
        if not base.config_overrides_enabled:
            return {}
        try:
            saved = self.store(base).load()
        except Exception as e:  # noqa: BLE001 - an unreachable store must not stop the agent
            log.warning("Could not read saved settings, using .env only: %s", e)
            return {}
        return {k: v for k, v in saved.items() if k in self.editable}

    def load(self) -> BaseSettings:
        base = self.cls()
        saved = self._overrides(base)
        if not saved:
            return base
        try:
            return self.cls(**{k: v["value"] for k, v in saved.items()})
        except ValidationError as e:
            log.warning("Saved settings are invalid, using .env only: %s", e)
            return base

    def describe(self) -> dict[str, Any]:
        base = self.cls()
        saved = self._overrides(base)
        effective = self.cls(**{k: v["value"] for k, v in saved.items()}) if saved else base
        groups: list[str] = []
        out = []
        for f in self.fields:
            if f.group not in groups:
                groups.append(f.group)
            info = self.cls.model_fields[f.key]
            from_env = f.key in base.model_fields_set
            item: dict[str, Any] = {
                "key": f.key,
                "env_var": f.key.upper(),
                "group": f.group,
                "label": f.label,
                "help": f.help,
                "kind": f.kind,
                "restart": f.restart,
                "info": f.info,
                **_type_info(info.annotation),
                "source": "ui" if f.key in saved else "env" if from_env else "default",
            }
            if f.kind == "secret":
                item.update(value=None, default=None, env_value=None, is_set=bool(getattr(effective, f.key)))
            else:
                item.update(
                    value=_plain(getattr(effective, f.key)),
                    default=_plain(info.default),
                    env_value=_plain(getattr(base, f.key)) if from_env else None,
                    is_set=getattr(effective, f.key) not in (None, ""),
                )
            if f.key in saved:
                item.update(updated_by=saved[f.key]["updated_by"], updated_at=saved[f.key]["updated_at"])
            out.append(item)
        return {"agent": self.agent, "overrides_enabled": base.config_overrides_enabled, "groups": groups, "fields": out}

    def update(self, values: dict[str, Any], by: str) -> list[str]:
        """Validate and save. A value of None removes the saved value. Returns the keys that changed."""
        base = self.cls()
        if not base.config_overrides_enabled:
            raise ValueError("Saving settings from Agentic Development Platform is turned off (CONFIG_OVERRIDES_ENABLED=false)")
        bad = sorted(k for k in values if k not in self.editable)
        if bad:
            raise ValueError(f"These settings cannot be changed here: {', '.join(bad)}")
        saved = {k: v["value"] for k, v in self._overrides(base).items()}
        merged = {**saved, **{k: _plain(v) for k, v in values.items()}}
        merged = {k: v for k, v in merged.items() if v is not None}
        try:
            checked = self.cls(**merged)
        except ValidationError as e:
            msgs = "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors())
            raise ValueError(msgs) from e
        # store the validated (coerced) value, so "15" from a form is saved as 15
        to_save = {k: (None if v is None else _plain(getattr(checked, k))) for k, v in values.items()}
        changed = [k for k, v in to_save.items() if saved.get(k) != v]
        if changed:
            self.store(base).save({k: to_save[k] for k in changed}, by.strip()[:120] or "Agentic Development Platform")
        return changed


# ----------------------------------------------------------------------------- inbox-agent
GENERAL = "General"
LLM = "Language model"
CONNECTION = "Startup and connection (edit in .env)"
TEAMS, EXCEL, FACTORY = "Teams and meetings", "Excel intake sheet", "Agentic Development Platform"

LLM_FIELDS = [
    ConfigField(
        "llm_provider", LLM, "Provider", "anthropic or azure_openai",
        what="Which AI service writes the drafts and decisions: Anthropic (Claude) or Azure OpenAI.",
        why="The agent needs a language model to read each item and decide what to do.",
        how="Every call to the model goes to this provider, using the matching model name, endpoint and key below.",
        impact="Switching needs the other provider's key in .env (shown as Set / Missing). Without it, runs fail with an error until it is added.",
    ),
    ConfigField(
        "anthropic_model", LLM, "Anthropic model",
        what="The Claude model name, e.g. claude-sonnet-5-5.",
        why="Anthropic hosts several models with different quality, speed and price.",
        how="Sent with every request when the provider is anthropic. Ignored for azure_openai.",
        impact="A larger model writes better but costs more and is slower. A wrong name makes every run fail.",
    ),
    ConfigField(
        "anthropic_api_key", LLM, "Anthropic API key", kind="secret",
        what="The key for Anthropic's API (sk-ant-...).",
        why="Anthropic accepts requests only with a valid key.",
        how="Read from .env and sent with each request when the provider is anthropic. Never shown or sent to this page.",
        impact="Only needed when the provider is anthropic. Change it in .env and restart the agent.",
    ),
    ConfigField(
        "azure_openai_endpoint", LLM, "Azure OpenAI endpoint",
        what="The address of your Azure OpenAI resource, e.g. https://<name>.openai.azure.com.",
        why="Azure OpenAI runs in your own Azure subscription, so the agent must know where.",
        how="Every model call goes to this address when the provider is azure_openai.",
        impact="A wrong address makes every run fail. Ignored for anthropic.",
    ),
    ConfigField(
        "azure_openai_deployment", LLM, "Azure OpenAI deployment",
        what="The name you gave the model deployment in Azure AI Foundry.",
        why="In Azure you call a deployment, not a model name.",
        how="Used in the address of each model call when the provider is azure_openai.",
        impact="Pointing it at another deployment switches the model the agent uses.",
    ),
    ConfigField(
        "azure_openai_api_version", LLM, "Azure OpenAI API version",
        what="The Azure OpenAI API version string, e.g. 2024-10-21.",
        why="Azure requires a version on every call; features differ by version.",
        how="Sent with each call when the provider is azure_openai.",
        impact="Change only if Azure tells you to; an unsupported version makes calls fail.",
    ),
    ConfigField(
        "azure_openai_api_key", LLM, "Azure OpenAI API key", kind="secret",
        what="The key of your Azure OpenAI resource.",
        why="Azure OpenAI accepts requests only with a valid key.",
        how="Read from .env and sent with each call when the provider is azure_openai. Never shown or sent to this page.",
        impact="Only needed when the provider is azure_openai. Change it in .env and restart the agent.",
    ),
    ConfigField(
        "llm_max_tokens", LLM, "Max output tokens", "Includes reasoning tokens on thinking models",
        what="The most text the model may produce in one answer, counted in tokens (about 4 characters each).",
        why="Limits cost and stops runaway answers.",
        how="Sent as the output limit on every model call. On thinking models it includes the model's hidden reasoning.",
        impact="Too low and long replies or plans are cut off and reported as errors; higher allows longer answers at higher cost.",
    ),
]


def connection_fields(sqlite_key: str, api_key: str, microsoft: bool = True) -> list[ConfigField]:
    out = [
        ConfigField(
            "run_mode", CONNECTION, "Run mode", kind="readonly",
            what="Where the agent runs: local (your computer) or azure.",
            why="Some defaults differ between your computer and Azure.",
            how="Set once in .env (RUN_MODE). On Azure it is set by the deployment.",
            impact="Startup setting: edit .env and restart.",
        ),
    ]
    if microsoft:  # only inbox-agent signs in to Microsoft; analyst-agent has no Microsoft sign-in
        out += [
            ConfigField(
                "ms_auth_mode", CONNECTION, "Microsoft sign-in mode", kind="readonly",
                what="How inbox-agent signs in to Microsoft 365: delegated (as you) or app (as the app registration).",
                why="Reading mailboxes, Teams, meeting transcripts and the Excel sheet needs a Microsoft sign-in.",
                how=(
                    "delegated = you sign in once with 'inbox-agent login' (one sign-in for every source) and the token "
                    "is cached. app = client secret, used on Azure."
                ),
                impact="Changing it needs a new sign-in and different Microsoft permissions. Edit .env and restart.",
            ),
            ConfigField(
                "ms_tenant_id", CONNECTION, "Microsoft tenant ID", kind="readonly",
                what="The ID of the Platform Microsoft 365 tenant.",
                why="Microsoft sign-in needs to know which organization to use.",
                how="Used for inbox-agent's Microsoft sign-in (Outlook, Teams, meetings, Excel).",
                impact="Startup setting: edit .env and sign in again.",
            ),
            ConfigField(
                "ms_client_id", CONNECTION, "Microsoft app (client) ID", kind="readonly",
                what="The app registration in Entra ID that inbox-agent signs in with.",
                why="Microsoft grants permissions (mail, Teams, files) to an app registration.",
                how="Used for every Microsoft sign-in; the cached sign-in belongs to this app.",
                impact="Changing it needs a new sign-in ('inbox-agent login'). Edit .env.",
            ),
            ConfigField(
                "ms_client_secret", CONNECTION, "Microsoft client secret", kind="secret",
                what="The password of the app registration.",
                why="Needed only in app sign-in mode, which is used on Azure.",
                how="Read from .env (Key Vault on Azure) when signing in to Microsoft. Never shown or sent to this page.",
                impact="Not used on your computer (delegated mode), so Missing is fine there.",
            ),
        ]
    out += [
        ConfigField(
            "store_backend", CONNECTION, "State store", kind="readonly",
            what="Where the agent keeps its work: sqlite (a file on this computer) or azure_table (Azure Table Storage).",
            why="Items read, drafts, requests, settings saved on this page and 'already read' markers must survive restarts.",
            how="All reads and writes of the agent's state go here, including the values saved on this page.",
            impact="Switching starts with an empty store (nothing is copied). Edit .env and restart.",
        ),
        ConfigField(
            sqlite_key, CONNECTION, "SQLite file", kind="readonly",
            what="The database file used when the store is sqlite.",
            why="Holds the agent's items, drafts / requests, settings saved on this page and the 'already read' markers.",
            how="Opened when the agent starts. 'dev.ps1 reset' clears its work items but keeps settings.",
            impact="Pointing it at another file means a different history and different saved settings. Edit .env.",
        ),
        ConfigField(
            "azure_storage_table_endpoint", CONNECTION, "Azure Table endpoint", kind="readonly",
            what="The address of the Azure Storage account, e.g. https://<account>.table.core.windows.net.",
            why="Needed only when the store is azure_table.",
            how="The agent signs in with its managed identity and keeps its state in tables there.",
            impact="Set by the Azure deployment; not used on your computer.",
        ),
        ConfigField(
            "azure_storage_connection_string", CONNECTION, "Azure Storage connection string", kind="secret",
            what="An alternative to the managed identity for reaching Azure Table Storage.",
            why="Only needed if the agent cannot use a managed identity.",
            how="Read from .env when the store is azure_table. Never shown or sent to this page.",
            impact="Not used on your computer, so Missing is fine. It cannot be saved on this page because the page's values live in that store.",
        ),
        ConfigField(
            api_key, CONNECTION, "API key (X-API-Key)", kind="secret",
            what="The key Agentic Development Platform sends with every call to this agent.",
            why="Stops anyone else on the network from approving drafts or changing settings.",
            how="Checked on every API call. On your computer 'dev.ps1 up' sets the same key for all services; on Azure it comes from Key Vault.",
            impact="If it doesn't match Agentic Development Platform's key, every page shows the agent as not reachable.",
        ),
        ConfigField(
            "scheduler_enabled", CONNECTION, "Background polling in serve", kind="readonly",
            what="Whether the running agent checks for new work on its own, every few minutes.",
            why="Without it, the agent only works when you press Run in Agentic Development Platform.",
            how="Starts a timer when the agent starts; the interval is 'Poll every (minutes)' in General.",
            impact="Startup setting: edit .env and restart.",
        ),
    ]
    return out


IRIS_FIELDS: list[ConfigField] = [
    ConfigField(
        "dry_run", GENERAL, "Dry run", "On = sort and log only; nothing reaches Agentic Development Platform",
        what="A test switch: inbox-agent reads and sorts email and Teams, but stores and pushes nothing.",
        why="Lets you check how inbox-agent sorts items (e.g. after changing prompts/triage.md) without filling the Triage list.",
        how=(
            "Each suggestion (request + type, message or ignore) goes to inbox-agent's log only. Nothing is pushed or "
            "marked as read, and 'Draft reply' is refused."
        ),
        impact=(
            "Because nothing is marked as read, the same items are read again on every run, which costs model usage. Turn it off "
            "for normal work."
        ),
    ),
    ConfigField(
        "poll_interval_minutes", GENERAL, "Poll every (minutes)",
        what="How often inbox-agent reads new email and Teams on her own.",
        why="New requests should reach Agentic Development Platform > Triage without anyone pressing Run.",
        how="The background timer runs one check every N minutes. A change applies at once, without a restart.",
        impact="Shorter = items appear sooner but more Microsoft / HubSpot / model calls. Longer = fewer calls, slower triage.",
    ),
    ConfigField(
        "max_emails_per_run", GENERAL, "Max emails per run",
        what="The most new emails inbox-agent handles in one check.",
        why="Caps model cost and run time if many emails arrive at once.",
        how="New emails from all mailboxes and HubSpot inboxes are shared fairly, then cut to this number. The rest wait for the next check.",
        impact="Too low on a busy day and triage lags behind; too high and one run can take long and cost more.",
    ),
    ConfigField(
        "log_level", GENERAL, "Log level", "DEBUG, INFO, WARNING or ERROR", restart=True,
        what="How much detail inbox-agent writes to her log window.",
        why="More detail helps when finding a problem; less keeps the log readable.",
        how="Set when inbox-agent starts.",
        impact="Needs a restart of inbox-agent. DEBUG can include email text in the log.",
    ),
    ConfigField(
        "outlook_enabled", "Outlook", "Read Outlook",
        what="Whether inbox-agent reads the Outlook mailboxes below.",
        why="Lets you pause Outlook without touching HubSpot (or the other way round).",
        how=(
            "When on, each check reads new mail through Microsoft Graph and sorts it. A reply is drafted only "
            "when you click Draft reply in Agentic Development Platform."
        ),
        impact="Off = Outlook mail is not read. Needs inbox-agent's Microsoft sign-in ('inbox-agent login' on your computer).",
    ),
    ConfigField(
        "allowed_sender_domains", GENERAL, "Allowed sender domains", "Comma-separated, e.g. example.com,example.org,platform.example",
        what="Only emails from these domains reach inbox-agent (and Excel rows whose requester email is at one of them).",
        why="Requests from other domains should not reach Triage, use the model or get a reply draft.",
        how=(
            "Before sorting, inbox-agent checks the sender's address: the part after @ must match a domain here exactly (no subdomains, "
            "no look-alikes such as example.com.co). Others are marked read and counted as blocked; they are never sorted, "
            "stored, pushed or drafted. Teams posts and meeting transcripts have no sender address and are not filtered."
        ),
        impact="A missing domain means its emails never show up in Triage. Leave it blank to switch the filter off (all senders).",
    ),
    ConfigField(
        "outlook_mailboxes", "Outlook", "Mailboxes", "Comma-separated, e.g. you@platform.example,support@platform.example",
        what="The Outlook mailboxes inbox-agent watches.",
        why="inbox-agent reads only these mailboxes.",
        how="Each check reads new mail from every mailbox listed; a draft you ask for is created in the same mailbox.",
        impact=(
            "The signed-in account needs access to each mailbox (e.g. delegate access to support@). An inaccessible mailbox shows as "
            "an error in the run."
        ),
    ),
    ConfigField(
        "outlook_lookback_minutes", "Outlook", "Look back (minutes)",
        what="How far back inbox-agent looks for mail she has not handled yet.",
        why="Catches mail that arrived while inbox-agent was stopped.",
        how="Each check reads mail received in this window and skips anything already handled.",
        impact="Longer = catches up after a long stop, but scans more mail. Mail older than this is never read.",
    ),
    ConfigField(
        "outlook_draft_category", "Outlook", "Category for drafted emails",
        what="The Outlook category inbox-agent puts on an email once its reply draft is ready.",
        why="Lets you see in Outlook which emails have a draft waiting.",
        how="Added to the original email and to the draft. Blank = no category.",
        impact="Renaming it doesn't change emails already tagged with the old name.",
    ),
    # --- Teams, meetings, Excel (inbox-agent is the only agent that reads Microsoft data)
    ConfigField(
        "teams_channels_enabled", TEAMS, "Read Teams intake channels",
        what="Whether inbox-agent reads new posts in the Teams intake channels below.",
        why="Lets the team post asks in one channel instead of emailing.",
        how="Each check reads new top-level posts; product work is pushed to Agentic Development Platform > Triage, the rest is ignored.",
        impact="Needs ChannelMessage.Read.All (admin consent). After turning it on, run 'inbox-agent login' once more.",
    ),
    ConfigField(
        "teams_intake_channels", TEAMS, "Intake channels", "teamId/channelId, comma-separated",
        what="The Teams channels inbox-agent reads, written as teamId/channelId.",
        why="inbox-agent must know exactly which channels hold requests.",
        how="Copy the IDs from the channel's link in Teams (see agents/docs/SETUP_LOCAL.md).",
        impact="Blank or a wrong ID = nothing is read from channels.",
    ),
    ConfigField(
        "teams_chats_enabled", TEAMS, "Read Teams chats",
        what="Whether inbox-agent reads your 1:1 and group chats.",
        why="Many asks arrive in chats, not in a channel.",
        how="New messages of each chat are read together as one conversation; only product work is pushed to Triage, everything else is ignored.",
        impact="The noisiest source: more model usage. Needs Chat.Read; run 'inbox-agent login' once more after turning it on.",
    ),
    ConfigField(
        "teams_chats_user", TEAMS, "Whose chats (app mode)", "UPN or user id; only for app sign-in on Azure",
        what="The person whose chats inbox-agent reads when she signs in as the app (on Azure).",
        why="With app sign-in there is no 'me'; inbox-agent must be told whose chats to read.",
        how="Used only in app sign-in mode. On your computer inbox-agent reads the signed-in person's chats.",
        impact="Blank in app mode = reading chats fails with an error in the run. Needs Chat.Read.All (a protected Microsoft API).",
    ),
    ConfigField(
        "teams_lookback_hours", TEAMS, "Look back (hours)",
        what="How far back inbox-agent reads Teams posts and chats she has not read yet.",
        why="Catches messages sent while inbox-agent was stopped.",
        how="Messages in this window that are not marked as read are processed.",
        impact="Messages older than this are never read.",
    ),
    ConfigField(
        "teams_max_items_per_run", TEAMS, "Max Teams / meeting / Excel items per run",
        what="The most Teams posts, chat conversations, meeting transcripts and Excel rows inbox-agent sorts in one check.",
        why="Caps model cost and run time if a lot arrives at once.",
        how="Items from all these sources are shared fairly, then cut to this number. The rest wait for the next check.",
        impact="Too low on a busy day and triage lags behind; too high and one run can take long and cost more.",
    ),
    ConfigField(
        "meetings_enabled", TEAMS, "Read meeting transcripts",
        what="Whether inbox-agent turns Teams meeting transcripts into requests.",
        why="Many asks are made in meetings; this captures them without anyone writing them down.",
        how=(
            "Each check reads transcripts of recent meetings organized by the people below and lists every "
            "product ask as a separate request in Triage."
        ),
        impact=(
            "Needs transcription turned on in the meetings and OnlineMeetingTranscript.Read.All. Run "
            "'inbox-agent login' once more after turning it on."
        ),
    ),
    ConfigField(
        "meetings_organizers", TEAMS, "Meeting organizers", "Comma-separated, e.g. you@platform.example,pm@platform.example",
        what="Whose meetings inbox-agent reads.",
        why="Limits inbox-agent to meetings where product asks are discussed.",
        how="inbox-agent reads transcripts of meetings organized by these people only.",
        impact="Blank = no meetings are read, even when the switch is on.",
    ),
    ConfigField(
        "meetings_lookback_hours", TEAMS, "Meetings look back (hours)",
        what="How far back inbox-agent looks for meetings with new transcripts.",
        why="Catches meetings that ended while inbox-agent was stopped.",
        how="Meetings in this window that she has not read yet are processed.",
        impact="Meetings older than this are never read.",
    ),
    ConfigField(
        "excel_enabled", EXCEL, "Read the Excel intake sheet",
        what="Whether inbox-agent reads requests from a table in a shared Excel workbook.",
        why="Some teams keep a request list in Excel; inbox-agent takes it from there.",
        how="Each check reads every row of the table; each new or changed row is sorted and pushed to Triage.",
        impact="Editing a row's title or description later creates a new item. Needs Files.Read.All; run 'inbox-agent login' once more.",
    ),
    ConfigField(
        "excel_drive_id", EXCEL, "Drive ID", "See agents/docs/SETUP_LOCAL.md for how to find it",
        what="The OneDrive / SharePoint drive that holds the workbook.",
        why="Microsoft Graph finds a file by drive and item ID, not by name.",
        how="Combined with the item ID to open the workbook.",
        impact="A wrong ID = the Excel source fails with an error in the run.",
    ),
    ConfigField(
        "excel_item_id", EXCEL, "Item ID",
        what="The ID of the workbook file in that drive.",
        why="Microsoft Graph finds a file by drive and item ID, not by name.",
        how="Combined with the drive ID to open the workbook.",
        impact="A wrong ID = the Excel source fails with an error in the run.",
    ),
    ConfigField(
        "excel_table", EXCEL, "Table name",
        what="The name of the Excel table (Insert > Table) that holds the requests.",
        why="inbox-agent reads a named table, so extra sheets or notes don't confuse her.",
        how="Rows of this table are read on each check.",
        impact="A wrong name = the Excel source fails with an error in the run.",
    ),
    ConfigField(
        "excel_col_title", EXCEL, "Title column",
        what="The column header that holds each request's title.",
        why="inbox-agent matches columns by header, so your sheet can keep its own layout.",
        how="Becomes the request title. Rows with no title and no description are skipped.",
        impact="A header that doesn't exist means titles are read as blank.",
    ),
    ConfigField(
        "excel_col_description", EXCEL, "Description column",
        what="The column header that holds the request text.",
        why="This is what inbox-agent sorts and what analyst-agent later plans from.",
        how="Becomes the request text.",
        impact="A header that doesn't exist means descriptions are read as blank.",
    ),
    ConfigField(
        "excel_col_requester", EXCEL, "Requester column",
        what="The column header that holds who asked.",
        why="Shown on the request in Agentic Development Platform.",
        how="Stored as the requester's name.",
        impact="Optional; blank values are fine.",
    ),
    ConfigField(
        "excel_col_requester_email", EXCEL, "Requester email column",
        what="The column header that holds the requester's email.",
        why="Shown on the request so the reviewer knows whom to contact.",
        how="Stored as the requester's email. inbox-agent never writes to the requester on her own.",
        impact="Optional; blank values are fine.",
    ),
    # --- Agentic Development Platform
    ConfigField(
        "factory_push_enabled", FACTORY, "Push to Agentic Development Platform",
        what="Whether inbox-agent sends each request and email she reads to Agentic Development Platform for triage.",
        why="Agentic Development Platform is where a person reviews every request before analyst-agent works on it.",
        how=(
            "After sorting, each item is pushed to Agentic Development Platform > Triage. If Agentic Development Platform is down, the "
            "item waits and is pushed on the next run."
        ),
        impact="Off = items stay in inbox-agent's store only ('inbox-agent items') and nobody sees them in Agentic Development Platform.",
    ),
    ConfigField(
        "factory_url", FACTORY, "Agentic Development Platform API URL", kind="readonly",
        what="The address of the Agentic Development Platform API, e.g. http://localhost:8100.",
        why="inbox-agent pushes requests and emails there.",
        how="Set by 'dev.ps1 up' on your computer and by the Azure deployment.",
        impact="A wrong address means items wait in inbox-agent and Triage stays empty. Edit .env and restart inbox-agent.",
    ),
    ConfigField(
        "factory_intake_api_key", FACTORY, "Agentic Development Platform intake key", kind="secret",
        what="The key inbox-agent sends when pushing to Agentic Development Platform (FACTORY_INTAKE_API_KEY).",
        why="Only inbox-agent may add requests to Agentic Development Platform's triage list.",
        how=("Sent as X-API-Key on every push. 'dev.ps1 up' sets the same value for both services; "
             "on Azure it comes from Key Vault."),
        impact="If it doesn't match Agentic Development Platform's key, every push fails and items wait in inbox-agent.",
    ),
    ConfigField(
        "hubspot_enabled", "HubSpot", "Read HubSpot",
        what="Whether inbox-agent reads HubSpot conversations.",
        why="Lets you pause HubSpot without touching Outlook.",
        how=(
            "When on, each check reads new messages in the HubSpot inboxes below. A draft you ask for is posted "
            "as an internal comment on the thread."
        ),
        impact="Off = HubSpot is not read. Needs the HubSpot Private App token in .env.",
    ),
    ConfigField(
        "hubspot_inbox_ids", "HubSpot", "Inbox IDs", "Comma-separated; blank = all inboxes",
        what="Which HubSpot Conversations inboxes inbox-agent reads.",
        why="Keeps inbox-agent out of inboxes she should not answer.",
        how="Only threads in these inboxes are read. Blank = every inbox the token can see.",
        impact="A wrong ID means that inbox is silently not read.",
    ),
    ConfigField(
        "hubspot_sender_actor_id", "HubSpot", "Send replies as (actor ID)", "e.g. A-12345678",
        what="The HubSpot user that approved replies are sent as.",
        why="HubSpot needs to know which person a reply comes from.",
        how="Used only when you approve a HubSpot draft and inbox-agent sends it.",
        impact="Blank = approving a HubSpot draft fails with an error; drafting still works.",
    ),
    ConfigField(
        "hubspot_lookback_minutes", "HubSpot", "Look back (minutes)",
        what="How far back inbox-agent looks for HubSpot messages she has not handled yet.",
        why="Catches messages that arrived while inbox-agent was stopped.",
        how="Each check reads threads with activity in this window and skips anything already handled.",
        impact="Messages older than this are never read.",
    ),
    ConfigField(
        "hubspot_crm_enrichment", "HubSpot", "Add CRM contact details",
        what="Whether inbox-agent looks up the sender in HubSpot CRM before sorting an email and before drafting a reply.",
        why="Company, role and history help inbox-agent sort the email and write a better, more personal reply.",
        how="The contact's CRM details are added to what the model reads, for Outlook and HubSpot emails, as long as Read HubSpot is on.",
        impact="One extra HubSpot call per email. Off = inbox-agent uses only the email itself.",
    ),
    ConfigField(
        "hubspot_access_token", "HubSpot", "Private App token", kind="secret",
        what="The token of the HubSpot Private App (pat-...).",
        why="HubSpot accepts API calls only with a valid token.",
        how="Read from .env for every HubSpot call (conversations, CRM lookups, sending). Never shown or sent to this page.",
        impact="Missing = HubSpot reading and CRM details fail. Change it in .env and restart inbox-agent.",
    ),
    *LLM_FIELDS,
    *connection_fields("sqlite_path", "api_key"),
]


def iris_config():
    from inbox_agent.config import Settings

    return RuntimeConfig("iris", Settings, IRIS_FIELDS, "sqlite_path", "azure_table_prefix")
