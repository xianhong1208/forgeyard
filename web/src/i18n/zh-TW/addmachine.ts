// 加入機器，一步一步來（components/AddMachineDrawer.tsx、lib/addMachine.ts；#685）。
import type en from "../en/addmachine";
export default {
  "addmachine.step1": "在哪裡執行、用什麼硬體",
  "addmachine.step2": "檢查機器（可略過）",
  "addmachine.step3": "執行加入指令",
  "addmachine.step4": "等待機器連上",
  "addmachine.whereLabel": "執行位置",
  "addmachine.hwLabel": "硬體",
  "addmachine.where.service": "Linux 服務",
  "addmachine.where.docker": "Docker",
  "addmachine.where.wsl": "Windows 機器（WSL2）",
  "addmachine.where.source": "從原始碼",
  "addmachine.whereDetail.service": "一行指令安裝 agent，並讓它隨機器開機啟動。推薦。",
  "addmachine.whereDetail.docker": "agent 以容器在裝了 Docker 的 Linux 機器上執行。",
  "addmachine.whereDetail.wsl": "有 NVIDIA GPU 的 Windows 電腦，在 WSL2 裡的 Docker 執行。還沒有在實機上驗證過。",
  "addmachine.whereDetail.source": "Forgeyard 原始碼目錄加上設定檔，適合開發用。",
  "addmachine.serviceHttps": "伺服器需要使用 HTTPS：安裝腳本只經由 HTTPS 提供。",
  "addmachine.hw.nvidia": "NVIDIA 顯示卡",
  "addmachine.hw.amd": "AMD 顯示卡或 APU",
  "addmachine.hw.cpu": "僅 CPU",
  "addmachine.wslNvidiaOnly": "Windows 只支援 NVIDIA",
  "addmachine.needsTitle": "這台機器需要",
  "addmachine.needs.service": "x86_64 或 aarch64 的 Linux，以及 root 或 sudo 權限。",
  "addmachine.needs.docker": "裝好 Docker Engine 的 Linux；agent 透過它啟動模型的容器。",
  "addmachine.needs.wsl":
    "Windows 版的 NVIDIA 驅動程式、開啟 systemd 的 WSL2 發行版，並在發行版裡裝好 Docker Engine 和 NVIDIA Container Toolkit。",
  "addmachine.needs.source": "和這台伺服器同版本的 Forgeyard 原始碼目錄，以及 uv。",
  "addmachine.needs.nvidia": "NVIDIA 驅動程式：nvidia-smi 列得出顯示卡。",
  "addmachine.needs.nvidiaDocker": "NVIDIA 驅動程式和 NVIDIA Container Toolkit：docker run --gpus all 可以執行。",
  "addmachine.needs.amd": "ROCm 6.0 以上：amd-smi list 列得出顯示卡。",
  "addmachine.needs.amdDocker": "x86_64 機器上的 ROCm 6.0 以上（ROCm 映像檔只有 x86_64 版）。",
  "addmachine.needs.cpu": "不需要其他東西：CPU 模型用 llama.cpp 和 faster-whisper 執行。",
  "addmachine.amdHelp": "加入 AMD 機器",
  "addmachine.loopback":
    "{url} 只在這台電腦上有效。要給其他機器用，請以 {host} 啟動伺服器，並把 {public} 設成它們連得到的位址（區域網路 IP 或 Tailscale 名稱）；使用 Docker 時也可以在下面的欄位改位址。",
  "addmachine.next": "下一步",
  "addmachine.change": "修改",
  "addmachine.changeStep": "修改：{step}",
  "addmachine.checkShown": "已顯示指令",
  "addmachine.checkSkipped": "已略過",
  "addmachine.used": "已使用",
  "addmachine.checkLead": "在你要加入的機器上，用 Linux shell 執行。它不會改動任何東西。",
  "addmachine.checkCommand": "檢查指令",
  "addmachine.checkReads.service":
    "第一行要是 Linux x86_64 或 Linux aarch64；GPU 工具會列出顯示卡；最後一行出現 \"ok\":true，表示機器連得到這台伺服器。",
  "addmachine.checkReads.docker":
    "每一行都要成功：Docker 有回應（選了 GPU 的話要看得到 GPU），最後一行出現 \"ok\":true，表示機器連得到這台伺服器。",
  "addmachine.checkReads.source":
    "GPU 工具會列出顯示卡、uv 印出版本，最後一行出現 \"ok\":true，表示機器連得到這台伺服器。",
  "addmachine.toCommand": "取得加入指令",
  "addmachine.skip": "略過檢查",
  "addmachine.retry": "再試一次",
  "addmachine.left": "剩下 {time}",
  "addmachine.once": "指令只能用一次，也只在現在顯示",
  "addmachine.expired": "這個加入指令已經不能用了。請產生新的指令，你的選擇會保留。",
  "addmachine.renew": "產生新指令",
  "addmachine.ranIt": "我執行了",
  "addmachine.waiting": "正在等待機器連上…",
  "addmachine.waitingDetail": "機器一加入就會顯示在這裡。指令還能用 {time}。",
  "addmachine.lateTitle": "還沒出現？可能的原因",
  "addmachine.cause.loopback":
    "指令用的是 {url}，只在這台電腦上有效。請以 HOST=0.0.0.0 啟動伺服器，並把 PUBLIC_URL 設成那台機器連得到的位址。",
  "addmachine.cause.reach":
    "機器連不到 {url}：在那台機器上執行步驟 2 的檢查指令。出現 <code>Connection refused</code> 表示伺服器不在那個位址或連接埠上，或被防火牆擋住。",
  "addmachine.cause.serviceLog":
    "看安裝程式印出的訊息。出現 <code>forgeyard-ca.der: FAILED</code> 表示 CA 不符。安裝之後，<code>systemctl status forgeyard-agent</code> 和 <code>journalctl -u forgeyard-agent -n 50</code> 會說明 agent 為什麼沒有加入。",
  "addmachine.cause.dockerLog": "<code>sudo docker logs forgeyard-agent</code> 會印出 agent 為什麼沒有加入。",
  "addmachine.cause.dockerNvidia":
    "容器一啟動就停止，常常是拿不到 GPU：請安裝 NVIDIA Container Toolkit，讓 <code>docker run --gpus all</code> 可以執行。",
  "addmachine.cause.dockerAmd":
    "容器需要 <code>/dev/kfd</code> 和 <code>/dev/dri</code>，以及用編號指定主機的 video 和 render 群組（否則會出現 <code>Unable to find group render</code>）。",
  "addmachine.cause.dockerCpu": "Docker 必須在執行：<code>sudo docker info</code> 有回應。",
  "addmachine.cause.wslShell":
    "指令要在 WSL2 發行版的 shell 裡執行，不是在 PowerShell，而且 Docker 必須在那裡執行（/etc/wsl.conf 裡設 systemd=true）。",
  "addmachine.cause.sourceLog":
    "加入指令會在它的終端機印出原因。<code>uv run --no-sync python -m forgeyard agent config</code> 會列出它讀到的設定。",
  "addmachine.cause.cert":
    "出現 <code>… is not the server this agent trusts</code>：伺服器前面的 proxy 用了自己的憑證。請依「放在 proxy 後面」的說明，不帶指紋加入。",
  "addmachine.cause.host":
    "出現 <code>The server does not answer to the host name in --server</code>：把那個名稱加進伺服器的 ALLOWED_HOSTS，或改用它的 IP 位址。",
  "addmachine.connected": "{name} 已連上。",
  "addmachine.reading": "正在讀取它的硬體…",
  "addmachine.nextSteps": "接下來：在<link>它的頁面</link>選擇 Forgeyard 可以使用哪些 GPU，然後在上面部署模型。",
  "addmachine.another": "再加入一台機器",
} satisfies Record<keyof typeof en, string>;
