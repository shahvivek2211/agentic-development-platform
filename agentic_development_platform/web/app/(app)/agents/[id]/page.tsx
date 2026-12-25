"use client";

import Link from "next/link";
import { use, useState } from "react";
import { ActivityFeed } from "@/components/activity";
import { PageHeader } from "@/components/shell";
import { Chip, Empty, ErrorBox, FilledButton, Loading, OutlinedButton, StepList, Tabs, dotClass } from "@/components/ui";
import { useToast } from "@/components/toast";
import { post, refreshAll, useApi } from "@/lib/api";
import { activityLabel, clock, currentStep, runLine, STATUS_LABEL, took } from "@/lib/format";
import type { AgentDetail, RunResult } from "@/lib/types";

const ROLES: Record<string, string> = { dev: "Developer", qa: "QA", ba: "BA", de: "Data Engineer" };

export default function AgentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: a, error } = useApi<AgentDetail>(`agents/${id}`, (d) => (d?.run?.running ? 2000 : 10000));  // faster while it runs
  const [tab, setTab] = useState<"now" | "past" | "next">("now");
  const [ti, setTi] = useState(0);
  const [draft, setDraft] = useState("");
  const toast = useToast();

  if (error) return <><PageHeader title="Agent" back={{ href: "/", label: "Back to overview" }} /><ErrorBox message={error.message} /></>;
  if (!a) return <Loading />;
  const t = a.tasks[Math.min(ti, a.tasks.length - 1)];
  const step = a.run?.running ? currentStep(a.run.activity) : null;  // what the agent is doing this second
  const working = (ref: string) => !!a.run?.running && a.run.current === ref;
  const steps = (ref: string) => (a.run?.activity ?? []).filter((e) => e.request_id === ref);

  async function act(fn: () => Promise<unknown>, ok: string) {
    try { await fn(); toast(ok); refreshAll(); } catch (e) { toast((e as Error).message); }
  }
  async function runNow() {
    try { const r = await post<RunResult>(`agents/${id}/run`); toast(r.note || (r.started ? `Run started for ${a!.name}` : "Run queued")); refreshAll(); }
    catch (e) { toast((e as Error).message); }
  }
  const send = () => { const text = draft.trim(); if (!text) return; setDraft(""); act(() => post(`agents/${id}/instructions`, { text }), "Instruction logged"); };

  return (
    <>
      <PageHeader title={a.name} sub={a.kind} back={{ href: "/", label: "Back to overview" }} />
      <div className="flex flex-wrap items-start gap-6 min-[1100px]:min-h-0 min-[1100px]:flex-1 min-[1100px]:shrink! min-[1100px]:flex-nowrap">
        <section aria-label="Agent state" className="flex min-w-0 flex-[999_1_560px] flex-col gap-4 *:shrink-0 min-[1100px]:h-full min-[1100px]:overflow-y-auto min-[1100px]:pb-1 min-[1100px]:pr-2">
          <div className="flex flex-wrap items-center gap-3">
            <Chip kind={a.status}>{STATUS_LABEL[a.status]}</Chip>
            <span className="flex-1 text-sm text-on-surface-variant">{a.kind}{a.roles.length ? ` · for ${a.roles.map((r) => ROLES[r] ?? r).join(", ")}` : ""}</span>
            <OutlinedButton onClick={() => act(() => post(`agents/${id}/pause`, { paused: !a.paused }), a.paused ? `${a.name} resumed` : `${a.name} paused`)}>{a.paused ? "Resume" : "Pause"}</OutlinedButton>
            <FilledButton disabled={a.paused || !a.connected || !!a.run?.queued_next} onClick={runNow}
              title={a.run?.running ? "A run is going: another run starts as soon as it finishes" : undefined}>
              {a.run?.queued_next ? "Run queued" : a.run?.running ? "Run again after this" : "Run now"}
            </FilledButton>
          </div>
          {a.run?.running && (
            <div role="status" className="flex items-center gap-3 rounded-xl bg-primary-container p-3 text-sm text-on-primary-container">
              <span aria-hidden="true" className="h-2.5 w-2.5 flex-none animate-pulse rounded-full bg-primary" />
              <span className="flex min-w-0 flex-1 flex-col"><span>{a.name} is running: {runLine(a.run, undefined, a.id === "data" ? "Investigating" : "Planning")}</span>{step && <span className="font-medium">Now: {activityLabel(step)}</span>}</span>
              {a.run.current && <Link href={`/requests/${encodeURIComponent(a.run.current)}`} className="text-sm font-medium text-primary underline">Open request</Link>}
            </div>
          )}
          {a.run && !a.run.running && (
            <p className="m-0 text-sm text-on-surface-variant">
              {a.name} is not running right now{a.run.last_finished_at ? ` (last run finished ${clock(a.run.last_finished_at)})` : ""}. Her steps show live while she runs; Run now starts a run.
            </p>
          )}
          {a.paused && <p className="m-0 text-xs text-on-surface-variant">Paused here stops runs started from Agentic Development Platform. The agent’s own schedule keeps its timing until the agent gets a pause switch.</p>}
          {!a.connected && <ErrorBox message={`${a.name} is not reachable. Check that it is running and that its URL and API key are set.`} />}
          <Tabs label="Time" value={tab} onChange={setTab} tabs={[{ id: "now", label: "Now" }, { id: "past", label: "Past" }, { id: "next", label: "Next" }]} />

          {tab === "now" && (!t ? <Empty>{a.name} has nothing in progress.</Empty> : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <span className="mr-2 text-sm text-on-surface-variant">{a.tasks.length} of {a.max_slots} slots in use</span>
                <div role="tablist" aria-label="Tasks running in parallel" className="flex flex-wrap gap-2">
                  {a.tasks.map((x, i) => (
                    <button key={x.ref} role="tab" aria-selected={i === ti} onClick={() => setTi(i)}
                      className={`inline-flex h-8 items-center gap-2 rounded-lg px-3 text-sm font-medium ${i === ti ? "bg-secondary-container text-on-secondary-container" : "border border-outline text-on-surface-variant"}`}>
                      <span aria-hidden="true" className={`h-2 w-2 rounded ${dotClass(x.status)}`} />{x.title.split(" · ")[0].slice(0, 28)}
                    </button>
                  ))}
                  {Array.from({ length: Math.max(0, a.max_slots - a.tasks.length) }, (_, i) => <span key={i} className="inline-flex h-8 items-center rounded-lg border border-dashed border-outline px-3 text-sm text-on-surface-variant">Free slot</span>)}
                </div>
              </div>
              <div className="flex flex-col gap-4 rounded-xl border border-outline-variant bg-surface p-4">
                <div className="flex flex-col gap-1">
                  <span className="text-xs font-medium tracking-wide text-on-surface-variant">TASK {Math.min(ti, a.tasks.length - 1) + 1} OF {a.tasks.length}</span>
                  <span className="text-base font-medium">{t.title}</span>
                  <span className="text-sm text-on-surface-variant">Started {clock(t.started)}</span>
                </div>
                <StepList steps={t.steps} at={t.at} status={a.paused ? "paused" : t.status}
                  live={working(t.ref) ? (step && step.request_id === t.ref ? activityLabel(step) : "Working…") : null} />
                {a.run && (
                  <div className="flex flex-col gap-2 border-t border-divider pt-3">
                    <span className="text-xs font-medium tracking-wide text-on-surface-variant">{working(t.ref) ? `WHAT ${a.name.toUpperCase()} IS DOING NOW` : `${a.name.toUpperCase()}'S LAST STEPS`}</span>
                    <ActivityFeed events={steps(t.ref)} live={working(t.ref)} agent={a.name} compact={!working(t.ref)}
                      empty={`Nothing yet. ${a.name}'s steps appear here live while she works on this task: in her next run, or now with Run now above.`} />
                  </div>
                )}
                {t.approval_id && (
                  <div className="flex flex-wrap items-center gap-3 rounded-xl bg-tertiary-container p-3 text-on-tertiary-container">
                    <span className="flex-1 basis-60 text-sm">Waiting for a Human</span>
                    <Link href={`/approvals/${encodeURIComponent(t.approval_id)}`} className="inline-flex h-10 items-center rounded-full bg-primary px-6 text-sm font-medium text-on-primary">Review</Link>
                  </div>
                )}
                {t.external && <div className="rounded-xl bg-tertiary-container p-3 text-sm text-on-tertiary-container">{t.external}</div>}
              </div>
            </>
          ))}

          {tab === "past" && (a.past.length === 0 ? <Empty>No finished runs yet.</Empty> : (
            <div className="overflow-x-auto rounded-xl border border-outline-variant bg-surface">
              <table className="w-full min-w-[560px] border-collapse text-sm">
                <thead><tr className="text-left text-on-surface-variant">{["Run", "Task", "Result", "When", "Took"].map((h) => <th key={h} className="px-4 py-3 font-medium">{h}</th>)}</tr></thead>
                <tbody>{a.past.map((p) => (
                  <tr key={p.id} className="border-t border-divider">
                    <td className="px-4 py-3 text-on-surface-variant">{p.id.slice(0, 14)}</td><td className="px-4 py-3">{p.task}</td>
                    <td className="px-4 py-3"><Chip kind={p.result_kind}>{p.result}</Chip></td>
                    <td className="px-4 py-3 text-on-surface-variant">{clock(p.when)}</td><td className="px-4 py-3 text-on-surface-variant">{took(p.took_seconds)}</td>
                  </tr>))}</tbody>
              </table>
            </div>
          ))}

          {tab === "next" && (a.upcoming.length === 0 ? <Empty>Nothing queued. {a.name} runs on its own schedule.</Empty> : (
            <ul className="m-0 list-none rounded-xl border border-outline-variant bg-surface p-0">
              {a.upcoming.map((q, i) => (
                <li key={i} className="flex items-center gap-4 border-b border-divider px-4 py-3 last:border-b-0">
                  <span className="w-[72px] text-xs font-medium text-primary">{q.when}</span>
                  <span className="flex flex-1 flex-col"><span className="text-sm">{q.task}</span><span className="text-xs text-on-surface-variant">{q.source}</span></span>
                </li>))}
            </ul>
          ))}
        </section>

        {a.is_agent && (
          <aside aria-label="Message the agent" className="flex min-w-0 flex-[1_1_340px] flex-col gap-3 rounded-2xl bg-surface-variant p-4 lg:max-w-[420px] *:shrink-0 min-[1100px]:max-h-full">
            <h2 className="m-0 text-base font-medium">Message {a.name}</h2>
            <div className="flex max-h-[60vh] min-h-[280px] flex-col gap-2 overflow-y-auto min-[1100px]:max-h-none min-[1100px]:min-h-[120px] min-[1100px]:flex-1 min-[1100px]:shrink">
              {a.instructions.length === 0 && <p className="m-0 text-sm text-on-surface-variant">No instructions yet.</p>}
              {a.instructions.map((m, i) => <div key={i} className="max-w-[85%] self-end rounded-2xl bg-primary px-3 py-2 text-sm text-on-primary"><div>{m.text}</div><div className="mt-1 text-[11px] opacity-80">{m.by} · {clock(m.at)}</div></div>)}
            </div>
            <p className="m-0 text-xs text-on-surface-variant">Instructions are logged in the run log. Actions still pass the same Human gates.</p>
            <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); send(); }}>
              <label htmlFor="msg" className="sr-only">Message</label>
              <input id="msg" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Ask or give an instruction" className="h-12 min-w-0 flex-1 rounded border border-outline bg-surface px-4 text-base" />
              <button aria-label="Send message" className="flex h-12 w-12 items-center justify-center rounded-2xl bg-primary text-on-primary">
                <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M4 12l16-8-6 16-2-7-8-1z" /></svg>
              </button>
            </form>
          </aside>
        )}
      </div>
    </>
  );
}
