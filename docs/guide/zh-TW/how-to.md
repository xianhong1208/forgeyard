# 操作指南

[快速入門](quick-start.md)之後會用到的各項工作，每一項都可以單獨進行。這裡的指令假設 agent（代理程式）是用單行安裝裝好的（服務名稱 `forgeyard-agent`，設定在 `/etc/forgeyard/agent.toml`）；Docker 和手動安裝的做法如果不同，會另外註明。

## 加入 AMD 機器

1. 在機器上安裝 ROCm（6.0 或更新版本）和 Docker。確認 ROCm 看得到顯示卡：

   ```bash
   amd-smi list
   ```

2. 用和其他機器一樣的方式加入：**機器** → **加入機器** → **Linux 服務** → **AMD 顯示卡或 APU**，然後在這台機器上執行那段指令。
3. 確認 agent 偵測到的內容：

   ```bash
   sudo forgeyard agent inventory
   ```

   它會每張卡印出一行，附上卡的 `gfx` 目標（例如 `gfx1100`；Strix Halo APU 則是 `gfx1151`，並標示為 *unified-memory*）和 ROCm 版本，接著每個收集器各印一行。以 BIOS 切出 96 GiB 的 Strix Halo 為例：

   ```text
   amd     0  AMD Radeon 8060S  arch=gfx1151  32.6 GiB free of 96.0 GiB  rocm=7.0.2 unified-memory
   ```

agent 讀取 AMD 顯示卡時，能匯入 `amdsmi` 函式庫就用它（先找 agent 自己的 Python，找不到就用 ROCm 附在 `/opt/rocm/share/amd_smi` 的那一份），否則用 `amd-smi` 指令，再不行就用 `rocm-smi`。如果 inventory 顯示 `amdsmi … not importable` 或 `failed to load`，但 `amd-smi` 可以正常使用，那就什麼都不缺：同樣的數值會從指令讀到。

每張卡顯示的內容：

- **名稱：**卡的市售名稱。APU 的名稱常常只是「AMD Radeon Graphics」，這時改用 CPU 型號裡寫的 GPU（「… w/ Radeon 8060S」）。
- **ROCm 版本**（這裡是 `rocm=`，Machines 頁面上寫「ROCm」），放在 NVIDIA 卡顯示驅動程式版本的位置。核心驅動程式的版本保留在卡的詳細資料裡。
- **記憶體：**APU 取 VRAM 切割區（在 BIOS 設定）和 GTT 兩者中較大的那個，和 `amd-smi monitor` 顯示的一樣。GTT 就是這台機器本身的 RAM，所以卡回報的是 GTT 時，Forgeyard 把卡和 RAM 當成同一個記憶體池計算（1.4.5）：GPU 上的模型預留的記憶體不會再承諾給 CPU 上的模型，卡能提供的也不會超過 RAM 剩下的。切割區是 Linux 看不到的記憶體，所以用切割區時兩者分開計算。
- **識別鍵（key）：**卡有序號時用它的 UUID，否則用 PCI 位址（APU 沒有序號，所以每台機器上的 UUID 都一樣）。用 Forgeyard 1.1.0 或更舊版本加入的機器，識別鍵改變後 GPU 允許清單仍會保留。

在 AMD 上，模型可以用 `vllm` recipe 的 ROCm 映像檔執行，也可以用 `llama-cpp`。行程只會在 `ROCR_VISIBLE_DEVICES` 裡拿到自己的卡，而且只有在分配到 GPU 時，才會加入擁有 `/dev/kfd` 和對應 `/dev/dri/renderD*` 的群組。

`llama-cpp` 會依每張卡選兩個映像檔之一：

| 卡 | `llama-cpp` 用 | 原因 |
|---|---|---|
| Instinct（`gfx908`、`gfx90a`、`gfx942`，包含 MI300A），以及它的 ROCm 映像檔有編譯的獨立 Radeon 卡（`gfx1030`、`gfx1100`、`gfx1101`、`gfx1102`、`gfx1200`、`gfx1201`） | **ROCm**（variant `rocm`，7.7 GB 的映像檔） | Instinct 卡沒有 Vulkan |
| 其他所有 AMD GPU：統一記憶體的 APU（Strix Halo `gfx1151`、Strix Point `gfx1150`、Phoenix `gfx1103`…），以及 ROCm 映像檔沒有編譯的獨立卡（`gfx1031`、`gfx1032`…） | **Vulkan**（variant `vulkan`，0.3 GB、使用 Mesa RADV 驅動的映像檔） | 映像檔裡不需要 ROCm；在實際的 Strix Halo 上用的就是這條路 |

Vulkan 容器只會拿到自己那張卡的 render node（`/dev/dri/renderD*`）和擁有它的群組，不會拿到 `/dev/kfd`。它的記憶體和 ROCm 一樣，用同一個記憶體池檢查：APU 取 carve-out 和 GTT 中較大的那個。部署的事件會寫出它用哪個 variant（`… (vulkan; reserves …)`）。

部署本身不能選 variant。要讓某張卡改用另一個，就加一個自訂推論引擎（**模型 → 推論引擎 → 加入自訂推論引擎**，*從內建推論引擎開始* 選 `llama-cpp`）：複本會換一個名字；`variants` 底下只留你要的那個，再儲存。自訂推論引擎那一列的 **⋯** 選單裡有 **編輯** 和 **刪除**（有部署在用時，刪除會被拒絕）。

**從自訂的 `llama-cpp-vulkan` 配方換過來。** 1.3 之前，Vulkan 要用自訂配方；內建的現在取代了它。部署會一直用建立時的配方，所以請用 `llama-cpp` 重新部署這個模型，再刪掉舊的部署；沒有部署在用之後，再刪掉自訂配方。

**連不到 `ghcr.io` 的機器**用檔案拿到映像檔。在連得到的機器上，用 tag 拉取，並確認它就是釘選的那一個（這個 tag 的 `DIGEST` 必須是配方裡的 `sha256:784bb87c…`）：

```bash
sudo docker pull ghcr.io/ggml-org/llama.cpp:server-vulkan-v1.0.0-b12359-b1b770d
sudo docker images --digests ghcr.io/ggml-org/llama.cpp
sudo docker save ghcr.io/ggml-org/llama.cpp:server-vulkan-v1.0.0-b12359-b1b770d | gzip > llama-vulkan.tar.gz
```

把檔案複製過去，在那裡用 `gunzip -c llama-vulkan.tar.gz | sudo docker load` 載入。配方寫的映像檔是 `tag@sha256:digest`，Docker 會用 digest 找它。Docker 用傳統的映像檔儲存方式時（`docker info` 顯示的 storage driver 是 `overlay2` 之類），載入的映像檔保留 tag，但不保留拉取時的 digest（`docker images --digests` 顯示 `<none>`）：`docker run` 找不到它，會試著從 `ghcr.io` 拉取，副本就帶著這個錯誤失敗。用 containerd 映像檔儲存時（`docker info` 裡有 `driver-type: io.containerd.snapshotter.v1`），載入後用 `docker images --digests` 檢查。沒有 digest 的話，就用一個自訂配方，映像檔寫載入的 tag、不加 digest：Docker 會在本機找到它，不會去拉取。

> AMD 的支援已經在實際的 Strix Halo（Radeon 8060S，gfx1151）、ROCm 7.0.2 上檢查過：硬體偵測（透過 `amdsmi` 函式庫、`amd-smi` 和 `rocm-smi`）、加入伺服器、GPU 允許清單，以及用 llama.cpp 的 Vulkan 版本透過 `/v1` 提供模型：先是自訂配方（build b11977），後來是內建的 Vulkan variant（build b12242），映像檔從檔案載入；以及 `vllm` 配方的 ROCm 映像檔（vLLM 0.32，Qwen3-VL-8B 讀對話中的圖片，1.6.6）。`vllm` 配方的 vLLM 0.35.0 ROCm 映像檔也在 AMD MI210 上檢查過（Gemma 4 E2B，對話中的音訊，1.6.9）。還沒在實際硬體上檢查的：llama.cpp 1.0.0 上的內建 Vulkan variant、`llama-cpp` 配方的 ROCm 映像檔，以及其他獨立 AMD 顯示卡（目前只用錄下來的資料驗證過）。如果看到任何看起來不對的地方，請附上 `forgeyard agent inventory --json --raw` 的輸出回報。

## 加入純 CPU 機器

沒有什麼特別的：在那台機器上執行單行安裝就好。Forgeyard 會顯示這台機器的 CPU 和 RAM，並把 CPU 模型放到它上面：

- `llama-cpp` 在 CPU 上執行 GGUF 模型，可以用容器的方式（有 Docker 時），或在沒有 Docker 的 x86_64 機器上，以一支由 agent 下載並用 SHA-256 檢查過的程式執行；
- `faster-whisper` 在 CPU 上執行語音轉文字（需要 Docker）。

部署時，選擇 **執行於** → **僅 CPU**。把 **CPU threads** 設成你想讓它使用的核心數：執行緒數超過空閒的核心數，只會讓 llama.cpp 變慢，不會變快。

## 加入 Windows 機器（WSL2）

> **還沒有在實機上驗證過。** 這些步驟依照 NVIDIA 和 Docker 對 WSL2 上 CUDA 的說明。如果你的機器上有不一樣的地方，請回報。

有 NVIDIA GPU 的 Windows 電腦，是在 WSL2 Linux 發行版裡用 Docker 執行 agent。這裡的每個指令都在那個發行版的 shell 裡執行（在 PowerShell 輸入 `wsl` 開啟），不是在 PowerShell 裡。

1. 在 Windows 上安裝 Windows 版的 NVIDIA 驅動程式。它已經包含 WSL2 的支援：發行版裡不要再裝 Linux 的 NVIDIA 驅動程式。
2. 在 PowerShell 執行 `wsl --install -d Ubuntu`（或用你已經有的發行版），再用 `wsl` 開啟它。在它的 `/etc/wsl.conf` 開啟 systemd，讓 Docker 隨發行版一起啟動，然後在 PowerShell 執行一次 `wsl --shutdown` 讓設定生效：

   ```ini
   [boot]
   systemd=true
   ```

3. 在發行版裡安裝 Docker Engine 和 NVIDIA Container Toolkit，並確認容器看得到 GPU：

   ```bash
   sudo docker run --rm --gpus all ubuntu nvidia-smi
   ```

   使用 WSL2 後端的 Docker Desktop 也可以。不支援 GPU 的 Docker 替代品能啟動 agent，但無法在 GPU 上執行模型。
4. **機器** → **加入機器** → **Windows 機器（WSL2）**，前往 **執行加入指令**，填好表單，在發行版裡執行指令：

   ```bash
   sudo docker run -d --name forgeyard-agent --restart always --network host \
     --gpus all \
     -v /var/run/docker.sock:/var/run/docker.sock \
     -v forgeyard-agent:/var/lib/forgeyard-agent \
     -v /srv/forgeyard-models:/srv/forgeyard-models \
     -e FORGEYARD_SERVER=https://192.168.1.20:7860 \
     -e FORGEYARD_CA_FINGERPRINT=sha256:3f9a… \
     -e FORGEYARD_JOIN_TOKEN=fyj_… \
     -e FORGEYARD_MODEL_CACHE=/srv/forgeyard-models \
     docker.io/tonyhuang1101/forgeyard-agent:1.7.2
   ```

   它就是 NVIDIA 的指令少了 `$(for d in /dev/nvidia…)` 那一行：WSL2 透過 `/dev/dxg` 提供 GPU，沒有 `/dev/nvidia*` 裝置。模型目錄請放在發行版自己的磁碟上（預設的 `/srv/forgeyard-models`）。放在 `/mnt/c` 底下也能用，但每個檔案都要經過 WSL 的檔案共用，慢上好幾倍；輸入這種目錄時，頁面會提醒你。
5. 伺服器必須連得到這台機器的副本連接埠（**進階** → **連接埠範圍**）。WSL 預設的網路模式（NAT）只有這台 Windows 電腦連得到發行版。請在 `%UserProfile%\.wslconfig` 改用鏡像網路模式（Windows 11 22H2 以上），執行 `wsl --shutdown`，並在 Windows 防火牆開放這個連接埠範圍：

   ```ini
   [wsl2]
   networkingMode=mirrored
   ```

機器頁面會從核心版本（`…-microsoft-standard-WSL2`）認出 WSL2 機器，它的 **更新 agent** 區塊會提醒你在發行版的 shell 裡執行指令。

## 用 Docker 執行 agent

每台機器執行一個 `docker run`，取代安裝腳本。每個版本發布時，都會把 agent 映像檔發布到 Docker Hub 的 `docker.io/tonyhuang1101/forgeyard-agent`，支援 linux/amd64 和 linux/arm64（AMD 顯示卡只能用 amd64：ROCm 只支援 x86_64），tag 就是該版本的版本號。指令會拉取和你的伺服器相符的那一版。

**機器** → **加入機器** → **Docker** 會幫你產生這個指令：選好機器的硬體（NVIDIA、AMD 或僅 CPU；Windows 請改選 [Windows 機器（WSL2）](#add-a-windows-machine-wsl2)，不要選 Docker），前往 **執行加入指令**，再填好指令上方的表單。和那個頁面上的每個指令一樣，它要在你加入的機器上用 Linux shell（bash）執行；如果是另一台電腦，先用 SSH 連進去。指令會隨著你輸入即時更新，**複製** 複製的就是畫面上顯示的內容，填過的值也會記在這個瀏覽器裡，下一台機器直接沿用：

- **那台機器上的模型目錄**（預設 `/srv/forgeyard-models`）：放模型的目錄，要選空間夠大的磁碟。它會同時填進 `-v` 冒號的兩邊和 `FORGEYARD_MODEL_CACHE`。必須是絕對路徑，不能有空白、引號或冒號。
- **機器名稱**（選填）：這台機器在 **機器** 上顯示的名稱；留空就用它的主機名稱。可以用英文字母、數字、`.`、`_` 和 `-`，最多 64 個字元。填了會加上 `FORGEYARD_NAME`。
- **伺服器位址（那台機器連過來用的）**（預設是這台伺服器的 `PUBLIC_URL`；`PUBLIC_URL` 空白時，則是你開啟這個頁面時使用的位址）：機器要用另一個位址連到伺服器時，就改這一欄：透過 VPN、轉送的連接埠（`https://127.0.0.1:7860`）或另一個區網位址。如果這個主機名稱不在伺服器的憑證裡，頁面會提醒你：把它加進 `TLS_EXTRA_NAMES` 再重新啟動伺服器，或改用憑證裡有的名稱。
- **進階 → 連接埠範圍**（`FORGEYARD_PORT_RANGE`，預設 `30000-32767`）：服務和模型副本使用的主機連接埠。只有部分連接埠連得到這台機器時才需要設定，例如防火牆開放的 `40000-40099`。伺服器必須連得到這些連接埠。模型副本佔用範圍內的兩個連接埠：一個給 agent 的金鑰守門員，一個給守門員後面的推論引擎。Forgeyard 會計算這些連接埠，所以 3 個連接埠的範圍只放得下一個模型：範圍用完的機器會被略過，沒有其他地方可去的副本會等待（[沒有空的主機連接埠](troubleshooting.md#a-replica-waits-no-free-host-port)）。

欄位的值如果 agent 不接受，頁面會顯示錯誤訊息，而不是產生指令。映像檔的 tag 就是伺服器自己的版本，所以 agent 和伺服器的版本永遠一致。管理員可以用 [`AGENT_IMAGE`](reference.md#machines) 讓指令改用鏡像站、私有 registry 或指定的 digest。和頁面一樣，這裡的指令開頭都有 `sudo`；如果是 root，或你的帳號已經在 `docker` 群組裡，就把它拿掉。

連不到 Docker Hub 的機器，可以用檔案的方式取得映像檔，或自己建置：見[離線機器，或自己建置映像檔](#offline-machines-or-build-it-yourself)。

### NVIDIA

需要 NVIDIA Container Toolkit（`docker run --gpus all` 能正常執行）。表單維持預設值時，頁面產生的指令長這樣（伺服器位址、指紋和加入權杖（join token）會換成你的）：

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

`$(for d in …)` 那一行會再用 `--device` 傳入主機上每個 NVIDIA 裝置節點（`/dev/nvidiactl`、`/dev/nvidia-uvm`、`/dev/nvidia-uvm-tools`、`/dev/nvidia-modeset` 和每個 `/dev/nvidiaN`），主機沒有的會跳過。Docker 可以同時接受它們和 `--gpus all`，而且這很重要：`--gpus` 給的裝置是在 Docker 和 systemd 不知道的情況下設定的，主機下一次執行 `systemctl daemon-reload` 時，容器裡的新行程就會失去它們；用 `--device` 給的則會留著（[機器上的新行程打不開它的 GPU](troubleshooting.md#new-processes-on-a-machine-cannot-open-its-gpus)）。如果還沒有 `/dev/nvidia-uvm`（主機開機後還沒跑過 CUDA 程式），先執行 `sudo nvidia-modprobe -u -c=0`。設定好 CDI（`sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml`）的話，可以改用 `--device nvidia.com/gpu=all` 取代這兩者：CDI 會宣告這些裝置，所以它們也會留著。

接著：

```bash
sudo docker logs -f forgeyard-agent
```

會印出（還有其他幾行）：

```text
INFO forgeyard.agent: Joined https://192.168.1.20:7860 as 'gpu-01'; credential saved to /var/lib/forgeyard-agent/credential.json (mode 0600). Trusting only the CA sha256:3f9a….
INFO forgeyard.agent: Runtime container ok: docker 28.5.2; NVIDIA GPUs via gpus
INFO forgeyard.agent: Connected to https://192.168.1.20:7860 as 'gpu-01' (9 accelerators; heartbeat every 10 s).
```

### AMD

```bash
sudo docker run -d --name forgeyard-agent --restart always --network host \
  --device /dev/kfd --device /dev/dri \
  --group-add "$(getent group video | cut -d: -f3)" \
  --group-add "$(getent group render | cut -d: -f3)" \
  -v /opt/rocm:/opt/rocm:ro \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v forgeyard-agent:/var/lib/forgeyard-agent \
  -v /srv/forgeyard-models:/srv/forgeyard-models \
  -e FORGEYARD_SERVER=https://192.168.1.20:7860 \
  -e FORGEYARD_CA_FINGERPRINT=sha256:3f9a… \
  -e FORGEYARD_JOIN_TOKEN=fyj_… \
  -e FORGEYARD_MODEL_CACHE=/srv/forgeyard-models \
  docker.io/tonyhuang1101/forgeyard-agent:1.7.2
```

主機的 ROCm 以唯讀方式掛載，讓 agent 可以用 `amdsmi`、`amd-smi` 和 `rocm-smi` 讀取顯示卡資訊。群組要用主機上的**編號**指定：Docker 會到映像檔裡查群組*名稱*，而映像檔裡沒有 `render` 群組（`Unable to find group render`）。如果是沒有 `render` 群組的舊系統（`getent group render` 什麼都沒印），就把那個 `--group-add` 拿掉。

加入之前想先確認 agent 看到什麼，可以用同樣的裝置執行它的 `inventory` 指令（映像檔的指令本身就是 `forgeyard agent`，所以只要加上 `inventory`）：

```bash
sudo docker run --rm --device /dev/kfd --device /dev/dri \
  --group-add "$(getent group video | cut -d: -f3)" --group-add "$(getent group render | cut -d: -f3)" \
  -v /opt/rocm:/opt/rocm:ro \
  docker.io/tonyhuang1101/forgeyard-agent:1.7.2 inventory
```

### 純 CPU

```bash
sudo docker run -d --name forgeyard-agent --restart always --network host \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v forgeyard-agent:/var/lib/forgeyard-agent \
  -v /srv/forgeyard-models:/srv/forgeyard-models \
  -e FORGEYARD_SERVER=https://192.168.1.20:7860 \
  -e FORGEYARD_CA_FINGERPRINT=sha256:3f9a… \
  -e FORGEYARD_JOIN_TOKEN=fyj_… \
  -e FORGEYARD_MODEL_CACHE=/srv/forgeyard-models \
  docker.io/tonyhuang1101/forgeyard-agent:1.7.2
```

### 為什麼要用這些選項

- **`--network host`**：模型副本在主機的 `127.0.0.1` 上監聽，前面擋著 agent 的金鑰守門員，守門員則監聽副本對外公開的連接埠。只有 agent 和主機共用網路，這兩者才能運作。這也讓 agent 可以在機器自己的位址上公開連接埠。
- **模型快取在容器內外使用相同路徑**（`-v /srv/forgeyard-models:/srv/forgeyard-models`）：agent 把模型下載到這裡，再請主機的 Docker 啟動推論引擎容器，並以*主機上的路徑*掛載模型。路徑不同的話，什麼都掛載不到。
- **`/var/run/docker.sock`**：模型是在主機的 Docker 上以容器執行，和 agent 並列，而不是在 agent 裡面。這個 socket 等於完全掌控主機的 Docker，所以 agent 的容器要像 agent 本身一樣被信任。
- **`forgeyard-agent` volume** 保存機器的憑據和釘選的 CA。請保留它：在重新啟動、升級或 `docker rm` 之後執行同一個 `docker run`，就會帶回同一台機器，而且不會再使用加入權杖（紀錄裡會寫明）。沒有它的話，機器就得重新加入。
- 使用 **`FORGEYARD_*` 變數**而不是旗標：它們和 [agent.toml](reference.md#agent-settings) 裡的設定相同。你也可以掛載一個檔案：`-v /etc/forgeyard/agent.toml:/etc/forgeyard/agent.toml:ro`。
- agent 在容器裡以 **root** 執行：它需要 Docker socket，並會在執行行程時切換到無特權帳號 `forgeyard-run`。推論引擎絕不會以 root 執行。
- 容器裡沒有 systemd，所以行程用 rlimit 限制資源（映像檔已設定 `FORGEYARD_LIMITS=rlimit`）。行程在 agent 的容器裡執行，會隨容器一起停止；容器裡的模型則會繼續在主機上執行。

### 離線機器，或自己建置映像檔

頁面把這些放在 **進階／離線** 底下。連不到 Docker Hub 的機器（沒有網路，或被 DNS 過濾），可以用檔案取得映像檔。在連得到的機器上拉取並存成檔案：

```bash
sudo docker pull docker.io/tonyhuang1101/forgeyard-agent:1.7.2 && \
  sudo docker save docker.io/tonyhuang1101/forgeyard-agent:1.7.2 | gzip > forgeyard-agent.tar.gz
```

把 `forgeyard-agent.tar.gz` 複製到新機器（`scp` 或 USB 隨身碟），在那裡載入：

```bash
gunzip -c forgeyard-agent.tar.gz | sudo docker load
```

如果兩台機器的架構不同（x86_64 和 arm64），在 `docker pull` 加上 `--platform linux/arm64` 或 `--platform linux/amd64`。之後照原樣執行頁面上的指令即可：Docker 會在本機找到映像檔，不會再去拉取。如果 `AGENT_IMAGE` 指定了 digest，指令最後一行要改用 tag 而不是 digest：載入的映像檔只保留 tag，不保留拉取時用的 digest（頁面上也會提醒）。

或者在那台機器上，用和伺服器同版本的 Forgeyard 原始碼，以相同名稱建置映像檔：

```bash
sudo docker build -f Dockerfile.agent -t docker.io/tonyhuang1101/forgeyard-agent:1.7.2 .
```

沒有指定已發布映像檔的伺服器（見[容器映像檔](reference.md#container-images)）會在指令裡使用本機建置的 `forgeyard-agent:1.7.2`，頁面的第一步就是這個 `docker build`。

### 把已安裝的 agent 搬到 Docker

已經加入的機器，只要容器拿到它的狀態目錄，就能保留原本的身分：

1. 拉取映像檔：`sudo docker pull docker.io/tonyhuang1101/forgeyard-agent:1.7.2`（或像上面那樣用檔案帶過去）。
2. 停止舊的 agent：`sudo systemctl disable --now forgeyard-agent`（安裝版），或停止你自己啟動的行程。它在容器裡的模型會繼續執行。
3. 用舊的狀態目錄和同一個模型快取啟動容器，而且**不要**帶加入用的變數：

   ```bash
   sudo docker run -d --name forgeyard-agent --restart always --network host --gpus all \
     $(for d in /dev/nvidiactl /dev/nvidia-uvm /dev/nvidia-uvm-tools /dev/nvidia-modeset /dev/nvidia[0-9]*; do [ -e "$d" ] && printf -- '--device %s ' "$d"; done) \
     -v /var/run/docker.sock:/var/run/docker.sock \
     -v /var/lib/forgeyard-agent:/var/lib/forgeyard-agent \
     -v /srv/forgeyard-models:/srv/forgeyard-models \
     -e FORGEYARD_MODEL_CACHE=/srv/forgeyard-models \
     docker.io/tonyhuang1101/forgeyard-agent:1.7.2
   ```

4. `sudo docker logs -f forgeyard-agent` 會為每個正在執行的模型顯示 `Adopted replica …`：新的 agent 會接手舊 agent 啟動的容器（容器上帶有 agent 的 id，而這個 id 存在狀態目錄裡）。

舊 agent 在容器外啟動的行程不會被接手：請先從 UI 停止它們。

## 讓沒有網路的機器執行模型

自己沒有網路的機器（在防火牆後面、DNS 被過濾，或只能透過 SSH tunnel 連到），執行模型的方式和其他機器一樣：它只需要連得到伺服器。模型、推論引擎的壓縮檔和推論引擎的映像檔都經由伺服器送過去，或來自已經有它們的另一台機器，agent 也會像直接下載一樣檢查每個檔案。本節從加入機器到部署好模型，依序走過一遍，細節請看各段連結的章節。範例中，`amd-01` 沒有網路，`gpu-01` 有。

請讓它跑和伺服器同版本的 agent。經由伺服器下載需要 1.4；把檔案送給其他機器需要 1.4.1；更新指令、計算空的連接埠和移除推論引擎的映像檔需要 1.4.2。agent 太舊而做不到某件事時，機器的頁面會告訴你。

### 加入機器

1. **agent 只需要連到伺服器。** 它由機器往外連，走 HTTPS 連到伺服器的位址（沒改過的話是 port 7860），之後下載的一切也都走這條連線。照常加入機器：**機器** → **加入機器**。連不到 Docker Hub 的機器，請用檔案把 agent 映像檔帶過去（[離線機器，或自己建置映像檔](#offline-machines-or-build-it-yourself)）。
2. **伺服器要連得到這台機器的連接埠範圍。** 模型副本在 agent 連接埠範圍（`FORGEYARD_PORT_RANGE`，預設 `30000-32767`）內的主機連接埠上監聽，閘道會連到這些連接埠。請在防火牆開放這個範圍，或選一個小範圍並轉送它。
3. **透過 SSH tunnel** 時，一條連線就能承載兩個方向。從伺服器所在的主機執行：`-R` 把伺服器的連接埠帶到機器上，每個 `-L` 把範圍內的一個連接埠帶回來。範圍是 `33000-33002` 時：

   ```bash
   ssh -N -R 7860:127.0.0.1:7860 \
     -L 33000:127.0.0.1:33000 -L 33001:127.0.0.1:33001 -L 33002:127.0.0.1:33002 \
     USER@amd-01
   ```

   接著加入機器時，把 **伺服器位址（那台機器連過來用的）** 設成 `https://127.0.0.1:7860`，**進階 → 連接埠範圍** 設成 `33000-33002`（[表單說明](#run-the-agent-in-docker)）。

排程會計算範圍內空的連接埠。一個模型副本佔用兩個（agent 的金鑰守門員和守門員後面的推論引擎），所以三個連接埠放得下一個模型；範圍用完的機器會被略過，沒有其他地方可去的副本會等待（[沒有空的主機連接埠](troubleshooting.md#a-replica-waits-no-free-host-port)）。

### 選擇它的網路存取方式

在機器頁面（admin）的 **設定** 分頁，設定 **下載時的網路連線**（[細節](#give-an-offline-machine-models-through-the-server)）：

- **一律經由伺服器**：給完全沒有網路的機器，例如 `amd-01`。每個模型檔、推論引擎的壓縮檔和有釘選的推論引擎映像檔都經由伺服器取得。agent 不會先試來源，所以不用先等一次失敗，這台機器也完全不會收到 Hugging Face 權杖。
- **自動**（預設）：給平常連得到網路的機器。它先直接下載；一旦這台機器連不到來源（名稱解析失敗、連線被拒、被重設或逾時、網路無法連線），這次下載剩下的部分，以及之後一小時內從那個主機或 registry 的下載，都改經由伺服器。HTTP 錯誤（檔案不存在、權杖被拒）或 checksum 不符不會切換：伺服器也會得到同樣的結果。
- **只直接下載**：永遠不經由伺服器。這種機器連不到來源時，一小時內排程會把它排在最後（[機器連不到 Hugging Face](troubleshooting.md#a-machine-cannot-reach-hugging-face)）。

經由伺服器的每個位元組都會經過伺服器的網路兩次，所以連得到網路的機器請維持 **自動** 或 **只直接下載**。

### 把模型送到機器上

照常部署，或用 **下載到…** 預先把模型放進機器的模型快取，預設也會一起抓推論引擎（[部署之前先下載模型](#download-a-model-before-deploying-it)）。不論哪一種，每個檔案都經由伺服器，來自以下兩個地方之一：

- **另一台機器的快取**：agent 是 1.4.1 以後的機器（`gpu-01`）快取裡有這個模型時，它把檔案送給伺服器，伺服器再轉過去。那台機器同樣只往外連，不開任何 port。只有在沒有機器能送這個檔案時，才會用到網際網路（[從另一台機器](#give-an-offline-machine-models-through-the-server)）。
- **網際網路**：伺服器從 Hugging Face 或模型的 URL 下載檔案，再轉過去。受限模型需要伺服器的 Hugging Face 權杖（**模型 → 來源**）或部署自己的權杖。

是哪一種，可以在這些地方看到：

- 進度，在部署的頁面、目錄裡模型的下方、模型的頁面和機器的頁面上：從網際網路是 *經由伺服器下載模型：…/…*，從那台機器的快取是 *經由伺服器從 gpu-01 下載模型：…/…*；完成時，模型和機器的頁面上會顯示 *…下載完成，經由伺服器* 或 *…下載完成，經由伺服器，來自 gpu-01*；
- **下載到…**，開始之前在機器那一行顯示 *經由伺服器* 或 *經由伺服器，來自 gpu-01*；
- 下載的 API：`via` 是 `direct`、`server` 或 `machine`，送出的機器在 `source` 裡（[參考資料](reference.md#download-a-model-ahead-through-the-api)）；
- 伺服器的 log，每個檔案一行：*Relayed … to amd-01: …*，或 *… from gpu-01 to amd-01: …*。

推論引擎的壓縮檔（例如 CPU 機器上 llama.cpp 的 process 變體）一律經由伺服器從網際網路取得：agent 解開壓縮檔後就會刪掉它，所以沒有機器有壓縮檔可以送。

### 把推論引擎的映像檔送到機器上

- **有釘選的映像檔會自動經由伺服器送過去。** 每個內建 recipe 都用 digest 釘選它的映像檔，Forgeyard 自己的 vision 映像檔也是（1.4.1 起）。伺服器從 registry 讀取適合那台機器平台的映像檔，把各層轉過去；agent 逐一檢查、載入映像檔，只有在符合記錄的 id 時才執行。進度會顯示 *經由伺服器拉取映像檔：…/…，…/… 層*（[細節](#give-an-offline-machine-models-through-the-server)）。所以 vision 模型（[部署物件偵測模型](#deploy-an-object-detection-model)）在這種機器上的部署方式和在其他地方一樣。
- **只用 tag 指定的映像檔**（自訂 recipe 的，或你自己建置的）沒有記錄的 digest 可以比對，所以不能經由伺服器。請從機器的頁面 → **推論引擎的映像檔** 放上去：
  - **上傳映像檔**：從你的電腦上傳 `docker save` 存成的檔案（[把推論引擎的映像檔上傳到機器](#upload-an-engine-image-to-a-machine)）；
  - **從其他機器複製**：複製 `gpu-01` 的容器引擎裡已經有的映像檔，不需要檔案（[從另一台機器複製推論引擎的映像檔](#copy-an-engine-image-from-another-machine)）。
- recipe 換成較新的映像檔後，在同一頁**移除舊的映像檔**：那台機器上沒有部署在用的映像檔才能 **移除**（[推論引擎的映像檔](#engine-images)）。
- 1.4 之前的 agent 都做不到這些：請用檔案把映像檔帶過去，再用 `docker load` 載入（[離線機器](#offline-machines)）。

### 更新它的 agent

伺服器升級後，機器的頁面會在 **更新 agent** 顯示完整的指令（[更新 agent](#update-an-agent)）。設成 **一律經由伺服器** 的機器，指令會改為搬運 agent 映像檔，而不是拉取。在連得到 Docker Hub 的機器上執行第一步（把 `USER` 換掉；如果你用別的名稱連到那台機器，主機名稱也要換）：

```bash
sudo docker pull docker.io/tonyhuang1101/forgeyard-agent:1.7.2 && \
sudo docker save docker.io/tonyhuang1101/forgeyard-agent:1.7.2 | gzip | ssh USER@amd-01 'gunzip -c | sudo docker load'
```

再到 `amd-01` 上執行第二步：`docker rm -f`，然後用載入的映像檔執行同樣的 `docker run`。沒有 `ssh` 連得到那台機器？把映像檔存成檔案帶過去（[離線機器，或自己建置映像檔](#offline-machines-or-build-it-yourself)）。1.4.2 之前的 agent 不會回報它的執行方式：請先用這種方式手動更新一次，之後它的頁面就會顯示指令。

### 出問題時

- 經由伺服器的下載或映像檔失敗：每種訊息和處理方式，請看[機器連不到 Hugging Face](troubleshooting.md#a-machine-cannot-reach-hugging-face)裡的「經由伺服器仍然失敗」。
- *Cannot be placed: amd-01: no free port: 3 of 3 in use (host ports 33000-33002)*：連接埠範圍用完了（[沒有空的主機連接埠](troubleshooting.md#a-replica-waits-no-free-host-port)）。
- 伺服器的 log 裡有 *Relay of … to amd-01 cut short: the source broke off (…)*：來源（網際網路上的主機、registry，或 `machine gpu-01`）在檔案傳到一半時中斷。agent 會自己要求剩下的部分，下載會從磁碟上已有的部分繼續；只有同一個來源一再發生時才需要深入查看（那段網路，或那台機器的 agent log）。
- 副本說它的映像檔不在這台機器上：[replica 失敗：映像檔不在這台機器上](troubleshooting.md#a-replica-fails-the-image-is-not-on-this-machine)。
- 機器顯示離線：檢查它和伺服器之間的 tunnel 或防火牆（[agent 顯示離線](troubleshooting.md#an-agent-shows-offline)）。

## 伺服器和 GPU 在不同網路

連線是由 agent 主動連到伺服器的，所以在 NAT 或防火牆後面的機器也能加入、回報狀態、接收指令。閘道的方向則相反：每個模型副本都在 agent 連接埠範圍（預設 `30000-32767`）裡的一個主機連接埠上等待連線，每個請求都由伺服器連到那個連接埠。伺服器連不到時（例如伺服器放在雲端，GPU 在辦公室的路由器後面），副本仍然顯示健康，但送給它的請求會在連線逾時後回 `502 upstream_unreachable`（從 1.6.10 起，設定健康檢查也會指出來：`replica-unreachable`）。伺服器前面的公開入口（Cloudflare Tunnel、ngrok、反向代理）只負責**連到**伺服器的連線，也就是使用者和 agent 的連線，不會幫伺服器連到機器。

從 1.7.0 起，agent 會自己帶這些連線，不用另外設定：請看[經由 agent 的通道](#through-the-agents-tunnel)。agent 版本較舊，或你希望閘道直接連線時，還有三種方式讓伺服器連得到機器：

- **VPN 疊加網路**（WireGuard、Tailscale 之類）把伺服器和機器連起來。機器那邊不用開放任何對內的連接埠：VPN 和 agent 一樣是往外連。步驟如下。
- **開放或轉送連接埠範圍**到那台機器，只允許伺服器的位址。機器那邊需要有公開位址。
- 從伺服器的主機開 **SSH tunnel**，轉送一個小範圍裡的每個連接埠：請看[加入](#join-it)。

### 經由 agent 的通道

從 1.7.0 起，伺服器不接受副本的位址（agent 看起來是從代理的位址連進來，`replica-address-refused`），或連不到它的連接埠（`replica-unreachable`）時，閘道會改用機器的 agent 主動連到伺服器的連線，把請求送給那個副本，方向和 agent 自己的連線一樣。伺服器和 agent 都要是 1.7.0 以上；其他都不用設定，機器那邊也不用開放任何連接埠。

- 機器頁面的 **Agent** 區塊有 **閘道連到副本的方式**：**自動**（預設：直接連線，直接連不通時改走 agent）、**一律經由 agent 的通道**（給伺服器永遠連不進去的機器用：閘道就不會先試直接連線），或 **只直接連線**。
- 這樣連到的副本，在部署頁面上會顯示 **經由 agent**，不顯示位址。設定健康檢查會顯示 `replica-via-tunnel`（資訊），取代那兩個錯誤。
- 每個請求仍然帶著副本的內部金鑰，由機器上的 key guard 檢查：通道只到得了 agent 執行的副本，到不了機器上其他的位址或連接埠。
- 通道走的是 agent 到伺服器的連線，所以請求和 agent 的流量走同一條路：伺服器前面有代理的話，也會經過它。伺服器和機器距離很遠時，VPN 或開放連接埠會比較快。

### 透過 VPN 疊加網路

伺服器和每台機器在疊加網路上各有一個位址。下面的例子用 WireGuard，網段 `198.51.100.0/24`，伺服器是 `198.51.100.1`，機器是 `198.51.100.2`。Tailscale 會給每台裝置一個 `100.x.y.z` 的位址（用 `tailscale ip -4` 查看），步驟相同。

1. **把伺服器的 VPN 位址加進憑證。** Forgeyard 自己產生的憑證只包含 `PUBLIC_URL` 的主機和伺服器在預設路由上的位址，不包含 VPN 介面的位址。把位址加進伺服器的 `.env`，再重新啟動伺服器：

   ```bash
   TLS_EXTRA_NAMES=198.51.100.1
   ```

   如果用的是自己的憑證，憑證裡必須有這個位址。
2. **讓 agent 連伺服器的 VPN 位址。** 在 **機器** → **加入機器**，把 **伺服器位址（那台機器連過來用的）** 設成 `https://198.51.100.1:7860`。agent 會把副本發布在這條連線自己這一端的位址，也就是它的 VPN 位址，伺服器就連那個位址，其他都不用設定。
3. **確認。** 在這台機器上部署一個模型並送出請求。部署頁面上，副本的位址會是機器的 VPN 位址。

機器上的 WireGuard 設定（`/etc/wireguard/wg0.conf`）大致如下：

```ini
[Interface]
Address = 198.51.100.2/24
PrivateKey = <this machine's private key>

[Peer]
PublicKey = <the server's public key>
Endpoint = <the server's public address>:51820
AllowedIPs = 198.51.100.0/24
PersistentKeepalive = 25
```

`PersistentKeepalive` 讓路由器的 NAT 對應一直保留，伺服器隨時都能透過通道連到機器。伺服器的 `wg0.conf` 設定 `ListenPort = 51820`，每台機器各一段 `[Peer]`，`AllowedIPs = <機器的 VPN 位址>/32`；並對它開放 UDP 51820。

**如果 agent 要繼續連伺服器的公開位址**，只讓副本的流量走 VPN，就不做步驟 1 和 2，改設定這兩項：

- 機器上設 `FORGEYARD_BIND_ADDRESS=198.51.100.2`（`--bind-address`；Docker 裡的 agent 就在它的 `docker run` 加上 `-e FORGEYARD_BIND_ADDRESS=198.51.100.2`），讓副本在 VPN 位址上等待連線；
- 伺服器的 `.env` 設 `REPLICA_NETWORKS=198.51.100.0/24`，再重新啟動。少了這項，伺服器不會連一個和機器連線來源不同的位址（[伺服器拒絕了機器回報的位址](troubleshooting.md#the-server-refuses-the-address-a-machine-reported)）。

## 離線機器

從加入這種機器到部署好模型的完整流程，請看[讓沒有網路的機器執行模型](#run-a-machine-without-internet-access)。

連不到映像檔 registry 的機器（沒有網路，或 DNS 過濾擋掉 `ghcr.io` 或 Docker Hub），也能用內建 recipe，
推論引擎的映像檔用檔案帶過去就好。recipe 和部署都不用改。

1.4 起，用 1.4 的 agent 有兩個更簡單的做法：內建 recipe 的映像檔（全部都有釘選）會自動**經由伺服器**一層一層送過去（[經由伺服器把模型送到離線機器](#give-an-offline-machine-models-through-the-server)），任何映像檔也都可以從機器的頁面**上傳**（[把推論引擎的映像檔上傳到機器](#upload-an-engine-image-to-a-machine)）。以下步驟仍然可用，適合較舊的 agent 或不經過伺服器的情況。

1. **找出映像檔。** 在 **模型 → 推論引擎** 打開推論引擎的頁面，再打開 **無法連到映像檔 registry 的機器：載入映像檔**：它列出每個容器 variant 的映像檔，以及填好的下列指令。機器會用第一個 `when` 符合它顯示卡的
   variant（[內建 recipe](reference.md#built-in-recipes)）：例如 llama.cpp 在 AMD APU（gfx1151、gfx1150……）
   上用 `vulkan`。部署頁面上的 replica 也會顯示它執行的映像檔。
2. **在連得到 registry 的機器上**，用 digest 拉映像檔、加上它的 tag，再存成檔案。以 llama.cpp 的 Vulkan variant
   為例（頁面上的指令已填好它的 digest）：

   ```bash
   sudo docker pull ghcr.io/ggml-org/llama.cpp@sha256:<digest> && \
     sudo docker tag ghcr.io/ggml-org/llama.cpp@sha256:<digest> ghcr.io/ggml-org/llama.cpp:server-vulkan-v1.0.0-b12359-b1b770d && \
     sudo docker save ghcr.io/ggml-org/llama.cpp:server-vulkan-v1.0.0-b12359-b1b770d | gzip > llama.cpp-server-vulkan-v1.0.0-b12359-b1b770d.tar.gz
   ```

   用 digest 拉，檔案裡就正好是 recipe 釘住的映像檔；`docker load` 會保留 tag，agent 就是靠 tag 找到它。
   兩台機器架構不同（x86_64 和 arm64）時，在 `docker pull` 加上 `--platform linux/amd64` 或
   `--platform linux/arm64`。
3. **把檔案複製到**離線機器（`scp`、USB 隨身碟），在那裡載入（Podman 用 `podman load`）：

   ```bash
   gunzip -c llama.cpp-server-vulkan-v1.0.0-b12359-b1b770d.tar.gz | sudo docker load
   ```

4. 照平常一樣**部署**。

**Forgeyard 怎麼檢查載入的映像檔。** recipe 用 `tag@sha256:…` 釘住映像檔，而 Docker 只用 digest 找這種參照。
載入的副本常常沒有這個 digest：Docker 傳統的映像檔儲存會保留 tag、丟掉 registry 的 digest，containerd
儲存則可能給副本一個它自己的 id。所以 digest 不在、但 tag 在時，agent 會拿那個映像檔和釘住時記錄下來的 id
（`forgeyard/recipes/images.lock.json`）比對：registry 的 digest（index，以及每個平台的 manifest 和
config），或者當 id 是儲存自己產生的時候，比對它的內容（各層、平台、entrypoint、command、環境變數、使用者、
工作目錄和停止訊號）。相符就用它在本機的映像檔 id 執行，不會去拉。tag 底下若是別的映像檔，一律不執行：agent
改向 registry 要釘住的那個。所以內建 recipe 原封不動就能離線用，不需要另寫只用 tag 指定映像檔的自訂 recipe。

內建 recipe 的每個映像檔都有記錄 id；自訂 recipe 只要寫的是完全相同的映像檔參照，也一樣。其他用 digest
釘住的映像檔無法檢查：在離線機器上，請在你的自訂 recipe 裡只用 tag 指定它。這項檢查需要 1.3 或更新的
agent；舊版 agent 會試著去拉。

## 部署物件偵測模型

物件偵測、影像分割和深度估計是各自的模型種類（1.4）：像其他模型一樣加入目錄（**模型**），再從 **服務中** 部署。它們在 Forgeyard 自己的視覺伺服器上執行（配方 `vision`）：NVIDIA GPU 上用 CUDA 版（以記憶體共用一張卡），任何機器（包括 AMD 機器）都能用 CPU 版。模型來自機器的模型快取，所以只下載一次，快取裡有了之後離線機器也能用。

1. **模型 → 加入模型 → 推薦**：*物件偵測、影像分割與深度* 列出 RT-DETRv2 R18（偵測 COCO 的 80 個類別）、SAM 2.1 Hiera tiny（分割）和 Depth Anything V2 Small（深度），都是 Apache-2.0。也可以用 **物件偵測**、**影像分割** 或 **深度估計** 任務搜尋 Hugging Face：任何 transformers 偵測模型（RT-DETR、D-FINE、不用 timm backbone 的 DETR…）、SAM 2 或 2.1，或深度模型（Depth Anything、DPT…），授權要寬鬆（Apache-2.0、MIT、BSD）。其他授權或沒有授權的不能加入。1.4.4 起清單裡還有三個**找你說的東西**的偵測模型（Grounding DINO tiny、MM-Grounding-DINO tiny、OWLv2 base）：沒有固定類別，每個請求說要找什麼（見下文）。它們需要 1.4.4 起的視覺映像檔。
2. **部署**：建議是 CPU（約 1.3 GiB 記憶體，四個執行緒上每張圖片零點幾秒到一秒半）或 NVIDIA GPU（檔案大小再加約 1.5 GiB，共用一張卡）。
3. 部署會出現在 **服務中 → 視覺**，標出它的路徑。部署頁的 **試試看** 會送一張測試圖片；**試用區**（選單 *視覺* 底下的模型）可以用你自己的照片。

用 API 金鑰呼叫 `/v1/vision/detect`（或 `/segment`、`/depth`），`model` 填模型名稱，照片放在檔案欄位 `image`。找你說的東西的偵測模型另外接受 `labels`，也就是要找的名稱（以逗號分隔的欄位，或 JSON 清單），沒給時會拒絕（400 `labels_required`）：

```bash
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/vision/detect \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" \
  -F model=grounding-dino-tiny -F image=@cats.jpg -F 'labels=cat, remote control' -F threshold=0.3
```

其他種類：

```bash
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/vision/detect \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" \
  -F model=rtdetr-v2-r18 -F image=@street.jpg -F threshold=0.5
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/vision/segment \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" \
  -F model=sam2.1-hiera-tiny -F image=@street.jpg -F 'box=[40, 40, 320, 240]'
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/vision/depth \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" \
  -F model=depth-anything-v2-small -F image=@street.jpg
```

用 Python（視覺是 Forgeyard 自己的 API：OpenAI SDK 沒有，任何 HTTP 用戶端都可以）：

```python
import base64
import os
import ssl

import httpx

ca = ssl.create_default_context(cafile="forgeyard-ca.pem")
key = os.environ["FORGEYARD_API_KEY"]
with httpx.Client(base_url="https://192.168.1.20:7860/v1", verify=ca, timeout=120,
                  headers={"Authorization": f"Bearer {key}"}) as fy:
    with open("street.jpg", "rb") as f:
        r = fy.post("/vision/detect", data={"model": "rtdetr-v2-r18", "threshold": "0.5"}, files={"image": f})
    for d in r.json()["detections"]:
        print(d["label"], round(d["score"], 2), d["box"])  # box: [x0, y0, x1, y1] in pixels

    with open("street.jpg", "rb") as f:
        r = fy.post("/vision/depth", data={"model": "depth-anything-v2-small"}, files={"image": f})
    with open("depth.png", "wb") as out:
        out.write(base64.b64decode(r.json()["depth_png"]))  # 16-bit grey, nearer is brighter
```

回應：`detections`（標籤、分數、方框）、`masks`（每個有分數、面積、方框和一張 1 位元 PNG，最好的在前）或 `depth_png`（附 `min` 和 `max`）；都附圖片的 `width` 和 `height`。它們接受的所有選項見[參考資料](reference.md#vision)。用量每個請求計一張圖片和它的千像素數；金鑰的模型清單和每分鐘請求數照常適用。

連不到 Docker Hub 的機器，會和其他固定的推論引擎映像檔一樣經由伺服器取得視覺映像檔（[離線機器](#offline-machines)）；也可以在那台機器上載入（**模型 → 推論引擎** → `vision` → *無法連到映像檔 registry 的機器：載入映像檔* 會給出指令）。

## 圖片分類

圖片分類（1.4.4）是一種獨立的模型，*圖片分類*（任務 `image-classify`），由同一個視覺伺服器在 `/v1/vision/classify` 回應；它不是文字分類（`/v1/classify`）。模型有兩類：

- **固定類別：** ViT、ConvNeXt V2、DINOv2 分類器…（`…ForImageClassification` 模型）有自己的類別清單，常見的是 ImageNet 的 1,000 類，回應其中最符合的幾個。
- **零樣本：** CLIP 和 SigLIP 2 把圖片分到每個請求送來的標籤（`labels`）之中，每個標籤讀成「This is a photo of …」（`template` 可以改）。SigLIP 每個標籤各自評分（`multi_label: true`：可能好幾個都符合，也可能都不符合）；CLIP 的分數加起來是 1。

1. **模型 → 加入模型 → 推薦 → 圖片分類** 列出 SigLIP 2 base 和 LAION 的 CLIP ViT-B/32（零樣本）、ViT base、ConvNeXt V2 tiny 和 DINOv2 small（ImageNet 類別），都是 Apache-2.0 或 MIT。也可以用 **圖片分類** 任務搜尋 Hugging Face。
2. 像其他視覺模型一樣**部署**：CPU 就夠了（四個執行緒每張圖片 0.1 到 0.4 秒）。需要 1.4.4 起的視覺映像檔。
3. 呼叫它：

```bash
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/vision/classify \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" \
  -F model=vit-base-patch16-224 -F image=@cats.jpg -F top_k=3
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/vision/classify \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" \
  -F model=siglip2-base -F image=@cats.jpg -F 'labels=cats on a sofa, a dog, an invoice'
```

回應：`labels`，最好的在前，每個是 `{"label", "score"}`，以及 `multi_label`。零樣本分類器沒給 `labels` 時回 400 `labels_required`；固定類別的分類器收到 `labels` 回 400 `labels_not_supported`。

## 在試用區試用視覺

試用區的視覺面板以你自己的身分、不需要 API 金鑰，把一張圖片送給視覺模型（[像其他模型一樣部署的](#deploy-an-object-detection-model)）。任何已登入的人都可以使用；請求在 **用量** 裡以 *主控台試用區*（`console`）記在那個模型底下。1.4 起沒有 Vision 分頁：視覺模型在試用區唯一的模型選單裡，1.3 的網址（`/playground?tab=vision`）會開出第一個視覺模型。從 1.3 範本做的應用程式已經不存在（[1.5.3 移除](reference.md#apps-removed)）：由視覺模型取代。

1. 打開 **模型** 選單，在 **視覺** 底下選一個模型：每一個都標出任務。只會列出已就緒的模型；完全沒有時，試用區會這樣說明，管理員和操作員會看到前往目錄的連結。
2. 把 PNG、JPEG 或 WebP 圖片拖到框裡，或按 **選擇圖片**（最多 20 MiB）。
3. 接著依任務而定：
   - **物件偵測：** 按 **偵測物件**，模型找到的每樣東西都會畫出框、標籤和分數；**分數至少** 會隱藏分數較低的，不必重新送出。找你說的東西的偵測模型（1.4.4）會先問 **要找的東西**：輸入名稱、以逗號分隔（*cat, remote control*），再按 **尋找**；滑桿從 0.3 開始，因為這類模型的分數較低。
   - **影像分割：** 在東西上點一下，或拖出一個框把它圈起來。最好的遮罩會疊在圖片上；上方的按鈕可以切換模型給的其他遮罩。再點一下或再拖一次就換一個。
   - **深度估計：** 按 **估計深度**，深度圖會顯示在照片旁邊，越近越亮或越暖，可選 **彩色** 或 **灰階**。深度是相對的，不是公尺。
   - **圖片分類（1.4.4）：** 按 **分類**，列出最符合的類別，每個分數有一條長條。零樣本分類器會先要你輸入 **標籤**，以逗號分隔（*a cat, a dog, a screenshot*）。

結果下方會顯示是哪個副本回答、圖片大小，以及模型和整個請求花的時間。模型停止了，或讀不了這張圖片時，會用白話說明。主控台把它送到 `/api/playground/vision/<task>`，對已登入的人來說和 `/v1/vision/<task>` 一樣（[參考資料](reference.md#vision)）。

## 把圖片送給模型

1. **加入能讀圖片的模型。** 在 **模型 → 加入模型 → 推薦** 的 **視覺（對話中讀圖片）** 群組裡，有給 vLLM 用的 Qwen3-VL 2B、4B 和 8B，以及給 llama.cpp（CPU 或 AMD APU）用、附 projector 檔的 Qwen3-VL GGUF。只要目錄項目標示 *圖片* 的模型都可以：目錄會從模型的 `config.json` 讀出來。GGUF 儲存庫還要選它的 **投影器** 檔（有 F16 就預設選它；選 *無：僅文字* 就只能處理文字）。
2. 照平常的方式**部署**。*Images per request*（4）、*Videos per request*（0，關閉）和 *Largest request*（64 MiB）都在 **進階** 底下，預設值就能用。估算會把視覺編碼器（vLLM）或 projector（llama.cpp）列成獨立的一項。
3. **呼叫它**，圖片用 `data:` URI 或 `https://` 網址：

   ```python
   import base64

   with open("photo.jpg", "rb") as f:
       photo = "data:image/jpeg;base64," + base64.b64encode(f.read()).decode()
   client.chat.completions.create(model="qwen3-vl-8b", messages=[{"role": "user", "content": [
       {"type": "text", "text": "What is in this picture?"},
       {"type": "image_url", "image_url": {"url": photo}},
   ]}])
   ```

   `https://` 網址由閘道下載（只連公開位址，每張圖片最多 `MEDIA_FETCH_MAX_MB`），再以資料形式轉送。區網內的圖片伺服器需要在伺服器上設定 `MEDIA_ALLOW_PRIVATE_HOSTS=true`。
4. **在試用區試用：** 訊息框旁的圖片按鈕可以附上圖片。

**影片：** 在 **進階** 把 *Videos per request* 設成 1 以上，再送 `video_url` 區塊。在 vLLM 上，這會讓推論引擎啟動時為一段長影片預留記憶體，KV cache 能用的就變少：啟動不了的話就調低上下文長度。在 llama.cpp 上，請把部署的上下文長度設成 8,192 以上：Qwen3-VL 用它自己的每秒 2 格讀影片（*Video frames per second* 只對其他模型有效），一段 6 秒的影片用了 5,345 個 token。

**自訂的 llama.cpp 配方**（例如另一個 build）只要傳入 projector 並宣告它接受什麼，就能讀圖片：

```yaml
optional_args:
  - if_model: mmproj
    args: [--mmproj, "{mmproj_file}"]
media: {inputs: [image, audio, video], files: false}
```

## 使用工具呼叫與推理

代理工具（Open WebUI、Continue、Cline、n8n、LangChain…）送出的聊天請求會帶 `tools`；它們的設定請見[連接工具](connect-a-tool.md)。從 1.6.7 起，推薦清單裡的聊天模型在兩種引擎上都能回應：

- **vLLM** 啟動 Qwen3、Qwen3-VL、gpt-oss、Gemma 4 和 Llama 3.x 時，會依系列加上工具呼叫解析器；會思考的 Qwen3 和 Gemma 4 模型另外加上推理解析器（[對照表](reference.md#built-in-recipes)）。從 Hugging Face 加入的模型，只要 `config.json` 寫的是這些系列，也會拿到一樣的旗標；會不會思考則從 chat template 判斷（Qwen3-Coder 和 Qwen3-*-Instruct-2507 不會）。
- **llama.cpp** 用模型自己的聊天範本處理工具和思考，不用設定。

```python
tools = [{"type": "function", "function": {
    "name": "get_weather", "description": "The current weather in a city.",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]
out = client.chat.completions.create(model="qwen3-4b", tools=tools, messages=[
    {"role": "user", "content": "What is the weather in Paris right now?"}])
call = out.choices[0].message.tool_calls[0]
print(call.function.name, call.function.arguments)    # get_weather {"city": "Paris"}
```

串流時，呼叫會分成好幾段 `delta.tool_calls`：第一段是函式名稱，後面幾段是它的參數。Llama 3.x 在 vLLM 0.35 上（`llama3_json`）會把參數一次整段送出。

**思考內容**（Qwen3；Gemma 4 要用 `reasoning_effort` 或 `chat_template_kwargs: {"enable_thinking": true}` 要求）和答案分開：vLLM 放在 `reasoning`，llama.cpp 放在 `reasoning_content`，`content` 只有答案。不要 Qwen3 思考的話，送 `chat_template_kwargs: {"enable_thinking": false}`。試用區兩個欄位都會顯示。

**不能呼叫工具的模型。** vLLM 沒有 Gemma 3 的解析器（表上沒有的其他模型也一樣）。帶 `tools` 的請求送給這種模型時，閘道會回 400 `tools_not_supported` 並寫出模型名稱；如果路由還有能呼叫工具的目標，請求會改送過去。沒帶 `tools` 的請求照常處理。

**換別的解析器。** 把旗標寫在部署的「額外的推論引擎參數」（例如 Qwen3-Coder 用 `--tool-call-parser` 和 `qwen3_coder`）：寫在那裡的旗標會取代 Forgeyard 原本要加的同一個旗標，其他照加。重新啟動後生效。推薦清單裡的 Qwen3-Coder 項目已經在引擎參數裡帶了這個解析器；要選哪一個，請見[連接工具](connect-a-tool.md#before-you-start)。

**升級到 1.6.7 之後，** 這些系列的 vLLM 部署要到下次啟動才會有這些旗標。在那之前，帶 `tools` 的請求仍然會得到 400，Qwen3 的思考內容也仍然以 `<think>` 標記夾在 `content` 裡。重新啟動後思考內容改放在 `reasoning`：原本從 `content` 讀思考內容的程式要改讀 `reasoning`。前提是模型在 1.6.7 才加入目錄：升級前就在目錄裡的模型不會加推理解析器（回答和 1.6.6 一樣），要把它從目錄移除再重新加入才會有。

## 使用 Anthropic Messages API

從 1.6.7 起，閘道也為聊天模型提供 Anthropic 的 Messages API：`POST /v1/messages` 和 `POST /v1/messages/count_tokens`。vLLM 和 llama.cpp 自己就能回答，Anthropic 也可以：閘道用和聊天請求一樣的規則，把請求送到部署的副本，或送到 Anthropic 供應商自己的 Messages API（金鑰的限制和雲端政策、路由的層級、喚醒休眠的模型、預算）。使用 Anthropic Python SDK（`pip install anthropic`）時，伺服器位址不要加 `/v1`（SDK 會自己加上 `/v1/messages`），金鑰用 Forgeyard 的 API 金鑰，SDK 會以 `x-api-key` 送出：

```python
import ssl

import anthropic

ca = ssl.create_default_context(cafile="forgeyard-ca.pem")
client = anthropic.Anthropic(base_url="https://192.168.1.20:7860", api_key="fyk_…",
                             http_client=anthropic.DefaultHttpxClient(verify=ca))

msg = client.messages.create(model="qwen3-4b", max_tokens=512, system="Answer in one sentence.",
                             messages=[{"role": "user", "content": "Why is the sky blue?"}])
print(msg.content[-1].text, msg.usage.input_tokens, msg.usage.output_tokens)

with client.messages.stream(model="qwen3-4b", max_tokens=512,
                            messages=[{"role": "user", "content": "Count to five."}]) as stream:
    for text in stream.text_stream:
        print(text, end="", flush=True)

print(client.messages.count_tokens(model="qwen3-4b", messages=[{"role": "user", "content": "Hi"}]).input_tokens)
```

Qwen3 的思考內容會放在 `text` 區塊前面的 `thinking` 區塊，所以答案是最後一個區塊。工具的用法和 `/v1/chat/completions` 一樣（見[使用工具呼叫與推理](#use-tool-calling-and-reasoning)）：傳入 `tools=[{"name": …, "input_schema": {…}}]`，再讀 `tool_use` 區塊。圖片用 `image` 區塊送，來源可以是 `base64` 或 `url`；網址由閘道自己下載。

`usage.input_tokens` 是 Anthropic 定義的「沒有從提示快取讀出的」提示 token 數。引擎重用之前看過的提示時（llama.cpp 和 vLLM 都會），這個數字可能小到 1：其餘的在 `usage.cache_read_input_tokens`（vLLM 剛寫入快取的則在 `cache_creation_input_tokens`）。完整的提示是三者相加，**用量** 和請求紀錄算的提示 token 就是這個總和。

和 Anthropic 官方 API 不同的地方：

- **供應商只有 Anthropic：** 路由裡的 Anthropic 供應商會在 Anthropic 自己的 `/v1/messages` 收到請求，帶著你的 `anthropic-version` 和 `anthropic-beta`，提示快取和 thinking 都保留；雲端設定為 **本機優先，忙時改送雲端** 的金鑰和聊天一樣，只在本機層級之後才會送到它。其他供應商一律略過：只有它們提供的模型回 400 `endpoint_local_only`，這些模型請改用 `/v1/chat/completions`。帶圖片的請求只送本機部署。
- **錯誤** 採用 Anthropic 的格式，`error.type` 旁邊另有 Forgeyard 自己的 `error.code`（例如 `model_not_found`、`tools_not_supported`）。
- **不提供：** Message Batches、在 `/v1/batches` 使用這兩個端點，以及試用區。引擎沒有實作的功能（提示快取、vLLM 上的 `document` 區塊）以引擎的回應為準。

要搭配 Claude Code 使用，請見[連接工具](connect-a-tool.md#claude-code)；端點的細節見參考資料（[Anthropic 的 Messages API](reference.md#anthropics-messages-api)）。

## 使用 Responses API

從 1.6.7 起，閘道也為聊天模型提供 OpenAI 的 Responses API：`POST /v1/responses`。vLLM 和 llama.cpp 會自己回答，OpenAI 和 Azure OpenAI 供應商也是（見下方的[透過 OpenAI 或 Azure 供應商](#through-an-openai-or-azure-provider)）；閘道送出請求的規則和聊天請求一樣（金鑰的限制和雲端設定、路由的層級、喚醒休眠的模型）。使用 OpenAI Python SDK 時，base URL 和金鑰就是聊天用的那組：

```python
import httpx
from openai import OpenAI

client = OpenAI(base_url="https://192.168.1.20:7860/v1", api_key="fyk_…",
                http_client=httpx.Client(verify="forgeyard-ca.pem"))

r = client.responses.create(model="qwen3-4b", instructions="Answer in one sentence.", input="Why is the sky blue?",
                            max_output_tokens=512)
print(r.output_text, r.usage.input_tokens, r.usage.output_tokens)

stream = client.responses.create(model="qwen3-4b", input="Count to five.", stream=True)
for event in stream:
    if event.type == "response.output_text.delta":
        print(event.delta, end="", flush=True)
```

**Forgeyard 不儲存回應。** 每個請求都在 `input` 帶著完整對話：先接上一次回應的 `output` 項目，再接你的下一則訊息。帶 `previous_response_id` 會回 400 `response_state_not_supported`，`GET /v1/responses/{id}` 回 404 `response_not_stored`。`store` 可以送，但會被忽略。

```python
history = [{"role": "user", "content": "My name is Ann."}]
r = client.responses.create(model="qwen3-4b", input=history)
history += [item.model_dump(exclude_none=True) for item in r.output]
history.append({"role": "user", "content": "What is my name?"})
print(client.responses.create(model="qwen3-4b", input=history).output_text)
```

**工具** 是你自己的函式（`"type": "function"`），而且模型要能呼叫工具（見[使用工具呼叫與推理](#use-tool-calling-and-reasoning)）。模型的呼叫會以 `function_call` 輸出項目回來；執行它，再把結果以 `function_call_output` 送回去：

```python
import json

tools = [{"type": "function", "name": "get_weather", "description": "The weather in a city",
          "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}]
history = [{"role": "user", "content": "What is the weather in Taipei?"}]
r = client.responses.create(model="qwen3-4b", input=history, tools=tools)
call = next(item for item in r.output if item.type == "function_call")
args = json.loads(call.arguments)
history += [item.model_dump(exclude_none=True) for item in r.output]
history.append({"type": "function_call_output", "call_id": call.call_id, "output": f"Sunny in {args['city']}"})
print(client.responses.create(model="qwen3-4b", input=history, tools=tools).output_text)
```

和 OpenAI 自己的 API 不同的地方：

- **內建工具**（`web_search`、`file_search`、`code_interpreter`、`computer_use_preview`、`image_generation`、`mcp`）在 OpenAI 那邊執行；這裡會回 400 `tool_type_not_supported`。
- **圖片** 以 `input_image` 部分送出，用 `data:` URI 或 http(s) URL，URL 由閘道自己下載；不接受檔案 id。Qwen3 的思考內容會以 `reasoning` 輸出項目出現在訊息前面，所以請讀 `output_text`，不要只讀第一個項目。
- **其他類型的供應商**（Anthropic、Gemini、OpenRouter、其他 OpenAI 相容伺服器）不會收到：只有它們提供的模型回 400 `endpoint_local_only`；這種模型請改用 `/v1/chat/completions`。
- **不提供：** 背景回應、對話（conversation）、在 `/v1/batches` 使用這個端點，以及試用區。

### 透過 OpenAI 或 Azure 供應商

路由裡有 OpenAI 或 Azure OpenAI 供應商的模型（見[雲端供應商](cloud-providers.md)），也接受同樣的請求：閘道用供應商的金鑰把請求送到供應商自己的 `/v1/responses`，絕不會送出你的金鑰。由哪個目標回答，和聊天一樣看金鑰的雲端設定：**本機優先，忙時改送雲端**（`fallback`）只有在前面的本機層級無法回答時才由供應商回答（`X-Forgeyard-Target` 會寫出是誰），**本機優先，也能直接用雲端模型**（`on`）可以讓供應商回答只有它提供的模型，**只用本機**（`off`）或帶 `X-Forgeyard-Local-Only: 1` 則一律不送供應商。上面的程式碼不用改。

- Forgeyard 仍然什麼都不儲存，供應商也不會：`store` 一律送 `false`。請和上面一樣每次送出完整對話；OpenAI 回應的 `id` 不能拿來當 `previous_response_id`。
- 內建工具仍然拒絕（400 `tool_type_not_supported`）：OpenAI 會在 Forgeyard 的預算之外執行並計費。請用 `function` 工具。
- 圖片和檔案不會送給供應商（只有供應商提供的模型回 400 `media_local_only`），和聊天一樣。
- 用量和費用來自供應商的 `usage`：快取的輸入 token 以模型的快取讀取價格計，推理 token 算在輸出。請求送出前，預算會先保留估算值（`input`、`instructions`、`max_output_tokens`），和聊天一樣。

要搭配 Codex CLI 使用，請見[連接工具](connect-a-tool.md#codex-cli)；細節見參考資料（[OpenAI 的 Responses API](reference.md#openais-responses-api)）。

## 把文字轉成語音

1. **加入語音模型。** 在 **模型 → 加入模型 → 推薦** 的 **文字轉語音** 群組裡有：
   - 給 NVIDIA GPU 用的 Qwen3-TTS 0.6B 或 1.7B CustomVoice（vLLM-Omni）：中文與英文，九種聲音。大約需要 10 與 12 GiB 的 GPU 記憶體。
   - 給 llama.cpp 用的 Qwen3-TTS 1.7B GGUF：在 AMD APU 或 CPU 上說中文與英文；它只有自己的一種聲音。
   - Kokoro 82M（speaches）與 Chatterbox Turbo（llama.cpp）：CPU 就跑得動的小型英文聲音。

   從 **搜尋 Hugging Face** 找到的模型，只要標了 *text-to-speech*、且有配方支援它的格式就能用：safetensors 的 Qwen3-TTS 用 vLLM-Omni，附 projector（`mmproj-*.gguf`）的 TTS GGUF 用 llama.cpp，ONNX 格式的 Kokoro 或 Piper 用 speaches。
2. **照常部署。** *Longest input* 在 **進階** 裡，預設值就能用。
3. **用 OpenAI SDK 呼叫：**

   ```python
   with client.audio.speech.with_streaming_response.create(
       model="qwen3-tts-1-7b", voice="vivian", input="今天天氣很好。", response_format="wav",
   ) as response:
       response.stream_to_file("speech.wav")
   ```

   `GET /v1/audio/voices?model=qwen3-tts-1-7b` 會列出聲音與模型能產生的格式。要一邊產生一邊收音訊，加上 `extra_body={"stream_format": "audio"}`，並使用 `pcm` 或 `wav`。
4. **在試用區試試看：** 語音模型會有一個 **朗讀** 區塊，可以選聲音、格式，並附播放器。

**要用哪種格式：** vLLM-Omni 產生 wav、pcm、flac、mp3 與 opus；llama.cpp 產生 wav 與 pcm；speaches 產生 mp3、flac、wav 與 pcm。沒指定 `response_format` 時得到的是推論引擎的預設（wav，speaches 為 mp3），不是 OpenAI 的 mp3。`pcm` 是 16 位元單聲道，取樣率見回應（`x-audio-sample-rate`，或 `Content-Type` 裡的 `rate=`）。

**在 AMD APU（Vulkan）上：** 開啟 llama.cpp 的 cooperative matrices 時，Qwen3-TTS 對同一個請求可能產生略有不同的音訊（ggml-org/llama.cpp#32050）。如果在那裡聽起來不對，新增一個自訂配方，在它的 vulkan variant 的 `env` 設定 `GGML_VK_DISABLE_COOPMAT: "1"`。

## 生成圖片

1. **加入圖片模型。** 在 **模型 → 加入模型 → 推薦** 的 **圖片（文字生成圖片）** 群組裡有：
   - 給 NVIDIA GPU 用的 Z-Image-Turbo、Stable Diffusion XL 與 FLUX.1-schnell（vLLM-Omni）。在預設上限下，大約各需要 30、17 與 42 GiB 的 GPU 記憶體；FLUX.1-schnell 是 gated（要在 Hugging Face 接受它的條款並提供 token）。
   - 給 stable-diffusion.cpp 用的 GGUF 版 Z-Image-Turbo 與 FLUX.1-schnell：AMD GPU 或 APU（Vulkan）或 NVIDIA GPU（CUDA），1024x1024 時大約 18 與 19 GiB，或是 CPU（很慢）。
   - 給 CPU 用的 GGUF 版 Stable Diffusion 1.5：又小又舊（512x512），用來確認圖片生成能用。

   從 **搜尋 Hugging Face** 找到的模型，只要標了 *text-to-image*，而且是 diffusers 儲存庫（vLLM-Omni）或 GGUF / safetensors 檔案（stable-diffusion.cpp；選模型檔，旁邊的文字編碼器與 VAE 檔會依名稱找到）就能用。目錄會顯示它的授權；使用產生的圖片之前請先確認。
2. **照常部署。** *Images per request* 和 *Default size* 在表單上；最長邊、步數、佇列、逾時和卸載在 **進階** 底下。預設值就能用。
3. **用 OpenAI SDK 呼叫：**

   ```python
   import base64

   out = client.images.generate(model="z-image-turbo", prompt="A lighthouse on a rocky coast at sunset",
                                size="1024x1024", n=1)
   with open("lighthouse.png", "wb") as f:
       f.write(base64.b64decode(out.data[0].b64_json))
   ```

   步數、負面提示和 seed 放在 `extra_body`：
   `extra_body={"num_inference_steps": 8, "negative_prompt": "blurry", "seed": 7}`。
4. **在試用區試試看：** 圖片模型（選單的 *圖片* 底下）會有一個 **圖片** 面板，可以輸入提示、選部署接受的尺寸和張數，每張圖片下方都有下載連結。

**要多久：** 在 A100 上每張幾秒；在 CPU 上要幾分鐘。在一台忙碌的 x86-64 機器上用 16 到 32 個核心量測：Stable Diffusion 1.5、512x512、20 步大約 100 秒；Z-Image-Turbo（Q4_0）8 步在 512x512 大約 2 分鐘，1024x1024 大約 8.5 分鐘。機器較慢或尺寸較大時，在 **進階** 調高 *Timeout*。

**模型自己的設定**（Z-Image-Turbo 需要 CFG 1 與 8 步）對 stable-diffusion.cpp 來說放在目錄項目的推論引擎參數裡（`--cfg-scale 1 --steps 8`）；推薦的項目都已經帶上了。vLLM-Omni 則從模型本身讀取。

**在離線的 AMD 機器上：** 用 1.4 的 agent 時，`sd-cpp` 配方的 Vulkan 映像檔（有釘選）和模型都會經由伺服器送過去，有機器的快取裡已經有這個模型時就從那台機器取得（[讓沒有網路的機器執行模型](#run-a-machine-without-internet-access)）。用較舊的 agent 時，用 `docker load` 載入映像檔（見[離線機器](#offline-machines)）；模型則先在一台連得到 Hugging Face 的機器上部署一次，再把它在那台機器模型快取裡的目錄（`hub/models--<org>--<name>`，用 `tar` 或 `rsync -a`：裡面用的是相對連結）複製到離線機器快取裡的相同位置。那裡的部署會發現已經快取好，什麼都不用下載。

## 生成影片

1. **加入影片模型。** 在 **模型 → 加入模型 → 推薦** 的 **影片（文字生成影片）** 群組裡有 Wan2.1-T2V-1.3B（832x480、16 fps，在預設上限下大約需要 22 GiB 的 GPU 記憶體）和 Wan2.2-TI2V-5B（1280x704、24 fps，大約 33 GiB；它的估算還沒實測），兩個都是 Apache-2.0，給 NVIDIA GPU 用（vLLM-Omni）。從 **搜尋 Hugging Face** 找到的模型，只要是 diffusers 儲存庫，而且 `model_index.json` 寫的是文字轉影片 pipeline（`WanPipeline`）就能用。
2. **照常部署。** *Default size*、*Default length* 和 *Longest video* 在表單上；最長邊、每秒影格數、步數、同時的工作數、每把金鑰的工作數、結果保留多久、最長的工作和卸載在 **進階** 底下。預設值就能用。
3. **用 OpenAI SDK 呼叫：**要求影片、輪詢它，然後下載。

   ```python
   import time

   video = client.videos.create(model="wan2.1-t2v-1.3b", prompt="A red kite over a green hill, slow camera pan",
                                seconds="5", size="832x480")
   while video.status in ("queued", "in_progress"):
       time.sleep(5)
       video = client.videos.retrieve(video.id)
   if video.status == "completed":
       client.videos.download_content(video.id).write_to_file("kite.mp4")
   else:
       print(video.error.code, video.error.message)
   ```

   `seconds` 是字串，和 OpenAI 的 API 一樣。`size` 請用模型接受的尺寸：OpenAI 自己的尺寸（`1280x720`、`720x1280`）比 Wan2.1-1.3B 允許的大。步數、負面提示和 seed 放在 `extra_body`：`extra_body={"num_inference_steps": 30, "negative_prompt": "blurry", "seed": 7}`。`client.videos.list()` 列出你這把金鑰的影片，`client.videos.delete(video.id)` 會取消製作中的影片或刪除完成的影片。

   用 curl 的話，以表單送出：

   ```bash
   curl https://192.168.1.20:7860/v1/videos -H "Authorization: Bearer $FORGEYARD_KEY" \
     -F model=wan2.1-t2v-1.3b -F prompt="A red kite over a green hill" -F seconds=5 -F size=832x480
   curl https://192.168.1.20:7860/v1/videos/<id> -H "Authorization: Bearer $FORGEYARD_KEY"
   curl https://192.168.1.20:7860/v1/videos/<id>/content -H "Authorization: Bearer $FORGEYARD_KEY" -o kite.mp4
   ```

4. **在試用區試試看：** 影片模型會有一個 **影片** 面板，可以輸入提示、選部署接受的尺寸和長度、看工作的進度，完成的影片會直接在頁面上播放並附下載連結。你之前用這個模型做的影片列在下方。

**要多久：** 每段影片要幾分鐘，每個副本一次做一段；其他的在它上面排隊。影片長或尺寸大時，在 **進階** 調高 *Longest job*。

## 編輯圖片

從 1.5.5 起，會編輯圖片的模型可以依照指示修改你給它的圖片，例如「把天空改成紫色」、「把第二張圖裡的沙發放進房間」。它在 `/v1/images/edits` 回應，和 OpenAI 的 API 一樣。

1. **加入會編輯圖片的模型。** 在 **模型 → 加入模型 → 推薦** 的 **圖片** 群組裡有 FLUX.2 [klein] 4B（Apache-2.0，標示 *可編輯圖片*），它也能用文字產生圖片：
   - 給 NVIDIA GPU 用（vLLM-Omni）：在預設上限下大約需要 35 GiB 的 GPU 記憶體（Forgeyard 的估算，還沒實測）；
   - 給 stable-diffusion.cpp 用，來自 Comfy-Org 的儲存庫（模型、它的 Qwen3-4B 文字編碼器和 VAE 都在同一個地方）：AMD GPU 或 APU（Vulkan）、NVIDIA GPU（CUDA），或 CPU（每張要幾分鐘）。1024x1024 時大約 30 GiB。

   模型頁面會標示 *可編輯圖片*（只會編輯、不會只靠文字產生圖片的模型，例如 Qwen-Image-Edit，則標示 *只能編輯圖片*），也會寫它接受幾張輸入圖片。
2. **照常部署。** 在 **進階** 底下，*Input images* 是一個請求最多能給幾張圖片（預設 1 張；FLUX.2 [klein] 最多 4 張），*Largest input* 是每張圖片的寬或高最多幾像素（vLLM-Omni 是 2,048，stable-diffusion.cpp 是 1,024）。每多一張輸入圖片，請求就需要更多記憶體，估算也會算進去。
3. **用 OpenAI SDK 呼叫：**

   ```python
   import base64

   out = client.images.edit(model="flux.2-klein-4b", image=open("room.png", "rb"),
                            prompt="Make it a watercolour painting; keep everything where it is")
   with open("room-watercolour.png", "wb") as f:
       f.write(base64.b64decode(out.data[0].b64_json))
   ```

   多張圖片用清單傳：`image=[open("room.png", "rb"), open("sofa.png", "rb")]`；第一張決定結果的比例，指示裡可以提到其他幾張（「第二張圖裡的沙發」）。沒給 `size` 時，結果會保留第一張圖片的比例，大小是部署的預設尺寸。用 JSON 時，圖片以位址傳送：base64 的 `data:` URL，或由伺服器去抓的 `http(s)` 位址（只限公開位址，除非伺服器允許私有位址）：

   ```bash
   curl https://192.168.1.20:7860/v1/images/edits -H "Authorization: Bearer $FORGEYARD_KEY" \
     -H "Content-Type: application/json" \
     -d '{"model": "flux.2-klein-4b", "prompt": "Make the sky purple",
          "images": [{"image_url": "https://example.com/street.jpg"}]}'
   ```

4. **在試用區試試看：** 會編輯圖片的模型，在 **圖片** 面板的 **用文字產生** 旁邊多了 **編輯圖片**。拖放、貼上或選擇 1 張到 *Input images* 張圖片（PNG、JPEG 或 WebP），寫好指示，選擇尺寸（預設 *和第一張圖片同比例*）、張數和格式，再按 **編輯**。你提供的圖片會顯示在結果旁邊，每張結果都有下載連結。只會編輯的模型會直接開在這個模式。

**不接受的東西：** 遮罩（OpenAI 的 `mask`：400 `mask_not_supported`；請改在指示裡描述要改什麼）、`file_id`（Forgeyard 不保留檔案），以及 `/v1/images/variations`（OpenAI 也已經關閉它：請把圖片送到 `/v1/images/edits`，加上 `n` 和「這張圖片的變化版」之類的指示）。被拒絕的原因和處理方式見[圖片編輯被拒絕](troubleshooting.md#an-image-edit-is-refused)。

**人物照片。** Forgeyard 檢查的是請求的格式，不是圖片裡有什麼或指示要求什麼，而編輯模型改起真實照片來非常逼真。把這樣的部署開放給其他人之前，請先讀模型卡上的負責任使用說明和授權條款（模型頁面有連結）；如果你的使用者需要，請在前面加上過濾機制。編輯的任何內容都不會保留：指示和圖片都不會。

## 從圖片產生影片

從 1.5.5 起，接受**起始圖片**的影片模型可以讓影片從你的圖片開始，再照提示詞發展（`/v1/videos` 上 OpenAI 的 `input_reference`）。

1. **加入接受起始圖片的模型。** 在 **模型 → 加入模型 → 推薦** 的 **影片** 群組裡有 Wan2.2-TI2V-5B，標示 *圖片生成影片*：起始圖片可省略，所以它也能只用文字產生影片。大約需要 33 GiB 的 GPU 記憶體（還沒實測），用 NVIDIA GPU（vLLM-Omni）。每次都需要起始圖片的圖片生成影片 pipeline（`WanImageToVideoPipeline`，例如需要一張空出來的 80 GB 卡的 Wan2.2-I2V-A14B）可以從 **搜尋 Hugging Face** 加入；它們的頁面會標示 *只能從圖片生成影片*。Wan2.1-T2V-1.3B 不接受起始圖片。
2. **照生成影片的方式部署。** **進階** 底下的 *Largest start image* 是圖片的寬或高最多幾像素（2,048）。
3. **用 OpenAI SDK 呼叫：**

   ```python
   video = client.videos.create(model="wan2.2-ti2v-5b", prompt="The boats rock gently in the harbour",
                                input_reference=open("harbour.png", "rb"), seconds="5", size="1280x704")
   ```

   接著照[生成影片](#generate-videos)的方式輪詢和下載。用 JSON 時，圖片以位址傳送：`"input_reference": {"image_url": "data:image/png;base64,…"}`，或由伺服器去抓的 `http(s)` 位址。
4. **在試用區試試看：** 這種模型的 **影片** 面板有一個 **起始圖片** 欄位：可省略或必填（必填時要先選圖片才能按 **產生**）。這張圖片會顯示在工作旁邊，也會顯示在完成的影片下方。

推論引擎會把圖片縮放成影片的大小：圖片比例和影片相同時，構圖就不會變。只接受 PNG、JPEG 或 WebP（iPhone 的 HEIC 照片請先轉檔）。被拒絕的原因和處理方式見[影片失敗或被拒絕](troubleshooting.md#a-video-fails-or-is-refused)。和編輯一樣，沒有任何過濾機制會檢查這些圖片：把部署開放給其他人之前，請先讀模型卡上的負責任使用說明。

## 文字分類

文字分類（1.4.4）用小而快的模型替文字加上標籤：情緒、語言、有害內容。BERT、RoBERTa、XLM-RoBERTa 或 ModernBERT 分類模型在 GPU 上用 vLLM 的 pooling runner（配方 `vllm-pooling`）執行，以記憶體共用一張卡；從 1.5.4 起，DeBERTa、DistilBERT 或 BART 分類模型，以及在沒有 GPU 的機器上的任何分類模型，都由 Forgeyard 的 transformers 伺服器（配方 `transformers`，任何 CPU 都行）執行。想在每個請求裡自己指定標籤，見[不用訓練就能分類文字（零樣本）](#classify-text-without-training-zero-shot)。

1. **模型 → 加入模型 → 推薦**：*文字分類* 列出多語言情緒模型（1 到 5 顆星）、語言偵測模型（20 種語言，包含中文）和有害內容模型（6 個標籤，各自評分），授權都是 MIT 或 Apache-2.0。也可以用任務 **文字分類** 搜尋 Hugging Face：有兩個以上標籤的分類模型都能加入，目錄會列出能執行它的推論引擎（能用 vLLM 時 vLLM 排第一）。目錄會顯示它的標籤，以及模型說明卡列出的語言；reranker（只有一個輸出）或迴歸（regression）頭會被拒絕，並說明原因。
2. **部署**。模型本身的最大長度比推論引擎預設短時，context 會從模型的最大值開始（這些 BERT 大小的模型是 512 個 token）。在共用的卡上大約 2 GiB。
3. 它會出現在 **服務中 → 文字分類**。部署頁面的 **試試看** 會送一句話；**試用區** 接受你自己的文字，一行一段，並顯示每個標籤的機率。

用 API 金鑰呼叫 `/v1/classify`（Forgeyard 自己的 API，格式和 vLLM 一樣；OpenAI SDK 沒有）：

```bash
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/classify \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" -H "Content-Type: application/json" \
  -d '{"model": "bert-multilingual-sentiment", "input": ["Great phone, fast delivery.", "Broke after a day."]}'
```

每段文字傳回 `index`、`label`（最可能的標籤）、`probs`（每個標籤的機率，順序和模型的 `config.json` 相同）和 `num_classes`，`usage` 裡有 `prompt_tokens`：

```json
{"id": "classify-…", "object": "list", "created": 1795000000, "model": "bert-multilingual-sentiment",
 "data": [{"index": 0, "label": "5 stars", "probs": [0.01, 0.01, 0.04, 0.26, 0.68], "num_classes": 5},
          {"index": 1, "label": "1 star", "probs": [0.81, 0.14, 0.03, 0.01, 0.01], "num_classes": 5}],
 "usage": {"prompt_tokens": 19, "total_tokens": 19, "completion_tokens": 0}}
```

在 Python 裡，任何 HTTP 用戶端都可以：

```python
import os
import ssl

import httpx

ca = ssl.create_default_context(cafile="forgeyard-ca.pem")
r = httpx.post("https://192.168.1.20:7860/v1/classify", verify=ca,
               headers={"Authorization": f"Bearer {os.environ['FORGEYARD_API_KEY']}"},
               json={"model": "xlm-roberta-language-detection", "input": ["今天天氣很好", "Bonjour à tous"]})
for d in r.json()["data"]:
    print(d["label"], round(max(d["probs"]), 3))
```

`truncate_prompt_tokens`（token 數，或 -1 代表模型的最大值）會把太長的文字截短而不是拒絕；一個請求最多 2,048 段文字。

### 用對話模型分到你自己選的標籤

對話模型可以用結構化輸出分類到任何標籤：它只能回答其中一個。在 vLLM 上最簡短的寫法是 `structured_outputs.choice`：

```bash
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/chat/completions \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" -H "Content-Type: application/json" \
  -d '{"model": "qwen3-4b", "temperature": 0,
       "chat_template_kwargs": {"enable_thinking": false},
       "messages": [{"role": "user", "content": "Which department should handle this? 我的發票金額開錯了"}],
       "structured_outputs": {"choice": ["billing", "shipping", "technical", "other"]}}'
```

回答的 `content` 會是這四個之一。用含 `enum` 的 JSON schema（`response_format: {"type": "json_schema", …}`）在 vLLM、llama.cpp 和雲端供應商上也能做到同樣的事。它比分類模型慢、成本也高，但不需要新模型，而且每個請求的標籤都可以不同。零樣本分類模型同樣在每個請求裡接受你的標籤，成本卻只有一小部分：見下一節。

## 不用訓練就能分類文字（零樣本）

零樣本分類模型（1.5.4）從**你在每個請求裡指定的標籤**中挑選：今天是 `["billing", "technical problem", "praise"]`，明天可以換一組，不用訓練。它是 NLI 模型：對每個標籤，它讀文字和一句像「這段文字是關於帳務。」的句子，評估文字有多支持這句話。它在 Forgeyard 的 transformers 伺服器（配方 `transformers`）上執行，任何 CPU 都行，也能共用 GPU。

1. **模型 → 加入模型 → 推薦 → 文字分類**：`bge-m3-zeroshot-v2.0-c` 能讀多種語言，包含中文（1.1 GiB）；`roberta-base-zeroshot-v2.0-c` **只讀英文**，速度大約快四倍。兩者都是 MIT 授權，訓練資料都可以商用。模型頁面會顯示 *零樣本：每個請求自帶標籤* 和它的語言，模型只讀英文時還會提醒：這種模型回答中文文字時很有把握，卻大多是錯的（我們的測試 12 段只對 1 到 2 段）。
2. **部署**。在 CPU 上大約需要模型大小兩倍的 RAM（權重在 CPU 上以 float32 保存，估算已經算進去）；*Zero-shot pairs per request*（`max_pairs`，256）限制一次請求的文字數 × 標籤數。
3. 在 **試用區** 輸入標籤（按 Enter 或逗號加入一個）、文字一行一段，按 **分類**：每段文字的長條依你給的標籤順序排列，最可能的會標出來。*可以同時符合多個標籤* 會讓每個標籤各自評分，0 到 1。頁面會依部署的上限計算文字數 × 標籤數。

**假設句範本** 請用文字本身的語言寫：12 段繁體中文新聞、10 個中文主題，用 `這段文字是關於{}。` 全部答對，用英文預設 `This text is about {}.` 對 11 段（試用區可以一鍵改用中文範本）。

```bash
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/classify \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" -H "Content-Type: application/json" \
  -d '{"model": "bge-m3-zeroshot-v2.0-c", "input": ["我的發票金額開錯了", "新筆電的電池可以用一整天"],
       "labels": ["帳務", "科技", "運動"], "hypothesis_template": "這段文字是關於{}。"}'
```

```json
{"id": "classify-…", "object": "list", "created": 1795000000, "model": "bge-m3-zeroshot-v2.0-c",
 "labels": ["帳務", "科技", "運動"], "multi_label": false,
 "data": [{"index": 0, "label": "帳務", "probs": [0.93, 0.05, 0.02], "num_classes": 3},
          {"index": 1, "label": "科技", "probs": [0.03, 0.95, 0.02], "num_classes": 3}],
 "usage": {"prompt_tokens": 96, "total_tokens": 96, "completion_tokens": 0}}
```

`probs` 依你的 `labels` 排列；`"multi_label": true` 會讓每個標籤各自評分。模型對每段文字配每個標籤各跑一次，所以時間會隨兩者增加（bge-m3 用四個 CPU 執行緒：每組文字和標籤大約 50 毫秒，12 段文字 × 10 個標籤 6 秒）：標籤清單盡量短、多給一些執行緒，或量大時改用 GPU 上的 CUDA 版本。該用哪一種：

| 你需要 | 用 |
|---|---|
| 每天同樣幾個標籤、量大（情緒、語言、有害內容） | 固定標籤的分類模型 |
| 標籤會變、不想訓練、文字不長 | 零樣本分類模型 |
| 細微或很長的文字要最好的答案、標籤需要說明 | 對話模型搭配 `structured_outputs.choice`（上一節） |

## 用文字搜尋圖片（圖片嵌入）

圖片嵌入模型（1.5.4）把圖片轉成向量，CLIP 類模型連文字也一起，放在同一個空間裡：一段文字的向量會靠近它描述的圖片的向量，所以你可以打字搜尋照片、掃描檔或螢幕截圖。DINOv2 只收圖片，用來找重複或相似的圖。它們在 Forgeyard 的 transformers 伺服器（配方 `transformers`）上執行，任何 CPU 都行，也能共用 GPU。

1. **模型 → 加入模型 → 推薦 → 圖片嵌入**：`siglip2-base-embed`（多種語言的文字，768 維）、`clip-vit-b-32-laion-embed`（英文文字，512 維，小又快）和 `dinov2-small-embed`（只收圖片，384 維）。CLIP 類的儲存庫能做兩件事，各自是一個目錄項目：以 **嵌入** 加入用來搜尋，再用另一個名稱以 **圖片分類** 加入一次，用你選的字詞替圖片分類。
2. **部署**。模型頁面和 **服務中** 會顯示它收什麼（收圖片的模型有圖片圖示）和向量維度；*Images per request*（`max_images`，32）限制一次請求。
3. 在 **試用區** 輸入文字（一行一段）並加入圖片（選擇、拖進來、貼上螢幕截圖，或給一個由伺服器抓取的網址），按 **產生嵌入**：表格會列出每段文字和每張圖片的餘弦相似度，每一列最相似的會標出來。請在同一列裡比較：CLIP 類模型給相符的文字和圖片大約 0.25 到 0.4，不相干的大約 0.1。

在 Python 裡，OpenAI SDK 用 `extra_body` 送有型別的項目（它的 `input` 只收字串）；純文字清單和任何嵌入模型一樣能用：

```python
import base64
import os
import ssl

from openai import DefaultHttpxClient, OpenAI

ca = ssl.create_default_context(cafile="forgeyard-ca.pem")
client = OpenAI(base_url="https://192.168.1.20:7860/v1", api_key=os.environ["FORGEYARD_API_KEY"],
                http_client=DefaultHttpxClient(verify=ca))
photo = "data:image/jpeg;base64," + base64.b64encode(open("cats.jpg", "rb").read()).decode()
r = client.embeddings.create(model="siglip2-base-embed", input=[],
                             extra_body={"input": ["two cats on a sofa", {"image": photo},
                                                   {"image": "https://example.com/street.jpg"}]})
text, cats, street = (d.embedding for d in r.data)
print(sum(a * b for a, b in zip(text, cats)), sum(a * b for a, b in zip(text, street)))
```

向量已經正規化，所以內積就是餘弦相似度。圖片網址由 Forgeyard 伺服器依媒體規則抓取（除非設定 `MEDIA_ALLOW_PRIVATE_HOSTS`，只能是公開位址），推論引擎從不自己抓。請記得：

- **一個索引只用一個模型。** 兩個模型的向量對不上：換掉某個名稱背後的模型時要重建索引。也因為這樣，帶圖片的請求絕不送往雲端供應商。
- **文字要短。** CLIP 類模型只讀 64 到 77 個 token，其餘會截掉（`usage.truncated_inputs` 會計算）：它適合圖說和查詢。文件請用文字嵌入模型。
- **文字的語言。** CLIP LAION-2B 讀英文；中文查詢請用 SigLIP 2。

## 使用受限（gated）的 Hugging Face 模型

有些模型（Llama、Gemma 3、FLUX.1-schnell……）是 *gated*：Hugging Face 只提供給接受了它授權條款的帳號。Forgeyard 需要這種帳號的權杖才能檢查和下載它們，而整台伺服器有一個權杖就夠了：

1. 在 huggingface.co 登入，打開模型的頁面並接受它的授權條款。然後在 **Settings → Access Tokens** 建立一個有 *Read* 權限的權杖。
2. 管理員：打開 **模型 → 來源**，把它貼進 **Hugging Face 權杖**，再選 **儲存權杖**。它用伺服器的機密金鑰加密儲存，之後不會再顯示，只會顯示最後四個字元。
3. 照常加入並部署模型。檢查模型時會用伺服器的權杖，下載它的 agent 會隨下載工作拿到權杖（agent 不會儲存它）。

部署仍然可以帶自己的權杖：**部署模型 → 進階 → Hugging Face 權杖**。它只對那個部署優先於伺服器的權杖，1.3.1 之前建立的部署也保留各自的權杖。**加入模型** 裡的權杖欄位也一樣，只用於那一次檢查。**移除權杖** 會移除伺服器的權杖；有自己權杖的部署照常運作。

權杖只會送到 Hugging Face（`HF_ENDPOINT`），絕不會送到 `https://` 的 GGUF 主機。受限模型的部署沒有可用的權杖時，設定健康檢查會提醒（`gated-model-no-token`）。

## 讓兩個本機部署分攤請求

部署頁面上的 **分流與備援** 區塊，除了供應商模型，也可以放其他本機部署。用它可以把同一個模型的兩份放在同一個模型名稱後面：同一個模型的 4-bit 和 8-bit 版本，或兩台機器上的同一個模型。管理員：

1. 照平常的方式部署第二份，取一個自己的模型名稱（例如在 `qwen3-8b` 旁邊的 `qwen3-8b-q8`）。它必須回應同一種請求：對話配對話，嵌入配嵌入。
2. 從 **服務中** 打開第一個部署。在 **分流與備援** 加入第二個部署：
   - **放進第一層**，和這個部署本身放在一起，兩者就會**分攤**請求：兩邊就緒的副本輪流接，手上請求最少的先接。（權重只用來在供應商模型之間分配請求。）
   - **放進後面的層**（**新增一層**），就**只在第一層無法處理時**才使用：沒有就緒的副本、每個副本都在忙，或推論引擎回傳 429 或 503。請見[請求何時溢出](cloud-providers.md#when-a-request-spills)。
3. 按 **儲存分流與備援**，從下一個請求開始套用。

用戶端照樣送第一個部署的模型名稱；回應上的 `X-Forgeyard-Target` 會標明是哪個部署回答的。第二個部署也仍然用它自己的名稱回應。本機的層不需要金鑰的雲端設定：每把金鑰都可以使用。如果想改用一個新名稱讓兩個部署分攤，請在 **雲端 → 供應商模型** 建立一個，把兩者都放進它的第一層。

## 提供 LoRA adapter

LoRA adapter 是在某個模型上訓練出來的一小組權重（用 Hugging Face 的 PEFT）。Forgeyard 用 vLLM 把你已經有的 adapter 和它的基礎模型一起提供：基礎模型的一個部署用自己的模型名稱回答，每個 adapter 也各有一個模型名稱。管理員：

1. 照平常的方式把基礎模型加入目錄（Hugging Face 上的 safetensors 對話模型，例如 `Qwen/Qwen3-0.6B`）。
2. **模型 → 加入模型**，填 adapter 的儲存庫（例如 `vllm/self_cognition_Alice`）。Forgeyard 會讀它的 `adapter_config.json`：種類（LoRA）、rank、它改動的層，以及它訓練時的基礎模型。選擇 **基礎模型**：只會列出 adapter 所指儲存庫的目錄模型（不分大小寫）。選 **加入目錄**。
3. **部署它**（或用 **服務 → 部署模型** 選基礎模型）：在 **LoRA adapter** 底下勾選要提供的 adapter。每個 adapter 用它在目錄中的名稱回答，或用你填的 **模型名稱**。然後部署。

用戶端像要其他模型一樣，用模型名稱指定 adapter：

```bash
curl https://forgeyard.example/v1/chat/completions -H "Authorization: Bearer $KEY" \
  -d '{"model": "alice", "messages": [{"role": "user", "content": "Who are you?"}]}'
```

基礎模型仍然用部署自己的模型名稱回答。`/v1/models` 列出金鑰能用的每個名稱；限制模型的金鑰把 adapter 當成模型一樣列出；用量每個 adapter 名稱各有一列，也算在部署上。

- 要加入、移除或改名 adapter：在部署頁面選 **編輯**，**LoRA adapter**。預覽會說副本會重新啟動：vLLM 在啟動時載入 adapter。
- 估算會多一個 **LoRA adapters** 項目：vLLM 為每個 adapter 保留一個位置（`--max-loras`），大小是其中最大的 rank，往上取到 vLLM 接受的值（`--max-lora-rank`：1、8、16、32、64、128、256、320 或 512），每個可調整的層都有。
- 提供 adapter 的機器需要 1.7.2 以上的 agent：舊的 agent 不會下載 adapter，所以有 adapter 的部署不會放到它的機器上（部署頁面會逐台說明原因）。
- 機器自己從 Hugging Face 下載每個 adapter，使用部署的權杖，不經過伺服器的 relay：不能上網的機器目前還無法提供 adapter。
- 有部署在提供某個 adapter 時，不能刪除它在目錄中的項目；目錄裡還有某個基礎模型的 adapter 時，也不能刪除那個基礎模型。刪除部署會一併移除 adapter 的模型名稱。

只接受 Hugging Face 上附 `adapter_model.safetensors` 的 LoRA adapter，而且不能含 vLLM 拒絕的東西（DoRA、`modules_to_save`、訓練過的 bias）。只有 vLLM 推論引擎能提供 adapter；其他推論引擎會拒絕有 adapter 的部署。請見[透過 API 使用 LoRA adapter](reference.md#lora-adapters-through-the-api)。

## 微調模型

（1.8.1）用你自己的範例訓練對話模型的 LoRA 或 QLoRA adapter，在 agent 支援訓練（1.8.1 以上）的機器上執行。管理員和操作員在選單打開 **微調**：

1. **資料集 → 上傳資料集**：JSONL 檔，每行一筆範例，至少 10 筆，使用 chat 格式（`{"messages": [{"role": "user", ...}, {"role": "assistant", ...}]}`）或 alpaca 格式（`{"instruction", "input", "output"}`，會存成 chat）。伺服器會檢查每一行；被拒絕的檔案會指出第一個有問題的行。**預覽** 會顯示前幾筆範例訓練時的樣子。要讓團隊看到這個資料集，就選擇團隊。
2. **用它訓練** 會打開帶著這個資料集的建立工作表單。**基本設定**：**基礎模型**（目錄中來自 Hugging Face 的 safetensors 對話模型）、可省略的 **驗證資料集**（每個 epoch 結束後算一次驗證 loss）、**LoRA** 或 **QLoRA**，以及 **Epoch 數**。**進階設定**（預設收合，可以展開；其中欄位有問題時會自動展開）：**訓練配方**（內建的 `trl-lora`，或管理員加入的配方）、批次大小、學習率倍數、LoRA rank、alpha 和 dropout、**後綴**（adapter 名稱的一部分）、隨機種子和團隊。每個數值都先填入配方的預設值（alpha 是 rank 的兩倍），並附一行說明調高或調低的效果；畫面上的數值就是送出的數值。按 **開始訓練**。
3. 工作頁面會先說明接下來會發生什麼，再用白話顯示狀態和 **訓練曲線**：訓練程式回報的每個指標各一張圖（loss 含訓練與驗證兩條線、學習率、梯度範數、token 準確率——模型猜對下一個 token 的比例——以及困惑度，即 exp(loss)），訓練時持續更新。**平滑** 可以消除雜訊（原始數值會以淡色線留著），**X 軸** 可以在步數和 epoch 之間切換，點圖例可以隱藏或顯示那條線，在圖上拖曳可以放大該範圍（按 **重設縮放** 或按兩下還原），滑鼠移上去會顯示該步每條線的數值。工作執行時，狀態列還會顯示 **每秒 token 數** 和 **約剩多久**，由最近五筆 metrics 算出（少於兩筆、或訓練程式沒有回報 token 數或總步數時不顯示）。訓練曲線下方的 **系統** 每 15 秒記錄一次機器回報的數值，橫軸是工作開始後經過的分鐘數：**GPU 記憶體**（這個工作自己的行程、整張卡已用、整張卡容量，以及工作放置時的記憶體估算）和 **GPU 使用率**；CPU 工作改顯示整台機器的 CPU 使用率（agent 不會回報單一行程的 RAM）。工作自己用的 GPU 記憶體需要 1.7.2 以後的 agent；較舊的 agent 會在圖上說明沒有回報，整張卡的數值照樣會畫出來。這些圖不需要更新 agent。下方是工作資訊、實際使用的超參數（各附說明）、記憶體估算，以及 **事件**（在哪台機器開始、第一步之前下載基礎模型和拉取訓練映像檔、為什麼在等、什麼時候被部署或訓練時段停下、從第幾步接續，或是還沒有 checkpoint 而從第 0 步重新開始）。**取消工作** 會停止它。失敗的工作會先顯示訓練程式 log 的最後一行（traceback 在這裡寫出錯誤），下面才是完整訊息。如果工作 **失敗** 了，「再試一次」區塊會說明 **重試** 會怎麼做：「重試會在 <機器> 從第 N 步接續，checkpoint 在那台機器上」（以及 checkpoint 保留到什麼時候），或「已經沒有 checkpoint：重試會從第 0 步開始」。**重試** 讓同一個工作回到佇列；**從頭開始** 會捨棄 checkpoint，在任何空閒的機器從第 0 步跑起。「訓練工作」列表裡失敗的工作也有 **重試** 按鈕。如果工作的資料集、基礎模型或訓練配方已經不在，區塊會說明原因，不提供重試（請改用 **用這些設定再建立**）。工作頁面上的時間（執行中或排隊時是 **目前已訓練**，結束後是 **訓練時間**）從每次執行的第一步算起，不含失敗後或排隊時等待的時間，也不含下載基礎模型的時間。按下 **從頭開始** 後只算之後的執行，和 loss 一樣；**重試** 則保留之前的時間。旁邊的 loss 在工作執行或排隊時是這次執行的 **目前的訓練 loss**（按下 **從頭開始** 後，新的一次記錄前不顯示），結束後是 **最後的訓練 loss**。排隊中的工作頁面會說明它在等什麼；工作持有 checkpoint 而訓練時段已關閉時，先顯示訓練時段的提示，checkpoint 區塊留在下方，可以按 **改在任何機器從頭開始**。**用這些設定再建立** 不會帶入之後已被刪除的資料集或基礎模型，表單上方會說明哪些要重新選。
4. 工作成功後，adapter 會以 `<基礎模型>-<後綴>-<工作 id 的 6 個字元>` 的名稱加進目錄。**部署 adapter** 會打開部署表單，已選好基礎模型並勾選這個 adapter；照[提供 LoRA adapter](#serve-lora-adapters) 的方式部署到 vLLM。

**用這些設定再建立** 會打開以某個工作（它實際使用的數值）填好的表單，改一個設定再訓練一次。沒有機器放得下時，工作會在佇列中等待；需要那台機器的部署會停下執行中的工作，工作之後從 checkpoint 接續，除非管理員勾選了 **部署需要機器時也不停止這個工作**。管理員可以在「訓練工作」分頁最下方設定 **訓練時段**（隨時，或某個時區的幾點到幾點，有快速選項）：時段以外不會開始任何工作，可以暫停的執行中工作會先存 checkpoint，等時段開始再接續；時段關閉時頁面會顯示下次開始的時間。

工作的 checkpoint 只存在它上次執行的機器上，所以在那裡停下的工作（因為部署、訓練時段或重試）會回到那台機器執行：工作頁面會顯示 **等待 <機器>** 和原因（還沒有空間，或機器離線）。如果機器離線超過 checkpoint 的保留天數，或已被移除，工作會改在任何機器從第 0 步開始，事件也會說明。**改在任何機器從頭開始** 可以立刻這樣做，已經訓練的步數會捨棄。管理員可以在訓練時段下方設定 **失敗工作的 checkpoint 保留 N 天**（預設 7 天，可設 0 到 90；0 代表工作一失敗就刪除）。請見[透過 API 微調模型](reference.md#fine-tuning-through-the-api)。

**比較訓練工作**：在「訓練工作」清單勾選 2 到 8 個工作，按 **比較**。第一個勾選的工作是基準。比較頁會把這些工作的訓練 loss、驗證 loss、學習率、梯度範數、訓練 token 準確率和訓練困惑度疊在同一張圖上，每個工作一種顏色，基準的線條較粗；平滑、縮放和 X 軸的操作和工作頁面相同，點圖例中的工作可以在所有圖表中隱藏或顯示它。**設定對照** 把每個工作的模型、資料、方法、超參數、訓練時間和這次執行的 loss（尚未結束的工作標「目前」）各放一欄：數值不同的列會標上「不同」，和基準不同的值會特別標示，勾選 **只看不同處** 就會隱藏其他列。比較的工作記在網址裡，把連結傳給別人，對方只要看得到這些工作，就會打開同一個比較；看不到的工作會在提示中列出。

## 加入雲端供應商

管理員：打開 **雲端 → 供應商**，選 **新增供應商**，挑選 OpenAI、Anthropic、Google Gemini、Azure OpenAI、OpenRouter 或 *OpenAI-compatible server*，貼上金鑰，再按 **測試連線**。加入你要的模型，然後使用其中一個：打開一個部署，在 **分流與備援** 按 **新增一層**，放入供應商模型，再按 **儲存分流與備援**；或用 **雲端 → 供應商模型 → 新增供應商模型** 以自己的名稱提供它。在 **API 金鑰** 把可以使用它的金鑰的雲端設定改成 **只用本機** 以外的值，或選一個[雲端政策](#choose-the-cloud-policy-for-keys)。各供應商的步驟，以及各自端點做不到的事，請見[雲端供應商](cloud-providers.md#add-a-provider)。

**Outside your network (cloud)** 會自動幫你勾好：OpenAI、Anthropic、Gemini、Azure 和 OpenRouter 一律勾選；*OpenAI-compatible server* 則在它的 base URL 是公開位址（或解析成公開位址的名稱）時勾選。私有位址（`10.x`、`172.16–31.x`、`192.168.x`、`100.64–127.x`、loopback、link-local、IPv6 `fc00::/7`），或像 `gpu-box`、`*.local`、`*.lan`、`*.internal` 這樣的名稱則不勾選。表單會說明原因；判斷錯了就自己改。名稱在伺服器上解析不出來時，維持不勾選，並說明無法判斷。

## 選擇金鑰的雲端政策

管理員：**API 金鑰 → 雲端政策** 決定新金鑰拿到什麼，以及大家最多能把自己的金鑰開放到什麼程度。選一個，再按 **儲存雲端政策**：

| 政策 | 新金鑰拿到 | 大家能把自己的金鑰設成 |
|---|---|---|
| **全部只用本機**（預設） | 只用本機 | 只用本機 |
| **預設只用本機，個人可改成忙時送雲端** | 只用本機 | 本機優先，忙時改送雲端 |
| **預設忙時送雲端** | 本機優先，忙時改送雲端 | 本機優先，忙時改送雲端 |
| **預設忙時送雲端，個人可開放雲端模型** | 本機優先，忙時改送雲端 | 本機優先，也能直接用雲端模型 |
| **自訂** | 自己選 | 自己選 |

*本機優先，忙時改送雲端* 只在本機部署無法使用、忙碌，或回應 429 或 503 時，才把請求送到雲端層；*本機優先，也能直接用雲端模型* 也會使用排在本機之前的雲端層。改變政策不會改動既有金鑰自己的設定，但調低上限會立刻套用到大家設得比較高的金鑰。管理員可以把任何金鑰設成任何值，並對擁有者鎖定。預算仍然有效：[追蹤並限制雲端花費](#track-and-limit-cloud-spend)。

設了 `GATEWAY_CLOUD_DEFAULT` 或 `GATEWAY_CLOUD_MAX`、而還沒有人儲存過政策時，面板會把這些值標示為 *from .env*。儲存之後就永久取代它們。

## 追蹤並限制雲端花費

管理員在開始使用供應商之後：

1. **設定價格。** 在 **雲端 → 供應商** 選 **從 OpenRouter 更新價格**。檢查建議的對應，勾選要採用的列，再選 **套用勾選的**。OpenRouter 沒有列出的模型，請打開它的供應商，在模型上選 **價格**，依供應商的價格頁面輸入價格（每百萬 token 的美元），再按 **儲存價格**。沒有價格的供應商模型會算在 *沒有價格*，而且在任何預算之下都會被拒絕。
2. **查看費用。** **用量** → **費用** 依日期、金鑰、個人、模型或供應商顯示費用，以及有多少由本機處理。
3. **設定雲端預算**，以日曆月（UTC）計，單位是美元。只算送到雲端的花費，每月 1 日 00:00（UTC）重新計算：
   - 金鑰雲端預算：**API 金鑰** → 金鑰的 **限制** → **每月雲端預算（美元）** → **儲存限制**。管理員在別人金鑰上設定的值會對擁有者鎖定；**解除雲端預算鎖定** 會移除它；
   - 個人雲端預算：**用量** → **費用** → **雲端預算**，選擇 **所有人** → **設定雲端預算**；
   - 供應商的雲端預算：它的頁面 → **{供應商} 的雲端預算** → **儲存雲端預算**。
4. **留意警示。** 雲端預算用到 80% 和 100% 時，**稽核紀錄** 會各記錄一筆事件（`budget.warning`、`budget.exhausted`），頁面也會顯示警告。不會寄電子郵件。

費用怎麼算、預算如何預留金額、用完之後會怎樣：請見[費用與價格](cloud-providers.md#cost-and-prices)和[雲端預算](cloud-providers.md#budgets)。

## 修改部署

在部署的頁面選擇 **編輯**（管理員和操作員）。可以修改：

- **GPU 共用**：*獨占* 讓每張卡只給一個副本；*共用 VRAM* 只保留估算的記憶體量，卡上其餘的空間可以放其他模型，彼此共用算力（[GPU 共用](concepts.md#gpu-sharing)）；
- **每個副本的 GPU 數**、**Context length**、**Concurrent requests** 和 recipe 的其他參數、記憶體覆寫值，以及額外的推論引擎參數；
- **副本**：增加的副本會直接加上，不影響正在執行的；減少時移除編號最大的；
- **機器**：*自動*（由 Forgeyard 選擇），或 *固定在* 某一台機器。固定到另一台機器時，副本會搬過去；改回 *自動* 則什麼都不會搬；
- （1.5.2）**推論引擎版本**：內建推論引擎，或用 **試用這個版本** 建立的複本（[把部署換到推論引擎的其他版本](#move-a-deployment-to-another-engine-version)）。

模型和名稱不能改：要改就部署一個新的。儲存之前，頁面會顯示新的估算、每個副本會放在哪裡，以及儲存後會發生什麼事。放不下的修改會像部署一樣被拒絕（[部署放不下](troubleshooting.md#a-deployment-does-not-fit)）。已停止的部署只會儲存設定：下次啟動時才套用。

儲存後，副本會以新設定重新啟動：

- **多個副本**一次重新啟動一個：前一個以新設定就緒之後，才換下一個，所以模型會持續回應。全部完成之前，頁面會顯示 *updating: 1 of 2 on the new settings*；
- **只有一個副本**時，它會停止再啟動：新的就緒之前，模型不會回應。儲存之前，頁面會說明大約多久（1.5.2；依它上次啟動的時間，沒有的話依同一個推論引擎其他部署的啟動時間，再沒有就用一般的啟動時間），以及怎麼避免。要避免這樣，可以在機器放得下兩個副本時，在同一次修改裡把 **副本** 調成 2：新副本會先啟動，舊的再重新啟動，之後再調回來即可；
- 只改副本數量，或改回 *自動*，不會重新啟動任何東西。

重新啟動的副本（修改之後，或先 **停止** 再 **啟動**）只要原本那台機器還放得下，就會回到原本的機器，而不是改放到別處最剛好的地方：那台機器已經有模型和推論引擎了。如果那台機器沒有空間了，或已離線，副本就放到放得下的地方。伺服器把這件事記在記憶體裡：伺服器重新啟動時還在等空間的副本，會照一般規則放置。

用程式修改：`PATCH /api/deployments/{id}`（[參考](reference.md#change-a-deployment-through-the-api)）。

## 查看模型啟動花了多久

部署的副本每次就緒時，部署的事件都會寫出這次啟動花了多久、時間花在哪裡，例如 *Replica 0 on gpu-01: ready in 74.2 s (model 0.3 s, image 0.1 s, engine 73.8 s)*：

- `model`：在機器的模型快取裡檢查模型檔案，或下載它們（以及行程推論引擎的封存檔）；
- `waiting`：等共用同一張 GPU 的另一個副本載入完成；
- `image`：檢查推論引擎的映像檔，或拉取它；
- `engine`：從啟動推論引擎到它第一次健康檢查通過。

各部分加起來就是總時間。同一次啟動也是 `GET /api/deployments/{id}` 和列表裡的 `last_start`（[參考](reference.md#change-a-deployment-through-the-api)），以及 `/metrics` 裡的 `forgeyard_replica_start_seconds`（[指標](reference.md#metrics)）。agent 比 1.5.0 舊時，伺服器只能量到推論引擎的部分，事件會寫 *measured by the server*：[更新 agent](#update-an-agent) 就能看到其他部分。

副本啟動期間，1.5.0 的 agent 每秒檢查一次它的健康狀態，而不是照配方的 *interval*（vLLM 是 10 秒），所以模型一就緒，一秒內就會開始使用，而不是最多晚 10 秒。只在配方的 start period 內這樣做（這段時間裡檢查失敗不算數），而且只到第一次通過為止；之後照配方的 interval 檢查，和以前一樣，所以副本絕不會比以前更早被判定為 unhealthy。

### 在兩次啟動之間保留 vLLM 的編譯快取

vLLM 每次啟動都會編譯模型（torch.compile，以及 Inductor 和 Triton 編譯它的 kernel），寫到容器裡的一個目錄，容器沒了它就會跟著沒了。從 1.5.0 起，`vllm` 和 `vllm-pooling` 配方會把這個目錄保留在機器上（`engine_cache: {env: VLLM_CACHE_ROOT, enabled: true}`），所以只有副本的第一次啟動需要編譯；之後的啟動（包括[休眠](#let-a-deployment-sleep-when-nobody-uses-it)後被喚醒）都會載入編譯好的結果。在 A100 上用 Qwen3-0.6B 量過：第一次啟動兩者都是 118 秒；重新啟動沒有快取要 114 秒，有快取只要 57 秒，兩者的回答相同；目錄大小 44 MiB。在部署的事件裡可以看到：重新啟動後 *ready in …* 的 `engine` 部分。

使用它不需要做任何事。如果要不用它啟動（例如追查問題時想先排除它），在 **模型 → 推論引擎** 選 **加入自訂推論引擎**，從內建的 `vllm` 開始，取個名字（例如 `vllm-nocache`），把它的 `engine_cache` 那一行改成 `enabled: false`，再用它部署。開啟或關閉都不會重新啟動正在執行的副本：從副本的下一次啟動開始生效。

每個副本在它的機器上都有自己的目錄 `<model cache>/engine-cache/<key>`，以可寫入的方式掛載在 `/forgeyard/engine-cache`，`VLLM_CACHE_ROOT` 指向它；其他部署或副本都不會用到。vLLM 依模型、會改變計算圖的設定、它自己的程式碼和編譯器的雜湊值保存編譯結果，所以改了參數就會重新編譯，不會載入錯的計算圖。刪除部署（或它的配方不再保留快取）時目錄會被移除；副本以新的映像檔（新的配方版本）啟動時，它較舊的目錄也會被移除。需要有模型快取和容器引擎的 1.5.0 agent；行程 variant，以及較舊 agent 上的副本，啟動方式和以前一樣。不以 root 執行的映像檔無法寫入這個目錄。

## 讓沒人使用的部署休眠

偶爾才用的模型（晚上才試一下的、每週跑一次工作的大模型），可以在沒人呼叫時把 GPU 記憶體還回來（[閒置時休眠](concepts.md#sleep-when-idle)）。除非你開啟它，否則它是關閉的，每個部署分開設定。

1. 在表單裡開啟它：**服務中 → 部署模型**，或部署頁面上的 **編輯**。在 *沒有使用時* 底下勾選 **閒置時休眠**，保留或修改 **閒置分鐘數**（預設 30，1 到 1,440）；**進階** 裡的 **喚醒等待** 是請求等它醒來的最長時間（預設 300 秒，10 到 1,800）。設定旁邊會寫上次啟動花了多久（在部署表單上是同一個模型和推論引擎的另一個部署上次啟動的時間），休眠後的第一個請求大約就要等這麼久。只改這些設定不會重新啟動任何東西。用腳本：對 `PATCH /api/deployments/{id}` 送 `{"params": {"sleep_when_idle": true, "idle_minutes": 30}}`（管理員和操作員；不送 `idle_minutes` 就是 30 分鐘；加上 `"wake_wait": 120`，請求最多等 2 分鐘而不是 5 分鐘）；部署時也接受這些參數。
2. 部署頁面上有 *沒有使用時* 卡片：設定、它現在的狀況（*清醒中；如果沒有請求，18 分鐘後休眠*，或讓它保持清醒的原因：有請求正在處理、有副本正在啟動……）、最後一個請求、上次啟動的時間，以及過去 24 小時被喚醒了幾次。
3. 在閒置時間內沒有請求，它的副本就會停止。**服務中** 會顯示 **休眠中**（月亮圖示），寫著 *不佔用任何資源* 和它會在哪台機器上醒來；它的頁面會寫從什麼時候開始休眠，事件裡會有 *Asleep: no requests for 30 min; frees …*。**機器** 會在它會執行的那台機器底下列出它（*qwen3-4b asleep here (14.4 GiB on GPU #4 when awake)*）：這段期間那些記憶體可以給別人用。模型仍然列在 `/v1/models` 裡；機器保留模型檔案和推論引擎的映像檔。
4. 下一個請求會喚醒它：請求最多等到 *喚醒等待* 的時間，模型就緒後就得到回應（可以使用路由雲端分層的金鑰，等待期間由雲端服務）。事件裡會有 *Woken by a request (key …)*。也可以在它的頁面或 **試用區** 按 **立即喚醒** 自己喚醒它（`POST /api/deployments/{id}/start`）；休眠中的模型仍會帶著月亮圖示留在試用區的選單裡，它啟動期間到達的請求會等它。在就緒之前 Serving 會顯示 **喚醒中** 和喚醒後經過的時間；試用區直接送出你的訊息，等待時會顯示 *正在喚醒模型（約 74 秒）…*。如果無法喚醒（沒有空間、機器離線、推論引擎失敗），請求會得到 503 `cannot_wake` 和原因。
5. 對休眠中的部署按 **停止** 會真正停止它：在有人啟動它之前，它不會出現在 `/v1/models`。

設定健康檢查兩個方向都會提醒：佔著沒人用的 GPU 記憶體的部署會出現 *had no requests for 3 days: let it sleep when idle?*；在收到的請求之間一直休眠、而且啟動要超過一分鐘的部署會出現 *woke 11 times in a day: raise its idle time*（[Setup health](reference.md#setup-health-checks)）。

閒置時間要依模型啟動需要多久來選：llama.cpp 的模型幾秒就就緒，大的 vLLM 模型可能要好幾分鐘，所以要給它一個遠比啟動時間長的閒置時間（預設的 30 分鐘就是）。休眠時它的記憶體可以給別人用：在共用的卡上可能被其他程式用掉，這時模型會在其他有空間的機器上啟動，或等待。

要在你自己的機器上檢查休眠和喚醒，執行 `scripts/accept_scale.py`（[檢查休眠、喚醒和自動副本數](#check-sleep-waking-and-automatic-replicas)）。

## 機器一直離線時

超過 30 秒（`AGENT_OFFLINE_SECONDS`）沒有收到機器的任何訊息，它就是 *offline*。從這時起：

1. **立刻：**閘道不再把請求送到它的副本。在其他機器上也有副本的部署，繼續由那些副本回應；沒有其他就緒副本的部署回應 503 `no_ready_replica`，並說明 *the machine is offline*（或移到它分流與備援的下一層）。只有在伺服器自己剛啟動時，每台機器在 agent 重新連線（幾秒內）之前都顯示離線，還沒連回來的機器會在那 30 秒內保留它的副本：它們的推論引擎在這段時間仍然會回應。
2. **10 分鐘之後**（`AGENT_OFFLINE_MOVE_SECONDS`，從最後一次心跳起算）：沒有固定在這台機器上的部署，它的每個副本會依部署自己的規則（分散到不同機器、記憶體足夠、依目前的估算）重新放到放得下的機器上。部署頁面會顯示 *Replica 0: moved: gpu-01 offline for 10 minutes; placing it on another machine (gpu-02 fits)*，接著是它被放到哪裡。這是同一個副本，絕不會多出一份：部署的副本數量不變。
   - **固定（pinned）**在這台機器上的部署，副本留在原地等它回來（*waiting for gpu-01 to come online (the deployment is pinned to it)*）。
   - **沒有其他機器放得下**時，副本也留下來等；之後某次檢查有機器放得下了，才會搬過去。
3. **機器回來時**，它的 agent 收到的工作清單裡已經沒有搬走的副本，就會停掉它們的推論引擎。留下來等的副本會重新開始服務。搬走的副本不會自己搬回來：要放回去，請修改部署的機器。

在 10 分鐘內回來的機器（重新開機、更新 agent、短暫斷線）什麼都不會被搬走；時間會從它下一次心跳重新起算。伺服器自己重新啟動後，每台機器在 agent 重新連線之前都會顯示離線，所以這 10 分鐘從伺服器啟動時才開始算。設定 `AGENT_OFFLINE_MOVE_SECONDS=0` 就永遠不搬移副本。

## 讓副本數跟著負載變化

有些時段很忙、有些時段很閒的部署，可以只在需要時多跑幾個副本（[自動副本數](concepts.md#automatic-replicas)）。除非你開啟它，否則它是關閉的，每個部署分開設定。

1. 在 **服務中** 打開部署，選 **編輯**（或部署一個新的），把 **副本** 設為 **依負載自動調整**。設定最少和最多（沒改時是 1 和 2；最多 16）。按 **儲存**：不會重新啟動任何東西。目前的副本數如果超出新的範圍，會立刻調整進範圍內（多一個或少幾個）。
   - 用腳本：`PATCH /api/deployments/{id}`，內容 `{"params": {"autoscale": true, "min_replicas": 1, "max_replicas": 4}}`（[參考](reference.md#automatic-replicas)）。
2. 把 *Concurrent requests* 設成一個副本同時應該處理的數量（recipe 的預設值是不錯的起點）：負載是拿它來比，沒改 **進階** 裡的 *每個副本的目標負載（%）* 時是 80%。
3. 看部署頁面：**副本** 底下會寫 *自動，1～4 個 · 目前 2 個*、負載和目標的比較、正在排空的副本，以及為什麼放不下多一個；它的事件會列出每個決定。

開始依賴它之前：

- **空間：**只會在現在放得下的地方加副本。在共用的卡上要留足夠的記憶體，或把部署固定在有空間的機器上。同一個部署的兩個副本能分開時會放在不同機器。
- **啟動需要時間：**新副本要就緒後才幫得上忙（llama.cpp 幾秒，vLLM 一分鐘以上）。這段時間請求在隊伍裡等，有雲端分層的金鑰也可能和以前一樣轉到雲端。
- **移除會等串流做完：**被移除的副本不再接新請求，正在處理的請求不管多長都會做完，最多 30 分鐘；之後還是會移除。
- 要回到固定數量，把 **副本** 設為 **固定數量**（用腳本：`{"params": {"autoscale": null}}` 加上 `replicas` 數字）；在你改數字之前，部署保留它現有的副本。

要在你自己的機器上看到負載增加副本、再排空移除，執行 `scripts/accept_scale.py`（[檢查休眠、喚醒和自動副本數](#check-sleep-waking-and-automatic-replicas)）。

## 在共用機器上限制 GPU

1. 開啟 **機器**，點進這台機器，選擇 **變更 GPU 存取**。
2. 只勾選 Forgeyard 可以使用的卡，例如第 2 和第 3 張，然後選擇 **儲存**。

從此之後：

- 不管部署要求什麼，Forgeyard 執行的任何東西都不會分配到其他卡；
- 其他卡會顯示 *not for Forgeyard*；
- 記憶體以每張允許使用的卡回報的**可用**量計算，所以其他程式在同一張卡上的使用量會被考慮進去。

正在使用中的卡不能從清單中移除：請先停止在它上面執行的東西。每次變更都會記錄在稽核紀錄裡，包含變更前後的內容。

如果要讓模型和其他程式共用同一張卡，部署時選擇 **GPU 共用** → **共用 VRAM**：這樣它只會保留估算的記憶體量，vLLM 也會被設定成只使用這麼多（請看 [vLLM 在共用的卡上無法啟動](troubleshooting.md#vllm-does-not-start-on-a-shared-card)）。

## 限制機器能執行什麼

機器可以拒絕擁有者沒選過的映像檔，不管伺服器要求什麼：就算伺服器或 admin 帳號被別人拿走，也沒辦法在這台機器上啟動任意映像檔。清單放在這台機器的 agent 設定裡，所以只有能改這台機器檔案的人才能改。

1. 在機器上的 `/etc/forgeyard/agent.toml`（或環境變數、命令列選項）設定：

   ```toml
   [workloads]
   allowed_images = ["docker.io/vllm/*", "ghcr.io/ggml-org/*"]
   ```

   每一項是寫出 registry 的完整映像檔名稱，`*` 代表一段路徑裡的任意字元，`**` 可跨多段；或是一個 digest（`sha256:` 加 64 個十六進位字元）。伺服器送來的名稱會依 Docker 的讀法解讀（`vllm/vllm-openai:v0.9.1` 就是 `docker.io/vllm/vllm-openai:v0.9.1`），所以樣式要寫完整。`docker.io/vllm/*` 涵蓋 `docker.io/vllm` 底下每個映像檔、任何 tag 或 digest；`docker.io/vllm/vllm-openai:*` 只涵蓋那一個映像檔。
2. 重新啟動 agent。`forgeyard agent config` 會顯示清單與它的來源；名稱寫得不完整（`vllm/*`）或清單是空的，agent 會拒絕啟動。

從此之後：

- 機器頁面會顯示 **限制** 與清單，凡是映像檔會被拒絕的部署和 workload 都不會放到這台機器上，原因寫在顯示放置原因的地方；
- 就算伺服器還是送來，agent 自己也會拒絕這樣的副本、下載與轉送：副本以失敗結束並附上原因，不會重試；
- 上傳或複製來的映像檔，只有檔案裡的映像檔 digest 在清單上才會載入（檔案裡的名稱證明不了什麼）。請列出映像檔的 Id（`docker images --no-trunc`）或檔案裡帶有的 repo digest。檔案必須是未壓縮或 gzip 壓縮的 `docker save` 或 `podman save`；
- 行程 workload（機器上的程式，不是映像檔）會被拒絕。要一起允許，加上 `allow_processes = true`。

沒有清單時一切照常執行。如果要讓機器只回報硬體、什麼都不執行，用 `--no-workloads`（`[workloads]` 底下 `enabled = false`）啟動 agent：它的頁面會顯示 **只回報硬體**。清單不會動到機器上已有的映像檔或已在執行的容器。

## 讓部署跑在指定的 GPU 上

1.7.0。GPU 存取決定 Forgeyard 在一台機器上可以用哪些卡；在這些卡裡由排程器選擇（binpack：還放得下的卡中最滿的那張）。如果要把某個部署放在你指定的卡上，例如為它空出來的一張卡，或是避開一張溫度偏高的卡：

1. 在 **部署模型**（或部署的 **變更** 頁面）選擇 **機器**。
2. 在 **<機器> 上的 GPU** 選擇 **只用這些 GPU**，再勾選卡片。這裡只會列出這台機器允許使用的卡，並顯示可用記憶體和誰在使用。
3. 估算會顯示它會放在哪裡。按 **部署**（或 **儲存**）。

每個副本需要幾張 GPU（**每個副本的 GPU 數**），就從選定的卡中取幾張。卡片以 UUID 記錄，重新開機後編號不同也不受影響。**自動**（預設）就是 1.7.0 之前的做法。

- 選定的卡放不下副本時（記憶體不夠，或卡上已經有獨占的副本），副本會等待並說明原因，結尾是 *(its GPU choice: #4 only)*。它不會自行改用其他卡。
- 選定的卡被移出 GPU 存取範圍，或機器不再回報這張卡時，部署頁面會說明是哪張卡、副本為什麼無法放置。請把卡加回來，或改選其他卡。
- 固定在某張卡上的部署，在那張卡故障時不會移走：把它的 GPU 改回 **自動**，就能在其他允許使用的卡上執行。
- 改選其他機器或不指定機器時，GPU 選擇會回到自動。

## 在機器上加裝或拆下 GPU

在機器上裝好 GPU（或拆下一張），而且主機的驅動程式列得出它（`nvidia-smi` 或 `amd-smi`）之後：

1. **重新建立 agent**：使用機器頁面上 **更新 agent** 的指令（[做法](#update-an-agent)）。agent 容器只有它建立時拿到的 GPU 裝置，所以之後才裝上的 GPU，要等容器重新建立才看得到；這個指令會傳入你執行它當下主機上的 GPU 裝置。用 install.sh 安裝或從原始碼執行的 agent，只要重新啟動就好。
2. **如果這台機器有 GPU 存取清單，就允許它**（[限制 GPU](#restrict-gpus-on-a-shared-machine)）：選 **變更 GPU 存取**，勾選新的卡。有清單的機器永遠不會自己使用新卡；沒有清單的機器則會馬上使用。

Forgeyard 會這樣告訴你（管理員可以在 **設定健康檢查** 看到，**機器** 和機器的頁面上也會顯示橫幅）：

- *gpu-01: the host has 9 NVIDIA GPUs but the agent sees 8*（`machine-gpus-hidden`）：從 1.5.4 起，agent 會清點主機 PCI 匯流排上的 GPU（容器也看得到完整的匯流排），再和它能使用的 GPU 比較，並列出每張看不到的卡的 PCI 位址。請照第 1 步重新建立 agent。不是給 Forgeyard 用的 GPU（例如桌上型 CPU 的內建顯示晶片），把這項暫停提醒即可。一張 GPU 都看不到的 agent（例如 GPU 主機上只用 CPU 的 agent），或刻意只給部分 GPU 的 agent（`--gpus "device=0,2"`、`NVIDIA_VISIBLE_DEVICES=0,1`），不會收到警告：機器的 **GPU 存取** 區塊會寫 *這個 agent 一張都沒有使用*，或 *只能使用 8 張中的 2 張*。
- *New GPU on gpu-01: allow GPU #8?*（`machine-gpu-not-allowed`）；沒有 GPU 存取清單時則是 *New GPU on gpu-01 is in use*（`machine-gpu-added`，備註）。
- *gpu-01 no longer reports GPU #3*（`machine-gpu-removed`），並列出原本放在那張卡上的部署。Forgeyard 不會因為 GPU 不見了就搬動副本：副本會留在原來的位置。請重新啟動那些部署（先停止再啟動，或修改它們），放置時就會選這台機器現有的 GPU，或改放到另一台機器。

這些提醒會在變更後保留 7 天。卡是用它的 UUID 辨識的（AMD 的卡用 PCI 位址），不是用編號：換掉一張卡會算成拆下一張、加裝一張，編號改變則不算變更。agent 完全讀不到它的 GPU 時（驅動程式出錯，或容器失去裝置存取權），不會把任何卡算成已拆下。每次變更都會記錄在稽核紀錄裡，動作是 `node.gpus_changed`，包含每張卡的型號和記憶體；機器頁面的 **GPU 存取** 底下也會列出最近的變更。

## 加入其他人

管理員在 **使用者**：

1. **新增使用者**：一個 **使用者名稱** 和 **角色**（`user`、`operator` 或 `admin`；請見[角色](concepts.md#roles)）。選 **建立並取得連結**。
2. 把一次性連結傳給對方。它用來設定對方的密碼，只能用一次，72 小時後失效。你永遠看不到對方的密碼。

之後在同一份清單上：**密碼連結** 會給忘記密碼的人一個新連結（24 小時）；**登出** 會結束對方所有的工作階段；**停用** 讓對方無法登入，他的 API 金鑰也會失效；**刪除** 會刪除對方。擁有者不能被停用、降級或刪除，擁有者的密碼連結也只有擁有者本人能取得（[擁有者忘記密碼時](#if-the-owner-loses-the-password)）。

如果要讓別人自己申請帳號，請以 `REGISTRATION=approval` 啟動伺服器。登入頁就會提供申請帳號的連結，申請會在 **使用者** 等待，直到管理員選 **核准** 或 **拒絕**。

## 和團隊共用模型

團隊（1.6.1）讓一群人共用 API 金鑰、部署和雲端預算，而且建立共用金鑰的人離開後，金鑰仍然可以使用。請見[團隊](concepts.md#teams)。

1. **建立團隊**（管理員）：**團隊** → **新增團隊**，填**名稱**（和使用者名稱一樣的規則，用在連結和 API 裡）和**顯示名稱**。
2. **加入成員**：在團隊的頁面按**加入**。管理員從帳號中挑選**成員**（輸入使用者名稱或電子郵件的一部分，再點選；已經在團隊裡的人不會列出），並選**管理者**、**操作員**或**成員**；團隊的管理者輸入**使用者名稱**，加入的人都是成員。操作員（1.7.1）可以替團隊部署；管理者能做操作員能做的事，還能管理成員和金鑰。
3. **為團隊建立金鑰**（團隊的管理者或管理員）：在團隊的頁面按**建立團隊金鑰**，或在 **API 金鑰** → **新增金鑰** 把**屬於**設成這個團隊。這把金鑰的請求算在團隊上，建立它的人被停用或刪除後仍然可以使用。要撤銷請到 **API 金鑰**頁。
4. **把機器分給團隊**（管理員，1.7.1）：在團隊的頁面按 **機器** → **加入機器**，或在機器的頁面用 **團隊**。團隊的操作員和管理者看得到這些機器、可以在上面部署，團隊的部署也只會放在這些機器上。一台機器可以屬於好幾個團隊；不屬於任何團隊的機器是共用機器，每位操作員都看得到、用得到。不是操作員的人看不到任何機器。機器的團隊變更時，已經在上面執行的不受影響。
5. **讓團隊擁有部署**（管理員和團隊的操作員）：部署時選**團隊**，或在部署的**變更**頁選。團隊的操作員和管理者可以部署、停止、啟動、變更（包括推論引擎的版本和額外參數）和刪除這些部署。
6. **設定團隊雲端預算**（管理員）：**變更團隊** → **每月雲端預算（美元）**。用團隊金鑰送出的請求會像金鑰雲端預算一樣先預留。
7. **查看用量**：**用量** → **團隊**（團隊的管理者和管理員）。管理員選**所有人**時可以依**團隊**分組。

透過 API：`POST /api/teams`、`PUT /api/teams/{name}/members/{username}` 加上 `{"role": "member"}`（或 `"operator"`、`"manager"`）、`PUT /api/machines/{id}/teams` 加上 `{"teams": ["<name>"]}`，以及 `POST /api/keys` 加上 `"team": "<name>"`（[透過 API 管理團隊](reference.md#teams-through-the-api)）。

要刪除團隊，請先撤銷它還能用的金鑰，並移走或刪除它的部署：在那之前，**刪除團隊**會回應 `team_has_keys` 或 `team_has_deployments`。

## 查看誰占用了 GPU

GPU 時數（1.6.1）顯示哪些部署、團隊和機器占用了顯示卡，以及它們有沒有在用。計算方式請見 [GPU 時數](concepts.md#gpu-hours)。

1. 打開 **用量** → **GPU 時數**（管理員和操作員；團隊的管理者看得到自己團隊的）。
2. 選擇期間（**今天**、**7 天**、**30 天**）和分組方式：**部署**、**團隊**、**機器** 或 **GPU 型號**。管理員和操作員可以選 **所有部署** 或某一個團隊。
3. 看表格：**GPU 時數**（取到小數一位）、占這段期間總數的 **占比**，以及 **忙碌比例**：這段時間中正在處理請求的部分。GPU 時數多、忙碌比例低的部署，代表它占著很少用到的顯示卡：可以開啟[閒置時休眠](#let-a-deployment-sleep-when-nobody-uses-it)，或讓它共用顯示卡。
4. 部署的頁面上，**GPU 時數** 和 **忙碌比例** 顯示的是本月的數字。

要做儀表板的話，`/metrics` 有 `forgeyard_gpu_seconds_total{deployment, gpu_model}`（[指標](reference.md#metrics)）。伺服器停止運作的期間不計算。

## 送出批次

1.6.6：批次可以一次執行很多請求（評測、替一批文件產生 embedding、每晚的摘要工作），只用部署在即時請求之外空出來的位置。程式用 API 金鑰透過 OpenAI 的 Batch API 送出，主控台可以看進度。完整規則請看[批次](reference.md#batches)。

1. 把請求寫進 JSONL 檔，一行一個：`{"custom_id": "q-1", "method": "POST", "url": "/v1/chat/completions",
   "body": {"model": "<對外名稱>", "messages": [...]}}`。每一行都要用同一個端點和模型。
2. 用 `purpose=batch` 上傳，再建立批次，例如用 OpenAI 的 Python SDK：
   `client.files.create(file=open("requests.jsonl", "rb"), purpose="batch")`，接著
   `client.batches.create(input_file_id=f.id, endpoint="/v1/chat/completions", completion_window="24h")`。
3. 打開**用量 → 批次**。每一列會顯示狀態、已經做完幾行；執行中的批次還會顯示速度（最近 5 分鐘每分鐘幾行）和照這個速度預計何時完成。點進批次可以看各行的狀況（已回答、失敗、還沒執行）、輸入檔的問題和結果。管理員設定的執行時段還沒開始時，還有行要執行的批次會顯示**等待執行時段**和時段開始的時間（依時段的時區；和你的時區不同時，也會換算成你這邊的時間）。
4. 批次結束後，在輸出檔（回答）和錯誤檔（沒拿到回答的行）旁邊按**下載**。只有建立批次的 API 金鑰的擁有者可以下載，因為檔案裡有提示詞和回答。管理員和團隊管理者看得到批次，但看不到內容。團隊金鑰的結果請用那把金鑰透過 `/v1/files` 讀取。
5. 按**取消批次**可以停止：正在執行的行會做完，不再開始新的一行，剩下的寫進錯誤檔。
6. **在請求紀錄查看它的請求**會在**用量 → 請求紀錄**列出這個批次的各行（篩選條件**批次**）；**用量**可以把即時請求和批次請求分開看（依**來源**分組或拆分）。

管理員可以在同一頁的**批次設定**調整：批次檔案保留幾天、批次檔案的儲存空間、批次最長可以要求多久的完成期限，以及批次在哪些時段可以開始執行（**批次什麼時候開始執行**：**隨時**，或**指定時段**：可以用常用時段一鍵設定，例如**晚上 20:00–08:00**，也可以用 24 小時制的時、分選單調整，分鐘以 15 分鐘為單位，並從清單選時區（最上面是你的瀏覽器時區和 UTC，其他依地區分組，並標出和 UTC 的時差）；下方會用一句話說明設定的時段）。部署的**批次同時執行上限**（在進階設定裡）可以限制它同時執行的批次行數，設成 0 就不執行批次。**批次逾時結束**警示（預設關閉，在**通知**頁面）會在批次來不及做完時通知管理員。

## 找出某一個請求

請求紀錄（1.6.3）為經由閘道和試用區送出的每個請求各保留一列，預設保留 7 天：是哪把金鑰送的、在哪裡處理、結果如何。會保留什麼、絕不保留什麼，請見[請求紀錄](concepts.md#the-request-log)。

1. 請對方提供回應裡的 `X-Request-Id`（`/v1` 的每個回應都有，錯誤也不例外），或是時間和使用的金鑰。用 curl 時加上 `curl -i` 就看得到；OpenAI Python SDK 會把它放在每個回應和錯誤的 `_request_id`。
2. 打開 **用量 → 請求紀錄**。把 ID 貼到 **用請求 ID 尋找**，選 **尋找**：那一列會展開所有欄位：金鑰、團隊和使用者、要求的模型、回應的部署、機器和副本或供應商模型、哪一層以及為什麼溢出、狀態碼和 Forgeyard 的錯誤代碼、token 數、耗時和內容大小。你找得到自己的請求和你管理的團隊的請求；管理員找得到任何人的。
3. 沒有 ID 的話就用篩選：**期間**、**API 金鑰**、**使用者**（管理員選 **所有人** 時，或選了某個團隊時）、**模型**、**部署**、**機器**、**狀態**（**錯誤** 代表 400 以上）和 **錯誤代碼**，再選 **套用**。最新的排在最上面；**較舊的請求** 會載入更多。**詳細資料** 會顯示一列的所有欄位。
4. API 金鑰、部署的頁面、機器的頁面和團隊的金鑰上都有 **最近的請求**，會帶著對應的篩選打開這個頁面。篩選條件就在網址裡，所以把連結傳給有權查看的人，對方看到的也是同樣的紀錄。
5. **下載 CSV** 或 **下載 JSON Lines** 會把目前篩選出的紀錄存成檔案，最新的在前面，最多 100,000 列。兩種檔案的欄位相同（[請求紀錄](reference.md#the-request-log)）。每次下載都會以 `request_log.downloaded` 記入稽核紀錄，連同篩選條件和列數。

管理員按頁面標題旁的 **設定**，在 **請求紀錄設定** 修改：關閉請求紀錄、保留 1 到 365 天，以及保留用戶端位址（預設關閉，因為這是個人資料）。每次變更都會記入稽核紀錄。資料庫跟不上而有請求沒記錄下來時，頁面上會有一行說明；這些請求都有得到回應，也都計入了用量。

## 開啟雙重驗證

開啟雙重驗證（1.6.0）後，登入時除了密碼，還要輸入手機上驗證器 App 顯示的 6 位數驗證碼，所以就算別人知道你的密碼，也登不進來。任何支援 TOTP 的 App 都可以：Google Authenticator、Microsoft Authenticator、1Password、Bitwarden、Aegis 等等。

1. 打開 **我的帳號**（右上角你的名稱），在 **雙重驗證** 底下選 **加入驗證器 App**。
2. 用 App 掃描 QR 碼。沒辦法掃描時，改在 App 裡輸入 **設定金鑰**（依時間產生、6 位數、每 30 秒更新）。
3. 輸入 **App 顯示的驗證碼**，想要的話取個 **名稱**（例如「公司手機」），輸入你的密碼，然後選 **開啟雙重驗證**。驗證碼正確之前什麼都不會儲存，所以金鑰打錯也不會有任何影響。
4. 把畫面上的 **10 組備用碼** 存好，不要和密碼放在一起（可以 **下載成文字檔** 或複製）。它們只會顯示這一次。手機遺失或不在身邊時，每一組都能代替驗證碼登入一次。

之後 **登入** 時，輸入密碼後還會要求驗證碼。選 **手機不在身邊？改用備用碼** 就能改輸入備用碼。一次登入會等驗證碼 5 分鐘，最多可以錯 5 次，之後請重新登入。驗證碼輸入錯誤和密碼錯誤一樣會被計算，錯太多次時，下一次嘗試要等一下。每組驗證碼只能用一次：已經用來登入過的驗證碼會被拒絕，請等下一組。

在 **我的帳號** 裡也可以：

- **再加入一個驗證器**（最多 5 個），例如第二支手機。要用你的密碼，或已在使用的驗證器顯示的驗證碼確認。
- **產生新的備用碼**：一組新的 10 個備用碼，舊的會失效。剩下不多時就這樣做。
- **移除** 驗證器。移除最後一個時，雙重驗證會關閉，備用碼也會一起失效。

這兩個操作都會再要求你的密碼，或 App 目前顯示的驗證碼。下載加密金鑰的備份時也會要求驗證碼。

管理員可以在 **使用者** 頁面看到誰開啟了雙重驗證，**設定健康檢查** 也會列出還沒開啟的管理員。

### 要求所有人開啟雙重驗證

雙重驗證預設由每個人自己決定。管理員可以要求開啟（1.6.0）：在 **使用者 → 登入方式** 分頁的 **雙重驗證** 底下，選擇哪些人必須開啟，以及 **寬限期**，然後按 **儲存**。

- **不強制**（預設）：對任何人都沒有影響。
- **管理員必須開啟**：所有管理員，包括擁有者。
- **所有人都必須開啟**：所有帳號。

寬限期（沒改的話是 7 天，可設 0 到 90 天）從你開啟這項設定的時間起算；如果帳號是之後才建立的，就從建立帳號的時間起算。從「管理員」改成「所有人」時，其他人會拿到完整的寬限期，管理員的期限則維持不變。

- **寬限期內**，還沒有驗證器的人照常登入，畫面上會有一則提醒，寫著還剩幾天，並附上前往 **我的帳號** 的連結。
- **寬限期過後**，他們還是能用密碼登入，但只會看到 **請先開啟雙重驗證**：只能加入驗證器 App（步驟如上）或登出，其他都不能做。主控台的 API 對其他所有請求（包括 Playground）都會回應 `403`，代碼是 `mfa_enrolment_required`。加入驗證器之後，一切會立刻恢復。
- **API 金鑰不受影響**：不論這項設定怎麼選，呼叫 `/v1` 的程式都照常運作。要停用某人的金鑰，請在 **使用者** 停用他的帳號。
- **沒有人會因此被鎖在外面**，擁有者也一樣：密碼一定能登入，加入驗證器的頁面也一定打得開。

在 **使用者** 頁面，還沒加入的人旁邊會顯示雙重驗證的期限；**設定健康檢查** 會列出還在寬限期內和已經逾期的人數。要求管理員開啟後，沒有開啟雙重驗證的管理員在那裡會變成警告。每次變更這項設定都會記錄在 **稽核紀錄**（`mfa_policy.changed`）。

### 驗證器和備用碼都遺失時

請找管理員：在 **使用者** 頁面選 **重設雙重驗證**，會移除你的驗證器和備用碼，並結束你的工作階段；之後你只用密碼登入，可以再重新加入驗證器（如果你的帳號必須開啟雙重驗證，就要馬上加入）。在那裡不能重設自己的雙重驗證，擁有者的也只有擁有者本人能變更，所以擁有者一定要把備用碼存在安全的地方。

**擁有者，或沒有其他管理員可以求助的管理員**，請在伺服器主機上（伺服器資料所在的地方）重設：

```bash
uv run --no-sync python -m forgeyard users reset-mfa <username>              # a server run from the source
docker exec <server container> python -m forgeyard users reset-mfa <username>   # the Docker image
```

它會移除這個帳號的驗證器和備用碼，並結束它的工作階段；**稽核紀錄** 會記下一筆 `user.mfa_reset`，執行者是 `cli`。伺服器執行中也能用，它和伺服器使用同一個 `DATA_DIR`（或 `DATABASE_URL`），不需要加密金鑰。任何能在伺服器主機上開 shell 的人都能這麼做，所以這台主機和它的資料目錄一樣，只能交給負責維運 Forgeyard 的人。

### 擁有者忘記密碼時

其他管理員不能替擁有者取得密碼連結，只有擁有者本人可以（1.6.5）。忘記密碼的擁有者可以在伺服器主機上取得連結：

```bash
uv run --no-sync python -m forgeyard users password-link <username>              # a server run from the source
docker exec <server container> python -m forgeyard users password-link <username>   # the Docker image
```

它會印出一個只能用一次、24 小時內有效的連結，和 **使用者** 頁面給的一樣。用它設定密碼後，這個帳號的工作階段都會結束，**稽核紀錄** 會記下一筆 `user.password_link_issued`，執行者是 `cli`。任何帳號都能用，和 `reset-mfa` 一樣，它信任的是伺服器主機上的 shell。

如果伺服器的加密金鑰永久遺失，[`secrets reset`](#back-up-and-restore) 會移除所有驗證器，因為它已經讀不到它們了。

## 用單一登入（OIDC）登入

大家可以透過貴單位的身分提供者，用 OpenID Connect 登入（1.6.0）：Keycloak、Authentik、Microsoft Entra ID、Google，或任何有公布探索文件（discovery document）的身分提供者。一台伺服器設定一個身分提供者。有密碼的人仍然可以用密碼登入。

登入使用授權碼流程，並搭配 PKCE、`state` 和 `nonce`。Forgeyard 只接受這樣的 ID 權杖：用 RS256 或 ES256 簽署、簽署的金鑰是身分提供者公布的、發給它自己的用戶端 ID、來自你設定的簽發者，而且還沒過期。

### 在身分提供者註冊 Forgeyard

每個身分提供者都會要你填 **重新導向 URI**。請從 **使用者 → 登入方式 → 單一登入（OIDC）** 複製：它是 `PUBLIC_URL` 後面加上 `/sso/callback`，例如 `https://forgeyard.example.com:7860/sso/callback`。請設定 `PUBLIC_URL`（[網路與位址](reference.md#network-and-addresses)），這個網址才不會跟著別人輸入的位址變動。

- **Keycloak**：在 realm 裡選 **Clients → Create client**，類型選 *OpenID Connect*，開啟 **Client authentication**，只勾 **Standard flow**，**Valid redirect URIs** 填重新導向 URI。用戶端密鑰在它的 **Credentials** 分頁。簽發者是 `https://<主機>/realms/<realm>`。如果要依群組決定角色，請在這個用戶端專用的 scope 加一個 *Group Membership* mapper，權杖宣告名稱填 `groups`，並關閉 **Full group path**。
- **Authentik**：選 **Applications → Providers → Create**，類型 *OAuth2/OpenID Provider*，用戶端類型 *Confidential*，重新導向 URI 設為完全相符（strict），再建立一個使用它的 application。簽發者是 `https://<主機>/application/o/<application slug>/`（結尾有斜線，和 Authentik 公布的寫法一樣）。
- **Microsoft Entra ID**：選 **App registrations → New registration**，選 *Accounts in this organizational directory only*，平台選 *Web* 並填入重新導向 URI；再到 **Certificates & secrets** 建立用戶端密鑰。簽發者是 `https://login.microsoftonline.com/<租用戶 ID>/v2.0`。要依角色對應時，請定義並指派 app roles（會出現在 `roles` 宣告）。`groups` 宣告也可以用，但一個人屬於超過 200 個群組時，Entra 不會把它放進權杖。Entra 不會驗證使用者自己在個人資料填的電子郵件地址：新帳號請維持等待核准，或只在單一租用戶的 app 上使用允許的網域。
- **Google**：在 Google Cloud 主控台選 **APIs & Services → Credentials → Create credentials → OAuth client ID**，類型選 *Web application*，在 **Authorized redirect URIs** 填入重新導向 URI。簽發者是 `https://accounts.google.com`。Google 不接受直接用 IP 位址的重新導向 URI（`https://192.168.1.20:7860/…`），除了 `localhost` 之外也不接受純 `http://`，所以伺服器必須用 DNS 名稱、透過 HTTPS 連線（用你自己的憑證，或在前面放一台 proxy）。任何有 Google 帳號的人都能在 Google 登入，所以請設定 **允許的電子郵件網域**。Google 不會送群組資訊，角色請在 **使用者** 頁面設定。

### 在 Forgeyard 設定

在 **使用者 → 登入方式** 分頁的 **單一登入（OIDC）** 底下（限管理員）：

1. **名稱**：登入頁會顯示「使用 <名稱> 登入」。
2. **簽發者 URL**，然後按 **檢查**：Forgeyard 會讀取身分提供者的探索文件，並告訴你找到了什麼。
3. **用戶端 ID** 和 **用戶端密鑰**。密鑰會用伺服器的密鑰加密，之後不會再顯示；欄位留空就會保留原本的密鑰。如果是公開用戶端（只靠 PKCE），請勾選 **不使用用戶端密鑰**。
4. **範圍（scopes）**：預設是 `openid email profile`。如果你的身分提供者需要額外的範圍，才會把群組或角色放進 ID 權杖，請加上去。
5. **有新的人登入時**：*等管理員核准*（預設），或 *直接建立可用的帳號*，後者至少要設定一個 **允許的電子郵件網域**。
6. 視需要設定 **由身分提供者決定角色**（見下方），然後勾選 **開啟單一登入** 並按 **儲存**。在開啟狀態下儲存時，會再讀一次探索文件，無法使用的身分提供者會被拒絕。

之後登入頁的密碼表單下方會出現 **使用 <名稱> 登入**。如果身分提供者在你的內部網路，憑證是自家 CA 簽發的，請設定 `SSO_CA_FILE`（[帳號與登入](reference.md#accounts-and-sign-in)）：它是在系統的 CA 之外另外信任的 CA，所以憑證由公司 CA 簽發的身分提供者也能使用。伺服器呼叫身分提供者（探索文件、金鑰和權杖端點）時一律直接連線，不會經過 `EGRESS_PROXY`：伺服器必須能自己連到身分提供者。按 **移除** 會刪除身分提供者和所有連結到它的帳號連結；帳號本身會保留，沒有密碼的帳號之後需要管理員在 **使用者** 頁面給設定密碼的連結。

### 誰能登入、拿到什麼角色

- **帳號是依身分提供者的簽發者和主體（subject）找到的，絕不依電子郵件。** 就算某人在身分提供者的電子郵件和現有的人一樣，也進不了那個人的帳號，而是會拿到一個新帳號。
- **伺服器還不認識的人** 會拿到一個新帳號，名稱取自他的 `preferred_username`（或電子郵件 @ 前面的部分）。設定為 *等管理員核准* 時，帳號會在 **使用者** 頁面等待 **核准** 或 **拒絕**，登入頁也會這樣告訴他；設定為 *直接建立可用的帳號* 時，他會直接登入。設定了 **允許的電子郵件網域** 時，兩種情況下網域以外的人都拿不到帳號，身分提供者標示為未驗證的地址也會被拒絕。
- **現有的帳號由本人連結**：在 **我的帳號** 的 **單一登入** 底下，輸入你的密碼（或驗證器 App 上的驗證碼），再選 **連結 <名稱>**；身分提供者會再要你輸入一次密碼。只要你還有密碼可以登入，就能 **取消連結**。
- **停用的帳號不能登入**，透過身分提供者也一樣。
- **由身分提供者決定角色**：填寫 **角色宣告**（例如 `groups` 或 `roles`），以及對應到每個角色的值。每次登入時，這個人會拿到他的值所對應的最高角色；都沒有對應到就是 *使用者*；權杖裡沒有這個宣告時，角色維持不變。擁有者的角色永遠不會改變。沒有設定對應時，角色只在 **使用者** 頁面設定。

### 雙重驗證與密碼

- 透過身分提供者登入的工作階段，不會被要求 Forgeyard 的雙重驗證，即使已經要求所有人開啟（[要求所有人開啟雙重驗證](#require-two-factor-for-everyone)）：請在身分提供者那裡開啟雙重驗證。同一個人改用密碼登入時，仍然會被要求。
- 透過身分提供者建立的帳號 **沒有密碼**。在 Forgeyard 要求再輸入一次密碼的地方（下載密鑰備份、加入驗證器 App），這種帳號請選 **用 <名稱> 重新登入**：身分提供者會再要求輸入一次密碼（`max_age=0`，Google 以外還會加上 `prompt=login`），之後 5 分鐘內就等同輸入過密碼。也可以改用驗證器 App 上的驗證碼。
- **API 金鑰** 和身分提供者沒有綁在一起：有人離職、在身分提供者那裡被移除後，他的金鑰仍然能用，直到管理員在 **使用者** 頁面停用他的帳號（停用後金鑰會立刻失效）。

每一次透過身分提供者登入都會記錄在 **稽核紀錄**，動作是 `auth.sso_login`；被拒絕的則是 `auth.sso_login_failed`，並附上原因（例如 `state_invalid`、`token_invalid:nonce`、`pending_approval`、`account_disabled`、`domain_not_allowed`）。新帳號記為 `user.registered`（via `sso`），連結記為 `user.identity_linked` 和 `user.identity_unlinked`，管理員的變更記為 `idp.created`、`idp.changed`（絕不包含密鑰）和 `idp.deleted`。

## 使用繁體中文的主控台

主控台提供英文和繁體中文（1.5.1）。瀏覽器第一次開啟它時，會跟著瀏覽器的語言：任何中文設定都會顯示繁體中文，其他語言則顯示英文。要切換時，打開帳號選單（右上角你的名稱），在**語言**底下選 **English** 或 **繁體中文**；在手機上，同樣的切換在選單的最後面。還沒登入時，登入畫面右上角也有同樣的切換。頁面會立刻切換，不需要重新載入。

- 這個選擇存在**這個瀏覽器**裡，而不是你的帳號：換一個瀏覽器或電腦，會再從那邊的語言開始。伺服器上什麼都不會儲存，API 用戶端和腳本也不受影響。
- 它**也是使用指南的語言**：指南頁面上方的語言連結和主控台的切換，設定的是同一個選擇，主控台裡的說明連結也會用這個語言開啟指南。
- 數字、大小、時間和日期會跟著語言顯示（*41 秒前*、*2026年11月23日*）。
- 伺服器的訊息仍然以英文撰寫。主控台會依代碼翻譯常見的訊息（例如 `model_waking`、`cannot_wake`、`budget_exhausted`），並以中文說明每一則**設定健康檢查**項目的種類，底下附上伺服器的原文（裡面有機器和模型的名稱）。和雙重驗證有關的兩則提醒（1.6.0）則會依伺服器一併送來的名稱、人數和日期，完整以中文顯示。沒有翻譯的訊息會照伺服器送來的內容顯示。
- 每個頁面都有翻譯：外框（選單、登入、開始使用和設定健康檢查）、**機器**、**服務中**、**模型**、**雲端**、**試用區**、**API 金鑰**、**用量**、**使用者**、**稽核紀錄**、你的帳號，以及**信任這台伺服器**。你自己取的名稱（機器、模型、金鑰）、推論引擎和 agent 印出的內容，以及 API 本身，都維持原樣。

## 使用自己的憑證或反向代理

**使用自己的憑證**（公司的 CA，或真實網域的公開憑證）。在伺服器的 `.env` 裡設定：

```bash
TLS_CERT_FILE=/etc/forgeyard/tls/fullchain.pem
TLS_KEY_FILE=/etc/forgeyard/tls/privkey.pem
TLS_CA_FILE=/etc/forgeyard/tls/company-ca.pem
```

`TLS_CA_FILE` 是簽發這張憑證的 CA；agent 會改為釘選這個 CA，**信任這台伺服器** 也會提供它。如果是公開信任的憑證，就不要設定這一項：這樣加入指令不會帶指紋，agent 會使用系統的信任存放區。伺服器每 12 小時檢查一次這些檔案，憑證更新後不需重新啟動就會換用新的；想立刻換用就重新啟動伺服器。

**放在已經處理 HTTPS 的反向代理後面**（nginx、Caddy）：

```bash
TLS=off
HOST=127.0.0.1
PUBLIC_URL=https://forge.example.com
TRUSTED_PROXIES=127.0.0.1
```

代理必須轉送 WebSocket（agent 會用到），不能緩衝串流回應，而且要允許長時間讀取（600 秒）和大型上傳（32 MB，給音訊檔用）。nginx：

```nginx
server {
    listen 443 ssl;
    server_name forge.example.com;
    ssl_certificate     /etc/letsencrypt/live/forge.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/forge.example.com/privkey.pem;
    client_max_body_size 32m;

    location / {
        proxy_pass http://127.0.0.1:7860;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_buffering off;
        proxy_read_timeout 600s;
    }
}

map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}
```

Caddy（它會自己取得並更新憑證）：

```caddyfile
forge.example.com {
    request_body {
        max_size 32MB
    }
    reverse_proxy 127.0.0.1:7860 {
        flush_interval -1
        transport http {
            read_timeout 600s
        }
    }
}
```

用 Forgeyard 自己的 CA 加入的 agent，需要切換到新憑證一次，憑據會保留：

```bash
sudo forgeyard agent trust --server https://forge.example.com
```

（如果是公司的 CA，請加上 `--ca-file company-ca.pem`），然後執行 `sudo systemctl restart forgeyard-agent`。

**前面是有自己憑證的 proxy，後面仍是 Forgeyard 的 CA**（Cloudflare、ngrok、負載平衡器）：proxy 用自己的憑證處理 TLS，伺服器則保留自己 CA 簽發的憑證。從 1.7.0 起，伺服器會連到 join 指令裡的位址（`PUBLIC_URL`，或開啟這個頁面時用的位址），檢查拿到的憑證是誰簽發的，最多每 10 分鐘檢查一次。如果不是伺服器的 CA 簽發的，指令就不帶 CA 指紋，加入機器的對話框會寫出提供這個位址的憑證簽發者，設定健康檢查也會出現 `proxy-certificate`：agent 改用系統內建的信任憑證檢查伺服器，而系統認得 proxy 的公開憑證。伺服器連不到那個位址時，指令照樣帶指紋。

在這之前用指紋加入的 agent，經過 proxy 時會一直拒絕伺服器，它的 log 會寫出憑證的簽發者。請不帶指紋、用新的狀態目錄重新加入（Docker：刪除容器和它的 `forgeyard-agent` volume，再執行機器頁的指令）。經由不經過 proxy 的位址（例如 VPN 位址）連到伺服器的 agent，會保留指紋。

## 用 Docker 執行伺服器

每個版本也會發布伺服器映像檔：`docker.io/tonyhuang1101/forgeyard`，支援 linux/amd64 和 linux/arm64。只需要 Docker，不需要原始碼、uv 或 Node。伺服器以無特權帳號（uid 10001）執行，所有要保存的資料都放在掛載於 `/data` 的 volume 裡：

```bash
sudo docker run -d --name forgeyard --restart always --hostname forgeyard \
  -p 7860:7860 \
  -v forgeyard-data:/data \
  -e PUBLIC_URL=https://192.168.1.20:7860 \
  docker.io/tonyhuang1101/forgeyard:1.7.2
sudo docker logs forgeyard
```

紀錄的內容和[快速入門](quick-start.md#1-install-the-server)裡的一樣，包含一次性的設定權杖（setup token）；接著照[建立擁有者並信任 CA](quick-start.md#2-create-the-owner-and-trust-the-ca)繼續。之後要再看一次權杖：`sudo docker logs forgeyard 2>&1 | grep -A 2 "setup token"`。

- **`PUBLIC_URL`**：大家和 agent 使用的位址，連接埠要是你對外公開的那個。伺服器在容器裡只看得到容器自己的位址，所以主機的位址要靠這個設定才會寫進伺服器憑證和 **機器** 頁面上的指令。要加更多名稱或位址：`-e TLS_EXTRA_NAMES=forge.example.com,192.168.1.21`。
- **`-p 7860:7860`**：映像檔在容器所有位址的 7860 連接埠上監聽（`HOST=0.0.0.0`）。想對外公開別的連接埠也可以，例如 `-p 443:7860` 搭配 `PUBLIC_URL=https://192.168.1.20`。
- **`--hostname forgeyard`**：固定主機名稱。沒有它的話，每個新容器的主機名稱都不同，伺服器憑證會在啟動時重新產生。這沒有害處（瀏覽器和 agent 信任的是 CA，不是憑證），只是紀錄比較多。
- **volume** 裡有資料庫、`secret.key`、`secrets.json` 和 `tls/`：升級時要保留。也可以改用主機上的資料夾，擁有者要是 uid 10001：`sudo install -d -o 10001 -g 10001 -m 700 /srv/forgeyard-data`，再用 `-v /srv/forgeyard-data:/data`。
- **其他設定**都用 `-e` 指定（[伺服器設定](reference.md#server-settings)），或用 `--env-file` 搭配 `.env` 檔。`ADMIN_USERNAME` 和 `ADMIN_PASSWORD` 會在第一次啟動時直接建立擁有者，不必用設定權杖。要用 PostgreSQL 就設定 `DATABASE_URL`：映像檔裡已經有驅動程式。
- **健康檢查**：映像檔內建健康檢查，`/api/health` 有回應後，`docker ps` 就會顯示 `healthy`。它透過容器自己的 loopback 詢問，而且不檢查憑證：這個請求不會離開容器，也不帶任何機密。

**備份** volume。先停止伺服器，資料庫的副本才會一致：

```bash
sudo docker stop forgeyard
sudo docker run --rm --user 0 -v forgeyard-data:/data:ro -v "$PWD":/backup \
  docker.io/tonyhuang1101/forgeyard:1.7.2 tar czf /backup/forgeyard-data.tar.gz -C /data .
sudo docker start forgeyard
```

用同一個映像檔還原到新的空 volume（tar 以 root 執行，所以檔案會保留原本的擁有者，也就是伺服器的帳號）：

```bash
sudo docker run --rm --user 0 -v forgeyard-data:/data -v "$PWD":/backup \
  docker.io/tonyhuang1101/forgeyard:1.7.2 tar xzf /backup/forgeyard-data.tar.gz -C /data
```

在原本的伺服器旁邊執行的還原複本，請加上 `-e FORGEYARD_NOTIFY=off`，否則它會送出原本伺服器的警示和心跳偵測（[原因](notifications.md#copies-of-a-server)）。

和所有備份一樣，`secret.key` 要和資料庫分開保存（[原因](#back-up-and-restore)）。

**升級**靠 tag。先備份，再拉取新版本，用它執行同一個指令；volume 會保留所有資料，資料庫的變更會在啟動時執行：

```bash
sudo docker pull docker.io/tonyhuang1101/forgeyard:1.7.2
sudo docker rm -f forgeyard
sudo docker run -d --name forgeyard --restart always --hostname forgeyard \
  -p 7860:7860 \
  -v forgeyard-data:/data \
  -e PUBLIC_URL=https://192.168.1.20:7860 \
  docker.io/tonyhuang1101/forgeyard:1.7.2
```

`1.6.5` 就是那個版本；`1.6` 會跟著它最新的修補版本；`latest` 則是最新的正式版本。建議指定完整版本：agent 的指令使用伺服器的版本，所以升級伺服器後要接著升級 agent（[做法](#upgrade-the-server-and-the-agents)）。

**釘選 digest**：當某個 tag 絕對不能在你不知情時改變。先查出 digest：

```bash
sudo docker buildx imagetools inspect docker.io/tonyhuang1101/forgeyard:1.7.2
```

輸出裡有一行 `Digest: sha256:…`：改用 `docker.io/tonyhuang1101/forgeyard@sha256:…` 取代 tag。agent 的部分，在伺服器上設定 `AGENT_IMAGE=docker.io/tonyhuang1101/forgeyard-agent@sha256:…`：**機器** 就會在每台 agent 的指令裡使用這個 digest。每個映像檔也附有建置來源證明（provenance）和 SBOM（`docker buildx imagetools inspect --format '{{ json .SBOM }}' …`）。從 1.7.1 起每個映像檔都有簽章，執行前可以用 `cosign verify` 檢查（指令見 [SECURITY.md](https://github.com/xianhong1208/forgeyard/blob/main/SECURITY.md#verifying-the-images)，英文）。

**自己建置**，從原始碼：`sudo docker build -f Dockerfile.server -t forgeyard:1.7.2 .`

## 把伺服器當成服務執行

讓伺服器隨電腦開機啟動，停止時自動重新啟動。以 root 執行，假設原始碼在 `/opt/forgeyard-server`，設定在 `/opt/forgeyard-server/.env`：

```bash
sudo useradd --system --home-dir /opt/forgeyard-server --shell /usr/sbin/nologin forgeyard
sudo chown -R forgeyard: /opt/forgeyard-server
sudo tee /etc/systemd/system/forgeyard.service > /dev/null <<'EOF'
[Unit]
Description=Forgeyard server
Wants=network-online.target
After=network-online.target

[Service]
User=forgeyard
WorkingDirectory=/opt/forgeyard-server
ExecStart=/opt/forgeyard-server/.venv/bin/python main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now forgeyard
```

伺服器會從它的工作目錄讀取 `.env`，資料存在該目錄下的 `data/`，紀錄寫到 journal：`journalctl -u forgeyard -f`。

## 一個資料庫只跑一台伺服器

一台 Forgeyard 伺服器獨自使用它的資料庫。兩台伺服器共用一個資料庫時，兩邊都會安排副本，可能把同一張卡分給兩個副本。所以從 1.8.0 起，使用 PostgreSQL 的伺服器從啟動到停止都會鎖住它的資料庫；第二台指向同一個 `DATABASE_URL` 的伺服器會拒絕啟動（`forgeyard serve` 以 2 結束）：

```text
Another Forgeyard server is running on this database. A community server runs alone on its database: stop the other server, or give this one its own database (DATABASE_URL). …
```

- **舊的容器或服務還在跑。** 先停掉它，再啟動新的。被強制結束的伺服器（當機、`docker kill`、斷電）不會留下鎖：PostgreSQL 會隨著伺服器的連線一起釋放它。
- **伺服器執行中，鎖所在的連線斷了**（PostgreSQL 重新啟動、`idle_session_timeout`、後端被終止）：伺服器會在 5 秒內發現，重新取得鎖。如果這段期間另一台伺服器已經占用這個資料庫，這台會在紀錄裡寫明原因並停止（`forgeyard serve` 以 2 結束），只留一台繼續跑。
- **多台伺服器共用一個資料庫**（高可用性）需要企業版，而且每台伺服器都要有含 `high_availability` 的授權。沒有授權的伺服器和有授權的伺服器會互相拒絕。
- **SQLite**（沒有設定 `DATABASE_URL`）：沒有任何改變；資料庫是 `DATA_DIR` 裡的一個檔案，只給一台伺服器用。
- **PostgreSQL 前面有連線池**：這個鎖在伺服器整個執行期間都放在同一條資料庫連線上。請讓 `DATABASE_URL` 直接指向 PostgreSQL，或指向 session 模式的連線池（PgBouncer `pool_mode = session`）。transaction 模式的連線池沒辦法讓鎖跟著伺服器。

### 負載平衡器後面的多台伺服器（企業版）

每台伺服器都有 `high_availability` 授權時（企業版，1.8.0），多台伺服器可以在負載平衡器後面共用一個 PostgreSQL 資料庫；其中一台停下來，其他台會繼續服務。每台伺服器都需要：

- **相同的 `DATABASE_URL`**（PostgreSQL），以及相同的 `.env` 設定。
- **一個共用的 `DATA_DIR`**，放在每台伺服器都掛載的磁碟區上（NFS，或 Kubernetes 的 ReadWriteMany 磁碟區）。批次的輸入與輸出檔、備份封存檔，以及稽核完整性的 checkpoint 尾端紀錄檔都放在這裡：透過一台伺服器上傳的批次檔，另一台讀得到；leader 做的備份，每台伺服器都列得出來。加密金鑰（`secret.key`）和伺服器的 CA 也在這裡，所以每台伺服器都用同一組金鑰加密、簽章和驗證：不管請求送到哪一台，agent 的工作階段權杖和單一登入都能用。
- **前面的負載平衡器**像[反向代理](#use-your-own-certificate-or-a-reverse-proxy)一樣處理 HTTPS：伺服器設 `TLS=off`，`PUBLIC_URL` 設成負載平衡器的位址，`TRUSTED_PROXIES` 設成負載平衡器的位址（伺服器從 `X-Forwarded-For` 讀取 agent 的位址）。
- **`/agent/v1/*` 依來源 IP 固定到同一台。** agent 只跟一台伺服器保持一條 WebSocket，並在旁邊開它的通道、映像上傳和檔案傳送；這些都需要握有它串流的那台伺服器。請把同一個位址的每個 `/agent/v1/` 請求都送到同一台伺服器。主控台和 `/v1` 不需要固定。
- **每台伺服器的 `FORGEYARD_INTERNAL_URL`**（1.8.1）：其他伺服器連到這台伺服器的位址，只寫通訊協定、主機和連接埠，例如 `http://192.0.2.11:7860`（在負載平衡器後面設 `TLS=off` 的伺服器）或 `https://192.0.2.11:7860`。要連到經由 agent 通道的副本（[見下文](#replicas-reached-through-the-agents-tunnel)）的 `/v1` 請求，會送到握著該 agent 串流的伺服器的這個位址。請明確設定，伺服器不會自己猜。請用 IP 位址，或列在 `ALLOWED_HOSTS` 裡的主機名稱；開啟 TLS 時，要用伺服器憑證上有的名稱或位址。

HAProxy：

```haproxy
frontend forgeyard
    mode http
    bind :443 ssl crt /etc/haproxy/forge.example.com.pem
    option forwardfor
    timeout client 600s
    acl agent path_beg /agent/v1/
    use_backend agents if agent
    default_backend servers

backend agents
    mode http
    balance source
    hash-type consistent
    timeout server 600s
    timeout tunnel 1h
    option httpchk GET /api/health
    server a 192.0.2.11:7860 check
    server b 192.0.2.12:7860 check

backend servers
    mode http
    balance roundrobin
    timeout server 600s
    option httpchk GET /api/health
    server a 192.0.2.11:7860 check
    server b 192.0.2.12:7860 check
```

nginx（[反向代理](#use-your-own-certificate-or-a-reverse-proxy)的 `server` 區塊，加上兩個 upstream）：

```nginx
upstream forgeyard_agents {
    hash $remote_addr consistent;
    server 192.0.2.11:7860;
    server 192.0.2.12:7860;
}

upstream forgeyard {
    server 192.0.2.11:7860;
    server 192.0.2.12:7860;
}

server {
    # listen, server_name, certificates, client_max_body_size as above
    location /agent/v1/ {
        proxy_pass http://forgeyard_agents;
        # the same proxy_* lines as in location / above
    }
    location / {
        proxy_pass http://forgeyard;
        # the same proxy_* lines as above
    }
}
```

通道、上傳或傳送請求送到沒有握著該 agent 串流的伺服器時，會得到 409 `agent_elsewhere`，伺服器也會寫一行紀錄，指出負載平衡器的固定設定。1.8.0 起的 agent 這時會重新連線它的串流（最多每 30 秒一次），讓它的請求再回到同一台伺服器；較舊的 agent 只會在紀錄裡寫下失敗的請求，串流維持不變。伺服器恢復後，負載平衡器把部分位址移到它身上的那一刻，也會短暫出現這種情形。

各台伺服器共用的東西，以及精確到什麼程度：

- **預算是精確的。** 每筆預算當月的花費，以及每台伺服器替進行中請求保留的金額，都是資料庫裡的資料列。雲端請求會在列鎖之下，一次對它所有的預算保留估計費用，所以兩台伺服器不會同時拿走預算的最後一部分。停下或當掉的伺服器，它的保留金額 15 秒後就不再計算。
- **速率限制（rpm、tpm）是近似值。** 每台伺服器自己計算請求，每秒告訴其他伺服器一次。在其他伺服器的計數送到之前，一把金鑰可能超出上限，超出的量約是其他伺服器兩秒內放行的請求。請求以上限速率平均分散時，每多一台伺服器約多出 上限 × 2 / 60（兩台伺服器、上限 30、每秒 8 個請求的測試，三次都放行了 34 個）；同一秒打到每台伺服器的突發流量，在那一秒最多可在每台各拿到上限。只有一台伺服器時照舊精確計算。
- **負載、排空和閒置時間**會算進每台伺服器：最少負載會看到其他伺服器在某個副本上進行中的請求；自動擴展和*閒置時休眠*（都只在主導伺服器上執行）會算進每台伺服器的請求；自動擴展要移除的副本，會先在每台伺服器上都停止接收請求才移除。部署的*並行請求數*是每台伺服器各自的上限。
- **放在記憶體裡的設定**（請求紀錄的設定、引擎複本的映像 ID、還原副本的暫停狀態）在一台伺服器上變更後，大約一秒內其他伺服器就會讀到。
- **需要和 agent 溝通的主控台動作**：從 1.8.1 起，即時記錄尾端、移除快取，以及列出和移除引擎映像，在每台伺服器上都能操作：沒有握著 agent 串流的伺服器會把請求轉給握著串流的那台（需要設定 `FORGEYARD_INTERNAL_URL`，見下文）。上傳映像和複製映像仍然只能在握著 agent 串流的伺服器上操作，在其他伺服器上會得到 409 `agent_on_other_server`。
- **經由 agent 通道連到的副本**（[經由 agent 的通道](#through-the-agents-tunnel)）只能在握著該 agent 串流的伺服器上回應。從 1.8.1 起，要連到這種副本的 `/v1` 請求送到其他伺服器時，會轉送到那台伺服器，說明見下一節。

#### 經由 agent 通道連到的副本

副本要經由 agent 通道才連得到的機器（在 NAT 後面，或**閘道連到副本的方式**設為**經由 agent 的通道**），它的 agent 串流只連在一台伺服器上。從 1.8.1 起，要連到這種副本的 `/v1` 請求送到其他伺服器時，會轉送到握著串流的那台：

1. 每台伺服器會在串流連上或中斷後一秒內，把自己握著哪些 agent 串流寫進資料庫。超過 15 秒沒有消息的伺服器不會被選上。
2. 收到請求的伺服器把它送到握著串流那台的 `FORGEYARD_INTERNAL_URL`，走同一個連接埠，路徑是 `/internal/forward/…`。請求和回應的內容雙向串流：串流的對話回應會一段一段送到，跟同一台伺服器上的副本一樣。
3. 每一次轉送都用從 `secret.key` 衍生的金鑰簽章（HMAC-SHA256，涵蓋方法、路徑、機器、副本、時間和隨機 nonce）。簽章不對、時間和接收端時鐘相差超過 60 秒，或 nonce 已經用過的轉送，接收端都會拒絕。每台伺服器本來就透過共用的 `DATA_DIR` 用同一個 `secret.key`。請讓各台伺服器的時鐘保持同步（NTP）。
4. 接收端只會經由自己的通道送出轉送來的請求，不然就不送；它不會再轉送一次。客戶端自己帶的 `X-Forgeyard-Forwarded*` 標頭，在任何路由看到之前就會被移除。

轉送也沒辦法時，客戶端會看到：

| 回應 | 原因 | 怎麼處理 |
|---|---|---|
| 502 `tunnel_on_other_server` | 握著串流的伺服器沒有 `FORGEYARD_INTERNAL_URL`、用這個位址連不到，或拒絕了簽章過的請求 | 在每台伺服器設定 `FORGEYARD_INTERNAL_URL`；確認伺服器之間用這個位址連得到、版本相同，而且共用同一個 `secret.key` |
| 503 `replica_moved` | 查詢之後、送出請求之前，agent 移到了另一台伺服器 | 重試：下一個請求會找到新的伺服器 |
| 502 `upstream_unreachable` | 沒有任何伺服器握著這個 agent 的串流 | 這台機器的 agent 沒有連線：請看機器頁面 |

共用資料庫的伺服器沒有設定 `FORGEYARD_INTERNAL_URL`，而有機器經由 agent 通道連線時，設定健檢會發出警告（*N 台伺服器沒有設定內部網址*）。伺服器之間如果有防火牆，必須讓它們連得到彼此的連接埠。轉送屬於授權功能 `high_availability`；社群版伺服器獨自使用它的資料庫，不會轉送任何請求。

## 升級伺服器和 agent

1. 先**備份**伺服器（[做法](#back-up-and-restore)）：在 **備份** 頁面按 **立即備份**，或執行 `python -m forgeyard backup`。1.6.5 起，用 SQLite 的伺服器在啟動要變更資料庫之前，也會自己先複製一份資料庫（[回到前一個版本](#go-back-to-the-previous-version)）；用 PostgreSQL 的話，請現在先執行 `pg_dump`。設定 `UPGRADE_REQUIRE_BACKUP_HOURS` 後，沒有近期封存檔時，會遷移資料庫的啟動會被拒絕。
2. **伺服器**：在它的資料夾裡執行：

   ```bash
   git pull
   cd web && npm ci && npm run build && cd ..
   uv sync --extra server
   ```

   重新啟動之前，先用新版本檢查資料（1.7.0，不會變更任何東西）：

   ```bash
   uv run --no-sync python -m forgeyard check-upgrade
   ```

   它會列出啟動時要執行的遷移和各自的影響（`additive`、`rewrites` 或 `removes`）、需要更新的 agent、擴充套件、已移除的設定和最新的備份。不需要額外步驟時以 0 結束，有事要先處理時以 1 結束，無法執行時（例如資料庫比這個版本新）以 2 結束。伺服器啟動時也會在紀錄裡寫下同樣的清單，**備份** 頁面也會顯示。

   然後重新啟動它（`sudo systemctl restart forgeyard`）。資料庫的變更會在啟動時自動執行。請閱讀 CHANGELOG，看看有沒有需要額外處理的步驟。用 Docker 的話：拉取新的 tag，再用它執行同一個 `docker run`（[做法](#run-the-server-in-docker)）。

   **升級到 1.4：** 1.3.1 標為淘汰的七個設定已經不再讀取（[清單](reference.md#removed-settings)）。重新啟動之前，如果你設了 `SECRET_KEY_FILE`，請把它改名為 `FORGEYARD_SECRET_KEY_FILE`（否則伺服器會拒絕啟動），其他的則移除；還留著的會列在設定健康檢查裡。

   **升級到 1.5.3：** 應用程式已經移除。新版本第一次啟動之前，先用它執行 `python -m forgeyard check-apps`，看看升級會移除什麼（[應用程式（已移除）](reference.md#apps-removed)）。
3. **agent**：一台一台來。執行中的 agent 重新啟動時，它的模型會繼續執行。
   - **用單行安裝裝的**：再執行一次，但不加 `--join`。它會安裝伺服器的新版本，並保留設定和憑據：

     ```bash
     curl -fsSk https://192.168.1.20:7860/api/tls/ca.pem -o forgeyard-ca.pem && \
       sed '/-----/d' forgeyard-ca.pem | base64 -d > forgeyard-ca.der && \
       echo "3f9a…  forgeyard-ca.der" | sha256sum -c && \
       curl -fsS --cacert forgeyard-ca.pem https://192.168.1.20:7860/install.sh | \
       sudo sh -s -- --ca-fingerprint sha256:3f9a…
     ```

   - **Docker**：用 `docker pull` 拉取伺服器新版本的映像檔（**機器** 頁面上有名稱），然後執行 `docker rm -f forgeyard-agent`，再用新的 tag 執行同一個 `docker run`。volume 會保留這台機器。每台機器的頁面都會顯示完整的指令（[做法](#update-an-agent)）。
   - **手動安裝**：`git pull`、`uv sync`，然後重新啟動 agent。

**機器** 頁面會顯示每個 agent 的版本。伺服器升級後，請盡快升級 agent：太舊的 agent 可能缺少新版伺服器需要的功能。

1.4.5 起，升級期間版本不同的伺服器和 agent 仍能一起運作，先升級哪一邊都可以：任一邊收到不認得的訊息都會略過（並在自己的紀錄留下警告）；伺服器遇到還不認得的卡片種類時，會略過那張卡，而不是拒絕這個 agent。機器頁面的 **偵測備註** 會把它列為 *unknown vendor*；升級伺服器後才能使用那張卡。

## 回到前一個版本

1.6.5 起，啟動時若要變更資料庫，伺服器會先用 SQLite 的線上備份把它複製到 `data/backups/forgeyard-before-<版本>-<時間>.db`（資料夾權限 700，檔案 600）。伺服器會保留最近 3 份，並在紀錄裡寫出檔名：

```
Backed up the database to data/backups/forgeyard-before-1.6.5-20261201T080000Z.db before migrating it (revision 0026_notifications to …)
```

不需要變更資料庫的啟動不會複製，全新的空資料庫也不會。如果複製不成（例如磁碟滿了），伺服器會在變更任何東西之前停下來：騰出空間後再啟動一次。

要回到升級前用的版本：

1. 停止伺服器。
2. 先刪掉新版資料庫的預寫紀錄檔，再把複本放回原位：

   ```bash
   rm -f data/forgeyard.db-wal data/forgeyard.db-shm
   cp data/backups/forgeyard-before-1.6.5-20261201T080000Z.db data/forgeyard.db
   ```

3. 安裝前一個版本（`git checkout v1.6.4`，再照 [升級伺服器和 agent](#upgrade-the-server-and-the-agents) 的建置步驟），然後啟動它。

升級之後才有的變更（新的使用者、金鑰、用量）不在複本裡。升級不會更動 `secret.key` 和 `tls/`：照原樣留著。沒有放回複本就用舊版啟動升級過的資料庫，會停在 `Can't locate revision …`：請先放回複本。

**用 Docker 的話**，複本在 `/data` volume 裡。停止容器，用新版的映像檔把複本放回去，再用同一個 volume 啟動前一個 tag：

```bash
docker stop forgeyard
docker run --rm -v forgeyard-data:/data --entrypoint sh tonyhuang1101/forgeyard:1.7.2 -c \
  'rm -f /data/forgeyard.db-wal /data/forgeyard.db-shm && cp /data/backups/forgeyard-before-1.6.5-20261201T080000Z.db /data/forgeyard.db'
```

**PostgreSQL** 不會由 Forgeyard 複製，紀錄裡只會寫出即將執行遷移。請在每次升級前先匯出（第一行）；要回到前一版時，在伺服器停止的狀態下還原（第二行）：

```bash
pg_dump -Fc -d forgeyard -f forgeyard-before-1.6.5.dump
pg_restore --clean --if-exists -d forgeyard forgeyard-before-1.6.5.dump
```

## 更新 agent

每台機器頁面的 **設定** 分頁都有 **更新 agent**。管理員會在這裡看到把這台機器的 agent 更新到伺服器版本的完整指令，它是根據 agent 回報的執行方式產生的（1.4.2 起的 agent 每次連線都會回報）：

- **在 Docker 裡執行**：agent 透過它本來就在用的容器引擎讀取自己的容器：名稱、映像檔、網路、重新啟動政策、GPU（`--gpus`）、裝置與群組 ID（AMD 的 `/dev/kfd`、`/dev/dri` 與數字形式的 `--group-add`）、掛載，以及用 `-e` 給它的變數。指令會拉取伺服器版本的 agent 映像檔，移除舊容器，再用新映像檔啟動同樣的容器：

   ```bash
   sudo docker pull docker.io/tonyhuang1101/forgeyard-agent:1.7.2 && \
   sudo docker rm -f forgeyard-agent && \
   sudo docker run -d \
     --name forgeyard-agent \
     --restart always \
     --network host \
     --gpus all \
     $(for d in /dev/nvidiactl /dev/nvidia-uvm /dev/nvidia-uvm-tools /dev/nvidia-modeset /dev/nvidia[0-9]*; do [ -e "$d" ] && printf -- '--device %s ' "$d"; done) \
     -v /var/run/docker.sock:/var/run/docker.sock \
     -v forgeyard-agent:/var/lib/forgeyard-agent \
     -v /srv/forgeyard-models:/srv/forgeyard-models \
     -e FORGEYARD_SERVER=https://192.168.1.20:7860 \
     -e FORGEYARD_CA_FINGERPRINT=sha256:3f9a… \
     -e FORGEYARD_MODEL_CACHE=/srv/forgeyard-models \
     -e HF_TOKEN="$HF_TOKEN" \
     docker.io/tonyhuang1101/forgeyard-agent:1.7.2
   ```

   在 NVIDIA 機器上，指令還會在 `--gpus all` 旁邊用 `--device` 傳入 GPU 的裝置節點，所以主機執行 `systemctl daemon-reload` 時，agent 不會失去它的 GPU。從 1.5.4 起，這些節點是在你執行指令時才從主機上找出來的，用的是和[新增機器](#run-the-agent-in-docker)的 Docker 指令同一行 `$(for d in …)`：當下主機上有的每個 `/dev/nvidia*` 節點都會傳入，所以 agent 啟動後才裝上的 GPU 也包含在內，同一個指令在 1 張或 8 張 GPU 的機器上都能用。shell 會在 Docker 啟動前把這一行展開成一般的 `--device /dev/nvidiaN` 選項，所以 Docker 記錄每個裝置的方式和手動輸入時一樣，這正是 `daemon-reload` 之後裝置還在的原因。傳入每個裝置並不會擴大 Forgeyard 使用的範圍：它可以分配哪些 GPU，仍然由這台機器的 [GPU 存取](#restrict-gpus-on-a-shared-machine)設定決定。只用部分 GPU 啟動的 agent（`--gpus "device=0,2"`）會保留它回報的那些節點，逐一列出名稱；agent 回報、但這一行找不到的節點（其他 `/dev/nvidia…` 名稱）也一樣。

   經由伺服器取得檔案的機器（**一律經由伺服器**）則改為搬運映像檔：在能連到 Docker Hub 的機器上 `docker save`，透過 `ssh` 直接送進那台機器的 `docker load`（把 `USER` 換掉），再執行同樣的 `docker rm -f` 與 `docker run`。其他機器也會在 *cannot reach the registry?* 底下列出這個做法。
- **用 install.sh 安裝的**：再執行一次單行安裝，但不加 `--join`（[原因](#upgrade-the-server-and-the-agents)）。
- **從原始碼執行的**：`git checkout` 伺服器的版本並執行 `uv sync`，然後用你原本的方式重新啟動 agent。

複製指令，在那台機器上用 Linux shell（bash）執行；區塊會在指令上方寫明（如果是另一台電腦，先用 SSH 連進去）。在 [Windows 機器](#add-a-windows-machine-wsl2) 上（核心版本含有 `microsoft-standard-WSL2`），它會提醒你改用 WSL2 發行版的 shell，而不是 PowerShell。替換 agent 時，它的模型會繼續執行；volume（或 install.sh 的狀態目錄）會保留這台機器，幾秒內它就會以原本的身分重新上線。

agent 從不回報任何秘密：不回報 join token（已加入的機器不再需要它）、不回報它的憑據，也不回報名稱或值看起來像秘密的變數（`…TOKEN`、`…KEY`、`…PASSWORD`、Hugging Face 或 GitHub 的 token、含密碼的 URL）。這類變數會顯示為 `-e NAME="$NAME"`：請先在 shell 裡設定它（`export HF_TOKEN=…`），頁面上也會提醒。無法安全重現的值會被略過，並列出名稱。

**比伺服器舊的 agent** 會在 **機器** 的機器方塊與它的頁面上標示：*agent 1.4.0，伺服器 1.4.2：請更新*；點這個提示就會打開指令。與伺服器同版本、但缺少這個版本 agent 應有功能的 agent（用較舊的程式碼建置）也會標示，**設定健康檢查** 會列出這兩種情況。1.4.2 之前的 agent 不會回報執行方式：請先手動更新一次（[做法](#upgrade-the-server-and-the-agents)）；之後它的頁面就會顯示指令。

## 檢查設定健康狀態

Forgeyard 會檢查自己的設定，找出壞掉、有風險或沒有作用的設定和組合：拼錯的設定、可以花錢用雲端供應商卻沒有預算的金鑰、沒有人選擇 GPU 存取的共用機器、比伺服器舊的 agent、先試雲端再試本機層的路由。管理員會在三個地方看到結果：

- **開始使用 → 設定健康檢查** 列出每一項檢查結果，附上該怎麼做，以及到修正位置的連結。
- **頂端列的數字**顯示錯誤和警告的數量。沒有的時候就不會出現。
- **相關頁面上的橫幅**（機器、服務中、API 金鑰、雲端、供應商模型、部署、使用者）顯示那個頁面的檢查結果。

一般使用者和 operator 都看不到這些。

- **錯誤**代表現在就壞了或不安全。它會一直顯示到修好為止。
- **警告**代表可能會花錢、外洩或壞掉。**提示**代表沒有作用或出乎意料。這兩種都可以 **隱藏 30 天**：只對你自己隱藏，30 天後如果情況還在就會再出現。**顯示已隱藏的項目** 會列出它們，並提供 **再次顯示**。

檢查結果在頁面要求時，根據設定、資料庫和各 agent 最後一次的回報算出來，所以修好之後一分鐘內就會反映（下一個頁面則會立刻反映）。設定的問題也會在伺服器啟動時寫進它的紀錄，每一行都以 `Settings:` 開頭。完整清單在參考資料裡：[設定健康檢查的項目](reference.md#setup-health-checks)。

## 從頭到尾檢查一台伺服器

升級之後，或要開始使用新版本之前，`scripts/accept_all.py` 會在你自己的伺服器和機器上檢查每一項功能：只要一個指令，每項檢查印出一行 PASS、FAIL 或 SKIP（SKIP 會說明原因），最後再印出總結。它用管理員帳號透過 API 操作，用官方 OpenAI SDK 呼叫 `/v1`，並用瀏覽器檢查網頁主控台。

在 Forgeyard 的 checkout 裡執行它，所在的電腦要連得到伺服器（金鑰守門員的檢查還需要連得到機器上模型副本的連接埠），並準備好從 **信任這台伺服器** 下載的伺服器 CA：

```bash
FORGEYARD_PASSWORD='…' python3 scripts/accept_all.py --server https://192.168.1.20:7860 \
  --ca forgeyard-ca.pem --user admin \
  --gpu-machine gpu-01 --cpu-machine cpu-01 --second-cpu-machine cpu-02 \
  --cloud-provider openai --out accept-all.json --shots accept-shots --install-playwright
```

每台機器和雲端供應商都可以不給：少了哪一個，需要它的檢查就會跳過，並說明原因。各組檢查依執行順序如下：

| 組別 | 檢查什麼 |
|---|---|
| `server` | 用 CA 驗證的 HTTPS、安全性標頭、陌生的主機名稱（421）、CSRF 規則、用一次性帳號測試登入失敗後的等待、`/guide`、`/trust`、`/install.sh` |
| `machines` | 每台機器都在線上、硬體正確；GPU 允許清單確實生效；加入指令會釘選 CA |
| `models` | 部署小模型並等它們就緒：每台 CPU 機器上的 Qwen3-1.7B GGUF；GPU 機器上的對話、embedding、rerank 和語音模型（估算放不下的會跳過）；部署頁面上的估算；**試試看** |
| `gateway` | `/v1`：對話、串流、embedding、rerank、語音轉文字；金鑰的模型允許清單、限制和撤銷；每個副本連接埠上的金鑰守門員；兩台 CPU 機器之間的負載平衡；試用區；用量 |
| `cloud` | 給了 `--cloud-provider` 才會執行：溢出到雲端、設為 **只用本機** 的金鑰、只用本機、雲端上限、費用，以及預算和它的警示 |
| `requests` | [請求紀錄](concepts.md#the-request-log)：一般聊天、串流聊天、不存在的模型（404）、超過限制的金鑰（429）、不存在的金鑰（401）、試用區、個人金鑰、團隊金鑰，以及 `cloud` 組溢出到雲端的請求，各自的 `X-Request-Id` 都要找得到一列，內容和用戶端看到的一致（狀態、錯誤代碼、token 數、部署、機器、目標、層級、溢出原因、是否串流、金鑰、團隊、使用者）；放在提示、`user` 欄位和一個標頭裡的隨機字串，不會出現在任何一列、兩種下載檔，以及 `--canary-files` 指定的檔案裡（在伺服器所在的電腦上執行時，給 SQLite 資料庫、它的 `-wal` 檔和伺服器的記錄檔）；誰看得到哪些列；CSV 和 JSON Lines 下載檔的每個欄位都一致，而且記入稽核紀錄；紀錄會關閉大約 10 秒再開啟（這幾秒內任何人的請求都不會有紀錄），最後設定會改回原值 |
| `teams` | [團隊](concepts.md#teams)和 [GPU 時數](concepts.md#gpu-hours)（`scripts/accept_teams.py`）：建立兩個團隊，一個有一位管理者和一位成員，另一個有自己的管理者。誰可以加人、誰可以建立團隊金鑰（成員會拿到 `403 not_team_manager`，別的團隊的管理者會拿到 `404 team_not_found`）；屬於這個團隊的部署（GPU 機器上共用一張卡的 vLLM Qwen3-0.6B；沒有 GPU 機器時，改用 CPU 機器上 `models` 組的 CPU 模型）會回應團隊金鑰的請求，請求紀錄和用量都記在這個團隊名下；團隊的 GPU 時數在一段 90 秒的量測期間內，會依副本占用那張卡的比例增加（誤差在兩次 5 秒的用量寫入以內），部署停止後就不再增加，而且只有團隊的管理者看得到；管理者可以變更設定、停止和啟動部署，但不能改推論引擎的額外參數或它所屬的團隊（`403 operators_only`），成員和別的團隊的管理者會拿到 `403 forbidden`；有 `--cloud-provider` 時，送一個請求到雲端供應商，費用算在團隊的預算、不算在任何人身上，接著把預算設成略高於這筆花費，下一個請求就會被拒絕（`402 budget_exhausted`、`X-Forgeyard-Budget-Exhausted: team`），並在 80% 和 100% 各警示一次；以管理員和團隊管理者身分，在 1440、1100、900 和 390 px 寬度下打開 **團隊** 頁面；團隊金鑰的建立者離開團隊、甚至被刪除後，金鑰照樣能用，撤銷後就拿到 `401`；團隊還有金鑰或部署時無法刪除（`409`） |
| `batch` | [Batch API](reference.md#batches)（`scripts/accept_batch.py`），用 GPU 機器上共用一張卡的 vLLM Qwen3-0.6B（沒有 GPU 機器時，改用 `models` 組的 CPU 模型）：用官方 SDK 上傳、列出、讀回輸入檔，並確認不是 JSON 的行、呼叫其他端點的行和其他 purpose 都會被拒絕並回傳對應的錯誤碼；用 SDK 建立 20 行的聊天批次，在真實副本上跑完，答案正確、每個 `custom_id` 各有一行結果、`request_counts` 和結果檔一致；指定不存在的模型或第二個模型的批次會以 `failed` 結束，問題寫在 `errors`；每一行都有一筆來源為 `batch`、帶著批次 id 的請求紀錄，用量會顯示批次這個來源，金鑰的 rpm 設成 1 也不影響它的 20 行；一個長行批次執行時，送到同一個部署的即時請求照常回應，同時在跑的批次行不會超過 `concurrency` 扣掉保留量（從 `/metrics` 和副本的進行中請求數讀取；有批次和沒有批次時的即時延遲寫在報告的備註）；取消這個批次後，已完成的會保留，也不會再開始新的行；執行時段關閉時不跑任何一行，開放後就會跑；別人的金鑰查這個批次和它的檔案都會拿到 `404`；團隊金鑰的結果在 console 不能下載（`403 not_batch_owner`，團隊管理者和管理員也一樣），只能用那把金鑰透過 `/v1/files` 讀取；`output_expires_after` 在保留天數以內照用；CPU 機器放得下嵌入模型時，跑一個嵌入批次；以管理員和批次擁有者身分，在 1440、1100、900 和 390 px 寬度下打開 **批次** 頁面 |
| `mm` | 在 chat 裡送圖片、聲音和影片（`scripts/accept_mm.py`），在 GPU 機器上：先用 Qwen3-VL-8B 送一張圖片和一段影片，再用 Gemma 4 12B 送一張圖片和一段真人語音，回答裡要有語音裡的字；由閘道抓取的圖片網址、會被拒絕的網址（伺服器本身、metadata 位址、解析到內部位址的名稱、轉址到 127.0.0.1、`file://`）、`file` 內容、圖片太多、超過上限的請求內容、`prompt_tokens` 裡的圖片 token、用量和金鑰守門員。部署第二個模型前會先移除第一個 |
| `tts`、`img`、`video` | 在 GPU 機器上（有 CPU 推論引擎的也在 CPU 機器上）的語音、圖片和影片生成：SDK 的呼叫、格式、上限、佇列、用量和金鑰守門員 |
| `vision` | 用 vision recipe 部署的偵測、分割和深度模型：結果、拒絕的請求、金鑰和用量 |
| `relay` | 經由伺服器取得模型：把 CPU 機器的 **下載時的網路連線** 設為 **一律經由伺服器**，用 **下載到…** 下載一個小的 GGUF（26 MB），確認它經由伺服器送達；接著第二台機器（`--relay-second-machine`，預設是第二台 CPU 機器，否則是 GPU 機器）從第一台機器的快取取得它。兩台機器的設定都會改回原值，模型也會從它們的快取移除 |
| `images` | 在有 Docker 或 Podman 的機器上（`--engine-machine`，預設是 GPU 機器）：它的推論引擎映像檔清單；腳本自己做出一個只有幾 KB 的映像檔，上傳、複製到第二台可以接收映像的機器（`--second-engine-machine`），再用 **移除映像檔** 移除（因為只有 recipe 指名的映像才能移除，會有一個 recipe 暫時指名它幾秒鐘） |
| `notify` | [通知](notifications.md)：建立十個通知管道，每種各一個，再加上一個勿擾時段涵蓋目前時間的 Webhook，一半用英文、一半用繁體中文，全部送到腳本在自己電腦上啟動的替身服務（一個會像各家服務那樣回應的 HTTP 接收端，和一個 SMTP 收件端；`--notify-host`）。它們的密鑰不會出現在任何回應和稽核事件裡；送到每個通知管道的測試訊息，格式符合該服務的要求，語言也是該通知管道的語言，Webhook 的簽章也驗證得過。有 `--cpu-machine` 時，一個一直當掉重啟的部署（`models` 組的 CPU 模型）（它的模型目錄項目多傳了一個 llama-server 不認得的參數）會觸發 **部署一直失敗**，刪除後會解除；有 `--cloud-provider` 時，一把超過預算 80% 的金鑰會觸發兩種預算警示；有 `--stoppable-agent` 時（和 `scale` 一樣），機器會離線，它的警示在等待觸發時先設為靜音（不會送出），取消靜音後送出，機器回來後解除。錯誤在勿擾時段照樣送出，警告則等到時段結束；**送出紀錄** 列出每一則送達的訊息；心跳偵測每 60 秒送達一次（只在伺服器還沒有設定心跳網址時檢查）；伺服器原有的通知管道都保持原樣 |
| `scale` | 閒置時休眠、喚醒（由請求、**立即喚醒**、試用區）、喚醒期間轉到雲端、`model_waking`、`cannot_wake`、**停止**、自動副本數與排空、啟動時間，以及它們的指標（[見下方](#check-sleep-waking-and-automatic-replicas)） |
| `console` | 以管理員和一般使用者身分，在 1440、1100、900 和 390 px 寬度下打開每個主要頁面：能載入、分頁標題正確、沒有錯誤、不會左右捲動，推論引擎卡片的內容也不會超出卡片 |

用 `--only gateway,cloud` 或 `--skip console` 選擇要跑的組別；即使沒選 `models`，`gateway` 和 `cloud` 也會部署它們需要的模型。全部沒有失敗時結束代碼是 0，有檢查失敗時是 1，無法開始執行時是 2。

執行前要知道的事：

- **它會自己清理。**它建立的所有東西都命名為 `accept-<run>-…`：部署、路由、API 金鑰、一次性使用者和團隊、它必須新增的模型目錄項目、通知管道，以及批次檔案（還在跑的批次會先取消，執行時段也會改回原本的設定）。結束時會全部移除，失敗或按下 **Ctrl-C** 也一樣；relay 這組放進機器快取的模型、機器的取得設定，以及 images 這組的映像和 recipe 也會一併復原。這次執行留下的用量紀錄和稽核事件會保留；`notify` 這組引發的警示也會留著，之後會自行解除。只有在 1.4.2 以前、無法移除映像的 agent 上，那個很小的映像 `accept-<run>-image:1` 會留下來，報告裡會說明。
- **和別人共用的卡**（1.4.5）：伺服器因為沒有任何一張卡有足夠的可用記憶體而放不下的部署，等了 `--place-timeout` 秒（5 分鐘）之後就會跳過，並附上伺服器給的原因（`Cannot be placed: GPU #4 has 1.8 GiB available, needs 3 GiB`），不會一直等到 `--timeout`（40 分鐘；下載和啟動仍然以它為上限）。每個會在 GPU 機器上部署的組別（`teams`、`batch`、`mm`、`tts`、`img`、`video`、`vision`、`transformers`、`scale`）開始之前，這次執行會先停止前面組別留在 GPU 上、後面組別也用不到的東西，再把它移除（`models` 組的部署只會停止，因為 console 組要顯示其中一個；`tts` 還可能用到的語音轉文字模型會保留），讓每一組都能用到這次執行在那張卡上的空間。報告的備註會列出釋放了哪些東西。
- **會有三個請求送到雲端供應商**（`cloud`、`teams` 和 `notify` 各一個），內容都是固定的一小段提示，費用不到一美分。供應商的每月預算會被改動幾秒鐘再改回原值；其他預算檢查只用這次執行自己的金鑰和使用者。
- **`notify` 這組的警示也會送到伺服器原有的通知管道。**它會建立自己的通知管道，但離線的機器、一直失敗的部署、超過預算的金鑰都是真的警示：管理員為這些事件設定的 Discord 或電子郵件通知管道也會收到，所以執行前先告訴會看到訊息的人。`teams` 這組用完團隊預算時發出的兩則預算警示也一樣。這組不會修改、關閉或刪除不是它建立的通知管道，也不會開啟伺服器關閉的事件種類（需要它的部分會跳過）。替身服務預設只在 127.0.0.1 上接收，除非 `--notify-host` 指定一個伺服器連得到的本機位址，所以請在伺服器所在的電腦上執行，或指定位址。整組大約 10 分鐘：機器離線要等 2 分鐘才觸發，一直失敗的部署在刪除 5 分鐘後才解除。同一個 `--stoppable-agent` 一小時內最多跑一次：一小時內觸發又解除達 4 次的機器離線警示會被當成狀態反覆變動而暫緩送出，所以上次執行不到一小時時，這組會跳過那部分。
- **一次性使用者會有五次登入失敗**：伺服器允許每個位址在 15 分鐘內失敗 30 次，所以連續執行很多次時，中間要等一下。
- **時間：**機器上已經有模型時大約 15 到 20 分鐘（沒有 GPU 機器時約 3 分鐘）；需要下載的話另外加上下載時間。
- 加上 `--kill-local` 還會檢查容錯移轉：它會強制結束在執行這支腳本的電腦（兩台 CPU 機器之一）上那個 CPU 副本的推論引擎。
- 主控台的檢查需要 Playwright for Python 和 Chrome（`--chrome`，預設 `/opt/google/chrome/chrome`）；`--install-playwright` 會把 Playwright 和 OpenAI SDK 一起裝進腳本自己的虛擬環境（`--venv`）。沒有的話，console 這組會跳過。
- **副本連接埠的呼叫方式和閘道一樣。**agent 以 TLS 提供服務的機器（1.4.5）上，金鑰守門員的檢查（這裡和 `scripts/accept_*.py` 都一樣）會用 TLS 連到副本的位址，並要求憑證上帶有該機器的綁定名稱（`m<id>-<hash>.replica.forgeyard.invalid`，在 **機器** 可以看到），而且只信任 Forgeyard 的 CA。每個這樣的連接埠還會多三項檢查：純 HTTP 會被拒絕、憑證能以這台機器的名稱驗證通過，以及另一台機器的名稱（有兩台機器用 TLS 時）和不屬於任何機器的名稱都會被拒絕。agent 較舊的機器照舊用純 HTTP 呼叫，並多一行說明它的流量沒有加密。CA 就是 `--ca` 給的那一個；伺服器使用自己的憑證或 `TLS=off` 時，把 `FORGEYARD_REPLICA_CA` 指向伺服器的 `data/tls/ca.crt`。完全沒有 CA 時呼叫照樣進行，只有憑證檢查會跳過。只有完全連不到的連接埠會當成在別的網路而跳過；連上後被關閉連線或憑證不對，都算失敗。

### 檢查休眠、喚醒和自動副本數

`scripts/accept_scale.py` 會在你自己的伺服器和機器上檢查 1.5 的[閒置時休眠](concepts.md#sleep-when-idle)和[自動副本數](concepts.md#automatic-replicas)。它也是 `accept_all.py` 的 `scale` 組，選項和報告都一樣：

```bash
FORGEYARD_PASSWORD='…' python3 scripts/accept_scale.py --server https://192.168.1.20:7860 \
  --ca forgeyard-ca.pem --user admin \
  --cpu-machine cpu-01 --second-cpu-machine cpu-02 --gpu-machine gpu-01 \
  --cloud-provider openai --out accept-scale.json
```

它在 CPU 機器上用 llama.cpp 部署 Qwen3-1.7B GGUF，開啟 **閒置時休眠**，閒置時間 1 分鐘（`--scale-idle-minutes`），然後依報告裡的編號檢查：

1. **它會休眠：**副本停止、它們的連接埠不再回應，它在機器上的保留量被釋放（`/metrics`，扣掉機器上其他副本占用的部分來比對），`/v1/models` 仍然列出它而且不會因此喚醒它，模型也留在機器的快取裡。
2. **請求會喚醒它，而且只喚醒一次：**同時送出 20 個請求（`--scale-parallel`）只會喚醒一次（一個 *Woken by a request* 事件，`forgeyard_deployment_wakes_total{by="request"}` 多 1），而且全部都得到回應。
3. **立即喚醒**（Start）和試用區的請求也會喚醒它，事件會寫出是誰喚醒的。
4. **喚醒期間轉到雲端**，只有給了 `--cloud-provider` 才會執行：供應商成為模型路由的第 1 層；可以溢出的金鑰立刻由雲端回應（`X-Forgeyard-Spilled: waking`，這是唯一會送到供應商的請求），同一把金鑰的結構化輸出請求會等待並由本機回應，模型就緒後這把金鑰又回到本機服務。
5. **很短的等待：***喚醒等待* 設為 10 秒（`--scale-wake-wait`）時，請求會得到 503 `model_waking`，`Retry-After` 至少 5 秒、最多是上次啟動的時間，而喚醒會繼續進行。只有啟動比這更慢的模型才看得出來：CPU 上的 llama.cpp 模型幾秒就就緒，所以這一步在那裡會跳過並說明原因。給了 `--gpu-machine` 時，這次執行也會在那台機器上用 vLLM 部署 Qwen3-0.6B，並對它檢查第 1、2、5 步。
6. **無法喚醒**，只有在你指定一台允許這次執行停止 agent 的機器時才會執行：`--stoppable-agent cpu-01` 加上 `--agent-stop` 和 `--agent-start`，這兩個 shell 指令在執行腳本的電腦上執行（啟動指令必須立刻結束，讓 agent 繼續執行）。模型休眠時，把它固定在那台機器上，再停止 agent；請求會立刻得到 503 `cannot_wake`，並指出那台機器；agent 回來後，模型會啟動並回應。沒有這些選項時這一步會跳過：腳本絕不會停止沒有被告知可以停止的機器。
7. **Stop 不會被喚醒：**對休眠中的部署按 **停止**；請求會得到 503 `no_ready_replica`，沒有任何東西會喚醒它，`/v1/models` 也不再列出它。
8. **自動副本數**，在兩台 CPU 機器上：副本設為 *依負載自動調整*、從 1 到 2、*Concurrent requests* 為 2、縮減時間窗為 2 分鐘（`--scale-down-minutes`）的部署。過了它的 2 分鐘暫停後，4 個用戶端（`--scale-clients`）會在大約一分鐘內增加第二個副本，放在另一台機器上；每個請求都得到回應，沒有一個被執行兩次（每個副本的服務次數等於送給它的請求數）。接著在新副本上跑一個很長的串流：串流進行中縮減會排空它，這段時間的短請求都送到另一個副本，串流完整結束，副本要等串流最後一個位元組送出之後才會被移除。之後一分鐘內不會再加回副本。沒有第二台 CPU 機器，或放不下兩個副本時，這一步會跳過。
9. **自動副本數加上休眠：**同一個部署開啟 *閒置時休眠*、最少為 0，會以 1 個副本休眠，請求會以 1 個副本喚醒它。
10. **啟動時間和指標：**每個部署上次啟動的時間（`last_start`），以及 `/metrics` 上的啟動時間、喚醒次數、等待喚醒的請求、部署的副本數和負載、自動調整的決定，以及喚醒期間轉到雲端的請求。

執行前要知道的事：

- **時間：**休眠的模型、自動副本數和 vLLM 模型會同時進行，機器上已經有模型時大約 15 分鐘；第 6 步和第 7 步在它們之後，每一步都要再等一次休眠。
- **指標：**伺服器沒有設定 `METRICS_TOKEN` 時，`/metrics` 只回應來自伺服器本機的直接請求。請在那台主機上執行腳本，或給 `--metrics-token`（或 `FORGEYARD_METRICS_TOKEN`）；否則指標的檢查會跳過並說明原因。
- **它會自己清理，**和 `accept_all.py` 一樣：所有東西都命名為 `accept-<run>-scale-…`（部署、它們的路由、API 金鑰、它必須新增的模型目錄項目），結束時全部移除，失敗或按下 **Ctrl-C** 也一樣；它停止過的 agent 會再啟動。伺服器放不下的部署，等了 `--place-timeout` 秒之後會跳過，並附上伺服器給的原因。

## 用 Prometheus 收集 Forgeyard 的指標

伺服器以 Prometheus 的文字格式回應 `GET /metrics`：閘道每個模型的請求數、延遲和 token、轉到雲端的請求、排隊情況、各狀態的副本、機器、GPU 記憶體和雲端花費（[所有指標](reference.md#metrics)）。標籤只用模型、機器和供應商的名稱，絕不會有金鑰、使用者或提示內容。

**誰可以讀取。**沒有設定 `METRICS_TOKEN` 時，只有來自伺服器本機、且沒有經過任何 proxy 的請求可以讀（沒有 `X-Forwarded-For`、`Forwarded` 或 `X-Real-IP`）；其他人會得到 403。設定了 `METRICS_TOKEN` 之後，每一次收集都需要 `Authorization: Bearer <token>`，不論從哪裡來，伺服器本機也一樣；沒帶或帶錯會得到 401。

**Prometheus 在伺服器本機上**，不需要權杖。從 **信任這台伺服器** 把伺服器的 CA 存成 `/etc/prometheus/forgeyard-ca.pem`；伺服器的憑證一定包含 `127.0.0.1`：

```yaml
scrape_configs:
  - job_name: forgeyard
    scheme: https
    tls_config:
      ca_file: /etc/prometheus/forgeyard-ca.pem
    static_configs:
      - targets: ["127.0.0.1:7860"]
```

**Prometheus 在其他地方，或在 Docker 裡：**在伺服器上設定一個權杖（一段很長的隨機值，例如 `openssl rand -hex 32`），寫進它的 `.env` 或用 `-e METRICS_TOKEN=…`，重新啟動伺服器，再把同一個值放在檔案裡給 Prometheus：

```yaml
scrape_configs:
  - job_name: forgeyard
    scheme: https
    authorization:
      credentials_file: /etc/prometheus/forgeyard-metrics-token
    tls_config:
      ca_file: /etc/prometheus/forgeyard-ca.pem
    static_configs:
      - targets: ["192.168.1.20:7860"]
```

- **Docker 需要權杖。**經由對外公開的連接埠進到容器的請求，不是從容器自己的 loopback 來的；Prometheus 容器則是另一台主機：兩者都不算「本機」。
- **`targets` 裡的名稱**必須是伺服器會回應、而且憑證上有的名稱：IP 位址一定可以。如果用名稱，例如 Docker 網路上伺服器的容器名稱（`forgeyard:7860`），請把它加到 `ALLOWED_HOSTS` 和 `TLS_EXTRA_NAMES`（否則會是 421，或憑證錯誤）。
- **在你自己的反向 proxy 後面**時，帶著權杖經由它收集：它轉送的請求絕不會被當成本機的請求，即使來自 `127.0.0.1`。

可以從這些查詢開始：

| 查詢 | 顯示什麼 |
|---|---|
| `sum by (model) (rate(forgeyard_gateway_requests_total[5m]))` | 每個模型每秒的請求數 |
| `sum by (model) (rate(forgeyard_gateway_requests_total{status=~"5.."}[5m]))` | 每秒的伺服器錯誤 |
| `histogram_quantile(0.95, sum by (le, model) (rate(forgeyard_gateway_time_to_first_byte_seconds_bucket[5m])))` | 第一個位元組時間的第 95 百分位數 |
| `sum by (model, reason) (rate(forgeyard_gateway_spills_total[1h]))` | 請求為什麼離開本機層 |
| `forgeyard_machine_up == 0` | 離線的機器（適合做告警） |
| `forgeyard_gpu_memory_free_bytes / forgeyard_gpu_memory_total_bytes` | 每張卡可用記憶體的比例 |

伺服器重新啟動時計數器會從 0 開始（Prometheus 的 `rate()` 會處理）。狀態類的指標（副本、機器、記憶體、花費）在每次收集時從資料庫讀取：每 15 到 60 秒收集一次就好，不要更快。

## 備份與還原

**排程備份**（1.7.0）。管理員設定備份密語之後，Forgeyard 每天會自己備份：

1. 打開 **備份**（使用者選單，只有管理員看得到），設定**備份密語**：輸入你的密碼（用單一登入的話，輸入驗證器 App 的代碼），再輸入兩次密語，至少 12 個字元，而且不能是你的密碼。
2. 瀏覽器會存下**緊急備援檔** `forgeyard-backup-kit-<日期>.txt`，它和密語一樣能打開封存檔。密語和緊急備援檔都要和伺服器分開存放：封存檔裡有所有儲存的機密。
3. 之後伺服器每天在伺服器時間 03:00 產生一個封存檔，保留最新的 7 個（在 **排程** 可以改時間和數量，或關閉）。按 **立即備份** 會馬上產生一個；在伺服器上執行 `python -m forgeyard backup` 也一樣，伺服器執行中也能用。

每個封存檔（`data/backups/` 裡的 `forgeyard-backup-<版本>-<時間>.fybak`）都包含資料庫的一致副本、`secret.key`、CA（`tls/ca.key`、`tls/ca.crt`）、批次檔案和（1.8.1 起）訓練資料集檔案與訓練出的 adapter，用密語加密（[格式](reference.md#the-backup-archive)）。用 `BACKUP_DIR` 把它放到另一顆硬碟（和資料在同一顆硬碟時，設定健康檢查會提醒），或把封存檔複製到別台機器。用 **PostgreSQL** 的話，封存檔裡除了資料庫什麼都有：請自己執行 `pg_dump`，再用 `forgeyard backup --pg-dump-file FILE` 把兩者放進同一個封存檔。沒有設定密語、備份失敗，或兩天內沒有備份時，設定健康檢查會提醒。

**還原封存檔**：伺服器要先停止，還原到空的資料資料夾：

```bash
uv run --no-sync python -m forgeyard restore data/backups/forgeyard-backup-1.7.0-20261217T030000Z.fybak
```

它會詢問密語（`--passphrase-file PATH` 從檔案讀取，`--kit FILE` 改用緊急備援檔）。密語錯誤、檔案被改過或不完整、封存檔來自較新版的 Forgeyard，或資料資料夾不是空的（`--force` 會先把裡面的東西移到 `data/replaced-<時間>/`），都不會寫入任何東西。較舊版本的封存檔沒問題：伺服器啟動時會執行遷移。`--check` 會在暫存資料夾打開並檢查封存檔，不還原任何東西。PostgreSQL：還原會把 dump 寫到 `data/restored-pg.dump`，並印出 `pg_restore` 指令；把它載入空的資料庫後再啟動。

還原後第一次啟動會登出所有人、在稽核紀錄寫下 `server.restored`，並在設定健康檢查加上一項提醒：備份之後才撤銷的 API 金鑰、帳號和機器憑證又能用了。請檢查 **API 金鑰**、**使用者** 和 **機器**，然後在 **備份** 頁面按 **標示為已檢查**。

**在還在執行的伺服器旁邊還原一份複本**（測試、預備用的伺服器）：還原時加上 `--copy`。這份複本在管理員到 **備份** 頁面按 **讓這台伺服器開始送通知** 之前，不會送出任何通知、心跳偵測或匯出。

**缺少的部分會被拒絕，不會重新產生。** 1.7.0 起資料庫會記下它的 CA。`data/tls/` 不見了或裡面是別的 CA 時，伺服器會拒絕啟動並說明原因，而不是產生一個每個 agent 和瀏覽器都得重新信任的新 CA。請把資料夾放回去，或執行 `python -m forgeyard tls forget-ca --yes`，刻意產生新的。

### 手動備份

**伺服器上要備份的東西**，除非你搬過位置，否則都在它的 `data/` 資料夾裡（用 Docker 的話是 `/data` volume，[這樣備份](#run-the-server-in-docker)）：

| 項目 | 原因 |
|---|---|
| `data/forgeyard.db`（或你的 PostgreSQL 資料庫） | Forgeyard 知道的一切：使用者、機器、模型、部署、金鑰、用量 |
| `data/secret.key` | 它負責加密儲存的機密資料（Hugging Face 權杖、副本的金鑰、供應商金鑰）。請和資料庫備份**分開**存放 |
| `data/tls/` | 每台裝置和每個 agent 信任的 CA。少了它，每台裝置和每個 agent 都得重新信任一個新的 CA |
| `.env` | 你的設定 |

資料夾只屬於伺服器：1.6.5 起，伺服器會把它設成 700、`forgeyard.db` 設成 600；啟動時若發現其他帳號讀得到，就會收緊權限（紀錄裡會寫一行）。請用伺服器的帳號或 root 來備份。伺服器在遷移前做的複本放在 `data/backups/`（[回到前一個版本](#go-back-to-the-previous-version)），它們不能取代定期備份。

在伺服器執行中取得 SQLite 資料庫的一致副本：

```bash
uv run --no-sync python -c "import sqlite3; sqlite3.connect('data/forgeyard.db').backup(sqlite3.connect('/backup/forgeyard.db'))"
cp -a data/tls data/secret.key .env /backup/
```

PostgreSQL：照常使用 `pg_dump`。

備份好 `secret.key` 之後，到 **開始使用 → 設定健康檢查** 勾選 **我已經備份了識別碼 … 的金鑰**。在有管理員勾選之前，設定健康檢查會提醒每一位管理員；金鑰更換後也會再次提醒。

**或從主控台下載金鑰**（1.4.2）。管理員可以把機密金鑰和伺服器的 CA（`ca.key` 和 `ca.crt`）下載成一個檔案，用自己選的通關密語加密：

1. 在 **開始使用 → 設定健康檢查** 的提醒上按 **下載備份…**，或在 **信任這台伺服器** 頁面的 **給管理員** 底下按 **下載金鑰備份…**。
2. 再輸入一次你的密碼（輸錯的次數和登入失敗一起計算：錯幾次之後就要等一下），以及兩次備份通關密語：至少 12 個字元，而且不能是你的密碼。請把通關密語記下來：沒有它，任何東西都打不開這個檔案。
3. 按 **下載備份**。瀏覽器會存下 `forgeyard-key-backup-<金鑰 id>-<日期>.fykey`。

下載完成就等於勾選了這把金鑰 id 的提醒，並記在稽核紀錄裡（`secret_key.backup_downloaded`）。伺服器不會保留檔案，也不會保留通關密語。請把檔案和資料庫備份分開存放，通關密語也要和檔案分開：兩者合在一起就能讀出所有儲存的機密，並簽出你的裝置信任的憑證。檔案裡沒有伺服器憑證：伺服器啟動時會用 CA 重新產生一張。使用自己憑證（`TLS_CERT_FILE`）或 `TLS=off` 的伺服器沒有 Forgeyard 自己的 CA，檔案裡就只有金鑰；你的憑證請自己備份。檔案格式見[參考](reference.md#the-key-backup-file)。

**每台機器上**（選擇性）：`/var/lib/forgeyard-agent`（憑據；少了它，機器就得用新的權杖重新加入）和 `/etc/forgeyard/agent.toml`。模型快取隨時可以重新下載。

**還原**：停止伺服器，把檔案放回 `data/`（以及 `.env`），再啟動它。如果 `secret.key` 錯了或不見了，伺服器會拒絕啟動並說明原因，而不是把機密資料弄丟。

**複本不是原本的伺服器。** 在原本的伺服器還在執行時另外還原一份（測試、預備用的伺服器、確認備份能打開的檢查），這份複本會有原本伺服器的通知管道和心跳偵測網址。請用 `FORGEYARD_NOTIFY=off` 啟動它，否則它會把警示送到真正的管道，也會呼叫真正的監控服務（見[伺服器的複本](notifications.md#copies-of-a-server)）。`secrets restore` 完成時也會提醒你。

如果用的是從主控台下載的金鑰備份，先把資料庫放回去，然後在伺服器停止的狀態下執行：

```bash
uv run --no-sync python -m forgeyard secrets restore forgeyard-key-backup-ab12cd34-20261117.fykey
```

它會詢問通關密語，然後寫入 `data/secret.key`（權限 600）以及 `data/tls/ca.key`（600）和 `ca.crt`（資料夾 700）；加上 `--data-dir DIR` 就寫到另一個資料夾。通關密語錯誤、檔案被改過或不完整時，什麼都不會寫入。如果那裡已經有一把不同的金鑰或 CA，它絕不會直接取代：它會停下來並說明原因；加上 `--force` 才會取代，舊檔案保留為 `<名稱>.replaced-<時間>`。那裡已經是同一把金鑰則沒有問題。`--passphrase-file PATH` 會從檔案的第一行讀取通關密語，給腳本使用。伺服器啟動時一樣會檢查這把金鑰是不是屬於這個資料庫。

如果金鑰真的遺失了，請停止伺服器，然後用以下指令重新開始：

```bash
uv run --no-sync python -m forgeyard secrets reset --yes
```

它會產生一把新的金鑰，並捨棄舊金鑰加密的內容：伺服器的 Hugging Face 權杖（以及各部署自己的）要重新設定，模型副本會用新的內部金鑰重新啟動。雙重驗證的驗證器 App 也會被移除：這些人改用密碼登入，再重新加入自己的驗證器。

## 查看模型或推論引擎

打開 **模型**。**目錄** 每個模型一張卡片。上方的標籤算出每種類型有幾個模型（*對話*、*嵌入與重排序*、*文字分類*、*語音*、*圖片*、*影片*、*視覺*、*LoRA adapter 模型*）；點一個就只顯示那個類型（網址會記住，例如 `?type=speech`），點 **全部** 顯示所有模型。卡片寫出模型的類型、名稱和來源，是否 **已部署**（幾次）、在幾台機器 **有快取** 或 **尚未下載**，每台機器一個點（綠色：那台機器的模型快取有它），一行重點（格式、大小、參數量、授權），以及能跑它的推論引擎；LoRA adapter 則寫出它的基礎模型。**部署** 在卡片上；**下載到…** 和 **移除** 在 **⋯** 選單。

**推論引擎** 分頁每個推論引擎一張卡片，依它服務的模型種類分組。上方的標籤算出推論引擎數量、有新版本的數量和每種硬體（NVIDIA、AMD、CPU）的數量，點了也會篩選（`?filter=newer`、`?filter=amd`…）。

點名稱打開它的頁面（其他地方的名稱也都連到這些頁面：**服務中**、部署的頁面、機器的模型快取、**下載到…**）。所有登入的人都可以查看。兩種頁面最上面都是一張卡片：名稱、狀態、一個大數字、主要動作、放其他動作的 **⋯** 選單，以及一排重點數字。下面是分頁；分頁記在網址裡（`?tab=machines`），舊的區段連結（`#updates`、`#trials`、`#params`…）會打開放那個區段的分頁。

**模型頁面**（`/models/<name>`）：大數字是用第一個推論引擎的預設值，一份副本需要的 GPU 記憶體（沒有估算時是大小）；重點數字是用途、格式、大小、參數量、上下文、授權、部署數，以及幾台機器有快取。主要動作是 **部署**（adapter 是 **與基礎模型一起部署**）；**下載到…**、**顯示名稱**（管理員；例如把 `accept-qwen3-4b` 顯示成 *Qwen3 4B*，名稱本身不會改變）和 **移除** 在 **⋯**。分頁：

- **重點**：一句話說它能不能部署（*可以部署：2 台機器放得下，2 台有快取*、*尚未下載*、*放不下*、放得下的機器都離線、沒有推論引擎，或它是 adapter），下面四張卡片：放得下的機器、快取、部署和推論引擎。
- **機器**：每台機器的模型快取裡有沒有這個模型（以它的 agent 最後一次回報為準，附在那裡的大小和誰在用）、一份副本現在**放不放得下**（先看 GPU，再看 CPU；和部署頁面同一個估算，用推論引擎的預設值），以及它會用的推論引擎變體和那個映像檔或程式現在是否在那裡。在表格上方選另一個推論引擎，就會看到那個推論引擎的結果。**部署到這裡** 和 **下載到這裡** 會從那台機器開始。
  - 沒有推論引擎能用的 GPU 的機器（例如 faster-whisper 遇到 AMD APU：它的 CTranslate2 只能在 CUDA 上執行），會改看它的 CPU：*放得下（用 CPU）*，並寫出一份副本會用掉機器系統記憶體中的多少。在 APU 上，這是系統記憶體，不是分給 GPU 的那一塊（例如 31 GiB，而不是 GPU 的 96 GiB）。**部署到這裡（用 CPU）** 會開啟部署頁面，**執行於** 已選 **僅 CPU**（`gpus: 0`）。
  - 映像檔或程式不在那裡時，會寫出部署啟動時它怎麼來：由機器自己拉取（或下載）、經由伺服器（設成經由伺服器取得檔案的機器），或先直接取得、失敗時改經由伺服器；有機器的映像檔清單列出它時，也會寫出映像檔大小。
- 這個模型的 **部署**，和 **可以執行它的推論引擎**（各自連到推論引擎頁面）。
- **檔案**，收成一行（機器會下載幾個檔案、總大小、模型檔）；**顯示檔案** 會列出每個檔案和大小，以及儲存庫裡不會下載的其他檔案（其他量化版本和投影器檔）。
- **詳細資料**：來源與版本（附 Hugging Face 連結）、授權、任務和它在 `/v1` 底下回應的路徑、架構。

**推論引擎頁面**（`/models/engines/<name>`）：大數字是它的版本，下面是上次檢查的結果；重點數字是它提供什麼、能跑的硬體、映像檔、變體數和上次檢查。上次檢查找到新版本時，主要動作是 **檢視更新**。**⋯** 裡有 **試跑**、**下載到…**，管理員還有 **複製成自訂推論引擎**（內建推論引擎）或 **編輯** 和 **刪除**（自訂推論引擎）。分頁：

- **重點**：一句話（就緒、有新版本、沒有機器有它需要的硬體，或還沒取得到任何機器），下面四張卡片：變體、已有它的機器、能跑的模型和更新（自訂推論引擎是它的試跑）。
- **變體**：每種硬體的映像檔或程式、映像檔是否以 digest 釘選、機器需要什麼；接著是 **機器**：每台機器會用的變體，以及映像檔是否已在那台機器的容器引擎裡（以它最後一次列出的映像檔為準），或程式是否在模型快取裡；不在時，寫出它怎麼來和大小，和模型頁面一樣。打開頁面時，連線中的機器如果上次列出映像檔已超過十分鐘，會重新列一次；**重新列出** 會立刻再問一次。離線的機器顯示它最後一次的清單。
- **能跑的模型**：使用它的目錄模型和部署。
- **更新**：新版本（內建推論引擎）、複本的來源（複本），以及它的試跑紀錄。
- **離線**：把映像檔帶到連不到 registry 的機器的指令。
- **詳細資料**：它服務什麼、在哪個路徑、讀哪些格式、怎麼共用 GPU，以及 **參數**（收成一行：預設值和範圍）。

## 查看推論引擎有沒有新版本

Forgeyard 把每個內建推論引擎釘選在一個版本（vLLM 0.35.0、llama.cpp 1.0.0…），只在自己的版本裡、測試過後才更新。想知道上游這段期間有沒有發布更新的版本，管理員可以打開 **模型 → 推論引擎**，按 **檢查推論引擎有沒有新版本**。這個檢查不會定時執行，也不會改變任何東西：它只讀取資料。

伺服器會透過自己的[網路規則](reference.md#models)（只連 https 和公開位址；你網路裡的鏡像站用 `MODEL_ALLOW_PRIVATE_HOSTS`），向每個內建變體**自己的**映像檔儲存庫（Docker Hub 或 GHCR）查詢它的標籤，再向 GitHub 讀取找到的版本的版本說明。大約要半分鐘（最多一分半鐘）。結果會保留到下次檢查，並記下檢查的時間和執行的人，所有登入的人都看得到；每次檢查都會記在稽核紀錄裡。

- **推論引擎清單** 在每張卡片上顯示結果：*有新版 0.36.0*、*有較新的建置*、*已是最新* 或 *無法檢查*（registry 或 GitHub 連不上時；滑鼠移到標記上會說明原因，其他推論引擎照樣會檢查）。有新版本或新建置的推論引擎還有 **查看**，會打開它頁面上的「更新」分頁。上方有一個標籤算出數量（*6 個有新版本*，點了只顯示這些），標籤下面那一行寫 *上次檢查：… · 再檢查一次*。
- **推論引擎頁面** 有一個 **新版本** 區段，每個較新的版本一塊，最新的在最前面：
  - 哪些變體有那個版本的映像檔，附上它的標籤和現在的 digest，以及其他變體為什麼沒有（例如 *docker.io/vllm/vllm-openai 沒有 v0.36.0-cu129 映像檔；這個變體的映像檔只到 0.32.0*：vLLM 在 0.33 之後就沒有再發布 CUDA 12.9 的映像檔）。行程變體（`cpu-process`）只有在發布版本提供同一種壓縮檔和它的 SHA-256 時才會包含；
  - 版本說明的連結，以及說明裡提到的、這個推論引擎會傳入的參數和設定（釘選 0.32.0 時找到的 vLLM 0.34.0 提到 `--gpu-memory-utilization`，它的預設值和意義都變了）。請先讀這些：新版本可能改變預設值和記憶體用量，而 Forgeyard 的估算是用目前釘選的版本量測的。

怎樣算是較新的版本：以映像檔發布的**穩定**版本，而且標籤形式和內建的一樣（`v0.32.0-cu129` 變體對應 `v0.36.0-cu129`）。候選版本（rc）、每日建置和特定模型專用的映像檔一律不列；GitHub 上已發布、但映像檔還沒出來的版本只會提一下。每個較新的版本都會列出，你可以選跨度比較小的那個。只用會移動的標籤發布的推論引擎（stable-diffusion.cpp 的 `master-cuda`），在標籤指向較新的映像檔時會顯示**有較新的建置**。Forgeyard 自己的視覺映像檔不檢查：它跟著 Forgeyard 的版本一起更新。

## 試用推論引擎的新版本

檢查找到較新的版本之後，管理員可以在不動到內建推論引擎的情況下試用它。在推論引擎的頁面上，**新版本** 裡的每個版本都有 **試用這個版本** 按鈕。它會建立一個**自訂推論引擎**：內建推論引擎的複本，改用那個版本的映像檔，名稱是 `<推論引擎>-x-y-z`（例如 `vllm-0-36-0`，名稱可以修改）。其他都不會變：內建推論引擎維持原樣，在你自己選擇之前，不會有任何部署改用這個複本。

建立之前，對話框會先說明：

- **複本包含哪些變體**：有新版本映像檔的變體。沒有映像檔的變體不會包含，並附上原因（vLLM 0.36.0 沒有 CUDA 12.9 的映像檔）；需要那個變體的機器會繼續使用內建推論引擎。行程變體（`cpu-process`）只有在發布版本提供同一種壓縮檔和它的 SHA-256 時才會包含。
- **簽章**：llama.cpp 會為它的映像檔和發布壓縮檔簽章（GitHub 建置證明，artifact attestation）。Forgeyard 建立複本時會逐一檢查簽章；只要有一個驗證不過或找不到，就不會建立複本。如果完全無法檢查簽章（伺服器連不到 GitHub 或 Sigstore），對話框會說明原因，並提供 **不驗證，照樣建立**：這樣建立的複本，在所有顯示簽章的地方都會標示為 *未驗證*，稽核紀錄也會記下是誰做的選擇。vLLM、vLLM-Omni 和 speaches 沒有提供簽章，stable-diffusion.cpp 只附上沒有簽章的建置紀錄：它們的複本只以 digest 釘選，對話框和頁面都會清楚說明。
- **要先讀什麼**：新版本可能改變參數、預設值和記憶體用量。複本會沿用內建推論引擎原本的參數，而 Forgeyard 的估算是以內建的版本量測的。對話框會再列一次版本說明提到的參數，並附上版本說明的連結。

按 **建立複本** 時，Forgeyard 會重新查詢每個映像檔標籤指向的內容。只要有標籤指向的映像檔和你檢查時不同，就什麼都不會建立：請再檢查一次，然後再試用。每個映像檔都以 digest 釘選，並記下 Forgeyard 辨認它所需要的 ID（和內建映像檔記錄的 ID 相同）。所以複本的映像檔可以**經由伺服器**送到連不到 registry 的機器、用 `docker load` 載入後可以**離線執行**，也會出現在機器頁面上、可以用 **移除** 刪掉，和內建的映像檔一樣。建立複本會以 `recipe.created` 記進稽核紀錄，並寫明它的來源。

複本的頁面會說明它的來源、建立時間和建立者，每個變體釘選的 digest 和驗證了什麼（簽章的 workflow 和建置紀錄，或是 *上游未簽章*），以及哪些變體沒有包含。目錄中為內建推論引擎設定的推論引擎參數（例如 Qwen3-Reranker 給 `vllm-pooling` 的 `--hf-overrides`），也同樣適用於它的複本。

要使用複本，建議先[試跑](#try-out-a-new-engine-version-before-switching)，再到部署的 **編輯** 頁面把部署換過去（[把部署換到推論引擎的其他版本](#move-a-deployment-to-another-engine-version)），或用它部署一個模型（在部署頁面選它當推論引擎），先和內建推論引擎比較過，再把其他部署換過去。複本頁面上的 **下載到…** 可以先把它的映像檔下載到機器上（[預先下載推論引擎](#download-an-engine-ahead-of-time)）。用完之後請刪除複本：還有部署在使用時無法刪除。刪除之前，請先從各台機器移除它的映像檔（機器頁面的 **推論引擎的映像檔**）：複本刪除之後，Forgeyard 就不再把那個映像檔當成自己的。

## 換推論引擎版本前先試跑

把部署換到推論引擎的新版本之前，可以先**試跑**：Forgeyard 會在一台機器上用它暫時部署一個模型，大約幾分鐘，檢查完再移除。通常是試跑用[試用這個版本](#try-a-newer-version-of-an-engine)建立的複本，不過任何推論引擎都能試跑；試跑內建推論引擎，可以得到它的複本拿來比較的基準數字。管理員和操作員可以開始和取消試跑；所有登入的人都能看到結果。

1. 打開推論引擎的頁面（**模型**，**推論引擎** 分頁，再點推論引擎），按 **試跑**。
2. 選一個這個推論引擎能提供的**模型**，以及一台**機器**（能執行這個推論引擎某個變體的機器；離線的機器不能選）。**參數**會沿用這個模型在內建推論引擎上的部署（如果有的話），讓試跑的方式和目前提供服務的方式一樣；沒有的話就用推論引擎的預設值。你也可以在對話框裡修改（context、並行數，GPU 上可以選 **獨占** 或 **共用 VRAM**），進階參數則維持原本的值。
3. 對話框會顯示估算，以及目前放不放得進那台機器；放不下時會像一般部署一樣說明原因。如果機器上還沒有這個推論引擎的映像檔，對話框也會提醒：試跑會先拉取映像檔，可能要花上好幾分鐘（vLLM 的映像檔大約 9 GiB）；同一個頁面上的 **下載到…** 可以預先下載。
4. **啟動時限**限制啟動的時間，下載也算在內（預設 30 分鐘，可以設 5 到 180 分鐘）。按 **開始試跑**。

試跑的部署是**隔離**的：它沒有路由，所以不會出現在 `/v1/models`，任何 API 金鑰或試用區都無法呼叫它，閘道也不會替它記錄用量或費用。它不會休眠，也不會被自動調整副本數；服務中頁面只會把它列為進行中的試跑，機器頁面則把它佔用的卡標示為推論引擎的*試跑*。試跑進行期間，推論引擎和模型都不能刪除。一台伺服器同時最多四個試跑，每個推論引擎一個。

接著 Forgeyard 會直接對副本送出檢查（帶著副本的內部金鑰，和 **試試看** 一樣）：

| 檢查 | 內容 | 未通過的情況 |
|---|---|---|
| **啟動** | 多久才就緒，分段列出（模型、映像檔、推論引擎），並和內建推論引擎上次啟動同一個模型的時間比較 | 無法放置、啟動失敗（會保留它最後的輸出），或在時限內沒有就緒 |
| **記憶體** | 它在 GPU 上（或機器 RAM 中）用了多少：就緒後的機器讀數減去推論引擎啟動前的讀數，各取幾次，並和副本預留的量比較 | 用量超過預留的量（考量忙碌的卡上讀數會有誤差，容許 5%） |
| **回應** | 先送一個請求暖機，再依模型種類送五個：對話（固定的問題，temperature 0，最多 128 個 token）、嵌入、重排序（關於巴黎的句子必須排第一）、文字分類、語音轉文字（測試音檔裡的話）、文字轉語音、圖片（一張）、視覺 | 有回應不是該種類的格式，或是錯誤 |
| **延遲** | 那五個請求的 p50 和 p95，以及第一個請求的時間 | —（只顯示，不評判） |
| **回應比較** | 如果內建推論引擎上同一個模型的部署已經就緒，會把同樣的請求送給它一次，比較兩邊的回應是否相同 | —（新版本的回應可能不一樣：請兩邊都看過） |

影片不會送請求（產生一段影片要好幾分鐘），只檢查它的啟動和記憶體。如果這張卡也有其他工作在使用，記憶體量測只能當作參考，檢查結果也會註明。如果這段期間其他工作釋放了記憶體，或機器沒有及時傳來讀數，記憶體就會標示為**未量測**：檢查和結果都會用文字說明原因，不會顯示數字。沒有任何檢查未通過，試跑就算**通過**。通過之後，或有檢查未通過、你按了 **取消試跑**、超過時限，或試跑期間伺服器重新啟動時，它的部署都會被移除。試跑會記進稽核紀錄：先是 `engine_trial.started`，之後是 `engine_trial.finished` 或 `engine_trial.cancelled`。

推論引擎頁面的 **試跑紀錄** 會保留每次試跑，最新的在最上面：模型、機器、執行者和結果。按 **檢查項目** 會展開那次試跑的表格（量測值、比較基準、說明），以及它和內建推論引擎的比較：內建推論引擎上同一個模型的部署（上次啟動的時間和預留的量），以及內建推論引擎最近一次通過的試跑（啟動時間、記憶體和延遲）。**推論引擎** 分頁的那一列會顯示最近一次的結果；部署的 **編輯** 頁面也會說明所選版本上次試跑的結果（*上次在 gpu-01 上用 qwen3-0.6b 試跑：通過*），或還沒有試跑過。這些都只是參考資訊：沒有試跑過的版本，也一樣可以換過去。

用程式操作：`POST /api/recipes/{name}/trials`（[參考資料](reference.md#trial-runs-through-the-api)）。

## 把部署換到推論引擎的其他版本

部署可以在內建推論引擎和用[試用這個版本](#try-a-newer-version-of-an-engine)建立的複本之間切換，例如從 `vllm`（vLLM 0.35.0）換到 `vllm-0-36-0`，之後再換回來。部署的名稱、提供服務的模型名稱、API 金鑰和路由都不變，用戶端只會遇到一次重新啟動。

1. 在部署的頁面選擇 **編輯**（管理員和操作員）。
2. 在 **推論引擎** 底下的 **推論引擎版本** 選擇版本：內建的版本，以及每個用同樣方式提供這個模型的複本。沒有複本的推論引擎只會列出自己，並附上它頁面的連結，可以在那裡檢查有沒有新版本。
3. 表單會改成新版本的參數。**儲存後會發生什麼** 會列出推論引擎的變更、新版本不接受的參數（會被拿掉）、副本怎麼重新啟動，右側則是新的估算（複本計算記憶體的方式可能不同）。現在放不下的版本，會和其他修改一樣被拒絕。
4. 按 **儲存並重新啟動**。

副本會像其他修改一樣重新啟動：有多個副本時一次一個，模型會持續回應。只有一個執行中的副本時，新的就緒之前模型不會回應，表單會在你儲存之前先說明：

- 大約多久：依它上次啟動的時間（來自它的事件）；沒有的話，依這台伺服器上同一個推論引擎其他部署最近幾次啟動時間的中間值；再沒有，就用這個推論引擎一般的啟動時間（vLLM 在 A100 上大約兩分鐘，llama.cpp 只要幾秒）；
- 新版本的推論引擎第一次啟動可能比較久（它可能要先編譯）；如果機器上還沒有它的映像檔，會先下載（[先下載好](#download-an-engine-ahead-of-time)）；
- 怎麼避免這段空檔：在機器放得下兩個副本時，在同一次修改裡把 **副本** 調成 2（新副本會先啟動），或開啟自動調整副本數；如果部署的路由有雲端層，這段期間可以使用雲端的 API 金鑰會改由雲端層回應。

它只是說明：儲存後的行為和以前一樣。要在舊版本旁邊先啟動新版本，卡上必須放得下兩份，共用的 GPU 常常沒有這個空間，所以 Forgeyard 不會替你這樣做。

要換回來，再選一次內建推論引擎就好。這次變更會以 `deployment.changed` 記入稽核紀錄，包含 `recipe`（換之前和換之後）、兩個版本和被拿掉的參數；部署的事件會寫 *engine vllm → vllm-0-36-0*。部署的頁面會註明它執行的是複本（*執行的是複本：vLLM 0.36.0（以 vllm 為基礎）*）。之後的 Forgeyard 版本把內建推論引擎升到複本的版本或更新時，複本的頁面會說明：先把部署換回來，再刪除複本。不會有任何東西自動切換。

用程式修改：`PATCH /api/deployments/{id}` 加上 `"recipe"`（[參考](reference.md#change-a-deployment-through-the-api)）。

## 預先下載推論引擎

推論引擎頁面（內建推論引擎或複本）上的 **下載到…** 只會把推論引擎下載到你選的機器：每台機器會執行的變體的映像檔（依它釘選的 digest），或它的行程程式（用 SHA-256 核對）。不含模型，也不會啟動任何東西。管理員和操作員可以使用。例如在把部署換過去之前，先把 9 GiB 的 vLLM 映像檔放到機器上。

1. 打開推論引擎的頁面（**模型** 的 **推論引擎** 分頁，再點推論引擎），按 **下載到…**。
2. 勾選機器。每一行會寫出那台機器會拿到的變體，以及能不能下載：**放得下**、**已經在這裡**、**下載中**、**離線**、**請更新 agent**，或是 **沒有適用的變體**（並說明原因：這個推論引擎沒有能在那台機器上執行的變體，例如機器上沒有 vLLM 支援的卡）。
3. 按 **下載到 N 台機器**。

進度會顯示在推論引擎的頁面上（機器表格裡，以及 **這個推論引擎的下載** 底下），也會顯示在每台機器的頁面上，並可以 **取消**。設成經由伺服器下載的機器，會經由伺服器拿到映像檔（[經由伺服器把模型送到離線機器](#give-an-offline-machine-models-through-the-server)）：複本的映像檔和內建的一樣，會依建立時記下的 ID 經由伺服器傳送。每次要求和取消都會記入稽核紀錄（`engine.download_requested`、`engine.download_cancelled`），刪除推論引擎時，它正在進行的下載也會結束。API 見[參考資料](reference.md#download-a-model-ahead-through-the-api)。

## 部署之前先下載模型

**下載到…**會現在就把模型，以及預設也把它的推論引擎，放進你選的機器的模型快取，這樣在那台機器上部署時就不用等下載。不會啟動任何東西。admin 和 operator 可以使用。

1. 打開 **模型**（**目錄** 分頁），打開模型那一列的 **⋯** 選單，按 **下載到…**。或打開機器的頁面，在 **快取中的模型** 上方按 **下載模型到這裡…**，再選模型。
2. 勾選機器。每一行會說明那台機器能不能下載：
   - **放得下**：要下載多少、可用的磁碟空間，以及會一起抓的推論引擎；
   - **已經在這裡**：模型（和推論引擎）已經在那台機器的快取裡；
   - **下載中**：那台機器上已經在下載這個模型；
   - **離線**、**沒有模型快取**、**磁碟空間不足**（模型加上 1 GiB 的保留空間）；
   - **請更新 agent**：1.4 以前的 agent 不能先下載。
3. **連同推論引擎** 預設是勾選的。依你選的配方（預設是第一個能跑這個模型的配方，和部署頁面一樣），抓那台機器會用到的東西：process 變體的推論引擎壓縮檔，或容器變體的映像檔（和部署時一樣 pull）。取消勾選就只下載模型。
4. 按 **下載到 N 台機器**。

進度會顯示在目錄裡模型那一列的下方、模型的頁面上，以及每台機器的頁面上，文字和進度條與部署的下載相同。目錄只在下載進行中，或失敗後一天內列出它；模型的頁面會保留每台機器最近的一次下載。下載完成的那一行只寫模型什麼時候、怎麼來的（*9 天前下載完成，經由伺服器*）。推論引擎的映像檔在不在機器上，不寫在這一行：它之後可能被移除或換掉，所以推論引擎頁面和部署頁面會顯示它現在的狀態。**取消** 會立刻停止那台機器上的下載；已經在磁碟上的部分會保留，再按一次 **下載到…** 就從那裡繼續。如果機器下線，下載會等 agent 回來後繼續。下載完成後，機器的 **快取中的模型** 會列出這個模型，部署這個模型時排程也會優先選這台機器。

每次要求和取消都會記入稽核紀錄（`model.download_requested`、`model.download_cancelled`）。從 URL 下載的單一 GGUF 檔沒有公布的 checksum：由伺服器要求下載的機器（模型的副本放在那裡，或 **Download to…**）第一次完整下載後，會記下它的 SHA-256，之後每次下載都必須相符（`model.checksum_recorded`）。API 見[參考資料](reference.md#download-a-model-ahead-through-the-api)。

自己連不到 Hugging Face 或 GitHub 的機器，會經由伺服器取得檔案：請看下一節，以及[讓沒有網路的機器執行模型](#run-a-machine-without-internet-access)。

## 經由伺服器把模型送到離線機器

自己沒有網路的機器（在防火牆後面、DNS 被過濾，或只能透過 SSH tunnel 連到），一樣可以下載模型、推論引擎的壓縮檔和有釘選的推論引擎映像檔：**由伺服器去抓，再把資料轉給它**，伺服器不存任何檔案。agent 用它原本連伺服器的方式提出要求：由機器往外連，走 HTTPS、使用它釘選的 CA 和機器憑證，所以只要原本能承載 agent 連線的路（例如 `ssh -R 7860:…` tunnel）都能用。機器和 tunnel 都不用改。從加入這種機器到部署好模型的完整流程，請看[讓沒有網路的機器執行模型](#run-a-machine-without-internet-access)。

1. 打開機器的頁面（admin）。在 **設定** 分頁設定 **下載時的網路連線**：
   - **自動**（預設）：先直接下載；一旦那台機器連不到來源（名稱解析失敗、連線被拒、被重設或逾時、網路無法連線），這次下載剩下的部分，以及之後一小時內從那個主機的下載，都改經由伺服器。HTTP 錯誤（檔案不存在、權杖被拒）或 checksum 不符不會切換：伺服器也會得到同樣的結果。
   - **一律經由伺服器**：給完全沒有網路的機器。它不會先直接試，所以不用先等一次失敗。
   - **只直接下載**：永遠不經由伺服器。
2. 照常部署，或使用 **下載到…**。進度會在部署的頁面、目錄裡模型的下方、模型的頁面和機器的頁面上顯示 *經由伺服器下載模型：…/…*，完成的下載會在模型和機器的頁面上顯示 *…下載完成，經由伺服器*。對設成一律經由伺服器的機器，**下載到…** 對話框會標示 *經由伺服器*。

不變的部分：中斷後 agent 會從磁碟上已有的部分繼續下載（伺服器會把 `Range` 轉給來源）、會重試、按 **取消** 會立刻停止，而且每個檔案都像直接下載一樣檢查（大檔的 SHA-256、小檔的 git blob id、推論引擎的壓縮檔釘選的 SHA-256、URL 模型記下的 SHA-256）。在路上被改過的檔案會被拒絕並刪除，所以伺服器並沒有因此多了任何它原本做不到的權限。

不同的部分：

- 受限模型由伺服器用它自己的 Hugging Face 權杖（**模型 → 來源**），或部署自己的權杖下載。設成 **一律經由伺服器** 的機器完全不會收到權杖。
- 套用伺服器自己的模型來源規則：只限 https 和公開位址（除非設了 `MODEL_ALLOW_PRIVATE_HOSTS`），URL 模型只限允許的主機。
- 伺服器只轉送那台機器現在應該下載的東西（它上面部署的副本，以及它的 **下載到…** 要求）；取消下載或刪除部署後，幾秒內就會關閉。同時經由伺服器的下載每台機器最多兩個、全部最多四個；其他的會排隊等。
- 每個位元組都會經過伺服器的網路兩次（從來源進來、送到機器出去），所以連得到網路的機器請維持 **自動** 或 **只直接下載**。
- 排程不再因為某台機器自己下載不到模型而避開它：部署的頁面會顯示 *amd-01 could not reach huggingface.co just now; the model comes through the server*，或 *amd-01 downloads the model and the engine through the server (its internet access setting)*。

**從另一台機器**（1.4.1）。伺服器替這種機器從網際網路抓模型檔之前，會先問快取裡已經有這個模型的機器。其中一台把檔案送給伺服器（和它的 agent 做的其他事一樣，由機器往外連：沒有機器要開 port，tunnel 也不用改），伺服器再轉給要的機器，不存任何檔案。在區域網路上這比網際網路快，也省下伺服器的對外頻寬。不需要任何設定：

- **哪些機器會送**：任何一台 agent 是 1.4.1 以後、而且快取裡列出這個模型的其他機器，不論它自己能不能上網（完全沒有網路的機器也能送）。只會送它下載並檢查過的檔案，而且只依伺服器持有的 digest 指定。URL 模型要等它的 SHA-256 記錄下來後，才會從機器取得。
- **選哪一台**：先選有那個 GGUF 檔本身的機器，再選正在送的檔案比較少的。沒有那個檔案、已經在送兩個，或 10 秒內沒開始送的機器會被跳過，改問下一台，最後才用網際網路；這些都發生在提出要求的機器收到第一個位元組之前。送到一半中斷的機器會讓那次回應提早結束；下載會從磁碟上已有的部分繼續，伺服器會重新選來源。
- **檢查**：提出要求的機器照常檢查每個檔案。伺服器也會檢查經過的完整檔案，並保留最後一段直到相符才送出：副本不符的機器在一小時內不會再被要求送那個檔案，稽核紀錄會寫出是哪台（`node.relay_copy_refused`），檔案會從別處重新開始。請從那台送出檔案的機器的快取移除這個模型，再重新下載。
- **你會看到**：*經由伺服器從 gpu-host 下載模型：…/…*、*…下載完成，經由伺服器，來自 gpu-host*，有機器能送出時，**下載到…** 會顯示 *經由伺服器，來自 gpu-host*。
- 只有經由伺服器取得檔案的機器會用到（**一律經由伺服器**，或 **自動** 且連不到來源之後）。連得到網際網路的機器仍然直接下載。
- 受限模型可能這樣送到一台機器而不用到任何 Hugging Face 權杖，因為另一台機器已經有它。和以前一樣，每台機器拿到什麼由伺服器決定。
- 推論引擎的壓縮檔仍然經由伺服器從網際網路取得：agent 解開壓縮檔後就會刪掉它，所以沒有機器有壓縮檔可以送。

**推論引擎的映像檔**（container 變體）在 recipe 以 digest 釘選時也會經由伺服器，所有內建 recipe 都是如此：

- 映像檔不在機器上時，agent 照常 pull（**自動**）；pull 連不到 registry（`lookup ghcr.io: no such host`、逾時）時改經由伺服器，之後一小時內同一個 registry 的映像檔也一樣。設成 **一律經由伺服器** 時完全不會先試 registry。
- 伺服器依 Forgeyard 為這個映像檔記下的 digest（`forgeyard/recipes/images.lock.json`），用 registry 發的匿名 pull token 讀取**那台機器平台**（amd64、arm64）的 manifest，再依 digest 提供那份 manifest、它的 config 和每一層。那份 manifest 沒列的 digest 一律不給，完整的一層經過時也會檢查。
- agent 把每一份都和它的 digest 比對，先放在模型快取的 `.partial/image-…` 底下（中斷後從那一層接續；**移除未完成的下載** 會清掉），組成 `docker load` 和 `podman load` 都接受的封存檔、載入、加上 recipe 的 tag，並且只有在載入的映像檔符合記錄的 id 時才執行，和手動載入的映像檔一樣。之後刪除這些檔案。
- 進度會顯示 *經由伺服器拉取映像檔：120 MiB/300 MiB，3/7 層*，接著是 *載入中*。每一層都會經過伺服器的網路兩次，和模型檔一樣。
- 只用 tag 指定的映像檔（自訂 recipe 的，或你自己建置的）不能經由伺服器：沒有記錄的 digest 可以比對。請改用上傳，或從另一台機器複製（接下來兩節）。Forgeyard 自己的 vision 映像檔從 1.4.1 起有釘選，會經由伺服器送過去。

機器的 agent 必須是 1.4 以後的版本；較舊的 agent 不管設定都會直接下載，設定欄位也會提示你更新它（agent 能轉送模型、但還不能轉送映像檔時也會提示）。要送檔案給其他機器，agent 必須是 1.4.1 以後的版本；提出要求的機器只要 1.4。

## 把推論引擎的映像檔上傳到機器

管理員可以從 console 把映像檔放到機器上：不能經由伺服器的映像檔（自訂 recipe 只用 tag 指定的映像檔、自己建置的映像檔），或那台機器要 pull 很久的映像檔。

1. 在已經有這個映像檔（或能 pull 它）的機器上存成檔案：

   ```bash
   sudo docker save ghcr.io/example/engine:1.2 | gzip > engine.tar.gz
   ```

   `podman save` 也可以。有釘選的映像檔請先依 digest pull 並加上 tag，做法和[離線機器](#offline-machines)一樣，這樣檔案裡就是那個映像檔、而且是 recipe 的 tag。
2. 打開目標機器的頁面 → **推論引擎的映像檔** → **上傳映像檔**，選擇檔案，按 **上傳**。對話框會顯示已送出多少，接著顯示 *正在載入 … 的容器引擎…*。
3. 載入完成後，對話框會列出檔案裡的每個映像檔：它的 tag、id，以及它是哪個 recipe 的映像檔。*llama-cpp (vulkan) 釘選的映像檔，已用記錄的 ID 核對*：那台機器上的部署不用 pull 就會使用它。*名稱和 … 的映像檔相同*：只用 tag 指定它的 recipe 會照樣使用。*不是任何配方的映像檔*：自訂 recipe 可以用它的 tag 指定它。

檔案從你的瀏覽器經過伺服器直接送到 agent，agent 一邊收一邊把它串流進 `docker load`（或 `podman load`）：伺服器只保留很小的緩衝，機器也不需要其他通往你電腦的路。容器引擎載入時會檢查每一層；中斷的檔案絕不會被載入。每台機器同時只能有一個上傳，全部最多兩個；檔案最大為 `IMAGE_UPLOAD_MAX_GB`（沒設定時是 64 GiB）。機器的 agent 必須是 1.4 以後的版本、有 容器引擎，而且在線上。每次上傳和失敗的原因都會記入稽核紀錄（`node.image_uploaded`）。

要複製另一台機器已經有的映像檔，不需要檔案：請看下一節。

## 從另一台機器複製推論引擎的映像檔

管理員可以把一台機器的 容器引擎裡的映像檔，經由伺服器複製到另一台機器（1.4.1）：只用 tag 指定的自訂 recipe 映像檔、在某台機器上自己建置的映像檔，或連不到 registry 的機器需要的映像檔。不會自動複製任何東西。

1. 打開目標機器的頁面 → **推論引擎的映像檔** → **從其他機器複製**。
2. 在 **來源** 選要複製的來源機器。它的 agent 會列出容器引擎裡的映像檔：每個映像檔的 tag、id、大小、平台，以及它是哪個 recipe 的映像檔。對話框只顯示 recipe 指定的映像檔（1.4.2）；勾選 **顯示所有映像檔** 才會顯示其他的，例如共用機器上別人的映像檔。
3. 選一個，按 **複製**。來源機器會用它自己的 tag 對它執行 `docker save`（或 `podman save`），送給伺服器，伺服器直接轉進目標機器的 `docker load`，只保留很小的緩衝。載入完成後，對話框會列出載入了什麼、它是哪個 recipe 的映像檔，以及 *The same image as on gpu-host (same content id)*：載入的就是來源機器上的那個映像檔。

注意事項：

- **信任**：只用 tag 指定的映像檔沒有記錄的 id，所以目標機器會執行來源機器在那個 tag 底下的任何東西。只從你信任的機器複製。有釘選的映像檔在執行前仍會以記錄的 id 檢查。
- `docker save` 的資料流事先不知道大小，也不能續傳：中斷的複製會從頭重來，目標機器不會從中斷的資料流載入任何東西。對話框會說明中斷，以及來源機器的說明，例如 *The copy broke off after 131072 bytes: gpu-host stopped sending, so nothing was loaded on gpu-01. gpu-host says: docker save failed: …*：先在那台機器上解決，再複製一次。
- 限制和上傳相同：每台目標機器同時只能有一個複製或上傳，全部最多兩個，最大 `IMAGE_UPLOAD_MAX_GB`；每台來源機器同時只能送一個。
- 來源機器的 agent 必須是 1.4.1 以後、有 容器引擎；目標機器是 1.4 以後、有 容器引擎。兩台都必須在線上。每次複製和失敗的原因都會記入稽核紀錄（`node.image_copied`，包含兩台機器和載入的 id）。

## 釋出機器上的磁碟空間

機器的頁面上有 **快取中的模型**：列出它的 agent 下載過的東西和大小。每個 Hugging Face revision 一列；有好幾個 GGUF 檔的 revision，底下每個檔案各一列。從 URL 下載的單一 GGUF 檔，以及 process 變體的推論引擎壓縮檔也會列出。清單上方是快取在那顆磁碟上占了多少，以及磁碟還剩多少可用空間。

- **移除** 會從那台機器刪除一個項目，管理員和操作員可以使用。那台機器上有部署正在使用這個模型時會被拒絕，該列也會指出是哪個部署：請先停止它。同一個 repository 的其他 revision 共用的檔案會保留，和 `hf cache rm` 的做法相同。之後需要這個模型的部署會在那裡重新下載。
- **移除未完成的下載** 會刪除未完成的下載留下的檔案。下載會從這些檔案接續，所以只有在不想再繼續那次下載時才刪除。那台機器上有下載正在進行時會被拒絕。
- 早於 1.4 的 agent 會列出模型但沒有大小，也不能刪除。請更新 agent。

每次刪除都會以 `model.cache_removed` 記入稽核紀錄，包含刪了什麼、釋出了多少空間。API 請見[參考文件](reference.md#a-machines-model-cache-through-the-api)。

### 推論引擎的映像檔

推論引擎的映像檔也占磁碟空間，recipe 換成較新的映像檔後，舊的會越積越多。機器的頁面在 **推論引擎的映像檔** 底下列出它們（1.4.2）：agent 目前列出的、由 recipe 指定的每個映像檔（有釘選的映像檔以記錄的 id 辨識，只用 tag 指定的映像檔以那個 tag 辨識），包含大小、指定它的 recipe，以及那台機器上使用它的部署。清單上方是容器引擎存放映像檔的位置還剩多少空間，前提是 agent 看得到那個目錄（在 container 裡執行的 agent 通常看不到）。容器引擎裡的其他映像檔只會計數：沒有 recipe 指定它們，所以它們不屬於 Forgeyard。

- **移除**（管理員）會從那台機器刪除一個映像檔。該列會先詢問，然後 agent 對它執行 `docker rmi`（或 `podman rmi`），絕不加 `-f`。完成後主控台會說明釋出了多少空間：最多是映像檔的大小，因為其他映像檔共用的 layer 會保留；agent 看得到容器引擎的磁碟時，也會顯示之後的可用空間。之後需要這個映像檔的部署會重新 pull（或經由伺服器取得，或由你再載入一次）。
- 以下情況會被拒絕，該列也會說明原因：那台機器上有部署正在使用這個映像檔（請先停止它）、agent 本身就是從這個映像檔執行的，以及容器引擎裡有任何 container 正在使用它，即使不是 Forgeyard 啟動的（容器引擎會保留這種映像檔；訊息會指出是哪個 container）。
- 沒有 recipe 指定的映像檔，絕不會提供刪除。
- agent 只會依 id 刪除它自己清單裡的映像檔：伺服器絕不會指定名稱要它刪除。有好幾個 tag 的映像檔會以那些 tag 刪除。
- 早於 1.4.2 的 agent 會列出映像檔，但不能刪除。請更新 agent。

每次要求 agent 刪除，都會以 `node.image_removed` 記入稽核紀錄，包含映像檔、它的 tag、指定它的 recipe，以及釋出了多少空間或沒有刪除的原因。API 請見[參考文件](reference.md#a-machines-engine-images-through-the-api)。

## 搬移模型快取

例如從 `/srv/forgeyard-models` 搬到較大磁碟上的 `/data/forgeyard-models`：

1. 停止在這台機器上執行的部署（各部署的頁面 → **停止**）。
2. 停止 agent，然後複製快取（快取使用相對連結，所以直接複製就可以）：

   ```bash
   sudo systemctl stop forgeyard-agent
   sudo rsync -a /srv/forgeyard-models/ /data/forgeyard-models/
   ```

3. 在 `/etc/forgeyard/agent.toml` 的 `[models]` 底下，設定 `cache = "/data/forgeyard-models"`，然後執行：

   ```bash
   sudo forgeyard agent config --get models.cache
   sudo systemctl start forgeyard-agent
   ```

4. 重新啟動這些部署。它們幾秒內就會啟動：不會重新下載任何東西。
5. 一切都正常運作後，刪除舊的資料夾。

如果用 Docker，請把快取 volume 的兩邊都改掉（`-v /data/forgeyard-models:/data/forgeyard-models`），也要改 `FORGEYARD_MODEL_CACHE`，然後重新建立容器。

## 輪替金鑰

- **API 金鑰**：在 **API 金鑰** 建立一把新的金鑰，放進你的程式，然後把舊的 **撤銷**。被撤銷的金鑰從下一個請求開始就失效。
- **機器的憑據**：撤銷這台機器，建立一個加入指令，然後在機器上用 `--rejoin` 重新加入：

  ```bash
  sudo forgeyard agent join --rejoin --join-token fyj_…
  sudo systemctl restart forgeyard-agent
  ```

  它會以一台新機器出現在頁面上；請移除舊的那一筆。
- **CA**：只有在必須更換時才換（它的金鑰外洩，或你要改用自己的憑證）。每台裝置都要重新信任新的 CA，每個 agent 都要用新的指紋執行 `forgeyard agent trust`（管理員可以在 **信任這台伺服器** 看到新指紋）。
- **`secret.key`** 目前還不能就地輪替。請像保護密碼一樣保護它（權限 0600，和資料庫備份分開存放）。

## 撤銷機器

1. 先停止或搬走在那台機器上執行的東西：只放在那台機器上的部署會無處可去。
2. **機器** → 該機器 → **撤銷**。它的憑據會失效，agent 會被中斷連線並結束（安裝的服務不會再重新啟動它），它的副本也會從閘道上移除。
3. **移除** 會把它從清單中移除。釘選在它上面的部署（部署時指定了這台機器）之後會自動安排到其他機器，原本選的 GPU 也會清掉：確認前的提問會列出這些部署，每個部署的事件和稽核紀錄（`machine.removed` 的 `unpinned`）也會寫明（1.7.3）。如果要把這台機器加回來，請用新的權杖重新加入（`forgeyard agent join --rejoin --join-token fyj_…`）。

伺服器已經連不到被撤銷機器上的 agent，所以不會停止那台機器上仍在執行的模型。請在機器上自行停止它們：`docker ps --filter label=forgeyard.agent` 會列出這些容器。

## 拒絕 bearer 憑據

從 1.7.1 起，機器用金鑰對證明自己的身分：agent 把私鑰放在它的狀態目錄（`identity.key`，權限 0600），伺服器只保存公鑰。
每次連線時，agent 會簽署伺服器給的一次性挑戰值，所以它送出的內容無法重複使用，也無法拿到別台伺服器使用。1.7.1 之前的
agent 用的是 **bearer 憑據**（`credential.json`）：任何人複製了這個檔案，就能冒充這台機器。

1. 把每個 agent 更新到 1.7.1 或更新的版本（**機器** → 該機器 → **更新 agent**）。更新後的 agent 第一次連線時會登記它的公鑰，
   伺服器隨即忘掉它的 bearer 憑據：舊的 `credential.json` 複本從此無效。用加入權杖加入的機器會拿到金鑰對，不會拿到憑據。
   agent 簽署的是它 `--server` 裡的主機名稱，伺服器拿它和收到的 `Host` 標頭比對。伺服器前面的反向代理必須保留這個標頭
   （nginx：`proxy_set_header Host $http_host;`，Traefik：`passHostHeader`，預設即開啟）。沒有保留的話，伺服器不會登記
   金鑰：機器保留憑據、照常上線，設定健康檢查會列出兩個主機名稱。
2. 打開 **開始使用** → **設定健康檢查**。還在用 bearer 憑據的機器都會列在這裡（**機器** 頁面也會顯示）。還沒更新的 agent
   在這段期間仍可用它的憑據繼續運作。
3. 一台都不剩之後，在伺服器的 `.env` 設定 `AGENT_KEY_REQUIRED=true` 並重新啟動。之後伺服器會拒絕所有 bearer 憑據，
   加入權杖也只給會送出公鑰的 agent 使用。還持有憑據的機器將無法連線：請更新它的 agent 並重新加入
   （`forgeyard agent join --rejoin --join-token fyj_…`）。

私鑰終究是一個檔案：整個狀態目錄的複本（備份、磁碟映像）仍然帶著這台機器的身分。請不要把狀態目錄放進共用的映像檔；
狀態目錄被複製過的機器，請撤銷它。

## 解除安裝 agent

在機器上執行和安裝時相同的指令，但把 `--join` 換成 `--uninstall`：

```bash
curl -fsS --cacert forgeyard-ca.pem https://192.168.1.20:7860/install.sh | sudo sh -s -- --uninstall
```

它會停止並移除服務和 `/opt/forgeyard`，但保留 `/etc/forgeyard/agent.toml`、憑據和模型快取，所以重新安裝時會帶回同一台機器。加上 `--purge` 會連設定和憑據一起刪除（之後請到 **機器** 頁面移除這台機器）。模型快取和 `forgeyard-run` 帳號永遠不會被刪除：如果需要，請自行移除。

不透過伺服器，手動移除：

```bash
sudo systemctl disable --now forgeyard-agent
sudo rm -f /etc/systemd/system/forgeyard-agent.service /usr/local/bin/forgeyard
sudo rm -rf /opt/forgeyard
```
