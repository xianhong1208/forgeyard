// @vitest-environment jsdom
// The detail-page template on a machine's and a deployment's page (preview, Tony 2026-12-30): a status pill and one
// primary action per state, the rest in a "⋯" menu, summary tiles, section links, long lists cut to 5 with
// "Show all", and settings folded at the bottom with their current value on the summary line (FY-WEB-1620 to 1631).
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation, useNavigate } from "react-router";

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

  it("FY-WEB-1623 the header card: free GPU memory as its big number; the GPUs Forgeyard may use, free RAM, what runs here, the agent among the key figures", async () => {
    const data = machines();
    const box = data.machines[0] as M & { accelerators: { key: string; vendor: string; vram_total: number; vram_free: number; allowed?: boolean }[] };
    const gpus = box.accelerators.filter((a) => a.vendor !== "cpu");
    box.gpu_allowlist = [gpus[1].key, gpus[4].key, gpus[6].key];
    gpus.forEach((a, i) => { a.allowed = [1, 4, 6].includes(i); });
    const cpu = box.accelerators.find((a) => a.vendor === "cpu")!;
    const free = memoryTotals(gpus as never);
    machineServer(data);
    mount("/machines/1");
    await heading();
    const big = document.querySelector<HTMLElement>(".dp-card .dp-big")!;
    expect(big.querySelector(".dp-tile-k")?.textContent).toBe("Free GPU memory");
    expect(big.querySelector(".dp-tile-v")?.textContent).toBe(bytes(free.free));
    expect(big.querySelector(".dp-tile-sub")?.textContent).toBe(`of ${bytes(free.total)}`);
    const figures = screen.getByLabelText("Summary");
    const tile = (label: string) => within(figures).getByText(label).parentElement!;
    // The value stays short; the count goes on the small line (the header row must not wrap).
    expect(tile("GPUs Forgeyard may use").querySelector(".dp-tile-v")?.textContent).toBe("#1, #4, #6");
    expect(tile("GPUs Forgeyard may use").querySelector(".dp-tile-sub")?.textContent).toMatch(/^of 8 · /);
    expect(within(figures).queryByText("Platform")).toBeNull();
    expect(tile("Free RAM").querySelector(".dp-tile-v")?.textContent).toBe(bytes(cpu.vram_free));
    expect(tile("Free RAM").querySelector(".dp-tile-sub")?.textContent).toBe(`of ${bytes(cpu.vram_total)}`);
    await waitFor(() => expect(tile("Running here").querySelector(".dp-tile-v")?.textContent).toBe("0"));
    expect(tile("Agent version").querySelector(".dp-tile-v")?.textContent).toBe("0.1.0");
    await waitFor(() => expect(tile("Models in cache").querySelector(".dp-tile-v")?.textContent).toBe("2"));
    expect(tile("Last heartbeat").querySelector(".dp-tile-v")?.textContent).toBe("4 s ago");
  });

  it("FY-WEB-1624 the tabs replace the section links: each tab's panel holds its sections, Settings and Details last", async () => {
    machineServer(machines());
    mount("/machines/1");
    await heading();
    expect(screen.queryByRole("navigation", { name: "On this page" })).toBeNull();
    const panel = (tab: string) => document.querySelector<HTMLElement>(`[role=tabpanel][data-panel="${tab}"]`)!;
    await waitFor(() => expect(panel("cache").querySelector("#cache")).toBeTruthy());
    expect(panel("memory").querySelector("#memory")).toBeTruthy();
    expect(panel("running").querySelector("#models")).toBeTruthy();
    expect(panel("running").querySelector("#running")).toBeTruthy();
    expect(panel("settings").querySelector("#settings")).toBeTruthy();
    expect(panel("details").querySelector("#agent")).toBeTruthy();
    expect(screen.getAllByRole("tab").slice(-2).map((x) => x.textContent)).toEqual(["Settings", "Details"]);
  });

  it("FY-WEB-1625 the Model cache tab lists every model, without Show all", async () => {
    machineServer(machines(), { cache: cacheOf(7) });
    mount("/machines/1?tab=cache");
    await waitFor(() => expect(document.querySelectorAll(".cachelist > li").length).toBe(7));
    expect(screen.queryByRole("button", { name: /^Show all/ })).toBeNull();
  });

  it("FY-WEB-1626 the Settings tab: folded settings, each summary line saying the current value; agent details and replica reach on Details", async () => {
    machineServer(machines({ fetch_via: "server", reach_via: "tunnel", teams: [{ name: "ml", title: "ML research" }], agent_version: "0.1.0" }));
    mount("/machines/1");
    await heading();
    await waitFor(() => expect(document.getElementById("set-fetch")).toBeTruthy());
    const ids = [...document.querySelectorAll("#settings > details")].map((d) => d.id);
    expect(ids).toEqual(["set-fetch", "set-images", "set-teams", "set-gpu", "set-update"]);
    for (const id of ids) expect((document.getElementById(id) as HTMLDetailsElement).open, id).toBe(false);
    const value = (id: string) => screen.getByTestId(`setting-value-${id}`).textContent;
    expect(value("set-fetch")).toBe("Always through the server");
    expect(value("set-teams")).toBe("ML research");
    expect(value("set-gpu")).toBe("Forgeyard may assign all 8 GPUs");
    // The settings are on the Settings tab; the agent's details and how the gateway reaches replicas on Details.
    expect(document.getElementById("settings")?.closest("[role=tabpanel]")?.getAttribute("data-panel")).toBe("settings");
    const details = document.querySelector<HTMLElement>('[role=tabpanel][data-panel="details"]')!;
    expect(within(details).getByText("192.168.1.31")).toBeTruthy();
    expect(within(details).getByRole("heading", { name: "How the gateway reaches replicas", hidden: true })).toBeTruthy();
    expect((details.querySelector("#reach-via-1") as HTMLSelectElement).value).toBe("tunnel");
    fireEvent.click(screen.getByRole("tab", { name: "Settings" }));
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

  it("FY-WEB-1630 the header card: ready replicas as the big number; requests in 7 days, errors, p50 / p95, GPU hours this month, the model name", async () => {
    depServer(dep());
    mount("/serving/3");
    await screen.findByRole("heading", { level: 1, name: "chat" });
    const big = document.querySelector<HTMLElement>(".dp-card .dp-big")!;
    expect([big.querySelector(".dp-tile-k")?.textContent, big.querySelector(".dp-tile-v")?.textContent]).toEqual(["Ready replicas", "1 of 1"]);
    const tiles = screen.getByLabelText("Summary");
    const tile = (label: string) => within(tiles).getByText(label).parentElement!;
    expect(tile("Requests, 7 days").querySelector(".dp-tile-v")?.textContent).toBe("1,234");
    expect(tile("Errors").querySelector(".dp-tile-v")?.textContent).toBe("5");
    expect(tile("Errors").querySelector(".dp-tile-sub")?.textContent).toBe("0.4%");
    expect(tile("Model name").querySelector(".dp-tile-v")?.textContent).toBe("qwen3-4b");
    expect(tile("Model name").querySelector(".dp-tile-sub")?.textContent).toBe("/v1/chat/completions");
    expect(tile("p50 / p95").querySelector(".dp-tile-v")?.textContent).toBe("267 ms / 680 ms");
    expect(tile("GPU hours, 2026-11").querySelector(".dp-tile-v")?.textContent).toBe("129.4");
    expect(tile("GPU hours, 2026-11").querySelector(".dp-tile-sub")?.textContent).toBe("busy 25%");
    // Tabs instead of section links; each panel holds its sections.
    expect(screen.queryByRole("navigation", { name: "On this page" })).toBeNull();
    const panel = (tab: string) => document.querySelector<HTMLElement>(`[role=tabpanel][data-panel="${tab}"]`)!;
    for (const [tab, id] of [["replicas", "replicas"], ["replicas", "try"], ["memory", "memory"], ["routing", "gateway"], ["events", "events"], ["settings", "settings"]]) {
      expect(panel(tab).querySelector(`#${id}`), id).toBeTruthy();
    }
  });

  it("FY-WEB-1631 Events show the first 5 with Show all; the settings are folded with their value, and #routing opens Routing", async () => {
    depServer(dep({ sleep: sleepOf({ on: false }), routing: routing(2, true) }));
    mount("/serving/3?tab=events");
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

// ---------------------------------------------------------------- the tabbed layout (preview, Tony 2026-12-30)
// A header card that stays, tabs with one kind of content each (in the address, back and forward, deep links open the
// right tab, keyboard), and an Overview: a verdict with its reasons and four cards with a status chip and a link to
// their tab (FY-WEB-1680 to 1699).

// Shows where the router is, and steps back and forward like the browser's buttons.
function Probe() {
  const loc = useLocation();
  const nav = useNavigate();
  return (
    <>
      <output data-testid="where">{loc.pathname + loc.search + loc.hash}</output>
      <button type="button" onClick={() => nav(-1)}>probe-back</button>
      <button type="button" onClick={() => nav(1)}>probe-forward</button>
    </>
  );
}

function mountAt(path: string, lang: "en" | "zh-TW" = "en") {
  localStorage.setItem(LANG_KEY, lang);
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /><Probe /></AuthProvider></MemoryRouter>);
}

const where = () => screen.getByTestId("where").textContent;
const tabNames = () => screen.getAllByRole("tab").map((x) => x.textContent);
const selected = () => screen.getAllByRole("tab").filter((x) => x.getAttribute("aria-selected") === "true").map((x) => x.textContent);
const shownPanels = () => [...document.querySelectorAll<HTMLElement>("[role=tabpanel]")].filter((p) => !p.hidden).map((p) => p.dataset.panel);
const verdict = () => screen.getByTestId("ov-verdict");
const chipOf = (card: string) => document.querySelector(`[data-card="${card}"] [data-testid="ov-chip"]`)?.getAttribute("data-tone");

describe("the tabbed detail page", () => {
  it("FY-WEB-1680 a machine's page: Overview first, one panel shown, a click shows its tab and puts it in the address", async () => {
    machineServer(machines());
    mountAt("/machines/1");
    await heading();
    await waitFor(() => expect(tabNames()).toEqual(["Overview", "Memory", "Running", "Model cache", "Settings", "Details"]));
    expect(screen.getByRole("tablist").getAttribute("aria-label")).toBe("Sections of this page");
    expect(selected()).toEqual(["Overview"]);
    expect(shownPanels()).toEqual(["overview"]);
    expect(where()).toBe("/machines/1");
    fireEvent.click(screen.getByRole("tab", { name: "Memory" }));
    expect(selected()).toEqual(["Memory"]);
    expect(shownPanels()).toEqual(["memory"]);
    expect(where()).toBe("/machines/1?tab=memory");
    const panel = screen.getByRole("tabpanel");
    expect(panel.getAttribute("aria-labelledby")).toBe(screen.getByRole("tab", { name: "Memory" }).id);
    expect(within(panel).getByRole("heading", { name: "Memory map" })).toBeTruthy();
    // The header card stays on every tab.
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("a100-box");
    expect(screen.getByRole("link", { name: "Deploy here" })).toBeTruthy();
    // Back to Overview: the address has no ?tab.
    fireEvent.click(screen.getByRole("tab", { name: "Overview" }));
    expect(where()).toBe("/machines/1");
  });

  it("FY-WEB-1681 back and forward move between tabs; ?tab= opens a tab, an unknown one opens Overview", async () => {
    machineServer(machines());
    mountAt("/machines/1");
    await heading();
    fireEvent.click(await screen.findByRole("tab", { name: "Running" }));
    fireEvent.click(screen.getByRole("tab", { name: "Details" }));
    expect(selected()).toEqual(["Details"]);
    fireEvent.click(screen.getByText("probe-back"));
    await waitFor(() => expect(selected()).toEqual(["Running"]));
    fireEvent.click(screen.getByText("probe-back"));
    await waitFor(() => expect(selected()).toEqual(["Overview"]));
    fireEvent.click(screen.getByText("probe-forward"));
    await waitFor(() => expect(selected()).toEqual(["Running"]));
    cleanup();
    machineServer(machines());
    mountAt("/machines/1?tab=cache");
    await heading();
    await waitFor(() => expect(selected()).toEqual(["Model cache"]));
    expect(shownPanels()).toEqual(["cache"]);
    cleanup();
    machineServer(machines());
    mountAt("/machines/1?tab=nope");
    await heading();
    await waitFor(() => expect(selected()).toEqual(["Overview"]));
  });

  it("FY-WEB-1682 links to a section open the tab that holds it and bring the section into view", async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    const cases: [string, string, string | null][] = [
      ["/machines/1#update", "Settings", "set-update"], ["/machines/1#engine-images", "Settings", "set-images"],
      ["/machines/1#gpu-access", "Settings", "set-gpu"], ["/machines/1#agent", "Details", null], ["/machines/1#cache", "Model cache", null],
    ];
    for (const [path, tab, setting] of cases) {
      machineServer(machines({ agent_behind: { older: true, old_protocol: false, missing: [], agent: "0.1.0", server: "1.8.1" } } as unknown as Partial<M>));
      mountAt(path);
      await heading();
      expect(selected(), path).toEqual([tab]);
      if (setting) expect((document.getElementById(setting) as HTMLDetailsElement).open, path).toBe(true);
      const id = path.split("#")[1];
      await waitFor(() => expect(scroll.mock.contexts.some((el) => (el as Element).id === id), path).toBe(true));
      cleanup();
      scroll.mockClear();
    }
    // A link inside the page (the behind chip in the header card) switches the tab too.
    machineServer(machines({ agent_behind: { older: true, old_protocol: false, missing: [], agent: "0.1.0", server: "1.8.1" } } as unknown as Partial<M>));
    mountAt("/machines/1");
    await heading();
    fireEvent.click(document.querySelector(".dp-card .chip-update")!);
    await waitFor(() => expect(selected()).toEqual(["Settings"]));
    expect((document.getElementById("set-update") as HTMLDetailsElement).open).toBe(true);
    // Choosing another tab leaves the section's address.
    fireEvent.click(screen.getByRole("tab", { name: "Memory" }));
    expect(where()).toBe("/machines/1?tab=memory");
    expect(selected()).toEqual(["Memory"]);
  });

  it("FY-WEB-1683 the tabs work from the keyboard: one tab stop, arrows move and wrap, Home and End", async () => {
    machineServer(machines());
    mountAt("/machines/1");
    await heading();
    const tabs = await screen.findAllByRole("tab");
    expect(tabs.map((x) => x.tabIndex)).toEqual([0, -1, -1, -1, -1, -1]);
    tabs[0].focus();
    fireEvent.keyDown(tabs[0], { key: "ArrowRight" });
    expect(selected()).toEqual(["Memory"]);
    expect(document.activeElement?.textContent).toBe("Memory");
    expect(screen.getAllByRole("tab").map((x) => x.tabIndex)).toEqual([-1, 0, -1, -1, -1, -1]);
    fireEvent.keyDown(document.activeElement!, { key: "End" });
    expect(selected()).toEqual(["Details"]);
    fireEvent.keyDown(document.activeElement!, { key: "ArrowRight" });
    expect(selected()).toEqual(["Overview"]);
    fireEvent.keyDown(document.activeElement!, { key: "ArrowLeft" });
    expect(selected()).toEqual(["Details"]);
    fireEvent.keyDown(document.activeElement!, { key: "Home" });
    expect(selected()).toEqual(["Overview"]);
    expect(document.activeElement?.textContent).toBe("Overview");
    expect(screen.getByRole("tabpanel").tabIndex).toBe(0);
  });

  it("FY-WEB-1684 a machine's verdict: healthy, offline, agent behind, revoked", async () => {
    // Healthy: the GPUs Forgeyard may use and what is free on them.
    const data = machines();
    const box = data.machines[0] as M & { accelerators: { key: string; vendor: string; vram_total: number; vram_free: number; allowed?: boolean }[] };
    const gpus = box.accelerators.filter((a) => a.vendor !== "cpu");
    box.gpu_allowlist = [gpus[1].key, gpus[4].key, gpus[6].key];
    gpus.forEach((a, i) => { a.allowed = [1, 4, 6].includes(i); });
    const free = memoryTotals([gpus[1], gpus[4], gpus[6]] as never).free;
    machineServer(data);
    mountAt("/machines/1");
    await heading();
    expect(verdict().getAttribute("data-tone")).toBe("good");
    expect(within(verdict()).getByText("Healthy")).toBeTruthy();
    expect(screen.getByTestId("ov-verdict-text").textContent).toBe(`3 usable GPUs with ${bytes(free)} free.`);
    cleanup();

    // Offline: how long, and the last heartbeat's time of day (server time 10:00, last heartbeat 3 h before).
    const at = "2026-11-09T07:00:00Z";
    machineServer(machines({ status: "offline", last_heartbeat_at: at } as unknown as Partial<M>));
    mountAt("/machines/1");
    await heading();
    expect(verdict().getAttribute("data-tone")).toBe("bad");
    expect(within(verdict()).getByText("Needs attention")).toBeTruthy();
    expect(screen.getByTestId("ov-verdict-text").textContent).toBe(`Offline for 3 h, last heartbeat ${new Date(at).toLocaleTimeString("en", { hour: "2-digit", minute: "2-digit" })}.`);
    cleanup();

    machineServer(machines({ agent_behind: { older: true, old_protocol: false, missing: [], agent: "0.1.0", server: "1.8.1" } } as unknown as Partial<M>));
    mountAt("/machines/1");
    await heading();
    expect(verdict().getAttribute("data-tone")).toBe("warn");
    expect(screen.getByTestId("ov-verdict-text").textContent).toBe("Agent 0.1.0 is behind the server (1.8.1).");
    cleanup();

    machineServer(machines({ status: "revoked", revoked_at: "2026-11-07T10:00:00Z" } as unknown as Partial<M>));
    mountAt("/machines/1");
    await heading();
    expect(verdict().getAttribute("data-tone")).toBe("bad");
    expect(within(verdict()).getByText("Revoked")).toBeTruthy();
    expect(screen.getByTestId("ov-verdict-text").textContent).toBe("Revoked 2 d ago: its agent can no longer connect.");
    expect(tabNames()).not.toContain("Model cache");
  });

  it("FY-WEB-1685 a machine's cards: a status chip for each from its data, and the verdict's reasons group them", async () => {
    machineServer(machines());
    mountAt("/machines/1");
    await heading();
    await waitFor(() => expect(chipOf("cache")).toBe("good"));
    expect([chipOf("gpu"), chipOf("running"), chipOf("agent")]).toEqual(["good", "neutral", "good"]);
    expect(within(document.querySelector<HTMLElement>('[data-card="running"]')!).getByText("Nothing runs here yet: Deploy here puts a model on it.")).toBeTruthy();
    expect(document.querySelector(".dp-verdict-reasons")?.textContent).toBe("Neutral RunningGood GPU use, Model cache, Agent");
    expect(document.querySelectorAll(".dp-minibar")).toHaveLength(8);
    cleanup();

    // Offline with an agent behind and a disk 95 % full: GPU neutral (an old reading), agent and cache bad.
    const full = { ...cacheOf(2), free_bytes: 5 * GIB, total_bytes: 100 * GIB } as MachineCache;
    machineServer(machines({ status: "offline", agent_behind: { older: true, old_protocol: false, missing: [], agent: "0.1.0", server: "1.8.1" } } as unknown as Partial<M>), { cache: full });
    mountAt("/machines/1");
    await heading();
    await waitFor(() => expect(chipOf("cache")).toBe("bad"));
    expect([chipOf("gpu"), chipOf("running"), chipOf("agent")]).toEqual(["neutral", "neutral", "bad"]);
    expect(within(document.querySelector<HTMLElement>('[data-card="cache"]')!).getByText("The disk is nearly full: remove models no longer used.")).toBeTruthy();
    cleanup();

    // GPUs nearly full (less than a tenth free): neutral; memory errors on a card: bad.
    const tight = machines();
    for (const a of (tight.machines[0] as M & { accelerators: { vendor: string; vram_total: number; vram_free: number }[] }).accelerators) {
      if (a.vendor !== "cpu") a.vram_free = Math.round(a.vram_total * 0.05);
    }
    machineServer(tight);
    mountAt("/machines/1");
    await heading();
    expect(chipOf("gpu")).toBe("neutral");
    expect(within(document.querySelector<HTMLElement>('[data-card="gpu"]')!).getByText("Nearly full: a new model may not fit.")).toBeTruthy();
    cleanup();
    const ecc = machines();
    const third = (ecc.machines[0] as M & { accelerators: { detail: Record<string, unknown> }[] }).accelerators[3];
    third.detail = { ...third.detail, health: { ecc_uncorrected: 2 } };
    machineServer(ecc);
    mountAt("/machines/1");
    await heading();
    expect(chipOf("gpu")).toBe("bad");
    expect(verdict().getAttribute("data-tone")).toBe("warn");
    expect(screen.getByTestId("ov-verdict-text").textContent).toBe("GPU #3 reports memory errors.");
  });

  it("FY-WEB-1686 each card links to its tab; the agent card of an agent behind links to its update", async () => {
    machineServer(machines());
    mountAt("/machines/1");
    await heading();
    const links = [...document.querySelectorAll<HTMLAnchorElement>(".dp-ovcard-link")];
    expect(links.map((a) => [a.dataset.tabLink, a.getAttribute("href")])).toEqual([
      ["memory", "/machines/1?tab=memory"], ["running", "/machines/1?tab=running"], ["cache", "/machines/1?tab=cache"], ["details", "/machines/1?tab=details"]]);
    expect(links[0].getAttribute("aria-label")).toBe("Open the Memory tab");
    fireEvent.click(links[2]);
    await waitFor(() => expect(selected()).toEqual(["Model cache"]));
    cleanup();
    machineServer(machines({ agent_behind: { older: true, old_protocol: false, missing: [], agent: "0.1.0", server: "1.8.1" } } as unknown as Partial<M>));
    mountAt("/machines/1");
    await heading();
    const agent = document.querySelector<HTMLAnchorElement>('[data-card="agent"] .dp-ovcard-link')!;
    expect(agent.getAttribute("href")).toBe("/machines/1#update");
    fireEvent.click(agent);
    await waitFor(() => expect(selected()).toEqual(["Settings"]));
  });

  it("FY-WEB-1687 a deployment's page: its tabs, ?tab= and deep links #routing, #cloud-fallback, #try, #set-sleep", async () => {
    depServer(dep());
    mountAt("/serving/3");
    await screen.findByRole("heading", { level: 1, name: "chat" });
    expect(tabNames()).toEqual(["Overview", "Replicas", "Memory", "Routing", "Output", "Events", "Settings"]);
    expect(selected()).toEqual(["Overview"]);
    fireEvent.click(screen.getByRole("tab", { name: "Events" }));
    expect(where()).toBe("/serving/3?tab=events");
    expect(shownPanels()).toEqual(["events"]);
    cleanup();
    for (const [hash, tab] of [["routing", "Routing"], ["cloud-fallback", "Routing"], ["try", "Replicas"], ["set-sleep", "Settings"], ["gateway", "Routing"]]) {
      depServer(dep());
      mountAt(`/serving/3#${hash}`);
      await screen.findByRole("heading", { level: 1, name: "chat" });
      expect(selected(), hash).toEqual([tab]);
      cleanup();
    }
    // The gateway panel's "Add one" link opens Routing and fallback on the same tab.
    depServer(dep());
    mountAt("/serving/3?tab=routing");
    await screen.findByRole("heading", { level: 1, name: "chat" });
    fireEvent.click(screen.getByRole("link", { name: "Add one" }));
    await waitFor(() => expect((document.getElementById("set-routing") as HTMLDetailsElement).open).toBe(true));
    expect(selected()).toEqual(["Routing"]);
    cleanup();
    // Someone who is not an operator has no Output tab.
    depServer(dep(), { canManage: false });
    mountAt("/serving/3");
    await screen.findByRole("heading", { level: 1, name: "chat" });
    expect(tabNames()).not.toContain("Output");
  });

  it("FY-WEB-1688 a deployment's verdict: serving, idle, stopped by someone, asleep, starting, not reachable, failing", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
    const say = async (d: Deployment, events = EVENTS) => {
      depServer(d, { events });
      mountAt("/serving/3");
      await screen.findByRole("heading", { level: 1, name: "chat" });
      const out = [verdict().getAttribute("data-tone"), verdict().querySelector(".dp-verdict-label")?.textContent, screen.getByTestId("ov-verdict-text").textContent];
      cleanup();
      return out;
    };
    expect(await say(dep())).toEqual(["good", "Serving", "Serving: 1 of 1 ready, p95 680 ms."]);
    expect(await say(dep({ usage: { days: 7, total: { requests: 0, errors: 0, tokens: 0, latency_p50_ms: null, latency_p95_ms: null } as never, by_day: [] } })))
      .toEqual(["good", "Serving", "Serving: 1 of 1 ready, no requests in 7 days."]);
    const stopEvents = [{ at: ago(3 * 3600), kind: "stopped", message: "Stopped by tony." }, { at: ago(5 * 3600), kind: "started", message: "Started by owner." }];
    expect(await say(stopped(), stopEvents)).toEqual(["off", "Stopped", "Stopped by tony 3 h ago."]);
    expect(await say(stopped(), [])).toEqual(["off", "Stopped", "Stopped: no replica runs."]);
    expect(await say(asleep())).toEqual(["off", "Asleep", "Asleep since 5 min ago: the next request wakes it."]);
    expect(await say(starting())).toEqual(["warn", "Starting", "Starting: 0 of 1 ready."]);
    // Healthy on its machine but not used by the gateway: says why, as the Replicas tab does.
    const far = dep({ readiness: { healthy: 1, ready: 0, unused: [{ replica: 0, machine: "far-box", reason: "unreachable" }] } });
    expect(await say(far)).toEqual(["bad", "Not reachable", "1 of 1 healthy, 0 ready: the server cannot reach it (Setup health)"]);
    const oom = dep({ workload: workload([rep({ state: "failed", reason: "CUDA out of memory" })], { status: "failed", ready: 0 }) }, [rep({ state: "failed", reason: "CUDA out of memory" })]);
    expect(await say(oom)).toEqual(["bad", "Failing", "Failing: replica #0 (failed): CUDA out of memory"]);
    vi.useRealTimers();
  });

  it("FY-WEB-1689 a deployment's cards: traffic, latency, replicas and memory chips from the data", async () => {
    const chips = async (d: Deployment) => {
      depServer(d);
      mountAt("/serving/3");
      await screen.findByRole("heading", { level: 1, name: "chat" });
      const out = ["traffic", "latency", "replicas", "memory"].map(chipOf);
      return out;
    };
    expect(await chips(dep())).toEqual(["good", "good", "good", "neutral"]);
    expect(within(document.querySelector<HTMLElement>('[data-card="traffic"]')!).getByText("1,234 requests in 7 days, 5 failed (0.4%).")).toBeTruthy();
    expect(within(document.querySelector<HTMLElement>('[data-card="latency"]')!).getByText("Half the requests finish within 267 ms, 95% within 680 ms.")).toBeTruthy();
    expect(within(document.querySelector<HTMLElement>('[data-card="replicas"]')!).getByText("1 of 1 ready, on a100-box.")).toBeTruthy();
    cleanup();
    const usage = (errors: number, p95: number) => ({ days: 7, total: { requests: 1234, errors, tokens: 1, latency_p50_ms: 200, latency_p95_ms: p95 } as never, by_day: [],
      gpu: { month: "2026-11", gpu_ms: 0, ram_mib_ms: 0, busy_share: 0 } as never });
    // 8 % failing: traffic bad; p95 15 s: latency bad; 4 s: neutral.
    expect((await chips(dep({ usage: usage(100, 15000) }))).slice(0, 2)).toEqual(["bad", "bad"]);
    cleanup();
    expect((await chips(dep({ usage: usage(20, 4000) }))).slice(0, 2)).toEqual(["neutral", "neutral"]);
    cleanup();
    // Stopped: replicas neutral; failed: bad.
    expect((await chips(stopped()))[2]).toBe("neutral");
    cleanup();
    expect((await chips(failed()))[2]).toBe("bad");
    cleanup();
    // Measured: within the estimate good, more than 10 % over bad.
    const measured = (used: number) => [rep({ gpu_memory: { measured: true, used, peak: null, at: ago(60), gpus: [] } })];
    expect((await chips(dep({}, measured(14 * GIB))))[3]).toBe("good");
    cleanup();
    expect((await chips(dep({}, measured(20 * GIB))))[3]).toBe("bad");
    expect(within(document.querySelector<HTMLElement>('[data-card="memory"]')!).getByText("More than estimated: another model on the same card may not fit.")).toBeTruthy();
  });

  it("FY-WEB-1690 the traffic card draws requests per day when there are two days or more; the cards link to their tabs", async () => {
    const day = (id: string, requests: number) => ({ id, name: id, requests, errors: 0 }) as never;
    depServer(dep({ usage: { days: 7, total: { requests: 30, errors: 0, tokens: 1, latency_p50_ms: 100, latency_p95_ms: 300 } as never,
      by_day: [day("2026-11-21", 20), day("2026-11-20", 10)] } }));
    mountAt("/serving/3");
    await screen.findByRole("heading", { level: 1, name: "chat" });
    const spark = screen.getByRole("img", { name: "Requests per day, last 7 days" });
    // Oldest first: 10 then 20 (the higher point is the second).
    const pts = spark.querySelector("polyline")!.getAttribute("points")!.split(" ").map((p) => Number(p.split(",")[1]));
    expect(pts[0]).toBeGreaterThan(pts[1]);
    const links = [...document.querySelectorAll<HTMLAnchorElement>(".dp-ovcard-link")];
    expect(links.map((a) => a.getAttribute("href"))).toEqual(["/serving/3?tab=routing", "/serving/3?tab=routing", "/serving/3?tab=replicas", "/serving/3?tab=memory"]);
    fireEvent.click(links[2]);
    await waitFor(() => expect(selected()).toEqual(["Replicas"]));
    cleanup();
    depServer(dep());
    mountAt("/serving/3");
    await screen.findByRole("heading", { level: 1, name: "chat" });
    expect(screen.queryByRole("img", { name: /Requests per day/ })).toBeNull();
  });

  it("FY-WEB-1691 zh-TW: the tabs and the verdicts in Taiwan wording", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
    machineServer(machines());
    mountAt("/machines/1", "zh-TW");
    await heading();
    await waitFor(() => expect(tabNames()).toEqual(["重點", "記憶體", "執行中", "模型快取", "設定", "詳細資料"]));
    expect(verdict().querySelector(".dp-verdict-label")?.textContent).toBe("狀況良好");
    expect(screen.getByTestId("ov-verdict-text").textContent).toMatch(/^8 張 GPU 可用，還有 .+ 空著。$/);
    expect(within(verdict()).getByText("綜合來看")).toBeTruthy();
    cleanup();
    depServer(stopped(), { events: [{ at: ago(3 * 3600), kind: "stopped", message: "Stopped by tony." }] });
    mountAt("/serving/3", "zh-TW");
    await screen.findByRole("heading", { level: 1, name: "chat" });
    expect(tabNames()).toEqual(["重點", "副本", "記憶體", "路由", "輸出", "事件", "設定"]);
    expect(verdict().querySelector(".dp-verdict-label")?.textContent).toBe("已停止");
    expect(screen.getByTestId("ov-verdict-text").textContent).toBe("tony 在 3 小時前停止了它。");
    vi.useRealTimers();
  });
});
