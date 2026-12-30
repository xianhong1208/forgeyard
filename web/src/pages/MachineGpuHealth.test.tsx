// @vitest-environment jsdom
// 1.6.9 (#191): the machine page's GPU rows show memory errors and recent Xid errors, where the alerts gpu.ecc and
// gpu.xid link to.
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import machinesFixture from "../test/machines.json";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };

function withHealth(byIndex: Record<number, unknown>) {
  const data = structuredClone(machinesFixture) as unknown as { machines: { accelerators: { vendor: string; index: number; detail: Record<string, unknown> }[] }[] };
  for (const a of data.machines[0].accelerators) {
    if (a.vendor !== "cpu" && byIndex[a.index]) a.detail = { ...a.detail, health: byIndex[a.index] };
  }
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const r = url === "/api/auth/state" ? { status: 200, body: { needs_setup: false, registration: "off", user: OWNER } }
      : url === "/api/machines" ? { status: 200, body: data } : { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  }));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.removeItem(LANG_KEY);
});

describe("GPU health on the machine page", () => {
  it("FY-WEB-1241 a card with memory errors or Xids says so on its row, in English and Chinese; a healthy card does not", async () => {
    withHealth({ 0: { ecc_uncorrected: 2, rows_pending: true }, 1: { ecc_uncorrected: 0, xid: [{ xid: 79, at: "2026-12-01T10:00:00+00:00" }] } });
    render(<MemoryRouter initialEntries={["/machines/1?tab=memory"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    const gpu0 = await screen.findByRole("group", { name: "GPU #0" });
    const chip = within(gpu0).getByText("memory errors");
    expect(chip.getAttribute("title")).toBe("2 uncorrectable ECC errors since the driver loaded\n"
      + "A memory row remap is pending: reset the GPU when nothing runs on it");
    const gpu1 = screen.getByRole("group", { name: "GPU #1" });
    expect(within(gpu1).getByText("Xid 79").getAttribute("title")).toMatch(/^NVIDIA driver errors \(Xid\) in the last 7 days/);
    expect(within(gpu1).queryByText("memory errors")).toBeNull();
    expect(within(screen.getByRole("group", { name: "GPU #2" })).queryByText(/memory errors|Xid/)).toBeNull();
    cleanup();
    localStorage.setItem(LANG_KEY, "zh-TW");
    render(<MemoryRouter initialEntries={["/machines/1?tab=memory"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    expect(within(await screen.findByRole("group", { name: "GPU #0" })).getByText("記憶體錯誤")).toBeTruthy();
  });
});
