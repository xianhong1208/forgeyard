// @vitest-environment jsdom
// 1.7.2 (#283): the deployment page shows what each replica's own processes hold on its GPUs against the estimate, or
// why that was not measured; never the card's used memory instead, never 0.
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import type { Deployment, Replica, Workload } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const GIB = 1024 ** 3;

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const replica = (ordinal: number, gpus: number[], gpu_memory: Replica["gpu_memory"]) => ({
  ordinal, id: `r${ordinal}`, generation: 1, machine: { id: 1, name: "box", status: "online", connected: true },
  gpus: gpus.map((i) => ({ index: i, vendor: "nvidia", model: "A100", key: `nvidia:GPU-${i}` })), state: "healthy",
  reason: null, exit_code: null, attempt: 1, restarts: 0, final: false, pid: null, container: "fy-x", ports: [],
  started_at: null, finished_at: null, updated_at: "2026-12-23T00:00:00Z", vram: 10 * GIB, gpu_memory }) as unknown as Replica;

function world(replicas: Replica[]) {
  const workload = { id: 11, name: "img", kind: "service", runtime: "model", desired_state: "running", generation: 1, created_by: "owner",
    created_at: "2026-11-10T10:00:00Z", updated_at: "2026-11-10T10:00:00Z", status: "running", ready: replicas.length, replicas: replicas.length,
    spec: { name: "img", kind: "service", runtime: { type: "model", recipe: "vllm-omni", model: "m" }, env: {},
      resources: { cpu: null, memory: null, gpus: { count: 1, indices: null, vendor: null } }, ports: [{ name: "http", port: null }],
      health: null, restart: "always", max_duration: null, retries: 0, retry_backoff: 5, replicas: replicas.length, machine_id: null },
    replica_list: replicas } as unknown as Workload;
  const d = { id: 1, name: "img", recipe: "vllm-omni", served_name: "img", params: {},
    model: { id: 1, name: "img-model", source: "hf://x/y", task: "image", format: "diffusers", revision: null, file: null, size_bytes: 1 },
    estimate: { method: "diffusers", device: "gpu", gpus: 1, per_gpu: 10 * GIB, ram: 0, amount: 10 * GIB, kv_tokens: 0, notes: [], parts: [] },
    has_token: false, created_by: "owner", created_at: "2026-11-10T10:00:00Z", route: null, endpoints: [], workload,
    readiness: { healthy: replicas.length, ready: replicas.length, unused: [] }, cards: [] } as unknown as Deployment;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
      : url === "/api/deployments/1" ? { deployment: { ...d, routing: null, also_in: [] }, events: [], server_time: "", can_manage: true }
      : undefined;
    return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
  }));
}

const mount = () => render(<MemoryRouter initialEntries={["/serving/1"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
const at = new Date().toISOString();

describe("each replica's own GPU memory against the estimate (1.7.2, #283)", () => {
  it("FY-WEB-1350 measured: now, the peak and the estimate per replica; a replica on two cards shows each card's part; no peak until ready", async () => {
    world([
      replica(0, [3], { measured: true, used: 7 * GIB, peak: 9 * GIB, at, gpus: [{ key: "nvidia:GPU-3", index: 3, used: 7 * GIB }] }),
      replica(1, [4, 5], { measured: true, used: 12 * GIB, peak: null, at, gpus: [{ key: "nvidia:GPU-4", index: 4, used: 5 * GIB }, { key: "nvidia:GPU-5", index: 5, used: 7 * GIB }] }),
    ]);
    mount();
    const list = await screen.findByTestId("replica-gpu-memory");
    const [one, two] = Array.from(list.querySelectorAll("li"));
    expect(one.textContent).toContain("#0 7.00 GiB now, peak 9.00 GiB, of 10.00 GiB estimated");
    expect(one.textContent).toContain("what its own processes hold, read just now");
    expect(two.textContent).toContain("#1 12.00 GiB now, of 20.00 GiB estimated; the peak counts from when it is ready");
    expect(two.textContent).toContain("GPU #4 5.00 GiB · GPU #5 7.00 GiB");
  });

  it("FY-WEB-1351 not measured says why, with the agent's words where they help; never a number", async () => {
    world([
      replica(0, [3], { measured: false, code: "not_reported", reason: "the machine's agent does not report it" }),
      replica(1, [4], { measured: false, code: "pids", reason: "`docker top` failed: No such container", at }),
      replica(2, [5], { measured: false, code: "from_a_newer_agent", reason: "something new", at }),
    ]);
    mount();
    const items = Array.from((await screen.findByTestId("replica-gpu-memory")).querySelectorAll("li")).map((li) => li.textContent);
    expect(items).toEqual([
      "#0 not measured: the machine's agent is older than 1.7.2 and does not report it",
      "#1 not measured: the replica's processes could not be listed: `docker top` failed: No such container",
      "#2 not measured: something new",
    ]);
    expect(items.join(" ")).not.toMatch(/GiB/);
  });

  it("FY-WEB-1352 in Chinese; a deployment without GPU replicas shows no such list", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    world([
      replica(0, [3], { measured: true, used: 7 * GIB, peak: 9 * GIB, at, gpus: [{ key: "nvidia:GPU-3", index: 3, used: 7 * GIB }] }),
      replica(1, [4], { measured: false, code: "pid_namespace", reason: "x", at }),
    ]);
    mount();
    const items = Array.from((await screen.findByTestId("replica-gpu-memory")).querySelectorAll("li")).map((li) => li.textContent);
    expect(screen.getByText("每個副本的實測")).toBeTruthy();
    expect(items[0]).toContain("#0 目前 7.00 GiB，峰值 9.00 GiB，估算 10.00 GiB");
    expect(items[1]).toBe("#1 沒量到：agent 在沒有 --pid=host 的容器裡執行，對不上副本的行程");
    cleanup();
    world([replica(0, [], null)]);
    mount();
    await screen.findByTestId("dep-ready");
    expect(screen.queryByTestId("replica-gpu-memory")).toBeNull();
  });

  it("FY-WEB-1353 nvidia-smi inside the container failed (an agent without --pid=host): says so with the agent's words, in both languages", async () => {
    const reason = "`docker exec fy-x nvidia-smi`: nvidia-smi is not in the replica's image";
    world([replica(0, [3], { measured: false, code: "nvidia_smi", reason, at })]);
    mount();
    let items = Array.from((await screen.findByTestId("replica-gpu-memory")).querySelectorAll("li")).map((li) => li.textContent);
    expect(items).toEqual([`#0 not measured: nvidia-smi inside the replica's container gave no reading: ${reason}`]);
    cleanup();
    localStorage.setItem(LANG_KEY, "zh-TW");
    world([replica(0, [3], { measured: false, code: "nvidia_smi", reason, at })]);
    mount();
    items = Array.from((await screen.findByTestId("replica-gpu-memory")).querySelectorAll("li")).map((li) => li.textContent);
    expect(items).toEqual([`#0 沒量到：副本容器裡的 nvidia-smi 沒有給出讀數: ${reason}`]);
  });
});
