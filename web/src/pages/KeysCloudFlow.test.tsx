// @vitest-environment jsdom
// Preview (2026-12-30): a key's cloud setting has plain help per choice, without /v1/models, and a small diagram
// beside the choices that shows what the chosen (or hovered/focused) one does, with the same in words for screen
// readers; with reduced motion the diagram stands still.
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { setLang } from "../i18n/lang";
import type { ApiKey, KeysResponse } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };

const key = (over: Partial<ApiKey> = {}): ApiKey => ({
  id: "k1", name: "laptop", prefix: "fyk_AbCdEfGh", models: null, rpm: null, tpm: null, effective_rpm: 60, effective_tpm: null,
  expires_at: null, created_at: "2026-11-10T10:00:00Z", last_used_at: null, revoked_at: null, revoked_by: null, status: "active",
  user: { id: 1, username: "owner" }, this_minute: { requests: 0, tokens: 0 }, cloud: "off", ...over,
});

const keys = (): KeysResponse => ({
  keys: [key()], limits: { default_rpm: 60, default_tpm: null, max_rpm: 120, max_tpm: null }, is_admin: true,
  gateway_url: "http://forge.lan:7860/v1", models: [{ name: "chat", api: "openai-chat" }],
  cloud: { default: "off", max: "on" },
});

function server() {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
      : url.startsWith("/api/keys") ? keys() : {};
    return new Response(JSON.stringify(body), { status: url === "/api/auth/state" || url.startsWith("/api/keys") ? 200 : 404 });
  }));
}

function reducedMotion(on: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: on && q.includes("prefers-reduced-motion"), media: q,
    addEventListener: () => undefined, removeEventListener: () => undefined,
  }));
  window.matchMedia = globalThis.matchMedia;
}

async function openForm(newKey: string) {
  render(<MemoryRouter initialEntries={["/keys"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: newKey }));
  return (await screen.findByRole("radiogroup")).closest("fieldset") as HTMLElement;
}

const figure = (scope: HTMLElement) => scope.querySelector("figure.cloud-flow") as HTMLElement;
const words = (scope: HTMLElement) => within(figure(scope)).getByRole("img").getAttribute("aria-labelledby")
  ? document.getElementById(within(figure(scope)).getByRole("img").getAttribute("aria-labelledby")!)!.textContent : null;
const radio = (scope: HTMLElement, label: string) => within(scope).getByRole("radio", { name: new RegExp(`^${label}`) });

afterEach(() => {
  cleanup();
  act(() => setLang("en"));
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("API keys: the cloud setting, explained (preview)", () => {
  it("FY-WEB-1770 en: each choice keeps its label and has the approved help, with no /v1/models", async () => {
    reducedMotion(false);
    server();
    const box = await openForm("New key");
    const text = (label: string) => radio(box, label).closest("label")!.textContent;
    expect(text("Never")).toBe("Never Only models on your own machines; data never leaves your network. When local is busy a request waits or gets 'too busy'; it is never sent to the cloud. Models that exist only at a cloud provider cannot be used with this key.");
    expect(text("When local is busy")).toBe("When local is busy Your own machines first; only when every local replica is busy or down does a request go to a cloud provider. Models that exist only in the cloud cannot be used with this key.");
    expect(text("Allowed")).toBe("Allowed As above, and also models that exist only at a cloud provider.");
    expect(box.textContent).not.toContain("/v1/models");
  });

  it("FY-WEB-1771 zh-TW: each choice keeps its label and has the approved help", async () => {
    act(() => setLang("zh-TW"));
    reducedMotion(false);
    server();
    const box = await openForm("新增金鑰");
    const text = (label: string) => radio(box, label).closest("label")!.textContent;
    expect(text("永不")).toBe("永不 只用你自己機器上的模型，資料不會離開公司網路。本機忙不過來時會排隊或回『太忙』，不會改送雲端；只在雲端供應商那邊的模型，這把金鑰用不了。");
    expect(text("本機不夠用時")).toBe("本機不夠用時 平常只用你自己的機器；本機全部忙碌或停擺時，才改送雲端供應商。只在雲端的模型，這把金鑰用不了。");
    expect(text("允許")).toBe("允許 除了上面那樣，也能直接使用只在雲端供應商那邊的模型。");
    expect(box.textContent).not.toContain("/v1/models");
  });

  it("FY-WEB-1772 the diagram follows the chosen level, with the same in words; Never shows a queue, the others the cloud", async () => {
    reducedMotion(false);
    server();
    const box = await openForm("New key");
    expect(figure(box).dataset.level).toBe("off");
    expect(words(box)).toMatch(/waits in a queue; the path to the cloud provider is blocked/);
    expect(within(figure(box)).getByText("Queued")).toBeTruthy();
    fireEvent.click(radio(box, "When local is busy"));
    expect(figure(box).dataset.level).toBe("fallback");
    expect(words(box)).toMatch(/crosses the company network boundary to the cloud provider; the cloud-only model cannot be used/);
    expect(within(figure(box)).queryByText("Queued")).toBeNull();
    fireEvent.click(radio(box, "Allowed"));
    expect(figure(box).dataset.level).toBe("on");
    expect(words(box)).toMatch(/straight to a model that exists only at the cloud provider/);
  });

  it("FY-WEB-1773 hovering or focusing a choice shows it while there; leaving goes back to the chosen one", async () => {
    reducedMotion(false);
    server();
    const box = await openForm("New key");
    fireEvent.mouseEnter(radio(box, "Allowed").closest("label")!);
    expect(figure(box).dataset.level).toBe("on");
    fireEvent.mouseLeave(radio(box, "Allowed").closest("label")!);
    expect(figure(box).dataset.level).toBe("off");
    fireEvent.focus(radio(box, "When local is busy"));
    expect(figure(box).dataset.level).toBe("fallback");
    fireEvent.blur(radio(box, "When local is busy"));
    expect(figure(box).dataset.level).toBe("off");
  });

  it("FY-WEB-1774 zh-TW labels in the diagram and words for screen readers", async () => {
    act(() => setLang("zh-TW"));
    reducedMotion(false);
    server();
    const box = await openForm("新增金鑰");
    for (const label of ["這把金鑰", "你的機器", "雲端供應商", "公司網路", "只在雲端的模型", "排隊"]) {
      expect(within(figure(box)).getByText(label)).toBeTruthy();
    }
    expect(words(box)).toBe("示意圖：這把金鑰的請求送到你的機器。兩個副本都在忙時，下一個請求排隊等候；通往雲端供應商的路是封住的，只在雲端的模型也用不了。");
  });

  it("FY-WEB-1775 it moves only when motion is welcome: reduced motion leaves the diagram still", async () => {
    reducedMotion(false);
    server();
    let box = await openForm("New key");
    expect(figure(box).classList.contains("cloud-flow-anim")).toBe(true);
    cleanup();
    reducedMotion(true);
    box = await openForm("New key");
    expect(figure(box).classList.contains("cloud-flow-anim")).toBe(false);
    expect(figure(box).dataset.level).toBe("off");
  });

  it("FY-WEB-1776 the key's Limits editor shows the diagram for the level in its select", async () => {
    reducedMotion(false);
    server();
    render(<MemoryRouter initialEntries={["/keys"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Limits" }));
    const form = await screen.findByRole("form", { name: /laptop/ });
    expect(figure(form).dataset.level).toBe("off");
    fireEvent.change(within(form).getByLabelText(/cloud/i, { selector: "select" }), { target: { value: "on" } });
    expect(figure(form).dataset.level).toBe("on");
  });
});

describe("API keys: how the cloud settings combine (preview)", () => {
  async function note(title: string) {
    render(<MemoryRouter initialEntries={["/keys"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    const panel = (await screen.findByRole("heading", { name: title === "How these settings combine" ? "Cloud policy" : "雲端政策" })).closest("section") as HTMLElement;
    const summary = within(panel).getByText(title, { selector: "summary" });
    return summary.closest("details") as HTMLDetailsElement;
  }

  it("FY-WEB-1777 en: under Cloud policy, folded by default, seven points from the code", async () => {
    reducedMotion(false);
    server();
    const d = await note("How these settings combine");
    expect(d.open).toBe(false);
    const items = [...d.querySelectorAll("li")].map((li) => li.textContent);
    expect(items).toHaveLength(7);
    expect(items[0]).toMatch(/strictest one wins.*cloud policy.*key's own setting.*Local only.*budgets \(key, person, team, provider\)/);
    expect(items[1]).toMatch(/applies at once.*own setting is kept; raising it gives it back/);
    expect(items[2]).toMatch(/Not capped: a setting an admin put on someone's key.*admins' own keys/);
    expect(items[3]).toMatch(/rewrites no key's own setting.*before 1\.2 are Never/);
    expect(items[4]).toMatch(/Playground does not use your keys: admins may always use the cloud/);
    expect(items[5]).toBe("Local only on a model beats a key's Allowed; a key set to Never skips a model's cloud tiers.");
    expect(items[6]).toMatch(/never above the most people may give their keys/);
    fireEvent.click(d.querySelector("summary")!);
    expect(d.open).toBe(true);
  });

  it("FY-WEB-1778 zh-TW: 這些設定怎麼互相影響, folded, the same seven points", async () => {
    act(() => setLang("zh-TW"));
    reducedMotion(false);
    server();
    const d = await note("這些設定怎麼互相影響");
    expect(d.open).toBe(false);
    const items = [...d.querySelectorAll("li")].map((li) => li.textContent);
    expect(items).toHaveLength(7);
    expect(items[0]).toMatch(/以最嚴的那層為準.*只用本機.*預算（金鑰、個人、團隊、供應商）/);
    expect(items[4]).toBe("試用區不使用你的金鑰：管理員在那裡一律可以用雲端，其他人則依個人上限。");
    expect(items[6]).toBe("新金鑰預設值不會高於個人上限：高於時會降到上限。");
  });
});
