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

![Serving 頁面：一台 CPU 機器上的四個部署，依種類分組（對話、多模態對話、文字轉語音、圖片），都已就緒，可以在各自的 /v1 路徑呼叫](docs/images/console-serving.png)

## ✨ 主要功能

- **一個主控台管理 NVIDIA、AMD 與 CPU 機器。** 每台機器在你允許的顯示卡上執行模型副本；AMD
  顯示卡使用 ROCm 或 Vulkan 版本。每台機器的頁面會畫出每張卡的記憶體分別被哪些部署佔用，並列出快取裡的模型和推論引擎的映像檔以及它們的大小，可刪除那台機器上沒有部署在用的項目。**Download to…** 可以在部署之前，先把模型和推論引擎下載到選定的機器，並顯示進度。連不到 Hugging Face、GitHub 或映像檔 registry 的機器會經由伺服器取得檔案和有釘選的推論引擎映像檔，伺服器只轉送、不存檔，另一台機器的快取裡有模型檔時就從那台取得；管理員也可以把映像檔上傳到機器，或從另一台機器複製映像檔。比伺服器舊的 agent 會被標示出來，機器頁面上會顯示更新它的確切指令。
- **部署前先估算記憶體。** Forgeyard 不用下載模型就能讀到它的資訊，顯示一份副本需要多少記憶體、放得進哪些機器，小模型還能共用一張 GPU。偶爾才用的模型可以在閒置時休眠，把記憶體還回來（1.5.0）：下一個請求就會喚醒它並等它就緒。
- **每個模型、每個推論引擎都有自己的頁面。** 目錄模型的頁面列出哪些機器已經快取它、一份副本現在放得進哪裡、它的部署、推論引擎和檔案；推論引擎的頁面列出它的變體，以及哪些機器已經有它的映像檔或程式。管理員可以檢查內建推論引擎在上游有沒有更新的穩定版本（1.5.2）：每個新版本會列出哪些變體有它的映像檔、它的版本說明，以及說明裡提到的、這個推論引擎會傳入的參數。**試用這個版本** 會建立一個以 digest 釘選在那個版本的自訂複本（專案有提供簽章時會先驗證，例如 llama.cpp），它的映像檔和內建的一樣可以經由伺服器傳送、離線執行；內建推論引擎本身不會改變。部署可以在它的編輯頁面換到複本、也能換回來，名稱、金鑰和路由都不變；推論引擎頁面上的 **下載到…** 可以先只把它的映像檔或程式下載到選定的機器。**試跑** 會用某個版本暫時部署一個模型幾分鐘（和金鑰、用量完全隔離），檢查它能不能啟動、實際的記憶體用量和估算的差距，以及它的回應和延遲跟內建推論引擎比起來如何，結束後就移除；結果會保留在推論引擎的頁面上。
- **OpenAI 相容的閘道。** 每個部署都在 `/v1` 提供服務，有 API 金鑰、每個金鑰的限制、依金鑰、模型和人統計的用量與費用（可按日、週、月畫成折線圖），副本之間會自動容錯移轉。`/metrics` 提供 Prometheus 指標。一直離線的機器，它的副本會重新放到放得下的機器上。模型每次啟動都會計時，並分出各部分（模型檔案、映像檔、推論引擎）；啟動中的副本每秒檢查一次，一就緒就開始服務。開啟自動副本數（1.5.0）時，閘道看到部署忙碌就在放得下的地方加一個副本，閒下來幾分鐘後先排空再移除一個。
- **工具呼叫與推理（1.6.7）。** 帶 `tools` 的聊天請求，推薦清單裡的聊天模型在 vLLM 和 llama.cpp 上都會回 `tool_calls`：vLLM 依模型 `config.json` 判斷的系列（Qwen3、Qwen3-VL、gpt-oss、Gemma 4、Llama 3.x）加上對應的工具呼叫解析器，Qwen3 和 Gemma 4 的思考內容放在 `reasoning`，和答案分開。不能呼叫工具的模型會得到清楚的 400 `tools_not_supported`（[做法](docs/guide/zh-TW/how-to.md#use-tool-calling-and-reasoning)）。
- **Anthropic 的 Messages API（1.6.7）。** `POST /v1/messages` 和 `/v1/messages/count_tokens` 可以呼叫 vLLM 和 llama.cpp 上同一批聊天模型，由引擎自己回答，也可以送到 Anthropic 供應商自己的 Messages API（保留提示快取和 thinking，快取 token 照價計費）；金鑰可以用 `x-api-key` 送，錯誤採用 Anthropic 的格式（[做法](docs/guide/zh-TW/how-to.md#use-the-anthropic-messages-api)）。
- **OpenAI 的 Responses API（1.6.7）。** `POST /v1/responses` 可以呼叫 vLLM 和 llama.cpp 上同一批聊天模型，由引擎自己回答，也可以送到 OpenAI 和 Azure OpenAI 供應商自己的 Responses API（快取和推理 token 都會計價）。Forgeyard 不儲存任何東西，也要求供應商不要儲存（`store: false`）：用戶端每次都送出完整對話，帶 `previous_response_id` 會得到清楚的 400（[做法](docs/guide/zh-TW/how-to.md#use-the-responses-api)）。
- **連接工具（1.6.7）。** Open WebUI、Continue、Cline 與 Roo Code、n8n、LangChain、LlamaIndex 與 OpenAI Agents SDK、Codex CLI、Claude Code 和 Aider 的設定：一頁說明，加上 **API 金鑰** 頁面上的面板，會填好伺服器位址和模型，附上 CA 檔，並在模型的上下文對工具來說太短時提出警告（[說明](docs/guide/zh-TW/connect-a-tool.md)）。推薦清單有給寫程式的代理工具用的 Qwen3-Coder 30B-A3B，可用 vLLM（bf16 或 FP8，帶 Qwen 自己的工具呼叫解析器）或 llama.cpp（4 位元 GGUF）執行。
- **單機安裝（1.6.7）。** 在一台有 Docker 的 Linux 主機上，於 `compose/compose.yaml` 旁執行 `sudo sh install.sh`，就會啟動伺服器和這台機器的 agent：agent 用自動產生的 `.env` 裡的一次性權杖加入，HTTPS 使用伺服器自己的 CA，最後印出設定連結（[快速入門](docs/guide/zh-TW/quick-start.md#on-one-host-with-docker)）。
- **用空出來的位置跑批次（1.6.6）。** 支援 OpenAI 的 Batch API（`/v1/files`、`/v1/batches`），官方 SDK 可以直接使用：批次的每一行只在本機部署上執行，只用即時請求空出來的位置，即時請求在等的時候會自動退讓。管理員可以讓批次只在夜間開始執行（執行時段可以指定時區），也可以限制每個部署的批次數量。**批次**頁面會顯示每個批次的進度、速度和預計完成時間，批次在等執行時段時也會顯示時段何時開始；只有建立批次的金鑰的擁有者可以下載結果（[做法](docs/guide/zh-TW/how-to.md#send-a-batch)）。
- **本機優先，必要時才用雲端。** 只有本機副本忙碌或停擺時，而且只限允許的金鑰，請求才會在每月預算內溢出到
  OpenAI、Anthropic、Gemini、Azure 或 OpenRouter。
- **只在需要時使用 GPU（1.5.0）。** 沒人呼叫的部署可以休眠，把記憶體還回來；下一個請求會喚醒它並等待回應（金鑰允許時，等待期間改由雲端服務），無法喚醒的模型會立刻說明原因。
- **不只是對話。** 對話中的圖片、音訊與影片、embedding 與 rerank、`/v1/classify` 的文字分類（1.4.4）、語音轉文字、文字轉語音、圖片生成、`/v1/images/edits` 的圖片編輯（1.5.5：FLUX.2 [klein]、Qwen-Image-Edit；輸入圖片由閘道檢查與下載），以及以非同步工作產生的影片（1.5.5：也能以 Wan2.2-TI2V-5B 從一張起始圖片 `input_reference` 產生）。
- **視覺模型（1.4）。** 物件偵測（1.4.4 起也有找你說的東西的偵測模型）、影像分割、深度估計與（1.4.4）圖片分類在 `/v1/vision/…`，像其他模型一樣部署。
- **LoRA adapter（1.7.2）。** 把 Hugging Face 上的 PEFT LoRA adapter 加入目錄，對應到它訓練時用的模型（依它的 `adapter_config.json` 檢查），用 vLLM 部署那個模型時勾選它。每個 adapter 在同一批副本上用自己的模型名稱回答，金鑰的模型限制與用量也各自分開；估算會加上 vLLM 為 adapter 保留的空間。
- **用文字搜尋圖片、不用訓練就能分類（1.5.4）。** Forgeyard 自己的 transformers 推論引擎在任何 CPU 上都能執行：在 `/v1/embeddings` 用 CLIP、SigLIP 2 或 DINOv2 產生圖片嵌入（圖片和文字一起送，文字能找到圖片；圖片絕不送往雲端供應商），文字分類則有固定標籤的模型，也有從每個請求指定的標籤中挑選的零樣本模型，中文也行。試用區會顯示相似度表格，標籤以標籤塊呈現；每個模型的頁面都會列出它能讀的語言。
- **開箱即用的 HTTPS。** 伺服器自己建立憑證授權單位（CA），agent 加入時釘選它的指紋，儲存的機密都經過加密。管理員可以從主控台把金鑰和 CA 下載成一個用通關密語加密的備份檔（1.4.2）。1.4.5 起，閘道也以 TLS 連每個副本，憑證由這個 CA 替那台機器簽發（金鑰絕不離開那台機器）。
- **雙重驗證（1.6.0）。** 每個人都可以在「我的帳號」加入驗證器 App（Google Authenticator、Microsoft Authenticator、1Password、Aegis 等），之後登入時還要輸入它顯示的 6 位數驗證碼；手機遺失時可以用 10 組只能用一次的備用碼。管理員可以要求管理員或所有人都必須開啟，並給一段寬限期，過了之後就只能先加入驗證器；API 金鑰照常運作。管理員看得到誰開啟了，設定健康檢查會列出還沒開啟的管理員，對方的手機和備用碼都不見時，管理員也可以替他重設；擁有者則可以在伺服器主機上用 `forgeyard users reset-mfa`（忘記密碼時用 `forgeyard users password-link`）找回登入的路。
- **單一登入（1.6.0）。** 除了密碼之外，大家也可以透過你的 OpenID Connect 身分提供者（Keycloak、Authentik、Microsoft Entra ID、Google）登入。帳號是依身分提供者的簽發者和主體找到的，絕不依電子郵件；新的人會等管理員核准，或來自允許網域時直接拿到帳號；現有的帳號由本人連結；可以用一個宣告決定角色。雙重驗證由身分提供者負責。API 金鑰會一直有效，直到管理員停用該帳號。
- **團隊（1.6.1）。** 團隊共用 API 金鑰、部署和每月的雲端預算。團隊金鑰屬於團隊：它的請求算在團隊上，建立它的人離開後仍然可以使用。團隊的管理者不必是操作員，也可以加入成員、建立團隊的金鑰、查看團隊的用量，並停止、啟動和變更團隊的部署。沒有團隊時，金鑰和部署都和以前一樣運作（[做法](docs/guide/zh-TW/how-to.md#share-models-with-a-team)）。
- **機器屬於團隊（1.7.1）。** 管理員把機器分給團隊。操作員改成團隊角色：團隊的操作員看得到團隊的機器和共用機器（不屬於任何團隊的機器），可以部署、停止、啟動、變更和刪除團隊的部署；團隊有機器之後，它的部署只會放在自己的機器上。只有管理員看得到機器的位址；不是操作員的人看不到任何機器。
- **每個副本自己的 GPU 記憶體（1.7.2）。** agent 在每次心跳時讀取副本自己的行程在 GPU 上占用的量（NVIDIA，透過 NVML），部署頁面顯示目前的量與峰值，並和估算對照。在和其他工作共用的卡上，該看的是這個數字；整張卡的已用記憶體會跟著其他工作變動。早於 1.7.2 的 agent 或無法回報的卡會顯示「沒量到」和原因（[參考](docs/guide/zh-TW/reference.md#change-a-deployment-through-the-api)）。
- **機器只執行它允許的映像檔（1.7.1）。** 機器可以在自己的 agent 設定裡列出它執行的映像檔（`allowed_images`：`docker.io/vllm/*`、`sha256:…`）；伺服器改不了這份清單，agent 會拒絕其他映像檔、行程 workload，以及 digest 不在清單上的上傳映像檔。機器頁面會顯示這些限制，部署也會避開會拒絕它的機器（[做法](docs/guide/how-to.md#limit-what-a-machine-runs)）。
- **GPU 時數（1.6.1）。** 每個部署、團隊、機器和 GPU 型號占用了多少 GPU 時間，從推論引擎啟動起算，到釋出顯示卡為止（下載和休眠期間不計算），旁邊附上忙碌比例。共用的顯示卡依保留量占該卡的比例計算。可以在 **用量** → **GPU 時數**、部署的頁面和 `/metrics` 查看（[做法](docs/guide/zh-TW/how-to.md#see-who-holds-the-gpus)）。
- **請求紀錄（1.6.3）。** 每個閘道請求一列，保留 7 天：哪把金鑰、哪個團隊和哪個人、哪個模型、由哪台機器和副本或哪個供應商回答、哪一層以及為什麼溢出、狀態碼和 Forgeyard 自己的錯誤代碼、token 數和時間。`/v1` 的每個回應都帶有能找到那一列的 `X-Request-Id`。只記錄中繼資料：絕不記錄提示、輸出、標頭或錯誤的文字，用戶端的位址也只有在管理員開啟時才記錄。誰看得到哪些列和用量相同，請求也絕不會等它。**用量 → 請求紀錄** 可以用 ID 找出某一個請求，依金鑰、模型、部署、機器或錯誤篩選，並把紀錄下載成 CSV 或 JSON Lines（[會記錄什麼](docs/guide/zh-TW/concepts.md#the-request-log)、[找出某一個請求](docs/guide/zh-TW/how-to.md#find-a-request)）。
- **通知（1.6.4）。** 管理員在帳號選單的 **通知** 新增通知管道：Discord、Slack、Microsoft Teams、Telegram、LINE、透過 SMTP 的電子郵件、有簽章的 Webhook、ntfy 和 PagerDuty，要幾個都可以，每個可以各自選英文或繁體中文。Webhook 網址、權杖和密碼都加密儲存，之後不再顯示，也不會寫進紀錄檔或稽核紀錄。**送出測試訊息** 可以立刻確認通知管道能不能用；送失敗的訊息會在 24 小時內逐步拉長間隔重試，每個通知管道都維持在該服務的頻率限制以下，**送出紀錄** 保留 30 天內送出的訊息（[各管道怎麼設定](docs/guide/zh-TW/notifications.md)）。警示會自動觸發與解除：機器離線、GPU 失效、過熱或硬體錯誤（ECC、Xid，1.6.9）、部署一直失敗或等不到空間、模型快取快滿、預算用到 80% 和 100%、錯誤率，以及設定健康檢查的錯誤。錯誤每天重送一次，30 秒內的訊息會合併成一則，每則警示都可以靜音，每個通知管道也可以設定勿擾時段（**事件** 分頁；[事件種類與預設值](docs/guide/zh-TW/notifications.md#alerts)）。心跳偵測會定期呼叫外部監控服務（healthchecks.io、Uptime Kuma），伺服器本身停擺時也能通知你（[設定方式](docs/guide/zh-TW/notifications.md#when-the-server-itself-is-down)）；Forgeyard 更新後，開著的主控台會提示你重新載入。伺服器資料的複本（從備份還原的伺服器、測試用的伺服器）用 `FORGEYARD_NOTIFY=off` 啟動，就不會送任何東西到真正的通知管道或監控服務（[伺服器的複本](docs/guide/zh-TW/notifications.md#copies-of-a-server)）。
- **備份與升級檢查（1.7.0）。** 管理員在 **備份** 頁面設定備份密語後，伺服器每天 03:00 產生一個加密的封存檔，保留 7 個：伺服器執行中取得的資料庫一致副本、機密金鑰、CA 和批次檔案。`forgeyard restore` 會拒絕較新版本的封存檔、被改過的檔案，以及還在使用中的資料資料夾；還原後第一次啟動會登出所有人，並請管理員檢查金鑰和機器，`--copy` 則讓複本不送出任何通知。`tls/` 資料夾不見時，伺服器會停止，而不是產生新的 CA。`forgeyard check-upgrade` 在升級前列出下一版啟動時會改變什麼（每個遷移的影響、需要更新的 agent）（[作法](docs/guide/zh-TW/how-to.md#back-up-and-restore)）。
- **沒有網路的機器。** 用檔案帶過去的推論引擎映像檔，就能照原樣執行內建的 recipe；agent 執行前會先核對載入的映像檔是不是釘選的那一個。放置副本時，會優先選已經有模型和推論引擎的機器，避開連不到 Hugging Face、GitHub 或映像檔 registry 的機器，並把卡在這種下載上的副本移到連得到的機器。
- **伺服器和 GPU 在不同網路（1.7.0）。** 放在雲端或 Cloudflare 後面的伺服器，不用 VPN 也能用 NAT 後面的 GPU 機器：伺服器連不到副本時，閘道會改用機器的 agent 主動連過來的連線送出請求，副本的金鑰仍由機器上的 key guard 檢查。伺服器放在有自己憑證的 proxy 後面時，join 指令會自動拿掉 CA 指紋，agent 就能經由 proxy 加入。
- **指定部署使用的 GPU（1.7.0）。** 部署時指定一台機器後，可以選 **自動** 或這台機器上允許使用的某幾張卡，以 UUID 記錄；副本只會用這些卡，放不下時會等待並說明原因（[操作說明](docs/guide/zh-TW/how-to.md#run-a-deployment-on-chosen-gpus)）。

## 1.7 的新功能

1.7.0 讓伺服器能用它連不到的機器。伺服器連不到副本時（伺服器放在雲端或 Cloudflare 後面、GPU 機器在 NAT 後面），閘道會改用機器的 agent 主動連過來的連線送出請求，不需要 VPN（[作法](docs/guide/zh-TW/how-to.md#run-the-server-and-the-gpus-on-different-networks)）。管理員在 **備份** 頁面設定密語後，伺服器每天**備份自己的資料**，`forgeyard restore` 可以還原，`forgeyard check-upgrade` 會說明升級會改變什麼（[作法](docs/guide/zh-TW/how-to.md#back-up-and-restore)）。副本容器不再共用容器引擎的預設網路，部署也可以指定只用某幾張 GPU。啟動時會執行四個資料庫遷移；`data/tls/` 要和資料庫放在一起，並在伺服器之後更新 agent（[版本說明](CHANGELOG.md#170--2026-12-21)（英文））。

## 1.6 的新功能

1.6.0 加入**雙重驗證**和**單一登入**。每個人都可以在 **我的帳號** 加入驗證器 App，之後登入時還要輸入它顯示的 6 位數驗證碼；手機遺失時可以用 10 組備用碼登入。管理員可以要求管理員或所有人都必須開啟，並給一段寬限期；API 金鑰不受影響（[作法](docs/guide/zh-TW/how-to.md#turn-on-two-factor-sign-in)）。除了密碼之外，大家也可以透過一個 OpenID Connect 身分提供者（Keycloak、Authentik、Entra ID、Google）登入：新的人預設要等管理員核准，現有的帳號由本人連結，也可以用一個宣告決定角色（[作法](docs/guide/zh-TW/how-to.md#sign-in-with-single-sign-on-oidc)）。啟動時會執行兩個資料庫遷移；從原始碼執行的伺服器需要 `uv sync --extra server`，agent 不必更新（[版本說明](CHANGELOG.md#160--2026-11-26)（英文））。

1.6.1 加入**團隊**和 **GPU 時數**，兩者都屬於社群版。團隊共用 API 金鑰、部署和每月的雲端預算；團隊的管理者不必是操作員，也能管理團隊的部署，團隊金鑰在建立它的人離開後仍然有效（[作法](docs/guide/zh-TW/how-to.md#share-models-with-a-team)）。**用量** → **GPU 時數** 會顯示每個部署、團隊、機器和 GPU 型號占用了多少 GPU 時間，從第一次啟動 1.6.1 開始計算（[作法](docs/guide/zh-TW/how-to.md#see-who-holds-the-gpus)）。啟動時會執行兩個資料庫遷移；沒有建立團隊就什麼都不會變，agent 也不必更新（[版本說明](CHANGELOG.md#161--2026-11-27)（英文））。

1.6.2 讓主控台更整齊：目錄只列出進行中或過去一天內失敗的下載，模型的頁面會列出每台機器最近一次的下載，推論引擎卡片上的文字改成換行、不再被截斷，寬度不到 1120 px 時頂端列的連結會收進選單按鈕。這一版也變更了內部的擴充介面（為 1.6.1 建置的擴充必須重新建置）。沒有資料庫遷移，agent 也不必更新（[版本說明](CHANGELOG.md#162--2026-11-29)（英文））。

1.6.3 在社群版加入**請求紀錄**：每個閘道請求記一列中繼資料（誰送的、哪個模型、由哪裡回答、狀態碼、token 數和時間；絕不記錄提示或輸出），保留 7 天。`/v1` 的每個回應都帶有 `X-Request-Id`，**請求紀錄** 頁面可以找出那個請求、篩選各列，並下載成 CSV 或 JSON Lines（[作法](docs/guide/zh-TW/how-to.md#find-a-request)）。啟動時會執行一個資料庫遷移；管理員可以關閉這份紀錄，agent 也不必更新（[版本說明](CHANGELOG.md#163--2026-11-30)（英文））。

1.6.4 在社群版加入**通知**。管理員在 **通知** 頁面新增通知管道：Discord、Slack、Microsoft Teams、Telegram、LINE、電子郵件、有簽章的 Webhook、ntfy 和 PagerDuty。機器離線、GPU、一直失敗的部署、預算、錯誤率和設定健康檢查錯誤的警示，會在發生和解除時各送一則訊息；30 秒內的訊息會合併成一則，每則警示可以靜音，每個通知管道也可以設定勿擾時段（[作法](docs/guide/zh-TW/notifications.md)）。心跳偵測會定期呼叫外部監控服務，伺服器本身停擺時也能通知你。管理員新增通知管道之前什麼都不會送出；用伺服器資料的複本啟動時，請加上 `FORGEYARD_NOTIFY=off`。啟動時會執行一個資料庫遷移，agent 也不必更新（[版本說明](CHANGELOG.md#164--2026-12-01)（英文））。

1.6.5 是**安全性修正版本**。閘道要把副本的請求送到哪裡，現在由伺服器決定；同一時間送出的請求也受登入限制；擁有者的密碼連結只有擁有者本人能取得；位址換到別的伺服器時，原本存的密鑰不會跟過去；資料夾只有伺服器的帳號能讀；主控台的網域不再執行第三方的 script。每次 migration 前會先複製 SQLite 資料庫。這個版本沒有 migration，agent 也不需要更新；agent 公開副本的位址和它連線時的位址不同時，請設定 `REPLICA_NETWORKS`（[版本說明](CHANGELOG.md#165--2026-12-02)）。1.4 長期支援版本的 1.4.6 也有同樣的修正。

1.6.6 在社群版加入**批次**：OpenAI 的 Batch API（`/v1/files`、`/v1/batches`）把一個檔案裡的請求放到本機部署上執行，只用即時請求沒用到的位置，也可以限定只在設定的時段執行；**批次** 頁面顯示每個批次的進度（[作法](docs/guide/zh-TW/how-to.md#send-a-batch)）。容器裡的 ROCm 推論引擎現在看得到它的 AMD 顯示卡。啟動時會跑一個 migration；有 AMD 顯示卡的機器要更新 agent（[版本說明](CHANGELOG.md#166--2026-12-03)）。

1.6.7 讓 gateway 可以直接給 agent 和寫程式的工具使用。Qwen3、Gemma 4、gpt-oss 和 Llama 3.x 的 vLLM 部署可以呼叫工具，升級後才加入目錄、會思考的 Qwen3 和 Gemma 4 模型，會把思考過程和答案分開回傳。gateway 支援 Anthropic 的 Messages API（`/v1/messages`，轉給本機副本和 Anthropic 供應商）和 OpenAI 的 Responses API（`/v1/responses`，轉給本機副本和 OpenAI、Azure OpenAI 供應商）。推薦清單加入 Qwen3-Coder 30B-A3B；**API 金鑰** 頁面列出常用工具的設定（[說明](docs/guide/zh-TW/connect-a-tool.md)）；一個腳本就能在一台主機上裝好伺服器和 agent（[快速開始](docs/guide/zh-TW/quick-start.md#on-one-host-with-docker)）。不會跑 migration，agent 也不用更新；vLLM 部署在下次啟動時套用新的參數（[版本說明](CHANGELOG.md#167--2026-12-09)）。

1.6.8 讓主控台更精簡，也加入企業版目錄同步需要的功能。**使用者** 頁面分成「使用者」和「登入方式」兩個分頁；**用量**、請求紀錄和 **批次** 合併成用量頁面的分頁，原本的網址都保留；模型目錄的「下載到…」和「移除」移到 ⋯ 選單裡。擴充介面新增身分相關的 hook，單一登入改用 id 指定身分提供者。只有一個身分提供者又沒有擴充功能時，登入方式和以前一樣。不會跑 migration，agent 也不用更新（[版本說明](CHANGELOG.md#168--2026-12-11)）。

1.6.9 新增 GPU 硬體故障的警示：agent 會回報每張卡無法修正的 ECC 錯誤、記憶體列重映射和 NVIDIA Xid 事件，**GPU 記憶體錯誤** 和 **GPU 驅動程式錯誤（Xid）** 兩種警示會依這些資料發出。內建的 `vllm` 和 `vllm-pooling` 推論引擎改用 vLLM 0.35.0，AMD 顯示卡上的對話可以帶語音；用兩張以上 GPU 的 vLLM 部署也能正常啟動。不會跑 migration；要有警示和多 GPU 的修正，請把 agent 更新到 1.6.9（[版本說明](CHANGELOG.md#169--2026-12-14)）。

1.6.10 會指出伺服器連不到的副本：伺服器每 15 秒連一次每個就緒副本的連接埠，連續失敗兩次後，設定健康檢查、部署頁面和閘道的 502 都會寫出位址。新的操作說明介紹伺服器和 GPU 在不同網路時，怎麼用 VPN 連起來。不需要資料庫遷移，agent 也不用更新（[版本說明](CHANGELOG.md#1610--2026-12-15)）。

## 1.5 的新功能

1.5.0 只在需要時使用 GPU。部署可以**閒置時休眠**，把記憶體還回來；下一個請求會喚醒它，不論同時來了多少個請求都只喚醒一次，
並等它好（金鑰允許使用雲端時，等待期間改由雲端服務）。**自動調整副本數**會跟著閘道看到的負載增減，要移除的副本會先排空。
每次啟動都會計時，vLLM 也會在啟動之間保留編譯快取，所以重新啟動或喚醒大約只要一半的時間。休眠與自動調整副本數要你開啟才會生效；
伺服器升級後請更新 agent。所有變更見 [CHANGELOG](CHANGELOG.md)（英文）。

1.5.1 讓整個主控台的每個頁面除了英文也有**繁體中文**：第一次開啟時跟著瀏覽器的語言，之後可以在帳號選單切換（[作法](docs/guide/zh-TW/how-to.md#use-the-console-in-traditional-chinese)）。只需要升級伺服器，agent 不必更新。

1.5.2 帶來**推論引擎更新**。管理員可以檢查內建推論引擎在上游有沒有較新的穩定版本，**試用這個版本** 會建立一個以 digest 釘選的複本，專案有提供簽章時（llama.cpp）會先驗證；內建推論引擎本身維持原樣。**試跑** 會用複本暫時執行一個模型幾分鐘，和金鑰、用量隔離，並把它的啟動、記憶體和回應拿來和內建推論引擎比較。之後就能在部署的 **編輯** 頁面把部署換到複本、也能換回來，名稱、金鑰和路由都不變（[作法](docs/guide/zh-TW/how-to.md#try-a-newer-version-of-an-engine)）。伺服器的資料庫會變更，升級前請先備份。從原始碼執行伺服器時改用 `uv sync --extra server` 安裝；agent 不必更新。

1.5.3 **移除應用程式**（1.4 起已淘汰），這是修補版本裡的不相容變更：`POST /api/workloads`、範本和閘道的 `/x/` 都回 410，升級時會移除剩下的應用程式，並把每一個都寫進稽核紀錄。升級前請先執行 `python -m forgeyard check-apps` 看看會移除什麼，把還需要的東西改成模型部署，並做好備份（[版本說明](CHANGELOG.md#153--2026-11-24)（英文）、[怎麼檢查](docs/guide/zh-TW/reference.md#apps-removed)）。模型部署不受影響；agent 不必更新。

1.5.4 加入**圖片嵌入**，以及能在 **CPU 或 GPU** 上執行的**文字分類**。Forgeyard 自己的 transformers 推論引擎在視覺映像檔上執行，在 `/v1/embeddings` 用 CLIP、SigLIP 2 或 DINOv2 為圖片和文字產生嵌入，用文字就能找到圖片；含圖片的請求絕不會送往雲端供應商。`/v1/classify` 讓零樣本模型從每個請求指定的標籤中挑選，中文也行（[作法](docs/guide/zh-TW/how-to.md#classify-text-without-training-zero-shot)）。agent 現在會清點主機上的 GPU，GPU 增加、移除或 agent 看不到時，設定健康檢查都會提醒（[作法](docs/guide/zh-TW/how-to.md#add-or-remove-a-gpu-on-a-machine)）。部署頁面上的「雲端備援」改名為**分流與備援**，因為後面的層級也可以放另一個本機部署。沒有資料庫遷移。想收到 GPU 的提醒，請用機器頁面上的指令更新 agent；1.5.3 的 agent 照常運作。

1.5.5 加入**圖片編輯**和**圖片生成影片**。會編輯圖片的模型（例如推薦清單裡給 vLLM-Omni 和 stable-diffusion.cpp 用的 FLUX.2 [klein] 4B，Apache-2.0）可以在 `/v1/images/edits` 修改你給它的圖片；Wan2.2-TI2V-5B 可以讓影片從你的圖片開始（`/v1/videos` 的 `input_reference`）。閘道會檢查每一張圖片，位址也由閘道自己下載，推論引擎拿不到任何網址。試用區多了 **編輯圖片** 和 **起始圖片**，模型頁面也會說明模型能拿圖片做什麼（[編輯圖片](docs/guide/zh-TW/how-to.md#edit-an-image)、[從圖片產生影片](docs/guide/zh-TW/how-to.md#make-a-video-from-a-picture)）。沒有任何過濾機制會檢查這些圖片：把這樣的部署開放給其他人之前，請先讀模型卡。沒有資料庫遷移。從 agent 映像檔執行的 agent 請用機器頁面上的指令更新：用 1.5.4 的映像檔時，內建 `llama-cpp` 與 `sd-cpp` 配方的 CPU 行程推論引擎一啟動就會結束，結束代碼是 127（[版本說明](CHANGELOG.md#155--2026-11-25)（英文））。

1.5.6 讓機器和模型頁面更清楚。部署頁面和模型頁面會說明機器上現在有沒有推論引擎的映像檔，沒有的話會怎麼取得、有多大。推論引擎用不到機器上的 GPU 時（例如 APU 上的 faster-whisper），改用 CPU 來判斷；每個機器指令也都會說明要在哪裡執行。**加入機器** 多了給執行 Windows 和 WSL2 的 NVIDIA 機器用的指令（[作法](docs/guide/zh-TW/how-to.md#add-a-windows-machine-wsl2)），還沒有在實際的 Windows 硬體上驗證。沒有資料庫遷移，agent 也不必更新（[版本說明](CHANGELOG.md#156--2026-11-26)（英文））。

## 1.4 的新功能

1.4 讓 Forgeyard 更容易看清楚：機器以圖塊呈現，每台機器有自己的頁面和記憶體分布圖；**Serving** 頁面列出正在執行的模型，模型庫分成
Catalog、Engines、Sources；用量與費用有折線圖；視覺模型（物件偵測、影像分割、深度估計）像其他模型一樣部署。**Download to…**
可以在部署前先把模型和推論引擎下載到機器上；連不上網際網路的機器會經由伺服器取得，管理員也能上傳映像檔給它。應用程式（Apps）離開了主控台，它們的
API 已標為淘汰（1.5.3 移除）。1.4.1 讓這種機器可以從另一台機器的快取取得模型檔，管理員也能把推論引擎的映像檔從一台機器複製到另一台，
兩者都仍然經由伺服器。1.4.2 在機器的頁面上列出更新它 agent 的完整指令，列出它的推論引擎映像檔並能刪除舊的，
安排副本時也會計算還有多少空的主機連接埠。1.4.3 讓目錄裡的每個模型和每個推論引擎都有自己的頁面：
它在哪些機器上、每台機器放不放得下、誰在使用它。1.4.4 加入零樣本物件偵測（找出你指定的東西）、
文字分類和影像分類。1.4.5 修正外部審閱找到的問題：閘道以 TLS 連到每個副本、副本會移出一直離線的機器、Prometheus 指標、
記憶體的估算與保留都站得住，請求也不會被執行兩次（伺服器升級後請更新 agent）。所有變更見 [CHANGELOG](CHANGELOG.md)（英文）。

**1.4 是長期支援版本線，支援到 2027-06-30：** 提供安全性修正與嚴重錯誤的修正（[支援中的版本](SECURITY.md#supported-versions)，英文）。

## 🚀 安裝

### 一台主機，用 Docker

在同一台 Linux 主機上啟動伺服器和它的 agent，自動加入（CPU、NVIDIA 或 AMD）：

```bash
mkdir forgeyard && cd forgeyard
curl -fsSLO https://raw.githubusercontent.com/xianhong1208/forgeyard/v1.8.0rc1/compose/compose.yaml
curl -fsSLO https://raw.githubusercontent.com/xianhong1208/forgeyard/v1.8.0rc1/compose/install.sh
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

或從原始碼安裝，需要 [uv](https://docs.astral.sh/uv/)（它會自己取得 Python 3.13），以及建置網頁 UI 用的 Node 22.12 或更新版本：

```bash
git clone https://github.com/xianhong1208/forgeyard.git
cd forgeyard
cd web && npm ci && npm run build && cd ..
uv sync --extra server
HOST=0.0.0.0 PUBLIC_URL=https://192.168.1.20:7860 uv run python main.py
```

把 `192.168.1.20` 換成你伺服器的位址。紀錄裡會有 `https://192.168.1.20:7860/setup` 用的一次性設定權杖。伺服器用自己的憑證授權單位提供
HTTPS，所有資料都放在 `data/`（Docker 則是 `forgeyard-data` volume）。clone 下來的是最新的正式版本；`git checkout dev`
可以取得還沒發布的內容。

### Agent：每台要跑模型的機器

**Machines → Add a machine** 會產生指令。單行安裝會先用指紋核對伺服器的 CA，再把與伺服器同版本的 agent 裝成 systemd 服務：

```bash
curl -fsSk https://192.168.1.20:7860/api/tls/ca.pem -o forgeyard-ca.pem && \
  sed '/-----/d' forgeyard-ca.pem | base64 -d > forgeyard-ca.der && \
  echo "3f9a…  forgeyard-ca.der" | sha256sum -c && \
  curl -fsS --cacert forgeyard-ca.pem https://192.168.1.20:7860/install.sh | \
  sudo sh -s -- --join fyj_… --ca-fingerprint sha256:3f9a…
```

也可以用 **Docker** 分頁產生的 agent 映像檔指令。在 NVIDIA 機器上長得像這樣：

```bash
sudo docker run -d --name forgeyard-agent --restart always --network host \
  --gpus all \
  $(for d in /dev/nvidiactl /dev/nvidia-uvm /dev/nvidia-uvm-tools /dev/nvidia-modeset /dev/nvidia[0-9]*; do [ -e "$d" ] && printf -- '--device %s ' "$d"; done) \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v forgeyard-agent:/var/lib/forgeyard-agent \
  -v /srv/forgeyard-models:/srv/forgeyard-models \
  -e FORGEYARD_SERVER=https://192.168.1.20:7860 \
  -e FORGEYARD_CA_FINGERPRINT=sha256:3f9a… \
  -e FORGEYARD_JOIN_TOKEN=fyj_… \
  -e FORGEYARD_MODEL_CACHE=/srv/forgeyard-models \
  docker.io/tonyhuang1101/forgeyard-agent:1.7.2
```

加入權杖只能用一次，而且 15 分鐘內有效。AMD、純 CPU 與 Windows 機器：
[加入 AMD 機器](docs/guide/zh-TW/how-to.md#加入-amd-機器)、
[加入純 CPU 機器](docs/guide/zh-TW/how-to.md#加入純-cpu-機器)、
[加入 Windows 機器（WSL2）](docs/guide/zh-TW/how-to.md#加入-windows-機器wsl2)（還沒有在實機上驗證過）、
[用 Docker 執行 agent](docs/guide/zh-TW/how-to.md#用-docker-執行-agent)。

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

每個版本都在真實的機器上檢查過，不只是跑 CI；[驗證過的硬體](docs/verified-hardware.zh-TW.md)列出每個版本的驗收執行與通過的項目數。目前為止：

| 硬體 | 軟體 | 測過的內容 |
|---|---|---|
| NVIDIA A100 80GB PCIe（8 卡主機，使用 GPU 允許清單） | driver 580、CUDA 13.0、Docker | 加入伺服器與 GPU 允許清單；服務和任務以行程或容器執行，各自只看到分配到的顯示卡；vLLM 0.35（1.6.8 以前是 0.32；Qwen3-4B 對話、Qwen3 embedding 與 reranker、用 Qwen3-VL-2B 在對話中處理圖片與影片、用 Gemma 4 12B 在對話中處理音訊）、speaches 0.8.3（faster-whisper）、vLLM-Omni（Qwen3-TTS 文字轉語音、Stable Diffusion XL 與 Z-Image-Turbo 生成圖片、Wan2.1 生成影片）、llama.cpp 1.0.0 的 CUDA 版本（用 Qwen3-VL-2B 與 Qwen2.5-Omni-3B GGUF 在對話中處理圖片、音訊與影片，用 Qwen3-TTS 1.7B 與 Chatterbox Turbo GGUF 做文字轉語音）；用官方 OpenAI SDK 呼叫閘道；以容器映像檔執行 agent |
| AMD Ryzen AI MAX+ 395 與 Radeon 8060S（Strix Halo，gfx1151 APU，BIOS 切出 96 GiB 給 VRAM） | Ubuntu 24.04、ROCm 7.0.2、amd-smi 26.0.2 | 透過 `amdsmi` 函式庫偵測硬體（統一記憶體）、加入伺服器，並在連不到 Hugging Face 和 `ghcr.io` 的機器上用 llama.cpp 的 Vulkan 版本（在 b12242 上驗收）跑 Qwen3-1.7B GGUF，透過 `/v1` 提供服務；在 llama.cpp 1.0.0 的 Vulkan 版本上（同樣離線）測了對話中的圖片、音訊與影片（Qwen3-VL-2B 與 Qwen2.5-Omni-3B GGUF）以及文字轉語音（Qwen3-TTS 1.7B 與 Chatterbox Turbo GGUF）；用 stable-diffusion.cpp 的 Vulkan 版本生成圖片（Z-Image-Turbo GGUF），映像檔從檔案載入；vLLM 0.32 的 ROCm 映像檔（Qwen3-VL-8B，對話中的圖片） |
| AMD Instinct MI210 64GB（2 張卡，gfx90a） | ROCm、Docker | vLLM 0.35 的 ROCm 映像檔：Gemma 4 E2B 在對話裡帶語音、跨兩張卡的張量平行；透過 amdgpu RAS 計數器讀 ECC（1.6.9） |
| 沒有 GPU 的 x86-64 | Linux | llama.cpp 1.0.0 以行程執行（Qwen3-1.7B GGUF），同時跑在兩個 agent 上：負載分配，一台的推論引擎掛掉時自動轉到另一台；用 llama.cpp 在對話中處理圖片、音訊與影片（Qwen3-VL-2B 與 Qwen2.5-Omni-3B GGUF）；llama.cpp 1.0.0（Qwen3-TTS 1.7B GGUF 說中文與英文、Chatterbox Turbo）與 speaches（Kokoro 82M）的文字轉語音，並以 faster-whisper 聽寫確認內容；用 stable-diffusion.cpp 以行程方式生成圖片（Stable Diffusion 1.5 與 Z-Image-Turbo GGUF） |
| Google Gemini（`gemini-2.5-flash`） | 它的 OpenAI 相容端點 | 請求超過本機模型的 context 時溢出到雲端、串流、費用（含思考 tokens）與預算 |

還沒在真實硬體上檢查的：`llama-cpp` 配方的 ROCm 映像檔，以及在有 systemd 的主機上用單行指令安裝。影片生成已用 vLLM-Omni 檢查過（A100 上的 Wan2.1-T2V-1.3B，832x480、5 秒，以及從起始圖片產生影片的 Wan2.2-TI2V-5B）。NVIDIA 上的圖片生成已用 vLLM-Omni（A100 上的 Stable Diffusion XL 與 Z-Image-Turbo）與 stable-diffusion.cpp 的 CUDA 版本（A100 上的 Stable Diffusion 1.5 與 Z-Image-Turbo GGUF）檢查過。歡迎回報在其他機器上的結果（見 [CONTRIBUTING.md](CONTRIBUTING.md)，英文）。

### 實測過的模型

| 模型 | 推論引擎（配方） | 硬體 |
|---|---|---|
| **對話** | | |
| Qwen3-4B | vLLM 0.32（`vllm`） | NVIDIA A100 |
| Qwen3-1.7B GGUF | llama.cpp（`llama-cpp`） | CPU（1.0.0）；AMD Strix Halo（Vulkan，在 b12242 上驗收） |
| **多模態對話** | | |
| Qwen3-VL-2B Instruct：圖片、影片 | vLLM（`vllm`） | NVIDIA A100 |
| Gemma 4 12B：音訊 | vLLM（`vllm`） | NVIDIA A100 |
| Qwen3-VL-2B GGUF：圖片、影片 | llama.cpp 1.0.0（`llama-cpp`） | CPU；NVIDIA A100（CUDA）；AMD Strix Halo（Vulkan） |
| Qwen2.5-Omni-3B GGUF：圖片、音訊、影片 | llama.cpp 1.0.0（`llama-cpp`） | CPU；NVIDIA A100（CUDA）；AMD Strix Halo（Vulkan） |
| **Embedding 與 rerank** | | |
| Qwen3-Embedding-0.6B、Qwen3-Reranker-0.6B | vLLM pooling（`vllm-pooling`） | NVIDIA A100 |
| **語音轉文字** | | |
| faster-whisper small | speaches 0.8.3（`faster-whisper`） | NVIDIA A100 |
| **文字轉語音** | | |
| Qwen3-TTS 12Hz 0.6B 與 1.7B CustomVoice | vLLM-Omni（`vllm-omni-tts`） | NVIDIA A100 |
| Qwen3-TTS 12Hz 1.7B GGUF、Chatterbox Turbo GGUF | llama.cpp 1.0.0（`llama-cpp`） | CPU；NVIDIA A100（CUDA）；AMD Strix Halo（Vulkan） |
| Kokoro 82M | speaches（`speaches-tts`） | CPU |
| **圖片生成** | | |
| Stable Diffusion XL base 1.0、Z-Image-Turbo | vLLM-Omni（`vllm-omni-image`） | NVIDIA A100 |
| Stable Diffusion 1.5 GGUF | stable-diffusion.cpp（`sd-cpp`） | CPU（行程）；NVIDIA A100（CUDA） |
| Z-Image-Turbo GGUF | stable-diffusion.cpp（`sd-cpp`） | CPU（行程）；AMD Strix Halo（Vulkan）；NVIDIA A100（CUDA） |
| **影片生成** | | |
| Wan2.1-T2V-1.3B | vLLM-Omni（`vllm-omni-video`） | NVIDIA A100 |
| **視覺（1.4）** | | |
| RT-DETRv2 R18 與 R50、SAM 2.1 Hiera tiny、Depth Anything V2 Small | Forgeyard 的視覺伺服器（`vision`） | CPU（以行程執行，1.4 映像檔發布之前） |
| **圖片嵌入與文字分類（1.5.4）** | | |
| CLIP ViT-B/32 LAION-2B 與 DINOv2 small 嵌入；DistilBERT 多語言情緒；bge-m3-zeroshot-v2.0-c 與 roberta-base-zeroshot-v2.0-c（零樣本） | Forgeyard 的 transformers 伺服器（`transformers`） | CPU；NVIDIA A100（CUDA）；AMD Strix Halo（CPU） |
| **圖片編輯與圖片生成影片（1.5.5）** | | |
| FLUX.2 [klein] 4B：圖片編輯 | vLLM-Omni（`vllm-omni-image`） | NVIDIA A100 |
| FLUX.2 [klein] 4B：圖片編輯 | stable-diffusion.cpp（`sd-cpp`） | CPU（行程）；AMD Strix Halo（Vulkan） |
| Wan2.2-TI2V-5B：從起始圖片產生影片 | vLLM-Omni（`vllm-omni-video`） | NVIDIA A100 |
| **雲端** | | |
| Google `gemini-2.5-flash` | 它的 OpenAI 相容端點（provider） | — |

## 🤝 參與貢獻

歡迎回報問題、提出想法或送 pull request：請看 [CONTRIBUTING.md](CONTRIBUTING.md)（英文），建置與測試則看
[docs/development.zh-TW.md](docs/development.zh-TW.md)。安全漏洞請依 [SECURITY.md](SECURITY.md)（英文）私下回報；那份文件也說明了
Forgeyard 對網路環境和使用者的假設，以及怎麼驗證映像檔的簽章、讀取 SBOM。

## 📄 授權

[Apache License 2.0](LICENSE)。
