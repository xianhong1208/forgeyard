# Forgeyard 使用指南

Forgeyard 在你自己的 GPU（和 CPU）上執行工作與模型，並把模型統一放在一個相容 OpenAI 的位址後面提供服務。這份指南帶你從零開始，一路做到第一次呼叫 API，說明各個部分怎麼搭在一起，也回答之後會遇到的問題。

這份指南也內建在 Forgeyard 裡：在帳號選單開啟 **使用指南**，或在你的伺服器上開 `/guide`。不需要連上網路也能看。[English](../README.md)

主控台上方列（以及登入畫面右上角）的太陽／月亮按鈕可以切換白天與夜間外觀；還沒選過時，主控台跟著系統的淺色或深色設定。

## 從哪裡開始

| 如果你想… | 請看 |
|---|---|
| 第一次架設 Forgeyard | [快速入門](quick-start.md)：大約 10 分鐘，另加下載模型的時間 |
| 了解機器、部署、金鑰和角色 | [概念](concepts.md) |
| 加入 AMD 或純 CPU 的機器、用 Docker 跑伺服器或 agent（代理程式）、升級、備份 | [操作指南](how-to.md) |
| 讓自己沒有網路的機器執行模型 | [讓沒有網路的機器執行模型](how-to.md#run-a-machine-without-internet-access) |
| 加入 OpenAI、Anthropic、Gemini 或 Azure，讓模型溢出到雲端 | [雲端供應商](cloud-providers.md) |
| 連接 Open WebUI、Continue、Cline、n8n、Codex CLI、Claude Code、Aider 或開發框架 | [連接工具](connect-a-tool.md) |
| 有狀況需要處理時，在聊天頻道、電子郵件或 PagerDuty 收到訊息 | [通知](notifications.md) |
| 排除無法運作的問題 | [疑難排解](troubleshooting.md) |
| 查某個設定或指令 | [參考資料](reference.md) |

## 各頁內容

1. [快速入門](quick-start.md)：安裝伺服器、信任它的憑證、加入一台機器、選擇它的 GPU、加入一個推薦的模型、部署它、建立 API 金鑰，再用 curl 和 OpenAI SDK 呼叫它。
2. [概念](concepts.md)：機器與 agent、GPU 存取權、模型、推論引擎與估算、部署、閘道與試用區、API 金鑰與限制與用量、雲端供應商與分層、費用與雲端預算、角色、登入與工作階段。
3. [操作指南](how-to.md)：加入 AMD 機器或純 CPU 機器、用 Docker 跑 agent、[讓沒有網路的機器執行模型](how-to.md#run-a-machine-without-internet-access)、部署視覺模型、語音、圖片和影片、加入雲端供應商、追蹤並限制雲端花費、修改部署、在共用機器上限制 GPU、加入其他人、使用自己的憑證或反向代理、用 Docker 或當成服務執行伺服器、升級與更新 agent、備份與還原、預先下載模型、把推論引擎的映像檔送到機器上、釋出磁碟空間、搬移模型快取、輪替金鑰、撤銷機器、解除安裝 agent。
4. [疑難排解](troubleshooting.md)：在實際機器上遇過的問題，附上症狀、原因和解法：憑證、離線的 agent、下載、記憶體、`/v1` 的每種錯誤、不信任 CA 的程式、找不到的模型、溢出和費用。
5. [雲端供應商](cloud-providers.md)：加入 OpenAI、Anthropic、Gemini、Azure OpenAI、OpenRouter 或你自己的伺服器；把模型導向雲端；請求何時溢出；哪些金鑰可以使用雲端；各供應商端點做不到的事；哪些東西會離開你的伺服器。
6. [連接工具](connect-a-tool.md)：Open WebUI、Continue、Cline 與 Roo Code、n8n、LangChain、LlamaIndex 與 OpenAI Agents SDK、Codex CLI、Claude Code 和 Aider 的設定：各自呼叫哪個端點、位址、金鑰、模型和 CA 怎麼設、需要多長的上下文，以及怎麼確認可以用。
7. [通知](notifications.md)：把警示送到 Discord、Slack、Microsoft Teams、Telegram、LINE、電子郵件、Webhook、ntfy 或 PagerDuty；各管道怎麼設定、要多少錢，以及怎麼驗證 Webhook 的簽章。
8. [參考資料](reference.md)：伺服器的每個設定、agent 的每個設定、閘道的端點、標頭和錯誤碼、副本的環境變數、隨應用程式移除的東西、命令列、檔案和連接埠。

## 慣例

- 指令可以直接照原樣複製。只需要替換寫成 `192.168.1.20`（你的伺服器位址）、`fyj_…`（加入權杖，join token）或 `fyk_…`（API 金鑰）這類的部分。
- 指令區塊裡只放指令，所以它的 **複製** 按鈕複製到的內容可以直接貼上執行。指令印出的內容會放在後面另一個區塊，並標示「會印出」。
- 範例中伺服器使用 `https://192.168.1.20:7860`，模型快取使用 `/srv/forgeyard-models`。請換成你自己的。
