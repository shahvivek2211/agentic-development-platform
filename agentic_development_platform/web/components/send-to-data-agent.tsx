"use client";

import { useState } from "react";
import { useToast } from "@/components/toast";
import { FilledButton, OutlinedButton } from "@/components/ui";
import { post, refreshAll, useApi } from "@/lib/api";
import { migrationProblem } from "@/lib/format";
import type { DataDatabasesView, ScriptKind, TriageBody } from "@/lib/types";

export const SCRIPT_KINDS: { id: ScriptKind | ""; label: string }[] = [
  { id: "", label: "Let data-agent decide" },
  { id: "query", label: "Query" },
  { id: "function", label: "Function" },
  { id: "index", label: "Index" },
  { id: "schema", label: "Schema change" },
  { id: "data_fix", label: "Data fix" },
  { id: "pipeline", label: "Pipeline change" },
  { id: "migration", label: "Migration (copy tables between databases)" },
];

/** "Send to data-agent": the data engineer agent investigates with read-only logins and drafts SQL for review.
 * Nothing in any database changes until a Human approves the script in Approvals. Used on Triage and on the request page. */
export function SendToDataAgent({ id, disabled = false, suggested = false, onSent }: { id: string; disabled?: boolean; suggested?: boolean; onSent?: () => void }) {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [database, setDatabase] = useState("");
  const [sourceDb, setSourceDb] = useState("");
  const [kind, setKind] = useState<ScriptKind | "">("");
  const [busy, setBusy] = useState(false);
  const { data: dbs, error } = useApi<DataDatabasesView>(open ? "data/databases" : null, 60000);

  const problem = migrationProblem(kind, sourceDb, database);

  async function send() {
    if (problem) { toast(problem); return; }
    setBusy(true);
    try {
      const body: TriageBody = { action: "send", target: "data", database, script_kind: kind || undefined, source_database: kind === "migration" ? sourceDb : undefined };
      await post(`triage/${encodeURIComponent(id)}`, body);
      toast("Sent to data-agent. She investigates in her next run; the script waits for your review in Approvals.");
      setOpen(false);
      onSent?.();
      await refreshAll();
    } catch (e) {
      toast(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {/* inbox-agent thinks this is a data ask: make data-agent the main button (the Human still decides) */}
      {suggested ? (
        <FilledButton disabled={disabled || busy} aria-expanded={open} onClick={() => setOpen(!open)} title="inbox-agent suggests this is a data request: SQL queries, functions, indexes, schema changes and data fixes">
          Send to data-agent… *
        </FilledButton>
      ) : (
        <OutlinedButton disabled={disabled || busy} aria-expanded={open} onClick={() => setOpen(!open)} title="SQL queries, functions, indexes, schema changes and data fixes">
          Send to data-agent…
        </OutlinedButton>
      )}
      {open && (
        <div className="flex w-full basis-full flex-col gap-3 rounded-lg bg-surface-variant p-3">
          <p className="m-0 text-sm">
            data-agent only reads the databases (read-only logins) and drafts the SQL. She never runs anything that changes a database: you review her script in Approvals, and a person runs it.
          </p>
          <div className="flex flex-wrap items-end gap-3">
            {kind === "migration" && (
              <label htmlFor={`dita-src-${id}`} className="flex min-w-0 flex-[1_1_220px] flex-col gap-1 text-xs font-medium text-on-surface-variant">
                Copy from (source)
                <select id={`dita-src-${id}`} value={sourceDb} onChange={(e) => setSourceDb(e.target.value)} className="h-10 rounded-lg border border-outline bg-white px-2 text-sm text-on-surface">
                  <option value="">Pick the source database</option>
                  {(dbs?.databases ?? []).filter((d) => d.read).map((d) => <option key={d.name} value={d.name}>{d.name}{d.kind ? ` (${d.kind})` : ""}</option>)}
                </select>
              </label>
            )}
            <label htmlFor={`dita-db-${id}`} className="flex min-w-0 flex-[1_1_220px] flex-col gap-1 text-xs font-medium text-on-surface-variant">
              {kind === "migration" ? "Copy into (target)" : "Database (optional)"}
              <select id={`dita-db-${id}`} value={database} onChange={(e) => setDatabase(e.target.value)} className="h-10 rounded-lg border border-outline bg-white px-2 text-sm text-on-surface">
                <option value="">{kind === "migration" ? "Pick the target database" : "Let data-agent find out"}</option>
                {(dbs?.databases ?? []).map((d) => <option key={d.name} value={d.name}>{d.name}{d.kind ? ` (${d.kind})` : ""}{d.description ? `: ${d.description}` : ""}</option>)}
              </select>
            </label>
            <label htmlFor={`dita-kind-${id}`} className="flex min-w-0 flex-[1_1_200px] flex-col gap-1 text-xs font-medium text-on-surface-variant">
              What is needed? (optional)
              <select id={`dita-kind-${id}`} value={kind} onChange={(e) => setKind(e.target.value as ScriptKind | "")} className="h-10 rounded-lg border border-outline bg-white px-2 text-sm text-on-surface">
                {SCRIPT_KINDS.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
              </select>
            </label>
            <FilledButton disabled={busy || !!problem} onClick={send}>Send to data-agent</FilledButton>
            <OutlinedButton disabled={busy} onClick={() => setOpen(false)}>Cancel</OutlinedButton>
          </div>
          {kind === "migration" && (
            <span role="note" className="text-xs text-on-surface-variant">
              data-agent drafts the empty target tables and the type mapping, and generates a copy script (checks row counts and checksums, rolls back unless told to commit). data-agent runs nothing: a person runs the SQL and the copy script after review. Very large tables need a bulk tool.
            </span>
          )}
          {error && <span role="alert" className="text-xs text-error">Could not load data-agent&apos;s databases: {error.message}. You can still send it.</span>}
          {dbs && !dbs.available && <span role="note" className="text-xs text-on-surface-variant">{dbs.note}</span>}
          {dbs && dbs.available && dbs.note && <span role="note" className="text-xs text-on-surface-variant">{dbs.note}</span>}
        </div>
      )}
    </>
  );
}
