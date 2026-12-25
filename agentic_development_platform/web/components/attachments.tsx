"use client";

import { useRef, useState } from "react";
import { useToast } from "@/components/toast";
import { Card } from "@/components/ui";
import { ApiError, del, refreshAll, upload } from "@/lib/api";
import { ATTACH_ACCEPT, ATTACH_MAX_FILES, attachmentProblem, formatBytes } from "@/lib/format";
import type { Attachment } from "@/lib/types";

const fileUrl = (id: string) => `/api/factory/attachments/${encodeURIComponent(id)}/file`;
const HELP = `Images (png, jpg, gif, webp) and txt, csv, pdf, docx or xlsx files, up to 2 MB each and ${ATTACH_MAX_FILES} files. analyst-agent reads them once, when you send the request to her. Video is not supported yet.`;

/** The picker on the Log a request form: files stay in the browser until the request is logged, then each is uploaded. */
export function FilePicker({ files, onChange, disabled }: { files: File[]; onChange: (f: File[]) => void; disabled?: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  const [problem, setProblem] = useState("");
  function add(list: FileList | null) {
    if (!list) return;
    const next = [...files];
    const problems: string[] = [];
    for (const f of Array.from(list)) {
      const p = next.some((x) => x.name === f.name && x.size === f.size) ? `${f.name} is already in the list.` : attachmentProblem(f, next.length);
      if (p) problems.push(p); else next.push(f);
    }
    setProblem(problems.join(" "));
    onChange(next);
    if (input.current) input.current.value = "";
  }
  return (
    <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
      <legend className="mb-2 p-0 text-sm font-medium">Files for analyst-agent (optional)</legend>
      <p className="m-0 text-xs text-on-surface-variant">{HELP}</p>
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor="files" className={`inline-flex h-10 cursor-pointer items-center rounded-full border border-outline px-5 text-sm font-medium text-primary ${disabled ? "opacity-50" : ""}`}>Attach files</label>
        <input ref={input} id="files" type="file" multiple accept={ATTACH_ACCEPT} disabled={disabled} onChange={(e) => add(e.target.files)} className="sr-only" />
      </div>
      {files.length > 0 && (
        <ul aria-label="Files to attach" className="m-0 flex list-none flex-col gap-1 p-0">
          {files.map((f, i) => (
            <li key={`${f.name}${f.size}`} className="flex items-center gap-3 rounded-lg bg-surface-variant px-3 py-2 text-sm">
              <span className="min-w-0 flex-1 truncate">{f.name}</span>
              <span className="text-xs text-on-surface-variant">{formatBytes(f.size)}</span>
              <button type="button" disabled={disabled} aria-label={`Remove ${f.name}`} onClick={() => onChange(files.filter((_, j) => j !== i))} className="h-8 border-0 bg-transparent px-2 text-sm font-medium text-primary">Remove</button>
            </li>
          ))}
        </ul>
      )}
      {problem && <span role="alert" className="text-xs text-error">{problem}</span>}
    </fieldset>
  );
}

/** Uploads one by one (one file per request keeps each call small). Returns the names that failed, with the reason. */
export async function uploadAll(requestId: string, files: File[]): Promise<string[]> {
  const failed: string[] = [];
  for (const f of files) {
    try { await upload<Attachment>(`requests/${encodeURIComponent(requestId)}/attachments`, f); }
    catch (e) { failed.push(e instanceof ApiError ? e.message : `${f.name} could not be uploaded.`); }
  }
  return failed;
}

function Thumb({ a }: { a: Attachment }) {
  if (a.kind === "image") {
    // eslint-disable-next-line @next/next/no-img-element
    return <a href={fileUrl(a.id)} target="_blank" rel="noopener noreferrer"><img src={fileUrl(a.id)} alt={a.name} className="h-16 w-16 flex-none rounded-lg border border-outline-variant object-cover" /></a>;
  }
  return <span aria-hidden="true" className="flex h-16 w-16 flex-none items-center justify-center rounded-lg bg-surface-variant text-xs font-medium uppercase text-on-surface-variant">{a.name.split(".").pop()}</span>;
}

/** What analyst-agent made of the file (empty until the request is sent to her). */
export function NoteLine({ a }: { a: Attachment }) {
  if (a.note_status === "read") return <span className="text-sm text-on-surface-variant">analyst-agent understood: {a.note}</span>;
  if (a.note_status === "not_read") return <span className="text-sm text-error">analyst-agent could not read this file{a.note ? `: ${a.note}` : ""}. Describe it in the request instead.</span>;
  return <span className="text-xs text-on-surface-variant">analyst-agent reads it when you send the request to her.</span>;
}

/** The files of a request. While it is in Triage they can be added and removed; after Send they are read-only. */
export function AttachmentsCard({ requestId, attachments, editable }: { requestId: string; attachments: Attachment[]; editable: boolean }) {
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function add(list: FileList | null) {
    if (!list || list.length === 0) return;
    const files = Array.from(list);
    if (input.current) input.current.value = "";
    const pre = files.map((f, i) => attachmentProblem(f, attachments.length + i)).filter(Boolean);
    if (pre.length) { setError(pre.join(" ")); return; }
    setBusy(true); setError("");
    const failed = await uploadAll(requestId, files);
    if (failed.length) setError(failed.join(" "));
    await refreshAll();
    setBusy(false);
  }
  async function remove(a: Attachment) {
    setBusy(true);
    try { await del(`attachments/${encodeURIComponent(a.id)}`); toast(`Removed ${a.name}.`); await refreshAll(); }
    catch (e) { toast(e instanceof Error ? e.message : "Could not remove the file"); }
    finally { setBusy(false); }
  }
  if (!editable && attachments.length === 0) return null;
  return (
    <Card className="flex flex-col gap-3 bg-white">
      <h2 className="m-0 text-base font-medium">Files</h2>
      {attachments.length === 0 && <p className="m-0 text-sm text-on-surface-variant">{HELP}</p>}
      <ul aria-label="Attached files" className="m-0 flex list-none flex-col gap-3 p-0">
        {attachments.map((a) => (
          <li key={a.id} className="flex items-start gap-3">
            <Thumb a={a} />
            <span className="flex min-w-0 flex-1 flex-col gap-0.5">
              <a href={fileUrl(a.id)} target="_blank" rel="noopener noreferrer" className="truncate text-sm font-medium text-primary">{a.name}</a>
              <span className="text-xs text-on-surface-variant">{formatBytes(a.size)} · {a.uploaded_by}</span>
              <NoteLine a={a} />
            </span>
            {editable && <button disabled={busy} aria-label={`Remove ${a.name}`} onClick={() => remove(a)} className="h-8 border-0 bg-transparent px-2 text-sm font-medium text-primary">Remove</button>}
          </li>
        ))}
      </ul>
      {editable && attachments.length < ATTACH_MAX_FILES && (
        <div>
          <label htmlFor="more-files" className={`inline-flex h-10 cursor-pointer items-center rounded-full border border-outline px-5 text-sm font-medium text-primary ${busy ? "opacity-50" : ""}`}>{busy ? "Uploading…" : "Attach files"}</label>
          <input ref={input} id="more-files" type="file" multiple accept={ATTACH_ACCEPT} disabled={busy} onChange={(e) => add(e.target.files)} className="sr-only" />
        </div>
      )}
      {error && <span role="alert" className="text-xs text-error">{error}</span>}
    </Card>
  );
}

