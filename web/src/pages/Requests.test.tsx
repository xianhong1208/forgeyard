// @vitest-environment jsdom
// The request log's page (1.6.3, #40): rows newest first and older pages, the filter in the address and in the API
// query, a row's every field with its links, finding a request by its id, the dropped and off lines, the download
// links, the admins' settings, and the "Recent requests" links from a key, a deployment, a machine and a team.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import { requestsLink } from "../lib/requests";
import type { RequestRow, RequestsResponse } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const MIA = { ...OWNER, id: 2, username: "mia", role: "user", is_owner: false };
type Reply = { status: number; body: unknown };

function server(user: Record<string, unknown>, route: (url: string, init?: RequestInit) => Reply | undefined) {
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
  return <div data-testid="where">{l.pathname}{l.search}</div>;
}

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /><Where /></AuthProvider></MemoryRouter>);
}

const RID = "01M8MCAXXMJT367D5NXZM4F3AH";
const row = (over: Partial<RequestRow> = {}): RequestRow => ({
  id: 41, at: "2026-11-29T10:00:00Z", request_id: RID, source: "api",
  key: { id: "k1", name: "laptop", prefix: "fyk_abcd1234" }, team: null, user: { id: 1, username: "owner" },
  endpoint: "chat/completions", model: "qwen3-4b", deployment: { id: 3, name: "chat" }, machine: { id: 2, name: "gpu-box" },
  replica_id: 7, target: "local", target_name: null, tier: 0, spilled: null, stream: true, status: 200, error_code: null,
  prompt_tokens: 12, completion_tokens: 34, cached_tokens: 5, reasoning_tokens: 0, latency_ms: 1250, first_byte_ms: 80,
  wait_ms: 0, bytes_in: 2048, bytes_out: 4096, cost_micros: 0, ip: null, ...over,
});
const page = (rows: RequestRow[], over: Partial<RequestsResponse> = {}): RequestsResponse => ({
  requests: rows, next_before: null, everyone: false, team: null, teams: [], is_admin: false,
  settings: { enabled: true, retention_days: 7, ip: false }, not_logged: { dropped: 0, first_dropped_at: null, last_dropped_at: null },
  unkeyed_not_logged: null, ...over,
});
const lists = (url: string): Reply | undefined => {
  if (url.startsWith("/api/keys")) return { status: 200, body: { keys: [{ id: "k1", name: "laptop", prefix: "fyk_abcd1234", status: "active", user: { id: 1, username: "owner" }, team: null }], is_admin: false } };
  if (url === "/api/deployments") return { status: 200, body: { deployments: [{ id: 3, name: "chat", served_name: "qwen3-4b" }], server_time: "2026-11-29T10:00:00Z", can_manage: true } };
  if (url === "/api/machines") return { status: 200, body: { machines: [{ id: 2, name: "gpu-box" }], server_time: "2026-11-29T10:00:00Z" } };
  if (url.startsWith("/api/advisor")) return { status: 200, body: { findings: [], counts: { error: 0, warning: 0, info: 0 } } };
  return undefined;
};
const listCalls = (fetch: ReturnType<typeof server>) =>
  fetch.mock.calls.map(([u]) => u as string).filter((u) => u.startsWith("/api/requests?")).map((u) => new URLSearchParams(u.split("?")[1]));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("the requests page", () => {
  it("FY-WEB-1060 lists a person's rows newest first, what each was and how it ended, and pages to older ones", async () => {
    const older = row({ id: 12, request_id: "01M8MCAXXMJT367D5NXZM4F3A0", model: "embed", status: 503, error_code: "local_busy",
      spilled: "busy", deployment: null, machine: null, target: "pm:9", key: null, source: "console" });
    const fetch = server(MIA, (url) => {
      if (url.startsWith("/api/requests?") && url.includes("before=41")) return { status: 200, body: page([older]) };
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row({ user: { id: 2, username: "mia" } })], { next_before: 41 }) };
      return lists(url);
    });
    mount("/requests");
    const table = await screen.findByRole("table");
    expect(screen.getByText(/Your requests through the gateway and the Playground, one row each, kept for 7 days/)).toBeTruthy();
    const first = within(table).getAllByRole("row")[1];
    expect(within(first).getByText("qwen3-4b")).toBeTruthy();
    expect(within(first).getByText("laptop")).toBeTruthy();
    expect(within(first).getByText("chat · gpu-box")).toBeTruthy();
    expect(within(first).getByText("200")).toBeTruthy();
    expect(within(first).getByText("12 → 34")).toBeTruthy();
    expect(within(first).getByText("1.3 s")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Older requests" })));
    const second = await within(table).findByText("embed");
    const r2 = second.closest("tr")!;
    expect(within(r2).getByText("Playground")).toBeTruthy();
    expect(within(r2).getByText("local_busy")).toBeTruthy();
    expect(within(r2).getByText("Spilled: busy")).toBeTruthy();
    expect(within(r2).getByText("a deleted provider model (#9)")).toBeTruthy();   // its provider model was deleted
    expect(screen.queryByRole("button", { name: "Older requests" })).toBeNull();
    expect(listCalls(fetch).map((q) => q.get("before"))).toEqual([null, "41"]);
    expect(screen.queryByRole("region", { name: "Request log settings" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Settings" })).toBeNull();
    expect(fetch.mock.calls.some(([u]) => u === "/api/requests/settings")).toBe(false);
  });

  it("FY-WEB-1207 asks for 50 rows at a time, the first page and each older one", async () => {
    const fetch = server(MIA, (url) => {
      if (url.startsWith("/api/requests?") && url.includes("before=41")) return { status: 200, body: page([row({ id: 12 })]) };
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row()], { next_before: 41 }) };
      return lists(url);
    });
    mount("/requests?model=qwen3-4b");
    await screen.findByRole("table");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Older requests" })));
    await waitFor(() => expect(listCalls(fetch)).toHaveLength(2));
    expect(listCalls(fetch).map((q) => [q.get("limit"), q.get("before"), q.get("model")])).toEqual([["50", null, "qwen3-4b"], ["50", "41", "qwen3-4b"]]);
    // The download is the whole filter, not one page.
    expect(screen.getByRole("link", { name: "Download CSV" }).getAttribute("href")).toBe("/api/requests/download?model=qwen3-4b&format=csv");
  });

  it("FY-WEB-1208 the log's settings open from a button by the page title, for admins, and close again", async () => {
    const settings = { enabled: false, retention_days: 7, ip: false };
    const fetch = server(OWNER, (url) => {
      if (url === "/api/requests/settings") return { status: 200, body: { settings, max_retention_days: 365 } };
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row()], { is_admin: true, settings }) };
      return lists(url);
    });
    mount("/requests");
    await screen.findByRole("table");
    const open = await screen.findByRole("button", { name: "Settings" });
    expect(open.closest(".page-header")).toBeTruthy();
    expect(open.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByText("The request log is off: new requests are not recorded. Turn it on under Settings, next to the page title.")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Request log settings" })).toBeNull();
    expect(fetch.mock.calls.some(([u]) => u === "/api/requests/settings")).toBe(false);
    fireEvent.click(open);
    const panel = await screen.findByRole("region", { name: "Request log settings" });
    expect(open.getAttribute("aria-expanded")).toBe("true");
    // Above the rows, not under them.
    expect(panel.compareDocumentPosition(screen.getByRole("table")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect((within(panel).getByLabelText(/Keep a request log/) as HTMLInputElement).checked).toBe(false);
    fireEvent.click(within(panel).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("region", { name: "Request log settings" })).toBeNull();
    expect(open.getAttribute("aria-expanded")).toBe("false");
  });

  it("FY-WEB-1061 the filter goes into the address and the API query; Everyone and a person for admins; Clear keeps whose", async () => {
    const fetch = server(OWNER, (url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row()], { is_admin: true, everyone: url.includes("everyone=true") }) };
      if (url === "/api/requests/settings") return { status: 200, body: { settings: { enabled: true, retention_days: 7, ip: false }, max_retention_days: 365 } };
      return lists(url);
    });
    mount("/requests");
    await screen.findByRole("table");
    expect(screen.queryByLabelText("Person")).toBeNull();          // your own rows: no person to pick
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Everyone" })));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/requests?everyone=true"));
    await screen.findByLabelText("Person");
    await waitFor(() => expect(screen.getByRole("option", { name: "chat" })).toBeTruthy());
    fireEvent.change(screen.getByLabelText("Period"), { target: { value: "1h" } });
    fireEvent.change(screen.getByLabelText("Deployment"), { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "errors" } });
    fireEvent.change(screen.getByLabelText("Person"), { target: { value: "mia" } });
    fireEvent.change(screen.getByLabelText("Error code"), { target: { value: "local_busy" } });
    const before = Date.now();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Apply" })));
    const where = new URLSearchParams(screen.getByTestId("where").textContent!.split("?")[1]);
    expect(Object.fromEntries(where)).toEqual({ everyone: "true", period: "1h", deployment: "3", errors: "true", user: "mia", error_code: "local_busy" });
    await waitFor(() => expect(listCalls(fetch).at(-1)?.get("deployment")).toBe("3"));
    const q = listCalls(fetch).at(-1)!;
    expect([q.get("everyone"), q.get("errors"), q.get("user"), q.get("error_code"), q.get("status"), q.get("period")])
      .toEqual(["true", "true", "mia", "local_busy", null, null]);
    const since = Date.parse(q.get("since")!);
    expect(since).toBeGreaterThan(before - 3600_000 - 60_000);
    expect(since).toBeLessThanOrEqual(Date.now() - 3600_000 + 60_000);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Clear the filter" })));
    expect(screen.getByTestId("where").textContent).toBe("/requests?everyone=true");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Mine" })));
    expect(screen.getByTestId("where").textContent).toBe("/requests");
  });

  it("FY-WEB-1072 a person filter left in the address of your own rows (where it is hidden) is dropped when you apply", async () => {
    const fetch = server(MIA, (url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row()]) };
      return lists(url);
    });
    mount("/requests?user=someone&model=qwen3-4b");
    await screen.findByRole("table");
    expect(screen.queryByLabelText("Person")).toBeNull();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Apply" })));
    expect(screen.getByTestId("where").textContent).toBe("/requests?model=qwen3-4b");
    await waitFor(() => expect(listCalls(fetch).at(-1)?.get("user")).toBeNull());
  });

  it("FY-WEB-1062 a row's details: every field, the id to copy, and links to its key, team, deployment and machine", async () => {
    server(OWNER, (url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row({ team: { id: 4, name: "ml", title: "Machine learning" }, ip: "10.0.0.9", tier: 1, spilled: "too_long", target: "local" })], { is_admin: true }) };
      if (url === "/api/requests/settings") return { status: 200, body: { settings: { enabled: true, retention_days: 7, ip: true }, max_retention_days: 365 } };
      return lists(url);
    });
    mount("/requests");
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    const detail = document.getElementById("req-detail-41")!;
    expect(within(detail).getByLabelText("Request id (X-Request-Id)").textContent).toBe(RID);
    expect(within(detail).getByRole("button", { name: "Copy" })).toBeTruthy();
    expect(within(detail).getByRole("link", { name: "laptop" }).getAttribute("href")).toBe("/keys");
    expect(within(detail).getByRole("link", { name: "Machine learning" }).getAttribute("href")).toBe("/teams/ml");
    expect(within(detail).getByRole("link", { name: "chat" }).getAttribute("href")).toBe("/serving/3");
    expect(within(detail).getByRole("link", { name: "gpu-box" }).getAttribute("href")).toBe("/machines/2");
    for (const text of ["/v1/chat/completions", "#7", "Tier 2 of the route", "too_long", "Yes", "12 in · 34 out · 5 cached · 0 reasoning",
      "1.3 s in all · first byte after 80 ms · waited 0 ms", "None (answered locally)", "10.0.0.9"]) {
      expect(within(detail).getByText(text)).toBeTruthy();
    }
    expect(within(detail).getByText("Spilled: too long")).toBeTruthy();
  });

  it("FY-WEB-1063 finding a request id asks for it in upper case and shows it; unknown and malformed ids say why", async () => {
    const fetch = server(MIA, (url) => {
      if (url === `/api/requests/${RID}`) return { status: 200, body: { request: row({ model: "found-model" }), settings: { enabled: true, retention_days: 3, ip: false } } };
      if (url === "/api/requests/01M8MCAXXMJT367D5NXZM4F3A9") return { status: 404, body: { detail: { code: "request_not_found", message: "No request." } } };
      if (url.startsWith("/api/requests/NOPE")) return { status: 422, body: { detail: { code: "bad_request_id", message: "Bad." } } };
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([], { settings: { enabled: true, retention_days: 3, ip: false } }) };
      return lists(url);
    });
    mount("/requests");
    await screen.findByText(/No requests match/);
    const box = screen.getByLabelText("Find a request id");
    fireEvent.change(box, { target: { value: ` ${RID.toLowerCase()} ` } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Find" })));
    expect(await screen.findByText("found-model")).toBeTruthy();
    expect(screen.getByTestId("where").textContent).toBe(`/requests?id=${RID}`);
    expect(screen.queryByText("Client address")).toBeNull();     // not an admin
    fireEvent.change(box, { target: { value: "01M8MCAXXMJT367D5NXZM4F3A9" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Find" })));
    expect(await screen.findByText("No request with this id that you may see. Rows are kept for 3 days.")).toBeTruthy();
    expect(screen.queryByText("found-model")).toBeNull();
    fireEvent.change(box, { target: { value: "nope" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Find" })));
    expect(await screen.findByText(/That is not a request id/)).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Close" })));
    expect(screen.getByTestId("where").textContent).toBe("/requests");
    expect(fetch.mock.calls.filter(([u]) => String(u).startsWith("/api/requests/0")).length).toBe(2);
  });

  it("FY-WEB-1064 rows the queue dropped and a log that is off are said; the download links carry the filter", async () => {
    server(MIA, (url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row()], {
        settings: { enabled: false, retention_days: 7, ip: false },
        not_logged: { dropped: 120, first_dropped_at: "2026-11-29T09:00:00Z", last_dropped_at: "2026-11-29T09:05:00Z" } }) };
      return lists(url);
    });
    mount("/requests?model=qwen3-4b&status=503");
    await screen.findByRole("table");
    expect(screen.getByText(/^120 requests between .+ and .+ were not logged because the database could not keep up/)).toBeTruthy();
    expect(screen.getByText(/The request log is off: new requests are not recorded. An admin can turn it on./)).toBeTruthy();
    const csv = new URL(screen.getByRole("link", { name: "Download CSV" }).getAttribute("href")!, "http://x");
    const jsonl = new URL(screen.getByRole("link", { name: "Download JSON lines" }).getAttribute("href")!, "http://x");
    expect(csv.pathname).toBe("/api/requests/download");
    expect(Object.fromEntries(csv.searchParams)).toEqual({ model: "qwen3-4b", status: "503", format: "csv" });
    expect(jsonl.searchParams.get("format")).toBe("jsonl");
    expect(screen.getByText(/at most 100,000 of them. Every download is in the audit log/)).toBeTruthy();
  });

  it("FY-WEB-1065 an admin changes the log's settings: only what the form holds is sent, and the page reloads", async () => {
    let settings = { enabled: true, retention_days: 7, ip: false };
    const fetch = server(OWNER, (url, init) => {
      if (url === "/api/requests/settings" && init?.method === "PUT") {
        settings = JSON.parse(String(init.body));
        return { status: 200, body: { settings, max_retention_days: 365 } };
      }
      if (url === "/api/requests/settings") return { status: 200, body: { settings, max_retention_days: 365 } };
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([], { is_admin: true, settings }) };
      return lists(url);
    });
    mount("/requests");
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    const panel = await screen.findByRole("region", { name: "Request log settings" });
    const save = within(panel).getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(within(panel).getByLabelText("Keep rows for (days)"), { target: { value: "30" } });
    fireEvent.click(within(panel).getByLabelText(/Keep the client's address/));
    await act(async () => fireEvent.click(save));
    const puts = fetch.mock.calls.filter(([, i]) => i?.method === "PUT").map(([u, i]) => [u, JSON.parse(String(i!.body))]);
    expect(puts).toEqual([["/api/requests/settings", { enabled: true, retention_days: 30, ip: true }]]);
    expect(await within(panel).findByText("Request log settings saved.")).toBeTruthy();
    await waitFor(() => expect(screen.getByText(/kept for 30 days\. Never/)).toBeTruthy());
  });

  it("FY-WEB-1066 Recent requests links: admins see everyone's rows of it, a team key's people the team's", () => {
    expect(requestsLink({ key: "k1" }, { admin: true, team: "ml" })).toBe("/requests?everyone=true&key=k1");
    expect(requestsLink({ key: "k1" }, { team: "ml" })).toBe("/requests?team=ml&key=k1");
    expect(requestsLink({ deployment: 3 })).toBe("/requests?deployment=3");
    expect(requestsLink({}, { team: "ml" })).toBe("/requests?team=ml");
  });

  it("FY-WEB-1067 a link with a key or a deployment the lists do not hold still filters by it, and says so", async () => {
    const fetch = server(OWNER, (url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row()], { is_admin: true, everyone: true }) };
      if (url === "/api/requests/settings") return { status: 200, body: { settings: { enabled: true, retention_days: 7, ip: false }, max_retention_days: 365 } };
      return lists(url);
    });
    mount("/requests?everyone=true&key=someone-elses&deployment=99");
    await screen.findByRole("table");
    const q = listCalls(fetch)[0];
    expect([q.get("everyone"), q.get("key"), q.get("deployment")]).toEqual(["true", "someone-elses", "99"]);
    await waitFor(() => expect((screen.getByLabelText("API key") as HTMLSelectElement).selectedOptions[0].textContent).toBe("The key in the link"));
    expect((screen.getByLabelText("Deployment") as HTMLSelectElement).selectedOptions[0].textContent).toBe("#99 (from the link)");
    expect(fetch.mock.calls.some(([u]) => u === "/api/keys?all=true")).toBe(true);
  });

  it("FY-WEB-1068 in Traditional Chinese: the menu, the tab, the title, the lead and the filter read in Taiwan's words", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    server(MIA, (url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row({ spilled: "busy" })]) };
      return lists(url);
    });
    mount("/requests");
    await screen.findByRole("table");
    const nav = screen.getByRole("navigation", { name: "主選單" });
    expect(within(nav).getByRole("link", { name: "用量" }).className).toBe("active");
    expect(screen.getByRole("tab", { name: "請求紀錄" }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("請求紀錄");
    expect(screen.getByText("你經由閘道和試用區送出的請求，每個請求一列，保留 7 天。絕不記錄提示內容或回應。")).toBeTruthy();
    expect(screen.getByText("溢出：忙碌中")).toBeTruthy();
    expect(screen.getByRole("button", { name: "套用" })).toBeTruthy();
    expect(screen.getByLabelText("用請求 ID 尋找")).toBeTruthy();
    expect(screen.getByRole("link", { name: "下載 CSV" })).toBeTruthy();
  });
});

describe("requests refused before a key was checked (1.6.3)", () => {
  const keyless = row({ id: 52, key: null, team: null, user: { id: 0, username: null }, model: "", endpoint: "", deployment: null,
    machine: null, replica_id: null, tier: null, stream: false, status: 401, error_code: "invalid_api_key", prompt_tokens: 0,
    completion_tokens: 0, first_byte_ms: null, bytes_in: 0, bytes_out: 120 });
  const over = { not_logged: 940, first_at: "2026-11-29T09:00:05Z", last_at: "2026-11-29T09:00:59Z", per_minute: 60,
    minutes: [{ minute: "2026-11-29T09:00:00Z", not_logged: 940 }] };

  it("FY-WEB-1073 an admin sees such a row as no key and no person, the line of those not logged, and filters by no key", async () => {
    const fetch = server(OWNER, (url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([keyless], { is_admin: true, everyone: true, unkeyed_not_logged: over }) };
      if (url === "/api/requests/settings") return { status: 200, body: { settings: { enabled: true, retention_days: 7, ip: false }, max_retention_days: 365 } };
      return lists(url);
    });
    mount("/requests?everyone=true");
    await screen.findByRole("table");
    expect(screen.getByText(/^940 requests refused before a key was checked were not logged, between .+ and .+: at most 60 such requests are logged a minute/)).toBeTruthy();
    const table = screen.getByRole("table");
    expect(within(table).getByText("No key")).toBeTruthy();
    expect(within(table).getByText("refused before a key was checked")).toBeTruthy();
    expect(within(table).queryByText("A deleted key")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    const detail = document.getElementById("req-detail-52")!;
    expect(within(detail).getByText("None: refused before a key was checked")).toBeTruthy();
    expect(within(detail).getByText("None")).toBeTruthy();                    // the person
    expect(within(detail).queryByText("deleted")).toBeNull();
    expect(within(detail).getByText("invalid_api_key")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "none" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Apply" })));
    expect(screen.getByTestId("where").textContent).toBe("/requests?everyone=true&key=none");
    await waitFor(() => expect(listCalls(fetch).at(-1)?.get("key")).toBe("none"));
    expect(screen.getByRole("option", { name: "No key (refused before a key was checked)" })).toBeTruthy();
  });

  it("FY-WEB-1074 a person sees neither the line nor the no-key choice; in Traditional Chinese the line reads in Taiwan's words", async () => {
    server(MIA, (url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row()]) };
      return lists(url);
    });
    mount("/requests");
    await screen.findByRole("table");
    expect(screen.queryByText(/refused before a key was checked/)).toBeNull();
    expect(screen.queryByRole("option", { name: "No key (refused before a key was checked)" })).toBeNull();
    cleanup();
    localStorage.setItem(LANG_KEY, "zh-TW");
    server(OWNER, (url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([keyless], { is_admin: true, everyone: true, unkeyed_not_logged: over }) };
      if (url === "/api/requests/settings") return { status: 200, body: { settings: { enabled: true, retention_days: 7, ip: false }, max_retention_days: 365 } };
      return lists(url);
    });
    mount("/requests?everyone=true");
    await screen.findByRole("table");
    expect(screen.getByText(/之間有 940 個在檢查金鑰前就被拒絕的請求沒有記錄下來：這類請求每分鐘最多記錄 60 個/)).toBeTruthy();
    expect(within(screen.getByRole("table")).getByText("沒有金鑰")).toBeTruthy();
  });
});

describe("recent requests links on other pages", () => {
  it("FY-WEB-1069 a key row (admins: everyone's), a team's keys and a deployment's gateway link to the filtered page", async () => {
    const fetch = server(OWNER, (url) => {
      if (url.startsWith("/api/keys")) return { status: 200, body: { keys: [{ id: "k9", name: "ci", prefix: "fyk_9", models: null, rpm: null, tpm: null, cloud: "off",
        effective_rpm: null, effective_tpm: null, expires_at: null, created_at: "2026-11-01T00:00:00Z", last_used_at: null, revoked_at: null, revoked_by: null,
        status: "active", user: { id: 1, username: "owner" }, this_minute: { requests: 0, tokens: 0 }, team: null }],
        limits: { default_rpm: null, default_tpm: null, max_rpm: null, max_tpm: null }, is_admin: true, gateway_url: "http://x/v1", models: [] } };
      return lists(url);
    });
    const view = mount("/keys");
    const link = await screen.findByRole("link", { name: "Recent requests" });
    expect(link.getAttribute("href")).toBe("/requests?everyone=true&key=k9");
    await act(async () => fireEvent.click(link));
    expect(screen.getByTestId("where").textContent).toBe("/requests?everyone=true&key=k9");
    await waitFor(() => expect(listCalls(fetch).at(-1)?.get("key")).toBe("k9"));
    view.unmount();
  });
});
