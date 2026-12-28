// @vitest-environment jsdom
// Live alerts (1.8.2, #479): the bell in the top bar for admins and operators, kept up to date by the alert stream
// (snapshot, upsert, gone), acknowledging from it, the fall back to reading the list every 30 s when the stream fails
// or goes quiet, browser notifications only after a click, and one stream per browser through Web Locks.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LiveAlertsProvider, NOTIFY_KEY, POLL_MS, WATCHDOG_MS, useLiveAlerts } from "./liveAlerts";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true,
  is_operator: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const OPS = { ...OWNER, id: 2, username: "ops", role: "user", is_owner: false, is_operator: true };
const MIA = { ...OWNER, id: 3, username: "mia", role: "user", is_owner: false, is_operator: false };
const ALERT = { id: 7, key: "machine.offline@machine:3", kind: "machine.offline", scope: "machine:3", severity: "error", state: "firing",
  facts: { machine: "gpu-01", path: "/machines/3" }, since_at: "2026-11-30T02:00:00Z", fired_at: "2026-11-30T02:02:00Z",
  resolved_at: null, last_sent_at: null, muted_until: null, flapping: false, held: null, sent: null, acked_at: null, acked_by: null,
  changed_at: "2026-11-30T02:02:00Z" };
const alert = (over: Record<string, unknown>) => ({ ...ALERT, ...over });

class FakeEventSource {
  static all: FakeEventSource[] = [];
  static CLOSED = 2;
  readyState = 1;
  onerror: (() => void) | null = null;
  listeners: Record<string, ((e: MessageEvent) => void)[]> = {};
  constructor(public url: string) {
    FakeEventSource.all.push(this);
  }
  addEventListener(name: string, fn: (e: MessageEvent) => void) {
    (this.listeners[name] ??= []).push(fn);
  }
  close() {
    this.readyState = 2;
  }
  emit(name: string, data: unknown) {
    act(() => this.listeners[name]?.forEach((fn) => fn({ data: JSON.stringify(data) } as MessageEvent)));
  }
}
const last = () => FakeEventSource.all[FakeEventSource.all.length - 1];

type Reply = { status: number; body: unknown };
function server(user: Record<string, unknown>, route: (url: string, init?: RequestInit) => Reply | undefined = () => undefined) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state" ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : url.startsWith("/api/advisor") ? { status: 200, body: { findings: [], counts: { error: 0, warning: 0, info: 0 }, badge: 0 } }
        : route(url, init) ?? { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}
const mount = () => render(<MemoryRouter initialEntries={["/nowhere"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
const bell = () => screen.findByRole("button", { name: /^Alerts: / });
const gets = (fetch: ReturnType<typeof server>) => fetch.mock.calls.filter(([u, i]) => u === "/api/notify/alerts" && (i?.method ?? "GET") === "GET").length;

beforeEach(() => {
  FakeEventSource.all = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("live alerts", () => {
  it("FY-WEB-1442 the bell follows the stream; an admin acknowledges from it and sees who acknowledged", async () => {
    const now = new Date().toISOString();
    const fetch = server(OWNER, (url, init) => url === "/api/notify/alerts/7/ack" && init?.method === "POST"
      ? { status: 200, body: { alert: alert({ acked_at: now, acked_by: "owner" }) } } : undefined);
    mount();
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    expect(last().url).toBe("/api/notify/alerts/stream");
    last().emit("snapshot", { v: 1, alerts: [ALERT, alert({ id: 8, key: "gpu.temperature@gpu:3:0", kind: "gpu.temperature", state: "pending",
      severity: "warning", facts: { machine: "gpu-01", gpu: 0, celsius: 91 } })] });
    expect((await bell()).getAttribute("aria-label")).toBe("Alerts: 1 firing and not acknowledged");
    await act(async () => fireEvent.click(await bell()));
    const panel = screen.getByRole("dialog", { name: "Alerts now" });
    expect(within(panel).getByText("Live")).toBeTruthy();
    expect(within(panel).getAllByRole("listitem")).toHaveLength(2);
    last().emit("alert", { v: 1, op: "upsert", alert: alert({ id: 10, key: "machine.offline@machine:4", facts: { machine: "gpu-02" } }) });
    expect((await bell()).getAttribute("aria-label")).toBe("Alerts: 2 firing and not acknowledged");
    expect(within(panel).getByText("gpu-02")).toBeTruthy();
    last().emit("alert", { v: 1, op: "gone", id: 10 });
    expect(within(panel).queryByText("gpu-02")).toBeNull();
    await act(async () => fireEvent.click(within(panel).getByRole("button", { name: "Acknowledge the alert about gpu-01" })));
    expect(fetch.mock.calls.some(([u, i]) => u === "/api/notify/alerts/7/ack" && i?.method === "POST")).toBe(true);
    expect(await within(panel).findByText("owner acknowledged it just now")).toBeTruthy();
    expect((await bell()).getAttribute("aria-label")).toBe("Alerts: 0 firing and not acknowledged");
    // Another admin's acknowledgement, from the stream.
    last().emit("alert", { v: 1, op: "upsert", alert: alert({ id: 8, key: "gpu.temperature@gpu:3:0", kind: "gpu.temperature", severity: "warning",
      facts: { machine: "gpu-01", gpu: 0, celsius: 93 }, acked_at: now, acked_by: "ana" }) });
    expect(within(panel).getByText("ana acknowledged it just now")).toBeTruthy();
    expect(within(panel).getByRole("link", { name: "All alerts and settings" }).getAttribute("href")).toBe("/notifications?tab=events");
  });

  it("FY-WEB-1443 operators get the bell without Acknowledge; plain users get neither the bell nor a stream", async () => {
    server(OPS);
    mount();
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    last().emit("snapshot", { v: 1, alerts: [ALERT] });
    await act(async () => fireEvent.click(await bell()));
    const panel = screen.getByRole("dialog", { name: "Alerts now" });
    expect(within(panel).getByText("gpu-01")).toBeTruthy();
    expect(within(panel).queryByRole("button", { name: /Acknowledge/ })).toBeNull();
    expect(within(panel).queryByRole("link", { name: "All alerts and settings" })).toBeNull();
    cleanup();
    FakeEventSource.all = [];
    server(MIA);
    mount();
    expect(await screen.findByRole("button", { name: /mia/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Alerts: / })).toBeNull();
    expect(FakeEventSource.all).toHaveLength(0);
  });

  it("FY-WEB-1444 a stream that fails or goes quiet: the list is read every 30 s and the stream tried again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fetch = server(OWNER, (url) => url === "/api/notify/alerts" ? { status: 200, body: { alerts: [ALERT] } } : undefined);
    mount();
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    const first = last();
    act(() => { first.readyState = FakeEventSource.CLOSED; first.onerror?.(); });   // refused: no reconnect by itself
    await waitFor(() => expect(gets(fetch)).toBe(1));
    expect((await bell()).getAttribute("aria-label")).toBe("Alerts: 1 firing and not acknowledged");
    await act(async () => fireEvent.click(await bell()));
    expect(screen.getByText("Updated every 30 s")).toBeTruthy();
    await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
    expect(FakeEventSource.all).toHaveLength(2);                                     // tried again after 5 s
    await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS - 5_000); });
    expect(gets(fetch)).toBe(2);
    last().emit("snapshot", { v: 1, alerts: [] });                                    // back: polling stops
    expect(screen.getByText("Live")).toBeTruthy();
    await act(async () => { await vi.advanceTimersByTimeAsync(WATCHDOG_MS - 1_000); });
    expect(gets(fetch)).toBe(2);
    // Quiet for WATCHDOG_MS (not even a ping): closed, read from the list again.
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(FakeEventSource.all[1].readyState).toBe(FakeEventSource.CLOSED);
    await waitFor(() => expect(gets(fetch)).toBe(3));
  });

  it("FY-WEB-1445 browser notifications: asked only after a click; then one per alert that starts firing, not for notes", async () => {
    const shown: { title: string; tag?: string }[] = [];
    const ask = vi.fn(async () => { Fake.permission = "granted"; return "granted"; });
    class Fake {
      static permission = "default";
      static requestPermission = ask;
      constructor(title: string, opts: { tag?: string }) { shown.push({ title, tag: opts.tag }); }
    }
    vi.stubGlobal("Notification", Fake);
    server(OWNER);
    mount();
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    last().emit("snapshot", { v: 1, alerts: [] });
    last().emit("alert", { v: 1, op: "upsert", alert: alert({ id: 11, key: "a@1", facts: { machine: "gpu-05" } }) });
    expect(ask).not.toHaveBeenCalled();
    expect(shown).toEqual([]);
    await act(async () => fireEvent.click(await bell()));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Show browser notifications" })));
    expect(ask).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem(NOTIFY_KEY)).toBe("on");
    last().emit("alert", { v: 1, op: "upsert", alert: alert({ id: 12, key: "b@1", facts: { machine: "gpu-06" } }) });
    last().emit("alert", { v: 1, op: "upsert", alert: alert({ id: 12, key: "b@1", facts: { machine: "gpu-06" }, acked_at: "2026-11-30T03:00:00Z" }) });
    last().emit("alert", { v: 1, op: "upsert", alert: alert({ id: 13, key: "c@1", severity: "info", facts: { machine: "gpu-07" } }) });
    last().emit("alert", { v: 1, op: "upsert", alert: alert({ id: 14, key: "d@1", state: "pending", facts: { machine: "gpu-08" } }) });
    expect(shown).toEqual([{ title: "gpu-06", tag: "b@1" }]);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Stop browser notifications" })));
    last().emit("alert", { v: 1, op: "upsert", alert: alert({ id: 15, key: "e@1", facts: { machine: "gpu-09" } }) });
    expect(shown).toHaveLength(1);
  });

  it("FY-WEB-1446 one stream per browser: the tab holding the Web Lock streams for every tab; when it closes another takes over", async () => {
    const queue: (() => void)[] = [];
    let held = false;
    const locks = {
      request: (_name: string, opts: { signal: AbortSignal }, fn: () => Promise<void>) => new Promise<void>((resolve, reject) => {
        const run = () => { held = true; fn().then(() => { held = false; queue.shift()?.(); resolve(); }); };
        opts.signal.addEventListener("abort", () => { const i = queue.indexOf(run); if (i >= 0) { queue.splice(i, 1); reject(new Error("aborted")); } });
        if (held) queue.push(run); else run();
      }),
    };
    vi.stubGlobal("navigator", { ...navigator, locks });
    const channels: FakeChannel[] = [];
    class FakeChannel {
      onmessage: ((e: MessageEvent) => void) | null = null;
      constructor(public name: string) { channels.push(this); }
      postMessage(data: unknown) {
        for (const c of channels) if (c !== this && c.name === this.name) queueMicrotask(() => c.onmessage?.({ data } as MessageEvent));
      }
      close() { channels.splice(channels.indexOf(this), 1); }
    }
    vi.stubGlobal("BroadcastChannel", FakeChannel);
    server(OWNER);
    function Count({ tab }: { tab: number }) {
      const live = useLiveAlerts();
      return <p>{`tab ${tab}: ${live?.alerts?.length ?? "none"}`}</p>;
    }
    const tabs = [1, 2, 3].map((tab) => render(<LiveAlertsProvider enabled><Count tab={tab} /></LiveAlertsProvider>));
    await waitFor(() => expect(FakeEventSource.all.length).toBe(1));
    last().emit("snapshot", { v: 1, alerts: [ALERT, alert({ id: 9, key: "x@9" })] });
    for (const tab of [1, 2, 3]) expect(await screen.findByText(`tab ${tab}: 2`)).toBeTruthy();
    expect(FakeEventSource.all).toHaveLength(1);
    tabs[0].unmount();                                         // the streaming tab closes
    await waitFor(() => expect(FakeEventSource.all.length).toBe(2));
    expect(FakeEventSource.all[0].readyState).toBe(FakeEventSource.CLOSED);
    last().emit("alert", { v: 1, op: "gone", id: 9 });
    for (const tab of [2, 3]) expect(await screen.findByText(`tab ${tab}: 1`)).toBeTruthy();
  });
});
