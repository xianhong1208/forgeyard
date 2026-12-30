// @vitest-environment jsdom
// The detail-page template on a machine's and a deployment's page (preview, Tony 2026-12-30): a status pill and one
// primary action per state, the rest in a "⋯" menu, summary tiles, section links, long lists cut to 5 with
// "Show all", and settings folded at the bottom with their current value on the summary line (FY-WEB-1620 to 1631).
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import { bytes, memoryTotals } from "../lib/machines";
import type { Deployment, DeploymentSleep, MachineCache, Replica, RouteInfo, Workload } from "../lib/types";
import { openMore } from "../test/detail";
import fixture from "../test/machines.json";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
type Reply = { status: number; body: unknown };
type Route = (url: string, init?: RequestInit) => Reply | undefined;

function server(route: Route, user = OWNER) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state"
      ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : route(url, init) ?? { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function mount(path: string, lang: "en" | "zh-TW" = "en") {
  localStorage.setItem(LANG_KEY, lang);
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const GIB = 1024 ** 3;

// ---------------------------------------------------------------- a machine's page

type M = (typeof fixture.machines)[number] & Record<string, unknown>;

function machines(over: Partial<M> = {}, canManage = true) {
  return { ...structuredClone(fixture), can_manage: canManage, machines: structuredClone(fixture.machines).map((m) => (m.id === 1 ? { ...m, features: ["workloads", "models"], ...over } : m)) };
}

const cacheOf = (n: number): MachineCache => ({
  machine_id: 1, connected: true, reported: true, sizes: true, ok: true, reason: null, free_bytes: 50 * GIB, total_bytes: 100 * GIB,
  used_bytes: 7 * GIB, partial_bytes: 0, partial_files: 0, truncated: false, remove_note: null,
  models: Array.from({ length: n }, (_, i) => ({ key: `url/${String(i).padStart(24, "0")}`, kind: "url", file: `m${i}.gguf`, bytes: (n - i) * GIB, files: 1, catalog: [], used_by: [] })),
  engines: [],
} as unknown as MachineCache);

function machineServer(data: ReturnType<typeof machines>, { cache = cacheOf(2), canRun = true }: { cache?: MachineCache; canRun?: boolean } = {}) {
  return server((url, init) => {
    if (url === "/api/machines") return { status: 200, body: data };
    if (url === "/api/workloads") return { status: 200, body: { workloads: [], can_manage: canRun } };
    if (url === "/api/deployments" && (init?.method ?? "GET") === "GET") return { status: 200, body: { deployments: [], trials: [], server_time: "", can_manage: canRun } };
    if (url === "/api/machines/1/cache" || url === "/api/machines/2/cache") return { status: 200, body: cache };
    if (url.startsWith("/api/downloads?machine_id=")) return { status: 200, body: { downloads: [], can_download: true } };
    if (url === "/api/teams") return { status: 200, body: { teams: [{ id: 1, name: "ml", title: "ML research" }] } };
    if (url.endsWith("/revoke") && init?.method === "POST") return { status: 200, body: {} };
    return undefined;
  });
}

const heading = () => screen.findByRole("heading", { level: 1 });

describe("a machine's page", () => {
  it("FY-WEB-1620 the header's status pill says the machine's state in its colour: online, offline, revoked", async () => {
    for (const [status, text, tone] of [["online", "online", "ok"], ["offline", "offline", "warn"], ["revoked", "revoked", "bad"]] as const) {
      machineServer(machines({ status, revoked_at: status === "revoked" ? "2026-11-09T09:30:00Z" : null } as unknown as Partial<M>));
      mount("/machines/1");
      expect((await heading()).textContent).toBe("a100-box");
      const pill = screen.getByTestId("dp-status");
      expect(pill.textContent).toBe(text);
      expect(pill.getAttribute("data-tone")).toBe(tone);
      cleanup();
    }
    // The name is set in the normal font (monospace is for ids, paths and commands).
    machineServer(machines());
    mount("/machines/1", "zh-TW");
    expect((await heading()).className).not.toContain("mono");
    expect(screen.getByTestId("dp-status").textContent).toBe("線上");
  });

  it("FY-WEB-1621 one primary action per state: Deploy here on an online machine; Update the agent when it is behind and offline; none otherwise", async () => {
    machineServer(machines());
    mount("/machines/1");
    const deploy = await screen.findByRole("link", { name: "Deploy here" });
    expect(deploy.getAttribute("href")).toBe("/serving/deploy?machine=1");
    expect(deploy.closest(".page-header")).toBeTruthy();
    cleanup();

    machineServer(machines({ status: "offline" }));
    mount("/machines/1");
    await heading();
    expect(screen.queryByRole("link", { name: "Deploy here" })).toBeNull();
    expect(document.querySelector(".page-header .btn-primary")).toBeNull();
    cleanup();

    const behind = { older: true, old_protocol: false, missing: [], agent: "0.1.0", server: "1.8.1" };
    machineServer(machines({ status: "offline", agent_behind: behind }));
    mount("/machines/1");
    const update = await screen.findByRole("link", { name: "Update the agent" });
    expect(update.getAttribute("href")).toBe("/machines/1#update");
    // Following it opens the folded Update the agent setting.
    expect((document.getElementById("set-update") as HTMLDetailsElement).open).toBe(false);
    fireEvent.click(update);
    await waitFor(() => expect((document.getElementById("set-update") as HTMLDetailsElement).open).toBe(true));
  });

  it("FY-WEB-1622 the ⋯ menu: a menu button that opens and closes (Escape, a second click), arrow keys move, and its items act", async () => {
    const fetch = machineServer(machines());
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    mount("/machines/1");
    const button = await screen.findByRole("button", { name: "More actions" });
    expect(button.getAttribute("aria-haspopup")).toBe("menu");
    expect(button.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(button);
    const menu = screen.getByRole("menu");
    expect(button.getAttribute("aria-expanded")).toBe("true");
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Recent requests", "Revoke", "Remove"]);
    expect(document.activeElement?.textContent).toBe("Recent requests");
    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(document.activeElement?.textContent).toBe("Revoke");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(button);
    fireEvent.click(button);
    fireEvent.click(button);
    expect(screen.queryByRole("menu")).toBeNull();
    // Revoke asks first, then calls the API; Remove is marked as destructive.
    const again = await openMore();
    expect(within(again).getByRole("menuitem", { name: "Remove" }).className).toContain("rowmenu-danger");
    await act(async () => fireEvent.click(within(again).getByRole("menuitem", { name: "Revoke" })));
    expect(confirm).toHaveBeenCalledOnce();
    expect(fetch.mock.calls.some(([u, i]) => u === "/api/machines/1/revoke" && i?.method === "POST")).toBe(true);
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("FY-WEB-1623 the summary tiles: the GPUs Forgeyard may use, free GPU memory with the RAM, what runs here, the agent", async () => {
    const data = machines();
    const box = data.machines[0] as M & { accelerators: { key: string; vendor: string; vram_total: number; vram_free: number; allowed?: boolean }[] };
    const gpus = box.accelerators.filter((a) => a.vendor !== "cpu");
    box.gpu_allowlist = [gpus[1].key, gpus[4].key, gpus[6].key];
    gpus.forEach((a, i) => { a.allowed = [1, 4, 6].includes(i); });
    const cpu = box.accelerators.find((a) => a.vendor === "cpu")!;
    const free = memoryTotals(gpus as never);
    machineServer(data);
    mount("/machines/1");
    const tiles = await screen.findByRole("region", { name: "Summary" });
    const tile = (label: string) => within(tiles).getByText(label).parentElement!;
    expect(tile("GPUs Forgeyard may use").querySelector(".dp-tile-v")?.textContent).toBe("#1, #4, #6 of 8");
    expect(tile("Free GPU memory").querySelector(".dp-tile-v")?.textContent).toBe(bytes(free.free));
    expect(tile("Free GPU memory").querySelector(".dp-tile-sub")?.textContent).toBe(`of ${bytes(free.total)} · RAM ${bytes(cpu.vram_free)} free of ${bytes(cpu.vram_total)}`);
    await waitFor(() => expect(tile("Running here").querySelector(".dp-tile-v")?.textContent).toBe("0"));
    expect(tile("Agent").querySelector(".dp-tile-v")?.textContent).toBe("0.1.0");
  });

  it("FY-WEB-1624 the section links point at sections that are on the page, Settings last", async () => {
    machineServer(machines());
    mount("/machines/1");
    const nav = await screen.findByRole("navigation", { name: "On this page" });
    const links = within(nav).getAllByRole("link");
    expect(links.map((a) => a.textContent)).toEqual(["Models", "Memory map", "Running here", "Models in cache", "Settings"]);
    for (const a of links) {
      const target = document.getElementById(a.getAttribute("href")!.slice(1));
      expect(target, a.textContent ?? "").toBeTruthy();
      expect(target!.textContent).toContain(a.textContent!);
    }
  });

  it("FY-WEB-1625 Models in cache shows the first 5 of a long list; Show all shows every one and Show fewer folds it again", async () => {
    machineServer(machines(), { cache: cacheOf(7) });
    mount("/machines/1");
    const list = () => document.querySelectorAll(".cachelist > li");
    await waitFor(() => expect(list().length).toBe(5));
    const more = screen.getByRole("button", { name: "Show all 7" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(more);
    expect(list().length).toBe(7);
    fireEvent.click(screen.getByRole("button", { name: "Show fewer" }));
    expect(list().length).toBe(5);
    cleanup();
    machineServer(machines(), { cache: cacheOf(5) });
    mount("/machines/1");
    await waitFor(() => expect(list().length).toBe(5));
    expect(screen.queryByRole("button", { name: /^Show all/ })).toBeNull();
  });

  it("FY-WEB-1626 the settings sit at the bottom, folded, each summary line saying the current value", async () => {
    machineServer(machines({ fetch_via: "server", reach_via: "tunnel", teams: [{ name: "ml", title: "ML research" }], agent_version: "0.1.0" }));
    mount("/machines/1");
    await heading();
    await waitFor(() => expect(document.getElementById("set-fetch")).toBeTruthy());
    const ids = [...document.querySelectorAll("#settings > details")].map((d) => d.id);
    expect(ids).toEqual(["set-fetch", "set-images", "set-teams", "set-gpu", "set-agent", "set-update", "set-reach"]);
    for (const id of ids) expect((document.getElementById(id) as HTMLDetailsElement).open, id).toBe(false);
    const value = (id: string) => screen.getByTestId(`setting-value-${id}`).textContent;
    expect(value("set-fetch")).toBe("Always through the server");
    expect(value("set-teams")).toBe("ML research");
    expect(value("set-gpu")).toBe("Forgeyard may assign all 8 GPUs");
    expect(value("set-agent")).toBe("agent 0.1.0 · a100-box · 192.168.1.31");
    expect(value("set-reach")).toBe("Always through the agent's tunnel");
    // The settings come after every section.
    const order = [...document.querySelectorAll("main section[id], main details[id]")].map((e) => e.id);
    expect(order.indexOf("settings")).toBeGreaterThan(order.indexOf("running"));
    // Opening one shows its control.
    const teams = document.getElementById("set-teams") as HTMLDetailsElement;
    fireEvent.click(teams.querySelector("summary")!);
    await waitFor(() => expect(teams.open).toBe(true));
    expect(within(teams).getByRole("checkbox", { name: "ML research" })).toBeTruthy();
  });

  it("FY-WEB-1627 a link to a section inside a folded setting opens it: #engine-images, #update, #gpu-access", async () => {
    for (const [hash, id] of [["engine-images", "set-images"], ["update", "set-update"], ["gpu-access", "set-gpu"]]) {
      machineServer(machines());
      mount(`/machines/1#${hash}`);
      await heading();
      expect((document.getElementById(id) as HTMLDetailsElement).open, hash).toBe(true);
      expect([...document.querySelectorAll("#settings > details[open]")].map((d) => d.id)).toEqual([id]);
      cleanup();
    }
  });
});

// ---------------------------------------------------------------- a deployment's page

const NOW = Date.parse("2026-11-22T12:00:00Z");
const ago = (s: number) => new Date(NOW - s * 1000).toISOString();

const rep = (over: Partial<Replica> = {}): Replica => ({
  ordinal: 0, id: "r1", generation: 1, machine: { id: 1, name: "a100-box", status: "online", connected: true },
  gpus: [{ index: 0, vendor: "nvidia", model: "NVIDIA A100 80GB PCIe", key: fixture.machines[0].accelerators[0].key }], state: "healthy", reason: null,
  exit_code: null, attempt: 0, restarts: 0, final: false, pid: null, container: "fy-chat-0", ports: [], started_at: ago(3600),
  finished_at: null, updated_at: ago(3600), vram: 15443688448, download: null, runs: null, ...over,
});

const workload = (reps: Replica[], over: Partial<Workload> = {}): Workload => ({
  id: 11, name: "chat", kind: "service", runtime: "model", desired_state: "running", generation: 1, created_by: "owner",
  created_at: ago(86400), updated_at: ago(3600), status: "running", ready: reps.filter((r) => r.state === "healthy").length, replicas: reps.length,
  spec: { name: "chat", kind: "service", runtime: { type: "model", recipe: "vllm", model: "qwen3-4b" }, env: {},
    resources: { cpu: null, memory: null, gpus: { count: 0, indices: null, vendor: null } }, ports: [{ name: "http", port: null }],
    health: null, restart: "always", max_duration: null, retries: 0, retry_backoff: 5, replicas: reps.length, machine_id: null },
  replica_list: reps, ...over,
});

const estimate = { method: "safetensors-kv", device: "gpu" as const, gpus: 1, per_gpu: 15443688448, ram: 0, amount: 15443688448, kv_tokens: 32768, notes: [],
  parts: [{ label: "Weights", bytes: 8044936192, detail: "" }] };

const sleepOf = (over: Partial<DeploymentSleep> = {}): DeploymentSleep => ({
  on: true, idle_minutes: 30, asleep: false, last_request_at: ago(600), since: ago(600), sleeps_at: new Date(NOW + 20 * 60000).toISOString(),
  held_by: null, wake_wait: 300, waking: null, asleep_since: null, wakes: 0, ...over,
});

const routing = (tiers: number, localOnly = false): RouteInfo => ({
  id: 7, served_name: "qwen3-4b", api: "openai-chat", upstream_model: null, deployment_id: 3, local_only: localOnly, spill_on_long_prompt: false,
  wait_ms: 0, kind: "local", has_local: true, has_cloud: false, endpoints: [],
  targets: Array.from({ length: tiers }, (_, i) => ({ id: i + 1, tier: i, kind: "local" as const, weight: 1, enabled: true, upstream_model: null, cloud: false,
    deployment: { id: 3 + i, name: i ? `chat-${i}` : "chat", served_name: "qwen3-4b", ready: 1, replicas: 1, concurrency: 4, context: 8192 }, provider_model: null })),
});

const dep = (over: Partial<Deployment> = {}, reps: Replica[] = [rep()]): Deployment => ({
  id: 3, name: "chat", recipe: "vllm", served_name: "qwen3-4b", params: { context: 8192, concurrency: 4, gpus: 1, share: "exclusive" },
  model: { id: 1, name: "qwen3-4b", source: "hf://Qwen/Qwen3-4B", task: "chat", format: "safetensors", revision: "1cfa", file: null, size_bytes: 8 * GIB },
  estimate, has_token: false, created_by: "owner", created_at: ago(86400),
  route: { served_name: "qwen3-4b", api: "openai-chat", upstream_model: "qwen3-4b" }, endpoints: [], workload: workload(reps), cards: [],
  pinned: null, rollout: null, sleep: sleepOf(), last_start: null, routing: routing(1),
  usage: { days: 7, total: { requests: 1234, errors: 5, tokens: 99000, latency_p50_ms: 267, latency_p95_ms: 680 } as never, by_day: [],
    gpu: { month: "2026-11", gpu_ms: 129.4 * 3600_000, ram_mib_ms: 0, busy_share: 0.25 } as never },
  ...over,
} as Deployment);

const stopped = () => dep({ workload: workload([rep({ state: "stopped", started_at: null })], { desired_state: "stopped", status: "stopped", ready: 0 }) },
  [rep({ state: "stopped", started_at: null })]);
const asleep = () => dep({ workload: workload([rep({ state: "stopped" })], { desired_state: "asleep", status: "asleep", ready: 0 }),
  sleep: sleepOf({ asleep: true, asleep_since: ago(300), sleeps_at: null }) }, [rep({ state: "stopped" })]);
const starting = () => dep({ workload: workload([rep({ state: "starting" })], { status: "starting", ready: 0 }) }, [rep({ state: "starting" })]);
const failed = () => dep({ workload: workload([rep({ state: "failed" })], { status: "failed", ready: 0 }) }, [rep({ state: "failed" })]);

const EVENTS = Array.from({ length: 8 }, (_, i) => ({ at: ago(60 * (i + 1)), kind: "info", message: `event ${i + 1}` }));

function depServer(d: Deployment, { canManage = true, events = EVENTS } = {}) {
  const posts: string[] = [];
  const fetch = server((url, init) => {
    if (init?.method === "POST") { posts.push(url); return { status: 200, body: { deployment: d } }; }
    if (init?.method === "DELETE") { posts.push(`DELETE ${url}`); return { status: 200, body: {} }; }
    if (url === "/api/deployments/3") return { status: 200, body: { deployment: { ...d, can_manage: canManage }, events, server_time: "", can_manage: canManage } };
    if (url === "/api/deployments") return { status: 200, body: { deployments: [d], server_time: "", can_manage: canManage } };
    if (url === "/api/route-options") return { status: 200, body: { deployments: [], provider_models: [] } };
    return undefined;
  });
  return { fetch, posts };
}

describe("a deployment's page", () => {
  it("FY-WEB-1628 the status pill and the one primary action follow the state: Stop when running, Start when stopped, Wake now when asleep", async () => {
    const cases: [() => Deployment, string, string, string | null][] = [
      [() => dep(), "running", "ok", "Stop"],
      [stopped, "stopped", "off", "Start"],
      [asleep, " Asleep", "off", "Wake now"],
      [starting, "starting", "wait", "Stop"],
      [failed, "failed", "bad", "Stop"],
    ];
    for (const [make, text, tone, action] of cases) {
      depServer(make());
      mount("/serving/3");
      await screen.findByRole("heading", { level: 1, name: "chat" });
      const pill = screen.getByTestId("dp-status");
      expect(pill.textContent, text).toBe(text);
      expect(pill.getAttribute("data-tone"), text).toBe(tone);
      const primary = document.querySelectorAll(".page-header .btn-primary");
      expect([...primary].map((b) => b.textContent?.trim()), text).toEqual([action]);
      cleanup();
    }
    // Someone who may not stop or start it gets no primary action, and only Recent requests in the menu.
    depServer(dep(), { canManage: false });
    mount("/serving/3");
    await screen.findByRole("heading", { level: 1, name: "chat" });
    expect(document.querySelector(".page-header .btn-primary")).toBeNull();
    expect(within(await openMore()).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Recent requests"]);
  });

  it("FY-WEB-1629 the primary action and the ⋯ items act, each destructive one after its question", async () => {
    vi.stubGlobal("confirm", vi.fn(() => true));
    let { posts } = depServer(stopped());
    mount("/serving/3");
    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    await waitFor(() => expect(posts).toEqual(["/api/deployments/3/start"]));
    cleanup();
    ({ posts } = depServer(asleep()));
    mount("/serving/3");
    const menu = await openMore();
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Edit", "Stop", "Recent requests", "Delete"]);
    expect(within(menu).getByRole("menuitem", { name: "Edit" }).getAttribute("href")).toBe("/serving/3/edit");
    expect(within(menu).getByRole("menuitem", { name: "Recent requests" }).getAttribute("href")).toBe("/requests?everyone=true&deployment=3");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Stop" }));
    await waitFor(() => expect(posts).toEqual(["/api/deployments/3/stop"]));
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    fireEvent.click(within(await openMore()).getByRole("menuitem", { name: "Delete" }));
    expect(confirm).toHaveBeenCalledWith("Delete chat? Its replicas are stopped and its route removed. The cached model files stay on the machines.");
    expect(posts).toEqual(["/api/deployments/3/stop"]);
  });

  it("FY-WEB-1630 the summary tiles: ready replicas, requests in 7 days, p50 / p95, GPU hours this month", async () => {
    depServer(dep());
    mount("/serving/3");
    const tiles = await screen.findByRole("region", { name: "Summary" });
    const tile = (label: string) => within(tiles).getByText(label).parentElement!;
    expect(tile("Ready replicas").querySelector(".dp-tile-v")?.textContent).toBe("1 of 1");
    expect(tile("Requests, 7 days").querySelector(".dp-tile-v")?.textContent).toBe("1,234");
    expect(tile("Requests, 7 days").querySelector(".dp-tile-sub")?.textContent).toBe("5 errors");
    expect(tile("p50 / p95").querySelector(".dp-tile-v")?.textContent).toBe("267 ms / 680 ms");
    expect(tile("GPU hours, 2026-11").querySelector(".dp-tile-v")?.textContent).toBe("129.4");
    expect(tile("GPU hours, 2026-11").querySelector(".dp-tile-sub")?.textContent).toBe("busy 25%");
    // The section links reach sections on the page.
    const nav = screen.getByRole("navigation", { name: "On this page" });
    const links = within(nav).getAllByRole("link");
    expect(links.map((a) => a.textContent)).toEqual(["Through the gateway", "Replicas", "Memory", "Try it", "Output", "Events", "Settings"]);
    for (const a of links) expect(document.getElementById(a.getAttribute("href")!.slice(1)), a.textContent ?? "").toBeTruthy();
  });

  it("FY-WEB-1631 Events show the first 5 with Show all; the settings are folded with their value, and #routing opens Routing", async () => {
    depServer(dep({ sleep: sleepOf({ on: false }), routing: routing(2, true) }));
    mount("/serving/3");
    const events = (await screen.findByRole("heading", { name: "Events" })).closest("section")!;
    expect(within(events).getAllByRole("listitem").map((li) => li.querySelector("span")?.textContent)).toEqual(["event 1", "event 2", "event 3", "event 4", "event 5"]);
    fireEvent.click(within(events).getByRole("button", { name: "Show all 8" }));
    expect(within(events).getAllByRole("listitem")).toHaveLength(8);
    expect(within(events).getByRole("button", { name: "Show fewer" }).getAttribute("aria-expanded")).toBe("true");

    const sleep = document.getElementById("set-sleep") as HTMLDetailsElement;
    const route = document.getElementById("set-routing") as HTMLDetailsElement;
    expect([sleep.open, route.open]).toEqual([false, false]);
    expect(screen.getByTestId("setting-value-set-sleep").textContent).toBe("Off");
    expect(screen.getByTestId("setting-value-set-routing").textContent).toBe("local only, 2 tiers");
    cleanup();

    depServer(dep({ routing: routing(1) }));
    mount("/serving/3#routing");
    await screen.findByRole("heading", { level: 1, name: "chat" });
    expect((document.getElementById("set-routing") as HTMLDetailsElement).open).toBe(true);
    expect((document.getElementById("set-sleep") as HTMLDetailsElement).open).toBe(false);
    expect(screen.getByTestId("setting-value-set-sleep").textContent).toBe("Sleeps after 30 min without a request");
    expect(screen.getByTestId("setting-value-set-routing").textContent).toBe("local, 1 tier");
    cleanup();

    localStorage.setItem(LANG_KEY, "zh-TW");
    depServer(dep({ routing: routing(1) }));
    mount("/serving/3", "zh-TW");
    await screen.findByRole("heading", { level: 1, name: "chat" });
    expect(screen.getByTestId("setting-value-set-routing").textContent).toBe("本機，共 1 層");
    expect(screen.getByTestId("setting-value-set-sleep").textContent).toBe("30 分鐘沒有請求就休眠");
  });
});
