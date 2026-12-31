// @vitest-environment jsdom
// 1.7.0 (#442): a deployment's header counts what the gateway uses, as its routing and Try it do, and says why a
// healthy replica is not used. It said "1/1 ready" for a replica the gateway does not dial.
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import type { Deployment, Readiness, Workload } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// One replica, healthy on its machine (the workload's own count says 1 ready).
const workload = { id: 11, name: "chat-q4", kind: "service", runtime: "model", desired_state: "running", generation: 1, created_by: "owner",
  created_at: "2026-11-10T10:00:00Z", updated_at: "2026-11-10T10:00:00Z", status: "running", ready: 1, replicas: 1,
  spec: { name: "chat-q4", kind: "service", runtime: { type: "model", recipe: "llama-cpp", model: "m" }, env: {},
    resources: { cpu: null, memory: null, gpus: { count: 0, indices: null, vendor: null } }, ports: [{ name: "http", port: null }],
    health: null, restart: "always", max_duration: null, retries: 0, retry_backoff: 5, replicas: 1, machine_id: null },
  replica_list: [] } as unknown as Workload;

const dep = (readiness: Readiness, endpoints: Deployment["endpoints"] = []) => ({ id: 1, name: "chat-q4", recipe: "llama-cpp", served_name: "chat-q4", params: {},
  model: { id: 1, name: "chat-model", source: "hf://x/y", task: "chat", format: "gguf", revision: null, file: null, size_bytes: 1 },
  estimate: { method: "gguf", device: "cpu", gpus: 0, per_gpu: 0, ram: 2 ** 30, amount: 2 ** 30, kv_tokens: 0, notes: [], parts: [] },
  has_token: false, created_by: "owner", created_at: "2026-11-10T10:00:00Z", route: { served_name: "chat-q4", api: "openai-chat", upstream_model: "chat-q4" },
  endpoints, workload, readiness }) as unknown as Deployment;

function world(d: Deployment) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
      : url === "/api/deployments/1" ? { deployment: { ...d, routing: null, also_in: [] }, events: [], server_time: "", can_manage: true }
      : undefined;
    return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
  }));
}

const mount = () => render(<MemoryRouter initialEntries={["/serving/1?tab=replicas"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
const refused = { healthy: 1, ready: 0, unused: [{ replica: 0, machine: "far-box", reason: "address_refused" as const }] };
const unreachable = { healthy: 1, ready: 0, unused: [{ replica: 0, machine: "far-box", reason: "unreachable" as const }] };

describe("the deployment's ready count is the gateway's (1.7.0, #442)", () => {
  it("FY-WEB-1242 a healthy replica whose address the server refused: the header says 1 healthy, 0 ready and why; Try it says the same, its button off", async () => {
    world(dep(refused));
    mount();
    const header = await screen.findByTestId("dep-ready");
    expect(header.textContent).toBe("1 of 1 healthy, 0 ready: the server does not dial the address its machine reported (Setup health)");
    expect(within(header).getByRole("link", { name: "Setup health" }).getAttribute("href")).toBe("/start#setup-health");
    const tryIt = screen.getByRole("region", { name: "Try it" });
    expect(screen.getByTestId("try-not-ready").textContent).toBe("No replica is ready: the server does not dial the address its machine reported (Setup health).");
    expect((within(tryIt).getByRole("button", { name: /Send/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("FY-WEB-1243 a replica the server cannot reach: the same in the header and Try it, in English and Chinese", async () => {
    world(dep(unreachable));
    mount();
    expect((await screen.findByTestId("dep-ready")).textContent).toBe("1 of 1 healthy, 0 ready: the server cannot reach it (Setup health)");
    expect(screen.getByTestId("try-not-ready").textContent).toBe("No replica is ready: the server cannot reach it (Setup health).");
    cleanup();
    localStorage.setItem(LANG_KEY, "zh-TW");
    mount();
    expect((await screen.findByTestId("dep-ready")).textContent).toBe("1/1 健康，0 就緒：伺服器連不到它（設定健康檢查）");
    expect(screen.getByTestId("try-not-ready").textContent).toBe("沒有就緒的副本：伺服器連不到它（設定健康檢查）。");
  });

  it("FY-WEB-1244 a replica the gateway uses (through the tunnel too): 1 of 1 ready, no reason, Try it on", async () => {
    world(dep({ healthy: 1, ready: 1, unused: [] }, [{ replica: 0, machine: "far-box", state: "healthy", ready: true, url: "http://n1-x.tunnel/", tunnel: true }]));
    mount();
    expect((await screen.findByTestId("dep-ready")).textContent).toBe("1 of 1 ready");
    const tryIt = screen.getByRole("region", { name: "Try it" });
    expect(screen.queryByTestId("try-not-ready")).toBeNull();
    expect((within(tryIt).getByRole("button", { name: /Send/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("FY-WEB-1245 the header counts what the gateway uses even with no reason to give (a replica on an offline machine): 0 of 1 ready", async () => {
    world(dep({ healthy: 0, ready: 0, unused: [] }));   // the workload's own count still says 1
    mount();
    expect((await screen.findByTestId("dep-ready")).textContent).toBe("0 of 1 ready");
    expect(screen.getByTestId("try-not-ready").textContent).toBe("No replica is ready yet.");
  });

  it("FY-WEB-1246 the Serving list counts the same: 0/1 ready for a replica the gateway does not dial", async () => {
    const d = dep(refused);
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
        : url === "/api/deployments" ? { deployments: [d], server_time: "", can_manage: true }
        : url === "/api/machines" ? { machines: [] }
        : url === "/api/models" ? { models: [], recipes: [], can_deploy: true, can_manage: true }
        : url === "/api/routes" ? { cloud: "off", is_admin: true, routes: [] }
        : undefined;
      return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
    }));
    render(<MemoryRouter initialEntries={["/serving"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    expect(await screen.findByText("0/1 ready")).toBeTruthy();
    expect(screen.queryByText("1/1 ready")).toBeNull();
  });
});
