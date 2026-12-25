"use client";

import { useState } from "react";
import { PageHeader } from "@/components/shell";
import { Chip, Empty, ErrorBox, FilterChips, Loading, WorkItemLinks } from "@/components/ui";
import { useApi } from "@/lib/api";
import { clock } from "@/lib/format";
import type { AgentSummary, LogEntry } from "@/lib/types";

export default function LogPage() {
  const [agent, setAgent] = useState("all");
  const [commentsOnly, setCommentsOnly] = useState(false);
  const { data: agents } = useApi<AgentSummary[]>("agents", 0);
  const { data, error } = useApi<LogEntry[]>(`log?agent=${agent}&comments_only=${commentsOnly}`, 15000);
  const options = [{ id: "all", label: "All" }, ...(agents ?? []).map((a) => ({ id: a.id, label: a.name }))];
  return (
    <>
      <PageHeader title="Run log" sub="Everything agents and tools did, newest first" />
      <div className="flex flex-wrap items-center gap-2">
        <FilterChips label="Filter by agent" options={options} value={agent} onChange={setAgent} />
        <span aria-hidden="true" className="mx-1 h-8 w-px bg-outline-variant" />
        <button aria-pressed={commentsOnly} onClick={() => setCommentsOnly(!commentsOnly)} className={`h-8 rounded-lg px-3 text-sm font-medium ${commentsOnly ? "bg-secondary-container text-on-secondary-container" : "border border-outline text-on-surface-variant"}`}>Comments only</button>
      </div>
      {error && <ErrorBox message={error.message} />}
      {!data && !error && <Loading />}
      {data && data.length === 0 && <Empty>Nothing logged yet.</Empty>}
      {data && data.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-outline-variant bg-surface">
          <table className="w-full min-w-[960px] border-collapse text-sm">
            <thead><tr className="text-left text-on-surface-variant">{["When", "Agent or tool", "Event", "Result", "By", "Comment"].map((h) => <th key={h} className="px-4 py-3 font-medium">{h}</th>)}</tr></thead>
            <tbody>{data.map((l, i) => (
              <tr key={i} className="border-t border-divider">
                <td className="whitespace-nowrap px-4 py-3 text-on-surface-variant">{clock(l.at)}</td><td className="px-4 py-3 font-medium">{l.who}</td><td className="px-4 py-3"><span className="flex flex-col gap-1"><span>{l.event}</span>{l.tickets?.length > 0 && <WorkItemLinks items={l.tickets} />}</span></td>
                <td className="px-4 py-3"><Chip kind={l.result_kind}>{l.result}</Chip></td><td className="px-4 py-3 text-on-surface-variant">{l.by}</td><td className="max-w-[360px] px-4 py-3">{l.comment}</td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
    </>
  );
}
