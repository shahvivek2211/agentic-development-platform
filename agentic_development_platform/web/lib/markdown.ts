/**
 * Small Markdown parser for agent-written text (analyst-agent's specs and ticket fields).
 *
 * Why not a library: no new dependency, and nothing here can produce raw HTML. The output is a plain tree that
 * components/markdown.tsx turns into React elements, so React escapes every piece of text. Raw HTML in the source
 * stays visible as text; only http(s) links become links (lib/format.ts safeLink).
 *
 * Supported: # headings, paragraphs (single line breaks kept), - * + bullet and 1. 1) numbered lists (nested by
 * indent), > quotes, ``` code blocks, --- rules, | tables |, and inline **bold**, __bold__, *italic*, _italic_,
 * ~~strike~~, `code`, [text](https://…), and \-escapes.
 */
import { safeLink } from "./format";

export type Inline =
  | { t: "text"; v: string }
  | { t: "strong" | "em" | "del"; c: Inline[] }
  | { t: "code"; v: string }
  | { t: "link"; href: string; c: Inline[] }
  | { t: "br" };

export interface ListItem { c: Inline[]; sub: Block[] }

export type Block =
  | { t: "h"; level: 1 | 2 | 3 | 4 | 5 | 6; c: Inline[] }
  | { t: "p"; c: Inline[] }
  | { t: "ul" | "ol"; start: number; items: ListItem[] }
  | { t: "quote"; c: Block[] }
  | { t: "pre"; v: string }
  | { t: "hr" }
  | { t: "table"; head: Inline[][]; rows: Inline[][][] };

const LIST_RE = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const HEADING_RE = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const HR_RE = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;
const FENCE_RE = /^\s{0,3}(```|~~~)/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/;

const indentOf = (s: string) => s.replace(/\t/g, "    ").match(/^ */)![0].length;
const isBlank = (s: string) => !s.trim();

function splitRow(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
  const cells: string[] = [];
  let cur = "";
  for (let i = 0; i < s.length; i++) {
    if (s[i] === "\\" && s[i + 1] === "|") { cur += "|"; i++; continue; }
    if (s[i] === "|") { cells.push(cur.trim()); cur = ""; continue; }
    cur += s[i];
  }
  cells.push(cur.trim());
  return cells;
}

/** Starts a new block (so it ends a paragraph). */
function startsBlock(line: string, next: string | undefined): boolean {
  return HEADING_RE.test(line) || HR_RE.test(line) || FENCE_RE.test(line) || /^\s{0,3}>/.test(line)
    || LIST_RE.test(line) || (line.includes("|") && next !== undefined && TABLE_SEP_RE.test(next) && next.includes("-"));
}

export function parseMarkdown(src: string | null | undefined): Block[] {
  return parseLines(String(src ?? "").replace(/\r\n?/g, "\n").split("\n"), 0);
}

function parseLines(lines: string[], depth: number): Block[] {
  const out: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (isBlank(line)) { i++; continue; }

    const fence = line.match(FENCE_RE);
    if (fence) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith(fence[1])) body.push(lines[i++]);
      i++;  // closing fence (or end of text)
      out.push({ t: "pre", v: body.join("\n") });
      continue;
    }

    const h = line.match(HEADING_RE);
    if (h) { out.push({ t: "h", level: h[1].length as 1, c: parseInline(h[2]) }); i++; continue; }

    if (HR_RE.test(line)) { out.push({ t: "hr" }); i++; continue; }

    if (/^\s{0,3}>/.test(line)) {
      const body: string[] = [];
      while (i < lines.length && /^\s{0,3}>/.test(lines[i])) body.push(lines[i++].replace(/^\s{0,3}>\s?/, ""));
      out.push({ t: "quote", c: depth < 8 ? parseLines(body, depth + 1) : [{ t: "p", c: parseInline(body.join("\n")) }] });
      continue;
    }

    if (line.includes("|") && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1]) && lines[i + 1].includes("-")) {
      const head = splitRow(line).map(parseInline);
      i += 2;
      const rows: Inline[][][] = [];
      while (i < lines.length && !isBlank(lines[i]) && lines[i].includes("|")) {
        const cells = splitRow(lines[i++]).map(parseInline);
        while (cells.length < head.length) cells.push([]);
        rows.push(cells.slice(0, head.length));
      }
      out.push({ t: "table", head, rows });
      continue;
    }

    const li = line.match(LIST_RE);
    if (li) {
      const ordered = /\d/.test(li[2]);
      const base = indentOf(li[1]);
      const items: ListItem[] = [];
      while (i < lines.length) {
        const m = lines[i].match(LIST_RE);
        if (!m || indentOf(m[1]) !== base || /\d/.test(m[2]) !== ordered) break;
        const text = [m[3]];
        const sub: string[] = [];
        i++;
        // Continuation lines: deeper-indented lines (nested lists / wrapped text) belong to this item.
        while (i < lines.length) {
          const l = lines[i];
          if (isBlank(l)) {
            const nxt = lines.slice(i + 1).find((x) => !isBlank(x));
            if (nxt !== undefined && indentOf(nxt) > base) { sub.push(""); i++; continue; }
            break;
          }
          if (indentOf(l) > base) {
            if (sub.length || LIST_RE.test(l)) sub.push(l); else text.push(l.trim());
            i++;
            continue;
          }
          if (!LIST_RE.test(l) && !startsBlock(l, lines[i + 1]) && !sub.length) { text.push(l.trim()); i++; continue; }  // lazy wrap
          break;
        }
        const minIndent = Math.min(...sub.filter((x) => !isBlank(x)).map(indentOf));
        items.push({
          c: parseInline(text.join("\n")),
          sub: sub.length && depth < 8 ? parseLines(sub.map((x) => x.replace(/\t/g, "    ").slice(minIndent)), depth + 1) : [],
        });
        // A blank line between items of the same list keeps the list going.
        if (i < lines.length && isBlank(lines[i])) {
          let j = i;
          while (j < lines.length && isBlank(lines[j])) j++;
          const m2 = j < lines.length ? lines[j].match(LIST_RE) : null;
          if (m2 && indentOf(m2[1]) === base && /\d/.test(m2[2]) === ordered) i = j;
        }
      }
      out.push({ t: ordered ? "ol" : "ul", start: ordered ? parseInt(li[2], 10) : 1, items });
      continue;
    }

    const para: string[] = [line.trim()];
    i++;
    while (i < lines.length && !isBlank(lines[i]) && !startsBlock(lines[i], lines[i + 1])) para.push(lines[i++].trim());
    out.push({ t: "p", c: parseInline(para.join("\n")) });
  }
  return out;
}

const PUNCT_OR_SPACE = /[\s\p{P}\p{S}]/u;
const UNDERSCORE_OPEN = /[\s([{"'\u201c\u2018]/;

/** Inline markup. Unmatched markers stay as literal text. */
export function parseInline(src: string): Inline[] {
  const out: Inline[] = [];
  let buf = "";
  const flush = () => { if (buf) { out.push({ t: "text", v: buf }); buf = ""; } };
  let i = 0;
  while (i < src.length) {
    const ch = src[i];
    if (ch === "\\" && i + 1 < src.length && /[\\`*_{}[\]()#+\-.!|~>]/.test(src[i + 1])) { buf += src[i + 1]; i += 2; continue; }
    if (ch === "\n") { flush(); out.push({ t: "br" }); i++; continue; }
    if (ch === "`") {
      const run = src.slice(i).match(/^`+/)![0];
      const end = src.indexOf(run, i + run.length);
      if (end > i) { flush(); out.push({ t: "code", v: src.slice(i + run.length, end).trim() || src.slice(i + run.length, end) }); i = end + run.length; continue; }
      buf += run; i += run.length; continue;
    }
    if (ch === "[") {
      const close = findClose(src, i + 1, "[", "]");
      if (close > 0 && src[close + 1] === "(") {
        const pEnd = findClose(src, close + 2, "(", ")");
        if (pEnd > 0) {
          const target = src.slice(close + 2, pEnd).trim().split(/\s+/)[0].replace(/^<|>$/g, "");
          const href = safeLink(target);
          const label = parseInline(src.slice(i + 1, close));
          flush();
          if (href) out.push({ t: "link", href, c: label });
          else out.push(...label);  // unsafe or relative link: keep the words, drop the link
          i = pEnd + 1;
          continue;
        }
      }
    }
    if (ch === "~" && src[i + 1] === "~") {
      const end = src.indexOf("~~", i + 2);
      if (end > i + 2) { flush(); out.push({ t: "del", c: parseInline(src.slice(i + 2, end)) }); i = end + 2; continue; }
    }
    if (ch === "*" || ch === "_") {
      const dbl = src[i + 1] === ch;
      const mark = dbl ? ch + ch : ch;
      const after = src[i + mark.length];
      const before = i > 0 ? src[i - 1] : " ";
      // "_" only opens after a space or an opening bracket/quote, so file paths like src/__init__.py stay as text.
      const opens = after !== undefined && !/\s/.test(after) && (ch === "*" || UNDERSCORE_OPEN.test(before));
      if (opens) {
        const end = findEmphasisEnd(src, i + mark.length, mark);
        if (end > 0) {
          flush();
          out.push({ t: dbl ? "strong" : "em", c: parseInline(src.slice(i + mark.length, end)) });
          i = end + mark.length;
          continue;
        }
      }
      buf += mark; i += mark.length; continue;
    }
    buf += ch; i++;
  }
  flush();
  return out;
}

function findClose(s: string, from: number, open: string, close: string): number {
  let depth = 0;
  for (let k = from; k < s.length; k++) {
    if (s[k] === "\\") { k++; continue; }
    if (s[k] === "\n" && s[k + 1] === "\n") return -1;
    if (s[k] === open) depth++;
    else if (s[k] === close) { if (depth === 0) return k; depth--; }
  }
  return -1;
}

function findEmphasisEnd(s: string, from: number, mark: string): number {
  const ch = mark[0];
  for (let k = from; k < s.length; k++) {
    if (s[k] === "\\") { k++; continue; }
    if (s[k] === "`") { const run = s.slice(k).match(/^`+/)![0]; const e = s.indexOf(run, k + run.length); if (e > 0) { k = e + run.length - 1; continue; } }
    if (s.startsWith(mark, k) && k > from && !/\s/.test(s[k - 1])) {
      if (mark.length === 1 && s[k + 1] === ch) { k++; continue; }  // part of a ** / __ run, not our closer
      const next = s[k + mark.length];
      if (ch === "_" && next !== undefined && !PUNCT_OR_SPACE.test(next)) continue;  // snake_case_words stay as text
      return k;
    }
  }
  return -1;
}

/** Plain text of inline nodes (for titles, tests). */
export function inlineText(c: Inline[]): string {
  return c.map((n) => (n.t === "text" || n.t === "code" ? n.v : n.t === "br" ? "\n" : inlineText(n.c))).join("");
}
