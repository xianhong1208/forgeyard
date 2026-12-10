// "Connect a tool" (1.6.7, #378 D5): the settings an agent tool needs to use this server, filled with the
// gateway's address, a model's name and a key. The settings come from each tool's own documentation (read
// 2026-12-07; the pages are in docs/guide/connect-a-tool.md). A real key goes in only when the caller passes
// the key that was just created; otherwise the placeholder below stands in for it.

import type { Key } from "../i18n/core";
import type { RouteInfo } from "./types";

export const KEY_PLACEHOLDER = "fyk_…";
export const CA_PATH = "/path/to/forgeyard-ca.pem";
export const CA_DIR = "/path/to/certs";   // n8n reads every PEM file in a folder

export type ConnectInput = {
  gatewayUrl: string;            // this server's /v1 address (KeysResponse.gateway_url)
  model: string;                 // the route's served name
  key?: string | null;           // the key just created, shown once anyway; nothing else
  context?: number | null;       // the model's context in tokens, when Forgeyard knows it
  ca: boolean;                   // the server's certificate comes from its own CA (trust_url is set)
};

export type BlockTitle = Extract<Key, `keys.connect.block.${string}`>;
export type Block =
  | { kind: "code"; title: BlockTitle; text: string }
  | { kind: "fields"; title: BlockTitle; fields: { label: string; value: string }[] };

export type ToolId = "open-webui" | "continue" | "cline" | "n8n" | "frameworks" | "codex" | "claude-code" | "aider";

export type Tool = {
  id: ToolId;
  name: string;
  endpoint: "/v1/chat/completions" | "/v1/responses" | "/v1/messages";
  // The smallest context to give the deployment, in tokens. Claude Code's comes from its documentation (it
  // compacts a conversation at 100,000 tokens at the earliest); the others are Forgeyard's advice, not measured.
  minContext: number;
  // Where the tool takes the server's CA file.
  caVar: string;
  anchor: string;                // its section in docs/guide/connect-a-tool.md
  build: (i: ConnectInput) => Block[];
};

function parts(i: ConnectInput) {
  const v1 = i.gatewayUrl.replace(/\/+$/, "");
  const root = v1.replace(/\/v1$/, "");
  return { v1, root, key: i.key || KEY_PLACEHOLDER, ctx: i.context && i.context > 0 ? i.context : null };
}

export const TOOLS: Tool[] = [
  {
    id: "open-webui", name: "Open WebUI", endpoint: "/v1/chat/completions", minContext: 8192,
    caVar: "AIOHTTP_CLIENT_SSL_CERT_FILE", anchor: "open-webui",
    build: (i) => {
      const p = parts(i);
      const ca = i.ca ? [
        `  -e AIOHTTP_CLIENT_SSL_CERT_FILE=/certs/forgeyard-ca.pem \\`,
        `  -v ${CA_PATH}:/certs/forgeyard-ca.pem:ro \\`,
      ] : [];
      return [
        { kind: "fields", title: "keys.connect.block.form", fields: [
          { label: "URL", value: p.v1 }, { label: "API Key", value: p.key }, { label: "Model IDs", value: i.model },
        ] },
        { kind: "code", title: "keys.connect.block.docker", text: [
          "docker run -d -p 3000:8080 \\",
          `  -e OPENAI_API_BASE_URL=${p.v1} \\`,
          `  -e OPENAI_API_KEY=${p.key} \\`,
          ...ca,
          "  -v open-webui:/app/backend/data --name open-webui \\",
          "  ghcr.io/open-webui/open-webui:main",
        ].join("\n") },
      ];
    },
  },
  {
    id: "continue", name: "Continue", endpoint: "/v1/chat/completions", minContext: 32768,
    caVar: "requestOptions.caBundlePath", anchor: "continue",
    build: (i) => {
      const p = parts(i);
      const lines = [
        "name: Forgeyard",
        "version: 0.0.1",
        "schema: v1",
        "models:",
        `  - name: ${i.model} (Forgeyard)`,
        "    provider: openai",
        `    model: ${i.model}`,
        `    apiBase: ${p.v1}`,
        `    apiKey: ${p.key}`,
        "    roles: [chat, edit, apply]",
        "    capabilities: [tool_use]",
        ...(p.ctx ? ["    defaultCompletionOptions:", `      contextLength: ${p.ctx}`] : []),
        ...(i.ca ? ["    requestOptions:", `      caBundlePath: ${CA_PATH}`] : []),
      ];
      return [{ kind: "code", title: "keys.connect.block.continue", text: lines.join("\n") }];
    },
  },
  {
    id: "cline", name: "Cline / Roo Code", endpoint: "/v1/chat/completions", minContext: 32768,
    caVar: "NODE_EXTRA_CA_CERTS", anchor: "cline-and-roo-code",
    build: (i) => {
      const p = parts(i);
      return [
        { kind: "fields", title: "keys.connect.block.form", fields: [
          { label: "API Provider", value: "OpenAI Compatible" }, { label: "Base URL", value: p.v1 },
          { label: "API Key", value: p.key }, { label: "Model ID", value: i.model },
          ...(p.ctx ? [{ label: "Context Window Size", value: String(p.ctx) }] : []),
        ] },
        ...(i.ca ? [{ kind: "code" as const, title: "keys.connect.block.vscode" as BlockTitle, text: `NODE_EXTRA_CA_CERTS=${CA_PATH} code` }] : []),
      ];
    },
  },
  {
    id: "n8n", name: "n8n", endpoint: "/v1/chat/completions", minContext: 8192,
    caVar: "/opt/custom-certificates", anchor: "n8n",
    build: (i) => {
      const p = parts(i);
      return [
        { kind: "fields", title: "keys.connect.block.n8n", fields: [
          { label: "Base URL", value: p.v1 }, { label: "Authentication", value: "Bearer Token" },
          { label: "API Key", value: p.key }, { label: "Model (By ID)", value: i.model },
        ] },
        ...(i.ca ? [{ kind: "code" as const, title: "keys.connect.block.n8nCa" as BlockTitle,
          text: `docker run -d -p 5678:5678 \\\n  -v ${CA_DIR}:/opt/custom-certificates \\\n  -v n8n_data:/home/node/.n8n --name n8n \\\n  docker.n8n.io/n8nio/n8n\ndocker exec --user 0 n8n chown -R 1000:1000 /opt/custom-certificates` }] : []),
      ];
    },
  },
  {
    id: "frameworks", name: "LangChain / LlamaIndex / OpenAI Agents SDK", endpoint: "/v1/chat/completions", minContext: 8192,
    caVar: "http_client", anchor: "langchain-llamaindex-and-the-openai-agents-sdk",
    build: (i) => {
      const p = parts(i);
      const sslImport = i.ca ? "import ssl\n\n" : "";
      const ctxLine = i.ca ? `ca = ssl.create_default_context(cafile="${CA_PATH}")\n` : "";
      const lc = `${sslImport}${i.ca ? "from openai import DefaultHttpxClient\n" : ""}from langchain_openai import ChatOpenAI  # pip install langchain-openai\n\n${ctxLine}llm = ChatOpenAI(model="${i.model}", base_url="${p.v1}", api_key="${p.key}"${i.ca ? ",\n                 http_client=DefaultHttpxClient(verify=ca)" : ""})\nprint(llm.invoke("Hello!").content)`;
      const li = `${sslImport}${i.ca ? "from openai import DefaultHttpxClient\n" : ""}from llama_index.llms.openai_like import OpenAILike  # pip install llama-index-llms-openai-like\n\n${ctxLine}llm = OpenAILike(model="${i.model}", api_base="${p.v1}", api_key="${p.key}",\n                is_chat_model=True, is_function_calling_model=True${p.ctx ? `, context_window=${p.ctx}` : ""}${i.ca ? ",\n                http_client=DefaultHttpxClient(verify=ca)" : ""})\nprint(llm.complete("Hello!"))`;
      const ag = `${sslImport}${i.ca ? "from openai import DefaultAsyncHttpxClient\n" : ""}from agents import Agent, AsyncOpenAI, OpenAIChatCompletionsModel, Runner, set_tracing_disabled  # pip install openai-agents\n\nset_tracing_disabled(True)  # traces go to OpenAI otherwise\n${ctxLine}client = AsyncOpenAI(base_url="${p.v1}", api_key="${p.key}"${i.ca ? ",\n                     http_client=DefaultAsyncHttpxClient(verify=ca)" : ""})\nagent = Agent(name="Assistant", instructions="Answer in one sentence.",\n              model=OpenAIChatCompletionsModel(model="${i.model}", openai_client=client))\nprint(Runner.run_sync(agent, "Hello!").final_output)`;
      return [
        { kind: "code", title: "keys.connect.block.langchain", text: lc },
        { kind: "code", title: "keys.connect.block.llamaindex", text: li },
        { kind: "code", title: "keys.connect.block.agents", text: ag },
      ];
    },
  },
  {
    id: "codex", name: "Codex CLI", endpoint: "/v1/responses", minContext: 32768,
    caVar: "CODEX_CA_CERTIFICATE", anchor: "codex-cli",
    build: (i) => {
      const p = parts(i);
      const toml = [
        `model = "${i.model}"`,
        `model_provider = "forgeyard"`,
        ...(p.ctx ? [`model_context_window = ${p.ctx}`] : []),
        "",
        "[model_providers.forgeyard]",
        `name = "Forgeyard"`,
        `base_url = "${p.v1}"`,
        `env_key = "FORGEYARD_API_KEY"`,
        `wire_api = "responses"`,
      ].join("\n");
      const shell = [`export FORGEYARD_API_KEY=${p.key}`, ...(i.ca ? [`export CODEX_CA_CERTIFICATE=${CA_PATH}`] : []), "codex"].join("\n");
      return [
        { kind: "code", title: "keys.connect.block.codexConfig", text: toml },
        { kind: "code", title: "keys.connect.block.shell", text: shell },
      ];
    },
  },
  {
    id: "claude-code", name: "Claude Code", endpoint: "/v1/messages", minContext: 100000,
    caVar: "NODE_EXTRA_CA_CERTS", anchor: "claude-code",
    build: (i) => {
      const p = parts(i);
      const lines = [
        `export ANTHROPIC_BASE_URL=${p.root}`,
        `export ANTHROPIC_AUTH_TOKEN=${p.key}`,
        `export ANTHROPIC_MODEL=${i.model}`,
        `export ANTHROPIC_DEFAULT_OPUS_MODEL=${i.model}`,
        `export ANTHROPIC_DEFAULT_SONNET_MODEL=${i.model}`,
        `export ANTHROPIC_DEFAULT_HAIKU_MODEL=${i.model}`,
        `export CLAUDE_CODE_SUBAGENT_MODEL=${i.model}`,
        p.ctx ? `export CLAUDE_CODE_MAX_CONTEXT_TOKENS=${p.ctx}` : "# export CLAUDE_CODE_MAX_CONTEXT_TOKENS=<the model's context>",
        ...(i.ca ? [`export NODE_EXTRA_CA_CERTS=${CA_PATH}`] : []),
        "claude",
      ];
      return [{ kind: "code", title: "keys.connect.block.shell", text: lines.join("\n") }];
    },
  },
  {
    id: "aider", name: "Aider", endpoint: "/v1/chat/completions", minContext: 16384,
    caVar: "SSL_CERT_FILE", anchor: "aider",
    build: (i) => {
      const p = parts(i);
      const shell = [
        `export OPENAI_API_BASE=${p.v1}`,
        `export OPENAI_API_KEY=${p.key}`,
        ...(i.ca ? [`export SSL_CERT_FILE=${CA_PATH}`] : []),
        `aider --model openai/${i.model}`,
      ].join("\n");
      const blocks: Block[] = [{ kind: "code", title: "keys.connect.block.shell", text: shell }];
      if (p.ctx) {
        const meta = JSON.stringify({ [`openai/${i.model}`]: {
          max_input_tokens: p.ctx, max_tokens: p.ctx, max_output_tokens: Math.min(8192, p.ctx),
          input_cost_per_token: 0, output_cost_per_token: 0, litellm_provider: "openai", mode: "chat",
        } }, null, 2);
        blocks.push({ kind: "code", title: "keys.connect.block.aiderMeta", text: meta });
      }
      return blocks;
    },
  },
];

export function toolById(id: string): Tool {
  return TOOLS.find((t) => t.id === id) ?? TOOLS[0];
}

// The context a request to this route can count on: the smallest one known among its enabled targets (a
// deployment's `context` setting, a provider model's `context_length`). Null when none is known (a deployment
// left at the engine's default).
export function routeContext(route: RouteInfo | undefined): number | null {
  if (!route) return null;
  const known = route.targets
    .filter((t) => t.enabled)
    .map((t) => t.deployment?.context ?? t.provider_model?.context_length ?? null)
    .filter((n): n is number => typeof n === "number" && n > 0);
  return known.length ? Math.min(...known) : null;
}

// The context warning: the model's known context is below what the tool needs.
export function tooSmall(tool: Tool, context: number | null): boolean {
  return context !== null && context < tool.minContext;
}
