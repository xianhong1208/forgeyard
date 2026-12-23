// @vitest-environment jsdom
// 1.7.2 (#471): LoRA adapters in the console: added as a catalog entry of their base, chosen on the deploy and edit
// forms, each answering under its own model name.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import type { CatalogModel, CatalogResponse, Deployment, EditResponse, EstimateResponse, Recipe } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
type Reply = { status: number; body: unknown };
const GIB = 1024 ** 3;

function server(route: (url: string, init?: RequestInit) => Reply | undefined) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state"
      ? { status: 200, body: { needs_setup: false, registration: "off", user: OWNER } }
      : route(url, init) ?? { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const mount = (path: string) => render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
// The bodies of the requests sent to a URL with a method, in order.
const sent = (fetch: ReturnType<typeof server>, url: string, method: string) =>
  fetch.mock.calls.filter(([u, i]) => u === url && i?.method === method).map(([, i]) => JSON.parse(String(i!.body)));

const BASE: CatalogModel = { id: 1, name: "qwen3-4b", title: "Qwen3 4B", source: "hf://Qwen/Qwen3-4B", kind: "hf", ref: "main", revision: "1cfa9a72", file: null,
  format: "safetensors", task: "chat", task_label: "Chat", size_bytes: 8 * GIB, engine_args: {}, recipes: ["vllm"], deployments: 1,
  created_by: "owner", created_at: "2026-11-10T09:00:00Z", summary: { params: 4022468096, layers: 36, kv_heads: 8, max_context: 40960 }, gguf_files: [] };
const ADAPTER_INFO = { peft_type: "LORA", rank: 16, alpha: 32, target_modules: ["q_proj", "v_proj"], base_model: "Qwen/Qwen3-4B" };
const adapterModel = (id: number, name: string, baseId = 1): CatalogModel => ({ ...BASE, id, name, title: null, source: `hf://someone/${name}`, task: "adapter",
  task_label: "LoRA adapter", size_bytes: 64 * 1024 ** 2, recipes: [], deployments: 0, summary: {}, adapter: ADAPTER_INFO,
  base: { id: baseId, name: baseId === 1 ? "qwen3-4b" : "other" } });
const VLLM: Recipe = { name: "vllm", title: "vLLM", description: "Chat models", engine: "vllm", version: "0.35.0", tasks: ["chat"], formats: ["safetensors"],
  api: { chat: "openai-chat" }, share: "exclusive", builtin: true, estimate: "safetensors-kv", devices: ["gpu"], adapters: true,
  params: { context: { type: "int", default: 8192, min: 256, max: 1048576, label: "Context length (tokens)" } },
  variants: [{ name: "cuda", vendor: "nvidia", runtime: "container", image: "vllm/vllm-openai:v0.35.0", arch: null, compute_capability: ">=7.0", driver: ">=580", engine: null }] };
const SGLANG: Recipe = { ...VLLM, name: "sglang", title: "SGLang", engine: "sglang", adapters: false };
const catalog = (recipes: Recipe[] = [VLLM]): CatalogResponse => ({
  can_manage: true, can_deploy: true, recipes,
  models: [{ ...BASE, recipes: recipes.map((r) => r.name) }, adapterModel(7, "qwen3-4b-sql"), adapterModel(8, "qwen3-4b-legal"), adapterModel(9, "elsewhere", 2)],
  sources: { url_hosts: [], local_dirs: [], hf_endpoint: "https://huggingface.co", allow_private_hosts: false },
});
const estimate = { method: "safetensors-kv", device: "gpu" as const, gpus: 1, per_gpu: 12 * GIB, ram: 0, amount: 12 * GIB, kv_tokens: 8192, notes: [],
  parts: [{ label: "Weights", bytes: 8 * GIB, detail: "" }, { label: "LoRA adapters", bytes: 132120576, detail: "2 × rank 16" }] };
const placement = { fits: true, machines: [], share_hint: null, placed: [] };
const machines = { machines: [{ id: 2, name: "gpu-01", status: "online" }], server_time: "", heartbeat_interval: 10, offline_after: 30, can_manage: true };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("LoRA adapters (1.7.2, #471)", () => {
  it("FY-WEB-1322 an adapter is added for a base in the catalog (no task to choose), then offered for deploying with that base", async () => {
    const meta = { format: "safetensors", revision: "a".repeat(40), task_hint: "adapter", size_bytes: 64 * 1024 ** 2, file_count: 2, modalities: [], adapter: ADAPTER_INFO };
    let bases = ["qwen3-4b"];
    const fetch = server((url, init) => {
      if (url === "/api/models/inspect") return { status: 200, body: { meta, recipes: [], suggestion: null, bases } };
      if (url === "/api/models" && init?.method === "POST") return { status: 200, body: { model: { name: "sql-lora" } } };
      if (url === "/api/models") return { status: 200, body: catalog() };
      return undefined;
    });
    mount("/models");
    fireEvent.click(await screen.findByRole("button", { name: "Add a model" }));
    fireEvent.click(await screen.findByRole("button", { name: "Enter a source" }));
    fireEvent.change(screen.getByLabelText("Source"), { target: { value: "someone/qwen3-4b-sql-lora" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Look it up" })));
    expect(await screen.findByText("LORA, rank 16 · changes q_proj, v_proj")).toBeTruthy();
    expect(screen.getByText("Trained on").nextElementSibling?.textContent).toBe("Qwen/Qwen3-4B");
    expect((screen.getByLabelText("Base model") as HTMLSelectElement).value).toBe("qwen3-4b");
    expect(screen.queryByLabelText("Task")).toBeNull();
    fireEvent.change(screen.getByLabelText("Name in the catalog"), { target: { value: "sql-lora" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add to the catalog" })));
    const [body] = sent(fetch, "/api/models", "POST");
    expect(body).toMatchObject({ source: "hf://someone/qwen3-4b-sql-lora", name: "sql-lora", task: "adapter", base: "qwen3-4b" });
    const link = await screen.findByRole("link", { name: "Deploy qwen3-4b with it" });
    expect(link.getAttribute("href")).toBe("/serving/deploy?model=qwen3-4b&adapter=sql-lora");
    cleanup();
    // Its base is not in the catalog: said, and nothing to add it for.
    bases = [];
    mount("/models");
    fireEvent.click(await screen.findByRole("button", { name: "Add a model" }));
    fireEvent.click(await screen.findByRole("button", { name: "Enter a source" }));
    fireEvent.change(screen.getByLabelText("Source"), { target: { value: "someone/qwen3-4b-sql-lora" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Look it up" })));
    expect(await screen.findByText(/Add Qwen\/Qwen3-4B to the catalog first/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Add to the catalog" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("FY-WEB-1323 the deploy form offers the base's adapters (not other models' nor adapters as models) and sends the ticked ones with their names", async () => {
    const est: EstimateResponse = { estimate, params: {}, recipe: "vllm", model: "qwen3-4b", placement };
    const fetch = server((url) => url === "/api/models" ? { status: 200, body: catalog() } : url === "/api/machines" ? { status: 200, body: machines }
      : url === "/api/deployments/estimate" ? { status: 200, body: est } : undefined);
    mount("/serving/deploy?model=qwen3-4b&adapter=qwen3-4b-sql");
    const panel = await screen.findByRole("region", { name: "LoRA adapters" });
    const options = Array.from((screen.getByLabelText("Model") as HTMLSelectElement).options).map((o) => o.value);
    expect(options).toEqual(["", "qwen3-4b"]);
    const boxes = within(panel).getAllByRole("checkbox") as HTMLInputElement[];
    expect(boxes.map((b) => b.closest("label")?.textContent)).toEqual(["qwen3-4b-legal · rank 16", "qwen3-4b-sql · rank 16"]);
    expect(boxes.map((b) => b.checked)).toEqual([false, true]);
    await waitFor(() => expect(sent(fetch, "/api/deployments/estimate", "POST").at(-1)?.adapters).toEqual([{ model: "qwen3-4b-sql" }]), { timeout: 3000 });
    fireEvent.click(boxes[0]);
    fireEvent.change(within(panel).getAllByLabelText("Model name")[0], { target: { value: "legal" } });
    await waitFor(() => expect(sent(fetch, "/api/deployments/estimate", "POST").at(-1)?.adapters)
      .toEqual([{ model: "qwen3-4b-sql" }, { model: "qwen3-4b-legal", served_name: "legal" }]), { timeout: 3000 });
    const side = screen.getByRole("complementary", { name: "Estimate" });
    expect(await within(side).findByText("LoRA adapters")).toBeTruthy();   // the estimate's part
  });

  it("FY-WEB-1324 an engine without adapters says so and offers none to tick", async () => {
    const est: EstimateResponse = { estimate, params: {}, recipe: "sglang", model: "qwen3-4b", placement };
    server((url) => url === "/api/models" ? { status: 200, body: catalog([SGLANG]) } : url === "/api/machines" ? { status: 200, body: machines }
      : url === "/api/deployments/estimate" ? { status: 200, body: est } : undefined);
    mount("/serving/deploy?model=qwen3-4b");
    const panel = await screen.findByRole("region", { name: "LoRA adapters" });
    expect(within(panel).getByRole("alert").textContent).toBe("This engine does not serve LoRA adapters: choose vLLM to serve them.");
    expect((within(panel).getAllByRole("checkbox") as HTMLInputElement[]).every((b) => b.disabled)).toBe(true);
  });

  it("FY-WEB-1325 an edit keeps the adapters unless they change; removing one previews the restart", async () => {
    const d = { id: 3, name: "chat", recipe: "vllm", served_name: "qwen3-4b", params: { context: 8192, gpus: 1, share: "exclusive" },
      model: { id: 1, name: "qwen3-4b", source: "hf://Qwen/Qwen3-4B", task: "chat", format: "safetensors", revision: "1cfa", file: null, size_bytes: 8 * GIB },
      estimate, has_token: false, created_by: "owner", created_at: "2026-11-10T10:00:00Z", route: { served_name: "qwen3-4b", api: "openai-chat", upstream_model: "qwen3-4b" },
      endpoints: [], cards: [], pinned: null, rollout: null,
      adapters: [{ served_name: "sql", model: { id: 7, name: "qwen3-4b-sql", title: null, source: "hf://someone/qwen3-4b-sql" }, rank: 16 }],
      workload: { id: 11, name: "chat", kind: "service", runtime: "model", desired_state: "running", generation: 1, status: "running", ready: 1, replicas: 1,
        replica_list: [], spec: { replicas: 1, machine_id: null } },
    } as unknown as Deployment;
    const fetch = server((url, init) => {
      if (url === "/api/deployments/3" && init?.method === "PATCH") {
        const b = JSON.parse(String(init.body));
        const changes: EditResponse["changes"] = b.adapters ? { adapters: { before: ["sql"], after: b.adapters.map((a: { served_name?: string; model: string }) => a.served_name ?? a.model) } } : {};
        const out: EditResponse = { estimate, params: b.params, changes, placement, restart: b.adapters ? "all" : "none",
          restart_text: b.adapters ? "Its replica restarts: the model does not answer until the new one is ready." : "Nothing restarts." };
        return { status: 200, body: out };
      }
      if (url === "/api/deployments/3") return { status: 200, body: { deployment: d, events: [], server_time: "", can_manage: true } };
      if (url === "/api/models") return { status: 200, body: catalog() };
      if (url === "/api/machines") return { status: 200, body: machines };
      return undefined;
    });
    mount("/serving/3/edit");
    const panel = await screen.findByRole("region", { name: "LoRA adapters" });
    expect((within(panel).getByLabelText("Model name") as HTMLInputElement).value).toBe("sql");
    expect(await screen.findByText("Nothing has changed yet.", {}, { timeout: 3000 })).toBeTruthy();
    expect(sent(fetch, "/api/deployments/3", "PATCH").every((b) => !("adapters" in b))).toBe(true);
    const sql = (within(panel).getAllByRole("checkbox") as HTMLInputElement[]).find((b) => b.checked)!;
    fireEvent.click(sql);
    const changes = await screen.findByRole("list", { name: "Changes" }, { timeout: 3000 });
    expect(within(changes).getByRole("listitem").textContent).toBe("LoRA adapters: sql → None");
    expect(sent(fetch, "/api/deployments/3", "PATCH").at(-1)).toMatchObject({ adapters: [], dry_run: true });
    expect(screen.getByText("Its replica restarts: the model does not answer until the new one is ready.")).toBeTruthy();
  });
});
