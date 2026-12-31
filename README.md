# Forgeyard

[![Licence: Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue)](LICENSE)
[![CI](https://github.com/xianhong1208/forgeyard/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/xianhong1208/forgeyard/actions/workflows/ci.yml?query=branch%3Adev)
[![Latest release](https://img.shields.io/github/v/release/xianhong1208/forgeyard)](https://github.com/xianhong1208/forgeyard/releases/latest)
[![Docker Hub pulls](https://img.shields.io/docker/pulls/tonyhuang1101/forgeyard)](https://hub.docker.com/r/tonyhuang1101/forgeyard)

Run AI models on your own NVIDIA, AMD and CPU machines, behind one OpenAI-compatible API.

An agent on each machine reports its hardware. You deploy models from a catalog, Forgeyard places
them where they fit, and every program calls them at `/v1` with an API key.

**[Guide](docs/guide/README.md)** · **[繁體中文](README.zh-TW.md)** · **[Roadmap](ROADMAP.md)** ·
**[Changelog](CHANGELOG.md)**

The project website's source is in [`site/`](site/index.html): one static page in English and Traditional Chinese.

![The Serving page: four deployments on one CPU machine, grouped by kind (chat, multimodal chat, text to speech, images), each ready and answering at its /v1 path](docs/images/console-serving.png)

## ✨ Key features

- **NVIDIA, AMD and CPU machines in one place.** Each machine runs models on the cards you allow; AMD runs ROCm or
  Vulkan builds. Machines without internet get models and engine images through the server.
- **Memory estimates before you deploy.** See what one copy needs and where it fits, share a GPU between small
  models, and let idle models sleep and give their memory back.
- **One OpenAI-compatible API.** Chat, tool calling, embeddings and rerank, speech, images, video and vision at
  `/v1`, plus Anthropic's Messages API and OpenAI's Responses and Batch APIs.
- **Fine-tuning on your machines.** LoRA and QLoRA jobs from a chat dataset on NVIDIA, AMD or CPU machines; the
  adapter lands in the catalog and a deployment of the base serves it. Deployments come first: a job stops for one and
  resumes from its checkpoint. A failed job can be retried from its last checkpoint, kept 7 days by default. A training
window keeps jobs to the hours you choose, such as nights. The console's
  Fine-tuning page uploads datasets, starts jobs, draws each job's training curves as it trains (loss, token accuracy,
  perplexity, learning rate, gradient norm), its GPU memory and utilisation over time, tokens per second and the time
  left, and compares 2 to 8 jobs: their curves overlaid and their settings side by side.
- **Keys, limits and usage.** API keys with per-key limits, teams, usage and cost charts, GPU hours, a request log and
  Prometheus metrics.
- **Local first, cloud when needed.** Requests spill to OpenAI, Anthropic, Gemini, Azure or OpenRouter only when local
  replicas are busy or down, for keys whose cloud setting allows it, within cloud budgets.
- **Secure by default.** HTTPS from the server's own CA, encrypted secrets, two-factor sign-in, single sign-on
  (OpenID Connect) and machines that run only the images they allow.
- **Operations built in.** Automatic replicas, failover, alerts to Discord, Slack, Microsoft Teams, e-mail and more,
  and daily encrypted backups.

Every feature, with the version that added it: [Features](docs/features.md). What changed in each release:
[CHANGELOG.md](CHANGELOG.md).

## 🚀 Installation

### One host, with Docker

The server and an agent for the same Linux host, joined automatically (CPU, NVIDIA or AMD):

```bash
mkdir forgeyard && cd forgeyard
curl -fsSLO https://raw.githubusercontent.com/xianhong1208/forgeyard/v1.8.1/compose/compose.yaml
curl -fsSLO https://raw.githubusercontent.com/xianhong1208/forgeyard/v1.8.1/compose/install.sh
sudo sh install.sh
```

It prints the console's address and the setup token: [On one host, with Docker](docs/guide/quick-start.md#on-one-host-with-docker).
For a server and separate machines, read on.

### The server

It needs no GPU. With Docker (linux/amd64 and linux/arm64, nothing to build):

```bash
sudo docker run -d --name forgeyard --restart always --hostname forgeyard \
  -p 7860:7860 \
  -v forgeyard-data:/data \
  -e PUBLIC_URL=https://192.168.1.20:7860 \
  docker.io/tonyhuang1101/forgeyard:1.7.2
sudo docker logs forgeyard
```

Use your server's address instead of `192.168.1.20`. The log shows a one-time setup token for
`https://192.168.1.20:7860/setup`. The server speaks HTTPS from its own certificate authority and
keeps everything in the `forgeyard-data` volume. To run it from source instead:
[Install the server](docs/guide/quick-start.md#1-install-the-server) in the quick start.

### An agent, on each machine that runs models

**Machines → Add a machine** writes the command. The one-line install checks the server's CA
against its fingerprint, then installs the agent of the server's version as a systemd service:

```bash
curl -fsSk https://192.168.1.20:7860/api/tls/ca.pem -o forgeyard-ca.pem && \
  sed '/-----/d' forgeyard-ca.pem | base64 -d > forgeyard-ca.der && \
  echo "3f9a…  forgeyard-ca.der" | sha256sum -c && \
  curl -fsS --cacert forgeyard-ca.pem https://192.168.1.20:7860/install.sh | \
  sudo sh -s -- --join fyj_… --ca-fingerprint sha256:3f9a…
```

Or the agent image, from the **Docker** tab ([Run the agent in Docker](docs/guide/how-to.md#run-the-agent-in-docker)).

The join token works once, within 15 minutes. AMD, CPU-only and Windows machines:
[Add an AMD machine](docs/guide/how-to.md#add-an-amd-machine),
[Add a CPU-only machine](docs/guide/how-to.md#add-a-cpu-only-machine),
[Add a Windows machine (WSL2)](docs/guide/how-to.md#add-a-windows-machine-wsl2) (not verified on real hardware yet).

## Quick start

1. Open `https://192.168.1.20:7860/setup`, enter the setup token and create the owner. Then open
   **Trust this server** and install the CA on your device.
2. **Machines → Add a machine**, and run the command on the machine. It shows up within seconds.
3. **Models → Add a model**, pick a recommended model (for a CPU:
   *Qwen3 1.7B (GGUF, for the CPU)*), then **Deploy it** with the name `qwen`.
4. **API keys → New key**. On the computer that calls the model, get the CA file and the SDK:

   ```bash
   export FORGEYARD_API_KEY=fyk_…
   curl -fsSk https://192.168.1.20:7860/api/tls/ca.pem -o forgeyard-ca.pem
   pip install openai
   ```

5. Call it with the official OpenAI SDK:

   ```python
   import os
   import ssl

   from openai import DefaultHttpxClient, OpenAI

   ca = ssl.create_default_context(cafile="forgeyard-ca.pem")
   client = OpenAI(base_url="https://192.168.1.20:7860/v1", api_key=os.environ["FORGEYARD_API_KEY"],
                   http_client=DefaultHttpxClient(verify=ca))
   reply = client.chat.completions.create(
       model="qwen",
       messages=[{"role": "user", "content": "Say hello in five words. /no_think"}],
       max_tokens=100,
   )
   print(reply.choices[0].message.content)
   ```

The [quick start in the guide](docs/guide/quick-start.md) goes through each step, with what it
prints and how to check the CA's fingerprint.

## Deployment options

| Option | How |
|---|---|
| **Docker** | The server and the agent are on Docker Hub as `tonyhuang1101/forgeyard` and `tonyhuang1101/forgeyard-agent`, one tag per release: [Run the server in Docker](docs/guide/how-to.md#run-the-server-in-docker), [Run the agent in Docker](docs/guide/how-to.md#run-the-agent-in-docker) |
| **systemd** | The one-line install sets up the agent as the service `forgeyard-agent`. The server from source runs as a service too: [Run the server as a service](docs/guide/how-to.md#run-the-server-as-a-service) |
| **Behind a reverse proxy** | nginx or Caddy handles HTTPS, and the server runs with `TLS=off` on `127.0.0.1`: [Use your own certificate or a reverse proxy](docs/guide/how-to.md#use-your-own-certificate-or-a-reverse-proxy) |

Upgrades, backups and moving a model cache: [How-to](docs/guide/how-to.md#upgrade-the-server-and-the-agents).

## 📚 Documentation

The **[guide](docs/guide/README.md)** ([繁體中文](docs/guide/zh-TW/README.md)) is also served by
Forgeyard itself at `/guide`:

| Page | What it covers |
|---|---|
| [Quick start](docs/guide/quick-start.md) | from nothing to your first `/v1` call: one host with Docker, or a server and separate machines |
| [Concepts](docs/guide/concepts.md) | machines and agents, GPU access, models, engines and estimates, deployments and the gateway, keys, roles |
| [How-to](docs/guide/how-to.md) | AMD and CPU-only machines, the server and the agent in Docker, shared GPUs, your own certificate, upgrades, backups |
| [Cloud providers](docs/guide/cloud-providers.md) | OpenAI, Anthropic, Gemini, Azure, OpenRouter or your own server behind `/v1`; when a request spills; which keys may use the cloud |
| [Troubleshooting](docs/guide/troubleshooting.md) | problems seen on real machines, with their fix |
| [Reference](docs/guide/reference.md) | every server and agent setting, the command line, files and ports |

Also:

- [Design notes](docs/design.md): how each part works, in detail.
- [HTTPS and trust](docs/https-and-trust.md): the certificate authority, agents' fingerprints,
  stored secrets, and
  [upgrading agents that joined 1.0 over plain HTTP](docs/https-and-trust.md#upgrading-from-10-agents-that-joined-over-plain-http).
- [Development](docs/development.md): build, test, and find your way around the code.
- [Verified hardware](docs/verified-hardware.md): the machines each release is accepted on, and the results.

## Tested on

Every release is checked on real machines before it is tagged, not only in CI: NVIDIA A100, AMD Strix Halo (ROCm and
Vulkan), AMD Instinct MI210 and CPU-only x86-64. [Verified hardware](docs/verified-hardware.md) lists what ran on each
and every release's pass counts.

## 🤝 Contributing

Bug reports, ideas and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md), and
[docs/development.md](docs/development.md) to build and test it. Report a vulnerability privately,
as [SECURITY.md](SECURITY.md) explains; it also says what Forgeyard assumes about the network and
the people using it, and how to verify an image's signature and read its SBOM.

## 📄 Licence

[Apache License 2.0](LICENSE).
