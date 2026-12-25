import { describe, expect, it } from "vitest";
import { type Block, inlineText, parseInline, parseMarkdown } from "../lib/markdown";

type ListBlock = Extract<Block, { items: unknown }>;
type TableBlock = Extract<Block, { t: "table" }>;

const SPEC = `# Spec: FORM PDF Form download per FORM

## Context
Taylor needs to download a PDF “form” for each FORM.

This affects:
- **Quality → FORM** pages where users view and act on FORM projects.
- **FORM backend (API)** to render a printable PDF for a specific **form_id**.

Epic/Feature: **[FORM] View/Extract FORM** (chosen because it is about a printable representation).

## Expected
1. A user opens a specific FORM project in the **FORM** module.
2. The user clicks a **Download PDF** action for that FORM.`;

describe("markdown blocks", () => {
  it("turns analyst-agent's spec into headings, paragraphs and lists", () => {
    const b = parseMarkdown(SPEC);
    expect(b.map((x) => x.t)).toEqual(["h", "h", "p", "p", "ul", "p", "h", "ol"]);
    expect(b[0]).toMatchObject({ t: "h", level: 1 });
    expect(b[1]).toMatchObject({ t: "h", level: 2 });
    const ul = b[4] as ListBlock;
    expect(ul.items).toHaveLength(2);
    expect(ul.items[0].c[0]).toEqual({ t: "strong", c: [{ t: "text", v: "Quality → FORM" }] });
    expect(inlineText(ul.items[1].c)).toBe("FORM backend (API) to render a printable PDF for a specific form_id.");
    const ol = b[7] as ListBlock;
    expect(ol.items).toHaveLength(2);
    expect(ol.start).toBe(1);
  });

  it("keeps nothing of the markup as literal text", () => {
    const all = JSON.stringify(parseMarkdown(SPEC));
    expect(all).not.toContain("**");
    expect(all).not.toContain("##");
  });

  it("nests lists, keeps line breaks, and handles code, quotes, rules and tables", () => {
    const b = parseMarkdown("- a\n  - b\n- c\n\nline 1\nline 2\n\n```\n**not bold**\n```\n\n> quoted\n\n---\n\n| A | B |\n|---|---|\n| 1 | **2** |");
    expect(b.map((x) => x.t)).toEqual(["ul", "p", "pre", "quote", "hr", "table"]);
    const ul = b[0] as ListBlock;
    expect(ul.items).toHaveLength(2);
    expect(ul.items[0].sub[0]).toMatchObject({ t: "ul" });
    expect((b[1] as { c: unknown[] }).c).toContainEqual({ t: "br" });
    expect(b[2]).toEqual({ t: "pre", v: "**not bold**" });
    const t = b[5] as TableBlock;
    expect(t.rows[0][1]).toEqual([{ t: "strong", c: [{ t: "text", v: "2" }] }]);
  });

  it("starts an ordered list at its first number and keeps blank-line separated items together", () => {
    const b = parseMarkdown("3. three\n\n4. four");
    expect(b).toHaveLength(1);
    expect(b[0]).toMatchObject({ t: "ol", start: 3 });
  });

  it("handles empty input", () => {
    expect(parseMarkdown("")).toEqual([]);
    expect(parseMarkdown(null)).toEqual([]);
  });
});

describe("markdown inline", () => {
  it("bold, italic, strike and code", () => {
    expect(parseInline("a **b** *c* _d_ ~~e~~ `f*g*`")).toEqual([
      { t: "text", v: "a " }, { t: "strong", c: [{ t: "text", v: "b" }] }, { t: "text", v: " " },
      { t: "em", c: [{ t: "text", v: "c" }] }, { t: "text", v: " " }, { t: "em", c: [{ t: "text", v: "d" }] },
      { t: "text", v: " " }, { t: "del", c: [{ t: "text", v: "e" }] }, { t: "text", v: " " }, { t: "code", v: "f*g*" },
    ]);
  });

  it("leaves snake_case, file paths, lone stars and escapes as text", () => {
    for (const s of ["form_id and part_number", "src/__init__.py", "2 * 3 = 6", "Read src/product/form/pdf_export.py"]) {
      expect(parseInline(s)).toEqual([{ t: "text", v: s }]);
    }
    expect(parseInline("\\*\\*not bold\\*\\*")).toEqual([{ t: "text", v: "**not bold**" }]);
    expect(parseInline("**unclosed")).toEqual([{ t: "text", v: "**unclosed" }]);
  });

  it("links only to http(s); other links keep their words", () => {
    expect(parseInline("[Boards](https://dev.azure.com/x)")).toEqual([{ t: "link", href: "https://dev.azure.com/x", c: [{ t: "text", v: "Boards" }] }]);
    expect(parseInline("[click](javascript:alert(1))")).toEqual([{ t: "text", v: "click" }]);
    expect(parseInline("[file](./local.md)")).toEqual([{ t: "text", v: "file" }]);
  });

  it("never turns HTML into markup", () => {
    expect(parseInline('<img src=x onerror="alert(1)">')).toEqual([{ t: "text", v: '<img src=x onerror="alert(1)">' }]);
  });
});
