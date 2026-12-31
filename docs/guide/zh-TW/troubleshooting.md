# 疑難排解

在實際機器上遇過的問題，每一個都說明你會看到什麼、原因，以及該怎麼做。請先從 agent（代理程式）自己的紀錄看起：用安裝方式裝的機器執行 `journalctl -u forgeyard-agent -n 50`，Docker 則執行 `docker logs --tail 50 forgeyard-agent`。

## 瀏覽器對憑證發出警告

**你會看到：** 開啟 Forgeyard 時出現 *Your connection is not private*（Chrome）或 *Warning: Potential Security Risk Ahead*（Firefox）。

**原因：** Forgeyard 在第一次啟動時建立了自己的憑證授權單位（CA），而你的瀏覽器還不認得它。連線無論如何都有加密；只是瀏覽器還無法分辨這台伺服器和冒充者。

**做法：**

1. 先略過警告一次（*進階* → *繼續前往…* / *接受風險並繼續*；英文介面是 *Advanced* → *Proceed* / *Accept the risk*）。
2. 開啟 **信任這台伺服器**（在登入頁面或帳號選單裡，或直接開 `/trust`）。
3. 把那裡顯示的指紋，和伺服器啟動紀錄裡的指紋（`HTTPS with Forgeyard's own CA. CA fingerprint sha256:…`）或加入指令裡的指紋比對。
4. 下載 CA，並依照你裝置對應的步驟安裝。關掉瀏覽器再重新開啟。

如果一台之前已經信任 CA 的裝置又出現警告，代表伺服器的 CA 換了（它的 `data/tls/` 遺失或被替換）。信任新的指紋之前，請先和管理員確認。

如果你用一個不在憑證裡的名稱開啟伺服器，瀏覽器也會發出警告。憑證涵蓋 `PUBLIC_URL` 的主機、`ALLOWED_HOSTS`、`TLS_EXTRA_NAMES`、主機名稱，以及機器自己的位址；請把缺少的名稱加到 `TLS_EXTRA_NAMES`，然後重新啟動伺服器。

## agent 顯示離線

**你會看到：** 在 **機器** 上機器顯示 *offline*，並附上 *last heartbeat … ago*。

**做法：** 查看 agent 的紀錄。最後幾行會說明原因：

| 紀錄內容 | 原因 | 做法 |
|---|---|---|
| `Connection to https://… lost or refused: [Errno 111] Connection refused` | 伺服器沒有在執行，或不在那個位址或連接埠上 | 啟動伺服器；檢查 `HOST=0.0.0.0` 和防火牆 |
| `… is not the server this agent trusts: it answers with a certificate issued by …`（1.7.0） | 伺服器前面有 proxy（Cloudflare、ngrok）提供自己的憑證，而 agent 指定信任的是伺服器的 CA | 不帶指紋、用新的狀態目錄重新加入（Docker：新的 volume）：[前面是有自己憑證的 proxy](how-to.md#use-your-own-certificate-or-a-reverse-proxy) |
| `… is not the server this agent trusts: certificate verify failed` | 伺服器的 CA 換了，或中間有別的東西代替伺服器回應 | 如果 CA 是刻意更換的：用新的指紋執行 `sudo forgeyard agent trust --server https://… --ca-fingerprint sha256:…`，然後重新啟動 agent |
| `The server refused this machine's credential (revoked or removed)` | 管理員撤銷或移除了這台機器 | 用新的權杖重新加入：`sudo forgeyard agent join --rejoin --join-token fyj_…` |
| `The server does not answer to the host name in --server` | agent 用了一個伺服器不接受的名稱連線（HTTP 421） | 把這個名稱加到伺服器的 `ALLOWED_HOSTS`，或改用它的 IP 位址 |
| `If the server now uses HTTPS …, run once: forgeyard agent trust …` | agent 是透過純 HTTP 加入的（Forgeyard 1.0） | 執行它顯示的 `agent trust` 指令；機器會保留它的憑據 |
| `Connected to … as '…'` 之後就沒有其他訊息 | agent 沒問題；機器已經恢復上線 | 重新整理頁面 |

如果服務本身沒有在執行（`systemctl status forgeyard-agent` 顯示 *failed*），失敗訊息上方的紀錄會指出哪個設定有誤，例如 `/etc/forgeyard/agent.toml has 1 problem: - [workloads] limits wants one of auto, systemd, rlimit`。用以下指令檢查設定：

```bash
sudo forgeyard agent config
```

它會印出每個設定、它的值，以及值的來源（旗標、環境變數、檔案或預設值）。

兩個使用相同憑據的 agent（例如複製了狀態目錄）會互相把對方擠掉：伺服器只保留最新的連線，並以 *another agent connected with this credential* 關閉較舊的那條。

這段期間它的副本不會收到請求；10 分鐘之後，沒有固定機器的部署，副本會搬到其他放得下的機器（[機器一直離線時](how-to.md#when-a-machine-stays-offline)）。

## 安裝程式拒絕指紋

**你會看到：** `forgeyard-ca.der: FAILED` 和 `sha256sum: WARNING: 1 computed checksum did NOT match`，或安裝程式顯示 `Refused: the CA … sent has fingerprint sha256:…, not sha256:…`。

**原因：** 機器收到的 CA 不是伺服器的。可能是指令來自另一台伺服器、伺服器的 CA 在指令產生後換了，或是機器和伺服器之間有別的東西代替伺服器回應。

**做法：** 在 **機器** 建立一個新的加入指令，並把指紋和伺服器的啟動紀錄比對。如果兩者一致，機器卻仍然拿到別的 CA，代表網路上有東西擋在中間（例如會檢查 TLS 的代理）：請從沒有這個代理的網路安裝，或者如果你信任那個代理，用 `--ca-file` 釘選它的 CA。

## 拉取映像檔失敗：error getting credentials

**你會看到：** 部署的副本失敗，顯示 `docker: error getting credentials - err: exit status
255`（或 `pull access denied`），但你自己執行 `docker pull` 卻沒問題。

**原因：** 你的 Docker 設定指定了一個憑據輔助程式（`~/.docker/config.json` 裡的 `credsStore`），而它在 agent 執行的環境裡無法運作：例如沒有登入工作階段的桌面鑰匙圈，或 agent 的容器裡沒有這個輔助程式。

**Forgeyard 會怎麼處理：** agent 透過 Docker 的 socket 上的 API 拉取推論引擎的映像檔，這不需要輔助程式。當它必須改用 `docker` CLI（沒有 socket，或 registry 需要你的憑據），而拉取以這種方式失敗時，agent 會不使用輔助程式，以匿名方式再拉一次。所有內建的推論引擎映像檔都是公開的，所以這樣就夠了。

**做法：** 如果還是失敗（私有映像檔，或機器無法連上網路）：

- 自己在機器上拉取一次映像檔：`docker pull vllm/vllm-openai:v0.35.0`；之後 agent 就會在本機找到它；
- 或修好輔助程式（`docker-credential-<name> list` 必須能以 agent 執行時的使用者身分正常執行）。

## 拉不到 Forgeyard 的映像檔

**你會看到：**agent（或伺服器）的 `docker run` 停在下列其中一種訊息：

- `manifest unknown` 或 `not found`：沒有這個 tag 的映像檔；
- `no matching manifest for linux/arm/v7`（或其他平台）；
- `toomanyrequests: You have reached your pull rate limit`；
- `dial tcp: lookup registry-1.docker.io … no such host`，或逾時。

**原因與處理方式：**

- **沒有這個 tag。**agent 的 tag 就是伺服器的版本。在兩個版本之間從原始碼建置的伺服器，會用到一個從未發布過的版本號。請改在機器上自己建置映像檔（[離線機器，或自己建置映像檔](how-to.md#offline-machines-or-build-it-yourself)），或把 `AGENT_IMAGE` 指向一個已發布的版本。
- **平台不同。**映像檔只有 linux/amd64 和 linux/arm64；`uname -m` 必須是 `x86_64` 或 `aarch64`。
- **次數限制。**Docker Hub 會限制每個位址的匿名拉取次數。在那台機器上登入一次（`sudo docker login`）、等一段時間，或透過鏡像站拉取並把 `AGENT_IMAGE` 指向它。
- **連不到 Docker Hub**（沒有網路、防火牆或 DNS 過濾）：用檔案帶過去：在連得到的機器上拉取並 `docker save`，再到這台機器上 `docker load`（[做法](how-to.md#offline-machines-or-build-it-yourself)）。agent 的 `docker run` 就會在本機找到它。在這種機器上，模型的推論引擎映像檔也要這樣處理：[離線機器](how-to.md#offline-machines)。

## replica 失敗：映像檔不在這台機器上

**你會看到：** 部署的 replica 失敗，訊息是 `the image is not on this machine and could not be pulled; on an offline machine, docker load the image (Forgeyard checks it by its recorded ids)`，後面接著 Docker 的錯誤（`lookup ghcr.io … no such host`、逾時、`pull access denied`）。

**原因：** 這台機器上沒有推論引擎的映像檔，用釘住的 digest 和用 tag 都找不到，而且機器連不到 registry。如果拉取已經開始過，訊息也會說它停在哪裡：`at layer 4f4fb700ef54, 3 of 7 layers done, 0.80 of 1.90 GiB`。

**做法：** 用 1.4 的 agent 時，讓伺服器去抓：把機器的 **下載時的網路連線** 設成 **自動** 或 **一律經由伺服器**（[經由伺服器把模型送到離線機器](how-to.md#give-an-offline-machine-models-through-the-server)），或從機器的頁面上傳映像檔（[把推論引擎的映像檔上傳到機器](how-to.md#upload-an-engine-image-to-a-machine)）。或者把映像檔用檔案帶過去並載入：[離線機器](how-to.md#offline-machines)。recipe 的頁面列出了它每個映像檔的指令。agent 會自己再試；下一次啟動就會用載入的映像檔。如果這台機器本來應該連得到 registry，先檢查它的 DNS 和 proxy（在那台機器上 `docker pull` 這個映像檔必須成功）。

如果訊息是 `… is loaded but Forgeyard has no recorded ids for this image`，表示映像檔來自自訂 recipe：Forgeyard 無法檢查它載入的副本，請在那個 recipe 裡只用 tag 指定它（不加 `@sha256:…`）。

## replica 失敗：那個 tag 底下載入的是別的映像檔

**你會看到：** `a different image is loaded under ghcr.io/…:<tag> (its ids do not match the recorded ones), so it is not run, and the pinned image could not be pulled`。

**原因：** recipe 的 tag 底下載入了一個映像檔，但不是 recipe 釘住的那個：另一次建置（重用 tag 的舊版推論引擎、registry 上被移動的 tag）、把別的平台的各層當成這個平台，或在本機修改後重新加上 tag 的映像檔。Forgeyard 絕不會用它取代釘住的映像檔，而是向 registry 要釘住的那個，但這台機器連不到 registry。

**做法：** 載入 recipe 指定的映像檔，照[離線機器](how-to.md#offline-machines)用 digest 拉取；`docker load` 會取代那個 tag。`docker image inspect <tag>` 可以看目前載入的是什麼。

## 拉取映像檔很慢，或失敗並顯示 "made no progress"

**你會看到：** 副本長時間顯示 `pulling the image: 0.80 of 1.90 GiB (42%)`（或 `3 of 7 layers`、`unpacking`），或失敗並顯示 `the image pull made no progress for 5 minutes (at layer …)`。

**原因：** 啟動容器之前，agent 會自己拉取推論引擎的映像檔，並逐層回報已經收到多少。推論引擎的映像檔很大（vLLM 的有好幾 GB），所以在低於 1 MB/s 的網路上，拉取要花一小時以上。只有在**連續 5 分鐘沒有收到新的位元組**時（解開各層時是 15 分鐘），拉取才會失敗：持續有進度的慢速拉取，不管多久都不會被中止。總量一開始可能會變大：Docker 要等某一層開始下載才知道它的大小，在所有大小都知道之前，頁面顯示的是層數而不是百分比。

**做法：**

- 等待：失敗或卡住的拉取會再試，而 Docker 會保留已經完成的層；
- 如果網路會長時間卡住，在那台機器上把上限調高：`FORGEYARD_PULL_STALL_MINUTES=15`（或在 `agent.toml` 的 `[workloads]` 底下設定 `pull_stall_minutes = 15`），然後重新啟動 agent；
- 或自己在那台機器上拉取一次（`sudo docker pull <image>`，recipe 的頁面有列出映像檔），或用檔案帶過去：[離線機器](how-to.md#offline-machines)。已經在本機的映像檔不會再被拉取。

進度需要 Docker（或 Podman）的 API socket：agent 的容器會掛載 `/var/run/docker.sock`。沒有它時，agent 改用 CLI 拉取，只能回報層數，沒有位元組數。`forgeyard agent runtimes` 會說它用的是哪一種（`image pulls through the engine API`）。

## 副本顯示 "cancelled: the deployment was removed"

**你會看到：** 在 agent 的紀錄裡，或副本最後的狀態說明裡，出現 `cancelled: the deployment was removed`（`… was stopped`、`… was changed`）。

**原因：** 那個副本還在下載模型或拉取映像檔時，部署被刪除、停止或修改了。agent 會立刻結束下載或拉取並釋放模型，所以同一個模型的另一個部署可以從磁碟上已有的部分接著開始。機器和映像檔都沒有問題；這不是離線機器的 "could not be pulled"。

**做法：** 不需要處理。要繼續的話再部署一次：模型下載會從中斷的地方接著下載。

## Hugging Face 下載很慢

**你會看到：** 部署長時間停在 *downloading*；它的頁面會顯示進度和速度。

**原因：** agent 直接從 Hugging Face 下載模型，速度取決於機器的網路能跑多快。以 4 MiB/s 計算，16 GB 的模型要花一個多小時。

**做法：**

- 等待：下載會從中斷的地方繼續，而且每台機器的每個模型只會下載一次；
- 使用鏡像站：在伺服器上把 `HF_ENDPOINT` 設成鏡像站的位址。如果鏡像站在你的區域網路內，還要在伺服器上設定 `MODEL_ALLOW_PRIVATE_HOSTS=true`，並在每個 agent 的 `agent.toml` 的 `[models]` 底下設定 `allow_private_hosts = true`；
- 從另一台已經有這個模型的機器複製模型快取（結構相同，請看[搬移模型快取](how-to.md#move-a-model-cache)）；
- 或把檔案放到機器上的某個目錄，再以 `local://` 模型的方式加入。

## 機器連不到 Hugging Face

**你會看到：** 那台機器上的副本停在 **稍後重試**，顯示 *Qwen3-1.7B-Q4_K_M.gguf: download failed: cannot resolve huggingface.co: …*（llama.cpp 推論引擎的壓縮檔則是 *github.com*，映像檔則是 *could not be pulled*），接著部署的頁面顯示 *cpu-01 could not reach huggingface.co; placed on cpu-02 instead*。

**原因：** 這台機器設成 **只直接下載**，或它的 agent 比 1.4 舊（不能經由伺服器下載）。設成 **自動**（預設）或 **一律經由伺服器** 時，1.4 的 agent 會改經由伺服器取得模型和推論引擎的壓縮檔，就不會發生以下的情況（見下方）。

agent 會嘗試下載五次，總共大約一分鐘；如果還是連不到來源（名稱解析失敗、連線被拒或逾時、網路無法連線），伺服器就會記住這台機器一小時內連不到那個主機。沒有指定這台機器的部署，它的副本會重新放到另一台放得下的機器上；之後需要從那個主機下載的新副本，也會先放到其他機器。已經有這個模型（和推論引擎）的機器不需要下載，所以仍然會用來放它。

在以下情況，副本會留在這台機器上繼續重試：

- 部署指定了這台機器：*the deployment is pinned to cpu-01, so the replica stays there and tries again*；
- 沒有其他機器放得下：*no other machine can take it, so it tries again on cpu-01*。

HTTP 錯誤（檔案不存在、受限模型回 401）、checksum 不符或磁碟已滿都不算：換一台機器也會得到同樣的結果。

**做法：**

- 讓伺服器替這台機器下載：在機器的頁面把 **下載時的網路連線** 設成 **自動** 或 **一律經由伺服器**，如果頁面提示，就把它的 agent 更新到 1.4（[經由伺服器把模型送到離線機器](how-to.md#give-an-offline-machine-models-through-the-server)；這種機器的完整流程：[讓沒有網路的機器執行模型](how-to.md#run-a-machine-without-internet-access)）。之後副本的進度會顯示 *經由伺服器*。有釘選的推論引擎映像檔也一樣；只用 tag 指定的映像檔不行（請從機器的頁面上傳）；
- 讓這台機器連得到那個主機（DNS、防火牆規則、proxy 路由）；Forgeyard 會在最後一次失敗一小時後，或伺服器重新啟動後，再把新的副本放到這台機器上試試；
- 或把檔案帶過去：從已經有這個模型的機器複製模型快取（[搬移模型快取](how-to.md#move-a-model-cache)）、用 `docker load` 載入推論引擎的映像檔（請看[副本失敗：映像檔不在這台機器上](#a-replica-fails-the-image-is-not-on-this-machine)），或把模型從本機目錄以 `local://` 模型的方式加入；
- 或使用這台機器連得到的鏡像站（`HF_ENDPOINT`，請看 [Hugging Face 下載很慢](#hugging-face-downloads-are-slow)）。

**經由伺服器仍然失敗：**

- *download failed: through the server: the server could not reach huggingface.co: …*：伺服器也連不到來源。請修好伺服器的網路，或使用鏡像站（`HF_ENDPOINT`）。
- *through the server: huggingface.co refused access (HTTP 401) …*：受限模型；請在 **模型 → 來源** 設定伺服器的 Hugging Face 權杖（經由伺服器時不會用機器自己的權杖），或給部署它自己的權杖。
- *through the server: … does not download through the server*：下載途中這台機器被改成 **只直接下載**。
- *SHA-256 mismatch*：資料在路上被改了（會改寫內容的 proxy、損壞的磁碟）。檔案已刪除，下次會重新下載。
- *… could not pull …: This image is not pinned by digest, so it cannot come through the server*，或 *… is not an image Forgeyard pinned by digest*：自訂 recipe 只用 tag 指定的映像檔。請上傳它（[把推論引擎的映像檔上傳到機器](how-to.md#upload-an-engine-image-to-a-machine)），或從有它的機器複製（[從另一台機器複製推論引擎的映像檔](how-to.md#copy-an-engine-image-from-another-machine)）。
- *… has no build for amd-01's architecture*：映像檔沒有那台機器平台（例如 arm64）的版本；請選有這個版本的 recipe 或變體。
- *the image through the server: … SHA-256 mismatch*（某一層）、*the manifest the server sent … is not one of the image's recorded digests*，或 *… does not match the recorded ids: not running it*：收到的不是釘選的映像檔。什麼都沒有載入；伺服器的 log 會寫出是哪個 registry 回應的。
- 伺服器的 log 每轉送一個檔案就有一行：*Relayed <repo>@<revision>/<file> to amd-01: 812.3 MiB in 41.0 s (19.8 MiB/s), finished.*，或它結束的原因。從另一台機器來的檔案（1.4.1）會寫 *… <file> from gpu-host to …*，送不出來的機器會寫出名稱和原因：*gpu-host could not send <file> for … (not_found: …); trying the next machine*。
- *Relay of <repo>@<revision>/<file> to amd-01 cut short: the source broke off (…); 104857600 of 2147483648 bytes sent from huggingface.co in 12.3 s.*（伺服器的 log，1.4.2）：來源（網際網路上的主機、registry，或 `machine gpu-host`）在檔案傳到一半時中斷。伺服器沒有出錯：agent 會再要求剩下的部分，下載會從磁碟上已有的部分繼續。同一個來源一再發生時，請檢查那段網路，或那台機器的 agent log。
- *gpu-host's copy of <file> does not match its checksum*（伺服器的 log，稽核紀錄裡的 `node.relay_copy_refused`；送出檔案的機器自己的 log 會寫 *A cached file failed its checksum*）：那台機器上的副本壞了。檔案已改從別處取得；請從那台機器的快取（它的頁面）移除這個模型再重新下載。一小時內不會再要求它送這個檔案。

## vLLM 在共用的卡上無法啟動

**你會看到：** vLLM 副本啟動後不久就失敗，輸出的最後類似 `ValueError: Free memory on device (…) is less than desired GPU memory utilization (…)`。

**原因：** vLLM 的 `--gpu-memory-utilization` 是卡片**總**記憶體的比例，而 vLLM 要求這麼多記憶體是**可用**的才肯啟動。Forgeyard 會根據副本自己保留的記憶體量計算這個值，讓它能和別人的使用並存（Forgeyard 也會用 `--no-enable-extensible-kv-cache` 啟動 vLLM 0.35，讓副本執行後不會超出這個保留量）；但如果在放置和啟動之間，有其他人佔用了這張卡的記憶體，就會不夠用。

**做法：**

- 到 **機器** 查看這張卡：以它的可用記憶體為準；
- 停止再啟動這個部署：它會依照當下的可用記憶體重新放置；
- 或降低它的需求：縮短 **Context length**、減少 **Concurrent requests**，或換一個較小的模型。部署頁面會在你部署前顯示新的估算。

## AMD 副本無法啟動：「HIP 算出的」可用記憶體不夠

**你會看到：** AMD 卡上的副本停在 backoff，原因是 *GPU #1 has 6.6 GiB free as HIP counts it, the replica needs 12.0 GiB
(5.4 GiB short): …*，但 **機器** 頁面上這張卡的可用記憶體比較多。

**原因：** 在某些 AMD 主機上，HIP（vLLM 和 llama.cpp 用的介面）看到的可用記憶體，比 amd-smi 和驅動程式的計數少好幾 GiB；而 agent 回報、放置時採用的是後者。從 1.7.0 起，會保留記憶體的 ROCm 引擎在容器中啟動前，agent 會用同一個映像檔、同樣的卡開一個短暫的容器問 HIP，卡上不夠時就不啟動引擎，照一般的 backoff 稍後再試。問不到 HIP 時（映像檔裡沒有 `python3` 或 HIP 函式庫、60 秒內沒有回應），引擎照舊啟動，agent 的 log 會有一行 WARNING：*could not ask HIP for the free memory*。Vulkan 引擎、process 副本和 NVIDIA 卡不做這項檢查。

**做法：** 釋出這張卡上的記憶體（停掉卡上其他工作），或停止再啟動部署讓它重新放置，或降低它的需求（同 [vLLM 在共用的卡上無法啟動](#vllm-does-not-start-on-a-shared-card)）。

## llama.cpp 用 FP8 KV cache 時無法啟動

**你會看到：** *KV cache type* 設為 `f8_e4m3` 的 `llama-cpp` 部署一啟動就失敗，輸出的最後是
`FP8 cache is not supported for architecture '…'`；或是部署到 AMD APU 時回應 *vulkan: kv_cache f8_e4m3 is not available on this variant*。

**原因：** llama.cpp 1.0.0 對某些架構不接受 FP8 cache（MLA 模型，例如 DeepSeek，以及少數其他架構），而且完全沒有 Vulkan 的 FP8（llama-server 會直接中止），所以 Forgeyard 不會把 FP8 部署放到 `vulkan` variant 上。

**做法：** 把 *KV cache type* 改回 `f16`（在部署頁面按 **編輯**，在 **進階** 裡）。在 ROCm 映像檔有編譯的 AMD 卡上，FP8 會用 `rocm` 執行。

## CPU 推論引擎的結束碼是 127：缺少共用函式庫

**你會看到：** 在機器的 CPU 上執行的部署（`llama-cpp` 或 `sd-cpp` 的 `cpu-process` 變體）一直停在 **稍後重試**，副本顯示 *exited with code 127: the engine needs libgomp.so.1, which this machine does not have. Update the agent …*，輸出的最後是 `error while loading shared libraries: libgomp.so.1: cannot open shared object file`。比 1.5.5 舊的 agent 只會顯示 *exited with code 127*。

**原因：** 這些推論引擎是 agent 下載的發行壓縮檔，以一般程序的方式執行，所以用的是 agent 所在環境的共用函式庫。它們需要 GCC 的 OpenMP 執行環境（`libgomp.so.1`），而 1.5.5 之前的 agent 映像檔沒有包含它。

**做法：**

- 用 agent 映像檔執行的 agent：用機器頁面上 **更新 agent** 的指令更新它（[做法](how-to.md#update-an-agent)）。1.5.5 以後的映像檔已經包含這個函式庫；
- 直接在主機上執行的 agent（用 install.sh 安裝，或從原始碼執行）：在主機上安裝這個函式庫（Debian 和 Ubuntu 用 `apt install libgomp1`，Fedora 和 RHEL 用 `dnf install libgomp`）。

副本會自己重試，下一次啟動就找得到這個函式庫。

## 部署放不下

**你會看到：** **部署** 回應 *Nothing can take a replica that needs … GiB per GPU*，接著每台機器一行說明。

**原因：** Forgeyard 只會把副本放在估算結果放得進**目前**可用記憶體的地方，而且只用 Forgeyard 可以使用的卡。與其啟動一個注定會失敗的東西，它寧可拒絕。每台機器的那一行會說明它為什麼沒被選上：

| 內容 | 意思 |
|---|---|
| `no allowed GPU that vllm supports` | GPU 允許清單上沒有任何卡，或沒有適合那張卡和驅動程式的 recipe（配方）變體 |
| `needs 14.38 GiB per GPU; available: #0 12.07 GiB, … (2.31 GiB short)` | 最適合的那張卡可用記憶體還差這麼多 |
| `needs 1 GPU it can have; in use: #1 (qwen)` | 卡都被不共用的副本佔走了 |
| `…; fits if both share VRAM: #1 has 60.00 GiB available, held by qwen` | 記憶體夠，但那張卡被獨占：兩邊都打開 **共用 VRAM**（[GPU 共用](concepts.md#gpu-sharing)） |
| `needs 3.08 GiB of RAM, 1.20 GiB available (1.88 GiB short)` | 這是 CPU 模型，而可用的 RAM 不夠 |
| `no container runtime (…)` | recipe 需要 Docker 或 Podman，但這台機器沒有 |
| `its agent does not serve models` | 這個 agent 沒有設定模型快取（設定裡的 `[models] cache`） |
| `no free port: 3 of 3 in use (host ports 33000-33002)` | 這台機器的[連接埠範圍](#a-replica-waits-no-free-host-port)都被它的副本佔用了 |
| `offline` | 這台機器的 agent 沒有連線 |

**做法：** 釋出卡上的記憶體（停掉某些東西）、允許更多卡（[GPU 存取權](how-to.md#restrict-gpus-on-a-shared-machine)）、降低上下文長度或並行數、選擇量化過或較小的模型，或者先部署，讓它等到有空間為止（API 的 `"wait": true`）。

## 副本一直停在 pending

**你會看到：**部署已經放到某台機器上（*Replica 0 placed on …*），機器也在線上，但副本一直是 **等待中**：沒有下載、也沒有啟動。2 分鐘後，部署頁面會顯示 *Replica #0 was never picked up*，並說明是哪台機器、它的 agent 版本，以及該怎麼做，例如 *gpu-01's agent (1.2.0) has not taken this replica for 3 minutes; update the agent (the server is 1.3.1)*。agent 在副本放置（或連線）後一秒內就會拿到工作清單，並以每個副本的狀態回應每一份清單，所以一個已連線的 agent 沉默兩分鐘，並不是啟動得慢。

**原因：**那台機器的 agent 沒有處理它的工作清單。1.2.0 以前的 agent 會跨連線記住最後收到的工作清單編號，而之後重新啟動過的伺服器又從 1 開始編號：agent 把這些清單全當成舊的，默默丟掉。1.3.0 起的伺服器編號方式不會再這樣，連舊版 agent 也一樣；1.3.0 起的 agent 每次連線都重新計數，丟掉清單時也會留下紀錄。

缺少副本需要的功能而把它丟掉的 agent，或卡住的 agent，也會這樣。

**怎麼做：**讓 agent 跑和伺服器相同的版本（[升級](how-to.md#upgrade-the-server-and-the-agents)）；在那之前，重新啟動 agent（`sudo systemctl restart forgeyard-agent`，或 `docker restart forgeyard-agent`）就會立刻接手工作。agent 已經是伺服器的版本時，訊息會請你重新啟動它並查看它的紀錄（`journalctl -u forgeyard-agent`，或 `docker logs forgeyard-agent`）。**設定健康檢查** 會標示比伺服器舊的 agent，以及等機器超過 15 分鐘的副本。

## 自動副本數沒有加副本

部署頁面的 **副本** 底下會說明原因：

- *Wants 3 replicas, room for 2: …*：現在哪裡都放不下多一個；後面是每台機器的原因，和部署時一樣（[部署放不下](#a-deployment-does-not-fit)）。騰出機器上的記憶體、只在有空間的地方提高 *最多副本數*，或取消固定機器。Forgeyard 不會加一個要等空間的副本。
- *Not scaling now: …*：修改正在重新啟動它的副本、某個副本所在的機器離線，或它在 2 分鐘內被啟動、喚醒或修改。之後會自己繼續。
- 什麼都沒寫，而且負載一直低於目標：負載是處理中和在閘道隊伍裡等待的請求，和 *Concurrent requests* × 目標（80%）比較。*Concurrent requests* 為 32 時，一個副本要承擔 25.6 個請求才會想多一個；在 **進階** 裡調低 *Concurrent requests* 或目標。
- 有副本還在啟動：一次只啟動一個；等它就緒才考慮下一個。
- 已經到 *最多副本數*，或它是影片部署（永遠不會自動調整）。

應該移除的副本在**排空**期間會留著：它先把正在處理的請求做完（最多 30 分鐘）。如果負載又升高，它會被留下（事件裡的 *Kept replica 1: …*）。

## 副本在等待：沒有空的主機連接埠

**你會看到：** 副本沒有被放到任何機器上，部署頁面顯示 *Cannot be placed: gpu-02: no free port: 3 of 3 in use (host ports 33000-33002)*，或 *not enough free ports: 2 of 3 in use, it needs 2*。部署預覽中那台機器也會顯示同樣的一行。

**原因：** agent 用它連接埠範圍（`FORGEYARD_PORT_RANGE`，預設 `30000-32767`）內的主機連接埠公開服務和模型副本。模型副本佔用兩個（agent 的金鑰守門員聽一個，推論引擎聽另一個）。伺服器會計算機器上副本已佔用的連接埠，並略過沒有足夠空連接埠的機器，就像略過記憶體不夠的機器一樣，而不是把副本送到只能在那裡等待的地方。透過 SSH tunnel 連線的機器常有很小的範圍，因為範圍內的每個連接埠都要轉送。1.4.2 之前的 agent 不會回報它的範圍，它們的連接埠不會被計算。

agent 給不出連接埠的副本（在伺服器開始計算連接埠之前就被放上去的）會回報 *no free host port left in 33000-33002*。如果伺服器的計算也這麼認為，就把它從那台機器拿下來：它會被放到有空間的機器，或帶著上面的原因等待。如果計算結果還有空間，代表 Forgeyard 以外的程式佔用了範圍內的連接埠：agent 會跳過它們，並在 backoff 後再試一次。

**做法：** 停掉那台機器上的某些東西、部署到別台機器，或給 agent 更大的範圍（並轉送或開放那些連接埠，讓伺服器連得到），然後重新啟動 agent：

```bash
sudo forgeyard agent runtimes   # the last line shows the range the agent uses
```

## 機器把副本公開在 loopback 位址上

**你會看到：** **開始使用 → 設定健康檢查** 和機器的頁面出現 *gpu-02 publishes its replicas on 127.0.0.1*，部署在那台機器上的模型可能回應 502 或意料之外的內容。

**原因：** agent 把副本公開在它朝向伺服器的位址上：也就是它連線的本機端，除非 `FORGEYARD_BIND_ADDRESS` 指定了別的位址。透過 SSH tunnel 或自己主機上的 proxy 連到伺服器的 agent，連的是 `127.0.0.1`，所以它回報的就是這個位址，閘道就會在**伺服器**的主機上連 `127.0.0.1`：連到的是伺服器自己的連接埠，而不是那台機器的。1.4.5 起 agent 也會告訴伺服器它那一端的連線；如果那一端就是伺服器看到的對方，代表中間沒有任何東西，agent 在伺服器自己的主機上，loopback 就是對的。只有其他機器會被檢查，而且只檢查 1.4.5 的 agent。如果範圍最多 64 個連接埠、而且每個連接埠都已轉送到伺服器的主機（伺服器的 loopback 上每個連接埠都有東西在聽），就像指南中的 [SSH tunnel](how-to.md#run-a-machine-without-internet-access)，就不會出現這個警告。

**做法：** 以下擇一。

- 也把機器的連接埠範圍透過 tunnel 轉送回來：選一個小範圍（`FORGEYARD_PORT_RANGE=33000-33002`），並在承載 agent 連線的 `ssh` 指令中，每個連接埠加一個 `-L`（[做法](how-to.md#run-a-machine-without-internet-access)）。
- 或用 `FORGEYARD_BIND_ADDRESS`（`--bind-address`）給 agent 一個伺服器連得到的位址（它的 LAN 或 VPN 位址），並在那裡開放連接埠範圍。

然後重新啟動 agent。如果伺服器其實能以 Forgeyard 看不到的方式連到那個位址（例如伺服器主機上的 proxy），就對這個警告按 **隱藏 30 天**。

## 伺服器拒絕了機器回報的位址

**你會看到：** **開始使用 → 設定健康檢查** 和機器的頁面出現 *The gateway does not dial gpu-02's replicas*，那台機器上的部署回應 503，並說明 *the server does not dial the address its machine reported*。從 1.7.0 起，部署頁面會寫「1/1 健康，0 就緒：伺服器不會連到機器回報的位址」，**試試看**也會說明同樣的原因。

**原因：** 從 1.6.5 起，閘道要把副本的請求送到哪裡，由伺服器決定，不再直接採用 agent 回報的位址。伺服器只會連到符合以下條件的 IP 位址：是那台機器連到伺服器時所用的位址（伺服器看到的位址，會考慮 `TRUSTED_PROXIES`），或落在 `REPLICA_NETWORKS` 裡；連接埠也必須在 agent 宣告的連接埠範圍內。agent 會把副本公開在它這一端的連線位址上，所以 LAN 上的機器、伺服器本機上的機器，以及透過指南中 [SSH tunnel](how-to.md#run-a-machine-without-internet-access) 連線的機器（它從伺服器主機的 `127.0.0.1` 連進來，它的連接埠也轉送到那裡），都不需要任何設定。設定了 `FORGEYARD_BIND_ADDRESS` 指向其他位址的 agent，或在 NAT 後面的 agent，則不符合。

**做法：**

- 如果警告中的位址是對的（伺服器連得到的機器 LAN 或 VPN 位址），就把它或它所在的網段加進伺服器 `.env` 的 `REPLICA_NETWORKS`，例如 `REPLICA_NETWORKS=198.51.100.0/24`，然後重新啟動伺服器。agent 會重新連線，副本也會重新檢查。
- 如果伺服器前面的反向代理讓每台機器看起來都從代理的位址連進來，就把 `TRUSTED_PROXIES` 設成代理的位址（[做法](how-to.md#use-your-own-certificate-or-a-reverse-proxy)）。
- 如果那個位址出乎你的預期，先檢查那台機器上執行的東西：被改過的 agent 可以回報任何位址。
- 從 1.7.0 起，agent 是 1.7.0 以上的機器不會出現這個結果：閘道會改用 agent 主動連到伺服器的連線連到它的副本（[經由 agent 的通道](how-to.md#through-the-agents-tunnel)）。請更新 agent；如果機器頁面的 **閘道連到副本的方式** 是 **只直接連線**，改回 **自動**。

## 副本顯示健康，請求卻回 502

**你會看到：**部署頁面顯示副本健康，但送給它的請求回 `502`，訊息是 *No replica of 'chat' could be reached
(ConnectTimeout).* 或 *(ConnectError)*，代碼 `upstream_unreachable`。

**原因：**agent 是在自己的機器上檢查副本，閘道則是從伺服器連到副本，用的是部署頁面上這個副本的位址和連接埠。如果兩者之間有防火牆或 NAT，或伺服器在另一個網路（例如雲端），agent 往外的連線可以通過，伺服器往內的連線卻被擋住。副本在它的機器上是健康的，只是伺服器連不到它。從 1.6.10 起，伺服器會自己檢查：連續兩次連不到（每 15 秒檢查一次）之後，**設定健康檢查**會出現 *The server cannot reach gpu-02's replicas*，並寫出位址和連接埠；部署頁面會在副本旁標示「伺服器連不到」；502 的訊息也會寫出那個位址。從 1.7.0 起，這樣的副本不再算就緒：部署頁面會寫「1/1 健康，0 就緒：伺服器連不到它」，路由也算 0 個就緒，**試試看**會直接說明原因，不會再送出請求。

**做法：**在伺服器的主機上，連那個位址和連接埠：

```bash
curl -sk -m 5 -o /dev/null -w '%{http_code}\n' https://192.168.1.21:30000/
```

逾時（`000`，結束代碼 28）或 *connection refused* 表示伺服器沒有路可以連到那台機器。把機器的 agent 更新到 1.7.0 以上，閘道就會改用 agent 主動連到伺服器的連線（[經由 agent 的通道](how-to.md#through-the-agents-tunnel)）。或對伺服器開放機器的連接埠範圍，或用 VPN 把兩者連起來（[伺服器和 GPU 在不同網路](how-to.md#run-the-server-and-the-gpus-on-different-networks)）。

## 機器的副本還在預設網路上

**你會看到：** **設定健康檢查**和機器的頁面出現 *gpu-02 runs replicas on the container engine's default network*，並列出部署的名稱。

**原因：** 從 1.7 起，agent 會把每個副本容器放在 Forgeyard 自己的網路上（Docker 是 `forgeyard-replicas`，Podman 是每個副本一個網路），和其他容器隔開。agent 更新之前由舊版 agent 啟動的容器，更新後仍留在容器引擎的預設網路：agent 會接手這些容器，不會重新啟動它們，模型才不會中斷。在預設網路上，機器上的任何其他容器都不需要金鑰就能連到引擎本身的連接埠。

**做法：** 把列出的每個部署先**停止**，再**啟動**。它的容器會在 Forgeyard 的網路上重新啟動，警告也會消失。部署當掉重啟或被編輯時，容器也會重新啟動。agent 啟動時，它的 log 也會列出同樣的容器。

## 機器上的新行程打不開它的 GPU

**你會看到：** **開始使用 → 設定健康檢查** 和機器的頁面出現錯誤 *New processes on gpu-01 cannot open its GPUs
(/dev/nvidia0: Operation not permitted)*。那台機器上的行程推論引擎一啟動就失敗，出現
`cuInit: CUDA_ERROR_NO_DEVICE` 或 `Failed to initialize NVML: Unknown Error`，但同一台機器上容器裡的模型照常回應，機器的頁面也仍列出每張 GPU。需要在那些 GPU 上執行行程的部署會等待，原因是 *new processes there cannot open its NVIDIA GPUs*。

**原因：** agent 每 5 分鐘（以及啟動時）檢查一次：以它的workload 帳號執行的新行程，能不能打開 GPU 的裝置節點（`/dev/nvidiactl`、`/dev/nvidia-uvm` 和每個 `/dev/nvidiaN`；AMD 是 `/dev/kfd` 和 render 節點）。用 `docker run --gpus all` 時，NVIDIA runtime hook 是在 Docker 和 systemd 不知道的情況下，把 GPU 裝置交給 agent 的容器。主機執行 `systemctl daemon-reload` 時（安裝套件、自動更新、任何 unit 變更：在共用主機上很常發生），systemd 會依它知道的內容重新套用容器的 cgroup，那份裝置存取權就沒了。已經打開的照常運作（agent 讀 GPU 的數值、原本在跑的推論引擎）；那個容器裡每一次新的開啟都會被拒絕。新的容器會重新拿到存取權，所以容器裡的模型不受影響。AMD 的 agent 也不受影響：它的指令以 `--device` 傳入 `/dev/kfd` 和 `/dev/dri`。檢查失敗期間，Forgeyard 不會把行程類 workload放到那些 GPU 上。

**做法：**

1. 重新啟動 agent 容器：`sudo docker restart forgeyard-agent`。它會拿回裝置，錯誤會在下一次檢查時消失（連上伺服器時會再檢查一次）。容器裡的模型會繼續執行。
2. 用機器頁面上 **更新 agent** 的指令更新它（錯誤上的 **更新指令** 會開啟它）。從 1.4.5 起，這個指令會在 `--gpus all` 旁邊，再以 `--device` 傳入 NVIDIA 的裝置節點；Docker 會記下它們，所以 reload 不會再把它們拿走：

   ```bash
     --gpus all \
     --device /dev/nvidiactl \
     --device /dev/nvidia-uvm \
     --device /dev/nvidia-uvm-tools \
     --device /dev/nvidia0 \
     …
   ```

   1.4.5 以前的 agent 不會回報它的裝置節點；它的指令改用一小段 shell 迴圈列出主機的裝置節點（`$(for d in /dev/nvidiactl … /dev/nvidia[0-9]*; do … done)`），主機沒有的節點會跳過。如果主機上沒有 `/dev/nvidia-uvm`，先執行 `sudo nvidia-modprobe -u -c=0`。

如果加了裝置參數還是發生：某些 `runc` 版本搭配 systemd 的 cgroup driver，在主機沒有 NVIDIA 裝置的 `/dev/char` 連結時，仍會丟掉這些規則。用 NVIDIA Container Toolkit 建立它們（`sudo nvidia-ctk system create-dev-char-symlinks --create-all`；NVIDIA 在 nvidia-container-toolkit 的 discussion #1133 有一條 udev 規則，讓它們在重開機後仍在），或改用 CDI 啟動 agent，取代 `--gpus all`（`--device nvidia.com/gpu=all`，先執行 `sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml`）。把 Docker 的 cgroup driver 改成 cgroupfs 也能避免，但會重新啟動主機上的每個容器：共用主機上不要這樣做。

不在容器裡（install.sh 或 checkout）時，同樣的錯誤代表workload 帳號本身不能打開這些裝置：檢查它們的權限和那個帳號的群組（`video`、`render`），然後重新啟動 agent。

## 送往機器的流量沒有加密

**你會看到：** **開始使用 → 設定健康檢查** 和機器的頁面出現 *Traffic to gpu-02 is not encrypted: update the agent*。

**原因：** 從 1.4.5 起，閘道以 TLS 連每個副本，但 gpu-02 的 agent 比較舊，只能以純 HTTP 提供副本。所以副本的內部金鑰、提示詞和回答，在伺服器和 gpu-02 之間都以明文經過網路。它會繼續服務：在你更新之前，什麼都不會停。

**做法：** 更新 agent（警告上的 **更新指令** 會開啟那台機器的指令；[更新 agent](how-to.md#update-an-agent)）。新的 agent 連上後一秒內就會拿到憑證，警告就會消失。部署在那裡的模型在更新期間會繼續執行（agent 會接手它們）。

## 機器沒有副本的憑證

**你會看到：** **開始使用 → 設定健康檢查** 出現錯誤：*gpu-02 has no certificate for its replicas*、*gpu-02's replica certificate has expired* 或 *… is not being renewed*；只部署在那台機器上的模型回應 503，其他模型則由其他機器上的副本回應。

**原因：** 1.4.5 的 agent 只以 TLS 提供副本，用的是伺服器替那台機器簽發的憑證。它在連線時申請，並在到期前 10 天更新（有效 30 天）。對這樣的機器，閘道絕不會退回純 HTTP，所以沒有有效憑證時就連不到它的副本。如果伺服器拒絕了申請，錯誤會寫出原因（伺服器紀錄裡也有）。常見原因：

- agent 已經很久沒有連線（離線的機器無法更新憑證）；
- 伺服器無法讀取或建立 `data/tls` 裡的 CA（有 `ca.crt` 卻沒有 `ca.key`，或資料目錄是唯讀的）：伺服器紀錄會寫 *no certificate can be made*；
- agent 的狀態目錄無法寫入，或 agent 無法產生金鑰：它的紀錄會寫 *cannot be used*。

**做法：** 查看 agent 的紀錄（`journalctl -u forgeyard-agent` 或 `docker logs forgeyard-agent`）和伺服器的紀錄。修正它們指出的問題，然後重新啟動 agent：它會立刻重新申請。如果 `data/tls` 遺失了 `ca.key`，請從備份還原（[備份與還原](how-to.md#back-up-and-restore)）；新的 CA 對副本也行得通（每個 agent 會自己拿到新憑證），但先前為了伺服器信任舊 CA 的瀏覽器和 agent，必須改為信任新的。

## 來自 /v1 的錯誤：401、403、429、503

閘道以 OpenAI 的格式回應錯誤：`{"error": {"message", "type", "param", "code"}}`。`code` 會說明發生了什麼事。

### 401

`missing_api_key`、`invalid_api_key`、`expired_api_key`、`revoked_api_key`、`account_disabled`：沒有帶金鑰（請送出 `Authorization: Bearer fyk_…`）、金鑰錯誤、過期或已撤銷，或金鑰擁有者的帳號已停用（團隊金鑰沒有擁有者：撤銷之前都可以使用）。請到 **API 金鑰** 檢查金鑰；需要的話建立一把新的。

### 402

**你會看到：** `402`，帶著 `budget_exhausted` 或 `budget_unpriced`，以及標頭 `X-Forgeyard-Budget-Exhausted: key`（或 `person`、`team`、`provider:<name>`）。

**原因：** 這個請求只能由雲端供應商處理，而每月預算讓它無法送往任何一個能處理它的供應商：

- `budget_exhausted`：金鑰、金鑰擁有者或供應商的預算已經用完，或這個請求預留的費用會超過預算。錯誤裡的 `budget` 物件會列出預算、已花費和已預留的金額、這個請求最多可能花多少，以及 `resets_at`（下個月 1 日 00:00 UTC）。
- `budget_unpriced`：有預算適用，但供應商的模型沒有價格，所以無法預留它的費用。

本機副本絕不受預算限制：只要有本機副本能處理，就由它處理。

**做法：**

- `budget_exhausted`：等到 `resets_at`，或請人提高雲端預算（金鑰雲端預算在 **API 金鑰** → **限制**，個人雲端預算在 **用量** → **費用** → **雲端預算**，供應商的雲端預算在它的頁面）。啟動這個模型的本機部署也有幫助。`max_tokens` 較低的請求預留得比較少，可能還放得進預算。OpenAI 的 SDK 不會重試 402，重試也沒有用。
- `budget_unpriced`：由管理員在供應商的頁面設定模型的價格（**價格**，或 **從 OpenRouter 更新價格**）。

更多內容請見[雲端預算](cloud-providers.md#budgets)。

### 403

自 1.7.1 起，模型不再回 403：金鑰不能使用的模型會回 `404 model_not_found`，和不存在的模型完全相同，所以被限制只能用某些模型的金鑰無法得知還部署了哪些模型。**請求紀錄** 頁面上這類呼叫仍顯示為 `model_not_allowed`。金鑰的擁有者（或管理員）可以在 **API 金鑰** 修改金鑰的模型清單。

### 429

`rate_limit_exceeded`：超過這把金鑰每分鐘的請求數或 token 數。請等待 `Retry-After` 標頭裡的秒數；限制是以最近 60 秒計算。管理員為你的金鑰設定的限制是鎖定的；如果要修改，請找管理員。

### 503

`no_ready_replica`：模型存在，但它沒有任何一個副本處於就緒狀態：還在下載或啟動、已停止，或所在的機器離線。錯誤訊息會列出每個副本的狀態。請查看這個部署的頁面；另見[模型有列出，卻回應 503](#a-model-is-listed-but-answers-503)。

`model_waking`（1.5.0）：部署開啟了閒置時休眠；請求喚醒了它，但它沒有在 `wake_wait` 內就緒。照 `Retry-After` 重試；如果一直發生，就調高 `wake_wait`（以及用戶端的逾時）、給路由一個雲端分層，或關閉 *閒置時休眠*。`cannot_wake`：它現在無法啟動，原因如訊息所述（沒有機器有空間、指定的機器離線、推論引擎失敗）：請查看部署的事件（[閒置時休眠](concepts.md#sleep-when-idle)）。

其他錯誤：`404 model_not_found`（對這把金鑰沒有這個名稱的模型：請查看 `/v1/models` 和[模型沒有出現在 /v1/models](#a-model-is-missing-from-v1models)）、`502`（連不到某個副本，或副本拒絕了它的內部金鑰：通常是因為它的 agent 重新啟動了；幾秒內就會恢復）、`504 upstream_timeout`（在 `GATEWAY_READ_TIMEOUT` 內沒有回應，預設 600 秒），以及只限串流請求的 `504 first_answer_timeout`（串流沒有在部署的 *等待首次回應* 內開始，預設 120 秒：在 **進階** 調高它）。每個錯誤碼都列在[參考資料](reference.md#errors)。

### 來自雲端供應商的錯誤

送往雲端供應商的模型會多出這些錯誤。回應的 `X-Forgeyard-Target` 會說明是不是由供應商回答的。

- 模型明明列在 **供應商模型** 上卻回應 `404 model_not_found`：它是只有雲端的模型，而金鑰的雲端設定不是 **本機優先，也能直接用雲端模型**。
- `400 cloud_only_model`：請求帶了 `X-Forgeyard-Local-Only: 1`（或路由勾選了 **僅本機**），但這個模型只由雲端供應商提供。
- `502 provider_auth_failed`：供應商拒絕了 Forgeyard 給它的金鑰；請管理員到 **雲端 → 供應商** 修正。`502 provider_blocked`：對外連線規則拒絕了供應商的位址。`502 provider_redirect`：供應商回應了重新導向，而 Forgeyard 絕不跟隨；請檢查它的 base URL。
- `429 provider_rate_limited`：雲端層的每個目標都達到速率限制；請依 `Retry-After` 等待。
- `402 budget_exhausted`、`402 budget_unpriced`：每月預算；請見 [402](#402)。
- 其他 4xx 會保留供應商的狀態碼、代碼和訊息，並在訊息前加上供應商的名稱。

更多內容請見[雲端供應商](cloud-providers.md#troubleshooting)。

## 程式收到 410 apps_removed

**你會看到：**腳本或程式收到 **410 Gone**，code 是 `apps_removed`：來自 `POST /api/workloads`、`GET /api/workloads/templates`、workload 的 `PUT …/gateway`、`POST …/stop` 或 `…/start` 或 `DELETE`、`/x/` 底下的任何位址，或 `POST /api/playground/vision/<name>/<task>`。或是建立、修改 API 金鑰時把 `workloads` 設成 `listed` 或 `all`，收到 **422** `apps_removed`。

**原因：**應用程式、範本和 `/x/` 在 1.5.3 移除了（[應用程式（已移除）](reference.md#apps-removed)）。升級時移除了剩下的應用程式；稽核紀錄裡每一個都有一筆 `workload.removed_in_upgrade`，記下它原本執行的東西。

**解決：**把程式需要的東西當成模型部署，在 `/v1` 呼叫；內建推論引擎跑不了的模型，加一個自訂推論引擎（**模型 → 推論引擎**）。如果是模型部署的 workload，410 會寫出它的部署：請改為停止、啟動或刪除那個部署。管理金鑰的腳本：不要再送 `workloads` 和 `workload_list`。

## 程式不信任憑證

**你會看到：** 呼叫 `/v1` 的程式失敗，訊息是 `certificate verify failed`、`self-signed certificate in certificate chain`、`unable to get local issuer certificate` 或 `SELF_SIGNED_CERT_IN_CHAIN`。同一個位址在已經信任 CA 的瀏覽器裡卻正常。

**原因：** 伺服器的憑證來自 Forgeyard 自己的 CA，而每個程式各自決定要信任哪些憑證授權單位。把 CA 裝進瀏覽器或系統，管不到自帶清單的程式：Python 的 `requests` 和 OpenAI SDK（透過 `httpx`）使用 `certifi` 套件的清單，而不是系統的清單；Node.js 也內建自己的清單。

**做法：** 從 **信任這台伺服器** 取得 `forgeyard-ca.pem`，核對它的指紋，再用下列其中一種方式交給程式：

| 程式 | 方式 |
|---|---|
| curl | `curl --cacert forgeyard-ca.pem …`，或把 CA 裝進系統（見下方） |
| Python、OpenAI SDK、`httpx` | 在程式碼裡：SDK 用 `http_client=DefaultHttpxClient(verify=ssl.create_default_context(cafile="forgeyard-ca.pem"))`（`httpx` 也是同樣的 `verify=`），如[快速入門](quick-start.md#python-with-the-openai-sdk)所示；或用 `SSL_CERT_FILE` |
| Python、`requests` | `REQUESTS_CA_BUNDLE` |
| Node.js | `NODE_EXTRA_CA_CERTS=forgeyard-ca.pem`：加進 Node 自己的清單，原本的清單仍保留 |
| 其他程式 | 它自己指定 CA 檔案的設定，如果有的話 |

`SSL_CERT_FILE` 和 `REQUESTS_CA_BUNDLE` 會**取代**程式原本的清單。如果程式只連 Forgeyard，只指向 `forgeyard-ca.pem` 沒有問題；但這樣它連其他 HTTPS 網站（雲端 API、套件庫）都會失敗。這種程式請把 CA 裝進系統，再把變數指向系統的清單，這份清單就會同時包含兩者：

```bash
sudo cp forgeyard-ca.pem /usr/local/share/ca-certificates/forgeyard-ca.crt
sudo update-ca-certificates
export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
export REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
```

以上是 Debian 和 Ubuntu 的做法；其他系統的步驟請看 **信任這台伺服器**。設定變數後請重新啟動程式。完全無法指定 CA 的程式，需要一張它本來就信任的憑證：請見[使用自己的憑證或反向代理](how-to.md#use-your-own-certificate-or-a-reverse-proxy)。

## 模型沒有出現在 /v1/models

**你會看到：** 你預期的模型不在 `GET /v1/models` 裡，呼叫它則回應 `404 model_not_found`。

**原因：** `/v1/models` 只列出**這把金鑰**現在能使用的模型。以下情況模型不會列出：

- **它的部署已停止**，而且沒有這把金鑰能使用的供應商提供它。啟動中的部署仍會列出；停止的部署會從清單消失，直到再次啟動；
- 金鑰被限制只能用**其他模型**（呼叫同樣回 `404 model_not_found`；**請求紀錄** 頁面上顯示為 `model_not_allowed`）；
- 只有**雲端供應商**提供它，而金鑰的雲端設定不是 **本機優先，也能直接用雲端模型**：對這把金鑰來說，這個模型不存在；
- 部署或路由已被**刪除**，或名稱不是你以為的那個：程式使用的名稱是部署（或路由）的名稱，在它的頁面上標示為 *模型名稱*。

**做法：** 打開 **服務中** 查看模型的狀態；停止的部署請按 **啟動**。到 **API 金鑰** 檢查金鑰的模型清單和它的 *雲端供應商* 設定。

## 模型有列出，卻回應 503

**你會看到：** 模型在 `/v1/models` 裡，但呼叫它回應 `503 no_ready_replica`。

**原因：** 部署應該在執行，但還沒有就緒的副本：模型還在下載、推論引擎還在啟動、某個副本失敗後正在重新啟動，或它所在的機器離線。訊息會列出每個副本的狀態，例如 `replica 0 on gpu-01: downloading`。如果你還是呼叫已停止的部署，也會得到同樣的回應（`The deployment is stopped.`）。

**做法：** 打開部署的頁面。下載或啟動中就等待（頁面會顯示進度）。如果副本一直失敗，頁面上的輸出會說明原因；機器離線請見[agent 顯示離線](#an-agent-shows-offline)。如果想讓這段期間的請求改送雲端供應商，請把供應商模型放進部署 **分流與備援** 後面的層（[雲端供應商](cloud-providers.md#let-a-deployment-spill-to-a-provider-model)）；放另一個本機部署也可以（[讓兩個本機部署分攤請求](how-to.md#share-requests-between-two-local-deployments)）。

## 請求沒有溢出到雲端

**你會看到：** 部署的分流與備援後面的層有供應商模型，但本機副本忙碌或停擺時，請求仍然失敗（503、429）或在等待。回應沒有 `X-Forgeyard-Spilled`。

**原因**，依序檢查：

1. **金鑰的雲端設定是「只用本機」。** 除非有人改過，每把金鑰都是 **只用本機**，包括 1.2 之前建立的每把金鑰。這種金鑰絕不會送到雲端供應商，而是直接拿到本機的錯誤。
2. 路由勾選了 **僅本機**，或請求帶了 `X-Forgeyard-Local-Only: 1`（試用區的 *僅本機（絕不使用雲端）* 會送出它）。
3. 這個端點不會送往供應商：只有對話、補全和嵌入會；rerank、score 和語音轉文字只在本機。
4. 原因不是會溢出的那幾種。請求只在回應開始之前、本機層無法使用、忙碌，或回應 429 或 503 時才會往下一層；提示太長、放不進本機上下文的情況，只有開啟 **提示詞太長時溢出** 才會溢出。400、請求送出後逾時，或已經開始的串流，都絕不溢出。
5. **預算**用完了：回應會帶 `X-Forgeyard-Budget-Exhausted`。
6. 供應商，或它在路由裡的目標，已被**停用**。

**做法：** 到 **API 金鑰**，打開金鑰的 **限制**，把 *雲端供應商* 設為 **本機優先，忙時改送雲端**（或 **本機優先，也能直接用雲端模型**，連只有雲端的模型也能用），再按 **儲存限制**。一般人最多只能選到管理員在 **雲端政策** 允許的程度。在試用區裡，管理員可以使用雲端，其他人則是那個上限。詳細內容請見[請求何時溢出](cloud-providers.md#when-a-request-spills)。

## 圖片被拒絕

**你看到：** 帶圖片（或音訊、影片）的對話請求回應 400 或 413；`code` 說明原因。請求的任何內容都沒有送到推論引擎。

| `code` | 原因 | 怎麼做 |
|---|---|---|
| `media_not_supported` | 模型不接受這種媒體：純文字模型、加入時沒有 projector 檔的 GGUF 模型，或部署的 *Videos per request* 為 0 時送影片 | 改用視覺模型；重新加入 GGUF 模型並附上 projector；在 **進階** 開啟影片 |
| `too_many_media_items` | 圖片多於部署的 *Images per request*（4） | 少送一些，或調高它 |
| `media_url_refused` | 網址是 `file://` 或其他 scheme、帶有帳密，或主機是（或轉址到）私有、loopback、link-local 或 metadata 位址 | 改送公開的 `https://` 網址或 `data:` URI。區網內的圖片伺服器，請在伺服器上設定 `MEDIA_ALLOW_PRIVATE_HOSTS=true` |
| `media_fetch_failed` | 閘道下載不到：對方回應的狀態碼不是 200、超過 20 秒、轉址超過 3 次，或傳回的不是圖片 | 自己打開網址看看；有些網站拒絕程式下載。改以 `data:` URI 送出檔案 |
| `media_too_large`（413） | 檔案大於 `MEDIA_FETCH_MAX_MB`（20） | 送小一點的圖片，或調高設定 |
| `request_too_large`（413） | 圖片以 base64 內嵌後（比檔案大三分之一），請求超過部署的 *Largest request*（64 MiB） | 送小一點的圖片，或在 **進階** 調高 |
| `file_input_not_supported` | `file` 區塊（PDF）：內建推論引擎都不接受檔案，閘道也不會轉換 | 改送頁面圖片或文字 |
| `media_local_only` | 模型只由雲端供應商提供；媒體只留在你自己的部署上 | 改用本機的視覺模型 |

vLLM 上的視覺模型**開啟影片後無法啟動**：vLLM 啟動時會為一段長影片預留記憶體，剩給 KV cache 的就不夠了。調低上下文長度，或再把影片關掉。

## 語音被拒絕，或聽起來不對

**你看到：** `/v1/audio/speech` 回應 400；`code` 說明原因。任何內容都沒有送到推論引擎。

| `code` | 原因 | 怎麼做 |
|---|---|---|
| `voice_cloning_not_supported` | 請求帶了參考錄音（`ref_audio`、`speaker_ref_b64` 等）、以音訊或連結當聲音，或 `task_type: "Base"`；或程式試圖上傳聲音 | 使用模型自己的聲音：`GET /v1/audio/voices?model=…` |
| `input_too_long` | 字元數超過部署的 *Longest input*（vLLM-Omni 與 llama.cpp 預設為上下文的四分之一，即 1,024；speaches 為 4,096） | 把文字按句子或段落拆開，或在 **進階** 調高它（上下文也一起調高） |
| `unsupported_response_format` | 推論引擎不產生這種格式（llama.cpp 的 mp3 或 opus、speaches 的 opus 或 aac） | 改用它能產生的格式；訊息會列出來 |
| `stream_format_not_supported` | 對 llama.cpp 或 speaches 用了 `stream_format: sse` | 改用 `audio`，或拿掉它 |
| `language_not_supported` | 把中文、日文或韓文送給 speaches：它已發布的版本會刪掉這些字 | 改用 Qwen3-TTS 部署 |

**音訊最後被截掉：** llama.cpp 生成到 `n_predict` 個音訊幀就停；請求沒給時，閘道設為每個字元十個（至少 512，最多到上下文長度）。說得比較慢的模型可能需要更多：自己送 `n_predict`，並保持在部署的上下文長度內。

**中文被念成英文，或念得不好：** 在 llama.cpp 上，Qwen3-TTS 沒收到 `lang` 時會說英文。閘道會依中文、日文或韓文字元自動設定；如果文字大多是拉丁字母，請自己送 `"lang": "zh"`。

**聲音不是指定的那一個：** OpenAI 的聲音名稱（`alloy`、`nova` 等）不是模型的聲音；閘道改用模型的預設聲音，並在 `X-Forgeyard-Voice` 標出。請改用模型列出的聲音。

**串流卻到最後才一次送出：** 有些模型要把整句做完才會吐出音訊（llama.cpp 上的 Chatterbox 就是）。Qwen3-TTS 會串流。

## 圖片請求被拒絕，或很慢

**你看到：** `/v1/images/generations` 回應 400；`code` 說明原因。任何內容都沒有送到推論引擎。

| `code` | 原因 | 怎麼做 |
|---|---|---|
| `response_format_not_supported` | `response_format: url`。Forgeyard 不保留圖片，所以沒有網址可給 | 拿掉它（或用 `b64_json`），並解碼 `data[].b64_json` |
| `too_many_images` | `n` 超過部署的 *Images per request* | 少要幾張，或調高它（在 vLLM-Omni 上記憶體會跟著變大） |
| `image_too_large` | 某一邊超過 *Largest side*（預設是模型自己的尺寸） | 要小一點的尺寸，或在 **進階** 調高 *Largest side* |
| `invalid_size` | 不是 `WIDTHxHEIGHT`，或邊長不是 16 的倍數（Stable Diffusion 的 UNet 為 64） | 使用訊息建議的尺寸 |
| `too_many_steps` | `num_inference_steps` 超過 *Most steps* | 少一點步數 |
| `invalid_request` | 沒有提示，或提示裡有 `<sd_cpp_extra_args>` | 送出提示；改用 `num_inference_steps`、`seed`、`negative_prompt` |

**429 `queue_full`：** 部署忙碌中，佇列也滿了。等待 `Retry-After` 秒、加一個副本，或調高 *Queue length*。**503 `queue_timeout`：** 請求等待的時間超過了 *Timeout*。

**504 `upstream_timeout`：** 產生圖片花的時間超過部署的 *Timeout*（vLLM-Omni 為 600 秒，stable-diffusion.cpp 為 1,800 秒）。在 CPU 上，請要小一點的尺寸、少一點步數或少幾張圖片，或調高 *Timeout*。

**關於記憶體的 `engine_error`：** vLLM-Omni 部署會一直占著它最大的請求所需要的記憶體。如果共用的卡記憶體不夠，調低 *Images per request* 或 *Largest side*，或在 **進階** 開啟 *Offload to host memory*（較慢）或 *VAE tiling*。

**圖片看起來不像模型的範例：** stable-diffusion.cpp 的取樣設定來自目錄項目的推論引擎參數（Z-Image-Turbo：`--cfg-scale 1 --steps 8`）。從搜尋加入的模型沒有這些設定：請加到它的項目裡。

**`sd-cpp` 副本在 CPU 機器上無法啟動：** 它的行程推論引擎需要 glibc 2.39 以上（Ubuntu 24.04、Debian 13），以及能解開 `.zip` 推論引擎的 1.3 版 agent。舊版 agent 會在配置結果裡顯示 "cannot unpack .zip engines"：請更新它。

## 圖片編輯被拒絕

**你看到：** `/v1/images/edits`（或試用區的 **編輯**）回應 400 或 413；`code` 說明原因。任何內容都沒有送到推論引擎。

| `code` | 原因 | 怎麼做 |
|---|---|---|
| `edits_not_supported` | 這個模型只用文字產生圖片，不會編輯 | 改用 `/v1/images/generations`，或改用模型頁面標示 *可編輯圖片* 的模型（FLUX.2 [klein]） |
| `generation_not_supported` | 這個模型只會編輯（Qwen-Image-Edit），請求卻送到 `/v1/images/generations` | 把圖片送到 `/v1/images/edits` |
| `missing_image` | 請求裡沒有圖片 | 以 `image`（multipart）或 `images: [{"image_url": …}]`（JSON）附上 |
| `too_many_input_images` | 圖片比部署的 *Input images*（預設 1 張）多 | 少送幾張，或在 **進階** 調高 *Input images*（最多到模型接受的張數：FLUX.2 [klein] 是 4 張） |
| `input_image_too_large` | 有一張圖片的寬或高超過 *Largest input* | 先縮小，或調高 *Largest input*（估算會跟著變大） |
| `unsupported_image_format` | 不是 PNG、JPEG 或 WebP（iPhone 的 HEIC 照片、GIF） | 先轉檔 |
| `invalid_image` | 圖片檔頭沒有寫尺寸，或 data: URL 不是 base64 | 重新傳送檔案；檢查它的編碼方式 |
| `mask_not_supported` | 帶了 `mask` | 拿掉它，在指示裡描述要改什麼 |
| `file_id_not_supported` | 圖片是以 `file_id` 給的 | 直接傳送圖片本身或它的位址 |
| `media_url_refused`、`media_fetch_failed` | 伺服器不能抓或抓不到的位址（私有位址、下載失敗） | 改用檔案或 data: URL 直接傳送圖片 |
| `unsupported_output_format` | 推論引擎編輯時不產生這種格式（stable-diffusion.cpp 只有 `png` 和 `jpeg`） | 改要它會產生的格式 |

**413 `media_too_large`：** 圖片超過 `MEDIA_FETCH_MAX_MB`（伺服器的設定）。**整個請求 413：** 請求比部署的 *Largest request* 大。其他的（`too_many_images`、`image_too_large`、`invalid_size`、429、504）和[圖片請求](#an-image-request-is-refused-or-slow)相同。

**結果沒有用到第二張圖片：** 部署只收一張（*Input images* 是預設的 1）：它回應了 `too_many_input_images`，或你只送了一張。請調高 *Input images*。

## 影片失敗或被拒絕

**你看到：** `POST /v1/videos` 回應 400；`code` 說明原因。任何內容都沒有送到推論引擎。

| `code` | 原因 | 怎麼做 |
|---|---|---|
| `video_too_long` | `seconds` 超過部署的 *Longest video* | 要短一點的秒數，或調高它（記憶體會跟著變大） |
| `video_too_large` | 某一邊超過 *Largest side*，或每格像素比預設尺寸放大到該邊時還多 | 要模型自己的尺寸（Wan2.1 為 832x480），或調高 *Largest side* |
| `invalid_size` | 不是 `WIDTHxHEIGHT`，或邊長不是 16 的倍數（Wan2.2-5B 為 32） | 使用訊息建議的尺寸 |
| `input_reference_not_supported` | 只從文字做影片的模型收到起始圖片，或帶了推論引擎會自己下載的參考輸入（`image_reference`、`video_reference`、`audio_reference`） | 拿掉它，或改用接受起始圖片的模型（Wan2.2-TI2V-5B） |
| `input_reference_required` | 圖片轉影片的模型沒有收到起始圖片 | 以 `input_reference` 附上 |
| `input_image_too_large`、`unsupported_image_format`、`invalid_image`、`file_id_not_supported` | 起始圖片的寬或高超過 *Largest start image*、不是 PNG、JPEG 或 WebP（HEIC 照片請先轉檔）、無法讀取，或是以 `file_id` 給的 | 直接傳送一張較小的 PNG、JPEG 或 WebP 圖片（檔案、data: URL 或位址） |
| `too_many_steps`、`prompt_too_long` | 超過 *Most steps* 或 *Longest prompt* | 少一點步數，或縮短提示 |

**429 `too_many_jobs`：** 你的金鑰（或在試用區裡的你）在那個部署上已經有 *Jobs per key* 段影片在等待或製作中。**429 `queue_full`：** 部署已經有 *Jobs at once* 個工作。等待 `Retry-After` 秒，或刪掉不再需要的工作。

**一直是 `queued`：** 一個副本一次做一段影片；其他的在它上面排隊。每段要幾分鐘。加一個副本，或要短一點、小一點的影片。

**回報 `failed`：** `error.code` 說明原因。

| `error.code` | 原因 | 怎麼做 |
|---|---|---|
| `replica_restarted`、`video_lost` | 副本的推論引擎重新啟動，它的工作（放在記憶體裡）也跟著不見了 | 重新要求；看部署的事件了解它為什麼重新啟動 |
| `replica_gone` | 副本被停止、搬移或刪除 | 部署跑起來之後重新要求 |
| `timed_out` | 在部署的 *Longest job* 內沒有做完 | 要短一點或小一點的影片，或調高 *Longest job* |
| `generation_failed` | 推論引擎做影片失敗；它的訊息在 `error.message` | 看訊息；記憶體不足的錯誤：見下方 |

**410 `video_expired`：** 影片超過 *Keep results* 已被刪除。**410 `video_lost`：** 影片做好之後，它的副本重新啟動或被停止了。兩種情況都請重新要求。

**共用的卡 GPU 記憶體不足：** 調低 *Longest video* 或 *Largest side*，或在 **進階** 開啟 *Offload to host memory*（光是文字編碼器就有 11 GB；影片會變慢）。

## 費用顯示有請求沒有價格

**你會看到：** **用量** → **費用** 把一些請求算在 *沒有價格* 底下，並說明上面的費用沒有包含它們。

**原因：** 雲端請求在結束時，依它的供應商模型的價格計價。如果供應商沒有自己回報費用，而模型當時沒有輸入或輸出價格，或者供應商有回答卻沒有回報任何 token（例如用戶端在用量送達前就關閉了串流），這個請求就沒有價格。它的費用是未知，而不是 0。本機副本和你網路內的供應商一律是 0，絕不會沒有價格。

**做法：** 由管理員打開供應商的頁面，設定模型的 **價格**，或使用 **從 OpenRouter 更新價格**。價格從那之後的請求開始適用：已經計算過的請求仍然沒有價格。在預算之下，沒有價格的模型會被拒絕（`402 budget_unpriced`），直到它有價格為止。

## 在沒有 systemd 的容器裡執行 agent

**你會看到：** 行程無法啟動，agent 的紀錄裡提到 `systemd-run` 或 `Failed to connect to bus`。

**原因：** 在 `limits = "auto"` 的情況下，如果 agent 以 root 執行而且找到 systemd，就會使用 systemd scope。在和主機共用 `/run` 的容器裡，它可能找得到 systemd 的檔案，卻無法和 systemd 溝通。

**做法：** 改用 rlimit。在 `/etc/forgeyard/agent.toml` 裡設定：

```toml
[workloads]
limits = "rlimit"
```

或使用 `--limits rlimit`，或 `FORGEYARD_LIMITS=rlimit`（agent 的 Docker 映像檔已經設定好了）。這樣行程會以每個行程為單位套用資源限制，CPU 用量只會被計算，不會被設上限。

## 伺服器無法啟動：這個資料庫上已經有另一台伺服器

`forgeyard serve` 以 2 結束，訊息是 *Another Forgeyard server is running on this database*：使用 PostgreSQL 的伺服器會獨自使用它的資料庫（1.8.0），而另一台伺服器（常是舊的容器或服務）還占著它。停掉那一台，或讓這台伺服器用自己的資料庫。如果這台伺服器是靠企業版的 `high_availability` 授權共用資料庫，訊息會改成 *A Forgeyard server that runs alone is already using this database*：資料庫上的每台伺服器都要有這個授權。詳見[一個資料庫只跑一台伺服器](how-to.md#run-one-server-per-database)，PostgreSQL 前面有連線池時也請看這一節。

## 伺服器拒絕某個設定，或對它發出警告

**伺服器無法啟動**，紀錄裡寫著 `Setting COOKIE_SECURE: …`（或其他名稱）：這個值無法使用。訊息會列出這個設定可以填哪些值。`TLS`、`REGISTRATION`、`GATEWAY_CLOUD_DEFAULT` 和 `GATEWAY_CLOUD_MAX` 也是一樣，`TLS_CERT_FILE` 和 `TLS_KEY_FILE` 只設了其中一個時也是（`HTTPS: Set both TLS_CERT_FILE and TLS_KEY_FILE, or neither`）。

**伺服器有啟動，但出現像 `Settings: GATEWAY_CLOUD_DEFUALT is not a setting` 這樣的紀錄**：伺服器會忽略那個名稱。每一行都會說明原因和該怎麼做：

- *is not a setting… Did you mean …?*：打錯字，或是其他版本的設定。請在 `.env` 或環境變數裡改正名稱。
- *is ignored*：另一個設定讓它沒有作用，例如沒有自己的憑證卻設了 `TLS_CA_FILE`，或管理員已經儲存過 **模型 → 來源** 之後的 `MODEL_URL_HOSTS`（以儲存的值為準：請在網頁介面修改）。
- *ADMIN_PASSWORD is still set*：它只在第一次啟動時讀取。請把它從 `.env` 移除。

管理員也會在 **開始使用 → 設定健康檢查** 看到同樣的內容，並附上修正位置的連結（[檢查設定健康狀態](how-to.md#check-the-setup-health)）。

## 回報問題時要附上的資訊

```bash
forgeyard --version
sudo forgeyard agent config
sudo forgeyard agent inventory --raw --json
sudo forgeyard agent runtimes
journalctl -u forgeyard-agent -n 200 --no-pager
```

分享之前，請先移除任何私人資訊（主機名稱、位址）。
