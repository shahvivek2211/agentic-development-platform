"""analyst-agent's settings that can be changed from Agentic Development Platform. The mechanism is shared with inbox-agent
(see inbox_agent/runtime_config.py); values are saved in analyst-agent's own store, so they apply to analyst-agent only.
analyst-agent has no Microsoft sign-in: inbox-agent reads mail and Teams; analyst-agent only gets requests a human sent her.
Each field carries the tooltip shown on the Settings page: what it is, why, how analyst-agent uses it, impact."""

from __future__ import annotations

from inbox_agent.runtime_config import GENERAL, LLM_FIELDS, ConfigField, RuntimeConfig, connection_fields

KNOW, ADO, HAND = "Knowledge sources", "Work items (Azure DevOps)", "Hand-offs"


def _ado_type(key: str, label: str, kind: str, default: str) -> ConfigField:
    return ConfigField(
        key, ADO, label,
        what=f"The Azure DevOps work item type analyst-agent uses for {kind} (default: {default}).",
        why="Your process names its types; analyst-agent must use exactly the same name.",
        how=f"Used as the type when analyst-agent creates a ticket for {kind}, after you approve the plan.",
        impact="A name that doesn't exist in your Azure DevOps project makes ticket creation fail on approve.",
    )


ANA_FIELDS: list[ConfigField] = [
    ConfigField(
        "dry_run", GENERAL, "Dry run", "On = plan only, nothing goes out (applies to analyst-agent only)",
        what="A test switch for analyst-agent only: she still writes plans for the requests you send her, but nothing goes out.",
        why="Lets you try analyst-agent (new prompts, new knowledge) safely.",
        how="Hand-offs to testing-agent / coding-agent are not delivered and approving a plan is refused, so no tickets are created.",
        impact="Plans can't be approved while it is on. inbox-agent is not affected.",
    ),
    ConfigField(
        "ana_poll_interval_minutes", GENERAL, "Poll every (minutes)",
        what="How often analyst-agent works on requests sent to her from Agentic Development Platform.",
        why="Requests you send to analyst-agent should become plans without anyone pressing Run.",
        how="The background timer runs one check every N minutes. A change applies at once, without a restart.",
        impact="Shorter = faster plans, more model calls. Longer = fewer calls, slower plans.",
    ),
    ConfigField(
        "ana_max_items_per_run", GENERAL, "Max items per run",
        what="The most open requests analyst-agent works on in one check.",
        why="Planning uses the model heavily; this caps cost and run time.",
        how="analyst-agent plans or re-plans up to this many requests per check; the rest wait for the next check.",
        impact="Too low and requests queue up; too high and one run can take long and cost more.",
    ),
    ConfigField(
        "ana_max_loop_steps", GENERAL, "Max planning steps", "Tool turns in 'Build the plan' before analyst-agent must finish",
        what="How many research steps analyst-agent may take while building one plan (e.g. search the repo, read a file, check tickets).",
        why="Stops a plan from looping forever and keeps cost predictable.",
        how="Each step is one tool call; when the limit is reached analyst-agent must finish the plan with what she has.",
        impact="Higher = more thorough plans, more model usage. Lower = faster, but plans may miss context.",
    ),
    ConfigField(
        "ana_max_questions", GENERAL, "Max questions at once", "analyst-agent asks all her questions together, at most this many",
        what="The most questions analyst-agent asks in one go. She asks everything she needs at once, most important first.",
        why="Answering one batch is faster than a new question after every answer or rework.",
        how="Questions beyond this number are not asked: analyst-agent makes a reasonable assumption for each and lists it in the plan.",
        impact="Higher = fewer assumptions, more for you to answer. Lower = quicker to answer, more assumptions to check.",
    ),
    ConfigField(
        "ana_question_rounds", GENERAL, "Question rounds per request", "1 = analyst-agent asks once; after that she assumes",
        what="How many times analyst-agent may stop a request to ask questions, counted over its whole life (rework included).",
        why="Stops analyst-agent from coming back with different questions after every rework.",
        how="Once the rounds are used up, analyst-agent may not ask again: she plans with your answers and lists what she assumed.",
        impact="Higher = analyst-agent can ask follow-up questions. 0 = she never asks and always assumes. "
               "To correct an assumption, say so in your Rework comment.",
    ),
    ConfigField(
        "ana_tool_result_chars", GENERAL, "Max characters per tool result",
        what="The most text one research step returns to the model (e.g. part of a file).",
        why="Large files would fill the model's context and cost a lot.",
        how="Longer results are cut to this length before the model reads them.",
        impact="Higher = analyst-agent sees more of each file, at higher cost. Too low and she may miss the relevant part.",
    ),
    ConfigField(
        "log_level", GENERAL, "Log level", "DEBUG, INFO, WARNING or ERROR", restart=True,
        what="How much detail analyst-agent writes to her log window.",
        why="More detail helps when finding a problem; less keeps the log readable.",
        how="Set when analyst-agent starts.",
        impact="Needs a restart of analyst-agent. DEBUG can include request text in the log.",
    ),
    # --- knowledge
    ConfigField(
        "ana_product_repo_path", KNOW, "Product repo folder", "Local clone, e.g. C:\\Users\\HP\\Projects\\Product",
        what="A local copy (git clone) of the Product code.",
        why="analyst-agent reads the code to see what exists today and where a change belongs.",
        how="Searched and read (never changed) while building plans, impact notes and bug reports.",
        impact="Blank = plans are written without looking at the code. Keep the clone up to date (git pull) or analyst-agent works from old code.",
    ),
    ConfigField(
        "ana_docs_paths", KNOW, "Document folders", "Comma-separated, e.g. OneDrive-synced SharePoint folders",
        what="Folders with product documents (specs, process notes), e.g. SharePoint folders synced by OneDrive.",
        why="Gives analyst-agent business context the code doesn't have.",
        how="Searched and read (never changed) while planning. Text files only for now; .docx / .pdf are not read yet.",
        impact="Blank = analyst-agent plans without these documents.",
    ),
    ConfigField(
        "ana_reference_clones_dir", KNOW, "Reference clones folder", "One read-only clone per internal app",
        what="A folder holding read-only clones of our own (internal) apps analyst-agent may learn from, one subfolder per app.",
        why="For 'build it like app X' requests where we have X's code, analyst-agent studies how X does it.",
        how="Only subfolders named in 'Allowed reference apps' are read, and never changed. Keep the clones pulled.",
        impact="Blank = no internal app can be picked in 'Log a request'; external apps (a link) still work.",
    ),
    ConfigField(
        "ana_allowed_apps", KNOW, "Allowed reference apps", "Comma-separated app names; capitals and spaces are fine",
        what="The reference clone subfolders analyst-agent may read. These apps appear in the 'Log a request' dropdown.",
        why="Clean-room rule: analyst-agent may only study apps you have cleared.",
        how=(
            "Any other subfolder is refused, even if a request names it. A name finds its folder ignoring case, "
            "and spaces, '-' and '_' count as the same. A name without a clone is not offered."
        ),
        impact="Blank = no internal app can be picked; reference asks can only point at an external app's link.",
    ),
    # --- work items
    ConfigField(
        "ana_workitems_provider", ADO, "Ticket tool", "local = JSON files; azure_devops = create in ADO on approve",
        what="Where analyst-agent creates tickets after you approve a plan.",
        why="Lets you try analyst-agent without touching Azure DevOps first.",
        how=(
            "local = tickets are saved as files in data/ana_workitems (if the org, project and token are set, Epics and ticket history "
            "are read from Azure DevOps, but nothing is written there). azure_devops = tickets are created in Azure DevOps."
        ),
        impact="Tickets are only ever created when you approve a plan, in either mode. azure_devops needs the org, project and token.",
    ),
    ConfigField(
        "ana_ado_org_url", ADO, "Organization URL", "https://dev.azure.com/<org>",
        what="Your Azure DevOps organization address.",
        why="analyst-agent reads Epics and existing tickets, and creates tickets, there.",
        how="Used for every Azure DevOps call.",
        impact="Blank = analyst-agent can't read Epic codes or check for duplicates in Azure DevOps.",
    ),
    ConfigField(
        "ana_ado_project", ADO, "Project",
        what="The Azure DevOps project for Product.",
        why="Tickets and Epics live in a project.",
        how="analyst-agent reads Epic titles (for the [EPIC-CODE] prefix) and existing tickets here, and creates tickets here.",
        impact="A wrong project means wrong Epic codes and tickets in the wrong place.",
    ),
    ConfigField(
        "ana_ado_area_path", ADO, "Area path",
        what="The area path new tickets are filed under.",
        why="Puts analyst-agent's tickets on the right team's board.",
        how="Set on every ticket analyst-agent creates. Blank = the project's default area.",
        impact="A path that doesn't exist makes ticket creation fail.",
    ),
    ConfigField(
        "ana_ado_tags", ADO, "Extra tags", "Comma-separated; created-by-ana is always added",
        what="Extra tags put on every ticket analyst-agent creates.",
        why="Helps you filter analyst-agent's tickets on boards and queries.",
        how="Added next to the created-by-ana tag, which is always there.",
        impact="Only affects new tickets.",
    ),
    _ado_type("ana_ado_type_feature", "Type for features", "new features", "Product Backlog Item"),
    _ado_type("ana_ado_type_change", "Type for changes", "changes to existing features", "Product Backlog Item"),
    _ado_type("ana_ado_type_bug", "Type for bugs", "bugs found after QA completed the item", "Bug"),
    _ado_type("ana_ado_type_story_bug", "Type for story bugs", "bugs found before QA completed the item (filed under that item)", "Story Bug"),
    _ado_type("ana_ado_type_task", "Type for tasks", "tasks under an item", "Task"),
    ConfigField(
        "ana_duplicate_threshold", ADO, "Duplicate threshold", "Title similarity (0-1) at which a ticket is linked, not created",
        what="How similar a new ticket's title must be to an existing one for analyst-agent to treat it as a duplicate (0 to 1).",
        why="Avoids creating the same ticket twice.",
        how=(
            "On approve, each planned ticket is compared with existing ones; at or above this score analyst-agent links to the existing ticket "
            "instead of creating a new one."
        ),
        impact="Lower = more tickets linked (risk: real new work is not created). Higher = more new tickets (risk: duplicates).",
    ),
    ConfigField(
        "ana_ado_pat", ADO, "Personal access token", kind="secret",
        what="An Azure DevOps personal access token with Work Items (Read & write). This is analyst-agent's only sign-in.",
        why="Azure DevOps accepts API calls only with a valid token; with a token analyst-agent needs no Microsoft login.",
        how="Read from .env for every Azure DevOps call. Never shown or sent to this page.",
        impact="Missing = tickets stay local and Epics cannot be read. Renew expired tokens in .env and restart analyst-agent.",
    ),
    # --- hand-offs
    ConfigField(
        "ana_tess_webhook_url", HAND, "testing-agent webhook URL", "Blank = queue only",
        what="Where analyst-agent sends bug reports for testing-agent, the testing agent.",
        why="testing-agent reproduces bugs before tickets are created.",
        how="Each bug hand-off is sent here. Blank = it waits in analyst-agent's queue for testing-agent to collect.",
        impact="testing-agent doesn't exist yet, so leave it blank. The request content is sent to this address.",
    ),
    ConfigField(
        "ana_cora_webhook_url", HAND, "coding-agent webhook URL", "Blank = queue only",
        what="Where analyst-agent sends approved work for coding-agent, the coding agent.",
        why="coding-agent picks up approved tickets to implement them.",
        how="Each hand-off after approval is sent here. Blank = it waits in analyst-agent's queue for coding-agent to collect.",
        impact="coding-agent doesn't exist yet, so leave it blank. The request content is sent to this address.",
    ),
    ConfigField(
        "ana_handoff_secret", HAND, "Hand-off secret", kind="secret",
        what="A shared secret sent with every webhook hand-off (X-Handoff-Secret header).",
        why="Lets testing-agent and coding-agent check that a hand-off really comes from analyst-agent.",
        how="Read from .env and added to webhook calls. Never shown or sent to this page.",
        impact="Only needed once testing-agent or coding-agent webhooks are set, so Missing is fine for now.",
    ),
    *LLM_FIELDS,
    *connection_fields("ana_sqlite_path", "ana_api_key", microsoft=False),
]


def ana_config() -> RuntimeConfig:
    from analyst_agent.config import AnaSettings

    return RuntimeConfig("analyst", AnaSettings, ANA_FIELDS, "ana_sqlite_path", "ana_table_prefix")
