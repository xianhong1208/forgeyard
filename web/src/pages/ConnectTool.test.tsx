// @vitest-environment jsdom
// "Connect a tool" on the API keys page (1.6.7, #378 D5): settings per tool with this server's address and the
// chosen model, the context warning, the CA, and never a key value except the one just created.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import { routeContext, TOOLS, tooSmall, toolById, type Block } from "../lib/connect";
import type { ApiKey, KeysResponse, RouteInfo } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const NEW_KEY = "fyk_SECRETVALUE0123456789";
const V1 = "https://forge.lan:7860/v1";

const key = (over: Partial<ApiKey> = {}): ApiKey => ({
  id: "k1", name: "laptop", prefix: "fyk_AbCdEfGh", models: null, rpm: null, tpm: null, effective_rpm: 60, effective_tpm: null,
  expires_at: null, created_at: "2026-11-10T10:00:00Z", last_used_at: null, revoked_at: null, revoked_by: null, status: "active",
  user: { id: 1, username: "owner" }, this_minute: { requests: 0, tokens: 0 }, cloud: "off", ...over,
});
const keys = (over: Partial<KeysResponse> = {}): KeysResponse => ({
  keys: [key()], limits: { default_rpm: 60, default_tpm: null, max_rpm: 120, max_tpm: null }, is_admin: true,
  gateway_url: V1, trust_url: "https://forge.lan:7860/trust",
  models: [{ name: "qwen3-coder", api: "openai-chat" }, { name: "small-chat", api: "openai-chat" }, { name: "embed", api: "openai-embeddings" }],
  cloud: { default: "off", max: "off" }, ...over,
});

let next = 0;
const target = (context: number | null, over: Record<string, unknown> = {}) => ({
  id: ++next, tier: 0, kind: "local", weight: 1, enabled: true, upstream_model: null, cloud: false, provider_model: null,
  deployment: { id: next, name: `d${next}`, served_name: "x", ready: 1, replicas: 1, concurrency: 4, context }, ...over,
});
const route = (served_name: string, targets: unknown[]) => ({
  id: ++next, served_name, api: "openai-chat", upstream_model: null, deployment_id: null, local_only: false, spill_on_long_prompt: false,
  wait_ms: 0, kind: "local", has_local: true, has_cloud: false, endpoints: [], targets, usable: true,
}) as unknown as RouteInfo;
const ROUTES = () => [route("qwen3-coder", [target(131072)]), route("small-chat", [target(8192)])];

function server(over: Partial<KeysResponse> = {}, routes: RouteInfo[] = ROUTES()) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state" ? { status: 200, body: { needs_setup: false, registration: "off", user: OWNER } }
      : url === "/api/keys" && init?.method === "POST"
        ? { status: 201, body: { key: NEW_KEY, gateway_url: V1, trust_url: over.trust_url === undefined ? "https://forge.lan:7860/trust" : over.trust_url,
          api_key: key({ id: "k2", name: "ci", prefix: "fyk_SECRETVA" }) } }
        : url.startsWith("/api/keys") ? { status: 200, body: keys(over) }
          : url === "/api/routes" ? { status: 200, body: { routes, cloud: "off", is_admin: true } }
            : { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  }));
}

function mount() {
  return render(<MemoryRouter initialEntries={["/keys"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

const panel = async () => {
  const p = (await screen.findByRole("heading", { name: "Connect a tool" })).closest("section") as HTMLElement;
  return p;
};
const pick = (p: HTMLElement, tool: string, model?: string) => {
  fireEvent.change(within(p).getByLabelText("Tool"), { target: { value: tool } });
  if (model) fireEvent.change(within(p).getByLabelText("Model"), { target: { value: model } });
};
const text = (blocks: Block[]) => blocks.map((b) => (b.kind === "code" ? b.text : b.fields.map((f) => `${f.label}: ${f.value}`).join("\n"))).join("\n");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("Connect a tool: the settings", () => {
  it("FY-WEB-1193: every tool's settings carry this server's address, the model's name and the key placeholder", () => {
    for (const tool of TOOLS) {
      const s = text(tool.build({ gatewayUrl: V1, model: "qwen3-coder", ca: false }));
      // Claude Code takes the address without /v1 (it adds /v1/messages); the others take the /v1 address.
      expect(s, tool.id).toContain(tool.id === "claude-code" ? "https://forge.lan:7860" : V1);
      expect(s, tool.id).toContain("qwen3-coder");
      expect(s, tool.id).toContain("fyk_…");
      expect(s, tool.id).not.toContain("forgeyard-ca.pem");
    }
    const cc = text(toolById("claude-code").build({ gatewayUrl: V1, model: "qwen3-coder", ca: true, context: 131072 }));
    for (const line of ["export ANTHROPIC_BASE_URL=https://forge.lan:7860\n", "export ANTHROPIC_AUTH_TOKEN=fyk_…", "export ANTHROPIC_MODEL=qwen3-coder",
      "export ANTHROPIC_DEFAULT_HAIKU_MODEL=qwen3-coder", "export CLAUDE_CODE_SUBAGENT_MODEL=qwen3-coder",
      "export CLAUDE_CODE_MAX_CONTEXT_TOKENS=131072", "export NODE_EXTRA_CA_CERTS=/path/to/forgeyard-ca.pem"]) expect(cc).toContain(line);
    expect(cc).not.toContain("/v1");
    const codex = text(toolById("codex").build({ gatewayUrl: V1 + "/", model: "qwen3-coder", ca: true, context: 65536 }));
    for (const line of ['model = "qwen3-coder"', 'model_provider = "forgeyard"', "model_context_window = 65536", `base_url = "${V1}"`,
      'wire_api = "responses"', 'env_key = "FORGEYARD_API_KEY"', "export FORGEYARD_API_KEY=fyk_…",
      "export CODEX_CA_CERTIFICATE=/path/to/forgeyard-ca.pem"]) expect(codex).toContain(line);
    const cont = text(toolById("continue").build({ gatewayUrl: V1, model: "qwen3-coder", ca: true, context: 32768 }));
    for (const line of ["provider: openai", `apiBase: ${V1}`, "capabilities: [tool_use]", "contextLength: 32768", "caBundlePath: /path/to/forgeyard-ca.pem"])
      expect(cont).toContain(line);
    const aider = text(toolById("aider").build({ gatewayUrl: V1, model: "qwen3-coder", ca: true, context: 32768 }));
    for (const line of [`export OPENAI_API_BASE=${V1}`, "aider --model openai/qwen3-coder", "export SSL_CERT_FILE=/path/to/forgeyard-ca.pem", '"openai/qwen3-coder"', '"max_input_tokens": 32768'])
      expect(aider).toContain(line);
    const owui = text(toolById("open-webui").build({ gatewayUrl: V1, model: "qwen3-coder", ca: true }));
    for (const line of [`URL: ${V1}`, `OPENAI_API_BASE_URL=${V1}`, "AIOHTTP_CLIENT_SSL_CERT_FILE=/certs/forgeyard-ca.pem"]) expect(owui).toContain(line);
    const n8n = text(toolById("n8n").build({ gatewayUrl: V1, model: "qwen3-coder", ca: true }));
    for (const line of [`Base URL: ${V1}`, "Authentication: Bearer Token", "Model (By ID): qwen3-coder", ":/opt/custom-certificates"]) expect(n8n).toContain(line);
    const fw = text(toolById("frameworks").build({ gatewayUrl: V1, model: "qwen3-coder", ca: true }));
    for (const line of [`ChatOpenAI(model="qwen3-coder", base_url="${V1}"`, "OpenAILike(", "OpenAIChatCompletionsModel(", "set_tracing_disabled(True)",
      'cafile="/path/to/forgeyard-ca.pem"']) expect(fw).toContain(line);
  });

  it("FY-WEB-1194: the context lines appear only when Forgeyard knows the model's context", () => {
    const cc = text(toolById("claude-code").build({ gatewayUrl: V1, model: "m", ca: false, context: null }));
    expect(cc).not.toMatch(/^export CLAUDE_CODE_MAX_CONTEXT_TOKENS/m);
    expect(text(toolById("codex").build({ gatewayUrl: V1, model: "m", ca: false, context: 0 }))).not.toContain("model_context_window");
    expect(text(toolById("continue").build({ gatewayUrl: V1, model: "m", ca: false }))).not.toContain("contextLength");
    expect(text(toolById("aider").build({ gatewayUrl: V1, model: "m", ca: false }))).not.toContain("max_input_tokens");
  });

  it("FY-WEB-1195: a route's context is the smallest known one among its enabled targets", () => {
    expect(routeContext(undefined)).toBeNull();
    expect(routeContext(route("a", [target(null), target(0)]))).toBeNull();
    expect(routeContext(route("a", [target(131072), target(8192, { enabled: false }), target(32768)]))).toBe(32768);
    expect(routeContext(route("a", [target(null, { kind: "provider", deployment: null,
      provider_model: { id: 1, upstream_model: "gpt", display_name: null, api: "openai-chat", context_length: 16000, provider: {} } })]))).toBe(16000);
    expect(tooSmall(toolById("claude-code"), 99999)).toBe(true);
    expect(tooSmall(toolById("claude-code"), 100000)).toBe(false);
    expect(tooSmall(toolById("claude-code"), null)).toBe(false);
  });
});

describe("Connect a tool: the panel", () => {
  it("FY-WEB-1196: fills the settings with the server's address and the chosen model, with copy buttons", async () => {
    server();
    mount();
    const p = await panel();
    expect(within(p).queryByText(/POST/)).toBeNull();   // nothing until a tool is chosen
    pick(p, "codex", "small-chat");
    expect(within(p).getByText("POST /v1/responses")).toBeTruthy();
    const config = within(p).getByLabelText("~/.codex/config.toml");
    expect(config.textContent).toContain('model = "small-chat"');
    expect(config.textContent).toContain(`base_url = "${V1}"`);
    expect(within(p).getAllByRole("button", { name: "Copy" }).length).toBe(2);
    pick(p, "cline", "qwen3-coder");
    expect(within(p).getByLabelText("Base URL").textContent).toBe(V1);
    expect(within(p).getByLabelText("Model ID").textContent).toBe("qwen3-coder");
    expect(within(p).getByLabelText("Context Window Size").textContent).toBe("131072");
    // Only chat models are offered.
    expect(within(within(p).getByLabelText("Model")).queryByText("embed")).toBeNull();
    const link = within(p).getByRole("link", { name: /Connect Cline \/ Roo Code/ });
    expect(link.getAttribute("href")).toBe("/guide/en/connect-a-tool#cline-and-roo-code");
  });

  it("FY-WEB-1197: warns when the model's context is below the tool's minimum, not otherwise", async () => {
    server();
    mount();
    const p = await panel();
    pick(p, "claude-code", "small-chat");
    expect(within(p).getByRole("status").textContent).toMatch(/small-chat has 8,192 tokens of context, less than the 100,000 that Claude Code needs/);
    pick(p, "open-webui", "small-chat");   // 8,192 is enough for Open WebUI
    expect(within(p).queryByText(/less than the/)).toBeNull();
    pick(p, "claude-code", "qwen3-coder");   // 131,072
    expect(within(p).queryByText(/less than the/)).toBeNull();
    expect(within(p).getByText(/qwen3-coder has 131,072\./)).toBeTruthy();
  });

  it("FY-WEB-1198: an unknown context gives no warning and says so", async () => {
    server({}, [route("qwen3-coder", [target(null)])]);
    mount();
    const p = await panel();
    pick(p, "claude-code", "qwen3-coder");
    expect(within(p).getByText(/does not know the context of qwen3-coder/)).toBeTruthy();
    expect(within(p).queryByText(/less than the/)).toBeNull();
    expect(within(p).getByLabelText("In a terminal").textContent).toContain("# export CLAUDE_CODE_MAX_CONTEXT_TOKENS=<the model's context>");
  });

  it("FY-WEB-1199: never shows a key value, except the key just created, and only until Done", async () => {
    server();
    mount();
    const p = await panel();
    for (const tool of TOOLS) {
      pick(p, tool.id);
      expect(p.textContent, tool.id).toContain("fyk_…");
      expect(p.textContent, tool.id).not.toContain("fyk_AbCdEfGh");
    }
    fireEvent.click(screen.getByRole("button", { name: /New key/ }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "ci" } });
    fireEvent.click(screen.getByRole("button", { name: /Create key/ }));
    await waitFor(() => expect(p.textContent).toContain(NEW_KEY));
    pick(p, "claude-code");
    expect(within(p).getByLabelText("In a terminal").textContent).toContain(`export ANTHROPIC_AUTH_TOKEN=${NEW_KEY}`);
    expect(within(p).getByText(/The key you just created is in these settings/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await waitFor(() => expect(p.textContent).not.toContain(NEW_KEY));
    expect(within(p).getByLabelText("In a terminal").textContent).toContain("export ANTHROPIC_AUTH_TOKEN=fyk_…");
  });

  it("FY-WEB-1200: the CA's download link and variable when the server has its own CA, none otherwise", async () => {
    server();
    mount();
    let p = await panel();
    pick(p, "codex");
    const a = within(p).getByRole("link", { name: /forgeyard-ca\.pem/ });
    expect(a.getAttribute("href")).toBe("/api/tls/ca.pem");
    expect(within(p).getByText("CODEX_CA_CERTIFICATE")).toBeTruthy();
    cleanup();
    server({ trust_url: null });
    mount();
    p = await panel();
    pick(p, "codex");
    expect(within(p).queryByRole("link", { name: /forgeyard-ca\.pem/ })).toBeNull();
    expect(p.textContent).not.toContain("CODEX_CA_CERTIFICATE");
  });

  it("FY-WEB-1201: the panel speaks Traditional Chinese", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    server();
    mount();
    const p = (await screen.findByRole("heading", { name: "連接工具" })).closest("section") as HTMLElement;
    fireEvent.change(within(p).getByLabelText("工具"), { target: { value: "claude-code" } });
    fireEvent.change(within(p).getByLabelText("模型"), { target: { value: "small-chat" } });
    expect(within(p).getByRole("status").textContent).toContain("比 Claude Code 需要的 100,000 個少");
    expect(within(p).getByText(/Anthropic 不支援 Claude Code/)).toBeTruthy();
  });
});
