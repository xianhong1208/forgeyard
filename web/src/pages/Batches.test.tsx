// @vitest-environment jsdom
// Batches (1.6.6, #192): the list and whose batches, one batch's lines, rate and estimate, input problems, results for
// its owner only, cancel, the admins' settings, the page in Traditional Chinese, and the request log's batch filter.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import { deployBody, editBody, editForm, emptyDeploy } from "../lib/models";
import type { BatchRow, BatchesResponse, Deployment, Recipe } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const MIA = { ...OWNER, id: 2, username: "mia", role: "user", is_owner: false };
type Reply = { status: number; body: unknown };

function server(user: Record<string, unknown>, route: (url: string, init?: RequestInit) => Reply | undefined) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state"
      ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : url.startsWith("/api/advisor") ? { status: 200, body: { findings: [], counts: { error: 0, warning: 0, info: 0 } } }
        : route(url, init) ?? { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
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

const NOW = Math.floor(Date.now() / 1000);
const batch = (over: Partial<BatchRow> = {}): BatchRow => ({
  id: "batch_aaa111", row_id: 7, endpoint: "/v1/chat/completions", model: "qwen3-4b", status: "in_progress", completion_window: "24h",
  created_at: NOW - 600, in_progress_at: NOW - 590, expires_at: NOW + 86000, finalizing_at: null, completed_at: null, failed_at: null,
  expired_at: null, cancelling_at: null, cancelled_at: null, input_file_id: "file-in", output_file_id: null, error_file_id: null,
  errors: null, request_counts: { total: 200, completed: 120, failed: 3 },
  usage: { input_tokens: 5000, output_tokens: 9000, total_tokens: 14000 }, metadata: { run: "nightly" },
  key: { id: "k1", name: "evals", prefix: "fyk_abcd1234" }, user: { id: 2, username: "mia" }, team: null,
  progress: { lines_per_minute: 12.5, estimated_end_at: NOW + 370 }, mine: true, output_file: null, error_file: null,
  waiting_for_window: false, window_opens_at: null, window_tz: null, ...over,
});
const page = (rows: BatchRow[], over: Partial<BatchesResponse> = {}): BatchesResponse => ({
  batches: rows, next_before: null, everyone: false, team: null, teams: [], is_admin: false, ...over,
});
const LINE = {
  id: 41, at: "2026-11-29T10:00:00Z", request_id: "01M8MCAXXMJT367D5NXZM4F3AH", source: "batch",
  key: { id: "k1", name: "evals", prefix: "fyk_abcd1234" }, team: null, user: { id: 2, username: "mia" },
  endpoint: "chat/completions", model: "qwen3-4b", deployment: { id: 3, name: "chat" }, machine: { id: 2, name: "gpu-box" },
  replica_id: 7, target: "local", target_name: null, tier: 0, spilled: null, stream: false, status: 200, error_code: null,
  prompt_tokens: 12, completion_tokens: 34, cached_tokens: 0, reasoning_tokens: 0, latency_ms: 1250, first_byte_ms: 80,
  wait_ms: 0, bytes_in: 2048, bytes_out: 4096, cost_micros: 0, batch_id: "batch_aaa111",
};
const SETTINGS = { settings: { retention_days: 7, storage_gb: 20, max_window_days: 7, run_window: null }, used_bytes: 3 * 1024 ** 3, max_retention_days: 30 };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("the batches page", () => {
  it("FY-WEB-1181 lists a person's batches with their lines, rate and estimate; no settings and no Everyone for a user", async () => {
    const fetch = server(MIA, (url) => {
      if (url.startsWith("/api/batches?")) return { status: 200, body: page([batch(), batch({ id: "batch_bbb222", status: "completed", progress: null, request_counts: { total: 10, completed: 10, failed: 0 } })]) };
      return undefined;
    });
    mount("/batches");
    const table = await screen.findByRole("table");
    expect(screen.getByText(/Batches sent with your API keys through \/v1\/batches/)).toBeTruthy();
    const [, first, second] = within(table).getAllByRole("row");
    expect(within(first).getByRole("link", { name: "batch_aaa111" }).getAttribute("href")).toBe("/batches/batch_aaa111");
    expect(within(first).getByText("qwen3-4b")).toBeTruthy();
    expect(within(first).getByText("evals")).toBeTruthy();
    expect(within(first).getByText("in progress")).toBeTruthy();
    expect(within(first).getByText("123 of 200")).toBeTruthy();
    expect(within(first).getByText(/12.5 lines\/min · ends around/)).toBeTruthy();
    expect(within(second).getByText("completed")).toBeTruthy();
    expect(within(second).getByText("10 of 10")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Everyone" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Batch settings" })).toBeNull();
    expect(fetch.mock.calls.some(([u]) => u === "/api/batches/settings")).toBe(false);
  });

  it("FY-WEB-1182 one batch: its lines, rate and end, the input file's problems, downloads for its owner, and cancel", async () => {
    let cancelled = false;
    const fetch = server(MIA, (url, init) => {
      if (url === "/api/batches/batch_aaa111/cancel" && init?.method === "POST") {
        cancelled = true;
        return { status: 200, body: { batch: batch({ status: "cancelling" }) } };
      }
      if (url === "/api/batches/batch_aaa111") return { status: 200, body: { batch: batch({
        status: cancelled ? "cancelling" : "in_progress",
        errors: { object: "list", data: [{ code: "invalid_model", message: "Line 4 names another model.", line: 4 }] },
        error_file: { id: "file-err", bytes: 2048, lines: 3, expires_at: NOW + 7 * 86400, kept: true },
      }) } };
      return undefined;
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mount("/batches/batch_aaa111");
    await screen.findByRole("heading", { name: "batch_aaa111" });
    const lines = screen.getByRole("region", { name: "Lines" });
    expect(within(lines).getByText("200")).toBeTruthy();
    expect(within(lines).getByText("120")).toBeTruthy();
    expect(within(lines).getByText("3")).toBeTruthy();
    expect(within(lines).getByText("77")).toBeTruthy();               // not run yet
    expect(within(lines).getByText(/12.5 lines a minute over the last 5 minutes/)).toBeTruthy();
    expect(within(lines).getByText(/At this rate it ends around/)).toBeTruthy();
    const problems = screen.getByRole("region", { name: "Problems found in the input file" });
    expect(within(problems).getByText("invalid_model")).toBeTruthy();
    const files = screen.getByRole("region", { name: "Results" });
    expect(within(files).getByText("Made when the batch ends.")).toBeTruthy();       // the output file, not yet
    expect(within(files).getByRole("link", { name: "Download" }).getAttribute("href")).toBe("/api/batches/batch_aaa111/errors");
    expect(screen.getByRole("link", { name: "Its requests in the request log" }).getAttribute("href")).toBe("/requests?batch=batch_aaa111");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Cancel batch" })));
    expect(window.confirm).toHaveBeenCalled();
    await screen.findByText("Cancelling: lines in flight finish first.");
    expect(fetch.mock.calls.filter(([u, i]) => u === "/api/batches/batch_aaa111/cancel" && (i as RequestInit)?.method === "POST")).toHaveLength(1);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Cancel batch" })).toBeNull());
  });

  it("FY-WEB-1183 someone else's batch (an admin's view, a team key's): no download, and why", async () => {
    server(OWNER, (url) => {
      if (url === "/api/batches/batch_aaa111") return { status: 200, body: { batch: batch({ status: "completed", progress: null, mine: false,
        output_file: { id: "file-out", bytes: 4096, lines: 200, expires_at: NOW + 86400, kept: true } }) } };
      if (url === "/api/batches/batch_team") return { status: 200, body: { batch: batch({ id: "batch_team", status: "completed", progress: null, mine: false, user: null,
        team: { id: 4, name: "ml", title: "Machine learning" }, output_file: { id: "file-t", bytes: 10, lines: 1, expires_at: NOW + 86400, kept: true } }) } };
      return undefined;
    });
    const view = mount("/batches/batch_aaa111");
    const files = await screen.findByRole("region", { name: "Results" });
    expect(within(files).getByText(/only the person whose API key made the batch can download them/)).toBeTruthy();
    expect(within(files).queryByRole("link", { name: "Download" })).toBeNull();
    expect(within(files).getByText("200 lines · 4 KiB")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Its requests in the request log" }).getAttribute("href")).toBe("/requests?everyone=true&batch=batch_aaa111");
    view.unmount();
    mount("/batches/batch_team");
    const team = await screen.findByRole("region", { name: "Results" });
    expect(within(team).getByText(/A team key made this batch/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Its requests in the request log" }).getAttribute("href")).toBe("/requests?team=ml&batch=batch_team");
  });

  it("FY-WEB-1184 admins: Everyone and a team in the address; the settings save retention, storage, longest window and a run window", async () => {
    const puts: unknown[] = [];
    server(OWNER, (url, init) => {
      if (url.startsWith("/api/batches?")) return { status: 200, body: page([batch()], { is_admin: true, everyone: url.includes("everyone=true"), teams: [{ id: 4, name: "ml", title: "Machine learning" }] }) };
      if (url === "/api/batches/settings" && init?.method === "PUT") {
        puts.push(JSON.parse(String(init.body)));
        return { status: 200, body: SETTINGS };
      }
      if (url === "/api/batches/settings") return { status: 200, body: SETTINGS };
      return undefined;
    });
    mount("/batches");
    await screen.findByRole("table");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Everyone" })));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/batches?everyone=true"));
    fireEvent.change(screen.getByLabelText("Team"), { target: { value: "ml" } });
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/batches?team=ml"));
    const box = await screen.findByRole("region", { name: "Batch settings" });
    expect(within(box).getByText(/^3 GiB in use now/)).toBeTruthy();
    expect(within(box).getByText("Batch lines may start at any time.")).toBeTruthy();
    fireEvent.change(within(box).getByLabelText("Keep batch files for (days)"), { target: { value: "14" } });
    fireEvent.click(within(box).getByRole("button", { name: "Set hours" }));
    fireEvent.change(within(box).getByLabelText("From: hour"), { target: { value: "22" } });
    fireEvent.change(within(box).getByLabelText("Until: hour"), { target: { value: "06" } });
    fireEvent.change(within(box).getByLabelText("Until: minute"), { target: { value: "30" } });
    fireEvent.change(within(box).getByLabelText("Time zone"), { target: { value: "Asia/Taipei" } });
    await act(async () => fireEvent.click(within(box).getByRole("button", { name: "Save" })));
    await within(box).findByText("Batch settings saved.");
    expect(puts).toEqual([{ retention_days: 14, storage_gb: 20, max_window_days: 7, run_window: { start: "22:00", end: "06:30", tz: "Asia/Taipei" } }]);
  });

  it("FY-WEB-1188 the run window by click: 24-hour selects in 15-minute steps, presets, Any time, and the window in words", async () => {
    const puts: unknown[] = [];
    const saved = { ...SETTINGS, settings: { ...SETTINGS.settings, run_window: { start: "09:00", end: "17:10", tz: "UTC" } } };
    server(OWNER, (url, init) => {
      if (url.startsWith("/api/batches?")) return { status: 200, body: page([], { is_admin: true }) };
      if (url === "/api/batches/settings" && init?.method === "PUT") {
        puts.push(JSON.parse(String(init.body)));
        return { status: 200, body: saved };
      }
      if (url === "/api/batches/settings") return { status: 200, body: saved };
      return undefined;
    });
    mount("/batches");
    const box = await screen.findByRole("region", { name: "Batch settings" });
    expect(within(box).getByText("Batch lines start between 09:00 and 17:10 (UTC): 8.17 h a day.")).toBeTruthy();
    const hours = within(box).getByLabelText("From: hour") as HTMLSelectElement;
    expect([...hours.options].map((o) => o.value)).toEqual(Array.from({ length: 24 }, (_, i) => String(i).padStart(2, "0")));
    const minutes = (label: string) => [...(within(box).getByLabelText(label) as HTMLSelectElement).options].map((o) => o.value);
    expect(minutes("From: minute")).toEqual(["00", "15", "30", "45"]);
    expect(minutes("Until: minute")).toEqual(["00", "10", "15", "30", "45"]);   // a stored minute off the steps stays
    expect(within(box).queryByRole("textbox", { name: "From" })).toBeNull();     // nothing to type, no AM/PM
    fireEvent.click(within(box).getByRole("button", { name: "Nights 20:00–08:00" }));
    expect(within(box).getByRole("button", { name: "Nights 20:00–08:00" }).getAttribute("aria-pressed")).toBe("true");
    expect(within(box).getByText(/^Batch lines start between 20:00 and 08:00 \(UTC\), overnight: 12 h a day\./)).toBeTruthy();
    expect(within(box).getByText("Not saved yet.")).toBeTruthy();
    fireEvent.change(within(box).getByLabelText("Until: minute"), { target: { value: "30" } });
    expect(within(box).getByRole("button", { name: "Nights 20:00–08:00" }).getAttribute("aria-pressed")).toBe("false");
    await act(async () => fireEvent.click(within(box).getByRole("button", { name: "Save" })));
    fireEvent.click(within(box).getByRole("button", { name: "Any time" }));
    expect(within(box).queryByLabelText("From: hour")).toBeNull();
    expect(within(box).getByText(/^Batch lines may start at any time\./)).toBeTruthy();
    await act(async () => fireEvent.click(within(box).getByRole("button", { name: "Save" })));
    expect(puts).toEqual([
      { retention_days: 7, storage_gb: 20, max_window_days: 7, run_window: { start: "20:00", end: "08:30", tz: "UTC" } },
      { retention_days: 7, storage_gb: 20, max_window_days: 7, run_window: null },
    ]);
  });

  it("FY-WEB-1189 a batch waiting for the run window says when it opens, on the window's clock and the viewer's, on the list and the detail", async () => {
    const zone = (tz: string) => {
      const real = Intl.DateTimeFormat.prototype.resolvedOptions;
      vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockImplementation(function (this: Intl.DateTimeFormat) {
        return { ...real.call(this), timeZone: tz };
      });
    };
    const opens = Date.UTC(2026, 11, 3, 12, 0) / 1000;                       // 20:00 in Taipei, 12:00 UTC
    const waiting = batch({ waiting_for_window: true, window_opens_at: opens, window_tz: "Asia/Taipei", request_counts: { total: 5, completed: 0, failed: 0 }, progress: null });
    const done = batch({ id: "batch_bbb222", status: "completed", progress: null });
    server(MIA, (url) => {
      if (url.startsWith("/api/batches?")) return { status: 200, body: page([waiting, done]) };
      if (url === "/api/batches/batch_aaa111") return { status: 200, body: { batch: waiting } };
      return undefined;
    });
    zone("UTC");
    mount("/batches");
    const table = await screen.findByRole("table");
    const [, first, second] = within(table).getAllByRole("row");
    expect(within(first).getByText("Waiting for the run window: it opens at 20:00 (Asia/Taipei), 12:00 your time.")).toBeTruthy();
    expect(within(second).queryByText(/Waiting for the run window/)).toBeNull();
    cleanup();
    vi.restoreAllMocks();
    zone("Asia/Taipei");
    mount("/batches/batch_aaa111");
    await screen.findByRole("heading", { name: "batch_aaa111" });
    expect(screen.getByText("Waiting for the run window: it opens at 20:00 (Asia/Taipei).")).toBeTruthy();
    expect(screen.getByText(/this batch starts its lines then/)).toBeTruthy();
  });

  it("FY-WEB-1185 in Traditional Chinese", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    server(MIA, (url) => {
      if (url.startsWith("/api/batches?")) return { status: 200, body: page([batch()]) };
      return undefined;
    });
    mount("/batches");
    const table = await screen.findByRole("table");
    expect(screen.getByRole("heading", { name: "批次" })).toBeTruthy();
    expect(within(table).getByText("執行中")).toBeTruthy();
    expect(within(table).getByText("123 / 200")).toBeTruthy();
    expect(within(table).getByText(/每分鐘 12.5 行/)).toBeTruthy();
    cleanup();
    server(MIA, (url) => {
      if (url.startsWith("/api/batches?")) return { status: 200, body: page([batch({ waiting_for_window: true, window_opens_at: Date.UTC(2026, 11, 3, 12, 0) / 1000, window_tz: "UTC" })]) };
      return undefined;
    });
    mount("/batches");
    expect(await screen.findByText(/^等待執行時段：12:00（UTC）開始/)).toBeTruthy();
  });

  it("FY-WEB-1186 the request log filters by batch, and a batch line's row links to its batch", async () => {
    const fetch = server(MIA, (url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: { requests: [LINE], next_before: null, everyone: false, team: null, teams: [], is_admin: false,
        settings: { enabled: true, retention_days: 7, ip: false }, not_logged: { dropped: 0, first_dropped_at: null, last_dropped_at: null }, unkeyed_not_logged: null } };
      if (url.startsWith("/api/keys")) return { status: 200, body: { keys: [], is_admin: false } };
      if (url === "/api/deployments") return { status: 200, body: { deployments: [], server_time: "2026-11-29T10:00:00Z", can_manage: true } };
      if (url === "/api/machines") return { status: 200, body: { machines: [], server_time: "2026-11-29T10:00:00Z" } };
      return undefined;
    });
    mount("/requests");
    const table = await screen.findByRole("table");
    await act(async () => fireEvent.click(within(table).getByRole("button", { name: /Details/ })));
    expect(within(table).getByText("A batch (an API key)")).toBeTruthy();
    expect(within(table).getByRole("link", { name: "batch_aaa111" }).getAttribute("href")).toBe("/batches/batch_aaa111");
    fireEvent.change(screen.getByLabelText("Batch"), { target: { value: "batch_aaa111" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Apply" })));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/requests?batch=batch_aaa111"));
    const asked = fetch.mock.calls.map(([u]) => u as string).filter((u) => u.startsWith("/api/requests?"));
    expect(new URLSearchParams(asked[asked.length - 1].split("?")[1]).get("batch")).toBe("batch_aaa111");
  });

  it("FY-WEB-1187 the deployment form's batch_max_inflight: empty is no cap (null on a change, left out on a new one), 0 runs none", () => {
    const recipe = { name: "llama-cpp", params: {}, tasks: ["chat"] } as unknown as Recipe;
    const dep = (params: Record<string, unknown>) => ({ params, workload: { replica_list: [], spec: { replicas: 1, machine_id: null } } }) as unknown as Deployment;
    expect(editForm(dep({ gpus: 0, batch_max_inflight: 4 }), recipe).batchMax).toBe("4");
    expect(editForm(dep({ gpus: 0 }), recipe).batchMax).toBe("");
    const f = editForm(dep({ gpus: 0 }), recipe);
    expect((editBody({ ...f, batchMax: "0" }, recipe).params as Record<string, unknown>).batch_max_inflight).toBe(0);
    expect((editBody({ ...f, batchMax: " " }, recipe).params as Record<string, unknown>).batch_max_inflight).toBeNull();
    expect((deployBody({ ...emptyDeploy(), batchMax: "8" }, recipe).params as Record<string, unknown>).batch_max_inflight).toBe(8);
    expect("batch_max_inflight" in (deployBody(emptyDeploy(), recipe).params as Record<string, unknown>)).toBe(false);
  });
});
