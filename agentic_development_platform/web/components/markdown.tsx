import { Fragment, type ReactNode } from "react";
import { type Block, type Inline, parseMarkdown } from "@/lib/markdown";

/**
 * Shows agent-written Markdown (analyst-agent's specs, ticket fields) formatted. Safe for untrusted text: built from
 * lib/markdown.ts's tree with React elements only (no dangerouslySetInnerHTML), links only for http(s).
 */
export function Markdown({ text, className = "", size = "base" }: { text: string | null | undefined; className?: string; size?: "base" | "sm" }) {
  const blocks = parseMarkdown(text);
  if (!blocks.length) return null;
  return <div className={`flex min-w-0 flex-col gap-3 break-words ${size === "sm" ? "text-sm leading-6" : "text-base leading-6"} ${className}`}>{renderBlocks(blocks)}</div>;
}

/** One line of Markdown (list items, acceptance criteria): inline formatting only. */
export function MarkdownInline({ text }: { text: string | null | undefined }) {
  const blocks = parseMarkdown(text);
  if (blocks.length === 1 && blocks[0].t === "p") return <>{renderInline(blocks[0].c)}</>;
  return blocks.length ? <span className="flex min-w-0 flex-col gap-2">{renderBlocks(blocks)}</span> : null;
}

const HEADING: Record<number, string> = {
  1: "text-xl font-medium",
  2: "text-lg font-medium",
  3: "text-base font-semibold",
  4: "text-base font-medium",
  5: "text-sm font-medium",
  6: "text-sm font-medium text-on-surface-variant",
};

function renderBlocks(blocks: Block[]): ReactNode[] {
  return blocks.map((b, i) => {
    switch (b.t) {
      case "h": {
        const Tag = `h${Math.min(b.level + 2, 6)}` as "h3";  // the page and the section already use h1/h2
        return <Tag key={i} className={`m-0 ${i ? "mt-2" : ""} ${HEADING[b.level]}`}>{renderInline(b.c)}</Tag>;
      }
      case "p": return <p key={i} className="m-0">{renderInline(b.c)}</p>;
      case "ul":
      case "ol": {
        const List = b.t;
        return (
          <List key={i} start={b.t === "ol" && b.start !== 1 ? b.start : undefined}
            className={`m-0 flex flex-col gap-1 pl-6 ${b.t === "ol" ? "list-decimal" : "list-disc"} marker:text-on-surface-variant`}>
            {b.items.map((it, j) => (
              <li key={j} className="pl-1">
                {renderInline(it.c)}
                {it.sub.length > 0 && <div className="mt-1 flex flex-col gap-2">{renderBlocks(it.sub)}</div>}
              </li>
            ))}
          </List>
        );
      }
      case "quote": return <blockquote key={i} className="m-0 flex flex-col gap-2 border-l-4 border-outline-variant pl-3 text-on-surface-variant">{renderBlocks(b.c)}</blockquote>;
      case "pre": return <pre key={i} className="m-0 overflow-x-auto rounded-lg bg-surface-variant px-4 py-3 font-mono text-[13px] leading-5">{b.v}</pre>;
      case "hr": return <hr key={i} className="my-1 w-full border-0 border-t border-divider" />;
      case "table":
        return (
          <div key={i} className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead><tr>{b.head.map((c, j) => <th key={j} className="border border-outline-variant bg-rail px-3 py-1.5 text-left font-medium">{renderInline(c)}</th>)}</tr></thead>
              <tbody>{b.rows.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k} className="border border-outline-variant px-3 py-1.5 align-top">{renderInline(c)}</td>)}</tr>)}</tbody>
            </table>
          </div>
        );
    }
  });
}

function renderInline(nodes: Inline[]): ReactNode[] {
  return nodes.map((n, i) => {
    switch (n.t) {
      case "text": return <Fragment key={i}>{n.v}</Fragment>;
      case "br": return <br key={i} />;
      case "strong": return <strong key={i} className="font-semibold">{renderInline(n.c)}</strong>;
      case "em": return <em key={i}>{renderInline(n.c)}</em>;
      case "del": return <del key={i}>{renderInline(n.c)}</del>;
      case "code": return <code key={i} className="rounded bg-surface-variant px-1 py-0.5 font-mono text-[0.9em]">{n.v}</code>;
      case "link": return <a key={i} href={n.href} target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2">{renderInline(n.c)}</a>;
    }
  });
}
