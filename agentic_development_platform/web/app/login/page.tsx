"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

export default function Login() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, password }) });
    if (r.ok) { router.push("/"); router.refresh(); return; }
    const j = await r.json().catch(() => ({}));
    setError(j.detail ?? "Could not sign in.");
    setBusy(false);
  }

  const field = "h-14 rounded border border-outline px-4 text-base text-on-surface";
  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <form onSubmit={submit} aria-label="Sign in" className="flex w-full max-w-sm flex-col gap-5 rounded-xl border border-outline-variant p-6">
        <div className="flex items-center gap-3">
          <span aria-hidden="true" className="flex h-12 w-12 items-center justify-center rounded-2xl bg-primary-container text-on-primary-container">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3" /><circle cx="5" cy="5" r="2" /><circle cx="19" cy="5" r="2" /><circle cx="5" cy="19" r="2" /><circle cx="19" cy="19" r="2" /><path d="M7 7l3 3M17 7l-3 3M7 17l3-3M17 17l-3-3" /></svg>
          </span>
          <h1 className="m-0 text-[22px] font-normal">Agentic Development Platform</h1>
        </div>
        <label className="flex flex-col gap-1 text-xs font-medium text-on-surface-variant">Your name
          <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" className={field} placeholder="Shown on every decision you make" />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-on-surface-variant">Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" className={field} />
        </label>
        {error && <span role="alert" className="text-xs text-error">{error}</span>}
        <button disabled={busy} className="h-10 rounded-full bg-primary text-sm font-medium text-on-primary disabled:opacity-50">{busy ? "Signing in…" : "Sign in"}</button>
      </form>
    </main>
  );
}
