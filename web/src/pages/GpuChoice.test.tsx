// @vitest-environment jsdom
// 1.7.0 (#433): the GPU choice of a deployment pinned to one machine: the deploy form, the edit form and the
// deployment page (FY-WEB-1300 to 1304).
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import fixture from "../test/machines.json";
import { deployBody, editBody, editForm, emptyDeploy } from "../lib/models";
import type { CatalogResponse, Deployment, EditResponse, GpuChoiceCard, Machine, Placement, Replica, Workload } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
type Reply = { status: number; body: unknown };
const GIB = 1024 ** 3;
const KEY4 = "nvidia:GPU-b7b76308-f240-5154-a1cf-fce203592490";
const KEY5 = "nvidia:GPU-7ce30e55-b2f6-5cd2-9f5a-c6dbc13f9f94";

// The A100 box with #4 and #5 allowed for Forgeyard (its GPU access); #5 holds another model.
const box = (allowed: string[] = [KEY4, KEY5]) => {
  const m = structuredClone(fixture.machines[0]) as unknown as Machine;
  m.gpu_allowlist = allowed;
  m.accelerators = m.accelerators.map((a) => ({ ...a, allowed: a.vendor !== "cpu" && allowed.includes(a.key), assigned_to: a.key === KEY5 ? "embed" : null }));
  return m;
};
const machinesBody = (m: Machine = box()) => ({ machines: [m, fixture.machines[1]], server_time: "", heartbeat_interval: 10, offline_after: 30, can_manage: true });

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

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

const estimate = { method: "gguf", device: "gpu" as const, gpus: 1, per_gpu: 3 * GIB, ram: 0, amount: 3 * GIB, kv_tokens: 8192, notes: [],
  parts: [{ label: "Weights", bytes: 2 * GIB, detail: "" }, { label: "KV cache", bytes: GIB, detail: "" }] };
const fits = (gpus = [4]): Placement => ({ fits: true, machines: [], share_hint: null, placed: [{ replica: 0, machine: "a100-box", machine_id: 1,
  variant: "cuda", runtime: "container", image: null, gpus, cached: true, leftover: 30 * GIB, online: true }] });

const catalog: CatalogResponse = {
  can_manage: true, can_deploy: true,
  models: [{ id: 1, name: "qwen3-1.7b-gguf", title: "Qwen3 1.7B", source: "hf://ggml-org/Qwen3-1.7B-GGUF", kind: "hf", ref: "main", revision: "1cfa9a72",
    file: "Qwen3-1.7B-Q4_K_M.gguf", format: "gguf", task: "chat", task_label: "Chat", size_bytes: 1.2 * GIB, engine_args: {}, recipes: ["llama-cpp"],
    deployments: 0, created_by: "owner", created_at: "2026-11-10T09:00:00Z", summary: { params: 1700000000, layers: 28, kv_heads: 8, max_context: 40960,
      architecture: "qwen3" }, gguf_files: [] }],
  recipes: [{ name: "llama-cpp", title: "llama.cpp", description: "GGUF models", engine: "llama.cpp", version: "1.0.0", tasks: ["chat"], formats: ["gguf"],
    api: { chat: "openai-chat" }, share: "exclusive", builtin: true, estimate: "gguf", devices: ["gpu", "cpu"],
    params: { context: { type: "int", default: 8192, min: 256, max: 1048576, label: "Context length (tokens)" } },
    variants: [{ name: "cuda", vendor: "nvidia", runtime: "container", image: "ghcr.io/ggml-org/llama.cpp:server-cuda", arch: null, compute_capability: ">=7.0",
      driver: ">=580", engine: null }] }],
  sources: { url_hosts: [], local_dirs: [], hf_endpoint: "https://huggingface.co", allow_private_hosts: false },
};

const rep = (over: Partial<Replica> = {}): Replica => ({
  ordinal: 0, id: "r1", generation: 1, machine: { id: 1, name: "a100-box", status: "online", connected: true },
  gpus: [{ index: 4, vendor: "nvidia", model: "NVIDIA A100 80GB PCIe", key: KEY4 }], state: "healthy", reason: null,
  exit_code: null, attempt: 0, restarts: 0, final: false, pid: 4242, container: null, ports: [], started_at: "2026-11-10T10:00:00Z",
  finished_at: null, updated_at: "2026-11-10T10:00:00Z", vram: 3 * GIB, download: null, runs: null, ...over,
});

const workload = (reps: Replica[]): Workload => ({
  id: 11, name: "chat", kind: "service", runtime: "model", desired_state: "running", generation: 1, created_by: "owner",
  created_at: "2026-11-10T10:00:00Z", updated_at: "2026-11-10T10:00:00Z", status: "running", ready: reps.length, replicas: reps.length,
  spec: { name: "chat", kind: "service", runtime: { type: "model", recipe: "llama-cpp", model: "qwen3-1.7b-gguf" }, env: {},
    resources: { cpu: null, memory: null, gpus: { count: 0, indices: null, vendor: null } }, ports: [{ name: "http", port: null }],
    health: null, restart: "always", max_duration: null, retries: 0, retry_backoff: 5, replicas: reps.length, machine_id: 1 },
  replica_list: reps,
});

const card = (key: string, index: number | null, state: GpuChoiceCard["state"]): GpuChoiceCard =>
  ({ key, index, vendor: "nvidia", model: index === null ? null : "NVIDIA A100 80GB PCIe", state });

const dep = (reps: Replica[], choice: GpuChoiceCard[]): Deployment => ({
  id: 3, name: "chat", recipe: "llama-cpp", served_name: "chat", params: { context: 8192, gpus: 1, share: "exclusive" },
  model: { id: 1, name: "qwen3-1.7b-gguf", source: "hf://ggml-org/Qwen3-1.7B-GGUF", task: "chat", format: "gguf", revision: "1cfa", file: "Qwen3-1.7B-Q4_K_M.gguf",
    size_bytes: 1.2 * GIB },
  estimate, has_token: false, created_by: "owner", created_at: "2026-11-10T10:00:00Z",
  route: { served_name: "chat", api: "openai-chat", upstream_model: "chat" }, endpoints: [], workload: workload(reps), cards: [],
  pinned: { id: 1, name: "a100-box" }, gpu_keys: choice.map((c) => c.key), gpu_choice: choice, rollout: null,
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("choosing the GPUs (1.7.0, #433)", () => {
  it("FY-WEB-1300: the deploy form offers the GPU choice once one machine is named, lists only its allowed cards, and sends their keys", async () => {
    const posted: Record<string, unknown>[] = [];
    server((url, init) => {
      if (url === "/api/models") return { status: 200, body: catalog };
      if (url === "/api/machines") return { status: 200, body: machinesBody() };
      if (url === "/api/deployments" && init?.method !== "POST") return { status: 200, body: { deployments: [], server_time: "", can_manage: true } };
      if (url === "/api/deployments/estimate") {
        const b = JSON.parse(String(init?.body));
        posted.push(b);
        return { status: 200, body: { estimate, placement: fits(b.gpu_keys ? [4] : [5]), params: {}, recipe: "llama-cpp", model: "qwen3-1.7b-gguf" } };
      }
      if (url === "/api/deployments" && init?.method === "POST") {
        posted.push({ ...JSON.parse(String(init.body)), created: true });
        return { status: 201, body: { deployment: { id: 3 }, placement: fits() } };
      }
      return undefined;
    });
    mount("/serving/deploy?model=qwen3-1.7b-gguf");
    await screen.findByLabelText("Machine", {}, { timeout: 3000 });
    expect(screen.queryByRole("group", { name: "GPU on a100-box" })).toBeNull();   // no machine: no choice, as before
    fireEvent.change(screen.getByLabelText("Machine"), { target: { value: "1" } });
    const choice = await screen.findByRole("group", { name: "GPU on a100-box" });
    expect((within(choice).getByLabelText("Automatic") as HTMLInputElement).checked).toBe(true);
    expect(within(choice).queryByRole("group", { name: "GPUs it may use" })).toBeNull();
    await waitFor(() => expect(posted.at(-1)?.machine_id).toBe(1), { timeout: 3000 });
    expect(posted.at(-1)).not.toHaveProperty("gpu_keys");
    fireEvent.click(within(choice).getByLabelText("Only these GPUs"));
    const cards = within(choice).getByRole("group", { name: "GPUs it may use" });
    // Only #4 and #5 (its GPU access), never the CPU row or a card Forgeyard may not use.
    expect(within(cards).getAllByRole("checkbox")).toHaveLength(2);
    expect(within(cards).getByText("#4")).toBeTruthy();
    expect(within(cards).getByText("#5")).toBeTruthy();
    expect(within(cards).queryByText("#0")).toBeNull();
    expect(within(cards).getByText("in use: embed")).toBeTruthy();
    expect(within(cards).getByText("45 GiB free")).toBeTruthy();
    fireEvent.click(within(cards).getAllByRole("checkbox")[0]);   // #4
    await waitFor(() => expect(posted.at(-1)?.gpu_keys).toEqual([KEY4]), { timeout: 3000 });
    await screen.findByText(/GPU #4/, { selector: ".placed li span" }, { timeout: 3000 });
    // Two GPUs a replica with one card chosen: said at once.
    fireEvent.change(screen.getByLabelText("GPUs per replica"), { target: { value: "2" } });
    expect(within(choice).getByText("Each replica needs 2 GPUs: choose at least 2.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("GPUs per replica"), { target: { value: "1" } });
    // Another machine: the choice goes (it names cards of one machine).
    fireEvent.change(screen.getByLabelText("Machine"), { target: { value: "" } });
    await waitFor(() => expect(posted.at(-1)?.machine_id).toBeUndefined(), { timeout: 3000 });
    expect(posted.at(-1)).not.toHaveProperty("gpu_keys");
    fireEvent.change(screen.getByLabelText("Machine"), { target: { value: "1" } });
    const again = await screen.findByRole("group", { name: "GPU on a100-box" });
    expect((within(again).getByLabelText("Automatic") as HTMLInputElement).checked).toBe(true);
    fireEvent.click(within(again).getByLabelText("Only these GPUs"));
    fireEvent.click(within(within(again).getByRole("group", { name: "GPUs it may use" })).getAllByRole("checkbox")[0]);
    await waitFor(() => expect(posted.at(-1)?.gpu_keys).toEqual([KEY4]), { timeout: 3000 });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Deploy" })));
    await waitFor(() => expect(posted.find((b) => b.created)?.gpu_keys).toEqual([KEY4]));
  });

  it("FY-WEB-1301: the request bodies: a GPU choice only with a machine and a GPU device", () => {
    const f = { ...emptyDeploy(), model: "qwen3-1.7b-gguf", recipe: "llama-cpp", name: "chat", gpuKeys: [KEY4] };
    expect(deployBody(f, catalog.recipes[0])).not.toHaveProperty("gpu_keys");                       // no machine
    expect(deployBody({ ...f, machine: "1" }, catalog.recipes[0]).gpu_keys).toEqual([KEY4]);
    expect(deployBody({ ...f, machine: "1", device: "cpu" }, catalog.recipes[0])).not.toHaveProperty("gpu_keys");
    expect(deployBody({ ...f, machine: "1", gpuKeys: [] }, catalog.recipes[0])).not.toHaveProperty("gpu_keys");   // Automatic
    const d = dep([rep()], [card(KEY4, 4, "ok")]);
    const e = editForm(d, catalog.recipes[0]);
    expect(e.gpuKeys).toEqual([KEY4]);
    expect(editBody(e, catalog.recipes[0]).gpu_keys).toEqual([KEY4]);
    expect(editBody({ ...e, device: "cpu" }, catalog.recipes[0]).gpu_keys).toEqual([]);
    expect(editBody({ ...e, machine: "" }, catalog.recipes[0])).not.toHaveProperty("gpu_keys");   // the server clears it
  });

  it("FY-WEB-1302: the deployment page names the chosen cards, and says why a chosen card cannot be used any more", async () => {
    let d = dep([rep()], [card(KEY4, 4, "ok")]);
    server((url) => {
      if (url === "/api/deployments/3") return { status: 200, body: { deployment: d, events: [], server_time: "", can_manage: true } };
      return undefined;
    });
    const view = mount("/serving/3");
    const status = await screen.findByText((_, el) => el?.matches(".wl-status > span.small") === true && /^Pinned to a100-box · GPU #4$/.test(el.textContent ?? ""),
      {}, { timeout: 3000 });
    expect(within(status).getByText("#4").className).toBe("mono");
    expect(screen.queryByText(/chosen for this deployment/)).toBeNull();
    view.unmount();
    const waiting = rep({ machine: null, gpus: [], state: "pending", started_at: null, pid: null,
      reason: "Cannot be placed: Nothing can take a replica that needs 3.00 GiB per GPU. a100-box: chosen GPU #4 is no longer allowed for Forgeyard here" });
    d = dep([waiting], [card(KEY4, 4, "not_allowed")]);
    const second = mount("/serving/3");
    expect(await screen.findByText("GPU #4, chosen for this deployment, is no longer in the GPU access of a100-box.", { exact: false }, { timeout: 3000 })).toBeTruthy();
    expect(screen.getByText(/Its replicas use only the chosen GPUs that are left \(0\) and never move to another card/)).toBeTruthy();
    expect(screen.getByText(/chosen GPU #4 is no longer allowed for Forgeyard here/, { selector: ".cell-reason" })).toBeTruthy();
    second.unmount();
    d = dep([waiting], [card(KEY4, null, "gone")]);
    mount("/serving/3");
    expect(await screen.findByText(`GPU ${KEY4}, chosen for this deployment, is no longer on a100-box.`, { exact: false }, { timeout: 3000 })).toBeTruthy();
  });

  it("FY-WEB-1303: the edit form starts from the chosen cards, keeps one that left so it can be taken off, and saves the new choice", async () => {
    const d = dep([rep()], [card(KEY4, 4, "not_allowed"), card(KEY5, 5, "ok")]);
    d.params.gpus = 1;
    const bodies: Record<string, unknown>[] = [];
    server((url, init) => {
      if (url === "/api/models") return { status: 200, body: catalog };
      if (url === "/api/machines") return { status: 200, body: machinesBody(box([KEY5])) };
      if (url === "/api/deployments/3" && init?.method === "PATCH") {
        const b = JSON.parse(String(init.body));
        bodies.push(b);
        const changes: EditResponse["changes"] = JSON.stringify(b.gpu_keys) !== JSON.stringify([KEY4, KEY5])
          ? { gpu_keys: { before: [KEY4, KEY5], after: b.gpu_keys } } : {};
        const out: EditResponse = { estimate, params: b.params, changes, placement: fits([5]), restart: "none", restart_text: "Nothing restarts." };
        return { status: 200, body: b.dry_run ? out : { ...out, deployment: d } };
      }
      if (url === "/api/deployments/3") return { status: 200, body: { deployment: d, events: [], server_time: "", can_manage: true } };
      return undefined;
    });
    mount("/serving/3/edit");
    const choice = await screen.findByRole("group", { name: "GPU on a100-box" }, { timeout: 3000 });
    expect((within(choice).getByLabelText("Only these GPUs") as HTMLInputElement).checked).toBe(true);
    const cards = within(choice).getByRole("group", { name: "GPUs it may use" });
    const boxes = within(cards).getAllByRole("checkbox") as HTMLInputElement[];
    expect(boxes.map((b) => b.checked)).toEqual([true, true]);   // #5 (allowed), then #4 (no longer allowed)
    expect(within(cards).getByText("no longer in its GPU access")).toBeTruthy();
    await waitFor(() => expect(bodies.at(-1)?.gpu_keys).toEqual([KEY4, KEY5]), { timeout: 3000 });
    fireEvent.click(boxes[1]);   // take #4 off
    await waitFor(() => expect(bodies.at(-1)?.gpu_keys).toEqual([KEY5]), { timeout: 3000 });
    const changes = await screen.findByRole("list", { name: "Changes" }, { timeout: 3000 });
    expect(within(changes).getByRole("listitem").textContent).toBe("GPU: #4, #5 → #5");
    fireEvent.click(within(choice).getByLabelText("Automatic"));
    await waitFor(() => expect(bodies.at(-1)?.gpu_keys).toEqual([]), { timeout: 3000 });
    await waitFor(() => expect(within(screen.getByRole("list", { name: "Changes" })).getByRole("listitem").textContent)
      .toBe("GPU: #4, #5 → automatic"), { timeout: 3000 });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Save" })));
    await waitFor(() => expect(bodies.find((b) => !b.dry_run)?.gpu_keys).toEqual([]));
  });

  it("FY-WEB-1304: in Chinese, the choice and the deployment page's notice", async () => {
    localStorage.setItem("forgeyard.lang", "zh-TW");
    try {
      const d = dep([rep({ machine: null, gpus: [], state: "pending", started_at: null, pid: null })], [card(KEY4, 4, "not_allowed")]);
      server((url) => {
        if (url === "/api/deployments/3") return { status: 200, body: { deployment: d, events: [], server_time: "", can_manage: true } };
        return undefined;
      });
      mount("/serving/3");
      expect(await screen.findByText("這個部署選用的 GPU #4 已不在 a100-box 的 GPU 存取範圍內。", { exact: false }, { timeout: 3000 })).toBeTruthy();
      expect(screen.getByText(/它的副本只會用剩下的已選 GPU（0 張），不會改用其他卡/)).toBeTruthy();
    } finally {
      localStorage.removeItem("forgeyard.lang");
    }
  });
});
