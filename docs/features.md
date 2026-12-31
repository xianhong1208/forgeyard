# Forgeyard features

What Forgeyard does, feature by feature, with the version that brought each one. The [guide](guide/README.md)
explains how to use them; [CHANGELOG.md](../CHANGELOG.md) has every change.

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
  ([how](guide/how-to.md#use-tool-calling-and-reasoning)).
- **Anthropic's Messages API (1.6.7).** `POST /v1/messages` and `/v1/messages/count_tokens` reach the same chat
  models on vLLM and llama.cpp, which answer them themselves, and Anthropic providers, reached at Anthropic's own
  Messages API (prompt caching and thinking kept, cache tokens priced); the key may come as `x-api-key`, and errors
  have Anthropic's shape ([how](guide/how-to.md#use-the-anthropic-messages-api)).
- **OpenAI's Responses API (1.6.7).** `POST /v1/responses` reaches the same chat models on vLLM and llama.cpp, which
  answer it themselves, and OpenAI and Azure OpenAI providers, reached at their own Responses API (cached and
  reasoning tokens priced). Forgeyard stores nothing, and tells providers not to (`store: false`): clients send the whole conversation each time, and
  `previous_response_id` gets a clear 400 ([how](guide/how-to.md#use-the-responses-api)).
- **Connect a tool (1.6.7).** Settings for Open WebUI, Continue, Cline and Roo Code, n8n, LangChain, LlamaIndex and the
  OpenAI Agents SDK, Codex CLI, Claude Code and Aider: a guide page, and a panel on **API keys** that fills them with
  the server's address and a model, with the CA file and a warning when the model's context is too small for the tool
  ([guide](guide/connect-a-tool.md)). For coding agents the recommended list has Qwen3-Coder 30B-A3B, for vLLM
  (bf16 or FP8, with Qwen's own tool-call parser) and llama.cpp (4-bit GGUF).
- **Single-host install (1.6.7).** On one Linux host with Docker, `sudo sh install.sh` next to `compose/compose.yaml`
  starts the server and an agent for that machine, joined with a one-time token from a generated `.env`, with HTTPS
  from the server's own CA, and prints the setup link ([quick start](guide/quick-start.md#on-one-host-with-docker)).
- **Batches on spare slots (1.6.6).** OpenAI's Batch API (`/v1/files`, `/v1/batches`) works with the official SDKs:
  a batch's lines run on local deployments only, on the slots live requests leave free, and back off while live
  requests wait. An admin can let batches start only at night (a run window on its own time zone) and cap them per
  deployment. The **Batches** page shows each batch's progress, rate and estimated end, and when a batch waits for the run
  window, when the window opens; only the person whose key made
  a batch downloads its results ([how](guide/how-to.md#send-a-batch)).
- **Local first, cloud when needed.** A request spills to OpenAI, Anthropic, Gemini, Azure or
  OpenRouter only when local replicas are busy or down, only for keys whose cloud setting allows it,
  within monthly cloud budgets.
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
- **Fine-tuning (1.8.1).** Upload a chat or alpaca dataset and start a LoRA or QLoRA job for a chat model from Hugging
  Face (OpenAI's fine-tuning fields, through the console API). The server runs it on a machine whose agent trains
  (NVIDIA, AMD or a CPU), shows the loss as job events, and puts the adapter into the catalog for the base when the job
  succeeds; deploy it with the base like any adapter. Machines fetch the adapter from the server. Serving comes first:
  a deployment that needs a training job's machine stops the job, which resumes from its checkpoint later, on the
  machine that holds it. A failed job can be retried from its last checkpoint (kept 7 days by default) or started over.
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
  a team, keys and deployments work as before ([how](guide/how-to.md#share-models-with-a-team)).
- **Machines belong to teams (1.7.1).** Admins put machines in teams. Operator is a team role: a team's operators see
  its machines and the shared pool (the machines in no team) and deploy, stop, start, change and delete the team's
  deployments, which place only on the team's machines once it has any. Only admins see machine addresses; people
  who are not operators see no machine.
- **Machines that run only the images they allow (1.7.1).** A machine's own agent settings can list the images it
  runs (`allowed_images`: `docker.io/vllm/*`, `sha256:…`); the server cannot change the list, and the agent refuses
  any other image, a process workload, or an uploaded image file whose digest is not listed. The machine page shows
  the limits, and deployments skip a machine that would refuse them
  ([how](guide/how-to.md#limit-what-a-machine-runs)).
- **Each replica's own GPU memory (1.7.2).** The agent reads what a replica's own processes hold on its GPUs (NVIDIA,
  through NVML, with every heartbeat), and the deployment page shows it, with its peak, against the estimate. On a
  card shared with other work this is the number to trust; the card's used memory moves with the other tenants. An
  agent before 1.7.2 or a card that cannot report it shows "not measured" and why
  ([reference](guide/reference.md#change-a-deployment-through-the-api)).
- **GPU hours (1.6.1).** How much GPU time each deployment, team, machine and GPU model held, counted from the
  moment an engine starts until its cards are free again (not while it downloads or sleeps), with the busy share
  beside it. A shared card counts the reservation's share of it. On **Usage** → **GPU hours**, on a deployment's page
  and in `/metrics` ([how](guide/how-to.md#see-who-holds-the-gpus)).
- **A request log (1.6.3).** One row for each gateway request, kept 7 days: which key, team and person, which model,
  the machine and replica or the provider that answered, the tier and why it spilled, the status and Forgeyard's own
  error code, tokens and timings. Every `/v1` answer carries an `X-Request-Id` that finds its row. Metadata only: never
  the prompt, the output, headers or error text, and the client's address only if an admin turns it on. Who sees which
  rows follows Usage, and requests never wait for the log. **Usage → Request log** finds one request by its id, filters by key,
  model, deployment, machine or error, and downloads the rows as CSV or JSON lines
  ([what it records](guide/concepts.md#the-request-log), [find a request](guide/how-to.md#find-a-request)).
- **A console for day and night (1.8.2).** A night mode beside the day look (the first visit follows the system),
  pages for a machine, a deployment, a model and an engine as a header card with tabs and an Overview that says how
  it is doing, empty lists that show an example and the one action that fills them, and **Add a machine** as a side
  panel in four steps that waits for the machine to join.
- **Notifications (1.6.4).** Admins add channels on **Notifications** (account menu): Discord, Slack, Microsoft
  Teams, Telegram, LINE, e-mail over SMTP, a signed webhook, ntfy and PagerDuty, as many as needed, each in English
  or Traditional Chinese. Their webhook URLs, tokens and passwords are stored encrypted and never shown again, logged
  or audited. **Send a test** checks a channel at once; failures are retried with backoff for 24 hours, each channel
  stays under its service's rate limit, and **Sent** keeps 30 days of what went out
  ([how to set up each one](guide/notifications.md)). Alerts fire and resolve on their own: machines offline,
  GPUs lost, too hot or failing (ECC and Xid errors, 1.6.9), deployments failing or waiting for room, a full model
  cache, budgets at 80 % and 100 %, error rates, Setup health errors. Errors repeat daily, messages within 30 seconds are grouped, and each alert can
  be muted and each channel given quiet hours (**Events** tab; [the kinds and their defaults](guide/notifications.md#alerts)).
  A heartbeat ping to an outside check (healthchecks.io, Uptime Kuma) tells you when the server itself is down
  ([how](guide/notifications.md#when-the-server-itself-is-down)), and an open console says when Forgeyard was
  updated and offers to reload. A copy of a server's data (a restored backup, a test server) started with
  `FORGEYARD_NOTIFY=off` sends nothing to the real channels or monitor
  ([copies of a server](guide/notifications.md#copies-of-a-server)).
- **Backups and upgrade checks (1.7.0).** Once an admin sets a backup passphrase on **Backups**, the server makes an
  encrypted archive every day at 03:00 and keeps 7: a consistent copy of the database taken while it runs, the secret
  key, the CA, the batch files and (1.8.1) the training dataset files. `forgeyard restore` refuses an archive from a newer version, a changed file or a
  data folder in use; the first start after it signs everyone out and asks an admin to review keys and machines, and
  `--copy` keeps a copy from sending notifications. A missing `tls/` folder stops the server instead of making a new
  CA. `forgeyard check-upgrade` lists what the next version's start will change (each migration's effect, agents to
  update) before you run it ([how](guide/how-to.md#back-up-and-restore)).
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
  fit ([how](guide/how-to.md#run-a-deployment-on-chosen-gpus)).
