"use client";

import { useEffect, useState } from "react";

/** Light, dark, or follow the computer's setting. Saved per browser. */
export type ThemePref = "light" | "dark" | "system";
import { DARK, KEY } from "./theme-script";


function readPref(): ThemePref {
  try {
    const p = localStorage.getItem(KEY);
    return p === "light" || p === "dark" ? p : "system";
  } catch {
    return "system";
  }
}

function apply(pref: ThemePref) {
  const dark = pref === "dark" || (pref === "system" && window.matchMedia(DARK).matches);
  const el = document.documentElement;
  el.dataset.theme = dark ? "dark" : "light";
  el.style.colorScheme = dark ? "dark" : "light"; // native controls, scrollbars and form fields follow too
}

/** The saved choice, a setter, and live updates when the computer switches while on "system". */
export function useTheme(): [ThemePref, (p: ThemePref) => void] {
  // Read the saved choice straight away (the menu showing it is closed on the server render, so nothing mismatches).
  const [pref, setPref] = useState<ThemePref>(() => (typeof window === "undefined" ? "system" : readPref()));
  useEffect(() => {
    apply(pref);
    if (pref !== "system") return;
    const mq = window.matchMedia(DARK);
    const onChange = () => apply("system");
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [pref]);
  const choose = (p: ThemePref) => {
    try { if (p === "system") localStorage.removeItem(KEY); else localStorage.setItem(KEY, p); } catch { /* private mode: applies for this visit */ }
    setPref(p);
  };
  return [pref, choose];
}

/**
 * What the browser reports for prefers-color-scheme, live. On Windows this is the browser's own appearance setting
 * (Edge: Settings > Appearance > Overall appearance; Chrome: Settings > Appearance > Mode), which can differ from
 * the Windows setting. Shown next to "System" so a mismatch is visible.
 */
export function useSystemDark(): boolean {
  const [dark, setDark] = useState(() => typeof window !== "undefined" && window.matchMedia(DARK).matches);
  useEffect(() => {
    const mq = window.matchMedia(DARK);
    const onChange = () => setDark(mq.matches);
    onChange();
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);
  return dark;
}
