"use client";

import Link from "next/link";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { PageHeader } from "@/components/shell";
import { Avatar, ErrorBox, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import type { Kpi, KpisOut } from "@/lib/types";

const GAP = 8;     // between the ⓘ button and the tooltip
const MARGIN = 12; // kept free at the window edges

/**
 * Where the tooltip goes: below the ⓘ button if it fits, otherwise above it, otherwise on the side with more room
 * (then it scrolls inside). It is `fixed`, so the page's scroll area and the card edges never cut it off.
 */
function useTipPosition(open: boolean) {
  const btn = useRef<HTMLButtonElement>(null);
  const tip = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number; maxHeight: number } | null>(null);
  const place = useCallback(() => {
    const b = btn.current?.getBoundingClientRect();
    const t = tip.current;
    if (!b || !t) return;
    const vw = window.innerWidth, vh = window.innerHeight;
    const w = t.offsetWidth, h = t.scrollHeight;
    const below = vh - b.bottom - GAP - MARGIN, above = b.top - GAP - MARGIN;
    const down = h <= below || (h > above && below >= above);
    const room = down ? below : above;
    const height = Math.min(h, room);
    const top = down ? b.bottom + GAP : b.top - GAP - height;
    const left = Math.min(Math.max(MARGIN, b.right - w), vw - w - MARGIN);
    setPos({ top, left, maxHeight: room });
  }, []);
  useLayoutEffect(() => { if (open) place(); else setPos(null); }, [open, place]);
  useEffect(() => {
    if (!open) return;
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true); // the page scrolls inside <main>, so listen in the capture phase
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true); };
  }, [open, place]);
  return { btn, tip, pos };
}

function KpiTile({ k }: { k: Kpi }) {
  const [open, setOpen] = useState(false);
  const { btn, tip, pos } = useTipPosition(open);
  const trendColor = k.trend_good === null ? "text-on-surface-variant" : k.trend_good ? "text-primary" : "text-error";
  return (
    <div className="relative flex flex-col gap-1 rounded-xl bg-surface-variant p-4">
      <span className="flex items-center gap-2">
        <span className="flex-1 text-sm font-medium text-on-surface-variant">{k.label}</span>
        <button ref={btn} onClick={() => setOpen(!open)} onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)} onFocus={() => setOpen(true)} onBlur={() => setOpen(false)}
          aria-label={`How “${k.label}” is calculated`} className="-m-2 flex h-10 w-10 items-center justify-center rounded-full border-0 bg-transparent text-primary">
          <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="9" /><path d="M12 11v6M12 7.5v.5" /></svg>
        </button>
      </span>
      <span className="text-[32px] leading-10">{k.value}</span>
      <span className={`text-xs font-medium ${trendColor}`}>{k.trend} vs previous 30 days</span>
      <span className="text-xs text-on-surface-variant">{k.how}</span>
      {open && (
        <div ref={tip} role="tooltip" style={pos ? { top: pos.top, left: pos.left, maxHeight: pos.maxHeight } : { top: 0, left: 0, visibility: "hidden" }}
          className="pointer-events-none fixed z-50 flex w-[380px] max-w-[calc(100vw-24px)] flex-col gap-3 overflow-y-auto rounded-xl bg-surface px-4 py-3 text-sm shadow-menu">
          <div className="flex flex-col gap-0.5"><span className="text-xs font-medium tracking-wide text-on-surface-variant">DEFINITION</span><span>{k.definition}</span></div>
          <div className="flex flex-col gap-1"><span className="text-xs font-medium tracking-wide text-on-surface-variant">FORMULA</span><code className="block rounded-lg bg-surface-variant px-3 py-2 font-mono text-[13px] leading-5">{k.formula}</code></div>
          <div className="flex flex-col gap-1"><span className="text-xs font-medium tracking-wide text-on-surface-variant">PARAMETERS</span>
            <ul className="m-0 flex list-disc flex-col gap-0.5 pl-[18px]"><li>Period: last 30 days; trend compares with the 30 days before</li>{k.params.map((p) => <li key={p}>{p}</li>)}</ul></div>
          <dl className="m-0 grid grid-cols-[96px_minmax(0,1fr)] gap-x-3 gap-y-1"><dt className="text-on-surface-variant">Data from</dt><dd className="m-0">{k.source}</dd><dt className="text-on-surface-variant">Better when</dt><dd className="m-0">{k.better}</dd></dl>
        </div>
      )}
    </div>
  );
}

export default function KpisPage() {
  const { data, error } = useApi<KpisOut>("kpis", 60000);
  return (
    <>
      <PageHeader title="KPIs" sub="How each agent is performing, for management" />
      <p className="m-0 text-sm text-on-surface-variant">Last 30 days, compared with the 30 days before. Select ⓘ on any number to see its definition, formula and parameters.</p>
      {error && <ErrorBox message={error.message} />}
      {!data && !error && <Loading />}
      {data && (
        <>
          <section aria-label="Across all agents" className="flex flex-col gap-3">
            <h2 className="m-0 text-base font-medium">Across all agents</h2>
            <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-3">{data.overall.map((k) => <KpiTile key={k.key} k={k} />)}</div>
          </section>
          <section aria-label="By agent" className="flex flex-col gap-3">
            <h2 className="m-0 text-base font-medium">By agent</h2>
            {data.by_agent.map((g) => (
              <div key={g.agent_id} className="grid grid-cols-1 items-start gap-4 rounded-2xl border border-outline-variant bg-surface p-4 md:grid-cols-[200px_repeat(2,minmax(0,1fr))]">
                <Link href={`/agents/${g.agent_id}`} className="flex items-center gap-3 text-on-surface"><Avatar initial={g.initial} /><span className="flex flex-col"><span className="text-base font-medium leading-6">{g.name}</span><span className="text-sm text-on-surface-variant">{g.kind}</span></span></Link>
                {g.kpis.map((k) => <KpiTile key={k.key} k={k} />)}
              </div>
            ))}
          </section>
        </>
      )}
    </>
  );
}
