"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { PageHeader } from "@/components/shell";
import { ErrorBox, FilledButton } from "@/components/ui";
import { useToast } from "@/components/toast";
import { SCRIPT_KINDS } from "@/components/send-to-data-agent";
import { FilePicker, uploadAll } from "@/components/attachments";
import { ApiError, post, refreshAll, useApi } from "@/lib/api";
import { isAppLink, migrationProblem } from "@/lib/format";
import type { DataDatabasesView, NewRequestBody, ReferenceAppsView, ReferenceKind, RequestType, RequestView, ScriptKind, TriageBody } from "@/lib/types";

const KINDS = [
  { id: "verbal", label: "Verbal ask", help: "Someone asked in person, on a call or in a meeting with no transcript" },
  { id: "reference", label: "Reference ask", help: "Build it like an app the requester already knows" },
] as const;

const REF_KINDS = [
  { id: "internal", label: "Internal app", help: "We have its code: analyst-agent reads a read-only clone (behaviour only)" },
  { id: "external", label: "External app", help: "We only have a link: analyst-agent works from what the requester described" },
] as const;

const SEND_NOW: readonly (readonly [RequestType | "data" | "", string])[] = [
  ["", "Leave in Triage"], ["feature", "analyst-agent: Feature"], ["bug", "analyst-agent: Bug"], ["change", "analyst-agent: Change"], ["data", "data-agent: Data"],
];

export default function NewRequest() {
  const router = useRouter();
  const toast = useToast();
  const [kind, setKind] = useState<"verbal" | "reference">("verbal");
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [requester, setRequester] = useState("");
  const [refKind, setRefKind] = useState<ReferenceKind>("internal");
  const [refApp, setRefApp] = useState("");
  const [refUrl, setRefUrl] = useState("");
  const [refError, setRefError] = useState("");
  const { data: refApps, error: refAppsError } = useApi<ReferenceAppsView>(kind === "reference" ? "reference-apps" : null, 0);
  const cloned = (refApps?.apps ?? []).filter((a) => a.cloned);
  const [type, setType] = useState<RequestType | "data" | "">("");
  const [dataDb, setDataDb] = useState("");
  const [dataSrc, setDataSrc] = useState("");
  const [dataKind, setDataKind] = useState<ScriptKind | "">("");
  const { data: dbs, error: dbsError } = useApi<DataDatabasesView>(type === "data" ? "data/databases" : null, 60000);
  const [files, setFiles] = useState<File[]>([]);
  const [titleError, setTitleError] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    const refValue = kind !== "reference" ? "" : refKind === "internal" ? refApp : refUrl.trim();
    const refProblem = kind !== "reference" ? ""
      : refKind === "internal" ? (refValue ? "" : "Pick the internal app.")
      : isAppLink(refValue) ? "" : "Paste the app's link, starting with https://";
    if (!title.trim() || refProblem) { setTitleError(!title.trim()); setRefError(refProblem); return; }
    const migProblem = type === "data" ? migrationProblem(dataKind, dataSrc, dataDb) : "";
    if (migProblem) { setError(migProblem); return; }
    if (type === "data" && files.length) { setError("data-agent does not read attached files yet. Remove the files, or send the request to analyst-agent."); return; }
    setBusy(true); setError("");
    try {
      const body: NewRequestBody = { kind, title, text, requester, reference_kind: refKind, reference_app: refValue };
      const r = await post<RequestView>("requests", body);
      const failed = await uploadAll(r.id, files);  // the request exists now; its files go up one by one
      if (failed.length) {
        // Don't send it on without its files: fix them on the request page, then send.
        toast(`Logged ${r.id}, but not every file was attached: ${failed.join(" ")}`);
        await refreshAll();
        router.push(`/requests/${r.id}`);
        return;
      }
      if (type === "data") {
        // You are the Human who triages it: send it to data-agent straight away (she investigates read-only; a Human approves any script).
        const send: TriageBody = { action: "send", target: "data", database: dataDb, script_kind: dataKind || undefined, source_database: dataKind === "migration" ? dataSrc : undefined };
        await post(`triage/${encodeURIComponent(r.id)}`, send);
        toast(`Logged ${r.id} and sent it to data-agent. The script waits for your review in Approvals.`);
      } else if (type) {
        // You are the Human who triages it: send it to analyst-agent straight away with the type you chose.
        await post(`triage/${encodeURIComponent(r.id)}`, { action: "send", type });
        toast(`Logged ${r.id} and sent it to analyst-agent as ${type}.`);
      } else {
        toast(`Logged ${r.id}. Pick Send to analyst-agent or Send to data-agent in Triage.`);
      }
      await refreshAll();
      router.push(type ? `/requests/${r.id}` : "/triage");
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not log the request."); setBusy(false); }
  }
  const input = "h-14 rounded border bg-surface px-4 text-base text-on-surface";
  return (
    <>
      <PageHeader title="Log a request" sub="For verbal asks and “build it like app X”; data asks can go straight to data-agent" back={{ href: "/requests", label: "Back to requests" }} />
      <form aria-label="New request" noValidate onSubmit={(e) => { e.preventDefault(); submit(); }} className="flex max-w-[720px] flex-col gap-5 rounded-xl border border-outline-variant bg-surface p-6">
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className="mb-2 p-0 text-sm font-medium">What kind of ask is it?</legend>
          {KINDS.map((k) => (
            <label key={k.id} className={`flex min-h-12 cursor-pointer items-start gap-3 rounded-xl px-3 py-2 ${kind === k.id ? "bg-secondary-container" : "bg-surface-variant"}`}>
              <input type="radio" name="kind" checked={kind === k.id} onChange={() => { setKind(k.id); if (k.id === "reference" && type === "data") setType(""); }} className="mt-0.5 h-5 w-5 accent-primary" />
              <span className="flex flex-col gap-0.5"><span className="text-base">{k.label}</span><span className="text-sm text-on-surface-variant">{k.help}</span></span>
            </label>
          ))}
        </fieldset>
        <div className="flex flex-col gap-1">
          <label htmlFor="t" className="text-xs font-medium text-on-surface-variant">Title</label>
          <input id="t" value={title} onChange={(e) => { setTitle(e.target.value); setTitleError(false); }} placeholder="One line the requester would recognize" className={`${input} ${titleError ? "border-error" : "border-outline"}`} />
          {titleError && <span role="alert" className="text-xs text-error">Add a title.</span>}
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="d" className="text-xs font-medium text-on-surface-variant">What was asked</label>
          <textarea id="d" rows={4} value={text} onChange={(e) => setText(e.target.value)} placeholder="In the requester’s words, as far as you can" className="resize-y rounded border border-outline px-4 py-3 text-base leading-6" />
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="flex flex-col gap-1"><label htmlFor="w" className="text-xs font-medium text-on-surface-variant">Requester</label><input id="w" value={requester} onChange={(e) => setRequester(e.target.value)} placeholder="Person or team" className={`${input} border-outline`} /></div>
        </div>
        {kind === "reference" && (
          <fieldset className="m-0 flex flex-col gap-3 border-0 p-0">
            <legend className="mb-2 p-0 text-sm font-medium">Build like which app?</legend>
            <div role="radiogroup" aria-label="Where the app comes from" className="flex w-fit overflow-hidden rounded-full border border-outline">
              {REF_KINDS.map((k) => (
                <button key={k.id} type="button" role="radio" aria-checked={refKind === k.id} onClick={() => { setRefKind(k.id); setRefError(""); }}
                  className={`h-10 px-4 text-sm font-medium ${refKind === k.id ? "bg-secondary-container text-on-secondary-container" : "text-on-surface-variant"}`}>{refKind === k.id ? "✓ " : ""}{k.label}</button>
              ))}
            </div>
            <span className="text-sm text-on-surface-variant">{REF_KINDS.find((k) => k.id === refKind)!.help}</span>
            {refKind === "internal" ? (
              <div className="flex flex-col gap-1">
                <label htmlFor="ra" className="text-xs font-medium text-on-surface-variant">Internal app</label>
                <select id="ra" value={refApp} onChange={(e) => { setRefApp(e.target.value); setRefError(""); }} disabled={!refApps || cloned.length === 0}
                  className={`${input} ${refError ? "border-error" : "border-outline"} disabled:bg-surface-variant`}>
                  <option value="">{!refApps && !refAppsError ? "Loading apps…" : cloned.length ? "Choose an app" : "No internal apps set up"}</option>
                  {cloned.map((a) => <option key={a.name} value={a.name}>{a.name}</option>)}
                </select>
                {refApps && refApps.apps.some((a) => !a.cloned) && (
                  <span className="text-xs text-on-surface-variant">Allowed but no clone folder found: {refApps.apps.filter((a) => !a.cloned).map((a) => a.name).join(", ")}. The folder name must match the app name (case, spaces, “-” and “_” don’t matter).</span>
                )}
                {(refApps?.note || refAppsError) && (
                  <span role="note" className="text-xs text-on-surface-variant">
                    {refApps?.note || `Could not load the apps: ${refAppsError?.message}`} <Link href="/settings" className="text-primary">Open Settings</Link>
                  </span>
                )}
              </div>
            ) : (
              <div className="flex flex-col gap-1">
                <label htmlFor="ru" className="text-xs font-medium text-on-surface-variant">Link to the app</label>
                <input id="ru" type="url" inputMode="url" maxLength={200} value={refUrl} onChange={(e) => { setRefUrl(e.target.value); setRefError(""); }} placeholder="https://"
                  className={`${input} ${refError ? "border-error" : "border-outline"}`} />
              </div>
            )}
            {refError && <span role="alert" className="text-xs text-error">{refError}</span>}
          </fieldset>
        )}
        <FilePicker files={files} onChange={setFiles} disabled={busy} />
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className="mb-2 p-0 text-sm font-medium">Send it on now? (optional)</legend>
          <div role="radiogroup" aria-label="Send to" className="flex w-fit flex-wrap overflow-hidden rounded-full border border-outline">
            {SEND_NOW.filter(([id]) => id !== "data" || kind !== "reference").map(([id, label]) => (
              <button key={id} type="button" role="radio" aria-checked={type === id} onClick={() => setType(id)}
                className={`h-10 px-4 text-sm font-medium ${type === id ? "bg-secondary-container text-on-secondary-container" : "text-on-surface-variant"}`}>{type === id ? "✓ " : ""}{label}</button>
            ))}
          </div>
          {type === "data" && (
            <div className="mt-2 flex flex-col gap-3 rounded-lg bg-surface-variant p-3">
              <span className="text-sm">data-agent only reads the databases (read-only logins) and drafts the SQL or code: a query, function, index, schema change, data fix or migration. She never runs anything that changes a database: a Human reviews her script in Approvals and a person runs it.</span>
              <div className="flex flex-wrap gap-3">
                {dataKind === "migration" && (
                  <label htmlFor="dsrc" className="flex min-w-0 flex-[1_1_220px] flex-col gap-1 text-xs font-medium text-on-surface-variant">Copy from (source)
                    <select id="dsrc" value={dataSrc} onChange={(e) => setDataSrc(e.target.value)} className="h-10 rounded-lg border border-outline bg-surface px-2 text-sm text-on-surface">
                      <option value="">Pick the source database</option>
                      {(dbs?.databases ?? []).filter((d) => d.read).map((d) => <option key={d.name} value={d.name}>{d.name}{d.kind ? ` (${d.kind})` : ""}</option>)}
                    </select>
                  </label>
                )}
                <label htmlFor="ddb" className="flex min-w-0 flex-[1_1_220px] flex-col gap-1 text-xs font-medium text-on-surface-variant">{dataKind === "migration" ? "Copy into (target)" : "Database (optional)"}
                  <select id="ddb" value={dataDb} onChange={(e) => setDataDb(e.target.value)} className="h-10 rounded-lg border border-outline bg-surface px-2 text-sm text-on-surface">
                    <option value="">{dataKind === "migration" ? "Pick the target database" : "Let data-agent find out"}</option>
                    {(dbs?.databases ?? []).map((d) => <option key={d.name} value={d.name}>{d.name}{d.description ? `: ${d.description}` : ""}</option>)}
                  </select>
                </label>
                <label htmlFor="dkind" className="flex min-w-0 flex-[1_1_200px] flex-col gap-1 text-xs font-medium text-on-surface-variant">What is needed? (optional)
                  <select id="dkind" value={dataKind} onChange={(e) => setDataKind(e.target.value as ScriptKind | "")} className="h-10 rounded-lg border border-outline bg-surface px-2 text-sm text-on-surface">
                    {SCRIPT_KINDS.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
                  </select>
                </label>
              </div>
              {dbsError && <span role="alert" className="text-xs text-error">Could not load data-agent&apos;s databases: {dbsError.message}. You can still send it.</span>}
              {dbs && !dbs.available && <span role="note" className="text-xs text-on-surface-variant">{dbs.note}</span>}
            </div>
          )}
        </fieldset>
        <p className="m-0 text-xs text-on-surface-variant">It gets an ID and lands in Triage like everything inbox-agent reads. Pick analyst-agent to send it now: she drafts a plan and a Human reviews it before any ticket is created. Pick data-agent for a data ask: she investigates and drafts SQL, and a Human reviews it; a person runs it, data-agent never does.</p>
        {error && <ErrorBox message={error} />}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={() => router.push("/requests")} className="h-10 rounded-full border-0 bg-transparent px-4 text-sm font-medium text-primary">Cancel</button>
          <FilledButton type="submit" disabled={busy}>Log request</FilledButton>
        </div>
      </form>
    </>
  );
}
