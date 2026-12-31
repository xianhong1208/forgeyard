// @vitest-environment jsdom
// #684: Add a model → Recommended is filtered by type first (chips with counts, All by default), grouped by the
// list's groups inside a type, and "Fits my machines" keeps what the server says fits now.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { setLang } from "../i18n/lang";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
type Fit = { name: string; gpus: number[] }[] | undefined;

const entry = (name: string, task: string, group: string, over: Record<string, unknown> = {}) => ({
  name, title: name, source: `hf://acme/${name}`, revision: "a".repeat(40), file: null, group, task, format: "safetensors",
  recipe: "vllm", device: "gpu", download_gib: 8, memory_gib: 14.4, gated: false, engine_args: {}, note: "A note.", in_catalog: null,
  license: "apache-2.0", inputs: [], mmproj: null, ...over,
});

const GROUPS = [{ id: "qwen3", title: "Qwen3", description: "" }, { id: "llm", title: "Other open chat models", description: "" },
  { id: "speech", title: "Speech to text", description: "" }, { id: "detection", title: "Object detection", description: "" }];

// Seven entries: three chat (one takes images), an embedding and a reranker under Qwen3, speech, two detection-like.
function models(fits: (name: string) => Fit) {
  const list = [
    entry("qwen3-4b", "chat", "qwen3"), entry("qwen3-32b", "chat", "qwen3", { memory_gib: 71.4 }),
    entry("gemma-3-4b", "chat", "llm", { inputs: ["image"] }), entry("qwen3-embed", "embed", "qwen3"),
    entry("qwen3-rerank", "rerank", "qwen3"), entry("whisper", "asr", "speech", { device: "cpu", memory_gib: 1.8 }),
    entry("rtdetr", "detect", "detection"), entry("sam", "segment", "detection"),
  ];
  return list.map((m) => (fits(m.name) === undefined ? m : { ...m, fits_on: fits(m.name) }));
}

function server(fits: (name: string) => Fit) {
  const fetch = vi.fn(async (url: string) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
      : url === "/api/models" ? { models: [], recipes: [], can_manage: true, can_deploy: true,
        sources: { url_hosts: [], local_dirs: [], hf_endpoint: "https://huggingface.co", allow_private_hosts: false, env_seeds: [],
          hf_token: { set: false, last4: null, updated_by: null, updated_at: null } } }
        : url === "/api/models/recommended" ? { groups: GROUPS, models: models(fits) }
          : url === "/api/machines" ? { machines: [] }
            : url === "/api/deployments" ? { deployments: [], server_time: "", can_manage: true }
              : url === "/api/downloads" ? { downloads: [], can_download: true } : null;
    return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
  });
  vi.stubGlobal("fetch", fetch);
}

function mount() {
  return render(<MemoryRouter initialEntries={["/models"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

const chips = () => within(screen.getByRole("group", { name: /^(Type|類型)$/ }));
const chipTexts = () => chips().getAllByRole("button").map((b) => b.textContent?.replace(/\s+/g, " ").trim());
const shown = () => [...document.querySelectorAll(".rec .strong")].map((e) => e.textContent);
const headings = () => [...document.querySelectorAll(".rec-group h3")].map((e) => e.textContent);
const li = (name: string) => (screen.getByText(name, { selector: ".strong" })).closest("li") as HTMLElement;

const A100 = [{ name: "a100", gpus: [4] }];
const FITS: Record<string, Fit> = { "qwen3-4b": A100, "qwen3-32b": [], "gemma-3-4b": A100, "qwen3-embed": A100, "qwen3-rerank": [],
  whisper: [{ name: "cpu-box", gpus: [] }], rtdetr: [], sam: [] };

afterEach(() => {
  cleanup();
  act(() => setLang("en"));
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Recommended models by type (#684)", () => {
  it("FY-WEB-1523 chips with counts for the types the list has, All first and on; a type shows only its entries under their groups", async () => {
    server((n) => FITS[n]);
    mount();
    await screen.findByText("qwen3-4b", { selector: ".strong" });
    // No video, images or text to speech in this list: no chip for them. A chat model that takes images is in Chat and Vision.
    expect(chipTexts()).toEqual(["All 8", "Chat 3", "Vision 1", "Embeddings & rerank 2", "Speech to text 1", "Detect & classify 2"]);
    expect(chips().getByRole("button", { name: /All/ }).getAttribute("aria-pressed")).toBe("true");
    expect(shown()).toHaveLength(8);
    fireEvent.click(chips().getByRole("button", { name: /Chat/ }));
    expect(chips().getByRole("button", { name: /Chat/ }).getAttribute("aria-pressed")).toBe("true");
    expect(chips().getByRole("button", { name: /All/ }).getAttribute("aria-pressed")).toBe("false");
    expect(shown()).toEqual(["qwen3-4b", "qwen3-32b", "gemma-3-4b"]);
    expect(headings()).toEqual(["Qwen3", "Other open chat models"]);
    fireEvent.click(chips().getByRole("button", { name: /Embeddings/ }));
    expect(shown()).toEqual(["qwen3-embed", "qwen3-rerank"]);
    expect(headings()).toEqual(["Qwen3"]);
    fireEvent.click(chips().getByRole("button", { name: /Vision/ }));
    expect(shown()).toEqual(["gemma-3-4b"]);
    fireEvent.click(chips().getByRole("button", { name: /Detect/ }));
    expect(shown()).toEqual(["rtdetr", "sam"]);
  });

  it("FY-WEB-1524 each entry says where it fits now or what it needs; Fits my machines keeps the fitting ones and the counts follow", async () => {
    server((n) => FITS[n]);
    mount();
    await screen.findByText("qwen3-4b", { selector: ".strong" });
    expect(within(li("qwen3-4b")).getByText("Fits now on a100 (GPU #4).")).toBeTruthy();
    expect(within(li("whisper")).getByText("Fits now on cpu-box (CPU).")).toBeTruthy();
    expect(within(li("qwen3-32b")).getByText("Needs 71.4 GiB of GPU memory; no machine has that free now.")).toBeTruthy();
    const toggle = screen.getByLabelText("Fits my machines") as HTMLInputElement;
    expect(toggle.checked).toBe(false);
    fireEvent.click(toggle);
    expect(shown()).toEqual(["qwen3-4b", "qwen3-embed", "gemma-3-4b", "whisper"]);
    expect(chipTexts()).toEqual(["All 4", "Chat 2", "Vision 1", "Embeddings & rerank 1", "Speech to text 1", "Detect & classify 0"]);
    fireEvent.click(chips().getByRole("button", { name: /Detect/ }));
    expect(shown()).toEqual([]);
    expect(screen.getByText("No recommended model of this type fits on your machines now.")).toBeTruthy();
    fireEvent.click(toggle);
    expect(shown()).toEqual(["rtdetr", "sam"]);
  });

  it("FY-WEB-1525 without the server's fit answer there is no fit line and the toggle is off and disabled", async () => {
    server(() => undefined);
    mount();
    await screen.findByText("qwen3-4b", { selector: ".strong" });
    expect(document.querySelector(".rec-fit, .rec-nofit")).toBeNull();
    const toggle = screen.getByLabelText("Fits my machines") as HTMLInputElement;
    expect(toggle.disabled).toBe(true);
    expect(within(li("qwen3-32b")).getByText(/one copy needs about 71.4 GiB of GPU memory/)).toBeTruthy();
  });

  it("FY-WEB-1526 zh-TW: the chips, the toggle and the fit lines in Taiwan wording", async () => {
    server((n) => FITS[n]);
    act(() => setLang("zh-TW"));
    mount();
    await screen.findByText("qwen3-4b", { selector: ".strong" });
    await waitFor(() => expect(chipTexts()).toEqual(["全部 8", "對話 3", "視覺 1", "嵌入與重排序 2", "語音轉文字 1", "偵測與分類 2"]));
    expect(screen.getByLabelText("只看我的機器放得下的")).toBeTruthy();
    expect(within(li("qwen3-4b")).getByText("現在放得進：a100 的 GPU #4。")).toBeTruthy();
    expect(within(li("qwen3-32b")).getByText("需要 71.4 GiB 的 GPU 記憶體；目前沒有機器空出這麼多。")).toBeTruthy();
  });
});
