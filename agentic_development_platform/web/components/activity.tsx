"use client";

import { useEffect, useRef, useState } from "react";
import { activityLabel, currentStep, duration } from "@/lib/format";
import type { ActivityEvent } from "@/lib/types";

/** Small icon per kind of step: thinking, reading, searching, Azure Boards, writing, waiting… */
const ICON: Record<string, string> = {
  think: "M9 18h6M10 21h4M12 3a6 6 0 0 0-4 10.5c.7.7 1 1.4 1 2.5h6c0-1.1.3-1.8 1-2.5A6 6 0 0 0 12 3z",
  read: "M4 5a2 2 0 0 1 2-2h8l6 6v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM14 3v6h6M8 13h8M8 17h5",
  list: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  search: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-5-5",
  tickets: "M4 4h16v16H4zM4 9h16M9 9v11",
  write: "M4 20h4L19 9l-4-4L4 16zM14 6l4 4",
  create: "M12 5v14M5 12h14",
  ask: "M12 17h.01M9.1 9a3 3 0 0 1 5.8 1c0 2-3 2.5-3 4M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z",
  wait: "M12 7v5l3 2M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z",
  review: "M9 12l2 2 4-4M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z",
  done: "M5 12l5 5 9-10",
  start: "M8 5l11 7-11 7z",
  error: "M12 8v5M12 16h.01M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z",
};

function Mark({ e }: { e: ActivityEvent }) {
  if (e.status === "active") {
    return <span aria-hidden="true" className="mt-0.5 h-4 w-4 flex-none animate-spin rounded-full border-2 border-primary border-t-transparent" />;
  }
  const color = e.status === "error" ? "var(--color-error)" : e.kind === "ask" || e.kind === "review" || e.kind === "wait" ? "var(--color-warn)" : "var(--color-primary)";
  return (
    <svg aria-hidden="true" className="mt-0.5 flex-none" width="16" height="16" viewBox="0 0 24 24" fill="none" style={{ stroke: color }} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d={ICON[e.status === "error" ? "error" : e.kind] ?? ICON.done} />
    </svg>
  );
}

/** Re-render every second while something is going on, so "Thinking… 12 s" counts up. */
function useNow(ticking: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [ticking]);
  return now;
}

/**
 * What the agent is doing, step by step, like a chat UI shows "Thinking…", "Reading file…", "Searching…".
 * `live` = the agent is working on this right now: a header with the current step and a running timer, newest step
 * at the bottom (kept in view). Otherwise the last steps are shown as a record, folded to the last few.
 */
export function ActivityFeed({ events, live, agent = "analyst-agent", empty, compact = false }: {
  events: ActivityEvent[]; live: boolean; agent?: string; empty?: string; compact?: boolean;
}) {
  const now = useNow(live || events.some((e) => e.status === "active"));
  const [all, setAll] = useState(false);
  const end = useRef<HTMLLIElement>(null);
  const cur = live ? currentStep(events) : null;
  const shown = all || live ? events : events.slice(-(compact ? 4 : 6));
  useEffect(() => { if (live) end.current?.scrollIntoView({ block: "nearest" }); }, [live, events.length]);

  if (!events.length) {
    return live
      ? <div role="status" className="flex items-center gap-3 rounded-xl bg-primary-container p-3 text-sm text-on-primary-container"><span aria-hidden="true" className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />{agent} is starting…</div>
      : empty ? <p className="m-0 text-sm text-on-surface-variant">{empty}</p> : null;
  }
  const started = live ? events.find((e) => e.kind === "start")?.at ?? events[0].at : null;
  return (
    <div className="flex flex-col gap-2">
      {live && (
        <div role="status" aria-live="polite" className="flex items-center gap-3 rounded-xl bg-primary-container px-3 py-2.5 text-sm text-on-primary-container">
          <span aria-hidden="true" className="h-2.5 w-2.5 flex-none animate-pulse rounded-full bg-primary" />
          <span className="min-w-0 flex-1"><span className="font-medium">{agent} is working</span>{cur ? <> · {activityLabel(cur, now)} <span className="text-xs opacity-80">{duration(cur.at, null, now)}</span></> : " · between steps"}</span>
          {started && <span className="whitespace-nowrap text-xs opacity-80">{duration(started, null, now)} so far</span>}
        </div>
      )}
      {!live && events.length > shown.length && (
        <button type="button" onClick={() => setAll(true)} className="self-start border-0 bg-transparent p-0 text-xs font-medium text-primary underline">
          Show all {events.length} steps
        </button>
      )}
      <ol aria-label={`${agent}'s steps`} className={`m-0 flex list-none flex-col p-0 ${live ? "max-h-[420px] overflow-y-auto" : ""}`}>
        {shown.map((e) => {
          const took = e.status !== "active" && e.ended_at ? duration(e.at, e.ended_at) : "";
          const thought = e.kind === "think" && e.detail && e.status !== "active";
          return (
            <li key={e.id} ref={e === shown[shown.length - 1] ? end : undefined} className="flex items-start gap-3 border-t border-divider py-2 first:border-t-0">
              <Mark e={e} />
              <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className={`text-sm ${e.status === "active" ? "font-medium text-on-surface" : e.status === "error" ? "text-error" : "text-on-surface"}`}>{activityLabel(e, now)}</span>
                {e.detail && (e.status !== "active" || e.kind !== "think") && (
                  <span className={`text-xs leading-5 text-on-surface-variant ${thought ? "italic" : ""}`}>{thought ? `“${e.detail}”` : e.detail}</span>
                )}
              </span>
              <span className="whitespace-nowrap text-xs leading-5 text-on-surface-variant">
                {e.status === "active" ? duration(e.at, null, now) : took && took !== "0 s" ? took : ""}
              </span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
