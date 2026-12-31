// @vitest-environment jsdom
// The model catalog's row actions (1.6, #407): Deploy stays on the row; Download to… and Remove are in a "⋯"
// menu, shown to the same people as the buttons before it, with the same effect and the same reason when Remove
// cannot be used.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import type { CatalogModel, CatalogResponse } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const USER = { ...OWNER, id: 2, username: "sam", role: "user", is_owner: false };
type Reply = { status: number; body: unknown };
const GIB = 1024 ** 3;

function server(route: (url: string, init?: RequestInit) => Reply | undefined, user: typeof OWNER = OWNER) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state"
      ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : route(url, init) ?? { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const mount = (path = "/models") => render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);

const model = (over: Partial<CatalogModel>): CatalogModel => ({
  id: 1, name: "qwen3-4b", title: null, source: "hf://Qwen/Qwen3-4B", kind: "hf", ref: "main", revision: "1cfa9a72", file: null,
  format: "safetensors", task: "chat", task_label: "Chat", size_bytes: 8 * GIB, engine_args: {}, recipes: ["vllm"], deployments: 0,
  created_by: "owner", created_at: "2026-11-10T09:00:00Z", summary: { params: null, layers: null, kv_heads: null, max_context: null, architecture: null },
  gguf_files: [], ...over,
} as CatalogModel);

const catalog = (over: Partial<CatalogResponse> = {}): CatalogResponse => ({
  can_manage: true, can_deploy: true,
  models: [
    model({}),
    model({ id: 2, name: "deployed-7b", source: "hf://acme/deployed-7b", deployments: 2 }),
    model({ id: 3, name: "on-disk", source: "local:///models/on-disk", kind: "local" }),
  ],
  recipes: [], sources: { url_hosts: [], local_dirs: [], hf_endpoint: "https://huggingface.co", allow_private_hosts: false },
  ...over,
});

function routes(cat: CatalogResponse, extra?: (url: string, init?: RequestInit) => Reply | undefined) {
  return (url: string, init?: RequestInit) => extra?.(url, init)
    ?? (url === "/api/models" ? { status: 200, body: cat }
      : url === "/api/downloads" ? { status: 200, body: { downloads: [], can_download: true } } : undefined);
}

const row = async (name: string) => (await screen.findByRole("link", { name })).closest("article") as HTMLElement;
const items = () => within(screen.getByRole("menu")).getAllByRole("menuitem").map((e) => e.firstElementChild!.firstElementChild!.textContent);

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("catalog row menu", () => {
  it("FY-WEB-1220 each row keeps one Deploy button; Download to… and Remove are in a menu named after the model", async () => {
    server(routes(catalog()));
    mount();
    const r = await row("qwen3-4b");
    expect(within(r).getAllByRole("button").length + within(r).getAllByRole("link").filter((l) => l.classList.contains("btn")).length).toBe(2);
    expect(within(r).getByRole("link", { name: "Deploy" }).getAttribute("href")).toBe("/serving/deploy?model=qwen3-4b");
    expect(within(r).queryByRole("button", { name: "Download to…" })).toBeNull();
    expect(within(r).queryByRole("button", { name: "Remove" })).toBeNull();
    const more = within(r).getByRole("button", { name: "More actions for qwen3-4b" });
    expect(more.getAttribute("aria-haspopup")).toBe("menu");
    expect(more.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(more);
    expect(more.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("menu", { name: "More actions for qwen3-4b" })).toBeTruthy();
    expect(items()).toEqual(["Download to…", "Remove"]);
    expect(screen.getByRole("menuitem", { name: "Download to…" }).getAttribute("title"))
      .toBe("Download qwen3-4b to machines now, so a deployment there starts without waiting");
  });

  it("FY-WEB-1221 the keyboard: focus starts on the first entry, arrows move it, Escape closes and returns to the button, a click outside closes", async () => {
    server(routes(catalog()));
    mount();
    const more = within(await row("qwen3-4b")).getByRole("button", { name: "More actions for qwen3-4b" });
    fireEvent.click(more);
    const [download, remove] = within(screen.getByRole("menu")).getAllByRole("menuitem");
    await waitFor(() => expect(document.activeElement).toBe(download));
    fireEvent.keyDown(download, { key: "ArrowDown" });
    expect(document.activeElement).toBe(remove);
    fireEvent.keyDown(remove, { key: "ArrowDown" });
    expect(document.activeElement).toBe(download);
    fireEvent.keyDown(download, { key: "ArrowUp" });
    expect(document.activeElement).toBe(remove);
    fireEvent.keyDown(remove, { key: "Home" });
    expect(document.activeElement).toBe(download);
    fireEvent.keyDown(download, { key: "End" });
    expect(document.activeElement).toBe(remove);
    fireEvent.keyDown(remove, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(more.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(more);
    fireEvent.click(more);
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.mouseDown(screen.getByRole("heading", { name: "Catalog" }));
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("FY-WEB-1222 Remove asks, then deletes; on a deployed model it is greyed out with the reason and does nothing", async () => {
    const fetch = server(routes(catalog(), (url, init) => url === "/api/models/1" && init?.method === "DELETE" ? { status: 200, body: { ok: true } } : undefined));
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    mount();
    fireEvent.click(within(await row("deployed-7b")).getByRole("button", { name: "More actions for deployed-7b" }));
    const blocked = screen.getByRole("menuitem", { name: /Remove/ });
    expect(blocked.getAttribute("aria-disabled")).toBe("true");
    expect(blocked.getAttribute("title")).toBe("Deployed: delete its deployments first");
    expect(document.getElementById(blocked.getAttribute("aria-describedby")!)!.textContent).toBe("Deployed: delete its deployments first");
    fireEvent.click(blocked);
    expect(confirm).not.toHaveBeenCalled();
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.keyDown(blocked, { key: "Escape" });
    fireEvent.click(within(await row("qwen3-4b")).getByRole("button", { name: "More actions for qwen3-4b" }));
    const ok = screen.getByRole("menuitem", { name: "Remove" });
    expect(ok.getAttribute("aria-disabled")).toBeNull();
    fireEvent.click(ok);
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("qwen3-4b"));
    await waitFor(() => expect(fetch.mock.calls.filter(([u, i]) => u === "/api/models/1" && i?.method === "DELETE")).toHaveLength(1));
    expect(fetch.mock.calls.some(([u, i]) => u === "/api/models/2" && i?.method === "DELETE")).toBe(false);
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("FY-WEB-1223 who sees what: no Download to… for a model on disk; a user who may deploy gets Download to… only; one who may not gets no menu", async () => {
    server(routes(catalog()));
    const view = mount();
    fireEvent.click(within(await row("on-disk")).getByRole("button", { name: "More actions for on-disk" }));
    expect(items()).toEqual(["Remove"]);
    view.unmount();
    server(routes(catalog({ can_manage: false })), USER);
    const again = mount();
    fireEvent.click(within(await row("qwen3-4b")).getByRole("button", { name: "More actions for qwen3-4b" }));
    expect(items()).toEqual(["Download to…"]);
    // The model on disk has nothing for this user: no empty menu.
    expect(within(await row("on-disk")).queryByRole("button", { name: /More actions/ })).toBeNull();
    again.unmount();
    server(routes(catalog({ can_manage: false, can_deploy: false })), USER);
    mount();
    const r = await row("qwen3-4b");
    expect(within(r).queryByRole("button")).toBeNull();
    expect(within(r).queryByRole("link", { name: "Deploy" })).toBeNull();
  });

  it("FY-WEB-1224 the menu in Traditional Chinese", async () => {
    localStorage.setItem("forgeyard.lang", "zh-TW");
    server(routes(catalog()));
    mount();
    fireEvent.click(within(await row("deployed-7b")).getByRole("button", { name: "deployed-7b 的更多操作" }));
    expect(items()).toEqual(["下載到…", "移除"]);
    expect(screen.getByRole("menuitem", { name: /移除/ }).getAttribute("title")).toBe("已部署：請先刪除它的部署");
    localStorage.clear();
  });
});

describe("row menu placement", () => {
  // jsdom has no layout: the button's box and the window are set by hand.
  const at = (el: HTMLElement, left: number, top: number) =>
    vi.spyOn(el, "getBoundingClientRect").mockReturnValue({ left, right: left + 32, top, bottom: top + 28, width: 32, height: 28, x: left, y: top, toJSON: () => ({}) });

  it("FY-WEB-1226 the menu opens towards the room it has: right-aligned at a right-hand button, from the left on a narrow card, upwards near the bottom", async () => {
    vi.spyOn(window, "innerWidth", "get").mockReturnValue(390);
    vi.spyOn(window, "innerHeight", "get").mockReturnValue(900);
    server(routes(catalog()));
    mount();
    const more = within(await row("qwen3-4b")).getByRole("button", { name: "More actions for qwen3-4b" });
    at(more, 48, 400);
    fireEvent.click(more);
    let menu = screen.getByRole("menu");
    expect([menu.style.left, menu.style.top, menu.style.right, menu.style.bottom]).toEqual(["48px", "432px", "", ""]);
    fireEvent.keyDown(menu, { key: "Escape" });
    at(more, 330, 400);
    fireEvent.click(more);
    menu = screen.getByRole("menu");
    expect([menu.style.left, menu.style.right]).toEqual(["", "28px"]);
    fireEvent.keyDown(menu, { key: "Escape" });
    at(more, 330, 820);
    fireEvent.click(more);
    menu = screen.getByRole("menu");
    expect([menu.style.top, menu.style.bottom]).toEqual(["", "84px"]);
  });
});

describe("account menu", () => {
  it("FY-WEB-1225 the account menu shares the row menu's closing: Escape and a click outside close it, a click inside does not", async () => {
    server(routes(catalog()));
    mount();
    await row("qwen3-4b");
    const account = document.querySelector<HTMLButtonElement>(".usermenu-button")!;
    fireEvent.click(account);
    const menu = screen.getByRole("menu");
    fireEvent.mouseDown(within(menu).getByRole("menuitem", { name: /Sign out/ }));
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(account.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(account);
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.mouseDown(screen.getByRole("heading", { name: "Catalog" }));
    expect(screen.queryByRole("menu")).toBeNull();
  });
});
