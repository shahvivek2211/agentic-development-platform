// Mirrors apps/api/src/factory_api/schemas/views.py

export type Kind = "running" | "waiting" | "idle" | "paused" | "error" | "done";

export interface Step { name: string; detail: string }
export interface Task {
  ref: string; title: string; started: string | null; status: Kind; approval_id: string | null;
  external: string | null; steps: Step[]; at: number;
}
export interface PastRun { id: string; task: string; result: string; result_kind: Kind; when: string | null; took_seconds: number | null }
export interface NextItem { when: string; task: string; source: string }
export interface InstructionOut { by: string; text: string; at: string }
export interface AgentSummary {
  id: string; name: string; kind: string; initial: string; is_agent: boolean; roles: string[]; status: Kind;
  connected: boolean; paused: boolean; max_slots: number; tasks: Task[]; last_title: string | null;
  last_at: string | null; next_title: string | null; run: RunInfo | null;
}
/** One step of what an agent is doing ("Thinking", "Reading src/x.py", "Created #3085"); `active` = going on now. */
export interface ActivityEvent {
  id: number; at: string; ended_at: string | null; request_id: string | null; kind: string; text: string; detail: string;
  status: "active" | "done" | "error";
}
/** The agent's own run state (GET /run on the agent). */
export interface RunInfo {
  running: boolean; queued_next: boolean; started_at: string | null; trigger: string;
  current: string | null; current_title: string | null; last_finished_at: string | null;
  /** The agent's latest steps (all requests), newest last. */
  activity: ActivityEvent[];
}
/** Answer to Run now: started at once, or queued behind the run that is going. */
export interface RunResult extends Partial<RunInfo> { started: boolean; queued?: boolean; note: string }
export interface AgentDetail extends AgentSummary { past: PastRun[]; upcoming: NextItem[]; instructions: InstructionOut[] }

export interface KV { k: string; v: string }
/** A work item in Azure Boards (created or linked by analyst-agent, or a parent Feature). `url` is empty in analyst-agent's local test mode. */
export interface WorkItemRef {
  id: string; title: string; url: string; type: string;
  /** "linked" = an existing item analyst-agent commented on instead of creating a new one. */
  action: "created" | "linked" | ""; parent: WorkItemRef | null;
}
export interface TicketView {
  type: string; title: string; tags: string[]; context: string; expected: string; description: string;
  criteria: string[]; where_to_look: string[]; out_of_scope: string; verify: string[]; parent_id: string;
  /** The Feature (or PBI/Bug) the ticket is filed under, when analyst-agent knows it. */
  parent: WorkItemRef | null;
  /** Approving links to this existing work item instead of creating a new one. */
  duplicate_of: { id: string; title: string; url: string; score: number } | null;
  /** What the Human chooses for a duplicate: "comment" (no new ticket) or "create" (a new ticket linked Related to it). "" when not a duplicate. */
  duplicate_choice: string;
  /** Existing tickets analyst-agent suggests linking to. Linked only when the Human ticks them. */
  related: RelatedLink[];
}
/** `rel` is what the other ticket is to this one. */
export interface RelatedLink { id: string; rel: "related" | "predecessor" | "successor"; reason: string; title: string; url: string; state: string; type: string }
/** An addition analyst-agent proposes to an existing ticket (only appended to its description, and only when ticked). */
export interface ProposedEdit { id: string; title: string; url: string; add_text: string; reason: string }
export interface Section {
  heading: string; kind: "text" | "list" | "kv" | "code" | "tickets" | "message";
  text: string; items: string[]; kv: KV[]; tickets: TicketView[];
}
/** A file attached to a request (image, txt, csv, pdf, docx, xlsx; 2 MB each). `note` is analyst-agent's short description, filled when the request is sent to her. */
export interface Attachment {
  id: string; request_id: string; name: string; mime: string; kind: "image" | "document"; size: number;
  uploaded_by: string; uploaded_at: string; note: string; note_status: "" | "read" | "not_read";
}
export interface HistoryItem { at: string; verdict: string; by: string; comment: string }
export interface ApprovalSummary {
  id: string; agent_id: string; agent_name: string; initial: string; kind: "plan" | "question" | "term" | "lesson" | "draft" | "script" | "release";
  type_label: string; title: string; detail: string; role: string; role_label: string; request_id: string | null;
  requested_at: string | null; status: "waiting" | "approved" | "sent_back" | "answered" | "dismissed";
  decided_at: string | null; decided_by: string | null; decided_note: string | null;
}
export interface ApprovalDetail extends ApprovalSummary {
  gate: string; approve_label: string; send_back_label: string; on_approve: string; on_reject: string;
  needs_answer: boolean; can_send_back: boolean; can_dismiss: boolean; selectable_tickets: boolean; picked_tickets: number[] | null;
  /** Plan reviews: additions to existing tickets, and (decided plans) what the Human ticked. */
  proposed_edits: ProposedEdit[]; picked_links: string[] | null; picked_edits: number[] | null; picked_duplicates: Record<string, string> | null;
  /** Approved plans: the work item made for each drafted ticket, by plan position (null = not created). */
  created_tickets: (WorkItemRef | null)[] | null; dismiss_label: string; on_dismiss: string; note_label: string; note_placeholder: string;
  sections: Section[]; history: HistoryItem[]; editable_body: string | null; edit_label: string; term_fields: Record<string, string> | null;
  /** Agent questions asked together: one answer box each; a blank answer means "use the assumption". */
  questions: QuestionView[] | null;
  /** Why it cannot be approved yet (a script with errors). Empty = it can be. Rework and dismiss stay available. */
  blocked: string;
  /** Plan reviews: the files of the request. Ticked images go on the Azure DevOps tickets when the plan is approved. */
  attachments: Attachment[]; attached_ids: string[] | null; attach_result: string;
}
export interface QuestionView { question: string; assumption: string; learns: string }
export interface DecisionBody { decision: "approve" | "send_back" | "dismiss"; tickets?: number[]; attach?: string[]; answers?: string[]; note?: string; edited_body?: string; meaning?: string; where?: string }

export interface Link { type: "approval" | "agent" | "ticket" | "release" | "source"; label: string; ref: string; url: string | null }
export interface TimelineEvent { at: string | null; who: string; what: string; tickets: WorkItemRef[] }
export interface RequestView {
  id: string; title: string; type: string; type_label: string; source: string; requester: string;
  created_at: string; updated_at: string; stage: number; stage_label: string; flow: string[]; complete: boolean;
  closed: boolean; status: string; kind: Kind; desc: string; links: Link[]; timeline: TimelineEvent[];
  triage: TriageInfo | null;
  attachments: Attachment[];
  /** Work items analyst-agent created or linked for this request. */
  tickets: WorkItemRef[];
  /** What the agent did / is doing on this request, newest last. */
  activity: ActivityEvent[];
  /** The agent is working on this request at this moment. */
  working_now: boolean;
}

// Triage: what inbox-agent read and pushed, and the Human's first review
export type RequestType = "feature" | "bug" | "change";
export interface TriageInfo {
  status: string; suggested_type: string; confidence: string; reason: string; question: string; summary: string;
  requester_email: string; source_url: string | null; can_draft_reply: boolean; merged_into: string | null; related: string[];
  triaged_by: string | null; triaged_at: string | null; note: string; draft_ids: string[];
}
export interface TriageItem {
  id: string; category: "request" | "message"; status: string; title: string; summary: string; text: string;
  source: string; source_label: string; source_url: string | null; requester: string; requester_email: string;
  received_at: string | null; created_at: string; suggested_type: string; type: string; confidence: string; reason: string;
  question: string; can_draft_reply: boolean; draft_ids: string[]; note: string; triaged_by: string | null; triaged_at: string | null;
  attachments: number;
}
export interface TriageCounts { requests: number; messages: number }
export type ScriptKind = "query" | "function" | "index" | "schema" | "data_fix" | "pipeline" | "migration";
export interface TriageBody {
  action: "send" | "merge" | "dismiss" | "draft_reply" | "make_request";
  type?: RequestType; merge_into?: string; note?: string; instructions?: string;
  /** send: "analyst" (analyst-agent, needs a type) or "data" (data-agent: SQL queries, functions, indexes, schema changes, data fixes). */
  target?: "analyst" | "data"; database?: string; script_kind?: ScriptKind;
  /** migration only: the database the tables are copied FROM (`database` is where they go). */
  source_database?: string;
}
/** The databases data-agent knows: which logins exist for each (never connection strings). */
export interface DataDatabase { name: string; kind: string; description: string; read: boolean; sandbox: boolean; staging: boolean; production: boolean }
export interface DataDatabasesView { databases: DataDatabase[]; apply_enabled: boolean; require_staging: boolean; available: boolean; note: string }
export type ReferenceKind = "internal" | "external";
export interface NewRequestBody { kind: "verbal" | "reference"; title: string; text: string; requester: string; reference_kind: ReferenceKind; reference_app: string }
/** Internal apps a reference ask can point at (analyst-agent's allowed reference apps; only cloned ones can be picked). */
export interface ReferenceAppsView { apps: { name: string; cloned: boolean; folder: string }[]; available: boolean; note: string }
export interface ReleaseView { id: string; changes: string; stage: number; status: string; kind: Kind; note: string; approval_id: string | null; stages: string[] }
export interface Kpi {
  key: string; label: string; value: string; trend: string; trend_good: boolean | null; how: string;
  definition: string; formula: string; params: string[]; source: string; better: string;
}
export interface KpiGroup { agent_id: string; name: string; kind: string; initial: string; kpis: Kpi[] }
export interface KpisOut { overall: Kpi[]; by_agent: KpiGroup[] }
export interface LogEntry { at: string; agent_id: string; who: string; event: string; result: string; result_kind: Kind; by: string; comment: string; tickets: WorkItemRef[] }
export interface Overview { summary: { label: string; value: string }[]; agents: AgentSummary[]; tools: AgentSummary[]; mode: string }

// Agent settings: mirrors ConfigFieldView / AgentConfigView (and the agents' GET /config)
export type ConfigValue = string | number | boolean | null;
export interface ConfigField {
  key: string; env_var: string; group: string; label: string; help: string; kind: "edit" | "secret" | "readonly"; restart: boolean;
  info: { what?: string; why?: string; how?: string; impact?: string };
  type: "bool" | "int" | "float" | "choice" | "path" | "text"; options: string[]; source: "ui" | "env" | "default";
  value: ConfigValue; default: ConfigValue; env_value: ConfigValue; is_set: boolean; updated_by: string; updated_at: string;
}
export interface AgentConfig { agent: string; overrides_enabled: boolean; groups: string[]; fields: ConfigField[]; changed: string[] }
