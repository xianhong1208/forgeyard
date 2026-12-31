// @vitest-environment jsdom
// The Models catalog and Engines as cards, and a model's and an engine's page as a header card with tabs and an
// Overview (preview, Tony 2026-12-30: "like the Machines pages"). FY-WEB-1720 to 1731.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import {
  cachedOn, catalogType, engineFilterParam, engineMatches, engineVerdict, hasNewer, modelState, modelVerdict, typeCounts, typeParam,
} from "../lib/catalog";
import { openMore } from "../test/detail";
import fixture from "../test/machines.json";
import type {
  CatalogModel, CatalogResponse, EnginePage, EngineUpdatesResult, MachineCache, MachineVerdict, ModelPage, Recipe, Task,
} from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const USER = { ...OWNER, id: 3, username: "ursula", role: "user", is_owner: false };
type Reply = { status: number; body?: unknown };
const GIB = 1024 ** 3;

const variant = (name: string, vendor: "nvidia" | "amd" | "cpu", image: string | null) => ({
  name, vendor, runtime: image ? "container" as const : "process" as const, image, arch: null, compute_capability: null, driver: null,
  engine: image ? null : "https://example.org/llama-bin.zip",
});
const recipe = (name: string, tasks: Task[], vendors: ("nvidia" | "amd" | "cpu")[], over: Partial<Recipe> = {}): Recipe => ({
  name, title: name, description: `The ${name} engine.`, engine: name, version: "1.0.0", tasks, formats: ["gguf"], api: { chat: "openai-chat" },
  share: "exclusive", builtin: true, estimate: "gguf", devices: ["gpu"], params: {},
  variants: vendors.map((v) => variant(v, v, v === "cpu" ? null : `example.org/${name}:1.0.0-${v}@sha256:${"a".repeat(64)}`)), ...over,
} as Recipe);
const LLAMA = recipe("llama-cpp", ["chat"], ["nvidia", "cpu"]);
const VLLM = recipe("vllm", ["chat"], ["nvidia", "amd"]);
const WHISPER = recipe("faster-whisper", ["asr"], ["nvidia", "cpu"]);
const MINE = recipe("vllm-mine", ["chat"], ["amd"], { builtin: false });
const RECIPES = [LLAMA, VLLM, WHISPER, MINE];

const model = (id: number, name: string, task: Task, over: Partial<CatalogModel> = {}): CatalogModel => ({
  id, name, title: null, source: `hf://acme/${name}`, kind: "hf", ref: "main", revision: "abc", file: null, format: "gguf", task, task_label: task,
  size_bytes: 2 * GIB, engine_args: {}, recipes: ["llama-cpp"], deployments: 0, created_by: "owner", created_at: "2026-11-10T00:00:00",
  summary: { params: 1_700_000_000, max_context: 32768 }, gguf_files: [], license: "apache-2.0", modalities: [], ...over,
} as CatalogModel);
const QWEN = model(7, "qwen3-1.7b", "chat", { deployments: 2 });
const SMALL = model(8, "qwen3-0.6b", "chat");
const BGE = model(9, "bge-m3", "embed", { recipes: ["vllm"] });
const RERANK = model(10, "bge-reranker", "rerank", { recipes: ["vllm"] });
const ASR = model(11, "whisper-small", "asr", { recipes: ["faster-whisper"] });
const LOCAL = model(12, "my-local", "tts", { kind: "local", source: "local:///models/my-local", recipes: [] });
const ADAPTER = model(13, "alice", "adapter", { recipes: [], base: { id: 8, name: "qwen3-0.6b" } });
const MODELS = [QWEN, SMALL, BGE, RERANK, ASR, LOCAL, ADAPTER];

const cache = (machine_id: number, ids: number[]): MachineCache => ({
  machine_id, connected: true, reported: true, sizes: true, ok: true, reason: null, free_bytes: 50 * GIB, total_bytes: 100 * GIB, used_bytes: 5 * GIB,
  partial_bytes: 0, partial_files: 0, truncated: false, remove_note: null, engines: [],
  models: ids.map((id) => ({ key: `hf/${id}`, kind: "hf", bytes: GIB, catalog: [{ id, name: String(id) }], used_by: [] })),
} as unknown as MachineCache);

const RESULT: EngineUpdatesResult = {
  checked_at: new Date(Date.now() - 5 * 60_000).toISOString(), checked_by: "owner", seconds: 3, github_requests: 1,
  engines: {
    vllm: { recipe: "vllm", title: "vLLM", engine: "vllm", version: "1.0.0", kind: "release", status: "newer", newest: "1.1.0", errors: [],
      candidates: [{ version: "1.1.0", kind: "release", variants: [] }] },
    "llama-cpp": { recipe: "llama-cpp", title: "llama.cpp", engine: "llama.cpp", version: "1.0.0", kind: "release", status: "up_to_date", newest: "1.0.0", errors: [], candidates: [] },
  },
} as unknown as EngineUpdatesResult;

function server(route: (url: string, init?: RequestInit) => Reply | undefined = () => undefined, user: Record<string, unknown> = OWNER) {
  const admin = user.role === "admin";
  const catalog: CatalogResponse = { models: MODELS, recipes: RECIPES, can_manage: admin, can_deploy: admin };
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state" ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : route(url, init) ?? (url === "/api/models" ? { status: 200, body: catalog }
        : url === "/api/machines" ? { status: 200, body: fixture }
          : url === "/api/machines/1/cache" ? { status: 200, body: cache(1, [7, 9]) }
            : url === "/api/machines/2/cache" ? { status: 200, body: cache(2, [9]) }
              : url === "/api/engine-updates" ? { status: 200, body: { result: RESULT, can_check: admin } }
                : url === "/api/deployments" ? { status: 200, body: { deployments: [], server_time: "", can_manage: admin } }
                  : url.startsWith("/api/downloads") ? { status: 200, body: { downloads: [], can_download: admin } }
                    : { status: 404, body: {} });
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname + l.search + l.hash}</div>;
}
const where = () => screen.getByTestId("where").textContent;
function mount(path: string, lang: "en" | "zh-TW" = "en") {
  localStorage.setItem(LANG_KEY, lang);
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /><Where /></AuthProvider></MemoryRouter>);
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const chips = () => within(screen.getByRole("group", { name: /Model types|Filter engines/ })).getAllByRole("button");
const chipText = () => chips().map((b) => b.textContent?.replace(/\s+/g, " ").trim());
const pressed = () => chips().filter((b) => b.getAttribute("aria-pressed") === "true").map((b) => b.textContent?.replace(/\s+/g, " ").trim());
const cards = () => screen.getAllByRole("article").map((a) => a.getAttribute("aria-label"));

// ---------------------------------------------------------------- the helpers

describe("the catalog and engine helpers", () => {
  it("FY-WEB-1720 a model's type, the counts per type in a fixed order, the type in the address, where it is in cache and its state", () => {
    expect(MODELS.map(catalogType)).toEqual(["chat", "chat", "embed", "embed", "speech", "speech", "adapter"]);
    expect(["detect", "segment", "depth", "image-classify", "classify", "image", "video", "tts"].map((task) => catalogType({ task: task as Task })))
      .toEqual(["vision", "vision", "vision", "vision", "classify", "image", "video", "speech"]);
    expect(typeCounts(MODELS)).toEqual([{ type: "chat", count: 2 }, { type: "embed", count: 2 }, { type: "speech", count: 2 }, { type: "adapter", count: 1 }]);
    expect([typeParam("speech"), typeParam("nope"), typeParam(null)]).toEqual(["speech", null, null]);
    const caches = { 1: cache(1, [7, 9]), 2: cache(2, [9]), 3: null, 4: { ...cache(4, [7]), ok: false }, 5: { ...cache(5, [7]), reported: false } };
    expect(cachedOn(caches, 9)).toEqual([1, 2]);
    // An unusable cache or one not reported holds nothing; a part of a model (one GGUF file) counts.
    expect(cachedOn(caches, 7)).toEqual([1]);
    const parts = { 6: { ...cache(6, []), models: [{ key: "hf/x", kind: "hf", bytes: 1, catalog: [], used_by: [], parts: [{ key: "p", file: "a.gguf", bytes: 1, catalog: [{ id: 8, name: "x" }], used_by: [] }] }] } } as unknown as Record<number, MachineCache>;
    expect(cachedOn(parts, 8)).toEqual([6]);
    expect([modelState(QWEN, 0), modelState(QWEN, 1), modelState(SMALL, 1), modelState(LOCAL, 0), modelState({ ...LOCAL, deployments: 0 }, 2), modelState(SMALL, 0)])
      .toEqual(["deployed", "deployed", "cached", "local", "cached", "none"]);
  });

  it("FY-WEB-1721 the verdicts of a model's and an engine's Overview, and the Engines filters", () => {
    const v = (x: Partial<Parameters<typeof modelVerdict>[0]>) => modelVerdict({ adapter: false, engines: 1, fits: 1, cached: 1, local: false, ...x });
    expect([v({}), v({ cached: 0 }), v({ cached: 0, local: true }), v({ fits: 0 }), v({ fits: 0, wouldFit: 2 }), v({ engines: 0, fits: 0 }), v({ adapter: true, engines: 0 })])
      .toEqual(["ready", "notDownloaded", "ready", "noFit", "offline", "noEngine", "adapter"]);
    const e = (x: Partial<Parameters<typeof engineVerdict>[0]>) => engineVerdict({ newer: false, runnable: 2, present: 1, ...x });
    expect([e({}), e({ present: 0 }), e({ runnable: 0, present: 0 }), e({ newer: true, runnable: 0 })]).toEqual(["ready", "notThere", "noHardware", "newer"]);
    expect([engineFilterParam("amd"), engineFilterParam("newer"), engineFilterParam("gpu"), engineFilterParam(null)]).toEqual(["amd", "newer", null, null]);
    expect(RECIPES.filter((r) => engineMatches(r, "cpu", RESULT)).map((r) => r.name)).toEqual(["llama-cpp", "faster-whisper"]);
    expect(RECIPES.filter((r) => engineMatches(r, "newer", RESULT)).map((r) => r.name)).toEqual(["vllm"]);
    expect(RECIPES.filter((r) => engineMatches(r, null, RESULT))).toHaveLength(4);
    // A custom engine never has a newer version, whatever a result says.
    expect(hasNewer(MINE, { ...RESULT, engines: { ...RESULT.engines, "vllm-mine": RESULT.engines.vllm } })).toBe(false);
  });
});

// ---------------------------------------------------------------- Models → Catalog

describe("Models → Catalog as cards", () => {
  it("FY-WEB-1722 the type chips count the models, All first; a click filters and keeps the type in the address; a deep link and an unknown type", async () => {
    server();
    mount("/models");
    await screen.findByRole("article", { name: "Model qwen3-1.7b" });
    expect(chipText()).toEqual(["All 7", "Chat 2", "Embeddings & rerank 2", "Speech 2", "LoRA adapters 1"]);
    expect(pressed()).toEqual(["All 7"]);
    expect(cards()).toHaveLength(7);
    fireEvent.click(screen.getByRole("button", { name: /Embeddings & rerank/ }));
    expect(where()).toBe("/models?type=embed");
    expect(pressed()).toEqual(["Embeddings & rerank 2"]);
    expect(cards()).toEqual(["Model bge-m3", "Model bge-reranker"]);
    fireEvent.click(screen.getByRole("button", { name: /^All/ }));
    expect(where()).toBe("/models");
    expect(cards()).toHaveLength(7);
    cleanup();
    server();
    mount("/models?type=speech");
    await screen.findByRole("article", { name: "Model whisper-small" });
    expect(cards()).toEqual(["Model whisper-small", "Model my-local"]);
    expect(pressed()).toEqual(["Speech 2"]);
    cleanup();
    server();
    mount("/models?type=video");
    // No video model: the chip is not offered and the page says so, with All to go back.
    expect(await screen.findByText("No model of this type (Video) in the catalog.")).toBeTruthy();
    expect(screen.queryAllByRole("article")).toHaveLength(0);
    expect(pressed()).toEqual([]);
    cleanup();
    server();
    mount("/models?type=nope");
    await screen.findByRole("article", { name: "Model qwen3-1.7b" });
    expect(pressed()).toEqual(["All 7"]);
  });

  it("FY-WEB-1723 a card says the state (deployed, in cache on N machines, local, not downloaded), one dot per machine, one line of facts and its engines", async () => {
    server();
    mount("/models");
    const card = async (name: string) => screen.findByRole("article", { name: `Model ${name}` });
    const state = (el: HTMLElement) => within(el).getByTestId("model-state").textContent;
    const dots = (el: HTMLElement) => [...el.querySelectorAll("[data-testid=cache-dots] .dp-dot")].map((d) => d.getAttribute("data-cached"));
    const qwen = await card("qwen3-1.7b");
    expect(state(qwen)).toBe("Deployed · 2");
    await waitFor(() => expect(dots(qwen)).toEqual(["true", "false"]));
    // Deployed wins over in cache.
    expect(state(qwen)).toBe("Deployed · 2");
    expect(within(qwen).getByTestId("cache-dots").getAttribute("aria-label")).toBe("In cache on: a100-box. Not on: strix.");
    expect(within(qwen).getByText(/^gguf/).closest("p")!.textContent).toBe("gguf · 2 GiB · 1.70 B params · apache-2.0");
    expect(within(qwen).getByRole("link", { name: "llama-cpp" }).getAttribute("href")).toBe("/models/engines/llama-cpp");
    expect(within(qwen).getByRole("link", { name: "qwen3-1.7b" }).getAttribute("href")).toBe("/models/qwen3-1.7b");
    expect(within(qwen).getByRole("link", { name: "Deploy" }).getAttribute("href")).toBe("/serving/deploy?model=qwen3-1.7b");
    const bge = await card("bge-m3");
    await waitFor(() => expect(state(bge)).toBe("In cache on 2 machines"));
    expect(dots(bge)).toEqual(["true", "true"]);
    expect(state(await card("qwen3-0.6b"))).toBe("Not downloaded");
    expect(dots(await card("qwen3-0.6b"))).toEqual(["false", "false"]);
    const local = await card("my-local");
    expect(state(local)).toBe("Local folder");
    expect(within(local).getByText("No engine runs it")).toBeTruthy();
    expect(within(local).queryByRole("link", { name: "Deploy" })).toBeNull();
    // A LoRA adapter shows its base model, linked.
    const alice = await card("alice");
    expect(within(alice).getByText(/^Adapter of/).textContent).toBe("Adapter of qwen3-0.6b");
    expect(within(alice).getByRole("link", { name: "qwen3-0.6b" }).getAttribute("href")).toBe("/models/qwen3-0.6b");
    // The type mark names the type.
    expect(within(alice).getByRole("img", { name: "LoRA adapters" })).toBeTruthy();
    expect(within(bge).getByRole("img", { name: "Embeddings & rerank" })).toBeTruthy();
  });
});

// ---------------------------------------------------------------- Models → Engines

describe("Models → Engines as cards", () => {
  it("FY-WEB-1724 the chips count the engines, those with a newer version and each kind of hardware, and filter in the address", async () => {
    server();
    mount("/models?tab=engines");
    await screen.findByRole("article", { name: "Engine vllm" });
    await waitFor(() => expect(chipText()).toEqual(["4 engines", "1 with a newer version", "NVIDIA 3", "AMD 2", "CPU 2"]));
    expect(pressed()).toEqual(["4 engines"]);
    fireEvent.click(screen.getByRole("button", { name: /with a newer version/ }));
    expect(where()).toBe("/models?tab=engines&filter=newer");
    expect(cards()).toEqual(["Engine vllm"]);
    fireEvent.click(screen.getByRole("button", { name: /^CPU/ }));
    expect(where()).toBe("/models?tab=engines&filter=cpu");
    expect(cards()).toEqual(["Engine llama-cpp", "Engine faster-whisper"]);
    // The groups follow the filter: Speech holds faster-whisper only.
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.firstChild?.textContent?.trim())).toEqual(["Chat and text", "Speech"]);
    fireEvent.click(screen.getByRole("button", { name: /engines$/ }));
    expect(where()).toBe("/models?tab=engines");
    expect(cards()).toHaveLength(4);
    cleanup();
    server();
    mount("/models?tab=engines&filter=amd");
    await screen.findByRole("article", { name: "Engine vllm" });
    expect(cards()).toEqual(["Engine vllm", "Engine vllm-mine"]);
    // A card: version, Built-in or Custom, the update state with Review on a newer version.
    const vllm = screen.getByRole("article", { name: "Engine vllm" });
    expect(within(vllm).getByText("1.0.0")).toBeTruthy();
    await waitFor(() => expect(within(vllm).getByRole("link", { name: "1.1.0 available" })).toBeTruthy());
    expect(within(vllm).getByRole("link", { name: "Review the newer versions of vllm" }).getAttribute("href")).toBe("/models/engines/vllm#updates");
    const mine = screen.getByRole("article", { name: "Engine vllm-mine" });
    expect(within(mine).getByText("Custom")).toBeTruthy();
    expect(within(mine).getByRole("button", { name: "More actions for vllm-mine" })).toBeTruthy();
  });
});

// ---------------------------------------------------------------- a model's page

const verdict = (machine_id: number, name: string, fits: boolean, status = "online"): MachineVerdict =>
  ({ machine_id, name, status, fits, reason: fits ? "" : "not enough memory", short_by: null, cards: [] });
const EST = { method: "gguf", device: "gpu" as const, gpus: 1, per_gpu: 3 * GIB, ram: 0, amount: 1, parts: [], notes: [], kv_tokens: 4096 };
const pm = (machine_id: number, name: string, status: string, cached: boolean) => ({
  machine_id, name, status, connected: status === "online", download: null,
  cache: { reported: true, cached, bytes: cached ? 2 * GIB : null, files: cached ? 1 : null, used_by: [] },
  engines: { "llama-cpp": { variant: "nvidia", runtime: "container", kind: "image", engine_name: "x", present: true, listed_at: null, note: null } },
});

function modelPage(over: Partial<ModelPage> = {}, fitsOn: boolean[] = [true, false], cachedOnMachines: boolean[] = [true, false]): ModelPage {
  return {
    model: SMALL, recipes: [LLAMA], can_manage: true, can_deploy: true,
    files: { recorded: true, downloaded_count: 1, downloaded_bytes: 2 * GIB, files: [{ path: "m.gguf", size: 2 * GIB, role: "model file", downloaded: true }] },
    machines: [pm(1, "a100-box", "online", cachedOnMachines[0]), pm(2, "strix", "online", cachedOnMachines[1])],
    fits: { "llama-cpp": { gpu: { estimate: EST, fits: fitsOn.some(Boolean), machines: [verdict(1, "a100-box", fitsOn[0]), verdict(2, "strix", fitsOn[1])] } } },
    deployments: [], ...over,
  } as ModelPage;
}

describe("a model's page", () => {
  it("FY-WEB-1725 the tabs are in the address: a click sets ?tab=, the first tab has none, a deep link and an old #section link open their tab", async () => {
    server((url) => url === "/api/models/qwen3-0.6b" ? { status: 200, body: modelPage() } : undefined);
    mount("/models/qwen3-0.6b");
    await screen.findByRole("heading", { level: 1, name: "qwen3-0.6b" });
    expect(screen.getAllByRole("tab").map((x) => x.textContent)).toEqual(["Overview", "Machines", "Deployments", "Engines", "Files", "Details"]);
    expect(screen.getByRole("tab", { name: "Overview" }).getAttribute("aria-selected")).toBe("true");
    fireEvent.click(screen.getByRole("tab", { name: "Files" }));
    expect(where()).toBe("/models/qwen3-0.6b?tab=files");
    expect(screen.getByRole("tabpanel").getAttribute("data-panel")).toBe("files");
    fireEvent.click(screen.getByRole("tab", { name: "Overview" }));
    expect(where()).toBe("/models/qwen3-0.6b");
    // The Overview's cards link to their tabs.
    const link = (card: string) => document.querySelector(`[data-card="${card}"] .dp-ovcard-link`)!.getAttribute("href");
    expect([link("fit"), link("cache"), link("deployments"), link("engines")]).toEqual(["/models/qwen3-0.6b?tab=machines", "/models/qwen3-0.6b?tab=machines", "/models/qwen3-0.6b?tab=deployments", "/models/qwen3-0.6b?tab=engines"]);
    cleanup();
    server((url) => url === "/api/models/qwen3-0.6b" ? { status: 200, body: modelPage() } : undefined);
    mount("/models/qwen3-0.6b?tab=details");
    await screen.findByRole("heading", { level: 1, name: "qwen3-0.6b" });
    expect(screen.getByRole("tabpanel").getAttribute("data-panel")).toBe("details");
    cleanup();
    server((url) => url === "/api/models/qwen3-0.6b" ? { status: 200, body: modelPage() } : undefined);
    mount("/models/qwen3-0.6b#machines");
    await screen.findByRole("heading", { level: 1, name: "qwen3-0.6b" });
    expect(screen.getByRole("tabpanel").getAttribute("data-panel")).toBe("machines");
  });

  it("FY-WEB-1726 the verdict per state: ready, not downloaded, machines offline, does not fit, no engine, an adapter", async () => {
    const cases: [Partial<ModelPage>, boolean[], boolean[], string, string, string][] = [
      [{}, [true, true], [true, false], "good", "Ready", "Ready to deploy: fits on 2 machines, in cache on 1."],
      [{}, [true, false], [false, false], "warn", "Not downloaded", "Not downloaded yet: it fits on 1 machine. Deploy downloads it there first, or use Download to… now."],
      [{}, [false, false], [true, false], "bad", "Does not fit", "Does not fit any machine now with llama-cpp. The Machines tab says why for each."],
      [{ model: { ...SMALL, recipes: [] }, recipes: [], fits: {} }, [false, false], [false, false], "bad", "No engine", "No engine on this server runs a gguf model for chat."],
      [{ model: ADAPTER, recipes: [], fits: {} }, [false, false], [false, false], "off", "Adapter", "A LoRA adapter: it is deployed with its base model, qwen3-0.6b."],
    ];
    for (const [over, fits, cached, tone, label, text] of cases) {
      const body = modelPage(over, fits, cached);
      server((url) => url === `/api/models/${body.model.name}` ? { status: 200, body } : undefined);
      mount(`/models/${body.model.name}`);
      const v = await screen.findByTestId("ov-verdict");
      expect([v.dataset.tone, v.querySelector(".dp-verdict-label")!.textContent, screen.getByTestId("ov-verdict-text").textContent]).toEqual([tone, label, text]);
      cleanup();
    }
    // An offline machine where it would fit does not count as a place to deploy now.
    const off = modelPage({}, [true, true], [true, true]);
    off.machines[1] = { ...off.machines[1], status: "offline" };
    server((url) => url === "/api/models/qwen3-0.6b" ? { status: 200, body: off } : undefined);
    mount("/models/qwen3-0.6b");
    expect((await screen.findByTestId("ov-verdict-text")).textContent).toBe("Ready to deploy: fits on 1 machine, in cache on 2.");
    cleanup();
    // Where it fits only on machines that are offline now, the verdict says so instead of "does not fit".
    const gone = modelPage({}, [true, true], [true, true]);
    gone.machines = gone.machines.map((x) => ({ ...x, status: "offline" }));
    server((url) => url === "/api/models/qwen3-0.6b" ? { status: 200, body: gone } : undefined);
    mount("/models/qwen3-0.6b");
    const v = await screen.findByTestId("ov-verdict");
    expect([v.dataset.tone, screen.getByTestId("ov-verdict-text").textContent])
      .toEqual(["warn", "It would fit on 2 machines, but they are offline now. Deploy once one is back."]);
  });

  it("FY-WEB-1727 the primary action per state and the big number: Deploy, Deploy with the base, none for a user; GPU memory per copy, else the size", async () => {
    server((url) => url === "/api/models/qwen3-0.6b" ? { status: 200, body: modelPage() } : undefined);
    mount("/models/qwen3-0.6b");
    await screen.findByRole("heading", { level: 1, name: "qwen3-0.6b" });
    const header = document.querySelector(".dp-card") as HTMLElement;
    expect(within(header).getByRole("link", { name: "Deploy" }).getAttribute("href")).toBe("/serving/deploy?model=qwen3-0.6b");
    expect(header.querySelector('[data-tile="need"]')!.textContent).toBe("GPU memory per copy3.00 GiBwith llama-cpp's defaults");
    expect(header.querySelector('[data-tile="cached"] .dp-tile-v')!.textContent).toBe("1");
    expect(within(await openMore()).getAllByRole("menuitem").map((x) => x.textContent)).toEqual(["Download to…", "Display name", "Remove"]);
    cleanup();
    server((url) => url === "/api/models/alice" ? { status: 200, body: modelPage({ model: ADAPTER, recipes: [], fits: {} }) } : undefined);
    mount("/models/alice");
    await screen.findByRole("heading", { level: 1, name: "alice" });
    const head2 = document.querySelector(".dp-card") as HTMLElement;
    expect(within(head2).getByRole("link", { name: "Deploy with qwen3-0.6b" }).getAttribute("href")).toBe("/serving/deploy?model=qwen3-0.6b&adapter=alice");
    // No estimate: the big number is the size.
    expect(head2.querySelector('[data-tile="size"]')!.textContent).toBe("Size2 GiBgguf");
    cleanup();
    server((url) => url === "/api/models/qwen3-0.6b" ? { status: 200, body: modelPage({ can_manage: false, can_deploy: false }) } : undefined, USER);
    mount("/models/qwen3-0.6b");
    await screen.findByRole("heading", { level: 1, name: "qwen3-0.6b" });
    expect(within(document.querySelector(".dp-card") as HTMLElement).queryByRole("link", { name: "Deploy" })).toBeNull();
    expect(screen.queryByRole("button", { name: "More actions" })).toBeNull();
  });
});

// ---------------------------------------------------------------- an engine's page

function enginePage(r: Recipe, over: Partial<EnginePage> = {}): EnginePage {
  return {
    recipe: { ...r, yaml: `name: ${r.name}\n` }, can_manage: true, can_download: true,
    machines: [
      { machine_id: 1, name: "a100-box", status: "online", connected: true, can_list: true, variant: "nvidia", runtime: "container", kind: "image",
        engine_name: "x", present: true, listed_at: new Date().toISOString(), note: null },
      { machine_id: 2, name: "strix", status: "offline", connected: false, can_list: false, variant: null, runtime: null, kind: null,
        engine_name: null, present: null, listed_at: null, note: "no variant for this machine's hardware" },
    ],
    deployments: [], models: [{ id: 8, name: "qwen3-0.6b", title: null }], ...over,
  } as EnginePage;
}

describe("an engine's page", () => {
  it("FY-WEB-1728 the tabs are in the address; the old section links (#updates, #trials, #machines, #params, #deployments) open the tab that holds them", async () => {
    server((url) => url.startsWith("/api/recipes/vllm") ? { status: 200, body: enginePage(VLLM) } : undefined);
    mount("/models/engines/vllm");
    await screen.findByRole("heading", { level: 1, name: "vllm" });
    expect(screen.getAllByRole("tab").map((x) => x.textContent)).toEqual(["Overview", "Variants", "Models it runs", "Updates", "Offline", "Details"]);
    fireEvent.click(screen.getByRole("tab", { name: "Offline" }));
    expect(where()).toBe("/models/engines/vllm?tab=offline");
    expect(within(screen.getByRole("tabpanel")).getByText("Machine without registry access: load the image")).toBeTruthy();
    cleanup();
    for (const [hash, tab] of [["#updates", "updates"], ["#trials", "updates"], ["#machines", "variants"], ["#params", "details"], ["#deployments", "models"]]) {
      server((url) => url.startsWith("/api/recipes/vllm") ? { status: 200, body: enginePage(VLLM) } : undefined);
      mount(`/models/engines/vllm${hash}`);
      await screen.findByRole("heading", { level: 1, name: "vllm" });
      expect(screen.getByRole("tabpanel").getAttribute("data-panel"), hash).toBe(tab);
      cleanup();
    }
    // A custom engine's Updates tab is its trials.
    server((url) => url.startsWith("/api/recipes/vllm-mine") ? { status: 200, body: enginePage(MINE) } : undefined);
    mount("/models/engines/vllm-mine");
    await screen.findByRole("heading", { level: 1, name: "vllm-mine" });
    expect(screen.getAllByRole("tab").map((x) => x.textContent)[3]).toBe("Trials");
  });

  it("FY-WEB-1729 the verdict and the primary action per state: Review update only when newer; ready, not fetched, no hardware", async () => {
    server((url) => url.startsWith("/api/recipes/vllm") ? { status: 200, body: enginePage(VLLM) } : undefined);
    mount("/models/engines/vllm");
    await screen.findByRole("heading", { level: 1, name: "vllm" });
    const review = await screen.findByRole("link", { name: "Review update" });
    expect(review.getAttribute("href")).toBe("/models/engines/vllm?tab=updates");
    expect(screen.getByTestId("dp-status").textContent).toBe("Newer version");
    expect(screen.getByTestId("ov-verdict").dataset.tone).toBe("warn");
    expect(screen.getByTestId("ov-verdict-text").textContent).toBe("Runs 1.0.0; the last check found 1.1.0. Review it on Updates before switching.");
    expect(document.querySelector('[data-tile="version"]')!.textContent).toBe("Version1.0.01.1.0 available");
    fireEvent.click(review);
    expect(where()).toBe("/models/engines/vllm?tab=updates");
    cleanup();
    const states: [Recipe, Partial<EnginePage>, string, string, string][] = [
      [LLAMA, {}, "Up to date", "good", "Its image or program is on 1 of 2 machines; it runs 1 catalog models."],
      [LLAMA, { machines: enginePage(LLAMA).machines.map((x) => ({ ...x, present: x.variant ? false : null })) }, "Up to date", "off",
        "1 machine can run it; its image or program is fetched when a model first deploys with it."],
      [MINE, { machines: enginePage(MINE).machines.map((x) => ({ ...x, variant: null, present: null })) }, "Custom", "bad",
        "None of your machines has the hardware one of its variants is for."],
    ];
    for (const [r, over, pill, tone, text] of states) {
      server((url) => url.startsWith(`/api/recipes/${r.name}`) ? { status: 200, body: enginePage(r, over) } : undefined);
      mount(`/models/engines/${r.name}`);
      await screen.findByRole("heading", { level: 1, name: r.name });
      await waitFor(() => expect(screen.getByTestId("dp-status").textContent).toBe(pill));
      expect(screen.getByTestId("ov-verdict").dataset.tone).toBe(tone);
      expect(screen.getByTestId("ov-verdict-text").textContent).toBe(text);
      expect(screen.queryByRole("link", { name: "Review update" })).toBeNull();
      cleanup();
    }
  });

  it("FY-WEB-1730 the header's figures and menu: what it serves, hardware, image, variants, last check; Try it out, Download to…, Copy or Edit and Delete", async () => {
    server((url) => url.startsWith("/api/recipes/llama-cpp") ? { status: 200, body: enginePage(LLAMA) } : undefined);
    mount("/models/engines/llama-cpp");
    await screen.findByRole("heading", { level: 1, name: "llama-cpp" });
    const fig = (k: string) => document.querySelector(`[data-tile="${k}"] .dp-tile-v`)!.textContent;
    expect([fig("serves"), fig("hardware"), fig("variants")]).toEqual(["Chat", "NVIDIA · CPU", "2"]);
    expect(fig("image")).toBe(`example.org/llama-cpp:1.0.0-nvidia@sha256:${"a".repeat(64)}+1`.replace(/@sha256:a+/, ""));
    await waitFor(() => expect(fig("checked")).toBe("5 min ago"));
    expect(within(await openMore()).getAllByRole("menuitem").map((x) => x.textContent)).toEqual(["Try it out", "Download to…", "Copy as a custom engine"]);
    cleanup();
    server((url) => url.startsWith("/api/recipes/vllm-mine") ? { status: 200, body: enginePage(MINE, { deployments: [{ id: 1, name: "d", model_id: 8 }] }) } : undefined);
    mount("/models/engines/vllm-mine");
    await screen.findByRole("heading", { level: 1, name: "vllm-mine" });
    expect(document.querySelector('[data-tile="checked"]')).toBeNull();
    const menu = await openMore();
    expect(within(menu).getAllByRole("menuitem").map((x) => x.textContent)).toEqual(["Try it out", "Download to…", "Edit", "DeleteIn use: delete its deployments first"]);
    // Delete is greyed out while deployments use it, saying why.
    expect(within(menu).getByRole("menuitem", { name: /Delete/ }).getAttribute("aria-disabled")).toBe("true");
    expect(menu.textContent).toContain("In use: delete its deployments first");
  });

  it("FY-WEB-1731 zh-TW: the catalog chips, a card's state and the model page's verdict read in Chinese", async () => {
    server();
    mount("/models", "zh-TW");
    await screen.findByRole("article", { name: "模型 qwen3-1.7b" });
    expect(within(screen.getByRole("group", { name: "模型類型" })).getAllByRole("button").map((b) => b.textContent?.replace(/\s+/g, " ").trim()))
      .toEqual(["全部 7", "對話 2", "嵌入與重排序 2", "語音 2", "LoRA adapter 模型 1"]);
    await waitFor(() => expect(within(screen.getByRole("article", { name: "模型 bge-m3" })).getByTestId("model-state").textContent).toBe("2 台機器有快取"));
    expect(within(screen.getByRole("article", { name: "模型 qwen3-0.6b" })).getByTestId("model-state").textContent).toBe("尚未下載");
    cleanup();
    server((url) => url === "/api/models/qwen3-0.6b" ? { status: 200, body: modelPage({}, [true, false], [false, false]) } : undefined);
    mount("/models/qwen3-0.6b", "zh-TW");
    expect((await screen.findByTestId("ov-verdict-text")).textContent).toBe("尚未下載：1 台機器放得下。部署時會先下載到那台機器，或現在用「下載到…」。");
    expect(screen.getAllByRole("tab").map((x) => x.textContent)).toEqual(["重點", "機器", "部署", "推論引擎", "檔案", "詳細資料"]);
  });
});
