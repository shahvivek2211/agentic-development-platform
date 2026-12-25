// Shared by app/layout.tsx (server) and lib/theme.ts (client). No "use client" here, so the server gets the real string.
export const KEY = "sf-theme";
export const DARK = "(prefers-color-scheme: dark)";

/**
 * Runs in <head> before the page paints (app/layout.tsx), so a dark page never flashes white.
 * Keep it in step with apply() in lib/theme.ts.
 */
export const THEME_SCRIPT = `(function(){try{var p=localStorage.getItem("${KEY}")||"system";var d=p==="dark"||(p!=="light"&&window.matchMedia("${DARK}").matches);var e=document.documentElement;e.dataset.theme=d?"dark":"light";e.style.colorScheme=d?"dark":"light";}catch(_){}})();`;
