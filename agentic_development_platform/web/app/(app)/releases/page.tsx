"use client";

import Link from "next/link";
import { PageHeader } from "@/components/shell";
import { Chip, Empty, ErrorBox, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import type { ReleaseView } from "@/lib/types";

export default function ReleasesPage() {
  const { data, error } = useApi<ReleaseView[]>("releases", 15000);
  return (
    <>
      <PageHeader title="Releases" sub="From merged change to production, with Human approval" />
      {error && <ErrorBox message={error.message} />}
      {!data && !error && <Loading />}
      {data && data.length === 0 && <Empty>No release tool is connected yet. Releases appear here once coding-agent, testing-agent and the Release tool are registered.</Empty>}
      {data?.map((rl) => (
        <div key={rl.id} className="flex flex-col gap-4 rounded-xl border border-outline-variant bg-surface p-4">
          <div className="flex flex-wrap items-center gap-3">
            <span className="flex flex-[1_1_280px] flex-col gap-0.5"><span className="text-base font-medium">Release {rl.id}</span><span className="text-sm text-on-surface-variant">{rl.changes}</span></span>
            <Chip kind={rl.kind}>{rl.status}</Chip>
            {rl.approval_id && <Link href={`/approvals/${encodeURIComponent(rl.approval_id)}`} className="inline-flex h-10 items-center rounded-full bg-primary px-6 text-sm font-medium text-on-primary">Review approval</Link>}
          </div>
          <ol aria-label="Release stages" className="m-0 grid list-none grid-cols-7 gap-2 p-0">
            {rl.stages.map((n, i) => (
              <li key={n} className="flex flex-col gap-1.5">
                <span aria-hidden="true" className={`block h-1.5 rounded-sm ${i < rl.stage ? "bg-primary" : i === rl.stage ? "bg-tertiary" : "bg-divider"}`} />
                <span className="text-xs font-medium">{n}</span>
              </li>
            ))}
          </ol>
          <span className="text-sm text-on-surface-variant">{rl.note}</span>
        </div>
      ))}
    </>
  );
}
