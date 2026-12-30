// @vitest-environment jsdom
// A machine's limits, set in its agent's own settings (1.7.1, #468): what the machine page shows.
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import machinesFixture from "../test/machines.json";
import { LANG_KEY } from "../i18n/lang";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };

function show(limits: unknown) {
  const data = structuredClone(machinesFixture);
  const box = data.machines[0] as Record<string, unknown>;
  box.features = ["workloads"];
  box.runtime_info = { process: { ok: true, user: "nobody", limits: "rlimit" }, container: { ok: true, engine: "docker" },
    ...(limits === undefined ? {} : { limits }) };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
      : url === "/api/machines" ? data : url === "/api/machines/join-tokens" ? { tokens: [] } : undefined;
    return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
  }));
  render(<MemoryRouter initialEntries={["/machines/1?tab=details"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

afterEach(() => {
  cleanup();
  localStorage.removeItem(LANG_KEY);
  vi.unstubAllGlobals();
});

describe("machine limits", () => {
  it("FY-WEB-1320 a machine with allowed_images says what it runs only, and that its own settings say so", async () => {
    show({ workloads: true, images: ["docker.io/vllm/*", "sha256:" + "ab".repeat(32)], processes: false });
    const agent = await screen.findByRole("region", { name: "Agent" });
    expect(within(agent).getByText("Limits")).toBeTruthy();
    expect(within(agent).getByText("Runs only these images:")).toBeTruthy();
    expect(within(agent).getByText("docker.io/vllm/*")).toBeTruthy();
    expect(within(agent).getByText("sha256:" + "ab".repeat(32))).toBeTruthy();
    expect(within(agent).getByText("Process workloads: refused")).toBeTruthy();
    expect(within(agent).getByText(/the server cannot change them/)).toBeTruthy();
    expect(screen.getByText("limited images")).toBeTruthy();
  });

  it("FY-WEB-1321 --no-workloads shows as hardware only; no limits show nothing; zh-TW", async () => {
    show({ workloads: false });
    const agent = await screen.findByRole("region", { name: "Agent" });
    expect(within(agent).getAllByText("Reports hardware only")).toHaveLength(1);
    expect(screen.getAllByText("Reports hardware only")).toHaveLength(2); // the chip at the top too
    cleanup();
    show(undefined);
    const plain = await screen.findByRole("region", { name: "Agent" });
    expect(within(plain).queryByText("Limits")).toBeNull();
    expect(screen.queryByText("limited images")).toBeNull();
    cleanup();
    localStorage.setItem(LANG_KEY, "zh-TW");
    show({ workloads: true, images: ["ghcr.io/ggml-org/*"], processes: true });
    expect(await screen.findByText("只執行這些映像檔：")).toBeTruthy();
    expect(screen.getByText("行程 workload：允許")).toBeTruthy();
  });
});
