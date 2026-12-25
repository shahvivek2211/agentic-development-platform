"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useApi } from "@/lib/api";
import type { ApprovalSummary, TriageCounts } from "@/lib/types";
import { useSystemDark, useTheme, type ThemePref } from "@/lib/theme";
import { ToastProvider } from "./toast";

const ICONS: Record<string, ReactNode> = {
  home: <><rect x="3" y="3" width="7" height="9" rx="1" /><rect x="14" y="3" width="7" height="5" rx="1" /><rect x="14" y="12" width="7" height="9" rx="1" /><rect x="3" y="16" width="7" height="5" rx="1" /></>,
  triage: <><path d="M3 5h18l-7 8v6l-4-2v-4z" /></>,
  requests: <><path d="M4 13h4l2 3h4l2-3h4" /><path d="M5 5h14l1 8v6H4v-6z" /></>,
  approvals: <><circle cx="12" cy="12" r="9" /><path d="M8 12l3 3 5-6" /></>,
  releases: <><path d="M12 15V4M7 9l5-5 5 5" /><path d="M5 15v5h14v-5" /></>,
  kpis: <><path d="M4 20h16" /><path d="M7 16v-5M12 16V7M17 16v-8" /></>,
  log: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
  settings: <><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0" /><circle cx="16" cy="6" r="2" /><circle cx="10" cy="12" r="2" /><circle cx="18" cy="18" r="2" /></>,
};

const NAV = [
  { id: "home", label: "Overview", href: "/" },
  { id: "triage", label: "Triage", href: "/triage" },
  { id: "requests", label: "Requests", href: "/requests" },
  { id: "approvals", label: "Approvals", href: "/approvals" },
  { id: "releases", label: "Releases", href: "/releases" },
  { id: "kpis", label: "KPIs", href: "/kpis" },
  { id: "log", label: "Run log", href: "/log" },
  { id: "settings", label: "Settings", href: "/settings", desktopOnly: true }, // on phones: profile menu
];

export function Shell({ children, userName }: { children: ReactNode; userName: string }) {
  const path = usePathname();
  const { data } = useApi<ApprovalSummary[]>("approvals?status=waiting", 20000);
  const { data: triage } = useApi<TriageCounts>("triage/counts", 20000);
  const badges: Record<string, number> = { approvals: data?.length ?? 0, triage: (triage?.requests ?? 0) + (triage?.messages ?? 0) };
  const active = (href: string) => (href === "/" ? path === "/" || path.startsWith("/agents") : path.startsWith(href));
  return (
    <ToastProvider>
      <div className="flex min-h-screen flex-col md:h-screen md:flex-row">
        <nav aria-label="Main" className="fixed bottom-0 left-0 right-0 z-30 flex justify-around bg-rail px-2 py-2 md:sticky md:top-0 md:bottom-auto md:h-screen md:self-start md:overflow-y-auto md:overflow-x-hidden md:px-1 md:w-[88px] md:flex-none md:flex-col md:items-center md:justify-start md:gap-3 md:py-6">
          <div aria-hidden="true" className="mb-4 hidden h-14 w-14 items-center justify-center rounded-2xl bg-primary-container text-on-primary-container md:flex">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3" /><circle cx="5" cy="5" r="2" /><circle cx="19" cy="5" r="2" /><circle cx="5" cy="19" r="2" /><circle cx="19" cy="19" r="2" /><path d="M7 7l3 3M17 7l-3 3M7 17l3-3M17 17l-3-3" /></svg>
          </div>
          {NAV.map((n) => {
            const on = active(n.href);
            return (
              <Link key={n.id} href={n.href} aria-current={on ? "page" : undefined} className={`${n.desktopOnly ? "hidden md:flex" : "flex"} min-h-14 w-16 flex-col items-center gap-1 text-on-surface-variant md:w-20`}>
                <span className={`relative flex h-8 w-14 items-center justify-center rounded-2xl ${on ? "bg-secondary-container text-on-secondary-container" : ""}`}>
                  <svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">{ICONS[n.id]}</svg>
                  {(badges[n.id] ?? 0) > 0 && <span className="absolute right-1 top-0 h-4 min-w-4 rounded-lg bg-error px-1 text-center text-[11px] font-medium leading-4 text-on-error">{badges[n.id]}</span>}
                </span>
                <span className={`text-xs ${on ? "font-bold text-on-surface" : "font-medium"}`}>{n.label}</span>
              </Link>
            );
          })}
        </nav>
        <main className="relative flex min-w-0 flex-1 flex-col gap-6 px-4 pb-28 md:h-screen md:overflow-y-auto md:px-6 md:pb-8 md:*:shrink-0">
          <ProfileBar userName={userName} />
          {children}
        </main>
      </div>
    </ToastProvider>
  );
}

const THEMES: [ThemePref, string][] = [["light", "Light"], ["dark", "Dark"], ["system", "System"]];

function ProfileBar({ userName }: { userName: string }) {
  const [open, setOpen] = useState(false);
  const [theme, setTheme] = useTheme();
  const systemDark = useSystemDark();
  const router = useRouter();
  const path = usePathname();
  const box = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  // Close on a click or tap anywhere outside the menu, on Escape (focus goes back to the button), and on navigation.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); toggle.current?.focus(); } };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("pointerdown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);
  useEffect(() => setOpen(false), [path]);
  async function signOut() {
    await fetch("/api/logout", { method: "POST" });
    router.push("/login");
    router.refresh();
  }
  return (
    <div ref={box} className="fixed right-4 top-3 z-40 md:right-6">
      <button ref={toggle} onClick={() => setOpen(!open)} aria-label="Your profile" aria-haspopup="menu" aria-expanded={open} className="flex h-12 w-12 items-center justify-center rounded-full">
        <span aria-hidden="true" className="flex h-9 w-9 items-center justify-center rounded-full bg-primary text-on-primary">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="8" r="4" /><path d="M4 21c0-4 4-6 8-6s8 2 8 6" /></svg>
        </span>
      </button>
      {open && (
        <div role="menu" aria-label="Profile" className="absolute right-0 top-14 z-30 w-72 rounded-xl bg-surface py-2 shadow-menu">
          <div className="border-b border-divider px-4 pb-3 pt-2">
            <div className="text-base font-medium">{userName}</div>
            <div className="text-sm text-on-surface-variant">Decisions are recorded under this name</div>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-divider px-4 py-3">
            <span id="theme-label" className="text-sm">Theme</span>
            <div role="radiogroup" aria-labelledby="theme-label" className="ml-auto flex overflow-hidden rounded-full border border-outline">
              {THEMES.map(([id, label]) => (
                <button key={id} role="radio" aria-checked={theme === id} onClick={() => setTheme(id)}
                  className={`h-8 px-3 text-xs font-medium ${theme === id ? "bg-secondary-container text-on-secondary-container" : "text-on-surface-variant"}`}>{label}</button>
              ))}
            </div>
            {theme === "system" && (
              <span className="w-full text-xs text-on-surface-variant">Your browser reports {systemDark ? "dark" : "light"}. If that is wrong, set the browser’s appearance to follow the device.</span>
            )}
          </div>
          <Link role="menuitem" href="/settings" onClick={() => setOpen(false)} className="flex h-12 w-full items-center px-4 text-left text-sm">Agent settings</Link>
          <button role="menuitem" onClick={signOut} className="h-12 w-full px-4 text-left text-sm">Sign out</button>
        </div>
      )}
    </div>
  );
}

export function PageHeader({ title, sub, back }: { title: string; sub?: string; back?: { href: string; label: string } }) {
  const [scrolled, setScrolled] = useState(false);
  useEffect(() => {
    // The page scrolls inside <main> on desktop and on the window on phones; listen to both.
    const main = document.querySelector("main");
    const onScroll = () => setScrolled(window.scrollY > 0 || (main?.scrollTop ?? 0) > 0);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    main?.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      main?.removeEventListener("scroll", onScroll);
    };
  }, []);
  return (
    <header className={`sticky top-0 z-30 -mx-4 flex min-h-[72px] items-center gap-3 border-b bg-background px-4 py-3 md:-mx-6 md:px-6 ${scrolled ? "border-divider" : "border-transparent"}`}>
      {back && (
        <Link href={back.href} aria-label={back.label} className="flex h-12 w-12 items-center justify-center rounded-full">
          <svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M19 12H5M11 6l-6 6 6 6" /></svg>
        </Link>
      )}
      <div className="flex flex-col gap-0.5 pr-14">
        <h1 className="m-0 text-[22px] font-normal leading-7">{title}</h1>
        {sub && <span className="text-sm text-on-surface-variant">{sub}</span>}
      </div>
    </header>
  );
}
