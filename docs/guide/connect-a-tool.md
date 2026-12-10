# Connect a tool

Agent tools and frameworks talk to Forgeyard's gateway like they talk to OpenAI or Anthropic: you give them the
server's address, an API key and a model name. This page has the settings for eight of them, read from each tool's own
documentation on 2026-12-07. [繁體中文版](zh-TW/connect-a-tool.md)

The console fills the same settings for you: on **API keys**, open **Connect a tool**, pick the tool and the model,
and copy. Right after you create a key, the settings carry that key; at any other time they carry `fyk_…`, to replace
with one of your keys.

## Before you start

You need:

- **The server's address**, as on **API keys → Gateway address**: `https://192.168.1.20:7860/v1`. Claude Code takes
  it without `/v1`.
- **An API key** (`fyk_…`) from **API keys → New key**. Its cloud setting matters only if the model has cloud tiers.
- **A chat model that calls tools** (see [Use tool calling and reasoning](how-to.md#use-tool-calling-and-reasoning)),
  with **enough context** for the tool. Set the context on the deployment (**Change a deployment**, see
  [the how-to](how-to.md#change-a-deployment)).
- **The server's CA file**, `forgeyard-ca.pem`, when the server uses its own certificate authority (the default): from
  **Trust this server**, or `https://192.168.1.20:7860/api/tls/ca.pem`. Each tool reads it from its own setting. With a
  publicly trusted certificate, leave those settings out.

| Tool | Endpoint it calls | Context to give the model | Where it takes the CA file |
|---|---|---|---|
| [Open WebUI](#open-webui) | `/v1/chat/completions` | 8,192 tokens | `AIOHTTP_CLIENT_SSL_CERT_FILE` |
| [Continue](#continue) | `/v1/chat/completions` | 32,768 | `requestOptions.caBundlePath` |
| [Cline and Roo Code](#cline-and-roo-code) | `/v1/chat/completions` | 32,768 | the computer's trust store, or `NODE_EXTRA_CA_CERTS` |
| [n8n](#n8n) | `/v1/chat/completions` | 8,192 | a folder mounted at `/opt/custom-certificates` |
| [LangChain, LlamaIndex, OpenAI Agents SDK](#langchain-llamaindex-and-the-openai-agents-sdk) | `/v1/chat/completions` | 8,192 | the client's `http_client` |
| [Codex CLI](#codex-cli) | `/v1/responses` | 32,768 | `CODEX_CA_CERTIFICATE` |
| [Claude Code](#claude-code) | `/v1/messages` | 100,000 | `NODE_EXTRA_CA_CERTS` |
| [Aider](#aider) | `/v1/chat/completions` | 16,384 | `SSL_CERT_FILE` |

**Which model.** For coding agents (Codex CLI, Claude Code, Cline and Roo Code, Continue, Aider), the recommended
list on **Models → Add a model** has **Qwen3-Coder 30B-A3B**, Qwen's model for code and agents: a mixture of experts
with 3B of its 30.5B parameters active per token. It does not think: the answer starts at once.
Its vLLM entries start it with Qwen's own tool-call parser (`qwen3_coder`); llama.cpp reads its tool calls with the
model's chat template. Deploy it with the context of the table above; what one replica needs, by Forgeyard's
estimate:

| Recommended entry | Engine | Download | Context 32,768 x 4 requests | Context 100,000 x 1 request |
|---|---|---|---|---|
| Qwen3-Coder 30B-A3B | vLLM | 56.9 GiB | 71.3 GiB (an 80 GB card) | 68.4 GiB |
| Qwen3-Coder 30B-A3B (FP8) | vLLM | 29.1 GiB | 43.4 GiB (a 48 GB card) | 40.6 GiB |
| Qwen3-Coder 30B-A3B (GGUF) | llama.cpp, 4-bit | 17.3 GiB | 30.1 GiB of RAM (with 1 request: 21.3 GiB on a 24 GB card) | 27.2 GiB of RAM |

The memory is Forgeyard's estimate (weights, KV cache for that context, engine overhead), shown again when you
deploy. For chat and tools in general, the Qwen3, gpt-oss and Gemma 4 models of the list call tools too.

**The context numbers.** Claude Code's comes from its documentation: it does not compact a conversation before
100,000 tokens, so a smaller context fills up before it compacts. The others are Forgeyard's advice for a session of
some length, **not measured**: the tools' own prompts and tool lists take several thousand tokens before your first
message. A model with less context answers 400 when the prompt does not fit; the console's panel warns when the
deployment's context is below the number in this table.

## Check the connection

Before you set up a tool, check the address, key and model with the OpenAI Python SDK (`pip install openai`), which
uses the same endpoint as most of the tools:

```python
import ssl

from openai import DefaultHttpxClient, OpenAI

ca = ssl.create_default_context(cafile="/path/to/forgeyard-ca.pem")
client = OpenAI(base_url="https://192.168.1.20:7860/v1", api_key="fyk_…", http_client=DefaultHttpxClient(verify=ca))
out = client.chat.completions.create(model="qwen3-4b", messages=[{"role": "user", "content": "Say hi."}])
print(out.choices[0].message.content)
```

And Anthropic's Messages API, which Claude Code uses, with the Anthropic Python SDK (`pip install anthropic`):

```python
import ssl

import anthropic

ca = ssl.create_default_context(cafile="/path/to/forgeyard-ca.pem")
client = anthropic.Anthropic(base_url="https://192.168.1.20:7860", api_key="fyk_…",
                             http_client=anthropic.DefaultHttpxClient(verify=ca))
msg = client.messages.create(model="qwen3-4b", max_tokens=256, messages=[{"role": "user", "content": "Say hi."}])
print(msg.content[-1].text)
```

Each request shows on **Usage → Request log** with the key's name and the model. A 401 is the key, a 404 `model_not_found` the
model name; a certificate error is the CA file (see
[A program does not trust the certificate](troubleshooting.md#a-program-does-not-trust-the-certificate)).

## Open WebUI

Open WebUI calls `/v1/chat/completions` and lists the models from `/v1/models`. In **Admin Panel → Settings →
Connections**, under **OpenAI API**, add a connection:

- **URL**: `https://192.168.1.20:7860/v1`
- **API Key**: `fyk_…`
- **Model IDs** (optional): the models to show, such as `qwen3-4b`; empty shows every model the key may use.

**Verify Connection**, then **Save**. To start it in Docker with the connection and the CA already set:

```bash
docker run -d -p 3000:8080 \
  -e OPENAI_API_BASE_URL=https://192.168.1.20:7860/v1 \
  -e OPENAI_API_KEY=fyk_… \
  -e AIOHTTP_CLIENT_SSL_CERT_FILE=/certs/forgeyard-ca.pem \
  -v /path/to/forgeyard-ca.pem:/certs/forgeyard-ca.pem:ro \
  -v open-webui:/app/backend/data --name open-webui \
  ghcr.io/open-webui/open-webui:main
```

`OPENAI_API_BASE_URL` and `OPENAI_API_KEY` are read on the first start only; after that, change the connection in the
Admin Panel. Models call tools in **Native** mode by default (**Function Calling** in a model's **Advanced
Params**), which sends `tools` to `/v1/chat/completions`. **Check:** pick the model in a new chat and send a message.

## Continue

Continue's `openai` provider calls `/v1/chat/completions` for model names like these (it uses `/responses` only for
OpenAI's o-series and gpt-5 names). In `~/.continue/config.yaml`:

```yaml
name: Forgeyard
version: 0.0.1
schema: v1
models:
  - name: qwen3-4b (Forgeyard)
    provider: openai
    model: qwen3-4b
    apiBase: https://192.168.1.20:7860/v1
    apiKey: fyk_…
    roles: [chat, edit, apply]
    capabilities: [tool_use]
    defaultCompletionOptions:
      contextLength: 32768
    requestOptions:
      caBundlePath: /path/to/forgeyard-ca.pem
```

`capabilities: [tool_use]` turns on Agent mode for the model; `contextLength` is the deployment's context. **Check:**
choose the model in Continue's chat and ask something.

## Cline and Roo Code

Both run in VS Code and call `/v1/chat/completions` through their **OpenAI Compatible** provider. In the extension's
settings:

- **API Provider**: OpenAI Compatible
- **Base URL**: `https://192.168.1.20:7860/v1`
- **API Key**: `fyk_…`
- **Model ID**: `qwen3-4b`
- **Context Window Size** (under the model configuration): the deployment's context

The CA: VS Code can give its extensions the certificates of the computer's trust store (its `http.systemCertificates`
setting, on by default), so add `forgeyard-ca.pem` there (**Trust this server** shows how, per system). Or start VS
Code from a terminal with the file:

```bash
NODE_EXTRA_CA_CERTS=/path/to/forgeyard-ca.pem code
```

**Check:** give Cline a small task, such as "list the files in this folder"; it answers with a tool call.

## n8n

n8n's **OpenAI Chat Model** node does not take another address: use the **Custom Endpoint Chat Model** node, which
calls `/v1/chat/completions` (or `/v1/responses` with **API Format: Responses**). Its **Custom Model Endpoint**
credential:

- **Base URL**: `https://192.168.1.20:7860/v1`
- **Authentication**: Bearer Token
- **API Key**: `fyk_…`

In the node, **Model** stays on **By ID**: type `qwen3-4b`. Connect it to an **AI Agent** node to give the model
tools.

The CA: n8n (1.42 and later) trusts every PEM file in `/opt/custom-certificates`. Put `forgeyard-ca.pem` in a folder
and mount it:

```bash
docker run -d -p 5678:5678 \
  -v /path/to/certs:/opt/custom-certificates \
  -v n8n_data:/home/node/.n8n --name n8n \
  docker.n8n.io/n8nio/n8n
docker exec --user 0 n8n chown -R 1000:1000 /opt/custom-certificates
```

**Check:** **Test step** on the chat model node, or run the workflow.

## LangChain, LlamaIndex and the OpenAI Agents SDK

All three call `/v1/chat/completions` with the OpenAI SDK underneath. Give them the address and key, and the CA
through the SDK's own client class.

LangChain (`pip install langchain-openai`):

```python
import ssl

from openai import DefaultHttpxClient
from langchain_openai import ChatOpenAI

ca = ssl.create_default_context(cafile="/path/to/forgeyard-ca.pem")
llm = ChatOpenAI(model="qwen3-4b", base_url="https://192.168.1.20:7860/v1", api_key="fyk_…",
                 http_client=DefaultHttpxClient(verify=ca))
print(llm.invoke("Hello!").content)
```

`ChatOpenAI` reads only OpenAI's own fields: it drops the model's thinking (`reasoning`, `reasoning_content`). The
answer in `content` is complete.

LlamaIndex (`pip install llama-index-llms-openai-like`):

```python
import ssl

from openai import DefaultHttpxClient
from llama_index.llms.openai_like import OpenAILike

ca = ssl.create_default_context(cafile="/path/to/forgeyard-ca.pem")
llm = OpenAILike(model="qwen3-4b", api_base="https://192.168.1.20:7860/v1", api_key="fyk_…",
                is_chat_model=True, is_function_calling_model=True, context_window=32768,
                http_client=DefaultHttpxClient(verify=ca))
print(llm.complete("Hello!"))
```

The OpenAI Agents SDK (`pip install openai-agents`) uses OpenAI's Responses API by default; with
`OpenAIChatCompletionsModel` it uses chat completions. Its traces go to OpenAI unless you turn them off:

```python
import ssl

from openai import DefaultAsyncHttpxClient
from agents import Agent, AsyncOpenAI, OpenAIChatCompletionsModel, Runner, set_tracing_disabled

set_tracing_disabled(True)
ca = ssl.create_default_context(cafile="/path/to/forgeyard-ca.pem")
client = AsyncOpenAI(base_url="https://192.168.1.20:7860/v1", api_key="fyk_…",
                     http_client=DefaultAsyncHttpxClient(verify=ca))
agent = Agent(name="Assistant", instructions="Answer in one sentence.",
              model=OpenAIChatCompletionsModel(model="qwen3-4b", openai_client=client))
print(Runner.run_sync(agent, "Hello!").final_output)
```

**Check:** each script prints an answer.

## Codex CLI

Codex calls `/v1/responses` only (`wire_api = "responses"` is the one value it accepts). Add Forgeyard as a provider
in `~/.codex/config.toml`:

```toml
model = "qwen3-4b"
model_provider = "forgeyard"
model_context_window = 32768

[model_providers.forgeyard]
name = "Forgeyard"
base_url = "https://192.168.1.20:7860/v1"
env_key = "FORGEYARD_API_KEY"
wire_api = "responses"
```

Then, in a terminal (`CODEX_CA_CERTIFICATE` is the CA file Codex trusts; without it, it reads `SSL_CERT_FILE`):

```bash
export FORGEYARD_API_KEY=fyk_…
export CODEX_CA_CERTIFICATE=/path/to/forgeyard-ca.pem
codex
```

**Forgeyard keeps no response state** ([the Responses API](how-to.md#use-the-responses-api)): every request carries
the whole conversation. Codex over HTTP works this way: OpenAI's gateway requirements for Codex say a stateless
Responses endpoint works with the conversation replayed as input, and `previous_response_id` matters only for its
WebSocket transport. So nothing else is needed. Built-in tools such as web search run at OpenAI and are
refused here; Codex's own tools (shell, file edits) are function calls and work on a model that calls tools.
**Check:** `codex exec "Say hi"` prints an answer.

## Claude Code

Claude Code calls Anthropic's Messages API, `/v1/messages` (and `/v1/messages/count_tokens`, which Forgeyard also
serves). **Anthropic does not support Claude Code with models other than Claude through any gateway**
([Anthropic's LLM gateway page](https://code.claude.com/docs/en/llm-gateway)): it may work with your model, but
problems are yours to solve. In a terminal:

```bash
export ANTHROPIC_BASE_URL=https://192.168.1.20:7860
export ANTHROPIC_AUTH_TOKEN=fyk_…
export ANTHROPIC_MODEL=qwen3-4b
export ANTHROPIC_DEFAULT_OPUS_MODEL=qwen3-4b
export ANTHROPIC_DEFAULT_SONNET_MODEL=qwen3-4b
export ANTHROPIC_DEFAULT_HAIKU_MODEL=qwen3-4b
export CLAUDE_CODE_SUBAGENT_MODEL=qwen3-4b
export CLAUDE_CODE_MAX_CONTEXT_TOKENS=131072
export NODE_EXTRA_CA_CERTS=/path/to/forgeyard-ca.pem
claude
```

- `ANTHROPIC_BASE_URL` is the address **without** `/v1`. `ANTHROPIC_AUTH_TOKEN` sends the key as
  `Authorization: Bearer`; `ANTHROPIC_API_KEY` would send it as `x-api-key`, which Forgeyard also accepts on these
  endpoints, but asks once for approval.
- Claude Code asks for Claude model names for its background tasks, its subagents and the `opus`, `sonnet` and
  `haiku` choices. The `ANTHROPIC_DEFAULT_*_MODEL` and `CLAUDE_CODE_SUBAGENT_MODEL` variables send all of them to your
  model; a request for a Claude name answers 404 `model_not_found`.
- `CLAUDE_CODE_MAX_CONTEXT_TOKENS` is the deployment's context. For a model name it does not know, Claude Code assumes
  1,000,000 tokens and would not compact the conversation in time.
- **Context:** Claude Code's prompts are long, and it does not compact before 100,000 tokens. Give the deployment at
  least that much. In one check (Claude Code 2.1.332, an empty folder, no `CLAUDE.md`, no MCP servers, `claude -p
  "Say hi"`), its first request was 48,928 bytes of system prompt and tool list; with
  `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1` it was 77,519 bytes. At about four bytes per token that is 12,000 to
  20,000 tokens before your first message: an estimate, since the count depends on the model's tokenizer.
- To keep the settings, put the same variables in the `env` block of `~/.claude/settings.json`.

**Check:** `claude -p "Say hi"` prints an answer, and `/status` shows **Anthropic base URL** with your server's
address. Claude Code sends fields that only Anthropic's API knows (`thinking`, `output_config`,
`context_management`). A 400 that names one of them, or says "Extra inputs are not permitted", means the engine refused
it: set `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1`, which leaves out `context_management`.

## Aider

Aider calls `/v1/chat/completions` through LiteLLM; the `openai/` prefix of the model name says so:

```bash
export OPENAI_API_BASE=https://192.168.1.20:7860/v1
export OPENAI_API_KEY=fyk_…
export SSL_CERT_FILE=/path/to/forgeyard-ca.pem
aider --model openai/qwen3-4b
```

Aider does not know your model's context; tell it in `.aider.model.metadata.json` (in your home folder or the
repository's root):

```json
{
  "openai/qwen3-4b": {
    "max_input_tokens": 32768,
    "max_tokens": 32768,
    "max_output_tokens": 8192,
    "input_cost_per_token": 0,
    "output_cost_per_token": 0,
    "litellm_provider": "openai",
    "mode": "chat"
  }
}
```

Aider edits files through its own text formats, not tool calls, so any chat model works. **Check:**
`aider --model openai/qwen3-4b --message "Say hi"` prints an answer.

## Sources and what was tested

The settings come from these pages, read on 2026-12-07:

- Open WebUI: [OpenAI-compatible connections](https://docs.openwebui.com/getting-started/quick-start/connect-a-provider/starting-with-openai-compatible),
  [tools](https://docs.openwebui.com/features/extensibility/plugin/tools),
  [environment variables](https://docs.openwebui.com/reference/env-configuration).
- Continue: [OpenAI provider](https://docs.continue.dev/customize/model-providers/top-level/openai),
  [config.yaml reference](https://docs.continue.dev/reference).
- Cline: [OpenAI Compatible](https://docs.cline.bot/provider-config/openai-compatible).
- n8n: [Custom Endpoint Chat Model](https://docs.n8n.io/integrations/builtin/cluster-nodes/sub-nodes/n8n-nodes-langchain.lmchatcustomendpoint/),
  [its credential](https://docs.n8n.io/integrations/builtin/credentials/custommodelendpoint/),
  [custom certificate authorities](https://docs.n8n.io/hosting/configuration/configuration-examples/custom-certificate-authority/).
- LangChain: [ChatOpenAI](https://docs.langchain.com/oss/python/integrations/chat/openai); LlamaIndex:
  [OpenAILike](https://developers.llamaindex.ai/python/framework-api-reference/llms/openai_like/); OpenAI Agents SDK:
  [models](https://openai.github.io/openai-agents-python/models/).
- Codex: [advanced configuration](https://learn.chatgpt.com/docs/config-file/config-advanced),
  [gateway compatibility](https://learn.chatgpt.com/docs/enterprise/gateway-compatibility),
  [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference),
  [environment variables](https://learn.chatgpt.com/docs/config-file/environment-variables).
- Claude Code: [LLM gateways](https://code.claude.com/docs/en/llm-gateway),
  [connect to a gateway](https://code.claude.com/docs/en/llm-gateway-connect),
  [gateway compatibility](https://code.claude.com/docs/en/llm-gateway-protocol),
  [model configuration](https://code.claude.com/docs/en/model-config),
  [network configuration](https://code.claude.com/docs/en/network-config).
- Aider: [OpenAI compatible APIs](https://aider.chat/docs/llms/openai-compat.html),
  [options](https://aider.chat/docs/config/options.html),
  [model settings](https://aider.chat/docs/config/adv-model-settings.html); LiteLLM:
  [SSL settings](https://docs.litellm.ai/docs/guides/security_settings).

The two checks in [Check the connection](#check-the-connection) and the LangChain, LlamaIndex and Agents SDK
scripts were run against a Forgeyard server, as were the Claude Code settings (with Claude Code 2.1.332). That server
answered from a stand-in for the model, so this says the settings reach the model through Forgeyard, not how well a
model of yours works with each tool. Open WebUI, Continue, Cline, Roo Code, n8n, Codex CLI and Aider were not run for
this page: their settings are as their documentation gives them.
