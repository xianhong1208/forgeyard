# 驗證過的硬體

[English](verified-hardware.md)

每個版本在打上 tag 之前，都會在真實的機器上驗收，不只是跑 CI。這一頁依硬體型號列出這些機器，以及每個版本通過的項目數，從 1.4.3
開始；前面先列出到目前為止每種機器上跑過哪些東西。

## 每種機器上跑過什麼

| 硬體 | 軟體 | 測過的內容 |
|---|---|---|
| NVIDIA A100 80GB PCIe（8 卡主機，使用 GPU 允許清單） | driver 580、CUDA 13.0、Docker | 加入伺服器與 GPU 允許清單；服務和任務以行程或容器執行，各自只看到分配到的顯示卡；vLLM 0.35（1.6.8 以前是 0.32；Qwen3-4B 對話、Qwen3 embedding 與 reranker、用 Qwen3-VL-2B 在對話中處理圖片與影片、用 Gemma 4 12B 在對話中處理音訊）、speaches 0.8.3（faster-whisper）、vLLM-Omni（Qwen3-TTS 文字轉語音、Stable Diffusion XL 與 Z-Image-Turbo 生成圖片、Wan2.1 生成影片）、llama.cpp 1.0.0 的 CUDA 版本（用 Qwen3-VL-2B 與 Qwen2.5-Omni-3B GGUF 在對話中處理圖片、音訊與影片，用 Qwen3-TTS 1.7B 與 Chatterbox Turbo GGUF 做文字轉語音）；用官方 OpenAI SDK 呼叫閘道；以容器映像檔執行 agent |
| AMD Ryzen AI MAX+ 395 與 Radeon 8060S（Strix Halo，gfx1151 APU，BIOS 切出 96 GiB 給 VRAM） | Ubuntu 24.04、ROCm 7.0.2、amd-smi 26.0.2 | 透過 `amdsmi` 函式庫偵測硬體（統一記憶體）、加入伺服器，並在連不到 Hugging Face 和 `ghcr.io` 的機器上用 llama.cpp 的 Vulkan 版本（在 b12242 上驗收）跑 Qwen3-1.7B GGUF，透過 `/v1` 提供服務；在 llama.cpp 1.0.0 的 Vulkan 版本上（同樣離線）測了對話中的圖片、音訊與影片（Qwen3-VL-2B 與 Qwen2.5-Omni-3B GGUF）以及文字轉語音（Qwen3-TTS 1.7B 與 Chatterbox Turbo GGUF）；用 stable-diffusion.cpp 的 Vulkan 版本生成圖片（Z-Image-Turbo GGUF），映像檔從檔案載入；vLLM 0.32 的 ROCm 映像檔（Qwen3-VL-8B，對話中的圖片） |
| AMD Instinct MI210 64GB（2 張卡，gfx90a） | ROCm、Docker | vLLM 0.35 的 ROCm 映像檔：Gemma 4 E2B 在對話裡帶語音、跨兩張卡的張量平行；透過 amdgpu RAS 計數器讀 ECC（1.6.9） |
| 沒有 GPU 的 x86-64 | Linux | llama.cpp 1.0.0 以行程執行（Qwen3-1.7B GGUF），同時跑在兩個 agent 上：負載分配，一台的推論引擎掛掉時自動轉到另一台；用 llama.cpp 在對話中處理圖片、音訊與影片（Qwen3-VL-2B 與 Qwen2.5-Omni-3B GGUF）；llama.cpp 1.0.0（Qwen3-TTS 1.7B GGUF 說中文與英文、Chatterbox Turbo）與 speaches（Kokoro 82M）的文字轉語音，並以 faster-whisper 聽寫確認內容；用 stable-diffusion.cpp 以行程方式生成圖片（Stable Diffusion 1.5 與 Z-Image-Turbo GGUF） |
| Google Gemini（`gemini-2.5-flash`） | 它的 OpenAI 相容端點 | 請求超過本機模型的 context 時溢出到雲端、串流、費用（含思考 tokens）與預算 |

還沒在真實硬體上檢查的：`llama-cpp` 配方的 ROCm 映像檔，以及在有 systemd 的主機上用單行指令安裝。影片生成已用 vLLM-Omni 檢查過（A100 上的 Wan2.1-T2V-1.3B，832x480、5 秒，以及從起始圖片產生影片的 Wan2.2-TI2V-5B）。NVIDIA 上的圖片生成已用 vLLM-Omni（A100 上的 Stable Diffusion XL 與 Z-Image-Turbo）與 stable-diffusion.cpp 的 CUDA 版本（A100 上的 Stable Diffusion 1.5 與 Z-Image-Turbo GGUF）檢查過。歡迎回報在其他機器上的結果（見 [CONTRIBUTING.md](../CONTRIBUTING.md)，英文）。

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

## 一個版本怎麼驗收

- **[`scripts/accept_all.py`](../scripts/accept_all.py)**，完整的回歸測試：在一台執行中的伺服器上，搭配真實的 agent 與真實的推論引擎，透過
  伺服器的 API、用官方 OpenAI SDK 呼叫 `/v1`，以及操作網頁主控台，檢查每一項已發布的功能。每項檢查回報 PASS、FAIL 或 SKIP 並附上原因；
  在那裡無法執行的檢查（例如共用的顯示卡上可用記憶體不夠）會被跳過，絕不算成通過。執行完會移除它建立的東西。
- **[`scripts/accept_vision.py`](../scripts/accept_vision.py)**，視覺模型：每個模型都以內建的 `vision` 配方部署，用一張已知的照片呼叫
  `/v1/vision/*`，再檢查各種拒絕情況與它記錄的用量。
- **[`scripts/accept_scale.py`](../scripts/accept_scale.py)**（1.5.0），閒置時休眠、喚醒和自動副本數：模型休眠並釋放記憶體，請求只會喚醒它一次，
  允許溢出的金鑰在這段時間由雲端服務，負載會增加一個副本，而在它上面的串流會在排空時完整結束。它也是 `accept_all.py` 的 `scale` 群組。
- **[`scripts/accept_sso.py`](../scripts/accept_sso.py)**（1.6.0），在真實的瀏覽器裡，以真實的 OpenID Connect 身分提供者檢查單一登入。
  它會暫時變更整台伺服器的登入設定幾分鐘，所以單獨執行，不是 `accept_all.py` 的群組；它變更過的東西都會還原。
- 其他 `scripts/accept_*.py` 腳本更深入地檢查單一功能（對話中的圖片、音訊與影片；文字轉語音；圖片與影片生成）；
  [docs/development.zh-TW.md](development.zh-TW.md) 列出了它們。

你也可以對自己的伺服器和機器執行同樣的腳本（[做法](guide/zh-TW/how-to.md#從頭到尾檢查一台伺服器)）。這些執行的原始紀錄不公開：裡面有
機器與網路的名稱。公開的只有硬體型號和數字。

## 機器

| 機器 | 用途 |
|---|---|
| NVIDIA A100 80GB PCIe，與其他工作共用的 8 卡主機（以 GPU 允許清單限制 Forgeyard 使用的卡） | GPU 推論引擎：vLLM、vLLM-Omni、llama.cpp（CUDA）、stable-diffusion.cpp（CUDA）、speaches、視覺映像檔 |
| AMD Ryzen AI MAX+ 395 與 Radeon 8060S（Strix Halo APU） | llama.cpp 與 stable-diffusion.cpp 的 Vulkan 版本、vLLM 的 ROCm 映像檔，以及 CPU；檔案與映像檔經由伺服器取得，代表沒有網際網路的機器 |
| AMD Instinct MI210 64GB，兩張 GPU 的主機（1.6.9） | 獨立 AMD 顯示卡上的 vLLM ROCm 映像檔、跨兩張卡的張量平行、AMD 的 ECC 讀數 |
| 沒有 GPU 的 x86-64 機器 | 以行程與容器執行的 CPU 推論引擎 |
| Google Gemini（`gemini-2.5-flash`） | 雲端層：溢出、費用與預算 |

## 各版本的結果

| 版本 | 執行內容 | 機器 | 通過 | 失敗 |
|---|---|---|---|---|
| 1.8.1 | 在發布的程式碼上（1.8.1rc3 加上主控台修正與測試圖片的更換）執行完整回歸測試（`accept_all.py`，所有群組）。1 項失敗，該群組重跑後通過：執行期間實驗室的對外網址指向一個用舊資料的主控台 preview，多模態群組的請求經過它而得到 401（重跑時 38 項全數通過）。略過 19 項：6 項是在 x86-64 CPU 機器上部署視覺、transformers 與批次 embedding 映像（該機器沒有容器引擎）；3 項資訊行；2 項需要能讀圖的對話模型；8 項需要第二台 CPU 機器、一天內到期的金鑰、不含個人預算的供應商預算，或雲端供應商的 embedding 模型 | A100 主機、AMD Strix Halo APU、x86-64 CPU 機器、Gemini | 644 | 0 |
| 1.8.1 | 閒置休眠、喚醒與自動調整 replica 數量（`accept_scale.py`），1 項失敗後重跑：一段 112 秒的串流在其 replica 開始下線 6 秒後就結束，測試來不及送出請求（重跑時 73 項通過）；略過 1 項：CPU 模型啟動得比最短的喚醒等待還快 | A100 主機、x86-64 CPU 機器、Gemini | 73 | 0 |
| 1.8.1 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），經由伺服器的對外網址 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.8.1 | 在實機上微調（#583）：在 A100 上對 1.7B 對話模型做 LoRA 與 QLoRA，以 vLLM 部署 adapter，被部署搶佔後從 checkpoint 接續與重試（在 1.8.1rc2 上；搶佔在 1.8.1rc3 加上 agent 修正後重跑）；在 AMD APU 上做 16 位元 LoRA，並把 adapter 部署到 A100 上 | A100 主機、AMD Strix Halo APU | 7 個情境 | 0 |
| 1.8.0 | 在 1.8.0rc1（程式碼相同）上執行完整回歸測試（`accept_all.py`，所有群組）。1 項失敗，該群組重跑後通過：一個主控台頁面遇到一次 `ERR_NETWORK_CHANGED`（重跑時主控台群組 35 項全數通過）。略過 21 項：6 項是在 x86-64 CPU 機器上部署視覺、transformers 和批次 embedding 映像檔，這台機器沒有容器引擎（改在容器裡的 CPU agent 上執行，見最後一列）；2 項 GPU 部署（圖片編輯和影片模型）在 A100 主機唯一允許的顯示卡上放不下；3 項資訊行；2 項生圖檢查要用能讀圖的聊天模型看產生的圖，當時沒有在執行；4 項需要第二台 CPU 機器；4 項需要有 embedding 的雲端模型、一天內到期的金鑰、登入的管理員沒有自己的預算，或啟動比最短喚醒等待還慢的 CPU 模型 | A100 主機、x86-64 CPU 機器、Gemini | 655 | 0 |
| 1.8.0 | 在 1.8.0rc1 上檢查閒置休眠、喚醒與自動調整 replica 數量（`accept_scale.py`）；略過 1 項：CPU 模型啟動得比最短的喚醒等待還快 | A100 主機、x86-64 CPU 機器、Gemini | 73 | 0 |
| 1.8.0 | 在 1.8.0rc1 上以真實的 Keycloak 檢查單一登入（`accept_sso.py`），第一次執行因 `ERR_NETWORK_CHANGED` 中止後重跑：主機上另一位使用者的容器每 20 秒重新啟動一次，每次都會重新連接 bridge 網路 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.8.0 | 上面略過的 CPU 部署，改在 A100 主機上容器裡的 CPU agent 執行：視覺（`accept_vision.py --device cpu`）37 項，transformers（`accept_transformers.py`）105 項，另有 4 項略過或資訊行，批次（`accept_all.py --only batch`）39 項，略過 1 項（批次頁面，完整回歸時已通過） | A100 主機的 CPU | 181 | 0 |
| 1.7.2 | 完整回歸測試（`accept_all.py`，所有群組），在 1.7.2 最後兩個變更之前的 commit 上執行，這兩個變更只改了文件和主控台的文字（#532、#534）。開始時 Ryzen AI MAX+ 395 離線，所以由 x86-64 CPU 機器擔任中轉機器；這次沒有第二台引擎機器。略過 23 項：vision、transformers 與 batch-embedding 映像檔在 x86-64 CPU 機器上的 6 個部署，這台機器沒有容器引擎；3 個 GPU 部署（兩個看得懂圖片的 chat 模型和圖片編輯），當時 A100 主機上唯一允許使用的那張卡有其他工作在用，放不下；3 行資訊；2 項圖片生成的檢查要用看得懂圖片的 chat 模型看生成的圖，當時沒有這樣的模型在跑；9 項需要第二台 CPU 機器（4 項）、第二台有容器引擎的機器、有 embedding 的雲端模型、一天內到期的金鑰、登入的管理員自己沒有預算，或啟動得比最短喚醒等待還慢的 CPU 模型 | A100 主機、x86-64 CPU 機器、Gemini | 625 | 0 |
| 1.7.2 | 閒置休眠、喚醒與自動調整 replica 數量（`accept_scale.py`），第一次執行失敗 3 項後重跑：Ryzen AI MAX+ 395 在那次執行中途加入，用的 port 沒有經過它的網路轉送，所以連不到它的副本；略過 1 項：CPU 模型啟動得比最短的喚醒等待還快 | A100 主機、x86-64 CPU 機器、A100 主機的 CPU 作為第二台 CPU 機器、Gemini | 73 | 0 |
| 1.7.2 | Ryzen AI MAX+ 395 回到線上後，以它作為中轉機器檢查中轉與映像檔上傳（`accept_all.py --only relay,images`） | A100 主機、Ryzen AI MAX+ 395、x86-64 CPU 機器 | 24 | 0 |
| 1.7.2 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同，期間沒有容器啟動或停止 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.7.1 | 完整回歸測試（`accept_all.py`，所有群組），在 1.7.1rc2 上執行，它和 1.7.1 只差版本號與測試程式碼（#495）。Ryzen AI MAX+ 395 離線，所以由 x86-64 CPU 機器擔任中轉機器；這次沒有第二台引擎機器。兩台機器都用金鑰對登入，沒有留下 bearer 憑證。略過 21 項：vision、transformers 與 batch-embedding 映像檔在 x86-64 CPU 機器上的 6 個部署，這台機器沒有容器引擎；1 個 34 GiB、看得懂圖片的 chat 模型的 GPU 部署，當時 A100 主機上唯一允許使用的那張卡有其他工作在用，放不下；3 行資訊；2 項圖片生成的檢查要用看得懂圖片的 chat 模型看生成的圖，當時沒有這樣的模型在跑；9 項需要第二台 CPU 機器（4 項）、第二台有容器引擎的機器、有 embedding 的雲端模型、一天內到期的金鑰、登入的管理員自己沒有預算，或啟動得比最短喚醒等待還慢的 CPU 模型 | A100 主機、x86-64 CPU 機器、Gemini | 657 | 0 |
| 1.7.1 | 閒置休眠、喚醒與自動調整 replica 數量（`accept_scale.py`）；略過 1 項：CPU 模型啟動得比最短的喚醒等待還快 | A100 主機、x86-64 CPU 機器、A100 主機的 CPU 作為第二台 CPU 機器、Gemini | 73 | 0 |
| 1.7.1 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同，期間沒有容器啟動或停止；對應成 operator 的帳號從第一次登入起就是共用池的 operator | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.7.0 | 完整回歸測試（`accept_all.py`，所有群組），在 1.7.0rc4 上執行，它和 1.7.0 只差版本號。Ryzen AI MAX+ 395 離線，所以由 x86-64 CPU 機器擔任中轉機器；這次沒有第二台引擎機器。略過 30 項：7 個 GPU 部署（embedding、reranker、分類器、兩個看得懂圖片的 chat 模型、圖片編輯、從圖片生成影片），以及用到前三個的 3 項閘道檢查，因為當時 A100 主機上唯一允許使用的那張卡可用記憶體不夠（下一列重跑）；x86-64 CPU 機器上 vision、transformers 和批次 embedding 映像檔的 6 個部署，這台機器沒有容器引擎；3 行資訊；2 項圖片生成的檢查要用看得懂圖片的 chat 模型看生成的圖，當時沒有這樣的模型在跑；9 項需要第二台 CPU 機器（4 項）、第二台有容器引擎的機器、有 embedding 的雲端模型、一天內到期的金鑰、登入的管理員自己沒有預算，或啟動得比最短喚醒等待還慢的 CPU 模型。失敗 1 項：chat 模型 9.3 GiB 的下載沒有在 2400 秒的就緒等待內完成（當時網路很慢）；下一列通過 | A100 主機、x86-64 CPU 機器、Gemini | 551 | 1 |
| 1.7.0 | 重跑 `models`、`gateway`、`mm`、`img` 和 `video`：上一列略過的 GPU 部署都有執行。略過 6 項：2 項圖片檢查同上，以及 4 項需要第二台 CPU 機器或一天內到期的金鑰。失敗 6 項：閘道從 huggingface.co 和 cocodataset.org 抓媒體網址超過 20 秒的上限（3 項），以及包含這些媒體的 3 項用量計數；下一列通過 | A100 主機、x86-64 CPU 機器、Gemini | 261 | 6 |
| 1.7.0 | 網路恢復正常後，單獨重跑 `mm` 和 `img`；2 項圖片檢查同上略過 | A100 主機、x86-64 CPU 機器、Gemini | 104 | 0 |
| 1.7.0 | 閒置休眠、喚醒與自動調整 replica 數量（`accept_scale.py`）；略過 1 項：CPU 模型啟動得比最短的喚醒等待還快 | A100 主機、x86-64 CPU 機器、A100 主機的 CPU 作為第二台 CPU 機器、Gemini | 73 | 0 |
| 1.7.0 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同，期間沒有容器啟動或停止 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.10 | 完整回歸測試（`accept_all.py`，所有群組）。Ryzen AI MAX+ 395 離線，所以由 x86-64 CPU 機器擔任中轉機器；AMD Instinct MI210 擔任第二台引擎機器。略過 19 項：x86-64 CPU 機器上 vision、transformers 和批次 embedding 映像檔的 6 個部署，記憶體估算放不下；3 行資訊；2 項圖片生成的檢查要用看得懂圖片的 chat 模型看生成的圖，當時沒有這樣的模型在跑；8 項需要第二台 CPU 機器、有 embedding 的雲端模型、一天內到期的金鑰，或登入的管理員自己沒有預算。失敗 9 項：閘道從 huggingface.co 和 cocodataset.org 抓媒體網址超過 20 秒的上限（當時網路很慢：手動下載要 4 到 21 秒）；下一列通過 | A100 主機、AMD Instinct MI210、x86-64 CPU 機器、Gemini | 672 | 9 |
| 1.6.10 | 等同樣的網址 1 到 4 秒就能下載完後，單獨重跑 `mm` 和 `img`；2 項圖片檢查同上略過 | A100 主機、x86-64 CPU 機器 | 104 | 0 |
| 1.6.10 | 閒置休眠、喚醒與自動調整 replica 數量（`accept_scale.py`）；略過 1 項：CPU 模型啟動得比最短的喚醒等待還快 | A100 主機、x86-64 CPU 機器、A100 主機的 CPU 作為第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.10 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同，期間沒有容器啟動或停止 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.9 | 完整回歸測試（`accept_all.py`，所有群組），所有 vLLM 部署第一次跑在 vLLM 0.35.0 上。Ryzen AI MAX+ 395 離線，所以由 x86-64 CPU 機器擔任中轉機器。略過 20 項：x86-64 CPU 機器上 vision、transformers 和批次 embedding 映像檔的 6 個部署，記憶體估算放不下；2 項圖片生成的檢查要用看得懂圖片的 chat 模型看生成的圖，當時沒有這樣的模型在跑（1.6.8 時 Ryzen AI MAX+ 395 上剛好有，下面重跑）；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；供應商預算，因為管理員自己有預算；Gemini 沒有 embedding 模型；把映像檔複製到另一台機器，需要第二台有容器引擎的機器；喚醒 CPU 模型，它啟動得比喚醒的最短等待時間還快（vLLM 模型的檢查通過）；以及 3 行資訊 | A100 主機、x86-64 CPU 機器、Gemini | 676 | 0 |
| 1.6.9 | 用 AMD Instinct MI210 上看得懂圖片的 chat 模型重跑 `img`。失敗 2 項：被問到時那個模型沒有準備好，因為另一位使用者的工作佔了兩張卡約 40 GiB，它的 worker 重新載入了模型（#427）；Forgeyard 的圖片生成都通過 | A100 主機、AMD Instinct MI210、x86-64 CPU 機器 | 66 | 2 |
| 1.6.9 | 用 A100 主機上的 chat 模型重跑 `img`；9 分鐘後停止，不計入：它在上一列還在清理時就開始，chat 模型也還沒下載完：1 項因此失敗，另一項失敗是停止本身 | A100 主機、x86-64 CPU 機器 | 22 | 2 |
| 1.6.9 | 單獨重跑 `img`，由 A100 主機上的 Gemma 4 E2B 看生成的圖：兩張都是題目要的紅蘋果 | A100 主機、x86-64 CPU 機器 | 68 | 0 |
| 1.6.9 | 閒置休眠、喚醒與自動調整 replica 數量（`accept_scale.py`）；1 行資訊 | A100 主機、x86-64 CPU 機器、A100 主機的 CPU 作為第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.9 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同。7 項後停止：Chrome 回報 `ERR_NETWORK_CHANGED`，因為一分鐘前剛停掉一個容器；下一列通過 | A100 主機上的 Keycloak、伺服器、Chrome | 6 | 1 |
| 1.6.9 | 重跑單一登入，期間沒有容器啟動或停止 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.9 | 開發期間：AMD Instinct MI210 搭配 vLLM 0.35.0 的 ROCm 映像檔：Gemma 4 E2B 回答了文字，以及對話裡 1 秒和 5 秒的語音（0.32.0 映像檔對語音回 500，#386），跨兩張卡張量平行（#428）；兩張卡都送出 ECC 讀數（#191） | AMD Instinct MI210 | 6 | 0 |
| 1.6.9 | 開發期間：A100 主機上的 vLLM 0.35.0，Gemma 4 12B、16,384 token、開圖片：每個請求 2.102 GiB 的 KV cache，估算是 2.105 GiB；8 張卡都送出 ECC 與記憶體列重映射讀數 | A100 主機 | 9 | 0 |
| 1.6.8 | 完整回歸測試（`accept_all.py`，所有群組），在合併 #419 之前的發行分支上執行。Ryzen AI MAX+ 395 當時在線上，但這次沒有用到，所以用到它的群組另外重跑（見下幾列）。2 項失敗：主控台的請求紀錄頁改名為「Request log」之後，腳本仍預期分頁標題是「Requests」（腳本已在 #416 修正，下一列重跑時兩項都通過）。19 項略過：6 個視覺、transformers 與批次嵌入映像檔在 x86-64 CPU 機器上的部署，記憶體估計值放不下；Wan2.2-TI2V-5B，`video` 群組自己的模型占著共用顯示卡，放不下（#420 起腳本會先釋放，見下方）；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 和下一列涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；供應商預算，因為管理員自己有預算；Gemini 沒有嵌入模型；把映像檔複製到另一台機器，需要第二台有容器引擎的機器；喚醒 CPU 模型，它啟動得比喚醒的最短等待時間還快（vLLM 模型的這項檢查通過）；以及 3 行資訊。1.6.8 沒有變更任何推論引擎，也沒有變更 agent，所以沒有另外驗收推論引擎 | A100 主機、x86-64 CPU 機器、Gemini | 664 | 2 |
| 1.6.8 | 重跑 `models`、`gateway`、`video`、`relay`、`images` 和 `console`，由 Ryzen AI MAX+ 395 擔任第二台 CPU 機器、中繼機器，以及複製映像檔的目標。3 項略過：過期的金鑰（同上）；推論引擎停止時的容錯移轉，這個腳本只在加上 `--kill-local` 時才做；Wan2.2-TI2V-5B，原因同上 | A100 主機、Ryzen AI MAX+ 395、x86-64 CPU 機器、Gemini | 224 | 0 |
| 1.6.8 | 重跑 `batch`、`vision` 和 `transformers`，由 Ryzen AI MAX+ 395 擔任 CPU 機器。1 項失敗：嵌入模型只有一個一次只回答一個請求的部署，保留的名額要留給即時請求，所以批次一直停在處理中（#418）。7 項略過：5 個 CPU 部署找不到空的連接埠（這台機器只分配了 3 個連接埠，每個副本要用 2 個）；Gemini 沒有嵌入模型；1 行資訊 | A100 主機、Ryzen AI MAX+ 395、Gemini | 111 | 1 |
| 1.6.8 | 在含 #419 的伺服器上再跑同樣的群組：這種批次在驗證時就以 `no_batch_slots` 拒絕，其他批次都完成，所有 CPU 部署也都跑了。5 項略過：2 項因為 Gemini 沒有嵌入模型；2 行資訊；主控台的批次頁面，因為那次執行沒有安裝 Playwright（完整回歸時已通過） | A100 主機、Ryzen AI MAX+ 395、Gemini | 193 | 0 |
| 1.6.8 | 以 #420 的腳本重跑 `video`：腳本先停掉群組自己的模型，再部署起始圖片模型；Wan2.2-TI2V-5B 放上共用顯示卡，並從起始圖片產生兩段 5 秒、1280×704 的影片 | A100 主機、x86-64 CPU 機器 | 43 | 0 |
| 1.6.8 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`）；1 行資訊：CPU 模型啟動得比喚醒的最短等待時間還快（vLLM 模型的這項檢查通過） | A100 主機、x86-64 CPU 機器、A100 主機的 CPU 作為第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.8 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.7 | 完整回歸測試（`accept_all.py`，所有群組），第一次包含 `mm` 群組：在 Qwen3-VL-8B 和 Gemma 4 12B 上檢查對話裡的圖片、影片和語音。12 項失敗，都不是受測的 Forgeyard 程式碼造成的：8 項發生在對外網路變慢的時候（gateway 抓媒體網址的上限是 20 秒；其中一項讓 `tts` 群組因為一個 500 而中止，已由 #396 修正）；3 項是腳本停不掉 CPU 機器的 agent，因為它是由別的程序啟動的；1 個主控台頁面遇到網路變動。這些群組都重跑了（見下面幾列）。17 項略過：x86-64 CPU 機器沒有容器引擎，在它上面的 6 次部署；Wan2.2-TI2V-5B 放不進共用的顯示卡；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰（由單元測試涵蓋）；雲端供應商的預算，因為管理員自己也有預算；Gemini 沒有 embeddings 模型；以及 3 行資訊 | A100 主機、x86-64 CPU 機器、Gemini | 631 | 12 |
| 1.6.7 | 重跑有失敗的群組（`mm`、`tts`、`img`、`notify`、`scale`、`console`），這時網路已恢復正常，agent 也改由腳本所在的程序啟動；7 項略過：3 項語音檢查需要 `models` 群組的語音辨識模型（見下一列）；vLLM 的休眠與喚醒，因為伺服器的錯誤讓 GPU 機器的 agent 斷線 2 秒，檢查時剛好看到它離線（已由 #399 修正；完整執行時這項通過）；自動調整副本數，需要第二台 CPU 機器；以及 2 行資訊 | A100 主機、x86-64 CPU 機器、Gemini | 241 | 0 |
| 1.6.7 | 再跑一次 `models` 和 `tts`：兩種文字轉語音引擎產生的語音，語音辨識模型都聽得懂；略過 1 項需要第二台 CPU 機器的檢查和 1 行資訊 | A100 主機、x86-64 CPU 機器 | 69 | 0 |
| 1.6.7 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`），agent 改由腳本所在的程序啟動之後（第一次執行有 2 項需要停掉它的檢查失敗）；1 行資訊 | A100 主機、x86-64 CPU 機器、A100 主機的 CPU 作為第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.7 | #399 之後，在修正過的伺服器上再跑一次 `models`、`notify` 和 `scale`（這些群組會在機器回報時刪除部署）；沒有任何機器斷線，伺服器也沒有拒收任何 agent 訊息。略過：1 項需要第二台 CPU 機器的檢查和 2 行資訊 | A100 主機、x86-64 CPU 機器、Gemini | 93 | 0 |
| 1.6.7 | #399 之後，在修正過的伺服器上再跑一次 `accept_scale.py`；1 行資訊 | A100 主機、x86-64 CPU 機器、A100 主機的 CPU 作為第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.7 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.7 | 開發期間：vLLM 上的 Qwen3-Coder 30B-A3B FP8，一個寫程式的題目，產生的程式 10 次中 10 次都能執行；在 `/v1/chat/completions` 和 `/v1/messages` 上呼叫工具並給出最後答案 | A100 主機 | 10 | 0 |
| 1.6.6 | 完整回歸測試（`accept_all.py`，所有群組），第一次包含 `batch` 群組：在真實的 vLLM 副本上跑對話批次、取消、執行時段、即時流量優先、擁有權、請求紀錄與主控台頁面。Ryzen AI MAX+ 395 沒有參加這次執行（它的 1.6.6 列在下面）。20 項略過：x86-64 CPU 機器沒有容器引擎，在它上面的 6 次部署（視覺與 transformers 映像檔，以及 batch 群組的 embeddings 模型；這些推論引擎從下面 1.5.4 的那幾次執行之後就沒有變更）；Wan2.2-TI2V-5B 當時放不進共用的顯示卡（已在下面 1.5.5 的那幾列驗收過）；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；雲端供應商的預算，因為管理員自己也有預算；Gemini 沒有 embeddings 模型；2 項圖片檢查需要能讀圖的聊天模型；以及 4 行資訊。1.6.6 沒有變更任何推論引擎 | A100 主機、x86-64 CPU 機器、Gemini | 601 | 0 |
| 1.6.6 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`）；1 行資訊 | A100 主機、x86-64 CPU 機器、A100 主機的 CPU 作為第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.6 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.6 | 開發期間：vLLM 0.32 的 ROCm 映像檔，Qwen3-VL-8B，在 #366 修正 agent 之後正確回答對話中的圖片（修正前引擎看到 0 個裝置） | Ryzen AI MAX+ 395 | 3 | 0 |
| 1.6.5 | 完整回歸測試（`accept_all.py`，所有群組），也是第一次由伺服器決定副本流量送往哪裡：每台機器的副本都經由它自己的連線位址存取，包括透過終點在伺服器主機上的 SSH 通道連線的 Ryzen AI MAX+ 395。Ryzen AI MAX+ 395 重新上線，所以把映像檔複製到另一台機器的檢查也有執行。19 項略過：x86-64 CPU 機器沒有容器引擎，視覺與 transformers 映像檔在它上面的 5 次部署（這兩個推論引擎從下面 1.5.4 的那幾次執行之後就沒有變更）；Wan2.2-TI2V-5B 當時放不進共用的顯示卡（已在下面 1.5.5 的那幾列驗收過）；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；雲端供應商的預算，因為管理員自己也有預算；Gemini 沒有 embeddings 模型；2 項圖片檢查需要能讀圖的聊天模型；以及 4 行資訊。1.6.5 沒有變更任何推論引擎，所以沒有另外驗收引擎 | A100 主機、x86-64 CPU 機器、Ryzen AI MAX+ 395、Gemini | 515 | 0 |
| 1.6.5 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`） | A100 主機、x86-64 CPU 機器、A100 主機的 CPU 作為第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.5 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.4 | 完整回歸測試（`accept_all.py`，所有群組；新的 `notify` 群組在真實的伺服器上，為九種通知管道各建立一個，指向執行腳本那台電腦上的模擬服務，並檢查測試訊息和警示都以該服務的格式、該管道的語言送到每一個管道，Webhook 簽章可以用指南裡的方法驗證，任何回應或稽核事件都不會顯示機密資料，靜音的警示不會送出，勿擾時段會暫緩警告，以及心跳每 60 秒送達一次）。Ryzen AI MAX+ 395 當時離線，所以經由伺服器取得模型的檢查改用 x86-64 CPU 機器，把映像檔複製到另一台機器的檢查則略過。20 項略過：x86-64 CPU 機器沒有容器引擎，視覺與 transformers 映像檔在它上面的 5 次部署（這兩個推論引擎從下面 1.5.4 的那幾次執行之後就沒有變更）；Wan2.2-TI2V-5B 當時放不進共用的顯示卡（已在下面 1.5.5 的那幾列驗收過）；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；雲端供應商的預算，因為管理員自己也有預算；Gemini 沒有嵌入模型；2 項圖片檢查需要能讀圖的聊天模型；把映像檔複製到另一台機器；以及 4 行資訊。`notify` 群組的每個部分都有執行，包括讓一台機器離線再恢復。1.6.4 沒有變更任何推論引擎，所以沒有另外驗收推論引擎 | A100 主機、x86-64 CPU 機器、Gemini | 510 | 0 |
| 1.6.4 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`） | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.4 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.3 | 完整回歸測試（`accept_all.py`，所有群組；新的 `requests` 群組在真實的伺服器上拿請求紀錄和回應比對，並檢查放在提示、`user` 欄位和標頭裡的字串，不會出現在任何一列或下載檔裡；指定 `--canary-files` 時，也不會出現在資料庫檔案或伺服器的日誌裡）。Ryzen AI MAX+ 395 當時離線，所以經由伺服器取得模型的檢查改用 x86-64 CPU 機器，把映像檔複製到另一台機器的檢查則略過。21 項略過：x86-64 CPU 機器沒有容器引擎，視覺與 transformers 映像檔在它上面的 5 次部署（這兩個推論引擎從下面 1.5.4 的那幾次執行之後就沒有變更）；Wan2.2-TI2V-5B 當時放不進共用的顯示卡（已在下面 1.5.5 的那幾列驗收過）；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；雲端供應商的預算，因為管理員自己也有預算；Gemini 沒有嵌入模型；2 項圖片檢查需要能讀圖的聊天模型；把映像檔複製到另一台機器；讓機器離線，這個腳本只在有指定時才做；以及 4 行資訊，其中一行是新的：沒有從外部把請求紀錄的佇列塞滿（需要 20 萬個請求，或讓資料庫拒絕寫入），由單元測試涵蓋。1.6.3 沒有變更任何推論引擎，所以沒有另外驗收推論引擎 | A100 主機、x86-64 CPU 機器、Gemini | 490 | 0 |
| 1.6.3 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`） | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.3 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.2 | 完整回歸測試（`accept_all.py`，所有群組；`console` 群組現在會在 1440、1100、900 和 390 px 檢查每個頁面）。Ryzen AI MAX+ 395 當時離線，所以經由伺服器取得模型的檢查改用 x86-64 CPU 機器，把映像檔複製到另一台機器的檢查則略過。20 項略過：x86-64 CPU 機器沒有容器引擎，視覺與 transformers 映像檔在它上面的 5 次部署（這兩個推論引擎從下面 1.5.4 的那幾次執行之後就沒有變更）；Wan2.2-TI2V-5B 當時放不進共用的顯示卡（已在下面 1.5.5 的那幾列驗收過）；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；雲端供應商的預算，因為管理員自己也有預算；Gemini 沒有嵌入模型；2 項圖片檢查需要能讀圖的聊天模型；把映像檔複製到另一台機器；讓機器離線，這個腳本只在有指定時才做；以及 3 行資訊。1.6.2 沒有變更任何推論引擎，所以沒有另外驗收推論引擎 | A100 主機、x86-64 CPU 機器、Gemini | 456 | 0 |
| 1.6.2 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`） | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.2 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.1 | 完整回歸測試（`accept_all.py`，所有群組）。Ryzen AI MAX+ 395 當時離線，所以經由伺服器取得模型的檢查改用 x86-64 CPU 機器，把映像檔複製到另一台機器的檢查則略過。21 項略過：x86-64 CPU 機器沒有容器引擎，視覺與 transformers 映像檔在它上面的 5 次部署（這兩個推論引擎從下面 1.5.4 的那幾次執行之後就沒有變更）；FLUX.2 [klein] 4B 的圖片編輯與 Wan2.2-TI2V-5B 當時放不進共用的顯示卡（已在下面 1.5.5 的那幾列驗收過，這些推論引擎沒有變更）；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；雲端供應商的預算，因為管理員自己也有預算；Gemini 沒有嵌入模型；2 項圖片檢查需要能讀圖的聊天模型；把映像檔複製到另一台機器；讓機器離線，這個腳本只在有指定時才做；以及 3 行資訊。1.6.1 沒有變更任何推論引擎，所以沒有另外驗收推論引擎 | A100 主機、x86-64 CPU 機器、Gemini | 441 | 0 |
| 1.6.1 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`） | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.1 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`），設定和 1.6.0 相同 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.6.1 | 真實副本的 GPU 時數：在 A100 主機的 GPU 上以共用顯示卡部署 Qwen3-4B，佔用 602 秒，記錄為 108.2 GPU 秒，預期 108.6 秒（602 秒 × 該卡記憶體的 0.180），相差 0.34%。這個部署的 id 之前被已刪除的部署用過，它的紀錄仍從 0 開始（#314） | A100 主機 | 1 | 0 |
| 1.6.0 | 完整回歸測試（`accept_all.py`，所有群組）。Ryzen AI MAX+ 395 當時離線，所以經由伺服器取得模型的檢查改用 x86-64 CPU 機器，把映像檔複製到另一台機器的檢查則略過。21 項略過：x86-64 CPU 機器沒有容器引擎，視覺與 transformers 映像檔在它上面的 5 次部署（這兩個推論引擎從下面 1.5.4 的那幾次執行之後就沒有變更）；FLUX.2 [klein] 4B 的圖片編輯與 Wan2.2-TI2V-5B 當時放不進共用的顯示卡（已在下面 1.5.5 的那幾列驗收過，這些推論引擎沒有變更）；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；雲端供應商的預算，因為管理員自己也有預算；Gemini 沒有嵌入模型；2 項圖片檢查需要能讀圖的聊天模型；把映像檔複製到另一台機器；讓機器離線，這個腳本只在有指定時才做；以及 3 行資訊。1.6.0 沒有變更任何推論引擎，所以沒有另外驗收推論引擎 | A100 主機、x86-64 CPU 機器、Gemini | 441 | 0 |
| 1.6.0 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`） | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.6.0 | 以真實的 Keycloak 檢查單一登入（`accept_sso.py`）：一個 realm，裡面有使用 PKCE 的機密用戶端、一個群組對應器和六個測試帳號。等待核准再核准的帳號、角色對應、自動建立帳號和被拒絕的外部網域、停用的帳號、連結擁有者的帳號、雙重驗證的豁免、金鑰備份前重新登入、停用前後的 API 金鑰，以及被拒絕的重送和來自其他瀏覽器的回呼 | A100 主機上的 Keycloak、伺服器、Chrome | 36 | 0 |
| 1.5.6 | 完整回歸測試（`accept_all.py`，所有群組）。Ryzen AI MAX+ 395 當時離線，所以經由伺服器取得模型的檢查改用 x86-64 CPU 機器，把映像檔複製到另一台機器的檢查則略過。1 項失敗：登記一個 transformers 模型時，和 Hugging Face 下載主機的 TLS 交握逾時；下一列重跑了它的群組。16 項略過：x86-64 CPU 機器沒有容器引擎，視覺與 transformers 映像檔在它上面的 3 次部署（這兩個推論引擎從下面 1.5.4 的那幾次執行之後就沒有變更）；Wan2.2-TI2V-5B 當時放不進共用的顯示卡（這個推論引擎從下面 1.5.5 的 `accept_video.py --image` 之後就沒有變更）；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；雲端供應商的預算，因為管理員自己也有預算；2 項圖片檢查需要能讀圖的聊天模型；把映像檔複製到另一台機器，因為當時沒有其他有容器引擎的機器在線上；讓機器離線，這個腳本只在有指定時才做；以及 2 行資訊。1.5.6 沒有變更任何推論引擎，所以沒有另外驗收推論引擎 | A100 主機、x86-64 CPU 機器、Gemini | 417 | 1 |
| 1.5.6 | 重跑完整回歸測試中的 transformers 群組（`accept_all.py --only transformers`）。6 項略過：x86-64 CPU 機器沒有容器引擎，在它上面的 4 次部署；Gemini 沒有嵌入模型；1 行資訊 | A100 主機、x86-64 CPU 機器、Gemini | 37 | 0 |
| 1.5.6 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`） | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.5.5 | 完整回歸測試（`accept_all.py`，所有群組）。1 項失敗：CPU 機器在 40 分鐘的上限內沒有下載完 CPU 上的圖片編輯模型（給 stable-diffusion.cpp 用的 FLUX.2 [klein] 4B，15 GiB）；下一列重跑了它的群組。20 項略過：x86-64 CPU 機器沒有容器引擎，視覺與 transformers 映像檔在它上面的 5 次部署（這兩個推論引擎從下面 1.5.4 的那幾次執行之後就沒有變更）；Wan2.2-TI2V-5B 當時放不進共用的顯示卡，由下面的 `accept_video.py --image` 涵蓋；4 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；供應商預算，因為管理員有自己的預算；Gemini 沒有嵌入模型；2 項圖片檢查需要能讀圖片的對話模型；把映像檔複製到另一台機器，因為沒有另一台有容器引擎的機器在線上；讓機器離線，這個腳本只有在被告知時才會做；以及 3 行資訊。Ryzen AI MAX+ 395 當時離線，所以經由伺服器取得模型的檢查改用 x86-64 CPU 機器 | A100 主機、x86-64 CPU 機器、Gemini | 441 | 1 |
| 1.5.5 | 在 CPU 上的圖片編輯模型進到 CPU 機器的快取之後，重跑完整回歸測試的圖片群組（`accept_all.py --only img`）；2 項略過：圖片檢查需要能讀圖片的對話模型 | A100 主機、x86-64 CPU 機器 | 66 | 0 |
| 1.5.5 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`）；1 項略過：CPU 模型 3.1 秒就喚醒，比最短的等待時間還快 | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.5.5 | 用 FLUX.2 [klein] 4B 編輯圖片（`accept_img.py --edit`），在 vLLM-Omni 上；1 項略過（圖片檢查，同上） | A100 | 32 | 0 |
| 1.5.5 | 用 FLUX.2 [klein] 4B 編輯圖片（`accept_img.py --edit`），在 stable-diffusion.cpp Vulkan 上，這台機器連不到任何映像檔儲存庫：推論引擎的映像檔和模型都經由伺服器取得；1 項略過（圖片檢查） | Ryzen AI MAX+ 395 | 32 | 0 |
| 1.5.5 | 用 FLUX.2 [klein] 4B 編輯圖片（`accept_img.py --edit`），stable-diffusion.cpp 以行程在 CPU 上執行，使用 1.5.5rc1 的 agent 映像檔（用 1.5.4 的 agent 映像檔時，推論引擎一啟動就結束，結束代碼是 127）；1 項略過（圖片檢查） | A100 主機的 CPU | 32 | 0 |
| 1.5.5 | 用 Wan2.2-TI2V-5B 從起始圖片產生影片（`accept_video.py --image`），在 vLLM-Omni 上：產生影片之後顯示卡上用了 31.42 GiB，估計值是 32.86 GiB。較早的一次執行，因為共用顯示卡被其他工作占滿而遇到 CUDA 記憶體不足 | A100 | 40 | 0 |
| 1.5.4 | 完整回歸測試（`accept_all.py`，所有群組；16 項略過：x86-64 CPU 機器沒有容器引擎，視覺與 transformers 映像檔在它上面的 5 次部署由下面幾次執行涵蓋；3 項在這個腳本裡需要第二台 CPU 機器，由 `accept_scale.py` 涵蓋；過期的金鑰，因為 API 最短的效期是一天，由單元測試涵蓋；供應商預算，因為管理員有自己的預算；Gemini 沒有嵌入模型；以及資訊行）。這是 1.4.4 之後 Ryzen AI MAX+ 395 第一次參加：模型經由伺服器取得，並有一個映像檔從 A100 主機複製過去 | A100 主機、x86-64 CPU 機器、Ryzen AI MAX+ 395、Gemini | 433 | 0 |
| 1.5.4 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`）；1 項略過：CPU 模型 3.4 秒就喚醒，比最短的等待時間還快 | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.5.4 | transformers 推論引擎（`accept_transformers.py`），在 CPU 與 CUDA 上：圖片和文字嵌入、固定標籤的分類模型與零樣本分類；bge-m3-zeroshot-v2.0-c 搭配中文範本，12 段繁體中文全部分對主題 | A100 主機（CPU 與 CUDA） | 105 | 0 |
| 1.5.4 | transformers 推論引擎（`accept_transformers.py`），在連不到任何映像檔儲存庫的機器上：視覺映像檔（8 層，0.64 GiB）和模型都經由伺服器取得 | Ryzen AI MAX+ 395，在 CPU 上 | 37 | 0 |
| 1.5.4 | 使用 1.5.4rc1 映像檔的視覺模型（`accept_vision.py`） | A100 | 40 | 0 |
| 1.5.4 | 使用 1.5.4rc1 映像檔的視覺模型（`accept_vision.py`） | Ryzen AI MAX+ 395，在 CPU 上 | 37 | 0 |
| 1.5.3 | 完整回歸測試（`accept_all.py`；10 項略過） | A100 主機、x86-64 CPU 機器、Gemini | 394 | 0 |
| 1.5.3 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`），自動調整副本數在兩台 CPU 機器上；1 項略過 | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.5.3 | 開發期間：從 1.5.2 升級（#260），用開發用伺服器的資料庫，裡面已經沒有應用程式，但有 93 把可以存取 `/x/` 的 API 金鑰：升級前 `check-apps` 列出這 93 把金鑰，升級後也從稽核紀錄列出它們；升級寫入了 93 筆稽核紀錄；`/x/` 回 410；模型部署不受影響 | A100 主機、x86-64 CPU 機器 | 10 | 0 |
| 1.5.2 | 完整回歸測試（`accept_all.py`；15 項略過） | A100 主機、x86-64 CPU 機器、Gemini | 488 | 0 |
| 1.5.2 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`），自動調整副本數在兩台 CPU 機器上；1 項略過 | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.5.2 | 開發期間：試用這個版本（#253），以 digest 釘選的 vLLM 0.34.0 複本，Qwen3-0.6B，context 4096、並行數 4，在與其他工作共用的卡上：預留 5.54 GiB，量測到 +5.17 GiB，95 秒就緒，對話有回應；同樣參數的內建 vLLM 0.32.0：預留 5.54 GiB，量測到 +5.19 GiB，112 秒就緒。較新的 stable-diffusion.cpp 建置的複本，映像檔經由伺服器取得：Stable Diffusion 1.5 GGUF 產生了一張 512×512 的圖片 | A100 | 3 | 0 |
| 1.5.2 | 開發期間：把部署換到推論引擎的其他版本（#255），Qwen3-0.6B，用戶端每 0.5 秒呼叫一次 `/v1`。只有一個副本時換到 vLLM 0.34.0 複本：提示說大約 109 秒不會回應，實測 101.6 秒；換回內建版本：提示 97 秒，實測 104.6 秒 | A100 | 2 | 0 |
| 1.5.2 | 開發期間：同樣的切換，在同一次修改裡把副本調成 2，副本一次重新啟動一個：期間送出的呼叫（第二個副本量測到 +5.15 GiB，預留 5.54 GiB） | A100 | 345 | 0 |
| 1.5.2 | 開發期間：試跑（#256），Qwen3-0.6B：內建 vLLM 105 秒就緒，6 個請求都通過，p50 59 毫秒，量測到 +5.19 GiB（預留 5.54 GiB）；vLLM 0.34.0 複本 92 秒就緒，6 個請求都通過，p50 76 毫秒（記憶體未量測：這段期間共用這張卡的其他工作釋放了記憶體，結果以文字說明）；啟動中取消的試跑 5 秒內結束，並釋放了這張卡 | A100 | 3 | 0 |
| 1.5.1 | 完整回歸測試（`accept_all.py`；15 項略過） | A100 主機、x86-64 CPU 機器、Gemini | 488 | 0 |
| 1.5.1 | 閒置休眠、喚醒與自動調整副本數（`accept_scale.py`），自動調整副本數在兩台 CPU 機器上；1 項略過 | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.5.0 | 1.5.0rc1 的完整回歸測試（`accept_all.py`，包括新的 `scale` 群組；15 項略過） | A100 主機、x86-64 CPU 機器、Gemini | 488 | 0 |
| 1.5.0 | 1.5.0rc1 上的閒置休眠、喚醒與自動調整副本數（`accept_scale.py`），自動調整副本數在兩台 CPU 機器上；1 項略過 | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.5.0 | 開發期間：同上（`accept_scale.py`；1 項略過：等待喚醒逾時的檢查，CPU 模型 3 秒就啟動好，比最短的等待時間還快；vLLM 模型涵蓋了這一項） | A100 主機、x86-64 CPU 機器、以 A100 主機的 CPU 當第二台 CPU 機器、Gemini | 73 | 0 |
| 1.5.0 | 開發期間：vLLM 0.32 在啟動之間保留編譯快取（#232），重新啟動時推論引擎的啟動時間，各取 3 或 4 次的平均：`vllm` 上的 Qwen3-0.6B 沒有快取 114 秒、有快取 57 秒；`vllm-pooling` 上的文字分類模型（xlm-roberta-language-detection）為 78 秒與 53 秒 | A100 | 2 | 0 |
| 1.4.5 | 1.4.5rc1 的完整回歸測試（`accept_all.py`，13 項略過），兩台機器都用 rc 版 agent，所以閘道以 TLS 連到每個副本 | A100 主機、x86-64 CPU 機器、Gemini | 432 | 0 |
| 1.4.5 | 開發期間：閘道與 agent supervisor 拆成較小的部分後的完整回歸測試（#173；29 項略過） | A100 主機、x86-64 CPU 機器、Gemini | 380 | 0 |
| 1.4.5 | 開發期間：vLLM 0.32 上 16k context 的 Gemma 4 12B，KV cache 估算對照推論引擎自己的數字（#201）：估算 2.091 GiB，vLLM 2.09 GiB | A100 | 1 | 0 |
| 1.4.4 | 完整回歸測試（`accept_all.py`，分兩次執行：233 + 163） | A100 主機、x86-64 CPU 機器、Ryzen AI MAX+ 395、Gemini | 396 | 0 |
| 1.4.4 | 零樣本物件偵測與影像分類（`accept_vision.py`） | A100 | 77 | 0 |
| 1.4.4 | 零樣本物件偵測與影像分類（`accept_vision.py`） | Ryzen AI MAX+ 395，在 CPU 上 | 71 | 0 |
| 1.4.4 | vLLM 0.32 上的文字分類：三個推薦模型、金鑰守門員、Playground | A100 | 全部 | 0 |
| 1.4.3 | 完整回歸測試（`accept_all.py`） | A100 主機、x86-64 CPU 機器、Ryzen AI MAX+ 395、Gemini | 303 | 0 |
| 1.4.3 | 網頁主控台（`accept_all.py` 的 console 群組） | 同上 | 31 | 0 |

Ryzen AI MAX+ 395 那台機器沒有參加 1.4.5、1.5.0、1.5.1、1.5.2 與 1.5.3 的這些執行；1.5.4 有參加。1.5.5 時它參加了圖片編輯的驗收，沒有參加完整回歸測試。1.5.6、1.6.0、1.6.1、1.6.2、1.6.3 與 1.6.4 的這些執行期間它是離線的；1.6.5 的完整回歸測試有參加；1.6.6 時它單獨驗收了 ROCm 的修正，沒有參加完整回歸測試。1.6.8 時第一次完整執行誤把它排除在外，之後用到它的群組重跑時有參加。1.6.9、1.6.10 與 1.7.0 的這些執行期間它是離線的。

歡迎回報在其他機器上的結果：見 [CONTRIBUTING.md](../CONTRIBUTING.md)（英文）。
