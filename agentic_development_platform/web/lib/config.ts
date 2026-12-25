import type { ConfigField, ConfigValue } from "./types";

/** Turns what the user typed into the value sent to the agent; returns an error message for bad numbers. */
export function parseInput(f: ConfigField, raw: string | boolean): { value: ConfigValue; error?: string } {
  if (f.type === "bool") return { value: Boolean(raw) };
  const s = String(raw).trim();
  if (f.type === "int") {
    if (!/^-?\d+$/.test(s)) return { value: null, error: "Enter a whole number" };
    return { value: Number(s) };
  }
  if (f.type === "float") {
    if (s === "" || Number.isNaN(Number(s))) return { value: null, error: "Enter a number" };
    return { value: Number(s) };
  }
  return { value: f.type === "path" ? s : String(raw) };
}

export const display = (v: ConfigValue) => (v === null || v === undefined ? "" : typeof v === "boolean" ? (v ? "On" : "Off") : String(v));

export const sourceLabel = (f: ConfigField) =>
  f.kind === "secret" ? (f.is_set ? "Set in .env" : "Missing")
    : f.source === "ui" ? "Saved here" : f.source === "env" ? "From .env" : "Default";

/** Only the fields whose draft differs from the current value. */
export function changes(fields: ConfigField[], drafts: Record<string, string | boolean>): { values: Record<string, ConfigValue>; errors: Record<string, string> } {
  const values: Record<string, ConfigValue> = {};
  const errors: Record<string, string> = {};
  for (const f of fields) {
    if (f.kind !== "edit" || !(f.key in drafts)) continue;
    const p = parseInput(f, drafts[f.key]);
    if (p.error) { errors[f.key] = p.error; continue; }
    if (p.value !== f.value && !(p.value === "" && f.value === null)) values[f.key] = p.value;
  }
  return { values, errors };
}
