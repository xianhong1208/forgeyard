# 連接工具

代理工具和開發框架連到 Forgeyard 的閘道，就跟連到 OpenAI 或 Anthropic 一樣：給它伺服器位址、API 金鑰和模型名稱。這一頁整理了八個工具的設定，內容依各工具自己的文件（2026-12-07 讀取）。[English](../connect-a-tool.md)

主控台也會幫你填好同樣的設定：在 **API 金鑰** 打開 **連接工具**，選工具和模型，然後複製。剛建立金鑰時，設定裡帶的就是那把金鑰；其他時候帶的是 `fyk_…`，請換成你自己的一把金鑰。

## 開始之前

你需要：

- **伺服器位址**，也就是 **API 金鑰 → 閘道位址** 上的那個：`https://192.168.1.20:7860/v1`。Claude Code 要用不含 `/v1` 的位址。
- **一把 API 金鑰**（`fyk_…`），從 **API 金鑰 → 新增金鑰** 建立。只有模型有雲端層時，金鑰的雲端設定才有影響。
- **一個會呼叫工具的對話模型**（請見[使用工具呼叫與思考](how-to.md#use-tool-calling-and-reasoning)），而且**上下文要夠長**，夠工具使用。上下文長度在部署上設定（請見操作指南的[變更部署](how-to.md#change-a-deployment)）。
- **伺服器的 CA 檔** `forgeyard-ca.pem`：伺服器用自己的憑證授權單位時（預設如此）才需要，從 **信任這台伺服器** 下載，或從 `https://192.168.1.20:7860/api/tls/ca.pem` 下載。每個工具從自己的設定讀取它。伺服器若用公開信任的憑證，就不用設這些。

| 工具 | 呼叫的端點 | 模型至少要有的上下文 | CA 檔設在哪裡 |
|---|---|---|---|
| [Open WebUI](#open-webui) | `/v1/chat/completions` | 8,192 個 token | `AIOHTTP_CLIENT_SSL_CERT_FILE` |
| [Continue](#continue) | `/v1/chat/completions` | 32,768 | `requestOptions.caBundlePath` |
| [Cline 與 Roo Code](#cline-and-roo-code) | `/v1/chat/completions` | 32,768 | 電腦的信任清單，或 `NODE_EXTRA_CA_CERTS` |
| [n8n](#n8n) | `/v1/chat/completions` | 8,192 | 掛到 `/opt/custom-certificates` 的資料夾 |
| [LangChain、LlamaIndex、OpenAI Agents SDK](#langchain-llamaindex-and-the-openai-agents-sdk) | `/v1/chat/completions` | 8,192 | 用戶端的 `http_client` |
| [Codex CLI](#codex-cli) | `/v1/responses` | 32,768 | `CODEX_CA_CERTIFICATE` |
| [Claude Code](#claude-code) | `/v1/messages` | 100,000 | `NODE_EXTRA_CA_CERTS` |
| [Aider](#aider) | `/v1/chat/completions` | 16,384 | `SSL_CERT_FILE` |

**選哪個模型。** 給寫程式的代理工具（Codex CLI、Claude Code、Cline 與 Roo Code、Continue、Aider）用，**模型 → 新增模型** 的推薦清單有 **Qwen3-Coder 30B-A3B**，是 Qwen 為程式碼和代理工具做的模型：混合專家架構，30.5B 個參數中每個 token 只用到 3B。它不思考，回答直接開始。它的 vLLM 項目會用 Qwen 自己的工具呼叫解析器（`qwen3_coder`）啟動；llama.cpp 則用模型的對話範本讀取工具呼叫。部署時把上下文設成上表的數字；依 Forgeyard 的估算，一個副本需要：

| 推薦項目 | 引擎 | 下載 | 上下文 32,768 x 4 個請求 | 上下文 100,000 x 1 個請求 |
|---|---|---|---|---|
| Qwen3-Coder 30B-A3B | vLLM | 56.9 GiB | 71.3 GiB（80 GB 的卡） | 68.4 GiB |
| Qwen3-Coder 30B-A3B (FP8) | vLLM | 29.1 GiB | 43.4 GiB（48 GB 的卡） | 40.6 GiB |
| Qwen3-Coder 30B-A3B (GGUF) | llama.cpp，4 位元 | 17.3 GiB | 30.1 GiB 記憶體（1 個請求時 21.3 GiB，放得進 24 GB 的卡） | 27.2 GiB 記憶體 |

記憶體是 Forgeyard 的估算（權重、該上下文的 KV 快取、引擎額外用量），部署時會再顯示一次。一般的對話和工具呼叫，清單裡的 Qwen3、gpt-oss 和 Gemma 4 模型也都會呼叫工具。

**這些上下文數字的來源。** Claude Code 的數字來自它的文件：它最早要到 100,000 個 token 才會壓縮對話，上下文比這小，會在壓縮之前就塞滿。其他的數字是 Forgeyard 針對一段有點長度的工作階段給的建議，**沒有實際量測**：工具自己的提示詞和工具清單，在你的第一則訊息之前就占了好幾千個 token。提示詞放不下時，模型會回 400；主控台的面板會在部署的上下文低於表中數字時提出警告。

## 檢查連線

設定工具之前，先用 OpenAI Python SDK（`pip install openai`）檢查位址、金鑰和模型；大多數工具用的也是這個端點：

```python
import ssl

from openai import DefaultHttpxClient, OpenAI

ca = ssl.create_default_context(cafile="/path/to/forgeyard-ca.pem")
client = OpenAI(base_url="https://192.168.1.20:7860/v1", api_key="fyk_…", http_client=DefaultHttpxClient(verify=ca))
out = client.chat.completions.create(model="qwen3-4b", messages=[{"role": "user", "content": "Say hi."}])
print(out.choices[0].message.content)
```

再檢查 Claude Code 用的 Anthropic Messages API，用 Anthropic Python SDK（`pip install anthropic`）：

```python
import ssl

import anthropic

ca = ssl.create_default_context(cafile="/path/to/forgeyard-ca.pem")
client = anthropic.Anthropic(base_url="https://192.168.1.20:7860", api_key="fyk_…",
                             http_client=anthropic.DefaultHttpxClient(verify=ca))
msg = client.messages.create(model="qwen3-4b", max_tokens=256, messages=[{"role": "user", "content": "Say hi."}])
print(msg.content[-1].text)
```

每個請求都會出現在 **用量 → 請求紀錄**，標出金鑰名稱和模型。401 是金鑰的問題，404 `model_not_found` 是模型名稱的問題；憑證錯誤則是 CA 檔的問題（請見[程式不信任憑證](troubleshooting.md#a-program-does-not-trust-the-certificate)）。

## Open WebUI

Open WebUI 呼叫 `/v1/chat/completions`，並從 `/v1/models` 列出模型。在 **Admin Panel → Settings → Connections** 的 **OpenAI API** 下新增一個連線：

- **URL**：`https://192.168.1.20:7860/v1`
- **API Key**：`fyk_…`
- **Model IDs**（選填）：要顯示的模型，例如 `qwen3-4b`；留空會顯示這把金鑰能用的所有模型。

按 **Verify Connection**，再按 **Save**。要在 Docker 啟動時就帶好連線和 CA：

```bash
docker run -d -p 3000:8080 \
  -e OPENAI_API_BASE_URL=https://192.168.1.20:7860/v1 \
  -e OPENAI_API_KEY=fyk_… \
  -e AIOHTTP_CLIENT_SSL_CERT_FILE=/certs/forgeyard-ca.pem \
  -v /path/to/forgeyard-ca.pem:/certs/forgeyard-ca.pem:ro \
  -v open-webui:/app/backend/data --name open-webui \
  ghcr.io/open-webui/open-webui:main
```

`OPENAI_API_BASE_URL` 和 `OPENAI_API_KEY` 只在第一次啟動時讀取，之後請在 Admin Panel 修改連線。模型預設用 **Native** 模式呼叫工具（在模型的 **Advanced Params** 裡的 **Function Calling**），也就是把 `tools` 送到 `/v1/chat/completions`。**檢查：**開一個新對話，選這個模型，送出一則訊息。

## Continue

對這類模型名稱，Continue 的 `openai` 供應商呼叫 `/v1/chat/completions`（只有 OpenAI 的 o 系列和 gpt-5 名稱才用 `/responses`）。在 `~/.continue/config.yaml`：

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

`capabilities: [tool_use]` 讓這個模型可以用 Agent 模式；`contextLength` 填部署的上下文長度。**檢查：**在 Continue 的對話選這個模型，問一個問題。

## Cline 與 Roo Code

兩者都在 VS Code 裡執行，透過 **OpenAI Compatible** 供應商呼叫 `/v1/chat/completions`。在擴充套件的設定裡：

- **API Provider**：OpenAI Compatible
- **Base URL**：`https://192.168.1.20:7860/v1`
- **API Key**：`fyk_…`
- **Model ID**：`qwen3-4b`
- **Context Window Size**（在模型設定裡）：部署的上下文長度

CA：VS Code 可以把電腦信任清單裡的憑證交給擴充套件（它的 `http.systemCertificates` 設定，預設開啟），所以把 `forgeyard-ca.pem` 加進信任清單即可（**信任這台伺服器** 頁面有各系統的做法）。也可以在終端機帶著這個檔案啟動 VS Code：

```bash
NODE_EXTRA_CA_CERTS=/path/to/forgeyard-ca.pem code
```

**檢查：**給 Cline 一個小任務，例如「列出這個資料夾裡的檔案」；它會用工具呼叫回應。

## n8n

n8n 的 **OpenAI Chat Model** 節點不能改連線位址：請改用 **Custom Endpoint Chat Model** 節點，它呼叫 `/v1/chat/completions`（**API Format** 選 **Responses** 時呼叫 `/v1/responses`）。它的 **Custom Model Endpoint** 憑證：

- **Base URL**：`https://192.168.1.20:7860/v1`
- **Authentication**：Bearer Token
- **API Key**：`fyk_…`

在節點裡，**Model** 維持 **By ID**，填入 `qwen3-4b`。把它接到 **AI Agent** 節點，模型就能使用工具。

CA：n8n（1.42 以後）會信任 `/opt/custom-certificates` 裡的每個 PEM 檔。把 `forgeyard-ca.pem` 放進一個資料夾，再掛進容器：

```bash
docker run -d -p 5678:5678 \
  -v /path/to/certs:/opt/custom-certificates \
  -v n8n_data:/home/node/.n8n --name n8n \
  docker.n8n.io/n8nio/n8n
docker exec --user 0 n8n chown -R 1000:1000 /opt/custom-certificates
```

**檢查：**在對話模型節點按 **Test step**，或執行整個工作流程。

## LangChain、LlamaIndex 與 OpenAI Agents SDK

三者底層都用 OpenAI SDK 呼叫 `/v1/chat/completions`。給它們位址和金鑰，CA 則透過 SDK 自己的用戶端類別傳入。

LangChain（`pip install langchain-openai`）：

```python
import ssl

from openai import DefaultHttpxClient
from langchain_openai import ChatOpenAI

ca = ssl.create_default_context(cafile="/path/to/forgeyard-ca.pem")
llm = ChatOpenAI(model="qwen3-4b", base_url="https://192.168.1.20:7860/v1", api_key="fyk_…",
                 http_client=DefaultHttpxClient(verify=ca))
print(llm.invoke("Hello!").content)
```

`ChatOpenAI` 只讀 OpenAI 自己定義的欄位：模型的思考內容（`reasoning`、`reasoning_content`）會被丟掉。`content` 裡的回答是完整的。

LlamaIndex（`pip install llama-index-llms-openai-like`）：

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

OpenAI Agents SDK（`pip install openai-agents`）預設用 OpenAI 的 Responses API；用 `OpenAIChatCompletionsModel` 時改用 chat completions。它的追蹤紀錄預設會送到 OpenAI，請關掉：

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

**檢查：**每個程式都會印出一段回答。

## Codex CLI

Codex 只呼叫 `/v1/responses`（`wire_api = "responses"` 是它唯一接受的值）。在 `~/.codex/config.toml` 把 Forgeyard 加成一個供應商：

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

然後在終端機執行（`CODEX_CA_CERTIFICATE` 是 Codex 信任的 CA 檔；沒有設時它讀 `SSL_CERT_FILE`）：

```bash
export FORGEYARD_API_KEY=fyk_…
export CODEX_CA_CERTIFICATE=/path/to/forgeyard-ca.pem
codex
```

**Forgeyard 不保存回應**（[Responses API](how-to.md#use-the-responses-api)）：每個請求都要帶著整段對話。Codex 透過 HTTP 連線時本來就是這樣：OpenAI 為 Codex 寫的閘道相容性要求說，無狀態的 Responses 端點只要收到重送的整段對話就能運作，`previous_response_id` 只跟它的 WebSocket 連線方式有關。所以不需要其他設定。網頁搜尋這類內建工具是在 OpenAI 那邊執行的，這裡會拒絕；Codex 自己的工具（shell、編輯檔案）是函式呼叫，在會呼叫工具的模型上都能用。**檢查：**`codex exec "Say hi"` 會印出回答。

## Claude Code

Claude Code 呼叫 Anthropic 的 Messages API，也就是 `/v1/messages`（以及 `/v1/messages/count_tokens`，Forgeyard 也提供）。**Anthropic 不支援 Claude Code 透過任何閘道使用 Claude 以外的模型**（[Anthropic 的 LLM gateway 頁面](https://code.claude.com/docs/en/llm-gateway)）：接你的模型也許能用，但出了問題要自己解決。在終端機：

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

- `ANTHROPIC_BASE_URL` 是**不含** `/v1` 的位址。`ANTHROPIC_AUTH_TOKEN` 會把金鑰放在 `Authorization: Bearer` 送出；改用 `ANTHROPIC_API_KEY` 則放在 `x-api-key`，Forgeyard 在這兩個端點也接受，但 Claude Code 會先問一次是否核准。
- Claude Code 的背景工作、子代理，以及 `opus`、`sonnet`、`haiku` 這幾個選項，都會要求 Claude 的模型名稱。`ANTHROPIC_DEFAULT_*_MODEL` 和 `CLAUDE_CODE_SUBAGENT_MODEL` 這幾個變數把它們全部導到你的模型；要求 Claude 模型名稱的請求會得到 404 `model_not_found`。
- `CLAUDE_CODE_MAX_CONTEXT_TOKENS` 填部署的上下文長度。遇到不認得的模型名稱，Claude Code 會假設有 1,000,000 個 token，來不及壓縮對話。
- **上下文：**Claude Code 的提示詞很長，而且最早要到 100,000 個 token 才會壓縮。請讓部署至少有這麼多上下文。在一次檢查中（Claude Code 2.1.332、空資料夾、沒有 `CLAUDE.md`、沒有 MCP 伺服器，執行 `claude -p "Say hi"`），它的第一個請求光是系統提示詞和工具清單就有 48,928 個位元組；設定 `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1` 時則是 77,519 個位元組。以大約每個 token 四個位元組估算，在你的第一則訊息之前就有 12,000 到 20,000 個 token：這只是估計，實際數量取決於模型的分詞器。
- 想保留這些設定，把同樣的變數放進 `~/.claude/settings.json` 的 `env` 區塊。

**檢查：**`claude -p "Say hi"` 會印出回答，`/status` 的 **Anthropic base URL** 顯示你的伺服器位址。Claude Code 會送出只有 Anthropic API 認得的欄位（`thinking`、`output_config`、`context_management`）。如果出現 400，訊息提到其中一個，或寫著「Extra inputs are not permitted」，表示推論引擎拒絕了它：請設定 `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1`，這樣就不會送出 `context_management`。

## Aider

Aider 透過 LiteLLM 呼叫 `/v1/chat/completions`；模型名稱前面的 `openai/` 就是指定這一點：

```bash
export OPENAI_API_BASE=https://192.168.1.20:7860/v1
export OPENAI_API_KEY=fyk_…
export SSL_CERT_FILE=/path/to/forgeyard-ca.pem
aider --model openai/qwen3-4b
```

Aider 不知道你的模型有多長的上下文，請寫在 `.aider.model.metadata.json`（放在家目錄或儲存庫的根目錄）：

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

Aider 用自己的文字格式編輯檔案，不靠工具呼叫，所以任何對話模型都能用。**檢查：**`aider --model openai/qwen3-4b --message "Say hi"` 會印出回答。

## 資料來源與測試範圍

這些設定來自以下頁面，於 2026-12-07 讀取：

- Open WebUI: [OpenAI-compatible connections](https://docs.openwebui.com/getting-started/quick-start/connect-a-provider/starting-with-openai-compatible),
  [tools](https://docs.openwebui.com/features/extensibility/plugin/tools),
  [environment variables](https://docs.openwebui.com/reference/env-configuration).
- Continue: [OpenAI provider](https://docs.continue.dev/customize/model-providers/top-level/openai),
  [config.yaml reference](https://docs.continue.dev/reference).
- Cline: [OpenAI Compatible](https://docs.cline.bot/provider-config/openai-compatible).
- n8n: [Custom Endpoint Chat Model](https://docs.n8n.io/integrations/builtin/cluster-nodes/sub-nodes/n8n-nodes-langchain.lmchatcustomendpoint/),
  [它的憑證](https://docs.n8n.io/integrations/builtin/credentials/custommodelendpoint/),
  [自訂憑證授權單位](https://docs.n8n.io/hosting/configuration/configuration-examples/custom-certificate-authority/).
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

[檢查連線](#check-the-connection)的兩個檢查，以及 LangChain、LlamaIndex 和 Agents SDK 的程式，都對 Forgeyard 伺服器實際執行過；Claude Code 的設定也實際跑過（Claude Code 2.1.332）。那台伺服器背後回答的是模型的替身，所以這只證明設定能透過 Forgeyard 連到模型，不代表你的模型搭配各工具的效果。Open WebUI、Continue、Cline、Roo Code、n8n、Codex CLI 和 Aider 沒有為這一頁實際執行：它們的設定照各自的文件寫成。
