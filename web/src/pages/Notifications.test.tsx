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
  last_error: null, ...over,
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
    expect(items.slice(0, 3)).toEqual(["Get started", "Notifications", "Guide"]);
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
      config: { chat_id: "-100777", api_url: "https://api.telegram.org" }, secret: { bot_token: "123456789:AAsecret" } });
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
});
