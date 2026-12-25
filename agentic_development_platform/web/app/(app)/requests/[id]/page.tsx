"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useState } from "react";
import { PageHeader } from "@/components/shell";
import { SendToDataAgent } from "@/components/send-to-data-agent";
import { ActivityFeed } from "@/components/activity";
import { AttachmentsCard } from "@/components/attachments";
import { useToast } from "@/components/toast";
import { Chip, ErrorBox, FilledButton, Loading, OutlinedButton, Tag, WorkItemLink, WorkItemLinks } from "@/components/ui";
import { post, refreshAll, useApi } from "@/lib/api";
import { clock, safeLink } from "@/lib/format";
import type { AgentDetail, RequestType, RequestView, RunResult, TriageBody, WorkItemRef } from "@/lib/types";

const TYPES: { id: RequestType; label: string }[] = [
  { id: "feature", label: "Feature" },
  { id: "bug", label: "Bug" },
  { id: "change", label: "Change" },
];

/** inbox-agent's suggestion and the Human's triage, with the same one-click actions as the Triage page. */
function TriagePanel({ r }: { r: RequestView }) {
  const t = r.triage!;
  const toast = useToast();
  const [type, setType] = useState<RequestType | "">((["feature", "bug", "change"].includes(r.type) ? r.type : t.suggested_type) as RequestType | "");
  const [mode, setMode] = useState<"" | "draft" | "dismiss">("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  async function act(body: TriageBody, done: string) {
    setBusy(true);
    try { await post(`triage/${encodeURIComponent(r.id)}`, body); toast(done); setMode(""); setText(""); await refreshAll(); }
    catch (e) { toast(e instanceof Error ? e.message : "Something went wrong"); }
    finally { setBusy(false); }
  }
  const open = t.status === "triage";
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-outline-variant bg-surface p-4">
      <h2 className="m-0 text-base font-medium">Triage</h2>
      <p className="m-0 text-sm text-on-surface-variant">
        inbox-agent: {t.suggested_type ? `${t.suggested_type} (${t.confidence || "medium"} confidence)` : "no type suggested"}{t.reason ? ` · ${t.reason}` : ""}
      </p>
      {t.question && <div role="note" className="rounded-lg bg-tertiary-container p-3 text-sm text-on-tertiary-container">inbox-agent is unsure: {t.question}</div>}
      {!open && (
        <p className="m-0 text-sm">
          {t.status === "sent" ? (r.type === "data" ? "Sent to data-agent" : `Sent to analyst-agent as ${r.type}`) : t.status === "merged" ? "Merged into " : t.status === "dismissed" ? "Dismissed" : t.status}
          {t.status === "merged" && t.merged_into && <Link href={`/requests/${t.merged_into}`} className="text-primary">{t.merged_into}</Link>}
          {t.triaged_by ? ` by ${t.triaged_by}, ${clock(t.triaged_at)}` : ""}{t.note ? ` · “${t.note}”` : ""}
        </p>
      )}
      {t.related.length > 0 && <p className="m-0 text-sm text-on-surface-variant">Merged into this request: {t.related.join(", ")}</p>}
      <div className="flex flex-wrap items-center gap-2">
        {open && (
          <>
            <div role="radiogroup" aria-label="Type" className="flex overflow-hidden rounded-full border border-outline">
              {TYPES.map((x) => (
                <button key={x.id} role="radio" aria-checked={type === x.id} onClick={() => setType(x.id)}
                  className={`h-10 px-4 text-sm font-medium ${type === x.id ? "bg-secondary-container text-on-secondary-container" : "text-on-surface-variant"}`}>
                  {type === x.id ? "✓ " : ""}{x.label}{t.suggested_type === x.id ? " *" : ""}
                </button>
              ))}
            </div>
            <FilledButton disabled={busy || !type} onClick={() => type && act({ action: "send", type }, `Sent to analyst-agent as ${type}.`)}>Send to analyst-agent</FilledButton>
            <SendToDataAgent id={r.id} disabled={busy} suggested={t.suggested_type === "data"} />
            <Link href="/triage" className="inline-flex h-10 items-center rounded-full border border-outline px-5 text-sm font-medium text-primary">Merge in Triage</Link>
          </>
        )}
        {t.can_draft_reply && <OutlinedButton disabled={busy} onClick={() => setMode(mode === "draft" ? "" : "draft")}>Draft reply</OutlinedButton>}
        {open && <button disabled={busy} onClick={() => setMode(mode === "dismiss" ? "" : "dismiss")} className="h-10 px-3 text-sm font-medium text-on-surface-variant">Dismiss</button>}
      </div>
      {open && t.suggested_type && <span className="text-xs text-on-surface-variant">* inbox-agent&apos;s suggestion</span>}
      {mode === "draft" && (
        <div className="flex flex-col gap-2 rounded-lg bg-surface-variant p-3">
          <label htmlFor="ins" className="text-sm font-medium">What should the reply say? (optional)</label>
          <textarea id="ins" rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. Say we added it to the to-do list" className="rounded-lg border border-outline bg-surface p-2 text-sm" />
          <div className="flex gap-2">
            <FilledButton disabled={busy} onClick={() => act({ action: "draft_reply", instructions: text }, "inbox-agent is drafting the reply. It will wait in Approvals.")}>Ask inbox-agent to draft</FilledButton>
            <OutlinedButton onClick={() => setMode("")}>Cancel</OutlinedButton>
          </div>
        </div>
      )}
      {mode === "dismiss" && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg bg-surface-variant p-3">
          <label htmlFor="why" className="sr-only">Reason (optional)</label>
          <input id="why" value={text} onChange={(e) => setText(e.target.value)} placeholder="Reason (optional)" className="h-10 min-w-0 flex-[1_1_240px] rounded-lg border border-outline bg-surface px-2 text-sm" />
          <FilledButton disabled={busy} onClick={() => act({ action: "dismiss", note: text }, "Dismissed.")}>Dismiss</FilledButton>
        </div>
      )}
      {t.can_draft_reply && <p className="m-0 text-xs text-on-surface-variant">inbox-agent never replies on her own: a draft waits in Approvals until you approve it.</p>}
    </div>
  );
}

/** Run now for the agent that owns the request (analyst-agent or data-agent), right on the request: same rules as the button on her page
 * (paused / not reachable / one run queued). */
function RunAgentButton({ agent, workingHere }: { agent: string; workingHere: boolean }) {
  const { data: a } = useApi<AgentDetail>(`agents/${agent}`, (d) => (d?.run?.running ? 4000 : 15000));
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  if (!a || workingHere) return null;  // she is already on this request: nothing to start
  const run = a.run;
  async function runNow() {
    setBusy(true);
    try { const res = await post<RunResult>(`agents/${agent}/run`); toast(res.note || (res.started ? `Run started for ${a!.name}` : "Run queued")); await refreshAll(); }
    catch (e) { toast(e instanceof Error ? e.message : "Something went wrong"); }
    finally { setBusy(false); }
  }
  const why = a.paused ? `${a.name} is paused (Resume on her page)` : !a.connected ? `${a.name} is not reachable` : run?.running ? "A run is going: another run starts as soon as it finishes" : undefined;
  return (
    <FilledButton disabled={busy || a.paused || !a.connected || !!run?.queued_next} onClick={runNow} title={why}>
      {run?.queued_next ? "Run queued" : run?.running ? "Run again after this" : "Run now"}
    </FilledButton>
  );
}

/** One created or linked work item in the Linked work panel: opens Azure DevOps in a new tab. */
function TicketCard({ w }: { w: WorkItemRef }) {
  const href = safeLink(w.url);
  const what = w.action === "linked" ? "Linked to existing" : "Created";
  const body = (
    <>
      <span className="flex flex-1 flex-col gap-0.5">
        <span className="text-xs font-medium text-primary">{w.type || "Ticket"} · {what}</span>
        <span className="text-sm"><span className="font-medium">#{w.id.replace(/^.*#/, "")}</span> {w.title}</span>
        {w.parent && <span className="text-xs text-on-surface-variant">Under {w.parent.type || "item"} <WorkItemLink item={w.parent} withTitle /></span>}
        {!href && <span className="text-xs text-on-surface-variant">No Azure DevOps link (analyst-agent is in local test mode)</span>}
      </span>
      {href && <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" style={{ stroke: "var(--color-on-surface-variant)" }} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" /></svg>}
    </>
  );
  const cls = "flex min-h-14 w-full items-center gap-3 rounded-xl border-0 bg-surface px-3 py-2 text-left no-underline text-on-surface";
  // The parent link inside is its own <a>, so the card itself is a div that opens the ticket (nested links are invalid).
  return href ? (
    <div role="link" tabIndex={0} aria-label={`${w.type || "Ticket"} #${w.id} ${w.title} (opens Azure DevOps in a new tab)`} className={`${cls} cursor-pointer`}
      onClick={() => window.open(href, "_blank", "noopener,noreferrer")}
      onKeyDown={(e) => { if (e.key === "Enter") window.open(href, "_blank", "noopener,noreferrer"); }}>{body}</div>
  ) : <div className={cls}>{body}</div>;
}

export default function RequestPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: r, error } = useApi<RequestView>(`requests/${encodeURIComponent(id)}`, (d) => (d?.working_now ? 2000 : d?.kind === "running" ? 4000 : 15000));
  const router = useRouter();
  if (error) return <><PageHeader title="Request" back={{ href: "/requests", label: "Back to requests" }} /><ErrorBox message={error.message} /></>;
  if (!r) return <Loading />;
  const go = (l: RequestView["links"][number]) => {
    if (l.type === "approval") router.push(`/approvals/${encodeURIComponent(l.ref)}`);
    else if (l.type === "agent") router.push(`/agents/${l.ref}`);
    else if (l.type === "release") router.push("/releases");
    else if (l.url) window.open(l.url, "_blank", "noopener");
  };
  // The agent that owns it now (not still in Triage): analyst-agent or data-agent.
  const owner = r.links.find((l) => l.type === "agent" && (l.ref === "analyst" || l.ref === "data"))?.ref;
  const ownerName = owner === "data" ? "data-agent" : "analyst-agent";
  const withAgent = !!owner;
  const kindLabel = { approval: "Approval", agent: "Agent or tool", ticket: "Ticket", release: "Release", source: "Original message" };
  return (
    <>
      <PageHeader title={`${r.id} · ${r.title}`} sub={`${r.type_label} request`} back={{ href: "/requests", label: "Back to requests" }} />
      <div className="flex flex-wrap items-start gap-6 min-[1100px]:min-h-0 min-[1100px]:flex-1 min-[1100px]:shrink! min-[1100px]:flex-nowrap">
        <section aria-label="Request" className="flex min-w-0 flex-[999_1_560px] flex-col gap-4 *:shrink-0 min-[1100px]:h-full min-[1100px]:overflow-y-auto min-[1100px]:pb-1 min-[1100px]:pr-2">
          <div className="flex flex-col gap-4 rounded-xl border border-outline-variant bg-surface p-4">
            <div className="flex flex-wrap items-center gap-2"><Tag>{r.type_label}</Tag><Chip kind={r.kind}>{r.complete ? "Done" : r.stage_label}</Chip><span className="text-sm text-on-surface-variant">{r.status}</span></div>
            <ol aria-label="Stages" className="m-0 flex list-none flex-wrap items-center gap-y-2 p-0">
              {r.flow.map((n, i) => {
                const dn = i < r.stage, nw = i === r.stage;
                const bg = dn ? "bg-primary text-on-primary border-primary" : nw ? (r.kind === "waiting" ? "bg-tertiary text-on-tertiary border-tertiary" : "bg-primary-container text-on-primary-container border-primary-container") : "bg-surface text-on-surface-variant border-outline";
                return (
                  <li key={n} className="flex items-center gap-2">
                    <span className={`flex h-6 w-6 flex-none items-center justify-center rounded-full border text-xs font-medium ${bg}`}>{dn ? "✓" : i + 1}</span>
                    <span className={`text-sm ${nw ? "font-bold" : ""} ${dn || nw ? "" : "text-on-surface-variant"}`}>{n}</span>
                    {i < r.flow.length - 1 && <span aria-hidden="true" className={`mx-2 h-0.5 w-8 ${dn ? "bg-primary" : "bg-outline-variant"}`} />}
                  </li>
                );
              })}
            </ol>
            <dl className="m-0 grid grid-cols-[140px_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
              <dt className="text-on-surface-variant">Requester</dt><dd className="m-0">{r.requester}</dd>
              <dt className="text-on-surface-variant">Came in through</dt><dd className="m-0">{r.source}</dd>
              <dt className="text-on-surface-variant">Logged</dt><dd className="m-0">{clock(r.created_at)}</dd>
              <dt className="text-on-surface-variant">Ask</dt><dd className="m-0 whitespace-pre-line">{r.desc || "—"}</dd>
              {r.tickets.length > 0 && <><dt className="text-on-surface-variant">Tickets</dt><dd className="m-0"><WorkItemLinks items={r.tickets} /></dd></>}
            </dl>
          </div>
          {r.triage && <TriagePanel r={r} />}
          <AttachmentsCard requestId={r.id} attachments={r.attachments ?? []} editable={r.triage?.status === "triage"} />
          {(r.working_now || r.activity.length > 0 || (withAgent && !r.closed)) && (
            <div className="flex flex-col gap-3 rounded-xl border border-outline-variant bg-surface p-4">
              <div className="flex flex-wrap items-center gap-3">
                <h2 className="m-0 flex-1 text-base font-medium">{r.working_now ? `What ${ownerName} is doing now` : `${ownerName}'s steps`}</h2>
                {owner && !r.closed && <RunAgentButton agent={owner} workingHere={r.working_now} />}
              </div>
              <ActivityFeed events={r.activity} live={r.working_now} agent={ownerName}
                empty={`Nothing to show yet. ${ownerName}'s steps (thinking, reading, searching, writing) appear here live while she works on this request: in her next run, or now if you click Run now.`} />
              {!r.working_now && <p className="m-0 text-xs text-on-surface-variant">Steps from {ownerName}&apos;s recent work on this request (kept until {ownerName} restarts). The timeline below is the permanent record.</p>}
            </div>
          )}
          <div className="flex flex-col gap-3 rounded-xl border border-outline-variant bg-surface p-4">
            <h2 className="m-0 text-base font-medium">Timeline</h2>
            <ol className="m-0 flex list-none flex-col p-0">
              {r.timeline.map((e, i) => (
                <li key={i} className="grid grid-cols-[110px_120px_minmax(0,1fr)] gap-4 border-t border-divider py-2 text-sm"><span className="text-on-surface-variant">{clock(e.at)}</span><span className="font-medium">{e.who}</span><span className="flex flex-col gap-1"><span>{e.what}</span>{e.tickets?.length > 0 && <WorkItemLinks items={e.tickets} />}</span></li>
              ))}
            </ol>
          </div>
        </section>
        <aside aria-label="Linked work" className="flex min-w-0 flex-[1_1_320px] flex-col gap-3 rounded-2xl bg-surface-variant p-4 lg:max-w-[420px] *:shrink-0 min-[1100px]:max-h-full min-[1100px]:overflow-y-auto">
          <h2 className="m-0 text-base font-medium">Linked work</h2>
          {r.links.length === 0 && r.tickets.length === 0 && <p className="m-0 text-sm text-on-surface-variant">Nothing linked yet.</p>}
          {r.tickets.map((w) => <TicketCard key={`${w.action}${w.id}`} w={w} />)}
          {r.links.filter((l) => l.type !== "ticket" || !r.tickets.length).map((l, i) => (
            <button key={i} onClick={() => go(l)} className="flex min-h-14 w-full items-center gap-3 rounded-xl border-0 bg-surface px-3 py-2 text-left">
              <span className="flex flex-1 flex-col gap-0.5"><span className="text-xs font-medium text-primary">{kindLabel[l.type]}</span><span className="text-sm">{l.label}</span></span>
              <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" style={{ stroke: "var(--color-on-surface-variant)" }} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M9 6l6 6-6 6" /></svg>
            </button>
          ))}
        </aside>
      </div>
    </>
  );
}
