# Forgeyard 運作細節

每個部分的設計與行為，給認真營運或開發 Forgeyard 的人。要安裝和使用，請先看[使用指南](guide/zh-TW/README.md)。[English](design.md)

## 機器

每台機器跑 **Forgeyard agent**（同一個 repo，`python -m forgeyard agent`）。由 agent 主動連到 server，
server 不需要能連到機器。

1. admin 在 **Machines → Add a machine** 取得**一次性加入 token**（只能用一次、15 分鐘內有效、只顯示一次、
   伺服器只存雜湊），有三種用法：單行安裝（server 提供的 `install.sh`：裝上與 server 同版本的 agent、寫好
   `/etc/forgeyard/agent.toml`、建立 `KillMode=process` 的 systemd 服務）、agent 的 Docker 映像檔
   （`Dockerfile.agent`，每個版本都會發布，見[容器映像檔](#容器映像檔)），或在 Forgeyard 目錄裡搭配設定檔執行。見[使用指南](guide/zh-TW/quick-start.md#3-add-a-machine)。
2. 不論哪種方式，agent 加入的流程都一樣，例如在 Forgeyard 目錄裡：

   ```bash
   uv run --no-sync python -m forgeyard agent --server https://<server>:7860 --join-token fyj_… \
       --ca-fingerprint sha256:…
   ```

   agent 先下載 server 的 CA，指紋不符就拒絕；之後 `https://` 與 `wss://` 都**只信任這個 CA**（不用系統的清單），
   所以中間人會被拒絕。接著 agent 產生**這台機器的金鑰對**，用 token 換得 server 保存它的公鑰（1.7.1，見
   [機器身分](#機器身分金鑰對171466)）。私鑰留在 state 目錄（root 時是 `/var/lib/forgeyard-agent`，
   否則 `~/.local/state/forgeyard-agent`；可用 `--state-dir` 指定），權限 0600。
   之後啟動不需要 token：`python -m forgeyard agent`。
3. agent 以簽署過的一次性挑戰值（1.7.1 之前是 `Authorization: Bearer <credential>`）開 WebSocket 到 `/agent/v1/stream`，先送完整 inventory，之後每 10 秒
   送一次 heartbeat，只帶會變的值（可用／已用記憶體、使用率、溫度；1.6.9 起另有無法修正的 ECC 錯誤、記憶體列重新對應與新的 NVIDIA Xid 錯誤）。硬體有變動時再送一次完整 inventory。

- **Inventory：** NVIDIA 用 NVML（`nvidia-ml-py`）：型號、UUID、compute capability 當作 `arch`（`8.0`）、記憶體、
  driver。AMD 用 ROCm 附的 `amdsmi` 函式庫，沒有時退回 `amd-smi` CLI，再退回 `rocm-smi`；`arch` 是 gfx target
  （`gfx1100`、`gfx1151`）。Strix Halo 這類 APU 會標示 **unified memory**，大小取 VRAM carve-out 與 GTT 中較大者（`detail.pool`）。
  GTT 是系統記憶體，所以排程器把這種卡和 RAM 那一筆當成同一個記憶體池（1.4.5、#166：`placement.shares_ram`）；carve-out 不在 MemTotal 裡，分開計算。
  CPU 與系統記憶體一定會列成一筆。某個 collector 找不到東西時會說明原因，不會讓 agent 停掉。這些都是唯讀查詢：
  不配置 GPU 記憶體，也不碰執行中的行程。
- **`python -m forgeyard agent inventory [--json] [--raw]`** 不加入 server，只印出 agent 偵測到的硬體。
- **上線／離線：** 30 秒沒收到任何訊息，server 就把機器標成離線。這是 server 每 2 秒自己檢查一次，所以拔網路線
  或 agent 卡住、TCP 連線看起來還在時也抓得到。agent 會自己重連，指數退避加隨機抖動，最長 15 秒。
- **撤銷與移除**（admin）：憑據立即失效，開著的連線也立刻被關掉（agent 會結束）。登入的人都能看 Machines 頁，
  只有 admin 能新增、撤銷、移除機器。建立 token、加入、被拒絕的加入、撤銷與移除都記在稽核紀錄。
- **傳輸：** `wss://`，用釘選的 CA（存在 state 目錄的 `server-ca.pem`）驗證。用一般 HTTP 加入的 agent（1.0）
  執行一次 `python -m forgeyard agent trust --server https://<server>:7860 --ca-fingerprint sha256:…` 即可切換，
  機器憑據不變；在那之前它會一直離線，log 會說明該怎麼做。`--ca-file` 改為釘選你自己的 CA 檔（公司 CA、TLS proxy）。
  Host 檢查對 agent 也適用：agent 若用名稱而不是 IP
  連 server，該名稱要列在 `ALLOWED_HOSTS`（或設為 `PUBLIC_URL`）。agent 端點永遠不接受瀏覽器的 session cookie，
  且拒絕任何帶 `Origin` 標頭的請求。
- **模擬 inventory**（只供開發與測試）：`--simulate-inventory nvidia-a100x8 | nvidia-rtx4090x2 | amd-gfx1151-apu |
  <file.json>` 用 fixture 取代真實硬體。必須同時設 `FORGEYARD_AGENT_SIMULATION=1` 才能用，server 會把這種機器標成
  *simulated inventory*。

### 機器身分：金鑰對（1.7.1，#466）

1.7.1 之前，機器用 bearer 憑據證明身分：server 以 SHA-256 保存的隨機密碼，agent 每次連線都會送出。誰複製了
`credential.json`（從備份、映像檔、支援用的打包檔），誰就是那台機器。現在身分是 **Ed25519 金鑰對**：秘密不會經過網路，
錄下來的連線無法重用，server 也不保存任何秘密。

成熟的 agent 怎麼做，我們採用了什麼：

- **GitHub Actions 自架 runner。** `config.sh` 產生 RSA 金鑰對，把公鑰登記到服務端，私鑰留在 runner 旁邊
  （`.credentials_rsaparams`）。之後 runner 用這把金鑰簽署的 JWT client assertion（RFC 7523）換取短效的 OAuth access
  token。採用：加入時登記公鑰；其他連線用經金鑰驗證的工作階段發出的**短效 token**。
- **Tailscale。** 每個節點自己產生 node key，私鑰不離開節點，控制伺服器只有公鑰。採用：server 只保存公鑰；每次加入都產生新金鑰。
- **SSH 公鑰驗證。** 用戶端簽署的資料包含這條連線的 session identifier，所以簽章拿到別的連線或伺服器都沒有用。
  採用：agent 簽署 **server 給的一次性 nonce**，連同**它連線的主機名稱**和 nonce 的時間。

協定：

- **金鑰：** state 目錄裡的 `identity.key`（PKCS #8 PEM，權限 0600）。公鑰以 32 個原始位元組的 base64url 傳送，存在
  `nodes.public_key`（唯一）。一台機器只會有金鑰或 bearer 憑據其中之一。`cryptography` 套件本來就是 agent 的相依套件
  （1.4.5 的副本 TLS 金鑰）。
- **加入：** agent 產生新的金鑰對，連同加入 token 送出 `public_key`。1.7.1 的 server 保存它並回 `credential: null`；
  較舊的 server 忽略這個欄位、照樣發憑據，agent 就保留憑據。
- **連線：** `POST /agent/v1/challenge` 回傳 `{nonce, issued_at}`（32 個隨機位元組，60 秒內有效、只能用一次；存在 server
  的記憶體裡，agent 的連線本來就在那裡）。agent 簽署 `forgeyard-agent-auth/1 \n 機器 id \n 主機 \n nonce \n issued_at`
  （`protocol.auth_message`；主機名稱小寫、不含預設 port），以 `Authorization: Forgeyard-Key node=…, nonce=…, ts=…, sig=…`
  開啟 stream。server 先把 nonce 用掉，再檢查時間、handshake 的 Host 標頭是否等於簽署的主機（轉送別台 server 挑戰值的
  server，拿到的是簽給它自己名稱的簽章），最後用那台機器的公鑰驗證簽章。任何一項不符，都和未知憑據一樣回 401；只有一種例外：簽章對 agent 說它連的主機（`host=…`）
  有效、對收到的 Host 標頭無效時，回 401 `host_mismatch` 並寫出兩個名稱，因為只有改寫 Host 標頭的 proxy 會造成這種情況。
- **Relay、上傳與 tunnel 請求**（`/agent/v1/relay…`、`image-upload`、`relay-send`、`image-send`、`tunnel`）以
  **工作階段 token**（`fys_…`，10 分鐘）作為 bearer。welcome 發第一個，之後 server 每 5 分鐘送一次 `session_token`
  換新的；只在記憶體保存雜湊值，撤銷機器時一併作廢。工作階段 token 永遠不能開 stream，所以從這些請求偷到的 token
  拿不到下一個。
- **升級：** 持有 bearer 憑據的 1.7.1 agent 產生金鑰對，用憑據連線，並在 hello 帶
  `agent_key: {public_key, nonce, issued_at, signature, host}`：一個和金鑰登入完全相同方式簽署的挑戰值。server 用和金鑰
  登入相同的程式檢查它，比對的是帶著這個 hello 的 handshake 的 Host 標頭，所以只有在同一條路徑上金鑰登入確實可行時才會
  登記金鑰。若前面有改寫 Host 標頭的 proxy，之後每次金鑰登入都會拿到 401，而憑據已經清掉，機器就會被鎖在外面，直到重新
  加入。檢查通過時，server 在處理 hello 的同一個交易裡保存公鑰、清掉 `credential_hash`，並在 welcome 回
  `agent_key: "registered"`；agent 接著把憑據從 `credential.json` 移除。檢查失敗時什麼都不改：welcome 寫出原因
  （`agent_key: "host_mismatch"` 加 `agent_key_detail`、`bad_signature`、`challenge_refused`、`no_proof`、
  `public_key_in_use`），agent 記進 log 並保留憑據，Setup health 的 `agent-bearer` 也寫出原因（Host 被改寫時列出兩個名稱）。如果那個 welcome 遺失，下一次 bearer 連線會拿到 401，agent 就改用金鑰試一次。較舊的 server
  會丟掉 `agent_key`、不會回 registered，所以 agent 在那裡會繼續用憑據。1.7.1 之前的 agent 不送金鑰，繼續用憑據。
  `AGENT_KEY_REQUIRED=true` 拒絕所有 bearer 憑據（stream、relay，以及沒帶金鑰的加入）；Setup health 的 `agent-bearer`
  會列出每台還有憑據的機器。
- **副本憑證：** 持有金鑰的機器，其 binding name（security/replica_tls.py）由公鑰推導，所以升級時會變一次。那次連線的
  welcome 已經帶著新名稱，agent 會立刻申請憑證。
- **不涵蓋：** 私鑰終究是檔案，複製整個 state 目錄仍會帶走身分（拒絕同一身分第二個 agent 的檢查，close code 4009，
  仍然保留）。把金鑰放進 TPM 不在 1.7.1 的範圍。降回 1.7.1 之前的 server，或還原機器升級之前的備份時，資料裡只有它的
  舊憑據：那台機器要重新加入。

## Workload

**workload** 是要在機器上跑的東西：**service**（一直跑到被停止，有健康檢查、會重新啟動）或 **task**（跑完就結束，
可重試、有時間上限）。每個 workload 有 1 到 16 個 **replica**，每個 replica 跑在一台機器上。模型部署以
workload（runtime 為 `model`）執行；微調（1.8）也會。

**應用程式離開 Forgeyard**（#88、#89）。使用者自己執行、不是模型的 workload 叫 *app*：1.4（#81）在 console 的 **Apps**，
用 `POST /api/workloads` 建立，可以公開在 `/x/`。Forgeyard 的重點是執行和管理模型，所以 1.4 把應用程式從 console 拿掉（頁面、範本、
金鑰的 *Apps at /x/* 設定、Playground 的視覺應用程式），其餘淘汰，並以 `Deprecation` 標頭、伺服器紀錄的警告和 Setup health 檢查告知。
**1.5.3 移除它們**（#89）：透過 `/api/workloads` 建立、公開、停止、啟動和刪除應用程式，`GET /api/workloads/templates`、`/x/`，以及
console 送到公開視覺應用程式的路由，從 1.5.3 起都回 **410 Gone**（1.6.0 也是；`forgeyard/removed.py`：code `apps_removed`，本文寫出版本和
指南的章節，帶 `Deprecation` 與 `Link` 標頭；`/x/` 保留 gateway 的錯誤格式），之後的某個 1.6.x 版改回 404。用 410 而不是 404，是為了讓還在呼叫的腳本
知道原因。migration `0019_remove_apps` 為每個剩下的應用程式寫一筆稽核紀錄（`workload.removed_in_upgrade`：不含環境變數值的 spec、
replica 跑在哪裡），每把能呼叫 `/x/` 的 API key 也寫一筆（`api_key.x_access_removed`），然後刪除應用程式，並刪除 `workloads.gateway`
以及 key 的 `workloads`、`workload_list`、`workloads_locked_by`。選擇刪除而不是封存：稽核紀錄本來就是管理員或稽核人員查變更的地方，
而且永久保留；封存表只會是一個已移除功能的半套副本。要回去，就用升級前的備份。agent 照平常的方式停止被移除的 replica（它們離開工作
清單），絕不強制終止。Setup health 在 30 天內說明移除了什麼（`apps-removed`），`forgeyard check-apps` 可以事先列出升級會移除什麼。
key 的請求如果還送 `workloads: "none"` 會照常接受；任何要求存取應用程式的值都會被拒絕（422 `apps_removed`）。讀取 workload 的 API
保留（`GET /api/workloads`、replica 的紀錄）：現在每個 workload 都屬於某個模型部署。舊的 console 連結（`/apps…`、1.3 的 `/workloads…`）
會打開模型的部署或 Machines。模型部署的 workload 只在 **Serving** 底下看得到，並透過它的部署停止、啟動和刪除（舊的
`/api/workloads/{id}/stop|start` 和 `DELETE` 回 410，並寫出那個部署）。workload 引擎本身保留：模型在上面執行，微調也會。spec：

```json
{"name": "web", "kind": "service",
 "runtime": {"type": "container", "image": "python:3.13-slim", "args": ["python", "-m", "http.server", "8000"]},
 "ports": [{"name": "http", "port": 8000}], "health": {"type": "http", "path": "/"},
 "resources": {"cpu": 1, "memory": "512Mi", "gpus": {"count": 0}}, "machine_id": null}
```

| 欄位 | 內容 |
|---|---|
| `runtime` | `{"type": "container", "image", "command"?, "args"?}`（Docker 或 Podman；`command` 取代 entrypoint）或 `{"type": "process", "command", "args"?, "workdir"?}` |
| `env` | 只有明確宣告的變數（見〈隔離〉） |
| `resources` | `cpu`（核心數）、`memory`（`4Gi`、`512Mi` 或位元組數）、`gpus`：`{"count": n}` 或 `{"indices": [2]}`（要先選機器），可加 `"vendor": "nvidia"/"amd"` |
| `ports` | service：`[{"name", "port"}]`。agent 從自己的範圍（預設 30000-32767）挑 **host port**，頁面上會顯示位址。行程要聽在這個 port：`$PORT`，或在參數裡寫 `${PORT}`／`${PORT_<NAME>}` |
| `health` | service：`{"type": "http" 或 "tcp", "port", "path", "interval", "timeout", "failure_threshold", "initial_delay", "start_period"}`。只顯示 healthy／unhealthy，不會因此重新啟動任何東西。`start_period` 內（第一次成功之前）的失敗不算 |
| `restart` | service：`always`（預設）、`on-failure`、`never`。重新啟動間隔 1、2、4… 秒，最多 60 秒 |
| `max_duration`、`retries`、`retry_backoff` | task：跑超過 `max_duration` 秒會被停止並判定失敗（不重試）；非 0 結束會重試 `retries` 次，間隔 `retry_backoff` 秒、每次加倍、最多 5 分鐘 |
| `replicas`、`machine_id` | 要幾份；指定一台機器，或 `null` 表示第一台有空間的線上機器 |

**放置（M2）：** 你選的機器，或依名稱排序第一台有空間的線上機器：有對應的 runtime、allowlist 裡有足夠的空閒 GPU、
spec 宣告的 CPU 與記憶體放得下（扣掉已在上面的 replica）。GPU 是**獨占**的：一張卡只給一個 replica。放不下的
replica 會停在 *pending* 並寫明原因，一有空間就自動放上去。workload 也可以宣告每張卡需要的記憶體（`gpus.vram`），
並和同樣宣告的 workload 共用卡（`gpus.share: vram`）；模型部署用 M3 的排程器（見「模型」）。

**權限：** admin 與 operator 可以建立、停止、啟動、刪除 workload，也能看輸出。登入的人都看得到清單、狀態與事件，
但看不到環境變數的值與輸出（可能含機密）。建立、停止、啟動、刪除都記在稽核紀錄。

**每台機器的 GPU allowlist：** admin 在 Machines 頁（**Change GPU access**）選這台機器上 Forgeyard 可以分配
哪些卡，預設全部。不在清單上的卡，不管 spec 怎麼寫都不會被分配，頁面會標成 *not for Forgeyard*。使用中的卡不能
從清單拿掉（先停掉那個 workload），每次修改都記在稽核紀錄，含修改前後。

### 隔離

- **空的環境變數。** 行程只拿到 `PATH`、`HOME`（自己的空目錄）、`LANG`、`USER`／`LOGNAME`、spec 宣告的
  `env`、GPU 與 port 變數，以及 `FORGEYARD_REPLICA`／`FORGEYARD_WORKLOAD`／`FORGEYARD_REPLICA_INDEX`。容器只拿到
  宣告的 `env`、GPU 變數與身分變數，其他由 image 提供。agent 自己的環境變數與主機的憑證絕不會傳給 workload。
  GPU 變數、`FORGEYARD_*`、`PORT*` 不能在 spec 裡宣告。
- **GPU（行程）：** `CUDA_VISIBLE_DEVICES` 與 `NVIDIA_VISIBLE_DEVICES` 放分配到的卡的 **UUID**（CUDA 預設依速度
  排序、nvidia-smi 依 PCI bus 排序，用編號可能指到另一張卡，UUID 不會），並設 `CUDA_DEVICE_ORDER=PCI_BUS_ID`。
  AMD：`ROCR_VISIBLE_DEVICES` 放 ROCr UUID（`GPU-<KFD unique_id>`，沒有時用編號），`HIP_VISIBLE_DEVICES` 放重新
  編號的 `0..n-1`。沒有 GPU 時每個清單都是空的（`NVIDIA_VISIBLE_DEVICES=void`），AMD 上行程也不會拿到裝置的
  群組，由核心擋住 `/dev/kfd`。NVIDIA 行程的隔離是「配合式」的（`/dev/nvidia*` 通常人人可讀）；容器才是強制的。
- **GPU（容器）：** `--gpus "device=<uuid>"`（NVIDIA Container Toolkit）或 CDI `--device nvidia.com/gpu=<uuid>`；
  AMD：`--device /dev/kfd` 加上分配到的那幾個 `/dev/dri/renderD*`。一定會設 `NVIDIA_VISIBLE_DEVICES`（沒 GPU 時
  為 `void`），因為 CUDA image 預設寫 `all`，而主機 Docker 的預設 runtime 若是 `nvidia`，不覆寫就會看到全部的卡。
- **預設不用 root 跑。** agent 以 root 執行時，行程 workload 以 `--workload-user`（無特權帳號，例如 `nobody` 或
  專用帳號）執行；沒設就拒絕執行行程 workload，Machines 頁會寫原因。agent 不是 root 時，行程以 agent 自己的身分
  執行。容器用引擎預設值，加上 `--security-opt no-new-privileges`，絕不用 `--privileged`；1.6.9 起 `/dev/shm` 設為 2 GiB（`--shm-size`；引擎用多張 GPU 時，預設的 64 MiB 不夠）。
- **資源限制。** 行程在自己的 process group。systemd 主機上、agent 為 root 時，放進有 `MemoryMax` 與 `CPUQuota`
  的 transient scope；否則只有 rlimit：不產生 core dump，沒有 GPU 的 workload 用位址空間上限限制記憶體（GPU
  runtime 會保留很大的位址空間）。這時 CPU 不會被限制，只在放置時計算。容器用 `--cpus` 與 `--memory`。
- **Port。** 容器的 port 只綁在一個位址：agent 連到 server 時用的本機位址（可用 `--bind-address` 改）。server 只會連到機器連線時所用的位址（或 `REPLICA_NETWORKS` 裡的位址），而且 port 必須在 agent 宣告的範圍內（1.6.5，`forgeyard/machines/replica_address.py`）：位址由 agent 回報，由 server 決定。
- **網路**（1.7，#461）。replica 容器不會加入引擎的預設網路：在那裡，主機上任何其他容器都能直接連到容器位址上的
  引擎 port，繞過金鑰守門員。Docker 上，所有 replica 都加入同一個 bridge `forgeyard-replicas`（不存在時由 agent
  建立），並關閉容器之間的連線（`com.docker.network.bridge.enable_icc=false`）；Docker 會隔開不同的自訂 bridge，所以
  其他網路上的容器也連不到。同名網路若允許容器互連，agent 不會加入，replica 啟動失敗並寫出原因。Podman 的 bridge
  沒有這個選項，所以每個 replica 有自己的網路，名稱與容器相同，設 `isolate=strict`（需要 netavark 1.7、Podman 4.6）
  與 label `forgeyard.agent`；replica 移除時一併移除，agent 啟動時也會移除沒有容器在用的自家網路。沒採用的做法：
  Docker 上每個 replica 一個網路（預設位址池大約只夠 30 個網路，主機上有 Compose 專案時更少，超過後 replica 會
  啟動失敗），以及 `--network none`（無法發布 port）。沒有 recipe 需要兩個容器互連：gateway 都經過守門員連到各
  replica。HIP 探測容器（#427）維持 `--network none`。舊版 agent 啟動的容器會留在預設網路，直到下次啟動；agent
  會接管它們，並對每一個寫一則警告 log（`owned()` 回報 `isolated`）。從 1.7.1（#469）起，這種 replica 的 status
  會帶 `default_network: true`，直到容器重新啟動；設定健康檢查和機器頁面會列出它的部署
  （`replicas-default-network`）。伺服器只把這件事記在記憶體裡：每個 agent 連線時都會送一次完整的 status。舊版 agent
  不送這個欄位，就什麼都不顯示；舊版伺服器會忽略這個欄位。
- **機器端的限制**（1.7.1，#468，`forgeyard/workloads/imagerules.py`）。機器可以在自己的 agent 設定裡列出它願意
  執行的映像檔（`[workloads] allowed_images`、`FORGEYARD_ALLOWED_IMAGES`、`--allowed-image`）：完整的映像檔名稱
  樣式與 digest。伺服器改不了，因為它只存在 agent 的設定裡。沒有清單時一律允許，和以前一樣。有清單時，不管伺服器
  送來什麼，agent 都會拒絕：映像檔不在清單裡的 replica（直接以 `failed` 結束、不再重試，附上原因與 status 的
  `code` `image_not_allowed`）、沒設 `allow_processes` 時的行程 workload（`process_not_allowed`）、這類映像檔的
  下載或轉送（「下載到…」、映像檔轉送、試用新版本），以及沒有證明清單內 digest 的上傳或複製映像檔（見下）。
  agent 在 hello 的 `runtime_info.limits` 回報限制（`{workloads, images, processes}`；1.7.1 以前的伺服器只保留
  它認得的 `runtime_info` 欄位，所以會丟掉）；伺服器按機器保存，機器頁面顯示，兩個排程器
  （`scheduler._runtime_problem`、`placement.runtime_problem`）會把會被拒絕的 variant 或 workload 排除在這台機器
  之外並寫出原因。伺服器讀不懂的項目會被丟掉，但清單本身保留，所以回報永遠不會比 agent 實際的限制寬鬆。
  `--no-workloads` 回報 `{"workloads": false}`：頁面顯示這台機器只回報硬體。
  - *比對方式。* 參照會依 Docker 的讀法正規化（`ubuntu` 即 `docker.io/library/ubuntu:latest`，`index.docker.io`
    即 `docker.io`，registry 主機名轉小寫）；樣式不正規化，必須寫出 registry（`vllm/*` 會在啟動時被拒絕）。
    glob 沿用 GitLab Runner 的 `allowed_images`（doublestar：`*` 與 `?` 只在一段路徑內，`**` 可跨段，整個參照
    都要符合）。GitLab 直接比對寫下的名稱，所以 `ruby:*` 對不到 `docker.io/library/ruby:3`；這裡先正規化參照、
    並要求完整樣式，避免這種歧義。Buildkite agent 用 `--allowed-repositories` 限制可 checkout 的 repository，
    是比對 repository URL 的正規表示式；這裡沒採用，因為漏了錨點或沒跳脫的點（`docker.io/vllm/.*` 也會符合
    `dockerXio/vllm/…`）會不聲不響地放行更多。digest 項目符合以該 digest 釘選的參照，不論名稱。空清單會在
    啟動時被拒絕（否則會被讀成「全部允許」）；最多 64 項。
  - *上傳的檔案*（`forgeyard/agent/workloads/archive.py`）。封存檔裡的名稱什麼也證明不了，所以上傳只比對
    digest，而且只用 agent 自己從轉給 `docker load` 的位元組算出來的 digest：每個成員串流經過時都算雜湊；
    `manifest.json` 指出每個映像檔的 config，它的雜湊就是映像檔 Id；`index.json` 與 `blobs/sha256/` 底下的
    blob 補上 manifest 與 index 的 digest，但只有 blob 的雜湊等於檔名時才算。檔案裡每個映像檔都要有清單內的
    digest。在那之前，tar 的結尾區塊會先扣住：Docker（classic 與 containerd 儲存）和 Podman 都會讀完整個 tar
    才載入，所以被拒絕的檔案永遠拿不到結尾，引擎在等待時就被停掉（`load()`），什麼都沒載入。gzip 檔透過解壓後
    的 tar 檢查，包含所有 gzip member（引擎會全部讀取），而且含有 tar 結尾的那個壓縮區塊與其後的一切都要等檢查完才轉出；有清單的機器
    會拒絕 bzip2、xz 與 zstd 檔（無法檢查）。
  - *不涵蓋的部分。* 機器上已經有的映像檔與正在執行的容器不受影響；行程 workload 的程式不是映像檔（所以有
    `allow_processes`）。清單限制的是能執行哪些映像檔，不是執行中的映像檔怎麼使用它拿到的模型、port 與 GPU。
- 能建立 workload 的人就能在機器上執行程式，所以只開放給 admin 與 operator。

### 期望狀態與 agent

server 為每台機器保存「應該在跑的 replica 完整清單」（spec 與 generation），在 agent 連上時與每次變動時送出
（`desired`）。agent 比對實際在跑的東西：停掉不要的、啟動缺少的、套用重新啟動／重試／時間上限規則，並回報每個
replica 的狀態（`status`）。它不會收到「啟動 X」這種指令，所以掉訊息、重連或 agent 重新啟動後都只是再收斂一次。

- **接管（adopt）：** agent 把每個 replica 記在 `<state dir>/replicas/`（pid、核心記錄的啟動時間與 boot id；
  容器名稱）。重新啟動後的 agent 會找到自己的行程（同一個 pid；pid 被別人重用也不會認錯）與容器（label
  `forgeyard.agent`、`forgeyard.replica`、`forgeyard.generation`），直接接管，不會重複啟動。收到 server 的第一份
  清單之前只觀察、不動作。**停掉 agent 不會停掉 workload**；要停請從 UI 停。
- **輸出：** 行程直接寫到 `<state dir>/logs/<replica>/output.log`，只保留最後 `--log-max-mb` MB（預設 10）；
  容器用引擎的 log driver，額度相同。詳細頁會即時顯示：瀏覽器每 2 秒問 server，server 透過 WebSocket 問 agent。
  replica 結束時，最後 100 行會存在 server 給頁面用。
- **協定：** 仍是第 1 版，以相容方式擴充。agent 在 `hello` 列出 `features: ["workloads"]`，server 在 `welcome`
  回覆自己的；雙方都有時才會傳 `desired`、`status`、`logs_request`／`logs`。M1 的 agent 照常運作（只是不會被
  派工作）；M2 的 agent 連到 M1 的 server 只回報硬體。
- **agent 選項：** `--workload-user`、`--work-dir`（每個行程 replica 一個目錄；預設在 state 目錄旁邊，不在裡面）、
  `--port-range`（30000-32767）、`--bind-address`、`--container-engine auto|docker|podman|none|<path>`、
  `--limits auto|systemd|rlimit`、`--log-max-mb`、`--no-workloads`；模型用 `--model-cache DIR`、
  `--model-local-dir DIR`（可重複）與 `--allow-private-model-hosts`。`python -m forgeyard agent runtimes
  [--workload-user …]` 不加入 server，只印出這台機器能用哪些 runtime。

## 模型

**console 裡的兩個頁面**（1.4，#92）。**Serving**（`/serving`）是現在正在執行的：依種類分組的部署，加上 **Deploy a model**
（`/serving/deploy`）與每個部署的頁面（`/serving/<id>`，在 `/serving/<id>/edit` 修改）。**Models**（`/models`）是模型庫：
**Catalog**（預設：可以部署的模型，有 *Download to…* 與 Deploy）、**Engines**（配方：console 說*引擎*，API 和 YAML 檔案仍叫
*recipe*）與 **Sources**（只有 admin：GGUF 網址的主機、`local://` 目錄、Hugging Face 權杖）。選單是 Machines、Serving、Models、
Cloud、Playground、API keys、Usage、Users、Audit log，各頁編號 01 到 09。只有發布過的版本有過的網址會轉址：1.3 的
`/models/deployments/<id>[/edit]`、`/models/deploy`、`/models?tab=routes` 與 `?tab=deployments` 會打開 Serving；`?tab=catalog`
就是 Catalog；`/playground?tab=vision` 會打開 Playground 並選好第一個就緒的視覺模型（沒有時則打開它的選單）。只在 1.4 開發期間用過的分頁名稱（`?tab=serving`、`library`、`model-library`）不再支援。

**Serving → Deploy a model**：從目錄挑模型與引擎、設定參數，頁面在建立或下載任何東西之前，就顯示一個 replica 需要多少記憶體、
會放到哪裡。一個部署 = 一個 service workload 加一條 gateway 路由：程式用它的**模型名稱**從 `/v1` 呼叫
（見「Gateway 與 API key」）。部署頁顯示這個名稱、用量、每個 replica，並有一個直接檢查單一 replica 的小小 **Try it**。

- **加入模型**（admin），在 **Models → Add a model**（Catalog 分頁）有三種方式：
  - **Recommended（推薦清單）**：一份精選清單（[forgeyard/models/recommended.yaml](../forgeyard/models/recommended.yaml)，容易修改），
    都是能用內建配方跑的模型，分組：Qwen3（chat 0.6B 到 32B、兩個給 CPU 的 GGUF、Embedding 與 Reranker 0.6B / 4B）、
    其他開放 chat 模型（gpt-oss-20b、Gemma 4 E2B / E4B / 12B / 26B-A4B / 31B、Gemma 3 4B / 12B / 27B、Llama 3.2 3B 與 3.1 8B）、語音轉文字（faster-whisper 用的 Whisper small 與
    large-v3 turbo），以及 BGE-M3 與它的 reranker。每一項標示 task、建議的配方、大約下載量與一份需要多少記憶體。Gemma 3 與 Llama 是
    **gated**：需要一個已在 Hugging Face 接受授權條款的帳號的 token（Gemma 4 不需要）。**Vision** 群組（1.3）有給 vLLM 的 Qwen3-VL 2B / 4B / 8B，以及給 llama.cpp、附 projector 檔的 Qwen3-VL 2B / 8B GGUF。**Text to speech** 群組（1.3）有給 vLLM-Omni 的 Qwen3-TTS 0.6B / 1.7B CustomVoice、給 llama.cpp 的 Qwen3-TTS 1.7B GGUF 與 Chatterbox Turbo，以及給 speaches 的 Kokoro-82M；語音項目都固定到某個 commit、列出會說的語言，而本身沒寫授權的轉檔版本會標出它的來源（`license_from`），由 `scripts/check_recommended.py` 讀取來源的授權。**Video** 群組（1.3）有給 vLLM-Omni 的 Wan2.1-T2V-1.3B（固定在 A100 驗收所用的 commit）與 Wan2.2-TI2V-5B，都固定到某個 commit。**Images** 群組（1.3）有給 vLLM-Omni 的 Z-Image-Turbo、Stable Diffusion XL 與 FLUX.1-schnell，給 stable-diffusion.cpp、附文字編碼器與 VAE 的 GGUF 版 Z-Image-Turbo 與 FLUX.1-schnell，以及給 CPU 的 Stable Diffusion 1.5 GGUF；圖片項目都固定到某個 commit，GGUF 項目會寫出它的 `components`。FLUX.1-dev、SD-Turbo、SDXL-Turbo 與 SD3.5 因授權而不收。每一項都寫明**授權**，清單只收允許商業使用的授權（forgeyard/models/recommended.py 的 `ALLOWED_LICENSES`）：寬鬆授權（Apache-2.0、MIT、BSD）、OpenRAIL 類，以及條款允許商業使用的模型授權。Gemma 的條款（允許商業使用、有會延伸到使用者的禁止用途政策，Google 也保留限制違規使用的權利）與 Meta 的 Llama 3.1 / 3.2 社群授權（月活躍使用者 7 億以下可商用，須標示）留在清單上，標為 gated 並顯示授權；禁止商業使用的授權（CC-BY-NC、僅限研究）不能加入。BGE-M3 用的是 `refs/pr/130`，即 Hugging Face 官方轉出的
    safetensors 版本（main 分支只有 PyTorch 權重）。`python scripts/check_recommended.py` 會用 Forgeyard 自己的檢視與估算逐項對 Hugging Face 檢查。
  - **Search Hugging Face（搜尋）**：由 server 呼叫 `<HF_ENDPOINT>/api/models`（瀏覽器不會直接連 Hugging Face），可依 task 與格式
    （safetensors、GGUF、CTranslate2）篩選，依下載數排序（搜尋 rerank 時也會查 text classification，因為很多 reranker 被歸在那一類，並把名稱含 "rerank" 的排在前面），顯示下載數、按讚數、最後更新、是否 gated，以及 Hugging Face 有提供時的大小。
    結果快取 5 分鐘；每位 admin 每分鐘 30 次。沒有網路時頁面會說明，推薦清單（與直接輸入來源）照常可用。
  - **Enter a source（輸入來源）**，見下一點。

  選定模型後會先檢視它（見下一點），並顯示會用哪個配方、照配方預設值一份要保留多少記憶體（GPU 或 CPU；配方兩者都支援時可切換），
  以及**現在放得下**的機器，或為什麼哪裡都放不下；這些都在加入之前。
- **目錄**（admin）：加入 `hf://<org>/<name>`（可指定 revision；GGUF repo 可指定檔案）、允許主機上的 GGUF 網址，或允許目錄下的
  `local://<dir>`。模型**不下載就先檢視**：固定到哪個 commit、檔案與大小、`config.json`、safetensors header（參數量）或 GGUF
  header（用 HTTP range 讀）。gated repo 的 token 只用在這次檢視，不保存。admin 可以替模型加上各配方的引擎參數
  （Qwen3-Reranker 需要 vLLM 的 `--hf-overrides`）。
  檢視（1.3）也會讀出**授權**（card 的 `license`，"other" 時用 `license_name`，否則看 `license:` tag）、是否 **gated**，以及**文字以外能接受什麼**：有 `vision_config` 或圖片 token 是圖片，有 `audio_config` 是音訊，有影片 token 或 `video_preprocessor_config.json` 是影片（Omni 模型看 `thinker_config`）。GGUF repo 的 **projector 檔**（`mmproj-*.gguf`）不算模型選項：加入模型時一併選一個（預設 F16，其次 BF16、Q8_0、第一個；或不選），讀它的 `clip.has_vision_encoder` / `clip.has_audio_encoder`（在 llama.cpp 裡視覺代表圖片與影片），並和模型一起下載。1.3 之前加入的目錄項目沒有這些資訊：safetensors 視為未知（媒體照樣轉送，由引擎回應），GGUF 視為只有文字。
  **語音模型（1.3）：** Hugging Face 的 `text-to-speech` 對應 `tts` task。Qwen3-TTS 的層數來自它的 `talker_config`（寫出音訊編碼的語言模型；Omni 對話模型仍讀原本的設定），內建聲音來自 `talker_config.spk_id`；由 `model.onnx` 組成的 repo 是 `onnx` 格式（speaches 的 Kokoro 與 Piper；整個 repo 都下載，包括 README，因為 speaches 靠 card 決定怎麼執行），Piper 聲音的取樣率讀自它的 `config.json`。TTS 模型的 projector 是它的音訊解碼器，所以存成不接受任何媒體。
  **圖片模型（1.3）：** Hugging Face 的 `text-to-image` 對應 `image` task。有 `model_index.json` 的 repo 是新的 `diffusers` 格式：它的元件（值為 `[library, class]` 的項目）從 safetensors 檔頭讀出（參數量、bytes、dtype），下載 model_index.json 與各元件的目錄，每個元件只取一組權重（旁邊有 fp16 variant 時取一般檔案；頂層的檔案一律不下載，那裡的單檔 checkpoint 會讓下載量加倍），UNet 的 `sample_size` 決定原生尺寸（否則 1024）。以 `image` task 讀取的 GGUF 或 safetensors repo 是給 stable-diffusion.cpp 的模型：所選的檔案，加上旁邊依名稱找到或由呼叫者指定的檔案（`components`：`vae`、`llm`、`t5xxl`、`clip_l`、`clip_g`）；其中有文字編碼器時模型是分開的（`--diffusion-model`），否則是單一 checkpoint（`-m`）；原生尺寸由名稱判斷（Stable Diffusion 1.x 為 512），否則為 1024。

  **影片模型（1.3）：** Hugging Face 的 `text-to-video` 對應 `video` task。`model_index.json` 寫的是文字轉影片 pipeline（`WanPipeline`，或不是圖片轉影片的 `…VideoPipeline`）的 diffusers repo 是影片模型：元件和圖片一樣讀取，原生尺寸、每秒影格數與尺寸倍數則來自它的 VAE 與 transformer 設定：VAE 把 8 × 8 個像素（Wan2.2 的是 16 × 16，`scale_factor_spatial`）、transformer 再把 2 × 2 個這樣的格子打包成一個 token，所以 Wan2.1 以 16 fps 做 832x480、尺寸為 16 的倍數，Wan2.2-TI2V-5B（`expand_timesteps`）以 24 fps 做 1280x704、尺寸為 32 的倍數。1.5.5（#143）起，vLLM-Omni 0.32.0 能執行的圖片轉影片 pipeline（`WanImageToVideoPipeline`、`SanaImageToVideoPipeline`、`HunyuanVideo15ImageToVideoPipeline`）也是影片模型，`meta.video.image_input` 說明請求可以帶什麼：`optional`（Wan2.2-TI2V-5B）、`required`（這些 pipeline）或 `none`；沒有這個欄位的項目依它的 pipeline 類別判斷（forgeyard/models/videoinput.py）。
- **配方**是 YAML（[forgeyard/recipes](../forgeyard/recipes)）：task、格式、每個 task 的協定、參數、估算方法、health check，以及依硬體
  （廠商、NVIDIA compute capability 或 AMD gfx target、driver 版本）分的 **variant**；每個 variant 是固定版本的容器映像，或給沒有
  Docker 的 CPU 機器、由 agent 下載並以 SHA-256 檢查的固定版本執行檔。內建的映像以 **digest 釘選**，寫成
  `repo:tag@sha256:…`：agent 拉取並執行的是 digest，registry 上的 tag 被改掉也改變不了實際執行的東西；介面顯示 tag。
  要升級引擎：改 tag，執行 `uv run --no-sync python scripts/pin_images.py --write`（從 Docker Hub 或 GHCR 取得多架構 digest，
  並檢查每個 variant 宣稱的平台都在），再檢查 diff；不加 `--write` 則檢查每個 digest 是否仍對應它的 tag。內建映像少了 digest
  測試就會失敗。admin 可在 **Models → Engines** 加自訂配方（同樣建議寫 digest）。1.3 為配方加上：`media` 區塊（引擎在對話中接受什麼：`inputs` 為 image、audio、video，以及 `files`）、參數的 `advanced: true`（部署表單收合的 Advanced 區塊）、帶 `if_model` 的 `optional_args`（`mmproj`，或模型接受的某種媒體）與 `{mmproj_file}` 佔位符，估算的 `vision_overhead` / `video_overhead`、文字轉語音用的 `tts` 區塊（引擎能產生的格式與預設格式、串流方式、列出聲音的路徑、預設聲音、gateway 替它補上的請求欄位、能否說中日韓文），以及兩階段引擎用的估算 `codec_overhead` 與 `{gpu_util_main}` / `{gpu_util_codec}` 佔位符。配方新增參數之前建立的部署，會以該參數的預設值產生。內建：

  | 配方 | 服務 | 執行在 | 固定版本 |
  |---|---|---|---|
  | `vllm` | chat（safetensors） | NVIDIA、AMD | `vllm/vllm-openai:v0.35.0`（CUDA 13.0，driver ≥ 580）、`v0.32.0-cu129`（driver 575–579：vLLM 在 0.33 之後沒有再發布 `-cu129` 映像檔）、`vllm/vllm-openai-rocm:v0.35.0` |
  | `vllm-pooling` | embeddings、rerank | NVIDIA、AMD，預設共用 GPU | 同樣的映像，`--runner pooling` |
  | `llama-cpp` | chat（GGUF） | NVIDIA、AMD（Instinct 與 ROCm 映像有編譯的獨立顯示卡用 ROCm；APU 與其他 AMD GPU 用 Vulkan，只給 render node）、CPU（容器或行程） | `ghcr.io/ggml-org/llama.cpp:server-{cuda,rocm,vulkan}-v1.0.0-b12359-b1b770d` 與 `server-v1.0.0-b12359-b1b770d`（llama.cpp 1.0.0，1.3.1；之前是 b12242），行程用 release `b12359` |
  | `faster-whisper` | 語音轉文字 | NVIDIA、CPU，預設共用 GPU | `ghcr.io/speaches-ai/speaches:0.8.3-cuda` / `-cuda-12.4.1` / `-cpu` |
  | `speaches-tts`（1.3） | 文字轉語音（ONNX：Kokoro、Piper），英文 | 只用 CPU（容器）：即使在 CUDA 映像檔裡，ONNX Runtime 也是用 CPU 跑 Kokoro | speaches 的 CPU 映像 |
  | `vllm-omni-tts`（1.3） | 文字轉語音（safetensors：Qwen3-TTS） | NVIDIA，單張 GPU，預設共用 | `vllm/vllm-omni:v0.32.0`（CUDA 13.0，driver ≥ 580），`vllm serve <model> --omni` |
  | `vllm-omni-image`（1.3） | 圖片（diffusers pipeline） | NVIDIA，單張 GPU，預設共用 | 同樣的 `vllm/vllm-omni:v0.32.0` |
  | `vllm-omni-video`（1.3） | 影片（diffusers 文字轉影片 pipeline：Wan） | NVIDIA，單張 GPU，預設共用 | 同樣的 `vllm/vllm-omni:v0.32.0` |
  | `sd-cpp`（1.3） | 圖片（GGUF、單一檔案） | NVIDIA（CUDA）、AMD（Vulkan，只給 render node）、CPU（行程） | 以 digest 固定的 `ghcr.io/leejet/stable-diffusion.cpp:master-{cuda,vulkan}`（tag 會持續移動；第一個 CUDA 版本在 A100 上會當掉，已換掉，#43），行程用 release `master-1043-3be2378`（.zip，glibc 2.39） |

  `llama-cpp` 在每個 variant 上也提供 `tts`（附 projector 的 TTS GGUF）。
- **估算**（每個 replica、每張 GPU）：safetensors = 參數量 × 每參數 bytes（FP8 時 embedding 仍是 16 bit）+ KV cache
  （2 × 層數 × KV heads × head 大小 × context × 同時序列數 × bytes；1.4.5、#167 起依層的種類計算，見 `forgeyard/models/kvlayout.py`：
  滑動視窗層每個序列最多存 window − 1 + 2 × `--max-num-batched-tokens` 個進行中的 token（1.4.5，#201：配方明確傳這個值，2,048，最多並行數 × 上下文，有媒體的 Gemma 4 為 2,496，也就是 vLLM 在 A100 上自己會選的值；不傳的話 vLLM 依卡片決定），MLA 存一個 `kv_lora_rank + qk_rope_head_dim` 的 latent、沒有 V、每張 GPU 都有一份，
  遞迴層每個序列一份固定大小的狀態（prefix caching 時兩份），共用 KV 的層不存；llama.cpp 的滑動層是 `window × 序列數 + 512` 格、補到 256 的倍數，
  MLA 只存 K，遞迴狀態用 32-bit float）+ 配方的引擎 overhead + CUDA context（0.4 GiB，在 A100 上量的）；
  GGUF = 卸載到 GPU 的層的實際 tensor 大小 + 這些層的 KV cache + logits buffer + overhead（留在 CPU 的層、沒有全部卸載時的 output 層與它們的 KV cache
  是估算的 `ram`，預留在機器的 RAM 那一筆：1.4.5、#166）；whisper = 模型檔 + overhead。
  宣告 `vram` 就以它為準（`local://` 模型必須宣告）。
  能讀圖片的模型（1.3）會加上配方的**視覺項**：vLLM 加 `vision_overhead`（1.5 GiB：vLLM 啟動時會用最大的圖片跑一次視覺編碼器並保留 encoder cache，之後才決定 KV cache 大小；視覺權重已含在模型權重裡），開啟影片時再加 `video_overhead`（1 GiB）；llama.cpp 加 projector 檔本身（整個載入，預設放到 GPU）與它的 buffer 用的 `vision_overhead`（在 CPU 上量測）。開啟圖片時，估算會註明圖片也會占用上下文 token。
  **兩階段語音引擎（1.3）：** vLLM-Omni 把 Qwen3-TTS 跑成 talker（語言模型，依它的 `talker_config` 像一般 safetensors 模型估算）與音訊解碼器（code2wav）兩段，放在同一張卡上，兩段各是一個 vLLM 引擎，各自檢查自己那份卡總量的 `gpu_memory_utilization`。估算加上配方的 `codec_overhead`（4.5 GiB：解碼器那段，vLLM-Omni 在 A100 40GB 上量到 3.8 GiB，再含它的 CUDA context），產生參數時再把保留量拆開：解碼器拿自己那份當它的比例，其餘給 talker（`--stage-overrides`）。speaches 的 TTS 模型和 Whisper 一樣是模型檔加 overhead。
  **圖片（1.3，method `diffusers`）：** 每個元件的權重（vLLM-Omni 以 16 bit 載入 pipeline，所以 float32 檔案算一半；stable-diffusion.cpp 照檔案原本的格式載入），加上部署允許的最大請求所需的量：引擎一次一起產生請求中所有圖片時（vLLM-Omni）為 `activation_per_mp` × *Largest side* 下的百萬像素 × *Images per request*，一張接一張產生時（stable-diffusion.cpp）則 × 1；再加一次 `vae_per_mp` × 百萬像素、overhead 與 CUDA context。開啟 *Offload to host memory* 時只算最大的元件。vLLM-Omni 的 diffusion pipeline 只有在 paged 模式才讀 `--gpu-memory-utilization`，所以沒有任何東西保留固定的比例：限制記憶體的是上限，由 gateway 強制執行，也在引擎重複設定（`--max-generated-image-size`）。stable-diffusion.cpp 依保留量拿到 `--max-vram`。在 CPU 上量測（stable-diffusion.cpp）：Stable Diffusion 1.5 與 Z-Image-Turbo 都隨圖片大小線性成長，權重之外每百萬像素約 6.3 GiB（它的 VAE 以 32 bit 解碼）。

  **影片（1.3，method `diffusers`，task 為 `video` 的配方）：** 各元件以 16 bit 計的權重，加上部署允許的最長、最大的影片：`activation_per_ktoken`（96 MiB）× 千個 token 數，其中 token 數 = 潛在影格數 × (W / 16) × (H / 16)（Wan2.1；Wan2.2-5B 為 / 32），潛在影格數 = (影格數 − 1) / 4 + 1（16 fps、832x480 的 5 秒：81 格、21 個潛在影格、32,760 個 token），再加上 `vae_per_mp`（8 GiB）× 一格的百萬像素（Wan 的 VAE 一次解碼幾格）、overhead（1.5 GiB）與 CUDA context：預設值下 Wan2.1-1.3B 約 21.6 GiB，Wan2.2-TI2V-5B 約 32.8 GiB。activation 與 VAE 兩項是初步估計，要在 A100 上校正（`scripts/accept_video.py` 讀取副本自己的記憶體，見下一項）。
- **每個副本的實測**（1.7.2，#283）：在共用的卡上，整張卡的已用記憶體會跟著其他工作變動，無法拿來驗證估算。agent 在每次心跳時透過 NVML（`nvmlDeviceGetComputeRunningProcesses`，以主機上的 pid）讀取每個副本自己的行程占用的量，並把 pid 對到副本：行程副本是它的行程群組和底下啟動的所有行程（從 /proc 讀；在沒有 `--pid=host` 的容器裡執行的 agent 看到的是另一組 pid，會說明原因），容器副本是容器引擎 `top` 列出的行程。心跳為每個占用 GPU 的執行中副本帶上 `{id, used, peak, gpus}`，或 `{id, code, reason}`；伺服器把最後一次的讀數存在 `nodes.runtime_info["replica_memory"]`（不需要 migration；重新連線時會清掉），部署頁面拿它和估算對照。`peak` 是取樣得到的，兩次心跳之間的尖峰可能漏掉。量不到的情況（較舊的 agent、AMD 顯示卡、驅動程式不提供行程記憶體）會說明原因：絕不是 0，也絕不是整張卡的差值。圖片與影片的驗收拿副本的峰值和估算比較，並印出來。
- **排程**：先過濾（有對應硬體與 driver 的 variant、runtime、GPU allowlist、記憶體夠），再評分：**binpack**（剛好塞得下的那張卡優先，
  讓整張空著的卡留給大模型），同分時**已經快取該模型**的機器優先。記憶體是 agent 回報的卡上**空閒**量（卡可能被 Forgeyard 以外的工作佔用），
  減掉 Forgeyard 已保留但還沒反映在空閒量裡的部分，再減 `VRAM_HEADROOM_MIB`（512）；絕不用卡的總量。放不下時拒絕部署，
  並列出每台機器的原因與差多少（`wait: true` 則改為排隊等候）。同一個部署的多個 replica 會盡量放在**不同機器**上（優先於 binpack），
  讓 gateway 能在它們之間分流與容錯。這是預設行為，一直開著；只有在沒有別台機器放得下時，replica 才會放在同一台。
- **共用 GPU**（`share: vram`）：同一張卡上多個 replica，各自被限制在自己的保留量內；共用的卡不會再給獨占的 replica。
  vLLM 的 `--gpu-memory-utilization` 是卡**總**記憶體的比例，而且**空閒**量不夠就拒絕啟動，所以在共用卡上固定 0.9 永遠起不來：
  Forgeyard 把它設成（保留量 − CUDA context）÷ 總量，無條件捨去。vLLM 從 0.34 起會在卡上還有空閒記憶體時讓 KV cache 超出這個比例，
  所以 Forgeyard 啟動 vLLM 0.35 時會加上 `--no-enable-extensible-kv-cache`，讓保留量維持硬性上限。同一張卡上的 replica 一個一個啟動（前一個 healthy 才啟動下一個），
  避免兩個引擎同時依同一份空閒量決定自己的大小。
- **模型快取**在每台機器上（`agent --model-cache DIR`）：以來源 + revision 為 key，目錄結構同 Hugging Face cache，該機器上所有 replica
  共用；由 agent 下載（可續傳、每個檔案以 SHA-256 或 git blob id 驗證、頁面顯示進度），以**唯讀**方式掛進容器（只掛該模型的目錄）；
  對行程也是唯讀檔案。下載和 server 走同一套防護：只接受 https 與公開位址、每次轉址都重新檢查（LAN mirror 用 `--allow-private-model-hosts`）。
- **經由 server**（1.4，#35；1.4.1，#104）：設成這樣的機器，或連不到來源的機器，向 server 的 relay GET 它的檔案，由 server 去抓、不存檔。
  1.4.1 起，relay 會先請快取裡有那個模型檔的另一台機器送過來（透過它的 WebSocket 傳 `relay_send`，再由它往外 POST 位元組）：agent 之間
  從不互相連線，所以每個位元組仍然經過 server。server 只用它持有的 digest 指名檔案，來源 agent 只在自己磁碟上找到的東西裡查找；server 在
  完整檔案經過時計算 hash，最後一段保留到相符才送出，副本不符的來源就不再被要求；順序是機器、下一台機器、網際網路，在第一個位元組之前決定。
  agent 之間直接傳檔留到之後（Later）。
- **權限**：admin 管目錄、配方與模型來源；admin 與 operator 部署；所有登入的人都能看部署並試用。

真機檢查：`scripts/accept_m3.py`。

### LoRA adapter（1.7.2，#471）

Forgeyard 提供已經存在的 LoRA adapter（不負責訓練）。2026-12-23 與 Tony 決定：adapter 是目錄中自己的一個項目，基礎模型的部署選擇要提供哪些 adapter，每個 adapter 有自己的模型名稱與路由，adapter 有變動時副本會重新啟動。

- **目錄。** adapter 是 task 為 `adapter`、帶有 `base_model_id`（它執行時用的目錄模型）的模型。加入時讀它的 `adapter_config.json`，拒絕 vLLM 啟動時會拒絕的東西（`peft_helper`：不是 LoRA、DoRA、`modules_to_save`、訓練過的 bias、層複製、aLoRA、QALoRA、其他初始化方式、rank 超過 512）。基礎模型必須是 adapter 所指 Hugging Face 儲存庫（`base_model_name_or_path`，不分大小寫）的 safetensors 對話模型：同一個儲存庫不同 revision 的兩個目錄項目都會列出。有 adapter 的基礎模型、有部署在提供的 adapter 都不能刪除；task 不會改成 `adapter`，也不會從 `adapter` 改掉。
- **路由。** `gateway_routes.deployment_id` 維持唯一，仍代表「部署自己的路由」。adapter 的路由改用 `adapter_deployment_id` 和 `adapter_id`，並有一個本機目標：那個部署，`upstream_model` 是 adapter 的模型名稱。閘道用這個名稱把請求送到部署的副本，vLLM 依名稱選 adapter。金鑰、`/v1/models`、用量和備援層級都和其他路由一樣；用量算在部署上。刪除部署時會先刪除這些路由；外鍵沒有 ON DELETE（SQLite 不會從欄位自己的 REFERENCES 子句讀出 ON DELETE，而 0034 正是這樣在不重建資料表的情況下加入外鍵）。
- **推論引擎。** 配方有 `lora_args` 才提供 adapter（只有 vLLM）。副本的參數會加上 `--enable-lora --max-loras N --max-lora-rank R --lora-modules name=${ADAPTER_PATH_i}…`：N 是 adapter 數，R 是 vLLM 接受、又能容納最大 rank 的最小值（1、8、16、32、64、128、256、320、512）。adapter 在啟動時載入（任何一個載入失敗，`init_static_loras` 就讓啟動失敗），所以不需要執行期載入的端點。
- **估算。** vLLM 會為每個可調整的層預先配置 `max_loras × rank × (in + out)` 個值（`create_lora_weights`），不管 adapter 實際改了哪些層。Forgeyard 加上 `N × R × layers × (7h + 2q + 2kv + 3i) × dtype 位元組`（h 是 hidden size，q 和 kv 是 attention 寬度，i 是 MLP 寬度），不分攤到多張 GPU。MoE 的 expert 沒有算進去；還沒在 GPU 上量過。
- **Agent。** 副本的模型區塊列出 `adapters`（只限 Hugging Face，各有名稱）。agent 用模型的權杖把每個 adapter 下載到模型快取，不經過 relay，再以唯讀方式掛在 `/models/adapters/<i>`（行程則拿到主機路徑），並填入 `${ADAPTER_PATH_i}`。1.7.2 的 agent 會在 hello 裡說明（`runtime_info.adapters`，功能 `adapters`）；agent 沒有這個功能的機器不會接下有 adapter 的部署，部署頁面會寫出原因。
- **之後：** 不重新啟動就載入與卸載 adapter（vLLM 的執行期 LoRA 端點）、其他推論引擎上的 adapter、從 URL 或本機資料夾來的 adapter，以及訓練。

### 微調（1.8.1，#41）

在單一機器上用 LoRA/QLoRA 微調 vLLM 提供的文字對話模型，從資料集一路到目錄裡的 adapter。2026-12-24 與 Tony 決定（issue #41）：使用我們自己的訓練映像檔（TRL + PEFT + bitsandbytes），由 `trainer` 類的 recipe 選用；新增三張資料表，GPU 時數加上 `training_job_id`；訓練可以被服務搶占，另外有全伺服器的訓練時段（社群版）；adapter 訓練完上傳到伺服器，透過 relay 提供；主控台 API `/api/training/*` 沿用 OpenAI 的欄位名稱，不提供 `/v1` 端點；上傳時檢查 chat JSONL 與 alpaca 資料集；支援 NVIDIA 與 AMD。社群版在一台機器上就有完整流程；企業版加上團隊的訓練 GPU 時數配額與機器池、核准、排程工作，以及訓練稽核事件的匯出。研究與比較過的選項記在 issue 上。

**第一部分（這個版本）：資料集、訓練工作與接口。**

- **資料集**（`forgeyard/training/datasets.py`）。主控台把檔案當成請求本文上傳；伺服器在資料進來時逐行檢查（JSON 物件；chat：第一則可以是 system 訊息，之後 user 和 assistant 從 user 開始輪流，至少一則 assistant；alpaca：文字的 `instruction` 與 `output`），把 alpaca 轉成 chat，把 chat 寫到 `data_dir/datasets/.<id>.part`（0600，資料夾 0700），整個本文都通過後改名為 `<id>.jsonl`。第一個問題會回傳它的代碼和行號；至少 10 筆、最大 200 MiB。資料集不綁定基礎模型：token 數在工作開始時才計算（訓練程式有 tokenizer）。
- **訓練工作**（`forgeyard/training/jobs.py`）。沿用 OpenAI 的用語：`status` 為 `queued | running | succeeded | failed | cancelled`（不需要 validating：資料集上傳時已檢查過）、`method.type` 為 `supervised`，搭配 `adapter` `lora | qlora`、`hyperparameters` 有 `n_epochs`、`batch_size`、`learning_rate_multiplier` 和 LoRA 的參數，各自是一個值或 `"auto"`（recipe 的預設，工作開始時決定）、`seed`、`suffix`、`metadata`、`error {code, message, param}`，事件為 `{level, type message|metrics, message, data}`。基礎模型必須是來自 Hugging Face 的 safetensors 對話模型：訓練出的 adapter 會寫入它的儲存庫名稱，1.7.2 的 adapter 檢查要求這一點。
- **擁有者。** 跟部署一樣（`forgeyard/training/access.py`）：資料集或工作屬於一個團隊（由管理員和團隊的 operator、manager 建立）或建立的人；看得到的是管理員、團隊的 operator 和 manager，或那個人。其他人會得到 404。
- **資料形狀**（migration 0036）。`datasets`、`training_jobs`（排程用的欄位 `workload_id`、`node_id`、`estimate`、`checkpoint_step`、`adapter_model_id`、`preemptible` 留給下一部分）、`training_events`（每個工作各自的 `seq`）。不對團隊、使用者或目錄模型設外鍵：資料列會比它們存在得久，跟 GPU 時數的資料列一樣；`base_model` 保留基礎模型當時的名稱。部署的 `gpu_usage_daily.training_job_id` 為 0；訓練工作的資料列會是 `deployment_id` 0 加上工作 id，所以企業版 GPU 時數配額讀取的 `gpu_hours.month_total(team_id=…)` 不必新增讀取程式就會算進訓練。這個欄位不可為 NULL，並且是唯一 slot 索引的一部分：可為 NULL 的欄位會讓每筆部署資料列各自成為一個 slot（唯一索引中 NULL 永遠不相等），而 `add_to_row` 靠這個索引拒絕另一台伺服器的第二次插入。
- **擴充套件 hook。** 建立時呼叫 `training_admit(db, caller, job)`：拒絕就回傳它的狀態和代碼（配額），`"hold"` 會把工作存成 `pending_approval`（核准；由企業版套件推進）。`startable` 裡呼叫 `training_hold(db, job, now)`：被擋住的工作維持排隊（排程、各團隊時段），並把 hook 給的原因記成工作事件「Held: ...」（#582）；執行中、可被搶占的工作若被 hook 擋住，會像訓練時段結束時一樣停下並回到佇列（`window.hold_running`；不可搶占的工作會跑完）。訓練排程器也會用 `Training` 情境（`forgeyard/training/dispatch.py`：`kind` 為 "training"、工作本身、`team_id`、`device`、`gpus` 為 1 或 0、`amount` 為估算值、一個副本、沒有部署）和 `Ask(adding=1)` 詢問 `placement_check`、`placement_filter` 與 `gpu_filter`（#582），所以團隊的機器池、保留的卡和 GPU 配額會原封不動套用到它的訓練工作；被拒絕的工作維持排隊，事件寫出檢查給的說明，執行中的工作不會再被詢問。沒有擴充套件時，每個工作都是排隊中且可以開始。訓練稽核紀錄（`training.*`）不需要 hook 就會進入稽核匯出。
- **接口。** `jobs.startable(db, now)` 回傳沒有被 hook 擋住、排隊中的工作，舊的在前。下一部分的訓練排程器每一輪都會呼叫它，把工作當成 task workload 放到沒有被服務副本保留的卡上，設為 `running`，並停止在執行中被取消的工作的 workload。

**第二部分：訓練程式（#576）。**

- **映像檔**（`images/train`）：python 3.13 slim（以 digest 固定），加上從 PyTorch 索引安裝的 torch 2.14.1（+cpu、+cu130、+rocm7.2），以及 transformers、PEFT、TRL、accelerate、datasets 和 bitsandbytes，全部以雜湊值固定（`compile.sh`）；裡面不放模型，執行時不需要網路，以非特權使用者執行。授權：torch 為 BSD-3-Clause，Hugging Face 的套件為 Apache-2.0，bitsandbytes 為 MIT。每個變體由 `publish-images.yml` 建置；CI 的 `train-image` 工作會在固定版本的 venv、CPU 映像檔與 CUDA 映像檔裡執行 `selftest.py`（在一個很小的隨機 Qwen2 上真的在 CPU 訓練：一次 LoRA 訓練、送 SIGTERM 後以 exit 75 留下 checkpoint、再接續訓練）。CUDA 與 ROCm 映像檔另外裝了 `gcc` 與 `libc6-dev`：TRL 的 chunked log-prob kernel 在那裡用 Triton 執行，而 Triton 第一次使用 GPU 時會編譯一小段 C 程式（#654）；自我測試會先編譯這段程式，所以映像檔少了編譯器時，在 CPU 上跑就會失敗。研究中提到疊在固定版本的 vLLM 映像檔上以節省空間，這次沒有採用：那會把訓練用的 torch 綁在 vLLM 的版本上，而 AMD 與 CPU 版也沒有這樣的基底。
- **約定**（`images/train/forgeyard_train.py`）：`--job <in>/job.json --model <base> --data <in> --out <out>`。輸入（唯讀）：`job.json`（方法、已決定的超參數、`base_repo`、micro-batch、最大長度、seed、`save_minutes`）與 `train.jsonl`（`valid.jsonl`）。輸出（可寫，多次嘗試之間保留）：`checkpoints/`、`metrics.jsonl`（每個記錄的 step 一行：step、total_steps、epoch、loss、learning_rate、grad_norm、eval_loss、at）、`adapter/`（adapter_config.json、adapter_model.safetensors）以及 `result.json`（steps、train_loss、trained_tokens）。exit 0：adapter 已寫好；75：收到 SIGTERM 而停止，若已開始訓練則留下 checkpoint；其他：失敗。adapter 設定會改寫成 1.7.2 檢查的樣子：`base_model_name_or_path` 為基礎模型的 repo、沒有 `modules_to_save`、target modules 用短名稱。自訂的訓練 recipe 可以執行任何遵守這個約定的程式。
- **recipe 類別 `trainer`**（`forgeyard/training/recipes.py`）：與引擎 recipe 分開，部署相關的程式永遠看不到它。欄位：`methods`、`defaults`（"auto" 代表的值：3 個 epoch、batch 16、學習率 2e-4 乘上倍數、rank 16、alpha 為 rank 的兩倍、dropout 0.05）、`micro_batch`、`max_length`、`save_minutes`、`stop_grace`、`estimate` 的額外用量、含 `{model_path}`、`{job_in}`、`{job_out}` 的 `args`（給 agent 時轉成 `${MODEL_PATH}`、`${TRAIN_IN}`、`${TRAIN_OUT}`），以及各個變體（`forgeyard_image: train | train-cuda | train-rocm`，即伺服器版本的映像檔，或 `image`，或已安裝的 `command`），每個變體可以列出它不能跑的方法（`unsupported`）。自訂的訓練 recipe 和自訂的引擎 recipe 存在一起（YAML 裡寫 `kind: trainer`），並且不會出現在任何引擎清單中。
- **估算**（`forgeyard/training/estimate.py`）：基礎模型權重（照儲存的格式；QLoRA 的線性層為 NF4；CPU 上為 float32）+ LoRA 參數加上梯度與 AdamW 狀態（每個 16 bytes，8-bit AdamW 為 10）+ 激活值（GPU 上使用 gradient checkpointing）+ float32 的 logits 與其梯度 + recipe 的額外用量。尚未校正：#583 會在實驗室 GPU 上量測峰值。

**第三部分：訓練工作開始執行（#577）。**

- **排程器**（`forgeyard/training/dispatch.py`，只在 leader 上每 5 秒跑一輪，`LEADER_WORK` 的 "training"）：先追蹤執行中的工作，再在 placement 鎖之下依建立先後放置 `jobs.startable(db)`。機器條件：在線、agent 有 `training` 功能（以 `runtime_info.training` 宣告）、團隊有機器時只用團隊的機器，並優先用上一次執行的機器。在一台機器上，訓練配方第一個符合硬體、能訓練該方法且放得下（`placement.fit`，CPU 變體另外檢查 RAM）的變體會被執行。GPU 工作獨占一整張卡（`share: exclusive`，`vram` 為估算值）；CPU 工作把估算值記在 RAM（`Replica.vram`），而不是 `resources.memory`：process runtime 會把後者變成位址空間上限，而訓練程式的執行緒保留的位址空間遠超過實際用量。
- **Workload**：runtime 為 `training`、kind 為 task、`restart: never`、不重試，只有一個建立時就已放置的副本，模型區塊是基礎模型。`placement.place_pending` 會略過這種副本；副本失去機器時，工作回到佇列。其餘資料存在第一部分就有的欄位（`workload_id`、`node_id`、含變體名稱的 `estimate`、`checkpoint_step`、`trained_tokens`）；第一次開始時 `hyperparameters` 改成決定好的數值。
- **Agent**（`agent/workloads/training.py`）：desired 副本在 spec 旁邊帶著 `training`（工作、job.json、含 SHA-256 與伺服器路徑的資料集檔案、`stop_grace`）。agent 建立 `<model cache>/training/<job>/in`（job.json，以及用機器憑證從 `/agent/v1/training/<replica>/<file>` 下載的檔案）和 `out`（0711 底下的 0777：訓練程式以另一個帳號執行），掛載到 /job/in（唯讀）和 /job/out，最多每 5 秒回報新的 metrics 行，結束時回報 checkpoint 的 step 和 `result.json`。`desired.training_jobs` 列出機器要保留的工作目錄（最後在這台機器上執行、尚未結束的工作）；其餘的會被刪除。
- **結束**：exit 0 為成功；exit 75 回到 `queued`（下一次優先使用有 checkpoint 的機器）；其他結束碼為失敗，附上 agent 的原因與最後 20 行 log。取消會刪除 workload；agent 以配方的 `stop_grace` 停止訓練程式。metrics 事件：每個工作最多每 10 秒一則，加上每一行有 evaluation loss 的，以及最後一行（agent 在之後的每次狀態回報都會重送這一行，所以被節流掉的最後一行不會遺失）。
- **GPU 時數**：訓練副本和部署的副本一樣計量，記在 deployment_id 為 0、`training_job_id` 為工作 id 的列（0036 的 slot）；用量頁面按工作分組。

**第四部分：adapter（#578）。**

- **上傳**（`training/agentapi.py`）：訓練程式 exit 0 後，agent 先把 `out/adapter` 裡的 `adapter_config.json` 與 `adapter_model.safetensors` POST 到 `/agent/v1/training/<replica>/adapter/<file>`（機器憑證、Content-Length；每個檔案最多試三次），核對伺服器回傳的大小與 SHA-256，之後才回報副本結束；上傳失敗時副本以該原因失敗。伺服器只接受該機器上、尚未結束、屬於執行中工作的訓練副本，且磁碟要有空間（保留 1 GiB）；每個檔案先寫入 `.part`，再放進 `data_dir/adapters/<job id>/`（檔案 0600、資料夾 0700）。
- **放進目錄**（`training/adapters.py`）：排程器把 exit 0 的副本變成目錄項目：模型 kind 為 `trained`（與 `hf`、`url`、`local` 並列）、task 為 `adapter`、`base_model_id` 是工作的基礎模型、`meta.files` 列出兩個檔案的大小與 SHA-256、`meta.training_job` 與 `meta.training_job_id`、source 為 `trained://<job>`。檢查沿用 1.7.2（`models/adapters.py` 的 summary 與 base_problem：vLLM 能載入的 LoRA、以基礎模型的 repository 訓練），再加上一個含 tensor 的 safetensors 標頭。名稱為 `<base>-<suffix 或 ft>-<job id 的 6 個字元>`，截到 64 個字元並保持唯一。`training_jobs.adapter_model_id`（0036）指向它；API 的 `fine_tuned_model` 在它還在目錄中時是它的名稱。檢查不過時工作失敗（`adapter_missing`、`adapter_invalid`）；沒有成功的工作，上傳的檔案在排程器該輪 commit 後刪除。
- **服務**：基礎模型的部署可以像其他 adapter 一樣加入它（路由、vLLM 的 `--lora-modules`、估算中的 slot）。它的模型區塊是 `{kind: trained, name, path: /agent/v1/training/adapter/<model id>, files}`；agent 從伺服器把每個檔案下載到 `<model cache>/trained/<檔案 SHA-256 的 24 個十六進位字元>`（0755 底下的 0644）並核對，同樣內容只下載一次。伺服器只把檔案給有副本（要執行、尚未結束）且模型區塊列出該 adapter 的機器。1.8.1 之前的 agent 會拒絕不是來自 Hugging Face 的 adapter，所以排程器只把含訓練 adapter 的部署放到有 `training` 功能的機器。訓練出來的 adapter 不提供預先下載（`trained_adapter`）；從目錄移除時一併刪除資料夾。備份還沒有包含它（#575 起備份包含 `datasets/`）。

**第五部分：服務優先（#579）。**

- **哪些工作**（`training/preempt.py` 的 `releasable`）：已放置、尚未結束、workload 仍要執行的訓練副本，且工作為 `running` 並 `preemptible`（0036 的欄位，預設 true；只有管理員能設成 `false`）。
- **何時**：`scheduler.place_replica`（部署副本的每次放置：建立、擴充、喚醒、重新放置）與 `scheduler.preview` 只在 `choose` 找不到位置時呼叫 `preempt.room`。它把這些副本放進 placement 的 `release`（不算它們的保留量，並把它們現在用的記憶體加回來）重新評估，取 `choose` 會選的那台機器，再依開始時間由新到舊加入該機器上可釋放的副本，直到 `evaluate_node` 放得下：停的工作最少、損失的進度最少。不會動到其他機器上的工作。
- **停止**：`preempt.stop` 用和手動 Stop 相同的方式停止每個 workload（`state.stop`）：副本從機器的 desired state 消失，而同一份 desired state 也帶著服務副本，所以一次 poke 兩件事都會做。agent 一定先做完所有停止再啟動任何副本（`Supervisor.reconcile_once`），所以服務副本會等訓練程式收到 SIGTERM、在 `stop_grace` 內存好並結束後才啟動；不需要另外加閘門。`desired.training_jobs` 仍列出這個工作，所以它的目錄和 checkpoint 會保留。agent 回報被移除的訓練副本時（`state: stopped`）也帶上 `training`，伺服器因此知道訓練程式停下前存的 checkpoint 在哪一步。
- **回到佇列**（`training/dispatch.py` 的 `follow`）：workload 不再要執行的工作，在副本結束時（final，或完整狀態回報裡沒有它而變成 `stopped`）就結束這次執行；exit 0 且 `exited` 仍算成功，其他情況帶著 `checkpoint_step` 回到 `queued`。服務副本一放置就占住那張卡，所以下一輪不會把工作放回去；之後仍優先回到同一台機器。
- **同一種裝置**（#592，Tony 2026-12-27 決定）：跑過的工作會沿用上一次的裝置種類（`job.estimate.device`）。`dispatch.place` 會跳過另一種裝置的 variant，所以在 GPU 上被停掉的工作只會等 GPU，不會改到 CPU variant 接續（float32，慢 1 到 2 個數量級，而且整段時間都占著 RAM）；等待原因會說明這一點。
- **預覽**：會停掉工作的副本帶有 `stops_training`（工作的公開 id）；呼叫者看不到的機器，`plan_for` 會拿掉這個欄位。
- **訓練程式的保留量**（`workloads/state.py` 的 apply_status）：沒有健康檢查的副本一執行就算 ready，機器再次回報記憶體後，它的保留量就不再另外計算。訓練程式的記憶體要到第一步才會長到位，所以訓練副本要等狀態回報帶有 metrics 才算 ready。在那之前，CPU 工作的估算值一直記在 RAM 上（第二個工作或部署拿不走），停掉它時也不會加回任何空間。

**第六部分：訓練時段（#580）。**

- **設定**：`training.run_window`，和 `batch.run_window` 一樣是一筆 `server_settings`（不需要 migration），檢查與判斷用同一組函式，現在放在 `forgeyard/runwindow.py`（批次也改從這裡匯入）。沒有這筆設定、或存的值不是合法的時段，就當作隨時都能訓練，所以從沒設定過的伺服器行為不變。和批次的時段一樣屬於社群版（#41 決策 3 與 8）；各團隊的時段與各工作的排程仍透過 `training_hold` 處理。
- **API**：`GET /api/training/settings` 登入的人都能看（`run_window`、`open`、`opens_at`），`PUT` 只有管理員能改（和批次設定相同的權限），稽核紀錄為 `training.settings_changed`。
- **每一輪**（`training/dispatch.py` 的 `tick`，現在可以傳入 `now`）：每輪在 placement lock 底下讀一次時段。時段關閉時，`training/window.py` 的 `close` 用 `state.stop` 停掉 `preempt.releasable` 回傳的每個副本（執行中且可被搶占的工作），做法和部署搶占相同，並給每個工作一則 `data.stopped_for` 為 `window` 的 `warn` 事件；停掉的 workload 不再是可釋放的，所以每個工作只會被停一次。`follow` 照 #579 的方式讓它回到佇列，並讀這則事件說明原因。這段期間不放置任何工作；每個可啟動的工作會有一則 `Waiting for the training window: it opens at …`（只在它不是該工作最新一則事件時才寫入）。時段開始後照常放置，並從 `checkpoint_step` 接續。不可搶占的工作不在可釋放清單裡，會跑到結束。

**第七部分：主控台（#581）。** 選單中「用量」旁邊的「微調」頁面（`web/src/pages/FineTuning.tsx`），給管理員和操作員（`is_operator`）；每個人看到的就是 API 回給他的內容。分頁「訓練工作」與「資料集」（上傳時請求本文就是檔案，和 API 收的一樣；預覽來自 `GET …/datasets/{id}/rows`，存下的前幾筆，最多 20 筆）；建立工作的表單在送出前依 API 的範圍檢查每個欄位，伺服器拒絕時把訊息放在 `param` 指出的欄位旁邊；以及單一工作的頁面。頁面打開時讀一次所有事件（每頁 100 筆），之後工作未結束時每 5 秒讀最新一頁；loss 曲線由 `metrics` 事件畫成（接續後重複回報的步數保留最新的值），沿用用量圖表的元件，x 軸畫到 `total_steps`。工作會回傳放置時用的記憶體 `estimate`。「部署 adapter」用 `?model=<基礎模型>&adapter=<adapter>` 打開部署表單（1.7.2 的流程）；「用這些設定再建立」以這個工作填好表單。

## Gateway 與 API key

每個部署都在 **`https://<server>:7860/v1`** 對外，OpenAI 相容，和 console 同一個 port：`GET /v1/models`、
`POST /v1/chat/completions` 與 `/v1/completions`（串流原樣轉送）、`/v1/embeddings`、`/v1/rerank` 與 `/v1/score`（vLLM 的格式）、
`/v1/audio/transcriptions` 與 `/translations`（multipart）。`model` 填部署的 served name。任何 OpenAI client 都能用：

```python
import ssl

from openai import DefaultHttpxClient, OpenAI

ca = ssl.create_default_context(cafile="forgeyard-ca.pem")   # server 的 CA，從 "Trust this server" 下載
client = OpenAI(base_url="https://<server>:7860/v1", api_key="fyk_…", http_client=DefaultHttpxClient(verify=ca))
client.chat.completions.create(model="qwen3-4b", messages=[{"role": "user", "content": "Hi"}])
```

用你自己的公開受信任憑證時，省略 `ca` 與 `http_client`。`curl --cacert forgeyard-ca.pem …` 與 `SSL_CERT_FILE=forgeyard-ca.pem`
也可以。server 用自己的 CA 時，API keys 頁上的範例會自動加上這幾行。

- **API key**（**API keys** 頁）：每個人自己建立；key 是 `fyk_` 加 43 個隨機字元，**只顯示一次**，同時給一段 curl 與 Python 範例；
  server 只存 SHA-256 與 12 字元的前綴。可選：到期時間、可用的模型（不選就是所有部署，包括之後新增的）、每分鐘請求數與 token 數、
  它的**雲端**設定與每月**預算**（見〈雲端供應商與分層路由〉）。撤銷、到期或帳號停用後，下一個請求就失效。admin 可以看與撤銷
  所有人的 key、改任何 key 的限制、雲端設定與預算，並設定**預設值**（key 沒設時套用）
  與**上限**（一般人替自己的 key 設的最大值）。建立、修改、撤銷 key 都記在稽核紀錄。
- **admin 設的限制會鎖定。** admin 替別人的 key 設定每分鐘請求數、token 數、雲端設定或每月預算後，key 的主人就不能再改這個值（403 `limit_locked`）；
  key 上會顯示鎖頭與設定它的 admin。主人仍然可以撤銷這把 key，也可以設定 admin 沒設的那個限制。admin 可以隨時修改鎖定的值，
  清空它就是**解鎖**（回到預設值，主人又能自己設定）。鎖定與解鎖都記在稽核紀錄（`api_key.changed` 的 `locked`／`unlocked`）。
  admin 自己的 key 不會被鎖。
- **`/v1` 只認 API key**：完全不讀 console 的 cookie（網頁沒辦法借用已登入的瀏覽器打 gateway），所以 console 的 CSRF 規則不套用；
  host 檢查（421）照樣套用。不送 CORS header。
- **路由：** 該模型 ready 的 replica 中，經這台 server 進行中請求最少的優先，同分輪流。連線失敗（還沒回任何東西給 client 之前）
  就換下一個，失敗的那個排到最後，直到它的 agent 回報它又 ready（最多 15 秒）。client 中途斷線會關掉往上游的連線，引擎就停止生成。
  逾時：連線 5 秒；等回應 header 或串流的下一段 600 秒（`GATEWAY_CONNECT_TIMEOUT`、`GATEWAY_READ_TIMEOUT`）。
- **`/v1/models`** 只列出符合以下條件的路由：這把 key 看得到它（它有在你網路內的目標，或 key 的雲端設定是 `on`）、key 的模型
  清單包含它，而且它能提供服務：某一層有應該在執行的部署（啟動中、重新啟動中都算）或啟用中的網路內供應商；或者有這把 key 能用的啟用中
  雲端目標：`on` 的 key 在路由不是 local only 時可以用；`fallback` 的 key 只有在雲端那層之前有本機層時才能用（跟實際呼叫時能用的層
  一樣）。所以停止的模型會從清單消失；`GET /v1/models/{id}` 回 404「…is stopped」，
  硬要呼叫則回 503 `no_ready_replica`「The deployment is stopped.」
- **錯誤**用 OpenAI 的格式 `{"error": {"message", "type", "param", "code"}}`，`type` 依狀態碼而定：400 請求內容不對或這個模型不走
  這個端點；401 沒有／錯誤／過期／已撤銷的 key，或帳號不是啟用狀態；402 預算（見下方）；404 沒有這個
  模型、這把 key 不能用的模型（1.7.1：回應相同，key 無法得知還有哪些模型）或路徑；413 請求內容超過 `GATEWAY_MAX_BODY_MB`；421 不認得的主機名稱；429 超過限制，附 `Retry-After`；502 連不上 replica 或
  供應商、對方拒絕金鑰、重新導向或失敗；503 沒有 ready 的 replica（附每個 replica 的狀態）、沒有可用的目標，或讀不到本月花費；504
  逾時。每個 `code` 都列在 docs/guide/zh-TW/reference.md，並有測試確保清單完整。引擎自己的錯誤回應以原本的狀態碼與內容轉回（不含它的
  header）。串流開始後才中斷時，最後會送出一個 `upstream_stream_broken` 錯誤事件。
- **限制**以 key 計，滑動視窗（最近 60 秒），計數在這台 server 的記憶體裡（多台 server 共用限制之後再做）：每分鐘請求數（被拒絕的
  不算）與每分鐘 token 數（取自回應的 `usage`；串流 chat 由 gateway 向引擎要最後的 usage chunk，client 沒要的話再拿掉）；
  請求進行中先保留它的 `max_tokens`，避免同時送出的請求一起超過限制。
- **用量**（**Usage** 頁）：請求數、錯誤、因速率限制被拒的次數、prompt／completion／快取／推理 token、溢出的請求數、延遲 p50／p95，
  可依日期、模型、key、人、來源（API key 或 playground）或本機與雲端分組；**Cost** 分頁再依日期、key、人、模型或供應商顯示費用
  （見〈費用〉）。在記憶體裡計數，每 5 秒（`usage.FLUSH_SECONDS`）、關機時與讀取前寫入，每個 UTC 日期、來源、key、人、模型與目標
  一列。client 中途離開（499）不算錯誤。每個人看自己的，admin 看全部。部署頁顯示最近 7 天。
- **對話中的圖片、音訊與影片（1.3，** forgeyard/gateway/media.py**）。** vLLM 0.35 與 llama-server（b11977、b12242）會自己下載媒體區塊裡的任何 http(s) 網址，沒有私有位址過濾（vLLM 還會跟隨轉址），而且是從你的網路內部連出去；llama-server 1.0.0 會拒絕私有位址，但那只是多一層保護，不是主要的防護。所以：
  - gateway 走過 `messages[].content[]`，把每個媒體區塊**重建**成同一種形式（`image_url` 與 `video_url` 帶 `data:` URI，`input_audio` 帶 base64），只保留檢查過的欄位；接受 `input_image`、`input_video` 與 `audio_url` 並轉換。文字區塊不變；其他類型與 `*_embeds` 一律拒絕（`invalid_content_part`）；
  - `http(s)` 網址**由 gateway 下載**，用 egress client（forgeyard/gateway/egress.py：`EGRESS_PROXY`、`EGRESS_CA_FILE`、`EGRESS_ALLOWED_HOSTS`）：名稱解析出的每個位址都要檢查，除非 `MEDIA_ALLOW_PRIVATE_HOSTS` 否則只接受公開位址，link-local 與 metadata 位址一律拒絕；連線直接連到檢查過的位址；轉址由 gateway 自己跟隨（最多 3 次），每次重新檢查；每個項目 `MEDIA_FETCH_MAX_MB`、20 秒；內容類型必須與區塊相符（以 `application/octet-stream` 回傳的圖片用 magic number 辨識）。資料取代網址。`file://` 與其他所有 scheme：`media_url_refused`；
  - 引擎本身也加固：`vllm` 與 `vllm-pooling` 帶 `--allowed-media-domains forgeyard.invalid`（清單為空時 vLLM 什麼主機都抓；一個什麼都比對不到的清單就全部拒絕）與 `VLLM_MEDIA_URL_ALLOW_REDIRECTS=0`，且不設 `--allowed-local-media-path`；llama-server 沒有這種開關，只能經由 key guard、以 gateway 送來的資料存取；
  - 路由會縮小（`fit_route`）到能處理請求內容的部署：模型的媒體（來自目錄項目）、配方的 `media.inputs`、部署的 `images`（圖片與音訊片段，4）與 `videos`（0：影片關閉）數量，`files` 只送給配方有宣告的（內建的都沒有：gateway 從不轉換檔案）。否則在下載或送出任何東西之前就回 `media_not_supported`、`too_many_media_items` 或 `file_input_not_supported`；
  - 1.3 中**媒體絕不送往供應商**（雲端與你網路內的都不送）：這些目標會被排除；只由供應商提供的路由回 `media_local_only`；
  - 溢出規則把每個媒體項目算成 1,600 token，而不是它的 base64 大小；
  - 用量會計算媒體項目（`media_items`）；圖片的 token 依引擎回報包含在 `prompt_tokens` 裡（vLLM 帶 `--enable-prompt-tokens-details`）。
- **每個部署的請求大小上限（1.3）。** 部署的 `max_body_mb`（vLLM 與 llama.cpp 為 64 MiB）就是它的上限；沒有這個參數的配方沿用 `GATEWAY_MAX_BODY_MB`。gateway 先讀到所有部署中最大的上限為止（最多每 5 秒從資料庫讀一次），知道模型之後再套用該路由自己的上限，媒體內嵌後再檢查一次（413 `request_too_large`）。
- **用量單位（1.3，migration 0012）。** `usage_daily` 為新模型類型的每種單位各加一欄：`media_items`、`characters`、`images`、`kilopixels`、`media_ms`、`bytes_in`、`bytes_out`、`busy_ms`；預設 0，所以舊的資料列意義不變。多模態對話會填 `media_items`；文字轉語音填 `characters` 與 `media_ms`；圖片填 `images`、`kilopixels` 與 `busy_ms`；影片填 `media_ms` 與 `busy_ms`；/x/ 的工作負載填 `bytes_in`、`bytes_out` 與 `busy_ms`。
- **每個部署的用量（1.7.0，migration 0030，#458）。** `usage_daily` 一列的位置是（日期、來源、金鑰、使用者、服務名稱、目標、部署），唯一索引用 `coalesce(deployment_id, 0)`，所以沒有部署的資料列（雲端目標、還沒選定部署就被拒絕的請求）也只占一個位置。同一個服務名稱底下的兩個本機部署（路由的層級、加權的本機目標）各有自己的資料列；讀取的程式會把資料列加總，一個位置可以有好幾列。0030 之前的資料列保留當天最後一個請求的部署。SQLite 無法反射運算式索引：之後的 migration 不能用 batch mode 重建 `usage_daily`，否則索引會不見。
- **文字轉語音（1.3，** forgeyard/gateway/speech.py**）。** `POST /v1/audio/speech` 接受 OpenAI 的請求格式。gateway 在送出任何東西之前先檢查（要有 `input`、OpenAI 的格式、`speed`、`stream_format`），並拒絕**聲音複製**：任何參考錄音欄位（`ref_audio`、`speaker_ref_b64` 等）、以資料或連結當作聲音、`task_type: "Base"`，以及上傳或刪除聲音，都回應 400 `voice_cloning_not_supported`（vLLM-Omni 的聲音登錄沒有分使用者，而 `ref_audio` 網址會讓引擎去抓任何東西）。路由會縮小到能處理這個請求的部署：在它的 *Longest input*（`max_input_chars`；0 代表文字和音訊編碼放在同一個上下文的引擎取上下文的四分之一，否則 4,096）之內、格式與串流格式在配方列表裡，而且 speaches 不收中日韓文（它已發布的版本會刪掉這些字）。接著每個部署拿到自己的請求內容：沒指定格式時用它的預設 `response_format`（gateway 才知道回來的是什麼）；沒有聲音、或用了模型沒有的 OpenAI 名稱時，改用配方的預設聲音（或引擎列出的第一個；聲音向副本詢問並保留 5 分鐘），並以 `X-Forgeyard-Voice` 標出；llama.cpp 另依文字的書寫系統補上 `lang`，並補上 `n_predict`（每字元十幀，至少 512，最多到上下文長度）。回應一塊一塊（原始音訊）或一個事件一個事件（vLLM-Omni 的 SSE）地轉給用戶端，並在途中量測長度：wav 與 pcm 看檔頭或標明的取樣率，flac、mp3、aac、opus 看各自的框架，SSE 看片段大小。用量計入有回應的請求的字元數與毫秒數，金鑰的 tpm 以一個字元算一個 token，送出前先預留。語音從不送往供應商（`openai-speech` 的路由不能加供應商目標）。`GET /v1/audio/voices?model=` 以一致的格式列出模型的聲音（不含 vLLM-Omni 上傳的聲音）與它能產生的格式。
- **圖片（1.3，** forgeyard/gateway/imagegen.py**）。** `POST /v1/images/generations` 接受 OpenAI 的請求，只以 base64 回應：`response_format: url` 回應 400 `response_format_not_supported`（圖片不保留，所以沒有網址），`stream` 也一樣。每個部署都有上限，各有能用的預設值（*Images per request* 4、*Largest side* 為模型自己的、*Most steps* 50、*Longest prompt* 4,000）；路由會縮小到請求符合上限的部署，否則回應最能說明問題的 400（`too_many_images`、`image_too_large`、邊長不是 16 的倍數（UNet 為 64）時的 `invalid_size`、`too_many_steps`、`prompt_too_long`）。引擎只拿到 Forgeyard 認得的欄位：對 vLLM-Omni 以欄位傳送並設 `response_format: b64_json`（它的 `lora` 會載入伺服器上的路徑）；對 sd-server 則放在提示裡、由 gateway 產生的一個 `<sd_cpp_extra_args>` 區塊（跳脫過、單行），用戶端不能自己送。沒指定尺寸時用部署的預設值，而且一定會送出。**佇列：**一個副本接 `concurrency` 個圖片請求（1）；其餘依序在 gateway 裡等待（每個路由與層級各有號碼牌，只有第一個能拿空出的位子），最多 `queue` 個（8）；再多一個就回應 429 `queue_full`，Retry-After 依請求耗時的移動平均計算；等待超過部署 `timeout` 的請求回應 503 `queue_timeout`；用戶端離開的請求會離開佇列，絕不會送到引擎。引擎的回應整個讀完，去掉額外內容（sd-server 的 `generation_info`、vLLM-Omni 的各階段耗時），每張圖片的尺寸從檔頭讀出：用量計入 `images`、`kilopixels` 與 `busy_ms`（副本的時間 × 部署占用的 GPU 數）。引擎錯誤以 OpenAI 的格式傳回（`engine_error`）。不計 token、不送雲端、不過濾提示。`/variations` 回應 404 `endpoint_not_supported`。**圖片編輯（1.5.5，** forgeyard/gateway/imageedit.py**）**：`POST /v1/images/edits` 接受 multipart 或 OpenAI 的 JSON（`images[].image_url`，http(s) 網址由閘道依媒體規則下載），每張輸入圖片的張數、大小、類型（看開頭的位元組）與尺寸（只讀檔頭，絕不解碼）都先檢查，只送給模型會編輯的部署（目錄的 `meta.image.edit`，從 pipeline 類別判斷），一定帶明確的尺寸，推論引擎的請求只用檢查過的檔案重新組成（vLLM-Omni 會自己下載它的 `url` 欄位，而且不過濾位址）；佇列與用量和圖片生成相同，另計 `media_items` 與 `bytes_in`。
- **影片（1.3，** forgeyard/gateway/videogen.py、videojobs.py**）。** `POST /v1/videos` 接受 OpenAI 的 Videos 請求（JSON、OpenAI SDK 送的 multipart，或 URL 編碼表單），並立刻回應一個**工作**：影片要好幾分鐘，而每一種影片 API（OpenAI、Replicate、fal、Veo）都是非同步的。檢查與上限和圖片一樣（*Longest video* 5 秒、*Largest side* 為模型自己的，而且每格像素不超過預設尺寸放大到該邊時的像素、邊長為 16 的倍數（Wan2.2-5B 為 32）、*Most steps* 50、*Longest prompt* 2,000；`video_too_long`、`video_too_large`、`invalid_size`、`too_many_steps`、`prompt_too_long`）。vLLM-Omni 的 `image_reference`、`video_reference`、`audio_reference` 與 `input_references` 一律拒絕（`input_reference_not_supported`：推論引擎會自己下載這些網址，而且會跟著轉址）。**起始圖片（1.5.5，#143）**就是 OpenAI 的 `input_reference`：multipart 檔案或 JSON 的 `{"image_url"}`（data: URL，或在確認金鑰可以使用模型後，由閘道依媒體規則下載的 http(s) 網址），檢查方式和圖片編輯的輸入圖片相同（大小、開頭位元組、檔頭尺寸不超過部署的 `max_input_side`）；`image_input` 是 `none` 的模型會拒絕，是 `required` 的則一定要有。推論引擎拿到的 multipart 只有提示、它的模型名稱、尺寸（一定會送）、影格數（秒數 × 部署的每秒影格數，取到 Wan 會做的 4k + 1：16 fps 的 5 秒是 81 格）與每秒影格數，再加上步數、guidance、seed、負面提示，以及檢查過的起始圖片（檔案欄位 `input_reference`）；絕不送網址、`lora`、`extra_params` 或影格插補的路徑。起始圖片在工作被接受時計入 `media_items` 1 張和它的 `bytes_in`。
  - **工作固定在一個副本上。** vLLM-Omni 把工作放在記憶體裡（它的 `VIDEO_STORE`），檔案放在自己的磁碟上（`VLLM_OMNI_SERVER_STORAGE__PATH`，這裡設在容器內部，所以副本被停止、重新啟動或搬移時，檔案也跟著不見）。所以一個工作一輩子都屬於一個副本：gateway 把它送到工作最少的就緒副本（連不上，或回應 429、503 的副本就跳過），之後只向那個副本詢問狀態、取內容和刪除。引擎一次做一段影片，其餘的自己排隊。
  - **工作資料表**（`video_jobs`，migration 0014，新的資料表）記錄誰要求的（金鑰，或 Playground 裡的使用者）、部署、副本的 uid 與當時的 generation 和 restarts、引擎的工作 id、狀態與進度、要求的尺寸、秒數、影格數與每秒影格數、時間戳記（建立、開始、完成、依部署 `timeout` 算出的期限，以及依 `keep_minutes` 算出的 `expires_at`）、錯誤，以及檔案是否已移除、用量是否已計入。用戶端看到的是 Forgeyard 自己的 id（`video_` + 128 個隨機位元）；別的金鑰的 id 和不存在的 id 一樣回應 404。不保存提示。
  - **清掃器**（伺服器裡的一個工作，每 3 秒）向每個製作中工作的副本詢問狀態（用戶端 GET 製作中的工作時也會問，最多每 2 秒一次）：queued、in progress（開始時）、completed（長度來自引擎）、failed（引擎的錯誤）。副本不在了（被停止、重新配置：新的 generation；被刪除）或重新啟動過（restarts 變了），或對這個工作回應 404 時，工作會以 `replica_gone`、`replica_restarted` 或 `video_lost` 回報失敗；連不上的副本會一直重問到工作的期限，到時在副本上取消它並以 `timed_out` 回報失敗。因為工作在資料庫裡、副本也繼續工作，重新啟動的伺服器會接手。超過 `expires_at` 的結果會在它的副本上刪除並標為已移除（內容：410）；資料列在那之後一週刪除。引擎自己的 `FILE_TTL` 清理（部署的 `keep_minutes` 再加一小時）是後面的保險。
  - **工作的上限。** 接受工作是在鎖裡完成的一步：一個部署等待或製作中的工作最多 `queue`（8）個，其中一把金鑰（或一個人）的最多 `jobs_per_key`（2）個；再多一個就回應 429 `queue_full` 或 `too_many_jobs`，Retry-After 依最近的影片花了多久計算。金鑰的 rpm 計入要求的工作，不計輪詢、列出或下載。
  - **內容**從副本邊收邊串流（`aiter_raw`），以 `video/mp4` 傳回，並轉送 `Range`，讓瀏覽器可以拖動；還沒做好的工作回應 409 `video_not_ready`，失敗的回應 409 `video_failed`，過期的回應 410 `video_expired`，副本不在的回應 410 `video_lost`。`variant=thumbnail`/`spritesheet` 回應 400 `variant_not_supported`。DELETE 在副本上取消或刪除（盡力而為：不在的副本已經帶走了它），並移除資料列。
  - **用量**：每個工作一個請求，在結束時記錄（誰先看到結束誰記錄，只記一次）：做好的影片計入 `media_ms`（長度）與 `busy_ms`（從看到它進入製作中到結束，× 部署占用的 GPU 數）；失敗的算一個錯誤，其他什麼都不算；製作中被刪除的算 499。被拒絕的請求在被拒絕時計入。不計 token、不送雲端。
  - **不用 `/v1/videos/sync`。** vLLM-Omni 的同步路徑要把連線占住好幾分鐘，途中任何代理或用戶端的逾時都會讓它中斷；它和 OpenAI 的 remix 一樣回應 404 `endpoint_not_supported`。
  - **不用 stable-diffusion.cpp 的影片。** 它原生的 `/sdcpp/v1/vid_gen` 也是非同步的，但它產生 WebM、動態 WebP 或 MJPG AVI（沒有 MP4），而且把整段影片以 base64 放在工作的 JSON 裡、留在引擎的記憶體中：不符合同樣的工作模型（每個工作一個 MP4 檔，以 Range 取回並串流）。AMD 與 CPU 上的影片留待之後。
- **Playground**：在 console 裡用串流 chat（也能附上圖片，以 `data:` URI 送出），也能試 embeddings、rerank、語音轉文字、文字轉語音（**Speak**：模型的聲音與格式，附播放器）與圖片（**Image**：提示、部署接受的尺寸、張數，每張圖片附下載連結）、影片（**Video**：提示、部署接受的尺寸與長度、追蹤工作直到做好，然後在頁面上播放並附下載連結，以及這個人之前的影片），以及視覺模型（框、點一下或拖一個框得到的遮罩、深度圖；1.3 則是給公開視覺工作負載用的 **Vision** 分頁）。1.4 起（#100）沒有分頁：一個模型選單列出已就緒的模型，依種類分組，用 Serving 的名稱與圖示，選到的模型開出它那一類的面板；走同一套路由，以登入的使用者身分
  （cookie 與 CSRF，和 console 其他地方一樣）。不建立任何 API key，用量算在「console」。它的雲端設定對 admin 是 `on`，對其他人是
  server 允許的上限；個人的預算適用，沒有 key 的預算。
- **不能繞過 gateway 直接用 replica。** 每個模型 replica 都有一把**內部 key**，每次放置都換新。只有 gateway 與 *Try it* 會送出它；
  UI、API、spec 與 log 裡都看不到。agent 只把它存在記憶體，並用它的 **key guard** 把關：
  - **引擎只聽 loopback**，用只有 agent 知道的 port：行程綁 `127.0.0.1`（配方的 `{host}`），容器發布在 `127.0.0.1:<internal port>`。
  - agent 自己聽 replica **對外公布**的位址與 port（server 與 gateway 知道的那個），只有帶 `Authorization: Bearer <internal key>`
    的請求才轉給引擎，**每個路徑、每個 method** 都一樣（以固定時間比對 key）；其他一律 401 `replica_key_required`，到不了引擎。
    這補上引擎自己沒擋的地方：vLLM 0.35 只在 `/v1`、`/v2`、`/inference`、`/cohere` 檢查自己的 key，`/invocations`、`/rerank`、
    `/score`、`/pooling`、`/classify`、`/tokenize` 原本誰都能用。
  - 內容雙向串流、不暫存（SSE、chunked 與 multipart 上傳、大型回應）；client 斷線就關掉往引擎的連線；hop-by-hop header 會拿掉。
    引擎沒起來時 guard 直接關掉連線不回應，gateway 就改試下一個 replica。
  - guard 沒有任何開放的路徑，連 `/health` 也沒有：agent 直接到引擎的 loopback port 做 health check。行程引擎若被發現聽在
    loopback 以外（配方沒用 `{host}`），會被停掉並標為失敗。
  - 引擎仍然會從**環境變數**拿到 key（vLLM `VLLM_API_KEY`、llama.cpp `LLAMA_API_KEY`、speaches `API_KEY`；配方用 `api_key_env`
    指定變數名），絕不放在命令列，多一層防護。沒有 `api_key_env` 的配方一樣有 guard。
  - guard 在 agent 裡。**agent 停著的時候，它的 replica 從外面連不到**（引擎繼續跑）；agent 重新啟動後會接手它們，server 一送來 key
    就重新打開 guard。能在那台機器上執行程式的人（包括跑在那裡的 Forgeyard workload）連得到 loopback port；在那裡，引擎自己的 key
    仍然守著它的 `/v1` 路徑。
  - 舊版 agent 啟動的 replica，新 agent 拿到 key 後會重新啟動在 guard 後面（對外 port 不變）；M4 之前的則要重新放置才有 key
    （把部署停止再啟動）。一般 workload（不是模型）以前只有公開在 `/x/` 時才有 guard（見下；1.5.3 移除）。

真機檢查：`scripts/accept_m4.py`。

### 在 /x/ 的 workload（1.3，通用直通；1.4 淘汰、1.5.3 移除）

**1.5.3 移除**（#89，見上面的〈應用程式離開 Forgeyard〉）：`/x/` 回 410，範本也已移除。以下是它原本的設計紀錄。

不是對話、嵌入、語音或圖片模型的東西（偵測、分割、深度估計、Triton 或 KServe 模型、FastAPI 或 BentoML 服務），以 service
workload 執行，並**公開**在 gateway 後面的 **`https://<server>:7860/x/<name>/…`**，使用和 `/v1` 相同的 API key、限制與用量。研究與
決策記錄在 issue #23；程式碼在 `forgeyard/gateway/passthrough.py` 與 `forgeyard/workloads/expose.py`。

- **設定：** workload 的 `gateway`（`expose`、`port`、`read_timeout` 600 秒、`max_body_mb` 32、每個 replica 的 `concurrency`、
  每把 key 的 `key_concurrency`），放在 spec 旁邊、絕不放進 spec（agent 用 `extra="forbid"` 驗證 spec），執行中也能修改。由管理員
  與 operator 設定，並寫入稽核紀錄（`workload.gateway_changed`）。
- **在 key guard 後面：** 公開的 replica 在放置時拿到內部 key，只送給列出 `workload_guard` 的 agent，格式是
  `replica_key {env: null, strip: true}`；其他 agent 不會被放置（並說明原因）。程式聽在 loopback（行程參數裡的
  `${BIND_ADDRESS}`；容器發布在 loopback），guard 佔住對外 port，檢查 key 後**把它拿掉**，agent 的 health check 也絕不帶它。公開
  執行中的 workload 時，已放置的 replica 會拿到 key，由 agent 重新啟動到 guard 後面。關掉公開會立刻關閉 `/x/`；guard 會留到
  workload 重新啟動為止（安全的方向）。
- **Key：** `api_keys.workloads` = `none`（預設；1.3 之前的每把 key，migration `0013_passthrough`）| `listed`（`workload_list`）|
  `all`；管理員設定別人的 key 時對擁有者鎖定，和雲端設定一樣。`none` 的 key 拿到 403 `workloads_not_allowed`；不能呼叫的 workload
  回 404 `workload_not_found`，和不存在的一樣。
- **請求：** 只接受 `Authorization: Bearer fyk_…`。路徑從原始請求路徑讀取；`.` 路徑段、編碼過的 `.`、`/` 或 `\`、反斜線、控制字元
  與非 ASCII 位元組一律拒絕（400 `invalid_path`），絕不正規化（httpx 會摺疊 `..`，程式卻會解碼 `%2e%2e`）。前綴拿掉，查詢字串保留。
  hop-by-hop、`Authorization`、`Cookie`、`Forwarded`、`X-Forwarded-*`、`X-Real-IP` 與 `X-Forgeyard-*` 拿掉；重新設定
  `X-Forwarded-For/-Proto/-Host`、`X-Forwarded-Prefix` 與 `X-Request-Id`。本文最多讀 `max_body_mb`（413），所以連不到的 replica
  可以跳過、改試下一個。
- **回應：** 原始位元組（`aiter_raw`，壓縮的本文保留 `Content-Encoding` 與 `Content-Length`），一到就轉送。`Set-Cookie`、
  `Access-Control-*`、HSTS、`Clear-Site-Data`、`Alt-Svc`、`Service-Worker-Allowed`、回報類標頭與 `X-Forgeyard-*` 拿掉，並**強制**
  `Content-Security-Policy: sandbox; default-src 'none'; frame-ancestors 'none'`、`nosniff`、`DENY`、`no-store`、
  `Cross-Origin-Resource-Policy: same-origin` 與 `Referrer-Policy: no-referrer`：從 `/x/` 送出的 HTML 或 script 跑在不透明的
  origin，絕不是 console 的 origin（console 的 CSRF 檢查是自訂標頭加同源，同源的 script 會通過）。不跟隨轉址；指向 workload 的
  `Location` / `Content-Location` 改寫到 `/x/<name>` 底下。guard 自己的拒絕（它的 realm）變成 502 `replica_refused_key`；程式自己的
  401 照樣轉送。中途斷掉的串流會讓連線在未完成時結束。
- **限制：** key 的 rpm（沒有 tpm）、每個 replica 的同時請求數（429 `workload_busy`）與每把 key 的同時請求數（429 `key_busy`），
  `Retry-After: 1`；連線逾時 `GATEWAY_CONNECT_TIMEOUT`，之後每次讀取 `read_timeout`（504）。client 離開會關掉往上游的請求。
- **用量：** `usage_daily` 裡的模型 `x:<name>`，含 `bytes_in`、`bytes_out` 與 `busy_ms`（migration 0012 的欄位）、請求數、錯誤與延遲。
- **1.3 不做：** WebSocket 與 gRPC（需要端到端的 HTTP/2 trailer）、瀏覽器介面（需要自己的主機名稱與 `*.x.<server>` 萬用憑證）、
  超過上限的本文串流轉送、上游回報的單位、非同步工作 API、雲端溢出。

**現成範本**（`forgeyard/workloads/templates.py`、`GET /api/workloads/templates`）：物件偵測（RT-DETRv2 R18）、影像分割（SAM 2.1
Hiera tiny）與深度估計（Depth Anything V2 Small），全部 Apache-2.0（不用 AGPL-3.0 的 Ultralytics YOLO；不用 CC-BY-NC 的 Depth
Anything Base 或 Large）。沒有官方映像檔能以固定版本、可離線的方式為這些模型提供 HTTP API（Triton 需要模型倉庫，映像檔帶有 NVIDIA
的容器授權；TorchServe 已封存；Hugging Face 的 inference toolkit 啟動時才下載模型），所以 Forgeyard 自己提供一個小型 server：
`images/vision`（transformers 上的 FastAPI），三種任務共用一個映像檔（`--task`），模型以固定 revision 包在裡面，相依套件以雜湊值固定，
base 以 digest 固定，以無特權使用者執行。每次發布時推送 `forgeyard-vision:X.Y.Z`（CPU，amd64 與 arm64）與 `X.Y.Z-cuda`（torch cu130，
amd64）；CI 會建置 CPU 版本，並在沒有網路的情況下對每個任務做 smoke test。範本就是一般的 workload 規格（CUDA 版本以記憶體共用一張
NVIDIA 卡，或 CPU 版本），並開啟 `gateway.expose`；console 用它填好新增 workload 的表單。離線時用 `docker save` / `docker load` 搬 tag。

真機檢查：`scripts/accept_x.py`（`--templates`）。

## 雲端供應商與分層路由（1.2）

閘道也可以把請求送到 Forgeyard 以外的模型 API，但本機優先。2026-11-11 研究過 LiteLLM、OpenRouter、Portkey、Envoy 的 AI gateway、
Kong 與 GPUStack 之後決定。

- **上游只用 OpenAI 相容端點。** Forgeyard 以 OpenAI 的格式呼叫各供應商自己的相容端點（OpenAI、Anthropic `…/v1/`、Gemini
  `…/v1beta/openai/`、Azure OpenAI 的 v1 API、OpenRouter、任何 OpenAI 相容伺服器），回應原樣傳回。每種供應商有一張小小的
  **quirks 表**（`forgeyard/gateway/quirks.py`）處理差異：金鑰怎麼送（Bearer、Azure 的 `api-key`、Anthropic 的 `x-api-key` 與版本）、
  拿掉只有引擎才認得的參數（`chat_template_kwargs`、`top_k`、`guided_*`、llama.cpp 的取樣設定…）、OpenAI 與 Azure 的 `max_tokens`
  改名、Gemini 的 `models/` 前綴，以及怎麼讀回 `usage`（快取與推理 token；Anthropic 的永遠是空的）。不做原生翻譯：各端點少了什麼
  寫在文件裡（docs/guide/cloud-providers.md），而不是藏起來。**不用 LiteLLM**，不論當函式庫或 sidecar：它在 2026 年兩度在 PyPI
  上被植入惡意程式（3 月的 1.82.7/1.82.8，經由被入侵的 CI 工具；10 月的 1.107.0 與其 Docker 映像，會讀取 proxy 的憑證資料表），
  而且它自己的金鑰與預算系統會和 Forgeyard 的重疊。
- **供應商**（`providers`、`provider_models`；**Cloud → Providers** 頁，只有 admin）。供應商包含種類、base URL、加密的金鑰、最多 16 個額外
  header（不是機密；用來帶金鑰的名稱、`Host` 與 `Cookie` 會被拒絕）、可選的回應逾時（1–3600 秒）、是否**在你的網路外**（依種類預設：
  除了 *OpenAI-compatible server* 都是），以及（只有在網路內時）是否允許純 http。它的每個模型提供 `openai-chat` 或
  `openai-embeddings`，可以額外拿掉參數（`drop_params`），並帶有價格。**Test connection** 帶著金鑰呼叫 `GET {base}/models`；
  **Import from /models** 列出可以加入的模型。模型還在路由裡的供應商不能刪除（409）。**Clone** 會複製它、它的模型、價格與預算，
  但不含金鑰，而且是停用狀態。

  | 種類 | 金鑰怎麼送 | 差異 |
  |---|---|---|
  | OpenAI | `Authorization: Bearer` | `max_tokens` 改送 `max_completion_tokens` |
  | Anthropic | Bearer、`x-api-key`、`anthropic-version: 2023-06-01` | 沒有 embeddings；用量沒有快取 token（`reports_cached` 為 false）；拿掉 `response_format: {"type": "text"}` |
  | Google Gemini | Bearer | 列出的 id 拿掉 `models/` |
  | Azure OpenAI | `api-key` | 要填自己的 base URL（v1 API）；`max_tokens` 改名 |
  | OpenRouter | Bearer | 保留 `top_k`、`min_p`、`repetition_penalty`；回報每個請求的費用 |
  | OpenAI-compatible server | Bearer，金鑰可省略 | 預設在網路內；什麼都不拿掉 |

  除了最後一種，每種都會在送出時拿掉只有引擎才認得的參數（`chat_template_kwargs`、`guided_*`、llama.cpp 的取樣設定、`top_k`…）。
- **讀回用量**（`quirks.read_usage`）：`prompt_tokens`、`completion_tokens`、快取（`prompt_tokens_details.cached_tokens`）、快取寫入
  （OpenRouter 的 `cache_write_tokens`）、推理（`completion_tokens_details.reasoning_tokens`）、回報的 `usage.cost`，以及 Anthropic
  的原生名稱（`input_tokens`、`output_tokens`、`cache_read_input_tokens`、`cache_creation_input_tokens`，此時 prompt 是三種輸入的總和）。
  **Gemini** 的相容端點不把思考 token 算進 `completion_tokens`，只算在 `total_tokens`：當 `total_tokens` 大於 prompt 加 completion，
  差額會加到 completion 與推理 token，因此和 Google 的計費一樣以輸出價格計價。快取 token 不超過 prompt，推理 token 不超過 completion。
  速率限制以同一份讀數的 prompt 加 completion 計算。
- **路由與目標。** 路由是一個 served name，加上分層的目標（`route_targets`）：本機部署與供應商的模型，每個目標有開關；供應商目標
  另有權重（1–100）。部署會建立自己的路由（第 0 層就是它自己），不能拿掉這個目標，刪除時一起刪；admin 可以加層，或自己建立路由
  （只有雲端，或多個部署共用一個名稱）。最多 8 層、32 個目標；served name 在所有路由中不能重複；供應商目標只能放在 chat 或
  embeddings 路由，模型也要相符。每個登入的人都能讀路由（含是否可用，以及種類：local、mixed 或 cloud）；admin 才能修改（稽核紀錄
  `route.created`、`route.changed`、`route.deleted`）。migration 0009 把既有的每條路由都變成一個第 0 層目標，upstream model
  名稱不變，所以行為完全和以前一樣。
- **在 console 的位置**（1.4，#81）。部署自己的路由就是它的**分流與備援**（1.5.4 之前叫「雲端備援」：後面的層也可以放另一個本機部署），在部署的頁面上編輯；Serving 清單會標出有雲端層的部署
  （*→ Gemini*）。admin 自己建立的路由在 **Cloud → Cloud models**：裡面有供應商模型的是*雲端模型*，其他列在 *Other names for
  deployments*；每個部署的頁面會連到它另外回應的名稱。console 用「分流與備援」和「雲端模型」，「路由」只留作 API 的用語
  （`/api/routes`）。舊網址（`?tab=routes`、`/models/routes/<id>`、`/providers…`）會轉址。
- **溢出規則，只在第一個 byte 之前。** 這一層 *unavailable*（沒有就緒的副本、每個連線都失敗）、*busy*（每個就緒副本經由這台
  server 處理中的請求數都達到部署的 `concurrency`；名額是原子地取得的，兩個請求不會同時拿到最後一個；`wait_ms` 會先等名額）或
  *refusing*（429 或 503）時，才用下一層。*too long*（估計的提示加上 `max_tokens` 超過部署的 `context`）只有路由選擇時才算。
  其他 4xx、請求送出後逾時、副本拒絕內部金鑰、用戶端離開、或串流進行中，都絕不溢出。並行上限、`wait_ms`（0–10,000 毫秒，每 25
  毫秒檢查一次）與太長的檢查，只在後面還有東西可以接手時（同一層或之後的層）才適用；沒有 `concurrency` 的部署永遠不算忙碌，沒有
  `context` 的永遠放得下。提示以它的 UTF-8 大小（messages、prompt 或 input）÷ 3，加上 `max_completion_tokens` 或 `max_tokens` 估計。
  如果本機是忙碌、而之後每一層都失敗，請求最後還是會送到負載最輕的本機副本，不再受 `concurrency` 限制（由引擎排隊），
  並拿掉 `X-Forgeyard-Spilled`。沒有其他目標能取代的本機 429 或 503 會原樣轉回。
- **雲端層**依權重（加權洗牌）嘗試目標；回應 429 或 5xx、連不上、重新導向或被對外連線規則拒絕的目標會冷卻
  30 秒（`balancer.PROVIDER_COOLDOWN`，或依它的 `Retry-After`／`retry-after-ms`，最多 5 分鐘），排到最後才試，而不是跳過。沒有
  其他目標時（最後一層），不超過 2 秒（`proxy.RETRY_AFTER_CAP`）的 `Retry-After` 會等一次。供應商的回應會變成：429 → 429
  `provider_rate_limited`（附它的 `Retry-After`）；5xx → 502 `provider_error`；401、403 或 407 → 立刻回 502 `provider_auth_failed`，
  不再試其他目標（絕不回 401 讓用戶端以為是自己的金鑰有問題）；重新導向 → 502 `provider_redirect`，絕不跟隨；其他 4xx 保留狀態碼與
  供應商的 `code`，訊息前加上供應商名稱，看起來像金鑰的字串會被拿掉。送出後逾時是 504 `provider_timeout`，不會改試別的。
- **誰可以把資料送出去。** 每把 API key 有 `cloud` = `off`（1.2 以前的每把 key，也是預設值）／`fallback`（只能當溢出目標：
  雲端目標只用在某一層之後，而那一層要有部署或網路內的供應商，所以不會和本機在同一層）／`on`（也包括只有雲端的模型）。對 `off`
  與 `fallback` 的 key，只有雲端的模型會回 404 且不會列出。admin 設定預設值與一般人替自己的 key 能設的上限（一開始取自
  `GATEWAY_CLOUD_DEFAULT` 與 `GATEWAY_CLOUD_MAX`，之後存在資料庫；預設值不能高於上限；稽核紀錄 `api_key_cloud.changed`）。
  修改它們不會改寫任何 key，但上限在每個請求都會套用：個人自己設得比上限高的 key，會照上限運作（key 清單裡的
  `effective_cloud`），直到上限調回來；admin 鎖定的值和 admin 自己的 key 不受上限限制。admin 替別人的 key 設的值會像限制一樣鎖定；使用者清空自己 key 的值時會拿到預設值。標示在你網路內的
  供應商（VPN 上的 vLLM）不算雲端。標示 `local_only` 的路由與帶 `X-Forgeyard-Local-Only: 1`（或 `true`、`yes`、`on`）的請求絕不
  使用雲端目標。只有 chat、completions 與 embeddings 會送到供應商。回應帶 `X-Forgeyard-Target`，溢出時另有 `X-Forgeyard-Spilled`
  （`unavailable`、`busy`、`refused`、`too_long` 或 `budget`），預算讓請求沒送到某個供應商時另有 `X-Forgeyard-Budget-Exhausted`。
- **對外連線。** 供應商用獨立的 HTTP client：驗證 TLS（可加 `EGRESS_CA_FILE`）、絕不跟隨重新導向、絕不用環境變數裡的 proxy
  （改用 `EGRESS_PROXY`）、`EGRESS_ALLOWED_HOSTS`。只允許 https；雲端供應商必須解析到公開位址；私有位址只給網路內的供應商，
  純 http 要 admin 為它開啟（而且絕不連到公開位址）；link-local、metadata（169.254.169.254、fd00:ec2::254、100.100.100.200）、
  multicast、保留與未指定位址一律拒絕；CGNAT（100.64.0.0/10）算私有位址。base URL 帶帳密、query 或 fragment 會被拒絕。每次請求前都
  會解析（快取 30 秒）並檢查名稱，連線直接連到檢查過的位址（TLS 仍然驗證名稱）。設定 `EGRESS_PROXY` 時由 proxy 解析名稱，所以只會
  檢查 IP 位址，限制名稱的是 `EGRESS_ALLOWED_HOSTS`。逾時：`PROVIDER_CONNECT_TIMEOUT`（10 秒）、`PROVIDER_READ_TIMEOUT`（300 秒，或
  供應商自己的設定）。
- **供應商金鑰**是 `EncryptedText("providers.api_key")`：只能寫入（API 只顯示最後四個字元）、絕不寫入記錄、稽核或回應、
  **Clone** 時絕不複製（複本沒有金鑰且停用），`secrets reset` 時會被丟棄。
- **用量**列記錄目標（`local` 或 `pm:<provider model id>`）、快取與推理 token、溢出的請求數與費用，所以能依供應商與模型顯示費用。
- **費用**（`forgeyard/gateway/pricing.py`），只用美元。請求在結束時計價一次；之後改價格絕不會改寫已經算過的數字。
  - 本機副本與你網路內的供應商費用是 0。
  - 上游回報的費用（`usage.cost`，OpenRouter）照用。
  - 否則：(prompt − 快取 − 快取寫入) × 輸入 + 快取 × 快取輸入 + 快取寫入 × 快取寫入價格 + completion × 輸出，價格單位是每百萬 token 的
    微美元。推理 token 包含在 completion 裡，只以輸出價格計一次。
  - 用到的 token 沒有輸入或輸出價格：費用未知（NULL，算作 *unpriced*），而不是 0。沒有快取或快取寫入價格：改用輸入價格，費用標為
    *estimated*；送到不回報快取 token 的種類（Anthropic）、有 prompt 的請求也一樣。
  - 完全沒有 token：上游拒絕或失敗時是 0（供應商不收這些錢）；上游有回答時是 unpriced（用量送達前就關閉的串流）。
  - 費用以皮美元加總，每列用量寫入時取整到微美元，餘數帶到下一次，所以大量很小的請求加起來仍然精確。
- **價格**存在供應商模型上：輸入、輸出、快取輸入與快取寫入，各自可選，並記錄來源（`manual` 或 `openrouter`）、時間，以及對應的
  OpenRouter id。只有網路外供應商的模型會計價。**Refresh prices from OpenRouter**（admin，`forgeyard/api/prices.py`）讀取 OpenRouter
  的公開模型清單（`https://openrouter.ai/api/v1/models`，不送金鑰，走對外連線規則），回傳預覽：每個模型、它的對應、新舊價格。對應分成 `confirmed`
  （已存的 id）、`exact`（OpenRouter 供應商自己的 id）、`suggested`（種類的 OpenRouter 廠商加上原名、拿掉日期後綴的名稱，或把版本的
  `-` 換成 `.`；名稱本身有 `/` 時就用它）、`not_listed` 或 `none`；admin 可以輸入一個 id 來比較。**Apply** 會重新讀取清單，只寫入
  勾選、而且價格仍和預覽相同的列（否則以 `changed` 略過），只有要求時才覆蓋手動輸入的價格，並記錄 `provider.prices_refreshed`。
  OpenRouter 每 token 的字串會精確換算；負數（「依情況而定」）或讀不懂的價格算未知。沒有背景同步，也沒有內建的價格表。
- **預算**（`forgeyard/gateway/budgets.py`、`forgeyard/api/budgets.py`）：雲端請求每個 UTC 日曆月可以花的金額，單位微美元（最多
  10^15），設在 **API key**（主人設定，或 admin 設定並鎖定）、**個人**（admin，`user.budget_changed`）或**供應商**（admin，
  `provider.changed`）上；設為 null 就移除。只適用於網路外的供應商。
  - **帳本。** server 行程裡的一份記憶體內帳本，在鎖之下運作：本月每個 key、個人與供應商的已花費與已預留金額，單位皮美元。每個月
    第一次需要時，從 `usage_daily.cost_micros` 讀入（先寫入用量紀錄器還沒寫的部分；供應商的花費透過它的供應商模型計算），只要有
    預算適用，就會在路由之前於事件迴圈之外讀取。讀不到時，預算之下不送任何雲端請求（503 `budget_unavailable`）。
  - **預留。** 請求送到網路外的供應商之前，先估計它最多花多少：prompt 以 messages、prompt、input、tools 與 functions 的 UTF-8 大小
    ÷ 3 無條件進位，加上（`max_completion_tokens` 或 `max_tokens`，沒有就用 `BUDGET_DEFAULT_MAX_TOKENS` = 4096）× `n`（2–128）個
    completion token（embeddings 沒有），以模型的價格計算。這筆金額一次對每個適用的預算預留；只要已花費 + 已預留 + 這個請求超過其中
    一個預算，或模型沒有價格（OpenRouter 也一樣，因為它事後才回報費用），就略過這個目標，下一個目標、下一層或忙碌的本機副本仍然
    可以處理它。
  - **結算與釋放。** 請求結束時，預留換成它的實際費用，加到 key、個人與供應商上（和計入用量在同一把鎖之下，所以讀入時剛好算一次）。
    失敗或被拒絕的請求會釋放預留。有回答、費用卻未知的請求以它的預留計算，只存在記憶體裡，直到 server 重新啟動。
  - **402。** 沒有其他目標能處理時：`402`（type `insufficient_quota`），code 是 `budget_exhausted` 或 `budget_unpriced`，另附一個
    `budget` 物件（範圍、名稱、預算、已花費、已預留與這個請求的金額，單位微美元，以及月份與 `resets_at`），以及
    `X-Forgeyard-Budget-Exhausted`（`key`、`person`、`provider:<name>`）；由其他目標成功回答時也會帶這個 header。用 402 是因為
    OpenAI 的 SDK 會重試 429 但不重試 402，而在月底之前重試也沒有用。
  - **警示。** 預算到 80% 與 100% 時，每個範圍、月份與門檻各一次：`budget_alerts` 資料表（唯一，所以重新啟動後也只有一次），以及稽核
    事件 `budget.warning` 或 `budget.exhausted`（操作者 `forgeyard`）。在請求預留與結算時檢查，所以預算調低到本月花費以下時，下一個
    請求就會警示；花費加預留已超過 80% 時被拒絕的請求，算作到達 100%。和用量一起，每 5 秒以及關機時寫入。
  - `GET /api/budgets`（admin：`?everyone=true`）回傳月份、`resets_at`，以及每個 key、個人與供應商的預算、已花費、已預留、使用比例
    與等級（`ok`、80% 起 `warning`、100% 起 `exhausted`；預算為 0 時是 exhausted）。API keys 頁、**Usage → Cost**（*Budgets this
    month*）與供應商的頁面會顯示它們。
- **1.2 不做：**Anthropic 或 Gemini 的原生翻譯與 `/v1/messages` 直通；Responses API、batch、檔案、圖片（1.3 中帶媒體的請求也只留在本機）；雲端的 rerank、score、
  語音；串流中途切換；雲端之間依成本、延遲或語意的路由；黏著路由；Entra ID、Vertex 或 Bedrock 認證。

## 帳號與登入

- **角色：** `admin` 管理使用者、機器與其 GPU allowlist、模型目錄、配方與模型來源、雲端供應商、路由與價格、key 的雲端設定，以及
  個人與供應商的預算，並看稽核紀錄；`operator` 執行 workload 與部署模型（1.7.1，#465：改成團隊角色，member < operator < manager；全站角色只剩 `admin` 和 `user`，`users.pool_operator` 讓人成為共用機器（不屬於任何團隊的機器）的操作員；機器透過 `node_teams` 屬於團隊，只有管理員、該團隊的操作員看得到，不屬於團隊的機器每位操作員都看得到；forgeyard/machines/sight.py）；`user` 可以瀏覽，並透過 playground 與自己的 API key
  使用已部署的模型、看自己的用量。
  **owner**（第一個帳號）永遠是 admin，不能被降級、停用或刪除，所以不會有人把管理權整個鎖死。
- **密碼：** argon2id；至少 12 字元；常見密碼（含尾巴加數字或符號的變形）與包含使用者名稱的密碼會被拒絕。
- **新使用者**由 admin 建立，admin 拿到一條**一次性連結**（72 小時）轉交對方，由本人自己設定密碼；
  admin 也可以用同樣方式發出重設密碼的連結（24 小時）。token 放在網址的 `#` 後面，不會進到伺服器 log 或 `Referer`。
- **自行註冊**預設關閉。`REGISTRATION=approval` 時可以申請帳號，會先處於 *pending*，等 admin 核准。
- **Session 存在伺服器端。** Cookie（`HttpOnly`、`SameSite=Strict`，HTTPS 時加 `Secure`）只放隨機 token，
  資料庫只存它的 SHA-256。登出、改密碼、停用帳號或 admin 強制登出後，下一個請求就失效——複製走的
  cookie 也不能用。閒置 2 小時、最長 7 天就結束，都在伺服器端檢查。*My account* 可以看到並登出每個 session。
- **速率限制：** 同一帳號失敗 5 次後，每次重試都要等待（2 秒起倍增，最多 5 分鐘）；同一 IP 15 分鐘內失敗 30 次也要等。
  不會永久鎖定，速率限制也絕不會把人登出。`X-Forwarded-For` 只採信 `TRUSTED_PROXIES`。
- **請求防護：** Host 不是自己的名稱回 **421**（防 DNS rebinding）；對 `/api` 的寫入必須帶 `X-Forgeyard: 1`，
  瀏覽器有送 `Origin`／`Referer` 時必須同源。
- **稽核紀錄：** 登入、登入失敗、所有帳號變更，以及機器、模型、配方、部署、workload、key、供應商、路由與價格的變更，還有預算
  警示，含操作者、對象與來源 IP。
- **靜態加密的機密：** Hugging Face token、replica 內部金鑰、workload 環境變數的值與雲端供應商的 API key 以 AES-256-GCM 加密儲存，金鑰不在資料庫裡
  （`data/secret.key`，權限 0600；或 `FORGEYARD_SECRET_KEY_FILE`／`FORGEYARD_SECRET_KEY`）。金鑰不見或不對時 server 拒絕啟動，
  而不是另做一把新的蓋過舊的機密。金鑰真的遺失時，`python -m forgeyard secrets reset --yes` 重新開始：token 與供應商金鑰要重新輸入，
  replica 換新金鑰重新啟動。密碼、session、API key 與加入 token 是雜湊，不是加密。
- UI 只在 **401** 時跳到登入頁（403、429、5xx 都不會），登入後回到原本那一頁。

## 容器映像檔

兩個映像檔都從這個 repository 建置，在推送版本 tag `vX.Y.Z` 時由 `.github/workflows/publish-images.yml`
發布到 Docker Hub：`docker.io/tonyhuang1101/forgeyard`（伺服器，`Dockerfile.server`）與
`docker.io/tonyhuang1101/forgeyard-agent`（`Dockerfile.agent`）。

- **名稱只寫在一個地方。**`forgeyard/install/images.py` 存放 Docker Hub 的 namespace（`DOCKERHUB_NAMESPACE`）
  與 repository 名稱。發布的 workflow 從這裡讀取（`scripts/publish_plan.py`），伺服器在 **Add a machine** 產生
  agent 的 `docker run` 時也是。namespace 是空的就代表還沒有發布：頁面會改用本機建置的
  `forgeyard-agent:<version>`，並顯示它的 `docker build`。
- **agent 的 tag 就是伺服器的版本**，所以機器上跑的永遠是和伺服器同版本的 agent。`AGENT_IMAGE` 可以換掉
  repository（鏡像站、私有 registry）、tag，或加上 digest；因為它會出現在使用者貼上的指令裡，啟動時會依
  Docker 的映像檔名稱語法檢查。
- **平台：**linux/amd64 與 linux/arm64，用 buildx 建置（arm64 在 runner 上透過 QEMU）。伺服器的網頁介面只在
  建置平台上的 node 階段建置一次：每個平台的產出都一樣。agent 的 ROCm 輔助套件（libdrm）和 ROCm 一樣只有
  amd64；NVML 則來自純 Python 套件，兩個平台都有。
- **伺服器映像檔**完全依照 `uv.lock` 安裝（不含 dev 群組，含 PostgreSQL），以 uid 10001 執行，把
  `DATA_DIR=/data` 放在 volume 裡，在 `0.0.0.0:7860` 監聽。它的 `HEALTHCHECK`
  （`forgeyard/install/healthcheck.py`）透過容器的 loopback 詢問 `/api/health`，不驗證憑證：請求不會離開容器，
  也不帶任何憑據；驗證反而會因為和健康無關的原因失敗（自己的憑證上寫的是對外的主機名稱）。
- **tag：**`X.Y.Z`、`X.Y` 與 `latest`；預發布版本只有 `X.Y.Z`。tag 和 `forgeyard/__init__.py` 的版本不符時，
  workflow 會停止。每個映像檔都有 OCI 標籤、provenance（`mode=max`）與 SBOM；從 1.7.1 起另有 cosign keyless 簽章（該 job 取得 `id-token: write`；cosign 在登入 Docker Hub 前安裝，最後一次推送到登出之間只跑 `cosign sign`；簽完再用 SECURITY.md 的指令驗證）。推送後會用 digest 拉回 amd64
  映像檔，跑和 CI 相同的冒煙測試（`scripts/agent_image_smoke.sh`、`scripts/server_image_smoke.sh`）；
  digest 會寫進該次執行的摘要。
- **沒有 Docker Hub 的 secrets**（`DOCKERHUB_USERNAME`、`DOCKERHUB_TOKEN`）或 namespace，或在分支上手動執行時，
  workflow 仍會為兩個平台建置兩個映像檔、對 amd64 映像檔跑冒煙測試，並以綠燈結束，用提示說明為什麼沒有推送。

## 設定與設定顧問（1.3）

- **啟動時驗證。** server 無法使用的值會讓它停止啟動，並指出設定名稱與可以填的值（`TLS`、`REGISTRATION`、`COOKIE_SECURE`、
  雲端等級、數字，以及 `TLS_CERT_FILE`／`TLS_KEY_FILE` 只設其中一個）。其他出乎意料的情況一律是警告，絕不拒絕：
  `forgeyard/settings_check.py` 找出 `.env` 或環境裡不是設定的名稱（和 agent 一樣附上「你是不是指」）、被另一個設定變得沒有作用的設定
  （`TLS=off` 時的 `TLS_*`、沒有自己的憑證時的 `TLS_CA_FILE`、兩個機密金鑰設定都有設）、有風險的值（離線時間少於 2.5 次心跳、
  允許私有位址的開關、HTTPS 下的 `COOKIE_SECURE=false`）、設定完成後還留著的設定用值，以及被資料庫覆蓋的環境變數初始值。
  server 啟動時把每一項寫進 log（`Settings: …`）。
- **設定顧問**（`forgeyard/advisor.py`、`GET /api/advisor`，只限 admin）在頁面要求時，對設定、資料庫與各 agent 最後一次的回報
  執行一串小檢查；它自己不儲存任何東西。一項檢查結果是 `{id, severity, title, detail, fix_url, fix_label, scope, pages}`：
  `scope` 指出對象（`machine:3`、`key:12`、`route:4`），`pages` 指出 UI 在哪些頁面以橫幅顯示它。*error* 是現在就壞了或不安全，
  *warning* 是可能會花錢、外洩或壞掉，*info* 是沒有作用或出乎意料。拋出例外的檢查會被記錄並略過，所以一個 bug 絕不會蓋掉其他結果。
  檢查清單在指南的參考資料（*Setup health checks*）；有測試確保它完整。
- **在哪裡顯示**（決策 D8）：**Get started → Setup health** 列出全部，頂端列顯示錯誤與警告的數量，每個頁面（Machines、Serving、API keys、
  Cloud、雲端模型、部署、Users）以橫幅顯示自己的結果。一般 user 與 operator 都看不到。
- **延後提醒**是每位 admin、每項結果（`id@scope`）各自的，為期 30 天，存在使用者的 `preferences` JSON（`advisor_snoozed`），
  所以不需要 migration。error 不能延後。延後的結果如果仍然成立，30 天後會再出現。
- **機密金鑰備份**（決策 D5）：在 admin 勾選 *I have a backup of key id X* 之前一直是警告。勾選是一筆 `server_settings`
  （`secret_key_backup`：金鑰 id、誰、何時），和目前的金鑰 id 比對，所以換了新金鑰提醒就會回來。過時的 id 會被拒絕（409）。
  1.4.2 起（#127）金鑰只有一種方式離開 server：admin 再輸入一次密碼（套用登入延遲、記入稽核）後，連同 CA 的金鑰和憑證，
  用自己選的通關密語加密下載（Argon2id + AES-256-GCM，有版本且經過驗證的標頭）；下載會寫入同一筆設定（`how: download`）
  並記入稽核。`secrets restore` 把它放回去。
- **新設定的規則**寫在 `CONTRIBUTING.md`：預設值要能用、要有文件（有測試比對 `Settings`、`.env.example` 與參考資料）、
  除非必要都算進階設定，而且設錯有風險時要加一項顧問檢查。

## 備份、還原與升級檢查（1.7.0，#195）

- **一個封存檔，線上產生。** `forgeyard/backup/make.py` 用 `VACUUM INTO` 複製 SQLite（server 寫入時也是一致的快照；複本會跑
  `PRAGMA quick_check`），和 `secret.key`、CA 以及複本記錄的批次檔案放進同一個 tar，最後放 `manifest.json`（每個成員的 SHA-256）。
  PostgreSQL 由管理者自己 `pg_dump`（`--pg-dump-file`）；社群版的 server 不會自己執行它。
- **分塊加密。** 每個封存檔一把隨機資料金鑰；gzip 串流切成 1 MiB 的區塊，每塊用 AES-256-GCM 加密，nonce 是計數器加最後一塊的旗標，
  附加資料是標頭的雜湊。標頭被改、區塊順序被調換或檔案被截斷，都會在寫入任何東西之前被拒絕。收件者負責包住資料金鑰：
  密語收件者用 Argon2id 衍生的金鑰（和 `.fykey` 相同參數）；擴充套件可以加上自己的（`backup_recipients`、`backup_unwrap`）。
- **server 保存衍生的金鑰，不保存密語**，用 `secret.key` 封存（`server_settings` 的 `backup_key`），所以排程不需要人。
  緊急備援檔就是這把金鑰的文字檔。設定時要再輸入 admin 的密碼（沒有密碼時用 MFA 代碼），和下載金鑰備份一樣。
- **排程。** 一個迴圈每分鐘醒來一次；今天的時間到了、而且最後一次執行（`backup_runs`）在那之前開始，就該備份了。每天 03:00，
  保留 7 個，設定密語之前不會執行。保留數量只刪除名稱像封存檔的檔案；擴充套件可以改用自己的規則（`backup_retention`）。
- **還原只拒絕，不猜測。** 較新的 server 版本、這個安裝不認得的資料庫 revision、雜湊和 manifest 不同的成員、不是空的資料資料夾：
  一律拒絕，不寫入任何東西。較舊的封存檔沒問題：下次啟動會執行遷移。還原會寫下 `data/restored.json`；第一次啟動讀到它時會結束所有
  session、稽核 `server.restored`、寫入 `restored` 設定（在 admin 標示為已檢查前，顯示在備份頁面和設定健康檢查），然後移除標記。
  `--copy` 還會擋下所有對外訊息（`notify.sending()` 和擴充套件的匯出都檢查 `backup.state.outbound_held()`），直到 admin 解除。
- **分開的狀態在啟動時拒絕。** 資料庫記下它的 CA 指紋（`ca_fingerprint`）；`tls/` 不見了或不同時 server 不會啟動（結束碼 2），
  而且記有指紋時，`tls.ensure` 和副本的 CA 都不會產生新的。`tls forget-ca` 是明確的出路。擴充套件可以加上自己的檢查（`start_check`）。
- **升級檢查。** 每個 migration 都宣告 `forgeyard_effect`（`additive`、`rewrites`、`removes`）和說明；沒宣告的會讓測試失敗。
  `check-upgrade` 以唯讀方式打開資料庫，列出待執行的 migration、版本落後的 agent、擴充套件和最新的封存檔，結束碼 0/1/2；
  server 在遷移前也會記錄同樣的內容。`UPGRADE_REQUIRE_BACKUP_HOURS` 把「沒有近期備份」從警告改成拒絕。
