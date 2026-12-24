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

![The Serving page: four deployments on one CPU machine, grouped by kind (chat, multimodal chat, text to speech, images), each ready and answering at its /v1 path](docs/images/console-serving.png)

## ✨ Key features

- **One control plane for NVIDIA, AMD and CPU machines.** Each machine runs model replicas on the
  cards you allow; AMD cards run ROCm or Vulkan builds. Each machine's page maps every card's memory
  to the models that hold it, and lists the models in its
  cache and its engine images with their sizes, to remove the ones no deployment there uses. **Download to…** puts a model
  and its engine on chosen machines before you deploy it, with progress. A machine that cannot reach
  Hugging Face, GitHub or the image registry gets the files and pinned engine images through the server,
  which passes them on and stores nothing, and model files from another machine's cache when one has
  them; admins can also upload an image file to a machine, or copy an image from another machine.
  An agent older than the server says so, and its machine's page shows the exact command that updates it.
- **Memory estimates before you deploy.** Forgeyard reads a model's details without downloading it,
  shows the memory one copy needs and where it fits, and lets small models share a GPU. A model used now
  and then can sleep when idle and give its memory back (1.5.0): the next request wakes it and waits for it.
- **A page per model and per engine.** A catalog model's page shows which machines have it cached and
  where a copy fits now, its deployments, engines and files; an engine's page shows its variants and which
  machines already have its image or program. An admin can check whether the built-in engines have newer
  stable versions upstream (1.5.2): each newer version lists the variants that have an image of it, its
  release notes, and the flags this engine passes that those notes mention. **Try this version** makes a
  custom copy pinned to that version by digest (signatures verified where the project publishes them, such
  as llama.cpp's), whose images come through the server and run offline like the built-in's; the built-in
  engine itself does not change. A deployment moves to the copy, and back, from its Edit page, keeping its name,
  keys and routes; **Download to…** on an engine's page fetches only its image or program to chosen machines
  first. **Try it out** deploys a model with a version for a few minutes, isolated from keys and usage, checks that
  it starts, its measured memory against the estimate, its answers and latency against the built-in engine, and
  removes it again; the results stay on the engine's page.
- **An OpenAI-compatible gateway.** Every deployment answers at `/v1`, with API keys, per-key limits,
  usage and cost per key, model and person (charted by day, week and month), and failover between
  replicas. Prometheus metrics at `/metrics`. A machine that stays offline has its replicas placed
  again on machines that fit. Each start of a model is timed, part by part (model files, image,
  engine), and a starting replica is checked every second, so it serves as soon as it is ready.
  With automatic replicas (1.5.0) a deployment adds a replica when the gateway sees it busy, where
  one fits, and drains one after quiet minutes.
- **Tool calling and reasoning (1.6.7).** Chat requests with `tools` get `tool_calls` from the recommended chat
  models on vLLM and llama.cpp: vLLM starts each model with the tool-call parser of its family (Qwen3, Qwen3-VL,
  gpt-oss, Gemma 4, Llama 3.x), chosen from its `config.json`, and the thinking of Qwen3 and Gemma 4 comes in
  `reasoning`, apart from the answer. A model that cannot call tools gets a clear 400 `tools_not_supported`
  ([how](docs/guide/how-to.md#use-tool-calling-and-reasoning)).
- **Anthropic's Messages API (1.6.7).** `POST /v1/messages` and `/v1/messages/count_tokens` reach the same chat
  models on vLLM and llama.cpp, which answer them themselves, and Anthropic providers, reached at Anthropic's own
  Messages API (prompt caching and thinking kept, cache tokens priced); the key may come as `x-api-key`, and errors
  have Anthropic's shape ([how](docs/guide/how-to.md#use-the-anthropic-messages-api)).
- **OpenAI's Responses API (1.6.7).** `POST /v1/responses` reaches the same chat models on vLLM and llama.cpp, which
  answer it themselves, and OpenAI and Azure OpenAI providers, reached at their own Responses API (cached and
  reasoning tokens priced). Forgeyard stores nothing, and tells providers not to (`store: false`): clients send the whole conversation each time, and
  `previous_response_id` gets a clear 400 ([how](docs/guide/how-to.md#use-the-responses-api)).
- **Connect a tool (1.6.7).** Settings for Open WebUI, Continue, Cline and Roo Code, n8n, LangChain, LlamaIndex and the
  OpenAI Agents SDK, Codex CLI, Claude Code and Aider: a guide page, and a panel on **API keys** that fills them with
  the server's address and a model, with the CA file and a warning when the model's context is too small for the tool
  ([guide](docs/guide/connect-a-tool.md)). For coding agents the recommended list has Qwen3-Coder 30B-A3B, for vLLM
  (bf16 or FP8, with Qwen's own tool-call parser) and llama.cpp (4-bit GGUF).
- **Single-host install (1.6.7).** On one Linux host with Docker, `sudo sh install.sh` next to `compose/compose.yaml`
  starts the server and an agent for that machine, joined with a one-time token from a generated `.env`, with HTTPS
  from the server's own CA, and prints the setup link ([quick start](docs/guide/quick-start.md#on-one-host-with-docker)).
- **Batches on spare slots (1.6.6).** OpenAI's Batch API (`/v1/files`, `/v1/batches`) works with the official SDKs:
  a batch's lines run on local deployments only, on the slots live requests leave free, and back off while live
  requests wait. An admin can let batches start only at night (a run window on its own time zone) and cap them per
  deployment. The **Batches** page shows each batch's progress, rate and estimated end, and when a batch waits for the run
  window, when the window opens; only the person whose key made
  a batch downloads its results ([how](docs/guide/how-to.md#send-a-batch)).
- **Local first, cloud when needed.** A request spills to OpenAI, Anthropic, Gemini, Azure or
  OpenRouter only when local replicas are busy or down, only for keys allowed to, within monthly
  budgets.
- **GPUs used only while needed (1.5.0).** A deployment can sleep when nobody calls it and give its
  memory back; the next request wakes it and waits for the answer (or goes to the cloud meanwhile, when
  the key may), and a model that cannot wake says why at once.
- **More than chat.** Images, audio and video in chat, embeddings and rerank, text classification at
  `/v1/classify` (1.4.4), speech to text, text to speech, image generation, image edits at `/v1/images/edits`
  (1.5.5: FLUX.2 [klein], Qwen-Image-Edit; input images checked and fetched by the gateway), video generation as
  jobs (1.5.5: also from a start image, `input_reference`, with Wan2.2-TI2V-5B), and
  vision models: object detection (1.4.4: also detectors that find what you name), segmentation, depth and
  (1.4.4) image classification at `/v1/vision/…`, deployed like any other model.
- **LoRA adapters (1.7.2).** Add a PEFT LoRA adapter from Hugging Face to the catalog for the model it was
  trained on (checked against its `adapter_config.json`), then choose it when you deploy that model with vLLM. Each
  adapter answers under its own model name on the same replicas, with its own key allowlists and usage rows; the
  estimate adds vLLM's adapter slots.
- **Search images by text, classify without training (1.5.4).** Forgeyard's own transformers engine runs on any
  CPU: image embeddings with CLIP, SigLIP 2 or DINOv2 at `/v1/embeddings` (images beside texts, a text finds
  pictures; images never go to a cloud provider), and text classifiers with fixed labels or zero-shot ones that
  choose among the labels each request names, Chinese included. The Playground shows a similarity table and
  the labels as chips; each model's page shows the languages it reads.
- **HTTPS out of the box.** The server makes its own certificate authority, agents pin its
  fingerprint when they join, and stored secrets are encrypted. Admins download the key and the CA
  as one passphrase-encrypted backup file from the console (1.4.2). From 1.4.5 the gateway reaches every replica
  over TLS too, with a certificate the CA signs for that machine (its key never leaves it).
- **Two-factor sign-in (1.6.0).** Anyone can add an authenticator app (Google Authenticator, Microsoft
  Authenticator, 1Password, Aegis and the like) in My account; signing in then asks for its 6-digit code too, with
  10 single-use recovery codes for a lost phone. Admins can require it of admins or of everyone, with a grace period
  after which people can only add it; API keys keep working. Admins see who has it, Setup health names admins
  without it, an admin can reset it for someone who lost both, and `forgeyard users reset-mfa` (and, for a lost password,
  `forgeyard users password-link`) on the server host is the owner's way back in.
- **Single sign-on (1.6.0).** People sign in through your OpenID Connect identity provider (Keycloak, Authentik,
  Microsoft Entra ID, Google) next to their password. Accounts are found by the provider's issuer and subject, never
  by e-mail; someone new waits for an admin's approval, or gets an account at once from allowed e-mail domains; an
  existing account is linked by its owner; one claim can set the role. The provider does its own two-factor sign-in.
  API keys keep working until an admin disables the account.
- **Teams (1.6.1).** A team shares API keys, deployments and a monthly cloud budget. A team key belongs to the team:
  its requests count to the team, and it keeps working when the person who made it leaves. The team's managers add
  members, make its keys, see its usage and stop, start and change its deployments without being operators. Without
  a team, keys and deployments work as before ([how](docs/guide/how-to.md#share-models-with-a-team)).
- **Machines belong to teams (1.7.1).** Admins put machines in teams. Operator is a team role: a team's operators see
  its machines and the shared pool (the machines in no team) and deploy, stop, start, change and delete the team's
  deployments, which place only on the team's machines once it has any. Only admins see machine addresses; people
  who are not operators see no machine.
- **Machines that run only the images they allow (1.7.1).** A machine's own agent settings can list the images it
  runs (`allowed_images`: `docker.io/vllm/*`, `sha256:…`); the server cannot change the list, and the agent refuses
  any other image, a process workload, or an uploaded image file whose digest is not listed. The machine page shows
  the limits, and deployments skip a machine that would refuse them
  ([how](docs/guide/how-to.md#limit-what-a-machine-runs)).
- **Each replica's own GPU memory (1.7.2).** The agent reads what a replica's own processes hold on its GPUs (NVIDIA,
  through NVML, with every heartbeat), and the deployment page shows it, with its peak, against the estimate. On a
  card shared with other work this is the number to trust; the card's used memory moves with the other tenants. An
  agent before 1.7.2 or a card that cannot report it shows "not measured" and why
  ([reference](docs/guide/reference.md#change-a-deployment-through-the-api)).
- **GPU hours (1.6.1).** How much GPU time each deployment, team, machine and GPU model held, counted from the
  moment an engine starts until its cards are free again (not while it downloads or sleeps), with the busy share
  beside it. A shared card counts the reservation's share of it. On **Usage** → **GPU hours**, on a deployment's page
  and in `/metrics` ([how](docs/guide/how-to.md#see-who-holds-the-gpus)).
- **A request log (1.6.3).** One row for each gateway request, kept 7 days: which key, team and person, which model,
  the machine and replica or the provider that answered, the tier and why it spilled, the status and Forgeyard's own
  error code, tokens and timings. Every `/v1` answer carries an `X-Request-Id` that finds its row. Metadata only: never
  the prompt, the output, headers or error text, and the client's address only if an admin turns it on. Who sees which
  rows follows Usage, and requests never wait for the log. **Usage → Request log** finds one request by its id, filters by key,
  model, deployment, machine or error, and downloads the rows as CSV or JSON lines
  ([what it records](docs/guide/concepts.md#the-request-log), [find a request](docs/guide/how-to.md#find-a-request)).
- **Notifications (1.6.4).** Admins add channels on **Notifications** (account menu): Discord, Slack, Microsoft
  Teams, Telegram, LINE, e-mail over SMTP, a signed webhook, ntfy and PagerDuty, as many as needed, each in English
  or Traditional Chinese. Their webhook URLs, tokens and passwords are stored encrypted and never shown again, logged
  or audited. **Send a test** checks a channel at once; failures are retried with backoff for 24 hours, each channel
  stays under its service's rate limit, and **Sent** keeps 30 days of what went out
  ([how to set up each one](docs/guide/notifications.md)). Alerts fire and resolve on their own: machines offline,
  GPUs lost, too hot or failing (ECC and Xid errors, 1.6.9), deployments failing or waiting for room, a full model
  cache, budgets at 80 % and 100 %, error rates, Setup health errors. Errors repeat daily, messages within 30 seconds are grouped, and each alert can
  be muted and each channel given quiet hours (**Events** tab; [the kinds and their defaults](docs/guide/notifications.md#alerts)).
  A heartbeat ping to an outside check (healthchecks.io, Uptime Kuma) tells you when the server itself is down
  ([how](docs/guide/notifications.md#when-the-server-itself-is-down)), and an open console says when Forgeyard was
  updated and offers to reload. A copy of a server's data (a restored backup, a test server) started with
  `FORGEYARD_NOTIFY=off` sends nothing to the real channels or monitor
  ([copies of a server](docs/guide/notifications.md#copies-of-a-server)).
- **Backups and upgrade checks (1.7.0).** Once an admin sets a backup passphrase on **Backups**, the server makes an
  encrypted archive every day at 03:00 and keeps 7: a consistent copy of the database taken while it runs, the secret
  key, the CA and the batch files. `forgeyard restore` refuses an archive from a newer version, a changed file or a
  data folder in use; the first start after it signs everyone out and asks an admin to review keys and machines, and
  `--copy` keeps a copy from sending notifications. A missing `tls/` folder stops the server instead of making a new
  CA. `forgeyard check-upgrade` lists what the next version's start will change (each migration's effect, agents to
  update) before you run it ([how](docs/guide/how-to.md#back-up-and-restore)).
- **Machines without internet.** Engine images carried over as files run the built-in recipes as
  they are; the agent checks a loaded image against the pinned one before it runs it. Placement
  prefers machines that already have the model and engine, avoids one that could not reach Hugging
  Face, GitHub or a registry, and moves a replica stuck on such a download to a machine that can.
- **Server and GPUs on different networks (1.7.0).** A server in the cloud or behind Cloudflare reaches GPU
  machines behind NAT without a VPN: when it cannot connect to a replica, the gateway sends the request over a
  connection the machine's agent opens, and the machine's key guard still checks the replica's key. Behind a proxy
  with its own certificate, join commands leave out the CA fingerprint by themselves, so agents join through it.
- **Choose the GPUs of a deployment (1.7.0).** With one machine named, the deploy form offers **Automatic** or some
  of that machine's allowed cards, kept by UUID; the replicas use only those and wait with the reason when they do not
  fit ([how](docs/guide/how-to.md#run-a-deployment-on-chosen-gpus)).

## What's new in 1.7

1.7.0 lets a server reach machines it cannot connect to. When the server cannot connect to a replica (a server in the
cloud or behind Cloudflare, GPU machines behind NAT), the gateway sends its requests over a connection the machine's
agent opens, with no VPN ([how](docs/guide/how-to.md#run-the-server-and-the-gpus-on-different-networks)). The server
**backs up its own data** every day once an admin sets a passphrase on **Backups**, `forgeyard restore` brings it
back, and `forgeyard check-upgrade` says what an upgrade will change
([how](docs/guide/how-to.md#back-up-and-restore)). Replica containers no longer share the container engine's default
network, and a deployment can be held to chosen GPUs. Four migrations run on start; keep `data/tls/` with the
database, and update the agents after the server ([release notes](CHANGELOG.md#170--2026-12-21)).

## What's new in 1.6

1.6.0 adds **two-factor sign-in** and **single sign-on**. Anyone can add an authenticator app in **My account**;
signing in then asks for its 6-digit code too, and 10 recovery codes cover a lost phone. Admins can require it of
admins or of everyone, with a grace period; API keys are not affected
([how](docs/guide/how-to.md#turn-on-two-factor-sign-in)). People can also sign in through one OpenID Connect
identity provider (Keycloak, Authentik, Entra ID, Google) next to their password: someone new waits for an admin's
approval by default, an existing account is linked by its owner, and one claim can set the role
([how](docs/guide/how-to.md#sign-in-with-single-sign-on-oidc)). Two migrations run on start; a server run from source
needs `uv sync --extra server`, and the agents need no update ([release notes](CHANGELOG.md#160--2026-11-26)).

1.6.1 adds **teams** and **GPU hours**, both in the community edition. A team shares API keys, deployments and a
monthly cloud budget; its managers run its deployments without being operators, and a team key keeps working when the
person who made it leaves ([how](docs/guide/how-to.md#share-models-with-a-team)). **Usage** → **GPU hours** shows how
much GPU time each deployment, team, machine and GPU model held, counted from the first start of 1.6.1
([how](docs/guide/how-to.md#see-who-holds-the-gpus)). Two migrations run on start; without a team nothing changes, and
the agents need no update ([release notes](CHANGELOG.md#161--2026-11-27)).

1.6.2 tidies the console: the catalog lists only downloads under way or failed in the last day, a model's page lists
the latest download to each machine, engine cards wrap their text instead of cutting it, and below 1120 px the top
bar's links go behind the menu button. It also changes the internal extension interface (an extension built for 1.6.1
must be rebuilt). No migration, and the agents need no update ([release notes](CHANGELOG.md#162--2026-11-29)).

1.6.3 adds a **request log** in the community edition: one row of metadata for each gateway request (who sent it,
the model, where it was served, the status, tokens and timings; never the prompt or the output), kept 7 days. Every
`/v1` answer carries an `X-Request-Id`, and the **Requests** page finds that request, filters the rows and downloads
them as CSV or JSON lines ([how](docs/guide/how-to.md#find-a-request)). One migration runs on start; admins can turn
the log off, and the agents need no update ([release notes](CHANGELOG.md#163--2026-11-30)).

1.6.4 adds **notifications** in the community edition. Admins add channels on **Notifications**: Discord, Slack,
Microsoft Teams, Telegram, LINE, e-mail, a signed webhook, ntfy and PagerDuty. Alerts for machines offline, GPUs,
failing deployments, budgets, error rates and Setup health errors are sent when they start and when they are over,
grouped, with mutes and quiet hours ([how](docs/guide/notifications.md)). A heartbeat ping to an outside check tells
you when the server itself is down. Nothing is sent until an admin adds a channel; start a copy of a server's data
with `FORGEYARD_NOTIFY=off`. One migration runs on start, and the agents need no update
([release notes](CHANGELOG.md#164--2026-12-01)).

1.6.5 is a **security release**. The server now decides where the gateway sends a replica's requests, sign-in limits
hold for requests sent at the same moment, only the owner gets the owner's password link, a stored secret no longer
follows a change of address, the data folder is private to the server's account, and the console's origin runs no
third-party script. A SQLite database is copied before every migration. No migration runs, and the agents need no
update; an agent that publishes on another address than it connects from needs `REPLICA_NETWORKS`
([release notes](CHANGELOG.md#165--2026-12-02)). The same fixes are in 1.4.6 for the 1.4 long-term support line.

1.6.6 adds **batches** in the community edition: OpenAI's Batch API (`/v1/files`, `/v1/batches`) runs a file of
requests on local deployments, on the slots live requests leave free, optionally only inside a run window, and the
**Batches** page shows their progress ([how](docs/guide/how-to.md#send-a-batch)). A ROCm engine in a container now
sees its AMD card. One migration runs on start; agents on machines with AMD cards need an update
([release notes](CHANGELOG.md#166--2026-12-03)).

1.6.7 gets the gateway ready for agents and coding tools. vLLM deployments of Qwen3, Gemma 4, gpt-oss and Llama 3.x
call tools, and a thinking Qwen3 or Gemma 4 model added to the catalog after the upgrade returns its thinking apart
from its answer. The gateway speaks Anthropic's Messages API (`/v1/messages`, to local replicas and Anthropic
providers) and OpenAI's Responses API (`/v1/responses`, to local replicas and OpenAI and Azure OpenAI providers). The
recommended list adds Qwen3-Coder 30B-A3B, **API keys** shows the settings for common tools
([guide](docs/guide/connect-a-tool.md)), and one script installs the server and an agent on one host ([quick
start](docs/guide/quick-start.md#on-one-host-with-docker)). No migration runs, and agents need no update; vLLM
deployments get the new flags at their next start ([release notes](CHANGELOG.md#167--2026-12-09)).

1.6.8 makes the console shorter and adds what the enterprise edition's directory sync needs. **Users** has a Users tab
and a Sign-in tab; **Usage**, the request log and **Batches** are tabs of one Usage page, with their addresses kept;
the model catalog's Download to… and Remove moved into a ⋯ menu. The extension interface gains identity hooks, and
single sign-on takes identity providers by id. With one identity provider and no extension, sign-in works as before.
No migration runs, and agents need no update ([release notes](CHANGELOG.md#168--2026-12-11)).

1.6.9 adds alerts for failing GPU hardware: the agent sends each card's uncorrectable ECC errors, row remaps and
NVIDIA Xid events, and **GPU memory errors** and **GPU driver errors (Xid)** alert on them. The built-in `vllm` and
`vllm-pooling` engines move to vLLM 0.35.0, which takes audio in chat on AMD cards, and a vLLM deployment on two or
more GPUs starts. No migration runs; update the agents to 1.6.9 for the alerts and the multi-GPU fix ([release
notes](CHANGELOG.md#169--2026-12-14)).

1.6.10 says when the server cannot reach a replica: every 15 s it connects to each ready replica's port, and after two
failures Setup health, the deployment's page and the gateway's 502 name the address. A new how-to covers running the
server and the GPUs on different networks over a VPN. No migration runs, and agents need no update ([release
notes](CHANGELOG.md#1610--2026-12-15)).

## What's new in 1.5

1.5.0 uses GPUs only while they are needed. A deployment can **sleep when idle** and give its memory back; the
next request wakes it, once however many arrive, and waits for it (a key that may use the cloud is served there
meanwhile). **Automatic replicas** follow the load the gateway sees, and a replica that goes is drained first.
Each start is timed, and vLLM keeps its compile cache between starts, so a restart or a wake takes about half as
long. Sleep and automatic replicas are off until you turn them on; update the agents after the server. Every
change is in the [CHANGELOG](CHANGELOG.md).

1.5.1 brings the whole console in **Traditional Chinese** as well as English, every page of it: it follows the
browser's language the first time, and the account menu switches it
([how](docs/guide/how-to.md#use-the-console-in-traditional-chinese)). Only the server changes: the agents need
no update.

1.5.2 brings **engine updates**. An admin can check whether the built-in engines have newer stable versions
upstream, and **Try this version** makes a copy of one pinned by digest, with its signatures verified where the
project signs them (llama.cpp); the built-in engine stays as it is. **Try it out** runs a model on the copy for a
few minutes, apart from keys and usage, and compares its start, memory and answers with the built-in engine's. A
deployment's **Edit** page then moves it to the copy and back, keeping its name, keys and routes
([how](docs/guide/how-to.md#try-a-newer-version-of-an-engine)). Back up before upgrading: the server's database
changes. A server run from source installs with `uv sync --extra server`; the agents need no update.

1.5.3 **removes apps** (deprecated since 1.4), a breaking change in a patch release: `POST /api/workloads`, the
templates and the gateway's `/x/` answer 410, and the upgrade removes the apps that are left, writing each one in
the audit log. Before upgrading, run `python -m forgeyard check-apps` to see what it would remove, deploy what you
still need as a model, and back up ([release notes](CHANGELOG.md#153--2026-11-24),
[how to check](docs/guide/reference.md#apps-removed)). Model deployments are not affected; the agents need no update.

1.5.4 adds **image embeddings** and **text classification on a CPU or a GPU**. Forgeyard's own transformers engine,
on the vision image, embeds images and texts with CLIP, SigLIP 2 or DINOv2 at `/v1/embeddings`, so a text finds its
picture; a request with images never goes to a cloud provider. `/v1/classify` takes the labels in each request for a
zero-shot model, Chinese included ([how](docs/guide/how-to.md#classify-text-without-training-zero-shot)). The
agent now counts the host's GPUs, so Setup health says when a GPU is added, removed or not seen by the agent
([how](docs/guide/how-to.md#add-or-remove-a-gpu-on-a-machine)). *Cloud fallback* on a deployment's page is now
**Routing and fallback**, since a later tier may hold another local deployment. No migration. Update the agents with
the machine page's command to get the GPU notices; a 1.5.3 agent keeps working.

1.5.5 adds **image edits** and **image to video**. A model that edits, such as FLUX.2 [klein] 4B (recommended for
vLLM-Omni and for stable-diffusion.cpp, Apache-2.0), changes the pictures you give it at `/v1/images/edits`, and
Wan2.2-TI2V-5B makes a video that starts from your picture (`input_reference` on `/v1/videos`). The gateway checks
every picture and fetches addresses itself; no engine gets a URL. The Playground has **Edit images** and a **Start
image**, and model pages say what a model does with pictures ([edit an image](docs/guide/how-to.md#edit-an-image),
[a video from a picture](docs/guide/how-to.md#make-a-video-from-a-picture)). No filter checks the pictures: read the
model card before you open such a deployment to others. No migration. Update the agents that run from the agent
image with the machine page's command: with the 1.5.4 image, the CPU process engines of the built-in `llama-cpp` and
`sd-cpp` recipes exit with code 127 ([release notes](CHANGELOG.md#155--2026-11-25)).

1.5.6 makes machine and model pages clearer. The deploy page and a model's page say whether a machine has the
engine's image now and, when not, how it comes and how big it is. A machine whose GPU the engine cannot use, such as
an APU for faster-whisper, is judged on its CPU, and every machine command says where to run it. **Add a machine**
gains a command for an NVIDIA machine that runs Windows with WSL2
([how](docs/guide/how-to.md#add-a-windows-machine-wsl2)); it is not verified on real Windows hardware yet. No
migration, and the agents need no update ([release notes](CHANGELOG.md#156--2026-11-26)).

## What's new in 1.4

1.4 makes Forgeyard easier to see: machine tiles and pages with a memory map, a **Serving** page for
the running models and a model library (Catalog, Engines, Sources), usage and cost charts, and vision
models (object detection, segmentation, depth) deployed like any other model. **Download to…** puts a
model and its engine on machines before you deploy; a machine without internet gets them through the
server, and admins can upload an image file to it. Apps left the console, and their API was deprecated
(removed in 1.5.3). 1.4.1 lets such a machine get a model file from another machine's cache, and an admin copy an
engine image from one machine to another, both still through the server. 1.4.2 shows on a machine's page
the exact command that updates its agent, lists its engine images and removes old ones, and counts free host
ports when placing replicas. 1.4.3 gives every catalog model and every engine its own page: where it is,
whether it fits each machine and what uses it. 1.4.4 adds zero-shot object detection (find the objects you
name), text classification and image classification. 1.4.5 fixes what an outside review found: TLS from the
gateway to every replica, replicas that move off a machine left offline, Prometheus metrics, memory estimates and
reservations that hold, and requests that never run twice (update the agents after the server). Every change is
in the [CHANGELOG](CHANGELOG.md).

**1.4 is a long-term support line until 2027-06-30:** security fixes and serious bug fixes
([supported versions](SECURITY.md#supported-versions)).

## 🚀 Installation

### One host, with Docker

The server and an agent for the same Linux host, joined automatically (CPU, NVIDIA or AMD):

```bash
mkdir forgeyard && cd forgeyard
curl -fsSLO https://raw.githubusercontent.com/xianhong1208/forgeyard/v1.7.2rc1/compose/compose.yaml
curl -fsSLO https://raw.githubusercontent.com/xianhong1208/forgeyard/v1.7.2rc1/compose/install.sh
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
  docker.io/tonyhuang1101/forgeyard:1.7.1
sudo docker logs forgeyard
```

Or from source, with [uv](https://docs.astral.sh/uv/) (it gets Python 3.13) and Node 22.12 or newer
to build the web UI:

```bash
git clone https://github.com/xianhong1208/forgeyard.git
cd forgeyard
cd web && npm ci && npm run build && cd ..
uv sync --extra server
HOST=0.0.0.0 PUBLIC_URL=https://192.168.1.20:7860 uv run python main.py
```

Use your server's address instead of `192.168.1.20`. The log shows a one-time setup token for
`https://192.168.1.20:7860/setup`. The server speaks HTTPS from its own certificate authority and
keeps everything in `data/` (in Docker, the `forgeyard-data` volume). The clone gets the latest
release; `git checkout dev` gives what is not released yet.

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

Or the agent image, from the **Docker** tab. On an NVIDIA machine it looks like this:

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
  docker.io/tonyhuang1101/forgeyard-agent:1.7.1
```

The join token works once, within 15 minutes. AMD, CPU-only and Windows machines:
[Add an AMD machine](docs/guide/how-to.md#add-an-amd-machine),
[Add a CPU-only machine](docs/guide/how-to.md#add-a-cpu-only-machine),
[Add a Windows machine (WSL2)](docs/guide/how-to.md#add-a-windows-machine-wsl2) (not verified on real hardware yet),
[Run the agent in Docker](docs/guide/how-to.md#run-the-agent-in-docker).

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

Every release is checked on real machines, not only in CI; [Verified hardware](docs/verified-hardware.md)
lists each release's acceptance runs and pass counts. So far:

| Hardware | Software | What ran |
|---|---|---|
| NVIDIA A100 80GB PCIe (an 8-GPU host, with a GPU allowlist) | driver 580, CUDA 13.0, Docker | joining and the GPU allowlist; services and tasks as processes and containers, each seeing only its card; vLLM 0.35 (0.32 up to 1.6.8; Qwen3-4B chat, Qwen3 embedding and reranker, images and video in chat with Qwen3-VL-2B, audio in chat with Gemma 4 12B), speaches 0.8.3 (faster-whisper), vLLM-Omni (Qwen3-TTS text to speech, Stable Diffusion XL and Z-Image-Turbo image generation, Wan2.1 video generation), llama.cpp 1.0.0's CUDA build (images, audio and video in chat with Qwen3-VL-2B and Qwen2.5-Omni-3B GGUF, text to speech with Qwen3-TTS 1.7B and Chatterbox Turbo GGUF); the gateway with the official OpenAI SDK; the agent from its container image |
| AMD Ryzen AI MAX+ 395 with Radeon 8060S (Strix Halo, gfx1151 APU, 96 GiB carve-out) | Ubuntu 24.04, ROCm 7.0.2, amd-smi 26.0.2 | the inventory through the `amdsmi` library (unified memory), joining, and Qwen3-1.7B GGUF on llama.cpp's Vulkan build (accepted on b12242) served through `/v1`, on a machine that could reach neither Hugging Face nor `ghcr.io`; on llama.cpp 1.0.0's Vulkan build, offline too, images, audio and video in chat (Qwen3-VL-2B and Qwen2.5-Omni-3B GGUF) and text to speech (Qwen3-TTS 1.7B and Chatterbox Turbo GGUF); image generation with stable-diffusion.cpp's Vulkan build (Z-Image-Turbo GGUF), its image loaded from a file; vLLM 0.32's ROCm image (Qwen3-VL-8B, an image in chat) |
| AMD Instinct MI210 64GB (2 cards, gfx90a) | ROCm, Docker | vLLM 0.35's ROCm image: Gemma 4 E2B with audio in chat, tensor parallel over both cards; the ECC reading through the amdgpu RAS counter (1.6.9) |
| x86-64 without a GPU | Linux | llama.cpp 1.0.0 as a process (Qwen3-1.7B GGUF) on two agents at once: balancing, failover when one engine dies; images, audio and video in chat with llama.cpp (Qwen3-VL-2B and Qwen2.5-Omni-3B GGUF); text to speech with llama.cpp 1.0.0 (Qwen3-TTS 1.7B GGUF in Chinese and English, Chatterbox Turbo) and speaches (Kokoro 82M), the speech checked by faster-whisper; image generation with stable-diffusion.cpp as a process (Stable Diffusion 1.5 and Z-Image-Turbo GGUF) |
| Google Gemini (`gemini-2.5-flash`) | its OpenAI-compatible endpoint | spilling when a request is too long for the local model, streaming, cost (thinking tokens included) and budgets |

Not checked on real hardware yet: the ROCm image of the `llama-cpp` recipe, the one-line install on a host
with systemd. Video generation is checked with vLLM-Omni (Wan2.1-T2V-1.3B, 832x480 for 5 s, and Wan2.2-TI2V-5B from a start image, on the A100). Image generation on NVIDIA is checked with vLLM-Omni (Stable Diffusion XL and Z-Image-Turbo on the A100)
and with stable-diffusion.cpp's CUDA build (Stable Diffusion 1.5 and Z-Image-Turbo GGUF on the A100). Reports from other machines are welcome (see
[CONTRIBUTING.md](CONTRIBUTING.md)).

### Models tested

| Model | Engine (recipe) | Hardware |
|---|---|---|
| **Chat** | | |
| Qwen3-4B | vLLM 0.32 (`vllm`) | NVIDIA A100 |
| Qwen3-1.7B GGUF | llama.cpp (`llama-cpp`) | CPU (1.0.0); AMD Strix Halo (Vulkan, accepted on b12242) |
| **Multimodal chat** | | |
| Qwen3-VL-2B Instruct: image, video | vLLM (`vllm`) | NVIDIA A100 |
| Gemma 4 12B: audio | vLLM (`vllm`) | NVIDIA A100 |
| Qwen3-VL-2B GGUF: image, video | llama.cpp 1.0.0 (`llama-cpp`) | CPU; NVIDIA A100 (CUDA); AMD Strix Halo (Vulkan) |
| Qwen2.5-Omni-3B GGUF: image, audio, video | llama.cpp 1.0.0 (`llama-cpp`) | CPU; NVIDIA A100 (CUDA); AMD Strix Halo (Vulkan) |
| **Embeddings and rerank** | | |
| Qwen3-Embedding-0.6B, Qwen3-Reranker-0.6B | vLLM pooling (`vllm-pooling`) | NVIDIA A100 |
| **Speech to text** | | |
| faster-whisper small | speaches 0.8.3 (`faster-whisper`) | NVIDIA A100 |
| **Text to speech** | | |
| Qwen3-TTS 12Hz 0.6B and 1.7B CustomVoice | vLLM-Omni (`vllm-omni-tts`) | NVIDIA A100 |
| Qwen3-TTS 12Hz 1.7B GGUF, Chatterbox Turbo GGUF | llama.cpp 1.0.0 (`llama-cpp`) | CPU; NVIDIA A100 (CUDA); AMD Strix Halo (Vulkan) |
| Kokoro 82M | speaches (`speaches-tts`) | CPU |
| **Image generation** | | |
| Stable Diffusion XL base 1.0, Z-Image-Turbo | vLLM-Omni (`vllm-omni-image`) | NVIDIA A100 |
| Stable Diffusion 1.5 GGUF | stable-diffusion.cpp (`sd-cpp`) | CPU (process); NVIDIA A100 (CUDA) |
| Z-Image-Turbo GGUF | stable-diffusion.cpp (`sd-cpp`) | CPU (process); AMD Strix Halo (Vulkan); NVIDIA A100 (CUDA) |
| **Video generation** | | |
| Wan2.1-T2V-1.3B | vLLM-Omni (`vllm-omni-video`) | NVIDIA A100 |
| **Vision (1.4)** | | |
| RT-DETRv2 R18 and R50, SAM 2.1 Hiera tiny, Depth Anything V2 Small | Forgeyard's vision server (`vision`) | CPU (as a process, before the 1.4 image is published) |
| **Image embeddings and text classification (1.5.4)** | | |
| CLIP ViT-B/32 LAION-2B and DINOv2 small embeddings; DistilBERT multilingual sentiment; bge-m3-zeroshot-v2.0-c and roberta-base-zeroshot-v2.0-c (zero-shot) | Forgeyard's transformers server (`transformers`) | CPU; NVIDIA A100 (CUDA); AMD Strix Halo (CPU) |
| **Image edits and image to video (1.5.5)** | | |
| FLUX.2 [klein] 4B: image edits | vLLM-Omni (`vllm-omni-image`) | NVIDIA A100 |
| FLUX.2 [klein] 4B: image edits | stable-diffusion.cpp (`sd-cpp`) | CPU (process); AMD Strix Halo (Vulkan) |
| Wan2.2-TI2V-5B: a video from a start image | vLLM-Omni (`vllm-omni-video`) | NVIDIA A100 |
| **Cloud** | | |
| Google `gemini-2.5-flash` | its OpenAI-compatible endpoint (a provider) | — |

## 🤝 Contributing

Bug reports, ideas and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md), and
[docs/development.md](docs/development.md) to build and test it. Report a vulnerability privately,
as [SECURITY.md](SECURITY.md) explains; it also says what Forgeyard assumes about the network and
the people using it, and how to verify an image's signature and read its SBOM.

## 📄 Licence

[Apache License 2.0](LICENSE).
