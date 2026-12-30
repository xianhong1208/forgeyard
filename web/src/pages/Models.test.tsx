// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import machinesFixture from "../test/machines.json";
import { AuthProvider } from "../auth";
import type { CatalogResponse, Deployment, EstimateResponse, Replica, Workload } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
type Reply = { status: number; body: unknown };

function server(route: (url: string, init?: RequestInit) => Reply | undefined, user = OWNER) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state"
      ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : route(url, init) ?? { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function Where() {
  const l = useLocation();
  return <div data-testid="where" data-search={l.search}>{l.pathname}</div>;
}

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /><Where /></AuthProvider></MemoryRouter>);
}

const GIB = 1024 ** 3;
const rep = (over: Partial<Replica> = {}): Replica => ({
  ordinal: 0, id: "r1", generation: 1, machine: { id: 2, name: "a100", status: "online", connected: true },
  gpus: [{ index: 4, vendor: "nvidia", model: "NVIDIA A100 80GB PCIe", key: "nvidia:GPU-x" }], state: "starting",
  reason: "downloading the model: 2.00 of 7.51 GiB (26%)", exit_code: null, attempt: 0, restarts: 0, final: false, pid: null,
  container: null, ports: [{ name: "http", port: 8000, host_port: 31800, address: "10.0.0.5" }], started_at: "2026-11-10T10:00:00Z",
  finished_at: null, updated_at: "2026-11-10T10:00:00Z", vram: 15443688448,
  download: { phase: "model", done: 2 * GIB, total: 8 * GIB, file: "model-00001-of-00003.safetensors" },
  runs: { type: "container", image: "vllm/vllm-openai:v0.32.0", command: ["vllm", "serve"] }, ...over,
});

const workload = (r: Replica): Workload => ({
  id: 11, name: "chat", kind: "service", runtime: "model", desired_state: "running", generation: 1, created_by: "owner",
  created_at: "2026-11-10T10:00:00Z", updated_at: "2026-11-10T10:00:00Z", status: r.state === "healthy" ? "running" : "starting",
  ready: r.state === "healthy" ? 1 : 0, replicas: 1,
  spec: { name: "chat", kind: "service", runtime: { type: "model", recipe: "vllm", model: "qwen3-4b" }, env: {},
    resources: { cpu: null, memory: null, gpus: { count: 0, indices: null, vendor: null } }, ports: [{ name: "http", port: null }],
    health: null, restart: "always", max_duration: null, retries: 0, retry_backoff: 5, replicas: 1, machine_id: null },
  replica_list: [r],
});

const estimate = { method: "safetensors-kv", device: "gpu" as const, gpus: 1, per_gpu: 15443688448, ram: 0, amount: 15443688448, kv_tokens: 32768, notes: [],
  parts: [{ label: "Weights", bytes: 8044936192, detail: "4.02 B parameters" }, { label: "KV cache", bytes: 4831838208, detail: "2 x 36 layers" },
    { label: "Engine overhead", bytes: 2 * GIB, detail: "" }, { label: "CUDA context", bytes: 419430400, detail: "" }] };

const dep = (r: Replica): Deployment => ({
  id: 3, name: "chat", recipe: "vllm", served_name: "qwen3-4b", params: { context: 8192 },
  model: { id: 1, name: "qwen3-4b", source: "hf://Qwen/Qwen3-4B", task: "chat", format: "safetensors", revision: "1cfa", file: null, size_bytes: 8 * GIB },
  estimate, has_token: false, created_by: "owner", created_at: "2026-11-10T10:00:00Z",
  route: { served_name: "qwen3-4b", api: "openai-chat", upstream_model: "qwen3-4b" },
  endpoints: [{ replica: 0, machine: "a100", state: r.state, ready: r.state === "healthy", url: "http://10.0.0.5:31800/" }],
  workload: workload(r),
  cards: [{ replica: 0, machine: "a100", key: "nvidia:GPU-x", index: 4, vendor: "nvidia", model: "A100", total: 80 * GIB, free: 30 * GIB, used: 50 * GIB, reserved: 15443688448, updated_at: "2026-11-10T10:00:00Z" }],
});

const catalog: CatalogResponse = {
  can_manage: true, can_deploy: true,
  models: [{ id: 1, name: "qwen3-4b", title: "Qwen3 4B", source: "hf://Qwen/Qwen3-4B", kind: "hf", ref: "main", revision: "1cfa9a72", file: null,
    format: "safetensors", task: "chat", task_label: "Chat", size_bytes: 8 * GIB, engine_args: {}, recipes: ["vllm"], deployments: 0,
    created_by: "owner", created_at: "2026-11-10T09:00:00Z", summary: { params: 4022468096, layers: 36, kv_heads: 8, max_context: 40960, architecture: "Qwen3ForCausalLM" },
    gguf_files: [] }],
  recipes: [{ name: "vllm", title: "vLLM", description: "Chat models", engine: "vllm", version: "0.32.0", tasks: ["chat"], formats: ["safetensors"],
    api: { chat: "openai-chat" }, share: "exclusive", builtin: true, estimate: "safetensors-kv", devices: ["gpu"],
    params: { context: { type: "int", default: 8192, min: 256, max: 1048576, label: "Context length (tokens)" },
      concurrency: { type: "int", default: 4, min: 1, label: "Concurrent requests" } },
    variants: [{ name: "cuda", vendor: "nvidia", runtime: "container", image: "vllm/vllm-openai:v0.32.0", arch: null, compute_capability: ">=7.0", driver: ">=580", engine: null }] }],
  sources: { url_hosts: [], local_dirs: [], hf_endpoint: "https://huggingface.co", allow_private_hosts: false },
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("models", () => {
  it("FY-WEB-048 deployments are grouped by kind; a row says where it runs, its memory, its state and its download", async () => {
    const vl: Deployment = { ...dep(rep({ state: "healthy", reason: null, download: null })), id: 4, name: "vision",
      model: { ...dep(rep()).model, name: "qwen3-vl-8b", modalities: ["image", "video"] } };
    vl.workload = { ...vl.workload, id: 12 };
    server((url) => url === "/api/deployments" ? { status: 200, body: { deployments: [dep(rep()), vl], server_time: "", can_manage: true } }
      : url === "/api/machines" ? { status: 200, body: { ...machinesFixture, machines: [{ ...machinesFixture.machines[0], id: 2, name: "a100" }] } }
      : url === "/api/models" ? { status: 200, body: catalog } : undefined);
    mount("/serving");
    const chat = await screen.findByRole("region", { name: "Chat · 1" });
    expect(within(chat).getByText("/v1/chat/completions")).toBeTruthy();
    expect(within(chat).getByText("Text in, text out")).toBeTruthy();
    const row = within(chat).getByRole("group", { name: "Deployment chat" });
    expect(within(row).getByRole("link", { name: "chat" }).getAttribute("href")).toBe("/serving/3");
    expect(within(row).getByText("Downloading the model: 2 GiB of 8 GiB")).toBeTruthy();
    const where = within(row).getByRole("link", { name: /a100/ });
    expect(where.getAttribute("href")).toBe("/machines/2");
    expect(where.textContent).toContain("#4");
    // The machine's mark comes with /api/machines, the header's Deploy with the catalog: either may answer last.
    expect(await within(where).findByRole("img", { name: "NVIDIA GPU" })).toBeTruthy();
    expect(within(row).getByText("14.38 GiB / GPU")).toBeTruthy();
    expect(within(row).getByText("starting")).toBeTruthy();
    // A chat model that reads images is multimodal chat; kinds with none are named once.
    const mm = screen.getByRole("region", { name: "Multimodal chat · 1" });
    expect(within(mm).getByText("1/1 ready")).toBeTruthy();
    expect(screen.getByText("None deployed yet:").parentElement?.textContent).toContain("Embeddings");
    await waitFor(() => expect(screen.getAllByRole("link", { name: "Deploy a model" }).length).toBe(2));
  });

  it("FY-WEB-049 the deploy form shows the live estimate and refuses what does not fit, by how much", async () => {
    const tooBig: EstimateResponse = { estimate: { ...estimate, amount: 81.88 * GIB, per_gpu: 81.88 * GIB }, params: {}, recipe: "vllm", model: "qwen3-4b",
      placement: { fits: false, placed: [], summary: "Nothing can take it",
        machines: [{ machine_id: 2, name: "a100", status: "online", fits: false, short_by: 60.38 * GIB,
          reason: "needs 81.88 GiB per GPU; available: #4 21.50 GiB (60.38 GiB short)", cards: [] },
        { machine_id: 3, name: "rtx", status: "online", fits: false, short_by: null, reason: "cuda: driver 550.54.14 is not >=580", cards: [] }] } };
    const ok: EstimateResponse = { estimate, params: {}, recipe: "vllm", model: "qwen3-4b",
      placement: { fits: true, machines: [], placed: [{ replica: 0, machine: "a100", machine_id: 2, variant: "cuda", runtime: "container",
        image: "vllm/vllm-openai:v0.32.0", gpus: [4], cached: true, leftover: 30 * GIB, online: true, gpu_memory_utilization: "0.174" }] } };
    const fetch = server((url, init) => {
      if (url === "/api/models") return { status: 200, body: catalog };
      if (url === "/api/machines") return { status: 200, body: { machines: [], server_time: "", heartbeat_interval: 10, offline_after: 30, can_manage: true } };
      if (url === "/api/deployments/estimate") {
        const body = JSON.parse(String(init?.body));
        return { status: 200, body: body.params.concurrency === 16 ? tooBig : ok };
      }
      if (url === "/api/deployments" && init?.method === "POST") return { status: 201, body: { deployment: { id: 3 } } };
      if (url === "/api/deployments/3") return { status: 200, body: { deployment: dep(rep({ state: "healthy", reason: null, download: null })), events: [], server_time: "", can_manage: true } };
      return undefined;
    });
    mount("/serving/deploy?model=qwen3-4b");
    expect(await screen.findByText("14.38 GiB", {}, { timeout: 3000 })).toBeTruthy();
    expect(screen.getByText("--gpu-memory-utilization 0.174")).toBeTruthy();
    expect((screen.getByLabelText("Deployment name") as HTMLInputElement).value).toBe("qwen3-4b");
    fireEvent.change(screen.getByLabelText("Concurrent requests"), { target: { value: "16" } });
    expect(await screen.findByText("60.38 GiB short", {}, { timeout: 3000 })).toBeTruthy();
    expect(screen.getByText("It does not fit anywhere right now.")).toBeTruthy();
    expect(screen.getByText("cuda: driver 550.54.14 is not >=580")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Deploy" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Concurrent requests"), { target: { value: "4" } });
    await waitFor(() => expect((screen.getByRole("button", { name: "Deploy" }) as HTMLButtonElement).disabled).toBe(false), { timeout: 3000 });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Deploy" })));
    const post = fetch.mock.calls.find(([u, i]) => u === "/api/deployments" && i?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ name: "qwen3-4b", model: "qwen3-4b", recipe: "vllm", replicas: 1,
      params: { context: 8192, concurrency: 4, gpus: 1 } });
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/serving/3"));
  });

  it("FY-WEB-050 the detail page: estimate vs live memory, the gateway, try it", async () => {
    const fetch = server((url, init) => {
      if (url === "/api/deployments/3/try" && init?.method === "POST") return { status: 200, body: { status: 200, ok: true, api: "openai-chat",
        endpoint: "http://10.0.0.5:31800/v1/chat/completions", request: {}, summary: "A GPU is a processor.", answer: {}, ms: 812 } };
      if (url === "/api/deployments/3") return { status: 200, body: { deployment: dep(rep({ state: "healthy", reason: null, download: null })), server_time: "",
        can_manage: true, events: [{ at: "2026-11-10T10:00:01Z", kind: "placed", replica: 0, message: "Replica 0 placed on a100 with GPU #4 (cuda; reserves 14.38 GiB, gpu_memory_utilization 0.174)." }] } };
      if (url.startsWith("/api/workloads/11/replicas/0/logs")) return { status: 200, body: { source: "live", text: "INFO: Uvicorn running", truncated: false, state: "healthy" } };
      return undefined;
    });
    mount("/serving/3?tab=routing");
    expect(await screen.findByRole("heading", { name: "chat" })).toBeTruthy();
    const gw = screen.getByRole("region", { name: "Through the gateway" });
    expect(within(gw).getByText("qwen3-4b").tagName).toBe("CODE");
    expect(within(gw).getByText(`${window.location.origin}/v1/chat/completions`)).toBeTruthy();
    expect(within(gw).getByText((_, el) => el?.tagName === "SPAN" && el.textContent === "#0 on a100")).toBeTruthy();
    expect(within(gw).getByText("http://10.0.0.5:31800/")).toBeTruthy();
    expect(screen.getByText(/this replica reserves 14.38 GiB/)).toBeTruthy();
    expect(screen.getByText(/50 GiB used of 80 GiB/)).toBeTruthy();
    expect(screen.getByText(/gpu_memory_utilization 0.174/)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Replicas" }));
    fireEvent.change(screen.getByLabelText("Input"), { target: { value: "Hi" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    expect((await screen.findByLabelText("Answer")).textContent).toBe("A GPU is a processor.");
    const call = fetch.mock.calls.find(([u]) => u === "/api/deployments/3/try");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ input: "Hi" });
  });

  it("FY-WEB-216 the deployment says why a replica is on its machine, and links to no workload (1.4, #81)", async () => {
    const note = "cpu-01 could not reach huggingface.co; placed on cpu-02 instead";
    server((url) => url === "/api/deployments/3" ? { status: 200, body: { deployment: dep(rep({ state: "healthy", reason: null, download: null,
      placement_note: note })), events: [], server_time: "", can_manage: true } } : undefined);
    mount("/serving/3?tab=replicas");
    expect(await screen.findByRole("heading", { name: "chat" })).toBeTruthy();
    // 1.4 (#81): a model is seen under Models only; its page no longer sends you to a workload.
    expect(screen.queryByText(/Runs as workload/)).toBeNull();
    expect(screen.queryAllByRole("link").filter((a) => /^\/(workloads|apps)\//.test(a.getAttribute("href") ?? ""))).toHaveLength(0);
    const row = within(screen.getByRole("table")).getByText("a100").closest("td") as HTMLElement;
    expect(within(row).getByText(note)).toBeTruthy();
  });

  it("FY-WEB-051 users see deployments and try them, but cannot deploy, stop or delete", async () => {
    server((url) => url === "/api/deployments/3" ? { status: 200, body: { deployment: dep(rep({ state: "healthy", reason: null, download: null })), events: [], server_time: "", can_manage: false } }
      : url === "/api/models" ? { status: 200, body: { ...catalog, can_manage: false, can_deploy: false, sources: undefined } } : undefined,
    { ...OWNER, role: "user", is_owner: false });
    mount("/serving/3?tab=replicas");
    expect(await screen.findByRole("heading", { name: "chat" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
    expect(screen.getByRole("button", { name: "Send" })).toBeTruthy();
    cleanup();
    mount("/serving/deploy");
    expect(await screen.findByText(/Only admins and team operators deploy models/)).toBeTruthy();
  });

  it("FY-WEB-052 an admin inspects a model, then adds it with the task it suggests", async () => {
    const fetch = server((url, init) => {
      if (url === "/api/models" && init?.method === "POST") return { status: 201, body: { model: catalog.models[0] } };
      if (url === "/api/models") return { status: 200, body: { ...catalog, models: [] } };
      if (url === "/api/deployments") return { status: 200, body: { deployments: [], server_time: "", can_manage: true } };
      if (url === "/api/models/inspect") return { status: 200, body: { recipes: ["vllm"], meta: { format: "safetensors", revision: "1cfa9a7208912126459214e8b04321603b3df60c",
        task_hint: "chat", size_bytes: 8 * GIB, file_count: 12, config: { layers: 36, kv_heads: 8, max_context: 40960, dtype: "bfloat16" }, weights: { params: { BF16: 4022468096 } } } } };
      return undefined;
    });
    mount("/models");
    // An empty catalog opens Add a model by itself; a source can still be typed in.
    fireEvent.click(await screen.findByRole("button", { name: "Enter a source" }));
    fireEvent.change(screen.getByLabelText("Source"), { target: { value: "Qwen/Qwen3-4B" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Look it up" })));
    expect(await screen.findByText("4.02 B")).toBeTruthy();
    expect(screen.getByText("36 layers, 8 KV heads, up to 40,960 tokens, bfloat16")).toBeTruthy();
    expect((screen.getByLabelText("Name in the catalog") as HTMLInputElement).value).toBe("qwen3-4b");
    expect((screen.getByLabelText("Task") as HTMLSelectElement).value).toBe("chat");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add to the catalog" })));
    const post = fetch.mock.calls.find(([u, i]) => u === "/api/models" && i?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ source: "hf://Qwen/Qwen3-4B", name: "qwen3-4b", task: "chat" });
  });

  it("FY-WEB-170 a recipe lists the commands that carry its images to a machine without registry access", async () => {
    const digest = "sha256:" + "a".repeat(64);
    const pinned = `vllm/vllm-openai:v0.32.0@${digest}`;
    const own = "registry.example/team/vllm-rocm:7@sha256:" + "b".repeat(64);
    const recipe = { ...catalog.recipes[0], variants: [
      { ...catalog.recipes[0].variants[0], image: pinned, image_check: true },
      { ...catalog.recipes[0].variants[0], name: "pooling", image: pinned, image_check: true },
      { ...catalog.recipes[0].variants[0], name: "rocm", vendor: "amd" as const, image: own, image_check: false },
      { ...catalog.recipes[0].variants[0], name: "cpu-process", vendor: "cpu" as const, runtime: "process" as const, image: null,
        engine: "https://example.org/x.tar.gz" },
    ] };
    server((url) => url === "/api/deployments" ? { status: 200, body: { deployments: [], server_time: "", can_manage: true } }
      : url === "/api/models" ? { status: 200, body: { ...catalog, recipes: [recipe] } }
        : url === "/api/recipes/vllm" ? { status: 200, body: { recipe: { ...recipe, yaml: "name: vllm\n" }, can_manage: true, machines: [], deployments: [], models: [] } }
          : undefined);
    // #686: the commands are on the engine's page (the Engines list no longer has Details); preview 2026-12-30: its Offline tab.
    mount("/models/engines/vllm?tab=offline");
    await screen.findByRole("heading", { level: 1, name: "vllm" });
    const card = document.body;
    fireEvent.click(within(card).getByText("Machine without registry access: load the image"));
    const save = within(card).getByLabelText("Save command for cuda, pooling");
    expect(save.textContent).toBe(`sudo docker pull vllm/vllm-openai@${digest} && \\\n` +
      `  sudo docker tag vllm/vllm-openai@${digest} vllm/vllm-openai:v0.32.0 && \\\n` +
      "  sudo docker save vllm/vllm-openai:v0.32.0 | gzip > vllm-openai-v0.32.0.tar.gz");
    expect(within(card).getByLabelText("Load command for cuda, pooling").textContent).toBe(
      "gunzip -c vllm-openai-v0.32.0.tar.gz | sudo docker load");
    expect(within(card).getByText(/so this engine works offline as it is/)).toBeTruthy();
    // One image at a time; the process variant has none to carry.
    const pick = within(card).getByLabelText("Variant") as HTMLSelectElement;
    expect([...pick.options].map((o) => o.text)).toEqual(["cuda, pooling · vllm-openai:v0.32.0", "rocm · vllm-rocm:7"]);
    fireEvent.change(pick, { target: { value: "1" } });
    expect(within(card).queryByLabelText("Save command for cuda, pooling")).toBeNull();
    expect(within(card).getByLabelText("Save command for rocm").textContent).toContain(
      "sudo docker save registry.example/team/vllm-rocm:7 | gzip > vllm-rocm-7.tar.gz");
    expect(within(card).getByText(/No ids are recorded for this image/)).toBeTruthy();
    expect(within(card).queryByText(/so this engine works offline as it is/)).toBeNull();
    const offline = card.querySelector("details.recipe-offline") as HTMLElement;
    expect(within(offline).getByRole("link", { name: "Offline machines" }).getAttribute("href")).toBe("/guide/en/how-to#offline-machines");
  });

  it("FY-WEB-226 the library's tabs are Catalog (the default), Engines and, for admins, Sources (1.4, #92)", async () => {
    server((url) => url === "/api/models" ? { status: 200, body: catalog } : undefined);
    const view = mount("/models");
    expect((await screen.findByRole("tab", { name: "Catalog (1)" })).getAttribute("aria-selected")).toBe("true");
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Catalog (1)", "Engines", "Sources"]);
    expect(screen.getByRole("heading", { name: "Catalog" })).toBeTruthy();
    // Download to… and Deploy stay on a catalog row; the engines and sources are on their own tabs.
    const row = screen.getByText("Qwen3 4B").closest("article")!;
    // The short source (the repository); everything, revision included, in its tooltip.
    expect(within(row).getByText("Qwen/Qwen3-4B").getAttribute("title")).toBe("hf://Qwen/Qwen3-4B @ 1cfa9a72");
    // The row's actions are one group (stacked in one column at desktop widths, so none is clipped).
    const actions = within(row).getByRole("group", { name: "Actions for qwen3-4b" });
    // 1.6 (#407): Deploy on the row; Download to… and Remove in its "⋯" menu.
    expect(within(actions).getAllByRole("link").map((e) => e.textContent)).toEqual(["Deploy"]);
    expect(within(actions).getAllByRole("button").map((e) => e.getAttribute("aria-label"))).toEqual(["More actions for qwen3-4b"]);
    fireEvent.click(within(actions).getByRole("button", { name: "More actions for qwen3-4b" }));
    expect(within(screen.getByRole("menu")).getAllByRole("menuitem").map((e) => e.textContent)).toEqual(["Download to…", "Remove"]);
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    expect(within(actions).getByRole("link", { name: "Deploy" }).getAttribute("href")).toBe("/serving/deploy?model=qwen3-4b");
    expect(screen.queryByRole("heading", { name: "Engines" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Sources" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Engines" }));
    expect(screen.getByTestId("where").dataset.search).toBe("?tab=engines");
    expect(await screen.findByRole("heading", { name: "Engines" })).toBeTruthy();
    expect(screen.getByRole("article", { name: "Engine vllm" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add a custom engine" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Catalog" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Sources" }));
    expect(screen.getByTestId("where").dataset.search).toBe("?tab=sources");
    expect(await screen.findByRole("heading", { name: "Sources" })).toBeTruthy();
    expect(screen.getByLabelText(/Hosts for GGUF URLs/)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Catalog (1)" }));
    expect(screen.getByTestId("where").dataset.search).toBe("");
    view.unmount();
    // ?tab=catalog (1.3's name) is the Catalog too.
    mount("/models?tab=catalog");
    expect((await screen.findByRole("tab", { name: "Catalog (1)" })).getAttribute("aria-selected")).toBe("true");
  });


  it("FY-WEB-932 (1.5.4) Try it on a zero-shot text classifier asks for the labels too, and sends them", async () => {
    const zero: Deployment = { ...dep(rep({ state: "healthy", reason: null, download: null })), name: "topics", served_name: "topics",
      model: { ...dep(rep()).model, name: "topics", task: "classify",
        classify: { architecture: "XLMRobertaForSequenceClassification", labels: 2, label_names: ["entailment", "not_entailment"], zero_shot: true } },
      route: { served_name: "topics", api: "classify", upstream_model: "topics" } };
    const fetch = server((url, init) => {
      if (url === "/api/deployments/3/try" && init?.method === "POST") return { status: 200, body: { status: 200, ok: true, api: "classify",
        endpoint: "http://10.0.0.5:31800/classify", request: {}, summary: "billing 0.910 (3 labels)", answer: {}, ms: 120 } };
      if (url === "/api/deployments/3") return { status: 200, body: { deployment: zero, events: [], server_time: "", can_manage: true } };
      return undefined;
    });
    mount("/serving/3?tab=replicas");
    expect(await screen.findByRole("heading", { name: "topics" })).toBeTruthy();
    expect(screen.getByText(/your text and the labels to choose from/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Input"), { target: { value: "My invoice is wrong" } });
    fireEvent.change(screen.getByLabelText("Labels (comma-separated)"), { target: { value: "billing, technical problem , ,praise" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    expect((await screen.findByLabelText("Answer")).textContent).toBe("billing 0.910 (3 labels)");
    const call = fetch.mock.calls.find(([u]) => u === "/api/deployments/3/try");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ input: "My invoice is wrong", labels: ["billing", "technical problem", "praise"] });
  });

  it("FY-WEB-933 (1.5.4) Try it on an image-only embedding model sends the test image without a text; a text-and-image one keeps the text", async () => {
    const base = dep(rep({ state: "healthy", reason: null, download: null }));
    const embedDep = (modalities: ("text" | "image")[]): Deployment => ({ ...base, name: "photos", served_name: "photos",
      model: { ...base.model, name: "photos", task: "embed", embed: { family: "image-only", modalities, dimensions: 384 } },
      route: { served_name: "photos", api: "openai-embeddings", upstream_model: "photos" } });
    let current = embedDep(["image"]);
    const fetch = server((url, init) => {
      if (url === "/api/deployments/3/try" && init?.method === "POST") return { status: 200, body: { status: 200, ok: true, api: "openai-embeddings",
        endpoint: "http://10.0.0.5:31800/v1/embeddings", request: {}, summary: "384 dimensions: [0.1, …]", answer: {}, ms: 80 } };
      if (url === "/api/deployments/3") return { status: 200, body: { deployment: current, events: [], server_time: "", can_manage: true } };
      return undefined;
    });
    mount("/serving/3?tab=replicas");
    expect(await screen.findByRole("heading", { name: "photos" })).toBeTruthy();
    expect(screen.getByText(/the small test image \(two coloured squares\), answered with its vector/)).toBeTruthy();
    expect(screen.queryByLabelText("Input")).toBeNull();
    expect(screen.queryByLabelText("Labels (comma-separated)")).toBeNull();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    expect((await screen.findByLabelText("Answer")).textContent).toContain("384 dimensions");
    expect(JSON.parse(String(fetch.mock.calls.find(([u]) => u === "/api/deployments/3/try")?.[1]?.body))).toEqual({});
    cleanup();
    current = embedDep(["text", "image"]);
    mount("/serving/3?tab=replicas");
    expect(await screen.findByRole("heading", { name: "photos" })).toBeTruthy();
    expect(screen.getByText(/your text and the small test image/)).toBeTruthy();
    expect(screen.getByLabelText("Input")).toBeTruthy();
  });
});
