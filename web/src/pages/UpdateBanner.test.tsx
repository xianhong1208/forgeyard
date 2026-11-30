// @vitest-environment jsdom
// "Forgeyard was updated — reload" (1.6.4 PR 3, #191): the banner appears when the server runs another build than the
// loaded page; it is asked every 5 minutes while the tab is visible and when the tab becomes visible again (at most
// once a minute); it never reloads by itself; in Traditional Chinese too.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import { CHECK_EVERY_MS, FOCUS_AT_MOST_MS } from "../lib/update";

const USER = { id: 2, username: "ursula", email: null, role: "user", status: "active", is_owner: false, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const LOADED = "0123456789ab";

let serverBuild = LOADED;
let visibility: DocumentVisibilityState = "visible";

function server() {
  const fetch = vi.fn(async (url: string) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: USER }
      : url === "/api/info" ? { version: "1.6.4", edition: "community", features: [], audit_actions: [], build: serverBuild }
        : url === "/api/machines" ? { machines: [], can_manage: false } : null;
    return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}
const infoCalls = (fetch: ReturnType<typeof server>) => fetch.mock.calls.filter(([u]) => u === "/api/info").length;

function mount() {
  return render(<MemoryRouter initialEntries={["/machines"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

beforeEach(() => {
  serverBuild = LOADED;
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
  const meta = document.createElement("meta");
  meta.setAttribute("name", "forgeyard-build");
  meta.setAttribute("content", LOADED);
  document.head.appendChild(meta);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
  document.head.querySelectorAll('meta[name="forgeyard-build"]').forEach((m) => m.remove());
});

describe("the update banner", () => {
  it("FY-WEB-1153 another build on the server: the banner with Reload, which reloads only when pressed", async () => {
    serverBuild = "ba9876543210";
    server();
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    mount();
    expect(await screen.findByText("Forgeyard was updated. Reload to use the new version.")).toBeTruthy();
    expect(reload).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("FY-WEB-1154 the same build: no banner; asked every 5 minutes while visible, never while hidden, and on return (once a minute at most)", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"], now: new Date("2026-11-30T02:00:00Z") });
    const fetch = server();
    mount();
    await waitFor(() => expect(infoCalls(fetch)).toBe(1));
    expect(screen.queryByText(/Forgeyard was updated/)).toBeNull();
    // Hidden: the 5-minute check skips.
    visibility = "hidden";
    await act(async () => { vi.advanceTimersByTime(CHECK_EVERY_MS); });
    expect(infoCalls(fetch)).toBe(1);
    // Back after more than a minute: asked once; again within the minute: not asked.
    visibility = "visible";
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    await waitFor(() => expect(infoCalls(fetch)).toBe(2));
    await act(async () => { vi.advanceTimersByTime(FOCUS_AT_MOST_MS - 1000); document.dispatchEvent(new Event("visibilitychange")); });
    expect(infoCalls(fetch)).toBe(2);
    // The server was rebuilt meanwhile: the next 5-minute check shows the banner.
    serverBuild = "ba9876543210";
    await act(async () => { vi.advanceTimersByTime(CHECK_EVERY_MS); });
    await waitFor(() => expect(infoCalls(fetch)).toBe(3));
    expect(await screen.findByText("Forgeyard was updated. Reload to use the new version.")).toBeTruthy();
    // Once shown it stays, and the checks stop.
    await act(async () => { vi.advanceTimersByTime(3 * CHECK_EVERY_MS); });
    expect(infoCalls(fetch)).toBe(3);
  });

  it("FY-WEB-1155 in Traditional Chinese", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    serverBuild = "ba9876543210";
    server();
    mount();
    expect(await screen.findByText("Forgeyard 已更新，請重新載入以使用新版本。")).toBeTruthy();
    expect(screen.getByRole("button", { name: "重新載入" })).toBeTruthy();
  });
});
