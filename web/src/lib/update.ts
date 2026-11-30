import { useEffect, useState } from "react";

import { api } from "./api";

// "Forgeyard was updated — reload" (1.6.4 PR 3, #191). The page knows the build it loaded (the meta the build wrote
// into index.html) and the version the server first named; GET /api/info names the server's now. Asked every 5
// minutes while the tab is visible, and when the tab becomes visible again (at most once a minute): one small GET.
// The banner never reloads by itself: a form being filled would be lost.

export const CHECK_EVERY_MS = 5 * 60 * 1000;
export const FOCUS_AT_MOST_MS = 60 * 1000;

export type Seen = { build: string | null; version: string | null };

/** The rule: another build, or another version, than the page loaded with. Missing on either side (a server older
 * than 1.6.4, a dev server without a build): no banner. */
export function updated(loaded: Seen, now: Seen): boolean {
  if (loaded.build && now.build && loaded.build !== now.build) return true;
  return !!(loaded.version && now.version && loaded.version !== now.version);
}

/** The build id the loaded page carries, or null (`npm run dev`, a build older than 1.6.4). */
export function loadedBuild(doc: Document = document): string | null {
  const id = doc.querySelector('meta[name="forgeyard-build"]')?.getAttribute("content") ?? "";
  return /^[0-9a-f]{12}$/.test(id) ? id : null;
}

type Info = { version?: string; build?: string | null };

/** True once the server runs another build or version than this page. Checks only while `enabled` (signed in). */
export function useUpdated(enabled: boolean): boolean {
  const [isUpdated, setUpdated] = useState(false);
  useEffect(() => {
    if (!enabled || isUpdated) return;
    let alive = true;
    let last = 0;
    let loadedVersion: string | null = null;
    const build = loadedBuild();
    const check = async () => {
      last = Date.now();
      try {
        const r = await api<Info>("/info");
        const now: Seen = { build: typeof r.build === "string" ? r.build : null, version: typeof r.version === "string" ? r.version : null };
        loadedVersion ??= now.version;      // the version the page loaded with: the first the server named
        if (alive && updated({ build, version: loadedVersion }, now)) setUpdated(true);
      } catch {
        // Signed out, or the server is restarting: ask again at the next check.
      }
    };
    void check();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void check();
    }, CHECK_EVERY_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible" && Date.now() - last >= FOCUS_AT_MOST_MS) void check();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      alive = false;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [enabled, isUpdated]);
  return isUpdated;
}
