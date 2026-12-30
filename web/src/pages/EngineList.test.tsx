// @vitest-environment jsdom
// #686: the Engines tab as a list grouped by model type, with the update state as its own column, a summary line
// above it, and (preview only) the same facts as compact cards behind ?layout=cards. FY-WEB-1560 to 1564.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import { engineGroup, groupEngines, newerCount } from "../lib/engines";
import type { CatalogResponse, EngineUpdate, EngineUpdatesResponse, EngineUpdatesResult, Recipe, Task } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
type Reply = { status: number; body?: unknown };

const recipe = (name: string, tasks: Task[], opts: Partial<Recipe> = {}): Recipe => ({
  name, title: name, description: `The ${name} engine, at length.`, engine: name.split("-")[0], version: "1.0.0", tasks, formats: ["safetensors"], api: {},
  share: "exclusive", builtin: true, estimate: "safetensors-kv", devices: ["gpu"], params: {},
  variants: [{ name: "cuda", vendor: "nvidia", runtime: "container", image: `example.org/${name}:1.0.0-cuda`, arch: null, compute_capability: null, driver: null, engine: null }],
  ...opts,
} as Recipe);

// The shape of the built-in set: an engine sits under its first task's group.
const RECIPES: Recipe[] = [
  recipe("faster-whisper", ["asr"]), recipe("llama-cpp", ["chat", "tts"]), recipe("sd-cpp", ["image"]),
  recipe("speaches-tts", ["tts"]), recipe("transformers", ["embed", "classify"]), recipe("vision", ["detect", "segment", "depth", "image-classify"]),
  recipe("vllm", ["chat"]), recipe("vllm-omni-video", ["video"]), recipe("vllm-pooling", ["embed", "rerank", "classify"]),
  recipe("vllm-mine", ["chat"], { builtin: false }),
];

const upd = (name: string, status: EngineUpdate["status"], versions: string[] = []): EngineUpdate => ({
  recipe: name, title: name, engine: name, version: "1.0.0", kind: status === "newer_build" ? "rolling" : "release", status, errors: [],
  newest: versions[0] ?? "1.0.0",
  candidates: versions.map((version) => ({ version, kind: status === "newer_build" ? "build" : "release", variants: [] })),
} as EngineUpdate);

const RESULT: EngineUpdatesResult = {
  checked_at: new Date(Date.now() - 3 * 60_000).toISOString(), checked_by: "owner", seconds: 20, github_requests: 3,
  engines: {
    vllm: upd("vllm", "newer", ["0.34.0", "0.33.0"]),
    "sd-cpp": upd("sd-cpp", "newer_build", ["master-1117"]),
    "llama-cpp": upd("llama-cpp", "up_to_date"),
    "speaches-tts": { ...upd("speaches-tts", "could_not_check"), errors: [{ where: "ghcr.io/speaches-ai/speaches", text: "timed out" }] },
    vision: { ...upd("vision", "not_checked"), why: { code: "own_image", text: "Forgeyard's own image." } },
    // A custom engine is never counted, even when a result carries its name.
    "vllm-mine": upd("vllm-mine", "newer", ["9.9.9"]),
  },
};

function server(updates: EngineUpdatesResponse, recipes: Recipe[] = RECIPES, onCheck?: () => Reply) {
  const catalog: CatalogResponse = { models: [], recipes, can_manage: true, can_deploy: true,
    sources: { url_hosts: [], local_dirs: [], hf_endpoint: "https://huggingface.co", allow_private_hosts: false } };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const r: Reply = url === "/api/auth/state" ? { status: 200, body: { needs_setup: false, registration: "off", user: OWNER } }
      : url === "/api/models" ? { status: 200, body: catalog }
        : url === "/api/engine-updates" ? { status: 200, body: updates }
          : url === "/api/engine-updates/check" && init?.method === "POST" && onCheck ? onCheck()
            : { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  }));
}

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

const panel = () => screen.getByRole("region", { name: "Engines" });
const groupNames = () => within(panel()).getAllByRole("heading", { level: 3 }).map((h) => h.firstChild?.textContent?.trim());
const namesIn = (group: string) => within(screen.getByRole("region", { name: new RegExp(`^${group}`) })).getAllByRole("article")
  .map((a) => a.getAttribute("aria-label"));
const summary = () => (panel().querySelector(".eu-last") as HTMLElement).textContent;

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

describe("Models → Engines as a grouped list (#686)", () => {
  it("FY-WEB-1560 engines are grouped by the kind of model they serve, each once under its first task's group, in a fixed order", async () => {
    server({ result: RESULT, can_check: true });
    mount("/models?tab=engines");
    await screen.findByRole("article", { name: "Engine vllm" });
    // No "Other": an empty group is left out.
    expect(groupNames()).toEqual(["Chat and text", "Embeddings, rerank and classification", "Speech", "Images and video", "Vision"]);
    expect(namesIn("Chat and text")).toEqual(["Engine llama-cpp", "Engine vllm", "Engine vllm-mine"]);
    expect(namesIn("Embeddings")).toEqual(["Engine transformers", "Engine vllm-pooling"]);
    expect(namesIn("Speech")).toEqual(["Engine faster-whisper", "Engine speaches-tts"]);
    expect(namesIn("Images and video")).toEqual(["Engine sd-cpp", "Engine vllm-omni-video"]);
    expect(namesIn("Vision")).toEqual(["Engine vision"]);
    expect(within(panel()).getAllByRole("article")).toHaveLength(RECIPES.length);
    // Each heading carries its count; a row says Built-in or Custom.
    expect(screen.getByRole("heading", { name: "Speech 2" })).toBeTruthy();
    expect(within(screen.getByRole("article", { name: "Engine vllm" })).getByText("Built-in")).toBeTruthy();
    expect(within(screen.getByRole("article", { name: "Engine vllm-mine" })).getByText("Custom")).toBeTruthy();
  });

  it("FY-WEB-1561 the update state is its own column; a newer version or build gets Review, which opens the engine's Newer versions", async () => {
    server({ result: RESULT, can_check: true });
    mount("/models?tab=engines");
    const row = async (name: string) => (await screen.findByRole("article", { name: `Engine ${name}` })).querySelector(".engine-update") as HTMLElement;
    const vllm = await row("vllm");
    expect((await within(vllm).findByRole("link", { name: "0.34.0 available" })).getAttribute("href")).toBe("/models/engines/vllm#updates");
    expect(within(vllm).getByRole("link", { name: "Review the newer versions of vllm" }).getAttribute("href")).toBe("/models/engines/vllm#updates");
    const sd = await row("sd-cpp");
    expect(within(sd).getByRole("link", { name: "Newer build" })).toBeTruthy();
    expect(within(sd).getByRole("link", { name: "Review the newer versions of sd-cpp" })).toBeTruthy();
    // Nothing to review: up to date, could not check, not checked (Forgeyard's own image), a custom engine.
    const llama = await row("llama-cpp");
    expect(within(llama).getByRole("link", { name: "Up to date" })).toBeTruthy();
    expect(within(llama).queryByText("Review")).toBeNull();
    expect(within(await row("speaches-tts")).getByRole("link", { name: "Could not check" })).toBeTruthy();
    expect(within(await row("speaches-tts")).queryByText("Review")).toBeNull();
    for (const name of ["vision", "vllm-mine"]) {
      const cell = await row(name);
      expect(cell.textContent).toBe("—");
    }
    expect(within(panel()).getAllByText("Review")).toHaveLength(2);
  });

  it("FY-WEB-1562 the summary line counts the engines and those with a newer version, and follows a new check", async () => {
    let next: EngineUpdatesResult = { ...RESULT, engines: { ...RESULT.engines, "sd-cpp": upd("sd-cpp", "up_to_date") } };
    server({ result: RESULT, can_check: true }, RECIPES, () => ({ status: 200, body: { result: next, can_check: true } }));
    mount("/models?tab=engines");
    await waitFor(() => expect(summary()).toBe("10 engines · 2 have a newer version · Last checked 3 min ago by owner"));
    fireEvent.click(within(panel()).getByRole("button", { name: "Check again" }));
    await waitFor(() => expect(summary()).toMatch(/^10 engines · 1 has a newer version · Last checked/));
    next = { ...next, engines: { ...next.engines, vllm: upd("vllm", "up_to_date") } };
    fireEvent.click(within(panel()).getByRole("button", { name: "Check again" }));
    await waitFor(() => expect(summary()).toMatch(/^10 engines · none has a newer version · Last checked/));
    cleanup();
    // Before the first check: the count of engines, and the button to check.
    server({ result: null, can_check: true }, RECIPES.slice(0, 1));
    mount("/models?tab=engines");
    await waitFor(() => expect(summary()).toBe("1 engine · Not checked for newer versions yet."));
    expect(within(panel()).getByRole("button", { name: "Check for newer versions" })).toBeTruthy();
    cleanup();
    localStorage.setItem(LANG_KEY, "zh-TW");
    server({ result: RESULT, can_check: true });
    mount("/models?tab=engines");
    await waitFor(() => expect(screen.getByRole("region", { name: "推論引擎" }).querySelector(".eu-last")?.textContent)
      .toMatch(/^10 個推論引擎 · 2 個有新版本 · 上次檢查/));
  });

  it("FY-WEB-1563 ?layout=cards shows the same engines and facts as compact cards; any other value keeps the list", async () => {
    server({ result: RESULT, can_check: true });
    const view = mount("/models?tab=engines");
    await screen.findByRole("article", { name: "Engine vllm" });
    expect(panel().dataset.layout).toBe("list");
    expect(panel().querySelector(".engine-cols")).not.toBeNull();
    expect(panel().querySelectorAll(".engine-row")).toHaveLength(RECIPES.length);
    view.unmount();
    mount("/models?tab=engines&layout=cards");
    const card = await screen.findByRole("article", { name: "Engine vllm" });
    expect(panel().dataset.layout).toBe("cards");
    expect(panel().querySelector(".engine-cols")).toBeNull();
    expect(panel().querySelectorAll(".engine-card")).toHaveLength(RECIPES.length);
    expect(groupNames()).toEqual(["Chat and text", "Embeddings, rerank and classification", "Speech", "Images and video", "Vision"]);
    expect(within(card).getByText("Serves Chat")).toBeTruthy();
    expect(within(card).getByLabelText("Runs on: NVIDIA")).toBeTruthy();
    expect(await within(card).findByRole("link", { name: "0.34.0 available" })).toBeTruthy();
    expect(within(card).getByRole("link", { name: "Review the newer versions of vllm" })).toBeTruthy();
    // No image reference and no description on a card either.
    expect(within(card).queryByText(/example\.org/)).toBeNull();
    expect(within(card).queryByText(/at length/)).toBeNull();
    cleanup();
    server({ result: RESULT, can_check: true });
    mount("/models?tab=engines&layout=grid");
    await screen.findByRole("article", { name: "Engine vllm" });
    expect(panel().dataset.layout).toBe("list");
  });

  it("FY-WEB-1564 helpers: an engine's group, the grouping, and the count of built-in engines with a newer version", () => {
    expect(engineGroup({ tasks: ["rerank"] })).toBe("embed");
    expect(engineGroup({ tasks: ["tts", "chat"] })).toBe("speech");
    expect(engineGroup({ tasks: ["adapter"] })).toBe("other");
    expect(engineGroup({ tasks: [] })).toBe("other");
    expect(groupEngines([{ tasks: ["video"] as Task[] }, { tasks: ["adapter"] as Task[] }, { tasks: ["chat"] as Task[] }]).map((g) => [g.group, g.recipes.length]))
      .toEqual([["chat", 1], ["media", 1], ["other", 1]]);
    expect(newerCount(RECIPES, RESULT)).toBe(2);
    expect(newerCount(RECIPES, null)).toBe(0);
    expect(newerCount(RECIPES.filter((r) => r.name !== "vllm"), RESULT)).toBe(1);
  });
});
