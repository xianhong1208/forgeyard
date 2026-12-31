// Day and night mode of the console. The choice is kept in this browser; until one is made the console follows the
// system's light/dark setting. `data-mode="dark"` on <html> is what the stylesheet keys on; public/mode.js sets it
// before the first paint (the page's CSP allows no inline script), this module keeps it up to date afterwards.
// Independent of the preview's ?theme= (lib/theme.ts): every theme has a night version.
import { useSyncExternalStore } from "react";

export type Mode = "light" | "dark";
export const MODE_KEY = "forgeyard.mode"; // public/mode.js reads the same key
export const REVEAL_MS = 520;

const listeners = new Set<() => void>();
let memoryChoice: Mode | null = null;

function isMode(v: unknown): v is Mode {
  return v === "light" || v === "dark";
}

function matches(query: string): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(query).matches;
}

export function storedMode(): Mode | null {
  try {
    const v = localStorage.getItem(MODE_KEY);
    return isMode(v) ? v : null;
  } catch {
    return memoryChoice;
  }
}

export function systemMode(): Mode {
  return matches("(prefers-color-scheme: dark)") ? "dark" : "light";
}

export function getMode(): Mode {
  return storedMode() ?? systemMode();
}

export function applyMode(mode: Mode, root: HTMLElement = document.documentElement): void {
  root.setAttribute("data-mode", mode);
}

export function setMode(mode: Mode): void {
  memoryChoice = mode;
  try {
    localStorage.setItem(MODE_KEY, mode);
  } catch {
    /* storage blocked: kept in memory for this page */
  }
  applyMode(mode);
  listeners.forEach((fn) => fn());
}

export function initMode(): Mode {
  const mode = getMode();
  applyMode(mode);
  return mode;
}

export function subscribeMode(fn: () => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

export function useMode(): Mode {
  return useSyncExternalStore(subscribeMode, getMode, () => "light");
}

// The radius that reaches the farthest corner of the window from (x, y).
export function revealRadius(x: number, y: number, width: number, height: number): number {
  return Math.hypot(Math.max(x, width - x), Math.max(y, height - y));
}

type ViewTransitionDoc = Document & { startViewTransition?: (update: () => void) => { ready: Promise<void> } };

// Switch to `next`. Where the browser can, the new look spreads out as a circle from `origin` (the button's centre);
// without the View Transitions API, or when the person asked for less motion, it switches at once.
// `apply` makes the change (the toggle passes one that also re-renders React synchronously, inside the snapshot).
export function switchMode(next: Mode, origin: { x: number; y: number }, apply: (m: Mode) => void = setMode): void {
  const doc = document as ViewTransitionDoc;
  if (typeof doc.startViewTransition !== "function" || matches("(prefers-reduced-motion: reduce)")) {
    apply(next);
    return;
  }
  const { x, y } = origin;
  const r = revealRadius(x, y, window.innerWidth, window.innerHeight);
  const transition = doc.startViewTransition(() => apply(next));
  transition.ready
    .then(() => {
      document.documentElement.animate(
        { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${r}px at ${x}px ${y}px)`] },
        { duration: REVEAL_MS, easing: "cubic-bezier(0.22, 1, 0.36, 1)", pseudoElement: "::view-transition-new(root)" },
      );
    })
    .catch(() => {
      /* the transition was skipped (another one started): the mode is already applied */
    });
}
