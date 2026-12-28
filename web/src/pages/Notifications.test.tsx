// @vitest-environment jsdom
// Notifications (1.6.4, #191): where the page is (the account menu, admins only, and Get started), the channels
// list with what it shows of a secret, adding and changing a channel (settings and secrets sent apart, a secret left
// empty kept), a test send and its result in both languages, a field's error in place, and the sent log.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import type { Channel } from "./Notifications";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const MIA = { ...OWNER, id: 2, username: "mia", role: "user", is_owner: false };
type Reply = { status: number; body: unknown };

function server(user: Record<string, unknown>, route: (url: string, init?: RequestInit) => Reply | undefined) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state"
      ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : route(url, init) ?? { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

const KINDS = ["discord", "slack", "telegram", "line", "teams", "email", "webhook", "ntfy", "pagerduty"].map((k) => ({
  kind: k, label: k === "teams" ? "Microsoft Teams" : k[0].toUpperCase() + k.slice(1), cap_per_minute: 20, secrets: [],
  required_secrets: [], defaults: k === "telegram" ? { api_url: "https://api.telegram.org" } : {},
}));
const channel = (over: Partial<Channel> = {}): Channel => ({
  id: 3, name: "ops-discord", kind: "discord", kind_label: "Discord", language: "en", inside_network: false, enabled: true,
  config: {}, secret_hints: { url: "https://discord.com/…a1b2" }, cap_per_minute: 20, created_by: "owner",
  created_at: "2026-11-30T01:00:00Z", updated_at: "2026-11-30T01:00:00Z", last_ok_at: null, last_error_at: null,
  last_error: null, kinds: null, quiet: null, ...over,
});
const advisor = (url: string): Reply | undefined =>
  url.startsWith("/api/advisor") ? { status: 200, body: { findings: [], counts: { error: 0, warning: 0, info: 0 }, badge: 0 } } : undefined;
const body = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}"));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("notifications", () => {
  it("FY-WEB-1100 is in an admin's account menu (bell) and phone menu, and not for anyone else", async () => {
    server(OWNER, (url) => advisor(url) ?? (url === "/api/notify/channels" ? { status: 200, body: { channels: [], kinds: KINDS, languages: ["en", "zh-TW"] } } : undefined));
    mount("/notify-nowhere");
    { const el = await screen.findByRole("button", { name: /owner/ }); await act(async () => fireEvent.click(el)); }
    const items = within(screen.getByRole("menu")).getAllByRole("menuitem").map((e) => e.textContent?.trim());
    expect(items.slice(0, 4)).toEqual(["Get started", "Notifications", "Backups", "Guide"]);
    expect(screen.getByRole("menuitem", { name: "Notifications" }).getAttribute("href")).toBe("/notifications");
    expect(screen.getByRole("link", { name: "Notifications" }).className).toContain("only-narrow");   // the phone list
    cleanup();
    server(MIA, (url) => advisor(url));
    mount("/notify-nowhere");
    { const el = await screen.findByRole("button", { name: /mia/ }); await act(async () => fireEvent.click(el)); }
    expect(screen.queryByRole("link", { name: "Notifications" })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "Notifications" })).toBeNull();
  });

  it("FY-WEB-1101 lists channels: where each sends, its language, its state and the stored secret's hint only", async () => {
    server(OWNER, (url) => advisor(url) ?? (url === "/api/notify/channels" ? { status: 200, body: { channels: [
      channel({ last_ok_at: "2026-11-30T02:00:00Z" }),
      channel({ id: 4, name: "oncall", kind: "telegram", kind_label: "Telegram", language: "zh-TW", config: { chat_id: "-100777" },
        secret_hints: { bot_token: "…wxyz" }, last_error_at: "2026-11-30T03:00:00Z", last_error: "Telegram refused the message (HTTP 403): Forbidden" }),
      channel({ id: 5, name: "quiet", enabled: false }),
    ], kinds: KINDS, languages: ["en", "zh-TW"] } } : undefined));
    mount("/notifications");
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("https://discord.com/…a1b2")).toBeTruthy();
    expect(within(rows[0]).getByText("Working")).toBeTruthy();
    expect(within(rows[1]).getByText("-100777")).toBeTruthy();
    expect(within(rows[1]).getByText("Traditional Chinese")).toBeTruthy();
    expect(within(rows[1]).getByText("Failing")).toBeTruthy();
    expect(within(rows[1]).getByText(/HTTP 403/)).toBeTruthy();
    expect(within(rows[2]).getByText("Off")).toBeTruthy();
    expect(rows[2].className).toContain("row-off");
  });

  it("FY-WEB-1102 adds a channel: the kind's own fields, settings and secrets sent apart, the guide's section linked", async () => {
    const fetch = server(OWNER, (url, init) => {
      if (url === "/api/notify/channels" && init?.method === "POST") return { status: 201, body: { channel: channel({ id: 9, name: "tg", kind: "telegram" }) } };
      if (url === "/api/notify/channels") return { status: 200, body: { channels: [], kinds: KINDS, languages: ["en", "zh-TW"] } };
      return advisor(url);
    });
    mount("/notifications");
    { const el = await screen.findByRole("button", { name: "Add a channel" }); await act(async () => fireEvent.click(el)); }
    await act(async () => fireEvent.click(screen.getByRole("radio", { name: "Telegram" })));
    expect(screen.getByRole("link", { name: "How to get these values" }).getAttribute("href")).toBe("/guide/en/notifications#telegram");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "tg" } });
    fireEvent.change(screen.getByLabelText("Bot token"), { target: { value: "123456789:AAsecret" } });
    fireEvent.change(screen.getByLabelText("Chat id"), { target: { value: "-100777" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add the channel" })));
    const post = fetch.mock.calls.find(([u, i]) => u === "/api/notify/channels" && i?.method === "POST")!;
    expect(body(post[1])).toEqual({ name: "tg", kind: "telegram", language: "en", inside_network: false, enabled: true,
      config: { chat_id: "-100777", api_url: "https://api.telegram.org" }, secret: { bot_token: "123456789:AAsecret" }, quiet: null });
    expect(await screen.findByText("tg was added. Send a test to check that it arrives.")).toBeTruthy();
  });

  it("FY-WEB-1103 changing a channel keeps a secret left empty and says what is stored", async () => {
    const fetch = server(OWNER, (url, init) => {
      if (url === "/api/notify/channels/7" && init?.method === "PATCH") return { status: 200, body: { channel: channel({ id: 7 }) } };
      if (url === "/api/notify/channels") return { status: 200, body: { channels: [channel({ id: 7, name: "mail", kind: "email", kind_label: "E-mail",
        config: { host: "smtp.example.org", port: 587, security: "starttls", username: "alerts", sender: "fy@example.org", to: ["a@example.org", "b@example.org"] },
        secret_hints: { password: "set" } })], kinds: KINDS, languages: ["en", "zh-TW"] } };
      return advisor(url);
    });
    mount("/notifications");
    { const el = await screen.findByRole("button", { name: "Change" }); await act(async () => fireEvent.click(el)); }
    expect(screen.getByText("Stored: set. Leave empty to keep it.")).toBeTruthy();
    expect((screen.getByLabelText("Recipients") as HTMLTextAreaElement).value).toBe("a@example.org\nb@example.org");
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "alerts@example.org" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Save" })));
    const patch = fetch.mock.calls.find(([, i]) => i?.method === "PATCH")!;
    const sent = body(patch[1]);
    expect(sent.secret).toEqual({});
    expect(sent.config).toEqual({ host: "smtp.example.org", port: 587, security: "starttls", username: "alerts",
      sender: "alerts@example.org", to: ["a@example.org", "b@example.org"] });
    expect(sent.kind).toBeUndefined();
  });

  it("FY-WEB-1104 a test send shows its result; in Traditional Chinese a failure is explained by its code", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    let ok = true;
    server(OWNER, (url, init) => {
      if (url === "/api/notify/channels/3/test" && init?.method === "POST") return { status: 200, body: ok
        ? { delivery_id: 1, ok: true, status: "sent", code: null, error: null, ms: 140 }
        : { delivery_id: 2, ok: false, status: "dropped", code: "refused", error: "Discord refused the message (HTTP 401): Invalid Webhook Token [secret]." } };
      if (url === "/api/notify/channels") return { status: 200, body: { channels: [channel()], kinds: KINDS, languages: ["en", "zh-TW"] } };
      return advisor(url);
    });
    mount("/notifications");
    { const el = await screen.findByRole("button", { name: "送出測試訊息" }); await act(async () => fireEvent.click(el)); }
    expect(await screen.findByText("ops-discord：測試訊息已被接收（140 毫秒），請確認有沒有收到。".replace("：", ": "))).toBeTruthy();
    ok = false;
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "送出測試訊息" })));
    expect(await screen.findByText(/^ops-discord: 對方拒收這則訊息，請檢查網址、權杖或金鑰：Discord refused the message \(HTTP 401\)/)).toBeTruthy();
  });

  it("FY-WEB-1105 a refused setting is shown under its field", async () => {
    server(OWNER, (url, init) => {
      if (url === "/api/notify/channels" && init?.method === "POST") return { status: 422, body: { detail: { code: "bad_setting", field: "chat_id",
        message: "chat_id: a number (a group's starts with -) or @channelname." } } };
      if (url === "/api/notify/channels") return { status: 200, body: { channels: [], kinds: KINDS, languages: ["en", "zh-TW"] } };
      return advisor(url);
    });
    mount("/notifications");
    { const el = await screen.findByRole("button", { name: "Add a channel" }); await act(async () => fireEvent.click(el)); }
    await act(async () => fireEvent.click(screen.getByRole("radio", { name: "Telegram" })));
    fireEvent.change(screen.getByLabelText("Bot token"), { target: { value: "x" } });
    fireEvent.change(screen.getByLabelText("Chat id"), { target: { value: "a b" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add the channel" })));
    const field = (await screen.findByText(/a group's starts with -/)).closest(".field")!;
    expect(within(field as HTMLElement).getByLabelText("Chat id")).toBeTruthy();
  });

  it("FY-WEB-1106 the Sent tab: newest first, filters in the query, retries and errors shown, older pages", async () => {
    const d = (id: number, over = {}) => ({ id, channel_id: 3, channel: "ops-discord", kind: "discord", alert_id: null, event: "test",
      status: "sent", attempts: 1, created_at: "2026-11-30T02:00:00Z", sent_at: "2026-11-30T02:00:01Z", next_at: null, error: null, ...over });
    const fetch = server(OWNER, (url) => {
      if (url.startsWith("/api/notify/deliveries") && url.includes("before=8")) return { status: 200, body: { deliveries: [d(5)], next_before: null, counts: {}, kept_days: 30 } };
      if (url.startsWith("/api/notify/deliveries")) return { status: 200, body: { deliveries: [
        d(9, { status: "failed", attempts: 3, sent_at: null, next_at: "2026-11-30T02:10:00Z", error: "Slack answered HTTP 503." }), d(8)],
        next_before: 8, counts: {}, kept_days: 30 } };
      if (url === "/api/notify/channels") return { status: 200, body: { channels: [channel()], kinds: KINDS, languages: ["en", "zh-TW"] } };
      return advisor(url);
    });
    mount("/notifications?tab=sent");
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("Retrying")).toBeTruthy();
    expect(within(rows[0]).getByText("3 attempts")).toBeTruthy();
    expect(within(rows[0]).getByText("Slack answered HTTP 503.")).toBeTruthy();
    expect(within(rows[1]).getByText("Sent")).toBeTruthy();
    expect(screen.getByText("Kept for 30 days.")).toBeTruthy();
    await act(async () => fireEvent.change(screen.getByLabelText("Status"), { target: { value: "dropped" } }));
    await waitFor(() => expect(fetch.mock.calls.some(([u]) => u === "/api/notify/deliveries?status=dropped")).toBe(true));
    await act(async () => fireEvent.change(screen.getByLabelText("Status"), { target: { value: "" } }));
    { const el = await screen.findByRole("button", { name: "Older" }); await act(async () => fireEvent.click(el)); }
    await waitFor(() => expect(fetch.mock.calls.some(([u]) => u === "/api/notify/deliveries?before=8")).toBe(true));
    expect(await screen.findByRole("button", { name: "Newer" })).toBeTruthy();
  });

  it("FY-WEB-1107 Get started links admins to Notifications, and nobody else", async () => {
    const checklist = { kind: "setup", steps: [], done: 0, total: 0, complete: true, hidden: false, gateway_url: "http://fy.lan:7860/v1", example: null };
    server(OWNER, (url) => advisor(url) ?? (url === "/api/onboarding" ? { status: 200, body: checklist } : undefined));
    mount("/start");
    const panel = (await screen.findByRole("heading", { name: "Get alerts" })).closest("section")!;
    expect(within(panel as HTMLElement).getByRole("link", { name: "Notifications" }).getAttribute("href")).toBe("/notifications");
    cleanup();
    server(MIA, (url) => advisor(url) ?? (url === "/api/onboarding" ? { status: 200, body: { ...checklist, kind: "use" } } : undefined));
    mount("/start");
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("heading", { name: "Get alerts" })).toBeNull();
  });

  it("FY-WEB-1108 the page and its form in Traditional Chinese", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    server(OWNER, (url) => advisor(url) ?? (url === "/api/notify/channels" ? { status: 200, body: { channels: [], kinds: KINDS, languages: ["en", "zh-TW"] } } : undefined));
    mount("/notifications");
    expect(await screen.findByRole("heading", { level: 1, name: "通知" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "通知管道" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "送出紀錄" })).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "新增通知管道" })));
    await act(async () => fireEvent.click(screen.getByRole("radio", { name: "電子郵件（SMTP）" })));
    expect(screen.getByLabelText("郵件伺服器")).toBeTruthy();
    expect(screen.getByRole("option", { name: "STARTTLS（通常是 587 連接埠）" })).toBeTruthy();
    expect((screen.getByLabelText("訊息語言") as HTMLSelectElement).value).toBe("zh-TW");
  });
  // ---------------------------------------------------------------- 1.6.4 PR 2: the Events tab and quiet hours
  const kind = (k: string, over = {}) => ({ kind: k, group: "machines", severity: "error", on: true, default_on: true, threshold: null,
    threshold_default: null, threshold_range: null, unit: null, wait_seconds: 0, repeat_hours: 24, resolve: true, extension: false,
    channels: [3], label: null, description: null, ...over });
  const KINDS_REPLY = { kinds: [
    kind("machine.offline", { threshold: 2, threshold_default: 2, threshold_range: [1, 1440], unit: "minutes", wait_seconds: 120 }),
    kind("machine.agent_outdated", { severity: "info", on: false, default_on: false, repeat_hours: null, channels: [3] }),
    kind("budget.80", { group: "budgets", severity: "warning", repeat_hours: null, resolve: false }),
  ], channels: [{ id: 3, name: "ops-discord", kind: "discord", enabled: true }, { id: 4, name: "oncall", kind: "telegram", enabled: true }] };
  const ALERT = { id: 7, key: "machine.offline@machine:3", kind: "machine.offline", scope: "machine:3", severity: "error", state: "firing",
    facts: { machine: "gpu-01", deployments: ["chat"], path: "/machines/3" }, since_at: "2026-11-30T02:00:00Z", fired_at: "2026-11-30T02:02:00Z",
    resolved_at: null, last_sent_at: "2026-11-30T02:02:30Z", muted_until: null, flapping: false, held: null, sent: "fire" };
  const alertsReply = (alerts: unknown[], over = {}) => ({ alerts, evaluated_at: "2026-11-30T02:03:00Z", every_seconds: 15,
    advisor_ms: 40, advisor_every_seconds: 120, channels_on: 1, mute_hours: [1, 8, 24], ...over });

  it("FY-WEB-1120 the Events tab lists the alerts now, links each to its page, and mutes one for the hours chosen", async () => {
    const fetch = server(OWNER, (url, init) => {
      if (url === "/api/notify/alerts/7/mute") return { status: 200, body: { alert: { ...ALERT, muted_until: "2026-11-30T10:00:00Z" } } };
      if (url === "/api/notify/alerts") return { status: 200, body: alertsReply([ALERT, { ...ALERT, id: 8, kind: "gpu.temperature",
        severity: "warning", state: "pending", facts: { machine: "gpu-02", gpu: 2, celsius: 93 }, muted_until: "2026-11-30T09:00:00Z" },
        { ...ALERT, id: 9, kind: "setup.error", facts: { title: "gpu-03 has no certificate for its replicas", machine: "gpu-03", finding: "replica-certificate" } }]) };
      if (url === "/api/notify/kinds") return { status: 200, body: KINDS_REPLY };
      void init;
      return advisor(url);
    });
    mount("/notifications?tab=events");
    const table = await screen.findByRole("table");
    // 1.8.2 (#479): the rows come from the live list, in the server's order: firing errors newest first.
    const [r9, r7, r8] = within(table).getAllByRole("row").slice(1);
    const rows = [r7, r8, r9];
    expect(within(rows[0]).getByRole("link", { name: "gpu-01" }).getAttribute("href")).toBe("/machines/3");
    expect(within(rows[0]).getByText("Machine offline")).toBeTruthy();
    expect(within(rows[0]).getByText("Firing · Error")).toBeTruthy();
    expect(within(rows[1]).getByText("gpu-02 GPU #2 at 93 °C")).toBeTruthy();
    expect(within(rows[1]).getByText("Waiting · Warning")).toBeTruthy();
    expect(within(rows[1]).getByRole("button", { name: "Unmute" })).toBeTruthy();
    expect(within(rows[2]).getByText("gpu-03 has no certificate for its replicas")).toBeTruthy();   // a finding: its title
    expect(within(within(rows[0]).getByRole("group")).getAllByRole("button").map((b) => b.textContent)).toEqual(["1 h", "8 h", "1 day"]);   // whole days in days
    await act(async () => fireEvent.click(within(rows[0]).getByRole("button", { name: "8 h" })));
    const post = fetch.mock.calls.find(([u]) => u === "/api/notify/alerts/7/mute")!;
    expect(body(post[1])).toEqual({ hours: 8 });
    expect(await screen.findByText("Alerts about gpu-01 are muted for 8 h.")).toBeTruthy();
  });

  it("FY-WEB-1121 with no channel on the Events tab lists the alerts and says they are not sent", async () => {
    server(OWNER, (url) => {
      if (url === "/api/notify/alerts") return { status: 200, body: alertsReply([ALERT], { channels_on: 0 }) };
      if (url === "/api/notify/kinds") return { status: 200, body: { ...KINDS_REPLY, channels: [] } };
      return advisor(url);
    });
    mount("/notifications?tab=events");
    expect(await screen.findByText("No channel is on: alerts show here and in the bell at the top, and are not sent anywhere else.")).toBeTruthy();
    expect(within(await screen.findByRole("table")).getByRole("link", { name: "gpu-01" })).toBeTruthy();
    expect(screen.getByText("No channels yet: kinds that are on are sent once a channel exists.")).toBeTruthy();
  });

  it("FY-WEB-1122 each event kind: on or off, its threshold, its channels, saved with one PATCH", async () => {
    const fetch = server(OWNER, (url, init) => {
      if (url === "/api/notify/kinds/machine.offline" && init?.method === "PATCH") return { status: 200, body: KINDS_REPLY };
      if (url === "/api/notify/alerts") return { status: 200, body: alertsReply([]) };
      if (url === "/api/notify/kinds") return { status: 200, body: KINDS_REPLY };
      return advisor(url);
    });
    mount("/notifications?tab=events");
    const item = (await screen.findByRole("checkbox", { name: "Machine offline" })).closest("li")!;
    const save = within(item as HTMLElement).getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    expect(screen.getByRole("heading", { name: "Budgets" })).toBeTruthy();
    expect((screen.getByRole("checkbox", { name: "Agent out of date" }) as HTMLInputElement).checked).toBe(false);
    fireEvent.change(within(item as HTMLElement).getByLabelText("Minutes"), { target: { value: "5" } });
    fireEvent.click(within(item as HTMLElement).getByRole("checkbox", { name: "oncall" }));
    expect(save.disabled).toBe(false);
    await act(async () => fireEvent.click(save));
    const patch = fetch.mock.calls.find(([u, i]) => u === "/api/notify/kinds/machine.offline" && i?.method === "PATCH")!;
    expect(body(patch[1])).toEqual({ on: true, channels: [3, 4], threshold: 5 });
    expect(await screen.findByText("Machine offline was saved.")).toBeTruthy();
  });

  it("FY-WEB-1123 a channel's quiet hours are sent with the browser's time zone, and shown in the list", async () => {
    const fetch = server(OWNER, (url, init) => {
      if (url === "/api/notify/channels" && init?.method === "POST") return { status: 201, body: { channel: channel({ id: 9, name: "night" }) } };
      if (url === "/api/notify/channels") return { status: 200, body: { channels: [channel({ quiet: { start: "22:00", end: "07:00", tz: "Asia/Taipei" } })],
        kinds: KINDS, languages: ["en", "zh-TW"] } };
      return advisor(url);
    });
    mount("/notifications");
    expect(await screen.findByText("Quiet 22:00–07:00 (Asia/Taipei)")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add a channel" })));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "night" } });
    fireEvent.change(screen.getByLabelText("Webhook URL"), { target: { value: "https://discord.com/api/webhooks/1/abc" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /Quiet hours/ }));
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "23:30" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add the channel" })));
    const post = fetch.mock.calls.find(([u, i]) => u === "/api/notify/channels" && i?.method === "POST")!;
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    expect(body(post[1]).quiet).toEqual({ start: "23:30", end: "07:00", tz: zone });
  });

  it("FY-WEB-1124 the Events tab in Traditional Chinese", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    server(OWNER, (url) => {
      if (url === "/api/notify/alerts") return { status: 200, body: alertsReply([ALERT]) };
      if (url === "/api/notify/kinds") return { status: 200, body: KINDS_REPLY };
      return advisor(url);
    });
    mount("/notifications?tab=events");
    expect(await screen.findByRole("tab", { name: "事件" })).toBeTruthy();
    expect(await screen.findByText("警示中 · 錯誤")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "目前的警示" })).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "機器離線" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "8 小時" })).toBeTruthy();
  });

  // 1.6.4 (#191, extension-texts): an extension's kind by its own name; repeats and mutes in days when whole days.
  const EXT_KINDS = { kinds: [
    kind("ee-licence-expiring", { group: "extensions", severity: "warning", repeat_hours: null, extension: true,
      label: { en: "Licence expiring", "zh-TW": "授權即將到期" }, description: { en: "The licence ends within 30 days.", "zh-TW": "授權將在 30 天內到期。" } }),
    kind("ee-licence-ended", { group: "extensions", repeat_hours: 168, extension: true, label: { en: "Licence ended" } }),
    kind("ee-nameless", { group: "extensions", severity: "info", repeat_hours: null, extension: true }),
    kind("machine.offline", { repeat_hours: 24 }),
    kind("gpu.temperature", { repeat_hours: 12 }),
    kind("deployment.failing", { repeat_hours: 1 }),
  ], channels: [{ id: 3, name: "ops-discord", kind: "discord", enabled: true }] };
  const EXT_ALERT = { ...ALERT, id: 11, key: "ee-licence-ended@server", kind: "ee-licence-ended", scope: "server",
    facts: { finding: "ee-licence-ended", title: "The licence has ended" } };
  const extServer = (fetch?: (url: string, init?: RequestInit) => unknown) => server(OWNER, (url, init) => {
    if (url === "/api/notify/alerts/11/mute") return { status: 200, body: { alert: { ...EXT_ALERT, muted_until: "2026-12-01T02:00:00Z" } } };
    if (url === "/api/notify/alerts") return { status: 200, body: alertsReply([EXT_ALERT]) };
    if (url === "/api/notify/kinds") return { status: 200, body: EXT_KINDS };
    void fetch?.(url, init);
    return advisor(url);
  });

  it("FY-WEB-1160 the Events tab names an extension's kind by its label and description in the reader's language, English when it gave no other, its id when none", async () => {
    extServer();
    mount("/notifications?tab=events");
    expect(await screen.findByRole("checkbox", { name: "Licence expiring" })).toBeTruthy();
    expect(screen.getByText(/The licence ends within 30 days\./)).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "Licence ended" })).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "ee-nameless" })).toBeTruthy();
    const table = await screen.findByRole("table");
    expect(within(table).getByText("Licence ended")).toBeTruthy();          // the alert's kind line
    cleanup();
    localStorage.setItem(LANG_KEY, "zh-TW");
    extServer();
    mount("/notifications?tab=events");
    expect(await screen.findByRole("checkbox", { name: "授權即將到期" })).toBeTruthy();
    expect(screen.getByText(/授權將在 30 天內到期。/)).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "Licence ended" })).toBeTruthy();   // English only: its English
    expect(screen.getByRole("checkbox", { name: "ee-nameless" })).toBeTruthy();
    expect(screen.queryByText("ee-licence-expiring")).toBeNull();
  });

  it("FY-WEB-1161 repeats and mutes read in days when they are whole days, in hours otherwise, in both languages", async () => {
    extServer();
    mount("/notifications?tab=events");
    const row = async (name: string) => (await screen.findByRole("checkbox", { name })).closest("li") as HTMLElement;
    expect(within(await row("Licence ended")).getByText(/Sent again every 7 days while it lasts\./)).toBeTruthy();
    expect(within(await row("Machine offline")).getByText(/Sent again every day while it lasts\./)).toBeTruthy();
    expect(within(await row("GPU temperature")).getByText(/Sent again every 12 hours while it lasts\./)).toBeTruthy();
    expect(within(await row("Deployment keeps failing")).getByText(/Sent again every hour while it lasts\./)).toBeTruthy();
    expect(screen.queryByText(/168/)).toBeNull();
    const table = await screen.findByRole("table");
    await act(async () => fireEvent.click(within(table).getByRole("button", { name: "1 day" })));
    expect(await screen.findByText("Alerts about The licence has ended are muted for 1 day.")).toBeTruthy();
    cleanup();
    localStorage.setItem(LANG_KEY, "zh-TW");
    extServer();
    mount("/notifications?tab=events");
    expect(within(await row("Licence ended")).getByText(/持續發生時，每 7 天再送一次。/)).toBeTruthy();
    expect(within(await row("機器離線")).getByText(/持續發生時，每天再送一次。/)).toBeTruthy();
    expect(within(await row("GPU 溫度")).getByText(/持續發生時，每 12 小時再送一次。/)).toBeTruthy();
    expect(screen.queryByText(/168/)).toBeNull();
    const zhTable = await screen.findByRole("table");
    expect(within(within(zhTable).getByRole("group")).getAllByRole("button").map((b) => b.textContent)).toEqual(["1 小時", "8 小時", "1 天"]);
    await act(async () => fireEvent.click(within(zhTable).getByRole("button", { name: "1 天" })));
    expect(await screen.findByText("「The licence has ended」的警示已靜音 1 天。")).toBeTruthy();
  });

  // 1.6.4 PR 3: the heartbeat ping
  const HB = { set: false, hint: null, inside_network: false, updated_by: null, updated_at: null, every_seconds: 60, last_ok_at: null,
    last_ms: null, last_error_at: null, last_error: null, last_code: null, not_sending: null };
  const channelsReply = { status: 200, body: { channels: [], kinds: KINDS, languages: ["en", "zh-TW"] } };

  it("FY-WEB-1156 the heartbeat: added from the Channels tab (the URL sent once, write-only), then its hint and its last ping", async () => {
    let hb: Record<string, unknown> = HB;
    const fetch = server(OWNER, (url, init) => {
      if (url === "/api/notify/heartbeat" && init?.method === "PUT") {
        hb = { ...HB, set: true, hint: "https://hc-ping.com/…4a5b", inside_network: false, updated_by: "owner" };
        return { status: 200, body: { heartbeat: hb } };
      }
      if (url === "/api/notify/heartbeat") return { status: 200, body: { heartbeat: hb } };
      if (url === "/api/notify/channels") return channelsReply;
      return advisor(url);
    });
    mount("/notifications");
    const panel = await screen.findByRole("region", { name: "Heartbeat ping" });
    fireEvent.click(await within(panel).findByRole("button", { name: "Add a ping URL" }));
    const input = within(panel).getByLabelText("Ping URL") as HTMLInputElement;
    expect(input.type).toBe("password");
    fireEvent.change(input, { target: { value: "https://hc-ping.com/f1a2b3c4-d5e6-4f70-8a9b-0c1d2e3f4a5b" } });
    await act(async () => fireEvent.click(within(panel).getByRole("button", { name: "Save" })));
    const put = fetch.mock.calls.find(([u, i]) => u === "/api/notify/heartbeat" && i?.method === "PUT")!;
    expect(body(put[1])).toEqual({ url: "https://hc-ping.com/f1a2b3c4-d5e6-4f70-8a9b-0c1d2e3f4a5b", inside_network: false });
    expect(await within(panel).findByText("https://hc-ping.com/…4a5b")).toBeTruthy();
    expect(within(panel).getByText("First ping within 60 s")).toBeTruthy();
    expect(panel.textContent).not.toContain("f1a2b3c4");
    // Changing it: an empty URL keeps the stored one (sent as null).
    fireEvent.click(within(panel).getByRole("button", { name: "Change" }));
    expect(within(panel).getByText("Stored: https://hc-ping.com/…4a5b. Leave empty to keep it.")).toBeTruthy();
    fireEvent.click(within(panel).getByRole("checkbox"));
    await act(async () => fireEvent.click(within(panel).getByRole("button", { name: "Save" })));
    const puts = fetch.mock.calls.filter(([u, i]) => u === "/api/notify/heartbeat" && i?.method === "PUT");
    expect(body(puts[1][1])).toEqual({ url: null, inside_network: true });
  });

  it("FY-WEB-1157 the heartbeat's state: working with its last ping, not sending (a stopped loop) explained in Traditional Chinese", async () => {
    const ok = { ...HB, set: true, hint: "https://hc-ping.com/…4a5b", last_ok_at: "2026-11-30T02:00:00Z", last_ms: 84 };
    server(OWNER, (url) => (url === "/api/notify/heartbeat" ? { status: 200, body: { heartbeat: ok } }
      : url === "/api/notify/channels" ? channelsReply : advisor(url)));
    mount("/notifications");
    const panel = await screen.findByRole("region", { name: "Heartbeat ping" });
    expect(await within(panel).findByText("Working")).toBeTruthy();
    expect(within(panel).getByText(/Last ping .* \(84 ms\)/)).toBeTruthy();
    cleanup();
    localStorage.setItem(LANG_KEY, "zh-TW");
    const stopped = { ...ok, last_error_at: "2026-11-30T02:05:00Z", last_code: "not_sent",
      last_error: "Not sent: the alert evaluator has not finished a round for 130 s.", not_sending: "the alert evaluator has not finished a round for 130 s" };
    server(OWNER, (url) => (url === "/api/notify/heartbeat" ? { status: 200, body: { heartbeat: stopped } }
      : url === "/api/notify/channels" ? channelsReply : advisor(url)));
    mount("/notifications");
    const zh = await screen.findByRole("region", { name: "心跳偵測" });
    expect(await within(zh).findByText("已暫停送出")).toBeTruthy();
    expect(within(zh).getByText("伺服器的背景工作沒有正常執行，所以沒有送出：Not sent: the alert evaluator has not finished a round for 130 s.")).toBeTruthy();
  });

  it("FY-WEB-1165 a server started with FORGEYARD_NOTIFY=off: a banner on every tab, in both languages, and the heartbeat says it is not sending", async () => {
    const off = { ...HB, set: true, hint: "https://hc-ping.com/…4a5b", last_error_at: "2026-11-30T02:05:00Z", last_code: "notify_off",
      last_error: "Not sent: Sending is off on this server (FORGEYARD_NOTIFY=off).", not_sending: "sending is off on this server (FORGEYARD_NOTIFY=off)" };
    const route = (sending: boolean | undefined) => (url: string): Reply | undefined =>
      url === "/api/info" ? { status: 200, body: { version: "1.6.4", edition: "community", features: [], audit_actions: [],
        ...(sending === undefined ? {} : { notify_sending: sending }) } }
      : url === "/api/notify/heartbeat" ? { status: 200, body: { heartbeat: off } }
      : url === "/api/notify/channels" ? channelsReply
      : url.startsWith("/api/notify/deliveries") ? { status: 200, body: { deliveries: [], next_before: null, counts: {}, kept_days: 30 } }
      : advisor(url);
    server(OWNER, route(false));
    mount("/notifications");
    expect(await screen.findByText("Sending is off on this server (FORGEYARD_NOTIFY=off).")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Copies of a server" }).getAttribute("href")).toContain("notifications#copies-of-a-server");
    const panel = await screen.findByRole("region", { name: "Heartbeat ping" });
    expect(await within(panel).findByText("Not sending")).toBeTruthy();
    cleanup();
    server(OWNER, route(false));
    mount("/notifications?tab=sent");
    expect(await screen.findByText("Sending is off on this server (FORGEYARD_NOTIFY=off).")).toBeTruthy();
    cleanup();
    localStorage.setItem(LANG_KEY, "zh-TW");
    server(OWNER, route(false));
    mount("/notifications");
    expect(await screen.findByText("這台伺服器不傳送通知（FORGEYARD_NOTIFY=off）。")).toBeTruthy();
    const zh = await screen.findByRole("region", { name: "心跳偵測" });
    expect(await within(zh).findByText("沒有送出：這台伺服器不傳送通知（FORGEYARD_NOTIFY=off）。")).toBeTruthy();
    cleanup();
    localStorage.clear();
    for (const sending of [true, undefined]) {      // sending, and an older server that does not say
      const fetch = server(OWNER, route(sending));
      mount("/notifications");
      await screen.findByRole("region", { name: "Heartbeat ping" });
      await waitFor(() => expect(fetch.mock.calls.some(([u]) => u === "/api/info")).toBe(true));
      await act(async () => undefined);
      expect(screen.queryByText("Sending is off on this server (FORGEYARD_NOTIFY=off).")).toBeNull();
      cleanup();
    }
  });
});
