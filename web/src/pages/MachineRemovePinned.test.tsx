// @vitest-environment jsdom
// 1.7.3 (#533): removing a machine unpins the deployments pinned to it, and the question names them first.
import { cleanup, fireEvent, render, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";
import App from "../App";
import { AuthProvider } from "../auth";
import { openMore } from "../test/detail";
import machinesFixture from "../test/machines.json";
import { LANG_KEY } from "../i18n/lang";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };

function server(deployments: unknown[]) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
      : url === "/api/machines" ? machinesFixture
      : url === "/api/deployments" ? { deployments, server_time: "2026-12-24T00:00:00Z", can_manage: true, trials: [] }
      : url === "/api/machines/1" && init?.method === "DELETE" ? { ok: true, connection_closed: true, unpinned: [] }
      : undefined;
    return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function mount() {
  return render(<MemoryRouter initialEntries={["/machines/1"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.removeItem(LANG_KEY);
});

describe("removing a machine with pinned deployments", () => {
  it("FY-WEB-1355: the question names the deployments pinned to it, and only those", async () => {
    localStorage.setItem(LANG_KEY, "en");
    const fetch = server([
      { name: "chat-a", workload: { id: 11 }, pinned: { id: 1, name: "a100-box" } },
      { name: "chat-b", workload: { id: 12 }, pinned: { id: 2, name: "strix" } },
      { name: "chat-c", workload: { id: 13 }, pinned: null },
    ]);
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    mount();
    fireEvent.click(within(await openMore()).getByRole("menuitem", { name: "Remove" }));
    await waitFor(() => expect(confirm).toHaveBeenCalled());
    const question = confirm.mock.calls[0][0] as string;
    expect(question).toContain("placed automatically on another machine: chat-a.");
    expect(question).not.toContain("chat-b");
    expect(question).not.toContain("chat-c");
    expect(fetch.mock.calls.some(([u, i]) => u === "/api/machines/1" && (i as RequestInit | undefined)?.method === "DELETE")).toBe(false);
  });

  it("FY-WEB-1356: nothing pinned: the question says nothing about placing deployments", async () => {
    localStorage.setItem(LANG_KEY, "en");
    server([{ name: "chat-c", workload: { id: 13 }, pinned: null }]);
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    mount();
    fireEvent.click(within(await openMore()).getByRole("menuitem", { name: "Remove" }));
    await waitFor(() => expect(confirm).toHaveBeenCalled());
    expect(confirm.mock.calls[0][0]).not.toContain("placed automatically");
  });
});
