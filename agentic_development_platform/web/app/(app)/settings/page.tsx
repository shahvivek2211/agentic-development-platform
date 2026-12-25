"use client";

import { useEffect, useId, useMemo, useState } from "react";
import { PageHeader } from "@/components/shell";
import { useToast } from "@/components/toast";
import { Card, ErrorBox, FilledButton, Loading, OutlinedButton, Tabs } from "@/components/ui";
import { post, useApi } from "@/lib/api";
import { changes, display, sourceLabel } from "@/lib/config";
import { clock } from "@/lib/format";
import type { AgentConfig, AgentSummary, ConfigField, ConfigValue } from "@/lib/types";

const input = "h-12 w-full rounded border border-outline bg-surface px-3 text-sm text-on-surface disabled:bg-surface-variant";
type Drafts = Record<string, string | boolean>;

export default function SettingsPage() {
  const { data: agents } = useApi<AgentSummary[]>("agents", 0);
  const list = (agents ?? []).filter((a) => a.is_agent);
  const [agentId, setAgentId] = useState("");
  const current = agentId || list[0]?.id || "";
  return (
    <>
      <PageHeader title="Settings" sub="How each agent runs. Values saved here override the agent's .env. Secrets stay in .env (Key Vault on Azure)." />
      {list.length > 1 && <Tabs label="Agent" tabs={list.map((a) => ({ id: a.id, label: a.name }))} value={current} onChange={setAgentId} />}
      {!agents && <Loading />}
      {current && <AgentSettings key={current} agent={list.find((a) => a.id === current)!} />}
    </>
  );
}

function AgentSettings({ agent }: { agent: AgentSummary }) {
  const toast = useToast();
  const { data, error, mutate } = useApi<AgentConfig>(`agents/${agent.id}/config`, 0);
  const [drafts, setDrafts] = useState<Drafts>({});
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [filter, setFilter] = useState("");
  useEffect(() => setDrafts({}), [data]);

  const fields = useMemo(() => data?.fields ?? [], [data]);
  const pending = useMemo(() => changes(fields, drafts), [fields, drafts]);
  const count = Object.keys(pending.values).length;
  const hasErrors = Object.keys(pending.errors).length > 0;

  async function save(values: Record<string, ConfigValue>) {
    setSaving(true); setSaveError("");
    try {
      const r = await post<AgentConfig>(`agents/${agent.id}/config`, { values });
      await mutate(r, { revalidate: false });
      const restart = r.fields.filter((f) => r.changed.includes(f.key) && f.restart);
      toast(r.changed.length === 0 ? "Nothing changed"
        : `Saved ${r.changed.length} setting${r.changed.length > 1 ? "s" : ""} for ${agent.name}` + (restart.length ? " · restart the agent to apply log level" : ""));
    } catch (e) {
      setSaveError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  if (error) return <ErrorBox message={`Could not load ${agent.name}'s settings: ${error.message}. Is ${agent.name} running?`} />;
  if (!data) return <Loading />;

  const q = filter.trim().toLowerCase();
  const match = (f: ConfigField) => !q || [f.label, f.env_var, f.help, f.group].some((t) => t.toLowerCase().includes(q));
  const editable = data.groups.map((g) => ({ g, items: fields.filter((f) => f.group === g && f.kind === "edit" && match(f)) })).filter((x) => x.items.length);
  const fixed = fields.filter((f) => f.kind !== "edit" && match(f));
  const missing = fields.filter((f) => f.kind === "secret" && !f.is_set);

  return (
    <div className="flex flex-col gap-4 pb-24">
      {!data.overrides_enabled && <ErrorBox message={`Saving is turned off for ${agent.name} (CONFIG_OVERRIDES_ENABLED=false in its .env). Values below come from .env only.`} />}
      {missing.length > 0 && (
        <div role="status" className="rounded-xl bg-tertiary-container p-4 text-sm text-on-tertiary-container">
          Not set in {agent.name}&apos;s .env: {missing.map((f) => f.env_var).join(", ")}. That is fine for the ones you do not use; add the others to .env and restart {agent.name}.
        </div>
      )}
      <input type="search" aria-label="Find a setting" placeholder="Find a setting" value={filter} onChange={(e) => setFilter(e.target.value)} className={`${input} max-w-md`} />

      {editable.map(({ g, items }) => (
        <Card key={g} className="flex flex-col gap-1">
          <h2 className="m-0 pb-2 text-base font-medium">{g}</h2>
          {items.map((f) => (
            <FieldRow key={f.key} f={f} draft={drafts[f.key]} error={pending.errors[f.key]} disabled={!data.overrides_enabled || saving}
              onChange={(v) => setDrafts({ ...drafts, [f.key]: v })} onReset={() => save({ [f.key]: null })} />
          ))}
        </Card>
      ))}

      {fixed.length > 0 && (
        <Card>
          <details>
            <summary className="cursor-pointer text-base font-medium">Secrets, startup and connection ({fixed.length}) · edit these in .env</summary>
            <table className="mt-3 w-full border-collapse text-sm">
              <tbody>{fixed.map((f) => (
                <tr key={f.key} className="border-t border-divider">
                  <td className="py-2 pr-4"><span className="flex items-center gap-1">{f.label}<InfoTip f={f} /></span><div className="font-mono text-xs text-on-surface-variant">{f.env_var}</div></td>
                  <td className="py-2 pr-4">{f.kind === "secret" ? "••••••" : display(f.value) || <span className="text-on-surface-variant">blank</span>}</td>
                  <td className="py-2 text-on-surface-variant">{sourceLabel(f)}</td>
                </tr>))}</tbody>
            </table>
          </details>
        </Card>
      )}

      {count > 0 || hasErrors || saveError ? (
        <div className="fixed bottom-20 left-4 right-4 z-30 flex flex-wrap items-center gap-3 rounded-xl border border-outline-variant bg-surface p-3 shadow-menu md:bottom-6 md:left-auto md:right-6">
          <span className="text-sm">{saveError ? <span role="alert" className="text-error">{saveError}</span>
            : hasErrors ? <span className="text-error">Fix the highlighted values</span> : `${count} unsaved change${count > 1 ? "s" : ""}`}</span>
          <OutlinedButton onClick={() => { setDrafts({}); setSaveError(""); }} disabled={saving}>Discard</OutlinedButton>
          <FilledButton onClick={() => save(pending.values)} disabled={saving || hasErrors || count === 0}>{saving ? "Saving…" : "Save"}</FilledButton>
        </div>
      ) : null}
    </div>
  );
}

function FieldRow({ f, draft, error, disabled, onChange, onReset }: {
  f: ConfigField; draft: string | boolean | undefined; error?: string; disabled: boolean;
  onChange: (v: string | boolean) => void; onReset: () => void;
}) {
  const id = `cfg-${f.key}`;
  const dirty = draft !== undefined;
  const value = draft ?? (f.type === "bool" ? Boolean(f.value) : display(f.value));
  return (
    <div className="grid gap-2 border-t border-divider py-3 first-of-type:border-t-0 md:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)] md:items-center md:gap-6">
      <div className="flex flex-col gap-0.5">
        <span className="flex items-center gap-1">
          <label htmlFor={id} className="text-sm font-medium">{f.label}{dirty && <span className="text-primary"> · edited</span>}</label>
          <InfoTip f={f} />
        </span>
        {f.help && <span className="text-xs text-on-surface-variant">{f.help}</span>}
        <span className="text-xs text-on-surface-variant">
          <span className="font-mono">{f.env_var}</span> · {sourceLabel(f)}
          {f.source === "ui" && f.updated_by && <> by {f.updated_by}{f.updated_at && `, ${clock(f.updated_at)}`}</>}
          {f.restart && " · needs restart"}
        </span>
      </div>
      <div className="flex flex-col gap-1">
        <div className="flex items-center gap-2">
          {f.type === "bool" ? (
            <label className="flex h-12 items-center gap-3 text-sm">
              <input id={id} type="checkbox" role="switch" checked={value as boolean} disabled={disabled} onChange={(e) => onChange(e.target.checked)} className="h-5 w-5 accent-[var(--color-primary)]" />
              {(value as boolean) ? "On" : "Off"}
            </label>
          ) : f.type === "choice" ? (
            <select id={id} value={value as string} disabled={disabled} onChange={(e) => onChange(e.target.value)} className={input}>
              {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
            </select>
          ) : (
            <input id={id} value={value as string} disabled={disabled} onChange={(e) => onChange(e.target.value)} aria-invalid={!!error}
              inputMode={f.type === "int" ? "numeric" : f.type === "float" ? "decimal" : undefined}
              placeholder={f.default !== null && f.default !== "" ? `Default: ${display(f.default)}` : ""}
              className={`${input} ${error ? "border-error" : ""} ${f.type === "path" ? "font-mono" : ""}`} />
          )}
          {f.source === "ui" && !dirty && (
            <button onClick={onReset} disabled={disabled} className="h-10 whitespace-nowrap rounded-full px-3 text-sm font-medium text-primary disabled:opacity-50"
              title={f.env_value !== null ? `Back to .env: ${display(f.env_value)}` : `Back to default: ${display(f.default)}`}>
              Use {f.env_value !== null ? ".env" : "default"}
            </button>
          )}
        </div>
        {error && <span role="alert" className="text-xs text-error">{error}</span>}
      </div>
    </div>
  );
}

const INFO_ROWS: [keyof ConfigField["info"], string][] = [["what", "What it is"], ["why", "Why it is needed"], ["how", "How it is used"], ["impact", "Impact of changing it"]];

/** (i) next to a setting: shows what / why / how / impact on hover, focus or tap. */
function InfoTip({ f }: { f: ConfigField }) {
  const [open, setOpen] = useState(false);
  const tipId = useId();
  const rows = INFO_ROWS.filter(([k]) => f.info?.[k]);
  if (rows.length === 0) return null;
  return (
    <span className="relative inline-flex" onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}>
      <button type="button" aria-label={`About ${f.label}`} aria-expanded={open} aria-describedby={open ? tipId : undefined}
        onClick={() => setOpen(true)} onFocus={() => setOpen(true)} onBlur={() => setOpen(false)}
        onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}
        className="flex h-6 w-6 items-center justify-center rounded-full text-on-surface-variant hover:bg-surface-variant">
        <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 8h.01" /></svg>
      </button>
      {open && (
        <span role="tooltip" id={tipId} className="fixed inset-x-4 bottom-24 z-40 grid max-h-[60vh] overflow-y-auto gap-x-6 sm:absolute sm:inset-x-auto sm:bottom-auto sm:left-0 sm:top-7 sm:max-h-none sm:w-[min(680px,calc(100vw-8rem))] gap-y-3 rounded-lg bg-inverse-surface px-4 py-3 text-left text-[13px] font-normal leading-5 text-inverse-on-surface shadow-menu sm:grid-cols-2">
          {rows.map(([k, title]) => (
            <span key={k} className="flex flex-col gap-0.5"><span className="text-xs font-medium text-inverse-primary">{title}</span><span>{f.info[k]}</span></span>
          ))}
        </span>
      )}
    </span>
  );
}
