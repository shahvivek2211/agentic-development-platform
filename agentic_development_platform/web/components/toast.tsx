"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

const Ctx = createContext<(msg: string) => void>(() => {});
export const useToast = () => useContext(Ctx);

/** How long a toast stays once the person can actually see it. */
const SHOW_MS = 5000;

/** True while this tab is visible and the window has focus (not another tab, app or screen). */
function useOnScreen(): boolean {
  const [on, setOn] = useState(true);
  useEffect(() => {
    const check = () => setOn(document.visibilityState === "visible" && document.hasFocus());
    check();
    document.addEventListener("visibilitychange", check);
    window.addEventListener("focus", check);
    window.addEventListener("blur", check);
    return () => {
      document.removeEventListener("visibilitychange", check);
      window.removeEventListener("focus", check);
      window.removeEventListener("blur", check);
    };
  }, []);
  return on;
}

export function ToastProvider({ children }: { children: ReactNode }) {
  // `id` changes with every toast, so the same text shown twice still gets its own 5 seconds.
  const [toast, setToast] = useState<{ msg: string; id: number } | null>(null);
  const show = useCallback((m: string) => setToast({ msg: m, id: Date.now() }), []);
  const onScreen = useOnScreen();

  // Count down only while the person is on this screen. If they leave, the toast waits for them;
  // when they come back it gets a fresh 5 seconds.
  useEffect(() => {
    if (!toast || !onScreen) return;
    const t = setTimeout(() => setToast((cur) => (cur?.id === toast.id ? null : cur)), SHOW_MS);
    return () => clearTimeout(t);
  }, [toast, onScreen]);

  return (
    <Ctx.Provider value={show}>
      {children}
      {toast && (
        <div role="status" className="fixed bottom-20 left-4 z-40 flex min-h-12 items-center gap-4 rounded bg-inverse-surface pl-4 pr-2 text-sm text-inverse-on-surface md:bottom-6 md:left-28">
          <span>{toast.msg}</span>
          <button onClick={() => setToast(null)} className="h-10 px-3 text-sm font-medium text-inverse-primary">Dismiss</button>
        </div>
      )}
    </Ctx.Provider>
  );
}
