# Concepts

How Forgeyard fits together, in the order you meet it. Each section says what the thing is, what
it does for you, and what to keep in mind.

## Machines and agents

A **machine** is any computer Forgeyard can run work on: a GPU server, a workstation, a computer
with only a CPU. Each one runs the **agent**, a small program that:

- reports the machine's hardware: every GPU (model, memory, driver, load, temperature), the CPU and
  the RAM;
- keeps one connection to the server, which **the agent opens**: a machine behind a firewall or NAT
  joins, reports and takes orders as long as it can reach the server. Model replicas are different:
  the gateway connects to them on the machine's port range, so the server must reach those ports
  ([how](how-to.md#run-the-server-and-the-gpus-on-different-networks)). Until it can, requests to them fail with 502;
- starts, watches and stops what the server asks it to run there.

A machine **joins** once, with a **join token** from **Machines** → **Add a machine**: it works once,
for 15 minutes, and the server keeps only its hash. The agent trades it for the machine's own
**credential**, kept in its state directory (`/var/lib/forgeyard-agent`, mode 0600). Later starts
need no token.

The agent trusts the server only through its **certificate authority** (CA), pinned by the
fingerprint in the join command: a machine in between with another certificate is refused. See
[Trust the CA](quick-start.md#2-create-the-owner-and-trust-the-ca).

A machine shows **online** while its agent is connected, and **offline** when nothing has arrived
for 30 seconds (the agent sends a heartbeat every 10). The agent reconnects by itself. An admin can
**revoke** a machine (its credential stops working at once) or **remove** it.

While a machine is offline, requests no longer go to its replicas. When it stays offline for **10 minutes**
(`AGENT_OFFLINE_MOVE_SECONDS`), the replicas of its deployments are placed again on machines that fit, by the
deployment's own rules; a deployment **pinned** to that machine waits for it. When the machine comes back, its
agent stops what moved away. See [When a machine stays offline](how-to.md#when-a-machine-stays-offline).

Stopping or restarting the agent **leaves its models running**: a restarted agent finds them and
takes them over. That is why the installed service uses `KillMode=process`.

The agent reads its settings from `/etc/forgeyard/agent.toml`, `FORGEYARD_*` environment variables
and flags ([all of them](reference.md#agent-settings)).

The **Machines** page shows one tile per machine, with a mark for its kind: **NVIDIA GPU**,
**AMD GPU**, **AMD APU** (an AMD GPU that shares the system memory, such as the Radeon 8060S) or
**CPU only**. Its cards are a row of slots filled from the bottom: what Forgeyard reserved, then
other use (other programs on the card), then free.
The tile also says how much memory is free, how many models run there, and their
names. Above the tiles, a summary counts the machines of each kind and the offline ones: *1 NVIDIA
machine*, *2 CPU-only machines* (a machine, however many cards it has). Choose a machine for its own page. A card at the top keeps its status, free memory and key
figures in view; tabs below it hold one thing each: **Overview** (how the machine is doing and why, in one line, and
four short cards), **Memory** (a **memory map** that splits each card by what holds it, named, with what it reserved),
**Running**, **Model cache**, **Settings** (GPU access and runtimes, teams, engine images, the agent update) and
**Details** (the agent's facts). Admins revoke or remove a machine there.

## GPU access

By default Forgeyard may use every GPU of a machine. On a machine you share with other people or
programs, an admin chooses on the machine's page (**Machines** → the machine) → **Change GPU access**
which cards Forgeyard may use. A
card outside the list is never given to anything Forgeyard runs.

- A GPU given to an exclusive replica belongs to it alone.
- A replica that shares a card (embedding models, rerankers, speech to text by default) is held to
  its own memory reservation, so several fit on one card.
- Memory is what the card reports **free** right now, so memory others use is respected, minus a
  safety margin (512 MiB).
- GPU access is about cards only. A model on the CPU can run on any machine's CPU and RAM, a GPU
  machine's too, whatever its GPU access; each replica takes the CPU threads and memory it asks for.
  The machine's page says so under **GPU access and runtimes**, and its summary shows GPU memory and
  RAM apart. In `GET /api/machines`, a card's `allowed` says whether Forgeyard may assign that card;
  the CPU row's `allowed` is always `false`, as it is not a card.
- A process gets only its cards' IDs in `CUDA_VISIBLE_DEVICES` (NVIDIA) or `ROCR_VISIBLE_DEVICES`
  (AMD); a container gets only its cards passed in. A card in use cannot be taken off the list.

## GPU sharing

Every GPU deployment is **Exclusive** or **Share VRAM**:

- **Exclusive**, the default for chat recipes: each replica gets whole cards, and nothing else
  Forgeyard runs goes on them. The model has all of the card's compute.
- **Share VRAM**, the default for embeddings, rerankers and speech to text: a replica reserves its
  estimate, and other sharing replicas fit in the rest of the card (vLLM is told to use only that
  much). Replicas on one card share its compute, so under load each answers more slowly.

An exclusive replica and a sharing one never use the same card: both must share. Forgeyard points out
when sharing would help:

- the deploy and edit pages say so when an exclusive model needs half its card or less (*This model
  needs 14.38 GiB of an 80.00 GiB card; with Share VRAM the rest can hold other models*);
- a refusal says *fits if both share VRAM* and names the replica holding the card, when the memory is
  there and only exclusivity is in the way;
- **Setup health** notes (`deployment-could-share`) a running exclusive replica that reserves less than
  half of a card of 24 GiB or more.

Change it on a deployment with **Edit**: [Change a deployment](how-to.md#change-a-deployment).

## Apps (removed)

Before 1.4 the console could also run **apps**: programs of your own (a container or a process,
a service or a one-off task) on your machines, optionally exposed at `/x/<name>` with API keys.
Forgeyard is about running and managing models, so apps left the console in 1.4 and were **removed in
1.5.3**, with the templates and the gateway's `/x/`: their addresses answer 410, and the upgrade removed the
apps that were left, writing each one in the audit log. Details, and how to check before upgrading, are in
the [reference](reference.md#apps-removed).

- To serve a model, deploy it under **Serving**. Object detection, segmentation and depth are
  [vision models](#vision-models) since 1.4.
- A model that no built-in engine runs gets a **custom engine** (**Models → Engines → Add a
  custom engine**): a recipe like the built-in ones, for its container image or program.

A model deployment runs as a workload (of runtime `model`): that is how models run, and it stays.

## Models, engines and estimates

Two pages hold the models. **Serving** is what runs now: the deployments grouped by kind (chat,
multimodal chat, embeddings, rerank, text classification, speech to text, text to speech, images, video,
vision), each
with the path it answers at under `/v1`, and one line per deployment: where it runs (machine and
cards), its memory and its state. **Deploy a model** is there too, and each deployment has its page
at `/serving/<id>`. A deployment with a provider model in a later tier of its
[routing and fallback](#routing-tiers-and-cloud-providers) shows its provider, such as *→ Gemini*;
the tiers themselves are on the deployment's page.

**Models** is the library, what you can deploy, in three tabs: **Catalog** (the default), **Engines**
and, for admins, **Sources**. Provider models and providers are on the **Cloud** page (admins). Links
from 1.3 (`/models/deployments/<id>`, `/models/deploy`, `/models?tab=routes`, `/models/routes/<id>`,
`/providers`) open the new places.

- The **catalog** lists the models you can deploy. An admin adds one from the **recommended**
  list, from a **Hugging Face search**, or from a source: `hf://org/name`, a GGUF URL, or
  `local://` a directory on the machines. Adding a model reads its details without downloading it.
  Each row has **Deploy** and **Download to…**.
- **What a model is for** comes from its Hugging Face task, checked against its `config.json`. Many
  rerankers are tagged *text classification*, and so are text classifiers; vLLM's rule tells them apart. A
  model with one output (`num_labels` 1: bge-reranker, the ms-marco cross-encoders) is a reranker; one with
  two labels or more (sentiment, language, toxicity) is a [text classifier](#text-classification) (1.4.4),
  never a reranker. Rerankers that are language models, such as Qwen3-Reranker, are not affected.
- An **engine** says how to run a kind of model: which program, which container image (pinned by
  digest) or release, which parameters, and how much memory it needs. The API and the YAML files
  call it a **recipe** (`/api/recipes`, `forgeyard/recipes/*.yaml`); an admin adds a custom one on the
  **Engines** tab. Built in: `vllm` (chat on
  NVIDIA and AMD), `vllm-pooling` (embeddings, rerank and text classification), `llama-cpp` (GGUF on NVIDIA, on AMD with ROCm or Vulkan, or on the CPU) and
  `faster-whisper` (speech to text). The image an engine runs (or, for a process variant, its program) is shown
  beside its name: on its page, in the deploy form and on a deployment's page (the image its replicas
  run); with several, the first one and "+N", every one in the tooltip (1.5.2).
- Each catalog model has **its own page** (1.4.3), opened from its name: `/models/<name>`. It shows
  what the model is (source and revision, licence, task, architecture), **which machines have it** in
  their model cache and **whether it fits** each one now with an engine's defaults, its deployments, the
  engines that run it, and its files with their sizes. Each engine has one too, `/models/engines/<name>`:
  its variants (the image or program per kind of hardware, and whether it is pinned by digest), **which
  machines have that image or program**, its parameters, and the deployments and models that use it.
  Model and engine names everywhere in the console link to these pages. An admin gives a model a
  **display name** there; its name stays, because deployments record it, so `deploy`, `deployments`,
  `routes`, `engines`, `catalog`, `sources`, `recommended`, `search` and `inspect` are not model names.
  ([Look at a model or an engine](how-to.md#look-at-a-model-or-an-engine).)
- **Sources** (admins) say where models may come from: the hosts allowed for GGUF URLs, the
  directories for `local://` models, and the server's Hugging Face token.
- The **estimate** is the memory one copy needs: the weights, the KV cache for the context and
  concurrency you choose, the engine's own overhead and the CUDA context, and, for a model that
  reads images, its vision encoder. The deploy page shows it,
  part by part, and where it fits, before anything is downloaded. The KV cache counts what each layer
  really keeps (1.4.5): a sliding-window layer (Gemma, gpt-oss, Mistral 7B) at most its window (on vLLM plus
  two steps of 2,048 tokens it works on, 2,496 for Gemma 4, which the recipe passes so that every card agrees), an MLA
  model (DeepSeek, Kimi) one compressed latent per token, and a hybrid model (Qwen3-Next, Qwen3.5, Granite 4,
  Falcon-H1) the context on its attention layers only, plus a fixed *Recurrent state* per request.
  A GGUF model with layers left on the CPU also reserves the machine's RAM for them, and a
  deployment's estimate is made again from its engine as it is now each time a replica is placed.
- The **model cache** on each machine (`/srv/forgeyard-models` by default, for an agent run as root)
  keeps the downloaded files, checked against their checksums, shared by every replica there.
  Containers get their model mounted read-only. The machine's page lists what is in it, with sizes,
  and removes what no deployment there uses ([Free disk space on a machine](how-to.md#free-disk-space-on-a-machine)).
  **Download to…** fills it ahead of a deployment, with the engine too
  ([Download a model before deploying it](how-to.md#download-a-model-before-deploying-it)). A machine
  that cannot reach Hugging Face or GitHub gets the files **through the server**, which passes them on
  and stores nothing; the agent checks them as it checks any download. Since 1.4.1 a model file comes
  from another machine that has it in its cache, still through the server, before the internet. A pinned
  engine image comes the
  same way, layer by layer, and an admin can upload any image file to a machine from its page, or copy an
  image from another machine's engine (1.4.1); the whole path is in
  [Run a machine without internet access](how-to.md#run-a-machine-without-internet-access). Whether a
  model is on a machine is always what its agent reports, so a model copied there by hand counts too.
- **Gated** Hugging Face models need a token of an account that accepted their licence. The server
  keeps **one Hugging Face token** (an admin sets it under **Models → Sources**, stored encrypted) for
  inspecting and downloading them; a deployment may bring its own, which wins for it.

## Deployments and the gateway

A **deployment** runs one model with one engine (recipe), as one or more replicas. Its replicas run as a
workload of runtime `model`, seen only on the deployment's page. Forgeyard:

1. places each replica where it fits. Among the machines that fit, in this order:
   - a machine that **could not reach** a source the replica would download from there (the model's
     host, such as huggingface.co, the engine archive's, such as github.com, or the image registry,
     such as ghcr.io) in the last hour comes last: it is used only when nothing else fits. A
     download counts as "could not reach" when the name did not resolve, the connection was refused
     or timed out, or the network was unreachable; an HTTP error, a refused token or a full disk does
     not. A machine whose agent can download **through the server** (1.4; its **Internet access for
     downloads** is **Auto** or **Always through the server**) gets the model, the engine archive and
     a pinned engine image that way instead, so it is not avoided for them
     ([Give an offline machine models through the server](how-to.md#give-an-offline-machine-models-through-the-server));
   - replicas of one deployment go on **different machines** when they can;
   - a machine that already has the **model in its cache** wins, then one that also has the engine
     (the archive a process engine runs, or the image a container engine runs);
   - then the tightest card that is big enough (whole cards stay free for big models);
2. places a replica again on another machine that fits when its download **could not reach its
   source** where it was (it waits in backoff there): the machine is remembered for an hour as one
   that cannot reach that host. A deployment pinned to a machine stays there and keeps trying. The
   replica says why, on its deployment's page: *cpu-01 could not reach huggingface.co; placed on
   cpu-02 instead*;
3. refuses a deployment that fits nowhere, and says, machine by machine, why and by how much;
4. downloads the model on that machine (and pulls the engine's image, if it is not there yet), starts
   the engine and waits until it is healthy. The deployment's page shows how far the download and the
   pull have got; deleting the deployment stops both at once.

Every ready deployment answers at **`https://<server>:7860/v1`**, the **gateway**, under its model
name, with the OpenAI API: `/v1/models`, `/v1/chat/completions`, `/v1/completions`,
`/v1/embeddings`, `/v1/rerank`, `/v1/score`, `/v1/audio/transcriptions` and `/translations`, and
Forgeyard's `/v1/classify` (text classification).
`/v1/models` lists the models your key may use; a stopped deployment leaves the list until it is
started again, unless its route can send the request to a cloud provider your key may use.

The gateway sends each request to the ready replica with the fewest requests in flight, and to the
next one if a replica does not answer. Replicas cannot be used around it: each has an internal key
that only the gateway knows, and the agent refuses every other request on the replica's port.

From 1.4.5 the traffic between the gateway and the replicas is **encrypted**: the agent serves the replica's port
with TLS, with a certificate Forgeyard's CA signs for that machine (the agent makes the key; it never leaves the
machine), valid 30 days and renewed by the agent 10 days before it ends, without a restart. The gateway accepts
only that machine's certificate when it dials that machine, so the internal key, the prompts and the answers never
cross the network in clear. An agent older than 1.4.5 keeps serving over plain HTTP: **Setup health** and its
machine's page say *Traffic to <machine> is not encrypted: update the agent*
([more](troubleshooting.md#traffic-to-a-machine-is-not-encrypted)). A 1.4.5 agent is never reached over plain
HTTP: without a valid certificate its replicas cannot be reached, and Setup health shows an error
([what to do](troubleshooting.md#a-machine-has-no-certificate-for-its-replicas)).

The **Playground** tries a model through the same gateway, as you, without an API key. One **Model**
picker lists the models that are ready, grouped by kind with the labels and icons of **Serving** (Chat,
Multimodal chat, Embeddings, Rerank, Text classification, Speech to text, Text to speech, Images, Video,
Vision), and picking one opens its panel: chat (with streaming, and images for models that read them),
embeddings, rerank, text classification (texts in, each one's labels as bars out), speech to text, **Speak**, **Image**
(and, for a model that edits, **Edit images**: pictures and an instruction in, edited pictures out, 1.5.5), **Video**
(with a **Start image** for a model that takes one, 1.5.5), or the vision panel (a picture in; boxes, a mask or a
depth map out). The address keeps the model (`/playground?model=<name>`); 1.3's Vision tab address
(`/playground?tab=vision`) opens the first ready vision model, or the picker when there is none. With no
model ready, the page says so and points to **Models → Catalog** to deploy one. Its requests count as
`console` in Usage, and its cloud setting is **Local first, plus cloud models** for admins and, for everyone else, the most they
may give their own keys.

## Sleep when idle

From 1.5.0 a deployment can **sleep when nobody uses it**: after its *idle time* without a request its replicas
stop, as with **Stop**, and the GPU memory (or RAM) they held is free for other deployments. The model files stay
in the machine's model cache and the engine image in its store, so starting again needs no download. It is **off
by default**, for deployments made before 1.5.0 and new ones alike; turned on, the idle time is **30 minutes**
unless you set another (1 to 1,440 minutes). Changing either restarts nothing.

- **What counts as use:** every request the gateway takes for the model, from any key or the Playground (also one
  that then went to a cloud tier, and while it waits in line, in the image queue or for the model to wake), a video
  asked for, and *Try it*. `/v1/models`, health checks, the console's pages and polls of a video job do not, and
  neither does a request the gateway refused at once (the deployment was stopped, it cannot wake, nothing serves
  that endpoint).
- **When it sleeps:** once no request came for the idle time, counted from the last request, or from when the
  deployment was started, changed or became ready, whichever is later. Not while a request is in flight, a replica
  is starting, an edit is restarting its replicas, or (video) a job is waiting or being made, or a finished video
  can still be downloaded (it would be lost with the replica). The server checks every 30 seconds.
- **After a server restart** every idle time counts from the restart: the server keeps the last request time in
  its memory, so a restart never puts a model to sleep early.
- **Asleep is not stopped.** An asleep model stays in `/v1/models`, and **the next request wakes it** (below);
  so does **Start** (**Wake now** on its page or in the Playground). It wakes on the machine it ran on when that still has room, or on its
  pinned machine. **Stop** on an asleep deployment makes it stopped: then requests answer that it is stopped, never
  wake it, and it leaves `/v1/models`, as before.
- **While it sleeps its memory is free**, and another deployment (or, on a shared card, something outside
  Forgeyard) may take it. Then it starts elsewhere if it fits there, or waits for room like any replica.
- Going to sleep is recorded in the deployment's events (*Asleep: no requests for 30 min; frees 14.4 GiB on gpu-01
  GPU #4*), not in the audit log: no person did it. Waking with Start is audited as a start; a wake by a request is
  the event *Woken by a request (key laptop)*.

### Waking on a request

A request to an asleep model wakes it, and the client gets its answer once the model is ready:

- **One wake** however many requests arrive at the same time: the first wakes it, the others see the wake under way.
- **Requests wait** for it, first come first served, up to the deployment's *wait while it wakes* (`wake_wait`,
  **5 minutes** by default, 10 seconds to 30 minutes). Nothing is sent to the client while it waits: the answer
  (a stream too) starts with the model's own status, so clients see a normal 200 or a real error, only later.
- **A key that may use a cloud tier** (cloud `fallback` or `on`) on a route that has one is served by the cloud
  meanwhile (`X-Forgeyard-Spilled: waking`), and comes back to the local model once it is ready. Structured output
  a provider would lose is never spilled; it waits. A request whose cloud target fails, or whose budget is used up,
  waits for the local model too.
- **When it cannot wake** (no machine has room for it now, the machine it is pinned to is offline, its engine fails
  to start) the request gets **503 `cannot_wake`** at once, with the reason, instead of waiting 5 minutes. It stays
  woken and starts when room appears, or goes back to sleep after its idle time; the next request tries again.
- **When the wait runs out**, 503 **`model_waking`** with `Retry-After`: the seconds its last start took, minus what
  has passed (at least 5).
- A client that gives up leaves the line; the wake carries on. Rate limits count the request once, when it arrives.
- Choose `wake_wait` by the clients in front of it: one behind a proxy that cuts a request after 60 s needs a shorter
  wait (it then gets `model_waking` and can retry), or a cloud tier, or sleep off.
- **In the console**: the deploy and edit forms have the setting under *When not in use* (the wait under Advanced),
  with how long the last start took (about what the first request after a sleep waits); Serving shows **Asleep**
  (a moon) and **Waking**; the deployment's page has a *When not in use* card and **Wake now**; the Playground keeps
  an asleep model in its picker and says *Waking the model (about 74 s)…* while a request waits; Machines names an
  asleep deployment under the machine it would run on; the setup advisor points out a deployment that holds GPU
  memory nobody used for 3 days, and one that wakes more than 10 times a day while taking over a minute to start.

## Automatic replicas

From 1.5.0 a deployment's number of replicas can **follow its load**: set **Replicas** to **Automatic, by load**
(deploy or edit form) with the fewest and the most. It is **off by default**, for deployments made before 1.5.0 and
new ones alike; turned on, it goes from **1 to 2** unless you set other bounds (1 to 16). Changing the settings
restarts nothing.

- **The load** is what the gateway sees for the deployment: requests **in flight** on its replicas (not on one being
  drained: those finish there) plus requests **waiting** in the gateway's line for one of its slots (and, for images, in its queue). A line shared by several
  deployments of one route tier counts for each in equal parts. One replica takes its *Concurrent requests* at the
  **target**, 80 % by default: 0.8 requests for a replica with *Concurrent requests* 1, 3.2 for one with 4. A recipe
  without that setting (speech to text, vision) counts one request per replica.
- **One more replica** when the load over the last minute is above what the ready replicas take at the target, or
  at once (within about 10 seconds) when it is **twice** that. Only **one replica starts at a time**: the next is
  considered once it is ready. One is added **only when it fits somewhere now** (on an online machine with room, on
  the pinned machine for a pinned deployment); Forgeyard never adds a replica that would wait for room. When it
  does not fit, the deployment's page says so: *Wants 3 replicas, room for 2: …*, with each machine's reason.
- **One fewer** after **10 minutes** in which one replica fewer would have served the load at the target (so a
  deployment does not go back and forth between one and two), and not while a burst would want it back at once. The
  newest replica is **drained first**: the gateway
  sends it nothing new, the requests it runs finish (a long stream too), and only then it is removed and its agent
  stops it. If the load rises again meanwhile, or the other replicas stop being ready, it is kept.
- **It waits** while an edit restarts the replicas, while a replica's machine is offline (its replicas may move,
  see [When a machine stays offline](how-to.md#when-a-machine-stays-offline)), and for 2 minutes after the deployment
  was started, woken or changed. Requests waiting for an asleep model to wake do not count toward the load: the wake
  starts its replicas already, and once one is ready they are served and count like any other.
- **Never below 1 while it runs.** With [Sleep when idle](#sleep-when-idle) on, the fewest may be 0: the deployment
  then goes to 0 replicas only by sleeping (all of it, after its idle time), and wakes with its minimum (at least 1).
- **Video deployments are never scaled automatically:** a video job belongs to the replica that makes it.
- While a new replica starts (a minute for a small vLLM model), requests wait in the gateway's line as before; a key
  that may use a cloud tier still spills to it when every local replica is busy, as before. *Wait for the first
  answer* starts once a request is sent to a replica, as always.
- Every decision is an event of the deployment (*Scaled up to 2: load 1.9 per replica for 60 s*, *Draining replica
  1: …*, *Removed replica 1 after draining for 74 s*), not an audit entry: no person did it. The target and the two
  windows (60 seconds, 10 minutes) are under **Advanced**. `/metrics` has the replicas desired, ready and draining
  and the load.

## Images, audio and video in chat

Models that read images (Qwen3-VL, Gemma 3 and 4, and similar) take them in
`/v1/chat/completions` as OpenAI's content parts. What a model takes is read when it is added to
the catalog: from its `config.json`, or, for a GGUF model, from its **projector file**
(`mmproj-*.gguf`), which llama.cpp needs to see images. The catalog shows it next to the licence.

- Send an image as a `data:` URI, or as an `https://` URL: the **gateway downloads it** and passes
  the data on. Engines never download anything themselves, and the gateway only fetches public
  addresses, so a request cannot make your servers reach into your own network.
- Each deployment takes at most a few images per request (4 by default), video only when it is
  turned on (it is off by default: it costs memory at startup), and requests up to a size (64 MB by
  default). These are in the deploy form's **Advanced** section; the defaults work.
- Requests with images, audio or video stay on your own deployments; they never go to a cloud
  provider.
- Usage counts the media items; image tokens are inside the prompt tokens.

## Text to speech

Speech models answer `/v1/audio/speech`, OpenAI's text-to-speech call, with the audio itself. Three
engines serve them:

| Engine (recipe) | Where | Models | Languages |
|---|---|---|---|
| vLLM-Omni (`vllm-omni-tts`) | NVIDIA GPUs | Qwen3-TTS CustomVoice: nine built-in voices, style instructions | Chinese (with Mandarin dialects), English and eight more |
| llama.cpp (`llama-cpp`) | AMD GPUs and APUs (Vulkan or ROCm), NVIDIA, the CPU | TTS GGUFs with their projector: Qwen3-TTS, Chatterbox | Qwen3-TTS: Chinese, English and more; Chatterbox: English |
| speaches (`speaches-tts`) | the CPU, NVIDIA | Kokoro-82M (51 voices), Piper voices | English (and other Latin-script languages) |

- A speech model has **voices** of its own (the Playground lists them). OpenAI's voice names such as
  `alloy` are replaced by the model's default voice, and the answer says which.
- **Voice cloning is not available**: no reference recordings, no uploaded voices. Only the voices a
  model was made with speak.
- Each deployment takes at most so many characters per request (*Longest input*, under
  **Advanced**). The default fits what the engine can speak in one go.
- Usage counts the **characters** spoken and the **length of the audio**. For a key's tokens per
  minute, a character counts as a token.
- Speech stays on your own deployments; it never goes to a cloud provider.

## Images

Image models answer `/v1/images/generations`, OpenAI's image call, with the images as base64. Two
engines serve them:

| Engine (recipe) | Where | Models |
|---|---|---|
| vLLM-Omni (`vllm-omni-image`) | NVIDIA GPUs | diffusers pipelines (a repository with `model_index.json`): Z-Image-Turbo, Stable Diffusion XL, FLUX.1-schnell, Qwen-Image |
| stable-diffusion.cpp (`sd-cpp`) | AMD GPUs and APUs (Vulkan), NVIDIA (CUDA), the CPU (a process, no Docker) | GGUF or single files: Stable Diffusion 1.5 / XL checkpoints, Z-Image and FLUX with their text encoder and VAE beside them in the same repository |

- **Base64 only.** Forgeyard keeps no copy of the images it makes, so it cannot hand out a URL:
  `response_format: url` is refused. Decode `data[].b64_json`.
- **Caps per deployment, each with a working default:** the most images per request (4), the largest
  side (the model's own: 512 for Stable Diffusion 1.5, 1024 for the others), the most steps (50). The
  memory estimate is sized for them, so raising a cap raises the estimate.
- **One at a time, then a queue.** An image takes seconds on a GPU and minutes on a CPU. A replica
  works on one request at a time (*Requests at once*); the others wait in the gateway, in order. When
  the queue is full, a request gets 429 with `Retry-After`.
- **Licences.** The catalog shows each model's licence and whether it is gated. The recommended list
  holds only Apache-2.0 and OpenRAIL models; FLUX.1-dev, SD-Turbo and SD3.5 are not on it (non-commercial
  or revenue-limited terms), though they can be added by hand. OpenRAIL models (SDXL, SD 1.5) may be used
  commercially, but their licence forbids some uses: their cards mark the licence and link to it, as they
  do for Gemma and Llama.
- **No prompt filtering.** Forgeyard checks a request's shape and caps, not what it asks for.
- Usage counts the **images**, their **kilopixels** and the **busy time** (GPU time on a GPU).
- Images stay on your own deployments; they never go to a cloud provider.

## Video

Video models answer `/v1/videos`, OpenAI's Videos API. A video takes minutes, so it is a **job**: the
request answers at once with the job (`queued`), you poll it until it is `completed` (or `failed`), then
fetch the MP4. One engine serves it: vLLM-Omni (recipe `vllm-omni-video`) on NVIDIA GPUs, with Wan
text-to-video pipelines (Wan2.1-T2V-1.3B, Wan2.2-TI2V-5B).

- **A job lives on one replica.** The gateway sends it to the ready replica with the fewest jobs, and
  asks that replica, and only that one, for its status and its file. The engine keeps its jobs in
  memory and its files on its own disk.
- **A replica that goes takes its jobs with it.** When the replica is stopped, moved or deleted, or its
  engine restarts, its jobs report `failed` with the reason (`replica_gone`, `replica_restarted`,
  `video_lost`): ask again. A finished video whose replica went answers 410 for its content.
- **Jobs survive a server restart.** They are in the server's database and the replicas keep working;
  the server picks them up again.
- **Results expire.** A finished video can be fetched for the deployment's *Keep results* (1,440
  minutes, a day); then it is deleted on the replica and its content answers 410. The engine also
  sweeps its own old files an hour after that, in case a deletion was missed.
- **Caps per deployment, each with a working default:** the longest video (5 s), the largest size (the
  model's own: 832x480 for Wan2.1, 1280x704 for Wan2.2), jobs waiting or being made (8), of those one
  key's (2), and the longest a job may take (an hour). The memory estimate is sized for the longest,
  largest video.
- **A start image** (1.5.5): Wan2.2-TI2V-5B makes a video from text, or from text and a start image
  (`input_reference`), and image-to-video models need one. The gateway checks the image and fetches a URL
  itself; the engine gets the file only.
- **The prompt is not kept**, and a key sees only its own jobs.
- Usage counts **one request per video**, its **length** and the **busy time** (GPU time).
- Videos stay on your own deployments; they never go to a cloud provider.

## Vision models

Vision models (1.4) look at a picture: **object detection** (boxes, labels and scores: RT-DETR, D-FINE,
DETR…), **segmentation** (the mask of what a point or a box shows: SAM 2 and 2.1) and **depth
estimation** (how near every pixel is: Depth Anything, DPT…). They are model kinds like the others: added
to the catalog from Hugging Face (three are recommended), deployed and listed under
**Serving → Vision**, tried in the **Playground** (under *Vision* in its model picker), called with an
API key.

- **One engine, Forgeyard's own.** The `vision` recipe runs Forgeyard's vision server (transformers on
  PyTorch) in the `forgeyard-vision` image, pinned by digest like every engine: the CUDA build on an
  NVIDIA GPU, one card shared by memory, or the CPU build on any machine (an AMD machine runs it on its
  CPU: there is no ROCm build yet). The model comes from the machine's model cache, like every other model.
- **Which models:** the catalog reads the model's `config.json`. An `…ForObjectDetection` architecture
  is detection, SAM 2 segmentation, an `…ForDepthEstimation` one depth; anything else is not a vision
  model. **Permissive licences only** (Apache-2.0, MIT, BSD): Depth Anything V2 Base and Large
  (CC-BY-NC-4.0) and Ultralytics' YOLO checkpoints (AGPL-3.0) cannot be added.
- **Detectors that find what you name (1.4.4):** zero-shot (open-vocabulary) detectors (Grounding DINO,
  MM-Grounding-DINO, OWL-ViT, OWLv2) know no fixed list of classes: each request names what to
  find (`labels: ["cat", "remote control"]`), and the same `/v1/vision/detect` answers with boxes for those
  names. The catalog marks them *Finds what you name*; they need the vision image of 1.4.4 or later.
- **Image classification (1.4.4):** its own kind (task `image-classify`, at `/v1/vision/classify`; text
  classification is another): classifiers with fixed classes (ViT, ConvNeXt V2, DINOv2: the ImageNet classes)
  answer the best of their own classes, and zero-shot ones (CLIP, SigLIP 2) choose among the `labels` each
  request sends. They need the vision image of 1.4.4 or later.
- **Their own API:** `/v1/vision/detect`, `/v1/vision/segment` and `/v1/vision/depth`, one image per
  request (multipart, or base64 in JSON) and a JSON answer; masks and depth maps are PNGs in base64.
  The OpenAI SDK has no such API: any HTTP client calls it.
- **One image at a time** per replica; the rest wait their turn. More throughput is more replicas.
- Usage counts **one image per request**, its kilopixels and the busy time. Pictures stay on your own
  deployments: they never go to a cloud provider, and nothing keeps them.

## Text classification

A text classifier (1.4.4) gives a text one of a fixed set of labels: sentiment, language, toxicity, a
topic. It is a small encoder (100 to 600 M parameters) with a classification head, so it answers thousands
of texts a second on a GPU with stable labels and scores, at a fraction of a chat model's cost.

- **Two engines** (see [the transformers engine](#the-transformers-engine)): `vllm-pooling` (vLLM's pooling runner)
  on an NVIDIA GPU for the architectures vLLM runs (BERT, RoBERTa, XLM-RoBERTa, ModernBERT, GTE…), and since 1.5.4
  Forgeyard's own `transformers` server on any CPU or a shared GPU for every sequence classifier, DeBERTa, DistilBERT
  and BART included. A model both can run defaults to vLLM.
- **Which models:** the catalog reads `config.json`: a `…ForSequenceClassification` with two labels or more. The
  labels are kept with the catalog entry and shown on the model's page, with the languages its model card names.
  Not accepted: a model with one output (it is a reranker) or a regression head.
- **Zero-shot (1.5.4):** an NLI model (its labels are entailment and contradiction) takes **your labels in each
  request**: it scores each one by reading the text with a sentence such as "This text is about {label}.", so it
  runs once per text and label. The catalog marks it *zero-shot*; it runs on the transformers server only. See
  [the how-to](how-to.md#classify-text-without-training-zero-shot).
- **Its own API:** `/v1/classify`, vLLM's shape: `input` is a text or a list of texts; each comes back
  with its most likely `label` and the probabilities of every label (`probs`, in the order of
  `config.json`, or of the request's `labels` for a zero-shot model). A model trained for several labels at once
  (`multi_label_classification`, such as toxic-bert) scores each label on its own, so its probabilities do not add
  up to 1; a zero-shot request does the same with `"multi_label": true`.
- **A chat model** also classifies into any labels you name, with structured outputs: give the labels as
  `structured_outputs.choice` (vLLM) or as a JSON schema `enum` (vLLM, llama.cpp, cloud providers) at
  `/v1/chat/completions`. Slower and costlier than a classifier, best for subtle texts. See
  [the how-to](how-to.md#classify-text).
- Usage counts its **prompt tokens**, like embeddings (zero-shot: the tokens of every text and label pair), and
  on the transformers server its busy time. Texts stay on your own deployments: they never go to a cloud provider.

## The transformers engine

Forgeyard's own model server (1.5.4), the `transformers` recipe: the vision image (`forgeyard-vision`, the same
one as the `vision` recipe, for CPU on x86-64 and Arm, and NVIDIA) started for embeddings or text classification
with Hugging Face transformers. It is small and runs well on a CPU: a machine without a GPU serves these models,
and on a GPU it shares the card by default.

| Model | Engine |
|---|---|
| Text embedding models (Qwen3-Embedding, BGE-M3…), rerankers | `vllm-pooling` (a GPU) |
| CLIP-like models (CLIP, SigLIP, SigLIP 2) and DINOv2 as embeddings | `transformers` |
| Text classifiers vLLM runs (BERT, RoBERTa, XLM-R, ModernBERT) | `vllm-pooling` first, `transformers` too (a CPU) |
| DeBERTa, DistilBERT, BART classifiers; zero-shot (NLI) models | `transformers` |
| Multimodal embedding models (Qwen3-VL-Embedding, GME) | none yet: refused when added |

- **Image embeddings:** a CLIP-like model puts texts and images in one space (a text finds pictures); DINOv2 embeds
  images only (duplicates, look-alikes). Both answer at `/v1/embeddings`, which takes typed items `{"image": …}`
  beside plain strings; a request of texts only stays an OpenAI request. A request with images never spills to a
  cloud provider: another model's vectors would not match. See [the how-to](how-to.md#search-images-by-text-image-embeddings).
- **One job per catalog entry:** a CLIP-like repository is both an image classifier (`/v1/vision/classify`, recipe
  `vision`) and an embedding model (`transformers`): add it twice, under two names, and deploy each.
- **On a CPU** the weights are held in float32 (half precision is several times slower there), so a 16-bit model
  needs about twice its file size in RAM; the estimate counts it. *CPU threads* (`threads`, 4) sets how many torch
  uses. One replica works on one request at a time; more throughput is more replicas or the CUDA variant.
- **Limits per request:** *Images per request* (`max_images`, 32) for embeddings, *Zero-shot pairs per request*
  (`max_pairs`, 256: texts x labels) for zero-shot.
- **No code from a model's repository runs** (`auto_map` is refused), and the image takes models from the model
  cache only (`HF_HUB_OFFLINE`).
- **Its image follows releases:** the built-in recipe's image is pinned by digest and moves to the new vision image
  right after the release that publishes it. A custom recipe (an engine copy) that names an image older than its
  tasks need answers 422 `vision_image_too_old`.

## API keys, limits and usage

- Programs call `/v1` with an **API key** (`fyk_…`). Everyone creates their own on **API keys**. A
  key is shown once; the server keeps only its hash.
- The list on **API keys** shows the keys that still work. Revoked and expired keys are folded away
  under one row, **Show N revoked keys**, in *Mine* and in *Everyone's*; **Usage** and the **Audit log**
  still name them. Its *Limits* column shows only the limits a key has ("3 requests/min",
  "10k tokens/min"), or *No limits*.
- A key can be limited to some models, have an expiry, and have **limits**: requests per minute and
  tokens per minute. Over a limit, the gateway answers 429 with `Retry-After`.
- Admins set **defaults** (for keys without their own limits) and **caps** (the most anyone may
  give their own key), and can set limits on anyone's key. A limit an admin set on someone else's
  key is **locked**: its owner cannot change it.
- Each key also has a **cloud** setting and may have a monthly **budget** (see below).
- **Usage** counts requests, errors, tokens and latency per day, model, key, person, source and
  local or cloud. Everyone sees their own; admins see everyone's. Its **Cost** tab shows what cloud
  requests cost (see below).
- The table under the chart lists the top 15 rows by the column it is sorted by (requests; cost on
  **Cost**; the latest days first when grouped by day). The rest are added up in one last row, *N
  others*, so the table still adds up to the totals; **Show all N** lists every row. Click a column's
  heading to sort by it, and again for the other way round. On a phone each row is one line, the
  name and the number it is sorted by; tap it for the other columns, and choose the order with
  **Sort by**. A long name is cut short: hover it, or open the row, for the whole name.
- The bar at the top (**Today**, **7 days** or **30 days**; the grouping; **Mine** or **Everyone**) sets the whole
  tab: the totals, the chart and the table. It stays in view while the page scrolls.
- **Over time**, on both tabs, draws one of those numbers per day over the range at the top, one line per group
  of the grouping at the top (one line when grouped by day; per provider when grouped by local or cloud). Usage is
  counted per UTC day, not per hour, so **Today** is one point. The five largest get a line each and the rest are
  added up as *Other*. Hover a point or use the arrow keys to read a day's values; **Show the numbers** lists them
  as a table. Today is still going on (dashed).

## The request log

1.6.3: besides the daily totals of **Usage**, the server keeps one row for each gateway request, for 7 days by
default: when, which key, team and person, which model, where it was served (machine and replica, or which provider
and tier, and why it spilled), how it ended (status and Forgeyard's own error code), tokens, timings and sizes. Every
answer of `/v1` carries an `X-Request-Id` that names its row, so a person can quote one request to an admin.

- **Never recorded:** the prompt, messages, files, images or audio, the output, any header (API keys, cookies), query
  strings, the OpenAI `user` field, tools and `metadata`, and the text of an error (an engine's or a provider's may
  repeat part of the prompt): only Forgeyard's own error code. The only text a client chose is the model name.
- **The client's address** is not kept, unless an admin turns it on (it is personal data); the change is audited.
- **Who sees which rows** follows Usage: everyone their own keys' and Playground requests, a team's managers the
  team's, admins everyone's.
- **Requests refused before a key was checked** (no key, an unknown, revoked or expired key, a host name the server
  does not answer to, an endpoint the gateway does not have) get a row too, with no key, no person and no model. Only
  admins see these rows. At most 60 of them are kept in each minute, for the whole server: the rest are counted and the
  Requests page says how many, so a flood of bad keys cannot push other rows out.
- **Requests never wait for it.** Rows are written every 5 seconds; when the database cannot take them, at most
  200,000 wait in memory and then the oldest are dropped, counted and shown in Setup health. Usage still counts every
  request, so totals, budgets and quotas are never affected.

**Request log**, a tab of **Usage**, shows the rows newest first with filters, every field of one request, a box that finds
a request by its `X-Request-Id`, and a download of the current filter as CSV or JSON lines (at most 100,000 rows; each
download is in the audit log). An API key, a deployment, a machine and a team's keys link to their own recent
requests. How to use it: [Find a request](how-to.md#find-a-request).

The fields, the settings and the API: [The request log](reference.md#the-request-log).

## Batches

1.6.6: a **batch** is a file of requests that a program sends through OpenAI's Batch API (`/v1/files`,
`/v1/batches`) and collects later. Forgeyard runs its lines on local deployments only, on the slots live requests leave
free: a quarter of each replica's concurrent requests stays for live traffic, no line starts while a live request
waits, and the batch share halves while live requests keep waiting. Lines never go to a cloud provider and do not make
a deployment scale up. A batch that does not finish within its completion window ends `expired` with what it finished.

Each line is a request in Usage and the request log (source `batch`). The **Batches** tab of **Usage** shows your batches (admins:
everyone's; a team's managers: the team's); the results hold prompts and answers, so only the person whose key made
the batch downloads them. See [Send a batch](how-to.md#send-a-batch) and [Batches](reference.md#batches).

## Routing, tiers and cloud providers

- A **provider** is a model API outside Forgeyard (OpenAI, Anthropic, Gemini, Azure OpenAI,
  OpenRouter, or an OpenAI-compatible server of yours). Admins add it with its key, which is stored
  encrypted and never shown again.
- Each model name at `/v1` is a **route** (in the API). A route has **targets** in **tiers**: local
  deployments and providers' models. A deployment's own route starts with one tier, the deployment.
  An admin changes it in the deployment's **Routing and fallback**, on its page: targets in **one
  tier share** the requests (local deployments by load, provider models by weight), and a **later tier**
  is used only when the earlier ones cannot serve. A later tier may hold another local deployment
  ([Share requests between two local deployments](how-to.md#share-requests-between-two-local-deployments))
  or a provider model. An admin can also make a **provider model**, a name of its own for a provider's model, on
  **Cloud → Provider models**.
- **Local first.** A request goes to the next tier only before its answer starts, and only when the
  local tier is unavailable, **busy** (every replica at its deployment's *Concurrent requests*), or
  answers 429 or 503. A prompt too long for the local context spills only if the route says so.
- Each API key's **cloud** setting decides whether its requests may leave your network: **Local only**
  (the default, and every key from before 1.2), **Local first, cloud when busy**, or **Local first, plus cloud models** (cloud-only models
  too). A route marked **Local only**, and a request with `X-Forgeyard-Local-Only: 1`, never leave
  either.
- The **cloud policy** (an admin's choice on **API keys**) is two values in one: what new keys get,
  and the most people may give their own keys. *Local only for everyone*, *Local only by default; people may choose cloud when busy*, *Cloud when busy by
  default* and *Cloud when busy by default; people may add cloud models* name the usual pairs; *Custom* shows both.
- A provider is **outside your network** (it costs money, and only keys allowed to use the cloud
  reach it) or **inside** it (every key reaches it and no budget applies). A new provider gets the
  tick its kind and its address suggest; an admin confirms it.
- Answers name who served them in `X-Forgeyard-Target`. Usage counts local and cloud apart.

[Cloud providers](cloud-providers.md) has the details for each provider.

## Cost and budgets

- **Cost.** Every request is priced once, when it finishes. Local replicas and providers inside your
  network cost 0. A cloud request costs what the provider reports (OpenRouter does), or else its
  tokens at the provider model's **prices** in US dollars per million tokens, which an admin enters
  or refreshes from OpenRouter's public list. A cloud request whose model has no price is counted as
  *without a price*, not as 0. **Usage** → **Cost** shows the cost per day, key, person, model or
  provider. It is Forgeyard's estimate of what the providers charge, not their invoice.
- **Cloud budgets.** A cloud budget is what cloud requests may cost per calendar month (UTC), in US dollars:
  a key cloud budget (set by the key's owner, or by an admin, which locks it), a personal cloud budget
  (by an admin), a team cloud budget (by an admin) or a provider's cloud budget (by an admin). They count
  cloud spend only and reset on the 1st of each month at 00:00 (UTC). Before a request goes to a cloud provider, its largest possible cost is
  **reserved** against every budget that applies; a budget that cannot cover it keeps the request
  from that provider. The request then stays local if it can, and fails with **402** only when
  nothing else can serve it.
- **Alerts.** At 80% and at 100% of a cloud budget, Forgeyard writes one event to the **Audit log** and
  shows a warning on **API keys**, **Usage** → **Cost** and the provider's page.

[Cost and prices](cloud-providers.md#cost-and-prices) and [Cloud budgets](cloud-providers.md#budgets)
have the details.

## Roles

| Role | Can |
|---|---|
| `admin` | everything: users, machines and their GPU access, the model catalog and engines, cloud providers and routes, the audit log, everyone's keys, limits and cloud settings |
| `operator` | deploy models; everything a user can |
| `user` | look around, use deployed models in the Playground and with their own API keys, see their own usage |

The **owner** is the first account. It is always an admin and cannot be demoted, disabled or
deleted, so nobody can lock administration out. New people get a one-time link to set their own
password; self-registration is off unless `REGISTRATION=approval`.

## Teams

A **team** (1.6.1) is a group of people who share API keys, deployments and a monthly cloud budget. Teams are flat:
no team inside another, and one install is one organisation. An install has no team until an admin makes one, and
then nothing changes for keys, deployments or usage that have no team.

| Team role | Can |
|---|---|
| `member` | see the team's page, its members and its deployments |
| `operator` (1.7.1) | what a member can; see the team's machines and the shared pool; deploy for the team, and stop, start, change (the engine version and extra arguments too) and delete its deployments |
| `manager` | what an operator can; add people as members and remove members; make, change and revoke the team's API keys; see the team's usage |

A team role is a second layer next to the install-wide [role](#roles) (`admin` or `user` since 1.7.1). Admins do
everything for every team, and only admins make, rename and delete teams, choose managers and operators, put
machines in teams and set a team's cloud budget.

- **Team machines (1.7.1).** A machine may be in several teams. A team's operators and managers see its machines,
  and its deployments place only on them once it has any; a team with none, and a deployment without a team, place
  anywhere. A machine in no team is in the **shared pool**: every operator (of any team, or a person an admin ticked
  **May deploy on shared machines** for on **Users**, `pool_operator`, which every install-wide operator from before
  1.7.1 became) sees it and deploys on it, and
  any operator manages the deployments without a team. Plain members and users see no machine: a deployment on a
  machine they do not see shows no machine and no events. Only admins see machine addresses, host names and network
  settings.

- **Team keys.** A key made for a team belongs to the team, not to the person who made it. It keeps working when
  that person is disabled or deleted, and stops when it is revoked. Its team is fixed when it is made: to move a
  key, make a new one.
- **Usage.** A request counts to the team of the key that made it. Personal keys and the Playground count to no
  team. **Usage** has a *Team* split (admins), and a team's managers see the team's usage.
- **Budget.** A team's monthly cloud budget is reserved and alerted like the others ([Cost and
  budgets](#cost-and-budgets)): a team key's cloud requests count to the key's budget and the team's, never to a
  person's.
- **Deleting a team** is refused while one of its keys still works (`409 team_has_keys`) or a deployment belongs to it
  (`409 team_has_deployments`). Its revoked keys go with it; usage rows keep its id.

## GPU hours

**GPU hours** (1.6.1) say how much GPU time each deployment held: what its replicas took from the cards, whether they
answered one request or a thousand. Nobody else can use a card (or the part of it) a replica holds, so this is what a
deployment costs the machines. **Usage** → **GPU hours** shows them by deployment, team, machine and GPU model, and a
deployment's page shows its GPU hours and busy share this month.

- **When it counts.** From the moment a replica's engine starts until its cards are free again. Not while the replica
  downloads its model, engine or image (on a slow network that can take hours), not once someone stops it, and not
  while its deployment is asleep: a model that sleeps when idle stops counting. Every 5 seconds the server adds the
  time since its last count, so a start or a stop can be off by up to 5 seconds.
- **How much.** A card a replica holds alone counts 1 per hour; a replica on two cards counts 2. A shared card counts
  the reservation's share of the card's memory: 20 GiB of an 80 GiB card is 0.25 per hour. A CPU replica holds no
  GPU: its reserved RAM × hours (GiB·h) is shown instead.
- **Busy share.** Of that GPU time, the part when at least one request was in flight through this server. A deployment
  that holds a card and is rarely busy is a candidate for [sleeping when idle](#sleep-when-idle).
- **Per GPU model.** An A100 hour and a Radeon APU hour are not the same thing, so the hours are kept per GPU model and
  are not converted into each other.
- **What it is not.** Not utilisation (how hard the card worked), not the card's power, and not a limit: in the
  community edition GPU hours are shown, never enforced. They count only while the server runs: **when the server is
  down nothing is counted**, even if the replicas keep running on their machines. The Usage page says since when this
  server has been counting. Days are UTC days, months UTC calendar months, as for budgets.
- **Teams.** A team's deployment counts to the team. Moved to another team, its hours from then on count to the new
  one. A team's managers see their team's GPU hours; admins and operators see every deployment's.

## Sign-in and sessions

- Passwords have at least 12 characters, and common passwords are refused. Repeated failed sign-ins
  make each further try wait (`LOGIN_FREE_FAILURES`, `LOGIN_IP_FAILURES`).
- A session ends after 2 hours without a request, and after 7 days in any case
  (`SESSION_IDLE_MINUTES`, `SESSION_MAX_DAYS`).
- On **My account**, you change your password (your other sessions are signed out) and see every
  browser signed in as you, each of which you can sign out. An admin can sign someone out everywhere,
  disable them, or give them a new set-password link on **Users** (the owner's only to the owner).
- **Two-factor sign-in** (1.6.0) is each person's choice unless an admin requires it of admins or of everyone:
  with an authenticator app added in **My account**, signing in also asks for its 6-digit code (or one of 10
  single-use recovery codes). Wrong codes count like wrong passwords. When it is required, people without one get
  a grace period (7 days by default); after it they can only add one. An admin can reset someone's two-factor
  sign-in on **Users**; the owner's is the owner's own, or reset with `forgeyard users reset-mfa` on the server
  host. It applies to signing in to the console only: API keys work as before. See
  [Turn on two-factor sign-in](how-to.md#turn-on-two-factor-sign-in) and
  [Require two-factor for everyone](how-to.md#require-two-factor-for-everyone).
- **Single sign-on** (1.6.0): an admin can set one OpenID Connect identity provider (Keycloak, Authentik, Entra ID,
  Google) on **Users → Sign-in**, and people then also sign in through it. Its accounts are matched by the provider's issuer and
  subject, never by e-mail; someone new waits for approval (or gets an account at once from allowed e-mail domains),
  and an existing account is linked by its owner in **My account**. The provider does its own two-factor sign-in. See
  [Sign in with single sign-on (OIDC)](how-to.md#sign-in-with-single-sign-on-oidc).
- The **Audit log** (admins) records sign-ins, failed sign-ins, changes to accounts, machines, models,
  keys and providers, and budget alerts.
