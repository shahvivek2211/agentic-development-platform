import { describe, expect, it } from "vitest";
import { safeEqual, sign, verify } from "../lib/session";
import { attachmentProblem, formatBytes, activityLabel, answersLabel, currentStep, migrationProblem, duration, ago, approveTicketsLabel, isAppLink, runLine, safeLink, took, VERDICT_LABEL, verdictKind, verdictLabel, workItemNumber } from "../lib/format";

describe("session", () => {
  it("round-trips and rejects tampering and expiry", async () => {
    const t = await sign({ name: "Alex", exp: Date.now() + 1000 }, "secret");
    expect((await verify(t, "secret"))?.name).toBe("Alex");
    expect(await verify(t, "other")).toBeNull();
    expect(await verify(t.slice(0, -2) + "xx", "secret")).toBeNull();
    const old = await sign({ name: "A", exp: 5 }, "secret");
    expect(await verify(old, "secret")).toBeNull();
    expect(await verify(undefined, "secret")).toBeNull();
  });
  it("compares passwords without early exit", () => {
    expect(safeEqual("abc", "abc")).toBe(true);
    expect(safeEqual("abc", "abd")).toBe(false);
    expect(safeEqual("abc", "abcd")).toBe(false);
  });
});

describe("format", () => {
  it("formats durations", () => {
    expect(took(30)).toBe("30 s");
    expect(took(3600)).toBe("1 h");
    expect(took(5400)).toBe("1 h 30 min");
    expect(ago(new Date(Date.now() - 3 * 60000).toISOString())).toBe("3 min");
  });
});

import { changes, parseInput, sourceLabel } from "../lib/config";
import type { ConfigField } from "../lib/types";

const field = (o: Partial<ConfigField>): ConfigField => ({
  key: "k", env_var: "K", group: "General", label: "K", help: "", kind: "edit", restart: false, info: {}, type: "text", options: [],
  source: "default", value: "", default: "", env_value: null, is_set: false, updated_by: "", updated_at: "", ...o,
});

describe("settings form", () => {
  it("parses numbers and flags", () => {
    expect(parseInput(field({ type: "int" }), "12").value).toBe(12);
    expect(parseInput(field({ type: "int" }), "1.5").error).toBeTruthy();
    expect(parseInput(field({ type: "float" }), "0.8").value).toBe(0.8);
    expect(parseInput(field({ type: "bool" }), true).value).toBe(true);
  });
  it("sends only real changes and never secrets", () => {
    const fields = [
      field({ key: "a", type: "int", value: 5 }), field({ key: "b", value: "x" }),
      field({ key: "c", kind: "secret", value: null }), field({ key: "d", type: "path", value: null }),
    ];
    const r = changes(fields, { a: "5", b: "y", c: "leak", d: "" });
    expect(r.values).toEqual({ b: "y" });
    expect(changes(fields, { a: "many" }).errors.a).toBeTruthy();
  });
  it("labels where a value comes from", () => {
    expect(sourceLabel(field({ source: "ui" }))).toBe("Saved here");
    expect(sourceLabel(field({ kind: "secret", is_set: false }))).toBe("Missing");
  });
});

describe("approval verdicts", () => {
  it("labels and colours dismissed decisions apart from sent back", () => {
    expect(VERDICT_LABEL.dismissed).toBe("Dismissed");
    expect(verdictKind("dismissed")).toBe("idle");
    expect(verdictKind("Dismissed")).toBe("idle");
    expect(verdictKind("sent_back")).toBe("waiting");
    expect(verdictKind("approved")).toBe("done");
  });
});

describe("runLine", () => {
  const base = { running: true, queued_next: false, started_at: new Date().toISOString(), current: "REQ-1", current_title: "Add export" };
  it("names the request being planned and says when a run is queued", () => {
    expect(runLine(base)).toMatch(/^Planning REQ-1 · Add export · since \d\d:\d\d$/);
    expect(runLine({ ...base, queued_next: true })).toMatch(/another run queued$/);
    expect(runLine({ ...base, current: null, current_title: null })).toMatch(/^Running · since/);
    expect(runLine({ ...base, running: false })).toBe("");
    expect(runLine(base, undefined, "Investigating")).toMatch(/^Investigating REQ-1 · Add export/);  // data-agent
    expect(runLine(null)).toBe("");
  });
});

describe("approveTicketsLabel", () => {
  it("says how many tickets will be created", () => {
    expect(approveTicketsLabel(3, 3)).toBe("Approve and create all 3 tickets");
    expect(approveTicketsLabel(1, 3)).toBe("Approve and create 1 of 3 tickets");
    expect(approveTicketsLabel(1, 1)).toBe("Approve and create the ticket");
  });
});

describe("verdictLabel", () => {
  it("says Rework for plans and Rejected for terms and drafts", () => {
    expect(verdictLabel("sent_back", "plan")).toBe("Rework requested");
    expect(verdictLabel("sent_back", "draft")).toBe("Rejected");
    expect(verdictLabel("sent_back", "term")).toBe("Rejected");
    expect(verdictKind("Rework requested")).toBe("waiting");
    expect(verdictKind("Rejected")).toBe("idle");
  });
});

describe("reference asks", () => {
  it("accepts only http(s) links for external apps", () => {
    expect(isAppLink("https://acme.example/inbox")).toBe(true);
    expect(isAppLink("  http://acme.example ")).toBe(true);
    expect(isAppLink("Acme")).toBe(false);
    expect(isAppLink("acme.example")).toBe(false);
    expect(isAppLink("javascript:alert(1)")).toBe(false);
    expect(isAppLink("")).toBe(false);
  });
});

describe("work item links", () => {
  it("links only to http(s) addresses", () => {
    expect(safeLink("https://dev.azure.com/example/Product/_workitems/edit/3085")).toBe("https://dev.azure.com/example/Product/_workitems/edit/3085");
    expect(safeLink("javascript:alert(1)")).toBeNull();
    expect(safeLink("C:\\agents\\data\\ana_workitems\\4.json")).toBeNull();
    expect(safeLink("data/ana_workitems/4.json")).toBeNull();
    expect(safeLink("")).toBeNull();
    expect(safeLink(null)).toBeNull();
  });
  it("shows ids as #number", () => {
    expect(workItemNumber("3085")).toBe("#3085");
    expect(workItemNumber("AB#2305")).toBe("#2305");
    expect(workItemNumber("#12")).toBe("#12");
  });
});

describe("live activity", () => {
  const t0 = "2026-11-30T10:00:00Z";
  const now = new Date("2026-11-30T10:01:12Z").getTime();
  it("counts time like a chat UI", () => {
    expect(duration(t0, "2026-11-30T10:00:09Z")).toBe("9 s");
    expect(duration(t0, null, now)).toBe("1 min 12 s");
    expect(duration(null)).toBe("");
  });
  it("labels thinking and other steps", () => {
    const think = { kind: "think", text: "Thinking", status: "active", at: t0, ended_at: null };
    expect(activityLabel(think, now)).toBe("Thinking…");
    expect(activityLabel({ ...think, status: "done", ended_at: "2026-11-30T10:00:09Z" })).toBe("Thought for 9 s");
    expect(activityLabel({ kind: "read", text: "Reading src/a.py", status: "active", at: t0, ended_at: null })).toBe("Reading src/a.py…");
    expect(activityLabel({ kind: "create", text: "Created #3085", status: "done", at: t0, ended_at: t0 })).toBe("Created #3085");
  });
  it("finds the step going on now", () => {
    expect(currentStep([{ status: "done" }, { status: "active", n: 2 }, { status: "done" }])).toEqual({ status: "active", n: 2 });
    expect(currentStep([{ status: "done" }])).toBeNull();
    expect(currentStep(null)).toBeNull();
  });
});

describe("answering agent questions", () => {
  it("says what will be sent", () => {
    expect(answersLabel(0, 3)).toBe("Send: use all of analyst-agent's assumptions");
    expect(answersLabel(0, 3, "data-agent")).toBe("Send: use all of data-agent's assumptions");
    expect(answersLabel(0, 1, "data-agent")).toBe("Send: use data-agent's assumption");
    expect(answersLabel(2, 3)).toBe("Send answers (2 of 3 answered)");
    expect(answersLabel(3, 3)).toBe("Send all 3 answers");
    expect(answersLabel(1, 1)).toBe("Send answer");
  });
});

describe("migration choice", () => {
  it("needs two different databases, and only for migrations", () => {
    expect(migrationProblem("index", "", "")).toBe("");
    expect(migrationProblem("migration", "", "product")).toContain("both databases");
    expect(migrationProblem("migration", "reporting_store", "")).toContain("both databases");
    expect(migrationProblem("migration", "product", "product")).toContain("two different");
    expect(migrationProblem("migration", "reporting_store", "product")).toBe("");
  });
});

describe("attachments", () => {
  it("formats sizes", () => {
    expect(formatBytes(500)).toBe("500 B");
    expect(formatBytes(2048)).toBe("2 KB");
    expect(formatBytes(2 * 1024 * 1024)).toBe("2.0 MB");
  });
  it("accepts images and documents up to 2 MB, in plain words otherwise", () => {
    expect(attachmentProblem({ name: "shot.PNG", size: 1000 })).toBe("");
    expect(attachmentProblem({ name: "data.xlsx", size: 2 * 1024 * 1024 })).toBe("");
    expect(attachmentProblem({ name: "big.pdf", size: 2 * 1024 * 1024 + 1 })).toContain("limit is 2 MB");
    expect(attachmentProblem({ name: "demo.mp4", size: 10 })).toContain("Video is not supported yet");
    expect(attachmentProblem({ name: "old.doc", size: 10 })).toContain("old Office");
    expect(attachmentProblem({ name: "run.exe", size: 10 })).toContain("attach an image");
    expect(attachmentProblem({ name: "empty.txt", size: 0 })).toContain("empty");
    expect(attachmentProblem({ name: "a.txt", size: 5 }, 6)).toContain("at most 6");
  });
});
