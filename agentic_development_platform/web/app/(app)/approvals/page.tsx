"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { PageHeader } from "@/components/shell";
import { Avatar, ChevronRight, Chip, Empty, ErrorBox, Loading, Tabs, Tag } from "@/components/ui";
import { useApi } from "@/lib/api";
import { ago, clock, verdictKind, verdictLabel } from "@/lib/format";
import type { ApprovalSummary } from "@/lib/types";

export default function ApprovalsPage() {
  const [tab, setTab] = useState<"waiting" | "decided">("waiting");
  const { data, error } = useApi<ApprovalSummary[]>(`approvals?status=${tab}`, 10000);
  const router = useRouter();
  const open = (id: string) => router.push(`/approvals/${encodeURIComponent(id)}`);
  const cols = "grid grid-cols-[minmax(0,3fr)_140px_160px_140px_150px_24px] items-center gap-4";
  return (
    <>
      <PageHeader title="Approvals" sub="Every Human gate in one queue" />
      <Tabs label="Approval status" value={tab} onChange={setTab} tabs={[{ id: "waiting", label: "Waiting for you" }, { id: "decided", label: "Decided" }]} />
      {error && <ErrorBox message={error.message} />}
      {!data && !error && <Loading />}
      {data && data.length === 0 && <Empty>{tab === "waiting" ? "Nothing is waiting for a Human right now." : "No decisions yet."}</Empty>}
      {data && data.length > 0 && (
        <>
          <div className="overflow-x-auto rounded-xl border border-outline-variant bg-surface">
            <div className="min-w-[900px]">
              <div aria-hidden="true" className={`${cols} px-4 py-3 text-sm font-medium text-on-surface-variant`}>
                <span>Approval</span><span>Asked by</span><span>Type</span><span>Who decides</span><span>{tab === "waiting" ? "Waiting" : "Decision"}</span><span />
              </div>
              {data.map((ap) => (
                <button key={ap.id} onClick={() => open(ap.id)} aria-label={`Review: ${ap.title}`} className={`${cols} w-full border-0 border-t border-divider bg-transparent px-4 py-3 text-left text-sm`}>
                  <span className="flex min-w-0 flex-col gap-0.5"><span className="truncate text-base font-medium leading-6">{ap.title}</span><span className="truncate text-on-surface-variant">{ap.detail}</span></span>
                  <span className="flex items-center gap-2"><Avatar initial={ap.initial} size={28} />{ap.agent_name}</span>
                  <span><Tag>{ap.type_label}</Tag></span>
                  <span className="text-on-surface-variant">{ap.role_label}</span>
                  <span className="flex min-w-0 flex-col gap-1">
                    {tab === "waiting" ? <span className="text-on-surface-variant">{ago(ap.requested_at)}</span> : <><Chip kind={verdictKind(verdictLabel(ap.status, ap.kind))}>{verdictLabel(ap.status, ap.kind)}</Chip><span className="text-xs text-on-surface-variant">{ap.decided_by} · {clock(ap.decided_at)}</span></>}
                  </span>
                  <ChevronRight />
                </button>
              ))}
            </div>
          </div>
          <p className="m-0 text-xs text-on-surface-variant">Open an approval to see the full details before you decide.</p>
        </>
      )}
    </>
  );
}
