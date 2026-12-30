// @vitest-environment jsdom
// #683: API keys has one name for making a key: the header's New key opens the form, whose submit is Create, and
// the header button is gone while the form (or the new key) is open.
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { setLang } from "../i18n/lang";
import type { ApiKey, KeysResponse } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
type Reply = { status: number; body?: unknown };

const key = (over: Partial<ApiKey> = {}): ApiKey => ({
  id: "k1", name: "laptop", prefix: "fyk_AbCdEfGh", models: null, rpm: null, tpm: null, effective_rpm: 60, effective_tpm: null,
  expires_at: null, created_at: "2026-11-10T10:00:00Z", last_used_at: null, revoked_at: null, revoked_by: null, status: "active",
  user: { id: 1, username: "owner" }, this_minute: { requests: 0, tokens: 0 }, cloud: "off", ...over,
});

const keys = (over: Partial<KeysResponse> = {}): KeysResponse => ({
  keys: [key()], limits: { default_rpm: 60, default_tpm: null, max_rpm: 120, max_tpm: null }, is_admin: true,
  gateway_url: "http://forge.lan:7860/v1", models: [{ name: "chat", api: "openai-chat" }],
  cloud: { default: "off", max: "off" }, ...over,
});

function server(body: KeysResponse) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r: Reply = url === "/api/auth/state"
      ? { status: 200, body: { needs_setup: false, registration: "off", user: OWNER } }
      : url === "/api/keys" && init?.method === "POST"
        ? { status: 201, body: { key: "fyk_NEWVALUE0123456789", gateway_url: body.gateway_url, api_key: key({ id: "k2", name: "ci", prefix: "fyk_NEWVALUE" }) } }
        : url.startsWith("/api/keys") ? { status: 200, body } : { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

const header = () => document.querySelector(".page-actions");

afterEach(() => {
  cleanup();
  act(() => setLang("en"));
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("API keys: one action to make a key (#683)", () => {
  it("FY-WEB-1520 New key opens the form and disappears; the form's submit is Create; Cancel and Done bring New key back", async () => {
    server(keys());
    mount("/keys");
    fireEvent.click(await screen.findByRole("button", { name: "New key" }));
    expect(await screen.findByLabelText("Name")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New key" })).toBeNull();
    expect(header()).toBeNull();
    expect(screen.queryByRole("button", { name: /Create key/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText("Name")).toBeNull();
    fireEvent.click(within(header() as HTMLElement).getByRole("button", { name: "New key" }));
    fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "ci" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByText("fyk_NEWVALUE0123456789")).toBeTruthy();
    // The key just made is on screen: still no second button for the same thing.
    expect(screen.queryByRole("button", { name: "New key" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Done/ }));
    expect(within(header() as HTMLElement).getByRole("button", { name: "New key" })).toBeTruthy();
  });

  it("FY-WEB-1521 in zh-TW the header says 新增金鑰 and the submit says 建立; the empty state uses the header's words", async () => {
    act(() => setLang("zh-TW"));
    server(keys({ keys: [] }));
    mount("/keys");
    const empty = (await screen.findByText(/還沒有/, { selector: ".empty-keys p" })).closest(".panel") as HTMLElement;
    expect(within(empty).getByRole("button", { name: "新增金鑰" })).toBeTruthy();
    expect(within(header() as HTMLElement).getByRole("button", { name: "新增金鑰" })).toBeTruthy();
    fireEvent.click(within(empty).getByRole("button", { name: "新增金鑰" }));
    expect(await screen.findByRole("button", { name: "建立" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "新增金鑰" })).toBeNull();
    expect(screen.queryByRole("button", { name: "建立金鑰" })).toBeNull();
  });

  it("FY-WEB-1522 the Usage page's New key (/keys?new) lands with the form open and no header button", async () => {
    server(keys());
    mount("/keys?new");
    expect(await screen.findByLabelText("Name")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Create" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New key" })).toBeNull();
  });
});
