// Preview only (not for a release): three visual variants of the console, switched with ?theme=a|b|c and kept in
// this browser. "current" is the shipped look and sets no attribute, so nothing changes without the flag.
//   a: typography (CJK-first font stack for zh-TW, larger titles, looser line height, blue-black text)
//   b: a + warm background, soft tint grouping, rounded light cards, the accent kept to primary actions
//   c: b + empty states that show an example and one action, and one numbered step style
import { useSyncExternalStore } from "react";

export type Theme = "current" | "a" | "b" | "c";
export const THEMES: readonly Theme[] = ["current", "a", "b", "c"];
export const THEME_KEY = "forgeyard.preview.theme";

export function isTheme(v: unknown): v is Theme {
  return typeof v === "string" && (THEMES as readonly string[]).includes(v);
}

let memoryChoice: Theme = "current";
const listeners = new Set<() => void>();

function stored(): Theme {
  try {
    const v = localStorage.getItem(THEME_KEY);
    return isTheme(v) ? v : "current";
  } catch {
    return memoryChoice;
  }
}

export function getTheme(): Theme {
  return stored();
}

// The attribute on <html> the stylesheet keys on; absent for the current look.
export function applyTheme(theme: Theme, root: HTMLElement = document.documentElement): void {
  if (theme === "current") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", theme);
}

export function setTheme(theme: Theme): void {
  memoryChoice = theme;
  try {
    if (theme === "current") localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, theme);
  } catch {
    /* storage blocked: kept in memory for this page */
  }
  applyTheme(theme);
  listeners.forEach((fn) => fn());
}

// Before the first paint: a ?theme= in the address wins and is remembered; otherwise the remembered one.
export function initTheme(search: string = typeof location === "undefined" ? "" : location.search): Theme {
  const asked = new URLSearchParams(search).get("theme");
  if (isTheme(asked)) setTheme(asked);
  else applyTheme(stored());
  return getTheme();
}

export function subscribeTheme(fn: () => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

export function useTheme(): Theme {
  return useSyncExternalStore(subscribeTheme, getTheme, () => "current");
}
