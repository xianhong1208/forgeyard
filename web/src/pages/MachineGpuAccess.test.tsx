// @vitest-environment jsdom
// A machine's GPU access (M2), and the old Deployments address (the app pages that were tested here left the
// console in 1.4, #88).
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { openMore } from "../test/detail";
import machinesFixture from "../test/machines.json";
import { LANG_KEY } from "../i18n/lang";
import { bytes, memoryTotals } from "../lib/machines";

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
  return <div data-testid="where">{l.pathname}</div>;
}

function mount(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
        <Where />
      </AuthProvider>
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  localStorage.removeItem(LANG_KEY);
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("deployments link", () => {
  it("FY-WEB-040 users can look but not start; the old Deployments link lands on Serving (M3; Models until 1.3)", async () => {
    server((url) => (url === "/api/workloads" ? { status: 200, body: { workloads: [], server_time: "", can_manage: false } }
      : url === "/api/deployments" ? { status: 200, body: { deployments: [], server_time: "", can_manage: false } } : undefined),
      { ...OWNER, role: "user", is_owner: false });
    mount("/deployments");
    expect(await screen.findByText("No deployments yet")).toBeTruthy();
    expect(screen.getByTestId("where").textContent).toBe("/serving");
  });
});

describe("GPU access on a machine's page", () => {
  it("FY-WEB-046 an admin restricts a machine to GPU #4, after confirming", async () => {
    const data = structuredClone(machinesFixture);
    const box = data.machines[0] as Record<string, unknown> & { accelerators: Record<string, unknown>[] };
    box.features = ["workloads"];
    box.gpu_allowlist = null;
    box.runtime_info = { process: { ok: true, user: "nobody", limits: "rlimit" }, container: { ok: false, reason: "docker not found" } };
    box.accelerators.forEach((a) => { a.allowed = a.vendor !== "cpu"; });
    const key4 = String(box.accelerators[4].key);
    const fetch = server((url, init) => {
      if (url === "/api/machines/1/gpu-allowlist" && init?.method === "PUT") return { status: 200, body: {} };
      if (url === "/api/machines/join-tokens") return { status: 200, body: { tokens: [] } };
      return url === "/api/machines" ? { status: 200, body: data } : undefined;
    });
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    mount("/machines/1?tab=settings");
    const card = await screen.findByRole("region", { name: "GPU access and runtimes" });
    expect(within(card).getByText("all 8 GPUs")).toBeTruthy();
    expect(within(card).getByText(/process as nobody \(rlimits\) · container: docker not found/)).toBeTruthy();
    fireEvent.click(within(card).getByRole("button", { name: "Change GPU access" }));
    fireEvent.click(within(card).getByRole("button", { name: "None" }));
    const group = within(card).getByRole("group", { name: "GPU access on a100-box: the GPUs Forgeyard may assign" });
    fireEvent.click(within(group).getAllByRole("checkbox")[4]);
    await act(async () => fireEvent.click(within(card).getByRole("button", { name: "Save" })));
    expect(confirm.mock.calls[0]).toEqual(["Let Forgeyard assign only GPU #4 on a100-box? No model will ever get another card of this machine."]);
    const put = fetch.mock.calls.find(([u, i]) => u === "/api/machines/1/gpu-allowlist" && i?.method === "PUT");
    expect(JSON.parse(String(put?.[1]?.body))).toEqual({ keys: [key4] });
    expect(await screen.findByText("Forgeyard may assign only #4 on a100-box.")).toBeTruthy();
  });

  it("FY-WEB-047 a restricted machine marks the other cards; operators cannot change it", async () => {
    const data = structuredClone(machinesFixture);
    const box = data.machines[0] as Record<string, unknown> & { accelerators: Record<string, unknown>[] };
    box.features = ["workloads"];
    box.gpu_allowlist = [String(box.accelerators[4].key)];
    box.accelerators.forEach((a, i) => { a.allowed = a.vendor !== "cpu" && i === 4; a.assigned_to = i === 4 ? "gpu-probe" : null; });
    server((url) => (url === "/api/machines" ? { status: 200, body: { ...data, can_manage: false } } : undefined), { ...OWNER, role: "operator", is_owner: false });
    mount("/machines/1?tab=settings");
    const card = await screen.findByRole("region", { name: "GPU access and runtimes" });
    expect(within(card).getByText("only #4")).toBeTruthy();
    expect(screen.getAllByText("not for Forgeyard")).toHaveLength(7);
    fireEvent.click(screen.getByRole("tab", { name: "Memory" }));
    expect(within(screen.getByRole("group", { name: "GPU #4" })).getByText("in use: gpu-probe")).toBeTruthy();
    expect(within(card).queryByRole("button", { name: "Change GPU access" })).toBeNull();
  });
});

describe("recent requests (1.6.3, #40)", () => {
  it("FY-WEB-1071 a machine's page links to the requests it answered: everyone's for admins, your own for others", async () => {
    server((url) => (url === "/api/machines" ? { status: 200, body: structuredClone(machinesFixture) } : undefined));
    mount("/machines/1?tab=settings");
    expect(within(await openMore()).getByRole("menuitem", { name: "Recent requests" }).getAttribute("href")).toBe("/requests?everyone=true&machine=1");
    cleanup();
    server((url) => (url === "/api/machines" ? { status: 200, body: { ...structuredClone(machinesFixture), can_manage: false } } : undefined),
      { ...OWNER, role: "user", is_owner: false });
    mount("/machines/1?tab=settings");
    const menu = await openMore();
    expect(within(menu).getByRole("menuitem", { name: "Recent requests" }).getAttribute("href")).toBe("/requests?machine=1");
    expect(within(menu).queryByRole("menuitem", { name: "Remove" })).toBeNull();
  });

  it("FY-WEB-1238 (#417) a GPU machine's page says CPU models may use its CPU and RAM, whatever its GPU access, and shows GPU and RAM apart; the list's RAM cell says so", async () => {
    const data = structuredClone(machinesFixture);
    const box = data.machines[0] as Record<string, unknown> & { accelerators: (Record<string, unknown> & { vendor: string; vram_total: number; vram_free: number })[] };
    box.features = ["workloads"];
    box.gpu_allowlist = [];
    box.runtime_info = { process: { ok: true, user: "nobody", limits: "rlimit" }, container: { ok: false, reason: "docker not found" } };
    box.accelerators.forEach((a) => { a.allowed = false; });
    const cpu = box.accelerators.find((a) => a.vendor === "cpu")!;
    const gpu = memoryTotals(box.accelerators.filter((a) => a.vendor !== "cpu") as never);
    server((url) => (url === "/api/machines" ? { status: 200, body: data }
      : url === "/api/machines/join-tokens" ? { status: 200, body: { tokens: [] } } : undefined));
    mount("/machines/1?tab=settings");
    const card = await screen.findByRole("region", { name: "GPU access and runtimes" });
    expect(within(card).getByText("no GPU")).toBeTruthy();
    expect(within(card).getByText(/^CPU models may use/).textContent).toBe(
      `CPU models may use its 128 CPU threads and its ${bytes(cpu.vram_total)} RAM (${bytes(cpu.vram_free)} free), whatever the GPU access; each takes the cores and memory it asks for.`);
    // The header card: the GPUs' free memory as its big number, the RAM apart among the key figures.
    expect(document.querySelector('.dp-big[data-tile="free"]')?.textContent).toBe(`Free GPU memory${bytes(gpu.free)}of ${bytes(gpu.total)}`);
    expect(document.querySelector('.dp-fig[data-tile="ram"]')?.textContent).toBe(`Free RAM${bytes(cpu.vram_free)}of ${bytes(cpu.vram_total)}`);
    cleanup();
    box.runtime_info = { process: { ok: false, reason: "no user" }, container: { ok: false, reason: "docker not found" } };
    localStorage.setItem(LANG_KEY, "zh-TW");
    mount("/machines/1?tab=settings");
    const zh = await screen.findByRole("region", { name: "GPU 存取和執行環境" });
    expect(within(zh).getByText("這台機器也無法執行 CPU 模型：兩種執行環境都無法使用。")).toBeTruthy();
    expect(within(zh).queryByText(/CPU 模型可以使用/)).toBeNull();
    cleanup();
    localStorage.removeItem(LANG_KEY);
    mount("/machines");
    const tile = await screen.findByRole("article", { name: "Machine a100-box" });
    const ramCell = within(tile).getByText("RAM").closest(".cslot")!;
    expect(ramCell.getAttribute("title")).toBe(
      `RAM: ${bytes(cpu.vram_free)} free of ${bytes(cpu.vram_total)}. CPU models run on this machine's CPU and share its RAM.`);
  });
});
