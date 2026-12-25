"use client";

import Link from "next/link";
import { PageHeader } from "@/components/shell";
import { Card, Chip, Avatar, Loading, ErrorBox, dotClass } from "@/components/ui";
import { useApi } from "@/lib/api";
import { activityLabel, ago, currentStep, runLine, STATUS_LABEL } from "@/lib/format";
import type { AgentSummary, Overview } from "@/lib/types";

function AgentCard({ a }: { a: AgentSummary }) {
  const step = a.run?.running ? currentStep(a.run.activity) : null;
  const label = (t: AgentSummary["tasks"][number]) =>
    a.run?.running && a.run.current === t.ref ? "Working now" : t.status === "idle" ? "Queued" : STATUS_LABEL[t.status];
  return (
    <Link href={`/agents/${a.id}`} className={`flex flex-col gap-3 rounded-xl p-4 text-on-surface ${a.is_agent ? "border border-outline-variant bg-surface" : "bg-surface-variant"}`}>
      <span className="flex w-full items-center gap-3">
        <Avatar initial={a.initial} />
        <span className="flex flex-1 flex-col">
          <span className="text-base font-medium leading-6">{a.name}</span>
          <span className="text-sm text-on-surface-variant">{a.kind}</span>
        </span>
        <Chip kind={a.status}>{STATUS_LABEL[a.status]}</Chip>
      </span>
      {a.run?.running && (
        <span role="status" className="flex items-center gap-2 rounded-lg bg-primary-container px-3 py-2 text-sm text-on-primary-container">
          <span aria-hidden="true" className="h-2 w-2 flex-none animate-pulse rounded-full bg-primary" />
          <span className="flex min-w-0 flex-1 flex-col"><span className="truncate">{runLine(a.run, undefined, a.id === "data" ? "Investigating" : "Planning")}</span>{step && <span className="truncate font-medium">Now: {activityLabel(step)}</span>}</span>
        </span>
      )}
      {a.is_agent && (
        <span className="flex w-full items-center gap-2">
          <span className="flex-1 text-xs font-medium text-on-surface-variant">{a.tasks.length} of {a.max_slots} tasks in parallel</span>
          <span aria-hidden="true" className="flex gap-1">
            {Array.from({ length: a.max_slots }, (_, i) => (
              <span key={i} className={`h-2 w-5 rounded ${i < a.tasks.length ? dotClass(a.tasks[i].status) : "bg-divider"}`} />
            ))}
          </span>
        </span>
      )}
      <span className="flex w-full flex-col gap-1.5">
        {a.connected ? a.tasks.length === 0 ? <span className="text-sm text-on-surface-variant">Nothing in progress</span> : a.tasks.map((t) => (
          <span key={t.ref} className="flex items-center gap-2 text-sm">
            <span aria-hidden="true" className={`h-2 w-2 flex-none rounded ${dotClass(t.status)}`} />
            <span className="min-w-0 flex-1 truncate">{t.title}</span>
            <span className="whitespace-nowrap text-xs text-on-surface-variant">{label(t)}</span>
          </span>
        )) : <span className="text-sm text-error">Not reachable. Check the agent is running and its URL and key.</span>}
      </span>
      <span className="flex flex-wrap gap-4 text-xs text-on-surface-variant">
        <span>Last: {a.last_title ? `${a.last_title.split(" · ")[0]}, ${ago(a.last_at)} ago` : "—"}</span>
        <span>Next: {a.next_title ? a.next_title.split(" · ")[0] : "—"}</span>
      </span>
    </Link>
  );
}

export default function OverviewPage() {
  const { data, error } = useApi<Overview>("overview", (d) => (d?.agents.some((x) => x.run?.running) ? 2500 : 10000));
  return (
    <>
      <PageHeader title="Agentic Development Platform" sub="Past, current and upcoming work for every agent and tool" />
      {error && <ErrorBox message={error.message} />}
      {!data && !error && <Loading />}
      {data && (
        <>
          {data.mode === "demo" && <div role="note" className="rounded-xl bg-tertiary-container p-3 text-sm text-on-tertiary-container">Demo data. Set FACTORY_MODE=live on the API to read the real analyst-agent and inbox-agent.</div>}
          <section aria-label="Summary" className="grid grid-cols-2 gap-4 lg:grid-cols-5">
            {data.summary.map((s) => {
              const href = { "Waiting for triage": "/triage", "Waiting for Human": "/approvals" }[s.label];
              const inner = (
                <>
                  <span className="text-sm font-medium text-on-surface-variant">{s.label}</span>
                  <span className="text-[32px] leading-10">{s.value}</span>
                </>
              );
              return href
                ? <Link key={s.label} href={href} className="flex flex-col gap-1 rounded-xl bg-surface-variant p-4 text-on-surface">{inner}</Link>
                : <div key={s.label} className="flex flex-col gap-1 rounded-xl bg-surface-variant p-4">{inner}</div>;
            })}
          </section>
          <section aria-label="Agents" className="flex flex-col gap-4">
            <h2 className="m-0 text-base font-medium">Agents</h2>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">{data.agents.map((a) => <AgentCard key={a.id} a={a} />)}</div>
          </section>
          {data.tools.length > 0 && (
            <section aria-label="Shared tools" className="flex flex-col gap-4">
              <h2 className="m-0 text-base font-medium">Shared tools</h2>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">{data.tools.map((a) => <AgentCard key={a.id} a={a} />)}</div>
            </section>
          )}
          <Card className="bg-surface-variant text-sm text-on-surface-variant">More agents (coding-agent, testing-agent, data-agent) and shared tools appear here once they are registered.</Card>
        </>
      )}
    </>
  );
}
