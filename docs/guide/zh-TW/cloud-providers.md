# 雲端供應商

Forgeyard 可以把請求送到它以外的模型 API：OpenAI、Anthropic、Google Gemini、Azure OpenAI、OpenRouter，或任何相容 OpenAI 的伺服器（例如另一個網路上的 vLLM）。你的程式仍然只用一個位址、一組 API 金鑰、一套限制和一個用量頁面，而且本機模型優先。[English](../cloud-providers.md)

## 運作方式

- **供應商（provider）**是那些 API 之一的一個帳號：它的 base URL 和 API 金鑰。金鑰加密儲存，之後不會再顯示。管理員在 **雲端 → 供應商** 新增供應商。把 base URL 改到另一台伺服器（scheme、主機或連接埠不同）時，除非同一次修改裡重新輸入金鑰，否則原本存的金鑰會被移除（1.6.5）：金鑰只會送到當初輸入時的位址。
- 供應商的**模型**是你可以送給它的名稱，例如 `gpt-4o-mini`；Azure 則是你在 Azure 上的部署名稱。
- 部署以它的模型名稱在 `/v1` 上回應。它頁面上的 **分流與備援** 放著管理員加在後面的層：供應商的模型（本機副本忙碌或停擺時改用），或另一個本機部署。
- 管理員也可以建立**供應商模型（provider model）**：用自己的名稱提供供應商的模型，在 **Cloud → Provider models**。
- 兩者在 API 裡都是**路由（route）**（`/api/routes`）：一個模型名稱，加上分成好幾**層（tier）**的**目標（target）**。每個部署都有自己的路由，第一個目標就是這個部署。
- Forgeyard 一律透過各供應商**自己的 OpenAI 相容端點**溝通。它沒有轉換成各家原生 API 的翻譯層，也不使用 LiteLLM。各端點做不到的事列在[下方](#what-each-providers-endpoint-cannot-do)。
- 每把 API 金鑰都有一個**雲端**設定，除非有人改過，否則一律是 **只用本機**。請見[誰可以使用雲端](#who-may-use-the-cloud)。

只有 chat、completions 和 embeddings 會送到供應商。rerank、score 和語音轉文字一律留在本機。

## 新增供應商

在 **雲端 → 供應商** 選 **新增供應商**，挑選種類並貼上金鑰。接著：

1. **測試連線** 會帶著金鑰向 base URL 查詢 `/models`，顯示供應商列出了幾個模型，或它拒絕的原因。
2. 打開這個供應商，加入它的模型：直接輸入名稱，或用 **從 /models 匯入**（Azure 不適用，它的清單不會列出你的部署）。
3. 使用模型：放進部署[分流與備援](#let-a-deployment-spill-to-a-provider-model)後面的層，或當作[有自己名稱的供應商模型](#serve-a-provider-model-under-a-name-of-its-own)。

除了 *OpenAI-compatible server* 以外，所有種類都預設勾選 **在你的網路外（雲端）**；*OpenAI-compatible server* 在 base URL 是公開位址（或解析成公開位址的名稱）時勾選，是私有位址或你自己網路上的名稱時不勾選，表單會說明原因。第三方服務請保持勾選；自己的伺服器請取消勾選：在你網路內的供應商不算雲端，所以每把金鑰都能使用。1.3.1 之前加入的供應商維持原本的勾選。

### OpenAI

種類選 *OpenAI*，金鑰從 platform.openai.com 取得。base URL 已預先填好（`https://api.openai.com/v1`）。chat、completions 和 embeddings 都能用。`max_tokens` 會改以 `max_completion_tokens` 送出，因為較新的 OpenAI 模型不接受舊的名稱。

### Anthropic

種類選 *Anthropic*，金鑰從 console.anthropic.com 取得。base URL 已預先填好（`https://api.anthropic.com/v1`，也就是相容端點）。如果你的金鑰屬於組織而不是某個 workspace，請加上額外標頭 `anthropic-workspace-id: <id>`。Anthropic 沒有 embeddings。依賴它之前，請先讀[它做不到的事](#anthropic-1)。

### Google Gemini

種類選 *Google Gemini*，金鑰從 aistudio.google.com 取得。base URL 已預先填好（`https://generativelanguage.googleapis.com/v1beta/openai`）。Gemini 列出的模型名稱是 `models/gemini-…`；匯入時會去掉 `models/`，因為請求用的是去掉後的名稱。chat 和 embeddings（`gemini-embedding-001`）都能用。

### Azure OpenAI

種類選 *Azure OpenAI*，填入你 Azure OpenAI 資源的金鑰，以及你自己的 base URL：`https://<resource>.openai.azure.com/openai/v1`（v1 API，不需要 `api-version`）。模型名稱是你在 Azure 上的**部署名稱**，請手動加入。

### OpenRouter

種類選 *OpenRouter*，金鑰從 openrouter.ai 取得。base URL 已預先填好（`https://openrouter.ai/api/v1`）。模型名稱長得像 `openai/gpt-4o-mini` 或 `anthropic/claude-sonnet-4.5`，可以直接匯入。OpenRouter 會在它自己的供應商之間轉送，並回報每個請求的費用。

### 你自己的伺服器（其他地方的 vLLM）

種類選 *OpenAI-compatible server*，填入它的 base URL（例如 `https://llm.example.org/v1`），需要的話再加上金鑰。私有位址（`10.x`、`192.168.x`、VPN 的 `100.64.x`、IPv6 `fd…`）或像 `llm.lan`、`gpu-box` 這樣的名稱，*在你的網路外（雲端）* 維持不勾選：這是你自己的伺服器，所以金鑰不需要雲端權限就能使用。公開位址會自動勾選（Together、Groq 之類都是第三方）；只有伺服器真的是你的才取消勾選。如果透過 VPN 連到私有位址，可以勾選 **允許明文 HTTP**。Forgeyard 送給它的請求不會刪掉任何參數。

## 讓部署溢出到供應商模型

讓某個部署在忙碌或停擺時溢出到供應商模型：

1. 從 **服務中** 打開這個部署。它的頁面上有 **分流與備援** 區塊（1.5.4 之前叫 *雲端備援*）。
2. 按 **新增一層**，把供應商的模型加進去。
3. 選好規則（請見[請求何時溢出](#when-a-request-spills)），按 **儲存分流與備援**。

同一個區塊也可以放其他本機部署，放在同一層或後面的層都可以：請見[讓兩個本機部署分攤請求](how-to.md#share-requests-between-two-local-deployments)。在 **服務中** 清單裡，後面的層有供應商模型的部署，會顯示一個標出供應商的小標記，例如 *→ Gemini*。

## 用自己的名稱提供供應商模型

打開 **雲端** 的 **供應商模型** 分頁，選 **新增供應商模型**。填入用戶端會以 `model` 送出的名稱，加入供應商的模型，再按 **建立**。裡面沒有本機目標的供應商模型，只有雲端設定為 **本機優先，也能直接用雲端模型** 的金鑰看得到。

自己取的名稱也可以只指向部署：好幾個部署共用一個名稱，或替一個部署取第二個名稱。建立方式相同。**供應商模型** 會把它們列在 *部署的其他名稱* 底下，每個部署的頁面也會列出它另外回應的名稱。

每個回應都會在 `X-Forgeyard-Target` 標頭說明是誰回答的：`local:<deployment>#<replica>` 或 `provider:<provider>/<model>`。如果請求越過了第一層，`X-Forgeyard-Spilled` 會說明原因：`unavailable`、`busy`、`refused`、`too_long`，或 `budget`（[雲端預算](#budgets)讓它沒有送到前一層的雲端）。回應本文裡的 `model` 是上游寫的值。試用區會在每個回答下方顯示目標。Forgeyard 在送往供應商的路上拿掉了哪些請求參數（請見[各供應商端點做不到的事](#what-each-providers-endpoint-cannot-do)），會以逗號分隔寫在 `X-Forgeyard-Dropped-Params`，回答和供應商的錯誤上都有。

## 請求何時溢出

只有在**還沒有任何東西回傳給用戶端之前**，而且這一層處於下列狀況時，請求才會移到下一層：

- **無法使用（unavailable）**：沒有任何副本就緒，或連不上任何副本；
- **忙碌（busy）**：每個就緒副本經由這台伺服器處理中的請求數，都已達到它所屬部署的 *Concurrent requests* 設定。如果設了 **等待空出本機位置**，會先最多等待那麼多毫秒（上限 10,000；預設 0）。請求會排隊，先到先處理：空出來的位置一定給等最久的那個，絕不會給剛到的。每一層最多 256 個在等；再多一個就不等，直接往下走；
- **拒絕（refusing）**：推論引擎回應 429 或 503；
- **太小（too small）**，只在路由勾選 **提示詞太長時溢出** 時：提示的大小（以每個 token 約 3 bytes 偏高估算）加上 `max_tokens`，超過部署的 context。

下列情況**絕不**會往下走：

- 推論引擎回應其他錯誤，例如請求有誤的 400（換到哪裡都會失敗，還會在上游花錢）；
- 請求已送出，但沒有及時回應（504）：再試一次會讓工作加倍；
- 副本拒絕閘道的內部金鑰（502）；
- 用戶端已經離開；
- 回答已經開始串流。

如果本機這層是忙碌，而雲端也接不下這個請求，請求最後還是會送到本機副本，不再受 *Concurrent requests* 限制：由推論引擎排隊處理。

**結構化輸出不會在路上遺失。** 要求特定回答形狀的請求（`json_object` 或 `json_schema` 的 `response_format`、vLLM 的 `structured_outputs` 或 `guided_json`、`guided_regex`、`guided_choice`、`guided_grammar`、llama.cpp 的 `grammar` 或 `json_schema`，或帶 `strict: true` 的工具），會略過每個會拿掉或忽略該參數的供應商目標，而不是拿回一個沒有受限的回答：

- 每種雲端都會拿掉只有推論引擎才有的那些（`structured_outputs`、`guided_*`、`grammar`、`json_schema`），以及只有推論引擎認得的 `response_format` 類型；
- Anthropic 另外會忽略 `json_object`、沒有 `strict: true` 的 `json_schema`，以及工具上的 `strict`；
- *OpenAI-compatible server* 全部保留；
- 供應商模型自己的拿掉清單（`drop_params`，透過 API 設定）列到其中一個時，也會為它略過。

如果沒有其他目標能接，請求會得到沒有雲端時本來會得到的結果：忙碌時照樣送到本機副本；無法使用時回 503 和原因，訊息也會列出被略過的供應商和參數。只有這類供應商提供的供應商模型會回 400 `structured_output_not_supported`。

在雲端層內，回應 429 或 5xx、或連不上的目標會被略過，並在 30 秒內排到最後才嘗試。同一層的多個目標會依權重分攤請求。當沒有其他目標可試、而供應商要求等待不超過 2 秒時（`Retry-After`），請求會等一次再試。

單一請求可以用 `X-Forgeyard-Local-Only: 1` 標頭禁止自己使用雲端。它永遠不會放寬金鑰原本的權限：

```bash
curl https://192.168.1.20:7860/v1/chat/completions \
  -H "Authorization: Bearer fyk_…" -H "X-Forgeyard-Local-Only: 1" \
  -H "Content-Type: application/json" \
  -d '{"model": "qwen3-8b", "messages": [{"role": "user", "content": "Hello"}]}'
```

勾選 **僅本機** 的路由絕不會離開你的網路，不論金鑰允許什麼。敏感的模型可以把它當成開關。

## 誰可以使用雲端

每把 API 金鑰都有一個**雲端**設定：

| 設定 | 混合路由（先本機、再雲端） | 只有雲端的路由 |
|---|---|---|
| **只用本機**（`off`） | 只用本機：請求會拿到本機的錯誤，而不是溢出 | 不存在：404，也不會出現在 `/v1/models` |
| **本機優先，忙時改送雲端**（`fallback`） | 依上面的規則溢出 | 不存在 |
| **本機優先，也能直接用雲端模型**（`on`） | 依上面的規則溢出 | 會列出，也可以使用 |

- 1.2 以前建立的金鑰一律是 **只用本機**。新金鑰會拿到伺服器的預設值，除非管理員改過，否則是 **只用本機**。
- 每個人能替自己的金鑰設定的值，最多到 **個人能為自己金鑰設定的上限** 的設定，除非管理員調高，否則是 **只用本機**。兩者都在 **API 金鑰** 的 **雲端政策**：選一個政策，或選 *自訂* 分別設定（[選擇金鑰的雲端政策](how-to.md#choose-the-cloud-policy-for-keys)）。
- 調低 **個人能為自己金鑰設定的上限** 會立刻生效：設得比較高的個人金鑰，從下一個請求起就照新的上限運作（API 金鑰表格會在旁邊顯示「目前為…（伺服器上限）」），之後把上限調回來，金鑰原本的設定也會恢復。管理員設定的值，以及管理員自己的金鑰，不受影響。
- 管理員可以設定任何金鑰的雲端設定。設在別人的金鑰上時，這個值會像限制一樣對擁有者**鎖定**。**解除雲端鎖定** 會把它還原成預設值。
- 在你網路內的供應商（沒有勾選 *在你的網路外（雲端）*）不算雲端：每把金鑰都能使用。
- 在 **試用區** 裡，管理員可以使用雲端；其他人則拿到他們能替金鑰設定的最大值。

## 各供應商端點做不到的事

Forgeyard 以 OpenAI 的格式，把請求送到各供應商的 OpenAI 相容端點，並把回應原封不動傳回。以下是這些端點本身的限制，依各供應商的文件整理（2026 年 11 月）。

### OpenAI

在 Chat Completions 和 embeddings 上沒有損失。較新的功能會先（或只會）出現在 Responses API。從 1.6.7 起，有 OpenAI 供應商的模型，`/v1/responses` 的請求會送到 OpenAI 自己的 `/v1/responses`，而且無狀態：`store` 一律送 `false`，`previous_response_id` 會被拒絕，內建工具（`web_search`、`file_search`、`code_interpreter` 等）也會被拒絕，因為 OpenAI 會在 Forgeyard 的預算之外執行並計費。用量會顯示快取的輸入和推理 token。見 [OpenAI 的 Responses API](reference.md#openais-responses-api)。

### Anthropic

Anthropic 表示它的 OpenAI 相容層並非大多數用途的長期或正式環境方案。透過它，你會失去：

- **提示快取（prompt caching）**，所以長提示會比直接用 Anthropic 自己的 API 貴；
- **thinking**：永遠不會回傳，而且 `thinking: {type: adaptive}` 會被拒絕；
- **PDF、檔案和音訊輸入**（400）；
- **大於 1 的 `n`**（拒絕）、工具上的 `strict`（忽略）、`reasoning_effort`（忽略）；
- **用量明細**：`prompt_tokens_details` 和 `completion_tokens_details` 永遠是空的，所以用量不會顯示快取或推理 token；
- `json_schema` 加 `strict: true` 以外的 `response_format`（Forgeyard 會拿掉單純的 `{"type": "text"}`，反正它就是預設值）；
- **embeddings**：Anthropic 沒有提供。

在最新的 Claude 模型上，`temperature` 小於 1 又同時設定 `top_p`，或強制指定 `tool_choice`，也可能被拒絕。system 和 developer 訊息會被合併成一則。

從 1.6.7 起，用 `/v1/messages`（Anthropic 自己的 Messages API）就沒有這些限制：有 Anthropic 供應商的模型，在這個路徑的請求會照原樣送到 Anthropic 的 `/v1/messages`，所以快取、thinking 和 PDF 輸入都能用，用量也會顯示快取讀取和寫入，並以模型的快取價格計費。同一條路由兩者都能用：`/v1/chat/completions` 走相容端點，`/v1/messages` 走 Messages API。見 [Anthropic 的 Messages API](reference.md#anthropics-messages-api)。

### Google Gemini

- 這個端點還在 **beta**，不認得的參數會被默默忽略。
- 不支援檔案上傳或下載。context 快取只能透過 `extra_body.google.cached_content` 使用。
- **Gemini 3 thought signature**（每個工具呼叫上的 `extra_content.google.thought_signature`）必須在下一輪送回。Forgeyard 會原封不動地傳遞。如果對話較早的回合是由本機模型回答，就不會有 signature，Gemini 可能以 400 拒絕。
- 有些模型無法關閉 thinking。thinking token 不計入 `completion_tokens`，只算在 `total_tokens`；Forgeyard 會把它補回來（請見[費用與價格](#cost-and-prices)）。

### Azure OpenAI

- 模型名稱是你的**部署名稱**，不是模型本身的名稱。
- Microsoft 建議使用 Responses API。v1 API 的第一個版本只包含 Azure 部分的功能，而它的內容過濾錯誤是 Azure 自己的格式。
- 從 1.6.7 起，`/v1/responses` 會送到 Azure 的 `<base URL>/responses`（v1 API 不需要 `api-version`），供應商金鑰放在 `api-key`，規則和上面的 OpenAI 一樣。

### OpenRouter 和其他伺服器

只有它們背後某個供應商特有的功能。OpenRouter 接受 `top_k`、`min_p` 和 `repetition_penalty` 並往下傳；對其他雲端種類，請求送出時 Forgeyard 會拿掉這些以及其他只有推論引擎才有的參數（vLLM 的 `chat_template_kwargs`、`guided_*`，llama.cpp 的取樣設定），並寫在 `X-Forgeyard-Dropped-Params`。結構化輸出會被拿掉的請求根本不會送到那裡（[請求何時溢出](#when-a-request-spills)）。

## 費用與價格

**用量 → 費用** 以美元顯示請求花了多少錢，可以按日期、金鑰、人（管理員）、模型或供應商分組，並列出在本機處理的比例，以及沒有價格的請求數；**費用隨時間變化** 則在同一段期間把費用按日畫成折線圖，依上方的分組方式每組一條線。這是 Forgeyard 對供應商收費的估算，不是供應商的帳單。

### 每個請求的費用怎麼算

每個請求在結束時計價一次，費用加進用量統計。之後修改價格，不會改變已經算過的數字。

- **本機副本，以及你網路內的供應商**（沒有標示為雲端）：費用為 0。
- 供應商**自己回報費用**時，就用它的數字。OpenRouter 會回報（`usage.cost`），對經由 OpenRouter 的流量是精確的。
- 否則用該供應商模型的價格計算，單位是每百萬 token 的美元：

  ```
  (prompt − cached − cache writes) × input
    + cached × cached input
    + cache writes × cache write
    + completion × output
  ```

  快取讀取與快取寫入的 token 都包含在 prompt token 裡，所以不會重複計算。**推理（reasoning）token** 包含在 completion token 裡，以輸出價格計價一次：**用量 → 請求紀錄** 會列出它們，但不會另外加上去。嵌入向量只有輸入 token。
- 費用以整數的**微美元**（百萬分之一美元）保存。便宜的請求會先精確加總再四捨五入，所以一千個每次 $0.0000004 的請求加起來仍然是 $0.0004。

### 沒有價格的請求與估算值

- 雲端請求用到的模型如果**沒有輸入或輸出價格**（看它用了哪一種），費用就是**未知**，而不是 0：它會算進 *沒有價格*，**費用** 分頁會顯示有幾個，並附上設定價格的連結。
- 雲端請求有回答，卻**完全沒有回報 token**（例如用戶端在用量送達前就關掉串流），也算沒有價格。供應商拒絕或失敗的請求（429、5xx）費用為 0：供應商不會對這些收費。
- **估算值**也會計數，並在表格下方說明：
  - **Anthropic** 的 OpenAI 相容端點不填 `cached_tokens`，所以無法得知快取了多少 token；這些請求會當作沒有快取來計價。（那個端點本來就不做提示快取，所以這個估算通常是對的。）
  - 模型有快取讀取或快取寫入的 token，卻沒有對應的價格時，這些 token 以輸入價格計算。
- **Gemini**：它的相容端點不會把思考 token 算進 `completion_tokens`，只反映在 `total_tokens`（在 `gemini-2.5-flash` 上確認過）。Forgeyard 會把差額當成推理 token，以輸出價格計算，和 Google 的計費方式一致。

### 價格

在供應商頁面上，每個模型都會顯示每百萬 token 的價格、價格的來源（*entered by hand* 手動輸入，或 *from OpenRouter*）以及時間。價格由管理員設定：

- 模型上的 **價格**：輸入、輸出、快取輸入與快取寫入，以每百萬 token 的美元計，照供應商定價頁面上的數字填。用不到的欄位留空。
- **從 OpenRouter 更新價格**：在供應商頁面上（只更新它的模型），或在 **雲端 → 供應商** 上（所有在你網路外的供應商）。Forgeyard 會讀取 OpenRouter 公開的模型清單 `https://openrouter.ai/api/v1/models`（不送出任何金鑰；連線遵守下面的對外連線規則，所以如果你有設定 `EGRESS_ALLOWED_HOSTS`，請加上 `openrouter.ai`），然後顯示**差異**：每個模型怎麼對應、舊價格和新價格。在你勾選並按下 **套用勾選的** 之前，什麼都不會改變。
  - OpenRouter 供應商的模型依它自己的 id 對應（*same id*）。其他供應商的模型會根據名稱給出**建議的**對應（`gpt-4o-mini` → `openai/gpt-4o-mini`、`claude-sonnet-4-5-20250929` → `anthropic/claude-sonnet-4.5`），請自己確認後再勾選。對應不到的模型，可以輸入它在 OpenRouter 上的 id 再按 **比對**。套用之後會記住這個對應（*已確認*）。
  - **手動輸入的價格會保留**，除非你勾選那一列要覆蓋。
  - 如果 OpenRouter 的價格在你看到差異之後、按下 **套用勾選的** 之前變了，那一列會被略過；請重新讀取。
  - 沒有自動同步，也沒有內建的價格表：只有管理員套用時價格才會改變。

> OpenRouter 的價格通常就是供應商的定價，但不一定（不同地區、折扣，或 OpenRouter 經由另一個供應商提供的模型）。在依賴這些數字之前，請挑幾個和供應商自己的定價頁面**抽查**比對。

## 雲端預算

**雲端預算**是雲端請求在一個**日曆月（UTC）**內可以花的錢，以美元計。雲端預算有四種，依是誰的來命名：**個人雲端預算**、**金鑰雲端預算**、**團隊雲端預算**和供應商的雲端預算。它們只算送到雲端的花費：本機副本和你網路內的供應商不花錢，也永遠不受限制。每月 1 日 00:00（UTC）重新計算。沒有設定雲端預算時，一切照舊。

| 雲端預算 | 誰可以設定 | 用完時 |
|---|---|---|
| **金鑰雲端預算** | 擁有者，在 **API 金鑰**（**限制**，*每月雲端預算（美元）*）；管理員可以設定任何金鑰，設在別人的金鑰上會對擁有者鎖定 | 這把金鑰的請求不再溢出、也不再送到雲端 |
| **個人雲端預算** | 管理員，在 **用量 → 費用**（*雲端預算*）；本人在 **API 金鑰** 看得到 | 這個人的所有金鑰和他的試用區都不行 |
| **{供應商} 的雲端預算** | 管理員，在供應商的頁面 | 略過這個供應商；同一層的其他供應商或本機副本仍然可以服務 |
| **團隊雲端預算**（1.6.1） | 管理員，在團隊的頁面（**變更團隊**） | 團隊的所有金鑰都不行；團隊金鑰算在團隊上，不算在任何個人身上 |

### 送出前先預留

請求送到雲端供應商之前，Forgeyard 會把它的**估計費用預留**在每一個適用的預算上（金鑰的、人的或團隊的，以及供應商的）：

```
prompt size (about 3 bytes a token, on the high side) × input price
  + (max_tokens, or 4096 without it, × n) × output price
```

只要其中一個預算付不起（已花費 + 進行中請求的預留 + 這個請求 > 預算），請求就**不會送到那個供應商**。請求結束時，預留會換成它實際的費用；請求失敗或被拒絕時，預留會釋放。同時進來的多個請求不會一起超支：預留是在這台伺服器裡、在鎖之下計算的。請求的實際費用仍可能超過預留（供應商不理會 `max_tokens`，或沒有設定 `max_tokens` 的請求回答很長），所以如果預算必須精確到分，請在程式裡設定 `max_tokens`，或調低 `BUDGET_DEFAULT_MAX_TOKENS`。

### 雲端預算用完時

路由對**這個範圍變成只用本機**；只要還有別的目標能服務，就不會失敗：

- 請求原本因為本機**忙碌**而要溢出：最後還是送到本機副本，由推論引擎排隊處理；
- 雲端那一層還有別的供應商有額度：由那個供應商服務；
- 回應會帶 `X-Forgeyard-Budget-Exhausted`，說明是哪個預算讓請求沒有送到某個供應商：`key`、`person`、`team` 或 `provider:<name>`。

只有在**沒有任何目標能服務**時（本機副本都停擺，或模型只有雲端），請求才會失敗，回應 **402**：

```json
{"error": {"message": "The monthly cloud budget of this API key (laptop) is used up: $4.98 spent of $5.00, and this request may cost up to $0.04. It resets on 2026-12-01 00:00 UTC. Models served locally still work.",
           "type": "insufficient_quota", "param": null, "code": "budget_exhausted",
           "budget": {"scope": "key", "name": "laptop", "budget_micros": 5000000, "spent_micros": 4980000,
                      "reserved_micros": 0, "request_micros": 41330, "month": "2026-11",
                      "resets_at": "2026-12-01T00:00:00Z"}}}
```

402（*Payment Required*）也是 OpenRouter 額度用完時的回應。和 429 不同，OpenAI 的 SDK 不會自動重試它：在月底或管理員調高預算之前，重試也沒有用。

### 沒有價格的模型

沒有輸入或輸出價格的模型無法預留。**只要有任何預算適用**，要送到它的請求就會被擋下（402 `budget_unpriced`，訊息會請管理員設定價格）。沒有預算時則照舊使用，並計入 *沒有價格*。

### 80% 與 100% 的警示

預算本月的花費超過 **80%**、以及到達 **100%** 時，Forgeyard 會在 **Audit** 稽核紀錄寫一筆事件（`budget.warning`、`budget.exhausted`），每個預算每個月各一次，重新啟動後也不會重複。檢查發生在請求結束和預留時，所以把預算調低到本月花費以下，會在下一個請求時發出警示。預算的花費加上預留已經超過 80% 時有請求被它擋下，也算到達 100%（低於這個比例時，單一過大的請求被擋下不會發出警示）。頁面上也看得到：

- **API 金鑰**：每把金鑰一個量表（已花費 / 預算，以及進行中請求預留的金額）、你的*個人雲端預算*和它在哪裡設定，以及超過 80% 的警告；
- **用量 → 費用**：*雲端預算*，列出適用於你的每個雲端預算（管理員：所有人的、團隊的，以及供應商的）；
- 供應商頁面：*{供應商} 的雲端預算*；**雲端 → 供應商** 的清單會標示超過 80% 的供應商。

**已撤銷的金鑰**不會出現在這些清單和警告裡，撤銷之後也不會再有它的警示；它本月已經花的錢，仍然算在它的人和它的供應商的預算裡。`GET /api/budgets` 也不會列出它。

沒有電子郵件通知：請查看稽核紀錄或這些頁面。

### 花費怎麼算

一個月的花費是這個月請求費用的總和（見上文），在伺服器啟動或新的月份開始時從用量統計讀取，之後隨著請求完成累加。有回答但沒有回報任何 token 的雲端請求，以它的預留金額計算；1.4.5 起這筆金額在伺服器重新啟動後也會保留（它不在任何用量統計裡，所以伺服器會另外保存當月的金額）。`GET /api/budgets` 會回傳本月每把金鑰、每個人和每個供應商的花費；管理員加上 `?everyone=true`。

## 對外連線：哪些東西會離開你的伺服器

- 送往供應商的請求使用自己的 HTTP client：驗證 TLS，**絕不跟隨重新導向**（金鑰不會被轉送到重新導向指向的地方），也絕不使用環境變數裡的 proxy。
- `EGRESS_PROXY` 會改經由你指定的 proxy。`EGRESS_ALLOWED_HOSTS` 會限制只能連到某些主機。`EGRESS_CA_FILE` 會額外信任公司的 CA。
- 只允許 **https**。雲端供應商必須解析到公開位址。私有位址只給你網路內的供應商使用，純 http 只給勾選 **允許明文 HTTP** 的供應商。
- **link-local 和雲端 metadata 位址**（169.254.169.254、fd00:ec2::254）一律拒絕。每次請求前都會檢查位址，而且連線會直接連到檢查過的那個位址。
- 供應商金鑰絕不會寫進紀錄、稽核紀錄或任何回應，複製供應商時也絕不會一起複製（複本沒有金鑰，而且預設停用）。
- 提示和回答絕不會寫進紀錄。

## 疑難排解

### Test connection 說金鑰被拒絕

供應商回應 HTTP 401 或 403。請到供應商的網站檢查金鑰。Anthropic 的組織層級金鑰需要 `anthropic-workspace-id` 標頭。Azure 的金鑰必須屬於 base URL 裡的那個資源。

### 502 provider_auth_failed

供應商拒絕了 Forgeyard 給它的金鑰。Forgeyard 絕不會把它當成 401 傳下去，否則用戶端會以為是自己的金鑰有問題。請管理員修正供應商的金鑰。

### 502 provider_blocked

請求在送出之前就被對外連線規則拒絕了：base URL 是 http、不在 `EGRESS_ALLOWED_HOSTS` 裡，或解析到私有、link-local 或 metadata 位址。錯誤訊息會說明是哪一個。

### 模型出現在 Provider models 上，卻回應找不到

那是裡面沒有本機目標的供應商模型，而金鑰的雲端設定不是 **本機優先，也能直接用雲端模型**。對這種金鑰來說，這些模型就和不存在的名稱一樣「找不到」。

### 請求沒有溢出

依序檢查：金鑰的雲端設定（**只用本機** 永遠不會溢出）；路由的 **僅本機**；請求的 `X-Forgeyard-Local-Only`；以及原因。400、送出後逾時、或回答已經開始，都不會溢出。「忙碌」只計算經由這台伺服器、相對於部署 *Concurrent requests* 的請求數。

### 402 budget_exhausted 或 budget_unpriced

每月預算讓請求無法送到任何能服務它的供應商，而且也沒有本機副本能服務。訊息和 `budget` 物件會說明是哪個預算（`key`、`person` 或 `provider`）、花了多少，以及何時重設。可以調高預算（在 **API 金鑰**、**用量 → 費用** 或供應商頁面）、等到月底，或啟動一個本機副本。`budget_unpriced`：模型沒有價格，請管理員在供應商頁面設定。

### 請求送到雲端的次數比預期多

每個副本都達到了它的 *Concurrent requests*。可以調高這個值（如果推論引擎和記憶體允許）、增加副本，或把 **等待空出本機位置** 設成幾百毫秒。`X-Forgeyard-Spilled` 和用量（**本機或雲端**）會顯示溢出的次數和原因。
