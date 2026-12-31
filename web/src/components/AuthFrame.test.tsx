// @vitest-environment jsdom
// The sign-in screens (components/AuthFrame.tsx): the panel with the tagline and three points beside the whole form and
// every line under it, the day/night button and the language switch, on Login, the code step and Register; no layout
// flag or picker is left from the preview (FY-WEB-1860..1866).
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import { MODE_KEY } from "../lib/mode";

const STATE = { needs_setup: false, registration: "approval", user: null, tls: { mode: "forgeyard-ca" }, sso_providers: [] };

function server(extra: (url: string) => { status: number; body: unknown } | undefined = () => undefined) {
  const fetch = vi.fn(async (url: string) => {
    const r = extra(url) ?? (url === "/api/auth/state" ? { status: 200, body: STATE } : { status: 404, body: {} });
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

const frame = () => document.querySelector<HTMLElement>(".auth")!;
const panel = () => within(document.querySelector<HTMLElement>(".auth-panel")!);
const TAGLINE = "One control plane for the GPUs and CPUs you own.";

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem(LANG_KEY, "en");
  sessionStorage.clear();
  document.documentElement.removeAttribute("data-mode");
  vi.stubGlobal("matchMedia", (media: string) => ({ matches: false, media, addEventListener: () => undefined, removeEventListener: () => undefined }));
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// The sign-in form and the three lines under it, as Login renders them for this state.
async function expectWholeSignIn() {
  await screen.findByRole("heading", { name: "Sign in" });
  expect(screen.getByLabelText("Username")).toBeTruthy();
  expect(screen.getByLabelText("Password")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "guide" }).getAttribute("href")).toBe("/guide");
  expect(screen.getByRole("link", { name: "Trust this server" }).getAttribute("href")).toBe("/trust");
  expect(screen.getByRole("link", { name: "Request one" }).getAttribute("href")).toBe("/register");
}

const VALUES = [
  "Every GPU and CPU machine on one page.",
  "Deploy a model in a few clicks and call it through an OpenAI-compatible API.",
  "API keys and usage for each person and team.",
];

describe("sign-in screens", () => {
  it("FY-WEB-1860 the sign-in page shows the whole form and every line under it, in the card beside the panel", async () => {
    server();
    mount("/login");
    await expectWholeSignIn();
    expect(frame().querySelector(".auth-card")?.contains(screen.getByLabelText("Username"))).toBe(true);
    expect(frame().querySelector(".auth-panel")?.contains(screen.getByLabelText("Username"))).toBe(false);
  });

  it("FY-WEB-1861 the panel shows the tagline and the three points", async () => {
    server();
    mount("/login");
    await expectWholeSignIn();
    expect(panel().getByText(TAGLINE)).toBeTruthy();
    for (const v of VALUES) expect(panel().getByText(v)).toBeTruthy();
  });

  it("FY-WEB-1862 the tagline and the three points read in Traditional Chinese", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    server();
    mount("/login");
    await screen.findByRole("heading", { name: "登入" });
    expect(panel().getByText("用一個控制平面管理你自己的 GPU 和 CPU。")).toBeTruthy();
    for (const v of ["所有 GPU 和 CPU 機器，一頁看完。", "點幾下就能部署模型，用 OpenAI 相容的 API 呼叫。", "每個人、每個團隊的 API 金鑰和用量。"]) {
      expect(panel().getByText(v)).toBeTruthy();
    }
  });

  it("FY-WEB-1863 the day/night button on the sign-in page switches data-mode and keeps the choice", async () => {
    server();
    mount("/login");
    await screen.findByRole("heading", { name: "Sign in" });
    expect(document.documentElement.getAttribute("data-mode")).not.toBe("dark");
    fireEvent.click(screen.getByRole("button", { name: "Switch to night mode" }));
    expect(document.documentElement.getAttribute("data-mode")).toBe("dark");
    expect(localStorage.getItem(MODE_KEY)).toBe("dark");
    fireEvent.click(await screen.findByRole("button", { name: "Switch to day mode" }));
    expect(document.documentElement.getAttribute("data-mode")).toBe("light");
  });

  it("FY-WEB-1864 the language switch on the sign-in page changes the form and the panel and keeps the choice", async () => {
    server();
    mount("/login");
    await screen.findByRole("heading", { name: "Sign in" });
    fireEvent.click(within(screen.getByRole("group", { name: "Language" })).getByRole("button", { name: "繁體中文" }));
    await screen.findByRole("heading", { name: "登入" });
    expect(panel().getByText("所有 GPU 和 CPU 機器，一頁看完。")).toBeTruthy();
    expect(localStorage.getItem(LANG_KEY)).toBe("zh-TW");
  });

  it("FY-WEB-1865 the code step after the right password keeps the frame: panel, switches and the code field; so does Register", async () => {
    server((url) => (url === "/api/auth/login" ? { status: 200, body: { mfa_required: true, challenge: "ch-1", expires_in: 300 } } : undefined));
    mount("/login");
    fireEvent.change(await screen.findByLabelText("Username"), { target: { value: "owner" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "harbour-lantern-71" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByRole("heading", { name: "Two-factor sign-in" });
    expect(screen.getByLabelText("Code")).toBeTruthy();
    expect(panel().getByText(TAGLINE)).toBeTruthy();
    expect(screen.getByRole("group", { name: "Language" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Switch to night mode" })).toBeTruthy();
    cleanup();
    mount("/register");
    await screen.findByRole("heading", { name: "Request an account" });
    expect(panel().getByText(TAGLINE)).toBeTruthy();
    expect(screen.getByRole("group", { name: "Language" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Switch to night mode" })).toBeTruthy();
  });

  it("FY-WEB-1866 no layout flag or picker is left from the preview: ?login=3 changes nothing and nothing is stored", async () => {
    server();
    mount("/login?login=3");
    await expectWholeSignIn();
    expect(screen.queryByRole("group", { name: /sign-in layout/i })).toBeNull();
    expect(document.querySelector(".login-chip, [data-login-look], .auth-l1, .auth-l3")).toBeNull();
    expect(frame().className).toBe("auth");
    expect(sessionStorage.length).toBe(0);
  });
});
