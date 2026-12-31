// @vitest-environment jsdom
// #698: an empty list shows an example of what goes in it and the one action that fills it (FY-WEB-1604..1609), and
// the console has one look: the preview's ?theme= flag and its theme chip are gone (FY-WEB-1837).
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import fixture from "../test/machines.json";
import { setLang } from "../i18n/lang";
import type { KeysResponse } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const USER = { ...OWNER, id: 3, username: "ursula", role: "user", is_owner: false, is_operator: false, pool_operator: false };
type Reply = { status: number; body: unknown };

function server(route: (url: string) => Reply | undefined, user: Record<string, unknown> = OWNER) {
  const fetch = vi.fn(async (url: string) => {
    const r = url === "/api/auth/state" ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : url.startsWith("/api/advisor") ? { status: 200, body: { findings: [], counts: { error: 0, warning: 0, info: 0 } } }
        : route(url) ?? { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname + l.search}</div>;
}

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /><Where /></AuthProvider></MemoryRouter>);
}

const root = () => document.documentElement;

afterEach(() => {
  cleanup();
  act(() => setLang("en"));
  localStorage.clear();
  vi.unstubAllGlobals();
});

const keys = (over: Partial<KeysResponse> = {}): KeysResponse => ({
  keys: [], limits: { default_rpm: 60, default_tpm: null, max_rpm: 120, max_tpm: null }, is_admin: true,
  gateway_url: "http://forge.lan:7860/v1", models: [{ name: "chat", api: "openai-chat" }], cloud: { default: "off", max: "off" }, ...over,
});
const keysRoute = (url: string) => (url.startsWith("/api/keys") ? { status: 200, body: keys() } : url === "/api/routes" ? { status: 200, body: { routes: [], cloud: "off", is_admin: true } } : undefined);

describe("one look", () => {
  it("FY-WEB-1837 ?theme= does nothing: no data-theme on <html>, nothing stored, no theme chip", async () => {
    server(keysRoute);
    mount("/keys?theme=b");
    expect(await screen.findByRole("region", { name: "No API keys yet" })).toBeTruthy();
    expect(root().hasAttribute("data-theme")).toBe(false);
    expect(Object.keys(localStorage).filter((k) => k.includes("theme"))).toEqual([]);
    expect(screen.queryByRole("group", { name: "Theme" })).toBeNull();
    expect(document.querySelector(".theme-switch")).toBeNull();
  });
});

describe("an empty list shows an example and one action", () => {
  it("FY-WEB-1604 API keys: an example key and New key, which opens the form", async () => {
    server(keysRoute);
    mount("/keys");
    const box = await screen.findByRole("region", { name: "No API keys yet" });
    expect(within(box).getByText("my-app")).toBeTruthy();
    expect(within(box).getByText("Example: what shows up here")).toBeTruthy();
    const actions = box.querySelectorAll(".xempty-action .btn");
    expect([...actions].map((a) => a.textContent?.trim())).toEqual(["New key"]);
    fireEvent.click(within(box).getByRole("button", { name: "New key" }));
    expect(await screen.findByLabelText("Name")).toBeTruthy();
  });

  it("FY-WEB-1605 Machines: example machines and Add a machine for an admin; a user gets the example and no action", async () => {
    const route = (url: string) => (url === "/api/machines" ? { status: 200, body: { ...fixture, machines: [], can_manage: true } }
      : url === "/api/machines/join-tokens" ? { status: 200, body: { tokens: [] } } : undefined);
    server(route);
    const view = mount("/machines");
    const box = await screen.findByRole("region", { name: "No machines yet" });
    expect(within(box).getByText("gpu-01")).toBeTruthy();
    expect(within(box).getByText("2 × NVIDIA A100 80GB · 112 of 160 GB free")).toBeTruthy();
    expect([...box.querySelectorAll(".xempty-action .btn")].map((a) => a.textContent?.trim())).toEqual(["Add a machine"]);
    fireEvent.click(within(box).getByRole("button", { name: "Add a machine" }));
    expect(await screen.findByRole("dialog")).toBeTruthy();
    view.unmount();

    server((url) => (url === "/api/machines" ? { status: 200, body: { ...fixture, machines: [], can_manage: false } } : undefined), USER);
    mount("/machines");
    const mine = await screen.findByRole("region", { name: "No machines yet" });
    expect(within(mine).getByText("gpu-01")).toBeTruthy();
    expect(mine.querySelector(".xempty-action")).toBeNull();
    expect(within(mine).getByText(/An admin adds machines/)).toBeTruthy();
  });

  it("FY-WEB-1606 Serving: Deploy a model when the catalog has models, Add a model when it is empty", async () => {
    const serving = (models: unknown[]) => (url: string) => (url === "/api/models" ? { status: 200, body: { can_manage: true, can_deploy: true, models, recipes: [] } }
      : url === "/api/deployments" ? { status: 200, body: { deployments: [], server_time: "", can_manage: true } }
        : url === "/api/routes" ? { status: 200, body: { routes: [], cloud: "off", is_admin: true } } : undefined);
    server(serving([{ name: "qwen" }]));
    const view = mount("/serving");
    const box = await screen.findByRole("region", { name: "No deployments yet" });
    expect(within(box).getByText("qwen3-8b")).toBeTruthy();
    const deploy = await within(box).findByRole("link", { name: "Deploy a model" });
    expect(deploy.getAttribute("href")).toBe("/serving/deploy");
    expect(box.querySelectorAll(".xempty-action .btn")).toHaveLength(1);
    view.unmount();

    server(serving([]));
    mount("/serving");
    const empty = await screen.findByRole("region", { name: "No deployments yet" });
    expect((await within(empty).findByRole("link", { name: "Add a model" })).getAttribute("href")).toBe("/models");
    expect(within(empty).queryByRole("link", { name: "Deploy a model" })).toBeNull();
  });

  it("FY-WEB-1607 Fine-tuning: Upload a dataset when there is none, New job once there is one", async () => {
    const training = (datasets: unknown[]) => (url: string) => (url === "/api/training/jobs" ? { status: 200, body: { object: "list", data: [], has_more: false } }
      : url === "/api/training/datasets" ? { status: 200, body: { datasets } }
        : url === "/api/training/settings" ? { status: 200, body: { run_window: null, open: true, opens_at: null } }
          : url === "/api/teams" ? { status: 200, body: { teams: [], is_admin: true, month: "2026-12", resets_at: "2027-01-01T00:00:00Z" } } : undefined);
    server(training([]));
    const view = mount("/fine-tuning");
    const box = await screen.findByRole("region", { name: "No training jobs yet" });
    expect(within(box).getByText("support-bot")).toBeTruthy();
    expect((await within(box).findByRole("link", { name: "Upload a dataset" })).getAttribute("href")).toBe("/fine-tuning?tab=datasets");
    view.unmount();

    server(training([{ id: "ds-1", name: "SQL", rows: 10, bytes: 100, format: "chat", created_at: 0, created_by: "owner", team: null }]));
    mount("/fine-tuning");
    const box2 = await screen.findByRole("region", { name: "No training jobs yet" });
    expect((await within(box2).findByRole("link", { name: "New job" })).getAttribute("href")).toBe("/fine-tuning/new");
    expect(within(box2).queryByRole("link", { name: "Upload a dataset" })).toBeNull();
  });

  it("FY-WEB-1608 Usage: an example model row and one action, New key, to the keys form", async () => {
    const zero = { id: "total", name: "Total", requests: 0, errors: 0, limited: 0, prompt_tokens: 0, completion_tokens: 0, tokens: 0, latency_avg_ms: null,
      latency_p50_ms: null, latency_p95_ms: null, unpriced: 0, cached_tokens: 0, spilled: 0, cost_micros: 0 };
    server((url) => (url.startsWith("/api/usage/series") ? { status: 200, body: { step: "day", split: "none", metric: "requests", from: "2026-12-01", to: "2026-12-30", periods: [], series: [], total: [], totals: {}, omitted: 0, everyone: false, is_admin: true } }
      : url.startsWith("/api/usage") ? { status: 200, body: { from: "2026-12-24", to: "2026-12-30", days: 7, group_by: "model", total: zero, rows: [], everyone: false, is_admin: true } }
        : url.startsWith("/api/budgets") ? { status: 200, body: { month: "2026-12", resets_at: "2027-01-01T00:00:00Z", everyone: false, is_admin: true, providers: [], people: [], keys: [] } }
          : undefined));
    mount("/usage");
    const box = await screen.findByRole("region", { name: "No requests yet" });
    expect(within(box).getByText("qwen3-8b")).toBeTruthy();
    const actions = [...box.querySelectorAll(".xempty-action a")];
    expect(actions.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([["New key", "/keys?new"]]);
    expect(screen.queryByRole("link", { name: "Open the Playground" })).toBeNull();
  });

  it("FY-WEB-1609 in Traditional Chinese: the example, its caption and the action in Chinese", async () => {
    act(() => setLang("zh-TW"));
    server(keysRoute);
    mount("/keys");
    const box = await screen.findByRole("region", { name: "還沒有 API 金鑰" });
    expect(within(box).getByText("範例：之後會像這樣出現在這裡")).toBeTruthy();
    expect(within(box).getByText("fy-…a1b2 · 所有模型 · 2 分鐘前用過")).toBeTruthy();
    expect(within(box).getByRole("button", { name: "新增金鑰" })).toBeTruthy();
  });
});
