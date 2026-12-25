"""Response/request models shared by the API and the web app (kept in sync with apps/web/src/lib/types.ts)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Kind = Literal["running", "waiting", "idle", "paused", "error", "done"]


class Step(BaseModel):
    name: str
    detail: str = ""


class Task(BaseModel):
    ref: str
    title: str
    started: str | None = None
    status: Kind
    approval_id: str | None = None
    external: str | None = None  # waiting on something outside the queue
    steps: list[Step] = []
    at: int = 0  # index of the current step


class PastRun(BaseModel):
    id: str
    task: str
    result: str
    result_kind: Kind
    when: str | None = None
    took_seconds: int | None = None


class NextItem(BaseModel):
    when: str
    task: str
    source: str = ""


class InstructionOut(BaseModel):
    by: str
    text: str
    at: str


class ActivityEvent(BaseModel):
    """One step of what an agent is doing, for the live view ("Thinking", "Reading src/x.py", "Created #3085").
    `active` = going on now (no `ended_at` yet); `detail` = short result or the model's one-sentence thought."""

    id: int
    at: str
    ended_at: str | None = None
    request_id: str | None = None
    kind: str = ""  # start | think | list | search | read | tickets | write | create | ask | wait | review | done | error
    text: str
    detail: str = ""
    status: Literal["active", "done", "error"] = "done"


class RunInfo(BaseModel):
    """The agent's own run state (its GET /run): shown as "analyst-agent is planning REQ-… since …"."""

    running: bool = False
    queued_next: bool = False  # Run now was clicked during this run: another run starts right after it
    started_at: str | None = None
    trigger: str = ""  # manual | schedule | manual (queued)
    current: str | None = None  # the request the agent is working on
    current_title: str | None = None
    last_finished_at: str | None = None
    activity: list[ActivityEvent] = []  # the agent's latest steps (all requests), newest last


class AgentSummary(BaseModel):
    id: str
    name: str
    kind: str
    initial: str
    is_agent: bool = True
    roles: list[str] = []
    status: Kind
    connected: bool = True
    paused: bool = False
    max_slots: int = 3
    tasks: list[Task] = []
    last_title: str | None = None
    last_at: str | None = None
    next_title: str | None = None
    run: RunInfo | None = None  # None = the agent does not report its run state (older version or unreachable)


class AgentDetail(AgentSummary):
    past: list[PastRun] = []
    upcoming: list[NextItem] = []
    instructions: list[InstructionOut] = []


class KV(BaseModel):
    k: str
    v: str


class WorkItemRef(BaseModel):
    """A work item in Azure Boards that analyst-agent created or linked (or a parent Feature). `url` opens it in Azure DevOps;
    empty when analyst-agent runs in local test mode (tickets written as files, nothing in Azure DevOps)."""

    id: str
    title: str = ""
    url: str = ""
    type: str = ""  # PBI | Bug | Story Bug | Task | Feature | Work item
    action: Literal["created", "linked", ""] = ""  # linked = an existing item analyst-agent commented on instead of creating one
    parent: WorkItemRef | None = None


class TicketView(BaseModel):
    type: str
    title: str
    tags: list[str] = []
    context: str = ""
    expected: str = ""
    description: str = ""
    criteria: list[str] = []
    where_to_look: list[str] = []
    out_of_scope: str = ""
    verify: list[str] = []
    parent_id: str = ""
    parent: WorkItemRef | None = None  # the Feature (or PBI/Bug) the ticket is filed under, when analyst-agent knows it
    duplicate_of: dict | None = None  # {id, title, url, score}: approving links to this existing item instead of creating one
    # What the Human chooses when duplicate_of is set: "comment" (no new ticket, a comment on the existing one) or "create"
    # (a new ticket linked Related to it).
    duplicate_choice: str = ""
    # Suggested links to existing tickets (analyst-agent read each one): [{id, rel, reason, title, url, state, type}]. Made only when ticked.
    related: list[dict] = []


class Section(BaseModel):
    heading: str
    kind: Literal["text", "list", "kv", "code", "tickets", "message"]
    text: str = ""
    items: list[str] = []
    kv: list[KV] = []
    tickets: list[TicketView] = []


class HistoryItem(BaseModel):
    at: str
    verdict: str
    by: str
    comment: str = ""


class ApprovalSummary(BaseModel):
    id: str
    agent_id: str
    agent_name: str
    initial: str
    kind: Literal["plan", "question", "term", "lesson", "draft", "script", "release"]
    type_label: str
    title: str
    detail: str = ""
    role: str = "ba"
    role_label: str = "BA"
    request_id: str | None = None
    requested_at: str | None = None
    status: Literal["waiting", "approved", "sent_back", "answered", "dismissed"] = "waiting"
    decided_at: str | None = None
    decided_by: str | None = None
    decided_note: str | None = None


class QuestionView(BaseModel):
    """One of the questions an agent asked together. `assumption` = what it uses if the Human leaves it blank."""

    question: str
    assumption: str = ""
    learns: str = ""  # what the agent keeps from the answer for later requests (e.g. an Epic hint)


class AttachmentView(BaseModel):
    """A file attached to a request. The file itself is GET /api/attachments/{id}/file."""

    id: str
    request_id: str
    name: str
    mime: str
    kind: Literal["image", "document"]
    size: int
    uploaded_by: str = ""
    uploaded_at: str = ""
    note: str = ""  # analyst-agent's description of the file (after the request was sent to her)
    note_status: Literal["", "read", "not_read"] = ""  # "" = she has not read it yet


class ApprovalDetail(ApprovalSummary):
    gate: str = ""
    approve_label: str = "Approve"
    send_back_label: str = "Rework"
    on_approve: str = ""
    on_reject: str = ""
    needs_answer: bool = False
    can_send_back: bool = True
    can_dismiss: bool = False  # the work is no longer relevant: close it without doing anything
    blocked: str = ""  # why it cannot be approved yet (e.g. a script with errors); the agent refuses it too, so the button is disabled
    selectable_tickets: bool = False  # plan reviews: the Human ticks which drafted tickets to create
    picked_tickets: list[int] | None = None  # decided plan reviews: the tickets the Human ticked (None = all)
    # Plan reviews: additions analyst-agent proposes to EXISTING tickets, [{id, title, url, add_text, reason}]. Text is only appended.
    proposed_edits: list[dict] = []
    # Decided plan reviews: what the Human ticked (links as "<ticket>.<link>", edits by position, duplicate choice by ticket).
    picked_links: list[str] | None = None
    picked_edits: list[int] | None = None
    picked_duplicates: dict[int, str] | None = None
    # Approved plan reviews: the work item made for each drafted ticket, by plan position (None = not created / unknown).
    created_tickets: list[WorkItemRef | None] | None = None
    dismiss_label: str = "Dismiss"
    on_dismiss: str = ""
    note_label: str = "Comment"
    note_placeholder: str = ""
    sections: list[Section] = []
    history: list[HistoryItem] = []
    editable_body: str | None = None  # drafts that may be edited before sending (also the wording of a proposed rule)
    edit_label: str = "Edit the reply before it is posted"  # what the editable box is called
    term_fields: dict[str, str] | None = None  # glossary terms: meaning / where
    questions: list[QuestionView] | None = None  # agent questions asked together: one answer box each
    attachments: list[AttachmentView] = []  # plan reviews: the files attached to the request (the images can go on the tickets)
    attached_ids: list[str] | None = None  # decided plan reviews: the images the Human chose to put on the tickets
    attach_result: str = ""  # decided plan reviews: what happened when analyst-agent put them there


class DecisionBody(BaseModel):
    decision: Literal["approve", "send_back", "dismiss"]
    note: str = ""
    tickets: list[int] | None = None  # plan approval: 0-based positions of the tickets to create; None = all
    links: list[str] | None = None  # plan approval: suggested links to make, "<ticket position>.<link position>"; None = none
    edits: list[int] | None = None  # plan approval: positions of the proposed additions to existing tickets to apply; None = none
    duplicates: dict[int, str] | None = None  # plan approval: ticket position -> "create" | "comment" for tickets flagged as duplicates
    attach: list[str] | None = None  # plan approval: ids of the attached IMAGES to put on the tickets analyst-agent creates; None = none
    answers: list[str] | None = None  # agent questions: one per question, in order; blank = use the agent's assumption
    edited_body: str | None = None
    meaning: str | None = None
    where: str | None = None


class Link(BaseModel):
    type: Literal["approval", "agent", "ticket", "release", "source"]
    label: str
    ref: str = ""
    url: str | None = None


class TimelineEvent(BaseModel):
    at: str | None
    who: str
    what: str
    tickets: list[WorkItemRef] = []  # work items this step created or linked (shown as #id links)


class TriageInfo(BaseModel):
    """What inbox-agent suggested and what the human decided, for requests that went through Triage."""

    status: str  # triage | sent | merged | dismissed
    suggested_type: str = ""
    confidence: str = ""
    reason: str = ""
    question: str = ""  # what inbox-agent was unsure about (never sent to anyone)
    summary: str = ""
    requester_email: str = ""
    source_url: str | None = None
    can_draft_reply: bool = False
    merged_into: str | None = None
    related: list[str] = []
    triaged_by: str | None = None
    triaged_at: str | None = None
    note: str = ""
    draft_ids: list[str] = []


class RequestView(BaseModel):
    id: str
    title: str
    type: str
    type_label: str
    source: str
    requester: str
    created_at: str
    updated_at: str
    stage: int
    stage_label: str
    flow: list[str]
    complete: bool
    closed: bool = False
    status: str
    kind: Kind
    desc: str = ""
    links: list[Link] = []
    timeline: list[TimelineEvent] = []
    triage: TriageInfo | None = None
    tickets: list[WorkItemRef] = []  # work items analyst-agent created or linked for this request
    attachments: list[AttachmentView] = []  # files attached to the request
    activity: list[ActivityEvent] = []  # what the agent did / is doing on this request, newest last (live view)
    working_now: bool = False  # the agent is working on this request at this moment


class TriageItem(BaseModel):
    """One row on the Triage page: a request waiting for its first review, or an email that is not product work."""

    id: str
    category: Literal["request", "message"]
    status: str
    title: str
    summary: str = ""
    text: str = ""
    source: str
    source_label: str
    source_url: str | None = None
    requester: str = ""
    requester_email: str = ""
    received_at: str | None = None
    created_at: str
    suggested_type: str = ""
    type: str = ""
    confidence: str = ""
    reason: str = ""
    question: str = ""
    can_draft_reply: bool = False
    draft_ids: list[str] = []
    note: str = ""
    triaged_by: str | None = None
    triaged_at: str | None = None
    attachments: int = 0  # number of files attached


class TriageCounts(BaseModel):
    requests: int
    messages: int


class TriageBody(BaseModel):
    """One click on the Triage page.

    requests: send (to analyst-agent: type required; to data-agent: target "data") | merge (merge_into required) | dismiss | draft_reply
    messages: draft_reply | dismiss | make_request (type optional, defaults to inbox-agent's suggestion or feature)
    """

    action: Literal["send", "merge", "dismiss", "draft_reply", "make_request"]
    type: Literal["feature", "bug", "change"] | None = None
    # send only: who takes it. "analyst" (analyst-agent, needs a type) or "data" (data-agent: SQL queries, functions, indexes, schema and data fixes).
    target: Literal["analyst", "data"] = "analyst"
    database: str = ""  # target data: which database it is about (optional; data-agent finds out when blank)
    script_kind: Literal["query", "function", "index", "schema", "data_fix", "pipeline", "migration"] | None = None  # target data: a hint (optional)
    # target data, migration only: the database the tables are copied FROM ("database" is then where they go)
    source_database: str = ""
    merge_into: str | None = None
    note: str = ""
    instructions: str = ""  # for draft_reply: what the reply should say


class IntakeBody(BaseModel):
    """What inbox-agent pushes (POST /api/intake/items). Idempotent on iris_item_id."""

    iris_item_id: str = Field(min_length=1)
    category: Literal["request", "message"]
    source: str
    source_label: str = ""
    title: str = Field(min_length=1)
    summary: str = ""
    text: str = ""
    requester: str = ""
    requester_email: str = ""
    account: str = ""
    received_at: str = ""
    suggested_type: str = ""
    confidence: str = ""
    reason: str = ""
    question: str = ""
    web_url: str = ""
    can_draft_reply: bool = False


class IntakeResult(BaseModel):
    id: str
    status: str
    created: bool


class NewRequestBody(BaseModel):
    kind: Literal["verbal", "reference"] = "verbal"
    title: str = Field(min_length=1)
    text: str = ""
    requester: str = ""
    requester_email: str = ""
    # Reference asks: "internal" = an app we have the code for (a name from GET /api/reference-apps, i.e. analyst-agent's
    # ANA_ALLOWED_APPS with a clone); "external" = an app we only know by its link (reference_app is an http(s) URL).
    reference_kind: Literal["internal", "external"] = "internal"
    reference_app: str = ""


class ReferenceApp(BaseModel):
    name: str  # as written on analyst-agent's ANA_ALLOWED_APPS (capitals and spaces kept)
    cloned: bool
    folder: str = ""  # the clone folder analyst-agent found for it (may differ in case, spaces, '-' or '_')


class ReferenceAppsView(BaseModel):
    """Internal apps the 'Log a request' dropdown offers (analyst-agent's allowed reference apps)."""

    apps: list[ReferenceApp] = []
    available: bool = True  # False = analyst-agent could not be asked (unreachable or an older version)
    note: str = ""


class DataDatabase(BaseModel):
    name: str
    kind: str = ""
    description: str = ""
    read: bool = False  # which logins data-agent has for it (never the connection strings)
    sandbox: bool = False
    staging: bool = False
    production: bool = False


class DataDatabasesView(BaseModel):
    """The databases data-agent knows: what the 'Send to data-agent' form offers."""

    databases: list[DataDatabase] = []
    apply_enabled: bool = False  # False = approving a script only hands it over; data-agent never changes a database
    require_staging: bool = True
    available: bool = True  # False = data-agent could not be asked (not registered, unreachable or an older version)
    note: str = ""


class ReleaseView(BaseModel):
    id: str
    changes: str
    stage: int
    status: str
    kind: Kind
    note: str = ""
    approval_id: str | None = None
    stages: list[str] = []


class Kpi(BaseModel):
    key: str
    label: str
    value: str
    trend: str
    trend_good: bool | None = None  # None = neutral
    how: str
    definition: str
    formula: str
    params: list[str]
    source: str
    better: str


class KpiGroup(BaseModel):
    agent_id: str
    name: str
    kind: str
    initial: str
    kpis: list[Kpi]


class KpisOut(BaseModel):
    overall: list[Kpi]
    by_agent: list[KpiGroup]


class LogEntry(BaseModel):
    at: str
    agent_id: str
    who: str
    event: str
    result: str
    result_kind: Kind
    by: str
    comment: str = ""
    tickets: list[WorkItemRef] = []


class SummaryItem(BaseModel):
    label: str
    value: str


class Overview(BaseModel):
    summary: list[SummaryItem]
    agents: list[AgentSummary]
    tools: list[AgentSummary]
    mode: str


class PauseBody(BaseModel):
    paused: bool


class InstructionBody(BaseModel):
    text: str = Field(min_length=1)


# ---------- agent settings (mirrors the agents' GET /config) ----------
class ConfigFieldView(BaseModel):
    key: str
    env_var: str
    group: str
    label: str
    help: str = ""
    kind: Literal["edit", "secret", "readonly"]
    restart: bool = False
    info: dict[str, str] = {}  # tooltip: what, why, how, impact
    type: Literal["bool", "int", "float", "choice", "path", "text"]
    options: list[str] = []
    source: Literal["ui", "env", "default"]
    value: Any = None
    default: Any = None
    env_value: Any = None
    is_set: bool = False
    updated_by: str = ""
    updated_at: str = ""


class AgentConfigView(BaseModel):
    agent: str
    overrides_enabled: bool = True
    groups: list[str]
    fields: list[ConfigFieldView]
    changed: list[str] = []


class ConfigUpdateBody(BaseModel):
    values: dict[str, Any] = Field(min_length=1)  # null = remove the saved value (back to the agent's .env)
