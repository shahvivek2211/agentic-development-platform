"use client";

import Link from "next/link";
import { useState } from "react";
import { PageHeader } from "@/components/shell";
import { SendToDataAgent } from "@/components/send-to-data-agent";
import { useToast } from "@/components/toast";
import { Chip, Empty, ErrorBox, FilledButton, Loading, OutlinedButton, Tabs, Tag } from "@/components/ui";
import { post, refreshAll, useApi } from "@/lib/api";
import { ago, clock } from "@/lib/format";
import type { RequestType, RequestView, TriageBody, TriageCounts, TriageItem } from "@/lib/types";

const TYPES: { id: RequestType; label: string }[] = [
  { id: "feature", label: "Feature" },
  { id: "bug", label: "Bug" },
  { id: "change", label: "Change" },
];
const DONE_LABEL: Record<string, string> = {
  sent: "Sent to analyst-agent", merged: "Merged", dismissed: "Dismissed", replying: "Reply drafted", converted: "Made a request",
};

/** Triage: the quick first review of everything inbox-agent read. One click per item. */
export default function TriagePage() {
  const [tab, setTab] = useState<"request" | "message" | "done">("request");
  const { data: counts } = useApi<TriageCounts>("triage/counts", 10000);
  const path = tab === "done" ? "triage?state=done" : `triage?category=${tab}`;
  const { data, error } = useApi<TriageItem[]>(path, 10000);
  return (
    <>
      <PageHeader title="Triage" sub="inbox-agent read these. Confirm each request and send it to analyst-agent (features, bugs, changes) or to data-agent (SQL: queries, functions, indexes, data fixes), or decide what to do with each email." />
      <Tabs label="Triage" value={tab} onChange={setTab} tabs={[
        { id: "request", label: `Requests${counts ? ` (${counts.requests})` : ""}` },
        { id: "message", label: `Emails${counts ? ` (${counts.messages})` : ""}` },
        { id: "done", label: "Done" },
      ]} />
      {error && <ErrorBox message={error.message} />}
      {!data && !error && <Loading />}
      {data && data.length === 0 && (
        <Empty>{tab === "request" ? "No requests waiting. inbox-agent pushes new ones as she reads email and Teams." : tab === "message" ? "No emails waiting." : "Nothing triaged yet."}</Empty>
      )}
      {data && data.length > 0 && (
        <div className="flex flex-col gap-3">
          {tab === "done" ? data.map((it) => <DoneRow key={it.id} it={it} />)
            : data.map((it) => it.category === "request" ? <RequestCard key={it.id} it={it} others={data.filter((x) => x.id !== it.id)} /> : <MessageCard key={it.id} it={it} />)}
        </div>
      )}
      <p className="m-0 text-xs text-on-surface-variant">
        inbox-agent never replies on her own. A reply is drafted only when you click Draft reply, and sent only after you approve it in Approvals.
      </p>
    </>
  );
}

function useAct(id: string) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  async function act(body: TriageBody, done: string) {
    setBusy(true);
    try {
      await post(`triage/${encodeURIComponent(id)}`, body);
      toast(done);
      await refreshAll();
    } catch (e) {
      toast(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }
  return { busy, act };
}

function Header({ it }: { it: TriageItem }) {
  return (
    <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
      <div className="flex min-w-0 flex-[1_1_320px] flex-col gap-0.5">
        <h2 className="m-0 text-base font-medium leading-6">{it.title}</h2>
        <span className="text-sm text-on-surface-variant">
          {it.requester || "Unknown sender"}{it.requester_email ? ` · ${it.requester_email}` : ""} · {ago(it.received_at || it.created_at)} ago{it.attachments > 0 ? ` · ${it.attachments} file${it.attachments === 1 ? "" : "s"} attached` : ""}
        </span>
      </div>
      <span className="flex items-center gap-2"><Tag>{it.source_label}</Tag><span className="text-xs text-on-surface-variant">{it.id}</span></span>
    </div>
  );
}

function Original({ it }: { it: TriageItem }) {
  return (
    <details className="text-sm">
      <summary className="cursor-pointer text-primary">Show the original</summary>
      <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded-lg bg-surface-variant p-3 font-sans text-sm">{it.text || it.summary}</pre>
      {it.source_url && <a href={it.source_url} target="_blank" rel="noreferrer" className="text-primary">Open in {it.source_label}</a>}
    </details>
  );
}

function DraftBox({ it, onDone }: { it: TriageItem; onDone: () => void }) {
  const [text, setText] = useState("");
  const { busy, act } = useAct(it.id);
  return (
    <div className="flex flex-col gap-2 rounded-lg bg-surface-variant p-3">
      <label htmlFor={`ins-${it.id}`} className="text-sm font-medium">What should the reply say? (optional)</label>
      <textarea id={`ins-${it.id}`} value={text} onChange={(e) => setText(e.target.value)} rows={2}
        placeholder="e.g. Say we added it to the to-do list" className="rounded-lg border border-outline bg-surface p-2 text-sm" />
      <div className="flex gap-2">
        <FilledButton disabled={busy} onClick={() => act({ action: "draft_reply", instructions: text }, "inbox-agent is drafting the reply. It will wait in Approvals.").then(onDone)}>
          Ask inbox-agent to draft
        </FilledButton>
        <OutlinedButton onClick={onDone}>Cancel</OutlinedButton>
      </div>
    </div>
  );
}

function RequestCard({ it, others }: { it: TriageItem; others: TriageItem[] }) {
  const [type, setType] = useState<RequestType | "">((["feature", "bug", "change"].includes(it.type || it.suggested_type) ? it.type || it.suggested_type : "") as RequestType | "");
  const [mode, setMode] = useState<"" | "merge" | "dismiss" | "draft">("");
  const [target, setTarget] = useState("");
  const [note, setNote] = useState("");
  const { busy, act } = useAct(it.id);
  const { data: sent } = useApi<RequestView[]>(mode === "merge" ? "requests" : null, 60000);
  const targets = [
    ...others.map((o) => ({ id: o.id, title: o.title, where: "in triage" })),
    ...(sent ?? []).filter((r) => r.triage?.status === "sent" && !r.closed).map((r) => ({ id: r.id, title: r.title, where: r.type === "data" ? "with data-agent" : "with analyst-agent" })),
  ];
  const lowConfidence = it.confidence === "low" || !it.suggested_type;
  return (
    <article aria-label={it.title} className="flex flex-col gap-3 rounded-xl border border-outline-variant bg-surface p-4">
      <Header it={it} />
      {it.summary && <p className="m-0 text-sm">{it.summary}</p>}
      <p className="m-0 text-xs text-on-surface-variant">
        inbox-agent: {it.suggested_type ? `${it.suggested_type} (${it.confidence || "medium"} confidence)` : "no type suggested"}{it.reason ? ` · ${it.reason}` : ""}
      </p>
      {it.question && <div role="note" className="rounded-lg bg-tertiary-container p-3 text-sm text-on-tertiary-container">inbox-agent is unsure: {it.question}</div>}
      <Original it={it} />
      <div className="flex flex-wrap items-center gap-2">
        <div role="radiogroup" aria-label="Type" className="flex overflow-hidden rounded-full border border-outline">
          {TYPES.map((t) => (
            <button key={t.id} role="radio" aria-checked={type === t.id} onClick={() => setType(t.id)}
              className={`h-10 px-4 text-sm font-medium ${type === t.id ? "bg-secondary-container text-on-secondary-container" : "text-on-surface-variant"}`}>
              {type === t.id ? "✓ " : ""}{t.label}{it.suggested_type === t.id ? " *" : ""}
            </button>
          ))}
        </div>
        <FilledButton disabled={busy || !type} onClick={() => type && act({ action: "send", type }, `Sent to analyst-agent as ${type}.`)}>Send to analyst-agent</FilledButton>
        <SendToDataAgent id={it.id} disabled={busy} suggested={it.suggested_type === "data"} />
        <OutlinedButton disabled={busy} onClick={() => setMode(mode === "merge" ? "" : "merge")}>Merge…</OutlinedButton>
        {it.can_draft_reply && <OutlinedButton disabled={busy} onClick={() => setMode(mode === "draft" ? "" : "draft")}>Draft reply</OutlinedButton>}
        <button disabled={busy} onClick={() => setMode(mode === "dismiss" ? "" : "dismiss")} className="h-10 px-3 text-sm font-medium text-on-surface-variant">Dismiss</button>
      </div>
      {it.suggested_type && <span className="text-xs text-on-surface-variant">* inbox-agent&apos;s suggestion{lowConfidence ? ". Check the type before sending." : ""}</span>}
      {mode === "merge" && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg bg-surface-variant p-3">
          <label htmlFor={`m-${it.id}`} className="text-sm font-medium">Same as</label>
          <select id={`m-${it.id}`} value={target} onChange={(e) => setTarget(e.target.value)} className="h-10 min-w-0 flex-[1_1_280px] rounded-lg border border-outline bg-surface px-2 text-sm">
            <option value="">Choose a request…</option>
            {targets.map((t) => <option key={t.id} value={t.id}>{t.id} · {t.title} ({t.where})</option>)}
          </select>
          <FilledButton disabled={busy || !target} onClick={() => act({ action: "merge", merge_into: target }, `Merged into ${target}.`)}>Merge</FilledButton>
        </div>
      )}
      {mode === "dismiss" && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg bg-surface-variant p-3">
          <label htmlFor={`d-${it.id}`} className="sr-only">Reason (optional)</label>
          <input id={`d-${it.id}`} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Reason (optional)" className="h-10 min-w-0 flex-[1_1_280px] rounded-lg border border-outline bg-surface px-2 text-sm" />
          <FilledButton disabled={busy} onClick={() => act({ action: "dismiss", note }, "Dismissed.")}>Dismiss</FilledButton>
        </div>
      )}
      {mode === "draft" && <DraftBox it={it} onDone={() => setMode("")} />}
    </article>
  );
}

function MessageCard({ it }: { it: TriageItem }) {
  const [mode, setMode] = useState<"" | "draft">("");
  const { busy, act } = useAct(it.id);
  const replying = it.status === "replying";
  return (
    <article aria-label={it.title} className="flex flex-col gap-3 rounded-xl border border-outline-variant bg-surface p-4">
      <Header it={it} />
      {it.summary && <p className="m-0 text-sm">{it.summary}</p>}
      {it.reason && <p className="m-0 text-xs text-on-surface-variant">inbox-agent: not product work · {it.reason}</p>}
      <Original it={it} />
      {replying && (
        <div role="note" className="text-sm">
          <Chip kind="waiting">Reply drafted</Chip> <Link href="/approvals" className="text-primary">Review it in Approvals</Link> before anything is sent.
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {it.can_draft_reply && !replying && <FilledButton disabled={busy} onClick={() => setMode(mode === "draft" ? "" : "draft")}>Draft reply</FilledButton>}
        <OutlinedButton disabled={busy} onClick={() => act({ action: "make_request" }, "Moved to Requests.")}>It&apos;s a request</OutlinedButton>
        <button disabled={busy} onClick={() => act({ action: "dismiss" }, replying ? "Done." : "Dismissed.")} className="h-10 px-3 text-sm font-medium text-on-surface-variant">
          {replying ? "Mark done" : "Dismiss"}
        </button>
      </div>
      {mode === "draft" && <DraftBox it={it} onDone={() => setMode("")} />}
    </article>
  );
}

function DoneRow({ it }: { it: TriageItem }) {
  const label = it.status === "sent" ? (it.type === "data" ? "Sent to data-agent" : `Sent to analyst-agent as ${it.type}`) : DONE_LABEL[it.status] ?? it.status;
  const body = (
    <>
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="truncate text-base font-medium leading-6">{it.title}</span>
        <span className="text-sm text-on-surface-variant">{it.source_label} · {it.triaged_by ?? "—"} · {clock(it.triaged_at)}{it.note ? ` · “${it.note}”` : ""}</span>
      </span>
      <Chip kind={it.status === "sent" ? "done" : "idle"}>{label}</Chip>
    </>
  );
  return it.category === "request"
    ? <Link href={`/requests/${it.id}`} className="flex items-center gap-3 rounded-xl border border-outline-variant bg-surface p-4 text-on-surface">{body}</Link>
    : <div className="flex items-center gap-3 rounded-xl border border-outline-variant bg-surface p-4">{body}</div>;
}
