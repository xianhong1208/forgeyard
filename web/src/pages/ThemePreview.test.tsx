// @vitest-environment jsdom
// Preview only: the theme switch (?theme=a|b|c, kept in this browser, the shipped look by default) and theme C's
// empty states, which show an example of what goes in the list and the one action that fills it (FY-WEB-1600..1609).
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { ThemeSwitch } from "../components/ThemeSwitch";
import fixture from "../test/machines.json";
import { setLang } from "../i18n/lang";
import { initTheme, setTheme, THEME_KEY } from "../lib/theme";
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
const example = () => document.querySelector(".xempty");

afterEach(() => {
  cleanup();
  act(() => setTheme("current"));
  act(() => setLang("en"));
  localStorage.clear();
  vi.unstubAllGlobals();
});

describe("the theme switch (preview)", () => {
  it("FY-WEB-1600 without a flag nothing changes: no data-theme on <html>, nothing stored", () => {
    localStorage.clear();
    expect(initTheme("")).toBe("current");
    expect(root().hasAttribute("data-theme")).toBe(false);
    expect(localStorage.getItem(THEME_KEY)).toBeNull();
  });

  it("FY-WEB-1601 ?theme=b sets data-theme=b and is remembered: the next page without a flag keeps b", () => {
    expect(initTheme("?theme=b")).toBe("b");
    expect(root().getAttribute("data-theme")).toBe("b");
    root().removeAttribute("data-theme"); // a fresh page load
    expect(initTheme("")).toBe("b");
    expect(root().getAttribute("data-theme")).toBe("b");
  });

  it("FY-WEB-1602 ?theme=current goes back to the shipped look; an unknown value is ignored", () => {
    initTheme("?theme=c");
    expect(initTheme("?theme=z")).toBe("c");
    expect(root().getAttribute("data-theme")).toBe("c");
    expect(initTheme("?theme=current")).toBe("current");
    expect(root().hasAttribute("data-theme")).toBe(false);
    expect(initTheme("")).toBe("current");
  });

  it("FY-WEB-1603 the chip names current, A, B and C, marks the one in use and switches on a click", () => {
    initTheme("");
    render(<ThemeSwitch />);
    const chip = screen.getByRole("group", { name: "Theme" });
    expect(within(chip).getAllByRole("button").map((b) => b.textContent)).toEqual(["current", "A", "B", "C"]);
    expect(within(chip).getByRole("button", { name: "current" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(within(chip).getByRole("button", { name: "C" }));
    expect(root().getAttribute("data-theme")).toBe("c");
    expect(localStorage.getItem(THEME_KEY)).toBe("c");
    expect(within(chip).getByRole("button", { name: "C" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(within(chip).getByRole("button", { name: "current" }));
    expect(root().hasAttribute("data-theme")).toBe(false);
  });
});

const keys = (over: Partial<KeysResponse> = {}): KeysResponse => ({
  keys: [], limits: { default_rpm: 60, default_tpm: null, max_rpm: 120, max_tpm: null }, is_admin: true,
  gateway_url: "http://forge.lan:7860/v1", models: [{ name: "chat", api: "openai-chat" }], cloud: { default: "off", max: "off" }, ...over,
});
const keysRoute = (url: string) => (url.startsWith("/api/keys") ? { status: 200, body: keys() } : url === "/api/routes" ? { status: 200, body: { routes: [], cloud: "off", is_admin: true } } : undefined);

describe("theme C: an empty list shows an example and one action", () => {
  it("FY-WEB-1604 API keys: an example key and New key, which opens the form; the current look keeps its old empty line", async () => {
    server(keysRoute);
    const view = mount("/keys");
    expect(await screen.findByText("You have no API keys yet.", { exact: false })).toBeTruthy();
    expect(example()).toBeNull();
    view.unmount();

    act(() => setTheme("c"));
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
    act(() => setTheme("c"));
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
    act(() => setTheme("c"));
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
    act(() => setTheme("c"));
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
    act(() => setTheme("c"));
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
    act(() => setTheme("c"));
    server(keysRoute);
    mount("/keys");
    const box = await screen.findByRole("region", { name: "還沒有 API 金鑰" });
    expect(within(box).getByText("範例：之後會像這樣出現在這裡")).toBeTruthy();
    expect(within(box).getByText("fy-…a1b2 · 所有模型 · 2 分鐘前用過")).toBeTruthy();
    expect(within(box).getByRole("button", { name: "新增金鑰" })).toBeTruthy();
  });
});
