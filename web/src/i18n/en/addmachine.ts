// Add a machine, step by step (components/AddMachineDrawer.tsx, lib/addMachine.ts; #685).
export default {
  "addmachine.step1": "Where it runs, and on what",
  "addmachine.step2": "Check the machine (optional)",
  "addmachine.step3": "Run the join command",
  "addmachine.step4": "Wait for the machine",
  "addmachine.whereLabel": "Where the agent runs",
  "addmachine.hwLabel": "The machine's hardware",
  "addmachine.where.service": "Linux service",
  "addmachine.where.docker": "Docker",
  "addmachine.where.wsl": "Windows (WSL2)",
  "addmachine.where.source": "From source",
  "addmachine.whereDetail.service": "One line installs the agent and starts it with the machine. Recommended.",
  "addmachine.whereDetail.docker": "The agent runs as a container on a Linux machine with Docker.",
  "addmachine.whereDetail.wsl": "A Windows PC with an NVIDIA GPU, in Docker inside WSL2. Not verified on real hardware yet.",
  "addmachine.whereDetail.source": "A Forgeyard checkout and a config file, for development.",
  "addmachine.serviceHttps": "Needs this server on HTTPS: the install script is served over HTTPS only.",
  "addmachine.hw.nvidia": "NVIDIA GPU",
  "addmachine.hw.amd": "AMD GPU or APU",
  "addmachine.hw.cpu": "CPU only",
  "addmachine.wslNvidiaOnly": "Windows: NVIDIA only",
  "addmachine.needsTitle": "The machine needs",
  "addmachine.needs.service": "Linux on x86_64 or aarch64, and root or sudo.",
  "addmachine.needs.docker": "Linux with Docker Engine; the agent starts the models' containers through it.",
  "addmachine.needs.wsl":
    "The NVIDIA driver for Windows, a WSL2 distribution with systemd on, and Docker Engine with the NVIDIA Container Toolkit in that distribution.",
  "addmachine.needs.source": "A Forgeyard checkout of this server's version, and uv.",
  "addmachine.needs.nvidia": "The NVIDIA driver: nvidia-smi lists the cards.",
  "addmachine.needs.nvidiaDocker": "The NVIDIA driver and the NVIDIA Container Toolkit: docker run --gpus all works.",
  "addmachine.needs.amd": "ROCm 6.0 or newer: amd-smi list shows the cards.",
  "addmachine.needs.amdDocker": "ROCm 6.0 or newer on an x86_64 machine (ROCm images are x86_64 only).",
  "addmachine.needs.cpu": "Nothing more: CPU models run with llama.cpp and faster-whisper.",
  "addmachine.amdHelp": "Add an AMD machine",
  "addmachine.loopback":
    "{url} only works on this computer. For other machines, start the server with {host} and set {public} to an address they can reach (a LAN IP or a Tailscale name); with Docker you can also change the address in the field below.",
  "addmachine.next": "Next",
  "addmachine.change": "Change",
  "addmachine.changeStep": "Change: {step}",
  "addmachine.checkShown": "command shown",
  "addmachine.checkSkipped": "skipped",
  "addmachine.used": "used",
  "addmachine.checkLead": "Run it on the machine you are adding, in a Linux shell. It changes nothing.",
  "addmachine.checkCommand": "Check command",
  "addmachine.checkReads.service":
    "The first line must say Linux x86_64 or Linux aarch64; the GPU tool lists the cards; the last line, \"ok\":true, means the machine reaches this server.",
  "addmachine.checkReads.docker":
    "Each line must work: Docker answers (with the GPU, if you chose one), and the last line, \"ok\":true, means the machine reaches this server.",
  "addmachine.checkReads.source":
    "The GPU tool lists the cards, uv prints its version, and the last line, \"ok\":true, means the machine reaches this server.",
  "addmachine.toCommand": "Get the join command",
  "addmachine.skip": "Skip the check",
  "addmachine.retry": "Try again",
  "addmachine.left": "{time} left",
  "addmachine.once": "the command works once, and is shown only now",
  "addmachine.expired": "This join command can no longer be used. Make a new one: your choices stay.",
  "addmachine.renew": "Make a new command",
  "addmachine.ranIt": "I ran it",
  "addmachine.waiting": "Waiting for the machine…",
  "addmachine.waitingDetail": "It shows here as soon as it joins. The command still works for {time}.",
  "addmachine.lateTitle": "Not here yet? The likely causes",
  "addmachine.cause.loopback":
    "The command uses {url}, which only works on this computer. Start the server with HOST=0.0.0.0 and set PUBLIC_URL to an address the machine reaches.",
  "addmachine.cause.reach":
    "The machine does not reach {url}: run the check command of step 2 there. <code>Connection refused</code> means the server is not on that address or port, or a firewall is in the way.",
  "addmachine.cause.serviceLog":
    "Read what the installer printed. <code>forgeyard-ca.der: FAILED</code> means the CA did not match. After the install, <code>systemctl status forgeyard-agent</code> and <code>journalctl -u forgeyard-agent -n 50</code> say why the agent did not join.",
  "addmachine.cause.dockerLog": "<code>sudo docker logs forgeyard-agent</code> prints why the agent did not join.",
  "addmachine.cause.dockerNvidia":
    "A container that stops at once often has no GPU: install the NVIDIA Container Toolkit, so that <code>docker run --gpus all</code> works.",
  "addmachine.cause.dockerAmd":
    "The container needs <code>/dev/kfd</code> and <code>/dev/dri</code>, and the host's video and render groups by number (<code>Unable to find group render</code> otherwise).",
  "addmachine.cause.dockerCpu": "Docker must be running: <code>sudo docker info</code> answers.",
  "addmachine.cause.wslShell":
    "The command runs in the WSL2 distribution's shell, not in PowerShell, and Docker must run there (systemd=true in /etc/wsl.conf).",
  "addmachine.cause.sourceLog":
    "The join command prints why in its terminal. <code>uv run --no-sync python -m forgeyard agent config</code> shows the settings it read.",
  "addmachine.cause.cert":
    "<code>… is not the server this agent trusts</code>: a proxy in front of the server serves its own certificate. Join without the fingerprint, as in Behind a proxy.",
  "addmachine.cause.host":
    "<code>The server does not answer to the host name in --server</code>: add that name to the server's ALLOWED_HOSTS, or use its IP address.",
  "addmachine.connected": "{name} connected.",
  "addmachine.reading": "Reading its hardware…",
  "addmachine.nextSteps": "Next: on <link>its page</link>, choose which GPUs Forgeyard may use there; then deploy a model on it.",
  "addmachine.another": "Add another machine",
} as const;
