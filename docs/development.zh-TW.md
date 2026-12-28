# 開發

[English](development.md)

如何建置與測試 Forgeyard，以及程式碼裡各個東西放在哪裡。要回報問題或送出變更，請先看
[CONTRIBUTING.md](../CONTRIBUTING.md)（英文）；要安裝與使用 Forgeyard，請看[使用指南](guide/zh-TW/README.md)。

需要 Python 3.13 與 [uv](https://docs.astral.sh/uv/)、建置 UI 用的 Node 22.12+，只有建置容器映像檔時才需要 Docker。

## 建置與測試

```bash
uv sync --extra server
uv run --no-sync python -m pytest -q          # 後端測試（SQLite）；卡住的測試 5 分鐘後失敗，
                                               # 並印出每個執行緒的 stack（pytest-timeout）
uv run --no-sync ruff check .
TEST_DATABASE_URL=postgresql+psycopg://user:pw@host/db uv run --no-sync python -m pytest -q
                                               # 同一套測試跑在 PostgreSQL 上——會清空該資料庫（該角色需要
                                               # CREATEDB 權限，見下方「分片執行測試」）
cd web
npm run dev                                   # UI 在 :5173，API 轉到 https://127.0.0.1:7860
npm run lint && npm run typecheck && npm test && npm run build
cd ..
shellcheck -s sh forgeyard/install/install.sh  # 安裝腳本維持 POSIX sh
docker build -f Dockerfile.agent -t forgeyard-agent:dev . && scripts/agent_image_smoke.sh forgeyard-agent:dev
docker build -f Dockerfile.server -t forgeyard:dev . && scripts/server_image_smoke.sh forgeyard:dev
```

資料表變更一律走 Alembic（`forgeyard/migrations`）；啟動時執行 `upgrade head`，model 與 migration 不一致時會有測試失敗。測試編號（`FY-…`）在整個專案中唯一：兩個測試用了同一個編號（在名稱或 docstring 開頭）時，`tests/test_test_ids.py` 會失敗，並列出兩個位置。

執行 `uv lock`（或 Dependabot 更新 `uv.lock`）之後，請執行 `uv run --no-sync python -m forgeyard.install.requirements`：它會重寫 install.sh 安裝 agent 相依套件時使用的清單（含雜湊值，`forgeyard/install/agent-requirements*.txt`）；清單和 lock 不一致時 FY-INST-020 會失敗。

**Dependency audit** workflow（`.github/workflows/dependency-audit.yml`）會在每個 pull request 和推送到 dev、main 時執行：用 pip-audit 檢查 uv.lock 的執行期套件（所有 extra，不含 dev 群組），並對網頁 UI 執行 `npm audit --omit=dev`。它不是必要的檢查：沒有人動過的套件被公布新的弱點時，不該擋住其他工作；但結果變紅，就表示有相依套件要另開 pull request 更新。在本機執行同樣的檢查：

```bash
uv export --locked --no-dev --all-extras --format requirements-txt -o /tmp/requirements-audit.txt
uvx --from pip-audit==2.10.1 pip-audit -r /tmp/requirements-audit.txt --disable-pip
cd web && npm audit --omit=dev
```

## 以 digest 固定的推論引擎映像檔

內建配方的每個容器 variant 都以 `repo:tag@sha256:<index digest>` 指定映像檔，`forgeyard/recipes/images.lock.json`
記下正確副本會有的 id（每個平台的 manifest、config 與 content id）。agent 靠它檢查 `docker load` 載入的副本，伺服器也靠它把映像檔轉送給連不到 registry 的機器。
`scripts/pin_images.py` 對照 registry 檢查這兩者（有任何不同就以 1 結束）；`--write` 重新解析 tag，改寫配方與 lock。

- **升級推論引擎：**改配方裡的 tag，執行 `pin_images.py --write`，檢查 diff，跑測試。
- **Forgeyard 自己的視覺映像檔**（`images/vision`，配方 `vision` 與 1.5.4 起的 `transformers`）也一樣固定（1.4.1）。release
  會用該版的程式碼發布 `forgeyard-vision:X.Y.Z` 與 `X.Y.Z-cuda`，所以 digest 要在打 tag 之後才知道：**改過 `images/vision`
  的 release 之後**，另開一個小 PR 進 `dev`，把 `forgeyard/recipes/vision.yaml` **和** `forgeyard/recipes/transformers.yaml`
  （同一個映像檔）的兩個 tag 改成新版本，再執行 `pin_images.py --write`（FY-VIS-001、FY-VIS-019 與 FY-TFM-001 寫著固定的
  reference；FY-TFM-004 在固定的映像檔到 1.5.4 之前預期會被舊映像檔拒絕）。沒改到它的 release 就保留原本的固定：單是升級伺服器，視覺模型執行的映像檔永遠不會變。
- **Forgeyard 的訓練映像檔**（`images/train`，1.8.1，`trl-lora` 訓練配方）不以 digest 固定：配方以 `forgeyard_image`
  指定伺服器自己版本的 `forgeyard-train`，所以伺服器一定執行同一版的訓練程式。它的 Python 相依套件以雜湊值固定：改
  `images/train/requirements.in`，執行 `images/train/compile.sh`；CI 的 `train-image` 工作會在固定版本的 venv、CPU 映像檔與 CUDA 映像檔裡執行
  `selftest.py`（在 CPU 上真的訓練一次、以 exit 75 停止，再接續訓練）。在 CUDA 映像檔裡，自我測試也會編譯 Triton 的 GPU 驅動程式
  stub，這需要該映像檔內附的 C 編譯器（#654）。GPU 路徑本身只能在 GPU 上證明：正式版下 tag 前，先在真的顯示卡上用已發布的
  `-cuda` 與 `-rocm` 映像檔執行 `/app/selftest.py`。

## 擴充功能

從 1.6.1（#190）起，伺服器與主控台有一套小型的擴充介面，供另外發行的套件（企業版的套件）使用：不必 fork，就能加上頁面、API
路由、資料表和檢查。**它是內部介面，不是公開的外掛 API**：它跟著確切的版本走，任何一個版本都可能改變其中的 hook。擴充功能會註明它是為哪一個
Forgeyard 版本建置的，伺服器遇到其他版本就拒絕啟動。

- **伺服器**（`forgeyard/extensions.py`，裡面列出每個 hook 以及呼叫它的地方）：啟動時載入 `forgeyard.extensions` 群組裡的每個
  entry point；它的物件有 `name`、`version`、`requires`（確切的 Forgeyard 版本）、可選的 `edition`，以及 `register(reg)`。這些 hook
  可以加上 API router（排在社群版的之後）、一個 Alembic 遷移分支（啟動時執行 `upgrade heads`）、放置前的機器篩選與檢查、對每個閘道請求的檢查
  （只看記憶體裡的資料，在速率限制之前）、用量紀錄器寫入後的觀察者、設定健檢的項目、`GET /api/info` 列出的功能與稽核動作前綴、切換推論引擎版本的規則、
  背景工作和請求紀錄的保留下限（1.6.3），以及為自己的健檢項目定義通知事件種類，並提供分派與暫緩的 hook（1.6.4），
  還有身分相關的 hook（1.6.8）：第一次單一登入時要連結到哪個既有帳號、每次單一登入之後執行的 hook、對密碼登入、兩步驟驗證與自行註冊的檢查，哪些帳號由目錄管理（使用者 API 的 `managed_by`；這些帳號的電子郵件與刪除在那裡會被拒絕），以及管理員最多能設定幾個身分提供者（`identity_provider_limit`；沒有擴充功能時是 1）。
  目錄同步用 `forgeyard.accounts.set_status` 改帳號的狀態，跟使用者 API 用的是同一個函式。
  1.8.0（#196）起有三個 hook 為多台伺服器共用一個資料庫做準備：`leader(fn(name))` 決定哪一台伺服器執行只能由一台執行的工作
  （`LEADER_WORK`：把副本移出離線的機器、引擎試跑、批次派送、影片工作、警示判斷、備份與各種清理；以 `leader_only=True` 註冊的背景工作也是），
  `placement_lock(fn(db))` 在放置鎖裡面再加上跨伺服器的鎖（`forgeyard.workloads.placement.locked`），
  `startup_offline(fn(db))` 取代啟動時把所有機器標成離線的動作。使用 PostgreSQL 時，伺服器會持有資料庫的伺服器鎖（`forgeyard/serverlock.py`），
  旁邊已有另一台伺服器時拒絕啟動；除非每個 `several_servers(fn() -> bool)` hook 都回答 True（共用模式）。`stopping(fn())` 在關機時、
  交還鎖之前執行（交出 leader 租約）。執行中的伺服器每 5 秒檢查一次鎖，連線斷了就重新取得；這段期間若另一台伺服器已占用資料庫，
  它就停止（#542）。用量寫入器以 "gpu hours" 詢問 leader hook：副本占用的 GPU 時間只由 leader 累加，忙碌時間則由每台伺服器各自累加。
  沒有擴充功能時，每個 hook 都回傳社群版的預設值，`GET /api/info` 回答 `"edition": "community"`，其他一切照舊。hook 拋出例外時會記錄下來並放行：
  擴充功能的錯誤絕不會讓模型停止服務（leader hook 例外，這時跳過這一輪；放置鎖也例外，這時停止這次放置：重複執行可能把工作做兩次，或把同一張卡給兩個副本）。
- **主控台**（`web/src/ext/index.ts`）：頁面、選單連結、用量分頁、團隊頁區塊、設定健檢卡片，以及（1.6.4 起）通知頁分頁的空清單，
  由社群版的頁面顯示。通知頁分頁（`notifyTabs`：`{ id, feature, admin?, label: (t) => string, render: () => ReactNode }`，和用量分頁一樣）
  排在「通知管道」、「事件」、「送出紀錄」之後，用 `/notifications?tab=<id>` 開啟。帳號選單連結（1.6.8，`userMenuItems`：
  `{ to, feature, admin?, label: (t) => string, icon: ReactNode }`）排在帳號選單的「通知」之後，窄螢幕的選單裡也有，
  用在設定一次就好的頁面（企業版的授權頁）。擴充功能的建置會換掉這個檔案；
  每一項都註明它需要的功能，只有在 `GET /api/info` 列出該功能時才會顯示。1.6.4 起，`findingTexts` 讓擴充功能自己的設定健檢項目以主控台的語言顯示：
  依項目 id 提供 `title(lang, facts)` 和 `detail(lang, facts)`，用該項目送來的 `facts` 組成文字。設定健檢和 **通知 → 事件** 的警示都會用到；
  回傳 `null` 或執行時拋出例外，就保留伺服器的英文。它不需要對應的功能（只有伺服器送出項目時，項目才存在）。每一項還可以提供
  `fix(lang, facts)`，作為設定健檢裡修正按鈕的文字（沒有提供時，沿用伺服器的 `fix_label`）。擴充功能的頁面改變了 `GET /api/info`
  列出的內容（例如安裝了授權）之後，呼叫 `web/src/lib/info.ts` 的 `refreshInfo()`：畫面上的每個頁面都會拿到新的回應，
  新的選單連結、卡片和頁面不必重新載入就會出現。
- **通知事件種類**（1.6.4，`notify_defaults`）：依項目 id 提供 `{"on", "severity", "repeat_hours", "resolve", "templates",
  "label", "description"}`。`label` 和 `description` 是 `{"en": …, "zh-TW": …}`：**事件** 分頁用它們顯示種類的名稱與說明，
  合併送出的訊息也會把 `label` 放進標題（缺少某個語言時用英文，完全沒有提供時才用項目 id）。`repeat_hours` 只對錯誤有效
  （警告和提示不會重送）：其他嚴重程度在擴充功能註冊時就會丟掉，並記錄一行紀錄。
- **測試**：`tests/fixtures/ext_sample` 是用到每個 hook 的範例擴充功能，`tests/test_extensions.py`（FY-EXT-*）透過真正的 entry point
  物件載入它：一條路由、一個遷移、一次被拒絕的放置、一個被拒絕的閘道請求、一個健檢項目。移動 hook 的呼叫位置時要讓它繼續通過：公開的 CI
  就是靠它發現壞掉的 hook。`web/src/pages/Extensions.test.tsx` 用同樣的方式填入主控台的插槽。
- **放置檢查會拿到什麼**（1.6.2）：`fn(db, ctx, ask)`。`ctx.team_id` 是部署所屬的團隊：部署或估算時就是請求指定的團隊；
  編輯的預覽裡，如果這次編輯要換團隊，就是新的團隊。`ask.adding` 是這次放置會讓部署多占用幾個副本：部署或估算時是全部副本；編輯的預覽是
  超出它釋放的副本（`ask.release`，那些副本的 id）的部分；新啟動的副本（部署、啟動、喚醒、自動擴充）是 1；重新放置的副本
  （`ask.replacing`：編輯後的輪流重啟、機器離線太久而搬走、下載失敗、沒有空的連接埠、機器被移除）是 0。配額只要在 `ask.adding`
  大於 0 時才拒絕，就絕不會讓正在服務的模型停下來。完整的表格在 `forgeyard/extensions.py`；FY-EXT-012 到 FY-EXT-018 在每個呼叫位置檢查它。
- **閘道檢查可以附上額外的錯誤欄位**（1.6.2）：檢查可以回傳 `(status, code, text, extra)`；這個 dict 的欄位會放進錯誤內容，和
  `message`、`type`、`param`、`code` 並列（但不能取代這四個），就像預算的拒絕會附上它的數字，例如 `resets_at`。只回傳三個元素的寫法照樣可用（FY-EXT-019）。
- **背景工作與讀取紀錄**（1.6.3，#40）：`reg.background(fn, seconds)` 每 `seconds` 秒（第一次在啟動後 `seconds` 秒）在背景執行緒裡執行
  `fn(db)`，用它自己的資料庫連線階段，`fn` 正常結束就提交；某一次拋出例外時會記錄下來，下一次照常執行。匯出程式依游標讀取資料列，不經由 hook：
  `forgeyard.gateway.requestlog.rows_after(db, after_id, limit)` 和 `forgeyard.audit.rows_after(db, after_id, limit, horizon_s, recheck)`
  回傳一個 `Page`，內含匯出事件（`forgeyard/exports.py`：`{"schema": 1, "stream", "id": "<install id>:<stream>:<row id>", "row": export_row(...)}`）、
  下一次的 `cursor`，稽核紀錄另外附上還沒出現的 id（`missing`），下一次當作 `recheck` 傳回去。稽核紀錄是在呼叫端的交易裡寫入的，所以在
  PostgreSQL 上，較小的 id 可能比較大的 id 晚提交；這個函式只讀取比時間界線（30 秒）更早的資料列，被跳過的 id 一提交就會回傳，如果它後面那一筆
  已經過了 10 分鐘仍沒出現，就當作從未提交（交易復原後留下空號是正常的）。`reg.retention_floor(fn(db, stream))` 回傳擴充功能還需要的最小請求紀錄 id
  （None 表示沒有）：每小時的清理會保留從這個 id 起的資料列，但最多保留到超過保存天數 30 天為止（保留下限拋出例外時會保留全部資料列，上限相同）。
  FY-EXT-021 到 FY-EXT-025 檢查這些行為；FY-EXT-025 只在 PostgreSQL 上執行。
- **送出內網的內容**（1.7.0，#193）：`reg.cloud_body(async fn(ctx))` 在每個請求的內容第一次要送到內網以外的供應商之前問一次
  （`CloudSending._send_cloud`；內網裡的供應商和本機副本都不會問），回答 `None`（照原樣送出）、一個 dict（改送這份）或
  `(status, code, text)`（拒絕這個請求）。`reg.cloud_tiers(async fn(ctx))` 在嘗試第一層之前詢問，回答 `None` 或
  `(status, code, text)`：請求會留在內網（回應標頭 `X-Forgeyard-Kept-Local: <code>`），只有內網裡沒有別的目標時才回這個錯誤。
  **這兩個 hook 失敗時會擋下請求**，跟其他 hook 都不同：拋出例外、超過 `CLOUD_HOOK_TIMEOUT_S`（10 秒）或回答其他東西時，請求不會送到任何內網以外的供應商
  （本機層照樣可以服務，沒有的話回 503 `pii_filter_unavailable`），並記錄在日誌、計入 `forgeyard_cloud_hook_failures_total`。
  遮罩出錯把個人資料送出去就收不回來，被拒絕的請求還可以重送。`reg.answer_tap(fn(ctx))` 在每次送到這類供應商時詢問；它回傳的 tap
  會收到 `feed(bytes)`（用戶端拿到的回應內容，最多 8 MiB）和一次 `end(status, truncated)`，失敗時不影響回應。`ctx` 是一個 `CloudBody`：
  呼叫者、路由、端點、`obj`（請求內容的副本）、請求 id、供應商（`target`）、送出的位元組（`sent`，給 tap 用）和 `state`（擴充功能自己在這個請求裡用的）。
  hook 在事件迴圈上執行：掃描很長的內容要交給工作執行緒。`forgeyard.gateway.texts.walk(endpoint, obj, fn, opaque)` 對供應商接受的五種請求格式裡每段文字呼叫 `fn`，
  回傳改寫後的副本（JSON 字串形式的工具呼叫參數仍是合法 JSON）；`opaque` 會列出它讀不到的部分（base64 文件、token id、新的區塊類型）。
  FY-EXT-026 到 FY-EXT-034 和 FY-TXT-001 到 FY-TXT-005 用會記下每個位元組的替身供應商檢查這些行為。
- 社群版的程式碼從不檢查授權，只詢問這份登錄表。

## 發布之前

發布步驟寫在 [CONTRIBUTING.md](../CONTRIBUTING.md#releasing)（英文）。其中一步是守住映像檔的發布：
`.github/workflows/dockerhub-login.yml`（*Docker Hub login*）在每次推送到 `dev` 與 `main` 時執行，用 repository secrets
`DOCKERHUB_USERNAME` 與 `DOCKERHUB_TOKEN` 登入 Docker Hub，再以 `scripts/dockerhub_check.py` 確認這個 token 可以推送到
`forgeyard`、`forgeyard-agent` 與 `forgeyard-vision`（Docker Hub 的 token 服務會回答它給了哪些權限；不推送任何東西），然後登出。
沒有設定 secrets 時它只發出警告，仍然是綠燈。**打 tag 之前，它在 `main` 上最近一次的執行必須是綠燈且沒有警告**
（`gh run list --workflow dockerhub-login.yml --branch main --limit 1`）；否則重新輸入兩個 secrets（username 是 Docker Hub
帳號名稱，token 是 *Read & Write* 的 access token），再手動執行一次（*Actions → Docker Hub login → Run workflow*）。
它不是必要的檢查，也不在 pull request 上執行。

## 寫不會時好時壞的測試

CI 跑在小機器上（兩個核心、常常很忙；PostgreSQL 那個 job 最慢），所以在這裡會過的測試，到那裡偶爾會失敗。
目前為止幾乎每一次都是測試固定等一段時間就以為事情發生了，或是在需要的資料到達之前就讀了頁面。

- **等狀態，不要等時間。** `tests/waits.py` 有 `wait_until(predicate, what, timeout=10)`，非同步測試用
  `await until(...)`：狀態一到就回傳，超過期限才失敗並說出 `what`，所以期限可以放寬。要先有一個請求在處理中，
  就在執行緒裡送出它，再等假的 engine 或 app 收到（FY-IGEN-007、FY-X-014、FY-PGV-008），不要
  `time.sleep(0.2)`。接著讓假的那一方一直留著它，直到測試放行（`threading.Event`），不要只留固定的時間：
  在忙碌的 runner 上，下一個請求可能比那段時間更晚才到，發現第一個已經結束了（FY-PGV-008 留了 1 秒，#204；
  FY-RT-002 與 FY-X-014 也是，#212）。
- **不要替程式同時做的兩件事計時。** gateway 同時送出的兩個請求，可能以任一順序到達假的 engine，而「0.5 秒內」
  在慢的 runner 上會失敗。改成把它們留住、檢查狀態：FY-FW-008 證明第二個請求在第一個仍在處理時就拿到名額，
  因為兩者在同一時刻都被留在假 engine（`FakeEngine.held`）；並把等待隊伍的安全網重查時間設得比測試還長，
  只有真正的喚醒才會通過（#212）。
- **先把狀態準備好，再做可能搶先的那一步。** 一個必須還在進行中的假工作：先讓假 engine 卡住再送出，而不是送出後才設定（FY-VID-005）。
- **Fixture 要看起來是現在的。** 測試期間 app 的 liveness 檢查每 2 秒跑一次，所以 `make_node` 會說它的機器剛剛才回報過；
  沒有 heartbeat 的機器在慢的測試裡會變成離線，下一次部署就得到 409。
- **結束 process 不是瞬間的。** 用 `tests/leaks.py` 的 `kill_group()` 結束 process group，它會等到每個成員都消失；
  否則每個測試之後的遺留檢查會看到一個還在結束中的 process。
- **時間本身就是測試對象時，sleep 沒問題**：逾時、停滯、「0.5 秒內什麼都不會發生」。即使如此，不該及時到達的東西
  要用 `threading.Event` 留住，不要用比逾時稍長的 sleep，這樣能結束請求的就只有逾時：一個被拖慢、晚了才去看的 gateway，
  會發現 sleep 之後的回應已經在那裡，就把它傳下去（FY-RT-006、FY-FA-006、FY-FA-010、FY-X-009）。下限只斷言程式保證的
  （「至少等了 `wait_ms`」）；上限只用來分辨「逾時」與「永遠不會」，要放寬，並在註解寫出理由。FY-RT-003 的 `< 1.5 秒`
  在 1.63 秒失敗過；現在改成檢查溢出到雲端的回應回來時，第一個請求仍被留著（#226）。
- **經過時間的上限是用來分辨兩種情況：讓兩者離得很遠。** 先寫下快的情況（取消在 0.1 秒時結束它）和慢的情況（它等到
  60 秒的 socket 逾時），再把上限放在中間，兩邊都留好幾秒。慢的情況太接近時，要在測試裡把它拉長（更久的停滯、
  patch 過的 `RECHECK`、用 `Event` 留住的來源），不要把上限收緊：在負載很重的共用主機上，FY-FW-004 等了 2.08 秒、
  上限 2.0 秒，FY-RFM-015 等了 3.56 秒、上限 3.5 秒。等某個狀態的期限也一樣（`wait_until(..., timeout=…)`、
  `assert event.wait(…)`）。FY-TIME-001（`tests/timing_scan.py`）遇到任何低於 5 秒的這種上限都會失敗，除非同一行或
  正上方的註解行有 `# timing:` 註解，寫出是哪兩種情況、為什麼這個餘裕夠用（FY-RG-020：直接中止的關閉，對上正常關閉
  會等的 5 秒）。後面的檢查要靠背景迴圈先跑過時，等那個迴圈自己的次數（FY-GACC-007 數探測的次數），不要等固定的時間。
- **UI 測試：API 的東西都比較晚到，而且順序不定。** 來自 fetch 的東西（資料到了才顯示的表單、另一個 endpoint 提供的
  select 選項、回應到達時才設定的值）一律用 `await screen.findBy…` 或 `waitFor`，`getBy…` 只用在已知已經在頁面上的東西。
  儲存之後，先等它的訊息出現再點下一步。`npm run test:jitter` 讓每個假 fetch 隨機延遲 0–150 ms 再回應
  （`web/src/test/fetchJitter.ts`）：寫完 UI 測試後跑幾次。`findBy…` 和 `waitFor` 等 5 秒才放棄
  （`web/src/test/setup.ts`；Testing Library 預設的 1 秒，對兩個忙碌核心上的頁面太短，FY-WEB-361），而且每個測試結束前
  會等還在路上的延遲回應都到齊，才換下一個，所以不會有回應在測試檔的頁面拆掉之後才到（「window is not defined」）。
- **在 CI 之前先在負載下試**：把測試固定在兩個核心上並讓它們保持忙碌，例如
  `for i in 1 2 3 4; do taskset -c 2,3 sh -c 'while :; do :; done' & done`，再
  `taskset -c 2,3 uv run --no-sync python -m pytest -q`（或 `npx vitest run`），之後把那四個迴圈結束掉。

**CI 在測試以外的地方卡住時。** pytest-timeout 會讓卡住 5 分鐘的測試失敗並指出是哪一個，但管不到收集測試、session 的
hook 和直譯器結束；留下來的非 daemon 執行緒會讓 Python 停在結束那一步一直等。所以 CI 這樣跑 pytest：
`uv run --no-sync timeout --signal=ABRT --kill-after=60s 40m python -X faulthandler -m pytest -q`。40 分鐘後（這一步平常
要 18–23 分鐘）Python 會印出每個執行緒的 stack，這一步隨即失敗，不必等到 job 的 45 分鐘上限把它取消、連 log 都沒留下
（#286）。一定要加 `-X faulthandler`：pytest 在直譯器結束前就會關掉自己的 handler。在 job 的 log 裡搜尋
`Fatal Python error: Aborted`，下面列出的執行緒就是卡住的位置。FY-CIHANG-001 會檢查 workflow 裡每個 pytest 步驟都保有這層包裝。
想在本機試，把同一行的上限改短（`timeout --signal=ABRT 10s …`）即可。

**分片執行測試。** CI 把後端測試在每種資料庫上各分成 4 片（job 名稱從 `backend tests (SQLite 1/4)` 到
`backend tests (PostgreSQL 4/4)`），由 [pytest-split](https://github.com/jerry-git/pytest-split) 依照
`tests/durations.json` 記錄的每個測試耗時來分配，讓每片花的時間差不多（檔案裡沒有的測試以平均值計算）。設定
`FORGEYARD_SHARD_REPORT=<檔案>` 時，每片會寫下收集到的所有測試，以及它跑的每個測試的結果（`tests/shard_report.py`）。
儲存庫規定必須通過的檢查 `backend` 與 `backend-postgres` 在各片跑完後執行：只要有一片沒成功，或
`scripts/check_shards.py` 發現有測試沒跑到、跑了兩次或失敗，就判定失敗。分片不會漏掉任何測試，耗時檔案只影響各片是否
平均。新增了很多測試或測試變慢之後，用一次完整執行更新它：
`uv run --no-sync python -m pytest -q --store-durations --durations-path tests/durations.json`。在本機只跑其中一片：
`uv run --no-sync python -m pytest -q --splits 4 --group 2 --durations-path tests/durations.json`。

**分成 task，不跳過任何測試（#584）。** 同一套測試要在好幾種環境跑，不適用某個環境的測試不是在那裡跳過，而是依它的
marker 歸屬到對應的 task（`tests/tasks.py`），每個 task 只挑自己的測試來跑。沒有 marker 的測試在 `sqlite` 和
`postgres` 兩個 task 都跑；`@pytest.mark.sqlite`、`@pytest.mark.postgres` 讓測試只在一種資料庫跑；
`@pytest.mark.torch` 標的是 vision server 的測試，在它自己的 venv 裡跑（`-p tests.tasks -p tests.shard_report
--noconftest`）；`@pytest.mark.root` 標的是以另一個使用者身分執行工作負載的測試，用 root 跑。task 由 `FORGEYARD_TASK`
決定，沒設時看 `TEST_DATABASE_URL`，所以直接執行 `pytest` 跑的是 SQLite task。測試跑到一半如果 skip 就算失敗：缺了
shellcheck、curl 或 C 編譯器這類工具要補上，不能當成空缺略過。CI 裡必須通過的 `backend` 檢查會等所有 task 跑完，再用
`scripts/check_shards.py --tasks sqlite,postgres,torch,root` 檢查全部報告：每個收集到的測試都有跑（聯集），而且剛好在它
marker 指定的那些 task 跑，不多也不少（交集）。

**每次測試執行只跑一次 migration。** 每個啟動 app 的測試都有自己的新資料目錄，以前每次啟動都要在空資料庫上跑完所有
migration（SQLite 每次 0.3 秒，PostgreSQL 0.7 秒）。現在整個測試 session 先建好一份範本（`tests/dbtemplate.py`：
SQLite 是一個檔案；PostgreSQL 是另一個資料庫 `<名稱>_template`，用 `CREATE DATABASE … TEMPLATE` 複製，所以該角色需要
CREATEDB 權限）。app 在空資料庫上啟動時會複製這份範本，像 migration 0008 在新伺服器上那樣產生新的密鑰並記下它的 id，
再執行真正的 upgrade（此時已沒有要做的事）。和 migration 有關的測試照舊真的跑 migration：自己呼叫
`forgeyard.migrate.upgrade` 或 alembic 的測試，以及資料庫由測試事先準備好（較舊的版本）、
或密鑰來自 `FORGEYARD_SECRET_KEY` 或既有密鑰檔的啟動；擴充功能的 migration 則接在複製來的資料庫上執行，和伺服器後來才加裝擴充功能時一樣。每次執行結束時會印出兩種方式各用了幾次
（`database template: N app starts copied it, M ran the migrations`）；FY-DBT-001 檢查複製出來的 schema 和
migration 建出來的完全相同。

## 程式碼結構

| 路徑 | 內容 |
|---|---|
| `forgeyard/app.py` | FastAPI 應用程式：防護、路由、背景工作（用量、警示、憑證更新）、建置好的 UI |
| `forgeyard/cli.py` | `python -m forgeyard [serve]`、`secrets reset` 與 `forgeyard agent …` |
| `forgeyard/config.py` | 伺服器的每個設定（環境變數與 `.env`） |
| `forgeyard/db.py`, `forgeyard/migrations/` | 資料庫模型；Alembic migration，啟動時執行 |
| `forgeyard/api/` | HTTP API：`auth`（初始設定、登入、工作階段、連結）、`users`、`audit_log`、`machines`、`workloads`、`onboarding`（Get started）、`tls`（下載 CA）、`install`（`/install.sh` 與 wheel）、`guide` |
| `forgeyard/api/models.py`, `deployments.py` | 模型目錄、recipe、來源；部署、估算、試用 |
| `forgeyard/api/gateway.py`, `keys.py` | `/v1/*` 與 playground（它的視覺面板經過 `forgeyard/gateway/vision.py`）；API 金鑰、它的限制、雲端設定與預算，以及用量 |
| `forgeyard/api/providers.py` | 雲端供應商與它的模型：新增、測試、匯入、手動價格、複製 |
| `forgeyard/api/routing.py` | 路由與它分層的目標 |
| `forgeyard/api/prices.py` | 從 OpenRouter 更新價格：預覽與套用 |
| `forgeyard/api/budgets.py` | 個人與供應商的每月預算，以及本月的花費 |
| `forgeyard/gateway/proxy.py` | 把請求依路由的各層轉送（`Job`、`forward`、`record`）；下列各部分的名稱也都能從它匯入 |
| `forgeyard/gateway/route.py`, `body.py`, `fit.py` | 路由與它的目標、誰能呼叫、請求能用哪些層；讀取並解析請求本文；能接下它的目標（媒體、大小、語音、圖片） |
| `forgeyard/gateway/upstream.py`, `replicas.py`, `cloud.py` | 連到副本的 HTTP client、哪些情況可以重試、用戶端斷線；一層裡的副本（並行數、排隊、第一個回應）；它的供應商（順序、預算、差異） |
| `forgeyard/gateway/streaming.py`, `answer.py` | 串流回應（SSE、音訊）；把回應轉回去並計算用量 |
| `forgeyard/gateway/keys.py`, `limits.py`, `balancer.py` | API 金鑰檢查與雲端設定；每分鐘請求數與 token 數；副本順序與供應商冷卻 |
| `forgeyard/gateway/quirks.py` | 各種供應商的差異：金鑰怎麼送、拿掉或改名的參數、怎麼讀回用量 |
| `forgeyard/gateway/where.py` | 依種類和位址判斷新的供應商是否在你的網路外 |
| `forgeyard/gateway/egress.py` | 供應商用的 HTTP client：TLS、不跟隨重新導向、位址檢查、`EGRESS_*` |
| `forgeyard/gateway/pricing.py` | 依用量與價格計算請求的費用；OpenRouter 的清單與價格對應 |
| `forgeyard/gateway/budgets.py` | 預算帳本：預留、結算、釋放、80% 與 100% 警示、402 |
| `forgeyard/gateway/media.py` | 對話中的圖片、音訊與影片：重建內容區塊、依 egress 規則下載媒體網址 |
| `forgeyard/gateway/speech.py` | 文字轉語音：檢查請求、拒絕聲音複製、每種推論引擎拿到什麼、音訊長度 |
| `forgeyard/gateway/imagegen.py` | 圖片生成：檢查請求、每個部署的上限、每種推論引擎拿到什麼、佇列、回應與圖片尺寸 |
| `forgeyard/gateway/videogen.py`、`videojobs.py` | 影片生成：檢查請求、每個部署的上限、工作物件；工作留在它的副本上、清掃器、過期、內容與用量 |
| `forgeyard/gateway/usage.py`, `errors.py` | 在記憶體計數再寫入資料庫的用量；OpenAI 格式的錯誤 |
| `forgeyard/machines/` | agent 協定、加入與串流端點、即時連線、離線偵測 |
| `forgeyard/workloads/` | 工作負載的規格、放置與 GPU 允許清單、期望狀態與目前狀態 |
| `forgeyard/models/` | 模型來源、有 SSRF 防護的下載器、檢查（safetensors、GGUF、文字以外能接受什麼、授權）、估算、recipe、排程器、路由、推薦清單、伺服器的 Hugging Face 權杖 |
| `forgeyard/recipes/` | 內建的推論引擎 recipe（YAML），映像檔以 digest 固定 |
| `forgeyard/security/` | 密碼、工作階段、速率限制、host／CSRF middleware、HTTPS 與 CA、靜態加密的機密、`secrets reset` |
| `forgeyard/agent/` | agent：硬體偵測（NVML、AMD SMI、CPU）、連線、狀態、信任（`agent trust`）、它的執行方式（`how_it_runs.py`，用於更新指令） |
| `forgeyard/agent/config.py`, `setup.py` | agent 的設定（`agent.toml`、`FORGEYARD_*`、旗標）與 `agent init` |
| `forgeyard/agent/models.py` | agent 的模型快取：下載、驗證、推論引擎 |
| `forgeyard/agent/workloads/` | agent 的協調迴圈、行程與容器執行環境、副本的金鑰守門員、紀錄、健康檢查 |
| `forgeyard/agent/workloads/supervisor.py`, `state.py`, `runtime.py` | 協調迴圈：迴圈本身、期望清單與回報；它在記憶體裡的狀態；每種執行環境都實作的 `Runtime` 協定（以及 `ContainerEngine`） |
| `forgeyard/agent/workloads/lifecycle.py`, `fetching.py`, `checks.py`, `keyguards.py`, `admin.py` | 協調迴圈的各部分：副本的啟動、結束、停止與移除；啟動前的模型、推論引擎與映像檔；健康檢查；金鑰守門；管理員的快取與映像檔請求 |
| `forgeyard/install/` | 由執行中程式碼建置的 agent wheel、`install.sh`、Machines 頁上的指令、agent 的更新指令與是否落後（`update.py`）、已發布映像檔的名稱（`images.py`）、伺服器映像檔的健康檢查 |
| `forgeyard/guide.py`, `docs/guide/` | 使用指南（en、zh-TW），在 `/guide` 提供 |
| `docs/design.md`, `docs/https-and-trust.md` | 每個部分如何運作；HTTPS、信任與機密 |
| `Dockerfile.agent`, `scripts/agent_image_smoke.sh` | agent 的容器映像檔與它的 CI 冒煙測試 |
| `Dockerfile.server`, `scripts/server_image_smoke.sh` | 伺服器的容器映像檔與它的 CI 冒煙測試 |
| `.github/workflows/publish-images.yml`, `scripts/publish_plan.py` | 推送版本 tag 時，把兩個映像檔發布到 Docker Hub |
| `.github/workflows/dockerhub-login.yml`, `scripts/dockerhub_check.py` | 每次推送到 `dev` 與 `main` 時，確認 Docker Hub secrets 能登入且可以推送（[發布之前](#發布之前)） |
| `scripts/accept_all.py` | 完整的回歸驗收：在你自己的伺服器和機器上檢查每一項已發布的功能（[做法](guide/zh-TW/how-to.md#從頭到尾檢查一台伺服器)） |
| `scripts/accept_m3.py`, `accept_m4.py`, `accept_mm.py` | 在實際機器上的驗收，透過 API 與官方 OpenAI SDK |
| `scripts/gpu_probe.py` | 只透過 CUDA driver 檢查行程看到哪張 NVIDIA GPU |
| `scripts/accept_tts.py` | 文字轉語音在真實硬體上的驗收（也是 `accept_all.py` 的 `tts` 群組） |
| `scripts/accept_img.py` | 圖片生成在真實硬體上的驗收（也是 `accept_all.py` 的 `img` 群組） |
| `images/vision/` | `vision` 配方執行的 vision server（偵測、分割、深度、圖片分類），1.5.4 起也是 `transformers` 配方的（圖片嵌入、文字分類）：Dockerfile、固定版本的模型與相依套件、smoke test 和它的迷你測試模型（`tinymodels.py`） |
| `images/train/` | `trl-lora` 訓練配方執行的訓練程式（1.8.1）：Dockerfile、以雜湊值固定的相依套件（`compile.sh`）、runner `forgeyard_train.py`、它的迷你測試模型（`tinymodel.py`）與 CPU 自我測試（`selftest.py`） |
| `scripts/accept_scale.py` | 閒置時休眠、喚醒和自動副本數在真實硬體上的驗收（也是 `accept_all.py` 的 `scale` 群組；[做法](guide/zh-TW/how-to.md#檢查休眠喚醒和自動副本數)） |
| `scripts/accept_sso.py` | 在瀏覽器裡對真實的 OpenID Connect 身分提供者（Keycloak 等）驗收單一登入；它單獨執行，不是 `accept_all.py` 的群組，因為它會改動伺服器的登入設定幾分鐘 |
| `scripts/check_recommended.py`, `pin_images.py` | 對照 Hugging Face 檢查推薦模型；以 digest 固定 recipe 的映像檔 |
| `web/` | React + TypeScript + Vite 的 UI，建置到 `forgeyard/static` |
