import { useEffect, useState } from "react";

import { api } from "./api";

// GET /api/info (1.6.1, #190): the edition, and what extensions add. The community edition: no features.
// notify_sending (1.6.4): false on a server started with FORGEYARD_NOTIFY=off (absent from older servers: sending).
export type Info = { version: string; edition: string; features: string[]; audit_actions: string[]; notify_sending?: boolean };

// Every mounted useInfo, so refreshInfo() can hand them the server's new answer.
const listeners = new Set<(info: Info) => void>();

/** The server's info, asked once per mount and only when `enabled` (only pages with extension entries need it). null
 * until it answers, and when it cannot (an older server): then no extension entry is shown. Updated in place when
 * anything calls refreshInfo(). */
export function useInfo(enabled = true): Info | null {
  const [info, setInfo] = useState<Info | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    const set = (r: Info) => alive && setInfo(r);
    listeners.add(set);
    api<Info>("/info").then(set, () => undefined);
    return () => {
      alive = false;
      listeners.delete(set);
    };
  }, [enabled]);
  return info;
}

/** Ask GET /api/info again and give every mounted useInfo the answer (1.6.4, #191): for an extension's page after it
 * changed what the server lists (a licence installed, a feature switched on), so the menu, Setup health cards and
 * pages follow without a reload. Part of the extension interface (web/src/ext). The answer, or null when the server
 * did not answer (the pages keep what they had). */
export async function refreshInfo(): Promise<Info | null> {
  try {
    const r = await api<Info>("/info");
    listeners.forEach((l) => l(r));
    return r;
  } catch {
    return null;
  }
}

/** Whether an extension entry is shown: its feature is listed, and an admin-only one to admins only. */
export function shown(info: Info | null, entry: { feature: string; admin?: boolean }, admin: boolean): boolean {
  return !!info && info.features.includes(entry.feature) && (!entry.admin || admin);
}
