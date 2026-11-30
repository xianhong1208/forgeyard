# 通知

有狀況需要人處理時，Forgeyard 可以送出訊息：送到 Discord、Slack 或 Microsoft Teams 頻道、Telegram 聊天室、LINE、
電子郵件、你自己的 Webhook、ntfy 或 PagerDuty。管理員在帳號選單的 **通知** 設定。[English](../notifications.md)

## 運作方式

- 一個 **通知管道** 就是訊息要送去的一個地方：一個 Discord 頻道、一個 Telegram 聊天室、一份電子郵件收件人清單。
  需要幾個就加幾個，種類不限；每個通知管道可以各自選擇英文或繁體中文。
- 通知管道傳送時需要的資料（Webhook 網址、機器人權杖、密碼、簽章密鑰）會用伺服器的密鑰加密儲存，之後不再顯示：
  主控台只顯示最後四個字元，或只顯示「已設定」。這些資料不會寫進伺服器的紀錄檔、稽核紀錄或送出紀錄。
- 在通知管道上按 **送出測試訊息**，會立刻送出一則測試訊息，並顯示對方的回應。已關閉的通知管道也可以測試，
  方便開啟前先確認。
- **送出紀錄** 保留 30 天內的每一則訊息：什麼時候、送到哪個通知管道、有沒有送達；沒送達時也會列出對方的回應。
- 還沒有任何通知管道時，什麼都不會送出。

### 訊息沒送到時

- 對方的服務停擺、太慢、連不到或回應 5xx 時，10 秒後會再試一次，之後間隔越拉越長，最長 15 分鐘一次。對方要求放慢
  （HTTP 429）時，會依對方指定的時間再試。訊息建立後過了 24 小時仍然失敗，就會放棄。
- 對方拒收這則訊息本身時（Webhook 已刪除、權杖錯誤、聊天室不存在，也就是 HTTP 4xx），不會再試。通知管道會一直顯示這個錯誤，
  直到有訊息成功送出為止。
- Forgeyard 絕不跟隨轉址：Webhook 網址裡含有權杖，轉址可能把權杖送到別的地方。
- 每個通知管道每分鐘最多送出固定的則數，比對方服務自己的上限低（請見[限制與費用](#limits-and-cost)）。超過的訊息會排隊等候。
- 對方第一次回應得太慢時，同一則訊息可能會收到兩次。PagerDuty、LINE 和 Webhook 兩次收到的 ID 相同，可以自行丟掉重複的那則。

### 通知管道可以使用哪些位址

通知管道遵循和雲端供應商相同的規則：只能用 https，而且只能連到公開位址。如果是自己架的 ntfy、Webhook 接收端，
或區網內的郵件轉送伺服器，請勾選 **在你的網路內**：這樣就可以使用私有位址和一般 http。鏈路本機位址與雲端中繼資料位址
一律拒絕。`EGRESS_PROXY`、`EGRESS_ALLOWED_HOSTS` 和 `EGRESS_CA_FILE` 適用於所有通知管道（[參考資料](reference.md#server-settings)）；
電子郵件不會經過 `EGRESS_PROXY`，因為那是 HTTP 代理伺服器。

## 警示

伺服器每 15 秒檢查一次目前有哪些狀況，狀況開始時（**警示中**）和結束時（**已解除**）各送出一則訊息。
**通知** → **事件** 會列出目前的警示，以及每種事件和它的設定。

- 警示觸發前會先等一段時間（機器離線 2 分鐘、GPU 過熱 5 分鐘），短暫的狀況不會送出訊息。伺服器自己啟動時也算在內：
  在 agent 重新連上之前，每台機器都會顯示離線，所以等待時間最早從啟動後 3 分鐘才開始計算，伺服器重新啟動後 agent
  連回來時不會送出任何訊息。
- 持續中的 **錯誤** 每 24 小時會再送一次；警告和提示不會重送。
- 警示存在資料庫裡：重新啟動後不會重複送出，也不會遺漏。
- 只要有開啟的通知管道，設定健康檢查就會每分鐘在背景執行一次，不必有人打開主控台，它找到的錯誤也會送出。
- 沒有開啟任何通知管道時，伺服器不會檢查任何事件，閘道也不會為警示計數。

### 事件種類

| 種類 | 觸發條件 | 預設 |
|---|---|---|
| 機器離線 | 2 分鐘（門檻）沒有收到心跳；上面有副本時算是錯誤 | 開啟 |
| GPU 無法開啟 | 機器上的新程式打不開它的 GPU | 開啟 |
| GPU 有變動 | 機器的 GPU 有新增、被移除，或正等著允許使用 | 開啟 |
| agent 版本過舊 | 有 agent 的版本比伺服器舊（每次更新後都會觸發） | 關閉 |
| GPU 溫度 | 連續 5 分鐘達 90 °C（門檻）以上；連續 5 分鐘低於 85 °C 時解除 | 開啟 |
| 部署一直失敗 | 副本在退避中，且 15 分鐘內重新啟動 3 次（門檻），或副本已經永久失敗；所有副本正常運作 5 分鐘後解除 | 開啟 |
| 部署無法放置 | 副本超過 15 分鐘都找不到機器可以放置 | 開啟 |
| 喚醒太慢 | 喚醒花的時間超過前一次啟動的兩倍 | 關閉 |
| 模型快取快滿了 | 機器上放模型快取的磁碟剩不到 10% | 開啟 |
| 預算已用 80% ／已用完 | 金鑰、使用者、團隊或供應商用掉這個月預算的 80%／100%；每月一次，不送解除訊息 | 開啟 |
| 供應商出錯 | 5 分鐘內送到某個供應商的請求至少 20 個，且有 20%（門檻）失敗；連續 10 分鐘低於 5% 時解除 | 開啟 |
| /v1 錯誤率 | 5 分鐘內的 `/v1` 請求至少 50 個，且有 10%（門檻）回應 5xx；連續 10 分鐘低於 2% 時解除 | 開啟 |
| 設定健康檢查的錯誤 | 其他所有設定健康檢查的錯誤，每個檢查結果一則警示 | 開啟 |
| 設定健康檢查的警告 | 其他所有設定健康檢查的警告 | 關閉 |
| 通知管道失敗 | 某個通知管道的訊息已經失敗一小時；會送到其他通知管道 | 開啟 |

每種事件都可以開啟或關閉、調整門檻（有門檻的話），並送到你勾選的通知管道（一種事件可以送到好幾個通知管道；
新增的通知管道會接收所有開啟的事件）。

### 合併、勿擾時段與靜音

- **合併**：同一種事件要送到同一個通知管道的訊息，前後 30 秒內的會合併成一則（「警示（3 則）：機器離線」）：網路中斷讓
  八台機器同時離線，也只會收到一則訊息。第一則會等 30 秒，讓其他訊息一起送出。PagerDuty 和 Webhook 則是每則警示各送一則。
- **狀態反覆變動**：一小時內觸發又解除達 4 次的警示，會送出一則說明，之後在狀態穩定 15 分鐘之前都不再送出，穩定後再告知目前的狀態。
- **靜音**：在警示清單裡可以把某則警示靜音 1 小時、8 小時或 1 天。它仍然留在清單上；這段時間不會送出它的訊息，但如果通知管道已經
  收過它的警示，解除時仍會送出解除訊息（讓 PagerDuty 的事件能關閉）。靜音結束時如果仍在發生，就會在那時送出。
- **勿擾時段**：每個通知管道可以設定每天一段勿擾時段（例如 22:00 到 07:00，時區是設定時所用瀏覽器的時區）。這段時間內的
  警告和提示會等到時段結束，再合併成一則摘要，說明每則警示當時的狀態；錯誤仍會立刻送出。

## Discord

1. 在 Discord 頻道裡：**編輯頻道** → **整合** → **Webhook** → **新 Webhook**。
2. 取個名稱（例如 *Forgeyard*），按 **複製 Webhook 網址**。
3. 在 Forgeyard：**新增通知管道** → **Discord**，把網址貼到 **Webhook 網址**。

訊息不會標記任何人：不會通知 `@everyone` 或任何身分組。Discord 每則訊息最多 2,000 個字元；Forgeyard 對同一個 Webhook
每分鐘最多送 20 則。免費。

## Slack

1. 在你的工作區建立一個 Slack App（**api.slack.com/apps** → **Create New App** → **From scratch**）。
2. **Incoming Webhooks** → 開啟 → **Add New Webhook to Workspace** → 選擇頻道。
3. 把網址（`https://hooks.slack.com/services/…`）複製到 **Webhook 網址**。

Slack 每個 Webhook 大約每秒一則；Forgeyard 每分鐘最多送 50 則。免費；Slack 的免費方案會限制一個工作區可以安裝的 App 數量。

## Microsoft Teams

Teams 的 Office 365 連接器已在 2026 年 5 月停用，現在只有 **工作流程（Workflows）** 的 Webhook 能用。

1. 在 Teams 頻道裡：**…** → **工作流程** → 範本 **Send webhook alerts to a channel**。
2. 選擇團隊和頻道，儲存後複製它顯示的網址。
3. 在 Forgeyard：**Microsoft Teams**，把網址貼到 **工作流程網址**。這個網址很長，裡面含有簽章，請妥善保密。

工作流程屬於建立它的人：請加上共同擁有者，否則那個人離職後工作流程就會停止。訊息是 Adaptive Card，最大 28 KB；
Teams 會限制每秒超過 4 次的請求，Forgeyard 每分鐘最多送 60 則。包含在 Microsoft 365 裡。

## Telegram

1. 在 Telegram 找 **@BotFather**：輸入 `/newbot`，取好名稱，把權杖（`123456789:AA…`）複製到 **機器人權杖**。
2. 把機器人加進群組，或直接跟它開啟對話，傳一則訊息給它。
3. 找出聊天室 ID：用瀏覽器開啟 `https://api.telegram.org/bot<token>/getUpdates`，複製 `chat.id`。群組的 ID 以 `-` 開頭；
   公開頻道可以寫成 `@名稱`。

訊息是純文字，最多 4,096 個字元。Telegram 每個聊天室大約每秒一則、每個群組每分鐘 20 則；Forgeyard 每分鐘最多送 15 則。免費。

## LINE

LINE Notify 已在 2025 年 3 月 31 日結束服務。Forgeyard 改用你建立的 LINE 官方帳號的 **Messaging API** 傳送。

1. 建立 LINE 官方帳號，再到 **LINE Developers** 為它建立一個 **Messaging API** channel。
2. 在 channel 的 **Messaging API** 分頁發行 **Channel access token (long-lived)**，複製下來。
3. 每個要收訊息的人都要把這個官方帳號加為好友。你自己的使用者 ID 在 channel 的 **Basic settings** 分頁（`U` 加上 32 個字元）。
   在 **LINE 使用者 ID** 一行填一個。

每則訊息送給每一個人，都會算進帳號的每月則數：三位收件人，每次警示就用掉三則。目前還不支援群組（LINE 只把群組 ID
提供給 Webhook）。則數用完後，LINE 會拒收訊息直到下個月，送出紀錄裡也會註明。Forgeyard 每分鐘最多送 30 則。
台灣自 2026 年 11 月 1 日起的價格（未稅）：

| 方案 | 每月費用 | 內含則數 | 超過的則數 |
|---|---|---|---|
| 輕用量 | NT$0 | 200 | 無法加購 |
| 中用量 | NT$1,000 | 3,000 | 無法加購 |
| 高用量 | NT$1,400 | 6,000 | 每則 NT$0.2 |

## 電子郵件（SMTP）

任何能用帳號密碼登入的郵件伺服器都可以：

- **加密方式**：STARTTLS（通常是 587 連接埠），或從第一個位元組就加密的 TLS（通常是 465 連接埠）。會依伺服器名稱檢查它的憑證。
  **不加密** 只能用在你網路內的轉送伺服器。
- **帳號** 和 **密碼**：不需要登入的轉送伺服器兩個都留空。
- **寄件人**，以及 **收件人**：一行一個地址，最多 20 個。

信件主旨就是警示的第一行。Forgeyard 對同一個通知管道每分鐘最多寄 20 封。

- **Gmail**：使用 `smtp.gmail.com`、587 連接埠、STARTTLS，以及 **應用程式密碼**（帳號必須先開啟兩步驟驗證）。Google 會限制
  個人帳號每天可以寄出的數量。
- **Microsoft 365**：Exchange Online 自 2026 年 12 月底起，預設會關閉既有租用戶以密碼登入 SMTP（Basic 驗證的 SMTP AUTH）；
  管理員可以針對單一信箱重新開啟。長久之計是使用轉送伺服器：公司自己的郵件轉送伺服器（在網路內通常不需要登入）、
  Microsoft 的 High Volume Email，或任何 SMTP 寄信服務。
- 目前還不支援用 OAuth（不需密碼）登入。

## Webhook

每則訊息，Forgeyard 都會用 JSON `POST` 送到你自己的接收端，並用你選的密鑰簽章。

1. **接收端網址**：接收端的 https 位址（只有在你的網路內才能用一般 http）。
2. **簽章密鑰**：至少 16 個字元，也要提供給接收端。
3. **額外標頭**（選填）：一行一個 `名稱: 值`，例如接收端需要的 `Authorization` 標頭。標頭的值會和簽章密鑰一樣加密儲存。

每個請求都帶有 `Content-Type: application/json` 和簽章標頭（請見[驗證 Webhook 的簽章](#check-a-webhooks-signature)）。內容如下：

```json
{"schema": 1, "id": "3f9c…:notify:42", "kind": "test", "state": "test", "severity": "info",
 "scope": null, "title": "[Forgeyard] Test message: channel ops-hook",
 "text": "This is a test message from forgeyard.example.org: if you can read it, this channel works.",
 "facts": {}, "url": "https://forgeyard.example.org/notifications", "at": "2026-11-30T10:05:00.000000Z"}
```

- 同一則訊息重送時 `id` 不變：已經收過的就丟掉。
- `state` 是 `firing`、`resolved` 或 `test`；`severity` 是 `error`、`warning` 或 `info`。
- 警示訊息會帶有它的 `kind`（例如 `machine.offline`）、`scope`（`machine:3`）和 `facts`（名稱、數量、時間）。每則警示
  各自一則訊息：Webhook 不會收到合併的訊息，也不會收到勿擾時段的摘要。
- 回應任何 2xx 即可。408 和 429 以外的 4xx 代表「這則不要再送了」。

Forgeyard 對同一個 Webhook 每分鐘最多送 120 則。

## ntfy

1. 在 **ntfy.sh** 或自己架的 ntfy 伺服器上選一個主題，並在 ntfy App 裡訂閱。
2. **伺服器**：`https://ntfy.sh` 或你自己的；**主題**：主題名稱。
3. **存取權杖**：主題需要時才填。

在 ntfy.sh 上，知道主題名稱的人都看得到內容：請取一個別人猜不到的名稱，或替主題加上保護並使用權杖。錯誤以優先順序 5（緊急）送出，
警告是 3，一般資訊是 2。ntfy.sh 會限制每個訪客可以送出的則數；Forgeyard 每分鐘最多送 10 則。免費，ntfy.sh 另有付費方案。

## PagerDuty

1. 在 PagerDuty：服務 → **Integrations** → **Add an integration** → **Events API V2**。
2. 把 **Integration Key** 複製到 **整合金鑰**。
3. 帳號在歐盟區的話，把（進階裡的）**API 位址** 改成 `https://events.eu.pagerduty.com/v2/enqueue`。

警示會開立一個事件（錯誤為 *critical*，警告為 *warning*）；警示解除的訊息會把事件關閉。同一個警示的每則訊息都帶相同的
`dedup_key`，所以重複送出只會更新原本的事件，不會再開新的。測試訊息會開立一個事件後立刻解除。送太多時 PagerDuty 會放慢接收；
Forgeyard 每分鐘最多送 60 則。傳送本身免費，費用依 PagerDuty 的方案而定。

## 限制與費用

| 通知管道 | Forgeyard 加密儲存的資料 | 訊息長度上限 | Forgeyard 每分鐘最多送出 | 費用 |
|---|---|---|---|---|
| Discord | Webhook 網址 | 2,000 個字元 | 20 則 | 免費 |
| Slack | Webhook 網址 | 4,000 個字元 | 50 則 | 免費 |
| Microsoft Teams | 工作流程網址 | 28 KB | 60 則 | 包含在 Microsoft 365 |
| Telegram | 機器人權杖 | 4,096 個字元 | 15 則 | 免費 |
| LINE | Channel access token | 5,000 個字元 | 30 則 | 每月則數，[價格](#line) |
| 電子郵件 | 密碼 | — | 20 封 | 依你的郵件服務 |
| Webhook | 簽章密鑰、標頭的值 | — | 120 則 | 免費 |
| ntfy | 存取權杖 | 3,500 個字元 | 10 則 | 免費，ntfy.sh 另有付費方案 |
| PagerDuty | 整合金鑰 | 1,024 個字元（標題） | 60 則 | 依你的 PagerDuty 方案 |

每分鐘的則數是 Forgeyard 自己訂的，都低於各服務公布的上限。超過長度的訊息會被截斷，結尾加上「…」。

## 驗證 Webhook 的簽章

每個 Webhook 請求都帶有兩個標頭：

- `X-Forgeyard-Timestamp`：送出的時間，以 Unix 秒數表示；
- `X-Forgeyard-Signature`：`sha256=` 加上十六進位的 HMAC-SHA256，用你的簽章密鑰，對「時間戳記、一個點、原始內容」計算。

信任一個請求之前，兩者都要檢查：對收到的原始位元組（解析 JSON 之前）計算 HMAC，用固定時間的方式比對，並拒絕與你的時鐘
相差超過 5 分鐘的時間戳記。企業版的紀錄匯出也用同樣的方式替 Webhook 簽章。

```python
import hashlib
import hmac
import time


def verified(secret: str, headers: dict, body: bytes, tolerance: int = 300) -> bool:
    stamp = headers.get("X-Forgeyard-Timestamp", "")
    sent = headers.get("X-Forgeyard-Signature", "")
    if not stamp.isdigit() or abs(time.time() - int(stamp)) > tolerance:
        return False
    mac = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(sent, "sha256=" + mac)
```

測試接收端時：密鑰 `fy-test-secret-0123456789abcdef`、時間戳記 `1764460800`、內容 `{"schema":1,"kind":"test"}`，
得到的簽章應該是

```text
sha256=926f0905b24f40364515db642c9f4091306f5fae3410aecc1b0048ebfdc46f57
```

## 伺服器本身停擺時

通知是由伺服器送出的：伺服器停了，就什麼都不會送。有兩種方法可以從外部發現，兩種都能免費自己架設。
能用心跳偵測就用心跳偵測：伺服器還能回應 HTTP、背景工作卻已經停了的情況，它也抓得到。

### 心跳偵測

在 **通知 → 通知管道 → 心跳偵測** 貼上外部監控服務的偵測網址。Forgeyard 每 60 秒對它送出一次 `GET`，
呼叫一停，外部服務就會透過它自己的管道通知你。只有在下列情況都成立時才會送出呼叫：

- 伺服器的每個背景迴圈都還在執行（機器連線狀態、用量、警示、送出通知的程式、休眠與自動擴充，以及擴充功能的工作）；
- 警示判斷和通知送出程式在最近 2 分鐘內都各自完成過一輪（包括讀寫資料庫）。

所以伺服器停了、卡在資料庫，或少了某個背景迴圈，即使網頁還打得開，也會停止呼叫。頁面上會顯示上次呼叫的時間；
沒有送出時，也會說明原因。偵測網址就是這個監控項目的金鑰，所以會加密儲存，之後不再顯示，只顯示主機和最後四個字元。
它和通知管道一樣受對外連線規則限制：只能用 https 和公開位址；監控服務在區網內的話，請勾選 **在你的網路內**。
呼叫失敗不會重試，等下一分鐘再送。沒有設定網址時，什麼都不會送。

可以接收這種呼叫的服務：

- **Healthchecks**（[healthchecks.io](https://healthchecks.io)，20 個監控項目內免費；也可以
  [自己架設](https://github.com/healthchecks/healthchecks)，BSD-3 授權）：新增一個監控項目，週期設 1 分鐘、
  寬限時間設 2 到 3 分鐘，再貼上它的偵測網址（`https://hc-ping.com/<uuid>`）。
- **Uptime Kuma**（[自己架設](https://github.com/louislam/uptime-kuma)，MIT 授權）：新增類型為 **Push** 的監控，
  心跳間隔設 60 秒、重試 2 到 3 次，再貼上它的 Push 網址
  （`https://kuma.example.org/api/push/<token>?status=up&msg=OK&ping=`）。在區網內用 http 的話，請勾選
  **在你的網路內**。
- **Better Stack** 等其他心跳監控服務的用法相同：一個預期固定週期收到請求的網址。

外部監控服務請架在 Forgeyard 以外的機器上：和它在同一台主機上的話，會跟著一起停擺。

### 從外部檢查 /api/health

任何上線監控服務都可以定期查詢 `GET /api/health`。它不需要登入，只要伺服器還能回應 HTTP，就會回應
`{"ok": true, "version": …}`。背景迴圈停了的伺服器它抓不到（心跳偵測抓得到），所以請和心跳偵測一起用，
或用在監控服務連不到這台伺服器的時候。
