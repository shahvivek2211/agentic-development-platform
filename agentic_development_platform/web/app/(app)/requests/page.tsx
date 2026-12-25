"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { PageHeader } from "@/components/shell";
import { ChevronRight, Chip, Empty, ErrorBox, FilterChips, Loading, Tag, WorkItemLinks } from "@/components/ui";
import { useApi } from "@/lib/api";
import { ago } from "@/lib/format";
import type { RequestView } from "@/lib/types";

const FILTERS = ["all", "feature", "change", "bug", "data"].map((k) => ({ id: k, label: k === "all" ? "All" : k[0].toUpperCase() + k.slice(1) }));

export default function RequestsPage() {
  const [type, setType] = useState("all");
  const { data, error } = useApi<RequestView[]>(`requests?type=${type}`, 15000);
  const router = useRouter();
  const cols = "grid grid-cols-[96px_minmax(0,3fr)_110px_160px_minmax(0,2fr)_minmax(96px,1fr)_96px_24px] items-center gap-4";
  return (
    <>
      <PageHeader title="Requests" sub="Every ask, from triage to the update for the requester" />
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex-[1_1_400px]"><FilterChips label="Filter by type" options={FILTERS} value={type} onChange={setType} /></div>
        <Link href="/requests/new" className="inline-flex h-14 items-center gap-3 rounded-2xl bg-primary-container pl-4 pr-5 text-sm font-medium text-on-primary-container shadow-fab">
          <svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M12 5v14M5 12h14" /></svg>New request
        </Link>
      </div>
      {error && <ErrorBox message={error.message} />}
      {!data && !error && <Loading />}
      {data && data.length === 0 && <Empty>No requests{type !== "all" ? ` of this type` : ""} yet.</Empty>}
      {data && data.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-outline-variant bg-surface">
          <div className="min-w-[1040px]">
            <div aria-hidden="true" className={`${cols} px-4 py-3 text-sm font-medium text-on-surface-variant`}><span>ID</span><span>Request</span><span>Type</span><span>Source</span><span>Where it is</span><span>Tickets</span><span>Updated</span><span /></div>
            {data.map((r) => (
              // A row, not a button: the ticket ids inside are links to Azure DevOps (a link inside a button is invalid HTML).
              // The title is the keyboard way in; a click anywhere else on the row opens the request too.
              <div key={r.id} onClick={() => router.push(`/requests/${r.id}`)} className={`${cols} w-full cursor-pointer border-t border-divider px-4 py-3 text-left text-sm hover:bg-surface-variant/40`}>
                <span className="truncate text-on-surface-variant">{r.id}</span>
                <span className="flex min-w-0 flex-col gap-0.5"><Link href={`/requests/${r.id}`} onClick={(e) => e.stopPropagation()} aria-label={`Open ${r.id}: ${r.title}`} className="truncate text-base font-medium leading-6 text-on-surface no-underline">{r.title}</Link><span className="text-on-surface-variant">{r.requester}</span></span>
                <span><Tag>{r.type_label}</Tag></span>
                <span className="text-on-surface-variant">{r.source}</span>
                <span className="flex flex-col gap-1"><span><Chip kind={r.kind}>{r.complete ? "Done" : r.stage_label}</Chip></span><span className="text-on-surface-variant">{r.status}</span></span>
                <span className="min-w-0">{r.tickets.length > 0 ? <WorkItemLinks items={r.tickets} /> : <span className="text-on-surface-variant">—</span>}</span>
                <span className="text-on-surface-variant">{ago(r.updated_at)}</span>
                <ChevronRight />
              </div>
            ))}
          </div>
        </div>
      )}
      <p className="m-0 text-xs text-on-surface-variant">
        inbox-agent reads email, Teams chats and channels, meeting transcripts and the Excel intake sheet, and every request gets one record here.
        New ones wait in <Link href="/triage" className="text-primary">Triage</Link> until a Human sends them to analyst-agent (features, bugs, changes) or data-agent (SQL queries, functions, indexes, data fixes).
      </p>
    </>
  );
}
