import type { ReactNode } from "react";
import { safeLink, workItemNumber } from "@/lib/format";
import type { Kind, WorkItemRef } from "@/lib/types";

const CHIP: Record<Kind, string> = {
  running: "bg-primary-container text-on-primary-container",
  waiting: "bg-tertiary-container text-on-tertiary-container",
  idle: "bg-divider text-on-surface-variant",
  paused: "bg-divider text-on-surface",
  error: "bg-error-container text-on-error-container",
  done: "bg-secondary-container text-on-secondary-container",
};
const DOT: Record<string, string> = { running: "bg-primary", waiting: "bg-tertiary", paused: "bg-outline", idle: "bg-outline-variant", error: "bg-error", done: "bg-primary" };

export const dotClass = (k: string) => DOT[k] ?? "bg-outline-variant";

export function Chip({ kind, children }: { kind: Kind; children: ReactNode }) {
  return <span className={`inline-flex h-6 items-center whitespace-nowrap rounded-lg px-2.5 text-xs font-medium ${CHIP[kind]}`}>{children}</span>;
}

export function Tag({ children }: { children: ReactNode }) {
  return <span className="inline-flex h-6 items-center rounded-lg bg-surface-variant px-2.5 text-xs font-medium text-on-surface">{children}</span>;
}

export function Avatar({ initial, size = 40 }: { initial: string; size?: number }) {
  return (
    <span aria-hidden="true" style={{ width: size, height: size, fontSize: size * 0.4 }}
      className="inline-flex flex-none items-center justify-center rounded-full bg-primary-container font-medium text-on-primary-container">{initial}</span>
  );
}

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`rounded-xl border border-outline-variant bg-surface p-4 ${className}`}>{children}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-xl bg-surface-variant p-8 text-center text-base text-on-surface-variant">{children}</div>;
}

export function Loading() {
  return <div role="status" className="p-8 text-center text-sm text-on-surface-variant">Loading…</div>;
}

export function ErrorBox({ message }: { message: string }) {
  return <div role="alert" className="rounded-xl bg-error-container p-4 text-sm text-on-error-container">{message}</div>;
}

export function FilledButton({ children, className = "", ...p }: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button {...p} className={`h-10 rounded-full bg-primary px-6 text-sm font-medium text-on-primary disabled:opacity-50 ${className}`}>{children}</button>;
}

export function OutlinedButton({ children, className = "", ...p }: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button {...p} className={`h-10 rounded-full border border-outline bg-transparent px-6 text-sm font-medium text-primary disabled:opacity-50 ${className}`}>{children}</button>;
}

export function FilterChips<T extends string>({ label, options, value, onChange }: { label: string; options: { id: T; label: string }[]; value: T; onChange: (v: T) => void }) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap gap-2">
      {options.map((o) => (
        <button key={o.id} aria-pressed={value === o.id} onClick={() => onChange(o.id)}
          className={`h-8 rounded-lg px-3 text-sm font-medium ${value === o.id ? "bg-secondary-container text-on-secondary-container" : "border border-outline text-on-surface-variant"}`}>{o.label}</button>
      ))}
    </div>
  );
}

export function Tabs<T extends string>({ label, tabs, value, onChange }: { label: string; tabs: { id: T; label: string }[]; value: T; onChange: (v: T) => void }) {
  return (
    <div role="tablist" aria-label={label} className="flex border-b border-outline-variant">
      {tabs.map((t) => (
        <button key={t.id} role="tab" aria-selected={value === t.id} onClick={() => onChange(t.id)}
          className={`h-12 border-b-[3px] px-4 text-sm font-medium ${value === t.id ? "border-primary text-primary" : "border-transparent text-on-surface-variant"}`}>{t.label}</button>
      ))}
    </div>
  );
}

export const ChevronRight = () => (
  <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" style={{ stroke: "var(--color-on-surface-variant)" }} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M9 6l6 6-6 6" /></svg>
);

/** `live` = what the agent is doing right now on the current step ("Reading src/x.py…"); shown under that step. */
export function StepList({ steps, at, status, live }: { steps: { name: string; detail: string }[]; at: number; status: Kind; live?: string | null }) {
  return (
    <ol className="m-0 flex list-none flex-col p-0">
      {steps.map((st, i) => {
        const done = i < at, now = i === at;
        const human = /^Human/.test(st.detail) || (now && status === "waiting");
        const bg = done ? "bg-primary text-on-primary border-primary" : now ? (human && status !== "paused" ? "bg-tertiary text-on-tertiary border-tertiary" : "bg-primary-container text-on-primary-container border-primary-container") : "bg-surface text-on-surface-variant border-outline";
        const label = done ? "Done" : now ? (status === "paused" ? "Paused" : human ? "Waiting for Human" : live ? "Working now" : status === "idle" ? "Queued" : "In progress") : "Next";
        return (
          <li key={i} className="flex items-stretch gap-4">
            <span className="flex w-6 flex-col items-center">
              <span className={`flex h-6 w-6 items-center justify-center rounded-full border text-xs font-medium ${bg}`}>{done ? "✓" : i + 1}</span>
              {i < steps.length - 1 && <span className={`min-h-4 w-0.5 flex-1 ${done ? "bg-primary" : "bg-outline-variant"}`} />}
            </span>
            <span className="flex flex-1 flex-col gap-0.5 pb-4">
              <span className="text-sm font-medium">{st.name}</span>
              <span className="text-sm text-on-surface-variant">{st.detail}</span>
              {now && live && (
                <span role="status" className="mt-1 flex items-center gap-2 text-sm font-medium text-primary">
                  <span aria-hidden="true" className="h-3 w-3 flex-none animate-spin rounded-full border-2 border-primary border-t-transparent" />{live}
                </span>
              )}
            </span>
            <span className="text-xs leading-5 text-on-surface-variant">{label}</span>
          </li>
        );
      })}
    </ol>
  );
}

/** A work item id ("#3085") that opens the item in Azure DevOps in a new tab. Plain text when there is no web link
 *  (analyst-agent's local test mode). Clicks do not reach a clickable row around it. */
export function WorkItemLink({ item, withTitle = false, className = "" }: { item: Pick<WorkItemRef, "id" | "title" | "url" | "type">; withTitle?: boolean; className?: string }) {
  const href = safeLink(item.url);
  const text = <><span className="font-medium">{workItemNumber(item.id)}</span>{withTitle && item.title ? <span> {item.title}</span> : null}</>;
  const tip = `${item.type ? `${item.type} ` : ""}${workItemNumber(item.id)}${item.title ? `: ${item.title}` : ""}`;
  if (!href) return <span title={`${tip} (no Azure DevOps link: local test mode)`} className={className}>{text}</span>;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" title={`${tip} · opens Azure DevOps in a new tab`} onClick={(e) => e.stopPropagation()}
      className={`inline-flex items-baseline gap-0.5 text-primary underline underline-offset-2 ${className}`}>
      {text}<span className="sr-only"> (opens Azure DevOps in a new tab)</span>
      <svg aria-hidden="true" className="ml-0.5 self-center" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" /></svg>
    </a>
  );
}

/** "#3085 · #3086" as links, for lists, timelines and the run log. */
export function WorkItemLinks({ items, className = "" }: { items: WorkItemRef[]; className?: string }) {
  if (!items.length) return null;
  return (
    <span className={`inline-flex flex-wrap items-center gap-x-2 gap-y-1 ${className}`}>
      {items.map((w) => <WorkItemLink key={`${w.action}${w.id}`} item={w} />)}
    </span>
  );
}
