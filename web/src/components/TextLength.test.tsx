// @vitest-environment jsdom
// Text cut to fit keeps its full wording on hover (preview layout audit, Tony 2026-12-30: "check whether text length
// squeezes the layout"): a header figure, a catalog card's model name and a machine card's hardware line are cut
// with "…" when long, so each carries the whole text in its title. FY-WEB-1800 to 1802.
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import type { CatalogModel, CatalogResponse } from "../lib/types";
import fixture from "../test/machines.json";
import { HeaderCard } from "./DetailPage";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const LONG = "lab583-qwen3-0.6b-lab583-window-retry-8kaygn";

function server(routes: Record<string, unknown>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER } : routes[url];
    return new Response(JSON.stringify(body ?? {}), { status: body === undefined ? 404 : 200 });
  }));
}
function mount(path: string) {
  localStorage.setItem(LANG_KEY, "en");
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}
afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });

describe("cut text keeps its full wording in a title", () => {
  it("FY-WEB-1800 a header figure whose value is text shows that text on hover; a given title wins; a figure with markup and no title has none", () => {
    render(<MemoryRouter><HeaderCard eyebrow="Deployment" title="d" menu={[]} menuLabel="More" figuresLabel="Figures" figures={[
      { key: "model", label: "Model", value: LONG },
      { key: "given", label: "Image", value: "short", title: "registry.example/engine:1.0" },
      { key: "markup", label: "Markup", value: <b>bold</b> },
    ]} /></MemoryRouter>);
    const fig = (key: string) => document.querySelector(`.dp-fig[data-tile="${key}"]`);
    expect(fig("model")?.getAttribute("title")).toBe(LONG);
    expect(fig("given")?.getAttribute("title")).toBe("registry.example/engine:1.0");
    expect(fig("markup")?.hasAttribute("title")).toBe(false);
  });

  it("FY-WEB-1801 a catalog card's model name carries the whole name as its title", async () => {
    const m = {
      id: 5, name: LONG, title: null, source: `hf://acme/${LONG}`, kind: "hf", ref: "main", revision: "abc", file: null, format: "safetensors",
      task: "chat", task_label: "chat", size_bytes: 1024 ** 3, engine_args: {}, recipes: [], deployments: 0, created_by: "owner",
      created_at: "2026-11-10T00:00:00", summary: {}, gguf_files: [], license: "apache-2.0", modalities: [],
    } as unknown as CatalogModel;
    const catalog: CatalogResponse = { models: [m], recipes: [], can_manage: false, can_deploy: false };
    server({ "/api/models": catalog, "/api/machines": fixture });
    mount("/models");
    const link = await screen.findByRole("link", { name: LONG });
    expect(link.closest("h2")?.getAttribute("title")).toBe(LONG);
  });

  it("FY-WEB-1802 a machine card's hardware line carries its whole text as its title", async () => {
    server({ "/api/machines": fixture });
    mount("/machines");
    await waitFor(() => expect(document.querySelectorAll("article.tile .tile-name > span").length).toBeGreaterThan(0));
    for (const span of document.querySelectorAll("article.tile .tile-name > span")) {
      expect(span.getAttribute("title")).toBe(span.textContent);
    }
  });
});
