# How-to

Tasks that come after the [quick start](quick-start.md), each on its own. The commands assume the
agent was installed with the one-line install (service `forgeyard-agent`, settings in
`/etc/forgeyard/agent.toml`); the Docker and manual variants are noted where they differ.

## Add an AMD machine

1. On the machine, install ROCm (6.0 or newer) and Docker. Check that ROCm sees the cards:

   ```bash
   amd-smi list
   ```

2. Add it like any other machine: **Machines** → **Add a machine** → **Linux service** → **AMD GPU or APU**, and
   run the command there.
3. Check what the agent sees:

   ```bash
   sudo forgeyard agent inventory
   ```

   It prints one line per card, with its `gfx` target (for example `gfx1100`, or `gfx1151` for a
   Strix Halo APU, marked *unified-memory*) and the ROCm version, then one line per collector.
   On a Strix Halo with a 96 GiB carve-out:

   ```text
   amd     0  AMD Radeon 8060S  arch=gfx1151  32.6 GiB free of 96.0 GiB  rocm=7.0.2 unified-memory
   ```

The agent reads AMD cards through the `amdsmi` library when it can import it (from its own Python,
or else from the copy ROCm ships in `/opt/rocm/share/amd_smi`), else the `amd-smi` command, else
`rocm-smi`. If the inventory says `amdsmi … not importable` or `failed to load` but `amd-smi`
works, nothing is missing: the same values come from the command.

What it shows for each card:

- **Name:** the card's market name. An APU's is often just "AMD Radeon Graphics"; then the GPU
  named in the CPU's model ("… w/ Radeon 8060S") is used.
- **ROCm version** (`rocm=` here, "ROCm" on the Machines page) where NVIDIA cards show their
  driver. The kernel driver's version is kept in the card's details.
- **Memory:** for an APU, the larger of the VRAM carve-out (set in the BIOS) and GTT, which is
  what `amd-smi monitor` shows too. GTT is the machine's own RAM, so when the card reports GTT,
  Forgeyard counts the card and the RAM as one pool (1.4.5): what a model on the GPU reserves is
  not promised again to a CPU model, and the card never offers more than the RAM has free. A
  carve-out is memory Linux does not see, so with it the two are counted apart.
- **Key:** the card's UUID when it has a serial number, else its PCI address (APUs have no
  serial, so their UUID is the same on every machine). A machine that joined with Forgeyard
  1.1.0 or older keeps its GPU allowlist when the key changes.

Models run on AMD with the `vllm` recipe's ROCm image and with `llama-cpp`. A process (an engine) gets
only its cards in `ROCR_VISIBLE_DEVICES`, and the groups that own `/dev/kfd` and its
`/dev/dri/renderD*` only when it has a GPU.

`llama-cpp` picks one of two images for each card:

| Card | `llama-cpp` runs | Why |
|---|---|---|
| Instinct (`gfx908`, `gfx90a`, `gfx942`, MI300A included) and the discrete Radeon cards its ROCm image is built for (`gfx1030`, `gfx1100`, `gfx1101`, `gfx1102`, `gfx1200`, `gfx1201`) | **ROCm** (variant `rocm`, a 7.7 GB image) | Instinct cards have no Vulkan |
| Every other AMD GPU: APUs with unified memory (Strix Halo `gfx1151`, Strix Point `gfx1150`, Phoenix `gfx1103`, …) and discrete cards the ROCm image lacks (`gfx1031`, `gfx1032`, …) | **Vulkan** (variant `vulkan`, a 0.3 GB image with Mesa's RADV driver) | No ROCm needed in the image; the path used on a real Strix Halo |

A Vulkan container gets only its card's render node (`/dev/dri/renderD*`) and the group that owns
it, not `/dev/kfd`. Its memory is checked against the same pool as for ROCm: for an APU, the larger
of the carve-out and GTT. The deployment's events say which variant it got (`… (vulkan; reserves
…)`).

A deployment cannot choose the variant itself. To run a card with the other one, add a custom
engine (**Models → Engines → Add a custom engine**, *Start from a built-in engine*: `llama-cpp`): the copy
gets another name; keep only the variant you want under `variants` and save. A custom engine's row
has **Edit** and **Delete** in its **⋯** menu (Delete is refused while a deployment uses it).

**From a custom `llama-cpp-vulkan` recipe.** Before 1.3, Vulkan needed a custom recipe; the built-in
one replaces it. A deployment keeps the recipe it was made with, so deploy the model again with
`llama-cpp`, then delete the old deployment and, once nothing uses it, the custom recipe.

**A machine that cannot reach `ghcr.io`** gets the image as a file. On a machine that can, pull it
by its tag and check that it is the pinned one (the `DIGEST` of that tag must be the recipe's,
`sha256:784bb87c…`):

```bash
sudo docker pull ghcr.io/ggml-org/llama.cpp:server-vulkan-v1.0.0-b12359-b1b770d
sudo docker images --digests ghcr.io/ggml-org/llama.cpp
sudo docker save ghcr.io/ggml-org/llama.cpp:server-vulkan-v1.0.0-b12359-b1b770d | gzip > llama-vulkan.tar.gz
```

Copy the file over and load it there with `gunzip -c llama-vulkan.tar.gz | sudo docker load`. The
recipe names the image as `tag@sha256:digest`, and Docker looks it up by the digest. With Docker's
classic image store (`docker info` shows a storage driver such as `overlay2`), a loaded image keeps
its tag but not the digest it was pulled by (`docker images --digests` shows `<none>`): `docker run`
does not find it, tries to pull it from `ghcr.io`, and the replica fails with that error. With the
containerd image store (`driver-type: io.containerd.snapshotter.v1` in `docker info`), check
`docker images --digests` after loading. Where the digest is missing, use a custom recipe whose
image is the loaded tag without the digest; Docker then finds it locally and does not pull.

> AMD support has been checked on a real Strix Halo (Radeon 8060S, gfx1151) with ROCm 7.0.2: the
> inventory (through the `amdsmi` library, `amd-smi` and `rocm-smi`), joining, the GPU allowlist,
> and models served through `/v1` with llama.cpp's Vulkan build, first as a custom recipe (build
> b11977), then with the built-in Vulkan variant (build b12242) from an image loaded from a file; and the
> `vllm` recipe's ROCm image (vLLM 0.32, Qwen3-VL-8B with an image in chat, 1.6.6). The `vllm` recipe's
> vLLM 0.35.0 ROCm image was checked on an AMD MI210 (Gemma 4 E2B, audio in chat, 1.6.9). Not checked on real
> hardware yet: the built-in Vulkan variant on llama.cpp 1.0.0, the ROCm image of the `llama-cpp` recipe,
> and other discrete AMD cards (recorded data only). Report anything that
> looks wrong with the output of `forgeyard agent inventory --json --raw`.

## Add a CPU-only machine

Nothing special: run the one-line install there. Forgeyard shows the machine with its CPU and RAM,
and places CPU models on it:

- `llama-cpp` runs GGUF models on the CPU, as a container (with Docker) or, on x86_64 without
  Docker, as a program the agent downloads and checks against its SHA-256;
- `faster-whisper` runs speech to text on the CPU (with Docker).

When you deploy, choose **Runs on** → **CPU only**. Set **CPU threads** to the cores you want it to
use: more threads than free cores make llama.cpp slower, not faster.

## Add a Windows machine (WSL2)

> **Not verified on real hardware yet.** These steps follow NVIDIA's and Docker's instructions for CUDA
> on WSL2. Report what differs on your machine.

A Windows computer with an NVIDIA GPU runs the agent in Docker inside a WSL2 Linux distribution. Every
command here runs in that distribution's shell (type `wsl` in PowerShell to open it), not in PowerShell.

1. On Windows, install the NVIDIA driver for Windows. It includes the support for WSL2: install no
   Linux NVIDIA driver inside the distribution.
2. In PowerShell, `wsl --install -d Ubuntu` (or use a distribution you already have), then open it with
   `wsl`. Turn on systemd in its `/etc/wsl.conf`, so that Docker starts with the distribution, and run
   `wsl --shutdown` in PowerShell once to apply it:

   ```ini
   [boot]
   systemd=true
   ```

3. In the distribution, install Docker Engine and the NVIDIA Container Toolkit, and check that a
   container sees the GPU:

   ```bash
   sudo docker run --rm --gpus all ubuntu nvidia-smi
   ```

   Docker Desktop with its WSL2 backend works too. A Docker alternative without GPU support starts the
   agent, but cannot run models on the GPU.
4. **Machines** → **Add a machine** → **Windows (WSL2)**, go on to **Run the join command**, fill in the form, and run the
   command in the distribution:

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

   It is the NVIDIA command without the `$(for d in /dev/nvidia…)` line: WSL2 passes the GPU through
   `/dev/dxg` and has no `/dev/nvidia*` devices. Keep the model directory on the distribution's own disk
   (the default `/srv/forgeyard-models`). A directory under `/mnt/c` works, but every file then goes
   through WSL's file sharing, many times slower; the page warns when you type one.
5. The server must reach the machine's replica ports (**Advanced** → **Port range**). With WSL's default
   networking (NAT) only this Windows computer reaches the distribution. Use mirrored networking
   (Windows 11 22H2 or newer) in `%UserProfile%\.wslconfig`, run `wsl --shutdown`, and allow the port
   range in Windows Firewall:

   ```ini
   [wsl2]
   networkingMode=mirrored
   ```

The machine's page knows a WSL2 machine by its kernel (`…-microsoft-standard-WSL2`), and its
**Update the agent** section says to run the command in the distribution's shell.

## Run the agent in Docker

One `docker run` per machine, instead of the install script. Each release publishes the agent image
on Docker Hub as `docker.io/tonyhuang1101/forgeyard-agent`, for linux/amd64 and linux/arm64 (AMD GPUs
need amd64: ROCm is x86_64 only), tagged with the release's version. The command pulls the one that
matches your server.

**Machines** → **Add a machine** → **Docker** writes the command for you: pick the machine's hardware (NVIDIA, AMD or
CPU only; for Windows pick [Windows (WSL2)](#add-a-windows-machine-wsl2) instead of Docker), go on to **Run the join
command** and fill in the form above the command.
Like every command on that page, it runs on the machine you add, in a Linux shell (bash): SSH in first
when it is another computer. The command follows the form as
you type, **Copy** copies exactly what is shown, and the values are remembered in this browser for
the next machine:

- **Model directory on that machine** (default `/srv/forgeyard-models`): a disk with room for
  models. It goes on both sides of the `-v` and into `FORGEYARD_MODEL_CACHE`. An absolute path,
  without spaces, quotes or colons.
- **Machine name** (optional): how it is listed on **Machines**; empty means its host name. Letters,
  digits, `.`, `_` and `-`, up to 64 characters. Adds `FORGEYARD_NAME`.
- **Server address, as that machine reaches it** (default: this server's `PUBLIC_URL`, or, while
  `PUBLIC_URL` is empty, the address you opened this page with): change it
  when the machine reaches the server by another address: through a VPN, a forwarded port
  (`https://127.0.0.1:7860`) or another LAN address. When that host is not in the server's certificate the page says so: add it to
  `TLS_EXTRA_NAMES` and restart the server, or use a name the certificate has.
- **Advanced → Port range** (`FORGEYARD_PORT_RANGE`, default `30000-32767`): the host ports for
  services and model replicas. Set it when only some ports reach the machine, for example
  `40000-40099` opened in a firewall. The server must be able to reach these ports. A model replica
  takes two ports of the range: one for the agent's key guard and one for the engine behind it. Forgeyard counts them, so a range of 3
  ports holds one model: a machine whose range is full is skipped, and a replica with nowhere else to go
  waits ([No free host port](troubleshooting.md#a-replica-waits-no-free-host-port)).

A field the agent would reject shows its error instead of a command. The image's tag is the
server's own version, so agent and server always match. An admin can point the command at a mirror,
a private registry or a digest with [`AGENT_IMAGE`](reference.md#machines). Like the page, the
commands here start with `sudo`; as root, or when your account is in the `docker` group, leave it out.

A machine that cannot reach Docker Hub gets the image as a file, or builds it:
[Offline machines, or build it yourself](#offline-machines-or-build-it-yourself).

### NVIDIA

Needs the NVIDIA Container Toolkit (`docker run --gpus all` works). With the form's defaults, the
page's command looks like this (with your server's address, fingerprint and join token):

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

The `$(for d in …)` line passes each NVIDIA device node of the host (`/dev/nvidiactl`, `/dev/nvidia-uvm`,
`/dev/nvidia-uvm-tools`, `/dev/nvidia-modeset` and every `/dev/nvidiaN`) with `--device` as well, skipping one the host
does not have. Docker accepts them next to `--gpus all`, and it matters: the devices `--gpus` gives are set up behind
Docker's and systemd's back, and the host's next `systemctl daemon-reload` takes them away from new processes in the
container, while the ones given with `--device` stay
([New processes on a machine cannot open its GPUs](troubleshooting.md#new-processes-on-a-machine-cannot-open-its-gpus)).
If `/dev/nvidia-uvm` is not there yet (no CUDA program has run on the host since it started), run
`sudo nvidia-modprobe -u -c=0` first. With CDI set up (`sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml`)
you can use `--device nvidia.com/gpu=all` instead of both: CDI declares the devices, so they stay too.

Then:

```bash
sudo docker logs -f forgeyard-agent
```

It prints, among other lines:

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

The host's ROCm is mounted read-only so the agent can use `amdsmi`, `amd-smi` and `rocm-smi` to
read the cards. The groups are given by their **number** on the host: Docker looks a group *name*
up in the image, which has no `render` group (`Unable to find group render`). On an older system
without a `render` group (`getent group render` prints nothing), leave that `--group-add` out.

To check what the agent sees before it joins, run its `inventory` command with the same devices
(the image's command already is `forgeyard agent`, so add only `inventory`):

```bash
sudo docker run --rm --device /dev/kfd --device /dev/dri \
  --group-add "$(getent group video | cut -d: -f3)" --group-add "$(getent group render | cut -d: -f3)" \
  -v /opt/rocm:/opt/rocm:ro \
  docker.io/tonyhuang1101/forgeyard-agent:1.7.2 inventory
```

### CPU only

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

### Why these options

- **`--network host`**: model replicas listen on the host's `127.0.0.1`, behind the agent's key
  guard, which listens on the replica's published port. Both only work if the agent shares the
  host's network. It also lets the agent publish ports on the machine's own address.
- **The model cache at the same path inside and outside** (`-v /srv/forgeyard-models:/srv/forgeyard-models`):
  the agent downloads models into it, then asks the host's Docker to start the engine container
  with the model mounted *by its path on the host*. Different paths would mount nothing.
- **`/var/run/docker.sock`**: models run as containers on the host's Docker,
  next to the agent, not inside it. That socket gives full control of the host's Docker, which is
  why the agent's container is trusted like the agent itself.
- **The `forgeyard-agent` volume** keeps the machine's credential and the pinned CA. Keep it: the
  same `docker run` after a restart, an upgrade or `docker rm` brings the same machine back, and
  the join token is not used again (the log says so). Without it the machine has to join again.
- **`FORGEYARD_*` variables** instead of flags: they are the same settings as in
  [agent.toml](reference.md#agent-settings). You can also mount a file:
  `-v /etc/forgeyard/agent.toml:/etc/forgeyard/agent.toml:ro`.
- The agent runs as **root** inside the container: it needs the Docker socket and switches to the
  unprivileged account `forgeyard-run` for processes. Engines never run as root.
- There is no systemd in the container, so processes are limited with rlimits (the image
  sets `FORGEYARD_LIMITS=rlimit`). Processes run inside the agent's container and stop
  with it; models in containers keep running on the host.

### Offline machines, or build it yourself

The page shows these under **Advanced / offline**. A machine that cannot reach Docker Hub (no
internet access, or a DNS filter) gets the image as a file. On a machine that can, pull it and save
it:

```bash
sudo docker pull docker.io/tonyhuang1101/forgeyard-agent:1.7.2 && \
  sudo docker save docker.io/tonyhuang1101/forgeyard-agent:1.7.2 | gzip > forgeyard-agent.tar.gz
```

Copy `forgeyard-agent.tar.gz` to the new machine (`scp`, a USB disk) and load it there:

```bash
gunzip -c forgeyard-agent.tar.gz | sudo docker load
```

When the two machines differ (x86_64 and arm64), add `--platform linux/arm64` or
`--platform linux/amd64` to `docker pull`. Then run the page's command as it is: Docker finds the
image locally and does not pull it. With a digest in `AGENT_IMAGE`, put the tag on the command's last
line instead of the digest: a loaded image keeps its tag, not the digest it was pulled by (the page
says so too).

Or build the image on that machine, in a Forgeyard checkout of the server's version, under the same
name:

```bash
sudo docker build -f Dockerfile.agent -t docker.io/tonyhuang1101/forgeyard-agent:1.7.2 .
```

A server that names no published image ([Container images](reference.md#container-images)) puts a
local build, `forgeyard-agent:1.7.2`, in the command, and the page shows that `docker build` as its
first step.

### Move an installed agent into Docker

A machine that already joined keeps its identity if the container gets its state directory:

1. Pull the image: `sudo docker pull docker.io/tonyhuang1101/forgeyard-agent:1.7.2` (or bring it
   over, as above).
2. Stop the old agent: `sudo systemctl disable --now forgeyard-agent` (installed), or stop the
   process you started. Its models in containers keep running.
3. Start the container with the old state directory and the same model cache, and **without** the
   join variables:

   ```bash
   sudo docker run -d --name forgeyard-agent --restart always --network host --gpus all \
     $(for d in /dev/nvidiactl /dev/nvidia-uvm /dev/nvidia-uvm-tools /dev/nvidia-modeset /dev/nvidia[0-9]*; do [ -e "$d" ] && printf -- '--device %s ' "$d"; done) \
     -v /var/run/docker.sock:/var/run/docker.sock \
     -v /var/lib/forgeyard-agent:/var/lib/forgeyard-agent \
     -v /srv/forgeyard-models:/srv/forgeyard-models \
     -e FORGEYARD_MODEL_CACHE=/srv/forgeyard-models \
     docker.io/tonyhuang1101/forgeyard-agent:1.7.2
   ```

4. `sudo docker logs -f forgeyard-agent` shows `Adopted replica …` for every running model: the new
   agent takes over the containers the old one started (they carry its id, which is in the state
   directory).

Processes the old agent started outside the container are not taken over: stop them from
the UI first.

## Run a machine without internet access

A machine with no internet access of its own (behind a firewall, on a DNS filter, or reached only through
an SSH tunnel) runs models like any other machine: it needs to reach only the server. Models, engine
archives and engine images come through the server, or from another machine that already has them, and
the agent checks every file as it checks a direct download. This section goes through it in order, from
joining to a deployed model, and links to the sections with the details. In the examples, `amd-01` has no
internet access and `gpu-01` has.

Give it an agent of the server's version. Downloads through the server need 1.4; sending files to other
machines, 1.4.1; the update command, counting free ports and removing engine images, 1.4.2. The machine's
page says when its agent is too old for something.

### Join it

1. **The agent reaches the server, and nothing else.** It connects out, over HTTPS, to the server's
   address (port 7860 unless you changed it), and everything it downloads later comes over that
   connection. Add the machine as usual: **Machines** → **Add a machine**. On a machine that cannot reach
   Docker Hub, bring the agent image as a file
   ([Offline machines, or build it yourself](#offline-machines-or-build-it-yourself)).
2. **The server reaches the machine's port range.** Model replicas listen on host ports of the agent's
   port range (`FORGEYARD_PORT_RANGE`, default `30000-32767`), and the gateway connects to them. Open the
   range in the firewall, or choose a small range and forward it.
3. **Through an SSH tunnel**, one connection carries both. From the server's host, `-R` brings the
   server's port to the machine and each `-L` brings one port of the range back. With the range
   `33000-33002`:

   ```bash
   ssh -N -R 7860:127.0.0.1:7860 \
     -L 33000:127.0.0.1:33000 -L 33001:127.0.0.1:33001 -L 33002:127.0.0.1:33002 \
     USER@amd-01
   ```

   Then add the machine with **Server address, as that machine reaches it** set to
   `https://127.0.0.1:7860` and **Advanced → Port range** set to `33000-33002`
   ([the form](#run-the-agent-in-docker)).

Placement counts the free ports of the range. A model replica takes two (the agent's key guard and the
engine behind it), so three ports hold one model; a machine whose range is full is skipped, and a replica
with nowhere else to go waits ([No free host port](troubleshooting.md#a-replica-waits-no-free-host-port)).

### Choose its internet access

On the machine's page (admins), on the **Settings** tab, set **Internet access for downloads**
([details](#give-an-offline-machine-models-through-the-server)):

- **Always through the server**: for a machine with no internet access at all, like `amd-01`. Every
  model file, engine archive and pinned engine image comes through the server. The agent never tries the
  source first, so nothing waits for a failure, and the machine is never sent a Hugging Face token.
- **Auto** (the default): for a machine that usually reaches the internet. It downloads directly. Once a
  source cannot be reached from the machine (the name does not resolve, the connection is refused, reset
  or times out, the network is unreachable), the rest of that download, and the next ones from that host
  or registry for an hour, come through the server. An HTTP error (a missing file, a refused token) or a
  checksum mismatch never switches: the server would get the same answer.
- **Direct only**: never through the server. Such a machine that cannot reach a source is placed last for
  an hour ([A machine cannot reach Hugging Face](troubleshooting.md#a-machine-cannot-reach-hugging-face)).

Every byte that comes through the server crosses its network twice, so keep the machines that reach the
internet on **Auto** or **Direct only**.

### Get models onto it

Deploy as usual, or fill the machine's model cache ahead with **Download to…**, which fetches the engine
too ([Download a model before deploying it](#download-a-model-before-deploying-it)). Either way each file
comes through the server, from one of two places:

- **another machine's cache**: when a machine whose agent is 1.4.1 or later (`gpu-01`) has the model, it
  sends the file to the server, which passes it on. That machine also connects out only; it opens no port.
  The internet is used only when no machine can send the file
  ([From another machine](#give-an-offline-machine-models-through-the-server));
- **the internet**: the server downloads the file from Hugging Face or the model's URL and passes it on. A
  gated model needs the server's Hugging Face token (**Models → Sources**) or the deployment's own.

Which one it was shows in several places:

- the progress, on the deployment's page, under the model in the catalog, on the model's page and on the
  machine's page: *Downloading the model via the server: … of …* from the internet, *Downloading the model
  via the server, from gpu-01: … of …* from that machine's cache, then, on the model's and the machine's
  pages, *Downloaded … via the server* or *Downloaded … via the server, from gpu-01* when it is done;
- **Download to…**, before you start: *via the server*, or *via the server, from gpu-01*, on the
  machine's line;
- the downloads API: `via` is `direct`, `server` or `machine`, with the sending machine in `source`
  ([the reference](reference.md#download-a-model-ahead-through-the-api));
- the server's log, one line per file: *Relayed … to amd-01: …*, or *… from gpu-01 to amd-01: …*.

Engine archives (llama.cpp's process variant on a CPU machine, for example) always come from the internet
through the server: agents delete an archive once it is unpacked, so no machine has one to send.

### Get engine images onto it

- **Pinned images come through the server by themselves.** Every built-in recipe pins its images by
  digest, Forgeyard's own vision image too (since 1.4.1). The server reads the image for the machine's
  platform from its registry and passes its layers on; the agent checks each one, loads the image and runs
  it only when it matches the recorded ids. The progress says *Pulling the image via the server: … of …,
  … of … layers* ([details](#give-an-offline-machine-models-through-the-server)). So a vision model
  ([Deploy an object-detection model](#deploy-an-object-detection-model)) deploys on such a machine as it
  does anywhere.
- **An image named by a tag only** (a custom recipe's, or one you built) has no recorded digest to check
  it against, so it cannot come through the server. Put it there from the machine's page →
  **Engine images**:
  - **Upload an image**: a `docker save` file from your computer
    ([Upload an engine image to a machine](#upload-an-engine-image-to-a-machine));
  - **Copy from another machine**: an image that `gpu-01`'s container engine already has, with no file
    ([Copy an engine image from another machine](#copy-an-engine-image-from-another-machine)).
- **Remove old images** on the same page when recipes move to newer ones: **Remove** works on an image
  no deployment there uses ([Engine images](#engine-images)).
- An agent older than 1.4 gets none of this: carry the image over as a file and `docker load` it
  ([Offline machines](#offline-machines)).

### Update its agent

After a server upgrade, the machine's page shows **Update the agent** with the complete command
([Update an agent](#update-an-agent)). For a machine set to **Always through the server**, the command
carries the agent image instead of pulling it. Run its first step on a machine that can reach Docker Hub
(replace `USER`, and the host name if you reach the machine by another):

```bash
sudo docker pull docker.io/tonyhuang1101/forgeyard-agent:1.7.2 && \
sudo docker save docker.io/tonyhuang1101/forgeyard-agent:1.7.2 | gzip | ssh USER@amd-01 'gunzip -c | sudo docker load'
```

Then run its second step on `amd-01`: the `docker rm -f` and the same `docker run` on the loaded image.
No `ssh` route to the machine? Save the image to a file and carry it
([Offline machines, or build it yourself](#offline-machines-or-build-it-yourself)). An agent before 1.4.2
does not report how it runs: update it that way by hand once, and its page shows the command from then on.

### When something goes wrong

- A download or an image *via the server* fails: each message, and what to do, is under *Through the
  server, it still fails* in
  [A machine cannot reach Hugging Face](troubleshooting.md#a-machine-cannot-reach-hugging-face).
- *Cannot be placed: amd-01: no free port: 3 of 3 in use (host ports 33000-33002)*: the port range is full
  ([No free host port](troubleshooting.md#a-replica-waits-no-free-host-port)).
- *Relay of … to amd-01 cut short: the source broke off (…)* in the server's log: the source (a host on the
  internet, a registry, or `machine gpu-01`) stopped in the middle of a file. The agent asks for the rest
  again by itself and the download goes on from what is on disk; look further only when it keeps
  happening with the same source (that network, or that machine's agent log).
- A replica says its image is not on the machine:
  [A replica fails: the image is not on this machine](troubleshooting.md#a-replica-fails-the-image-is-not-on-this-machine).
- The machine shows offline: the tunnel or the firewall between it and the server
  ([An agent shows offline](troubleshooting.md#an-agent-shows-offline)).

## Run the server and the GPUs on different networks

The agent opens its connection to the server, so a machine behind NAT or a firewall joins, reports and
takes orders. The gateway works the other way: each model replica listens on a host port of its agent's
port range (default `30000-32767`), and the server connects to that port for every request. When the server
cannot reach it (the server runs at a cloud provider, the GPUs sit behind an office router), the replica
still shows healthy, and requests to it answer `502 upstream_unreachable` after the connection times out (from
1.6.10, Setup health also says so: `replica-unreachable`).
A public front for the server (Cloudflare Tunnel, ngrok, a reverse proxy) carries connections **to** the
server only: people's and agents'. It does not carry the server's connections to the machines.

From 1.7.0 the agent carries them itself, with nothing to set up: see [Through the agent's
tunnel](#through-the-agents-tunnel). With an older agent, or when you want the gateway to connect directly, there
are three other ways to give the server that path:

- **A VPN overlay** (WireGuard, Tailscale or similar) between the server and the machines. Nothing opens
  inbound at the machines' site: the VPN connects out, like the agent. The steps follow.
- **Open or forward the port range** to the machine, allowing only the server's address. This needs a
  public address at the machines' site.
- **An SSH tunnel** from the server's host, which forwards each port of a small range: [Join it](#join-it).

### Through the agent's tunnel

From 1.7.0, when the server does not accept a replica's address (the agent seems to connect from a proxy's
address, `replica-address-refused`) or cannot connect to its port (`replica-unreachable`), the gateway sends that
replica's requests back over connections the machine's agent opens to the server, like its own connection. Server
and agent must both be 1.7.0 or later; nothing else needs setting, and nothing opens at the machines' site.

- The machine's page, **Agent**, has **How the gateway reaches replicas**: **Auto** (the default: directly, and
  through the agent while the direct way does not work), **Always through the agent's tunnel** (for a machine the
  server can never connect to: the gateway then does not even try), or **Direct only**.
- On the deployment's page a replica reached this way shows **through its agent** instead of an address. Setup
  health shows `replica-via-tunnel` (information) instead of the two errors.
- Each request still carries the replica's internal key, and the machine's key guard checks it: the tunnel
  reaches only the replicas the agent runs, never another address or port on the machine.
- The tunnel uses the agent's connection to the server, so requests take the same path as the agent's
  traffic: through the proxy in front of the server, if there is one. A VPN or an open port is faster when the
  server and the machines are far apart.

### Over a VPN overlay

Every machine and the server get an address on the overlay. The examples use WireGuard with the network
`198.51.100.0/24`, the server on `198.51.100.1` and a machine on `198.51.100.2`. Tailscale gives each device a
`100.x.y.z` address instead (`tailscale ip -4` prints it); the steps are the same.

1. **Put the server's VPN address in its certificate.** Forgeyard's own certificate names `PUBLIC_URL`'s
   host and the server's address on its default route, not the VPN interface. Add the address to the
   server's `.env` and restart the server:

   ```bash
   TLS_EXTRA_NAMES=198.51.100.1
   ```

   With your own certificate, the certificate must name that address.
2. **Point the agent at the server's VPN address.** In **Machines** → **Add a machine**, set **Server
   address, as that machine reaches it** to `https://198.51.100.1:7860`. The agent publishes its replicas on
   its own end of that connection, its VPN address, and the server dials that address. Nothing else needs
   setting.
3. **Check it.** Deploy a model on the machine and send it a request. On the deployment's page, the
   replica's address is the machine's VPN address.

On the machine, the WireGuard configuration (`/etc/wireguard/wg0.conf`) looks like this:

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

`PersistentKeepalive` keeps the router's NAT entry open, so the server's connections reach the machine
through the tunnel at any time. On the server, `wg0.conf` has `ListenPort = 51820` and one `[Peer]` per
machine with `AllowedIPs = <the machine's VPN address>/32`; open UDP port 51820 to it.

**To keep agents on the server's public address**, and send only the replicas' traffic over the VPN, set
two things instead of steps 1 and 2:

- on the machine, `FORGEYARD_BIND_ADDRESS=198.51.100.2` (`--bind-address`; for the agent in Docker add
  `-e FORGEYARD_BIND_ADDRESS=198.51.100.2` to its `docker run`), so its replicas listen on the VPN address;
- on the server, `REPLICA_NETWORKS=198.51.100.0/24` in `.env`, then restart it. Without this the server does not
  dial an address the machine does not connect from
  ([The server refuses the address a machine reported](troubleshooting.md#the-server-refuses-the-address-a-machine-reported)).

## Offline machines

For the whole path, from joining such a machine to a deployed model, see
[Run a machine without internet access](#run-a-machine-without-internet-access).

A machine that cannot reach the registry (no internet access, or a DNS filter that blocks `ghcr.io`
or Docker Hub) runs the built-in recipes from engine images you carry over as files. The recipe and
the deployment stay as they are.

Since 1.4 there are two easier ways, with a 1.4 agent: the built-in recipes' images (all pinned) come
**through the server** by themselves, layer by layer
([Give an offline machine models through the server](#give-an-offline-machine-models-through-the-server)),
and any image file can be **uploaded** from the machine's page
([Upload an engine image to a machine](#upload-an-engine-image-to-a-machine)). The steps below still
work, for an older agent or without the server.

1. **Find the image.** On **Models → Engines**, open the engine's page and then **Machine without registry access:
   load the image** on the recipe: it lists the image of each container variant with the commands
   below filled in. A machine gets the first variant whose `when` matches its card
   ([Built-in recipes](reference.md#built-in-recipes)): llama.cpp runs an AMD APU (gfx1151, gfx1150,
   …) on `vulkan`, for example. A replica on the deployment's page shows the image it runs.
2. **On a machine that can reach the registry**, pull the image by its digest, give it its tag, and
   save it. For llama.cpp's Vulkan variant (the page has the commands with its digest):

   ```bash
   sudo docker pull ghcr.io/ggml-org/llama.cpp@sha256:<digest> && \
     sudo docker tag ghcr.io/ggml-org/llama.cpp@sha256:<digest> ghcr.io/ggml-org/llama.cpp:server-vulkan-v1.0.0-b12359-b1b770d && \
     sudo docker save ghcr.io/ggml-org/llama.cpp:server-vulkan-v1.0.0-b12359-b1b770d | gzip > llama.cpp-server-vulkan-v1.0.0-b12359-b1b770d.tar.gz
   ```

   Pulled by the digest, the file holds exactly the pinned image; `docker load` keeps the tag, which
   is how the agent finds it. When the two machines differ (x86_64 and arm64), add `--platform
   linux/amd64` or `--platform linux/arm64` to `docker pull`.
3. **Copy the file** to the offline machine (`scp`, a USB disk) and load it there (Podman: `podman
   load`):

   ```bash
   gunzip -c llama.cpp-server-vulkan-v1.0.0-b12359-b1b770d.tar.gz | sudo docker load
   ```

4. **Deploy** as usual.

**How Forgeyard checks the loaded image.** Recipes pin images as `tag@sha256:…`, and Docker finds such
a reference by the digest only. A loaded copy often lacks it: Docker's classic image store keeps the
tag but drops the registry digest, and its containerd store can give the copy an id of its own. So
when the digest is missing but the tag is there, the agent compares that image with the ids recorded
for the pinned image (`forgeyard/recipes/images.lock.json`): the registry's digests (the index, and
each platform's manifest and config), or, when the id is one of the store's own, its content (the
layers, platform, entrypoint, command, environment, user, working directory and stop signal). A
match runs by its local image id, with no pull. Any other image under that tag is never run: the
agent asks the registry for the pinned image instead. So the built-in recipes work offline as they
are, with no custom recipe that names an image by tag only.

Ids are recorded for every image of the built-in recipes, and for a custom recipe that names one of
them exactly. Another image pinned by digest cannot be checked: on an offline machine, name it by its
tag only in your custom recipe. The check needs an agent of 1.3 or later; an older one
tries to pull.

## Deploy an object-detection model

Object detection, segmentation and depth are model kinds of their own (1.4): you add them to the
catalog (**Models**) and deploy them from **Serving** like any other model. They run on Forgeyard's own vision
server (recipe `vision`): the CUDA build on an NVIDIA GPU (one card shared by memory), the CPU build on
any machine, AMD ones included. The model comes from the machine's model cache, so it is downloaded once
and an offline machine works once its cache has it.

1. **Models → Add a model → Recommended**: *Object detection, segmentation and depth* lists RT-DETRv2 R18
   (detection, the 80 COCO classes), SAM 2.1 Hiera tiny (segmentation) and Depth Anything V2 Small
   (depth), all Apache-2.0. Or search Hugging Face with the task **Object detection**, **Segmentation**
   or **Depth estimation**: any transformers detection model (RT-DETR, D-FINE, DETR without a timm
   backbone…), SAM 2 or 2.1, or depth model (Depth Anything, DPT…) with a permissive licence (Apache-2.0,
   MIT, BSD). Another licence, or none, cannot be added. Since 1.4.4 the list also has three detectors
   that **find what you name** (Grounding DINO tiny, MM-Grounding-DINO tiny, OWLv2 base): no fixed classes,
   each request says what to look for (see below). They need the vision image of 1.4.4 or later.
2. **Deploy**: the suggestion is the CPU (about 1.3 GiB of RAM, a fraction of a second to a second and a
   half per image on four threads) or an NVIDIA GPU (the files plus about 1.5 GiB on a shared card).
3. The deployment shows up under **Serving → Vision**, with its path. **Try it** on its page
   sends a test image; the **Playground** (the model under *Vision* in its picker) takes your own pictures.

Call it with an API key at `/v1/vision/detect` (or `/segment`, `/depth`), the model's name in `model`
and the picture as a file field `image`. A detector that finds what you name also takes `labels`, the
names to look for (a comma-separated field, or a JSON list), and refuses a request without them (400
`labels_required`):

```bash
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/vision/detect \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" \
  -F model=grounding-dino-tiny -F image=@cats.jpg -F 'labels=cat, remote control' -F threshold=0.3
```

The other kinds:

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

From Python (vision is Forgeyard's own API: the OpenAI SDK has none, any HTTP client works):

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

The answers: `detections` (label, score, box), `masks` (score, area, box and a 1-bit PNG each, best
first) or `depth_png` (with `min` and `max`); each with the image's `width` and `height`. Everything they
take is in the [reference](reference.md#vision). Usage counts one image per request and its
kilopixels; a key's model list and requests per minute apply as for any model.

A machine that cannot reach Docker Hub gets the vision image through the server, like every pinned engine
image ([Offline machines](#offline-machines)); or load it there (Models → Engines → `vision` → *Machine
without registry access* gives the commands).

## Classify images

Image classification (1.4.4) is a model kind of its own, *Image classification* (task `image-classify`),
answered at `/v1/vision/classify` by the same vision server; it is not text classification (`/v1/classify`).
Two sorts of model:

- **Fixed classes:** ViT, ConvNeXt V2, DINOv2 classifiers… (an `…ForImageClassification` model) know their
  own list, often the 1,000 ImageNet classes, and answer the best of them.
- **Zero-shot:** CLIP and SigLIP 2 sort a picture into the labels you send with each request (`labels`),
  each read as "This is a photo of …" (`template` changes that). SigLIP scores each label on its own
  (`multi_label: true`: several can fit, or none); CLIP shares 1 between them.

1. **Models → Add a model → Recommended → Image classification** lists SigLIP 2 base and LAION's CLIP
   ViT-B/32 (zero-shot), ViT base, ConvNeXt V2 tiny and DINOv2 small (ImageNet classes), Apache-2.0 or MIT.
   Or search Hugging Face with the task **Image classification**.
2. **Deploy** it like the other vision models: a CPU is enough (0.1 to 0.4 s per picture on four threads).
   It needs the vision image of 1.4.4 or later.
3. Call it:

```bash
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/vision/classify \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" \
  -F model=vit-base-patch16-224 -F image=@cats.jpg -F top_k=3
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/vision/classify \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" \
  -F model=siglip2-base -F image=@cats.jpg -F 'labels=cats on a sofa, a dog, an invoice'
```

The answer: `labels`, best first, each `{"label", "score"}`, and `multi_label`. A zero-shot classifier
without `labels` answers 400 `labels_required`; a classifier with fixed classes given `labels` answers 400
`labels_not_supported`.

## Try vision in the Playground

The Playground's vision panel sends a picture to a vision model ([deployed like any other](#deploy-an-object-detection-model)),
as you, without an API key. Everyone signed in may use it; the requests count as `console` under the
model in **Usage**. There is no Vision tab since 1.4: vision models are in the Playground's one model
picker, and 1.3's address (`/playground?tab=vision`) opens the first one. The apps made from the 1.3
templates are gone ([removed in 1.5.3](reference.md#apps-removed)): vision models replace them.

1. Open the **Model** picker and choose a model under **Vision**: each is listed with its task. Only
   ready models are listed; with none at all, the Playground says so and admins and operators get a link
   to the catalog.
2. Drop a PNG, JPEG or WebP picture on the box, or **Choose an image** (at most 20 MiB).
3. Then, by task:
   - **Object detection:** **Detect objects** draws a box with the label and score of everything the
     model found; **Score at least** hides the weaker ones without asking again. A detector that finds
     what you name (1.4.4) first asks **Find these**: type the names, separated by commas (*cat, remote
     control*), then **Find**; the slider starts at 0.3, as these models score lower.
   - **Segmentation:** click a point on something, or drag a box around it. The best mask is laid over
     the picture; the buttons above it switch between the masks the model offers. Click or drag again
     for another.
   - **Depth estimation:** **Estimate depth** shows the depth map beside the photo, brighter or warmer
     where it is nearer, in **Colour** or **Grey**. The depth is relative, not metres.
   - **Image classification (1.4.4):** **Classify** lists the best classes with a bar for each score. A
     zero-shot classifier first asks for **Labels**, separated by commas (*a cat, a dog, a screenshot*).

Under the result: which replica answered, the picture's size and the time the model and the whole request
took. A stopped model, or a picture it cannot read, is said in plain words. The console sends it to
`/api/playground/vision/<task>`, the same as `/v1/vision/<task>` for the signed-in person
([reference](reference.md#vision)).

## Send images to a model

1. **Add a model that reads images.** On **Models → Add a model → Recommended**, the **Vision** group
   has Qwen3-VL 2B, 4B and 8B for vLLM, and Qwen3-VL as GGUF with its projector file for llama.cpp
   (a CPU, or an AMD APU). Any model works whose catalog entry says *Images*: the catalog reads it
   from the model's `config.json`. For a GGUF repository, choose its **Projector** file too (F16 is
   chosen when there is one; *None* makes it text only).
2. **Deploy it** as usual. *Images per request* (4), *Videos per request* (0, off) and *Largest
   request* (64 MiB) are under **Advanced**; the defaults work. The estimate shows the vision
   encoder (vLLM) or the projector (llama.cpp) as parts of its own.
3. **Call it** with an image as a `data:` URI or an `https://` URL:

   ```python
   import base64

   with open("photo.jpg", "rb") as f:
       photo = "data:image/jpeg;base64," + base64.b64encode(f.read()).decode()
   client.chat.completions.create(model="qwen3-vl-8b", messages=[{"role": "user", "content": [
       {"type": "text", "text": "What is in this picture?"},
       {"type": "image_url", "image_url": {"url": photo}},
   ]}])
   ```

   An `https://` URL is downloaded by the gateway (public addresses only, at most
   `MEDIA_FETCH_MAX_MB` per image) and passed on as data. An image server on your LAN needs
   `MEDIA_ALLOW_PRIVATE_HOSTS=true` on the server.
4. **Try it in the Playground:** the image button next to the message box attaches images.

**Video:** set *Videos per request* to 1 or more under **Advanced** and send a `video_url` part.
On vLLM this makes the engine reserve memory for a long video when it starts, which leaves less for
the KV cache: lower the context if it does not start. On llama.cpp, give the deployment a context of
8,192 or more: Qwen3-VL reads a video at its own 2 frames a second (*Video frames per second* applies
to other models), and a 6-second clip took 5,345 tokens.

**A custom llama.cpp recipe** (another build, for example) reads images once it passes the
projector and says what it takes:

```yaml
optional_args:
  - if_model: mmproj
    args: [--mmproj, "{mmproj_file}"]
media: {inputs: [image, audio, video], files: false}
```

## Use tool calling and reasoning

Agent tools (Open WebUI, Continue, Cline, n8n, LangChain…) send chat requests with `tools`; their settings are on
[Connect a tool](connect-a-tool.md). Since 1.6.7 the recommended chat models answer them on both engines:

- **vLLM** starts Qwen3, Qwen3-VL, gpt-oss, Gemma 4 and Llama 3.x with a tool-call parser for their family, and
  Qwen3 and Gemma 4 models that think with a reasoning parser ([the table](reference.md#built-in-recipes)). A
  model you add from Hugging Face gets the same flags when its `config.json` names one of these families; whether
  it thinks is read from its chat template (Qwen3-Coder and Qwen3-*-Instruct-2507 do not).
- **llama.cpp** reads tools and thinking with the model's own chat template; nothing to set.

```python
tools = [{"type": "function", "function": {
    "name": "get_weather", "description": "The current weather in a city.",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]
out = client.chat.completions.create(model="qwen3-4b", tools=tools, messages=[
    {"role": "user", "content": "What is the weather in Paris right now?"}])
call = out.choices[0].message.tool_calls[0]
print(call.function.name, call.function.arguments)    # get_weather {"city": "Paris"}
```

Streamed, the call comes as `delta.tool_calls` pieces: the first names the function, the next ones carry its
arguments. Llama 3.x on vLLM 0.35 (`llama3_json`) sends the arguments whole, in one piece.

**Thinking** (Qwen3; Gemma 4 when asked with `reasoning_effort` or `chat_template_kwargs: {"enable_thinking":
true}`) comes apart from the answer: in `reasoning` on vLLM and `reasoning_content` on llama.cpp. `content` holds
only the answer. To leave Qwen3's thinking out, send `chat_template_kwargs: {"enable_thinking": false}`. The
Playground shows the thinking from either field.

**A model that cannot call tools.** vLLM has no parser for Gemma 3 (and others not in the table). A request with
`tools` to such a model gets 400 `tools_not_supported` from the gateway, naming the model; if the route has
another target that calls tools, the request goes there instead. A request without `tools` is served as before.

**Another parser.** Put the flags in the deployment's **Extra engine arguments** (for example
`--tool-call-parser` and `qwen3_coder` for Qwen3-Coder): a flag there replaces the one Forgeyard would add, and
the others stay. Apply it with a restart. The recommended Qwen3-Coder entries already carry that parser in their
engine arguments; see [Connect a tool](connect-a-tool.md#before-you-start) for which one to pick.

**After upgrading to 1.6.7,** a vLLM deployment of these families gets the flags at its next start. Until then
it still answers 400 to `tools` and keeps Qwen3's thinking inside `content` between `<think>` tags. After the
restart the thinking is in `reasoning`: a client that read it from `content` needs to read `reasoning`. That needs
a model added in 1.6.7: one that was in the catalog before the upgrade gets no reasoning parser (it answers as in
1.6.6) until you remove it from the catalog and add it again.

## Use the Anthropic Messages API

Since 1.6.7 the gateway also serves Anthropic's Messages API for chat models: `POST /v1/messages` and
`POST /v1/messages/count_tokens`. vLLM and llama.cpp answer it themselves, and so does Anthropic: the gateway sends
the request to a deployment's replica, or to an Anthropic provider's own Messages API, with the same rules as a chat
request (the key's limits and cloud setting, the route's tiers, waking a sleeping model, budgets). With the Anthropic Python SDK (`pip install anthropic`), give the server's address without `/v1` (the SDK
adds `/v1/messages`) and a Forgeyard API key, which the SDK sends as `x-api-key`:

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

Qwen3's thinking comes as a `thinking` block before the `text` block, so the answer is the last block. Tools work
as at `/v1/chat/completions` (see [Use tool calling and reasoning](#use-tool-calling-and-reasoning)): give
`tools=[{"name": …, "input_schema": {…}}]` and read the `tool_use` block. Images go as `image` blocks with a
`base64` or `url` source; the gateway fetches a URL itself.

`usage.input_tokens` is Anthropic's count of the prompt tokens that were not read from the prompt cache. When the
engine reuses a prompt it saw before (llama.cpp and vLLM both do), it can be as small as 1: the rest is in
`usage.cache_read_input_tokens` (and, on vLLM, `cache_creation_input_tokens` for tokens it just cached). The whole
prompt is the sum of the three, and that is what **Usage** and the request log count as prompt tokens.

What is different from Anthropic's own API:

- **Providers: Anthropic only.** A route's Anthropic provider gets the request at Anthropic's own `/v1/messages`,
  with your `anthropic-version` and `anthropic-beta`, and keeps prompt caching and thinking; a key with cloud
  **Local first, cloud when busy** reaches it only after a local tier, as for chat. Other providers are skipped: a model that only they
  serve answers 400 `endpoint_local_only`; use `/v1/chat/completions` for those. A request with images stays on local
  deployments.
- **Errors** have Anthropic's shape, with Forgeyard's own `error.code` (for example `model_not_found`,
  `tools_not_supported`) next to `error.type`.
- **Not offered:** Message Batches, these endpoints in `/v1/batches`, and the Playground. What the engine does not
  implement (prompt caching, `document` blocks on vLLM) is the engine's answer.

To use Claude Code with it, see [Connect a tool](connect-a-tool.md#claude-code); the details of the endpoints are in
the reference ([Anthropic's Messages API](reference.md#anthropics-messages-api)).

## Use the Responses API

Since 1.6.7 the gateway also serves OpenAI's Responses API for chat models: `POST /v1/responses`. vLLM and llama.cpp
answer it themselves, and so do OpenAI and Azure OpenAI providers (see [Through an OpenAI or Azure
provider](#through-an-openai-or-azure-provider) below); the gateway sends the request with the same rules as a chat
request (the key's limits and cloud setting, the route's tiers, waking a sleeping model). With the OpenAI Python SDK, the base URL and key are
the ones you use for chat:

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

**Forgeyard stores no response.** Each request carries the whole conversation in `input`: append the previous
answer's `output` items, then your next message. `previous_response_id` is refused with 400
`response_state_not_supported`, and `GET /v1/responses/{id}` answers 404 `response_not_stored`. `store` may be sent
and is ignored.

```python
history = [{"role": "user", "content": "My name is Ann."}]
r = client.responses.create(model="qwen3-4b", input=history)
history += [item.model_dump(exclude_none=True) for item in r.output]
history.append({"role": "user", "content": "What is my name?"})
print(client.responses.create(model="qwen3-4b", input=history).output_text)
```

**Tools** are your own functions (`"type": "function"`), on a model that calls tools (see
[Use tool calling and reasoning](#use-tool-calling-and-reasoning)). The model's call comes as a `function_call` output
item; run it and send the result back as a `function_call_output`:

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

What is different from OpenAI's own API:

- **Built-in tools** (`web_search`, `file_search`, `code_interpreter`, `computer_use_preview`, `image_generation`,
  `mcp`) run at OpenAI; here they answer 400 `tool_type_not_supported`.
- **Images** go as `input_image` parts with a `data:` URI or an http(s) URL, which the gateway fetches itself; file
  ids are not taken. Qwen3's thinking comes as a `reasoning` output item before the message, so read `output_text`
  rather than the first item.
- **Providers of other kinds** (Anthropic, Gemini, OpenRouter, other OpenAI-compatible servers) are not reached: a
  model only they serve answers 400 `endpoint_local_only`; use `/v1/chat/completions` for those.
- **Not offered:** background responses, conversations, this endpoint in `/v1/batches`, and the Playground.

### Through an OpenAI or Azure provider

A model whose route has an OpenAI or Azure OpenAI provider (see [Cloud providers](cloud-providers.md)) takes the same
requests: the gateway sends them to the provider's own `/v1/responses` with the provider's key, never yours. Which
target answers follows the key's cloud setting, as for chat: with **Local first, cloud when busy** (`fallback`) the provider answers only when the
local tiers before it cannot (`X-Forgeyard-Target` names it), with **Local first, plus cloud models** (`on`) it may answer a model only the provider
serves, and with **Local only** (`off`) or `X-Forgeyard-Local-Only: 1` it never does. The code above does not change.

- Forgeyard still stores nothing, and the provider does not either: `store` is always sent as `false`. Send the whole
  conversation each time, as above; the response's `id` from OpenAI cannot be used with `previous_response_id`.
- Built-in tools stay refused (400 `tool_type_not_supported`): OpenAI would run them and bill them outside the
  budgets Forgeyard keeps. Use `function` tools.
- Images and files are not sent to providers (400 `media_local_only` for a model only a provider serves), as for chat.
- Usage and cost come from the provider's `usage`: cached input tokens at the model's cache-read price, reasoning
  tokens as output. Budgets reserve the estimate (`input`, `instructions`, `max_output_tokens`) before the request
  leaves, as for chat.

To use Codex CLI with it, see [Connect a tool](connect-a-tool.md#codex-cli); the details are in the reference
([OpenAI's Responses API](reference.md#openais-responses-api)).

## Turn text into speech

1. **Add a speech model.** On **Models → Add a model → Recommended**, the **Text to speech** group
   has:
   - Qwen3-TTS 0.6B or 1.7B CustomVoice for an NVIDIA GPU (vLLM-Omni): Chinese and English, nine
     voices. About 10 and 12 GiB of GPU memory.
   - Qwen3-TTS 1.7B as GGUF for llama.cpp: Chinese and English on an AMD APU or the CPU; it has one
     voice of its own.
   - Kokoro 82M (speaches) and Chatterbox Turbo (llama.cpp): small English voices for a CPU.

   A model from **Search Hugging Face** works when it is tagged *text-to-speech* and a recipe serves
   its format: safetensors Qwen3-TTS for vLLM-Omni, a TTS GGUF with its projector (`mmproj-*.gguf`)
   for llama.cpp, an ONNX Kokoro or Piper repository for speaches.
2. **Deploy it** as usual. *Longest input* is under **Advanced**; its default works.
3. **Call it** with the OpenAI SDK:

   ```python
   with client.audio.speech.with_streaming_response.create(
       model="qwen3-tts-1-7b", voice="vivian", input="今天天氣很好。", response_format="wav",
   ) as response:
       response.stream_to_file("speech.wav")
   ```

   `GET /v1/audio/voices?model=qwen3-tts-1-7b` lists the voices and the formats the model makes.
   For audio as it is made, add `extra_body={"stream_format": "audio"}` with `pcm` or `wav`.
4. **Try it in the Playground:** a speech model gets a **Speak** box with its voices, formats and a
   player.

**Which format:** vLLM-Omni makes wav, pcm, flac, mp3 and opus; llama.cpp wav and pcm; speaches
mp3, flac, wav and pcm. Without `response_format` you get the engine's default (wav, or mp3 from
speaches), not OpenAI's mp3. `pcm` is 16-bit mono at the rate the answer states
(`x-audio-sample-rate`, or `rate=` in its `Content-Type`).

**On an AMD APU (Vulkan):** Qwen3-TTS can give slightly different audio for the same request with
llama.cpp's cooperative matrices on (ggml-org/llama.cpp#32050). If its speech sounds wrong there, add
a custom recipe whose vulkan variant sets `GGML_VK_DISABLE_COOPMAT: "1"` in its `env`.

## Generate images

1. **Add an image model.** On **Models → Add a model → Recommended**, the **Images** group has:
   - Z-Image-Turbo, Stable Diffusion XL and FLUX.1-schnell for an NVIDIA GPU (vLLM-Omni). About
     30, 17 and 42 GiB of GPU memory with the default caps; FLUX.1-schnell is gated (accept its terms on
     Hugging Face and give a token).
   - Z-Image-Turbo and FLUX.1-schnell as GGUF for stable-diffusion.cpp: an AMD GPU or APU (Vulkan) or
     an NVIDIA GPU (CUDA), about 18 and 19 GiB at 1024x1024, or the CPU (slowly).
   - Stable Diffusion 1.5 as GGUF for the CPU: small and old (512x512), to check that images work.

   A model from **Search Hugging Face** works when it is tagged *text-to-image* and is a diffusers
   repository (vLLM-Omni) or GGUF / safetensors files (stable-diffusion.cpp; choose the model file, and
   the text encoder and VAE files beside it are found by their names). The catalog shows its licence;
   check it before you use the images.
2. **Deploy it** as usual. *Images per request* and *Default size* are on the form; the largest side,
   steps, queue, timeout and offloading are under **Advanced**. Their defaults work.
3. **Call it** with the OpenAI SDK:

   ```python
   import base64

   out = client.images.generate(model="z-image-turbo", prompt="A lighthouse on a rocky coast at sunset",
                                size="1024x1024", n=1)
   with open("lighthouse.png", "wb") as f:
       f.write(base64.b64decode(out.data[0].b64_json))
   ```

   Steps, a negative prompt and a seed go in `extra_body`:
   `extra_body={"num_inference_steps": 8, "negative_prompt": "blurry", "seed": 7}`.
4. **Try it in the Playground:** an image model (under *Images* in the picker) gets an **Image** panel with a prompt, the sizes the
   deployment takes and how many images, and a download link under each.

**How long:** seconds per image on an A100; minutes on a CPU. Measured on 16 to 32 cores of a busy
x86-64 machine: Stable Diffusion 1.5 at 512x512 with 20 steps about 100 s; Z-Image-Turbo (Q4_0) with 8
steps about 2 minutes at 512x512 and 8.5 minutes at 1024x1024. Raise *Timeout* under **Advanced** for slow
machines or large sizes.

**The model's own settings** (Z-Image-Turbo needs CFG 1 and 8 steps) live in the catalog entry's
engine arguments for stable-diffusion.cpp (`--cfg-scale 1 --steps 8`); the recommended entries carry
them. vLLM-Omni reads them from the model itself.

**On an offline AMD machine:** with a 1.4 agent, the `sd-cpp` recipe's Vulkan image (pinned) and the
model come through the server, the model from another machine's cache when one has it
([Run a machine without internet access](#run-a-machine-without-internet-access)). With an older agent,
load the image with `docker load` ([Offline machines](#offline-machines)); for the model, deploy it once on
a machine that can reach Hugging Face, then copy its directory from that machine's model cache
(`hub/models--<org>--<name>`, with `tar` or `rsync -a`: it uses relative links) into the same place in
the offline machine's cache. The deployment there finds it cached and downloads nothing.

## Generate videos

1. **Add a video model.** On **Models → Add a model → Recommended**, the **Video** group has
   Wan2.1-T2V-1.3B (832x480 at 16 fps, about 22 GiB of GPU memory with the default caps) and
   Wan2.2-TI2V-5B (1280x704 at 24 fps, about 33 GiB; its estimate is not yet measured), both Apache-2.0
   and for an NVIDIA GPU (vLLM-Omni). A model from **Search Hugging Face** works when it is a diffusers
   repository whose `model_index.json` names a text-to-video pipeline (`WanPipeline`).
2. **Deploy it** as usual. *Default size*, *Default length* and *Longest video* are on the form; the
   largest side, frames per second, steps, jobs at once, jobs per key, how long results are kept, the
   longest job and offloading are under **Advanced**. Their defaults work.
3. **Call it** with the OpenAI SDK: ask for the video, poll it, then download it.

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

   `seconds` is a string, as in OpenAI's API. Give `size` as the model takes it: OpenAI's own sizes
   (`1280x720`, `720x1280`) are larger than Wan2.1-1.3B allows. Steps, a negative prompt and a seed go in
   `extra_body`: `extra_body={"num_inference_steps": 30, "negative_prompt": "blurry", "seed": 7}`.
   `client.videos.list()` lists your key's videos and `client.videos.delete(video.id)` cancels one at
   work or deletes a finished one.

   With curl, as a form:

   ```bash
   curl https://192.168.1.20:7860/v1/videos -H "Authorization: Bearer $FORGEYARD_KEY" \
     -F model=wan2.1-t2v-1.3b -F prompt="A red kite over a green hill" -F seconds=5 -F size=832x480
   curl https://192.168.1.20:7860/v1/videos/<id> -H "Authorization: Bearer $FORGEYARD_KEY"
   curl https://192.168.1.20:7860/v1/videos/<id>/content -H "Authorization: Bearer $FORGEYARD_KEY" -o kite.mp4
   ```

4. **Try it in the Playground:** a video model gets a **Video** panel with a prompt, the sizes and
   lengths the deployment takes, the job's progress, and the finished video playing in the page with a
   download link. Your earlier videos with that model are listed under it.

**How long:** minutes per video, one at a time per replica; the others wait their turn on it.
Raise *Longest job* under **Advanced** for long or large videos.

## Edit an image

From 1.5.5 a model that edits images changes pictures you give it, following an instruction: "make the sky
purple", "put the sofa from the second picture in the room". It answers at `/v1/images/edits`, as OpenAI's API does.

1. **Add a model that edits.** On **Models → Add a model → Recommended**, the **Images** group has FLUX.2 [klein] 4B
   (Apache-2.0, marked *Edits images*), which also makes images from text:
   - for an NVIDIA GPU (vLLM-Omni): about 35 GiB of GPU memory with the default caps (Forgeyard's estimate, not yet
     measured);
   - for stable-diffusion.cpp, from Comfy-Org's repository (the model, its Qwen3-4B text encoder and its VAE in one
     place): an AMD GPU or APU (Vulkan), an NVIDIA GPU (CUDA), or the CPU (minutes per image). About 30 GiB at
     1024x1024.

   A model's page says *Edits images* (or *Edits images only*, for a model that makes nothing from text alone, such as
   Qwen-Image-Edit) and how many input images it takes.
2. **Deploy it** as usual. Under **Advanced**, *Input images* is how many pictures a request may give (1 by default;
   FLUX.2 [klein] takes up to 4) and *Largest input* how wide or tall each may be (2,048 pixels on vLLM-Omni, 1,024 on
   stable-diffusion.cpp). Each input image adds to the memory a request needs, and the estimate counts it.
3. **Call it** with the OpenAI SDK:

   ```python
   import base64

   out = client.images.edit(model="flux.2-klein-4b", image=open("room.png", "rb"),
                            prompt="Make it a watercolour painting; keep everything where it is")
   with open("room-watercolour.png", "wb") as f:
       f.write(base64.b64decode(out.data[0].b64_json))
   ```

   Several pictures go as a list: `image=[open("room.png", "rb"), open("sofa.png", "rb")]`; the first one sets the
   shape of the result, and the instruction can name the others ("the sofa from the second picture"). Without a
   `size`, the result keeps the first picture's shape at the deployment's default size. In JSON, give the pictures as
   addresses: a base64 `data:` URL, or an `http(s)` address that the server fetches (public addresses only, unless the
   server allows private ones):

   ```bash
   curl https://192.168.1.20:7860/v1/images/edits -H "Authorization: Bearer $FORGEYARD_KEY" \
     -H "Content-Type: application/json" \
     -d '{"model": "flux.2-klein-4b", "prompt": "Make the sky purple",
          "images": [{"image_url": "https://example.com/street.jpg"}]}'
   ```

4. **Try it in the Playground:** a model that edits gets **Edit images** beside **Make from text** in its **Image**
   panel. Drop, paste or choose 1 to *Input images* pictures (PNG, JPEG or WebP), write the instruction, choose a
   size (*Like the first image* by default), how many and a format, and press **Edit**. The pictures you gave are
   shown beside the results, each with a download link. A model that only edits opens in this mode.

**Not taken:** a mask (OpenAI's `mask`: 400 `mask_not_supported`; describe the change in the instruction instead),
a `file_id` (Forgeyard keeps no files), and `/v1/images/variations` (OpenAI has closed it too: send the picture to
`/v1/images/edits` with `n` and an instruction such as "a variation of this picture"). The refusals and what to do:
[An image edit is refused](troubleshooting.md#an-image-edit-is-refused).

**Photos of people.** Forgeyard checks the request's shape, not what a picture shows or what the instruction asks,
and an edit model changes real photos realistically. Before you open such a deployment to others, read its model card's
responsible-use notes and licence (the model page links it) and put a filter in front if your users need one.
Nothing of an edit is kept: not the instruction, not the pictures.

## Make a video from a picture

From 1.5.5 a video model that takes a **start image** makes a video that begins with your picture and follows the
prompt (OpenAI's `input_reference` on `/v1/videos`).

1. **Add a model that takes one.** On **Models → Add a model → Recommended**, the **Video** group has Wan2.2-TI2V-5B,
   marked *Image to video*: the start image is optional, so it makes videos from text too. About 33 GiB of GPU memory
   (not yet measured), an NVIDIA GPU (vLLM-Omni). Image-to-video pipelines that need a start image every time
   (`WanImageToVideoPipeline`, for example Wan2.2-I2V-A14B, which needs a free 80 GB card) can be added from
   **Search Hugging Face**; their page says *Image to video only*. Wan2.1-T2V-1.3B takes no start image.
2. **Deploy it** as for videos. *Largest start image* under **Advanced** is how wide or tall the picture may be (2,048
   pixels).
3. **Call it** with the OpenAI SDK:

   ```python
   video = client.videos.create(model="wan2.2-ti2v-5b", prompt="The boats rock gently in the harbour",
                                input_reference=open("harbour.png", "rb"), seconds="5", size="1280x704")
   ```

   Then poll and download it as in [Generate videos](#generate-videos). In JSON, give the picture as an address:
   `"input_reference": {"image_url": "data:image/png;base64,…"}` or an `http(s)` address the server fetches.
4. **Try it in the Playground:** the **Video** panel of such a model has a **Start image** field: optional, or
   required (then **Generate** waits for a picture). The picture is shown beside the job and under the finished video.

The engine scales the picture to the video's size: a picture with the video's shape keeps its framing. PNG, JPEG or
WebP only (convert iPhone photos from HEIC first). The refusals and what to do are in
[A video fails, or is refused](troubleshooting.md#a-video-fails-or-is-refused). As for edits, no filter checks the
pictures: read the model card's responsible-use notes before you open the deployment to others.

## Classify text

Text classification (1.4.4) labels texts with a small, fast model: sentiment, the language, toxicity. A BERT,
RoBERTa, XLM-RoBERTa or ModernBERT classifier runs on vLLM's pooling runner (recipe `vllm-pooling`) on a GPU, one
card shared by memory; since 1.5.4 a DeBERTa, DistilBERT or BART classifier, and any of them on a machine without a
GPU, run on Forgeyard's transformers server (recipe `transformers`, any CPU). For labels you choose in each request,
see [Classify text without training (zero-shot)](#classify-text-without-training-zero-shot).

1. **Models → Add a model → Recommended**: *Text classification* lists a multilingual sentiment model (1 to
   5 stars), a language detector (20 languages, Chinese among them) and a toxicity model (6 labels, each
   scored on its own), MIT or Apache-2.0. Or search Hugging Face with the task **Text classification**: a
   classifier with two labels or more can be added, and the catalog offers the engines that run it (vLLM
   first where it can). The catalog shows its labels and the languages its card names; a reranker (one
   output) or a regression head is refused with the reason.
2. **Deploy** it. The context starts at the model's own maximum when that is shorter than the engine's
   default (512 tokens for these BERT-sized models). About 2 GiB on a shared card.
3. It shows up under **Serving → Text classification**. **Try it** on its page sends one sentence; the
   **Playground** takes your own texts, one per line, and shows every label's probability.

Call it with an API key at `/v1/classify` (Forgeyard's own API, vLLM's shape: the OpenAI SDK has none):

```bash
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/classify \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" -H "Content-Type: application/json" \
  -d '{"model": "bert-multilingual-sentiment", "input": ["Great phone, fast delivery.", "Broke after a day."]}'
```

```json
{"id": "classify-…", "object": "list", "created": 1795000000, "model": "bert-multilingual-sentiment",
 "data": [{"index": 0, "label": "5 stars", "probs": [0.01, 0.01, 0.04, 0.26, 0.68], "num_classes": 5},
          {"index": 1, "label": "1 star", "probs": [0.81, 0.14, 0.03, 0.01, 0.01], "num_classes": 5}],
 "usage": {"prompt_tokens": 19, "total_tokens": 19, "completion_tokens": 0}}
```

From Python, with any HTTP client:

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

`truncate_prompt_tokens` (a number of tokens, or -1 for the model's maximum) cuts longer texts instead of
refusing them; up to 2,048 texts per request.

### Classify with a chat model, into labels you choose

A chat model classifies into any labels with structured outputs: it can only answer one of them. On vLLM
the shortest form is `structured_outputs.choice`:

```bash
curl --cacert forgeyard-ca.pem https://192.168.1.20:7860/v1/chat/completions \
  -H "Authorization: Bearer $FORGEYARD_API_KEY" -H "Content-Type: application/json" \
  -d '{"model": "qwen3-4b", "temperature": 0,
       "chat_template_kwargs": {"enable_thinking": false},
       "messages": [{"role": "user", "content": "Which department should handle this? 我的發票金額開錯了"}],
       "structured_outputs": {"choice": ["billing", "shipping", "technical", "other"]}}'
```

The answer's `content` is one of the four. A JSON schema with an `enum` does the same on vLLM, llama.cpp
and cloud providers (`response_format: {"type": "json_schema", …}`). It is slower and costlier than a
classifier, but needs no new model, and labels can change per request. A zero-shot classifier also takes your
labels in each request, at a fraction of the cost: see the next section.

## Classify text without training (zero-shot)

A zero-shot classifier (1.5.4) chooses among labels **you name in each request**: `["billing", "technical
problem", "praise"]` today, other ones tomorrow, no training. It is an NLI model: for each label it reads the text
and a sentence such as "This text is about billing." and scores how much the text supports it. It runs on
Forgeyard's transformers server (recipe `transformers`) on any CPU, or shares a GPU.

1. **Models → Add a model → Recommended → Text classification**: `bge-m3-zeroshot-v2.0-c` reads many languages,
   Chinese among them (1.1 GiB); `roberta-base-zeroshot-v2.0-c` reads **English only** and is about four times
   faster. Both are MIT and trained only on data that may be used commercially. The model's page shows
   *Zero-shot: labels in each request* and its languages, and warns when a model reads English only: such a
   model answers Chinese text with confidence and mostly wrong (1 or 2 of 12 in our test).
2. **Deploy** it. On a CPU it needs about the model's size twice in RAM (the weights are held in float32 there,
   which the estimate counts); *Zero-shot pairs per request* (`max_pairs`, 256) caps texts x labels in one request.
3. In the **Playground**, type the labels (Enter or a comma adds one), your texts one per line, and **Classify**:
   each text's bars follow the order of your labels, the most likely marked. *Several labels may apply* scores each
   label on its own, 0 to 1. The page counts texts x labels against the deployment's cap.

Write the **hypothesis template** in the texts' language: for 12 Traditional Chinese news lines and 10 Chinese
topics, `這段文字是關於{}。` got all 12 right, the English default `This text is about {}.` 11 (the Playground has a
one-click Chinese template).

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

`probs` follow your `labels`; `"multi_label": true` scores each on its own. A model runs once per text and label,
so the time grows with both (bge-m3 on four CPU threads: about 50 ms per text and label, 12 texts x 10 labels in 6 s): keep the label list short,
give it more threads, or use the CUDA variant on a GPU for volume. Which one to use:

| You need | Use |
|---|---|
| The same few labels every day, at volume (sentiment, language, toxicity) | A classifier with fixed labels |
| Labels that change, no training, texts that stay short | A zero-shot classifier |
| The best answer for subtle or long texts, labels with explanations | A chat model with `structured_outputs.choice` (above) |

## Search images by text (image embeddings)

An image embedding model (1.5.4) turns images, and for a CLIP-like model texts too, into vectors in one space:
a text's vector lies near the vectors of the pictures it describes, so you search photos, scans or screenshots by
typing words. DINOv2 embeds images only, to find duplicates and look-alikes. They run on Forgeyard's
transformers server (recipe `transformers`) on any CPU, or share a GPU.

1. **Models → Add a model → Recommended → Image embeddings**: `siglip2-base-embed` (texts in many languages,
   768 dimensions), `clip-vit-b-32-laion-embed` (English texts, 512, small and quick) and `dinov2-small-embed`
   (images only, 384). A CLIP-like repository does two jobs, one catalog entry each: add it as **Embeddings** for
   search, and again under another name as **Image classification** to label pictures with words you choose.
2. **Deploy** it. The model's page and **Serving** show what it takes (a picture icon on an image model) and its
   vector size; *Images per request* (`max_images`, 32) caps one request.
3. In the **Playground**, type texts one per line and add pictures (choose, drop, paste a screenshot, or give an
   address the server fetches), then **Embed**: a table gives the cosine similarity of each text with each
   picture, each row's best marked. Compare within a row: a CLIP-like model scores a matching text and picture
   about 0.25 to 0.4 and an unrelated one about 0.1.

From Python, the OpenAI SDK sends typed items with `extra_body` (its `input` takes strings only); a plain list of
strings works as with any embedding model:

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

The vectors are normalised, so the dot product is the cosine. An image address is fetched by the Forgeyard server
under the media rules (public addresses only unless `MEDIA_ALLOW_PRIVATE_HOSTS`), never by the engine. Keep in
mind:

- **One model per index.** Vectors of two models do not match: re-index when you change the model behind a name.
  For that reason a request with images never goes to a cloud provider.
- **Short texts.** A CLIP-like model reads 64 to 77 tokens and cuts the rest (`usage.truncated_inputs` counts
  them): it is for captions and queries. For documents, use a text embedding model.
- **The language of the texts.** CLIP LAION-2B reads English; for Chinese queries use SigLIP 2.

## Use gated Hugging Face models

Some models (Llama, Gemma 3, FLUX.1-schnell…) are *gated*: Hugging Face serves them only to an
account that accepted their licence. Forgeyard needs a token of such an account to inspect them and
to download them, and one token for the whole server is enough:

1. On huggingface.co, sign in, open the model's page and accept its licence. Then, under
   **Settings → Access Tokens**, make a token with *Read* access.
2. Admins: open **Models → Sources** and paste it into **Hugging Face token**
   and choose **Save token**. It is stored encrypted with the server's secret key and never shown
   again, only its last four characters.
3. Add and deploy the model as usual. Inspecting it uses the server's token, and the agent that
   downloads it gets the token with the download (it never stores it).

A deployment can still bring its own token: **Deploy a model → Advanced → Hugging Face token**. It
wins over the server's for that deployment only, and deployments made before 1.3.1 keep theirs. The
same goes for the token field in **Add a model**, which is used for that one inspection.
**Remove token** takes the server's token away; deployments with their own keep working.

A token is only ever sent to Hugging Face (`HF_ENDPOINT`), never to an `https://` GGUF host. Setup
health says when a deployment of a gated model has no token to use (`gated-model-no-token`).

## Share requests between two local deployments

A deployment's **Routing and fallback** section, on its page, takes other local deployments as well as
provider models. Use it to put two copies of a model behind one model name: a 4-bit and an 8-bit build of
the same model, or the same model on two machines. Admins:

1. Deploy the second copy as usual, under a model name of its own (say `qwen3-8b-q8` beside
   `qwen3-8b`). It must answer the same kind of request: chat with chat, embeddings with embeddings.
2. Open the first deployment from **Serving**. In **Routing and fallback**, add the second deployment:
   - **to the first tier**, beside the deployment itself, to **share** the requests: the ready replicas
     of both take them in turn, the one with the fewest requests in flight first. (Weights split
     requests between provider models only.)
   - **to a later tier** (**Add a tier**), to use it **only when the first tier cannot serve**: no
     replica is ready, every one is busy, or the engine answers 429 or 503. See
     [when a request spills](cloud-providers.md#when-a-request-spills).
3. Choose **Save routing**. It applies to the next request.

Clients keep sending the first deployment's model name; `X-Forgeyard-Target` on the answer says which
deployment served it. The second deployment still answers under its own name too. A local tier needs no
cloud setting on the key: every key may use it. To share two deployments under a new name instead, make
one on **Cloud → Provider models** with both in its first tier.

## Serve LoRA adapters

A LoRA adapter is a small set of weights trained on top of a model (with Hugging Face's PEFT). Forgeyard serves
adapters you already have, beside their base model, on vLLM: one deployment of the base answers under its own model
name and under one model name per adapter. Admins:

1. Add the base model to the catalog as usual (a safetensors chat model from Hugging Face, say `Qwen/Qwen3-0.6B`).
2. **Models → Add a model**, and give the adapter's repository (say `vllm/self_cognition_Alice`). Forgeyard reads its
   `adapter_config.json`: the kind (LoRA), the rank, the layers it changes and the model it was trained on. Choose
   the **Base model**: only catalog models of the repository the adapter names are offered (the case of the name
   aside). Choose **Add to the catalog**.
3. **Deploy it** (or **Serving → Deploy a model** with the base): under **LoRA adapters**, tick the adapters to serve.
   Each answers under its catalog name, or under the **Model name** you give it. Deploy.

Clients ask for an adapter by its model name, like any other model:

```bash
curl https://forgeyard.example/v1/chat/completions -H "Authorization: Bearer $KEY" \
  -d '{"model": "alice", "messages": [{"role": "user", "content": "Who are you?"}]}'
```

The base keeps answering under the deployment's own model name. `/v1/models` lists every name a key may use; a key
limited to some models names adapters like models; usage has a row per adapter name and counts toward the
deployment.

- To add or remove adapters, or rename one: **Edit** on the deployment's page, **LoRA adapters**. The preview says
  that the replicas restart: vLLM loads its adapters when it starts.
- The estimate adds a **LoRA adapters** part: vLLM keeps one slot per adapter (`--max-loras`) at the largest rank
  among them, rounded up to a rank vLLM takes (`--max-lora-rank`: 1, 8, 16, 32, 64, 128, 256, 320 or 512), in every
  layer it can adapt.
- The adapters' machines need agent 1.7.2 or later: an older agent does not download adapters, so a deployment with
  adapters is never placed on its machine (the deploy page says why for each machine).
- The machine downloads each adapter from Hugging Face itself, with the deployment's token, never through the
  server's relay: a machine without internet access cannot serve adapters yet.
- An adapter's catalog entry cannot be deleted while a deployment serves it, and the base cannot be deleted while
  adapters of it are in the catalog. Deleting the deployment removes the adapters' model names.

Only LoRA adapters from Hugging Face with `adapter_model.safetensors` are taken, without what vLLM refuses (DoRA,
`modules_to_save`, trained biases). Only the vLLM engine serves them; other engines refuse a deployment with adapters.
See [LoRA adapters through the API](reference.md#lora-adapters-through-the-api).

## Fine-tune a model

(1.8.1) Train a LoRA or QLoRA adapter of a chat model on your own examples, on a machine whose agent trains (agent
1.8.1 or later). Admins and operators open **Fine-tuning** in the menu:

1. **Datasets → Upload a dataset**: a JSONL file with at least 10 examples, one a line, in the chat format
   (`{"messages": [{"role": "user", ...}, {"role": "assistant", ...}]}`) or the alpaca format (`{"instruction",
   "input", "output"}`, stored as chat). The server checks every line; a refused file names its first bad line.
   **Preview** shows the first examples as they will be trained. Pick a team if the team should see the dataset.
2. **Train on it** opens the new-job form with the dataset. **Basics**: the **Base model** (a safetensors chat model
   from Hugging Face in the catalog), an optional **Validation dataset** (a validation loss after each epoch),
   **LoRA** or **QLoRA**, and the **Epochs**. **Advanced settings** (closed until opened, or opened by a problem in
   one of its fields): the **Trainer recipe** (the built-in `trl-lora`, or one an admin added), batch size, learning
   rate multiplier, LoRA rank, alpha and dropout, the **Suffix** (part of the adapter's name), seed and team. Every
   number starts at the recipe's value (alpha at twice the rank) and carries a one-line hint on what raising or
   lowering it does; the numbers shown are the numbers sent. **Start training**.
3. The job's page says what happens next, then shows its status in plain words and the **Training curves**: one
   chart per metric the trainer reports (loss with training and validation lines, learning rate, gradient norm,
   token accuracy — the share of next tokens the model guessed right — and perplexity, worked out as exp(loss)),
   filling while the job trains. **Smoothing** averages out the noise (the raw values stay as a faint line), **X axis**
   switches between step and epoch, a click on a legend item hides or shows its line, a drag across a chart zooms
   into that range (**Reset zoom** or a double click goes back), and hovering shows every line's value at a step.
   While the job runs, its status line also shows **tokens per second** and **about … left**, worked out from the
   last five metrics lines (hidden until there are two, or when the trainer reports no token counts or total steps).
   Under the curves, **System** charts what the machine reports every 15 seconds, by minutes since the job started:
   **GPU memory** (the job's own processes, the whole card in use, the card's total, and the memory estimate the job
   was placed with) and **GPU utilisation**; a CPU job shows the machine's CPU utilisation instead (agents do not
   report a process's RAM). The job's own GPU memory needs a 1.7.2 or later agent; with an older one the chart says it
   is not reported and still draws the card. No agent update is needed for these charts.
   Below: the facts, the hyperparameters it runs with (each with its hint), the memory estimate, and the **Events**
   (where it started, the base model's download and the trainer image's pull before the first step, why it waits,
   when a deployment or the training window stopped it and from which step it resumes, or that it starts again from
   step 0 when it had no checkpoint yet). **Cancel job** stops it. A failed job shows the last line of the trainer's
   log (where a traceback names the error) above the whole message.
   If the job **failed**, the **Try again** box says what **Retry** does: "Retry resumes from step N on <machine>,
   where its checkpoint is" (and until when the checkpoint is kept), or "No checkpoint left: Retry starts from step
   0". **Retry** puts the same job back in the queue; **Start over** drops the checkpoint and runs from step 0 on any
   free machine. A failed job in the Jobs list has a **Retry** button too. When the job's dataset, base model or
   trainer is gone, the box says why and offers no Retry (use **Create again**).
4. When it has succeeded, the adapter is in the catalog as `<base>-<suffix>-<6 characters of the job id>`. **Deploy
   the adapter** opens the deploy form with the base model and the adapter ticked; deploy it on vLLM as in [Serve LoRA
   adapters](#serve-lora-adapters).

The time on the job page (**Trained so far** while it runs or waits, **Training time** once it is finished) counts
from each attempt's first step, not the time it sat failed or queued nor the time it spent downloading the base model.
After **Start over** it counts only the attempts after it, like the loss; a **Retry** keeps the time before it.
The loss next to it is the **Latest training loss** of the current attempt while the job runs or waits (none yet
right after **Start over**), and the **Final training loss** once it is finished. A queued job's page names what it
waits for; when it holds a checkpoint and the training window is closed, the window notice comes first and the
checkpoint panel stays below it for **Start over on any machine**.

**Create again** opens the form filled from a job (the numbers it ran with), to change one thing and train again. A
dataset or base model deleted since is left out, and a note above the form says which ones to choose again. A
job waits in the queue while no machine has room; a deployment that needs the machine stops a running job, which
resumes later from its checkpoint, unless an admin ticked **Never stop this job for a deployment**. Admins set the
**Training window** at the bottom of the Jobs tab (any time, or from–until in a time zone, with quick picks): outside
it no job starts, and running jobs that can be paused save a checkpoint and continue when it opens; while it is
closed the page says when it opens next.

A job's checkpoint is only on the machine it last ran on, so a job that stopped there (for a deployment, the window,
or a retry) runs there again: the job page says **Waiting for <machine>** and why (no room yet, or offline). If the
machine stays offline longer than the days a checkpoint is kept, or is removed, the job starts from step 0 on any
machine and its events say so. **Start over on any machine** does that at once; the steps already trained are
dropped. Admins set **Keep a failed job's checkpoints for N days** (7 by default, 0 to 90; 0 deletes them when the job
fails) below the training window. See [Fine-tuning through the API](reference.md#fine-tuning-through-the-api).

**Compare jobs**: tick 2 to 8 jobs in the Jobs list and press **Compare**. The first job ticked is the baseline. The
compare page overlays the jobs' training loss, validation loss, learning rate, gradient norm, training token accuracy
and training perplexity, one colour per job
and the baseline bolder, with the same smoothing, zoom and axis controls as a job's page; a click on a job in the
legend hides or shows it in every chart. **Settings side by side** puts each job's model, data, method,
hyperparameters, training time and the losses of its current attempt (marked "(latest)" for a job that has not
finished) in a column: a row whose values differ is marked, a value that differs
from the baseline is highlighted, and **Only differences** hides the rest. The jobs are in the page's address, so the
link opens the same comparison for anyone who may see those jobs; a job they may not see is named in a notice
instead.

## Add a cloud provider

Admins: open **Cloud → Providers**, choose **Add a provider**, pick OpenAI, Anthropic, Google
Gemini, Azure OpenAI, OpenRouter or *OpenAI-compatible server*, paste the key, and **Test
connection**. Add the models you want, then use one: open a deployment, and in **Routing and
fallback** choose **Add a tier**, put the provider model in it and **Save routing**; or serve it under a
name of its own with **Cloud → Provider models → New provider model**. Give the keys that may use it a cloud setting other than
**Local only** on **API keys**, or choose a [cloud policy](#choose-the-cloud-policy-for-keys).
[Cloud providers](cloud-providers.md#add-a-provider) has the steps for each provider, and what each
one's endpoint cannot do.

**Outside your network (cloud)** is ticked for you: always for OpenAI, Anthropic, Gemini, Azure and
OpenRouter, and for an *OpenAI-compatible server* when its base URL is a public address (or a name
that resolves to one). A private address (`10.x`, `172.16–31.x`, `192.168.x`, `100.64–127.x`,
loopback, link-local, IPv6 `fc00::/7`) or a name such as `gpu-box`, `*.local`, `*.lan` or
`*.internal` leaves it unticked. The form says why; change the tick if it is wrong. When the name
does not resolve from the server, the box stays unticked and the form says it could not tell.

## Choose the cloud policy for keys

Admins: **API keys → Cloud policy** decides what new keys get and how far people may open their own
keys to cloud providers. Pick one and choose **Save cloud policy**:

| Policy | New keys get | People may set their own keys to |
|---|---|---|
| **Local only for everyone** (the default) | Local only | Local only |
| **Local only by default; people may choose cloud when busy** | Local only | Local first, cloud when busy |
| **Cloud when busy by default** | Local first, cloud when busy | Local first, cloud when busy |
| **Cloud when busy by default; people may add cloud models** | Local first, cloud when busy | Local first, plus cloud models |
| **Custom** | your choice | your choice |

*Local first, cloud when busy* sends a request to a cloud tier only when the local deployment is unavailable, busy or
answers 429 or 503; *Local first, plus cloud models* also uses cloud tiers placed before local ones. Changing the policy
changes no existing key's own setting, but a lower maximum applies at once to keys people set
higher. Admins may give any key any setting, which locks it for its owner. Budgets still apply:
[Track and limit cloud spend](#track-and-limit-cloud-spend).

When `GATEWAY_CLOUD_DEFAULT` or `GATEWAY_CLOUD_MAX` is set and nobody has saved a policy yet, the
panel marks the values as *from .env*. Saving replaces them for good.

## Track and limit cloud spend

Admins, once providers are in use:

1. **Set prices.** On **Cloud → Providers**, choose **Refresh prices from OpenRouter**. Check the suggested
   matches, tick the rows to take, and choose **Apply ticked**. For a model OpenRouter does not list,
   open its provider, choose **Prices** on the model, type the prices from the provider's pricing
   page (US dollars per million tokens), and **Save prices**. A provider model without a price is counted
   *without a price*, and is refused under any budget.
2. **Watch the cost.** **Usage** → **Cost** shows the cost per day, key, person, model or provider,
   and how much was served locally.
3. **Set cloud budgets**, per calendar month (UTC), in US dollars. They count cloud spend only and reset on
   the 1st of each month at 00:00 (UTC):
   - key cloud budget: **API keys** → the key's **Limits** → **Monthly cloud budget (USD)** → **Save limits**. An
     admin's value on someone else's key is locked for its owner; **Unlock cloud budget** removes it;
   - personal cloud budget: **Usage** → **Cost** → **Cloud budgets**, with **Everyone** selected → **Set
     cloud budget**;
   - a provider's cloud budget: its page → **{provider}'s cloud budget** → **Save cloud budget**.
4. **Watch the alerts.** At 80% and 100% of a cloud budget, the **Audit log** gets one event
   (`budget.warning`, `budget.exhausted`), and the pages show a warning. There is no e-mail.

How cost is worked out, how a budget reserves money and what happens when it runs out:
[Cost and prices](cloud-providers.md#cost-and-prices) and [Cloud budgets](cloud-providers.md#budgets).

## Change a deployment

On the deployment's page, choose **Edit** (admins and operators). You can change:

- **GPU sharing**: *Exclusive* keeps each card to one replica; *Share VRAM* reserves only the
  estimate, so other models fit in the rest of the card, sharing its compute
  ([GPU sharing](concepts.md#gpu-sharing));
- **GPUs per replica**, **Context length**, **Concurrent requests** and the recipe's other
  parameters, the memory override and the extra engine arguments;
- **Replicas**: more are added without touching the running ones; fewer remove the
  highest-numbered ones;
- **Machine**: *Automatic* (Forgeyard chooses) or *Pinned to* one machine. Pinning it to another
  machine moves its replicas there; going back to *Automatic* moves nothing;
- (1.5.2) **Engine version**: the built-in engine or a copy of it made with **Try this version**
  ([Move a deployment to another engine version](#move-a-deployment-to-another-engine-version)).

The model and the names stay: deploy a new one to change them. Before you save, the page
shows the new estimate, where each replica would go and what saving does. A change that does not fit
is refused like a deploy ([A deployment does not fit](troubleshooting.md#a-deployment-does-not-fit)).
A stopped deployment is only saved: the new settings apply when it starts.

Saving restarts the replicas on the new settings:

- **several replicas** restart one at a time: the next one only once the one before it is ready on
  the new settings, so the model keeps answering. The page shows *updating: 1 of 2 on the new
  settings* until all are done;
- **one replica** stops and starts again: the model does not answer until the new one is ready. Before
  you save, the page says about how long (1.5.2; its last start, else the other deployments of its
  engine, else a typical start) and how to avoid it. To avoid it, raise **Replicas** to 2 in the same
  change when there is room for two: the new replica starts first, then the old one restarts, and you
  can lower it again afterwards;
- changing only the number of replicas, or going back to *Automatic*, restarts nothing.

A replica that restarts (after an edit, or **Stop** then **Start**) goes back to the machine it ran on
when that machine still takes it, rather than the best fit elsewhere: that machine already has the
model and the engine. When it no longer has room, or is offline, the replica goes where it fits. The
server keeps this in memory: a replica still waiting for room when the server restarts is placed by
the usual rules.

From a script: `PATCH /api/deployments/{id}` ([reference](reference.md#change-a-deployment-through-the-api)).

## See how long a model takes to start

Each time a replica of a deployment becomes ready, the deployment's events say how long that start
took and where the time went, such as *Replica 0 on gpu-01: ready in 74.2 s (model 0.3 s, image
0.1 s, engine 73.8 s)*:

- `model`: checking the model's files in the machine's model cache, or downloading them (and a
  process engine's archive);
- `waiting`: waiting for another replica to finish loading on a GPU they share;
- `image`: checking the engine's image, or pulling it;
- `engine`: from launching the engine to its first healthy answer.

The parts add up to the total. The same start is `last_start` in `GET /api/deployments/{id}` and in
the list ([reference](reference.md#change-a-deployment-through-the-api)), and
`forgeyard_replica_start_seconds` in `/metrics` ([Metrics](reference.md#metrics)). With an agent older
than 1.5.0 the server can only measure the engine's part, and the event says *measured by the
server*: [update the agent](#update-an-agent) to see the rest.

While a replica starts, a 1.5.0 agent checks its health every second instead of every *interval* of
its recipe (10 s for vLLM), so a model that is ready is used within a second, not up to 10 s later.
It does so only during the recipe's start period, where failed checks do not count, and only until
the first healthy answer; afterwards the checks run at the recipe's interval, as before, so a replica
is never called unhealthy sooner than before.

### Keep vLLM's compile cache between starts

At every start vLLM compiles the model (torch.compile, and Inductor and Triton compile its kernels)
into a directory inside its container, which would go with the container. Since 1.5.0 the `vllm` and
`vllm-pooling` recipes keep that directory on the machine (`engine_cache: {env: VLLM_CACHE_ROOT,
enabled: true}`), so only a replica's first start compiles; its next starts, a wake after
[sleeping](#let-a-deployment-sleep-when-nobody-uses-it) among them, load what it compiled. Measured on
an A100 with Qwen3-0.6B: the first start took 118 s either way, and a restart 114 s without the cache
and 57 s with it, the same answers both ways; the directory held 44 MiB. You see it in a deployment's
events: the `engine` part of *ready in …* after a restart.

Nothing needs to be done to use it. To start without it (to rule it out while chasing a problem, say),
add an engine in **Models → Engines** → **Add an engine**, start from the built-in `vllm`, name it (for
example `vllm-nocache`), change its `engine_cache` line to `enabled: false` and deploy with it. Turning
it on or off never restarts a running replica: it applies from the replica's next start.

Each replica gets a directory of its own on its machine, `<model cache>/engine-cache/<key>`, mounted
writable at `/forgeyard/engine-cache` with `VLLM_CACHE_ROOT` pointing at it; no other deployment or
replica uses it. vLLM keeps what it compiles under a hash of the model, the settings that change the
graph, its own code and the compiler, so a changed parameter compiles anew instead of loading a wrong
graph. The directory goes when the deployment is deleted (or its recipe stops keeping one), and a
replica that starts with a new image (a new recipe version) loses its older directory. It needs a
1.5.0 agent with a model cache and a container engine; process variants, and replicas on older agents,
start as before. An image that does not run as root cannot write to the directory.

## Let a deployment sleep when nobody uses it

A model that is used now and then (one you try in the evening, a big model for a weekly job) can give its GPU
memory back while nobody calls it ([Sleep when idle](concepts.md#sleep-when-idle)). It is off unless you turn it
on, per deployment.

1. Turn it on in the form: **Serving → Deploy a model**, or **Edit** on a deployment's page. Under *When not in use*
   tick **Sleep when idle** and keep or change **Idle minutes** (30 by default, 1 to 1,440); under **Advanced**,
   **Wake wait** is how long a request waits for it to wake (300 seconds by default, 10 to 1,800). Beside the
   setting the form says how long the last start took (on the deploy form: the last start of another deployment of
   the same model and engine), which is about how long the first request after a sleep waits. Saving only these
   restarts nothing. From a script: `PATCH /api/deployments/{id}` with
   `{"params": {"sleep_when_idle": true, "idle_minutes": 30}}` (admins and operators; leave `idle_minutes` out for
   30 minutes; add `"wake_wait": 120` for requests to wait at most 2 minutes for it to wake instead of 5); a deploy
   takes the same parameters.
2. The deployment's page has a *When not in use* card: the setting, what it is doing now (*sleeps in 18 min unless a
   request comes*, or what keeps it awake: a request in flight, a replica starting…), the last request, the last
   start time and how often it was woken in the last 24 hours.
3. After the idle time without a request its replicas stop. **Serving** shows it **Asleep** (a moon), with *holds
   nothing* and the machine it wakes on; its page says since when, and its events say *Asleep: no requests for 30
   min; frees …*. **Machines** names it under the machine it would run on (*qwen3-4b asleep here (14.4 GiB on GPU
   #4 when awake)*): that memory is free for others meanwhile. The model stays in `/v1/models`; the machine keeps
   the model files and the engine image.
4. The next request wakes it: it waits until the model is ready, up to the wake wait, and is answered then (a key
   that may use the route's cloud tier is served there meanwhile). Its events say *Woken by a request (key …)*. Or
   wake it yourself with **Wake now** on its page or in the **Playground**, where an asleep model stays in the
   picker with the moon (`POST /api/deployments/{id}/start`); requests that arrive while it starts wait for it.
   Until it is ready Serving shows **Waking** with the time since the wake, and the Playground, which simply sends
   your message, says *Waking the model (about 74 s)…* while it waits. If it cannot wake (no room, its machine
   offline, its engine failing) requests get 503 `cannot_wake` with the reason.
5. **Stop** on an asleep deployment stops it for good: it leaves `/v1/models` until someone starts it.

The setup advisor helps with both directions: *had no requests for 3 days: let it sleep when idle?* for a
deployment that holds GPU memory nobody uses, and *woke 11 times in a day: raise its idle time* for one that
sleeps between the requests it gets and takes over a minute to start ([Setup health](reference.md#setup-health-checks)).

Choose the idle time by how long the model takes to start: a llama.cpp model is ready in seconds, a large vLLM
model can take minutes, so give that one an idle time well above its start (the default 30 minutes is). While it
sleeps its memory is free for others: on a shared card something else may take it, and the model then starts on
another machine that has room, or waits.

To check sleeping and waking on your own machines, run `scripts/accept_scale.py`
([Check sleep, waking and automatic replicas](#check-sleep-waking-and-automatic-replicas)).

## When a machine stays offline

A machine is *offline* once nothing has been heard from it for 30 seconds (`AGENT_OFFLINE_SECONDS`). From then on:

1. **At once:** the gateway no longer sends requests to its replicas. A deployment with replicas on other
   machines keeps answering from those; one with no other ready replica answers 503 `no_ready_replica`, saying
   *the machine is offline* (or moves on to the next tier of its routing and fallback). Only right after the server itself starts, when
   every machine shows offline until its agent reconnects (seconds), a machine not heard from yet keeps its
   replicas for those 30 seconds: their engines still answer meanwhile.
2. **After 10 minutes** (`AGENT_OFFLINE_MOVE_SECONDS`, counted from the last heartbeat): each replica of a
   deployment that is not pinned to that machine is placed again on a machine that fits, by the deployment's own
   rules (spread over machines, enough memory, the estimate as it is now). Its page shows *Replica 0: moved:
   gpu-01 offline for 10 minutes; placing it on another machine (gpu-02 fits)*, then where it was placed. It is the
   same replica, never a second copy: the deployment keeps its number of replicas.
   - A deployment **pinned** to the machine keeps its replicas there: they wait for it (*waiting for gpu-01 to
     come online (the deployment is pinned to it)*).
   - When **no other machine fits**, the replica stays and waits too, and moves on a later check once one does.
3. **When the machine comes back**, its agent gets its work list without the replicas that moved, and stops their
   engines. Replicas that waited start serving again. Nothing moves back by itself: to put a replica back, edit
   the deployment's machine.

A machine back within the 10 minutes (a reboot, an agent update, a short network drop) keeps everything; the time
starts again from its next heartbeat. After the server itself restarts, every machine shows offline until its
agent reconnects, so the 10 minutes count from the server's start. Set `AGENT_OFFLINE_MOVE_SECONDS=0` to never
move replicas.

## Let the number of replicas follow the load

A deployment that is busy at some hours and quiet at others can run more replicas only while it needs them
([Automatic replicas](concepts.md#automatic-replicas)). It is off unless you turn it on, per deployment.

1. Open the deployment on **Serving**, choose **Edit** (or deploy a new one), and set **Replicas** to **Automatic,
   by load**. Set the fewest and the most (1 and 2 unless you change them; up to 16). Choose **Save**: nothing
   restarts. A number outside the new bounds is brought into them at once (a replica more, or fewer).
   - From a script: `PATCH /api/deployments/{id}` with
     `{"params": {"autoscale": true, "min_replicas": 1, "max_replicas": 4}}`
     ([reference](reference.md#automatic-replicas)).
2. Set *Concurrent requests* to what one replica should take at once (the recipe's default is a good start): the
   load is counted against it, at 80 % unless you change *Target load per replica* under **Advanced**.
3. Watch the deployment's page: under **Replicas** it says *Automatic, 1 to 4 · 2 now*, the load against the target,
   a replica being drained and why one more does not fit; its events list every decision.

Before you rely on it:

- **Room:** a replica is added only where it fits now. On a shared card, keep enough memory free, or pin the
  deployment to a machine that has it. Two replicas of one deployment go on different machines when they can.
- **Starting takes time:** the new replica helps only once it is ready (seconds for llama.cpp, a minute or more for
  vLLM). Meanwhile requests wait in the line, and a key with a cloud tier may spill to it, as before.
- **Removing waits for streams:** the replica removed takes no new requests and finishes the ones it runs, however
  long, for up to 30 minutes; then it is removed anyway.
- To go back to a fixed number, set **Replicas** to **Fixed number** (`{"params": {"autoscale": null}}` and a
  `replicas` number from a script); the deployment keeps the replicas it has until you change the number.

To see a replica added under load and drained on your own machines, run `scripts/accept_scale.py`
([Check sleep, waking and automatic replicas](#check-sleep-waking-and-automatic-replicas)).

## Restrict GPUs on a shared machine

1. Open **Machines**, open the machine, choose **Change GPU access**.
2. Tick only the cards Forgeyard may use, for example cards 2 and 3, and choose **Save**.

From then on:

- nothing Forgeyard runs is given another card, whatever a deployment asks;
- the other cards show *not for Forgeyard*;
- memory is counted from what each allowed card reports **free**, so what other programs use on the
  same card is respected.

A card in use cannot be taken off the list: stop what runs on it first. Every change is in the
audit log, with before and after.

To keep a model on one card next to other programs, deploy it with **GPU sharing** →
**Share VRAM**: it then reserves only its estimate, and vLLM is told to use just that much (see
[vLLM does not start on a shared card](troubleshooting.md#vllm-does-not-start-on-a-shared-card)).

## Limit what a machine runs

A machine can refuse images its owner has not chosen, whatever the server asks: a server or admin
account that someone else took over still cannot start an arbitrary image there. The list lives in
the agent's own settings on the machine, so only someone who can change the machine's files can
change it.

1. In `/etc/forgeyard/agent.toml` on the machine (or the environment, or flags):

   ```toml
   [workloads]
   allowed_images = ["docker.io/vllm/*", "ghcr.io/ggml-org/*"]
   ```

   Each entry is a full image name with its registry, where `*` stands for any part of one path
   segment and `**` for several, or a digest (`sha256:` and 64 hex characters). Names the server
   sends are read the way Docker reads them (`vllm/vllm-openai:v0.9.1` is
   `docker.io/vllm/vllm-openai:v0.9.1`), so write the patterns in full. `docker.io/vllm/*` covers
   every image of `docker.io/vllm` with any tag or digest; `docker.io/vllm/vllm-openai:*` only that
   one image.
2. Restart the agent. `forgeyard agent config` shows the list and where it came from; the agent
   refuses to start with a short name (`vllm/*`) or an empty list.

From then on:

- the machine page shows **Limits** with the list, and the machine is left out of every deployment
  and workload whose image it would refuse, with the reason where placement reasons are shown;
- the agent itself refuses such a replica, a download, and a relay, even when a server sends one
  anyway: the replica ends as failed, with the reason, and is not retried;
- an uploaded or copied image file loads only when the image in it has a digest on the list (names
  inside a file prove nothing). List the image's Id (`docker images --no-trunc`) or a repo digest the
  file carries. The file must be a plain or gzip-compressed `docker save` or `podman save`;
- process workloads (programs on the machine, not images) are refused. To allow them as well, add
  `allow_processes = true`.

Without a list everything runs, as before. To have a machine only report its hardware and run
nothing, start its agent with `--no-workloads` (`enabled = false` under `[workloads]`): its page
says **Reports hardware only**. The list does not touch images already on the machine or containers
already running.

## Run a deployment on chosen GPUs

1.7.0. GPU access says which cards Forgeyard may use on a machine; within them the scheduler chooses (binpack: the
fullest card that still fits). To put one deployment on a card you choose, for example an empty card you opened for
it, or to keep it off a card that runs hot:

1. On **Deploy a model** (or the deployment's **Change** page), choose the **Machine**.
2. Under **GPU on <machine>**, choose **Only these GPUs** and tick the cards. Only the machine's allowed cards are
   listed, with their free memory and what uses them.
3. The estimate shows where it would go. **Deploy** (or **Save**).

A replica takes as many of the chosen cards as it needs GPUs (**GPUs per replica**). The cards are kept by their
UUID, so a reboot that numbers them differently changes nothing. **Automatic** (the default) is the behaviour before
1.7.0.

- If the chosen cards cannot hold a replica (memory, or an exclusive replica already on them), it waits with the
  reason, ending *(its GPU choice: #4 only)*. It never moves to another card by itself.
- If a chosen card is taken off GPU access, or the machine no longer reports it, the deployment's page says which
  card and why its replicas cannot be placed. Give the card back, or change the choice.
- A deployment pinned to a card does not move when that card fails: set its GPU back to **Automatic** to run it on
  the other allowed cards.
- Choosing another machine, or none, sets the GPU choice back to Automatic.

## Add or remove a GPU on a machine

After you install a GPU in a machine (or take one out), and the host's driver lists it (`nvidia-smi` or `amd-smi`):

1. **Re-create the agent** with the **Update the agent** command on the machine's page
   ([how](#update-an-agent)). An agent container has only the GPU devices it was created with, so it does not see a
   GPU installed later until it is created again; the command passes the host's GPU devices as they are when you run
   it. An agent installed with install.sh or run from a checkout only needs a restart.
2. **Allow it, if the machine has a GPU access list** ([Restrict GPUs](#restrict-gpus-on-a-shared-machine)):
   **Change GPU access** and tick the new card. A machine with a list never uses a new card by itself; a machine
   without one uses it at once.

What Forgeyard tells you (admins, in **Setup health** and as a banner on **Machines** and the machine's page):

- *gpu-01: the host has 9 NVIDIA GPUs but the agent sees 8* (`machine-gpus-hidden`): from 1.5.4 the agent counts the
  host's GPUs on its PCI bus, which a container sees whole, and compares them with the GPUs it can use. It names the
  PCI address of each one it does not see. Re-create the agent as in step 1. A GPU that is not for Forgeyard (a
  desktop CPU's integrated graphics, say): snooze it. An agent that sees none of the host's GPUs (a CPU-only agent on
  a GPU host) or was given only some on purpose (`--gpus "device=0,2"`, `NVIDIA_VISIBLE_DEVICES=0,1`) is not
  warned: the machine's **GPU access** section says *this agent uses none of them* or *is limited to 2 of 8*.
- *New GPU on gpu-01: allow GPU #8?* (`machine-gpu-not-allowed`), or, without a GPU access list, *New GPU on gpu-01 is
  in use* (`machine-gpu-added`, a note).
- *gpu-01 no longer reports GPU #3* (`machine-gpu-removed`), with the deployments that were placed on it. Forgeyard
  does not move a replica because its GPU is gone: it keeps its place. Restart those deployments (stop and start, or
  edit them) and placement picks GPUs the machine has now, or another machine.

These stay for 7 days after the change. A card is told by its UUID (an AMD card by its PCI address), not by its
number: a swapped card is one removed and one added, and renumbered cards are no change. When the agent cannot read
its GPUs at all (the driver fails, or the container lost its device access) nothing is counted as removed. Every
change is in the audit log as `node.gpus_changed`, with each card's model and memory, and the machine's page lists the
recent ones under **GPU access**.

## Add people

Admins, on **Users**:

1. **Add user**: a **Username** and a **Role** (`user`, `operator` or `admin`; see
   [Roles](concepts.md#roles)). Choose **Create and get link**.
2. Send them the one-time link. It sets their password, works once, and expires in 72 hours. You never
   see their password.

Later, from the same list: **Password link** gives a new link (24 hours) to someone who forgot their
password; **Sign out** ends all their sessions; **Disable** stops them signing in and stops their API
keys; **Delete** removes them. The owner cannot be disabled, demoted or deleted, and only the owner gets a
password link for the owner ([if the owner loses the password](#if-the-owner-loses-the-password)).

To let people ask for an account themselves, start the server with `REGISTRATION=approval`. The
sign-in page then offers to request an account, and requests wait on **Users** until an admin chooses
**Approve** or **Reject**.

## Share models with a team

A team (1.6.1) lets a group of people share API keys, deployments and a cloud budget, and keeps a shared key working
when the person who made it leaves. See [Teams](concepts.md#teams).

1. **Make the team** (admins): **Teams** → **New team**, a **Name** (like a username, used in links and the API) and
   a **Display name**.
2. **Add its people**: on the team's page, **Add**. Admins pick the **Person** from the accounts (type part of a
   username or e-mail address, then click one; people already in the team are not offered) and choose **Manager**,
   **Operator** or **Member**; a team's managers type the **Username** and add people as members. Operators (1.7.1)
   deploy for the team; managers can do what operators can and also manage members and keys.
3. **Make a key for the team** (its managers, or an admin): **Make a team key** on the team's page, or **API keys** →
   **New key** with **Belongs to** set to the team. The key's requests count to the team, and it keeps working when
   its maker is disabled or deleted. Revoke it on **API keys**.
4. **Give it machines** (admins, 1.7.1): on the team's page, **Machines** → **Add machine**, or on a machine's page,
   **Teams**. The team's operators and managers see those machines and deploy on them, and the team's deployments
   place only there. A machine may be in several teams; one in no team is in the shared pool, which every operator
   sees and uses. People who are not operators see no machine. What already runs on a machine keeps running when its
   teams change.
5. **Give it deployments** (admins and the team's operators): choose the **Team** when deploying, or on a
   deployment's **Change** page. The team's operators and managers deploy, stop, start, change (the engine version
   and extra arguments too) and delete them.
6. **Set the team cloud budget** (admins): **Change team** → **Monthly cloud budget (USD)**. Requests with the team's keys are
   reserved against it like a key cloud budget.
7. **Watch its usage**: **Usage** → **Team** (the team's managers and admins). Admins with **Everyone** can split by
   **Team**.

Through the API: `POST /api/teams`, `PUT /api/teams/{name}/members/{username}` with `{"role": "member"}` (or
`"operator"`, `"manager"`), `PUT /api/machines/{id}/teams` with `{"teams": ["<name>"]}`, and `POST /api/keys` with
`"team": "<name>"` ([Teams through the API](reference.md#teams-through-the-api)).

To delete a team, revoke its working keys and move or delete its deployments first: until then **Delete team**
answers `team_has_keys` or `team_has_deployments`.

## See who holds the GPUs

GPU hours (1.6.1) show which deployments, teams and machines hold the cards, and whether they use them. See
[GPU hours](concepts.md#gpu-hours) for what is counted.

1. Open **Usage** → **GPU hours** (admins and operators; a team's managers see their team's).
2. Choose the period (**Today**, **7 days**, **30 days**) and how to split it: **Deployment**, **Team**, **Machine** or
   **GPU model**. Admins and operators pick **Every deployment** or one team.
3. Read the table: **GPU hours** with one decimal, the **Share** of the period's total, and **Busy**: the part of that
   time with a request in flight. A deployment with many GPU hours and a low busy share holds cards it rarely uses:
   turn on [sleep when idle](#let-a-deployment-sleep-when-nobody-uses-it) or share its card.
4. On a deployment's page, **GPU hours** and **Busy** show this month's.

For a dashboard, `/metrics` has `forgeyard_gpu_seconds_total{deployment, gpu_model}`
([Metrics](reference.md#metrics)). Time while the server was down is not counted.

## Send a batch

1.6.6: a batch runs many requests (an evaluation, embeddings for a document set, a nightly summary run) on the slots
your deployments have to spare, after live requests. A program sends it with an API key, through OpenAI's Batch API;
the console shows how it goes. See [Batches](reference.md#batches) for every rule.

1. Write one request per line to a JSONL file: `{"custom_id": "q-1", "method": "POST", "url": "/v1/chat/completions",
   "body": {"model": "<served name>", "messages": [...]}}`. Every line uses the same endpoint and model.
2. Upload it with `purpose=batch` and create the batch, for example with the OpenAI Python SDK:
   `client.files.create(file=open("requests.jsonl", "rb"), purpose="batch")`, then
   `client.batches.create(input_file_id=f.id, endpoint="/v1/chat/completions", completion_window="24h")`.
3. Open **Usage → Batches**. Each row shows its status, how many lines are done, and while it runs the
   rate (lines a minute over the last 5 minutes) and when it would end at that rate. Open a batch for its lines
   (answered, failed, not run yet), the problems found in its input file, and its results. While the admin's run window
   is closed, a batch that has lines to start says **Waiting for the run window** and when the window opens, on the
   window's clock and, when it differs, on yours.
4. When it is over, choose **Download** next to the output file (the answers) and the error file (lines with no
   answer). Only the person whose API key made the batch downloads them: they hold prompts and answers. Admins and a
   team's managers see the batch, not its content. A team key's results are read with that key through `/v1/files`.
5. **Cancel batch** stops it: lines in flight finish, no new line starts, the rest go to the error file.
6. **Its requests in the request log** lists the batch's lines in **Usage → Request log** (the filter **Batch**); **Usage** splits
   live and batch requests (group or split by **Source**).

Admins set, under **Batch settings** on the same page: how many days batch files are kept, the storage for them, the
longest completion window a batch may ask for, and the hours batch lines may start (**When batch lines start**: **Any
time**, or **Set hours** with a quick pick such as **Nights 20:00–08:00**, 24-hour hour and minute lists in 15-minute
steps, and a time zone picked from a list (this browser's zone and UTC first, the rest by region with their offset
from UTC); the line under it says the window in words). A
deployment's **Batch lines at most** (its advanced settings) caps its batch lines; 0 runs none there. The alert
**Batch expired** (off by default, under **Notifications**) tells admins when a batch ran out of time.

## Find a request

The request log (1.6.3) keeps one row for each request through the gateway and the Playground, 7 days by default:
which key sent it, where it was served and how it ended. See [The request log](concepts.md#the-request-log) for
what is kept and what never is.

1. Ask for the answer's `X-Request-Id` (every `/v1` answer has one, errors included), or the time and the key.
   With curl, `curl -i` shows it; the OpenAI Python SDK reads it into `_request_id` on every answer and on errors.
2. Open **Usage → Request log**. Paste the id into **Find a request id** and choose **Find**: its row opens
   with every field: the key, team and person, the model asked for, the deployment, machine and replica or the cloud
   model that answered, the tier and why it spilled, the status and Forgeyard's error code, tokens, timings and sizes.
   You find your own requests and those of the teams you manage; admins find anyone's.
3. Without an id, filter: **Period**, **API key**, **Person** (admins on **Everyone**, or a team), **Model**,
   **Deployment**, **Machine**, **Status** (**Errors** for 400 and above) and **Error code**, then **Apply**.
   Rows come newest first; **Older requests** loads more. **Details** shows a row's every field.
4. **Recent requests** on an API key, a deployment's page, a machine's page and a team's keys opens the page with
   that filter. The address holds the filter, so a link to it shows the same rows to someone who may see them.
5. **Download CSV** or **Download JSON lines** saves the rows of the current filter, newest first, at most 100,000.
   Both files have the same fields ([The request log](reference.md#the-request-log)). Each download is in the audit
   log as `request_log.downloaded`, with the filter and the number of rows.

Admins change the log with **Settings** by the page title (**Request log settings**): turn it off, keep rows for 1 to 365 days, and
keep the client's address (off by default: it is personal data). Each change is in the audit log. A line on the
page says when rows were not logged because the database could not keep up; those requests were answered and are
counted in Usage.

## Turn on two-factor sign-in

With two-factor sign-in (1.6.0), signing in asks for your password and a 6-digit code from an authenticator app on
your phone, so a password someone else learned is not enough. Any TOTP app works: Google Authenticator, Microsoft
Authenticator, 1Password, Bitwarden, Aegis and others.

1. Open **My account** (your name, top right) and choose **Add an authenticator app** under **Two-factor sign-in**.
2. Scan the QR code with the app. If you cannot scan it, type the **Setup key** in the app instead (time-based,
   6 digits, every 30 seconds).
3. Type the **Code from the app**, give it a **Name** if you like (for example *Work phone*), type your password, and
   choose **Turn on two-factor sign-in**. Nothing is saved until the code is right, so a mistyped key changes
   nothing.
4. Save the **10 recovery codes** it shows now, apart from your password (**Download as a text file** or copy them).
   They are shown only once. Each one signs you in once in place of a code, if the phone is lost or not at hand.

From then on, **Sign in** asks for the code after the password. Choose **No phone at hand? Use a recovery code** to
type a recovery code instead. A sign-in waits 5 minutes for the code and takes 5 wrong codes; then sign in again.
Wrong codes count like wrong passwords, so many of them make the next try wait. Each code works once: a code that
already signed you in is refused, so wait for the next one.

In **My account** you can also:

- **Add another authenticator** (up to 5), for example a second phone. It is confirmed with your password or a code
  from one you already use.
- **New recovery codes**: a new set of 10; the old ones stop working. Do this when few are left.
- **Remove** an authenticator. Removing the last one turns two-factor sign-in off and the recovery codes with it.

Both ask for your password or a current code from the app again. Downloading the secret key backup asks for a code
too.

Admins see who uses two-factor sign-in on **Users**, and **Setup health** names the admins who do not.

### Require two-factor for everyone

By default two-factor sign-in is each person's choice. An admin can require it (1.6.0): on **Users → Sign-in**, under
**Two-factor sign-in**, choose who must use it and the **Grace period**, then **Save**.

- **Not required** (the default): nothing changes for anyone.
- **Required of admins**: every admin, the owner included.
- **Required of everyone**: every account.

The grace period (7 days unless you change it, 0 to 90) counts from when you switched the setting on, or from when
the account was made, if that is later. Moving from admins to everyone gives the others a full grace period and
keeps the admins' deadline.

- **During the grace period**, people without an authenticator sign in as before and see a banner with the days
  left and a link to **My account**.
- **After it**, they still sign in with their password, but they see only **Add two-factor sign-in to continue**:
  they can add an authenticator app (the steps above) or sign out, and nothing else. The console's API answers
  `403` with the code `mfa_enrolment_required` to everything else, the Playground included. Once the authenticator
  is added, everything works again at once.
- **API keys are not affected**: programs calling `/v1` keep working whatever the setting says. To stop someone's
  keys, disable the account on **Users**.
- **Nobody is locked out by it**, the owner included: the password always signs in, and the setup is always
  reachable.

On **Users** each person who still has to add it shows **Two-factor due** with the date, and **Setup health**
counts the people in the grace period and past it. The admins without two-factor sign-in become a warning there
once it is required of admins. Each change of the setting is in the **Audit log** (`mfa_policy.changed`).

### If you lose your authenticator and recovery codes

Ask an admin: on **Users**, **Reset two-factor** removes your authenticators and recovery codes and ends your
sessions; you then sign in with your password alone and can add an authenticator again (if two-factor sign-in is
required of you, at once). Nobody resets their own two-factor sign-in there, and only the owner can change the
owner's, so the owner should keep the recovery codes somewhere safe.

**The owner, or an admin with no other admin to ask**, resets it on the server host, where the server's data is:

```bash
uv run --no-sync python -m forgeyard users reset-mfa <username>              # a server run from the source
docker exec <server container> python -m forgeyard users reset-mfa <username>   # the Docker image
```

It removes that account's authenticators and recovery codes and ends its sessions, and the **Audit log** records
`user.mfa_reset` with the actor `cli`. It runs with the server running, uses the same `DATA_DIR` (or
`DATABASE_URL`) as the server and needs no secret key. Anyone with a shell on the server host can do this, which is
why that host, like its data directory, must be kept to the people who run Forgeyard.

### If the owner loses the password

Another admin cannot give the owner a password link: only the owner can (1.6.5). An owner who lost the password
gets a link on the server host:

```bash
uv run --no-sync python -m forgeyard users password-link <username>              # a server run from the source
docker exec <server container> python -m forgeyard users password-link <username>   # the Docker image
```

It prints a one-time link, good for 24 hours, like the one **Users** gives. Setting a password with it ends that
account's sessions, and the **Audit log** records `user.password_link_issued` with the actor `cli`. It works for any
account, and like `reset-mfa` it trusts a shell on the server host.

If the server's secret key is lost for good, [`secrets reset`](#back-up-and-restore) removes every authenticator,
because it can no longer read them.

## Sign in with single sign-on (OIDC)

People can sign in through your organisation's identity provider (1.6.0) over OpenID Connect: Keycloak, Authentik,
Microsoft Entra ID, Google, or any provider that publishes a discovery document. A server has one provider. Signing
in with a password stays, for everyone who has one.

The sign-in uses the authorization code flow with PKCE, `state` and `nonce`. Forgeyard accepts only ID tokens signed
with RS256 or ES256 by a key the provider publishes, for its own client id, from the issuer you set, not expired.

### Register Forgeyard at the provider

Every provider asks for the **redirect URI**. Copy it from **Users → Sign-in → Single sign-on (OIDC)**: it is `PUBLIC_URL`
followed by `/sso/callback`, for example `https://forgeyard.example.com:7860/sso/callback`. Set `PUBLIC_URL`
([Network and addresses](reference.md#network-and-addresses)) so it does not change with the address someone typed.

- **Keycloak**: in the realm, **Clients → Create client**, type *OpenID Connect*, **Client authentication** on,
  **Standard flow** only, **Valid redirect URIs** = the redirect URI. The client secret is on its **Credentials**
  tab. The issuer is `https://<host>/realms/<realm>`. For roles from groups, add a *Group Membership* mapper to the
  client's dedicated scope, with the token claim name `groups` and **Full group path** off.
- **Authentik**: **Applications → Providers → Create**, *OAuth2/OpenID Provider*, client type *Confidential*, the
  redirect URI as a strict match, then an application that uses it. The issuer is
  `https://<host>/application/o/<application slug>/` (with the trailing slash, as Authentik publishes it).
- **Microsoft Entra ID**: **App registrations → New registration**, *Accounts in this organizational directory only*,
  platform *Web* with the redirect URI; then a client secret under **Certificates & secrets**. The issuer is
  `https://login.microsoftonline.com/<tenant id>/v2.0`. For roles, define app roles and assign them (they arrive in
  the `roles` claim). A `groups` claim works too, but Entra leaves it out of the token for people in more than 200
  groups. Entra does not check the e-mail addresses people put in their profile: keep new accounts waiting for
  approval, or use allowed domains only with a single-tenant app.
- **Google**: Google Cloud console, **APIs & Services → Credentials → Create credentials → OAuth client ID**,
  type *Web application*, with the redirect URI under **Authorized redirect URIs**. The issuer is
  `https://accounts.google.com`. Google refuses redirect URIs on a raw IP address (`https://192.168.1.20:7860/…`) and
  on plain `http://` except `localhost`, so the server must be reached by a DNS name over HTTPS (your own certificate,
  or a proxy in front). Anyone with a Google account can sign in at Google, so set **Allowed e-mail domains**. Google
  sends no groups: set roles on **Users**.

### Set it up in Forgeyard

On **Users → Sign-in**, under **Single sign-on (OIDC)** (admins):

1. **Name**: the sign-in page shows *Sign in with <name>*.
2. **Issuer URL**, then **Check**: Forgeyard reads the provider's discovery document and says what it found.
3. **Client ID** and **Client secret**. The secret is encrypted with the server's secret key and never shown again;
   leave the field empty to keep it. Tick **No client secret** for a public client (PKCE only).
4. **Scopes**: `openid email profile` by default. Add the scope that puts groups or roles in the ID token if your
   provider needs one.
5. **When someone new signs in**: *wait for an admin's approval* (the default) or *an active account at once*, which
   needs at least one **allowed e-mail domain**.
6. Optionally **Roles from the identity provider** (below), then **Turn on single sign-on** and **Save**. Saving with
   it on reads the discovery document again and refuses a provider that cannot be used.

The sign-in page then shows **Sign in with <name>** under the password form. A provider inside your network with a
certificate from your own CA needs `SSO_CA_FILE` ([Accounts and sign-in](reference.md#accounts-and-sign-in)): it is
trusted on top of the system's CAs, so a provider whose certificate comes from a company CA works. Calls to the identity provider
(its discovery document, keys and token endpoint) go out directly from the server, never through `EGRESS_PROXY`: the
server must reach the provider itself.
**Remove** deletes the provider and every link to it; accounts stay, and those without a password then need a
set-password link from **Users**.

### Who gets in, and with which role

- **Accounts are found by the provider's issuer and subject, never by e-mail.** Someone whose e-mail address at the
  provider is an existing person's does not reach that person's account: they get a new one.
- **Someone the server does not know yet** gets a new account named after their `preferred_username` (or the
  e-mail's first part). With *approval*, it waits on **Users** for **Approve** or **Reject**, and the sign-in page says
  so; with *an active account at once*, they are signed in. When **Allowed e-mail domains** is set, nobody outside
  those domains gets an account in either case, and an address the provider marks unverified is refused.
- **An existing account is linked by its owner**: in **My account**, under **Single sign-on**, type your password (or a
  code from your authenticator app) and choose **Link <name>**; the provider asks for your password again. **Unlink**
  works while you still have a password to sign in with.
- **A disabled account cannot sign in**, through the provider either.
- **Roles from the identity provider**: name the **Role claim** (for example `groups` or `roles`) and the values for
  each role. At every sign-in the person gets the highest role one of their values gives, or *user* when none
  matches; a token without the claim leaves the role as it is. The owner's role never changes. Without a mapping,
  roles are set on **Users** only.

### Two-factor sign-in and passwords

- A session that signed in through the provider is not asked for Forgeyard's two-factor sign-in, even when it is
  required ([Require two-factor for everyone](#require-two-factor-for-everyone)): turn on two-factor sign-in at the
  provider. The same person signing in with their password is still asked.
- An account made through the provider has **no password**. Where Forgeyard asks for the password again (downloading
  the secret key backup, adding an authenticator app), such an account chooses **Sign in again with <name>**: the
  provider asks for the password again (`max_age=0`, plus `prompt=login` except at Google), and for the next 5
  minutes that counts as the password. A code from an authenticator app works too.
- **API keys** are not tied to the provider: when someone leaves and is removed at the provider, their keys keep
  working until an admin disables their account on **Users** (which stops the keys at once).

Each sign-in through the provider is in the **Audit log** as `auth.sso_login`, and each refused one as
`auth.sso_login_failed` with the reason (for example `state_invalid`, `token_invalid:nonce`, `pending_approval`,
`account_disabled`, `domain_not_allowed`). New accounts are `user.registered` (via `sso`), links
`user.identity_linked` and `user.identity_unlinked`, and the admins' changes `idp.created`, `idp.changed` (never with
the secret) and `idp.deleted`.

## Use the console in Traditional Chinese

The console speaks English and Traditional Chinese (1.5.1). The first time a browser opens it, it follows the
browser's language: any Chinese setting gives Traditional Chinese, anything else English. To change it, open the
account menu (your name, top right) and choose **English** or **繁體中文** under **Language**; on a phone the
same switch is at the end of the menu. Before you sign in, the sign-in screens have the same switch at the top right.
The page changes at once, without reloading.

- The choice is kept **in this browser**, not in your account: another browser or computer starts from its own
  language again. Nothing is stored on the server, and nothing changes for API clients or scripts.
- It is **the guide's choice too**: the language links at the top of a guide page and the switch in the console
  set the same thing, and the console's help links open the guide in it.
- Numbers, sizes, times and dates follow the language (*41 秒前*, *2026年11月23日*).
- The server keeps writing its messages in English. The console translates the common ones by their code (for
  example `model_waking`, `cannot_wake`, `budget_exhausted`) and names each **Setup health** finding's kind in
  Chinese, with the server's own words (which name the machines and models) under it. The two-factor findings
  (1.6.0) are written in Chinese in full, from the names, counts and dates the server sends with them. A message
  without a translation is shown as the server sent it.
- Every page is translated: the frame (menus, sign-in, Get started and Setup health), **Machines**, **Serving**,
  **Models**, **Cloud**, **Playground**, **API keys**, **Usage**, **Users**, the **Audit log**, your account and
  **Trust this server**. Names you choose (machines, models, keys), what engines and agents print, and the API
  itself stay as they are.

## Use your own certificate or a reverse proxy

**Your own certificate** (a company CA, or a public certificate for a real domain). In the server's
`.env`:

```bash
TLS_CERT_FILE=/etc/forgeyard/tls/fullchain.pem
TLS_KEY_FILE=/etc/forgeyard/tls/privkey.pem
TLS_CA_FILE=/etc/forgeyard/tls/company-ca.pem
```

`TLS_CA_FILE` is the CA that issued it; agents then pin that CA, and **Trust this server** offers it.
Leave it out for a publicly trusted certificate: join commands then carry no fingerprint and agents
use the system's trust store. The server checks the files every 12 hours and switches to a renewed certificate without a restart;
restart it to switch at once.

**Behind a reverse proxy** that already handles HTTPS (nginx, Caddy):

```bash
TLS=off
HOST=127.0.0.1
PUBLIC_URL=https://forge.example.com
TRUSTED_PROXIES=127.0.0.1
```

The proxy must pass WebSockets (agents use one), must not buffer streamed answers, and must allow
long reads (600 s) and large uploads (32 MB, for audio). nginx:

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

Caddy (it gets and renews the certificate by itself):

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

Agents that joined with Forgeyard's own CA switch once to the new certificate, keeping their
credential:

```bash
sudo forgeyard agent trust --server https://forge.example.com
```

(add `--ca-file company-ca.pem` for a company CA), then `sudo systemctl restart forgeyard-agent`.

**A proxy with its own certificate in front, Forgeyard's CA behind it** (Cloudflare, ngrok, a load balancer): the
proxy ends TLS with its own certificate, and the server keeps the certificate its CA signed. From 1.7.0 the server
connects to the address a join command names (`PUBLIC_URL`, or the address the page was opened at) and checks who
signed the certificate it gets back, at most every 10 minutes. When its CA did not, the commands carry no CA
fingerprint, the join dialog says which issuer served the address, and Setup health shows `proxy-certificate`:
agents check the server with their system's trust store, which knows the proxy's public certificate. When the
server gets no answer from that address, the commands keep the fingerprint.

An agent that joined with the fingerprint before that keeps refusing the server through the proxy: its log names
the certificate's issuer. Join it again without the fingerprint and with a new state directory (Docker: remove the
container and its `forgeyard-agent` volume, then run the machine page's command). Agents that reach the server on an
address that bypasses the proxy, such as a VPN address, keep the pin.

## Run the server in Docker

Each release also publishes the server, as `docker.io/tonyhuang1101/forgeyard` for linux/amd64 and linux/arm64.
It needs only Docker: no checkout, uv or Node. The server runs as an unprivileged account (uid
10001) and keeps everything it stores in a volume at `/data`:

```bash
sudo docker run -d --name forgeyard --restart always --hostname forgeyard \
  -p 7860:7860 \
  -v forgeyard-data:/data \
  -e PUBLIC_URL=https://192.168.1.20:7860 \
  docker.io/tonyhuang1101/forgeyard:1.7.2
sudo docker logs forgeyard
```

The log is the one in the [quick start](quick-start.md#1-install-the-server), with the one-time
setup token; continue with [Create the owner and trust the CA](quick-start.md#2-create-the-owner-and-trust-the-ca).
To read the token again later: `sudo docker logs forgeyard 2>&1 | grep -A 2 "setup token"`.

- **`PUBLIC_URL`**: the address people and agents use, with the port you publish. Inside the
  container the server sees only the container's own addresses, so this is how the host's address
  gets into the server certificate and into the commands on **Machines**. More names or addresses:
  `-e TLS_EXTRA_NAMES=forge.example.com,192.168.1.21`.
- **`-p 7860:7860`**: the image listens on port 7860 on all the container's addresses
  (`HOST=0.0.0.0`). Publish another port if you like, e.g. `-p 443:7860` with
  `PUBLIC_URL=https://192.168.1.20`.
- **`--hostname forgeyard`**: a fixed host name. Without it every new container has another one,
  and the server certificate is made again on start. That is harmless (browsers and agents trust
  the CA, not the certificate), only noisier.
- **The volume** holds the database, `secret.key`, `secrets.json` and `tls/`: keep it when you
  upgrade. A folder on the host works too, owned by uid 10001:
  `sudo install -d -o 10001 -g 10001 -m 700 /srv/forgeyard-data`, then `-v /srv/forgeyard-data:/data`.
- **Every other setting** is an `-e` ([Server settings](reference.md#server-settings)), or
  `--env-file` with a `.env` file. `ADMIN_USERNAME` and `ADMIN_PASSWORD` create the owner on the
  first start instead of the setup token. For PostgreSQL set `DATABASE_URL`: the image has the
  driver.
- **Health**: the image has a health check, so `docker ps` shows `healthy` once `/api/health`
  answers. It asks over the container's own loopback without checking the certificate: the request
  never leaves the container and carries nothing secret.

**Back up** the volume. Stop the server for a consistent copy of the database:

```bash
sudo docker stop forgeyard
sudo docker run --rm --user 0 -v forgeyard-data:/data:ro -v "$PWD":/backup \
  docker.io/tonyhuang1101/forgeyard:1.7.2 tar czf /backup/forgeyard-data.tar.gz -C /data .
sudo docker start forgeyard
```

Restore into a new, empty volume with the same image (tar runs as root, so the files keep their
owner, the server's account):

```bash
sudo docker run --rm --user 0 -v forgeyard-data:/data -v "$PWD":/backup \
  docker.io/tonyhuang1101/forgeyard:1.7.2 tar xzf /backup/forgeyard-data.tar.gz -C /data
```

A restored copy that runs next to the original takes `-e FORGEYARD_NOTIFY=off`, or it sends the
original's alerts and heartbeat pings ([why](notifications.md#copies-of-a-server)).

As with any backup, keep `secret.key` apart from the database ([why](#back-up-and-restore)).

**Upgrade** by tag. Back up first, then pull the new version and start the same command with it; the
volume keeps everything, and database changes run on start:

```bash
sudo docker pull docker.io/tonyhuang1101/forgeyard:1.7.2
sudo docker rm -f forgeyard
sudo docker run -d --name forgeyard --restart always --hostname forgeyard \
  -p 7860:7860 \
  -v forgeyard-data:/data \
  -e PUBLIC_URL=https://192.168.1.20:7860 \
  docker.io/tonyhuang1101/forgeyard:1.7.2
```

`1.6.5` is exactly that release, `1.6` follows its newest patch release and `latest` the newest
release. Prefer an exact version: the agents' commands use the server's version, so upgrade them
right after it ([how](#upgrade-the-server-and-the-agents)).

**Pin a digest** when a tag must never change under you. Look it up:

```bash
sudo docker buildx imagetools inspect docker.io/tonyhuang1101/forgeyard:1.7.2
```

It prints, among other lines, `Digest: sha256:…`: run `docker.io/tonyhuang1101/forgeyard@sha256:…` instead of the tag. For
the agents, set `AGENT_IMAGE=docker.io/tonyhuang1101/forgeyard-agent@sha256:…` on the server: **Machines** then puts that
digest in every agent's command. Each image also carries its build provenance and an SBOM
(`docker buildx imagetools inspect --format '{{ json .SBOM }}' …`). From 1.7.1 on, each image is signed: check it
with `cosign verify` before you run it ([SECURITY.md](https://github.com/xianhong1208/forgeyard/blob/main/SECURITY.md#verifying-the-images) gives the command).

**Build it yourself**, from a checkout: `sudo docker build -f Dockerfile.server -t forgeyard:1.7.2 .`

## Run the server as a service

So that the server starts with the computer and restarts if it stops. As root, with the checkout in
`/opt/forgeyard-server` and its settings in `/opt/forgeyard-server/.env`:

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

The server reads `.env` from its working directory, keeps its data in `data/` there, and logs to
the journal: `journalctl -u forgeyard -f`.

## Run one server per database

A Forgeyard server runs alone on its database. Two servers on one database would both place
replicas, and could give one card to two of them. So from 1.8.0 a server on PostgreSQL holds a lock
on its database from its start until it stops, and a second server pointed at the same
`DATABASE_URL` refuses to start (`forgeyard serve` exits 2):

```text
Another Forgeyard server is running on this database. A community server runs alone on its database: stop the other server, or give this one its own database (DATABASE_URL). …
```

- **An old container or service still runs.** Stop it, then start the new one. A server that was
  killed (a crash, `docker kill`, a power cut) leaves no lock behind: PostgreSQL drops it with the
  server's connection.
- **The lock's connection ends while the server runs** (PostgreSQL restarts, `idle_session_timeout`,
  a terminated backend): the server notices within 5 seconds and takes the lock again. If another
  server took the database in the meantime, this one logs why and stops (`forgeyard serve` exits 2),
  so only one of them keeps running.
- **Several servers on one database** (high availability) need the enterprise edition with a
  `high_availability` licence on every server. A server without the licence and one with it
  refuse each other.
- **SQLite** (no `DATABASE_URL`): nothing changes; the database is one file in `DATA_DIR`, used by
  one server.
- **A connection pooler** in front of PostgreSQL: the lock lives on one database connection for the
  server's whole run. Point `DATABASE_URL` straight at PostgreSQL, or at a pooler in session mode
  (PgBouncer `pool_mode = session`). A pooler in transaction mode cannot keep the lock with the
  server.

### Several servers behind a load balancer (enterprise edition)

With a `high_availability` licence on every server (enterprise edition, 1.8.0), several servers
share one PostgreSQL database behind a load balancer; when one stops, the others keep serving.
Every server needs:

- **The same `DATABASE_URL`** (PostgreSQL) and the same settings in `.env`.
- **One shared `DATA_DIR`**, on a volume every server mounts (NFS, or a ReadWriteMany volume in
  Kubernetes). Batch input and output files, backup archives and the audit-integrity checkpoint
  tail file live there: a batch file uploaded through one server is read by another, and a
  backup made by the leader is listed by every server. The secret key (`secret.key`) and the
  server's CA are in it too, so every server encrypts, signs and verifies with the same keys:
  agent session tokens and single sign-on work whichever server a request reaches.
- **The load balancer in front** terminates HTTPS as a [reverse proxy](#use-your-own-certificate-or-a-reverse-proxy)
  does: `TLS=off` on the servers, `PUBLIC_URL` the load balancer's address, `TRUSTED_PROXIES` the
  load balancer's address (the server reads the agent's address from `X-Forwarded-For`).
- **Source-IP affinity for `/agent/v1/*`.** An agent keeps one WebSocket to one server and opens
  its tunnels, image uploads and file sends next to it; those need the server that holds its
  stream. Send every `/agent/v1/` request of one address to one server. The console and `/v1`
  need no affinity.
- **`FORGEYARD_INTERNAL_URL`** (1.8.1) on each server: the address the other servers reach this
  server at, scheme, host and port only, such as `http://192.0.2.11:7860` (servers with `TLS=off`
  behind the load balancer) or `https://192.0.2.11:7860`. A `/v1` request for a replica reached
  through an agent's tunnel ([below](#replicas-reached-through-the-agents-tunnel)) goes to the
  server that holds that agent's stream at this address. Set it explicitly: the server does not
  guess it. Use an IP address, or a host name listed in `ALLOWED_HOSTS`; with TLS on, a name or
  address the server's certificate carries.

HAProxy:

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

nginx (the `server` block of the [reverse proxy](#use-your-own-certificate-or-a-reverse-proxy),
with two upstreams):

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

A tunnel, upload or send request that reaches a server without the agent's stream is answered
409 `agent_elsewhere`, and the server logs a line that names the load balancer's affinity. An
agent from 1.8.0 then reconnects its stream (at most every 30 seconds), so its requests reach one
server again; an older agent logs the failed request and keeps its stream. This also happens for a
moment after a server comes back and the load balancer moves some addresses to it.

What the servers share, and how exactly:

- **Budgets are exact.** Each budget's monthly spend and every server's reservations for requests in
  flight are rows in the database. A cloud request reserves its estimated cost on all its budgets at
  once, under a row lock, so two servers never both take the last of a budget. A server that stops
  or dies frees its reservations after 15 seconds.
- **Rate limits (rpm, tpm) are approximate.** Each server counts its own requests and tells the
  others every second. A key can go over its limit by what the other servers admit before their
  count arrives: about two seconds' worth of requests. With requests spread evenly at the limit
  that is about limit × 2 / 60 per other server (a test with two servers, a limit of 30 and 8
  requests a second admitted 34 in each of three runs); a burst that reaches every server in the
  same second can take up to the limit on each server in that second. One server alone counts
  exactly, as before.
- **Load, drains and idle times** count every server: least load sees the requests other servers
  have in flight on a replica, the autoscaler and *Sleep when idle* (both on the leader only) count
  every server's requests, and a replica the autoscaler removes stops taking requests on every
  server before it goes. A deployment's *Concurrent requests* is a limit per server.
- **Settings kept in memory** (the request log's settings, engine copies' image ids, a restored
  copy's hold) changed on one server reach the others within about a second.
- **Pages show the same on every server.** A deployment's automatic replicas (load, wanted, drain,
  last decision) come from the leader, about a second old. A machine whose agent is connected to
  another server counts as connected: its page says *agent connected to another server*, and a
  stop, a download or a new replica reaches the agent through that server, so no "offline" reason
  is written. An agent that drops its connection still counts as connected on the other servers
  until its machine goes offline (no heartbeat for the offline threshold).
- **Console actions that talk to an agent**: from 1.8.1 the live log tail, cache removal, and
  engine image list and removal work on every server: a server without the agent's stream sends
  the request to the server that holds it (it needs `FORGEYARD_INTERNAL_URL`, as below). Image
  upload and image copy still work only on the server that holds the agent's stream; on another
  server they answer 409 `agent_on_other_server`.
- **Replicas reached through the agent's tunnel** ([Through the agent's tunnel](#through-the-agents-tunnel))
  answer only on the server that holds that agent's stream. From 1.8.1 a `/v1` request for one of
  them that reaches another server is forwarded there, as described in the next section.

#### Replicas reached through the agent's tunnel

A machine whose replicas are reached through its agent's tunnel (behind NAT, or **How the gateway
reaches replicas** set to **Through the agent's tunnel**) keeps its agent stream on one server. From
1.8.1, a `/v1` request for such a replica that reaches another server is forwarded to the server
that holds the stream:

1. Each server writes which agent streams it holds to the database within a second of a stream
   opening or closing. A server that has not been seen for 15 seconds is never chosen.
2. The server that got the request sends it to the holder's `FORGEYARD_INTERNAL_URL`, on the same
   port as everything else, at `/internal/forward/…`. Request and answer bodies stream in both
   directions: a streamed chat answer arrives piece by piece, as from a replica on the same server.
3. Each hop is signed with a key derived from `secret.key` (HMAC-SHA256 over the method, the path,
   the machine, the replica, the time and a random nonce). The receiver refuses a hop whose
   signature is wrong, whose time differs from its clock by more than 60 seconds, or whose nonce it
   has already seen. Every server already shares `secret.key` through the shared `DATA_DIR`. Keep
   the servers' clocks in sync (NTP).
4. The receiver sends a forwarded request through its own tunnel or not at all; it never forwards
   it again. A client's own `X-Forgeyard-Forwarded*` headers are removed before any route sees them.

What the client sees when forwarding cannot help:

| Answer | Why | What to do |
|---|---|---|
| 502 `tunnel_on_other_server` | The server that holds the stream has no `FORGEYARD_INTERNAL_URL`, cannot be reached at it, or refused the signed request | Set `FORGEYARD_INTERNAL_URL` on every server; check that the servers reach each other at it, run the same version and share one `secret.key` |
| 503 `replica_moved` | The agent moved to another server between the lookup and the request | Retry: the next request finds the new server |
| 502 `upstream_unreachable` | No server holds the agent's stream | The machine's agent is not connected: see the machine's page |

Setup health warns (*N server(s) have no internal URL*) while a server that shares the database has
no `FORGEYARD_INTERNAL_URL` and a machine is reached through its agent's tunnel. A firewall between
the servers must let them reach each other's port. Forwarding is part of the `high_availability`
licence feature; a community server, alone on its database, never forwards anything.

## Upgrade the server and the agents

1. **Back up** the server first ([how](#back-up-and-restore)): **Back up now** on **Backups**, or
   `python -m forgeyard backup`. From 1.6.5 on, a server on SQLite also copies its database by itself before a start
   changes it ([Go back to the previous version](#go-back-to-the-previous-version)); on PostgreSQL take a `pg_dump`
   now. `UPGRADE_REQUIRE_BACKUP_HOURS` makes a start that migrates refuse without a recent archive.
2. **The server**, in its folder:

   ```bash
   git pull
   cd web && npm ci && npm run build && cd ..
   uv sync --extra server
   ```

   Before you restart, run the new version's check against the data (1.7.0; it changes nothing):

   ```bash
   uv run --no-sync python -m forgeyard check-upgrade
   ```

   It lists the migrations the start will run and what each one does (`additive`, `rewrites` or `removes`), the
   agents to update, the extension package, removed settings and the newest backup. It exits 0 when nothing needs
   a step, 1 when something does, 2 when it cannot run (for example the database is newer than this version). The
   server logs the same list when it starts, and **Backups** shows it.

   Then restart it (`sudo systemctl restart forgeyard`). Database changes run by themselves on
   start. Read the CHANGELOG for anything that needs a step. In Docker: pull the new tag and start
   the same `docker run` with it ([how](#run-the-server-in-docker)).

   **To 1.4:** seven settings deprecated in 1.3.1 are no longer read
   ([the list](reference.md#removed-settings)). Before you restart, rename `SECRET_KEY_FILE` to
   `FORGEYARD_SECRET_KEY_FILE` if you set it (otherwise the server refuses to start), and remove
   the others; Setup health lists any that are left.

   **To 1.5.3:** apps are removed. Before the new version first starts, run `python -m forgeyard check-apps` with
   it to see what the upgrade will remove ([Apps (removed)](reference.md#apps-removed)).
3. **The agents**, one by one. Running agents keep their models running while they restart.
   - **Installed** with the one-line install: run it again, without `--join`. It installs the
     server's new version and keeps the settings and the credential:

     ```bash
     curl -fsSk https://192.168.1.20:7860/api/tls/ca.pem -o forgeyard-ca.pem && \
       sed '/-----/d' forgeyard-ca.pem | base64 -d > forgeyard-ca.der && \
       echo "3f9a…  forgeyard-ca.der" | sha256sum -c && \
       curl -fsS --cacert forgeyard-ca.pem https://192.168.1.20:7860/install.sh | \
       sudo sh -s -- --ca-fingerprint sha256:3f9a…
     ```

   - **Docker**: `docker pull` the image of the server's new version (the **Machines** page names
     it), then `docker rm -f forgeyard-agent` and the same `docker run` with the new tag. The
     volume keeps the machine. Each machine's page shows that command, complete
     ([how](#update-an-agent)).
   - **Manual**: `git pull`, `uv sync`, restart the agent.

The **Machines** page shows each agent's version. Upgrade agents soon after the server: a much
older agent may lack what a newer server asks for.

From 1.4.5 on, a server and an agent of different versions keep working together while you upgrade, in either
order: each side ignores a message it does not know (with a warning in its log), and a server leaves out a card
of a kind it does not know yet instead of refusing the agent. The machine's page then lists it under
**Detection notes** as *unknown vendor*; update the server to use that card.

## Go back to the previous version

From 1.6.5 on, a start that changes the database copies it first (SQLite): to
`data/backups/forgeyard-before-<version>-<time>.db`, with SQLite's online backup (the folder 700, the file 600). The
server keeps the last 3 copies and names the file in its log:

```
Backed up the database to data/backups/forgeyard-before-1.6.5-20261201T080000Z.db before migrating it (revision 0026_notifications to …)
```

A start that changes nothing makes no copy, and neither does a new, empty database. If the copy cannot be made (a
full disk, for example), the server stops before it changes anything: make room and start it again.

To go back to the version you ran before the upgrade:

1. Stop the server.
2. Remove the newer database's write-ahead files, then put the copy in its place:

   ```bash
   rm -f data/forgeyard.db-wal data/forgeyard.db-shm
   cp data/backups/forgeyard-before-1.6.5-20261201T080000Z.db data/forgeyard.db
   ```

3. Install the previous version (`git checkout v1.6.4`, then the build steps under
   [Upgrade the server and the agents](#upgrade-the-server-and-the-agents)) and start it.

What changed after the upgrade (new users, keys, usage) is not in the copy. `secret.key` and `tls/` do not change in an
upgrade: keep them as they are. An older version started on the upgraded database without the copy stops with
`Can't locate revision …`: put the copy back first.

**In Docker** the copies are in the `/data` volume. Stop the container, put the copy back with the new image, then
start the previous tag with the same volume:

```bash
docker stop forgeyard
docker run --rm -v forgeyard-data:/data --entrypoint sh tonyhuang1101/forgeyard:1.7.2 -c \
  'rm -f /data/forgeyard.db-wal /data/forgeyard.db-shm && cp /data/backups/forgeyard-before-1.6.5-20261201T080000Z.db /data/forgeyard.db'
```

**PostgreSQL** is not copied by Forgeyard; the log only says that a migration runs. Take a dump before each upgrade
(the first line), and to go back restore it with the server stopped (the second):

```bash
pg_dump -Fc -d forgeyard -f forgeyard-before-1.6.5.dump
pg_restore --clean --if-exists -d forgeyard forgeyard-before-1.6.5.dump
```

## Update an agent

Every machine's page has an **Update the agent** setting on its **Settings** tab. For admins it shows the complete command that brings
that machine's agent to the server's version, made from what the agent reported about how it runs (agents from
1.4.2 on report it each time they connect):

- **In Docker**: the agent reads its own container through the engine it already uses: its name, image,
  network, restart policy, GPUs (`--gpus`), devices and group ids (AMD's `/dev/kfd`, `/dev/dri` and the
  numeric `--group-add`), mounts and the variables it was given with `-e`. The command pulls the agent image
  of the server's version, removes the old container and starts the same one on the new image:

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

   On an NVIDIA machine the command also passes the GPU device nodes with `--device` next to `--gpus all`, so the
   agent keeps its GPUs when the host runs `systemctl daemon-reload`. Since 1.5.4 they are found on the host when you
   run the command, by the same `$(for d in …)` line as the Docker command of [Add a machine](#run-the-agent-in-docker): every
   `/dev/nvidia*` node the host has then, so a GPU installed after the agent started is included, and one command
   fits machines with 1 GPU or 8. The shell turns the line into plain `--device /dev/nvidiaN` options before Docker
   starts, so Docker records each device as if it had been typed, which is what keeps it after a `daemon-reload`.
   Passing every device does not widen what Forgeyard uses: which GPUs it may assign is still the machine's
   [GPU access](#restrict-gpus-on-a-shared-machine) setting. An agent started with only some GPUs
   (`--gpus "device=0,2"`) keeps exactly the nodes it reported, by name; so does a node the agent reported that the
   line would not find (another `/dev/nvidia…` name).

   A machine that gets its files through the server (**Always through the server**) gets the image carried
   instead: `docker save` on a machine that can reach Docker Hub, piped over `ssh` into `docker load` there
   (replace `USER`), then the same `docker rm -f` and `docker run`. The other machines show that way too, under
   *cannot reach the registry?*.
- **Installed with install.sh**: the one-line install again, without `--join` ([why](#upgrade-the-server-and-the-agents)).
- **From a checkout**: `git checkout` of the server's version and `uv sync`; then restart the agent the way you
  started it.

Copy the command and run it on that machine, in a Linux shell (bash); the section says so above the command (SSH in
first when it is another computer). On a [Windows machine](#add-a-windows-machine-wsl2) (its kernel says
`microsoft-standard-WSL2`) it says to use the shell of its WSL2 distribution instead of PowerShell. Its models keep
running while the agent is replaced, and
the volume (or install.sh's state directory) keeps the machine: it comes back online as itself within seconds.

The agent never reports a secret: not the join token (a joined machine does not need it again), not its
credential, and not a variable whose name or value looks like one (`…TOKEN`, `…KEY`, `…PASSWORD`, a Hugging
Face or GitHub token, a URL with a password). Such a variable appears as `-e NAME="$NAME"`: set it in your shell
first (`export HF_TOKEN=…`), and the page says so. Values that cannot be repeated safely are left out and named.

**An agent older than the server** says so on its tile on **Machines** and on its page: *agent 1.4.0, server
1.4.2: update*; the hint opens the command. So does an agent of the server's version that lacks a feature such
an agent offers (built from older code), and **Setup health** lists both. An agent before 1.4.2 does not report
how it runs: update it by hand once ([how](#upgrade-the-server-and-the-agents)); from then on its page shows the
command.

## Check the setup health

Forgeyard checks its own setup for settings and combinations that are broken, risky or useless:
a misspelled setting, a key that may spend on cloud providers with no budget, a shared machine whose
GPU access nobody chose, an agent older than the server, a route that tries the cloud before its
local tier. Admins see the results in three places:

- **Get started → Setup health** lists every finding, with what to do and a link to where it is
  fixed.
- **A count in the top bar** shows errors and warnings. It disappears when there are none.
- **A banner on the page concerned** (Machines, Serving, API keys, Cloud, a provider model,
  a deployment, Users) shows that page's findings.

Users and operators see none of it.

- An **error** is broken or unsafe now. It stays until it is fixed.
- A **warning** is likely to cost money, leak or break. A **note** is useless or surprising. You can
  **Snooze 30 days** either one: it is hidden for you only, and comes back after 30 days if it still
  applies. **Show snoozed** lists them, with **Show again**.

Findings are worked out when the page asks, from the settings, the database and the agents' last
reports, so a fix shows within a minute (or at once on the next page). Settings problems are also
written to the server's log when it starts, each line beginning with `Settings:`. The full list is
in the reference: [Setup health checks](reference.md#setup-health-checks).

## Check a server end to end

After an upgrade, or before you rely on a new release, `scripts/accept_all.py` checks every feature
on your own server and machines: one command, a PASS, FAIL or SKIP line for each check (a SKIP says
why), and a summary at the end. It uses the API with an admin account, the official OpenAI SDK for
`/v1`, and a browser for the web console.

Run it from a Forgeyard checkout, on a computer that reaches the server (and, for the key guard
checks, the machines' replica ports), with the server's CA from **Trust this server**:

```bash
FORGEYARD_PASSWORD='…' python3 scripts/accept_all.py --server https://192.168.1.20:7860 \
  --ca forgeyard-ca.pem --user admin \
  --gpu-machine gpu-01 --cpu-machine cpu-01 --second-cpu-machine cpu-02 \
  --cloud-provider openai --out accept-all.json --shots accept-shots --install-playwright
```

Every machine and the provider are optional: leave one out and the checks that need it are skipped,
saying so. The groups, in the order they run:

| Group | What it checks |
|---|---|
| `server` | HTTPS with the CA, security headers, a foreign host name (421), the CSRF rule, sign-in back-off on a throwaway account, `/guide`, `/trust`, `/install.sh` |
| `machines` | each machine is online with its hardware; its GPU allowlist is enforced; join commands pin the CA |
| `models` | deploys small models and waits for them: Qwen3-1.7B GGUF on each CPU machine; a chat, an embedding, a rerank and a speech model on the GPU machine (each skipped if its estimate does not fit); the estimate on the deployment page; **Try it** |
| `gateway` | `/v1`: chat, streaming, embeddings, rerank, transcription; key allowlists, limits and revoking; the key guard on every replica port; balancing between the two CPU machines; the Playground; usage |
| `cloud` | with `--cloud-provider`: spilling, keys set to **Local only**, local only, the cloud maximum, cost, and budgets with their alerts |
| `requests` | the [request log](concepts.md#the-request-log): the `X-Request-Id` of a chat, a streamed chat, an unknown model (404), a key over its limit (429), a key that does not exist (401), the Playground, a person's key, a team key and the `cloud` group's spill each leads to a row with what the client saw (status, error code, tokens, deployment, machine, target, tier, spill reason, stream, key, team, person); a random string sent in the prompts, the `user` field and a header appears in no row and neither download, nor in the files given with `--canary-files` (the SQLite database, its `-wal` file and the server's log, when you run the script on the server's computer); who sees which rows; the CSV and JSON-lines downloads agree field for field and are in the audit log; the log is turned off for about 10 seconds and on again (requests from anyone in those seconds have no row), and its settings are put back |
| `teams` | [teams](concepts.md#teams) and [GPU hours](concepts.md#gpu-hours) (`scripts/accept_teams.py`): two teams, one with a manager and a member, the other with a manager of its own. Who adds people and who makes team keys (a member gets `403 not_team_manager`, another team's manager `404 team_not_found`); a deployment that belongs to the team (Qwen3-0.6B on vLLM, on a share of a card on the GPU machine; without one, the `models` group's CPU model on the CPU machine) answers the team key, and the request log row and the usage name the team; the team's GPU hours grow like a measured 90-second window times the replica's share of the card (within two 5-second usage writes) and stop growing when it is stopped, and only the team's manager sees them; the manager changes a setting, stops and starts it, but not its engine arguments or its team (`403 operators_only`), and a member or another team's manager gets `403 forbidden`; with `--cloud-provider`, one request to the provider counts to the team's budget and no person's, then a budget just above that spend refuses the next request (`402 budget_exhausted`, `X-Forgeyard-Budget-Exhausted: team`) and alerts at 80 % and 100 % once each; the **Teams** pages as an admin and as the manager at 1440, 1100, 900 and 390 px; the team key still works after its maker leaves the team and is deleted, and gets `401` once revoked; a team is not deleted while a key or a deployment is its (`409`) |
| `batch` | the [Batch API](reference.md#batches) (`scripts/accept_batch.py`) on Qwen3-0.6B on vLLM on a share of a card of the GPU machine (without one, the `models` group's CPU model): an input file uploaded, listed and read back with the official SDK, and refused with its code for a line that is not JSON, a line for another endpoint and another purpose; a 20-line chat batch made with the SDK completes on the real replica with the right answers, one result line per `custom_id` and `request_counts` that match its files, while batches that name an unknown model or a second model end `failed` with the problem in `errors`; each line has a request log row with source `batch` and the batch id, Usage shows the batch source, and the key's rpm of 1 does not stop its 20 lines; while a batch of long lines runs, live requests to the same deployment are answered and the batch lines in flight never exceed `concurrency` less the reserve (read from `/metrics` and the replica's in-flight count; the live latency with and without the batch goes into the report's notes); that batch cancelled keeps what it finished and starts no new line; a closed run window runs no line and an open one does; another person's key gets `404` for the batch and its files; a team key's results are not downloadable in the console (`403 not_batch_owner`, also for its manager and admins), only with that key through `/v1/files`; `output_expires_after` within the retention; an embeddings batch on the CPU machine when an embedding model can be placed there; the **Batches** pages as an admin and as the owner at 1440, 1100, 900 and 390 px |
| `mm` | images, audio and video in chat (`scripts/accept_mm.py`) on the GPU machine: Qwen3-VL-8B with an image and a video, then Gemma 4 12B with an image and a recording of speech whose answer must hold its words; an image by address fetched by the gateway, the refused addresses (the server itself, the metadata address, a private name, a redirect to 127.0.0.1, `file://`), a `file` part, too many images, a body over the cap, image tokens in `prompt_tokens`, usage and the key guard. The first model is removed before the second is deployed |
| `tts`, `img`, `video` | speech, image and video generation on the GPU machine (and the CPU machine where a CPU engine exists): the SDK's calls, formats, caps, the queue, usage and the key guard |
| `vision` | detection, segmentation and depth models with the vision recipe: the results, refusals, keys and usage |
| `relay` | models through the server: with the CPU machine's **Internet access for downloads** set to **Always through the server**, **Download to…** of a small GGUF (26 MB) arrives through the server; then a second machine (`--relay-second-machine`, default the second CPU machine, else the GPU machine) gets it from the first machine's cache. Both machines' setting goes back, and the model leaves their caches |
| `images` | on a machine with Docker or Podman (`--engine-machine`, default the GPU machine): its engine images; an image file of a few KB that the script builds is uploaded, copied to a second machine that takes images (`--second-engine-machine`), and removed with **Remove engine image** (a recipe names it for a few seconds, since only images a recipe names may be removed) |
| `notify` | [notifications](notifications.md): ten channels, one of each kind and a second webhook with a quiet window around now, half in English and half in Traditional Chinese, all sending to stand-ins the script starts on its own computer (an HTTP receiver that answers like each service, and an SMTP sink; `--notify-host`). Their secrets appear in no answer and no audit event; a test message reaches each one in its service's shape and in its language, and the webhook's signature verifies. With `--cpu-machine`, a deployment of the `models` group's CPU model that crash-loops (its catalog entry passes llama-server an argument it does not know) fires **Deployment failing**, which resolves once it is deleted; with `--cloud-provider`, a key past 80 % of its budget fires both budget alerts; with `--stoppable-agent` (as for `scale`), the machine goes offline, its alert is muted while it waits to fire (nothing is sent), unmuted (sent), and resolves when the machine is back. Errors go through the quiet window, warnings wait for its end; **Sent** lists every message that arrived; the heartbeat ping arrives every 60 seconds (only when the server has no ping URL yet); the server's own channels stay as they were |
| `scale` | sleep when idle, waking (by a request, **Wake now**, the Playground), spill while waking, `model_waking`, `cannot_wake`, **Stop**, automatic replicas with draining, start times and their metrics ([below](#check-sleep-waking-and-automatic-replicas)) |
| `console` | every main page as an admin and as a plain user, at 1440, 1100, 900 and 390 px: it loads, names itself in the tab, has no errors and no sideways scroll, and nothing on an engine card shows outside the card |

`--only gateway,cloud` or `--skip console` choose groups; `gateway` and `cloud` deploy the models
they need even when `models` is not chosen. The exit code is 0 when nothing failed, 1 when a check
failed, 2 when the run could not start.

What to know before you run it:

- **It cleans up after itself.** Everything it creates is named `accept-<run>-…`: deployments,
  routes, API keys, throwaway users and teams, catalog entries it had to add, notification channels, and batch files
  (its batches still running are cancelled first; the run window goes back to what it was). It removes them
  at the end, also after a failure or **Ctrl-C**, with the relay group's model in the machines'
  caches, their fetch setting, and the images group's image and recipe. Usage rows and audit events
  of the run stay; so do the alerts the `notify` group caused, which end on their own. Only on an agent older than 1.4.2, which cannot remove images, the tiny image
  `accept-<run>-image:1` stays, and the report says so.
- **A card shared with other work** (1.4.5): a deployment the server cannot place, because no
  card has the memory free, is skipped after `--place-timeout` seconds (5 minutes) with the server's
  reason (`Cannot be placed: GPU #4 has 1.8 GiB available, needs 3 GiB`), instead of waiting for
  `--timeout` (40 minutes, which stays the limit for downloads and starts). Before each group that
  deploys on the GPU machine (`teams`, `batch`, `mm`, `tts`, `img`, `video`, `vision`, `transformers`, `scale`), the run stops what its
  earlier groups left on a GPU and no later group needs, and removes it (the `models` group's
  deployments are only stopped: the console group shows one; the speech-to-text model stays while
  `tts` may use it), so each group has the run's share of the card to itself. The report's notes list
  what was freed.
- **Three requests reach the cloud provider** (one each from `cloud`, `teams` and `notify`), each a fixed short prompt,
  so they cost a fraction of a cent. The provider's monthly budget is changed for a few seconds and put back; the other budget
  checks use the run's own keys and user.
- **The `notify` group's alerts reach the server's own channels too.** It makes its own channels, but the machine
  that goes offline, the deployment that keeps failing and the key over its budget are real alerts: a Discord or
  e-mail channel an admin set up for that kind gets them as well, so tell its readers before you run it. The same goes
  for the `teams` group's two budget alerts (its team's budget used up). The group
  never changes, turns off or deletes a channel it did not make, and does not turn on a kind the server has turned
  off (the parts that need it are skipped). Its stand-ins listen on 127.0.0.1 unless `--notify-host` names an address
  of your computer that the server reaches, so run it on the server's computer or give one. It takes about 10
  minutes: machine offline waits 2 minutes before it fires, and a failing deployment resolves 5 minutes after it
  is gone. Run it at most once an hour with the same `--stoppable-agent`: a machine's offline alert that fires and
  resolves 4 times within an hour is held as flapping, so the group skips that part when the last run was less
  than an hour ago.
- **Five failed sign-ins** on the throwaway user: the server allows 30 failures per address in 15
  minutes, so wait between runs if you run it many times in a row.
- **Time:** about 15 to 20 minutes when the machines already have the models (3 minutes without a GPU
  machine); downloads come on top.
- `--kill-local` also checks failover by killing the engine of the CPU replica that runs on the
  computer where you run the script (one of the two CPU machines).
- The console checks need Playwright for Python and Chrome (`--chrome`, default
  `/opt/google/chrome/chrome`); `--install-playwright` puts Playwright, like the OpenAI SDK, in a
  virtual environment of the script's own (`--venv`). Without it, the console group is skipped.
- **Replica ports are called the way the gateway reaches them.** On a machine whose agent serves TLS (1.4.5), the
  key guard checks (here and in `scripts/accept_*.py`) connect over TLS to the replica's address, with the
  machine's binding name (`m<id>-<hash>.replica.forgeyard.invalid`, from **Machines**) as the name the certificate
  must carry, trusting only Forgeyard's CA. Each such port also gets three checks: plain HTTP is refused, the
  certificate verifies with that machine's name, and another machine's name (when two machines serve TLS) and a
  name no machine has are refused. A machine with an older agent is called with plain HTTP as before, with an
  information line that its traffic is not encrypted. The CA is the one given with `--ca`; when the server uses its
  own certificate or `TLS=off`, point `FORGEYARD_REPLICA_CA` at the server's `data/tls/ca.crt`. Without any CA the
  calls still run, and the certificate checks are skipped. Only a port that cannot be reached at all is skipped as
  another network's; one that closes the connection or shows a wrong certificate fails.

### Check sleep, waking and automatic replicas

`scripts/accept_scale.py` checks 1.5's [Sleep when idle](concepts.md#sleep-when-idle) and
[Automatic replicas](concepts.md#automatic-replicas) on your own server and machines. It is also the `scale` group
of `accept_all.py`, with the same options and the same report:

```bash
FORGEYARD_PASSWORD='…' python3 scripts/accept_scale.py --server https://192.168.1.20:7860 \
  --ca forgeyard-ca.pem --user admin \
  --cpu-machine cpu-01 --second-cpu-machine cpu-02 --gpu-machine gpu-01 \
  --cloud-provider openai --out accept-scale.json
```

It deploys Qwen3-1.7B GGUF on llama.cpp on the CPU machine, with **Sleep when idle** and an idle time of 1 minute
(`--scale-idle-minutes`), and checks, numbered as in its report:

1. **It goes asleep:** its replicas stop and their port no longer answers, its reservation on the machine is freed
   (`/metrics`, against what the machine's other replicas hold), `/v1/models` still lists it without waking it, and
   the model stays in the machine's cache.
2. **A request wakes it, once:** 20 requests at once (`--scale-parallel`) give one wake (one *Woken by a request*
   event, `forgeyard_deployment_wakes_total{by="request"}` one more) and are all answered.
3. **Wake now** (Start) and a Playground request wake it too, and the events say who did.
4. **Spill while waking**, with `--cloud-provider` only: the provider becomes tier 1 of the model's route; a key
   that may spill is answered by the cloud at once (`X-Forgeyard-Spilled: waking`, the one request that reaches the
   provider), a structured-output request with the same key waits and is answered locally, and once the model is
   ready the key is served locally again.
5. **A short wait:** with *Wait while it wakes* at 10 s (`--scale-wake-wait`), a request gets 503 `model_waking`
   with a `Retry-After` of at least 5 s and at most the last start, and the wake carries on. Only a model that starts
   slower than that can show it: a llama.cpp model on a CPU is ready in seconds, so there the step is skipped, saying
   so. With `--gpu-machine` the run also deploys Qwen3-0.6B on vLLM there and checks steps 1, 2 and 5 on it.
6. **Cannot wake**, only when you name a machine whose agent the run may stop: `--stoppable-agent cpu-01` with
   `--agent-stop` and `--agent-start`, two shell commands run on the computer where the script runs (the start
   command must return at once, leaving the agent running). While the model sleeps, pinned to that machine, the
   agent is stopped; a request gets 503 `cannot_wake` at once, naming the machine; once the agent is back the model
   starts and answers. Without these options the step is skipped: the script never stops a machine it was not told
   it may.
7. **Stop is not woken:** **Stop** on the asleep deployment; a request gets 503 `no_ready_replica`, nothing wakes it,
   and `/v1/models` no longer lists it.
8. **Automatic replicas**, on the two CPU machines: a deployment with replicas *Automatic, by load* from 1 to 2,
   *Concurrent requests* 2 and a scale-down window of 2 minutes (`--scale-down-minutes`). After its 2-minute pause,
   4 clients (`--scale-clients`) add a second replica within about a minute, on the other machine; every request is
   answered, and none twice (each replica's served count equals the requests sent to it). Then a long stream on the
   new replica: the scale-down drains it while the stream runs, short requests meanwhile go to the other replica, the
   stream ends complete, and the replica is removed only after its last byte. Nothing is added back for a minute.
   Without a second CPU machine, or without room for two replicas, the step is skipped.
9. **Automatic replicas with sleep:** the same deployment with *Sleep when idle* and a minimum of 0 goes asleep with
   1 replica and a request wakes it with 1.
10. **Start times and metrics:** each deployment's last start (`last_start`) and, on `/metrics`, the start times,
    the wakes, the requests that waited for a wake, the deployments' replicas and load, the autoscaler's decisions
    and the spills while waking.

What to know before you run it:

- **Time:** the sleepy model, automatic replicas and the vLLM model run side by side, about 15 minutes when the
  machines already have the models; step 6 and step 7 come after them, each waiting for one more sleep.
- **Metrics:** `/metrics` answers only a direct request from the server's own host unless the server has
  `METRICS_TOKEN`. Run the script there, or pass `--metrics-token` (or `FORGEYARD_METRICS_TOKEN`); otherwise the
  metric checks are skipped, saying so.
- **It cleans up after itself,** as `accept_all.py` does: everything is named `accept-<run>-scale-…` (deployments,
  their routes, API keys, a catalog entry it had to add) and removed at the end, also after a failure or **Ctrl-C**;
  an agent it stopped is started again. A deployment the server cannot place is skipped after `--place-timeout`
  seconds with the server's reason.

## Scrape Forgeyard with Prometheus

The server answers `GET /metrics` in the Prometheus text format: the gateway's requests, latency and tokens per
model, cloud spills, the waiting line, replicas by state, machines, GPU memory and cloud spend
([every metric](reference.md#metrics)). Labels are model, machine and provider names, never keys, people or
prompts.

**Who may read it.** Without `METRICS_TOKEN`, only a request from the server's own host that came through no proxy
(no `X-Forwarded-For`, `Forwarded` or `X-Real-IP`); anyone else gets 403. With `METRICS_TOKEN` set, every scrape
needs `Authorization: Bearer <token>`, from anywhere, the server's host included; without it or with a wrong one
it gets 401.

**Prometheus on the server's own host**, no token. Save the server's CA from **Trust this server** as
`/etc/prometheus/forgeyard-ca.pem`; the server's certificate always names `127.0.0.1`:

```yaml
scrape_configs:
  - job_name: forgeyard
    scheme: https
    tls_config:
      ca_file: /etc/prometheus/forgeyard-ca.pem
    static_configs:
      - targets: ["127.0.0.1:7860"]
```

**Prometheus anywhere else, or in Docker:** set a token on the server (a long random value, e.g.
`openssl rand -hex 32`) in its `.env` or with `-e METRICS_TOKEN=…`, restart it, and give Prometheus the same value
in a file:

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

- **Docker needs the token.** A request into a container through a published port does not arrive from the
  container's loopback, and a Prometheus container is another host: neither is "this host".
- **The name in `targets`** must be one the server answers to and its certificate names: an IP address always
  works. For a name, such as the server's container name on a Docker network (`forgeyard:7860`), add it to
  `ALLOWED_HOSTS` and `TLS_EXTRA_NAMES` (otherwise 421, or a certificate error).
- **Behind your own reverse proxy**, scrape through it with the token: a request it forwards is never treated as
  local, even from `127.0.0.1`.

Some queries to start from:

| Query | What it shows |
|---|---|
| `sum by (model) (rate(forgeyard_gateway_requests_total[5m]))` | requests per second per model |
| `sum by (model) (rate(forgeyard_gateway_requests_total{status=~"5.."}[5m]))` | server errors per second |
| `histogram_quantile(0.95, sum by (le, model) (rate(forgeyard_gateway_time_to_first_byte_seconds_bucket[5m])))` | the 95th percentile of the time to the first byte |
| `sum by (model, reason) (rate(forgeyard_gateway_spills_total[1h]))` | why requests leave the local tier |
| `forgeyard_machine_up == 0` | machines that are offline (an alert) |
| `forgeyard_gpu_memory_free_bytes / forgeyard_gpu_memory_total_bytes` | the free share of each card |

Counters start again from 0 when the server restarts (Prometheus' `rate()` handles that). The state (replicas,
machines, memory, spend) is read from the database at each scrape: scrape every 15 to 60 seconds, not faster.

## Back up and restore

**Scheduled backups** (1.7.0). Forgeyard backs itself up every day once an admin sets a backup passphrase:

1. Open **Backups** (the user menu, admins only) and set a **backup passphrase**: type your password (or, with
   single sign-on, the code from your authenticator app) and the passphrase twice, at least 12 characters and not
   your password.
2. The browser saves the **emergency kit**, `forgeyard-backup-kit-<date>.txt`. It opens the archives like the
   passphrase does. Keep the passphrase and the kit apart from the server: an archive holds every stored secret.
3. From then on the server makes an archive every day at 03:00 server time and keeps the newest 7 (**Schedule**
   changes the hour and the count, or turns it off). **Back up now** makes one at once; so does
   `python -m forgeyard backup` on the server, which works while the server runs.

Each archive, `forgeyard-backup-<version>-<time>.fybak` in `data/backups/`, holds a consistent copy of the database,
`secret.key`, the CA (`tls/ca.key`, `tls/ca.crt`), the batch files and (1.8.1) the training dataset files and trained adapters, encrypted with the passphrase
([format](reference.md#the-backup-archive)). Put it on another disk with `BACKUP_DIR` (Setup health says when it
shares a disk with the data) or copy the archives off the machine. On **PostgreSQL** the archive holds everything
but the database: run `pg_dump` yourself, and pass it with `forgeyard backup --pg-dump-file FILE` to put both in one
archive. Setup health warns when no passphrase is set, a backup failed, or none was made in two days.

**Restore an archive** on a stopped server, into an empty data folder:

```bash
uv run --no-sync python -m forgeyard restore data/backups/forgeyard-backup-1.7.0-20261217T030000Z.fybak
```

It asks for the passphrase (`--passphrase-file PATH` reads it from a file, `--kit FILE` uses the emergency kit
instead) and writes nothing when the passphrase is wrong, the file was changed or cut off, the archive comes from a
newer Forgeyard, or the data folder is not empty (`--force` moves what is there to `data/replaced-<time>/` first). An
archive from an older version is fine: the server runs the migrations when it starts. `--check` opens and checks an
archive in a temporary folder and restores nothing. PostgreSQL: the restore writes the dump to
`data/restored-pg.dump` and prints the `pg_restore` command; load it into an empty database, then start.

The first start after a restore signs everyone out, writes `server.restored` to the audit log and adds a Setup
health finding: API keys, accounts and machine credentials revoked after the backup was made are valid again.
Review **API keys**, **Users** and **Machines**, then click **Mark reviewed** on **Backups**.

**A restored copy next to the server that still runs** (a test, a staging server): restore with `--copy`. The copy
then sends no notification, heartbeat or export until an admin clicks **Send notifications from this server** on
**Backups**.

**Missing pieces are refused, not remade.** From 1.7.0 the database records its CA. A server whose `data/tls/` is
missing or holds another CA refuses to start and says so, instead of making a new CA that every agent and browser
would have to trust again. Put the folder back, or run `python -m forgeyard tls forget-ca --yes` to make a new one
on purpose.

### Back up by hand

**What to back up on the server**, all in its `data/` folder unless you moved it (in Docker: the
`/data` volume, [backed up like this](#run-the-server-in-docker)):

| What | Why |
|---|---|
| `data/forgeyard.db` (or your PostgreSQL database) | everything Forgeyard knows: users, machines, models, deployments, keys, usage |
| `data/secret.key` | it encrypts stored secrets (Hugging Face tokens, replicas' keys, provider keys). Keep it **apart** from the database backup |
| `data/tls/` | the CA every device and agent trusts. Without it, every device and agent has to trust a new one |
| `.env` | your settings |

The data folder is the server's alone: from 1.6.5 on the server makes it 700 and `forgeyard.db` 600, and tightens them
on start if another account could read them (one log line says so). Back them up as the server's account or as root.
The copies the server makes before a migration are in `data/backups/` ([Go back to the previous
version](#go-back-to-the-previous-version)); they are not a backup schedule.

A consistent copy of the SQLite database while the server runs:

```bash
uv run --no-sync python -c "import sqlite3; sqlite3.connect('data/forgeyard.db').backup(sqlite3.connect('/backup/forgeyard.db'))"
cp -a data/tls data/secret.key .env /backup/
```

PostgreSQL: `pg_dump` as usual.

Once `secret.key` is backed up, tick **I have a backup of key id …** under **Get started → Setup
health**. Until an admin does, Setup health reminds every admin, and it reminds them again when
the key changes.

**Or download the key from the console** (1.4.2). An admin can download the secret key and the
server's CA (`ca.key` and `ca.crt`) as one file, encrypted with a passphrase they choose:

1. Click **Download a backup…** on the reminder under **Get started → Setup health**, or **Download a
   key backup…** under **For admins** on **Trust this server**.
2. Type your password again (wrong passwords count like failed sign-ins: after a few, you wait), and
   a backup passphrase twice: at least 12 characters, not your password. Write the passphrase down:
   nothing can open the file without it.
3. Click **Download the backup**. The browser saves `forgeyard-key-backup-<key id>-<date>.fykey`.

The download ticks off the reminder for that key id and is recorded in the audit log
(`secret_key.backup_downloaded`). The server keeps neither the file nor the passphrase. Keep the
file apart from the database backup and the passphrase apart from the file: together they read
every stored secret and sign certificates your devices trust. The server certificate is not in it:
the server makes a new one from the CA when it starts. A server with your own certificate
(`TLS_CERT_FILE`) or `TLS=off` has no CA of Forgeyard's, so the file holds only the key; back up
your certificate yourself. The file's format is in
[Reference](reference.md#the-key-backup-file).

**On each machine** (optional): `/var/lib/forgeyard-agent` (the credential; without it the machine
joins again with a new token) and `/etc/forgeyard/agent.toml`. The model cache can always be
downloaded again.

**Restore**: stop the server, put the files back in `data/` (and `.env`), start it. With a wrong or
missing `secret.key` the server refuses to start and says so, instead of losing the secrets.

**A copy is not the server.** Restored next to a server that still runs (a test, a staging server, a
check that the backup opens), the copy has that server's notification channels and heartbeat URL.
Start it with `FORGEYARD_NOTIFY=off`, or it posts alerts to the real channels and pings the real
monitor ([Copies of a server](notifications.md#copies-of-a-server)). `secrets restore` reminds you
when it is done.

From a key backup downloaded from the console, put the database back first, then, with the server
stopped:

```bash
uv run --no-sync python -m forgeyard secrets restore forgeyard-key-backup-ab12cd34-20261117.fykey
```

It asks for the passphrase and writes `data/secret.key` (mode 600) and `data/tls/ca.key` (600) and
`ca.crt` (folders 700); `--data-dir DIR` writes into another data folder. A wrong passphrase, a
changed or cut-off file writes nothing. It never replaces a different key or CA that is already
there: it stops and says so, and `--force` replaces them, keeping the old files as
`<name>.replaced-<time>`. The same key already there is fine. `--passphrase-file PATH` reads the
passphrase from a file's first line, for scripts. When the server starts it checks that the key
belongs to the database, as always.

If the key is really lost, stop the server and start over with:

```bash
uv run --no-sync python -m forgeyard secrets reset --yes
```

It makes a new key and drops what the old one encrypted: set the server's Hugging Face token again
(and any deployment's own), and model replicas restart with new internal keys. Authenticator apps of
two-factor sign-in are removed too: those people sign in with their password alone and add theirs again.

## Look at a model or an engine

Open **Models**. The **Catalog** shows one card per model. The chips on top count the models of each type (*Chat*,
*Embeddings & rerank*, *Text classification*, *Speech*, *Images*, *Video*, *Vision*, *LoRA adapters*); click one to
show only that type (the address keeps it, `?type=speech`), **All** to show every model. A card says the model's type,
its name and source, whether it is **deployed** (how many times), **in cache** on some machines or **not downloaded**,
one dot per machine (green: that machine's model cache has it), one line of facts (format, size, parameters,
licence) and the engines that run it; a LoRA adapter names its base model instead. **Deploy** is on the card;
**Download to…** and **Remove** are in its **⋯** menu.

The **Engines** tab shows one card per engine, under the kind of model it serves. The chips on top count the engines,
those with a newer version and those for each kind of hardware (NVIDIA, AMD, CPU), and filter the same way
(`?filter=newer`, `?filter=amd`, …).

Click a name to open its page (names link to these pages everywhere: on **Serving**, on a deployment's page, in a
machine's model cache, in **Download to…**). Everyone signed in may look. Both pages start with a card: the name, a
status, one big number, the main action, a **⋯** menu with the other actions, and a row of key figures. Tabs follow;
the tab is in the address (`?tab=machines`), and an old link to a section (`#updates`, `#trials`, `#params` …) opens
the tab that holds it.

A **model's page** (`/models/<name>`): the big number is the GPU memory one copy needs with the first engine's
defaults (or the size, when nothing estimates it); the figures are the task, format, size, parameters, context,
licence, deployments and how many machines have it in cache. **Deploy** (an adapter: **Deploy with** its base) is
the main action; **Download to…**, **Display name** (admins: for example *Qwen3 4B* for `accept-qwen3-4b`; the name
itself never changes) and **Remove** are in **⋯**. The tabs:

- **Overview**: one line that says whether it is ready (*Ready to deploy: fits on 2 machines, in cache on 2*, *Not
  downloaded yet*, *Does not fit any machine now*, the machines where it fits being offline, no engine, or an
  adapter), then four cards: where it fits, which caches hold it, its deployments and its engines.
- **Machines**: each machine, whether its model cache has the model (as its agent last reported, with the size
  there and what uses it), whether a copy **fits** there now (on a GPU, else on the CPU; the deploy page's
  estimate, with the engine's defaults), and the engine variant it would run with whether that image or program is
  there now. Pick another engine above the table to see its verdicts. **Deploy here** and **Download here** start
  from that machine.
  - A machine without a GPU the engine can use (an AMD APU for faster-whisper, whose CTranslate2 runs on
    CUDA only) is judged on its CPU: *fits on the CPU*, with the memory a copy uses out of the machine's
    system memory. On an APU that is the system memory, not the part set aside for the GPU (for example
    31 GiB, not the GPU's 96 GiB). **Deploy here (CPU)** opens the deploy page with **Runs on** → **CPU
    only** (`gpus: 0`).
  - An image or program that is not there says how it comes when a deployment starts: pulled (or
    downloaded) by the machine, through the server for a machine that gets its files through the
    server, or directly and through the server when that fails; with the image's size when a machine's
    image listing shows it.
- **Deployments** of the model, and the **Engines** that run it (each opens its page).
- **Files**, folded to one line (how many files a machine downloads, their size, the model file);
  **Show files** lists them with their sizes, and the repository's other files (other quantisations
  and projectors) that are not downloaded.
- **Details**: the source and revision (with a link to Hugging Face), the licence, the task and the path
  under `/v1` it answers at, the architecture.

An **engine's page** (`/models/engines/<name>`): the big number is its version, with the last check's result under
it; the figures are what it serves, the hardware it runs on, its image, its variants and the last check. When the
last check found a newer version, **Review update** is the main action. **⋯** holds **Try it out**, **Download
to…**, and for admins **Copy as a custom engine** (a built-in engine) or **Edit** and **Delete** (a custom one). The
tabs:

- **Overview**: one line (ready, a newer version, no machine has the hardware it needs, or not fetched to any
  machine yet), then four cards: its variants, the machines that have it, the models it runs and the updates (a
  custom engine: its trials).
- **Variants**: per kind of hardware, the image or program, whether the image is pinned by digest and what the
  machine needs; then **Machines**: the variant each machine would run, and whether its image is in the machine's
  engine, as the machine last listed its images, or its program in the model cache; when it is not, how it comes
  and its size, as on a model's page. A connected machine lists its images again when the page opens and its last
  listing is older than ten minutes; **List again** asks now. An offline machine shows its last listing.
- **Models it runs**: the catalog models and the deployments that use it.
- **Updates**: the newer versions (a built-in engine), where a copy came from (a copy), and its trials.
- **Offline**: the commands to carry an image to a machine without registry access.
- **Details**: what it serves and at which path, the formats it reads, how it shares a GPU, and its
  **Parameters** (folded: their defaults and ranges).

## See whether an engine has a newer version

Forgeyard pins each built-in engine to one version (vLLM 0.35.0, llama.cpp 1.0.0, …) and moves it only with
its own releases, after testing. To see whether upstream has published something newer meanwhile, an admin
opens **Models → Engines** and clicks **Check for newer versions**. Nothing runs on a timer and nothing
changes: the check only reads.

The server asks, through its own [network rules](reference.md#models) (https and public addresses only;
`MODEL_ALLOW_PRIVATE_HOSTS` for a mirror on your network), each built-in variant's **own** image repository
on Docker Hub or GHCR for its tags, and GitHub for the release notes of what it finds. It takes about half a
minute (at most a minute and a half). The result is kept until the next check, with when it ran and who ran
it, and everyone signed in sees it; the check is in the audit log.

- **The Engines list** shows the result on each card: *0.36.0 available*, *Newer build*, *Up to date* or
  *Could not check* (when a registry or GitHub could not be reached; the badge's tooltip says why, and the other
  engines are still checked). An engine with a newer version or build also gets **Review**, which opens its
  page's Updates tab. A chip on top counts them (*6 with a newer version*; click it to show only those), and the
  line under the chips says *Last checked … · Check again*.
- **An engine's page** has a **Newer versions** section, one block per newer version, newest first:
  - which variants have an image of that version, with its tag and the digest it has now, and why the others
    do not (for example *No v0.36.0-cu129 image in docker.io/vllm/vllm-openai; this variant's images stop at
    0.32.0*: vLLM published no CUDA 12.9 image after 0.33). A process variant (`cpu-process`) is included only
    when the release publishes the same archive with its SHA-256;
  - a link to the release notes, and the flags and settings this engine passes that the notes mention (for
    vLLM 0.34.0, found while 0.32.0 was pinned: `--gpu-memory-utilization`, whose default and meaning changed).
    Read those first: a newer version can change defaults and memory use, and Forgeyard's estimates were measured
    on the pinned one.

What counts as newer: a **stable** release published as an image, in the same form as the built-in's tag
(`v0.36.0-cu129` for a `v0.32.0-cu129` variant). Release candidates, nightly builds and model-specific images
are never offered, and a GitHub release whose images are not out yet is only mentioned. Every newer version
is listed, so you can take the smaller step. An engine published only under moving tags (stable-diffusion.cpp's
`master-cuda`) shows a **newer build** when its tag points at a later image. Forgeyard's own vision image is
not checked: it moves with Forgeyard.

## Try a newer version of an engine

When a check found a newer version, an admin can try it without touching the built-in engine. On the engine's page,
each version in **Newer versions** has **Try this version**. It makes a **custom engine**: a copy of the built-in
with that version's images, named `<engine>-x-y-z` (`vllm-0-36-0`; you can change the name). Nothing else changes:
the built-in stays as it is, and no deployment moves to the copy until you choose it.

The dialog says, before anything is made:

- **which variants the copy has**: those with an image of the new version. A variant without one is left out with
  the reason (vLLM 0.36.0 has no CUDA 12.9 image); machines that need it keep using the built-in. A process
  variant (`cpu-process`) is included when the release publishes the same archive with its SHA-256.
- **signatures**: llama.cpp signs its images and release archives (GitHub artifact attestations). Forgeyard checks
  each signature while it makes the copy, and makes no copy when one does not verify or is missing. When the
  signatures cannot be checked at all (GitHub or Sigstore cannot be reached from the server), the dialog says why
  and offers **Create it without verification**: the copy is then marked *Not verified* wherever its signatures are
  shown, and the audit log says who chose it. vLLM, vLLM-Omni and speaches publish no signatures, and stable-diffusion.cpp only an unsigned build
  record: their copies are pinned by digest only, and the dialog and the page say so.
- **what to read first**: a new version can change flags, defaults and memory use. The copy keeps the built-in's
  arguments as they are, and Forgeyard's estimates were measured on the built-in's version. The flags its release
  notes mention are listed again, with a link to the notes.

**Make the copy** resolves every image's tag again. If a tag points at another image than when you checked, nothing
is made: check again, then try. Each image is pinned by its digest, and the ids Forgeyard needs to recognise it are
recorded (the same ids the built-in images have). So a copy's image **comes through the server** to a machine that
cannot reach the registry, **runs offline** after `docker load`, and is listed on machine pages and removable with
**Remove** like a built-in's. The copy is in the audit log as `recipe.created`, with where it came from.

The copy's page says where it came from, when it was made and by whom, each variant's pinned digest and what was
verified about it (the signing workflow and the build, or *unsigned upstream*), and what was left out. The catalog's
engine arguments for the built-in (Qwen3-Reranker's `--hf-overrides` for `vllm-pooling`) apply to its copies too.

To use the copy, [try it out](#try-out-a-new-engine-version-before-switching) first, then move a deployment to it on the
deployment's **Edit** page ([Move a deployment to another engine version](#move-a-deployment-to-another-engine-version)),
or deploy a model with it (pick it as the engine on the deploy page), and compare it with the built-in before you move
other deployments. **Download to…** on the copy's page fetches its image to the machines first
([Download an engine ahead of time](#download-an-engine-ahead-of-time)). Delete the copy when you are done with it: it cannot be deleted while a
deployment uses it. Remove its image from the machines first (their pages, **Engine images**): once the copy is
deleted, Forgeyard no longer counts that image as one of its own.

## Try out a new engine version before switching

Before you move deployments to a new version of an engine, **try it out**: Forgeyard deploys one model with it on one
machine for a few minutes, checks it and removes it again. It is usually done on a copy made with
[Try this version](#try-a-newer-version-of-an-engine), but works on any engine; a trial of the built-in engine gives
the numbers its copies are compared with. Admins and operators can start and cancel trials; everyone signed in sees
the results.

1. Open the engine's page (**Models**, the **Engines** tab, then the engine) and click **Try it out**.
2. Pick a **model** this engine serves and a **machine** (the machines a variant of the engine runs on; an offline one
   cannot be picked). The **parameters** are those of a deployment of that model on the built-in engine when there is
   one, so the trial runs it as it is served now; else the engine's defaults. Change them in the dialog if you like
   (context, concurrency, **Exclusive** or **Share VRAM** on a GPU). The advanced ones keep their values.
3. The dialog shows the estimate and whether it fits on that machine now, refused with the usual reasons when it does
   not, and says when the engine's image is not on the machine yet: the trial then pulls it first, which can take many
   minutes (a vLLM image is about 9 GiB); **Download to…** on the same page fetches it ahead.
4. **Time to start** bounds the start, downloads included (30 minutes by default, 5 to 180). Click **Start the trial**.

The trial's deployment is **isolated**: it has no route, so it is not in `/v1/models`, no API key and no Playground
can call it, and the gateway counts no usage or cost for it. It never sleeps and is never scaled, Serving names it
only as a trial in progress, and a machine's page shows the card it holds as *Trial of* the engine. While it runs,
neither the engine nor the model can be deleted. At most four trials run on a server at once, and one per engine.

Forgeyard then checks, straight against the replica with its internal key (as **Try it** does):

| Check | What it is | Fails when |
|---|---|---|
| **Starts** | How long it took to become ready, part by part (model, image, engine), against the built-in engine's last start of the same model | It cannot be placed, its start fails (its last output is kept), or it is not ready within the time limit |
| **Memory** | What it uses on its GPU (or of the machine's RAM): the machine's readings after it was ready minus those before the engine started, a few each, against what the replica reserved | It uses more than it reserved (5% allowed for readings on a busy card) |
| **Answers** | One request to warm it up, then five more of its model's kind: chat (a fixed question, temperature 0, at most 128 tokens), embeddings, rerank (the Paris sentence must come first), text classification, speech to text (the test clip's words), text to speech, images (one), vision | An answer is not one of that kind, or is an error |
| **Latency** | p50 and p95 of those five, and the first one | — (it is shown, not judged) |
| **Same answer** | When a deployment of the same model on the built-in engine is ready, the same request once to it, and whether the answers match | — (a new version may answer differently: read both) |

Video is not asked (a video takes minutes): only its start and memory are checked. On a card other work shares, the
memory is approximate, and the check says so. When other work released memory meanwhile, or the machine sent no
readings in time, the memory is **not measured**: the check and the result say why in words, never with a number. The trial **passes** when no check fails; then, or when a check fails,
when you **Cancel the trial**, when it runs out of time, or when the server restarts during it, its deployment is
removed. A trial is in the audit log as `engine_trial.started`, then `engine_trial.finished` or
`engine_trial.cancelled`.

The engine's page keeps every trial under **Trials**, newest first: the model, the machine, who ran it and the
result. **Checks** opens a trial's table (measured, against what, a note) with how it compares with the built-in
engine: a deployment of the same model there (its last start and what it reserves) and the built-in's own latest
passed trial (its start, its memory and its latency). An engine's row in **Engines** shows its last result, and
**Edit** on a deployment says how the chosen version's last trial went (*Last tried out on gpu-01 with qwen3-0.6b:
Passed*) or that it was never tried. That is information only: you can move a deployment to a version that was never
tried.

From a script: `POST /api/recipes/{name}/trials` ([reference](reference.md#trial-runs-through-the-api)).

## Move a deployment to another engine version

A deployment can move between a built-in engine and its copies made with [Try this version](#try-a-newer-version-of-an-engine),
for example from `vllm` (vLLM 0.35.0) to `vllm-0-36-0` and back. Its name, served model name, API keys and routes stay,
so clients see only the restart.

1. On the deployment's page choose **Edit** (admins and operators).
2. Under **Engine**, pick the version in **Engine version**: the built-in one and each copy of it that serves the model
   the same way. An engine without copies shows only itself, with a link to its page, where you can check for newer
   versions.
3. The form shows the new version's parameters. **What saving does** lists the engine change, the parameters the new
   version does not take (they are dropped), how the replicas restart, and on the right the new estimate (a copy can
   count memory differently). A version that does not fit now is refused like any other change.
4. **Save and restart**.

The replicas restart as for any change: with several, one at a time, so the model keeps answering. With one running
replica the model does not answer until the new one is ready, and the form says so before you save:

- about how long: its last start, from its events; else the middle value of the latest starts of the other
  deployments of this engine on this server; else a typical start for the engine (vLLM about two minutes on an A100,
  llama.cpp a few seconds);
- that a new engine version can take longer on its first start (it may compile first), and, when its image is not on
  the machine yet, that it is downloaded first ([download it ahead](#download-an-engine-ahead-of-time));
- how to avoid the gap: raise **Replicas** to 2 in the same change when there is room for two (the new replica
  starts first), or turn on automatic replicas; and, when the deployment's route has a cloud tier, that keys allowed
  to use the cloud are answered there meanwhile.

It only says so: saving does what it always did. Starting the new version beside the old one needs room for both on
the card, which a shared GPU often does not have, so Forgeyard does not do it for you.

To go back, choose the built-in engine again. The change is in the audit log as `deployment.changed`, with `recipe`
(from and to), both versions and the dropped parameters, and the deployment's events say *engine vllm →
vllm-0-36-0*. A deployment's page says when it runs a copy (*Runs a copy: vLLM 0.36.0 (based on vllm)*). When a
later Forgeyard release moves the built-in engine to the copy's version or past it, the copy's page says so: move the
deployments back, then delete the copy. Nothing moves by itself.

From a script: `PATCH /api/deployments/{id}` with `"recipe"` ([reference](reference.md#change-a-deployment-through-the-api)).

## Download an engine ahead of time

**Download to…** on an engine's page (a built-in engine or a copy) fetches only the engine to the machines you
choose: the image of the variant each machine would run, by its pinned digest, or its process program, checked
against its SHA-256. No model, and nothing is started. Admins and operators can do it. Use it to put a 9 GiB vLLM
image on a machine before you move a deployment there.

1. Open the engine's page (**Models**, the **Engines** tab, then the engine) and click **Download to…**.
2. Tick the machines. Each line says the variant it would get and whether it can: **fits**, **already here**,
   **downloading**, **offline**, **update the agent**, or **No variant**, with why, on a machine no variant of this
   engine runs on (vLLM on a machine without a supported card, for example).
3. Click **Download to N machines**.

The progress shows on the engine's page (in its machines table and under **Downloads of this engine**) and on each
machine's page, with **Cancel**. A machine set to fetch through the server gets the image that way
([Give an offline machine models through the server](#give-an-offline-machine-models-through-the-server)): a copy's
image comes through the server like a built-in's, by the ids recorded when it was made. Each request and cancel is in
the audit log (`engine.download_requested`, `engine.download_cancelled`), and deleting the engine ends its downloads
under way. The API is in [the reference](reference.md#download-a-model-ahead-through-the-api).

## Download a model before deploying it

**Download to…** puts a model, and by default its engine, into the model cache of the machines you
choose now, so a deployment there starts without waiting for the download. Nothing is started.
Admins and operators can do it.

1. Open **Models** (the **Catalog** tab), open the **⋯** menu on the model's row and click
   **Download to…**. Or open a machine's
   page and click **Download a model here…** above **Models in cache**, then pick the model.
2. Tick the machines. Each line says whether that machine can take it:
   - **fits**: how much it downloads, the free disk, and the engine it would fetch;
   - **already here**: the model (and the engine) is in that machine's cache;
   - **downloading**: a download of this model is already under way there;
   - **offline**, **no model cache**, **not enough disk** (the model plus a 1 GiB margin);
   - **update the agent**: an agent older than 1.4 cannot download ahead.
3. **Also the engine, for the recipe** is on by default. For the recipe you choose (the first one
   that serves the model, as on the deploy page), it fetches what that machine would run: the engine
   archive of a process variant, or the image of a container variant, pulled as a deployment pulls
   it. Untick it to download the model only.
4. Click **Download to N machines**.

The progress shows under the model's row in the catalog, on the model's page and on each machine's
page, with the same words and bar as a deployment's download. The catalog lists a download only while it
is under way, or for a day after it failed; the model's page keeps the latest one for each machine. A
finished one says when and how the model came (*Downloaded 9 d ago via the server*). Whether the engine image is on a machine is not part of that
line: it can be removed or replaced later, so the engine's page and the deploy page show it as it is now. **Cancel** stops it at once on that machine; what is on
disk is kept, and **Download to…** again goes on from there. A download on a machine that goes
offline waits and goes on when its agent is back. When it is done, the machine's **Models in cache**
lists the model, and placement prefers that machine for a deployment of it.

Each request and each cancel is in the audit log (`model.download_requested`,
`model.download_cancelled`). A single GGUF file from a URL has no published checksum: its SHA-256 is
recorded after its first complete download by a machine the server asked to download it (a replica placed there,
or a **Download to…**), and every later download must match it (`model.checksum_recorded`). The API is in [the reference](reference.md#download-a-model-ahead-through-the-api).

A machine that cannot reach Hugging Face or GitHub itself gets the files through the server: see the
next section, and [Run a machine without internet access](#run-a-machine-without-internet-access).

## Give an offline machine models through the server

A machine with no internet access of its own (behind a firewall, on a DNS filter, or reached only
through an SSH tunnel) can still download models, engine archives and pinned engine images: **the
server fetches them and
passes the bytes on**, storing nothing. The agent asks the server the way it already talks to it,
outbound, over HTTPS with the CA it pins and its machine credential, so it works through whatever
already carries the agent's connection (for example an `ssh -R 7860:…` tunnel). Nothing on the
machine or in the tunnel changes. For the whole path, from joining such a machine to a deployed model,
see [Run a machine without internet access](#run-a-machine-without-internet-access).

1. Open the machine's page (admins). On the **Settings** tab, set **Internet access for downloads**:
   - **Auto** (the default): downloads directly; once the source cannot be reached from that machine
     (the name does not resolve, the connection is refused, reset or times out, the network is
     unreachable), the rest of that download, and the next ones from that host for an hour, come
     through the server. An HTTP error (a missing file, a refused token) or a checksum mismatch never
     switches: the server would get the same answer.
   - **Always through the server**: for a machine that has no internet access at all. It never tries
     directly, so there is no wait for a failure first.
   - **Direct only**: never through the server.
2. Deploy, or use **Download to…**, as usual. The progress says *Downloading the model via the server:
   … of …* on the deployment's page, under the model in the Catalog, on the model's page and on the
   machine's page, and a finished download says *Downloaded … via the server* on the model's and the
   machine's pages. The **Download to…** dialog says *via the
   server* for a machine set to always use it.

What stays the same: the agent resumes a download from what is on disk after a break (the server
passes `Range` on to the source), retries, stops at once on **Cancel**, and checks every file as a
direct download does (the SHA-256 of large files, the git blob id of small ones, the pinned SHA-256
of engine archives, the recorded SHA-256 of a URL model). A file changed on the way is refused and
deleted, so the server is trusted with nothing it could not already do.

What is different:

- The server uses its own Hugging Face token (**Models → Sources**), or the deployment's own,
  for gated models. Set to **Always through the server**, the machine is never sent a token at all.
- The server's own rules for model sources apply: https and public addresses only (unless
  `MODEL_ALLOW_PRIVATE_HOSTS`), and URL models only from the allowed hosts.
- The server serves only what that machine is meant to download right now (its deployment's replicas
  and its **Download to…** requests); cancelling a download, or removing the deployment, closes it
  within seconds. At most two downloads per machine and four in all go through the server at a
  time; the others wait their turn.
- Every byte crosses the server's network twice (in from the source, out to the machine), so keep
  machines that can reach the internet on **Auto** or **Direct only**.
- Placement no longer avoids such a machine for a model it could not download itself: the
  deployment's page says *amd-01 could not reach huggingface.co just now; the model comes through
  the server*, or *amd-01 downloads the model and the engine through the server (its internet
  access setting)*.

**From another machine** (1.4.1). Before the server fetches a model file from the internet for such a
machine, it asks the machines that already have the model in their cache. One of them sends the file
to the server, outbound like everything its agent does (no machine opens a port, and nothing in a
tunnel changes), and the server passes it on, storing nothing. On a LAN that is faster than the
internet, and it spares the server's internet connection. There is no setting:

- **Which machines send**: any other machine whose agent is 1.4.1 or later and lists the model in its
  cache, whatever its own internet access (a machine with none can send too). Only files it downloaded
  and checked are sent, and only by the digest the server holds for them. A URL model comes from a
  machine only once its SHA-256 is recorded.
- **Which one**: a machine that has the very GGUF file first, then the one sending fewer files. One
  that does not have the file, already sends two, or does not start within 10 seconds is skipped for
  the next one, and then the internet is used, all before the machine that asked gets a byte. A
  machine that breaks off mid-file ends that answer short; the download resumes from what is on disk,
  and the server picks a source again.
- **Checks**: the machine that asked checks every file as always. The server also checks a whole file
  on its way and holds back its last piece until it matches: a machine whose copy does not match is
  not asked for that file for an hour, the audit log names it (`node.relay_copy_refused`), and the file
  starts over from elsewhere. Remove that model from the sending machine's cache and download it again.
- **What you see**: *Downloading the model via the server, from gpu-host: … of …*, *Downloaded … via the
  server, from gpu-host*, and in **Download to…** *via the server, from gpu-host* when a machine would
  send it.
- Only machines that get their files through the server use it (**Always through the server**, or
  **Auto** after the source could not be reached). A machine that reaches the internet keeps
  downloading directly.
- A gated model can reach a machine this way without any Hugging Face token being used, because another
  machine already has it. As before, the server decides what each machine gets.
- Engine archives keep coming from the internet through the server: agents delete an archive once it is
  unpacked, so no machine has one to send.

**Engine images** (container variants) come through the server too, when the recipe pins them by
digest, as every built-in recipe does:

- When the image is not on the machine, the agent pulls it as usual (**Auto**); a pull that cannot reach
  the registry (`lookup ghcr.io: no such host`, a timeout) switches to the server, and so do the next
  images from that registry for an hour. Set to **Always through the server**, it never tries the
  registry.
- The server reads the image's manifest **for that machine's platform** (amd64, arm64) by the digest
  Forgeyard recorded for it (`forgeyard/recipes/images.lock.json`), with an anonymous pull token from
  the registry, and serves that manifest, its config and each of its layers, by digest. It serves no
  digest that manifest does not name, and checks each whole layer on its way through.
- The agent checks every piece against its digest, keeps them in its model cache under
  `.partial/image-…` (a break resumes the layer it was in; **Remove partial downloads** clears them),
  builds an archive `docker load` and `podman load` both accept, loads it, gives it the recipe's tag,
  and runs it only when the loaded image matches the recorded ids, as for an image loaded by hand. Then
  it deletes the pieces.
- The progress says *Pulling the image via the server: 120 MiB of 300 MiB, 3 of 7 layers*, then *loading
  it*. Every layer crosses the server's network twice, like a model file.
- An image named by a tag only (a custom recipe's, or one you built) cannot come through the server:
  there is no recorded digest to check it against. Upload it, or copy it from another machine (next
  sections). Forgeyard's own vision image is pinned since 1.4.1 and comes through the server.

The machine's agent must be 1.4 or later; an older one downloads directly whatever the setting says,
and the setting tells you to update it (also when it relays models but not yet images). To send files to
other machines, an agent must be 1.4.1 or later; the machine that asks needs only 1.4.

## Upload an engine image to a machine

An admin can put an image on a machine from the console: an image that cannot come through the server
(a custom recipe's image named by a tag only, an image you built yourself), or one the machine would
take a long time to pull.

1. On a machine that has the image (or can pull it), save it to a file:

   ```bash
   sudo docker save ghcr.io/example/engine:1.2 | gzip > engine.tar.gz
   ```

   `podman save` works too. For a pinned image, pull it by its digest and tag it first, as in
   [Offline machines](#offline-machines), so the file holds exactly that image under the recipe's tag.
2. Open the target machine's page → **Engine images** → **Upload an image**, choose the file, and
   **Upload**. The dialog shows how much has been sent, then *Loading it into …'s container engine*.
3. When it is loaded, the dialog lists each image the file held: its tags, its id, and which recipe's
   image it is. *The pinned image of llama-cpp (vulkan), checked by its recorded ids*: deployments
   there use it with no pull. *Named as the image of …*: a recipe that names it by a tag only uses it
   as it is. *Not the image of any recipe*: a custom recipe can name it by its tag.

The file goes from your browser through the server straight into the agent, which streams it into
`docker load` (or `podman load`) as it arrives: the server keeps only a small buffer, and the machine
needs no other route to your computer. The container engine checks each layer as it loads it; a file
that breaks off is never loaded. One upload at a time per machine, two in all; the largest file is
`IMAGE_UPLOAD_MAX_GB` (64 GiB unless set). The machine's agent must be 1.4 or later, with a container
engine, and online. Every upload, and why one failed, is in the audit log (`node.image_uploaded`).

To copy an image another machine already has, no file is needed: see the next section.

## Copy an engine image from another machine

An admin can copy an image one machine's container engine has to another machine, through the server
(1.4.1): a custom recipe's image named by a tag only, an image you built on one machine, or an image a
machine without registry access needs. Nothing is copied automatically.

1. Open the target machine's page → **Engine images** → **Copy from another machine**.
2. Choose the machine to copy **From**. Its agent lists the images in its engine: each with its tags, id,
   size and platform, and which recipe's image it is. The dialog shows the images a recipe names (1.4.2);
   tick **Show all images** for the others, such as other people's images on a shared machine.
3. Pick one and **Copy**. The other machine runs `docker save` (or `podman save`) on it, under its own
   tags, and sends it to the server, which passes it straight into the target's `docker load`, keeping
   only a small buffer. When it is loaded, the dialog lists what was loaded, which recipe's image it is,
   and *The same image as on gpu-host (same content id)*: what was loaded is what the other machine has.

What to know:

- **Trust**: an image named by a tag only has no recorded ids, so the target runs whatever the other
  machine has under that tag. Copy only from a machine you trust. A pinned image is still checked by its
  recorded ids before it runs.
- A `docker save` stream has no size ahead and cannot resume: a copy that breaks off starts again from
  the beginning, and the target loads nothing from a broken one. The dialog says so and what the other
  machine says, for example *The copy broke off after 131072 bytes: gpu-host stopped sending, so nothing was
  loaded on gpu-01. gpu-host says: docker save failed: …*: fix that on that machine, then copy again.
- The limits are the upload's: one copy or upload at a time per target machine, two in all, at most
  `IMAGE_UPLOAD_MAX_GB`; and one copy at a time from each machine.
- The machine copied from needs an agent of 1.4.1 or later with a container engine; the target, 1.4 or
  later with one. Both must be online. Every copy, and why one failed, is in the audit log
  (`node.image_copied`, with both machines and the ids loaded).

## Free disk space on a machine

A machine's page lists **Models in cache**: what its agent has downloaded, with sizes. Each Hugging
Face revision is a row; a revision with several GGUF files has a row for each file under it. Single
GGUF files from a URL and the engine archives of process engines are listed too. Above the list are
how much the cache takes on that disk and how much of the disk is free.

- **Remove** deletes one entry from that machine. Admins and operators can do it. It is refused
  while a deployment there uses the model, and the row says which deployment: stop it first. Files
  that another revision of the same repository shares stay, as `hf cache rm` does. The next
  deployment that needs the model there downloads it again.
- **Remove partial downloads** deletes what unfinished downloads left behind. A download resumes from
  those files, so remove them only when you do not want that download back. It is refused while a
  download runs on that machine.
- An agent older than 1.4 lists its models without sizes and cannot remove them. Update the agent.

Each removal is in the audit log as `model.cache_removed`, with what was removed and how much was
freed. The API is in [the reference](reference.md#a-machines-model-cache-through-the-api).

### Engine images

Engine images take disk space too, and old ones pile up when recipes move to newer images. The machine's
page lists them under **Engine images** (1.4.2): each image a recipe names, as its agent lists it now (a
pinned image recognised by its recorded ids, an image a recipe names by a tag only by that tag), with its
size, the recipes that name it, and the deployments on that machine that use it. Above the list is the free
space where the engine keeps its images, when the agent can see that directory (an agent in a container
usually cannot). The engine's other images are only counted: no recipe names them, so they are not
Forgeyard's.

- **Remove** (admins) deletes one image from that machine. The row asks first, then the agent runs
  `docker rmi` (or `podman rmi`) on it, never with `-f`. When it is done, the console says how much was
  freed: up to the image's size, since layers another image shares stay, and the free space after when the
  agent can see the engine's disk. A deployment that needs the image again pulls it (or gets it through
  the server, or you load it again).
- It is refused, and the row says why, while a deployment on that machine uses the image (stop it first),
  for the image the agent itself runs from, and while any container of the engine uses it, even one
  Forgeyard did not start (the engine keeps such an image; the message names the container).
- It is never offered for an image no recipe names.
- The agent removes only an image of its own listing, by its id: the server never names an image for it to
  delete. An image with several tags is removed by those tags.
- An agent older than 1.4.2 lists the images but cannot remove them. Update the agent.

Each removal the agent was asked for is in the audit log as `node.image_removed`, with the image, its
tags, the recipes that name it, and how much was freed or why it was not removed. The API is in
[the reference](reference.md#a-machines-engine-images-through-the-api).

## Move a model cache

For example from `/srv/forgeyard-models` to a bigger disk at `/data/forgeyard-models`:

1. Stop the deployments that run on this machine (each deployment's page → **Stop**).
2. Stop the agent and copy the cache (it uses relative links, so a copy works):

   ```bash
   sudo systemctl stop forgeyard-agent
   sudo rsync -a /srv/forgeyard-models/ /data/forgeyard-models/
   ```

3. In `/etc/forgeyard/agent.toml`, under `[models]`, set `cache = "/data/forgeyard-models"`, then:

   ```bash
   sudo forgeyard agent config --get models.cache
   sudo systemctl start forgeyard-agent
   ```

4. Start the deployments again. They start in seconds: nothing is downloaded again.
5. When everything runs, delete the old folder.

With Docker, change both sides of the cache volume (`-v /data/forgeyard-models:/data/forgeyard-models`)
and `FORGEYARD_MODEL_CACHE`, then recreate the container.

## Rotate keys

- **An API key**: create a new key on **API keys**, put it in your program, then **Revoke** the old
  one. A revoked key stops working on the next request.
- **A machine's credential**: revoke the machine, create a join command, and join again on the
  machine with `--rejoin`:

  ```bash
  sudo forgeyard agent join --rejoin --join-token fyj_…
  sudo systemctl restart forgeyard-agent
  ```

  It becomes a new machine on the page; remove the old entry.
- **The CA**: only when it must change (its key leaked, or you move to your own certificate).
  Every device trusts the new one again, and every agent runs `forgeyard agent trust` with the new
  fingerprint (shown on **Trust this server** for admins).
- **`secret.key`** cannot be rotated in place yet. Protect it like a password (mode 0600, apart from
  database backups).

## Revoke a machine

1. Stop or move what runs there: deployments placed only on that machine have nowhere to go.
2. **Machines** → the machine → **Revoke**. Its credential stops working, its agent is disconnected
   and exits (the installed service does not restart it), and its replicas are taken off the
   gateway.
3. **Remove** takes it off the list. Deployments pinned to it (a machine chosen when deploying) are placed
   automatically from then on, with their GPU choice dropped: the question names them before you confirm,
   and each one's events and the audit record (`machine.removed`, `unpinned`) say so (1.7.3). To bring the
   machine back, join it again with a new token (`forgeyard agent join --rejoin --join-token fyj_…`).

Models still running on a revoked machine are not stopped by the server, which can no longer
reach the agent. Stop them on the machine: `docker ps --filter label=forgeyard.agent` lists the
containers.

## Refuse bearer credentials

Since 1.7.1 a machine proves who it is with a key pair: the agent keeps the private key in its state directory
(`identity.key`, mode 0600) and the server keeps only the public key. At every connection the agent signs a one-time
challenge from the server, so nothing it sends can be used again or at another server. Agents older than 1.7.1 use a
**bearer credential** instead (`credential.json`): anyone who copies that file can act as the machine.

1. Update every agent to 1.7.1 or later (**Machines** → the machine → **Update the agent**). The first time an updated agent
   connects, it registers its public key and the server forgets its bearer credential: a copy of the old
   `credential.json` no longer works. A machine that joins with a join token gets a key pair and never a credential.
   The agent signs for the host name in its `--server`, and the server checks it against the `Host` header it
   receives. A reverse proxy in front of the server must keep that header (nginx: `proxy_set_header Host
   $http_host;`, Traefik: `passHostHeader`, the default). If it does not, the server does not register the key: the
   machine keeps its credential and stays online, and Setup health names both host names.
2. Open **Get started** → **Setup health**. Each machine that still uses a bearer credential is listed there (and on
   the **Machines** page). Agents that are not updated keep working with their credential meanwhile.
3. When none is left, set `AGENT_KEY_REQUIRED=true` in the server's `.env` and restart it. From then on the server
   refuses every bearer credential, and a join token works only for an agent that sends a public key. A machine that
   still had a credential cannot connect: update its agent and join it again
   (`forgeyard agent join --rejoin --join-token fyj_…`).

The private key is a file: a copy of the whole state directory (a backup, a disk image) still carries the machine's
identity. Keep the state directory out of shared images, and revoke a machine whose state directory was copied.

## Uninstall the agent

On the machine, the same command as the install, with `--uninstall` instead of `--join`:

```bash
curl -fsS --cacert forgeyard-ca.pem https://192.168.1.20:7860/install.sh | sudo sh -s -- --uninstall
```

It stops and removes the service and `/opt/forgeyard`, and keeps `/etc/forgeyard/agent.toml`, the
credential and the model cache, so installing again brings the same machine back. Add `--purge` to
delete the settings and the credential as well (then remove the machine on the **Machines** page).
The model cache and the `forgeyard-run` account are never deleted: remove them yourself if you want.

By hand, without the server:

```bash
sudo systemctl disable --now forgeyard-agent
sudo rm -f /etc/systemd/system/forgeyard-agent.service /usr/local/bin/forgeyard
sudo rm -rf /opt/forgeyard
```
