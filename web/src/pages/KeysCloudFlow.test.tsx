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
    expect(text("Local only")).toBe("Local only Only models on your own machines; data never leaves your network. When local is busy a request waits or gets 'too busy'; it is never sent to the cloud. Models that exist only at a cloud provider cannot be used with this key.");
    expect(text("Local first, cloud when busy")).toBe("Local first, cloud when busy Your own machines first; only when every local replica is busy or down does a request go to a cloud provider. Models that exist only in the cloud cannot be used with this key.");
    expect(text("Local first, plus cloud models")).toBe("Local first, plus cloud models As above, and also models that exist only at a cloud provider.");
    expect(box.textContent).not.toContain("/v1/models");
  });

  it("FY-WEB-1771 zh-TW: each choice keeps its label and has the approved help", async () => {
    act(() => setLang("zh-TW"));
    reducedMotion(false);
    server();
    const box = await openForm("新增金鑰");
    const text = (label: string) => radio(box, label).closest("label")!.textContent;
    expect(text("只用本機")).toBe("只用本機 只用你自己機器上的模型，資料不會離開公司網路。本機忙不過來時會排隊或回『太忙』，不會改送雲端；只在雲端供應商那邊的模型，這把金鑰用不了。");
    expect(text("本機優先，忙時改送雲端")).toBe("本機優先，忙時改送雲端 平常只用你自己的機器；本機全部忙碌或停擺時，才改送雲端供應商。只在雲端的模型，這把金鑰用不了。");
    expect(text("本機優先，也能直接用雲端模型")).toBe("本機優先，也能直接用雲端模型 除了上面那樣，也能直接使用只在雲端供應商那邊的模型。");
    expect(box.textContent).not.toContain("/v1/models");
  });

  it("FY-WEB-1772 the diagram follows the chosen level, with the same in words; Never shows a queue, the others the cloud", async () => {
    reducedMotion(false);
    server();
    const box = await openForm("New key");
    expect(figure(box).dataset.level).toBe("off");
    expect(words(box)).toMatch(/waits in a queue; the path to the cloud provider is blocked/);
    expect(within(figure(box)).getByText("Queued")).toBeTruthy();
    fireEvent.click(radio(box, "Local first, cloud when busy"));
    expect(figure(box).dataset.level).toBe("fallback");
    expect(words(box)).toMatch(/crosses the company network boundary to the cloud provider; the cloud-only model cannot be used/);
    expect(within(figure(box)).queryByText("Queued")).toBeNull();
    fireEvent.click(radio(box, "Local first, plus cloud models"));
    expect(figure(box).dataset.level).toBe("on");
    expect(words(box)).toMatch(/the cloud-only model is marked direct, and some requests go straight to it/);
  });

  it("FY-WEB-1773 the diagram changes only when a choice is picked, not on hover or focus (Tony 2026-12-30)", async () => {
    reducedMotion(false);
    server();
    const box = await openForm("New key");
    fireEvent.mouseEnter(radio(box, "Local first, plus cloud models").closest("label")!);
    expect(figure(box).dataset.level).toBe("off");
    fireEvent.focus(radio(box, "Local first, cloud when busy"));
    expect(figure(box).dataset.level).toBe("off");
    fireEvent.click(radio(box, "Local first, cloud when busy"));
    expect(figure(box).dataset.level).toBe("fallback");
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
    expect(items[3]).toMatch(/rewrites no key's own setting.*before 1\.2 are Local only/);
    expect(items[4]).toMatch(/Playground does not use your keys: admins may always use the cloud/);
    expect(items[5]).toBe("Local only on a model's routing beats a key's Local first, plus cloud models; a key set to Local only skips a model's cloud tiers.");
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

// Preview (Tony 2026-12-30): the three levels renamed so the names say the only difference between them; short forms
// for the chips in the keys table, the full name in their title; the diagram lights the cloud-only model for the last.
describe("API keys: the cloud levels' new names (preview)", () => {
  const EN = ["Local only", "Local first, cloud when busy", "Local first, plus cloud models"];
  const ZH = ["只用本機", "本機優先，忙時改送雲端", "本機優先，也能直接用雲端模型"];
  const HELP_EN = [
    "Only models on your own machines; data never leaves your network. When local is busy a request waits or gets 'too busy'; it is never sent to the cloud. Models that exist only at a cloud provider cannot be used with this key.",
    "Your own machines first; only when every local replica is busy or down does a request go to a cloud provider. Models that exist only in the cloud cannot be used with this key.",
    "As above, and also models that exist only at a cloud provider.",
  ];
  const HELP_ZH = [
    "只用你自己機器上的模型，資料不會離開公司網路。本機忙不過來時會排隊或回『太忙』，不會改送雲端；只在雲端供應商那邊的模型，這把金鑰用不了。",
    "平常只用你自己的機器；本機全部忙碌或停擺時，才改送雲端供應商。只在雲端的模型，這把金鑰用不了。",
    "除了上面那樣，也能直接使用只在雲端供應商那邊的模型。",
  ];
  const three = () => [key({ id: "k1", name: "k-off" }), key({ id: "k2", name: "k-fallback", cloud: "fallback" }),
    key({ id: "k3", name: "k-on", cloud: "on", effective_cloud: "fallback" } as Partial<ApiKey>)];

  function serverWith(list: ApiKey[]) {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
        : url.startsWith("/api/keys") ? { ...keys(), keys: list } : {};
      return new Response(JSON.stringify(body), { status: url === "/api/auth/state" || url.startsWith("/api/keys") ? 200 : 404 });
    }));
  }

  async function names(newKey: string, form: string) {
    const box = await openForm(newKey);
    const picked = within(box).getAllByRole("radio").map((r) => r.closest("label")!.querySelector(".strong")!.textContent);
    fireEvent.click(screen.getAllByRole("button", { name: form })[0]);
    const limits = await screen.findByRole("form", { name: /laptop/ });
    const options = [...(within(limits).getByRole("combobox", { name: /cloud|雲端/i }) as HTMLSelectElement).options].map((o) => o.textContent);
    return { picked, options };
  }

  it("FY-WEB-1790 en: the new-key choices and the Limits select carry the new names, in order", async () => {
    reducedMotion(false);
    server();
    expect(await names("New key", "Limits")).toEqual({ picked: EN, options: EN });
  });

  it("FY-WEB-1791 zh-TW: the new-key choices and the Limits select carry the new names, in order", async () => {
    act(() => setLang("zh-TW"));
    reducedMotion(false);
    server();
    expect(await names("新增金鑰", "限制")).toEqual({ picked: ZH, options: ZH });
  });

  async function chips() {
    render(<MemoryRouter initialEntries={["/keys"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    const out: { text: string; title: string | null }[][] = [];
    for (const n of ["k-off", "k-fallback", "k-on"]) {
      const row = (await screen.findByText(n)).closest("tr") as HTMLElement;
      const cell = row.querySelector("td[data-label='Cloud'], td[data-label='雲端']") as HTMLElement;
      out.push([...cell.querySelectorAll(".chip")].map((c) => ({ text: c.textContent!, title: c.getAttribute("title") })));
    }
    return out;
  }

  it("FY-WEB-1792 en: the table chips use the short forms; the title holds the full name and its help", async () => {
    reducedMotion(false);
    serverWith(three());
    const [off, fallback, on] = await chips();
    expect(off).toEqual([{ text: "Local only", title: `Local only: ${HELP_EN[0]}` }]);
    expect(fallback).toEqual([{ text: "Cloud when busy", title: `Local first, cloud when busy: ${HELP_EN[1]}` }]);
    expect(on[0]).toEqual({ text: "Plus cloud models", title: `Local first, plus cloud models: ${HELP_EN[2]}` });
    expect(on[1].text).toBe("now Cloud when busy (server maximum)");
  });

  it("FY-WEB-1793 zh-TW: the table chips use the short forms; the title holds the full name and its help", async () => {
    act(() => setLang("zh-TW"));
    reducedMotion(false);
    serverWith(three());
    const [off, fallback, on] = await chips();
    expect(off).toEqual([{ text: "只用本機", title: `只用本機：${HELP_ZH[0]}` }]);
    expect(fallback).toEqual([{ text: "忙時用雲端", title: `本機優先，忙時改送雲端：${HELP_ZH[1]}` }]);
    expect(on[0]).toEqual({ text: "可用雲端模型", title: `本機優先，也能直接用雲端模型：${HELP_ZH[2]}` });
    expect(on[1].text).toBe("目前為忙時用雲端（伺服器上限）");
  });

  const chip = (scope: HTMLElement) => figure(scope).querySelector(".cf-chip") as SVGGElement;
  const mark = (scope: HTMLElement) => figure(scope).querySelector(".cf-mark");

  it("FY-WEB-1794 en: only the last level lights the cloud-only model and marks it direct; the middle one strikes it, with no cross", async () => {
    reducedMotion(false);
    server();
    const box = await openForm("New key");
    expect(chip(box).dataset.cloudOnly).toBe("blocked");
    expect(chip(box).classList.contains("cf-chip-off")).toBe(true);
    expect(mark(box)).toBeNull();
    expect(figure(box).querySelector(".cf-x")).not.toBeNull();
    fireEvent.click(radio(box, "Local first, cloud when busy"));
    expect(chip(box).dataset.cloudOnly).toBe("blocked");
    expect(chip(box).classList.contains("cf-chip-off")).toBe(true);
    expect(mark(box)).toBeNull();
    expect(figure(box).querySelector(".cf-x")).toBeNull();
    fireEvent.click(radio(box, "Local first, plus cloud models"));
    expect(chip(box).dataset.cloudOnly).toBe("direct");
    expect(chip(box).classList.contains("cf-chip-on")).toBe(true);
    expect(mark(box)?.textContent).toBe("direct");
    expect(words(box)).toBe("Diagram: requests from this key go to your machines, and to the cloud provider when both replicas are busy; the cloud-only model is marked direct, and some requests go straight to it.");
  });

  it("FY-WEB-1795 zh-TW: the mark reads 可直接用 and the words for screen readers say the same", async () => {
    act(() => setLang("zh-TW"));
    reducedMotion(false);
    server();
    const box = await openForm("新增金鑰");
    fireEvent.click(radio(box, "本機優先，也能直接用雲端模型"));
    expect(chip(box).dataset.cloudOnly).toBe("direct");
    expect(mark(box)?.textContent).toBe("可直接用");
    expect(words(box)).toBe("示意圖：這把金鑰的請求送到你的機器，兩個副本都在忙時改送雲端供應商；只在雲端的模型標示為可直接用，也有請求直接送到這個模型。");
    fireEvent.click(radio(box, "本機優先，忙時改送雲端"));
    expect(mark(box)).toBeNull();
    expect(words(box)).toMatch(/只在雲端的模型用不了/);
  });

  it("FY-WEB-1796 zh-TW: the cloud policy texts and the combine note quote the new names", async () => {
    act(() => setLang("zh-TW"));
    reducedMotion(false);
    server();
    render(<MemoryRouter initialEntries={["/keys"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    const select = await screen.findByLabelText("政策") as HTMLSelectElement;
    const help = (v: string) => { fireEvent.change(select, { target: { value: v } }); return select.closest(".field")!.querySelector(".field-hint")?.textContent; };
    expect(help("none")).toBe("新金鑰為「只用本機」，個人不能調高；只有管理員能逐把金鑰開放。");
    expect(help("opt-in")).toBe("新金鑰為「只用本機」；個人最多可把自己的金鑰設為「本機優先，忙時改送雲端」。");
    expect(help("spill")).toBe("新金鑰為「本機優先，忙時改送雲端」；個人不能設成「本機優先，也能直接用雲端模型」。");
    expect(help("allowed")).toBe("新金鑰為「本機優先，忙時改送雲端」；個人可把自己的金鑰設為「本機優先，也能直接用雲端模型」。");
    const items = [...document.querySelectorAll(".keys-combine li, details li")].map((li) => li.textContent);
    expect(items).toContain("模型路由的「只用本機」優先於金鑰的「本機優先，也能直接用雲端模型」；設為「只用本機」的金鑰會跳過模型的雲端層。");
    expect(document.body.textContent).not.toMatch(/「永不」|「本機不夠用時」|「允許」|溢出/);
  });

  it("FY-WEB-1797 en: the cloud policy texts quote the new names and none of the old ones", async () => {
    reducedMotion(false);
    server();
    render(<MemoryRouter initialEntries={["/keys"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    const select = await screen.findByLabelText("Policy") as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "spill" } });
    expect(select.closest(".field")!.querySelector(".field-hint")?.textContent).toBe(
      "New keys get Local first, cloud when busy; people may not set their own keys to Local first, plus cloud models.");
    expect(document.body.textContent).not.toMatch(/When local is busy\b(?! a request)|Only to spill|to Allowed|are Never|spill/i);
  });
});

describe("API keys: the cloud policy speaks in the key levels' terms (preview)", () => {
  async function options() {
    render(<MemoryRouter initialEntries={["/keys"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    const select = await screen.findByRole("combobox", { name: /^(Policy|政策)$/ }) as HTMLSelectElement;
    return [...select.options].map((o) => o.textContent);
  }

  it("FY-WEB-1798 the four presets are named by what new keys get and what people may choose, in both languages, with no spill", async () => {
    reducedMotion(false);
    server();
    const en = await options();
    expect(en).toEqual(["Local only for everyone", "Local only by default; people may choose cloud when busy",
      "Cloud when busy by default", "Cloud when busy by default; people may add cloud models", "Custom"]);
    cleanup();
    act(() => setLang("zh-TW"));
    server();
    const zh = await options();
    expect(zh).toEqual(["全部只用本機", "預設只用本機，個人可改成忙時送雲端", "預設忙時送雲端", "預設忙時送雲端，個人可開放雲端模型", "自訂"]);
    expect([...en, ...zh].join(" ")).not.toMatch(/spill|溢出/i);
  });
});
