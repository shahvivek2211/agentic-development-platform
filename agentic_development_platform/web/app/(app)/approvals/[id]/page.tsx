"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Fragment, use, useEffect, useState } from "react";
import { PageHeader } from "@/components/shell";
import { Avatar, Chip, ErrorBox, FilledButton, Loading, OutlinedButton, Tag, WorkItemLink, WorkItemLinks } from "@/components/ui";
import { useToast } from "@/components/toast";
import { Markdown, MarkdownInline } from "@/components/markdown";
import { NoteLine } from "@/components/attachments";
import { ApiError, post, refreshAll, useApi } from "@/lib/api";
import { ago, answersLabel, approveTicketsLabel, clock, formatBytes, verdictKind, verdictLabel } from "@/lib/format";
import type { ApprovalDetail, ApprovalSummary, ProposedEdit, QuestionView, RelatedLink, Section, TicketView, WorkItemRef } from "@/lib/types";

interface Pick {
  selectable: boolean; checked: boolean; onToggle?: () => void; decided: boolean; made?: WorkItemRef | null;
  /** Position of the ticket in the plan; links are keyed "<ticket>.<link>". */
  index: number;
  linksOn: Set<string>; onLink?: (key: string) => void;          // suggested links the Human ticked (all start unticked)
  dupCreate: boolean; onDup?: (create: boolean) => void;          // duplicate: create a new ticket linked Related, instead of a comment
}

const REL_TEXT: Record<RelatedLink["rel"], string> = { related: "Related", predecessor: "Must be delivered first", successor: "Comes after" };

/** Suggested links to existing tickets: made only when ticked. */
function RelatedLinks({ t, pick }: { t: TicketView; pick: Pick }) {
  if (!t.related.length) return null;
  return (
    <div className="flex flex-col gap-2 border-t border-outline-variant px-4 py-3 text-sm">
      <span className="text-xs font-medium tracking-wide text-on-surface-variant">{pick.selectable ? "SUGGESTED LINKS TO EXISTING TICKETS (tick to link)" : "LINKS TO EXISTING TICKETS"}</span>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {t.related.map((x, j) => {
          const key = `${pick.index}.${j}`;
          const on = pick.linksOn.has(key);
          return (
            <li key={key} className="flex items-start gap-3">
              {!pick.selectable && pick.decided && <span className={`inline-flex h-6 items-center whitespace-nowrap rounded-lg px-2.5 text-xs font-medium ${on ? "bg-primary-container text-on-primary-container" : "bg-divider text-on-surface-variant"}`}>{on ? "Linked" : "Not linked"}</span>}
              {pick.selectable && <input type="checkbox" checked={on} onChange={() => pick.onLink?.(key)} aria-label={`Link to #${x.id}: ${x.title}`} className="mt-0.5 h-5 w-5 flex-none accent-[var(--color-primary)]" />}
              <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span><WorkItemLink item={{ id: x.id, title: x.title, url: x.url, type: x.type }} withTitle /> <Tag>{REL_TEXT[x.rel]}</Tag>{x.state && <span className="ml-2 text-xs text-on-surface-variant">{x.state}</span>}</span>
                {x.reason && <span className="text-on-surface-variant">{x.reason}</span>}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** Additions analyst-agent proposes to existing tickets (text is appended below the description; nothing is overwritten). */
function ProposedEdits({ edits, on, onToggle, selectable, decided }: { edits: ProposedEdit[]; on: Set<number>; onToggle: (i: number) => void; selectable: boolean; decided: number[] | null }) {
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-outline-variant bg-surface p-4">
      <h2 className="m-0 text-sm font-medium text-on-surface-variant">Proposed additions to existing tickets ({edits.length})</h2>
      <p className="m-0 text-xs text-on-surface-variant">{selectable ? "Tick an addition to have analyst-agent append it to that ticket's description when you approve. Nothing is overwritten, and unticked additions are not made." : "What was ticked is shown below."}</p>
      <ul className="m-0 flex list-none flex-col gap-3 p-0">
        {edits.map((e, i) => (
          <li key={i} className="flex items-start gap-3 rounded-lg border border-outline-variant p-3">
            {selectable && <input type="checkbox" checked={on.has(i)} onChange={() => onToggle(i)} aria-label={`Add to #${e.id}: ${e.title}`} className="mt-1 h-5 w-5 flex-none accent-[var(--color-primary)]" />}
            {!selectable && decided && <span className={`inline-flex h-6 items-center whitespace-nowrap rounded-lg px-2.5 text-xs font-medium ${decided.includes(i) ? "bg-primary-container text-on-primary-container" : "bg-divider text-on-surface-variant"}`}>{decided.includes(i) ? "Added" : "Not added"}</span>}
            <span className="flex min-w-0 flex-1 flex-col gap-1">
              <span className="text-sm font-medium"><WorkItemLink item={{ id: e.id, title: e.title, url: e.url, type: "" }} withTitle /></span>
              <span className="whitespace-pre-line text-[15px] leading-6">{e.add_text}</span>
              {e.reason && <span className="text-xs text-on-surface-variant">Why: {e.reason}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Ticket({ t, startOpen, pick }: { t: TicketView; startOpen: boolean; pick?: Pick }) {
  const [open, setOpen] = useState(startOpen);
  const off = pick && !pick.checked;
  const label = "text-xs font-medium tracking-wide text-on-surface-variant";
  const block = (title: string, body: string) => body ? <div className="flex flex-col gap-1"><span className={label}>{title}</span><Markdown text={body} className="text-[15px]" /></div> : null;
  const list = (title: string, items: string[]) => items.length ? <div className="flex flex-col gap-2"><span className={label}>{title}</span><ul className="m-0 flex list-none flex-col gap-1.5 p-0">{items.map((c, i) => <li key={i} className="flex items-start gap-2.5 text-sm"><svg aria-hidden="true" className="mt-0.5 flex-none" width="16" height="16" viewBox="0 0 24 24" fill="none" style={{ stroke: "var(--color-primary)" }} strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12l5 5 9-10" /></svg><span className="min-w-0"><MarkdownInline text={c} /></span></li>)}</ul></div> : null;
  return (
    <div className={`overflow-hidden rounded-xl border ${off ? "border-dashed border-outline opacity-60" : "border-outline-variant"}`}>
      <div className="flex w-full items-center gap-3 bg-rail px-4 py-3">
        {pick?.selectable && (
          <input type="checkbox" checked={pick.checked} onChange={pick.onToggle} aria-label={`Create this ticket: ${t.title}`}
            className="h-5 w-5 flex-none accent-[var(--color-primary)]" />
        )}
        {pick?.decided && <span className={`inline-flex h-6 items-center whitespace-nowrap rounded-lg px-2.5 text-xs font-medium ${pick.checked ? "bg-primary-container text-on-primary-container" : "bg-divider text-on-surface-variant"}`}>{pick.checked ? (pick.made ? (pick.made.action === "linked" ? "Linked" : "Created") : "Ticked") : "Not created"}</span>}
        {pick?.made && <WorkItemLink item={pick.made} className="whitespace-nowrap text-sm" />}
      <button onClick={() => setOpen(!open)} aria-expanded={open} className="flex min-w-0 flex-1 items-center gap-3 border-0 bg-transparent p-0 text-left">
        <span className="inline-flex h-6 items-center whitespace-nowrap rounded-lg bg-secondary-container px-2.5 text-xs font-medium text-on-secondary-container">{t.type}</span>
        <span className="min-w-0 flex-1 text-base font-medium leading-6">{t.title}</span>
        {t.duplicate_of && <span title={`Similar existing item: #${t.duplicate_of.id} ${t.duplicate_of.title}`} className="inline-flex h-6 items-center whitespace-nowrap rounded-lg bg-tertiary-container px-2.5 text-xs font-medium text-on-tertiary-container">{pick?.dupCreate ? `New ticket, related to #${t.duplicate_of.id}` : `Comment on #${t.duplicate_of.id}`}</span>}
        <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" style={{ stroke: "var(--color-on-surface-variant)" }} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d={open ? "M6 15l6-6 6 6" : "M6 9l6 6 6-6"} /></svg>
      </button>
      </div>
      {(t.parent || ["PBI", "Bug"].includes(t.type)) && (
        <div className="border-t border-outline-variant px-4 py-2 text-sm">
          {t.parent ? <>Filed under {t.parent.type || "item"} <WorkItemLink item={t.parent} withTitle /></>
            : <span className="text-on-surface-variant">No parent Feature: this {t.type} is created without one. Use Rework to name the Feature.</span>}
        </div>
      )}
      {t.duplicate_of && (
        <div className="border-t border-outline-variant bg-tertiary-container px-4 py-2 text-sm text-on-tertiary-container">
          analyst-agent found a similar existing item ({Math.round(t.duplicate_of.score * 100)}% title match):{" "}
          <WorkItemLink item={{ id: t.duplicate_of.id, title: t.duplicate_of.title, url: t.duplicate_of.url, type: "" }} withTitle className="text-on-tertiary-container" />.
          {pick?.selectable ? (
            <fieldset className="mt-2 flex flex-col gap-1 border-0 p-0">
              <legend className="sr-only">What to do with this duplicate</legend>
              <label className="flex items-start gap-2"><input type="radio" name={`dup-${pick.index}`} checked={!pick.dupCreate} onChange={() => pick.onDup?.(false)} className="mt-1" /> Only add a comment there, no new ticket (default)</label>
              <label className="flex items-start gap-2"><input type="radio" name={`dup-${pick.index}`} checked={pick.dupCreate} onChange={() => pick.onDup?.(true)} className="mt-1" /> Create a new ticket anyway, linked as Related to #{t.duplicate_of.id}</label>
            </fieldset>
          ) : (pick?.decided ? <> {pick.dupCreate ? "A new ticket was created and linked to it." : "A comment was added there instead of a new ticket."}</> : <> If ticked, analyst-agent adds a comment there instead of creating a new ticket.</>)}
        </div>
      )}
      {pick && <RelatedLinks t={t} pick={pick} />}
      {open && (
        <div className="flex flex-col gap-4 p-4">
          {block("DESCRIPTION", t.description)}{block("CONTEXT", t.context)}{block("EXPECTED", t.expected)}
          {list("ACCEPTANCE CRITERIA", t.criteria)}{list("WHERE TO LOOK", t.where_to_look)}{block("OUT OF SCOPE", t.out_of_scope)}{list("VERIFY", t.verify)}
          {(t.tags.length > 0 || (t.parent_id && !t.parent)) && <div className="flex flex-wrap gap-2">{t.tags.map((x) => <Tag key={x}>{x}</Tag>)}{t.parent_id && !t.parent && <Tag>Under #{t.parent_id}</Tag>}</div>}
        </div>
      )}
    </div>
  );
}

/** All of the agent's questions at once, each with its own answer box. Blank = the agent uses the assumption shown. */
function QuestionsForm({ qs, answers, onChange, agent, missing }: { qs: QuestionView[]; answers: string[]; onChange: (i: number, v: string) => void; agent: string; missing: number[] }) {
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-outline-variant bg-surface p-4">
      <h2 className="m-0 text-base font-medium">{qs.length === 1 ? `${agent}'s question` : `${agent}'s ${qs.length} questions, asked together`}</h2>
      <p className="m-0 text-sm text-on-surface-variant">
        Answer what you can and send them all at once. {qs.some((q) => q.assumption) ? `Leave a box blank and ${agent} uses the assumption under it. ` : ""}
        {agent} does not ask again on this request; to correct something later, use Rework on the plan or script.
      </p>
      <ol className="m-0 flex list-none flex-col gap-3 p-0">
        {qs.map((q, i) => (
          <li key={i} className={`flex flex-col gap-1.5 rounded-lg border p-3 ${missing.includes(i) ? "border-error" : "border-outline-variant"}`}>
            <label htmlFor={`answer-${i}`} className="flex gap-2 text-[15px] font-medium leading-6">
              <span className="flex h-6 w-6 flex-none items-center justify-center rounded-full bg-secondary-container text-xs text-on-secondary-container">{i + 1}</span>
              <span>{q.question}</span>
            </label>
            <textarea id={`answer-${i}`} rows={2} value={answers[i] ?? ""} onChange={(e) => onChange(i, e.target.value)}
              placeholder={q.assumption ? "Your answer (optional)" : "Your answer (required)"}
              className="ml-8 resize-y rounded border border-outline bg-surface px-3 py-2 text-base leading-6 text-on-surface" />
            <span className="ml-8 text-xs text-on-surface-variant">
              {q.assumption ? <>If blank, {agent} assumes: <span className="italic">{q.assumption}</span></> : <span className="text-error">{agent} needs an answer to this one.</span>}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}

function SectionView({ s, pick }: { s: Section; pick?: (i: number) => Pick | undefined }) {
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-outline-variant bg-surface p-4">
      <h2 className="m-0 text-sm font-medium text-on-surface-variant">{s.heading}</h2>
      {s.kind === "text" && <Markdown text={s.text} />}
      {s.kind === "message" && <div className="whitespace-pre-line rounded-lg bg-surface-variant p-4 text-[15px] leading-6">{s.text}</div>}
      {s.kind === "code" && <pre className="m-0 overflow-x-auto rounded-lg bg-surface-variant px-4 py-3 font-mono text-[13px] leading-5">{s.text}</pre>}
      {s.kind === "list" && <ul className="m-0 flex list-none flex-col gap-2 p-0">{s.items.map((t, i) => <li key={i} className="flex items-start gap-3 text-sm"><span aria-hidden="true" className="mt-2 h-2 w-2 flex-none rounded bg-primary" /><span className="min-w-0 leading-6"><MarkdownInline text={t} /></span></li>)}</ul>}
      {s.kind === "kv" && <dl className="m-0 grid grid-cols-[180px_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">{s.kv.map((p, i) => <Fragment key={i}><dt className="text-on-surface-variant">{p.k}</dt><dd className="m-0">{p.v}</dd></Fragment>)}</dl>}
      {s.kind === "tickets" && <div className="flex flex-col gap-3">{s.tickets.map((t, i) => <Ticket key={i} t={t} startOpen={i === 0} pick={pick?.(i)} />)}</div>}
    </div>
  );
}

export default function ApprovalPage({ params }: { params: Promise<{ id: string }> }) {
  const id = decodeURIComponent(use(params).id);
  const { data: a, error, mutate } = useApi<ApprovalDetail>(`approvals/${encodeURIComponent(id)}`, 0);
  const { data: waiting } = useApi<ApprovalSummary[]>("approvals?status=waiting", 0);
  const router = useRouter();
  const toast = useToast();
  const [note, setNote] = useState("");
  const [body, setBody] = useState<string | null>(null);
  const [meaning, setMeaning] = useState<string | null>(null);
  const [where, setWhere] = useState<string | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmDismiss, setConfirmDismiss] = useState(false);
  const [noImages, setNoImages] = useState<Set<string>>(new Set());  // images the Human does NOT want on the Azure DevOps tickets (all start ticked)
  const [unticked, setUnticked] = useState<Set<number>>(new Set());  // plan tickets the Human does not want created
  const [linksOn, setLinksOn] = useState<Set<string>>(new Set());  // suggested links the Human ticked (explicit: none by default)
  const [editsOn, setEditsOn] = useState<Set<number>>(new Set());  // proposed additions to existing tickets the Human ticked
  const [dupCreate, setDupCreate] = useState<Set<number>>(new Set());  // duplicates where the Human chose "create a new ticket anyway"
  const [noteWarned, setNoteWarned] = useState(false);
  const [answers, setAnswers] = useState<string[]>([]);  // agent questions: one answer per question
  const [missing, setMissing] = useState<number[]>([]);
  useEffect(() => { setUnticked(new Set()); setLinksOn(new Set()); setEditsOn(new Set()); setDupCreate(new Set()); setNoImages(new Set()); setNoteWarned(false); setConfirmDismiss(false); setAnswers([]); setMissing([]); }, [id]);  // fresh choices per approval

  if (error) return <><PageHeader title="Review approval" back={{ href: "/approvals", label: "Back to approvals" }} /><ErrorBox message={error.message} /></>;
  if (!a) return <Loading />;

  const open = a.status === "waiting";
  const total = a.sections.find((s) => s.kind === "tickets")?.tickets.length ?? 0;
  const selecting = open && a.selectable_tickets && total > 0;
  const pickedCount = total - unticked.size;
  const toggle = (i: number) => setUnticked((u) => { const n = new Set(u); if (n.has(i)) n.delete(i); else n.add(i); return n; });
  const flip = <T,>(set: Set<T>, v: T) => { const n = new Set(set); if (n.has(v)) n.delete(v); else n.add(v); return n; };
  const pick = (i: number): Pick | undefined =>
    selecting ? {
      selectable: true, checked: !unticked.has(i), onToggle: () => { toggle(i); setProblem(""); }, decided: false, index: i,
      linksOn, onLink: (k) => setLinksOn((s) => flip(s, k)), dupCreate: dupCreate.has(i),
      onDup: (c) => setDupCreate((s) => { const n = new Set(s); if (c) n.add(i); else n.delete(i); return n; }),
    }
      : !open && (a.picked_tickets || a.created_tickets)
        ? { selectable: false, checked: a.picked_tickets ? a.picked_tickets.includes(i) : true, decided: true, made: a.created_tickets?.[i] ?? null, index: i,
            linksOn: new Set(a.picked_links ?? []), dupCreate: a.picked_duplicates?.[String(i)] === "create" }
        : undefined;
  const tickedLinks = Array.from(linksOn).filter((k) => !unticked.has(Number(k.split(".")[0])));  // a link of an unticked ticket is not sent
  const extras = [tickedLinks.length && `${tickedLinks.length} link${tickedLinks.length === 1 ? "" : "s"}`, editsOn.size && `${editsOn.size} addition${editsOn.size === 1 ? "" : "s"}`].filter(Boolean).join(" and ");
  const made = (a.created_tickets ?? []).filter((w): w is WorkItemRef => !!w);
  const qs = open && a.questions?.length ? a.questions : null;
  const answered = qs ? qs.filter((_, i) => (answers[i] ?? "").trim()).length : 0;
  const setAnswer = (i: number, v: string) => { setAnswers((x) => { const n = [...x]; n[i] = v; return n; }); setMissing((m) => m.filter((k) => k !== i)); setProblem(""); };
  const order = waiting?.map((w) => w.id) ?? [];
  const idx = order.indexOf(a.id);
  const go = (n: number) => order.length && router.push(`/approvals/${encodeURIComponent(order[(n + order.length) % order.length])}`);

  async function decide(decision: "approve" | "send_back" | "dismiss") {
    if (!a) return;
    if (qs && decision === "approve") {
      const miss = qs.map((q, i) => (!q.assumption && !(answers[i] ?? "").trim() ? i : -1)).filter((i) => i >= 0);
      if (miss.length) { setMissing(miss); setProblem(`Answer question ${miss.map((i) => i + 1).join(", ")}: ${a.agent_name} has no assumption for it.`); return; }
    }
    const needsNote = decision === "send_back" || (decision === "approve" && a.needs_answer && !qs);
    if (needsNote && !note.trim()) { setProblem(a.needs_answer ? `Write an answer for ${a.agent_name}.` : `Add a comment so ${a.agent_name} knows what to change.`); return; }
    if (a.kind === "term" && decision === "approve" && !(meaning ?? a.term_fields?.meaning ?? "").trim()) { setProblem("Add the meaning of the term first."); return; }
    if (selecting && decision === "approve" && pickedCount === 0) { setProblem("Tick at least one ticket, or dismiss the request."); return; }
    if (a.selectable_tickets && decision === "approve" && note.trim() && !noteWarned) {
      setNoteWarned(true);
      setProblem(`${a.agent_name} does not read approval comments. To create fewer tickets, untick them; to change a ticket, use ${a.send_back_label}. Click approve again to go ahead (your comment is kept).`);
      return;
    }
    setBusy(true); setProblem("");
    try {
      await post<ApprovalDetail>(`approvals/${encodeURIComponent(a.id)}/decision`, {
        decision, note, edited_body: body !== null && body !== a.editable_body ? body : undefined,
        tickets: selecting && decision === "approve" && unticked.size > 0 ? Array.from({ length: total }, (_, i) => i).filter((i) => !unticked.has(i)) : undefined,
        links: selecting && decision === "approve" && tickedLinks.length ? tickedLinks : undefined,
        edits: selecting && decision === "approve" && editsOn.size ? Array.from(editsOn).sort((x, y) => x - y) : undefined,
        duplicates: selecting && decision === "approve" && dupCreate.size
          ? Object.fromEntries(Array.from(dupCreate).filter((i) => !unticked.has(i)).map((i) => [i, "create"])) : undefined,
        attach: open && a.kind === "plan" && decision === "approve" ? a.attachments.filter((f) => f.kind === "image" && !noImages.has(f.id)).map((f) => f.id) : undefined,
        answers: qs && decision === "approve" ? qs.map((_, i) => (answers[i] ?? "").trim()) : undefined,
        meaning: meaning ?? undefined, where: where ?? undefined,
      });
      toast(`${decision === "approve" ? (a.needs_answer ? "Answered" : "Approved") : decision === "dismiss" ? "Dismissed" : verdictLabel("sent_back", a.kind)}: ${a.title}`);
      await refreshAll();
      const next = order.find((x) => x !== a.id);
      if (next) router.push(`/approvals/${encodeURIComponent(next)}`); else mutate();
      setNote(""); setBody(null); setMeaning(null); setWhere(null); setConfirmDismiss(false); setUnticked(new Set()); setLinksOn(new Set()); setEditsOn(new Set()); setDupCreate(new Set()); setNoImages(new Set()); setNoteWarned(false); setAnswers([]); setMissing([]);
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Something went wrong.");
      if (e instanceof ApiError && e.status === 409) refreshAll();
    } finally { setBusy(false); }
  }

  return (
    <>
      <PageHeader title="Review approval" sub={a.title} back={{ href: "/approvals", label: "Back to approvals" }} />
      <div className="flex flex-wrap items-start gap-6 min-[1100px]:min-h-0 min-[1100px]:flex-1 min-[1100px]:shrink! min-[1100px]:flex-nowrap">
        <section aria-label="What you are approving" className="relative flex min-w-0 flex-[999_1_560px] flex-col gap-4 *:shrink-0 min-[1100px]:h-full min-[1100px]:overflow-y-auto min-[1100px]:pb-1 min-[1100px]:pr-2">
          <div className="flex flex-wrap items-center gap-4">
            <Avatar initial={a.initial} />
            <span className="flex flex-[1_1_280px] flex-col">
              <span className="text-base font-medium leading-6">{a.agent_name} asks: {a.title}</span>
              <span className="text-sm text-on-surface-variant">Requested {ago(a.requested_at)} ago · {a.gate}</span>
            </span>
            {open && idx >= 0 && order.length > 1 && (
              <>
                <span className="text-sm text-on-surface-variant">{idx + 1} of {order.length}</span>
                {[[-1, "Previous approval", "M15 6l-6 6 6 6"], [1, "Next approval", "M9 6l6 6-6 6"]].map(([d, l, p]) => (
                  <button key={l as string} onClick={() => go(idx + (d as number))} aria-label={l as string} className="flex h-10 w-10 items-center justify-center rounded-full border border-outline-variant"><svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d={p as string} /></svg></button>
                ))}
              </>
            )}
          </div>
          {a.sections.length === 0 && <div className="rounded-xl bg-surface-variant p-4 text-sm text-on-surface-variant">The details of this decision were not kept (it was decided before this view existed).</div>}
          {qs && <QuestionsForm qs={qs} answers={answers} onChange={setAnswer} agent={a.agent_name} missing={missing} />}
          {a.sections.map((s, i) => (qs && i === 0 ? null : <SectionView key={i} s={s} pick={s.kind === "tickets" ? pick : undefined} />))}
          {a.kind === "plan" && (a.proposed_edits?.length ?? 0) > 0 && (
            <ProposedEdits edits={a.proposed_edits} on={editsOn} onToggle={(i) => setEditsOn((s) => flip(s, i))} selectable={open && a.selectable_tickets} decided={open ? null : (a.picked_edits ?? [])} />
          )}
          {a.kind === "plan" && (a.attachments?.length ?? 0) > 0 && (
            <div className="flex flex-col gap-3 rounded-xl border border-outline-variant bg-surface p-4">
              <h2 className="m-0 text-base font-medium">Files attached to the request</h2>
              <p className="m-0 text-xs text-on-surface-variant">{open ? "analyst-agent read these files and used them in the plan. Ticked images are attached to the Azure DevOps tickets she creates; documents stay here." : "analyst-agent read these files and used them in the plan."}</p>
              <ul className="m-0 flex list-none flex-col gap-3 p-0">
                {a.attachments.map((f) => {
                  const chosen = open ? !noImages.has(f.id) : !!a.attached_ids?.includes(f.id);
                  return (
                    <li key={f.id} className="flex items-start gap-3">
                      {f.kind === "image" && open && (
                        <input type="checkbox" checked={chosen} aria-label={`Attach ${f.name} to the tickets`} className="mt-1 h-5 w-5 flex-none accent-[var(--color-primary)]"
                          onChange={() => setNoImages((s) => { const n = new Set(s); if (n.has(f.id)) n.delete(f.id); else n.add(f.id); return n; })} />
                      )}
                      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                        <a href={`/api/factory/attachments/${encodeURIComponent(f.id)}/file`} target="_blank" rel="noopener noreferrer" className="truncate text-sm font-medium text-primary">{f.name}</a>
                        <span className="text-xs text-on-surface-variant">{formatBytes(f.size)} · {f.kind === "image" ? (chosen ? (open ? "will be attached to the tickets" : "attached to the tickets") : "not attached to the tickets") : "document"}</span>
                        <NoteLine a={f} />
                      </span>
                    </li>
                  );
                })}
              </ul>
              {!open && a.attach_result && <div role="note" className="rounded-lg bg-surface-variant p-3 text-sm">{a.attach_result}</div>}
            </div>
          )}
        </section>

        <aside aria-label="Your decision" className="relative flex min-w-0 flex-[1_1_340px] flex-col gap-4 rounded-2xl bg-surface-variant p-4 lg:max-w-[420px] *:shrink-0 min-[1100px]:max-h-full min-[1100px]:overflow-y-auto">
          <h2 className="m-0 text-base font-medium">Your decision</h2>
          <dl className="m-0 grid grid-cols-[112px_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm">
            <dt className="text-on-surface-variant">Who decides</dt><dd className="m-0">{a.role_label}</dd>
            {a.request_id && <><dt className="text-on-surface-variant">Request</dt><dd className="m-0"><Link href={`/requests/${a.request_id}`} className="text-sm font-medium text-primary underline">{a.request_id}</Link></dd></>}
            <dt className="text-on-surface-variant">If approved</dt><dd className="m-0">{a.on_approve || "—"}</dd>
            {(a.can_send_back || a.on_reject) && <><dt className="text-on-surface-variant">{a.kind === "plan" ? "If rework" : `If “${a.send_back_label.toLowerCase()}”`}</dt><dd className="m-0">{a.on_reject || "—"}</dd></>}
            {a.can_dismiss && <><dt className="text-on-surface-variant">If dismissed</dt><dd className="m-0">{a.on_dismiss || "—"}</dd></>}
          </dl>
          {open ? (
            <>
              {a.term_fields && (
                <div className="flex flex-col gap-3">
                  <label className="flex flex-col gap-1 text-xs font-medium text-on-surface-variant">Meaning<textarea rows={2} value={meaning ?? a.term_fields.meaning} onChange={(e) => setMeaning(e.target.value)} className="rounded border border-outline bg-surface px-3 py-2 text-base text-on-surface" /></label>
                  <label className="flex flex-col gap-1 text-xs font-medium text-on-surface-variant">Where in Product<input value={where ?? a.term_fields.where} onChange={(e) => setWhere(e.target.value)} className="h-12 rounded border border-outline bg-surface px-3 text-base text-on-surface" /></label>
                </div>
              )}
              {a.editable_body !== null && (
                <label className="flex flex-col gap-1 text-xs font-medium text-on-surface-variant">{a.edit_label}<textarea rows={6} value={body ?? a.editable_body} onChange={(e) => setBody(e.target.value)} className="rounded border border-outline bg-surface px-3 py-2 text-base leading-6 text-on-surface" /></label>
              )}
              {a.blocked && <div role="alert" className="rounded-lg border border-error bg-surface p-3 text-sm text-error">{a.blocked}</div>}
              {qs && <p className="m-0 text-sm">{answered} of {qs.length} answered{qs.length - answered > 0 && qs.some((q) => q.assumption) ? `; ${a.agent_name} assumes the rest` : ""}.</p>}
              {qs && problem && !confirmDismiss && <span role="alert" className="text-xs text-error">{problem}</span>}
              {(!qs || confirmDismiss) && <div className="flex flex-col gap-1">
                <label htmlFor="decision-note" className="text-xs font-medium text-on-surface-variant">{qs ? "Reason for dismissing (optional)" : a.note_label}</label>
                <textarea id="decision-note" rows={4} value={note} onChange={(e) => { setNote(e.target.value); setProblem(""); setNoteWarned(false); }} placeholder={a.note_placeholder}
                  className={`w-full resize-y rounded border bg-surface px-4 py-3 text-base leading-6 text-on-surface ${problem ? "border-error" : "border-outline"}`} />
                {problem && <span role="alert" className="text-xs text-error">{problem}</span>}
              </div>}
              <div className="flex flex-wrap gap-2">
                <FilledButton disabled={busy || (selecting && pickedCount === 0) || !!a.blocked} title={a.blocked || undefined} onClick={() => decide("approve")}>
                  {selecting ? approveTicketsLabel(pickedCount, total) + (extras ? `, ${extras}` : "") : qs ? answersLabel(answered, qs.length, a.agent_name) : a.approve_label}
                </FilledButton>
                {a.can_send_back && <OutlinedButton disabled={busy} onClick={() => decide("send_back")}>{a.send_back_label}</OutlinedButton>}
                {a.can_dismiss && !confirmDismiss && (
                  <button type="button" disabled={busy} onClick={() => { setConfirmDismiss(true); setProblem(""); }} className="h-10 rounded-full px-4 text-sm font-medium text-error disabled:opacity-50">{a.dismiss_label}</button>
                )}
              </div>
              {a.can_dismiss && confirmDismiss && (
                <div role="alertdialog" aria-label="Confirm dismiss" className="flex flex-col gap-3 rounded-xl border border-error bg-surface p-3 text-sm">
                  <span>Dismiss this request? {a.on_dismiss} The comment above is saved as the reason (optional).</span>
                  <div className="flex flex-wrap gap-2">
                    <button type="button" disabled={busy} onClick={() => decide("dismiss")} className="h-10 rounded-full bg-error px-6 text-sm font-medium text-on-error disabled:opacity-50">Yes, dismiss</button>
                    <OutlinedButton type="button" disabled={busy} onClick={() => setConfirmDismiss(false)}>Cancel</OutlinedButton>
                  </div>
                </div>
              )}
            </>
          ) : (
            <div role="status" className={`rounded-xl p-3 text-sm ${a.status === "sent_back" ? "bg-tertiary-container" : a.status === "dismissed" ? "bg-divider" : "bg-primary-container"}`}>
              {a.status === "approved" ? "Approved. " + a.on_approve : a.status === "answered" ? "Answer sent. " + a.on_approve
                : a.status === "dismissed" ? "Dismissed. " + (a.on_dismiss || "Closed without action.") : `${verdictLabel("sent_back", a.kind)}. ${a.on_reject}`}
              {made.length > 0 && <div className="mt-2 flex flex-col gap-1"><span className="text-xs font-medium">Tickets in Azure Boards</span><WorkItemLinks items={made} /></div>}
              {a.decided_by && <div className="mt-1 text-xs">By {a.decided_by} · {clock(a.decided_at)}</div>}
            </div>
          )}
          {a.history.length > 0 && (
            <div className="flex flex-col gap-2">
              <h3 className="m-0 text-sm font-medium">Decisions and comments</h3>
              <ol className="m-0 flex list-none flex-col gap-2 p-0">
                {a.history.map((h, i) => (
                  <li key={i} className="flex flex-col gap-1.5 rounded-xl bg-surface p-3">
                    <span className="flex flex-wrap items-center gap-2"><Chip kind={verdictKind(h.verdict)}>{h.verdict}</Chip><span className="text-xs text-on-surface-variant">{h.by} · {clock(h.at)}</span></span>
                    <span className={`whitespace-pre-line text-sm ${h.comment ? "" : "text-on-surface-variant"}`}>{h.comment ? `“${h.comment}”` : "No comment"}</span>
                  </li>
                ))}
              </ol>
            </div>
          )}
          <p className="m-0 text-xs text-on-surface-variant">Every decision and comment is kept here, on the request’s timeline and in the run log.</p>
        </aside>
      </div>
    </>
  );
}
