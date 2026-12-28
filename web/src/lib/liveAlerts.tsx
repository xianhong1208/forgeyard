import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { useT } from "../i18n/react";
import type { Alert } from "../pages/Notifications";
import { alertSubject, kindName } from "../pages/Notifications";
import { api, errorText } from "./api";

// 1.8.2 (#479): the alerts as they happen, for admins and operators (each sees what GET /api/notify/alerts shows them).
//
// One stream per browser, not per tab: the tab that holds the Web Lock opens GET /api/notify/alerts/stream (Server-
// Sent Events) and passes what it gets to the other tabs over a BroadcastChannel (a browser keeps about 6 connections
// per server over HTTP/1.1). A browser without Web Locks opens one stream per tab. When the stream fails, or sends
// nothing for WATCHDOG_MS (the server pings every 15 s), the list is read every POLL_MS and the stream tried again,
// waiting longer each time. Browser notifications only while a console tab is open, only after the person turned them
// on (which asks the browser's permission), and only from the tab that holds the stream.

export const WATCHDOG_MS = 45_000;
export const POLL_MS = 30_000;
const RETRY_FIRST_MS = 5_000;
const RETRY_MAX_MS = 300_000;
const LOCK = "forgeyard-alerts";
export const NOTIFY_KEY = "forgeyard.alertNotifications";

type Message = { event: "snapshot"; alerts: Alert[] } | { event: "upsert"; alert: Alert } | { event: "gone"; id: number };

export type LiveAlerts = {
  alerts: Alert[] | null;          // open alerts and those resolved in the last 10 minutes
  live: boolean;                   // false: read every 30 s until the stream is back
  error: string | null;
  ack: (a: Alert) => Promise<void>;
  notify: NotificationPermission | "off" | "unsupported";   // "off": the person has not turned them on here
  setNotify: (on: boolean) => Promise<void>;
};

const Context = createContext<LiveAlerts | null>(null);

export function useLiveAlerts(): LiveAlerts | null {
  return useContext(Context);
}

const STATE_ORDER: Record<string, number> = { firing: 0, pending: 1, resolved: 2 };
const SEVERITY_ORDER: Record<string, number> = { error: 0, warning: 1, info: 2 };

// The server's order: firing, pending, resolved; errors first; newest first.
export function sortAlerts(list: Alert[]): Alert[] {
  return [...list].sort((a, b) => (STATE_ORDER[a.state] ?? 3) - (STATE_ORDER[b.state] ?? 3)
    || (SEVERITY_ORDER[a.severity] ?? 3) - (SEVERITY_ORDER[b.severity] ?? 3) || b.id - a.id);
}

export function applyMessage(list: Alert[] | null, m: Message): Alert[] {
  if (m.event === "snapshot") return sortAlerts(m.alerts);
  const rest = (list ?? []).filter((a) => a.id !== (m.event === "gone" ? m.id : m.alert.id));
  return m.event === "gone" ? rest : sortAlerts([...rest, m.alert]);
}

function notifyState(): LiveAlerts["notify"] {
  if (typeof Notification === "undefined") return "unsupported";
  if (localStorage.getItem(NOTIFY_KEY) !== "on") return "off";
  return Notification.permission;
}

export function LiveAlertsProvider({ enabled, children }: { enabled: boolean; children: ReactNode }) {
  const t = useT();
  const [alerts, setAlerts] = useState<Alert[] | null>(null);
  const [live, setLive] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notify, setNotifyState] = useState<LiveAlerts["notify"]>(notifyState);
  const current = useRef<Alert[] | null>(null);
  const tRef = useRef(t);
  useEffect(() => { tRef.current = t; }, [t]);

  const apply = useCallback((m: Message, announce: boolean) => {
    const before = current.current;
    const next = applyMessage(before, m);
    current.current = next;
    setAlerts(next);
    if (announce && m.event === "upsert" && m.alert.state === "firing" && m.alert.severity !== "info"
        && before?.find((a) => a.id === m.alert.id)?.state !== "firing" && notifyState() === "granted") {
      const tr = tRef.current;
      new Notification(alertSubject(tr, m.alert), { body: kindName(tr, m.alert.kind), tag: m.alert.key });
    }
  }, []);

  useEffect(() => {
    if (!enabled) return;
    let stopped = false;
    let source: EventSource | null = null;
    let watchdog = 0, poller = 0, retry = 0;
    let wait = RETRY_FIRST_MS;
    const abort = new AbortController();
    const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
    const channel = locks && typeof BroadcastChannel !== "undefined" ? new BroadcastChannel(LOCK) : null;
    let leader = !channel;

    const deliver = (m: Message) => {
      apply(m, true);
      channel?.postMessage(m);
    };
    const poll = () => {
      api<{ alerts: Alert[] }>("/notify/alerts").then(
        (r) => { if (!stopped) { setError(null); deliver({ event: "snapshot", alerts: r.alerts }); } },
        (e) => { if (!stopped) setError(errorText(e)); },
      );
    };
    const fallback = () => {
      source?.close();
      source = null;
      window.clearTimeout(watchdog);
      setLive(false);
      if (!poller) {
        poll();
        poller = window.setInterval(poll, POLL_MS);
      }
      window.clearTimeout(retry);
      retry = window.setTimeout(open, wait);
      wait = Math.min(wait * 2, RETRY_MAX_MS);
    };
    const heard = () => {
      window.clearTimeout(watchdog);
      watchdog = window.setTimeout(fallback, WATCHDOG_MS);
    };
    const open = () => {
      if (stopped) return;
      if (typeof EventSource === "undefined") {
        fallback();
        return;
      }
      const es = new EventSource("/api/notify/alerts/stream");
      source = es;
      heard();
      es.addEventListener("snapshot", (e) => {
        heard();
        window.clearInterval(poller);
        poller = 0;
        wait = RETRY_FIRST_MS;
        setLive(true);
        setError(null);
        deliver({ event: "snapshot", alerts: JSON.parse((e as MessageEvent).data).alerts });
      });
      es.addEventListener("alert", (e) => {
        heard();
        const d = JSON.parse((e as MessageEvent).data);
        deliver(d.op === "gone" ? { event: "gone", id: d.id } : { event: "upsert", alert: d.alert });
      });
      es.addEventListener("ping", heard);
      // The server ends the stream: stopping (the browser reconnects by itself), or the session ended or the person
      // may no longer see alerts (reading the list then answers why: a 401 goes to the sign-in page).
      es.addEventListener("bye", (e) => {
        if (JSON.parse((e as MessageEvent).data).reason !== "server_stopping") fallback();
      });
      es.onerror = () => {
        if (es.readyState === EventSource.CLOSED) fallback();   // refused (401, 403): no reconnect by itself
      };
    };

    if (channel && locks) {
      channel.onmessage = (e: MessageEvent) => {
        const m = e.data as Message | { event: "hello" };
        if (m.event === "hello") {
          if (leader && current.current) channel.postMessage({ event: "snapshot", alerts: current.current });
        } else if (!leader) {
          apply(m, false);
          setLive(true);
        }
      };
      channel.postMessage({ event: "hello" });
      locks.request(LOCK, { signal: abort.signal }, () => {
        leader = true;
        open();
        return new Promise<void>((resolve) => abort.signal.addEventListener("abort", () => resolve()));
      }).catch(() => undefined);   // aborted while waiting for the lock: this tab closed or the person signed out
    } else {
      open();
    }
    return () => {
      stopped = true;
      abort.abort();
      source?.close();
      channel?.close();
      window.clearTimeout(watchdog);
      window.clearTimeout(retry);
      window.clearInterval(poller);
    };
  }, [enabled, apply]);

  const ack = useCallback(async (a: Alert) => {
    const r = await api<{ alert: Alert }>(`/notify/alerts/${a.id}/ack`, { method: "POST" });
    apply({ event: "upsert", alert: r.alert }, false);
  }, [apply]);

  const setNotify = useCallback(async (on: boolean) => {
    if (typeof Notification === "undefined") return;
    if (on && Notification.permission === "default") await Notification.requestPermission();
    localStorage.setItem(NOTIFY_KEY, on ? "on" : "off");
    setNotifyState(notifyState());
  }, []);

  const value = useMemo(() => (enabled ? { alerts, live, error, ack, notify, setNotify } : null),
    [enabled, alerts, live, error, ack, notify, setNotify]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}
