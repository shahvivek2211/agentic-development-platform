export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "—";
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 60) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  if (h < 24) return m % 60 ? `${h} h ${m % 60} min` : `${h} h`;
  const d = Math.floor(h / 24);
  return d === 1 ? "1 day" : `${d} days`;
}

export function clock(iso: string | null | undefined, now = new Date()): string {
  if (!iso) return "—";
  const d = new Date(iso);
  const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  if (d.toDateString() === now.toDateString()) return `Today ${hm}`;
  const y = new Date(now); y.setDate(y.getDate() - 1);
  if (d.toDateString() === y.toDateString()) return `Yesterday ${hm}`;
  return `${d.toLocaleDateString([], { day: "numeric", month: "short" })} ${hm}`;
}

export function took(sec: number | null | undefined): string {
  if (sec == null) return "—";
  if (sec < 60) return `${sec} s`;
  const m = Math.round(sec / 60);
  if (m < 60) return `${m} min`;
  return m % 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${Math.floor(m / 60)} h`;
}

export const STATUS_LABEL: Record<string, string> = {
  running: "Running", waiting: "Waiting for Human", idle: "Idle", paused: "Paused", error: "Error", done: "Done",
};

/** Label and chip colour for a decided approval. */
export const VERDICT_LABEL: Record<string, string> = { approved: "Approved", answered: "Answered", sent_back: "Rework requested", dismissed: "Dismissed" };
/** `sent_back` means "Rework requested" for a plan, but "Rejected" for a glossary term or a reply draft. */
export const verdictLabel = (status: string, kind?: string): string =>
  status === "sent_back" && (kind === "term" || kind === "lesson" || kind === "draft") ? "Rejected" : VERDICT_LABEL[status] ?? status;
export const verdictKind = (v: string): "waiting" | "idle" | "done" =>
  ["sent_back", "Sent back", "Rework requested"].includes(v) ? "waiting" : ["dismissed", "Dismissed", "Rejected"].includes(v) ? "idle" : "done";

/** One line about a running agent: "Planning REQ-1 · Title · since 12:00 · another run queued". */
export function runLine(run: { running: boolean; queued_next: boolean; started_at: string | null; current: string | null; current_title: string | null } | null | undefined,
                        now = new Date(), verb = "Planning"): string {
  if (!run?.running) return "";
  const what = run.current ? `${verb} ${run.current}${run.current_title ? ` · ${run.current_title}` : ""}` : "Running";
  return `${what} · since ${clock(run.started_at, now).replace(/^Today /, "")}${run.queued_next ? " · another run queued" : ""}`;
}

/** Label for the plan approval button: "Approve and create all 3 tickets" / "Approve and create 1 of 3 tickets". */
export function approveTicketsLabel(picked: number, total: number): string {
  if (total === 0) return "Approve";
  if (picked === total) return total === 1 ? "Approve and create the ticket" : `Approve and create all ${total} tickets`;
  return `Approve and create ${picked} of ${total} tickets`;
}

/** Reference asks: an external app is given by its link. True for an http(s) URL with a host. */
export function isAppLink(value: string): boolean {
  try {
    const u = new URL(value.trim());
    return (u.protocol === "https:" || u.protocol === "http:") && !!u.hostname;
  } catch { return false; }
}

/** Only http(s) links from an agent are ever rendered as links (never javascript: or file paths). */
export function safeLink(url: string | null | undefined): string | null {
  return url && isAppLink(url) ? url.trim() : null;
}

/** "#3085" for a work item id; older records may already say "AB#3085" or "#3085". */
export function workItemNumber(id: string): string {
  const s = String(id ?? "").trim();
  return s.includes("#") ? `#${s.slice(s.lastIndexOf("#") + 1)}` : `#${s}`;
}

/** "4 s", "1 min 12 s", "2 h 5 min" between two times (to = now when null). */
export function duration(from: string | null | undefined, to?: string | null, now = Date.now()): string {
  if (!from) return "";
  const s = Math.max(0, Math.round(((to ? new Date(to).getTime() : now) - new Date(from).getTime()) / 1000));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return s % 60 ? `${m} min ${s % 60} s` : `${m} min`;
  return m % 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${Math.floor(m / 60)} h`;
}

/** The label a step shows: an LLM step reads "Thinking…" while it runs and "Thought for 9 s" when done, like a chat UI. */
export function activityLabel(e: { kind: string; text: string; status: string; at: string; ended_at: string | null }, now = Date.now()): string {
  if (e.kind === "think" && e.text === "Thinking") {
    if (e.status === "active") return "Thinking…";
    if (e.status === "error") return "Thinking stopped";
    return `Thought for ${duration(e.at, e.ended_at, now)}`;
  }
  return e.status === "active" ? `${e.text}…` : e.text;
}

/** The step going on now, if any (the last active one). */
export function currentStep<T extends { status: string }>(events: T[] | null | undefined): T | null {
  for (let i = (events?.length ?? 0) - 1; i >= 0; i--) if (events![i].status === "active") return events![i];
  return null;
}

/** What is missing for a data-agent migration (copy tables between two databases); "" when the choice is fine or is not a migration. */
export function migrationProblem(kind: string, from: string, into: string): string {
  if (kind !== "migration") return "";
  if (!from || !into) return "A migration needs both databases: where the tables are copied from and where they go.";
  if (from === into) return "A migration copies between two different databases.";
  return "";
}

/** Button label when answering a batch of agent questions. */
export function answersLabel(answered: number, total: number, agent = "analyst-agent"): string {
  if (total <= 1) return answered ? "Send answer" : `Send: use ${agent}'s assumption`;
  if (answered === 0) return `Send: use all of ${agent}'s assumptions`;
  return answered === total ? `Send all ${total} answers` : `Send answers (${answered} of ${total} answered)`;
}

/** Attachments: the same rules the API enforces (2 MB, 6 files; images, txt, csv, pdf, docx, xlsx). The API checks the content again. */
export const ATTACH_MAX_BYTES = 2 * 1024 * 1024;
export const ATTACH_MAX_FILES = 6;
export const ATTACH_ACCEPT = ".png,.jpg,.jpeg,.gif,.webp,.txt,.md,.csv,.tsv,.log,.pdf,.docx,.xlsx";
const ATTACH_EXT = new Set(ATTACH_ACCEPT.replace(/\./g, "").split(","));

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** Why a file cannot be attached (plain words), or "" when it can. */
export function attachmentProblem(f: { name: string; size: number }, already = 0): string {
  const ext = f.name.includes(".") ? f.name.split(".").pop()!.toLowerCase() : "";
  if (already >= ATTACH_MAX_FILES) return `A request can have at most ${ATTACH_MAX_FILES} files.`;
  if (/^(mp4|mov|avi|mkv|webm|m4v)$/.test(ext)) return `${f.name} is a video. Video is not supported yet: describe the steps or attach screenshots.`;
  if (/^(doc|xls)$/.test(ext)) return `${f.name} is an old Office file. Save it as .docx or .xlsx.`;
  if (!ATTACH_EXT.has(ext)) return `${f.name}: attach an image (png, jpg, gif, webp) or a txt, csv, pdf, docx or xlsx file.`;
  if (f.size === 0) return `${f.name} is empty.`;
  if (f.size > ATTACH_MAX_BYTES) return `${f.name} is ${formatBytes(f.size)}; the limit is 2 MB. Attach a smaller or cropped file.`;
  return "";
}
