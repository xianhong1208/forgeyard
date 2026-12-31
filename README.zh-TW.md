# Forgeyard

[![授權：Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue)](LICENSE)
[![CI](https://github.com/xianhong1208/forgeyard/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/xianhong1208/forgeyard/actions/workflows/ci.yml?query=branch%3Adev)
[![最新版本](https://img.shields.io/github/v/release/xianhong1208/forgeyard)](https://github.com/xianhong1208/forgeyard/releases/latest)
[![Docker Hub 下載次數](https://img.shields.io/docker/pulls/tonyhuang1101/forgeyard)](https://hub.docker.com/r/tonyhuang1101/forgeyard)

在你自己的 NVIDIA、AMD 與 CPU 機器上執行 AI 模型，統一走一個 OpenAI 相容的 API。

每台機器上的 agent 回報它的硬體。你從模型目錄部署模型，Forgeyard 把它放到放得下的機器上，任何程式都能用 API
金鑰在 `/v1` 呼叫它。

**[使用指南](docs/guide/zh-TW/README.md)** · **[English](README.md)** · **[發展藍圖](ROADMAP.zh-TW.md)** ·
**[變更紀錄](CHANGELOG.md)**（英文）

專案網站的原始檔在 [`site/`](site/index.html)：一個英文與繁體中文的靜態網頁。

![Serving 頁面：一台 CPU 機器上的四個部署，依種類分組（對話、多模態對話、文字轉語音、圖片），都已就緒，可以在各自的 /v1 路徑呼叫](docs/images/console-serving.png)

## ✨ 主要功能

- **NVIDIA、AMD 與 CPU 機器集中管理。** 每台機器在你允許的顯示卡上執行模型；AMD 使用 ROCm 或 Vulkan 版本。沒有網路的機器，
  模型和推論引擎映像檔經由伺服器取得。
- **部署前先估算記憶體。** 看一份副本需要多少記憶體、放得進哪裡，小模型可以共用一張 GPU，閒置的模型可以休眠、把記憶體還回來。
- **一個 OpenAI 相容的 API。** 對話、工具呼叫、embedding 與 rerank、語音、圖片、影片和視覺模型都在 `/v1`，另外支援
  Anthropic 的 Messages API，以及 OpenAI 的 Responses API 和 Batch API。
- **在自己的機器上微調。** 用 chat 資料集在 NVIDIA、AMD 或 CPU 機器上跑 LoRA 與 QLoRA 訓練；adapter 會放進目錄，由基礎模型的部署提供服務。部署優先：工作會為部署停下，之後從 checkpoint 接續。失敗的工作可以從最後一個 checkpoint 重試，checkpoint 預設保留 7 天。也可以設定訓練時段，例如只在晚上訓練。主控台的「微調」頁面可以上傳資料集、建立工作，在訓練時畫出每個工作的訓練曲線（loss、token 準確率、困惑度、學習率、梯度範數）、隨時間變化的 GPU 記憶體與使用率，並顯示每秒 token 數和剩餘時間，也可以比較 2 到 8 個工作：曲線疊在同一張圖上，設定並排對照。
- **金鑰、限制與用量。** API 金鑰與每把金鑰的限制、團隊、用量與費用圖表、GPU 時數、請求紀錄和 Prometheus 指標。
- **本機優先，必要時才用雲端。** 只有本機副本忙碌或停擺時，而且只限雲端設定允許的金鑰，請求才會在雲端預算內改送到 OpenAI、
  Anthropic、Gemini、Azure 或 OpenRouter。
- **預設就安全。** 伺服器自己的 CA 提供 HTTPS、機密加密儲存、雙重驗證、單一登入（OpenID Connect），以及只執行允許的映像檔的機器。
- **內建維運功能。** 自動副本數、容錯移轉、送到 Discord、Slack、Microsoft Teams、電子郵件等管道的警示，以及每天的加密備份。

每一項功能和加入它的版本：[功能](docs/features.zh-TW.md)。每個版本改了什麼：[CHANGELOG.md](CHANGELOG.md)（英文）。

## 🚀 安裝

### 一台主機，用 Docker

在同一台 Linux 主機上啟動伺服器和它的 agent，自動加入（CPU、NVIDIA 或 AMD）：

```bash
mkdir forgeyard && cd forgeyard
curl -fsSLO https://raw.githubusercontent.com/xianhong1208/forgeyard/v1.8.1/compose/compose.yaml
curl -fsSLO https://raw.githubusercontent.com/xianhong1208/forgeyard/v1.8.1/compose/install.sh
sudo sh install.sh
```

它會印出主控台位址和設定權杖：見[在一台主機上用 Docker](docs/guide/zh-TW/quick-start.md#on-one-host-with-docker)。伺服器和機器分開的話，請看下面。

### 伺服器

伺服器不需要 GPU。用 Docker（linux/amd64 與 linux/arm64，什麼都不用建置）：

```bash
sudo docker run -d --name forgeyard --restart always --hostname forgeyard \
  -p 7860:7860 \
  -v forgeyard-data:/data \
  -e PUBLIC_URL=https://192.168.1.20:7860 \
  docker.io/tonyhuang1101/forgeyard:1.7.2
sudo docker logs forgeyard
```

把 `192.168.1.20` 換成你伺服器的位址。紀錄裡會有 `https://192.168.1.20:7860/setup` 用的一次性設定權杖。伺服器用自己的憑證授權單位提供
HTTPS，所有資料都放在 `forgeyard-data` volume。要從原始碼執行，見快速入門的[安裝伺服器](docs/guide/zh-TW/quick-start.md#1-install-the-server)。

### Agent：每台要跑模型的機器

**Machines → Add a machine** 會產生指令。單行安裝會先用指紋核對伺服器的 CA，再把與伺服器同版本的 agent 裝成 systemd 服務：

```bash
curl -fsSk https://192.168.1.20:7860/api/tls/ca.pem -o forgeyard-ca.pem && \
  sed '/-----/d' forgeyard-ca.pem | base64 -d > forgeyard-ca.der && \
  echo "3f9a…  forgeyard-ca.der" | sha256sum -c && \
  curl -fsS --cacert forgeyard-ca.pem https://192.168.1.20:7860/install.sh | \
  sudo sh -s -- --join fyj_… --ca-fingerprint sha256:3f9a…
```

也可以用 **Docker** 分頁產生的 agent 映像檔指令（[用 Docker 執行 agent](docs/guide/zh-TW/how-to.md#用-docker-執行-agent)）。

加入權杖只能用一次，而且 15 分鐘內有效。AMD、純 CPU 與 Windows 機器：
[加入 AMD 機器](docs/guide/zh-TW/how-to.md#加入-amd-機器)、
[加入純 CPU 機器](docs/guide/zh-TW/how-to.md#加入純-cpu-機器)、
[加入 Windows 機器（WSL2）](docs/guide/zh-TW/how-to.md#加入-windows-機器wsl2)（還沒有在實機上驗證過）。

## 快速開始

1. 開啟 `https://192.168.1.20:7860/setup`，輸入設定權杖，建立擁有者。接著開啟 **Trust this server**，在你的裝置上安裝 CA。
2. **Machines → Add a machine**，在機器上執行那行指令。幾秒內它就會出現。
3. **Models → Add a model**，挑一個推薦的模型（只有 CPU 的話：*Qwen3 1.7B (GGUF, for the CPU)*），再用 **Deploy it** 部署，名稱取為 `qwen`。
4. **API keys → New key**。在要呼叫模型的電腦上取得 CA 檔案和 SDK：

   ```bash
   export FORGEYARD_API_KEY=fyk_…
   curl -fsSk https://192.168.1.20:7860/api/tls/ca.pem -o forgeyard-ca.pem
   pip install openai
   ```

5. 用官方 OpenAI SDK 呼叫它：

   ```python
   import os
   import ssl

   from openai import DefaultHttpxClient, OpenAI

   ca = ssl.create_default_context(cafile="forgeyard-ca.pem")
   client = OpenAI(base_url="https://192.168.1.20:7860/v1", api_key=os.environ["FORGEYARD_API_KEY"],
                   http_client=DefaultHttpxClient(verify=ca))
   reply = client.chat.completions.create(
       model="qwen",
       messages=[{"role": "user", "content": "Say hello in five words. /no_think"}],
       max_tokens=100,
   )
   print(reply.choices[0].message.content)
   ```

使用指南的[快速入門](docs/guide/zh-TW/quick-start.md)會一步一步說明，附上每個指令印出的內容，以及怎麼核對 CA 的指紋。

## 部署方式

| 方式 | 做法 |
|---|---|
| **Docker** | 伺服器與 agent 都在 Docker Hub 上，名稱是 `tonyhuang1101/forgeyard` 與 `tonyhuang1101/forgeyard-agent`，每個版本一個 tag：[用 Docker 執行伺服器](docs/guide/zh-TW/how-to.md#用-docker-執行伺服器)、[用 Docker 執行 agent](docs/guide/zh-TW/how-to.md#用-docker-執行-agent) |
| **systemd** | 單行安裝會把 agent 裝成 `forgeyard-agent` 服務。從原始碼安裝的伺服器也能當成服務執行：[把伺服器當成服務執行](docs/guide/zh-TW/how-to.md#把伺服器當成服務執行) |
| **放在反向代理後面** | 由 nginx 或 Caddy 處理 HTTPS，伺服器以 `TLS=off` 在 `127.0.0.1` 上執行：[使用自己的憑證或反向代理](docs/guide/zh-TW/how-to.md#使用自己的憑證或反向代理) |

升級、備份和搬移模型快取：見[操作指南](docs/guide/zh-TW/how-to.md#升級伺服器和-agent)。

## 📚 文件

**[使用指南](docs/guide/zh-TW/README.md)**（[English](docs/guide/README.md)）也由 Forgeyard 自己在 `/guide` 提供：

| 頁面 | 內容 |
|---|---|
| [快速入門](docs/guide/zh-TW/quick-start.md) | 從零開始完成第一次 `/v1` 呼叫：一台有 Docker 的主機，或伺服器加上另外的機器 |
| [概念](docs/guide/zh-TW/concepts.md) | 機器與 agent、GPU 存取、模型、推論引擎與估算、部署與閘道、金鑰、角色 |
| [操作指南](docs/guide/zh-TW/how-to.md) | AMD 與純 CPU 機器、用 Docker 跑伺服器與 agent、共用 GPU、自己的憑證、升級、備份 |
| [雲端供應商](docs/guide/zh-TW/cloud-providers.md) | 把 OpenAI、Anthropic、Gemini、Azure、OpenRouter 或你自己的伺服器放到 `/v1` 後面；請求何時溢出；哪些金鑰可以使用雲端 |
| [疑難排解](docs/guide/zh-TW/troubleshooting.md) | 在真實機器上遇過的問題與解法 |
| [參考資料](docs/guide/zh-TW/reference.md) | 伺服器與 agent 的所有設定、指令、檔案與連接埠 |

另外：

- [設計說明](docs/design.zh-TW.md)：各部分的運作細節。
- [HTTPS 與信任](docs/https-and-trust.md)（英文）：憑證授權單位、agent 的指紋、加密儲存的機密，以及
  [從 1.0 升級：用一般 HTTP 加入的 agent](docs/https-and-trust.md#upgrading-from-10-agents-that-joined-over-plain-http)。
- [開發](docs/development.zh-TW.md)：建置、測試，以及程式碼結構。
- [驗證過的硬體](docs/verified-hardware.zh-TW.md)：每個版本在哪些機器上驗收，以及結果。

## 已驗證的硬體

每個版本在打上 tag 之前都會在真實的機器上檢查，不只是跑 CI：NVIDIA A100、AMD Strix Halo（ROCm 和 Vulkan）、AMD Instinct
MI210，以及沒有 GPU 的 x86-64。[驗證過的硬體](docs/verified-hardware.zh-TW.md)列出每種機器上跑過什麼，以及每個版本的通過數。

## 🤝 參與貢獻

歡迎回報問題、提出想法或送 pull request：請看 [CONTRIBUTING.md](CONTRIBUTING.md)（英文），建置與測試則看
[docs/development.zh-TW.md](docs/development.zh-TW.md)。安全漏洞請依 [SECURITY.md](SECURITY.md)（英文）私下回報；那份文件也說明了
Forgeyard 對網路環境和使用者的假設，以及怎麼驗證映像檔的簽章、讀取 SBOM。

## 📄 授權

[Apache License 2.0](LICENSE)。
