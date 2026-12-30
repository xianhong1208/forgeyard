// @vitest-environment jsdom
// #681 and #682: one range and one grouping for the whole Usage page (tiles, chart and table), one set of filters on
// Cost, and the tiles' order (FY-WEB-1500 to 1504).
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import type { SeriesResponse } from "../lib/charts";
import type { UsageResponse } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
type Reply = { status: number; body?: unknown };

const ROW = { id: "chat", name: "chat", requests: 584_291, errors: 0, limited: 0, prompt_tokens: 390_741, completion_tokens: 193_550, tokens: 584_291,
  latency_avg_ms: 420, latency_p50_ms: 380, latency_p95_ms: 1900, cost_micros: 0, unpriced: 0 };

function usage(url: string, total: Partial<UsageResponse["total"]> = {}): UsageResponse {
  const q = new URLSearchParams(url.split("?")[1]);
  return { from: "2026-11-09", to: "2026-11-15", days: Number(q.get("days")), group_by: q.get("group") ?? "model",
    total: { ...ROW, id: "total", name: "Total", ...total }, rows: [ROW], everyone: false, is_admin: true };
}

// An answer of /api/usage/series with as many days as asked for, ending 2026-11-15.
function series(url: string): SeriesResponse {
  const q = new URLSearchParams(url.split("?")[1]);
  const n = Number(q.get("periods"));
  const days = Array.from({ length: n }, (_, i) => new Date(Date.UTC(2026, 10, 15 - (n - 1 - i))).toISOString().slice(0, 10));
  const values = days.map((_, i) => i + 1);
  return { step: "day", split: (q.get("split") ?? "none") as SeriesResponse["split"], metric: q.get("metric") ?? "requests", from: days[0], to: days[n - 1],
    periods: days.map((d, i) => ({ start: d, end: d, partial: i === n - 1 })), series: [{ id: "total", name: "Total", values, total: values.reduce((a, b) => a + b, 0) }],
    total: values, totals: { requests: 1 }, omitted: 0, everyone: false, is_admin: true };
}

const BUDGETS = { month: "2026-11", resets_at: "2026-12-01T00:00:00Z", is_admin: true, everyone: false, people: [], keys: [], providers: [] };

function server(total: Partial<UsageResponse["total"]> = {}) {
  const fetch = vi.fn(async (url: string) => {
    const r: Reply = url === "/api/auth/state" ? { status: 200, body: { needs_setup: false, registration: "off", user: OWNER } }
      : url.startsWith("/api/usage/series") ? { status: 200, body: series(url) }
      : url.startsWith("/api/usage") ? { status: 200, body: usage(url, total) }
      : url.startsWith("/api/budgets") ? { status: 200, body: BUDGETS }
      : { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const seriesCalls = (fetch: ReturnType<typeof server>) => fetch.mock.calls.map(([u]) => String(u)).filter((u) => u.startsWith("/api/usage/series"));
const lastSeries = (fetch: ReturnType<typeof server>) => new URLSearchParams(seriesCalls(fetch).at(-1)!.split("?")[1]);

function mount(path = "/usage") {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Usage: one range and one grouping for the page (#681)", () => {
  it("FY-WEB-1500 the page's range sets the days the chart draws: Today one day (said so), 7 and 30 days one point per day", async () => {
    const fetch = server();
    mount();
    await screen.findByRole("group", { name: /Requests per day/ });
    expect(lastSeries(fetch).get("step")).toBe("day");
    expect(lastSeries(fetch).get("periods")).toBe("7");                       // the page opens on 7 days
    expect(screen.getByText(/^The last 7 days, 2026-11-09 to 2026-11-15 \(UTC\), one point per day\./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Today" }));
    await waitFor(() => expect(lastSeries(fetch).get("periods")).toBe("1"));
    expect(await screen.findByText(/^Today, 2026-11-15 \(UTC\), as one point: usage is counted per day, not per hour\./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "30 days" }));
    await waitFor(() => expect(lastSeries(fetch).get("periods")).toBe("30"));
    expect(await screen.findByText(/^The last 30 days, 2026-10-17 to 2026-11-15 \(UTC\)/)).toBeTruthy();
    expect(seriesCalls(fetch).every((u) => u.includes("step=day&"))).toBe(true);
    // The chart has no range or bucket of its own.
    for (const name of ["Daily", "Weekly", "Monthly"]) expect(screen.queryByRole("button", { name })).toBeNull();
  });

  it("FY-WEB-1501 the page's grouping sets the chart's lines, on Overview and on Cost", async () => {
    const fetch = server();
    mount();
    await screen.findByRole("group", { name: /Requests per day, by model/ });
    expect(lastSeries(fetch).get("split")).toBe("model");
    expect(screen.queryByLabelText("Split by")).toBeNull();
    const pick = async (name: string, split: string) => {
      fireEvent.click(screen.getByRole("button", { name }));
      await waitFor(() => expect(lastSeries(fetch).get("split")).toBe(split));
    };
    await pick("Key", "key");
    await pick("Day", "none");                                                 // the chart is per day already: one line
    await pick("Source", "source");
    await pick("Local or cloud", "provider");                                  // the nearest split the series has
    fireEvent.click(screen.getByRole("tab", { name: "Cost" }));
    await waitFor(() => expect(lastSeries(fetch).get("metric")).toBe("cost_micros"));
    expect(lastSeries(fetch).get("split")).toBe("none");                       // Cost opens grouped by day
    await pick("Provider", "provider");
    await pick("Model", "model");
  });

  it("FY-WEB-1502 Cost has one set of filters; this month's budgets come after what the filters change", async () => {
    server();
    mount("/usage?tab=cost");
    const chart = (await screen.findByRole("heading", { name: "Cost over time" })).closest("section") as HTMLElement;
    expect(within(chart).queryAllByRole("combobox")).toHaveLength(0);
    expect(within(chart).queryAllByRole("button")).toHaveLength(0);
    expect(screen.getAllByRole("group", { name: "Period" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "7 days" })).toHaveLength(1);
    const table = await screen.findByRole("table", { name: /Cost by day/ });
    const budgets = await screen.findByRole("heading", { name: "Budgets this month" });
    expect(table.compareDocumentPosition(budgets) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(chart.compareDocumentPosition(budgets) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe("Usage tiles (#682)", () => {
  it("FY-WEB-1503 the first row: requests, errors, tokens, latency p50 and p95; the value apart from its detail line", async () => {
    server();
    mount();
    const main = await screen.findByLabelText("Totals");
    expect([...main.querySelectorAll("dt")].map((d) => d.textContent)).toEqual(["Requests", "Errors", "Tokens", "Latency p50", "Latency p95"]);
    const tokens = main.querySelectorAll("dd")[2];
    expect(tokens.firstChild?.textContent).toBe("584,291");
    expect(tokens.querySelector(".usage-detail")?.textContent).toBe("390,741 in · 193,550 out");
    expect(screen.queryByLabelText("Media and other totals")).toBeNull();      // nothing of the other units
  });

  it("FY-WEB-1504 media, speech, video, images and app traffic on a second row, each only with data", async () => {
    server({ media_items: 3, images: 2, kilopixels: 2048, busy_ms: 4000 });
    mount();
    const more = await screen.findByLabelText("Media and other totals");
    expect([...more.querySelectorAll("dt")].map((d) => d.textContent)).toEqual(["Media items", "Images"]);
    expect([...screen.getByLabelText("Totals").querySelectorAll("dt")].map((d) => d.textContent))
      .toEqual(["Requests", "Errors", "Tokens", "Latency p50", "Latency p95"]);
    expect(more.querySelectorAll("dd")[1].firstChild?.textContent).toBe("2");
  });
});
