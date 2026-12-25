"use client";

import useSWR, { mutate as globalMutate } from "swr";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(`/api/factory/${path}`, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (r.status === 401 && typeof window !== "undefined") window.location.href = "/login";
  if (!r.ok) {
    let detail = r.statusText;
    try { const j = await r.json(); detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch { /* keep statusText */ }
    throw new ApiError(r.status, detail);
  }
  if (r.status === 204) return undefined as T;
  return r.json() as Promise<T>;
}

/** Upload one file (multipart). The browser sets the Content-Type with its boundary. */
export async function upload<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append("file", file, file.name);
  const r = await fetch(`/api/factory/${path}`, { method: "POST", body: form });
  if (r.status === 401 && typeof window !== "undefined") window.location.href = "/login";
  if (!r.ok) {
    let detail = r.statusText;
    try { const j = await r.json(); detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch { /* keep statusText */ }
    throw new ApiError(r.status, detail);
  }
  return r.json() as Promise<T>;
}

export const get = <T,>(path: string) => request<T>("GET", path);
export const post = <T,>(path: string, body?: unknown) => request<T>("POST", path, body ?? {});
export const del = (path: string) => request<void>("DELETE", path);

/** Polls so the queue and agent states stay fresh without a reload. refreshMs may depend on the latest data
 * (e.g. poll faster while an agent is running). */
export function useApi<T>(path: string | null, refreshMs: number | ((latest?: T) => number) = 15000) {
  return useSWR<T, ApiError>(path, (p: string) => get<T>(p), { refreshInterval: refreshMs, revalidateOnFocus: true });
}

export const refreshAll = () => globalMutate(() => true);
