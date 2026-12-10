// @vitest-environment jsdom
// Usage, the request log and batches as one Usage page (#407): one menu entry, one tab row whose tabs are links to
// each part's own address, and the old addresses still open the same content (FY-WEB-1204 to 1206).
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const MIA = { ...OWNER, id: 2, username: "mia", role: "user", is_owner: false };
const TEAM = { id: 4, name: "ml", title: "Machine learning" };

const total = { id: "total", name: "Total", requests: 3, errors: 0, limited: 0, prompt_tokens: 1, completion_tokens: 2, tokens: 3,
  latency_avg_ms: 100, latency_p50_ms: 90, latency_p95_ms: 300, unpriced: 0, cached_tokens: 0, spilled: 0, cost_micros: 0 };
const NOW = Math.floor(Date.now() / 1000);
const BATCH = {
  id: "batch_aaa111", row_id: 7, endpoint: "/v1/chat/completions", model: "qwen3-4b", status: "completed", completion_window: "24h",
  created_at: NOW - 600, in_progress_at: NOW - 590, expires_at: NOW + 86000, finalizing_at: null, completed_at: NOW - 60, failed_at: null,
  expired_at: null, cancelling_at: null, cancelled_at: null, input_file_id: "file-in", output_file_id: null, error_file_id: null,
  errors: null, request_counts: { total: 2, completed: 2, failed: 0 }, usage: { input_tokens: 5, output_tokens: 9, total_tokens: 14 },
  metadata: null, key: { id: "k1", name: "evals", prefix: "fyk_abcd1234" }, user: { id: 2, username: "mia" }, team: null, progress: null,
  mine: true, output_file: null, error_file: null, waiting_for_window: false, window_opens_at: null, window_tz: null,
};

// A server where `teams` are the teams whose usage the person may see (every list answers the same, as the API does).
function server(user: Record<string, unknown>, teams: unknown[] = []) {
  const admin = user.role === "admin";
  const fetch = vi.fn(async (url: string) => {
    const body: unknown = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user }
      : url.startsWith("/api/advisor") ? { findings: [], counts: { error: 0, warning: 0, info: 0 } }
        : url.startsWith("/api/usage/series") ? { step: "day", split: "none", metric: "requests", from: "2026-12-10", to: "2026-12-10",
          periods: [{ start: "2026-12-10", end: "2026-12-10", partial: true }], series: [], total: [3], totals: { requests: 3 }, omitted: 0, everyone: false, is_admin: admin }
          : url.startsWith("/api/usage/gpu") ? { from: "2026-12-04", to: "2026-12-10", days: 7, group_by: "deployment", rows: [], total: { gpu_seconds: 0 } }
            : url.startsWith("/api/usage") ? { from: "2026-12-04", to: "2026-12-10", days: 7, group_by: "model", total, rows: [], everyone: false, is_admin: admin, teams }
              : url.startsWith("/api/budgets") ? { month: "2026-12", resets_at: "2027-01-01T00:00:00Z", everyone: false, is_admin: admin, providers: [], people: [], keys: [] }
                : url.startsWith("/api/requests?") ? { requests: [], next_before: null, everyone: false, team: null, teams, is_admin: admin,
                  settings: { enabled: true, retention_days: 7, ip: false }, not_logged: { dropped: 0, first_dropped_at: null, last_dropped_at: null }, unkeyed_not_logged: null }
                  : url.startsWith("/api/batches?") ? { batches: [BATCH], next_before: null, everyone: false, team: null, teams, is_admin: admin }
                    : url === "/api/batches/batch_aaa111" ? { batch: BATCH }
                      : url === "/api/teams" ? { teams }
                        : null;
    return new Response(JSON.stringify(body ?? {}), { status: body === null ? 404 : 200 });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname}{l.search}</div>;
}

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /><Where /></AuthProvider></MemoryRouter>);
}

const tabs = () => screen.getAllByRole("tab").map((t) => [t.textContent, t.getAttribute("href"), t.getAttribute("aria-selected")]);

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("Usage, Request log and Batches as one page (#407)", () => {
  it("FY-WEB-1204 the menu has one Usage entry, shown as the current one on Usage, the request log, batches and a batch", async () => {
    server(MIA);
    for (const [path, heading] of [["/usage", "Usage"], ["/requests?key=k1", "Request log"], ["/batches", "Batches"], ["/batches/batch_aaa111", "batch_aaa111"]]) {
      const view = mount(path);
      expect((await screen.findByRole("heading", { level: 1, name: heading })).textContent).toBe(heading);
      const nav = screen.getByRole("navigation", { name: "Main" });
      const top = within(nav).getAllByRole("link").filter((a) => !a.className.includes("only-narrow"));
      expect(top.map((a) => a.textContent)).toEqual(["Machines", "Serving", "Models", "Playground", "API keys", "Usage"]);
      expect(top.filter((a) => a.className === "active").map((a) => [a.textContent, a.getAttribute("href")])).toEqual([["Usage", "/usage"]]);
      view.unmount();
    }
  });

  it("FY-WEB-1205 one tab row on all three, each tab a link to its address, the open one selected; GPU hours only for those who had it", async () => {
    server(MIA);
    let view = mount("/usage");
    await screen.findByRole("tab", { name: "Overview" });
    const mine = (on: string) => [["Overview", "/usage"], ["Cost", "/usage?tab=cost"], ["Request log", "/requests"], ["Batches", "/batches"]]
      .map(([name, href]) => [name, href, String(name === on)]);
    expect(tabs()).toEqual(mine("Overview"));
    view.unmount();
    view = mount("/usage?tab=cost");
    expect((await screen.findByRole("tab", { name: "Cost" })).getAttribute("aria-selected")).toBe("true");
    expect(tabs()).toEqual(mine("Cost"));
    view.unmount();
    // An address with a tab this person does not have opens Overview.
    view = mount("/usage?tab=gpu");
    await screen.findByRole("tab", { name: "Overview" });
    expect(tabs()).toEqual(mine("Overview"));
    view.unmount();
    view = mount("/requests?model=qwen3-4b");
    expect(await screen.findByRole("tab", { name: "Request log" })).toBeTruthy();
    expect(tabs()).toEqual(mine("Request log"));
    view.unmount();
    view = mount("/batches");
    await screen.findByRole("link", { name: "batch_aaa111" });
    expect(tabs()).toEqual(mine("Batches"));
    view.unmount();
    // A batch's own page keeps its way back instead of the tab row.
    view = mount("/batches/batch_aaa111");
    expect(await screen.findByRole("link", { name: "All batches" })).toBeTruthy();
    expect(screen.queryByRole("tablist")).toBeNull();
    view.unmount();
    cleanup();

    // Admins (and operators) have GPU hours on every part; so does a team's manager, from the teams the page lists.
    for (const [user, teams] of [[OWNER, []], [MIA, [TEAM]]] as const) {
      server(user, [...teams]);
      for (const path of ["/usage", "/requests", "/batches"]) {
        const v = mount(path);
        expect(await screen.findByRole("tab", { name: "GPU hours" })).toBeTruthy();
        expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Overview", "Cost", "GPU hours", "Request log", "Batches"]);
        expect(screen.getByRole("tab", { name: "GPU hours" }).getAttribute("href")).toBe("/usage?tab=gpu");
        v.unmount();
      }
    }
  });

  it("FY-WEB-1206 clicking a tab opens that part at its own address", async () => {
    server(MIA);
    mount("/usage");
    await screen.findByRole("tab", { name: "Overview" });
    await act(async () => fireEvent.click(screen.getByRole("tab", { name: "Cost" })));
    expect(screen.getByTestId("where").textContent).toBe("/usage?tab=cost");
    expect(screen.getByRole("tab", { name: "Cost" }).getAttribute("aria-selected")).toBe("true");
    await act(async () => fireEvent.click(screen.getByRole("tab", { name: "Request log" })));
    expect(screen.getByTestId("where").textContent).toBe("/requests");
    expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe("Request log");
    await act(async () => fireEvent.click(screen.getByRole("tab", { name: "Batches" })));
    expect(screen.getByTestId("where").textContent).toBe("/batches");
    expect(await screen.findByRole("link", { name: "batch_aaa111" })).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("tab", { name: "Overview" })));
    expect(screen.getByTestId("where").textContent).toBe("/usage");
    expect(screen.getByRole("tab", { name: "Overview" }).getAttribute("aria-selected")).toBe("true");
  });
});
