# Changelog

All notable changes are recorded here, in the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
format. Versions follow [Semantic Versioning](https://semver.org/); each milestone is one minor
version until 1.0.

## [Unreleased]

### Preview only (not for a release)

- The four budgets are always called a **cloud budget** with whose in front: **Personal cloud budget**, **Key cloud
  budget**, **Team cloud budget** and **{provider}'s cloud budget** (zh-TW 個人雲端預算 / 金鑰雲端預算 / 團隊雲端預算 /
  {provider} 的雲端預算; were Monthly budget, Your monthly budget, Budget, Cloud budget this month and more). Where a
  name is shown: "ursula's personal cloud budget", "Key laptop's cloud budget", "Team ml's cloud budget", "openai's
  cloud budget". Every amount field reads **Monthly cloud budget (USD)**, and each budget carries one note: counts
  cloud spend only, local runs are free, resets on the 1st of each month at 00:00 (UTC) (the date where the page
  already showed it). The **Personal cloud budget** panel on API keys says where it is set: "Set by an admin in
  Usage → Cost", a link to Usage → Cost for admins. The request log's `budget` reason reads **Moved on: cloud budget
  used up** (zh-TW 改走下一層：雲端預算已用完; was Spilled: budget): a budget kept the request from a tier's provider
  and a later tier, local or another provider, took it. The same words in the audit actions, notification events,
  Setup health titles, the `budget_exhausted` and `budget_unpriced` messages, the key-lock error and the
  notification texts ("used 82% of its cloud budget"), and in the guide (the guide's `#budgets` anchors stay).
  Console change; server messages only (no API shape change).
- Long text no longer squeezes the layout (an audit of every page at 1440, 1024, 768 and 390 px in both languages):
  column headings stay on one line (narrow tables scroll inside their box instead of stacking 上/下/文 one character
  per line); on phones a segmented control that does not fit wraps whole buttons onto a second row instead of
  stacking "Search Hugging Face" three high; a provider's add-model row puts its buttons on their own row below
  1171 px; GPU time's figure explanations wrap under the figure instead of running out of the box (768 px scrolled
  sideways); an engine card's update and trial chips wrap instead of being cut; a model card's facts line wraps
  instead of losing the licence; an engine card's description on a model's Engines tab is shown whole; in Add a
  model a long "In the catalog as …" chip moves to its own line instead of squeezing the source to a few letters.
  Text still cut to fit carries the whole text in its title: header figures whose value is text, the deployment's
  endpoint name and a model's licence figure, a catalog card's model name, a machine card's hardware line and a
  recommended model's source. Console change.
- A key's cloud setting, explained: the three choices have plainer
  help without `/v1/models`, and a small diagram beside them (below them on phones) shows what the chosen one does:
  requests leave the key for your machines (two replica slots); when both are busy the next one waits in a queue
  (Local only) or crosses the company network to a cloud provider (the other two); with Local first, plus cloud
  models some go straight to a model that exists only at the provider. It follows the chosen level,
  loops every 4 seconds, uses the theme's colours in every look and in night mode, has the same in words for screen
  readers, and stands still when the system asks for less motion. Also in a key's Limits editor. Console change.
- Under the admins' **Cloud policy** on API keys, a folded note **How these settings combine**: the strictest of the
  policy, the key's own setting, a model's Local only and budgets wins; lowering the cap applies at once but keeps
  people's own setting; admins' settings and own keys are not capped; a policy change rewrites no key; the
  Playground uses no key; a model's Local only beats any key setting and a key set to Local only skips cloud tiers; the default never goes above the cap.
  Console change.
- The three cloud levels of a key are renamed so the names say the only difference between them: **Local only**,
  **Local first, cloud when busy** and **Local first, plus cloud models** (zh-TW 只用本機 / 本機優先，忙時改送雲端 /
  本機優先，也能直接用雲端模型; were Never / When local is busy / Allowed). The keys table shows short chips (Local
  only, Cloud when busy, Plus cloud models) with the full name and help in their title. In the diagram the
  cloud-only model is lit and marked "direct" for the last level only. The admins' **Cloud policy** presets speak
  in the same terms and drop "spill": Local only for everyone; Local only by default, people may choose cloud when
  busy; Cloud when busy by default; Cloud when busy by default, people may add cloud models. The same names in the
  advisor's findings and the guide. Stored values (`off`, `fallback`, `on`) and the API do not change.
- On **Users**, the checkbox "Operator of the shared pool" is now **May deploy on shared machines**, with what it
  allows in its title (and read out as its description): machines that belong to no team; a team's own machines
  follow the person's role there; admins always can. The Machines page's empty text and the guide say the same.
- Three switchable looks for the console, to choose from on a preview: `?theme=a|b|c` in the address (kept in this
  browser; `?theme=current` goes back), and a temporary **Theme** chip at the bottom right. Without the flag the
  console looks as before. **A**: Traditional Chinese text in a CJK system font first (no web font), larger and
  bolder page titles, line height 1.7 for Chinese and 1.6 for English, body text in a deep blue-black. **B**: A plus
  a warm off-white page, groups set apart by soft tints instead of borders, rounder cards with light shadows, and
  the orange kept to the primary button, the current menu entry and key marks. **C**: B plus empty lists that show
  an example row and the one action that fills them (Machines, Serving, Fine-tuning, API keys, Usage), and one
  numbered step style (the add-machine drawer's) for numbered steps and the deploy form's sections. The chip,
  `web/src/lib/theme.ts` and the variants not chosen are removed once one is picked. Console change.
- Day and night for the console: a sun/moon button in the top bar (on phones next to the menu button) switches
  between the day look and a night look, and the new look spreads out as a circle from the button (about half a
  second; at once in browsers without view transitions or when the system asks for less motion). The choice is kept
  in this browser; until one is made the console follows the system's light/dark setting, set before the first
  paint so a dark system never sees a light flash. Every look of the preview (the current one, A, B and C) has a
  night version: deep, slightly warm surfaces, raised panels lighter than the page, the same orange accent, text at
  least 4.5:1, and night colours for charts, code and log blocks, chips, tables, inputs, menus, the drawer and the
  memory bars. The hard-coded edge and text colours of notices and chips became colour tokens. Console change.
- One layout for a machine's and a deployment's own page. The header has the name (in the normal font), a larger
  coloured status pill and one main action for the state (a deployment: **Start** when stopped, **Stop** when
  running, **Wake now** when asleep; a machine: **Deploy here** when online, **Update the agent** when its agent is
  behind); the other actions (Edit, Revoke, Remove, Delete, Recent requests, Stop while asleep) are in a **⋯** menu,
  and Remove and Delete still ask first. Then a row of summary tiles (a machine: GPUs Forgeyard may use, free memory,
  what runs there, the agent; a deployment: ready replicas, requests in 7 days, p50 / p95, GPU hours this month), a
  row of links to the sections, the sections, and **Settings** at the bottom, each folded to one line with its
  current value (a machine: Internet access for downloads, Engine images, Teams, GPU access and runtimes, Agent
  details, Update the agent, How the gateway reaches replicas; a deployment: When not in use, Routing and fallback).
  A link to `#update`, `#engine-images`, `#gpu-access` or `#routing` opens its setting. Models in cache and Events
  show the first 5 with **Show all**. The intros of Engine images, Teams, Routing and fallback and the gateway panel
  are one sentence; the rest is in the guide. Console change.
- A machine's and a deployment's own page are tabbed. A header card stays above every tab: the name, kind and
  status pill, one big number (a machine: free GPU memory; a deployment: ready replicas), the main action and the **⋯**
  menu, and one row of key figures (a machine: GPUs Forgeyard may use, free RAM, what runs there, models in cache,
  agent version, last heartbeat, platform; a deployment: requests and errors in 7 days, p50 / p95, GPU hours this
  month, the model name and its endpoint). Below it, pill tabs, each with one kind of content: a machine has
  **Overview**, **Memory**, **Running**, **Model cache** (the whole list), **Settings** and **Details** (the agent's
  facts, the heartbeat, how the gateway reaches replicas); a deployment has **Overview**, **Replicas** (with Try it),
  **Memory**, **Routing** (the gateway and Routing and fallback), **Output**, **Events** and **Settings** (When not in
  use). **Overview** opens first: one line that says how the thing is doing and why ("Healthy: 3 usable GPUs with
  132 GiB free", "Needs attention: offline for 3 h, last heartbeat 10:42", "Stopped by tony 3 h ago", "Failing:
  replica #0 (failed): …"), then four cards, each with a Good / Neutral / Attention chip, a small chart and one or two
  sentences (a machine: GPU use, Running, Model cache, Agent; a deployment: Traffic, Latency, Replicas, Memory) and a
  link to its tab. The tab is in the address (`?tab=memory`), so Back and Forward move between tabs, and a link to a
  section (`#update`, `#engine-images`, `#gpu-access`, `#routing`, `#cloud-fallback`) opens the tab that holds it and
  scrolls to it. The tabs follow the keyboard pattern for tabs (arrow keys, Home, End); on phones the tab row scrolls
  sideways and the key figures take two columns. The section links and the summary tiles are gone. Console change.

### Changed

- Usage → Overview and Cost: one range and one grouping for the whole tab (#681). The **Over time** chart drew the
  last 30 days whatever the top bar said, and had its own **Split by** and **Daily / Weekly / Monthly**, so Cost
  showed two sets of filters. The chart now draws one point per day over the range at the top (**Today** is one
  point: usage is counted per UTC day, not per hour, and the caption says so) and one line per group of the
  grouping at the top; Overview keeps **Show**. The 13-week and 12-month views are gone with the chart's own
  controls. The top bar stays in view while the page scrolls, and on Cost this month's budgets come after the
  totals, chart and table, which the bar changes. Console change.
- Usage tiles (#682): requests, errors, tokens, latency p50 and p95 on the first row; media, speech, video, images
  and app traffic on a second row, each only with data. A tile's value no longer wraps; its detail ("390,741 in ·
  193,550 out") is a small line of its own. Console change.
- **Models → Add a model → Recommended** is filtered by type first (#684): a row of chips (All, Chat, Vision,
  Embeddings & rerank, Speech to text, Text to speech, Images, Video, Detect & classify), each with its count and
  shown only when the list has entries of that type; All is chosen when the panel opens. A chat model that takes
  images is under Chat and Vision. Inside a type the list keeps its groups (Qwen3, other chat models …). **Fits my
  machines** keeps the entries that fit on a machine now, and each entry says "Fits now on <machine> (GPU #n)" or
  "Needs N GiB of GPU memory; no machine has that free now". The API adds `fits_on` to each entry of
  `GET /api/models/recommended`: the machines one replica would fit on now, `[{name, gpus}]`, checked by the same
  per-machine placement as the suggestion of an inspection, with the entry's `memory_gib` as the amount. No
  migration; an older console ignores the field.
- **API keys** has one name for making a key (#683): **New key** opens the form and is hidden while the form or the
  new key is shown; the form's button is now **Create** (zh-TW 建立), and the empty states and the Usage page's empty
  state say **New key** too (the Usage page's button opens the form).
- Models → Engines is a list grouped by the kind of model each engine serves (chat and text; embeddings, rerank and
  classification; speech; images and video; vision), one row per engine: its name with *Built-in* or *Custom*, what
  it serves, the hardware it runs on, its version, and the last check for newer versions in its own column, with
  **Review** when there is a newer version or build (#686). A line above the list counts the engines and those with
  a newer version, with the last check and **Check again**. The image, the description, the variants and the
  offline commands are on the engine's page (the row's name opens it); a custom engine's **Edit** and **Delete**
  are in the row's **⋯** menu. On a phone each row stacks. Later on the preview (2026-12-30) the rows became cards;
  see the next entry.
- Models → Catalog and Engines as cards, and a model's and an engine's page as a header card with tabs, like the
  Machines pages (preview, Tony 2026-12-30). **Catalog**: chips count the models of each type (Chat, Embeddings &
  rerank, Text classification, Speech, Images, Video, Vision, LoRA adapters) and filter by it (`?type=`, **All**
  first); one card per model with its type mark, name and source, whether it is deployed, in cache on N machines or
  not downloaded, one dot per machine (in its cache or not; one request per machine to the existing cache API), one
  line of facts (format, size, parameters, licence), the engines it runs on (an adapter: its base), and Deploy with
  **⋯**. **Engines**: chips count the engines, those with a newer version and each kind of hardware, and filter
  (`?filter=newer|nvidia|amd|cpu`); one card per engine, still grouped by the kind of model it serves. The
  temporary `?layout=cards` flag is gone. **A model's page**: the big number is the GPU memory one copy needs (else
  its size), figures for task, format, size, parameters, context, licence, deployments and caches; **Deploy** as the
  main action, Download to…, Display name and Remove in **⋯**; tabs Overview (a verdict: ready, not downloaded,
  machines offline, does not fit, no engine, adapter; four cards), Machines, Deployments, Engines, Files, Details.
  **An engine's page**: the big number is its version with the last check under it; figures for what it serves,
  hardware, image, variants and the last check; **Review update** as the main action when newer, Try it out,
  Download to…, Copy / Edit / Delete in **⋯**; tabs Overview, Variants (with Machines), Models it runs, Updates (newer
  versions, a copy's source, trials), Offline, Details (with Parameters). Old `#section` links open the tab that
  holds the section. No API change. Console change.
### Added

- **Add a machine** is a side panel in four steps (#685, preview): where the agent runs (Linux service, Docker, Windows
  (WSL2), from source) and on what hardware (NVIDIA, AMD, CPU only), with what that choice needs; an optional check
  command for that choice; the join command for exactly that choice, with the time left on its token; and a live wait
  that turns into the new machine when it joins, with **Add another machine**. The join token is made only when the
  command step is reached, so its 15 minutes no longer run while the choice is made. After 3 minutes without the
  machine the panel lists the likely causes for the chosen platform; a token that ran out or was cancelled offers a
  new command in place. API: `GET /api/machines/join-tokens/{id}` says whether a token is `unused`, `used` (and by
  which machine), `cancelled` or `expired`; admins only, like the other join-token routes. No migration. For the
  preview only, `?add=classic` on the Machines page still opens the previous inline card.
- Cloud page: the **Cloud models** tab is now **Provider models** (zh-TW 供應商模型), and the same name is used
  wherever the console, the guide and error messages named such a model (#688). The tab says that these models run at
  the provider, not on your machines, and that requests to them leave your network. The page stays **Cloud**; a
  key's cloud setting and the usage filter "Local or cloud" are unchanged. Console change only; no API change.

## [1.8.1] — 2026-12-30

Fine-tuning (#41): LoRA and QLoRA fine-tuning of chat models from the console and `/api/training/*`, on NVIDIA and AMD
GPUs and on CPU machines, with a training window, preemption by serving (the job saves a checkpoint and resumes),
retry from a checkpoint, charts in the style of Weights & Biases, job comparison, and adapters deployed with vLLM in
one click. The enterprise edition adds approval before a job runs and scheduled jobs. Also the high-availability
follow-ups (#571, #572, #573). 1.8.1 is 1.8.1rc3 plus the console fixes below; it was verified on real machines before
this release (`docs/verified-hardware.md`, #583). What is new since 1.8.0 and how to upgrade: the release candidates'
notes below.

**Upgrade notes from 1.8.0.** Back up the data folder: the server migrates the database at start (the 1.8.1rc1
notes). **Update the agents to 1.8.1** on every machine that trains or serves next to a training job; a 1.8.1rc3 agent
runs the same agent code. The first training job on each machine pulls `forgeyard-train:1.8.1-cuda` (NVIDIA) or
`forgeyard-train:1.8.1-rocm` (AMD); pull it beforehand to skip that wait. Fine-tuned adapters are served by vLLM only
for now; llama.cpp machines can train, and their adapters are served on a vLLM machine (#680). An extension must be its
build for 1.8.1. From 1.8.1rc3: no migration and no agent change besides the version; `run_seconds` restarts at zero
after Start over (#674).

### Changed

- Acceptance scripts: the two-cats test image (COCO val2017 000000039769) now comes from the same file on Hugging Face
  (`huggingface/cats-image`, pinned to a revision) instead of `images.cocodataset.org`. On 2026-12-30 that host served
  it at about 600 bytes a second from the lab, so the regression refused to start for over an hour; the Hugging Face
  copy is byte for byte the same file and loads in under a second. Tests only; no server or agent change.

### Fixed

- Console at phone width (#673, #675). The open menu at 390x844 was about 900 px tall and did not scroll, so **Sign
  out** showed 3 px and the language buttons could not be reached (at 390x667 Notifications, Backups, Guide and My
  account were cut off too); the menu now scrolls within the screen below the 56 px bar. The guide's **繁體中文**
  button wrapped one character per line (32 px wide, 80 px tall) at 390 px; it now stays on one line. Console change.
- The compare page's loss rows took the last loss of every stored point, so a job started over showed the dropped
  attempt's loss (0.107 where its own page said "Latest training loss —"), and a running or waiting job's newest loss
  was listed under **Final training loss** (#674). The rows, now **Training loss** and **Validation loss**, use the
  current attempt only, as the job page does since #663, and mark the value of a job that has not finished
  "(latest)". **Start over now resets the training time too** (Tony's call on #674): the API field `run_seconds`, and
  with it **Trained so far** / **Training time** on the job page and the compare page, counts only the attempts after
  the last Start over (0 until the new attempt reaches a step; before, the dropped attempt's 1 min 02 s stayed). A
  retry or a resume after a stop still adds the attempts it continues from. Server and console change; no agent
  update.
- A job stopped by the training window got the event "Stopping: the training window closed at 01:00 (UTC) …" when an
  admin changed the window at 22:57 so that it was no longer open: 01:00 was the window's end, not the time it closed
  (#676). The event now names the window and says it is closed now ("Stopping: the training window (23:30 to 01:00,
  UTC) is closed now; …"); the event's own time is when the job was stopped. Its code and data are unchanged. Server
  and console change; no agent update.

## [1.8.1rc3] — 2026-12-30

Third release candidate of 1.8.1. It fixes a race in the agent (#662): a trainer stopped for a serving replica could
still be saving its checkpoint on the shared GPU when the serving replica started. Also: the training time counts from
the first step, and fixes to the fine-tuning job pages (#663, #664). Real fine-tuning runs on NVIDIA and AMD passed on
1.8.1rc2 (#583); the final 1.8.1 follows the preemption rerun and the full regression on this candidate.

**Upgrade notes.** No migration. **Update the agents to 1.8.1rc3** for the fix to #662; a 1.8.1rc2 agent keeps
working with a 1.8.1rc3 server, without the fix. **New trainer image:** the first training job on each machine after
the upgrade pulls `forgeyard-train:1.8.1rc3-cuda` (NVIDIA) or `forgeyard-train:1.8.1rc3-rocm` (AMD); pull it on the
machine beforehand to skip that wait. `run_seconds` now counts from each attempt's first step, so the time of a job
that waited for a download is shorter than in 1.8.1rc2 (#663). An extension must be its build for 1.8.1rc3.

### Fixed

- Fine-tuning job pages after the 1.8.1rc2 UI pass (#663, #664). "Downloading the base model" was stored again about
  every 20 s while the model downloaded (22 times for one 1.4 GiB model), because the job's system samples came in
  between: it is now one event per phase per attempt. The job's time counted the download as training ("Took 7 min
  39 s" for under a minute of training): `run_seconds` now counts from each attempt's first step, and the page says
  **Trained so far** while the job runs or waits and **Training time** once it is finished (the compare page's row
  too). A job stopped after it had trained in this attempt said it resumes from its older checkpoint's step; it now
  says it resumes from the checkpoint it saves as it stops. The loss key says **Latest training loss** while the job
  runs or waits, from the current attempt only (after **Start over** it no longer shows the dropped attempt's loss),
  and **Final training loss** once it is finished. A queued job that holds a checkpoint while the training window is
  closed showed only the checkpoint panel ("runs there as soon as it has room"); the window notice now shows first,
  with the panel below it. Server and console change; no agent update.
- An agent that got a new desired list while one of its rounds was still at work on the older one (pruning the
  engine caches or the training job directories) could start the new list's replicas in that round, beside the
  replicas the new list takes away (#662). A trainer taken away for a serving replica was still saving its
  checkpoint on the shared GPU when the serving replica started, and the status for the stopped trainer came only
  after it. Each round now works from one desired list from start to end: a list that arrives during a round is the
  next round's, which first stops what it takes away, and that round starts at once instead of after the agent's
  next tick. Agent change; 1.8.1 agents.

## [1.8.1rc2] — 2026-12-29

Second release candidate of 1.8.1. On 1.8.1rc1 every fine-tuning job on an NVIDIA GPU failed at step 0 with "Failed
to find C compiler" (#654); the CUDA and ROCm trainer images now carry a C compiler. Also: a model added before 1.7.2
can be fine-tuned (#655), the step a stopped job stopped on keeps its metrics (#656), and fixes to the fine-tuning job
pages (#646, #647, #648). The final 1.8.1 follows real fine-tuning runs on NVIDIA and AMD on this candidate (#583).

**Upgrade notes.** No migration. **Update the agents to 1.8.1rc2** on the machines that train: the metrics of the
step a stopped job stopped on are stored only when the machine's agent is this version (#656). A 1.8.1rc1 agent keeps
training without it; a 1.8.0 agent still declares no training, as in 1.8.1rc1's notes. **New trainer image:** the
trainer image's tag follows the server's version, so the first training job on each machine after the upgrade pulls
`forgeyard-train:1.8.1rc2-cuda` (NVIDIA, about 3.4 GB to download) or `forgeyard-train:1.8.1rc2-rocm` (AMD); the job's
events say so while it waits (#656). Pull it on the machine beforehand to skip that wait. The `1.8.1rc1` trainer
images cannot train on NVIDIA. **No need to re-add older models to train them:** a chat model added to the catalog
before 1.7.2 can now be fine-tuned as it is (#655). A base model that lacks a size the estimate needs is refused when
the job is made, with 422 `model_lacks_<field>`, instead of failing at its first placement. A training job's answer
has the new field `run_seconds` (#647). An extension must be its build for 1.8.1rc2.

### Fixed

- Tests: the training tests place jobs with their own `dispatch.tick(...)`, while the app's training loop also ran a
  round every 5 s on the real clock. On a slow host that round placed a job first and the test's tick found nothing
  (EE-TRN-007 failed once on PostgreSQL). The app's loop is now idle in every test that uses the `people` fixture,
  here and in the enterprise package (#652).
- Fine-tuning job pages after the 1.8.1rc1 UI pass (#646, #647, #648). A job waiting for a machine stored a new event
  each time the machine's free memory changed by 0.1 GiB (two in 20 seconds; thousands over a day): it now stores one
  per change of reason (which machine, why it does not fit). "Running for" and "Took" counted the time a failed job
  sat before its retry: the time is now the sum of the spans the job ran (`run_seconds` in the job's answer), a queued
  job shows "Trained so far" instead of "Running for", and the status hint of a queued job gives way to the panel or
  notice that says why it waits. A failed job's hint pointed to a message "below" that is above. A succeeded job whose
  adapter was deleted no longer says the adapter is on the Models page, and **Create again** leaves out a dataset or
  base model deleted since, saying which. Layout: the X axis label no longer wraps at 390 px, the pace line never
  starts with a stray dot, the training window banner has one icon, an adapter's model page writes "LoRA, rank 8",
  the jobs table has a gap above the Training window panel, and the compare page's settings table fits two jobs on a
  phone and says when it scrolls sideways. Server and console change; no agent update.
- **CUDA fine-tuning jobs no longer fail at step 0 with "Failed to find C compiler"** (#654). TRL's chunked log-prob
  kernel runs on Triton on CUDA, and Triton compiles a small C stub on its first GPU use; the `-cuda` and `-rocm`
  trainer images now carry `gcc` and `libc6-dev` (the CPU image has no Triton and is unchanged). The trainer's
  `selftest.py` now compiles Triton's GPU driver stubs first, so it fails on a CPU when the compiler is missing, and
  CI's `train-image` job builds the CUDA image and runs the self-test in it. Agents need no update; the server pulls
  the new trainer image with the release.
- Fine-tuning (#655): a chat model added to the catalog before 1.7.2 can be fine-tuned. Its entry has no
  `intermediate_size`, and the training estimate now works it out from the parameter count, as the adapter slots do;
  before, such a job was accepted and failed 5 seconds later with `estimate_failed`. A base that lacks a size the
  estimate cannot do without is refused when the job is made: 422 `model_lacks_num_hidden_layers`,
  `model_lacks_hidden_size`, `model_lacks_vocab_size` or `model_lacks_parameter_count`, and an `estimate_failed`
  message names the one missing field.
- Fine-tuning (#656): the metrics of the step a stopped job stopped on (where its checkpoint is) are stored, and an
  ended trainer's last step is stored once, not twice. A `Stopping: ...` event for a job without a checkpoint no longer
  says it resumes from its newest checkpoint: it starts again from step 0 while the trainer was still loading, or
  resumes from the checkpoint the trainer saves as it stops. A failed job's page shows the last line of the trainer's
  log first, above the whole message. A job's events say when its machine downloads the base model and pulls the
  trainer image before the first step, with the size.

## [1.8.1rc1] — 2026-12-28

First release candidate of 1.8.1: single-machine LoRA and QLoRA fine-tuning (#41), from a dataset upload to a
deployed adapter, with training curves, compare, a training window, retry from a checkpoint, and serving that comes
first. Also memory estimates for Qwen3.5 hybrids and GGUF MTP blocks (#634, #635), and for the enterprise edition
agent requests and tunnels through any server (#571, #572). The final 1.8.1 follows real fine-tuning runs on NVIDIA
and AMD on this candidate (#583).

**Upgrade notes.** Migration 0036 is additive: it adds the tables `datasets`, `training_jobs` and `training_events`
and the column `gpu_usage_daily.training_job_id` (0 on every existing row), and adds that column to the table's
unique slot index; no existing row changes. Back up the data first, as for every migration. **The agent changes:**
update the agents to 1.8.1rc1 on the machines that should train or serve a trained adapter. Only a 1.8.1 agent
declares training (`runtime_info.training`), and the server sends training jobs, and deployments that serve a trained
adapter, only to machines that declare it; an older agent keeps its deployments and is never sent either. The
1.8.1rc1 agent also has two fixes of its own: a replica replaced while it was still starting no longer runs beside
its replacement (#598), and a cancelled training download names the training job (#609). The first training job on a
machine pulls the trainer image `forgeyard-train:1.8.1rc1` (`-cuda` on NVIDIA, `-rocm` on AMD). **Models already in
the catalog keep their old estimate:** a Qwen3.5 model (#634) or a GGUF file with MTP blocks (#635) added before this
release is still estimated too high, because the layout is read when a model is added. Remove it from the catalog and
add it again (a deployed model cannot be removed: delete its deployments first, or add it again under another name).
**New server setting `training.failed_checkpoint_days`** (7 when not set; 0 to 90; admins set it on the Fine-tuning
page or with `PUT /api/training/settings`): a failed job's machine keeps the job's checkpoints that many days, so the
job can be retried from them; until then they stay in the machine's model cache. 0 deletes them when the job fails,
as before. On a PostgreSQL database whose time zone is not UTC, API times now end in `+00:00` (#554). An extension
must be its build for 1.8.1rc1.

### Added

- Fine-tuning, the trainer (#41, #576): Forgeyard's own trainer image (`images/train`, published as
  `docker.io/tonyhuang1101/forgeyard-train`: X.Y.Z for the CPU, X.Y.Z-cuda for NVIDIA, X.Y.Z-rocm for AMD) runs one
  LoRA or QLoRA job with TRL's SFTTrainer and PEFT (bitsandbytes for QLoRA). Its program reads the job and the
  dataset, writes one line of metrics per step, saves a checkpoint at least every 15 minutes, exits 75 with a
  checkpoint when it is stopped and resumes from it at the next start, and writes an adapter that 1.7.2's adapter
  checks accept (the base's repository, no `modules_to_save`, the linear layers only). Trainer recipes are a new
  recipe kind (`kind: trainer`); the built-in `trl-lora` runs the image (QLoRA on NVIDIA; LoRA on NVIDIA, AMD and
  CPUs). Admins can add custom trainer recipes through the recipes API; they are never offered as engines. A job takes
  `trainer` (default `trl-lora`); `GET /api/training/trainers` lists them; new error codes `trainer_not_found` (404)
  and `method_not_supported` (422). The memory a job needs is estimated from the base's config and the job's numbers
  (not yet calibrated on hardware). Licences: torch BSD-3-Clause; transformers, PEFT, TRL, accelerate, datasets
  Apache-2.0; bitsandbytes MIT. Releases build and push the three trainer images; the Docker Hub token must be allowed
  to push to `forgeyard-train` too. Jobs do not run on machines yet: that comes with the dispatcher (#577).
- Fine-tuning, jobs run (#41, #577): the training dispatcher places each queued job, oldest first, on an online
  machine whose agent trains (1.8.1 agents: **agents need an update** to take training jobs; an older agent is never
  sent one), on the job's team's machines when the team has some, trying the machine of its last attempt first. The
  first variant of the job's trainer recipe that matches a card (or the CPU), trains the job's method and fits runs it:
  a GPU variant takes one whole card with the training estimate free, a CPU variant holds the estimate in the RAM.
  The agent downloads the base model like a deployment's, fetches the dataset from the server with its machine
  credential (checked against its SHA-256), and gives the trainer `${TRAIN_IN}` and `${TRAIN_OUT}`. The trainer's
  metrics become job events (`type: metrics`, with `step`, `train_loss`, `valid_loss`, at most one every 10 seconds
  per job plus each evaluation and the last step); `trained_tokens` and `checkpoint_step` are kept. Exit 0: the job
  succeeded; exit 75: back in the queue, resuming from its checkpoint on that machine; anything else: failed, with the
  end of the trainer's log in `error.message`. Cancelling a running job stops its trainer (after the recipe's
  `stop_grace`, 120 s for `trl-lora`, to save). A machine removes a finished job's directory. GPU time (or, on a CPU,
  RAM time) is counted per job in the usage rows (`training job <id>` when grouped by deployment).
- Fine-tuning, the adapter (#41, #578): when the trainer exits 0, the agent sends the adapter
  (`adapter_config.json`, `adapter_model.safetensors`) to the server, which keeps it under `data_dir/adapters/` and
  makes it a catalog entry: task `adapter`, model kind `trained`, for the job's base, named
  `<base>-<suffix or ft>-<6 characters of the job id>`. The job's `fine_tuned_model` names it. A job succeeds only
  then; it fails with `adapter_missing` when the adapter never reached the server and `adapter_invalid` when vLLM
  would not serve it for the base (the checks of 1.7.2's adapters, plus a safetensors header). A deployment of the
  base serves the adapter like one from Hugging Face; its machine fetches the files from the server with its machine
  credential, so the machine needs no access to Hugging Face for it, and only a 1.8.1 agent (the feature `training`)
  is a place for such a deployment (**agents need an update**). Trained adapters cannot be downloaded ahead
  (`trained_adapter`, 422); removing one from the catalog removes its files. Backups do not include
  `data_dir/adapters/` yet.
- Fine-tuning, serving comes first (#41, #579): training jobs are preemptible by default (`preemptible`, which only an
  admin may set to `false`: `not_admin`, 403). A deployment's replica that fits on no machine takes the room of
  preemptible running jobs: on the machine it would choose once they stop, the fewest of them that make it fit,
  newest first. The replica is placed at once (its `placed` event names the jobs; the estimate's preview lists them
  in `stops_training`), the jobs' trainers get the recipe's `stop_grace` to save a checkpoint, the agent starts the
  replica after the trainer has exited, and the jobs go back to the queue and resume from their checkpoint when there
  is room. Needs 1.8.1 agents, like every training job. A training replica's reservation now counts until its trainer
  logs its first step (before, it stopped counting a moment after the trainer started, before a CPU trainer had
  loaded the model, so a second CPU job could be placed into the same RAM).
- Fine-tuning in the console (#41, #581): a **Fine-tuning** page in the menu, next to Usage, for admins and operators,
  with the tabs Jobs and Datasets. Datasets: upload a chat or alpaca JSONL file (the server's refusal shows its line),
  preview the first examples as stored, start a job from one, delete it. A new job is a form: dataset and an optional
  validation dataset, a safetensors chat base model, LoRA or QLoRA and the epochs under Basics; the trainer recipe, the
  other five hyperparameters, suffix, seed, team, and for admins "never stop this job for a deployment" under Advanced
  settings. Every number starts at the recipe's value and has a one-line hint on what raising or lowering it does. A
  job's page: what happens next, the status in plain words, cancel, training curves above the facts (one chart per
  metric the trainer reports: loss, learning rate, gradient norm; smoothing, step or epoch on the x axis, legend items
  that hide and show a line, drag to zoom, hover values), the event log (step lines on request), the hyperparameters
  it ran with and their hints, its memory estimate, **Deploy the adapter** (the deploy form with the base model and
  the adapter ticked), and **Create again** (the form filled from the job). A banner says when the training window is
  closed; admins set the window on the page. In English and Traditional Chinese, server events and estimate parts
  included. API additions for the console: `GET /api/training/datasets/{id}/rows?limit=` (1-20, default 5: the first
  rows as stored, chat); the job's `estimate` (`{device, amount, parts, variant}` once placed, else `null`), each part
  with a `key` and its numbers (`vars`); each training event's `data.code` and the values in its message.
- Fine-tuning, compare jobs (#599): tick 2 to 8 jobs in the Jobs list and press **Compare**. The compare page
  (`/fine-tuning/compare?jobs=<id>,<id>,...`, so the link can be shared) overlays training loss, validation loss,
  learning rate and gradient norm, one colour per job, in the job page's charts (smoothing, zoom, step or epoch); the
  first job ticked is the baseline and is drawn bolder; one legend names every job and hides or shows it in every
  chart. A table puts model, data, method, hyperparameters, duration and final losses side by side, marks the rows
  that differ and highlights values that differ from the baseline; **Only differences** hides the rest. A job the
  viewer cannot load is named in a notice. Console only: it reads the existing job and events endpoints.
- Fine-tuning, GPU memory, utilisation, throughput and time left (#603): while a job runs, the server records one
  sample of its machine every 15 seconds at most, from the heartbeats agents already send (**no agent update
  needed**): the cards the job holds (memory used and total, utilisation) and the job's own GPU memory (1.7.2 agents
  and later; an older agent's samples say `not_reported` and still carry the cards); a CPU job, the machine's CPU
  utilisation. They are stored as training events of type `system` (no migration) and read from the new
  `GET /api/training/jobs/{id}/system` (the job's visibility; at most 2,000 samples, evenly thinned); the events list
  still answers only `message` and `metrics`. The job page draws them in a System group under the training curves, by
  minutes since the job started, and its status line shows tokens per second and the time left while the job runs,
  worked out in the console from the last five metrics lines (nothing new stored).
- Fine-tuning, token accuracy and perplexity (#604): the trainer also writes TRL's `mean_token_accuracy`,
  `eval_mean_token_accuracy` and `num_tokens` to each metrics line; the server keeps them in the `metrics` events as
  `token_accuracy`, `valid_token_accuracy` and `tokens`. The job page charts token accuracy (training and validation,
  as a percentage) and perplexity (exp of the loss, worked out in the console, never stored); the compare page charts
  each job's training token accuracy and perplexity. Lines from an older agent or trainer carry none of the new
  values and show no accuracy chart. Needs the new trainer image; the agent passes the values through unchanged.
- Fine-tuning, the job page reads top to bottom (#602): first what the job is, in four groups (model; data; method;
  time and who created it, with how long the job took or has run so far), then the curves with their explanation
  above them, then the hyperparameters and the memory estimate, then the events.
- Fine-tuning (#597): with a validation dataset the training loss is stored again. A report that ended with an
  evaluation line used to restart the 10-second throttle, so almost no training line was kept; now every evaluation
  line is stored and the newest training line of a report is stored once 10 s have passed.
- Fine-tuning, the training window (#41, #580): an admin may let training jobs run only in some hours of the day,
  for the whole server: `PUT /api/training/settings` with `run_window` (`{"start": "HH:MM", "end": "HH:MM", "tz":
  "<time zone>"}`, or null for any time); `GET` for everyone signed in, with `open` and `opens_at`. Outside the window
  no job starts and a queued job's event says when it opens; when it closes, running preemptible jobs save a
  checkpoint, go back to the queue and resume when it opens again; a job with `preemptible: false` runs to its end.
  Stored as the server setting `training.run_window`: no migration, and without it nothing changes. The audit log
  records `training.settings_changed`. Batches' run window now uses the same code (`forgeyard/runwindow.py`).
- Fine-tuning (#592): a job keeps the device kind of its first attempt. A job stopped on a GPU waits for a GPU and
  never resumes on the trainer's CPU variant, which is 1-2 orders of magnitude slower; its waiting reason says so.

- Fine-tuning, first part (#41): training datasets and LoRA/QLoRA training jobs through the console API
  (`/api/training/datasets`, `/api/training/jobs`, with OpenAI's fine-tuning field names). A dataset is uploaded as
  chat JSONL (OpenAI's `messages`) or alpaca, which is converted to chat; each line is checked as it arrives and the
  first problem answers its code and line; at least 10 examples, at most 200 MiB; stored under the data directory.
  Datasets and jobs belong to a team or to the person who made them, with the visibility of a deploy: admins, the
  team's operators and managers, or that person. Jobs are checked, stored, listed and cancelled, with their events;
  running them on a machine comes with the trainer image and the agent's training feature in a later part of 1.8.1.
  The extension interface has two new hooks, `training_admit` (refuse a new job, or hold it as `pending_approval`) and
  `training_hold` (keep a queued job from starting); without an extension nothing is refused or held. The audit log
  records `training.dataset_uploaded`, `training.dataset_deleted`, `training.job_created` and
  `training.job_cancelled`. Migration 0036 (additive) adds the tables `datasets`, `training_jobs` and
  `training_events`, and `gpu_usage_daily.training_job_id` (0 on every existing row; part of the unique slot index),
  so GPU hours of training jobs will count toward their team. Existing GPU-hour rows and totals do not change. Not
  backed up yet: the dataset files under `datasets/` (only the database rows are).

- Several servers on one database (enterprise edition): a `/v1` request for a replica reached through its agent's
  tunnel now answers through any server (#547). The extension interface has a new hook, `forward_tunnel`: when the
  machine's agent stream is not connected to this server, the gateway's tunnel transport asks it, and the enterprise
  package forwards the request to the server that holds the stream (each server's `FORGEYARD_INTERNAL_URL`). New
  error codes for this case: 502 `tunnel_on_other_server` (the request could not be forwarded; the message says
  what to set) and 503 `replica_moved`. The guard removes `X-Forgeyard-Forwarded*` headers from every client request
  outside the forwarding route. Without the enterprise package, or on one server, nothing changes: the same
  502 `upstream_unreachable` as before (FY-FWD-001 passes on the code before this change too). The how-to "Several
  servers behind a load balancer" describes `FORGEYARD_INTERNAL_URL` instead of the limit.
- Fine-tuning, placement hooks (#582): the training dispatcher asks the extension interface's `placement_check`,
  `placement_filter` and `gpu_filter` about a queued job, with a training context (`ctx.kind` "training", the job,
  its team, the device of the variant tried, one whole card or none, the estimate), so the enterprise edition's team
  quotas, card reservations and dedicated machines apply to training jobs as to deployments. A refused job stays
  queued with the check's text; a job a `training_hold` hook holds now says the hook's reason as an event
  ("Held: ..."). Without an extension, nothing changes (FY-TRN-069).
- Fine-tuning, a held running job stops (#582): each round the training dispatcher also asks `training_hold` about
  the running preemptible jobs; one a hook holds (the enterprise edition's team training windows) is stopped as at the
  training window's end (the trainer saves a checkpoint, the job goes back to the queue with "Back in the queue: held:
  ...") and resumes once no hook holds it. A job an admin made not preemptible runs to its end. Without an extension,
  nothing changes.
- Fine-tuning, retry a failed job (#623): `POST /api/training/jobs/{id}/retry` puts a failed job back in the queue,
  the same job (its metrics, events and GPU hours kept), resuming from its last checkpoint on the machine that holds
  it, or from step 0 when no checkpoint is left, said in its `retried` event. A failed job's machine now keeps its
  checkpoints for 7 days (admins change it in the training settings: `failed_checkpoint_days`, 0 to 90; 0 deletes them
  when the job fails, as before). `POST …/restart` ("Start over") drops the checkpoint and runs from step 0 on any
  machine; after such a fresh start the job's directory on the machine gets a new name (`<job id>R<n>`), so the
  trainer never resumes from an old checkpoint left there. Both: the owner or an admin, as cancel; audited as `training.job_retried` and `training.job_restarted`;
  refused (409 `dataset_gone`, `base_gone`, `recipe_gone`) when what the job needs is gone. Jobs answer `checkpoint`
  and `retry_refused`. The console's failed job has Retry and Start over with a line saying where it resumes; admins
  set the days below the training window. Retries are by hand only. Server change only: no agent update, no
  migration.

### Changed

- Tests run as tasks and none is skipped (#584): markers (`sqlite`, `postgres`, `torch`, `root`) replace the 31
  `skipif`s, each CI task runs only its own tests, a test that skips while running fails, and the required `backend`
  check proves that every test ran in exactly the tasks its marker names. New CI jobs run the torch tests (moved from
  `vision-image`) and the root tests (before, CI skipped the 6 tests that switch users).

- The READMEs are short again (551 lines to 177 in English): what Forgeyard is, seven key features, installation, the
  quick start and the documentation. The full feature list moved to `docs/features.md` (and `docs/features.zh-TW.md`),
  what ran on each kind of machine to `docs/verified-hardware.md`, and the "What's new" sections are in this file.
### Fixed

- A training job stopped on one machine (a deployment, the training window, an exit 75) and placed on another said
  "resuming from step N", started from step 0 there, and its checkpoints on the first machine were deleted (#624). A
  job with a checkpoint now runs only on the machine that holds it and waits for it, saying why; when that machine is
  removed or stays offline longer than the days a checkpoint is kept, the job starts from step 0 on any machine and
  its `checkpoint_lost` event says so. "Start over on any machine" does that at once. Server change only.
- Several servers on one database (enterprise edition): the live log tail, cache removal and prune, and engine image
  list and removal now work on a server that does not hold the machine's agent stream (#571); before, they answered
  409 `agent_on_other_server`. The extension interface has a new hook, `agent_request`, asked for these actions
  (`AGENT_REQUESTS`) when another server holds the stream; the enterprise package sends the message to that server.
  Image upload and image copy still answer 409 there. Without the enterprise package, or on one server, nothing
  changes (FY-HA-046 unchanged).
- The memory estimate counted every layer of a Qwen3.5 model as full attention, so its KV cache came out about 4
  times too high and placement kept free cards for it (#634). Qwen3.5, dense and MoE (GGUF architectures `qwen35`
  and `qwen35moe`, config.json `qwen3_5_text` and `qwen3_5_moe_text`), is a gated-delta-net hybrid like Qwen3-Next:
  every fourth layer keeps a KV cache, the other three a fixed *Recurrent state* per sequence. A GGUF's MTP layer
  (`nextn_predict_layers`, Qwen3.5 and Qwen3-Next) keeps no cache either, as in llama.cpp. Example: Qwen3.8 27B
  Q4_0 on llama.cpp at a context of 80,000 x 2, KV cache 39.67 to 9.77 GiB plus 0.29 GiB of recurrent state.
  Other models are estimated as before. No migration: the layout is read when a model is added, so a Qwen3.5
  model added before this keeps its old estimate until it is added again. Server change only.
- The GGUF estimate counted the MTP blocks at the end of a file (`nextn_predict_layers`, counted in `block_count`)
  in its weights and its KV cache (#635). llama.cpp does not load their tensors unless MTP speculation is asked for,
  which the llama-cpp recipe never does, and keeps no KV cache for them in the main context of a non-hybrid model.
  Example: GLM-4.5-Air Q2_K at 32,768 x 2, weights 42.01 to 40.64 GiB and KV cache 11.75 to 11.50 GiB. Files
  without MTP blocks are estimated as before; hybrid models other than Qwen3-Next and Qwen3.5 keep their KV layers as
  before. As with #634, a model added before this keeps its old estimate until it is added again. Server change only.
- A request for a replica reached through its agent's tunnel, sent while the agent's stream closes (the agent moves
  to another server, or goes away), waited 10 s for a tunnel that never came and then answered 502 (#572). The wait
  now ends as soon as the stream closes. With the enterprise package and several servers, the `forward_tunnel` hook is
  then asked, so the request can go to the server that holds the stream now; without it, the same 502
  `upstream_unreachable` as before, at once.
- An agent at a release candidate (X.Y.ZrcN) now counts as older than a server at X.Y.Z: the machine page offers
  the update and Setup shows "<machine> runs an older agent". Before, the rc suffix was dropped and the two
  compared equal (#618). Server change only.
- A training job whose base-model download is cancelled (preempted or cancelled) now says "the training job was
  stopped" or "removed", not "the deployment" (#609). Agent change; 1.8.1 agents.
- An agent given a desired list that takes a replica away while that replica's start is still running (its process
  already up) and wants another in its place started the other one at once, beside the old one (#598). Its rule is
  stops before starts; the replica being started was skipped as busy and not counted as a stop. It now is: the new
  replicas start once the old one has been stopped and removed, and its status says it stopped.
- Tests: the stand-in proxy of FY-FRONT-001 read a TLS record with no data (the server's session tickets) with a
  blocking read, so a client slow to send its request got "Connection reset by peer" after 5 s (#595).
- Backups now hold the trained adapters (#590). Fine-tuning (#578) keeps each adapter's two files in
  `data/adapters/<job id>/`, and an archive held their catalog entries but not the files: a restored server listed the
  adapter and a deployment of it failed with `adapter_missing`. An archive now holds both files of every trained
  adapter in the catalog (`files/adapters/<job id>/…`); a file gone from disk when the backup runs is named in the
  manifest's `missing_adapter_files` and counted in the run, and `restore --check` warns. A data folder that already
  has `adapters/` is refused without `--force`. A restore also makes every folder it creates 0700, not only the
  innermost one (`adapters/` was left 0755).
- Backups now hold the training dataset files (#575). An archive held the database rows of the datasets but not
  their files under `data/datasets/`, so after a restore the rows pointed at missing files and jobs using them could
  not start. The archive now carries the file of every dataset that is not deleted, as it does for batch files;
  restore puts them back (files 0600, the folder 0700) and refuses a data folder that already has `datasets/` unless
  `--force`. A file gone from disk while the backup runs is listed in the manifest (`missing_dataset_files`), and
  `restore --check` warns with the count. Archives made before this restore as before.
- On a PostgreSQL database whose default time zone is not UTC, the API gave times in that zone (`+08:00` on a
  database in Asia/Taipei, in 26 fields such as `created_at`, `updated_at` and `expires_at`), and days worked out in
  SQL were the database's local days (#554). The server now sets its sessions to UTC on every connection, as Django
  does, so answers carry `+00:00` whatever the database's zone. A database in UTC, and SQLite: no change.
- A server that stops gives its PostgreSQL database lock back before it exits. It used to rely on closing the
  connection, and the database ends that session a moment later: a server started in that moment (a restart) was
  refused as "another server is running" (6 of 900 tries on a busy database).
- Tests on PostgreSQL run with a role that is not a superuser: a fresh copy of the test database no longer uses
  `DROP DATABASE … WITH (FORCE)`, which a non-superuser may not use while autovacuum works in that database. The
  server-lock tests count only the locks on their own database, so several test runs can share one PostgreSQL.

## [1.8.0] — 2026-12-28

1.8.0 is 1.8.0rc1 with its version changed: the same code, verified on real machines before this release (see
`docs/verified-hardware.md`). What is new in 1.8.0 and how to upgrade from 1.7.x: the 1.8.0rc1 notes below. **The
agent changes** from 1.7.x: update the agents to 1.8.0. An agent at 1.8.0rc1 runs
the same code and keeps working; the server treats it as current (it compares 1.8.0rc1 and 1.8.0 as the same version).

## [1.8.0rc1] — 2026-12-25

First release candidate of 1.8.0: several servers on one PostgreSQL database behind a load balancer (enterprise
edition, #196). In the community code this release makes agent session tokens, agent challenges and single sign-on
work on any server that shares the secret key; one server alone works as before.

**Upgrade notes.** Migration 0035 rewrites data only: a deployment still pinned to a machine that was removed is
placed automatically from then on (no column changes; back up the data first, as for every migration). **The agent
changes:** update the agents to 1.8.0rc1. An agent from 1.8.0 reconnects its stream when a load balancer sends one of
its connections to another server (409 `agent_elsewhere`) and fetches a new challenge when one is refused
(401 `challenge_refused`); older agents keep working against one server. Agent session tokens and challenges made
before the upgrade are refused once: the agents sign in again by themselves, as after any restart. A single sign-on
started before the upgrade fails once ("took too long"); start it again. An extension must be its build for
1.8.0rc1.

### Fixed

- Times read from a PostgreSQL database that does not run in UTC are now UTC (#551). Setup health's "The last backup
  failed" printed the database's local time followed by "UTC"; times in API answers (backup runs, trials, scaling,
  image pins) carried the database's offset (`+08:00`) instead of `+00:00`; dates meant as UTC days could be the
  local date. `forgeyard.db.as_utc` (also
  used by extensions) now converts an aware value to UTC. SQLite and PostgreSQL in UTC: no change.
- Several servers on one database (enterprise, #546): every server now shows what all servers know. A deployment's
  automatic replicas (load, wanted, drain, last decision) showed only on the leader and read as idle elsewhere; the
  leader now reports them and the other servers show its numbers. A machine whose agent is connected to another
  server read as not connected: Stop wrote "the machine is offline; it stops when the agent reconnects", the download
  dialog said it was offline, a download under way was "waiting for it to come online" and a replica it had not taken
  was never flagged. It now counts as connected, and its page says *agent connected to another server*. For
  extensions: `Peers.scaling(dep_id)` and `Autoscaler.report()`, `hub.connected_anywhere(node)`; the machines API has
  `on_other_server`. One server: no change.
- Removing a machine no longer leaves the deployments pinned to it naming a machine that does not exist: they
  waited for it forever and their edit page answered "No such machine." on every change, with Save disabled (#533).
  The removal now unpins them (Automatic, GPU choice dropped), the remove question names them first, and each one's
  events and the `machine.removed` audit record (`unpinned`) say so. Migration 0035 does the same for deployments
  left pinned by an earlier removal.

### Changed
- Guide: with several servers (enterprise), replicas reached only through the agent's tunnel answer only on the
  server that holds the agent's stream (a request through another server gets 502 `upstream_unreachable`); the
  how-to says to give the gateway a direct path to every machine until forwarding between servers comes in 1.8.1
  (#547).

- Groundwork for running several servers on one database (#196); one server behaves as before. Usage and GPU-hour
  counts are now added in the database (`SET col = col + n`) instead of being read, added to and written back, so two
  writers no longer lose each other's counts. For extensions: a `leader(fn(name))` hook decides which server runs the
  leader-only work (moving replicas off offline machines, engine trials, the batch dispatcher, video jobs, the alert
  evaluator, backups, the prunes), background jobs take `leader_only=True`, a `placement_lock(fn(db))` hook adds a
  lock across servers to every placement, and a `startup_offline(fn(db))` hook replaces marking every machine offline
  at the start.
- One server per PostgreSQL database (#196). Two servers on one database both placed replicas and could give one
  card to two of them. A server on PostgreSQL now holds a lock on its database (a session-level advisory lock on a
  connection of its own) from its start until it stops; a second server on the same database refuses to start with a
  message that says what to do, and `forgeyard serve` exits 2. A killed server leaves no lock behind. SQLite: no
  change. Behind a connection pooler, use session mode or connect straight to PostgreSQL. For extensions: a
  `several_servers(fn() -> bool)` hook lets servers share the database (the lock in shared mode; a sharing server and
  a lone one still refuse each other), and a `stopping(fn())` hook runs at the shutdown before the lock is given back.
- A server whose database lock connection ends while it runs (PostgreSQL restarted, `idle_session_timeout`, the
  backend terminated) no longer keeps running without the lock, which let a second server start next to it (#542).
  It checks the lock every 5 s and takes it again on a new connection; when another server took the database
  meanwhile, it logs why and stops, and `forgeyard serve` exits 2.
- GPU hours with several servers on one database (#196): the GPU time replicas hold (`gpu_ms`, `ram_mib_ms`) is
  counted by the leader only (the leader hook, asked as "gpu hours"), since every server sees every replica; each
  server still counts the busy time of its own requests. One server: no change.
- Budgets, rate limits, load and settings with several servers on one database (#196). One server behaves as
  before. For extensions, four hooks (forgeyard/extensions.py):
  - `budget_store(fn)`: the month's spend and the reservations in flight kept where every server sees them. A
    reservation is checked and taken in the store at once, so one budget cannot be spent twice on two servers;
    settling and releasing may be written a moment later (the reservation counts until then). A cloud request's
    reservation then runs in a worker thread instead of on the event loop; the server writes the store's queued
    settlements on shutdown before the usage.
  - `peers(fn)`: what the other servers report. A key's rpm and tpm count this server's window plus the others' last
    report (approximate: a key can go over its limit by what the other servers admit before their report arrives).
    Least load counts the requests other servers have in flight on each replica; a replica another server drains
    takes nothing here; a server's own drain is done only once every other server has seen it with nothing in flight.
    The autoscaler's load and a deployment's last use and requests under way (sleep when idle) count every server.
  - `settings_changed(fn)`: the request log's settings, the recorded ids of engine copies' images and a restored
    copy's hold, changed on one server, are read again on the others (`reload_setting`).
  - `lock(fn)`: a new batch's count of the key's active batches and its row, under one lock across servers.
  - The autoscaler and the idle sweeper run on the leader only ("autoscale", "sleep" in `LEADER_WORK`); a server that
    stops leading ends its drains and forgets its load samples, as a restart does.
  - A console action that asks an agent something (a log tail, a cache or engine image removal, an image list or
    copy from it, an upload to it) on a server that does not hold the agent's stream, while the machine is online
    through another server, is answered 409 `agent_on_other_server` (a log tail shows the kept lines with that
    reason), not `machine_offline`.
- Agents with several servers on one database (#196). One server behaves as before.
  - Agent session tokens and the challenges an agent signs to connect are now signed, not kept in one server's
    memory: an HMAC-SHA256 with a key derived from the secret key (one key per purpose), with the same lifetimes (10
    minutes, 60 seconds) and checks (constant-time compare, expiry, one use per server for a challenge, the machine
    checked on every use, so a revoked machine's token stops at once). Any server that shares the secret key accepts
    them. Tokens from before the upgrade are refused; the server restarts for the upgrade anyway, and every agent
    reconnects and gets a new one, as after any restart.
  - A signed challenge the server does not take (expired, used, issued by a server with another secret key, or by
    this server before a restart) is answered 401 `challenge_refused` instead of `credential_refused`. An agent from
    1.8.0 fetches a new challenge and tries again; an older agent stops on it as it did before (a key agent that
    fetched its challenge just before a server restart could stop this way in 1.7.1 and 1.7.2 too).
  - A tunnel, image upload, image send or file send that reaches a server which shares its database but does not
    hold the machine's stream is answered 409 `agent_elsewhere`, with a log line about the load balancer's affinity.
    **The agent changes:** an agent from 1.8.0 reconnects its stream on that answer (at most every 30 s); an older
    agent logs the failed request and keeps its stream. A server alone on its database never answers it.
  - Single sign-on no longer keeps the half-done sign-in in the server's memory: the state is signed and the rest
    (verifier, nonce, provider, return page) is in the browser's own cookie, encrypted with the secret key, so a
    sign-in started on one server finishes on another. Same checks as before: 10 minutes, once per server, only in
    the browser that started it; a changed cookie or state is refused. A sign-in started before the upgrade must be
    started again.
  - For extensions: an `agent_poke(fn(node_id))` hook runs on every change to a machine's desired state, so another
    server that holds the agent can tell it (`hub.poke_here`).
  - The guide's "Run one server per database" describes several servers behind a load balancer (enterprise edition):
    a shared `DATA_DIR`, and source-IP affinity for `/agent/v1/*` with HAProxy and nginx examples.

## [1.7.2] — 2026-12-24

LoRA adapters and each replica's own GPU memory. A LoRA adapter from Hugging Face is served on vLLM with its base
model, under its own model name (#471); the agent reports what each replica holds on its GPUs, shown against the
estimate, and image-edit estimates on vLLM-Omni are closer (#283). 1.7.2 ships the release candidates 1.7.2rc1 and
1.7.2rc2 as one release: their entries below cover it, with the changes after them here.

**Upgrade notes.** From 1.7.1: the upgrade notes of 1.7.2rc1 apply (migration 0034, additive; back up the data
first). **The agent changes:** update the agents to 1.7.2 after the server. From 1.7.2rc1: update the agents too
(1.7.2rc2 changed the agent). From 1.7.2rc2: no migration, and the agent code is the same. An installed extension
must be its build for 1.7.2.

### Changed

- Closer memory estimates for image edits on vLLM-Omni (#283). Measured on an A100 with each replica's own GPU memory
  (3 runs per model, no spread; two images at 1024x1024 per request): Z-Image-Turbo peaked at 24.18 GiB (estimate
  26.80), SDXL at 11.70 (14.14), and FLUX.2 [klein] 4B with two-input edits at 19.76 (estimate 31.55). The input
  images now count once per request instead of once per image made, and on vLLM-Omni an edit's VAE encode no longer
  adds to the decode (PyTorch reuses that memory): FLUX.2 [klein] with those caps is now estimated at about 25.6 GiB.
  Generation estimates and stable-diffusion.cpp are unchanged (the AMD readings are #516).

### Fixed

- A LoRA adapter's model page said "No engine runs this format and task" and told you to download it before
  deploying. It now says the adapter runs on its base model's engine (vLLM with LoRA adapters on), and its Deploy
  button opens the base model's deploy page with the adapter ticked (#471).
- The estimate's "Input images" line said "per image made"; it now says "per request", which is what it counts.
- On a phone, a machine's state no longer wraps under the Machine label in a model page's Machines table.

## [1.7.2rc2] — 2026-12-24

Second release candidate of 1.7.2, with the fix found by running 1.7.2rc1 on real hardware.

**Upgrade notes.** No migration since 1.7.2rc1 (from 1.7.1, the 1.7.2rc1 notes apply: migration 0034). **The agent
changes:** update the agents to 1.7.2rc2 to see each replica's GPU memory where the agent runs in a container. An
extension must be its build for 1.7.2rc2.

### Fixed

- Each replica's own GPU memory (#283) for an agent that runs in a container without `--pid=host`, the usual way the
  agent container runs. The NVIDIA driver lists only the processes of the caller's process namespace, so NVML in such
  an agent sees none, and 1.7.2rc1 reported every container replica there as "not measured: none of its processes
  holds GPU memory". Such an agent now runs `nvidia-smi --query-compute-apps=gpu_uuid,used_memory` inside the
  replica's container (bounded to 5 s, once per GPU container replica per heartbeat) and sums its lines per card.
  When that fails the replica shows the new code `nvidia_smi`, with a reason that says which step failed (nvidia-smi
  not in the image, a timeout, an error, output it could not read). An agent on the host or with `--pid=host` reads
  as before. **The agent changes:** update the agents to 1.7.2rc2.

## [1.7.2rc1] — 2026-12-24

First release candidate of 1.7.2: serve existing LoRA adapters on vLLM, each under its own model name (#471), and
the agent reports each replica's own GPU memory, shown against the estimate (#283, step 1).

**Upgrade notes.** Migration 0034 is additive (`models.base_model_id`, and `adapter_deployment_id` and `adapter_id` on
`gateway_routes`; every existing row gets NULL and works as before); back up the data first, as for every migration.
**The agent changes:** update the agents to 1.7.2rc1. Older agents keep working for everything else; a deployment
with adapters is not placed on a machine with an older agent, and its replicas' GPU memory shows "not measured". An
extension must be its build for 1.7.2rc1.

### Added

- LoRA adapters (#471). An adapter from Hugging Face (PEFT, `adapter_model.safetensors`) is added to the catalog as a
  model of its own, for the catalog model it was trained on: its `adapter_config.json` must name that model's
  repository, and what vLLM refuses (DoRA, `modules_to_save`, trained biases, a rank over 512) is refused with a code.
  A vLLM deployment of the base lists the adapters it serves; each answers under its own model name through its own
  route (key allowlists, `/v1/models`, usage rows), and the base still answers under its name. vLLM starts with
  `--enable-lora --max-loras --max-lora-rank --lora-modules`, and the estimate adds the adapter slots vLLM
  preallocates. Changing the adapters (Edit) restarts the replicas; the preview says so. The agent downloads each
  adapter into the model cache and mounts it read-only. Other engines refuse adapters (`adapters_not_supported`), a
  base with adapters in the catalog cannot be deleted (`base_has_adapters`), nor an adapter a deployment serves
  (`model_in_use`). See "Serve LoRA adapters" in the how-to guide.
- Each replica's own GPU memory (#283, step 1). The agent reads what a replica's own processes hold on its GPUs
  through NVML per process (a process replica's process group and what it started, a container's processes from the
  engine's `top`) and sends it with every heartbeat; the server keeps the last reading. The deployment page shows,
  per replica, the memory now and the peak since it became ready against the estimate, and the API gives it as
  `gpu_memory`. On a shared card the card's used memory moves with other work and cannot check an estimate; this
  can. What cannot be measured says why instead of a number: an agent before 1.7.2, an AMD card, a driver that does
  not give per-process memory (no permission, MIG, vGPU), a process replica of an agent in a container without
  `--pid=host`. The peak is sampled every heartbeat, so a shorter spike can be missed. `scripts/accept_img.py` and
  `scripts/accept_video.py` compare the replica's peak with the estimate and print it (with each GPU's part) instead
  of the card's delta; not measured is a SKIP with the reason.

### Fixed

- The catalog on a phone kept a cell's parts together: an engine list, an adapter's base and the architecture's
  second line no longer fall into the label column.

## [1.7.1] — 2026-12-23

Separation between teams and security. Machines belong to teams and `operator` becomes a team role; an agent proves
who it is with an Ed25519 key pair; a machine can limit the images it runs; a key gets the same 404 for a model it
may not use as for one that does not exist; the published images are signed. 1.7.1 ships the release candidates
1.7.1rc1 and 1.7.1rc2 as one release: their entries below cover it, with the one change after them here.

**Upgrade notes.** From 1.7.0: the upgrade notes of 1.7.1rc1 apply (two migrations; update the agents after the
server; behind a reverse proxy keep the `Host` header; a key limited to some models gets 404 where it got 403). From
1.7.1rc1 or 1.7.1rc2: no migration, and the agent code is the same. An installed extension must be its build for
1.7.1.

### Fixed

- The test suite no longer picks a free port and binds it later: every port a test uses is held from the moment it
  is chosen (`tests/ports.py`), and test servers bind the socket they were given or port 0. Two suites on one host
  could fail with `[Errno 98] address already in use` when the other one took the port in between (#495).

## [1.7.1rc2] — 2026-12-22

The second release candidate of 1.7.1: fixes found by the 1.7.1rc1 regression. A new single sign-on account mapped
to operator gets its rights from its first sign-in, and the release workflow waits for a signature Docker Hub has not
listed yet.

**Upgrade notes.** From 1.7.1rc1: no migration, and the agent does not change (a 1.7.1rc1 agent keeps working; the
agent image is published as 1.7.1rc2 with the same code). From 1.7.0: the upgrade notes of 1.7.1rc1 apply.

### Fixed

- The release workflow waits up to 2 minutes for Docker Hub to list a signature it just pushed before verifying it.
  On the 1.7.1rc1 tag the CUDA vision image's signature, checked 4 s after its push, was not found yet and the publish
  run failed, although every image was signed (each verifies with the command in SECURITY.md). A signature that is
  really missing still fails the run.
- The teams group of `scripts/accept_all.py` checked the 1.6.1 limits on a team's manager that 1.7.1 replaced: it
  now checks that the manager may change the engine's extra arguments (with `dry_run`) and gets 404 `team_not_found`
  for a team it is not in (#497).
- A new single sign-on account whose first token maps to `operator` was stored with the install-wide role
  `operator`, which 1.7.1 replaced with `pool_operator`: it had no operator rights until its next sign-in. It is now
  a user with `pool_operator` from the start; `scripts/accept_sso.py` reads the role the same way (#498).

## [1.7.1rc1] — 2026-12-22

Separation between teams, and a machine's own identity and limits. Machines belong to teams, and operator becomes a
team role: a team's operators see and deploy on its machines and the shared pool. An agent proves who it is with an
Ed25519 key pair instead of a bearer credential, and a machine can limit the images it runs in its agent's own
settings. A key that may not use a model gets the same 404 as for a model that does not exist. Setup health names
replicas still on the container engine's default network, and the published images are signed with cosign. This is
the first release candidate of 1.7.1.

**Upgrade notes.**

- Two migrations. `0032_node_teams` (#465) adds `node_teams` and `users.pool_operator`, and turns each install-wide
  operator into a user with `pool_operator` and operator in every team they were a member of (a manager stays
  manager). Every machine starts in no team, so operators see and deploy on every machine as before. People who are
  neither admins nor operators no longer see machines; operators no longer see machine addresses, host names or
  network settings. `0033_node_public_key` (#466) adds `nodes.public_key` and changes no stored row.
- **Update the agents to 1.7.1, after the server** (#466). A 1.7.1 agent replaces its machine's bearer credential with
  a key pair the first time it connects to a 1.7.1 server: from then on the server refuses that credential, so a
  copy of the old `credential.json` no longer works. Agents older than 1.7.1 keep working with their credential;
  Setup health names each machine that still has one (`agent-bearer`). A 1.7.1 agent talking to an older server
  keeps its credential.
- Going back to a server older than 1.7.1 (or restoring a backup made before an agent's upgrade) after an agent
  registered its key: that machine has no credential the older data accepts and must join again.
- **Behind a reverse proxy, keep the `Host` header** (#466). An agent signs for the host name in its `--server`,
  and the server checks the signature against the `Host` header it receives. An upgraded machine behind a proxy that
  rewrites the header keeps its bearer credential, and Setup health names both host names. A machine that joins
  through such a proxy holds only a key pair and cannot connect until the proxy keeps the header (nginx:
  `proxy_set_header Host $http_host;`, Traefik: `passHostHeader`).
- `AGENT_KEY_REQUIRED` is off by default: bearer credentials keep working. Turn it on once Setup health names no
  machine with one.
- **API change** (#467): a key limited to some models now gets `404 model_not_found` for a deployed model outside its
  list, where it got `403 model_not_allowed`. A client that checked for the 403 sees the 404.
- The published images are signed with cosign from this tag on (#470); earlier images are not signed.
- An installed extension must be its build for 1.7.1rc1: the server refuses to start with one built for another
  version.

### Security

- **A machine can limit the images it runs, in its agent's own settings** (#468). `[workloads] allowed_images`
  (`FORGEYARD_ALLOWED_IMAGES`, `--allowed-image`) lists full image-name patterns (`docker.io/vllm/*`) and digests
  (`sha256:…`); the server cannot change it. With a list, the agent refuses a replica, a download or a relay of any
  other image, a process workload unless `allow_processes` is set, and an uploaded or copied image file whose digest
  is not listed (checked from the file's own bytes before the engine loads it; plain and gzip files only). A refused
  replica ends as failed with the reason and the status code `image_not_allowed` or `process_not_allowed`, and is
  not retried. The agent reports the limits when it connects; the machine page shows them (**Limits**, and **Reports
  hardware only** for an agent started with `--no-workloads`), and deployments and workloads skip a machine that
  would refuse them, with the reason. No list: everything runs, as before. A 1.7.1 agent works with a 1.7.0 server
  (which drops the report, so it may still place work there; the agent refuses it) and a 1.7.0 agent with a 1.7.1
  server (no limits shown).
- **A machine's identity is an Ed25519 key pair** (#466). The agent keeps the private key in its state directory
  (`identity.key`, mode 0600); the server keeps only the public key (`nodes.public_key`). To open its connection the
  agent signs a one-time challenge from the server (`POST /agent/v1/challenge`) together with its machine id and the
  server's host name, so a recorded connection cannot be replayed or passed on to another server. Relay, upload and
  tunnel requests carry a session token the server hands out over that connection (valid 10 minutes, renewed every 5)
  instead of a long-lived secret. A machine that joins with a join token sends its public key and gets no bearer
  credential. `AGENT_KEY_REQUIRED=true` refuses every bearer credential (default off; turn it on once Setup health
  names no machine with one). A copy of the whole state directory still carries the identity; keeping the key in a
  TPM is not part of 1.7.1.
- **A model a key may not use answers as one that does not exist** (#467). A key limited to some models got
  `403 model_not_allowed` for a deployed model outside its list and `404 model_not_found` for a model that does not
  exist, so it could tell which other models are deployed. Every `/v1` route that takes a model (chat, completions,
  embeddings, rerank, score, audio, images, vision, classify, messages, responses, videos, batches,
  `GET /v1/models/{model}` and `GET /v1/audio/voices`) now answers both with the same `404 model_not_found`: same
  status, headers and body. The request log still records such a call as `model_not_allowed`. A client that
  checked for `403 model_not_allowed` sees `404 model_not_found` instead.
- **Signed images** (#470): the release workflow signs `forgeyard`, `forgeyard-agent` and `forgeyard-vision` with
  cosign keyless signing (a Sigstore certificate naming the workflow and the release tag, recorded in the public
  Rekor log), then verifies each signature with the command SECURITY.md gives. SECURITY.md now says how to verify an
  image and how to read the SBOM and build provenance every image already carries. Images before 1.7.1 are not signed.
  SECURITY.md's supported-versions table now names 1.7.x.

### Added

- Machines belong to teams; operator is a team role (#465). An admin puts a machine in one or more teams (the
  machine's page, **Teams**, or the team's page, **Machines**; `PUT /api/machines/{id}/teams`, audit
  `machine.teams_changed`). Install-wide roles are now `admin` and `user`; team roles are member < operator < manager
  (a manager can do what an operator can). A team's operators see its machines and the shared pool (the machines in
  no team), and deploy, stop, start, change (the engine version and extra arguments too) and delete the team's
  deployments; every operator also uses the shared pool (deployments without a team). A team with machines places
  its deployments only there; a team with none, and a deployment without a team, place anywhere, as before.
  `users.pool_operator` (**Operator of the shared pool** on Users) makes someone an operator of the shared pool
  without a team role; an identity provider's role mapping to `operator` sets it. Only admins see machine addresses,
  host names and network settings. For a machine the caller does not see, answers keep their shape with the machine
  fields null; the events and placement reasons of a deployment on such a machine are withheld (`events_hidden`),
  and other free text loses the machine's name. Deployments stay listed for everyone, and the Playground, Try it and
  the model pages keep working. Setup health shows `machines-in-no-team` while teams exist. API changes: team role
  `operator`; `POST /api/users` and `PATCH /api/users/{id}` take `admin` or `user` (`pool_operator` on PATCH); users
  answer `pool_operator` and `is_operator`; machines answer `teams`; a team answers `machine_list`; deploy and
  estimate answer 403 `not_team_operator` for a team the caller does not operate and 404 `machine_not_found` for a
  machine they do not see. **Upgrade:** migration `0032_node_teams` adds `node_teams` and `users.pool_operator`, and
  turns each install-wide operator into a user with `pool_operator` and operator in every team they were a member of
  (a manager stays manager). Every machine starts in no team, so operators see and deploy on every machine as before.
  People who are neither admins nor operators no longer see machines (the Machines page, replica machines, model
  cache rows, downloads) until an admin makes them operators of a team; operators no longer see machine addresses,
  host names or network settings. Team operators see and act on their own teams' deployments only (before, operators
  acted on every deployment). Agents need no update.
- An extension hook for the GPUs a deployment may use on a machine (#465): `gpu_filter(fn(db, ctx, node, cards) ->
  cards or (cards, reason))` beside `placement_filter` (forgeyard/extensions.py). The scheduler never picks a card
  the hook leaves out; a machine left with none gives the hook's reason, or "none of the GPUs it may use here".
  Without an extension nothing is filtered and placement is unchanged. The enterprise edition uses it to reserve
  cards for teams.
- Setup health and the machine's page warn about replicas that still run on the container engine's default network
  (`replicas-default-network`, #469). After the 1.7 update, containers an older agent started stay there until their
  next start (#461), where other containers on the machine can reach the engine without its key; the warning names
  their deployments and says to stop and start them. It needs agents 1.7.1: the agent reports
  `default_network: true` in the replica's status. An older agent sends nothing and nothing is shown; an older server
  ignores the field.
- **A test checks that test IDs are unique** (#482). `tests/test_test_ids.py` reads every test's ID (`FY-<AREA>-NNN`)
  from its name and from the start of its docstring and fails on an ID two tests carry, naming both places.

### Fixed

- `scripts/accept_all.py` said "downloading the model" while a replica was still pulling its engine image. It now
  says "pulling the engine image" (with its layers, and "via the server" through the relay), "downloading the
  engine" or "downloading the model", from the phase the agent reports (#483).
- The test FY-RL-006 failed when its seven requests crossed into a new minute of the limiter's clock (the per-minute
  budget uses fixed one-minute windows). It now runs on the test clock (#483).

## [1.7.0] — 2026-12-21

Machines behind NAT, backups and isolated replicas. When the server cannot connect to a replica (a server in the
cloud or behind a proxy, machines behind NAT), the gateway sends its requests over a connection the machine's agent
opens. The server backs up its own data every day once an admin sets a passphrase, `forgeyard restore` brings it back,
and `forgeyard check-upgrade` says what an upgrade will change. Replica containers leave the container engine's
default network. A deployment can be held to chosen GPUs. 1.7.0 ships the four release candidates 1.7.0rc1 to
1.7.0rc4 as one release; the entries below cover all of them.

**Upgrade notes.**

- **Four migrations run on start**: `0028_reach_via` (adds `nodes.reach_via`), `0029_gpu_choice` (adds
  `deployments.gpu_keys`), `0030_usage_per_deployment` (replaces the unique index of `usage_daily`) and
  `0031_backup_runs` (adds the table `backup_runs`). None changes a stored row. As since 1.6.5, a SQLite database is
  copied before it is migrated; with PostgreSQL, run `pg_dump` first. `python -m forgeyard check-upgrade` with the
  new version lists the pending migrations before you start it.
- **Keep `data/tls/` with the database.** The first start of 1.7.0 records the CA's fingerprint; from then on a
  server whose `tls/` folder is missing or holds another CA refuses to start (exit 2) instead of making a new CA.
- **Update the agents to 1.7.0, after the server.** An agent older than 1.7.0rc4 still puts replica containers on the
  container engine's default network (#461), and agents older than 1.7.0 are never reached through the reverse tunnel
  (#194) and skip the HIP free-memory check on AMD cards (#427). An older agent keeps working with a 1.7.0 server:
  its replicas are dialled directly, as before. After the update, containers an older agent started keep running on
  the default network until their next start; Stop, then Start a deployment to move them at once. On Podman the
  replica networks need netavark 1.7 (Podman 4.6).
- An installed extension must be its build for 1.7.0: the server refuses to start with one built for another
  version, a 1.7.0 release candidate included.
- No backup is made until an admin sets a backup passphrase on **Backups**.

### Added

- The gateway reaches replicas through their agent (#194). A server behind a proxy (Cloudflare, ngrok) or on another
  network than its machines could not connect to their replicas: the address was refused
  (`replica-address-refused`) or the connection timed out (`replica-unreachable`), and requests answered 503 or 502.
  From 1.7.0 the gateway then sends those requests over WebSocket connections the agent opens to the server
  (`/agent/v1/tunnel/<id>`, with the machine's credential), one request at a time per connection, kept for reuse up
  to 60 s. The machine's key guard still checks each request's internal key. A machine's page has **How the gateway
  reaches replicas**: Auto (default), Always through the agent's tunnel, Direct only (`PUT
  /api/machines/{id}/reach-via`, admins; audit `node.reach_via_changed`). The deployment's page shows *through its
  agent*; Setup health shows `replica-via-tunnel` (information) instead of the errors. Server and agent must both be
  1.7.0: older agents are never asked, and their replicas are dialled as before. Migration `0028_reach_via` adds
  `nodes.reach_via` (default `auto`).
- Choose the GPUs of a deployment (#433). When the deploy form names one machine, **GPU on <machine>** offers
  **Automatic** (default: any allowed card, as before) or **Only these GPUs**, some of that machine's allowed cards;
  the deployment's **Change** page offers the same. The cards are stored by their accelerator key
  (`"nvidia:GPU-<uuid>"`, as in the GPU allowlist), not by index, which can change after a reboot. A replica takes
  as many of the chosen cards as it needs GPUs; when they cannot hold it, it waits with the reason (*its GPU choice:
  #4 only*) and is never placed on another card. A chosen card taken off GPU access or no longer reported by the
  machine is named on the deployment's page. API: `gpu_keys` on `POST /api/deployments`, `/estimate` and `PATCH
  /api/deployments/{id}` (422 `gpu_choice_needs_machine`, `gpu_choice_cpu`, `unknown_gpu`, `gpu_not_allowed`,
  `too_few_gpus`); every deployment answers `gpu_keys` and `gpu_choice`. Migration `0029_gpu_choice` adds
  `deployments.gpu_keys` (default `[]`: Automatic, so existing deployments place as before). Agents need no update.
- Extension hooks for what leaves your network (#193), for the enterprise edition's masking of personal data before
  a request goes to a cloud provider. `cloud_body` is asked once per request, just before its body is first sent to
  a provider outside your network (`CloudSending._send_cloud`, the one place a body leaves for one), and may answer
  the body to send instead or refuse the request; `cloud_tiers` may keep a request inside your network (the answer
  names why in the new header `X-Forgeyard-Kept-Local`); `answer_tap` gets the bytes sent and the answer bytes the
  client gets. `cloud_body` and `cloud_tiers` are the first hooks that fail closed: a hook that raises, takes longer
  than 10 s or answers something else keeps the request from every provider outside your network (a local tier
  still serves it; with none, 503 `pii_filter_unavailable`), is logged and counted in
  `forgeyard_cloud_hook_failures_total`. `forgeyard.gateway.texts.walk` gives an extension the text of the five body
  shapes a provider takes (chat completions, completions, embeddings, messages and count_tokens, responses), tool
  call arguments included. Without an extension nothing changes: no hook is asked, bodies and answers (streamed too)
  are passed as before.

- Scheduled backups, restore and an upgrade check (#195). **Backups** (user menu, admins): once an admin sets a backup
  passphrase (password again, or the MFA code without one; audit `backup.passphrase_set`), the server makes an
  archive every day at 03:00 server time and keeps the newest 7 (`PUT /api/backups/schedule`; **Back up now**,
  `POST /api/backups/run`; `python -m forgeyard backup` on the host, also while the server runs). An archive
  (`forgeyard-backup-<version>-<time>.fybak` in `data/backups/`, moved by the new `BACKUP_DIR`) holds a `VACUUM INTO`
  copy of the SQLite database, `secret.key`, the CA and the batch files, sealed in 1 MiB AES-256-GCM chunks under a
  key derived from the passphrase with Argon2id. The server stores that key sealed with `secret.key`, never the
  passphrase; setting it downloads an emergency kit that opens archives too. PostgreSQL: pass your `pg_dump` with
  `--pg-dump-file`. `python -m forgeyard restore FILE` (`--kit`, `--copy`, `--force`, `--check`, `--data-dir`) writes
  nothing for a wrong passphrase, a changed or cut-off file, an archive from a newer version or one with migrations
  this install does not know, or a data folder that is not empty. The first start after a restore ends every session,
  audits `server.restored` and shows `restored-review` in Setup health until an admin marks keys and machines
  reviewed; `--copy` holds notifications, the heartbeat and extension exports until an admin clears it
  (`restored-copy`). `python -m forgeyard check-upgrade` (`--json`; exit 0, 1 or 2) lists pending migrations with
  each one's declared effect, agents behind the server, the extension package and the newest archive; the server
  logs the same before it migrates, and `UPGRADE_REQUIRE_BACKUP_HOURS` (default 0) makes a migrating start refuse
  without a recent archive. New Setup health findings: `backup-passphrase`, `backup-passphrase-unreadable`,
  `backup-failed`, `backup-stale`, `backup-no-database`, `backup-same-disk`, `restored-review`, `restored-copy`. New
  extension hooks: `backup_files`, `backup_pg_dump`, `backup_recipients`, `backup_unwrap`, `backup_made`,
  `backup_retention`, `start_check`, `restored`. **Upgrade:** migration `0031_backup_runs` adds the table
  `backup_runs` and changes no row; the server writes four `server_settings` rows as they are needed (`backup_key`,
  `backup_schedule`, `ca_fingerprint`, `restored`). No backup is made until an admin sets a passphrase. Agents need no
  update.

### Changed

- A server whose `data/tls/` is missing or holds another CA than the one its database belongs with now refuses to
  start (exit 2) and says so (#195). Before, a missing folder made a new CA at start, and every agent and browser
  stopped trusting the server. The database records its CA's fingerprint on the first start of 1.7.0; `python -m
  forgeyard tls forget-ca --yes` makes a new CA on purpose (audit `tls.ca_forgotten`).

### Security

- **Replica containers no longer join the container engine's default network** (#461). The agent started them
  without `--network`, so they sat on Docker's default bridge (Podman's `podman` network), where any other container
  on the same host could connect to an engine's own port at the container's address, around the key guard and with
  no key. Only someone who can already run a container on that host could do this; nothing was open to the network
  outside the host. Now, on Docker, every replica joins one bridge network the agent makes, `forgeyard-replicas`, with
  inter-container traffic off (`com.docker.network.bridge.enable_icc=false`): containers on it cannot reach each
  other, and containers on other networks cannot reach them. One shared network, not one per replica: Docker's default
  address pools hold about 30 networks, and a machine can run more replicas than that. A `forgeyard-replicas` network
  that lets containers reach each other (made by someone else) is never joined: the replica does not start and says
  how to remove it. On Podman, whose bridges have no such option, each replica gets a network of its own, named as
  its container and isolated from every other network (`isolate=strict`, which needs netavark 1.7, Podman 4.6); it is
  removed with the replica, and one left by an agent that stopped half way is removed when the agent starts again.
  Published ports, the key guard, health checks and the reverse tunnel work as before; outbound traffic from the
  containers too. **Agents need an update.** Containers an older agent started keep running on the default network
  after the update: the agent adopts them, does not restart them (a model would be down while it loads), and logs a
  warning naming each one; each moves at its next start. Restart a deployment (Stop, then Start) to move its replicas
  at once. The same fix is in 1.4.8 for the 1.4 long-term support line.

### Fixed

- Usage per deployment was wrong when one served name had more than one local deployment on a day (route tiers, or
  weighted local targets) (#458). Usage was stored as one row per day, key, person, served name and target, and the
  row kept the deployment of the last request: 10,000 prompt tokens answered by one deployment and 10 by another
  showed up as 10,010 tokens on the second. The deployment is now part of the row, so each deployment's page counts
  what it answered; the Usage page's totals are the same as before. **Upgrade:** migration
  `0030_usage_per_deployment` replaces the unique index of `usage_daily` and changes no stored row (about 15 ms on a
  database with 2,440 usage rows); rows written before it keep their mixed counts. Agents need no update.
- An AMD replica could be placed on a card that HIP saw as too full, and vLLM then refused to start (#427). On a
  busy MI210 host, HIP in a container reported 5.3 and 5.5 GiB less free memory per card than amd-smi and the
  driver's counters, which the agent reports. Before a ROCm engine that reserves memory starts in a container, the
  agent now asks HIP in a short-lived container from the replica's image, with the replica's cards and groups and no
  network, and does not start the engine on a card with less free memory than it reserves: the reason names the card
  and both numbers, and the usual backoff follows. When HIP cannot be asked (no `python3` or HIP library in the image,
  no answer within 60 s), the engine starts as before and the agent logs why at WARNING. Vulkan engines, process
  replicas and NVIDIA cards are unchanged. No migration; agents need 1.7.0.
- The agent counted a request through the reverse tunnel only after it had sent the end of the answer, so a caller
  that had the whole answer could still see the old count; FY-TUN-001 failed now and then in CI (#453). The count
  now moves before the end frame. No migration; agent 1.7.0.
- A server behind a proxy with its own certificate (Cloudflare, ngrok, a load balancer) and Forgeyard's CA at the
  origin gave join commands that pin that CA; an agent joining through the proxy got the proxy's certificate and
  refused the server over and over (#441). The server now checks who signed the certificate its address serves (at
  most every 10 minutes): when its CA did not, the join, install, Docker and `agent trust` commands carry no CA
  fingerprint, the join dialog names the issuer (`proxy_certificate` in `POST /api/machines/join-tokens`), and Setup
  health shows `proxy-certificate`. With no answer from the address, the commands keep the fingerprint. An agent
  that pinned the CA and meets a publicly trusted certificate now names its issuer and says to join again without
  the fingerprint and with a new state directory. No migration; agents need no update for the commands, 1.7.0 for
  the clearer message.
- Dependencies with published advisories: uv 0.9.24 → 0.13.15 for CI and the server image (bundled CA store
  trusted a compromised emSign root; file write through entry point names), filelock 4.2.10 → 4.6.1 in the vision
  image (lock races and file overwrites, mostly on shared or Windows paths), and the web build's development tools
  cross-spawn 7.0.6 → 7.1.2 and minimatch 11.0.8 → 11.0.13 (not shipped in the console). No other pin moved.
- The web build's Vite 8.3.6 → 8.3.8 (GHSA-p4f5-76q4-ffq7: `npm run dev` exposed on the network let a remote caller
  run code). Only the development server was affected: the server serves the built console and never runs Vite.
  Vite's bundler Rolldown moves 1.2.16 → 1.2.19 with it.
- A deployment's page counts as ready only the replicas the gateway uses (#442). A replica healthy on its machine
  whose address the server refused (`replica-address-refused`) or cannot reach (`replica-unreachable`), with no
  tunnel to it, showed *1/1 ready* in the header while Routing and fallback said *0/1 ready* and **Try it** said
  *No replica is ready yet* with no reason. The header now says *1 of 1 healthy, 0 ready* and why (the same words as
  Setup health), and **Try it** gives that reason; its 409 `not_ready` carries `reason` (`address_refused`,
  `unreachable` or `no_address`). An unreachable replica no longer counts as ready in the routing either, and its
  `endpoints` entry has `ready: false`; the gateway still tries it as before. `GET /api/deployments` and
  `/api/deployments/{id}` add `readiness` (`healthy`, `ready`, `unused`). The Serving list counts the same way.

## [1.6.10] — 2026-12-15

The server says when it cannot reach a replica. A replica healthy on its machine, whose port the server cannot
connect to (a firewall or NAT between them, a server at a cloud provider), used to look ready while every request to
it timed out with 502. The server now checks each ready replica's port every 15 s and shows the problem in Setup
health, on the deployment's page and in the 502 itself. A new how-to covers running the server and the GPUs on
different networks over a VPN overlay.

**Upgrade note.** No migration runs, and agents need no update: the checks run on the server.

### Added

- The server checks that it reaches each ready replica (#437). Every 15 s it opens a TCP connection to the address
  and port the gateway dials. After two failures in a row: a **Setup health** error (`replica-unreachable`) naming the
  machine, address and port; the replica marked *server cannot reach it* on the deployment's page (`unreachable` on
  its endpoint); the gateway's `502 upstream_unreachable` names the address; one warning in the server log. Before,
  such a replica (a firewall or NAT between the server and its machine) showed healthy while every request to it
  timed out. Nothing changes where requests go, and nothing is stored: the checks start again after a restart.
- How-to **Run the server and the GPUs on different networks**: the gateway connects to each replica's host port,
  so a server in another network (at a cloud provider, behind a public tunnel) needs a path to the machines. Steps for
  a VPN overlay (WireGuard; Tailscale the same way): the server's VPN address in `TLS_EXTRA_NAMES` and the agent
  pointed at it, or `FORGEYARD_BIND_ADDRESS` with `REPLICA_NETWORKS`. Troubleshooting **A healthy replica answers
  502** (#437).

## [1.6.9] — 2026-12-14

Alerts for failing GPU hardware, the built-in vLLM engines on vLLM 0.35.0, and tensor-parallel deployments that start.
The agent reads each card's uncorrectable ECC errors, row remaps and NVIDIA Xid events and sends them with its
heartbeat; two new alerts, **GPU memory errors** and **GPU driver errors (Xid)**, use them. `vllm` and
`vllm-pooling` move to vLLM 0.35.0, which takes audio in chat on AMD cards. A vLLM deployment on two or more GPUs no
longer stops on a full `/dev/shm`.

**Upgrade note.** No migration runs. **Update the agents to 1.6.9**: the GPU alerts and the `/dev/shm` fix are in
the agent. A 1.6.8 agent keeps working with a 1.6.9 server, without the new readings. The vLLM 0.35.0 images are
about 10 GB to pull on each machine that starts a `vllm` or `vllm-pooling` deployment.

### Added

- Two alerts about failing GPU hardware, on by default (#191). **GPU memory errors** (`gpu.ecc`, an error): a card
  reports uncorrectable ECC errors since its driver loaded, a pending row remap or a failed one; NVIDIA cards
  through NVML, AMD cards through the amdgpu RAS counter. **GPU driver errors (Xid)** (`gpu.xid`): an NVIDIA Xid that
  NVIDIA's Xid catalog says needs a reset, a restart, support or a new driver is an error, an Xid outside the
  catalog a warning; Xids the catalog leaves to the program (13, 31, 43, 45) send nothing. The agent sends the
  readings with each heartbeat (`ecc_uncorrected`, `rows_pending`, `rows_failed`, `xid`); the server keeps them in the
  card's `detail.health` with a week of Xids (at most 20), so no migration.

  **Upgrade:** both alerts need **agent 1.6.9**: older agents send no readings and the alerts stay quiet for their
  machines. Older servers ignore the new heartbeat fields.


### Changed

- The built-in `vllm` and `vllm-pooling` engines run vLLM **0.35.0** (was 0.32.0). The 0.32.0 ROCm image answered
  500 "Please install vllm[audio]" to every chat request with audio; 0.35.0 takes it (checked on an AMD MI210 with
  Gemma 4 E2B, #386). The `cuda-12.9` variant stays on 0.32.0 for NVIDIA drivers 575-579: vLLM published no CUDA 12.9
  image after 0.33. The 0.35 variants run with `--no-enable-extensible-kv-cache`, so a replica's reservation stays a
  hard budget: since 0.34 vLLM sizes its KV cache from the card's free memory and may grow past
  `--gpu-memory-utilization` (on a shared card, into memory reserved for other replicas). The estimate of a
  sliding-window layer counts one of vLLM's new 64-token blocks (was 16). Text classifiers on `vllm-pooling` are
  the architectures both 0.35.0 and 0.32.0 run.

  **Upgrade:** a deployment of these engines gets the 0.35.0 image at its next start (about 10 GB to pull per
  machine). vLLM 0.35 no longer runs `JambaForSequenceClassification` as a text classifier, and its `llama3_json` tool
  parser sends a tool call's arguments whole instead of piece by piece when streaming.

### Fixed

- A deployment on more than one GPU (vLLM with tensor parallel) never started: the container had the default 64 MiB
  `/dev/shm`, and vLLM 0.32 refused to start with "Insufficient space in /dev/shm" (160 MiB needed on 2 GPUs). The
  agent now starts every container with `--shm-size 2g`, a limit that uses memory only when the engine writes there
  (#428). **Upgrade:** needs agent 1.6.9.
- A machine's page says that CPU models may use its CPU and RAM whatever its GPU access (or that nothing can run
  there when neither runtime works), and a GPU machine's summary shows GPU memory and RAM apart; on **Machines**, a
  GPU machine's RAM cell says CPU models share it (#417).
- The agent update section is in the reader's language: `GET /api/machines/{id}/agent-update` sends a `code` and
  `params` with each step and with the alternative, `note_codes` beside `notes`, and `reason_code` /
  `reason_params` beside `reason`. The English fields stay as they were, so older consoles show what they showed
  (#417).

## [1.6.8] — 2026-12-11

What the enterprise edition's directory sync and sign-in through SSO only need, and a shorter console menu. The
extension interface gains identity hooks, and single sign-on takes identity providers by id, up to a limit an
extension can raise (1 in the community edition). Users has a Users tab and a Sign-in tab; Usage, the request log and
Batches are tabs of one Usage page; the model catalog's Download to… and Remove moved into a ⋯ menu. Single sign-on with
one identity provider and no extension works as before.

**Upgrade note.** No migration runs. Agents need no update: nothing under `forgeyard/agent/` or `images/` changed
since 1.6.7. Bookmarks to `/requests`, `/batches` and `/batches/<id>` keep working.

### Added

- **Identity hooks in the extension interface (#336).** Four hooks for an extension (the enterprise edition's SCIM
  and SSO-only sign-in): `sso_resolve` links a first single sign-on to an existing account, `sso_signed_in` runs after
  each single sign-on in a savepoint of its own, `login_check` can refuse password sign-in, the two-factor step and
  self-registration with a 403 and its own code, and `user_lock` names what manages an account, whose e-mail and
  deletion the users API then refuses with 409 `managed_by_directory`. `forgeyard.accounts.set_status` disables an
  account (ending its sessions) the way the users API does and never changes the owner's status. The users API answers
  a new field, `managed_by` (`null` without an extension). Nothing else changes in the community edition.
- **An account-menu slot for extensions.** The console's extension slots gain `userMenuItems`: links after
  Notifications in the account menu (and in the narrow screens' menu), shown while `GET /api/info` lists their feature,
  admin-only ones to admins. The enterprise edition puts its licence page there. Empty in the community edition.

### Changed

- **Users has two tabs (#407).** *Users* lists the people; *Sign-in* holds the two-factor policy and single sign-on
  (`/users?tab=sign-in`). With a provider limit above 1 (an extension), single sign-on shows each provider in a list,
  edits the one opened and adds more up to the limit; the console saves and removes providers by id.
- **Users shows which accounts a directory manages (#336).** An account with `managed_by` (an extension's directory)
  says "Managed by <directory>: delete it there" under its name and has no Delete button; the 409
  `managed_by_directory` reads in Traditional Chinese too. Nothing changes without an extension.
- **The sign-in page follows an extension's refusals (#336).** While an extension's login check refuses
  self-registration (the enterprise edition's SSO-only sign-in), `GET /api/auth/state` answers `registration: "off"`,
  so the sign-in page no longer offers a sign-up form that is always refused. The 403 `sso_only` reads in Traditional
  Chinese. Nothing changes without an extension.
- **Usage, Requests and Batches are one Usage page (#407).** The main menu loses two entries (13 to 11 for admins in
  the enterprise edition, 12 to 10 in the community edition): one **Usage** entry, shown as current on all three. One
  tab row on each: **Overview** (the Usage tab that was called Requests), **Cost**, **GPU hours**, an extension's tabs,
  **Request log** and **Batches**. Each tab is a link: Cost and GPU hours open at `/usage?tab=cost` and
  `/usage?tab=gpu`, and `/requests` (with its filter), `/batches` and `/batches/<id>` keep their addresses, so links
  from keys, deployments, machines and teams open the same rows. Who sees which tab does not change. The Requests page
  is now titled **Request log**.
- **The request log shows 50 rows at a time** instead of 100 (the console asks for `limit=50`; the API's default stays
  100), and its settings (admins) open from a **Settings** button by the page title instead of sitting under the rows.
- **Identity providers by id (#336).** Every single sign-on path now takes a provider id instead of "the first
  provider". The sign-in page offers each enabled provider, My account links any of them, and the admin API adds
  (`POST /api/identity-provider`), changes and removes (`PUT` / `DELETE /api/identity-provider/<id>`) providers by id
  up to a limit: 1 in the community edition, raised by the new extension hook `identity_provider_limit`.
  `POST /api/auth/sso/start` takes `provider_id`, which may be left out while one provider is enabled. A server with
  one provider behaves as before; `GET /api/auth/state` keeps `sso` and adds `sso_providers`.
- **The model catalog's rows are shorter (#407).** Each row keeps **Deploy**; **Download to…** and **Remove** moved
  into a **⋯** menu on the row, shown to the same people as before. A greyed-out **Remove** (the model is deployed)
  says why under its name. The menu works with the keyboard: the arrow keys, Home, End and Escape.

### Fixed

- **A batch that could never run now fails at once (#418).** A batch for a model whose every deployment answers one
  request at a time (a concurrency of 1, as the transformers server for image embeddings and classification has) used
  to stay `in_progress` with no line started until its window ended: the reserve keeps the only slot for live
  requests. Validation now fails it with `no_batch_slots` on `body.model`. A deployment with `batch_max_inflight` 0
  still pauses batches (they wait). Present since the Batch API (1.6.6).

- A model whose own context is below an engine's smallest context (a 128-token GGUF on llama-cpp, which needs 256) no
  longer lists that engine in the catalog, on its page or when it is added, and a deploy of it answers 422
  `incompatible` with both numbers. Before, the engine was offered and every deploy failed on the estimate (#342).

## [1.6.7] — 2026-12-09

An agent-ready gateway. vLLM deployments of Qwen3, Qwen3-VL, gpt-oss, Gemma 4 and Llama 3.x call tools, and Qwen3 and
Gemma 4 models whose chat template thinks return their thinking in `reasoning`. The gateway speaks Anthropic's Messages
API (`/v1/messages`, to local replicas and Anthropic providers) and OpenAI's Responses API (`/v1/responses`, stateless,
to local replicas and OpenAI and Azure OpenAI providers). Qwen3-Coder 30B-A3B joins the recommended list, a **Connect a
tool** page and panel give the settings for common agents and coding tools, and `compose/` installs the server and an
agent on one host. No migration runs. Agents need no update; a vLLM deployment gets the new flags at its next start.

**Upgrade note (#378).** vLLM deployments of Qwen3, Qwen3-VL, gpt-oss, Gemma 4 and Llama 3.x models get a tool-call
parser at their next start. Qwen3 and Gemma 4 models that think (their chat template has a thinking block) and that
are added to the catalog in 1.6.7 also get a reasoning parser: their thinking comes in the answer's `reasoning` field
(`message.reasoning`, `delta.reasoning`) instead of inside `content` between `<think>` tags, so a client that read the
thinking from `content` must read `reasoning`; `content` keeps the answer. A model already in the catalog before the
upgrade gets no reasoning parser (it answers as in 1.6.6) until it is removed and added again; Forgeyard reads the
chat template when a model is added. Until a deployment restarts it answers as before. Agents need no update: the
server renders the engine's flags.

### Added

- **Connect a tool** (#378, D5). A guide page, `docs/guide/connect-a-tool.md` (and zh-TW), with the settings for
  Open WebUI, Continue, Cline and Roo Code, n8n, LangChain, LlamaIndex and the OpenAI Agents SDK, Codex CLI, Claude
  Code (with Anthropic's statement that it does not support non-Claude models through a gateway) and Aider: the
  endpoint each calls, its address, key, model and CA settings, the context to give the model, and a check. On
  **API keys**, a **Connect a tool** panel fills the same settings with the server's address and a chat model, with a
  download link to the server's CA and a warning when the model's known context is below the tool's minimum. The key
  is a placeholder, except right after a key is created, when the panel shows that key until **Done**. The panel reads
  `/api/keys` and `/api/routes`, as the console already did; no API changes.
- **Tool calling and reasoning on vLLM** (#378, D1, D2). The `vllm` recipe adds `--enable-auto-tool-choice` and a
  `--tool-call-parser` chosen from the model's family, read from the `model_type` of its `config.json` (for Llama also
  its 128,256-token vocabulary): Qwen3 `hermes`, Qwen3-VL `hermes`, gpt-oss `openai`, Gemma 4 `gemma4`, Llama 3.x
  `llama3_json`; and `--reasoning-parser` `qwen3` or `gemma4` for Qwen3 and Gemma 4 models whose chat template thinks
  (it has `</think>` or `<|think|>`: read from `chat_template.jinja` or `tokenizer_config.json` when the model is
  added, kept in the catalog as `thinks`). Qwen3-Coder and Qwen3-*-Instruct-2507 are `qwen3_moe`/`qwen3` models that
  never think: with the parser vLLM put their whole answer in `reasoning` and `content` was null (found on Qwen3-Coder
  30B-A3B FP8 before the release). Recipes gain `if_model: thinks`. A model added from Hugging Face
  gets the flags of its family; one of another family (Gemma 3, for which vLLM has no parser) renders exactly the
  arguments it had. A flag in a deployment's extra engine arguments or a model's engine arguments replaces the one
  it names, and the setup health check no longer warns about these flags there. Recipes gain `if_family` in
  `optional_args` and `tools_arg`. Before, vLLM answered 400 to every chat request with `tools`. The Playground, a
  trial run and **Try it** read the thinking from vLLM's `reasoning` as well as llama.cpp's `reasoning_content`; the
  gateway passes both unchanged.
- **400 `tools_not_supported`** (#378). A chat request with `tools` (and `tool_choice` other than `"none"`) goes only
  to deployments that can call tools, and to providers; when the route has none, the gateway answers 400
  `tools_not_supported` naming the model and its deployment instead of vLLM's message about its flags, and the engine
  never sees the request.
- The recommended Gemma 3 models say in their note that they have no tool calling.
- **Qwen3-Coder 30B-A3B in the recommended list** (#378, D6), for coding agents: `qwen3-coder-30b-a3b` (vLLM, bf16,
  56.9 GiB download, 62.3 GiB with the defaults), `qwen3-coder-30b-a3b-fp8` (vLLM, Qwen's FP8 weights, 29.1 / 34.4 GiB)
  and `qwen3-coder-30b-a3b-gguf` (llama.cpp, Unsloth's Q4_K_M, 17.3 / 18.8 GiB of RAM), all Apache-2.0; sizes and
  licences from `scripts/check_recommended.py`. Its `model_type` is `qwen3_moe`, so the Qwen3 family alone would give
  it `hermes`: the two vLLM entries carry `--tool-call-parser qwen3_coder` as engine arguments, which replaces it.
  Default contexts are unchanged. Connect a tool (en and zh-TW) says which entry to pick, with the memory each needs
  at the contexts the tools want.
- `scripts/accept_all.py`'s gateway group checks, on the vLLM and the llama.cpp Qwen3 models: `tools` gives
  `tool_calls` with JSON arguments, a streamed call comes as tool-call deltas, and the thinking comes apart from
  the answer.
- A how-to, "Use tool calling and reasoning", and the table of flags per family in the reference (en and zh-TW).
- **Anthropic's Messages API to local replicas** (#378, D4, plan item 3). `POST /v1/messages` and
  `POST /v1/messages/count_tokens` take Anthropic's request for a chat model and pass it to a local replica, which
  answers it itself (vLLM 0.32 and llama.cpp 1.0.0 serve both paths); before, both answered 404 `unknown_endpoint`.
  The key may come as `x-api-key` (what Anthropic's SDKs send), on these two paths only. A message goes through the
  same steps as a chat request: the key's model list, limits and cloud setting, the line, waking, balancing, spilling
  between local tiers (the estimate counts `system` and `max_tokens`), `tools_not_supported`, and the media rules for
  `image` blocks (a `url` source is fetched by the gateway). Errors have Anthropic's shape with Forgeyard's `code` in
  `error`, also an engine's error and a stream that breaks off (`event: error`). A stream's tokens come from
  `message_start` and `message_delta`. `count_tokens` is logged with 0 tokens. Providers other than Anthropic are skipped:
  a model only they serve answers 400 `endpoint_local_only` (Anthropic providers: the next entry). Not in batches, not in
  the Playground; `/v1/messages/batches` is 404. A how-to "Use the Anthropic Messages API" and a reference section (en
  and zh-TW). `scripts/accept_all.py`'s gateway group checks messages plain, streamed, with a tool, `count_tokens` and
  `x-api-key` with the Anthropic Python SDK, which the acceptance scripts now install.
- **Anthropic's Messages API to Anthropic providers** (#378, D4, plan item 4). `/v1/messages` and
  `/v1/messages/count_tokens` now also reach a route's providers of kind Anthropic, at Anthropic's own
  `/v1/messages` (not the OpenAI compatibility endpoint chat requests use), so prompt caching, thinking and PDF input
  work there. The body goes as it came (only `model` replaced, the provider model's drop list left out); the headers
  are the provider's key as `x-api-key`, the client's `anthropic-version` (`2023-06-01` when it sends none) and its
  `anthropic-beta` added to the provider's own, never the client's key. The rules of a chat request to a provider
  apply: the key's cloud setting, local tiers first for `fallback`, `X-Forgeyard-Local-Only`, no images to providers,
  budgets, cooldowns, spilling between tiers. Usage and cost come from Anthropic's usage, plain or streamed
  (`message_start` and `message_delta`): the prompt is input plus cache reads plus cache writes, each at its price,
  counted as computed rather than estimated. `count_tokens` at Anthropic reserves no budget and costs 0. Other kinds of
  provider stay skipped; `endpoint_local_only` now says these paths reach local deployments and Anthropic providers.
  A budget's estimate counts a Messages request's `system` prompt.
- **OpenAI's Responses API to local replicas, stateless** (#378, D3, plan item 5). `POST /v1/responses` takes
  OpenAI's Responses request for a chat model and passes it to a local replica, which answers it itself (vLLM 0.32
  serves the path; llama.cpp 1.0.0 turns it into a chat completion); before, it answered 404 `unknown_endpoint`.
  Forgeyard stores nothing: `previous_response_id`, `conversation`, `background: true` and `item_reference` input
  items answer 400 `response_state_not_supported` (send the whole conversation as `input`), `store` is accepted and
  sent to the engine as `false`, and `GET`/`DELETE /v1/responses/{id}`, `/cancel` and `/input_items` answer 404
  `response_not_stored`. Built-in tools (`web_search`, `file_search`, `code_interpreter`, `mcp`, …) answer 400
  `tool_type_not_supported`; `function` tools go only to deployments that call tools (`tools_not_supported`). A
  request goes through the same steps as a chat request: the key's model list and limits (`max_output_tokens`
  counts), the line, waking, balancing, spilling between local tiers (the estimate counts `instructions` and
  `max_output_tokens`), and the media rules for `input_image` (a URL is fetched by the gateway) and `input_file`
  parts. Usage comes from the answer's `usage` or the stream's `response.completed`, with cached and reasoning tokens
  from the details; a stream that breaks off ends with an `error` and a `response.failed` event. Providers are
  skipped (a model only they serve answers 400 `endpoint_local_only`). Not in batches, not in the Playground. A
  how-to "Use the Responses API" and a reference section (en and zh-TW). `scripts/accept_all.py`'s gateway group
  checks the endpoint with the OpenAI Python SDK: plain, streamed, a function call, and the two refusals.
- **OpenAI's Responses API to OpenAI and Azure OpenAI providers** (#378, D3, plan item 6). `POST /v1/responses` now
  also reaches a route's providers of kind OpenAI and Azure OpenAI, at their own `{base URL}/responses` (Azure's v1
  API, `https://<resource>.openai.azure.com/openai/v1/responses`, needs no `api-version`). Still stateless: the
  provider always gets `store: false`, and the stateful fields and paths answer as for local targets. The body goes as
  a chat request to that provider does (only `model` replaced; engine-only parameters and the provider model's drop
  list left out, named in `X-Forgeyard-Dropped-Params`); the provider's key goes as `Authorization: Bearer` (OpenAI)
  or `api-key` (Azure), never the client's key. The rules of a chat request to a provider apply: the key's cloud
  setting, local tiers first for `fallback`, `X-Forgeyard-Local-Only` and local-only routes, no images or files to
  providers, budgets, cooldowns, spilling between tiers. Usage and cost come from the Responses usage, plain or
  streamed (`response.completed`): cached input at the cache-read price, reasoning tokens as output. Built-in tools
  stay refused for providers too (OpenAI would run and bill them outside Forgeyard's budgets). Other kinds of provider
  (Anthropic, Gemini, OpenRouter, other OpenAI-compatible servers) stay skipped; `endpoint_local_only` now says
  `/v1/responses` reaches local deployments and OpenAI and Azure OpenAI providers. A budget's estimate counts a
  Responses request's `instructions`.
- **Batches: a batch waiting for the run window says so.** On the **Batches** list and a batch's page, a batch that is
  `validating` or `in_progress` while the admin's run window is closed shows "Waiting for the run window: it opens at
  20:00 (Asia/Taipei)", plus the time on the viewer's clock when that differs. Before, it sat at 0 lines done with no
  reason given. `GET /api/batches` and `GET /api/batches/{id}` answer three new fields, `waiting_for_window`,
  `window_opens_at` and `window_tz`, worked out on the server's clock; `/v1/batches` is unchanged. Non-admins see it
  too (the batch settings stay admin-only).

- **Single-host install** (#378, D7, plan item 8). `compose/compose.yaml` and `compose/install.sh` put the server and
  an agent for the same machine on one Linux host with Docker: `sudo sh install.sh` writes `.env` (mode 0600) with a
  random join token, this host's address and its GPUs (compose profiles `cpu`, `nvidia`, `amd`), runs
  `docker compose up -d`, waits until the machine has joined and prints the console's address, the CA's fingerprint
  and the setup token. TLS stays on: the agent trusts the server's own CA, copied from the server's volume (the
  certificate only) by a container that runs once the server is healthy. The quick start (en and zh-TW) starts with
  this path; the multi-machine path follows unchanged. CI runs the install with both images and Docker
  (`scripts/single_host_smoke.sh`), and `scripts/time_single_host_install.sh` times it three times.
- **`BOOTSTRAP_JOIN_TOKEN`** (#378). A server setting: a join token from the environment, which the single-host
  install hands to the server and to its agent. It is an ordinary join token row (hash only, **created by**
  `BOOTSTRAP_JOIN_TOKEN`), so it is single use, cancellable and audited like the others. It is taken only on a server
  without machines, is valid for 15 minutes after each start until used, and is never logged. The server does not
  start when it is malformed, when it is first set on a server that already has machines, or when it differs from the
  value a machine already used or an admin cancelled; empty, it is off.

**Upgrade note (single-host install).** Nothing changes for existing installs: without `BOOTSTRAP_JOIN_TOKEN` the server
behaves as before, and the Machines page's join tokens work as they did. No migration; agents need no update.

### Changed

- **Batch settings: the run window is set by click.** **When batch lines start** is **Any time** or **Set hours**;
  the hours are 24-hour hour and minute lists (15-minute steps; a stored minute off the steps stays), with quick picks
  (Nights 20:00–08:00, Small hours 00:00–06:00, Outside office hours 18:00–09:00), time zone suggestions and a "use
  this browser's" link, and a line that says the window in words ("…, overnight: 12 h a day"). The stored value is
  still `"HH:MM"`.
- **Teams: admins pick the person to add.** A team's **Members** section offers admins the accounts to add (search
  by username or e-mail, click or arrow keys and Enter; people already in the team are left out). A team's managers
  still type the username: they cannot list accounts, and this change does not widen what they see.
- **The full regression checks media in chat.** `scripts/accept_all.py` has an `mm` group (after `batch`, on the
  GPU machine) with `scripts/accept_mm.py`'s checks: Qwen3-VL-8B with an image and a video, then Gemma 4 12B with an
  image and speech. Before, images, audio and video sent to a chat model were only checked by running
  `accept_mm.py` alone. `accept_mm.py --audio` now sends a recording of speech (the one **Try it** uses) and checks
  that the answer holds its words; it sent a 440 Hz tone and only checked that an answer came back.

### Fixed

- **A machine stays connected when a deployment is deleted while its agent reports.** The server read the machine's
  replicas and their workloads in separate statements; a deployment deleted in between left a replica without its
  workload, the report failed with `AttributeError`, and the server closed the agent's connection (4003
  `bad_message`), so the machine showed as offline for about 2 s and reconnected. When the deletion landed after the
  read, the write failed instead (`StaleDataError`, or a foreign key error on the replica's event). Replicas are now
  read with their workloads in one statement, and a report that loses that race is applied once more on what is left.
  A message the server refuses is now logged with its type and cause; before, only the agent's log said why. Found by
  the 1.6.7 regression.
- **`accept_all.py` removes every throwaway user after a long run.** A user whose idle sign-in ended during the run
  (about two hours) made the cleanup fail with 401 `session_ended`, and the user stayed on the server. The cleanup now
  signs it in again before it revokes its keys and deletes it.
- **Adding a model from a source that stalls answers 422, not 500.** When Hugging Face (or a model URL) sent its
  headers and then stalled for longer than the read timeout (30 s), the read's `TimeoutError` was not caught and
  **Add model** got an Internal Server Error. A failure while the body arrives is now refused like one while
  connecting (422 `cannot_inspect`, with the source's host and the reason). Present since 1.0; found by the 1.6.7
  regression on a slow link.
- **The single-host install on Docker 24.** The quick start asked for Docker 25, but the install also works on
  Docker 24 (measured on 24.0.5: 36.7 s mean over 3 runs, images already pulled); Docker 24 only checks the starting
  server every 30 s instead of every 2 s. The quick start says so, and `install.sh` prints one line about it on Docker
  24 and older. `scripts/time_single_host_install.sh` skips the pull when the images are already on the host (an image
  built there is on no registry, so the pull could only fail) and names the Docker version in its summary.

- **Messages usage, read the way Anthropic defines it** (#378). The acceptance run of the Messages API reported a
  streamed llama.cpp answer as "1+381 tokens" next to a plain one of 23 input tokens, which looked like an undercount.
  It was not one: Anthropic's `input_tokens` leaves out the tokens read from the prompt cache, and llama.cpp reused 16
  of the 17 prompt tokens of a request it had seen (vLLM likewise: 5 input and 16 cache reads). The gateway already
  counted the whole prompt (input + cache reads + cache writes) in the request log, Usage and budgets, plain and
  streamed. `scripts/accept_all.py`'s Messages checks now report the whole prompt with its parts and check that the
  request log counted the same; tests replay the streams captured from llama.cpp 1.0.0 and vLLM 0.32. The how-to
  explains `usage.input_tokens`, and its Python example passes the CA with `anthropic.DefaultHttpxClient` (Anthropic's
  SDK 2.x refuses an `httpx.Client`).
- **The run window's time zone is picked from a list.** The field was a text box with suggestions, which in Chrome
  lists only the zones that match what the box holds, so with `Asia/Taipei` in it no other zone showed. It is a select
  now: this browser's zone, UTC and the current one first, then every zone by region with its offset from UTC. A
  browser that cannot list zones keeps the text box. The stored value is unchanged.
- `scripts/accept_all.py`: the snippet that names what widens a page held `\s` in a plain Python string, so every run
  printed a `SyntaxWarning`; it is a raw string now. Ruff's W605 (invalid escape sequence) is on, so CI refuses the next
  one.

## [1.6.6] — 2026-12-03

Batches on spare slots, in the community edition: OpenAI's Batch API (`/v1/files`, `/v1/batches`) runs a file of
chat, completion or embedding requests on local deployments, on the slots live requests leave free, optionally only
inside a run window, with a **Batches** page in the console. Also a fix for AMD cards: a ROCm engine in a container
now sees its card; and a table wider than its card scrolls inside it instead of cutting off its last columns. One migration (`0027_batches`) runs on start. Agents on machines with AMD cards need an update;
other agents work unchanged.

### Added

- **Batch files** (#192, community edition; the first part of the Batch API, 1.6.6). `/v1/files` takes the input files
  of OpenAI's Batch API the way OpenAI does: `POST /v1/files` (multipart, `purpose=batch`, optional `expires_after`),
  `GET /v1/files` (`purpose`, `limit`, `after`, `order`), `GET /v1/files/{id}`, `GET /v1/files/{id}/content` and
  `DELETE /v1/files/{id}`, in OpenAI's shapes (`status: "processed"`), so the official SDKs work unchanged. An upload is
  read as it arrives and checked line by line as OpenAI does (JSON objects, a unique `custom_id` of at most 512
  characters, `method` POST, `url` one of `/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`, `body` an
  object); the first problem answers 400 with its code and `error.line`, and nothing is kept. At most 200 MiB and
  50,000 request lines a file, one line at most `GATEWAY_MAX_BODY_MB`; all batch files of the server together at most
  `storage_gb` (20 GiB; 413 `storage_full`, Setup health `batch-storage-high` at 80 % and `batch-storage-full` at
  100 %). A file is seen only by the API key that uploaded it (another key's id answers 404 `file_not_found`), expires
  after `retention_days` (7; an admin sets 1 to 30 with `PUT /api/batches/settings`, audited as
  `batch.settings_changed`) or the client's shorter `expires_after`, and is deleted by an hourly prune. **Batch files
  are prompt content kept on disk**, the first Forgeyard keeps: under `data/batches/`, mode 0600, not encrypted (the
  reference advises disk encryption). Migration `0027_batches` adds `batch_files`, `batches` and
  `request_log.batch_id` (a partial index) for the whole Batch API. Reference: [Batch files](docs/guide/reference.md#batch-files).
- **Batches** (#192, community edition; the second part of the Batch API, 1.6.6). `POST /v1/batches`,
  `GET /v1/batches`, `GET /v1/batches/{id}` and `POST /v1/batches/{id}/cancel` in OpenAI's shapes, so the official SDKs
  work unchanged. A batch runs the lines of an input file against `/v1/chat/completions`, `/v1/completions` or
  `/v1/embeddings`, one model per batch, through the states `validating`, `in_progress`, `finalizing`, `completed`,
  `failed`, `expired`, `cancelling` and `cancelled`. Validation checks every line (the endpoint, one model the key may
  call and a deployment serves, no streams, text only) and lists up to 100 problems with line numbers.
  `completion_window` is `24h` or longer, up to the admin's `max_window_days` (7; 1 to 30); a key has at most 10 batches
  that are not over. Results go to an output file (each engine answer, any status) and an error file (lines with no
  answer, and lines that never ran: `batch_expired`, `batch_cancelled`), both `batch_output` files of the batch's key,
  kept for `output_expires_after` when given (capped by the retention days), else for the retention days.
  **Lines use spare slots only**: a quarter of each replica's `concurrency` (at least 1) stays free for live requests,
  no line starts while a live request waits for a slot or a wake, lines never go to a cloud provider, and they do not
  drive autoscaling. Each line is a request in Usage, the request log and `/metrics` with source `batch`; batch lines
  are not counted against the key's rpm and tpm, and a quota refusal from an extension pauses the batch instead of
  failing lines. Revoking the key cancels its batches. After a restart, batches in progress go on; lines that were in
  flight run again (at least once). New extension hooks `batch_admit`, `batch_order` and `batch_hold` (no-ops without
  an extension). New metrics `forgeyard_batch_lines_total`, `forgeyard_batches` and
  `forgeyard_batch_slots_in_flight`. Reference: [Batches](docs/guide/reference.md#batches).
- **Batch scheduling** (#192, community edition; the third part of the Batch API, 1.6.6). A live request that has to
  wait on a tier (in the gateway's line, or in the engine's queue behind full slots) halves the batch share of that
  tier's deployments; each 10 seconds without a live wait gives one slot back. API keys take the spare slots in turn,
  one line each, so a large batch does not hold back another key's small one. A batch wakes its asleep deployment at its
  first line (the `woken` column) and, with a run window, once more at each opening of the window (decided on #192), so
  a window closed longer than the deployment's `idle_minutes` does not leave the batch waiting until it expires; the
  deployment otherwise follows its normal sleep rules. A new deployment
  parameter `batch_max_inflight` (0 to 1,024, restarts nothing) caps a deployment's batch lines. An admin may set one
  server-wide run window (`run_window`: `start`, `end`, `tz`); outside it no batch line starts, and batches still expire
  at their own time. The server keeps each running batch's rate and estimated end for the console (not in OpenAI's batch
  object). Reference: [Batches](docs/guide/reference.md#batches).
- **The Batches page** (#192, community edition; the fourth part of the Batch API, 1.6.6). **Batches** (next to
  **Requests**) lists batches newest first with their status, lines done, rate and estimated end; a batch's page shows
  its lines (answered, failed, not run yet), the problems found in its input file, its result files and **Cancel
  batch**. Who sees which batches follows the request log: your own, everyone's for admins, a team key's for the
  team's managers. **Only the person whose personal key made a batch downloads its results** (they hold prompts and
  answers); admins and team managers see the batch, not its content. Admins change the batch settings there (retention,
  storage, longest completion window, run window with its time zone). **Requests** filters by batch and links a batch
  line to its batch; **Usage** splits its chart by source (live API, batch, Playground). A deployment's advanced
  settings have **Batch lines at most** (`batch_max_inflight`). A new alert kind **`batch.expired`** (a warning, off
  by default) tells admins when a batch ran out of time with lines not run. Guide: [Send a batch](docs/guide/how-to.md#send-a-batch).

### API changes

- `POST /v1/batches`, `GET /v1/batches`, `GET /v1/batches/{id}` and `POST /v1/batches/{id}/cancel` are new (they
  answered 404 `unknown_endpoint` before).
- `GET`/`PUT /api/batches/settings` take and answer `max_window_days` (1 to 30, 7 by default) next to `retention_days`
  and `storage_gb`, and `run_window` (`{"start": "HH:MM", "end": "HH:MM", "tz": "<time zone>"}` or `null`, the
  default; a bad one answers 422 `bad_run_window`).
- Deployments take the parameter `batch_max_inflight` (0 to 1,024).
- `GET /api/batches`, `GET /api/batches/{id}`, `POST /api/batches/{id}/cancel`, `GET /api/batches/{id}/output` and
  `GET /api/batches/{id}/errors` are new (console session; the result files for the batch's owner only, 403
  `not_batch_owner` for others who may see it). Audit action `batch.cancelled`.
- `GET /api/requests` takes `batch=<batch id>`; its rows have `batch_id` (null except on batch lines).
  `GET /api/usage/series` takes `split=source`.
- The notification kind `batch.expired` is new (off by default).
- Usage, the request log and `/metrics` have a new source `batch` (`forgeyard_gateway_requests_total{source="batch"}`);
  a batch line's request-log row carries `batch_id` in JSON downloads and exports (other rows keep exactly the fields
  they had, so checkpoints of rows written before the upgrade still verify).

### Changed

- **`scripts/accept_all.py` group `teams`** (`scripts/accept_teams.py`; acceptance only, nothing changes for a
  server). Teams (1.6.1) are now checked end to end on a real server in every release regression: who adds people and
  who makes team keys; a team-owned deployment (Qwen3-0.6B on vLLM on a share of a card) answers the team key, and its
  request log row and usage name the team; the team's GPU hours grow like a measured 90-second window times the card
  share and stop when the deployment is stopped; the manager changes, stops and starts it, a member and another team's
  manager get 403, engine arguments and the team stay with operators; with `--cloud-provider` one request reaches the
  provider, counts to the team's budget, and a budget just above that spend refuses the next one (402,
  `X-Forgeyard-Budget-Exhausted: team`) and alerts at 80 % and 100 %; the Teams pages in a browser; a team key outlives
  its maker and stops when revoked; a team with a working key or a deployment is not deleted (409). The run lists
  teams left by a killed run, and `teams` runs before the other GPU groups, after `requests`.
- **`scripts/accept_all.py` group `batch`** (#192, the fifth part of the Batch API; `scripts/accept_batch.py`;
  acceptance only, nothing changes for a server). The Batch API is checked on a real replica (Qwen3-0.6B on vLLM on a
  share of a card; the CPU model without a GPU machine) in every release regression: `/v1/files` with the official SDK
  and its refusals; a 20-line chat batch completes with the right answers, one result line per `custom_id`,
  `request_counts` that match its files, a request log row with source `batch` per line, the batch source in Usage, and
  a key with rpm 1 that still finishes it; batches naming an unknown or a second model end `failed` with their errors;
  live requests are answered while a batch of long lines runs, and its lines in flight stay within `concurrency` less
  the reserve (read from `/metrics`; the live latency with and without the batch is in the report's notes); cancel; the
  run window; another person's key gets 404, and a team key's results are read only with that key; `output_expires_after`
  within the retention; an embeddings batch on the CPU machine when one can be placed; the Batches pages in a browser.
  `batch` runs after `teams` and is a GPU group. Its cleanup cancels its batches that are still running and deletes
  their files, and puts the run window back.

### Fixed

- **A table wider than its card cut off its last columns.** At widths between 761 and about 1,200 px, a table with
  long content (on **API keys**, a team key with a long team name) was clipped by its card: the Status column and the
  Limits and Revoke buttons could not be reached, and the header's hidden text widened the page. Tables now scroll
  sideways inside their card. Found by the release regression's console group at 900 px; since 1.6.1 (team keys).
- **`scripts/accept_all.py`**: the `requests` group named its team `accept-<run>-team`, the name the `teams` group makes
  later in the same run, so a full run failed the `teams` group (409 `team_name_taken`); it is now
  `accept-<run>-reqlog-team`. A page that scrolls sideways in the console group now names the elements past the edge
  (with their table row) and saves a screenshot at that width.
- **A ROCm engine in a container saw no AMD card.** The agent gave every container without NVIDIA cards
  `CUDA_VISIBLE_DEVICES=""`, and HIP reads that variable when `HIP_VISIBLE_DEVICES` is not set, so a container with an
  AMD card (vLLM's ROCm image, llama.cpp's ROCm build) started with 0 devices and failed ("out of bounds for 0
  devices"). A container with AMD cards no longer gets it. Engines in containers using Vulkan and processes were not
  affected. **Agents need an update** for this fix. Checked on a Ryzen AI MAX+ 395 (Radeon 8060S, gfx1151) with vLLM
  0.32's ROCm image: Qwen3-VL-8B started and answered an image in chat 3 times out of 3; the docs no longer list
  that image as not checked on real hardware.

### Upgrade notes

- **One migration** (`0027_batches`) runs on start: two new tables (`batch_files`, `batches`) and a column
  `request_log.batch_id` with a partial index. A SQLite database is copied first, as since 1.6.5.
- **Batch files are prompt and answer content kept on disk**, the first Forgeyard keeps: under `data/batches/`, mode
  0600, not encrypted. They are deleted after the retention (7 days by default). Use disk encryption if that content
  must be protected at rest. Back up `data/batches/` with the rest of the data folder.
- Nothing runs until a client creates a batch; no setting is needed. Batches use only local deployments and never
  spill to a cloud tier.
- **Agents on machines with AMD cards need an update** (the machine's page shows the command) for ROCm engines in
  containers. Agents on NVIDIA and CPU machines need no update.

## [1.6.5] — 2026-12-02

A security release, from a review of the whole server in December 2026. The server decides where the gateway sends a
replica's requests, a URL model's SHA-256 is recorded only from a download the server asked for, sign-in
limits hold for requests sent at the same moment, and only the owner gets the owner's password link; a
stored secret no longer follows a change of address, the data folder is private, the console's origin runs no
third-party script, and what the images and CI install is pinned. No migration; the agents need no update. The same
fixes are in 1.4.6 for the 1.4 long-term support line.

### Security

- **The sign-in back-off and the two-factor try limit now hold for requests sent at the same moment.** A try used
  to be counted only after its password, code or token had been checked, so requests that arrived together could
  get more checks than the limit allows. Now every try counts from the moment it starts, and is
  handed back only when it was not a failure (a right password, a refusal for another reason). This covers password
  sign-in, the two-factor code step, the password or code asked again before a change in My account and before the
  secret-key backup, and the doors without an account (the setup token, an agent's join token, a set-password link,
  self-registration and the single sign-on finish), on SQLite and PostgreSQL alike. A two-factor sign-in now takes
  one of its 5 tries before the code is checked, so parallel wrong codes no longer answer 500, and a sixth code is
  never checked. Limits are unchanged: 5 free failures per account (`LOGIN_FREE_FAILURES`), 30 per address in 15
  minutes (`LOGIN_IP_FAILURES`). Requests over the limit get 429 as before. The secret-key backup now answers a
  passphrase problem (422) before it looks at the back-off.
- **Only the owner can get a set-password link for the owner.** Every other change to the owner (role, status,
  deletion, two-factor reset) was already refused to other admins; the password link was not, and using it sets
  the password and ends the owner's sessions. `POST /api/users/{id}/password-link` for the owner, by anyone but the
  owner, now answers 409 `owner_protected`, and **Users** no longer offers that button on the owner's row to other
  admins. An owner who lost the password gets a link on the server host with the new command
  `forgeyard users password-link NAME` (any account; audited as `user.password_link_issued` by `cli`), next to
  `users reset-mfa`.
- **The server decides where the gateway sends a replica's requests.** Until now the gateway dialled whatever
  address and port a machine's agent reported for a replica, so a machine whose agent was changed could make the
  server send requests to other hosts, including the server's own loopback ports, and pass the answers back through
  `/v1`. The server now dials a replica only on an IP address that is the address its machine connects from (as
  the server sees it, through `TRUSTED_PROXIES`) or inside the new setting `REPLICA_NETWORKS`, and only on a port
  inside the range the agent announced. The URL is built from the address and the port, so nothing in a report can
  become a path, a query or user info. A refused report keeps no address: the server logs it once, the deployment
  says so, and **Setup health** shows the error `replica-address-refused` with what to do. Stored ports are checked
  again at each agent's next connection.
- **A URL model's SHA-256 is recorded only from a download the server asked for.** The first SHA-256 any machine
  listed in its cache report used to become the value every later copy of a URL model is checked against,
  including copies other machines get from a machine's cache through the server. Now only a machine the server
  asked to download that model (a replica of it placed there, or a **Download to…**) sets it. Hugging Face models
  are not affected: their checksums come from Hugging Face.

- **A stored secret no longer follows a change of address.** A provider's API key, a notification channel's secrets
  (bot and access tokens, the SMTP password, a webhook's signing secret and header values, the ntfy token, the
  PagerDuty routing key) and the identity provider's client secret were kept when an admin changed only the address
  they are sent to. Now a change to another origin (scheme, host or port; for e-mail another mail server, port or
  encryption) drops every stored secret the same change does not send again. A new path on the same origin keeps
  them. The answer lists what was dropped, and the console says so.
- **The data folder and the SQLite database are private to the server's account.** Outside Docker a new data folder
  was 0755 and `forgeyard.db` 0644, so other local accounts could read the database. The server now makes the folder
  0700 and the database 0600, and on every start tightens a folder or database another account could read, with one
  log line saying what changed. The server image's `/data` was already 0700.
- **No third-party script on the console's origin.** The Swagger UI page at `/api/docs` loaded its script from a CDN,
  unpinned. The page is gone (nothing linked to it); the schema stays at `/api/openapi.json`. Every answer except the
  gateway's carries a Content-Security-Policy that lets the console run only its own code (scripts, styles and
  requests from its own origin; images, media and fonts also from `data:` and `blob:` URLs it makes itself).
- **Supply chain.** The agent image installs its Python packages from the hash-pinned files `install.sh` uses
  (`--require-hashes`, wheels only) and its own wheel without dependencies; before, each release took the newest
  versions PyPI had that day. CI checks the built image's packages against those files. uv is installed from
  `scripts/uv-requirements.txt` (one version, a SHA-256 per file) in CI, the release workflow and the server image.
  Every GitHub action is pinned by commit, `ci.yml` runs with a read-only token, and the release jobs log out of
  Docker Hub right after pushing, before anything else runs.

### Upgrade notes

- The sign-in and owner changes need no migration and no setting.
- A script that asked for the owner's set-password link as another admin now gets 409 `owner_protected`.
- **Agents need no update**: every agent since 1.4.0 publishes its replicas on its own end of its connection to the
  server, which passes the new check on the LAN, on the server's own host, and behind an SSH tunnel that ends on
  the server's host (as in the guide). Two set-ups need a setting on the server, or their replicas get no requests
  after the upgrade: an agent started with `FORGEYARD_BIND_ADDRESS` set to another address than the one it
  connects from, and an agent behind NAT. Add that address or its network to `REPLICA_NETWORKS`. A server behind a
  reverse proxy needs `TRUSTED_PROXIES` set to the proxy's address, as the guide already says; without it every
  machine seems to connect from the proxy. **Setup health** names any machine affected.
- The agent address on a machine's page is now the machine's own when it connects through a trusted proxy, not the proxy's.
- A URL model whose SHA-256 is already recorded keeps it. To record it again from a machine you trust, remove the
  model from the catalog and add it again, then download it to that machine.
- **A backup before every migration (SQLite).** When a start would change the database, the server first copies it
  to `data/backups/forgeyard-before-<version>-<time>.db` (SQLite's online backup; folder 0700, file 0600), keeps the
  last 3, and logs where. If the copy cannot be made, the start stops before anything changes. PostgreSQL is not
  copied: the log says a migration runs and points at `pg_dump`. The guide has a new section,
  [Go back to the previous version](docs/guide/how-to.md#go-back-to-the-previous-version).
- **Permissions.** The first start of this version may tighten the data folder to 0700 and `forgeyard.db` (with its
  `-wal` and `-shm`) to 0600, and says so once in the log. A backup job or another tool that read them as another
  account needs to run as the server's account (or as root).
- **No database change.** Agents need no update; any agent version keeps working with this server.

### API changes

- `PATCH /api/providers/{id}`, `PATCH /api/notify/channels/{id}` and `PUT /api/identity-provider` answer a new field,
  `dropped_secrets`: the names of the stored secrets this change removed because their address moved to another
  origin (empty otherwise).
- `PATCH /api/notify/channels/{id}` answers 422 `secret_needed_for_new_address` (with `field`) when the address moves
  and a secret the kind requires (a webhook's signing secret, the SMTP password with a username, a token) was not sent
  again. Nothing is changed then.
- `GET /api/docs` is gone (404).

### Changed

- **The backend tests run in 4 shards per database, and each test run migrates the database once.** Development and
  CI only; nothing changes for a server. CI runs the suite as `backend tests (SQLite 1/4)` … `(PostgreSQL 4/4)`, split
  by pytest-split (MIT, a new development dependency) from the per-test times in `tests/durations.json`; the required
  checks keep their names, `backend` and `backend-postgres`, and now pass only when every shard succeeded and
  `scripts/check_shards.py` finds that the shards together ran every collected test exactly once, with no failure. An
  app start on an empty test database copies a database migrated once per run (`tests/dbtemplate.py`, a new secret
  key for each copy) instead of running all 26 migrations; tests about migrations still run them. On one 48-core machine the whole suite took 43 minutes in one process (3 runs, within 30 s of each other) and 10 minutes as 4 parallel shards (1 run); the shards' own times add up to 35 minutes, so copying the template saves about a fifth.
  Running the suite on PostgreSQL now needs a role that may create databases. See
  [development](docs/development.md#build-and-test).

### Fixed

- Saving a provider's **Settings** on its page answered "No such API route": the form sent the change to a
  wrong address since 1.4.0. It saves again.

## [1.6.4] — 2026-12-01

Notifications and alerts (#191), in the community edition. Admins add channels on the new **Notifications** page:
Discord, Slack, Microsoft Teams, Telegram, LINE, e-mail over SMTP, a signed webhook, ntfy and PagerDuty, each in
English or Traditional Chinese. The server works out every 15 seconds what is wrong (machines offline, GPUs lost,
changed or too hot, deployments failing or waiting for room, a full model cache, budgets at 80 % and 100 %, error
rates, Setup health errors, a failing channel) and sends a message when an alert starts and when it is over. Messages
are grouped, errors repeat daily, and admins mute an alert or give a channel quiet hours. A heartbeat ping to an
outside check tells you when the server itself is down, and `FORGEYARD_NOTIFY=off` keeps a copy of a server's data
from sending to the real channels. An open console now says when Forgeyard was updated and offers to reload. Nothing
is sent until an admin adds a channel. Routing rules (sending an alert to channels by more than its kind), maintenance
windows and escalation are not in the community edition: they are planned for the enterprise edition.

### Upgrade notes

- **One migration runs on start, `0026_notifications`.** It adds three tables: `notify_channels` (the channels, their
  secrets encrypted with the server's secret key), `notify_alerts` (each alert's state, so a restart neither sends an
  alert again nor loses one) and `notify_deliveries` (the outbox and the 30-day sent log), with indexes on
  `(status, next_at)`, `(created_at)` and `(channel_id, id)`. Ids are never given out twice (AUTOINCREMENT on
  SQLite). No existing table or row changes. The per-kind settings and the heartbeat URL are `server_settings` rows
  (`notify.kinds`, `notify.heartbeat`), written only when an admin changes them; without them the built-in defaults
  apply. Back up before upgrading as always ([how](docs/guide/how-to.md#back-up-and-restore)). **To go back to
  1.6.3**, restore that backup. The migration also goes down: that drops the three tables (every channel with its
  secrets, the alerts and the sent log) and the two settings rows.
- **Nothing is sent until an admin adds a channel and turns it on.** With no channel turned on, no alert is worked
  out, Setup health does not run in the background, and the gateway's error counters count nothing: a request pays a
  median of 0.18 µs for the check (0.178–0.186 over 7 runs of 1,000,000 calls), against 0.15 µs for an empty function
  call. With a channel on, it pays 0.96 µs (0.77–0.98) for the counters, far below a request's milliseconds. The
  sender looks at the outbox every 2 seconds: one indexed query, a median of 1.10 ms on SQLite when it is empty (p90
  1.29 ms, 300 runs). With a channel on, Setup health also runs every minute in the background: a median of 54 ms
  (42–141 over 10 runs) on a copy of a lab server's data with 3 machines and 12 deployments, 76 ms (73–112) with 50
  machines.
- **Copies of a server: start them with `FORGEYARD_NOTIFY=off`.** A copy of a server's data with its secret key (a
  restored backup, a test or staging server) has the real server's channels and heartbeat URL. Started as it is, it
  posts alerts to the real channels and pings the real monitor, which then hears that all is well while the real
  server may be down. `python -m forgeyard secrets restore` now ends with a reminder
  ([Copies of a server](docs/guide/notifications.md#copies-of-a-server)).
- **Messages leave through the egress rules of cloud providers**: https and public addresses only, unless a channel
  (or the heartbeat) is marked **Inside your network**; no redirect is followed. A server that cannot reach the
  internet can still send to a self-hosted ntfy, a webhook receiver or a mail relay on its network that way.
- **A console opened before the upgrade does not show the update banner**: its page has no code for it. Reload it
  once; from then on, an open console offers **Reload** when the server runs another build or version.
- **No new dependency**: `pyproject.toml`, `uv.lock`, `web/package.json` and `web/package-lock.json` change only in
  the version. The senders use httpx and `smtplib`, and the console's build id comes from a small plugin in
  `web/vite.config.ts`.
- **An extension built for 1.6.3 must be rebuilt for 1.6.4.** The extension interface is internal and versioned to the
  exact release; 1.6.4 adds the notification hooks, `notify.enqueue`, the console slots `findingTexts` and `notifyTabs`
  and `refreshInfo()` (see *Added*), and the server refuses to start with an extension built for another version,
  with a message that names it. An install without an extension (every community install) is not affected.
- **The agents need no update.** Nothing the agent runs changed since 1.6.3:
  `git diff v1.6.3 v1.6.4 -- forgeyard/agent Dockerfile.agent images/` is empty. Of the 52 modules the agent's code
  can import, none changed. A 1.6.3 agent works unchanged. The machine page still offers **Update the agent**,
  because the agent's version differs from the server's. The vision image pin stays at `forgeyard-vision` 1.5.4rc1:
  the vision image's source did not change. GPU ECC and Xid errors need an agent change and come in a later 1.6.x.

### API changes

Old clients see one change: `GET /api/info` answers two more fields, `build` and `notify_sending`. Every other answer
stays the same; the rest are new endpoints and fields. The notification endpoints are for admins only (others get
403 `forbidden`), and secrets are write-only: an answer has `secret_hints` (a URL as `scheme://host/…last4`, a token
as `…last4`, a password, signing secret or header values as `set`), never the secret.

- `GET /api/notify/channels`: the channels, the kinds with their messages a minute and defaults, and the languages.
  `POST /api/notify/channels` adds one (`name`, `kind`, `language`, `inside_network`, `enabled`, `config`, `secret`,
  `kinds`, `quiet`): 201; 409 `name_taken`; 422 `bad_kind`, `bad_language`, `bad_quiet`, or `bad_setting` with the
  `field`. `PATCH /api/notify/channels/{id}` changes one (`config` replaces the settings; `secret` is merged: a value
  replaces, `""` removes an optional one, a secret not sent is kept). `DELETE /api/notify/channels/{id}` deletes one
  with its sent log.
- `POST /api/notify/channels/{id}/test`: sends a test message now and waits at most 10 s for the answer (`ok`,
  `status`, `code` and `error` when it failed, `ms`); never retried. 409 `notify_off` on a server started with
  `FORGEYARD_NOTIFY=off`: nothing is sent, recorded or audited.
- `GET /api/notify/deliveries`: the sent log, newest first, filtered by `channel_id` and `status` (`pending`,
  `failed`, `sent`, `dropped`), paged with `before` / `next_before` and `limit` (at most 200); also `counts` by status
  and `kept_days` (30). An alert's message has `alert_kind` and `alert_scope`.
- `GET /api/notify/kinds`: the event kinds with `on`, `threshold` (with `threshold_range` and `unit`), `severity`,
  `wait_seconds`, `repeat_hours`, `resolve`, `channels`, and `label` and `description` (an extension's kind: its words
  per language; `null` for built-in kinds and when it gave none). `PATCH /api/notify/kinds/{kind}` changes `on`,
  `threshold` and `channels`: 404 `not_found`; 422 `bad_threshold`, `bad_channel`.
- `GET /api/notify/alerts`: the alerts now (`pending`, `firing`; `state=all` adds those resolved in the last 30 days),
  with `evaluated_at`, `every_seconds` (15), `advisor_ms` and `channels_on`. `POST /api/notify/alerts/{id}/mute` with
  `hours` 1, 8 or 24 (0 unmutes): 422 `bad_hours`.
- `GET`, `PUT` (`{"url", "inside_network"}`; `url: null` keeps the stored one) and `DELETE /api/notify/heartbeat`.
  With sending off it answers `last_code: notify_off` and `not_sending`.
- `GET /api/info` answers `build` (the console build's id, 12 hex characters, or `null`) and `notify_sending`.
- Webhook channels' requests carry `X-Forgeyard-Timestamp` and `X-Forgeyard-Signature`.
- Audit actions: `notify.channel_created`, `notify.channel_changed`, `notify.channel_deleted`,
  `notify.channel_tested`, `notify.kinds_changed`, `notify.alert_muted`, `notify.heartbeat_set`,
  `notify.heartbeat_cleared`. Setup health findings: `notify-channel-failing` (warning) and `notify-off` (info).

### Added

- **Notification channels** (#191, #337, community edition). Admins add, change, test and delete channels on the new
  **Notifications** page: in the account menu between Get started and Guide, in the phone menu beside Get started,
  and linked from Get started.
  - Kinds: Discord, Slack, Microsoft Teams (Workflows), Telegram, LINE (Messaging API), e-mail over SMTP (STARTTLS or
    TLS, the certificate checked against the server's name; no encryption only inside your network), a webhook signed
    with `X-Forgeyard-Timestamp` / `X-Forgeyard-Signature`, ntfy and PagerDuty Events v2. Several channels of any
    kind; each sends in English or Traditional Chinese.
  - A channel's secrets (webhook URLs, tokens, the SMTP password, the signing secret, header values) are stored
    encrypted, answered only as their last four characters or "set", and kept out of every log line (httpx's request
    lines too), the audit log and the sent log.
  - Everything goes through the egress rules of cloud providers: https and public addresses unless **Inside your
    network**; no redirect is followed.
  - A message that fails is retried after 10 s, doubling up to 15 minutes with jitter, or after the service's
    Retry-After. A 4xx refusal is not retried; after 24 hours a message is given up. Each channel sends at most its
    kind's messages a minute.
  - **Send a test** sends at once and shows the service's answer. **Sent** lists 30 days of messages, pruned hourly.
  - Audit: `notify.channel_created`, `_changed`, `_deleted`, `_tested`. `python -m forgeyard secrets reset` drops
    channel secrets it cannot read and turns those channels off.

  Guide: [Notifications](docs/guide/notifications.md), with one section per channel kind.
- **Alerts** (#191, #339, community edition). Every 15 seconds the server works out what is wrong now, and sends a
  message when an alert starts and when it is over.
  - On by default: a machine offline (2 minutes), GPUs that new processes cannot open, GPUs added or removed, a GPU at
    90 °C for 5 minutes, a deployment that keeps failing (3 restarts in 15 minutes) or cannot be placed, a nearly
    full model cache, budgets at 80 % and 100 %, a provider's or the `/v1` gateway's error rate, any other Setup
    health error, and a channel that has failed for an hour (sent to the other channels; also the Setup health
    warning `notify-channel-failing`).
  - Off by default: outdated agents, slow wakes, Setup health warnings.
  - The error rates come from request counts kept in memory for 5 minutes, only while a channel is on.
  - Errors are sent again every 24 hours while they last; warnings are not.
  - Messages of one kind within 30 seconds are grouped into one; PagerDuty and the webhook keep one per alert.
  - An alert that changes state 4 times in an hour is held until it has been stable for 15 minutes.
  - No wait counts from before 3 minutes after the server started, so a restart sends nothing when the agents
    reconnect.
  - Admins mute one alert for 1, 8 or 24 hours, and give each channel a daily quiet window that holds warnings and
    notes for one summary at its end; errors still go.
  - The new **Events** tab lists the alerts now and each kind with its on/off, threshold and channels.
  - Setup health runs in the background every minute while a channel is on.
  - State is kept in `notify_alerts`, so a restart neither repeats nor loses an alert. Audit: `notify.kinds_changed`,
    `notify.alert_muted`. With no channel turned on, nothing is worked out.
- **Heartbeat ping** (#191, #340, community edition). Under **Notifications → Channels**, an admin pastes the ping URL
  of an outside check (healthchecks.io or a self-hosted Healthchecks, an Uptime Kuma push monitor, Better Stack). The
  server sends a `GET` to it every 60 seconds, and the outside service alerts when the pings stop, so a server that is
  down is noticed too.
  - A ping goes out only while every background loop of the server runs and the alert evaluator and the
    notifications' sender have each finished a round, database included, in the last 2 minutes. A server that still
    answers HTTP while its background work stopped or hangs stops pinging.
  - The page shows the last ping, and why pings are not going out.
  - The URL is stored encrypted in the `notify.heartbeat` setting, shown only as its host and last four characters,
    and goes through the egress rules (https and public addresses unless **Inside your network**). No URL: nothing is
    sent.
  - Audit: `notify.heartbeat_set`, `notify.heartbeat_cleared`. The guide's
    [When the server itself is down](docs/guide/notifications.md#when-the-server-itself-is-down) explains the
    heartbeat and outside checks of `/api/health`.
- **`FORGEYARD_NOTIFY=off` for copies of a server** (#191, #344, community edition). Started with it (also `false`,
  `no`, `0`, any case), a server sends no alert, no test message (409 `notify_off`) and no heartbeat ping. Anything
  else sends, and a value that is neither on nor off is logged at start.
  - Alerts are still worked out and listed under **Events**, but nothing is queued, so nothing goes out late. Started
    again without it, the server sends the alerts still firing then, as after a mute.
  - Messages its outbox still holds (left by the server the data came from) are dropped with "Sending is off on this
    server" instead of being sent.
  - **Notifications** shows a banner, `GET /api/info` answers `notify_sending`, Setup health has a note
    (`notify-off`), and `python -m forgeyard secrets restore` reminds you when it is done.
  - The backup and restore section (also for Docker) and the new guide section
    [Copies of a server](docs/guide/notifications.md#copies-of-a-server) say when to use it.
- **"Forgeyard was updated" banner** (#191, #340). `npm run build` writes a build id into the built `index.html` (12
  hex characters over the built files' names), and `GET /api/info` answers it as `build`, next to `version`. A
  signed-in console asks every 5 minutes while its tab is visible, and when the tab becomes visible again; when the
  server runs another build or version, a banner offers **Reload**. It never reloads by itself.
- **Extension interface: notifications** (#191, #339, #340, #343; for the enterprise edition, `forgeyard/extensions.py`
  and `web/src/ext/index.ts`). Without an extension nothing changes.
  - `notify_defaults` makes an extension's finding a kind with its own defaults and templates, with a per-language
    `label` and `description` (`{"en": …, "zh-TW": …}`). `GET /api/notify/kinds` answers them, and the Events tab and
    grouped messages name the kind with them instead of its finding id.
  - `notify_route` and `notify_hold` hooks, and `forgeyard.notify.enqueue` for escalation. A hook that raises is logged
    and ignored.
  - A sixth console slot, `findingTexts`: an extension writes its own Setup health findings in the console's
    language, from the facts each finding sends; Setup health and the alerts on the Events tab use it. An entry may
    also give `fix(lang, facts)`, the words of the finding's fix button.
  - A seventh console slot, `notifyTabs`, adds tabs to the Notifications page after Sent (`?tab=<id>`), shown while
    `GET /api/info` lists their feature.
  - `refreshInfo()` (`web/src/lib/info.ts`) asks `GET /api/info` again and gives every page on screen the answer, so
    an extension's page that changed what the server lists (a licence installed) shows its new menu links and pages
    without a reload.

  The community edition fills none of the slots.
- **One webhook signature** (#337, `forgeyard/security/signing.py`): `X-Forgeyard-Signature: sha256=` and the hex
  HMAC-SHA256 of `<timestamp>.<body>`, the format the enterprise log export uses, now in the community edition, with a
  test vector and a receiver that checks it in the guide.
- **`scripts/accept_all.py` group `notify`** (#191, #341; `scripts/accept_notify.py`). It starts stand-ins on the
  script's computer (`--notify-host`, default 127.0.0.1): one HTTP receiver that answers like Discord, Slack,
  Telegram, LINE, Teams, ntfy, PagerDuty and a signed webhook, and an SMTP sink on asyncio streams (no new
  dependency). It makes ten channels "inside your network" (one of each kind and a webhook with a quiet window around
  now; five in English, five in Traditional Chinese) and checks:
  - no answer or audit event shows a secret;
  - a test message reaches each one in its service's shape and its language, and the webhook signature verifies with
    the guide's recipe;
  - with `--cpu-machine`, a CPU deployment that crash-loops fires `deployment.failing`, which resolves once it is
    deleted;
  - with `--cloud-provider`, a key past 80 % of its budget fires `budget.80` and `budget.100` (one more short request
    to the provider);
  - with `--stoppable-agent` / `--agent-stop` / `--agent-start` (as for `scale`), `machine.offline` muted while pending
    sends nothing, unmuted is sent, and resolves when the agent is back;
  - errors go through quiet hours and warnings wait as a digest;
  - the sent log has a row for every message that arrived;
  - the heartbeat ping arrives every 60 seconds (when the server has none set);
  - the server's own channels are untouched.

  A kind the server has turned off is not turned on: its part is skipped. Everything it made is removed at the end;
  leftover channels of a killed run are listed at the start. The server's own channels get the group's alerts too (the
  how-to says so).

### Changed

- **Repeats and mutes in days** (#343). The Events tab says "Sent again every day" or "every 7 days" when the interval
  is whole days, and hours otherwise; the mute buttons read 1 h, 8 h and 1 day, in English and Traditional Chinese.
- **`repeat_hours` on an extension's warning or note kind is dropped** (#343) when the extension registers, with one
  log line. It never took effect: only errors are sent again.
- **ROADMAP**: 1.6.6 directory sync (SCIM, identity-provider groups mapped to teams, sign-in through SSO only, several
  identity providers), in the enterprise edition (#338).

### Fixed

- **FY-SID-005 no longer fails now and then** (#344). It compares every table before and after migration 0024 goes
  down, and the app's 5-second usage writer could add GPU and RAM time to `gpu_usage_daily` between the two snapshots.
  The test now holds the writer while it compares.

## [1.6.3] — 2026-11-30

A request log (#40), in the community edition: one row of metadata for each gateway request, so you can tell which
key sent what to which model, where it was served and how it ended. It records who sent the request, the model, the
deployment, machine and replica or the cloud model that answered, the tier and why it spilled, the status and
Forgeyard's own error code, tokens and timings. It never records the prompt, the output, headers or an error's text.
Every `/v1` answer now carries an `X-Request-Id` that finds its row. The new **Requests** page filters the rows,
finds one request by its id and downloads them as CSV or JSON lines. Requests refused before a key was checked get a
row too (admins only, at most 60 a minute). The log is on by default and keeps 7 days. 1.6.3 also extends the internal
extension interface with what an export needs: background jobs, a retention floor and read helpers. Sending the logs
to other systems (webhook, file, syslog, OpenTelemetry) and tamper evidence (signed checkpoints) are not in the
community edition: they are planned for the enterprise edition.

### Upgrade notes

- **One migration runs on start, `0025_request_log`.** It adds the table `request_log` (no foreign keys;
  AUTOINCREMENT on SQLite, so an id is never given out twice) with indexes on `(at)`, `(key_id, at)` and
  `(team_id, at)`. No existing table or row changes. On a copy of a dev server's SQLite database (1,445 usage rows,
  8,111 audit rows) it took a median of 11.5 ms up and 10.0 ms down over 10 runs each; on PostgreSQL 17, 13.8 ms and
  11.0 ms. Its settings are `server_settings` rows (`request_log.enabled`, `request_log.retention_days`,
  `request_log.ip`), written only when an admin changes them. The setting `server.install_id` (a random id in export
  events) is written the first time an extension reads a log, so never without one. Back up before upgrading as always
  ([how](docs/guide/how-to.md#back-up-and-restore)). **To go back to 1.6.2**, restore that backup. The migration also
  goes down: that drops the table and every request row in it.
- **The request log is on by default and keeps 7 days.** It never keeps the client's address unless an admin turns
  that on. To turn the log off, an admin opens **Requests** → **Request log settings** and turns off **Keep a
  request log**, or sends `PUT /api/requests/settings` with `{"enabled": false}`. The answers keep their
  `X-Request-Id`, and rows already written stay until the retention deletes them. Each change is in the audit log.
- **Disk and memory.** At 10 requests a second, 7 days take about 2 GB. A SQLite file does not shrink: it stays at
  the size of one retention period. Setup health notes `request-log-large` when the log passes about 5 GiB on
  SQLite (use PostgreSQL or keep fewer days). Rows wait in memory until the next write, every 5 seconds; at its limit
  of 200,000 rows the queue holds about 74 MiB (measured with tracemalloc).
- **Requests are not slowed down by the log.** On a shared host, 6 alternating runs of 300 chat requests each gave a
  median of 34.67 ms per request on 1.6.2 code and 35.11 ms with the log; the 0.44 ms between them is inside the
  run-to-run spread of either side. When the database cannot take the rows, the oldest are dropped and counted, never
  a request.
- **No new dependency**: `pyproject.toml` and `uv.lock` change only in the version.
- **An extension built for 1.6.2 must be rebuilt for 1.6.3.** The extension interface is internal and versioned to
  the exact release; 1.6.3 adds the hooks `background` and `retention_floor` and the read helpers (see *Added*), and
  the server refuses to start with an extension built for another version, with a message that names it. An install
  without an extension (every community install) is not affected.
- **The agents need no update.** Nothing the agent runs changed since 1.6.2:
  `git diff v1.6.2 v1.6.3 -- forgeyard/agent Dockerfile.agent images/` is empty. Of the 52 modules the agent's code
  can import, none changed. A 1.6.2 agent works unchanged. The machine page still offers **Update the agent**,
  because the agent's version differs from the server's. The vision image pin stays at `forgeyard-vision` 1.5.4rc1:
  the vision image's source did not change.
- **The top bar's links go behind the menu button below 1,171 px** (was 1,120 px): an admin now has twelve links.

### API changes

Old clients see one change: every `/v1` answer (and the Playground's) has a new header, `X-Request-Id`, which HTTP
clients ignore. Every other answer stays the same; the rest are new endpoints and fields.

- **`X-Request-Id` on every `/v1` answer**, errors included (the host check's 421, a 401, a 429, an unexpected 500):
  a 26-character ULID, sortable by time. A client's own `X-Request-Id` is not read.
- `GET /api/requests` (signed in): the request log, newest first, paged with `limit` and `before` / `next_before`;
  `everyone=true` (admins) and `team=<name>` (admins and the team's managers) as on Usage; filters `since`, `until`,
  `key`, `user`, `model`, `deployment`, `machine`, `status`, `error_code` and `errors=true` (status 400 and above).
  `key=none` lists the requests refused before a key was checked (admins). Rows hold `ip` for admins only, and
  `target_name` (a cloud model's `<provider>/<model>`). The answer has `settings`, `not_logged` (rows dropped since
  the server started), `teams` (the teams whose rows the caller may ask for) and, for admins, `unkeyed_not_logged`
  (how many requests refused before a key was checked got no row, per minute; `null` for others).
- `GET /api/requests/<request id>`: one request's row among those the caller may see; 404 `request_not_found`
  otherwise, 422 `bad_request_id` for something that is not an id.
- `GET /api/requests/download?format=csv|jsonl` with the list's filter: at most 100,000 rows, `X-Forgeyard-Rows`
  and `X-Forgeyard-More` headers; audited as `request_log.downloaded`.
- `GET` and `PUT /api/requests/settings` (admins): `enabled`, `retention_days` (1–365), `ip`; each change audited as
  `request_log.settings_changed`.
- `/metrics` gains `forgeyard_request_log_rows_total`, `forgeyard_request_log_dropped_total` and
  `forgeyard_request_log_unkeyed_not_logged_total`.

### Added

- **A request log, metadata only** (#40, #325, community edition). One row for each gateway request (`/v1` and the
  Playground) and each finished video job: when, the answer's `X-Request-Id`, the key, team and person, the endpoint
  and model, the deployment, machine and replica or the provider model that answered, the tier and why it spilled,
  the status and Forgeyard's own error code, tokens, latency, first byte, time spent waiting, body sizes and cost.
  - Never stored: the prompt, messages, files, the output, any header, query strings, the OpenAI `user` field,
    tools, `metadata` or an error's text.
  - On by default, kept 7 days. The client's address only when an admin turns it on (audited as
    `request_log.settings_changed`).
  - Who sees which rows is the Usage page's rule.
  - Rows wait in memory (at most 200,000) and are written every 5 seconds after the usage, in their own
    transactions. When the database cannot take them, the oldest are dropped and counted, never a request.
  - An hourly job deletes rows past the retention, 10,000 at a time.

  See [The request log](docs/guide/reference.md#the-request-log).
- **The Requests page** (#40, #329, community edition), next to Usage in the menu, for everyone: each person sees the
  rows Usage would show them.
  - Rows newest first, with older pages.
  - A filter in the address: period, key, person, model, deployment, machine, status or every error, error code.
  - A row's every field, with its X-Request-Id to copy and links to its key, team, deployment and machine.
  - **Find a request id**.
  - A line when rows were not logged, and the retention in use.
  - **Recent requests** on an API key, a deployment's page, a machine's page and a team's keys opens the page with
    that filter.
  - **Download CSV** and **Download JSON lines** save the current filter: at most 100,000 rows, the newest. Both go
    through the request log's one serialiser `export_row` (the ids, not names; the client address for admins only).
    Each download is audited as `request_log.downloaded`, with the format, the filter and the row count, never the
    rows.
  - Admins change the log's settings on the same page.

  English and Traditional Chinese; guide: [Find a request](docs/guide/how-to.md#find-a-request).
- **Requests refused before a key was checked have a row too** (#40, #331, decided 2026-11-30): no key, an unknown,
  revoked or expired key, a key whose account is disabled, the host check's 421, an endpoint the gateway does not
  have.
  - The row has key 0, person 0, no team and no model, with the status, Forgeyard's error code and the endpoint
    (empty for one the gateway does not have: the path is not kept).
  - Only admins see these rows: in everyone's rows, by their id, in downloads, and with the new filter **No key**
    (`key=none`).
  - At most 60 such rows a minute for the whole server. The requests over that are counted per minute, shown on the
    Requests page ("N requests refused before a key was checked were not logged") and in
    `forgeyard_request_log_unkeyed_not_logged_total`, so a flood of bad keys cannot push other rows out of the memory
    queue. In 3 runs of 10,000 requests with a key that does not exist and 100 with a real key, all 100 real rows
    were kept each time.
  - A request whose key was accepted and that ended in an error before the gateway read its model (a body too large,
    not JSON or without a model, `GET /v1/models/<unknown>`) also gets a row, with its key.
  - Both come from one place, the middleware that sets `X-Request-Id`: an error answer that no row was noted for.
- **Setup health:** `request-log-dropped` (a warning when the request log dropped rows since the server started) and
  `request-log-large` (a note when the log passes about 5 GiB on SQLite).
- **Extension interface: reading the logs** (#40, #328, for the enterprise edition's export;
  `forgeyard/extensions.py`). Without an extension nothing changes: no job runs and the prune deletes by age only.
  - `background(fn, seconds)`: a job the server runs every `seconds` in a worker thread with its own session. A run
    that raises is logged, and the job runs again.
  - `retention_floor(fn)`: keeps the request log's rows from an id up when the hourly prune runs, at most 30 days
    past the retention. The prune logs how many rows it deleted that a floor still asked for.
  - Read helpers `requestlog.rows_after` and `audit.rows_after` give the rows after a cursor as export events
    `{"schema": 1, "stream", "id": "<install id>:<stream>:<row id>", "row"}` (`forgeyard/exports.py`). The row is
    nested under `row`, because a request-log row has its own `stream` field. The audit helper also answers audit rows
    that PostgreSQL committed after a higher id.
  - One serialiser per log, `export_row`, gives a row's fields.
- **`scripts/accept_all.py`: the `requests` group** (#40, #330). On a real server:
  - the `X-Request-Id` of a chat, a streamed chat, an unknown model (404), a key over its limit (429), a key that does
    not exist (401), the Playground, a person's key, a team key and the `cloud` group's spill each leads to a row with
    what the client saw;
  - a random string sent in the prompts, the `user` field and a header is in no row, in neither download, and in none
    of the files given with the new `--canary-files` (the SQLite database, its `-wal` file, the server's log);
  - who sees which rows; the two downloads agree field for field and are audited;
  - the log is turned off for about 10 seconds and on again.

  Everything it changes is put back. The `console` group also opens `/requests` as an admin and as a plain user.

### Changed

- **The menu fits twelve links** (#329): on screens of 1,171 px and wider the links sit a little closer; below that
  they are behind the menu button (was 1,120 px).
- **The guide's download fields** say that `user_id` 0 means no person (a team key's request), and that the token
  fields are counted the way Usage counts them (Gemini's thinking included) (#330).

### Fixed

- **Tests with a wall-clock bound no longer fail on a loaded host** (#327). Four failed once each in two days, each
  on a bound a little above the fast case (FY-MOVE-006, FY-WEB-1040, FY-FW-004, FY-RFM-015). Every upper bound on
  elapsed time in `tests/` was reviewed (85); the 19 below 5 s all changed, and each bound now sits between its two
  cases with seconds of room on both sides.
  - **FY-TIME-001** (`tests/timing_scan.py`) fails on an upper bound on real elapsed time, or a wait deadline, below
    5 s that has no `# timing:` comment saying what it tells apart. **FY-TIME-002** checks what the scan counts.
  - Web tests: `findBy…` and `waitFor` give up after 5 s instead of 1 s, and the jittered fake answers land inside
    their test. FY-WEB-1031 and FY-WEB-987 wait for the answers they read.
  - FY-HUB-007 holds the rate limiter's clock inside one minute.

  `docs/development.md` ("Writing tests that do not flake") carries the rule.

## [1.6.2] — 2026-11-29

A tidier console, and the internal extension interface asks its placement check for the right team (#190). The
catalog lists only the downloads that need you (one under way, or one that failed in the last day), and a model's
page lists the latest download to each machine, finished ones too. Engine cards wrap their text instead of cutting
it, and the top bar's links go behind the menu button below 1120 px, so the bar no longer pushes admin pages
sideways in windows 761 to 1,100 px wide. An extension's placement check now gets the deployment's team and what a placement
adds, an edit that only moves a running deployment to another team honours an extension's refusal, and migration
`0024_stable_ids` waits for a writer instead of failing with "database is locked". Without an extension, deploying,
editing and the gateway answer as in 1.6.1.

### Upgrade notes

- **No migration.** The database is not changed; going back to 1.6.1 needs no restore.
- **The agents need no update.** Nothing the agent runs changed since 1.6.1:
  `git diff v1.6.1 v1.6.2 -- forgeyard/agent Dockerfile.agent images/` is empty. Of the 52 modules the agent's code
  can import, none changed. A 1.6.1 agent works unchanged. The machine page still offers **Update the agent**,
  because the agent's version differs from the server's. The vision image pin stays at `forgeyard-vision` 1.5.4rc1:
  the vision image's source did not change.
- **No new dependency**: `pyproject.toml` and `uv.lock` change only in the version.
- **An extension built for 1.6.1 must be rebuilt for 1.6.2.** The extension interface is internal and versioned to
  the exact release: its placement check is now called as `fn(db, ctx, ask)` (see *Changed*), and the server refuses
  to start with an extension built for another version, with a message that names it. An install without an
  extension (every community install) is not affected.
- **The top bar in windows 761 to 1,119 px wide** shows its links behind the menu button, as on a phone. Wider
  windows keep the links in the bar.

### API changes

Without an extension, no answer changes. With one:

- `POST /api/deployments/estimate` and the deploy's preview ask the extension for the team the request names (`team`),
  and an edit's preview that moves the deployment asks for the new team. The plan's `refused: {code, message}` now
  follows that team; before, an estimate and a deploy's preview had no team, and an edit's preview had the old one.
- `PATCH /api/deployments/{id}` that only moves a running deployment to another team answers **409** with the
  extension's code (and `machines` and `estimate`, as other refused edits) when the plan for the new team is refused.
  Before, the move was applied.
- A gateway request an extension refuses may carry more fields in its `error` object (a quota's `resets_at`, for
  example), next to `message`, `type`, `param` and `code`, which they cannot replace. Chat and the other endpoints,
  and video jobs.

### Changed

- **What an extension's placement check is asked** (#190, #313). The check is now `fn(db, ctx, ask)`, with `ask` a `forgeyard.extensions.Ask`:
  - `ctx.team_id` is the deployment's team: the one a deploy or an estimate names, and the new one in an edit's
    preview when the edit moves it. The machine filter gets it too.
  - `ask` says what the placement adds: `adding` (every replica for a deploy or an estimate, the replicas beyond the
    ones an edit releases, 1 for a replica started, 0 for one placed again), `release` (the replica ids an edit's
    preview releases) and `replacing` (an edit's rolling restart, an offline move, a failed download, no free port, a
    removed machine).
  - Before, an estimate and a deploy's preview had no team, an edit's preview had the old team, and a replica placed
    again looked like a new one, so a quota at its limit would have stopped a running model on its next rolling
    restart.

  Without an extension nothing changes. See [docs/development.md](docs/development.md#extensions).
- **An extension's gateway check may add fields to its error** (#190, #313): it may answer
  `(status, code, text, extra)`, and the dict's fields go into the error body next to `message`, `type`, `param` and
  `code`, which they cannot replace. A 3-tuple works as before.
- **The catalog lists only downloads that need you** (#315): a download under way (its progress and **Cancel**) or
  one that failed in the last day. A failure followed by a newer download to the same machine leaves with it. Finished
  and cancelled downloads moved to the model's page, which now lists the latest download to each machine, finished
  ones too (before, it showed only one under way).
- **A finished download no longer carries a green *done* chip** (#315), on every download list: *Downloaded 2 d ago*
  already says it. Queued, downloading, failed and cancelled keep theirs.
- **The top bar's links go behind the menu button below 1120 px** (#315; was 760 px). An admin's eleven links, Setup
  health and the user menu need about 1,100 px in English.
- **The acceptance run's `console` group checks every page at 1440, 1100, 900 and 390 px** (#315; was 1440 and 390),
  and that nothing on an engine card shows outside the card, with **Details** closed and open. `/models/engines` is
  one of its pages.

### Fixed

- **An edit that only moves a running deployment to another team honours an extension's refusal** (#190, #320). It
  restarts nothing, so the refused plan was not checked and the move was applied: a team quota could be passed by
  moving a deployment in. Without an extension nothing changes.
- **The top bar no longer pushes admin pages sideways between 761 and 1,100 px** (#315): at 900 px they were 200 px
  too wide in English and 26 px in Traditional Chinese.
- **Engine cards no longer cut or squeeze their text** (#315):
  - the name and the version chip wrap to a second line instead of cutting the version
    (*stable-diffusion.cpp master-10…*), and a chip wider than the card wraps inside itself;
  - the image line is cut once at most, at its start, so the tag stays readable (it had two ellipses:
    *ghcr.io/leejet/stable-dif… :master-cu…*);
  - **Details** and the update and trial badges no longer touch or overlap (at 390 px the badge covered *Details* by
    31 px); badges that do not fit go to the next line, on the right;
  - an open **Details** takes the card's whole width (beside two badges it was 46 px wide, and its **Copy** button
    stood up to 51 px outside the card);
  - the engine cards on a model's page (*Engines that run it*) wrap a long version too.
- **Migration `0024_stable_ids` waits for a writer instead of failing** (#319, SQLite). It began its rebuild with a
  deferred transaction, so a write being committed at the same moment (the usage recorder writes every 5 s; an
  extension's migration can run while the server serves) made it stop at once with "database is locked". It now
  takes the write lock first (`BEGIN IMMEDIATE`) and waits for the writer. Seen once in the test suite.

## [1.6.1] — 2026-11-27

Teams and GPU hours (#190), both in the community edition. A team shares API keys, deployments and a monthly cloud
budget: a team key belongs to the team and keeps working when the person who made it leaves, and the team's managers
run its deployments without being operators. GPU hours record how much GPU time each deployment held, per day, team,
machine and GPU model, and show it on **Usage**, on a deployment's page and in `/metrics`; nothing is enforced. 1.6.1
also adds an internal extension interface for a separately distributed package (#308). Team quotas (GPU hours,
tokens), machine pools per team, priced cost reports, organisations above teams and SCIM are planned for the
enterprise edition. Without a team, keys, deployments and usage work as in 1.6.0.

### Upgrade notes

- **Three migrations run on start**, `0022_teams`, `0023_gpu_usage` and `0024_stable_ids`:
  - `0022_teams` adds the tables `teams` and `team_members`, the columns `api_keys.team_id`, `api_keys.created_by`,
    `deployments.team_id` and `usage_daily.team_id` (0 on every existing row, with an index on team and day), and
    makes `api_keys.user_id` nullable. On SQLite the `api_keys` table is rebuilt; nothing references it.
  - `0023_gpu_usage` adds the table `gpu_usage_daily` (day, deployment, team, machine, vendor, GPU model, `gpu_ms`,
    `ram_mib_ms`, `busy_ms`; unique on day, deployment, team, machine and GPU model; no foreign keys).
  - `0024_stable_ids` (SQLite only; nothing happens on PostgreSQL) rebuilds eleven tables with `AUTOINCREMENT` so
    a deleted row's id is never given out again; each starts above the highest id it or the history ever used. No
    column, row, foreign key, cascade rule or index changes; it takes about 0.1 s on a database of 10,000 rows.

  No existing row changes meaning. Back up before upgrading as always
  ([how](docs/guide/how-to.md#back-up-and-restore)). **To go back to 1.6.0**, restore that backup. The migrations
  also go down: that deletes the teams, the team keys and the GPU hours recorded so far.
- **Nothing changes for an install that makes no team.** The upgrade creates no team, every existing key stays a
  personal key and keeps working, every deployment stays without a team, and existing usage counts to no team. Only
  admins make teams.
- **GPU hours count from the first start of 1.6.1.** There are no GPU hours for the time before it, and time while
  the server is down is not counted. The **GPU hours** tab says from when this server counts.
- **The extension interface is internal.** It is versioned to the exact Forgeyard release and is not a stable plugin
  API: an extension built for another version stops the server at start with a message that names it. An install
  without an extension (every community install) is not affected.
- **No new dependency**: `pyproject.toml` and `uv.lock` change only in the version.
- **The agents need no update.** Nothing the agent runs changed since 1.6.0:
  `git diff v1.6.0 v1.6.1 -- forgeyard/agent Dockerfile.agent images/` is empty. Of the modules the agent's code can
  import, none changed; `forgeyard/cli.py` gains only a check in the server's start (`serve`), whose import runs
  inside it. A 1.6.0 agent works unchanged. The machine page still offers **Update the agent**, because the agent's
  version differs from the server's. The vision image pin stays at `forgeyard-vision` 1.5.4rc1: the vision image's
  source did not change.

### API changes

Old clients see no change: every change below is a new endpoint, a new field or a new value, and without a team or
an extension the answers they already read stay the same.

- `GET /api/info` (signed in): `version`, `edition` (`community` without an extension), `features` and
  `audit_actions` (both empty without an extension).
- `GET /api/advisor` gains `extensions`: the loaded extensions' names and versions (empty without one).
- Teams: `GET` / `POST /api/teams`, `GET` / `PATCH` / `DELETE /api/teams/{name}`, `PUT` / `DELETE
  /api/teams/{name}/members/{username}`.
- `POST /api/keys`, `POST /api/deployments` and `PATCH /api/deployments/{id}` take `team`. Keys answer `team` and
  `created_by` (a team key's `user.id` is `null`); deployments answer `team` and `can_manage`.
- `POST /api/deployments/{id}/stop`, `/start` and `PATCH /api/deployments/{id}` are open to the deployment's team
  managers, who get `403 operators_only` for the engine, `extra_args` and the team.
- `GET /api/usage` and `/api/usage/series` take `team=` and `group=team` / `split=team`; `GET /api/budgets` lists
  `teams`; `X-Forgeyard-Budget-Exhausted` may say `team`.
- GPU hours: `GET /api/usage/gpu` (`days`, `group` = `deployment` | `team` | `machine` | `gpu_model`, `team`);
  `GET /api/deployments/{id}` gains `usage.gpu` (this month); `/metrics` gains `forgeyard_gpu_seconds_total` (labels
  `deployment`, `gpu_model`). See [Teams through the API](docs/guide/reference.md#teams-through-the-api).
- A preview that an extension refuses (`POST /api/deployments/estimate`, and the plans in deploy, edit and engine
  trial answers) has `fits: false` and `refused: {code, message}`; deploy, edit and trials then answer 409 with the
  extension's code instead of `does_not_fit`. Without an extension nothing changes.
- New error codes: `bad_team_name`, `team_name_taken`, `team_not_found`, `not_team_manager`, `admins_only`,
  `no_such_user`, `not_a_member`, `team_has_keys`, `team_has_deployments`, `operators_only`.

### Added

- **Teams** (#190, #309). Admins make teams on the new **Teams** page and choose their members and managers; a team's
  managers add and remove members. Guide: [Share models with a team](docs/guide/how-to.md#share-models-with-a-team).
  - A **team key**, made by the team's managers or an admin, belongs to the team: its requests count to the team and
    to its monthly cloud budget, and it keeps working when the person who made it is disabled or deleted. It stops
    when it is revoked.
  - A deployment may belong to a team. The team's managers then stop, start and change it, apart from its engine, its
    extra arguments and its team. Admins and operators keep their rights on every deployment.
  - **Usage** gains a *Team* split and a team view for its managers; the budget ledger a `team` scope, with alerts at
    80 % and 100 %; the audit log `team.*` actions.
  - A team with working keys or with deployments cannot be deleted.
- **GPU hours** (#190, #310): how much GPU time each deployment held, per UTC day, team, machine and GPU model. Shown,
  not enforced. Guide: [GPU hours](docs/guide/concepts.md#gpu-hours),
  [See who holds the GPUs](docs/guide/how-to.md#see-who-holds-the-gpus).
  - The server counts every 5 seconds, with no agent change, from the moment a replica's engine starts until its cards
    are free again: not while it downloads its model, engine or image, and not once it is stopped or asleep.
  - A card held alone counts whole, a shared card the reservation's share of its memory, and a CPU replica its
    reserved RAM × time. The busy share beside it is the part with a request in flight.
  - Shown on **Usage** → **GPU hours** (by deployment, team, machine or GPU model; admins and operators see every
    deployment's, a team's managers their team's), on a deployment's page (this month) and in `/metrics`.
  - An extension that enforces GPU-hour quotas reads `forgeyard.workloads.gpu_hours.month_total(db, team_id=…)`.
- **An extension interface** (#190, #308), internal and versioned to the exact release, for a separately distributed
  package (the enterprise edition's). See [docs/development.md](docs/development.md#extensions).
  - `forgeyard/extensions.py` loads the entry points of the group `forgeyard.extensions` at start and refuses to start
    when one was built for another Forgeyard version.
  - Its hooks add API routes, an Alembic branch, a machine filter and a check before placement (deploy, edit, engine
    trials, start, wake, scale-up), a check of each gateway request before the rate limits (chat and the other
    endpoints, and video jobs), a usage observer, Setup health findings, features, audit prefixes and the
    engine-switch policy.
  - The console gets empty slots for an extension's pages, menu links, Usage tabs and Setup health cards
    (`web/src/ext/index.ts`), each shown only while the server lists its feature.
  - A sample extension in the tests uses every hook.

### Changed

- **Startup migrates every Alembic head** (`upgrade heads`), so an extension's own migrations run with Forgeyard's.
- **The engine-switch policy comes from the extension interface**, which replaces `trials.switch_policy`; without an
  extension it is the same as before.

### Fixed

- A team's manager no longer sees "engine arguments" in the **Advanced** summary of a deployment's **Change** page,
  whose field is hidden for them.
- The totals on **Usage** → **GPU hours** share the row between their two or three cards (one per row on a phone), so
  each card's note stays on one line. In Traditional Chinese the notes broke mid-word in a narrow card
  (「保留的記／憶體」, 「處理請／求」).
- **SQLite never hands a deleted row's id to a new one** (#314). The id of a deleted deployment, API key, person,
  team or machine (and of a deleted catalog model, download, provider, provider model, gateway route or workload)
  was given to the next one made. Rows that keep an id without a foreign key then mixed the two up: GPU hours summed
  a deleted deployment's time and a new one's into one row, a new key took over a deleted key's usage, and a
  deployment pinned to a removed machine could follow its id to the next machine that joined. PostgreSQL was not
  affected. **History recorded before 1.6.1 may already hold rows of two things under one id; they cannot be split.**

## [1.6.0] — 2026-11-26

Two-factor sign-in and single sign-on (#39), both in the community edition. Anyone can add an authenticator app to
their account, so that signing in asks for its 6-digit code too, and admins can require two-factor sign-in of admins
or of everyone, with a grace period. People can also sign in through one OpenID Connect identity provider (Keycloak,
Authentik, Microsoft Entra ID, Google or any provider with a discovery document), next to their password. Single
sign-on was accepted against a real Keycloak: 36 checks passed, 0 failed. It was not tried against Entra ID or
Google. Failed tries at the entry points that need no account are now counted per client address, so they no longer
make everybody wait (#303).

### Upgrade notes

- **Two migrations run on start**, `0020_two_factor` and `0021_single_sign_on`. They add tables (`mfa_factors`,
  `recovery_codes`, `login_challenges`, `identity_providers`, `user_identities`) and session columns
  (`sessions.mfa_at`, `sessions.auth_method`, `sessions.fresh_until`). Each new row is deleted with its account;
  `user_identities` (unique issuer and subject) also with its provider. No existing row changes: accounts, their
  sessions and their API keys work as before, and every existing session counts as a password sign-in. Back up before
  upgrading as always ([how](docs/guide/how-to.md#back-up-and-restore)). **To go back to 1.5.6**, restore that
  backup. The migrations also go down: that drops the new tables and columns, so everyone signs in with the password
  alone again, and accounts made through the provider stay and need a set-password link.
- **A server run from source needs `uv sync --extra server`**: the `server` extra gains Authlib and joserfc. The
  server image has them. Without them the console says single sign-on is unavailable, and everything else works.
- **Nothing changes for anyone until an admin turns something on.** Required two-factor sign-in is off by default,
  and no identity provider is set up. Only a person who adds an authenticator to their own account signs in in two
  steps from then on.
- **API keys are not affected** by two-factor sign-in, required or not, or by single sign-on. A key works until it is
  revoked or its owner's account is disabled; when someone leaves your identity provider, disable their Forgeyard
  account to stop their keys.
- **Five entry points that need no account count failures per client address** (#303): the single sign-on finish,
  agent join tokens, the setup token, set-password links and sign-up. After 5 failures from one address, that address
  answers `429` with `Retry-After` (2 s, doubling up to 5 minutes); other addresses are not affected. See *Fixed*.
- **The agents need no update.** Nothing the agent runs changed since 1.5.6:
  `git diff v1.5.6 v1.6.0 -- forgeyard/agent Dockerfile.agent images/` is empty. Of the modules the agent's code can
  import, only `forgeyard/cli.py` changed: it gains the server-only `users reset-mfa` command, whose imports run
  inside it. A 1.5.6 agent works unchanged. The machine page still offers **Update the agent**, because the agent's
  version differs from the server's. The vision image pin stays at `forgeyard-vision` 1.5.4rc1: the vision image's
  source did not change.

### API changes

Old clients that sign in with a password, for an account without an authenticator, see no change. The changed
answers:

- `POST /api/auth/login` for an account with an authenticator answers `{"mfa_required": true, "challenge": …,
  "expires_in": 300}` and starts no session; `POST /api/auth/mfa` with the challenge and a code (or a recovery code)
  signs in.
- While required two-factor sign-in is past someone's grace period, the console's API, the Playground included,
  answers them `403 mfa_enrolment_required` on every route except the setup (`GET /api/auth/mfa/factors`,
  `POST /api/auth/mfa/totp/start`, `POST /api/auth/mfa/totp`), `GET /api/auth/me`, `GET /api/auth/state` and
  `POST /api/auth/logout`.
- `POST /api/secret-key/backup` takes no password from an account without one: a fresh sign-in at the provider or an
  authenticator code confirms it instead. An admin with an authenticator gives a current code too.
- The five entry points above answer `429` per client address, no longer for everybody at once.

New endpoints:

- two-factor sign-in: `GET /api/auth/mfa/factors`, `POST /api/auth/mfa/totp/start`, `POST /api/auth/mfa/totp`,
  `POST /api/auth/mfa/factors/{id}/remove`, `POST /api/auth/mfa/recovery-codes`, `POST /api/auth/mfa`,
  `POST /api/users/{id}/mfa-reset`, `GET` / `PUT /api/users/mfa-policy`;
- single sign-on: `GET` / `PUT` / `DELETE /api/identity-provider`, `POST /api/identity-provider/check`,
  `POST /api/auth/sso/start`, `POST /api/auth/sso/finish`, `GET /api/auth/sso/identities`,
  `POST /api/auth/sso/unlink`.

New fields: users carry `has_mfa` and `mfa_enrolment` (`null` or `{"by", "due"}`); my sessions carry `two_factor`;
`GET /api/auth/state` carries `sso` and `session` (`auth_method`, `fresh_until`), and `GET /api/auth/me` the same in
its `session`; `GET /api/secret-key` carries `has_mfa`, `sso_linked` and `fresh_until`; Setup health findings may
carry `facts`.

New error codes: `mfa_code_invalid` (with `attempts_left` at sign-in), `mfa_challenge_expired`, `mfa_code_required`,
`mfa_new_code_invalid`, `mfa_enrolment_expired`, `mfa_factor_limit`, `mfa_not_enabled`, `reauth_required`,
`mfa_enrolment_required`; for single sign-on `sso_not_configured`, `sso_unavailable`, `sso_provider_unreachable`,
`sso_state_invalid`, `sso_denied`, `sso_token_failed`, `sso_token_invalid` (with a `reason`), `sso_not_fresh`,
`sso_domain_not_allowed`, `sso_email_unverified`, `sso_wrong_account`, `pending_approval`, `identity_in_use`,
`identity_already_linked`, `no_linked_identity`, `last_way_in` and `fresh_sign_in_required`.

### Added

- **Two-factor sign-in with an authenticator app** (#39, #297). In **My account**, anyone adds an authenticator app
  (TOTP, RFC 6238: SHA-1, 6 digits, 30 s) by scanning a QR code or typing its setup key, then confirms it with the
  app's first code and their password. Signing in then takes two steps (see *API changes*). A challenge lasts
  5 minutes and takes 5 wrong codes; wrong codes count against the same back-off as wrong passwords. A code is
  accepted for its 30 s step or one step either side, and each step once per authenticator. Up to 5 authenticators
  per account.
  - The first authenticator makes **10 recovery codes**, shown once and stored hashed. Each signs in once in place of
    a code, and a new set voids the old one.
  - Removing an authenticator or making new codes asks for the password or a current code again.
  - The authenticator's secret is encrypted with the server's secret key.
- **Admins: Reset two-factor** on **Users**, for someone who lost their phone and their codes: their authenticators
  and recovery codes are removed and their sessions end (reason `mfa_reset`). Nobody resets their own here, and only
  the owner changes the owner's. Users shows who has two-factor sign-in.
- **Required two-factor sign-in** (#39, #300). On **Users**, admins choose **Not required** (the default),
  **Required of admins** (the owner included) or **Required of everyone**, and a **grace period** (7 days by default,
  0 to 90).
  - The period counts from when the setting started to cover a person, or from when their account was made if that
    is later. Widening from admins to everyone keeps the admins' deadline.
  - During it, people without an authenticator sign in as before and see a banner with the days left.
  - After it, they still sign in with their password but only see **Add two-factor sign-in to continue**, and the
    console's API answers `403 mfa_enrolment_required` (see *API changes*). API keys are not affected.
  - Users shows each person's deadline. Stored as one `server_settings` row (`mfa_required`), with no migration of
    its own.
- **`python -m forgeyard users reset-mfa NAME`** on the server host: removes an account's authenticators and recovery
  codes and ends its sessions, audited as `user.mfa_reset` with the actor `cli`. It is the way back in for an owner
  (or the only admin) who lost both the phone and the codes. It works with the server running and needs no secret
  key.
- **Single sign-on through an OpenID Connect provider** (#39, #301): Keycloak, Authentik, Microsoft Entra ID, Google
  or any provider with a discovery document. One per server, set by admins on **Users**: name, issuer (with a
  **Check** of its discovery document), client id, client secret, scopes, what happens to someone new, allowed e-mail
  domains, and an optional role claim and mapping. The client secret is encrypted with the server's secret key. The
  sign-in page offers **Sign in with <name>** under the password form.
  - Authorization code flow with PKCE (S256), `state` and `nonce`. The ID token must be signed with RS256 or ES256 by
    a key from the provider's JWKS, come from the configured issuer, name this client id, be unexpired and carry this
    sign-in's nonce.
  - The provider sends the browser to the web UI's `/sso/callback`, which finishes the sign-in with a same-origin
    `POST /api/auth/sso/finish`, so the `SameSite=Strict` session cookie stays as it is. A half-done sign-in lives
    10 minutes in the server's memory, once only, and only in the browser that started it.
- **Accounts from the provider are found by issuer and subject, never by e-mail.**
  - Someone new gets a pending account, which an admin approves on **Users**, or, with **automatic accounts**, an
    active one. Automatic accounts need allowed e-mail domains; the domains limit both.
  - An existing account is linked by its owner in **My account** (password or code first, then a fresh sign-in at the
    provider) and unlinked while a password remains.
  - A disabled account cannot sign in.
  - With a role claim and mapping, each sign-in sets the role: the highest match; *user* when none matches; unchanged
    when the claim is missing. Never the owner's.
- **Sessions through the provider are exempt from required two-factor sign-in** (the provider does its own), and
  accounts without a password are not counted as missing it. Where a password is asked again (the secret-key backup,
  adding an authenticator), an account without one signs in again at the provider (`max_age=0`, plus `prompt=login`
  except at Google) and then has 5 minutes, or types an authenticator code.
- New setting `SSO_CA_FILE`: a CA to trust for an identity provider inside your network whose certificate comes from
  a company CA. Calls to the provider go out directly, never through `EGRESS_PROXY`.
- **Setup health**: a note `admins-without-mfa` names active admins without two-factor sign-in; it becomes a warning
  while two-factor sign-in is required of admins. A new note `mfa-setup-pending` counts the people still in the grace
  period and past it. Both send `facts` (the names, counts and first deadline) with the finding, so the console
  writes their detail in Traditional Chinese too.
- Audit log: `auth.mfa_enrolled`, `auth.mfa_removed`, `auth.recovery_code_used`, `auth.recovery_codes_created`,
  `user.mfa_reset`, `mfa_policy.changed`, `auth.sso_login`, `auth.sso_login_failed` (with the reason),
  `user.registered` (`via: sso`), `user.identity_linked`, `user.identity_unlinked`, `idp.created`, `idp.changed`
  (never with the secret) and `idp.deleted`. A wrong code is an `auth.login_failed` with `reason: mfa_code`.
- `scripts/accept_sso.py` (#302): the acceptance of single sign-on against a real OpenID Connect provider in a real
  browser: approval and automatic accounts, the role mapping, disabled accounts, linking, the two-factor exemption,
  the key backup's fresh sign-in, API keys and refused callbacks. Everything it changes is put back.
- New dependencies:
  - server (the `server` extra): **Authlib 1.9.10** (BSD-3) for the token request and its client authentication,
    with **joserfc 1.8.0** (BSD-3, installed with it) for the ID token's signature. The agent does not carry them;
  - web: **`uqr` 0.1.3** (MIT, no dependencies of its own) draws the QR code in the page; nothing is fetched.

### Changed

- **The secret-key backup download asks for a current code too** when the admin has an authenticator.
- **`python -m forgeyard secrets reset`** (a lost secret key) also removes the authenticators it can no longer read,
  so those people sign in with their password alone and add theirs again. It also drops an identity provider's
  client secret it can no longer read, and turns the provider off.
- **Setup health**: `registrations-pending` sends its names as `facts`, so the console writes its detail in
  Traditional Chinese too.

### Fixed

- **Failed tries at the entry points without an account no longer make everybody wait** (#303). Failed single
  sign-on finishes, agent join tokens, setup tokens, set-password links and self-registrations were counted under one
  name for the whole server, so failures from any address could delay every person's (or every agent's) next try, up
  to 5 minutes. A password sign-in whose username was that name added to it too. They are now counted per entry point
  and per client address, apart from password sign-ins: after 5 failures from one address, that address waits (2 s,
  doubling, up to 5 minutes); other addresses are not affected. The cap of 30 failures per address in 15 minutes
  still covers every entry point. A single sign-on finish whose state, browser and ID token check out clears its
  address's count. Audit lines are unchanged.
- **Traditional Chinese spacing next to names and values** (#303): a space stays only between a Latin letter or
  digit and a Chinese character, never between two Chinese characters ("ann、bob、cy 和另外 2 人申請了帳號",
  "這個模型的授權是未註明", "閒置 2 小時後結束"). Fixed once where the console fills in `{…}` values, so Setup health's
  people findings and every other sentence follow it.

## [1.5.6] — 2026-11-26

Clearer machine and model pages, and Windows machines (#282). The deploy page, a model's page and an engine's page
say whether a machine has the engine's image now and, when not, how it comes and how big it is. A machine whose GPU
the engine cannot use, such as an AMD APU for faster-whisper, is judged on its CPU. Every machine command says where
to run it. **Add a machine** gains a command for an NVIDIA machine that runs Windows with WSL2; it is not verified on
real Windows hardware yet. A CI test run that hangs now leaves its stacks in the log (#286), and the ROADMAP moves
single sign-on and two-factor sign-in (1.6.0) into the community edition.

**The agents need no update.** Nothing the agent runs changed since 1.5.5:
`git diff v1.5.5 v1.5.6 -- forgeyard/agent Dockerfile.agent images/` is empty, and the `forgeyard` package changed
only in the server's `forgeyard/api/deployments.py` and `forgeyard/models/pages.py`. A 1.5.5 or 1.5.5rc1 agent works
unchanged. The machine page still offers **Update the agent**, because the agent's version differs from the
server's. The vision image pin stays at `forgeyard-vision` 1.5.4rc1: the vision image's source did not change.

**No migration.** Back up before upgrading as always ([how](docs/guide/how-to.md#back-up-and-restore)).

**The API changes add keys only:**

- each machine's engine entry on `GET /api/models/{name}` and `GET /api/recipes/{name}` gains `via` (`direct`,
  `server` or `auto`; null for an installed command) and `size` (bytes, or null);
- each placed replica of `POST /api/deployments/estimate` gains `engine`, the same entry for the variant it was placed
  with.

### Added

- **Windows (WSL2) on Add a machine → Docker (#282).** The NVIDIA command for an agent in Docker inside a WSL2
  distribution: `--gpus all` without the `/dev/nvidia*` loop, since WSL2 has no such devices. The page lists what the
  machine needs (the NVIDIA driver for Windows; Docker Engine and the NVIDIA Container Toolkit in the distribution)
  and warns about a model directory under `/mnt/c`. A machine whose agent reports a WSL2 kernel gets **Update the
  agent** with "use the shell of its WSL2 distribution". Guide:
  [Add a Windows machine (WSL2)](docs/guide/how-to.md#add-a-windows-machine-wsl2). Not verified on real hardware yet.

### Changed

- **Engine images as current state (#282).** A finished download on a model's page and on a machine's page says only
  when and how the model came (*Downloaded 9 d ago via the server*). It no longer adds *with the … engine*, which
  read as history once the image was removed or replaced. Whether an engine's image or program is on a machine is
  shown as it is now:
  - the deploy page, once a machine is chosen, says whether that machine has the engine image and, when not, how it
    comes: pulled, through the server, or directly and through the server when that fails. It gives the size when a
    machine's image listing shows it. The placement's lines say the same for each replica;
  - a model's page and an engine's page say how a missing image or program comes, and its size.
  - API: the added keys above (`via`, `size`, `engine`). The downloads API keeps `recipe` and `engine_only`.
- **Every machine command says where it runs (#282).** **Add a machine** (each way) and **Update the agent** say to
  run the command on that machine in a Linux shell (bash), and to SSH in first when it is another computer.
- **ROADMAP: 1.6.0 single sign-on (OIDC) and two-factor sign-in move to the community edition** (#39). The enterprise
  edition keeps SAML, SCIM, group sync, SSO-only sign-in and several identity providers.
- **A CI test run that hangs leaves its stacks in the log (#286).** The pytest steps run under
  `timeout --signal=ABRT` 40 minutes into the 45-minute job (10 minutes for the vision server's tests) with
  `python -X faulthandler`. A hang outside a single test (collection, session hooks, a thread left behind at
  interpreter exit) prints every thread's stack and fails the step, which keeps its log. Before, the job was cancelled
  at its limit with no log. pytest-timeout still fails a single test after 5 minutes.

### Fixed

- **A model's page judges a machine without a usable GPU on its CPU (#282).** A machine with no GPU the engine can use
  (an AMD APU for faster-whisper) showed *does not fit: no allowed GPU that faster-whisper supports*, next to a CPU
  variant whose image was there. It is now judged on its CPU: *fits on the CPU*, with the memory a copy uses out of
  the machine's system memory (on an APU the system memory, not the GPU's part). **Deploy here (CPU)** opens the
  deploy page with **Runs on** → **CPU only**.

## [1.5.5] — 2026-11-25

Image edits and image to video (#143). A model that edits, such as FLUX.2 [klein] 4B, changes the pictures you give
it at `/v1/images/edits`, and Wan2.2-TI2V-5B can start a video from your picture (`input_reference` at
`/v1/videos`). The gateway checks every image and fetches every address itself; the engine gets checked files only.
The Playground gains **Edit images** and a **Start image**, and model pages say what a model does with images. No
filter checks the pictures: read the model card before you open such a deployment to others.

**Update the agents that run from the agent image.** The 1.5.4 agent image lacks `libgomp.so.1`, which the
llama.cpp and stable-diffusion.cpp release archives link, so on a machine whose agent runs from that image every
CPU process deployment of the built-in `llama-cpp` and `sd-cpp` recipes exits with code 127 (#284). The 1.5.5 image
installs `libgomp1`. Use the **Update the agent** command on each machine's page. An agent run on the host needs
the library on the host (`apt install libgomp1`). Apart from that, a 1.5.4 agent works with a 1.5.5 server: the
agent's protocol and the shared modules it imports did not change, and the only agent code change is a clearer
reason for that exit code. Setup health lists a 1.5.4 agent as older than the server.

**No migration.** Catalog entries from before are read from their pipeline class, so a Wan2.2-TI2V-5B added in 1.3
takes start images without being added again. Back up before upgrading as always
([how](docs/guide/how-to.md#back-up-and-restore)).

**The API changes add endpoints, fields and parameters, with these changed answers:**

- `POST /v1/images/edits` answered 404 `endpoint_not_supported` for every model. A model that edits is now served;
  one that edits none answers 400 `edits_not_supported`.
- `/v1/videos` refused every `input_reference` with 400 `input_reference_not_supported`. A model that takes a start
  image now uses it; other video models still answer `input_reference_not_supported`; an `input_reference` that is
  neither a file nor `{"image_url"}` (a bare string) answers 400 `invalid_request`.
- `/v1/images/generations` to a model that only edits (Qwen-Image-Edit, LongCat-Image-Edit) was sent to an engine
  that cannot make it; it now answers 400 `generation_not_supported`.
- Adding an inpainting pipeline answers 422 `not_an_image_model`.
- `/v1/images/variations` keeps 404 `endpoint_not_supported`, with a new message.

### Added

- **Image edits at `/v1/images/edits` (#143).** The prompt and the images to edit, as `multipart/form-data` (what
  OpenAI's SDK sends for `images.edit`) or OpenAI's JSON form with `images[].image_url` (a base64 data: URL, or an
  http(s) URL the gateway fetches under the media rules), to models that edit: FLUX.2 [klein], Qwen-Image-Edit,
  LongCat-Image-Edit and FLUX.1 Kontext, on vLLM-Omni and stable-diffusion.cpp.
  - The gateway checks every input image before anything is sent: how many (the deployment's new *Input images*, 1
    by default, at most 16), its bytes (`MEDIA_FETCH_MAX_MB`), its type by its first bytes (PNG, JPEG, WebP), and its
    size from its header without decoding it (the new *Largest input*: 2,048 pixels on vLLM-Omni, 1,024 on
    stable-diffusion.cpp).
  - It always sends an explicit size (the first input's shape at the deployment's default pixels when the request
    gives none) and rebuilds the engine's request with the checked files only: no URL, mask, LoRA path or other
    client field reaches the engine.
  - Edits share the image queue. Usage counts the images made plus the input images (`media_items`) and their bytes
    (`bytes_in`).
  - Masks are refused (400 `mask_not_supported`), and so is `file_id`.
  - What the model does is checked before anything about the images: an edit to a model that edits none is 400
    `edits_not_supported` with or without images, and its URLs are never fetched.
- What an image model does is in its catalog entry: `meta.image.edit` (how many input images it edits, 0 for none)
  and `meta.image.generate` (whether it makes images from text). They come from its diffusers pipeline class, for a
  stable-diffusion.cpp file from its names, or from the admin when adding it (`image_edit`, `image_generate`).
- Image recipes gain *Largest request* (`max_body_mb`, 64 MiB). The estimate of a model that edits counts its input
  images: vLLM-Omni's edit pipelines resize them to about a megapixel, and stable-diffusion.cpp works on them at
  their size.
- **Image to video at `/v1/videos` (#143).** A start image as OpenAI's `input_reference`: a file in
  `multipart/form-data` (what OpenAI's SDK sends for `videos.create`), or in JSON `{"image_url": …}` (a base64 data:
  URL, or an http(s) URL the gateway fetches under the media rules once the key may use the model).
  - It gets the checks of an edit's input images (bytes; PNG, JPEG or WebP by its first bytes; its size from its
    header against the deployment's new *Largest start image*, 2,048 pixels) and reaches the engine as the checked
    file only, with an explicit size.
  - Wan2.2-TI2V-5B takes one optionally. The image-to-video pipelines vLLM-Omni 0.32.0 runs (Wan2.2-I2V-A14B,
    SANA-Video I2V, HunyuanVideo-1.5 I2V) can now be added, and they need one (400 `input_reference_required`
    without it). Other video models refuse it (400 `input_reference_not_supported`).
  - Usage counts the start image (`media_items`, `bytes_in`) when the job is accepted.
  - The memory estimate does not change with a start image: it is not yet measured with one.
- What a video model does with a start image is in its catalog entry: `meta.video.image_input` (`none`, `optional`
  or `required`), from its diffusers pipeline class. The Playground's video options say it too (`image_input`,
  `max_input_side`).
- **The console for images given to a model (#143).**
  - The Playground's **Image** panel has **Edit images** beside **Make from text** for a model that edits: 1 to the
    deployment's *Input images* pictures (dropped, pasted or chosen; PNG, JPEG or WebP), an instruction, a size
    (*Like the first image* by default), how many and a format, sent to `/v1/images/edits` as multipart. The pictures
    given are shown beside the results. A model that only edits opens in Edit.
  - The **Video** panel has a **Start image** for a model that takes one, sent as `input_reference`. When the model
    requires one, **Generate** waits for it.
  - Model pages and the catalog mark *Edits images* (*only*, for a model that makes nothing from text) with how many
    input images it takes, and *Image to video* (start image optional or required). Such a model's page says that
    no filter checks the pictures and links its model card's responsible-use notes and licence.
  - The deploy form shows *Input images* and *Largest input* (or *Largest start image*) under **Advanced**, and only
    for a model that takes images. The Playground's image options say what the model does with images (`generate`,
    `edit`, `max_input_side`, `edit_formats`).
  - The gateway's new error codes read in Traditional Chinese too.
- **Recommended models:** FLUX.2 [klein] 4B (Apache-2.0; makes and edits images, up to 4 inputs) for vLLM-Omni, and
  from Comfy-Org's repository for stable-diffusion.cpp (AMD Vulkan, NVIDIA CUDA, the CPU). Wan2.2-TI2V-5B is marked
  *Image to video*. Entries say what they do with images (`can`). Their memory is Forgeyard's estimate, not yet
  measured.
- **Acceptance:** `scripts/accept_img.py --edit` (one and two inputs; multipart, and JSON with a data: URL and an
  http(s) URL; the refusals; usage) and `scripts/accept_video.py --image` (a video from a start image uploaded and as
  a data: URL, checked for size and length; required, optional and none; the refusals; usage). Both run in
  `accept_all`'s `img` and `video` groups (`--img-edit-url`).
- **CI checks the engines' libraries.** The `agent-image` job runs `scripts/check_engine_libs.py`: it downloads every
  built-in process engine's archive, unpacks it the way the agent does, runs `ldd` on every ELF file in it inside
  the built image, and fails on a library reported "not found" (#284).
- The guide, in both languages: *Edit an image*, *Make a video from a picture*, the Playground's new modes, and *An
  image edit is refused*.

### Changed

- `/v1/images/variations` stays closed (404 `endpoint_not_supported`); its message now says to send the image to
  `/v1/images/edits` with `n` and a prompt.
- `/v1/videos`: an `input_reference` sent in another shape than a file or `{"image_url"}` (a bare string) is now 400
  `invalid_request`; a start image to a text-to-video model stays 400 `input_reference_not_supported`. vLLM-Omni's
  `image_reference`, `video_reference`, `audio_reference` and `input_references` stay refused.
- **A process engine that exits with code 127 because the loader cannot find a library says so in its reason**
  (#284): *exited with code 127: the engine needs libgomp.so.1, which this machine does not have. Update the agent
  …*. The reason comes from the agent, so a 1.5.4 agent still says only *exited with code 127*.
- The built-in `vision` and `transformers` recipes keep `forgeyard-vision` 1.5.4rc1: `images/vision` did not change
  since 1.5.4.

### Fixed

- **CPU engines run from the agent image exited with code 127** (#284, found in #143's lab run). The `cpu-process`
  variants of `llama-cpp` and `sd-cpp` are release archives the agent runs as a plain process, and both link GCC's
  OpenMP runtime `libgomp.so.1`, which the agent image (Debian 13 slim) did not have. On a machine whose agent runs
  from the image, every such deployment stayed in backoff with *exited with code 127*. The agent image now installs
  `libgomp1` on amd64 and arm64 (about 0.4 MB). Nothing else those archives link is missing: `ldd` on every ELF file
  in both found no other. **Update the agents that run from the image**; agents run on the host need the library on
  the host (`apt install libgomp1`).
- **Playground: a finished video turns into the expired notice when it expires.** The panel's clock ran only while
  a job was at work, so after the video's `expires_at` the player and the download link stayed although the content
  answered 410 Gone (since 1.3; easy to hit with a short `keep_minutes`).
- A model that only edits (Qwen-Image-Edit, LongCat-Image-Edit) could be added as an image model, and every
  `/v1/images/generations` request was then sent to an engine that cannot make it. It now answers 400
  `generation_not_supported`, pointing to `/v1/images/edits`, and **Try it** sends it an edit. An inpainting
  pipeline, which needs a mask, is refused when added (422 `not_an_image_model`).
- The acceptance scripts' "over the cap" sizes stay within the 2,048-pixel bound, so the deployment's cap answers
  and not the general size check.

## [1.5.4] — 2026-11-24

Image embeddings and text classification on a CPU or a GPU (#141, #144). Forgeyard's own transformers engine runs
on the `forgeyard-vision` image: it embeds images and texts with CLIP, SigLIP, SigLIP 2 or DINOv2 at
`/v1/embeddings`, and classifies texts at `/v1/classify`, with fixed labels or with the labels each request gives
(zero-shot). A request with images never goes to a cloud provider. An admin also learns when a machine's GPUs
change, and a deployment's *Cloud fallback* is now *Routing and fallback*.

**Update the agents.** The agent changed in 1.5.4: it counts the host's GPUs and reports the ones it does not see
(#266). Use the **Update the agent** command on each machine's page. A 1.5.3 agent keeps working with a 1.5.4
server: it only does not report the GPUs it cannot see, so Setup health cannot warn about those, and Setup health
lists the agent as older than the server. GPUs added or removed are noticed from what any agent reports.

**No migration, and no breaking change.** The `/v1` changes add fields and item types; OpenAI clients work as
before. Back up before upgrading as always ([how](docs/guide/how-to.md#back-up-and-restore)).

### Added

- **The `transformers` engine (#141, #144).** Forgeyard's vision server, on the same `forgeyard-vision` image with no
  new dependency, gains two tasks:
  - `--task embed`: image and text embeddings with CLIP, SigLIP, SigLIP 2 and DINOv2. It answers OpenAI's
    `/v1/embeddings` plus typed `{"text"}` / `{"image"}` items; vectors are L2-normalised, and long texts are cut and
    counted.
  - `--task classify`: any sequence classifier with fixed labels, in vLLM's `/classify` shape, and zero-shot with NLI
    models: `labels`, `multi_label`, `hypothesis_template`, probabilities in the order of the request's labels, the
    same numbers as transformers' zero-shot pipeline. Texts x labels are capped by `max_pairs`.

  It runs no code from a model's repository. A new built-in recipe `transformers` runs it on a CPU or CUDA
  (`threads`, `max_images`, `max_pairs`). It is offered for CLIP-like and DINOv2 `embed` models and for text
  classifiers, after vLLM; a text embedding model is refused on it. On a CPU the weights are held in float32 (one
  bge-m3 NLI pass: 1.4 s in float16, 0.2 s in float32), and the estimate counts them so (`cpu_float32`). It needs a
  vision image from 1.5.4 on; on an older one, a deploy answers 422 `vision_image_too_old`.
- **Image embeddings through the gateway (#141).** `/v1/embeddings` takes typed items beside OpenAI's plain strings
  (`{"text": …}`, `{"image": …}`, Jina's shape). An image is a `data:` URI, bare base64 or an `http(s)` URL that the
  gateway fetches under the media rules (egress guard, `MEDIA_ALLOW_PRIVATE_HOSTS`, `MEDIA_FETCH_MAX_MB`); the engine
  never fetches. A request of texts only stays an OpenAI request (typed texts are sent as plain strings), so OpenAI
  clients are unchanged and it may spill as before; **a request with images never goes to a cloud provider**. New
  400 codes: `images_not_supported` (a model that embeds texts only), `text_not_supported` (an image-only model,
  DINOv2) and `too_many_images` (over the deployment's `max_images`). Usage counts `images`, `kilopixels` and
  `busy_ms` for a request with images.
- **Zero-shot text classification through the gateway (#144).** `/v1/classify` takes `labels`, `multi_label` and
  `hypothesis_template` for zero-shot (NLI) models and refuses them for fixed-label ones (400
  `labels_not_supported`). A zero-shot model without labels answers 400 `labels_required`, and texts x labels over
  `max_pairs` 400 `too_many_pairs`. The transformers server's busy time is counted.
- **The catalog knows what these models take.** It keeps what an embedding model takes (`embed`: family,
  modalities, vector size, text length), marks NLI classifiers `zero_shot` and keeps the languages a model card names
  (`languages`); the deployments API names an embedding or classification model's `languages`. A Hugging Face search
  for embeddings also asks for `image-feature-extraction` (DINOv2), and one for text classification also for
  `zero-shot-classification` (NLI models). **Try it** on a deployment sends the test image to an image embedder and
  asks a zero-shot classifier for its labels.
- **Recommended models:** `bge-m3-zeroshot-v2.0-c` (multilingual) and `roberta-base-zeroshot-v2.0-c` (English), both
  MIT, and SigLIP 2 base, CLIP ViT-B/32 LAION-2B and DINOv2 small as embedding models, in a new group, *Image
  embeddings*. One repository may now be listed once per task.
- **The console for the transformers engine.**
  - **Playground → Embeddings** takes images beside texts for a model that embeds them: choose, drop or paste them,
    or give an address that the server fetches under the media rules (the browser never loads it). The answer is a
    cosine-similarity table: texts down the side and images across for a CLIP-like model, with each row's best
    marked; every item against every other for DINOv2 or a text model. It shows the vectors' size, tokens, images
    and whether they are normalised. An image-only model has no text box and says why; the deployment's *Images per
    request* is the cap.
  - **Playground → Text classification** for a zero-shot model: the labels as chips (Enter or a comma adds one, each
    once), the hypothesis template with a one-click Chinese one and why (12 of 12 Chinese news lines right with it,
    11 with the English default), *Several labels may apply*, and texts x labels counted against the deployment's
    *Zero-shot pairs per request*. The bars keep the order of the labels asked. Chinese texts sent to a model whose
    card names English only get a warning. Fixed-label models are unchanged.
  - **A model's page** shows what an embedding model takes and its vector size (*Texts and images · 512 dimensions ·
    texts up to 77 tokens*, *Images only · 384 dimensions*), *Zero-shot: labels in each request*, and the languages
    its card names, with a warning on an English-only classifier or CLIP-like model. **Add a model** shows the same
    and says that a CLIP-like repository does two jobs, one catalog entry each. **Serving** marks an image embedder
    with a picture. **Deploy** says that the transformers server runs on any CPU, and the estimate says why a
    16-bit model takes about twice its size in RAM there (float32). The console translates the new gateway error
    codes.
  - The guide, in both languages: [Classify text without training
    (zero-shot)](docs/guide/how-to.md#classify-text-without-training-zero-shot), [Search images by text (image
    embeddings)](docs/guide/how-to.md#search-images-by-text-image-embeddings) and [The transformers
    engine](docs/guide/concepts.md#the-transformers-engine).
- **`scripts/accept_transformers.py`** and an `accept_all` group `transformers`: CLIP, DINOv2, a DistilBERT
  classifier and `bge-m3-zeroshot-v2.0-c` on a CPU machine, with CLIP and the zero-shot model also on a GPU machine,
  checked through the gateway: a text finds its picture, a picture its smaller copy, normalised vectors, an image by
  address, the limits and refusals, images staying local, 12 Traditional Chinese lines among 10 topics,
  multi-label, usage, Try it, the Playground's route and the key guard. `--transformers-recipe` runs them on a
  custom recipe.
- **An admin learns when a machine's GPUs change (#266).** No migration: everything lives in the machine's
  `runtime_info` and the audit log.
  - **GPUs the agent does not see.** At each connection the agent counts the host's GPUs on its PCI bus
    (`/sys/bus/pci/devices`, which a container sees whole: NVIDIA 3D and VGA controllers; AMD display, 3D and
    accelerator functions, an APU's graphics included; never audio functions, NVSwitches or SR-IOV virtual
    functions) and compares them with the ones NVML or amd-smi lists. It sends `runtime_info.gpu_census`
    (`host_gpus`, `visible_gpus`, the `missing` PCI addresses, per vendor, and `limited_by` when its environment or
    its container's `--gpus "device=…"` limits it to some on purpose); servers before 1.5.4 drop it. Setup health
    warns `machine-gpus-hidden` (*gpu-01: the host has 9 NVIDIA GPUs but the agent sees 8*), linking to the
    machine's update command, only when the agent sees some but not all of a vendor's GPUs and nothing limits it.
    An agent that sees none of them (a CPU-only agent on a GPU host) or was limited on purpose is not warned; the
    machine's GPU access section says so quietly, and shows the warning in the case Setup health warns about.
  - **GPUs added or removed.** The server compares each report with the GPUs it last trusted, by UUID (an AMD card by
    its PCI address), never by index. A vendor whose collector failed in that report changes nothing, and a
    machine's first report (also the first after upgrading) only sets what is known. A change is audited as
    `node.gpus_changed` (added or removed, model, memory, and the deployments placed on a removed card). It is kept
    in `runtime_info.gpu_changes` (the last 20, listed under the machine's GPU access) and, for 7 days, in Setup
    health: `machine-gpu-not-allowed` (a new GPU on a machine with a GPU access list stays not allowed, as before,
    until an admin ticks it), `machine-gpu-added` (no list: placement already uses it) and `machine-gpu-removed`
    (with the deployments placed on it, which keep their place until restarted).
  - The guide has [Add or remove a GPU on a machine](docs/guide/how-to.md#add-or-remove-a-gpu-on-a-machine), and the
    reference [GPUs added, removed or not seen](docs/guide/reference.md#gpus-added-removed-or-not-seen).

### Changed

- **The built-in `vision` and `transformers` recipes pin `forgeyard-vision` 1.5.4rc1** (CPU `sha256:da2ddf69…`,
  linux/amd64 and arm64; `-cuda` `sha256:179143ed…`), the images accepted on the lab machines before this release;
  it was 1.4.4rc1. The `1.5.4` images this release publishes are built from the same `images/vision` source.
- **Which engine serves which embedding and classification model.** vLLM's pooling runner (`vllm-pooling`) is offered
  only what it runs: not an NLI (zero-shot) model or a classifier of an architecture vLLM 0.32 does not run
  (DeBERTa, DistilBERT, BART), and not an image embedder (CLIP-like, DINOv2). Those are served by the `transformers`
  recipe alone, and a catalog entry of that kind added earlier is refused on `vllm-pooling` at deploy (422
  `incompatible`). These classifiers are no longer refused when added: 1.4.4's refusals now apply to `vllm-pooling`
  only. A multimodal embedding model that vLLM would serve with chat messages (Qwen3-VL-Embedding, GME) is refused
  when added as `embed` (422 `no_engine`); it is planned for a later 1.5 patch. **No model's default engine
  changes**: every model vLLM served keeps `vllm-pooling` first. Hugging Face's `image-feature-extraction` tag is
  read as an embedding model.
- **"Cloud fallback" is now "Routing and fallback" (分流與備援).** A later tier may hold another local deployment as
  well as a cloud model, so the deployment page's section, its buttons (**Add a tier**, **Save routing**) and the
  guide say so. The section is at `#routing` (`#cloud-fallback` still opens it), and the guide gains *Share requests
  between two local deployments*. API field names do not change.
- **The machine page's update command finds the NVIDIA devices on the host when it runs.** For an NVIDIA agent with
  every GPU (`--gpus all`) it now has the same `$(for d in …)` line as the Add-a-machine Docker command, instead of
  one `--device /dev/nvidiaN` per node the running agent had. A GPU installed after the agent started is passed too,
  and one command fits every NVIDIA machine whatever its GPU count. The shell expands the line into plain `--device`
  options before `docker run` starts, so Docker still records each node and the agent keeps its GPUs after the
  host's `systemctl daemon-reload` (#202). An agent limited to some GPUs (`--gpus "device=…"`, a count, or
  `NVIDIA_VISIBLE_DEVICES`) keeps the nodes it reported, by name. A reported node the line would not find (another
  `/dev/nvidia…` name) is kept by name too; the agent now reports such nodes. AMD and CPU commands are unchanged.
  The console says under the command, in both languages, that it passes every NVIDIA device of the host and that
  the machine's GPU access setting still decides which GPUs Forgeyard uses. `GET /api/machines/{id}/agent-update`
  has a new field, `nvidia_devices` (`host`, `listed` or null).
- The update notes under the command say models, not "models and apps".

### Fixed

- **Routing and fallback's summary follows the tiers on screen** and says *Not saved yet* until they are saved. It
  used to say "one tier" while a second, unsaved tier was shown.

## [1.5.3] — 2026-11-24

Apps are removed (#89): their API, the app templates and the gateway's `/x/` passthrough. They were deprecated in
1.4 (#88). Forgeyard runs and manages models, and that does not change: model deployments, their routes, the API
keys, `/v1` and the console work as before. **This is a breaking change in a patch release**, announced in 1.4:
before you upgrade a server, read the breaking changes below and run the check they describe.

**The agents need no update.** No agent code changed since 1.5.2 (`git diff v1.5.2..v1.5.3 -- forgeyard/agent` is
empty, and so are the shared modules the agent imports), so a 1.5.x agent works with a 1.5.3 server as it is: the
agent a machine already runs stops the removed apps there, as it always did for a deleted app. Setup health lists a
1.5.2 agent as older than the server; its **Update the agent** command can wait.

**One migration runs on start**, `0019_remove_apps`, and it deletes the apps that are left: going back to 1.5.2
means restoring the backup taken before the upgrade, so **back up before upgrading**
([how](docs/guide/how-to.md#back-up-and-restore)).

### Breaking changes

- **Apps, their API, the app templates and the gateway's `/x/` are removed (#89).** An app was a workload that is
  not a model deployment's: your own container or process, made with `POST /api/workloads` (perhaps from a
  template) and perhaps exposed at `/x/<name>/`. They were deprecated in 1.4 (#88): every answer carried a
  `Deprecation` header, and Setup health warned while any app existed. The workload engine stays, since every model
  deployment and engine trial runs on it; only apps go.
  - **Does it affect you?** Only if your server still has apps, a program calls `/x/`, the templates or
    `POST /api/workloads`, or an API key has an `/x/` setting other than `none`. Model deployments, their routes,
    the API keys themselves, `/v1` and the console are not affected.
  - **Check before you upgrade.** Either way reads only and changes nothing:
    - **With the 1.5.3 code, before its server first starts** (the server migrates at once):
      `python -m forgeyard check-apps` reads the server's database with the server's own settings, lists what the
      upgrade will remove and exits with 1 when there is anything, 0 when there is nothing (`--json` for scripts).
      In Docker: `docker run --rm -v <data volume>:/data tonyhuang1101/forgeyard:1.5.3 python -m forgeyard
      check-apps`, with the same `DATABASE_URL` as the server for PostgreSQL.
    - **On the running 1.5.2 server**, through its API as an admin: `GET /api/workloads` lists every workload, and
      an app is one whose `runtime` is not `model`; `GET /api/keys?all=true` shows each key's `workloads`, and a
      key with anything but `none` loses its `/x/` access.

    The guide's reference has both, with the `curl` and `jq` commands for a running 1.5.2
    ([Apps (removed)](docs/guide/reference.md#apps-removed)).
  - **Use instead:** a model deployment. A model that no built-in engine runs gets a custom engine (**Models →
    Engines**). For the vision templates, use vision models from **Models**: the built-in vision engine runs
    detection, segmentation, depth and image classification, called at `/v1/vision/<task>`.
  - **What the upgrade does.** Migration `0019_remove_apps` runs at the first start of 1.5.3:
    - it writes one audit entry per app, `workload.removed_in_upgrade` (actor `forgeyard`), with its name, kind,
      runtime, image or command, ports, the **names** of its environment variables (never their values), GPUs,
      machine, who made it and when, where it was exposed at `/x/`, and where its replicas ran;
    - it then deletes the apps with their replicas and events. Nothing is killed by force: a machine's agent stops
      and removes an app's container or process as soon as it is next sent its work list, as for any deleted app.
      That happens when the agent reconnects to the upgraded server; a machine that is offline then does it when
      it comes back;
    - it writes one audit entry per API key whose `/x/` setting was not `none`, `api_key.x_access_removed` (revoked
      keys included). The key keeps working for models;
    - it drops the columns `api_keys.workloads`, `api_keys.workload_list`, `api_keys.workloads_locked_by` and
      `workloads.gateway`.

    A model deployment's workload and an engine trial's are never touched. For 30 days, **Setup health** says what
    was removed (`apps-removed`, info, on Machines, with a link to the audit log; revoked keys are in the audit log
    only).
  - **Calls to what was removed answer 410 Gone**, not 404, for the rest of 1.5.x (404 from 1.6):
    - `POST /api/workloads`, `GET /api/workloads/templates`, `PUT /api/workloads/{id}/gateway`,
      `POST /api/workloads/{id}/stop|start` and `DELETE /api/workloads/{id}` (for a deployment's workload the
      answer names the deployment to use instead), and the console's `POST /api/playground/vision/<name>/<task>`:
      code `apps_removed`, in `detail`;
    - `/x` and `/x/…` with any method: in the gateway's OpenAI error shape, `error.code` `apps_removed`.

    Each carries `Deprecation: @1794787200`, `Link: </guide/en/reference#apps-removed>; rel="deprecation"` and a
    link to these release notes. In `/api/keys`, a key's `workloads` sent as `none` or `null`, or `workload_list`
    as `null` or an empty list, is accepted and means nothing; asking for any `/x/` access is 422 `apps_removed`.
  - **The way back.** The migration's downgrade adds the four columns back (every key `none`) but cannot bring the
    apps back; the audit log says what they were. To keep using apps, restore the backup taken before the upgrade
    (the database and `data/secret.key`) and run 1.5.2.

### Removed

- **Apps (#89)**, as above: the apps part of `/api/workloads` (create, expose, stop, start, delete), the templates
  (`forgeyard/workloads/templates.py`), the `/x/` passthrough (`forgeyard/gateway/passthrough.py`,
  `forgeyard/workloads/expose.py`), the console's route to exposed vision apps, the keys' `workloads`,
  `workload_list` and `workloads_locked_by`, and the deprecation headers and log lines of 1.4
  (`forgeyard/deprecation.py`). `GET /api/workloads`, `GET /api/workloads/{id}` and a replica's logs stay (the
  console reads them to show the model deployments' workloads). A workload no longer has `gateway`, and
  `GET /api/workloads/{id}` no longer returns `gateway_base` or `trust_url`. `GET /api/playground/vision/options`
  no longer lists the templates' tasks (`tasks`). The vision image does not change: its baked-in models, which only
  the templates used, stay in it for now (the `vision` engine always passes its own model).
- **`scripts/accept_x.py`**, and the `workloads` and `passthrough` groups of `scripts/accept_all.py`.

### Added

- **`forgeyard check-apps` (#89)**: what upgrading to 1.5.3 removes (apps, keys' `/x/` access), or, on a database
  already upgraded, what it removed (from the audit log). Read only, with the server's own settings; it never
  creates a database file where there is none. Exit code 1 when something will be removed.
- **Setup health `apps-removed`** (info, for 30 days after the upgrade, on Machines): what the upgrade removed, with
  a link to the audit log. It replaces the 1.4 warning `apps-deprecated`.

### Changed

- **The console no longer speaks of apps.** Machines names a workload that no deployment lists (now only for a
  moment) as a workload, not an app, and the texts that said "models and apps" say models. The audit log names the
  two new actions in both languages.

## [1.5.2] — 2026-11-23

Engine updates (#95): Forgeyard pins each built-in engine to one version and moves it only in its own releases, and
1.5.2 lets an admin see the newer versions upstream and try one without waiting for that. **Check for newer
versions** on **Models → Engines** lists the stable releases each built-in engine's own image repository has
published since (#251). **Try this version** makes a custom copy of the built-in engine with a newer version's
images, pinned by digest and, where the project signs its releases (llama.cpp), with the signatures verified on the
server (#253). **Try it out** deploys a catalog model with an engine on one machine for a few minutes, isolated
from API keys and usage, and checks that it starts, how much memory it really takes and how it answers next to the
built-in engine (#256). A deployment's **Edit** page then switches it to the copy and back, keeping its name, keys
and routes, and says beforehand about how long a model with only one running replica will not answer;
**Download to…** on an engine's page puts the engine alone on machines ahead of time (#255). The built-in engines
themselves do not change. In the Traditional Chinese console an engine is now 推論引擎, with its image beside its
name (#249), and CI audits the dependencies on every pull request (#254).

**A server run from source now installs with `uv sync --extra server`.** Signature verification uses `sigstore`
(Apache-2.0), a new dependency in the server's own extra; the server image has it, and the agent's wheel and image
do not need it.

**Three migrations run on start**, all additive: `0016_image_pins` and `0018_engine_trials` add a table each, and
`0017_engine_downloads` lets a download have no model (an engine alone). Existing rows do not change. **Back up
before upgrading** ([how](docs/guide/how-to.md#back-up-and-restore)): a 1.5.1 server does not start on a database
that 1.5.2 has migrated (it stops with *Can't locate revision identified by '0018_engine_trials'*), so going back
to 1.5.1 means restoring that backup.

**The agents need no update.** The only agent change since 1.5.1 is a log line: a 1.5.2 agent names the engine
when it downloads an engine alone. A 1.5.1 agent (and a 1.5.0 one, the same agent code) works with a 1.5.2 server
as it is, engine-only downloads included, since every agent with `prefetch` takes them. Setup health lists such an
agent as older than the server; its **Update the agent** command can wait.

### Added

- **Engine updates (#95).** Forgeyard pins each built-in engine to one version and moves it only in its own releases.
  Admins can now see the newer versions upstream and try one as a pinned copy beside the built-in, which stays as it
  is.
  - **Check for newer versions (#251).** An admin's **Check for newer versions** on **Models → Engines** asks, now and
    only then, each built-in variant's own image repository (Docker Hub, GHCR) and GitHub, through the server's
    model-source rules. A newer version is a stable release published as an image in the built-in tag's own form
    (`v0.34.0-cu129` for `v0.32.0-cu129`): release candidates, nightlies and model-specific tags never count, a GitHub
    release without images is only mentioned, and every newer version is listed. stable-diffusion.cpp, published only
    under moving tags, shows a newer build when its tag points at a later image. The engine cards get a badge (*0.34.0
    available*, *Newer build*, *Up to date*, *Could not check*), and a built-in engine's page a **Newer versions**
    section: per version, the variants with an image (tag and digest now) and why the others have none, a process
    variant only when the release has the same archive with a SHA-256, the release notes link, and the flags and
    settings this engine passes that the notes mention. A registry or GitHub that cannot be reached is "could not
    check" for its engines only. The last result is kept in one `server_settings` row (no migration), shown with when
    and by whom, read by everyone signed in, and each check is audited (`recipe.updates_checked`). API: `POST
    /api/engine-updates/check`, `GET /api/engine-updates`. Nothing on a timer, and the built-in engines do not change.
    On 2026-11-23 it found vLLM 0.33.0 and 0.34.0 (without the CUDA 12.9 variant) and a newer stable-diffusion.cpp
    build (without its process variant).
  - **Try this version (#253).** On a built-in engine's page each newer version has **Try this version** (admins): a
    custom engine, `<engine>-x-y-z` (`vllm-0-34-0`), copied from the built-in with that version's images. It takes a
    version from the last check, never an image; only the built-in variant's own repository is asked. Each image's
    digest is resolved again (a tag that moved since the check refuses the copy) and pinned, and its recorded ids are
    kept in a new `image_pins` table (migration `0016_image_pins`, additive), computed as `scripts/pin_images.py` does
    for the built-in ones (`forgeyard/workloads/pinning.py`, now shared): a copy's image comes through the server,
    runs after `docker load` offline, and is listed and removable on machine pages like a built-in's. Variants without
    the new version are left out with the reason; a process variant follows when the release has the same archive (its
    SHA-256 read again). **Signatures** are verified on the server where the project publishes them (llama.cpp's
    GitHub artifact attestations, for its images and archives, with sigstore-python and a trust root refreshed from
    Sigstore's TUF repository through the server's network rules): a signature that fails or is missing refuses the
    copy. When signatures cannot be checked at all (no network to GitHub or Sigstore, or no sigstore on the server),
    the copy is refused too, but an admin may make it anyway on purpose (**Create it without verification**,
    `allow_unverified`): it is then marked *Not verified* everywhere and the override is audited. The others are
    recorded as unsigned upstream. The copy keeps the built-in's arguments, records `based_on` and what was done
    (`copy`), and is audited (`recipe.created`). A catalog model's engine arguments for the built-in (Qwen3-Reranker's
    `--hf-overrides` for `vllm-pooling`) apply to its copies. The copy's page shows where it came from, each pinned
    digest and what was verified, and what was left out. API: `POST /api/recipes/{name}/try`. New dependency:
    `sigstore` (Apache-2.0), as the server's own extra: a server run from source now installs with `uv sync --extra
    server` (the server image has it; the agent's wheel and image do not carry it).
  - **Another version of the engine for a deployment, and Download to… for an engine alone (#255).** A deployment's
    **Edit** page has an **Engine version** select: its built-in engine and the copies of it made with Try this
    version that serve its model the same way (`PATCH /api/deployments/{id}` takes `recipe`; another engine, a copy of
    another built-in, or one that would change the route is 422 `engine_not_related`, `incompatible` or
    `engine_not_compatible`). The name, served name, keys and routes stay; the estimate is made again with the new
    version (a change that no longer fits is refused as other changes are, and `dry_run` answers the same), parameters
    the new version does not take are dropped and listed (`dropped`), the catalog's engine arguments follow through
    `based_on`, and the replicas restart as for any change (one at a time with several). Going back is choosing the
    built-in. Audited as `deployment.changed` with `recipe` from/to and both versions; the deployment's page says when
    it runs a copy. **Before a change restarts the only running replica**, the form and the dry run say about how long
    the model will not answer (`outage`: its last start, else the other deployments of the engine, else a typical
    start), that a new version can take longer on its first start, which machines still lack its image, and how to
    avoid the gap (a second replica, automatic replicas, and the cloud tier for keys allowed to use it); it changes
    nothing else. **Download to…** on an engine's page (built-in or copy; admins and operators) fetches only the image
    of the variant each machine would run, by its pinned digest and through the server where the machine is set so (a
    copy's by the ids Try recorded), or its process program with its SHA-256; a machine no variant runs on is refused
    with why; progress and Cancel as for models; audited (`engine.download_requested`, `engine.download_cancelled`).
    Migration `0017_engine_downloads`: `model_downloads.model_id` becomes nullable (going down deletes only
    engine-only rows). Agents with `prefetch` already take a download without a model (a 1.5.2 agent also names the
    engine in its log line). A copy's page says when its built-in engine has caught up (the same version or a newer
    one), so its deployments can switch back; nothing moves by itself. The edit page also shows what restarts in the
    reader's language (it was always English).
  - **Try it out: a trial run of an engine before switching (#256; community edition).** On an engine's page (usually
    a copy made with Try this version) admins and operators click **Try it out**, pick a catalog model the engine
    serves and a machine, and Forgeyard deploys it there for a few minutes, **isolated**: no gateway route, so it is
    not in `/v1/models`, no API key or Playground can call it, and no usage or cost is counted; it never sleeps, is
    never scaled, and is left out of the deployment lists, route targets, the first-run checklist, the advisor and
    `/metrics` (Serving and a machine's page name it as a trial in progress). The parameters are those of a deployment
    of the model on the built-in engine when there is one, else the engine's defaults; it is placed like a deployment
    (estimate, the usual refusal when it does not fit, Share VRAM). Checks, straight against the replica with its
    internal key: it starts (time and phases, against the built-in's last start), its **measured memory** on its card
    or the machine's RAM (readings before the engine starts and after it is ready, a few each, against the
    reservation; approximate on a card other work shares; when other work released memory meanwhile or no readings
    came, it is *not measured* and said so in words, never as a number), it answers a warm-up and five short requests
    of its kind (chat at temperature 0, embeddings, rerank with the right document first, classification, speech to
    text, text to speech, an image, vision; video only starts), their p50/p95, and the same request to a ready
    built-in deployment of the model to compare the answers. Then the deployment is removed: also when a check fails,
    when it is cancelled, when it runs out of time (the start is bounded, 30 minutes by default, and what follows by
    15 minutes), and when the server restarts during it. Results are kept in a new table `engine_trials` (migration
    `0018_engine_trials`, additive), shown under **Trials** on the engine's page (history, each trial's checks, the
    comparison with the built-in engine's deployment and its own last trial), as a chip on the engine's card, and in
    **Edit** when a deployment is switched to that version ("last tried on …: passed"), never as a gate; one function
    (`trials.switch_policy`) is the seam for a later enterprise policy and allows every switch. At most four trials at
    once, one per engine; the engine and the model cannot be deleted while a trial runs. API: `POST
    /api/recipes/{name}/trials` (with `dry_run`), `GET /api/recipes/{name}/trials`, `GET /api/engine-trials/{id}`,
    `POST /api/engine-trials/{id}/cancel`; audited as `engine_trial.started`, `engine_trial.finished` and
    `engine_trial.cancelled`.

- **A dependency audit on every pull request (#254)** (`.github/workflows/dependency-audit.yml`): pip-audit on
  uv.lock's runtime set (every extra, no dev group) and `npm audit --omit=dev` for the web UI. Information, not a
  required check.

### Changed

- **An engine is 推論引擎 in Traditional Chinese** (was 引擎; 容器引擎 stays Docker's), and the image (or program) it runs is
  shown beside its name: on the engine cards, the engine's page, the deploy form and a deployment's page (#249, for
  #189).

## [1.5.1] — 2026-11-23

The console in Traditional Chinese (#189): every page of it now speaks English and Traditional Chinese. The
browser's language decides the first time, and **Language** in the account menu switches it at once; the choice is
kept in the browser, and the guide follows it. The server and its API keep writing English: the console translates
what it can name (the common error codes, the setup-health findings, the audit log's actions…) and shows the rest
as the server sent it, such as an error's details, the names you choose and the models' answers. The Chinese of
the console and of the guide had a wording pass for natural Taiwan usage, with one term for each thing. Flaky
tests were fixed (#226, #239).

**Update the server only.** No agent or server code changed since 1.5.0: only the console, the guide and the
tests did, so **the agents need no update** and a 1.5.0 agent works with a 1.5.1 server as it is. Setup health
still lists a 1.5.0 agent as older than the server; its **Update the agent** command brings the same agent code
under the 1.5.1 version, so it can wait. **No migration.**

### Added

- **The console in Traditional Chinese (#189).** The whole console now speaks English and Traditional Chinese.
  - **Choosing the language.** The browser's language decides the first time (any Chinese setting gives
    Traditional Chinese), and **Language** in the account menu (at the end of the menu on a phone) switches it at
    once. The choice is kept in the browser, not on the server (no migration), and is the guide's language choice
    too.
  - **Every page:** the frame (top bar, menus, sign-in and first-run pages, Get started and Setup health, the
    secret-key backup dialog, the HTTPS warning); **Machines** and a machine's page (memory map, what runs there,
    the model cache and downloads, engine images with upload and copy, GPU access, the agent and its update);
    **Serving**, a deployment's page (state, sleep when idle, the gateway, replicas, memory, Try it, output and
    events) and the deploy and edit forms (automatic replicas, sleep when idle, the estimate); **Models** (Catalog,
    Engines, Sources and the server's Hugging Face token), **Add a model** (the recommended list, Hugging Face
    search, a typed source and the review with its estimate), a model's page and an engine's page; **Cloud**
    (providers, prices and Refresh prices from OpenRouter, budgets, what leaves this server, cloud models, a
    route's tiers, the cloud fallback panel); every **Playground** panel (chat, embeddings, rerank, text
    classification, speech to text, speak, image, video and vision) with its wake notice and errors; **Usage**
    (tabs, totals, the breakdown tables, the charts and the budgets); **API keys** (limits, cloud levels and the
    cloud policy, budgets, the key shown once); **Users**, the **Audit log**, **My account** and **Trust this
    server**.
  - **Numbers, money and dates** follow the language through the browser's `Intl`: times and units ("41 秒前",
    "350 毫秒"), chart dates and axis numbers ("11月12日", "1.5萬"), parameter and download counts with 萬 and 億.
    Money stays in US dollars, written `US$1.20` in Chinese (tables and the cost chart's axis alike) and `$1.20`
    as before in English.
  - **The API does not change.** The server keeps writing English; the console translates what it can name: the
    common error codes (with the server's specifics), the setup-health findings and their buttons (by id, with the
    server's own words under them), the Get started steps, a deployment's event kinds (before the server's own
    message), the replica output panel's notes, the audit log's actions (in Chinese with the code beside it, so
    admins can still search by code), the names the server gives a few usage groups (*Console playground*, *Other
    (3)*), and the recommended list's groups and the built-in engines' descriptions (a changed server text is shown
    as sent). Everything else is shown as the server sent it: names you choose, a model's note, an engine's
    parameter help, the estimate's parts, the entries' details in the audit log, the model's answers and your
    prompts. English shows the server's text as before.
  - **The guide** in Traditional Chinese names the console's buttons, tabs and fields by their Chinese labels, and
    its wording was reviewed for natural Taiwan usage along with the console's (one term for each thing: 用戶端,
    行程, 本機, 金鑰守門員, 重新啟動…).
  - Under the hood: a hand-written `t()` with typed keys and one dictionary module per area of the console
    (`web/src/i18n/`), a test that fails when a key, a placeholder or a translation is missing, and a glossary of
    the terms (`web/src/i18n/GLOSSARY.md`). No new dependency.
  - Fixed on the way: an offline machine's page showed its status twice in Chinese (the heartbeat line only dropped
    an English prefix); two English buttons read "Add  selected" and "Apply  ticked" with a double space; the
    automatic-replicas target hint now reads as a sentence.

### Changed

- The console's fonts fall back to a Traditional Chinese system font (PingFang TC, Noto Sans TC, Microsoft
  JhengHei…) for Chinese text: Schibsted Grotesk and Martian Mono have no CJK glyphs.

### Fixed

- **Tests that held a fake engine busy for a fixed time** (FY-RT-003 failed on CI at 1.63 s against a 1.5 s bound) now
  hold it until the test lets it go, and check where a request went rather than how long the round took (#226).
- **FY-ACC-020 errored when another thread read the clock**: tests patch only their module's `time` now (#239).

## [1.5.0] — 2026-11-23

Scale to zero and autoscaling (#37): GPUs are used only while they are needed. A deployment can sleep when nobody
calls it and give its memory back (#223). Each start is timed, with where the time went, and a starting replica's
health is checked every second (#224). The next request wakes an asleep model, once however many arrive, and
waits for it; a key that may use the cloud is served there meanwhile, a model that cannot wake answers
`cannot_wake` at once, and a wait that runs out answers `model_waking` with `Retry-After` (#228). The number of
replicas can follow the load the gateway sees, and a replica that goes is drained first, so the requests it runs
finish (#229). The console has all of it: the deploy and edit forms, *Asleep* and *Waking* on Serving, **Wake
now**, the Playground, the Machines page and two setup-advisor notes (#227). `scripts/accept_scale.py`, also the
new `scale` group of `accept_all.py`, checks it on real machines (#230). vLLM keeps its compile cache between
starts, so only a replica's first start compiles: on an A100 a restart of Qwen3-0.6B took 57 s instead of 114 s,
and of a text classifier on `vllm-pooling` 53 s instead of 78 s (#232).

**Sleep when idle and automatic replicas are off by default**, for deployments made before and after the upgrade:
turn them on per deployment. **The compile cache is on** for the built-in `vllm` and `vllm-pooling` recipes; a
custom copy can turn it off.

**Update the agents** after the server, with the machine page's **Update the agent** command. Only a 1.5.0 agent
reports the phases of a start (model, image, engine), checks a starting replica's health every second, and keeps
the engine's compile cache directory. An older agent keeps working: the server then measures the engine's part of
a start itself and says so, and its replicas start as before. **No migration:** the sleep and automatic-replica
settings are deployment parameters, *asleep* is a new desired state of a workload, and the last request, the
load samples and the drains live in the server's memory.

### Added

- **Sleep when idle** (#37, 1.5.0, first step). A deployment can stop its replicas when nobody uses it and give their
  GPU memory (or RAM) back; the model files stay in the machine's cache and the engine image in its store. Two new
  parameters of every deployment, read by the server (changing them restarts nothing): `sleep_when_idle` (**off by
  default**, for deployments made before and after this change) and `idle_minutes` (**30** by default, 1 to 1,440).
  Use is every request the gateway takes for the model (any key or the Playground, also one that went to a cloud
  tier, also while it waits), a video asked for and *Try it*; `/v1/models`, health checks, the console's polling
  and polls of a video job are not. A sweeper (every 30 s) puts a deployment to sleep after its idle time, counted
  from the last use or its last start, change or readiness, or the server's start (a restart never puts anything to
  sleep early); never while a request is in flight or waiting, a replica is starting, an edit restarts its
  replicas, or (video) a job is waiting or being made or a finished video can still be downloaded. Asleep is a new
  desired state `asleep` (and `status` `asleep`): the model **stays in `/v1/models`**, a request to it answers
  **503 `model_asleep`** (it spills to a cloud tier the key may use, like any tier without a ready replica),
  **Start** (on the page: **Wake**) wakes it on the machine it ran on or its pinned machine, and **Stop** makes it
  stopped. Going to sleep is an event (*Asleep: no requests for 30 min; frees …*), not audited; waking with Start is
  audited as a start (`woken: true`). The deployment API gives a `sleep` object (`on`, `idle_minutes`, `asleep`,
  `last_request_at`, `since`, `sleeps_at`, `held_by`), an edit while asleep answers `restart: on_wake`, and the
  deployment page shows *asleep* with **Wake** and **Stop**. Waking on a request, and the settings in the deploy and
  edit forms, are below. No migration: the settings are deployment parameters and the last use
  is kept in the server's memory. **Upgrade note:** scripts that read a workload's `desired_state` or `status` see
  the new value `asleep`; a server older than this reads it as stopped (downgrading is safe: Start starts it there).
- **Waking on a request** (#37, 1.5.0, as decided on the issue). A request to an asleep model wakes it, replacing the 503
  `model_asleep` above: **one wake per deployment** however many requests arrive (the event *Woken by a request (key
  …)*, not audited), and the requests **wait**, first come first served, up to the deployment's new parameter
  `wake_wait` (**300** seconds by default, 10 to 1,800; changing it restarts nothing), then go on to the replicas.
  Nothing is sent to the client while it waits (a stream starts with a normal 200 or a real error), and
  `first_answer_timeout` counts only once the request reaches a replica. A key that may use the route's cloud tier
  (`fallback` or `on`) **spills meanwhile** (`X-Forgeyard-Spilled: waking`, `reason="waking"` in
  `forgeyard_gateway_spills_total`) and is local again once a replica is ready; structured output a provider would
  lose is never spilled, and a request whose cloud target fails or whose budget is used up waits after all. When it
  **cannot wake** (no machine has room, the machine it is pinned to is offline, its engine fails) the request gets
  **503 `cannot_wake`** at once with the reason; when the wait runs out (or 256 already wait), **503
  `model_waking`** with `Retry-After` from its last start time. A client that goes away leaves the line (the wake
  carries on); rate limits count the request once, when it arrives. A person's **Stop** stays stopped: requests never
  wake it. *Start* (Wake now) on an asleep deployment lets requests that arrive while it starts wait too.
  `POST /v1/videos` wakes an asleep video model the same way. `/v1/models`, health checks and the console's polling
  never wake anything. The deployment API's `sleep` object gains `wake_wait` and `waking` (`since`, `by`, `waiting`,
  `expected_seconds`); `/metrics` gains `forgeyard_gateway_waking`, `forgeyard_gateway_wake_wait_seconds` and
  `forgeyard_deployment_wakes_total{deployment, by}`. No migration.
- Sleep when idle, two fixes found in its first real run: a request the gateway refused at once (its deployment
  stopped, it cannot wake, no target serves the endpoint) is no longer counted as use, so a deployment that cannot
  wake goes back to sleep after its idle time and the next request tries a fresh wake; and a deployment made with
  the id of one just removed (SQLite reuses the highest id) no longer starts from the removed one's last request.
- **Sleep when idle in the console** (#37, 1.5.0). The deploy and edit forms have a *When not in use* section:
  **Sleep when idle** (off by default) and **Idle minutes** (30), with **Wake wait** (300 s) under Advanced, how long
  the last start took (on the deploy form, the last start of another deployment of the same model and engine), which
  is about how long the first request after a sleep waits, and a note that its memory may be used by others while it
  sleeps. **Serving** shows **Asleep** (a moon; *holds nothing*, since when, and the machine it wakes on) and
  **Waking** with the time since the wake. The deployment page has a *When not in use* card (the setting, *sleeps in
  18 min* or what keeps it awake, the last request, the last start, wakes in the last 24 hours) and **Wake now**
  (Start). The **Playground** keeps an asleep model in its picker with the moon, sends a request to it as to any
  model and says *Waking the model (about 74 s)…* while the gateway holds it; operators and admins also get **Wake
  now** there. **Machines** names an asleep deployment under the machine it would run on, with what it holds when
  awake. Two setup-advisor notes: `deployment-idle-awake` (sleep off, no request for 3 days, holds GPU memory: let
  it sleep?) and `deployment-wakes-often` (woken more than 10 times in a day and its last start took over a minute:
  raise its idle time). The deployment API's `sleep` object gains `asleep_since` and `wakes`. Get started's *Deploy
  it* stays done while a deployment sleeps (*Ready: chat (asleep).*).

- **How long each start takes, and faster ones** (1.5.0, #37, ahead of waking on a request). Each time a
  replica of a deployment becomes ready, its events say how long the start took and where the time went (*ready in
  74.2 s (model 0.3 s, image 0.1 s, engine 73.8 s)*: the model's files, waiting for another replica on a shared
  GPU, the image, and the engine from launch to its first healthy answer); the deployment API gives the latest one
  as `last_start`, and `/metrics` has the histogram `forgeyard_replica_start_seconds{recipe, model}`. A 1.5.0 agent
  checks a starting replica's health every second instead of every *interval* (10 s for vLLM) until its first
  healthy answer, and only within the recipe's start period, so a ready model is used up to 9 s sooner and a
  replica is never called unhealthy sooner than before. The server lists the new protocol feature `start_times`
  (the agent's hello stays at the 16 features servers up to 1.4.0 accept): an older agent keeps its cadence (the
  server then measures the engine's part only and says so), and a 1.5.0 agent talking to an older server behaves
  as before. Recipes can keep an engine's compile cache between starts (`engine_cache`, sent beside the spec, which
  older agents ignore): `vllm` and `vllm-pooling` keep vLLM's `VLLM_CACHE_ROOT` (a directory per replica under
  the model cache, mounted writable, removed with the deployment), so only a replica's first start compiles:
  measured on an A100 with Qwen3-0.6B, a restart took 57 s instead of 114 s; a custom recipe can turn it off. No migration.
- **Automatic replicas** (#37, 1.5.0). A deployment's number of replicas can follow the load the gateway sees.
  New parameters of every deployment but video ones, read by the server (changing them restarts nothing):
  `autoscale` (**off by default**, for deployments made before and after this change), `min_replicas` and
  `max_replicas` (**1 to 2** by default, 1 to 16; `min_replicas` 0 only with `sleep_when_idle` on), and, under
  Advanced, `autoscale_target` (**80 %** of a replica's *Concurrent requests*), `scale_up_seconds` (**60**) and
  `scale_down_minutes` (**10**). The load is the requests in flight on its replicas plus those waiting in the
  gateway's line for its slots (and its image queue), sampled every 2 s. One replica more when the last minute's
  load is above the target, or within about 10 s at twice it; **one at a time**, and **only when it fits now** (an
  online machine with room; the pinned one when pinned): no pending replica is left waiting for room, the page says
  *Wants 3 replicas, room for 2: …* instead. One fewer after 10 minutes in which one replica fewer would have served
  the load at the target; the newest is **drained first** (the gateway sends it nothing new, the requests it runs
  finish, at most 30 minutes), then removed, and kept when the load returns or the others stop being ready. Nothing
  changes while an edit restarts the replicas, a replica's machine is offline, or within 2 minutes of the deployment's
  start, wake or change (requests waiting for a wake are not load: the wake starts its replicas already); an asleep deployment keeps its minimum of replicas and wakes with them. Every decision is an event
  (kind `scaled`), not audited. The deploy and edit forms set **Replicas** to a fixed number or **Automatic, by
  load**; the deployment page shows *Automatic, 1 to 4 · 2 now*, the load against the target and the replica being
  drained. The deployment API gives an `autoscale` object; while it is on a change may not set another `replicas`
  number (422 `replicas_automatic`). `/metrics`: `forgeyard_deployment_replicas{deployment,kind}` (desired, ready,
  draining, wanted), `forgeyard_deployment_load{deployment}` and `forgeyard_autoscale_total{deployment,direction}`.
  No migration: the settings are deployment parameters, the load samples and drains live in the server's memory.
- **The scale acceptance** (#37, 1.5.0): `scripts/accept_scale.py`, also the new `scale` group of
  `scripts/accept_all.py` (before `console`), checks sleep when idle, waking and automatic replicas on real machines
  with a CPU model (Qwen3-1.7B GGUF on llama.cpp) so it runs anywhere: it goes asleep (replicas stopped, their port
  closed, the reservation freed on `/metrics`, still listed, files kept), many requests at once wake it exactly once,
  Wake now and the Playground wake it, a key that may spill is served by the cloud while it wakes and structured
  output waits (with `--cloud-provider`), a short `wake_wait` gives 503 `model_waking` with `Retry-After` (on a model
  that starts slower than that: `--gpu-machine` adds the same on vLLM), `cannot_wake` while its pinned machine is
  offline (opt-in: `--stoppable-agent` with `--agent-stop` and `--agent-start`; it never stops a machine it was not
  told it may), Stop is not woken, automatic replicas on two CPU machines (a load adds one within about a minute; a
  stream on it finishes while it is drained; no request fails or runs twice) and with sleep and a minimum of 0, and
  the start times and metrics. Its parts run side by side (about 15 minutes); everything it creates is removed.
  Guide: *Check sleep, waking and automatic replicas*.

## [1.4.5] — 2026-11-22

Fixes from an outside review. Structured output is never silently lost on a cloud spill (#162). The gateway
reaches every replica over TLS, with a certificate Forgeyard's CA signs for that machine (#163). Replicas move off
a machine that stays offline for 10 minutes (#164). Prometheus metrics at `/metrics` (#165). Memory is never
promised twice (#166). The KV cache is estimated from what each kind of layer keeps (#167), with the batch size
the card gets (#201). No request runs twice, and a stream has a settable wait for its first answer (#168).
Requests waiting for a busy local tier are served first come, first served (#169). A server and agents of
different versions keep working together (#170). A machine that publishes its replicas on a loopback address is
pointed out (#171). Cloud spend survives a restart, and the installer pins the uv it downloads and checks every
dependency by hash (#172). The gateway's proxy and the agent's supervisor are split into smaller parts, with no
change in behaviour (#173). NVIDIA agents keep their GPUs across the host's `systemctl daemon-reload`, and a lost
GPU is reported (#202). Flaky tests were fixed (#161, #204, #212, #215; the last one also makes a copied image
whose source stops part way report the same words every time), and the acceptance scripts reach TLS replicas.

**Update the agents** after the server, with the machine page's **Update the agent** command. Only a 1.4.5
agent serves its replicas over TLS (an older one keeps plain HTTP, and Setup health says its traffic is not
encrypted), answers 503 `X-Forgeyard-Not-Taken` when its engine is not running (behind an older agent that case
is a 502 until it reports the dead engine), is given the NVIDIA device nodes and checks its GPU access, and
reports the address it publishes its replicas on. **No migration:** the new values live in tables that exist
already (a new `server_settings` row, a deployment's parameters, a machine's runtime details).

**1.4 is a long-term support line** of the community edition until 2027-06-30: security fixes and fixes for
serious bugs, as 1.4.x patch releases ([SECURITY.md](SECURITY.md#supported-versions)).

### Added

- **Prometheus metrics at `/metrics`** (#165). The gateway's finished requests by endpoint, model, status, source and
  target; their total time and time to first byte (histograms); tokens in and out; cloud spills by reason; the
  waiting line for a local slot (length, and each request's wait); and, read at each scrape, replicas by state,
  machines online and offline, each GPU's (and machine RAM's) total, free and reserved memory, each provider's spend
  this month and budget, and how many budgets reached 80 and 100 percent. Labels are model, machine and provider
  names only: a model nobody serves counts as `_unknown`, and no label holds a key, a person or a prompt. Access as
  in Folio: without `METRICS_TOKEN` only a direct request from the server's host (a loopback address with no
  forwarding header) may read it, 403 otherwise; with it every scrape needs `Authorization: Bearer`, 401 otherwise.
  The guide has a how-to with a scrape configuration (also for Docker, which needs the token). New dependency
  `prometheus-client` (Apache-2.0, no dependencies of its own). No migration.

- **Replicas move off a machine that stays offline** (#164). A machine offline for 10 minutes
  (`AGENT_OFFLINE_MOVE_SECONDS`, counted from its last heartbeat, or from the server's start when that is later; 0
  turns it off) has each replica of its unpinned deployments placed again on a machine that fits, by the
  deployment's own rules (spread, memory, the estimate as it is now). It is the same replica with a new id, never a
  second copy; its page says *moved: <machine> offline*. A deployment pinned to the machine waits for it, and so does
  a replica no other machine can take (it moves on a later sweep once one can); both say so once. When the machine
  comes back, its agent no longer finds the moved replicas in its work list and stops their engines. Apps follow the
  same rules, except tasks, which stay (running one again elsewhere could do its work twice). A machine back within
  the grace keeps everything. No migration.

### Security

- **TLS from the gateway to every replica** (#163). The gateway used to reach a replica's key guard over plain
  HTTP, so the replica's internal key, every prompt and every answer crossed the network in clear between the
  server and the machine. A 1.4.5 agent now serves its key guards with TLS, and the gateway dials `https://`:
  - the agent makes its own key (EC P-256; it never leaves the machine) and sends a certificate request over its
    authenticated connection; the server signs it with Forgeyard's CA (made in `data/tls` on first use when the
    server runs with its own certificate or `TLS=off`). The certificate names the machine and nothing else
    (`m<id>-<16 hex>.replica.forgeyard.invalid`, from the machine's credential); it carries no address, which the
    agent reports itself and which the CA's trust must not cover. Valid 30 days, renewed by the agent 10 days
    before it ends (it checks at every connection and every hour), loaded without a restart. Key and certificate
    are kept in the agent's state directory (`replica-tls/`, 0600);
  - the gateway trusts only Forgeyard's CA and checks the machine's name as the host name, so another machine's
    certificate is refused; one connection pool per machine. `/v1`, `/x/`, vision, video jobs and the console's
    **Try it** all go this way; the internal key is still checked, now inside TLS, and the guard's
    `X-Forgeyard-Not-Taken` failover works as before;
  - an agent older than 1.4.5 keeps serving over plain HTTP (upgrading never interrupts serving), and **Setup
    health** and its machine's page say *Traffic to <machine> is not encrypted: update the agent*, which opens its
    update command. A 1.4.5 agent is never reached over plain HTTP: while its certificate is missing or expired its
    replicas cannot be reached (requests go to other replicas) and Setup health shows an error;
  - the agent's install (`install.sh`) now also installs `cryptography` (for the key and the request), pinned
    by hash like its other dependencies.


### Changed

- **1.4 is a long-term support line of the community edition until 2027-06-30** (#197): security fixes and fixes
  for serious bugs are released as 1.4.x patch releases while 1.5 and later go on; other changes go only into the
  newest minor release. Longer support is the enterprise edition's extended support. SECURITY.md has a table of
  the supported versions, and the roadmap a *Support* section.
- **The gateway's proxy and the agent's supervisor in smaller parts** (#173), with no change in behaviour. `forgeyard/gateway/proxy.py` (1,949 lines) keeps the request's way through the tiers (`Job`, `forward`, `record`) and imports the rest from `route.py`, `body.py`, `fit.py`, `upstream.py`, `replicas.py`, `cloud.py`, `streaming.py` and `answer.py`; every name it had is still importable from it. The agent's `supervisor.py` (1,171 lines) keeps the loop, the desired list and the reports; a replica's life, its downloads and pulls, its health checks, the key guards and an admin's requests are in their own modules, and its 18 dictionaries, sets and flags in memory are five typed structures (`state.py`). The runtimes now implement an explicit protocol, `Runtime` (and `ContainerEngine` for the container runtime's images), checked by a test, which also checks that the supervisor calls nothing else on them.
- **Routing skips an offline machine's replicas at once** (#164). The gateway no longer dials a replica whose machine
  is offline (a connect error and a 15 s penalty on each replica until its agent said otherwise, which it cannot);
  with no other ready replica the 503 says *the machine is offline*. The console counts such replicas as not ready.
  Right after the server starts (every machine shows offline until its agent reconnects, while the engines still
  answer), a machine not heard from since keeps its replicas in the routes for `AGENT_OFFLINE_SECONDS`.
- The DCO check no longer runs on the release pull requests (`dev` → `main` and the `main` → `dev`
  back-merge): every commit reached `dev` through its own checked pull request, and checking them again
  failed on commits merged before the DCO was adopted (#160).

### Fixed

- **A copied image whose source stops part way is reported the same way every time** (#215). The server hears two
  things when the source machine's `docker save` fails mid-copy: its send breaking off, and its agent saying why. It
  used to answer with whichever came first, so the console showed either *The upload broke off after N bytes
  (ConnectionError: …)* with no reason, or only the source's *docker save failed: …* with no word that the copy broke
  off (also when the server had not read a byte of the send yet). Now it waits up to 10 s for the source's word and
  says both: *The copy broke off after N bytes: <source> stopped sending, so nothing was loaded on <target>.
  <source> says: docker save failed: …*, or that the source did not say why. The audit event records the same words.
  A source that refuses before sending a byte is still *image_save_failed* with its reason.

- **accept_all no longer waits 40 minutes for a card that has no room** (#203). A deployment or app the server
  cannot place (`Cannot be placed: GPU #4 has 1.8 GiB available, needs 3 GiB`) is skipped after `--place-timeout`
  seconds (300 by default), naming that reason; `--timeout` (2,400) stays the limit for downloads and starts. Before
  each group that deploys on the GPU machine (tts, img, video, passthrough, vision) the run stops what earlier groups
  left on a GPU and no later group needs, waits for it to stop, and removes it (the models group's deployments are
  only stopped; its speech-to-text deployment stays for the tts group); the report's notes say what was freed.
  Everything the run makes is still removed at the end.

- **The vLLM estimate and the engine agree on the tokens in flight** (#201). A sliding-window layer keeps its window
  plus two steps of `max_num_batched_tokens`, which vLLM 0.32 chooses by card when it is not given: 2,048 on an A100
  (raised to 2,496 for Gemma 4, its longest video), 8,192 on an H100. The estimate, made before a card is chosen,
  counted 8,192, so on an A100 Gemma 4 12B at 16,384 x 1 was estimated at 5.25 GiB of KV cache where vLLM used
  2.09. The `vllm` recipe now passes `--max-num-batched-tokens` itself, vLLM's own A100 value: 2,048, at most
  concurrency x context, at least 2,496 for Gemma 4 12B, 26B-A4B and 31B while the deployment takes media (vLLM
  refuses to start below it); the estimate counts the same, to within 0.1% of what vLLM reported for Gemma 4 12B.
  Nothing changes on an A100 or a card under 70 GB; on an H100 or H200 a long prompt is read in smaller steps than
  vLLM's 8,192. The flag in *Extra engine arguments* is counted too. Recommended memory for Gemma 3 and 4 and
  gpt-oss moves with it (Gemma 4 12B 36.7 to 34.0 GiB, 31B 89.6 to 83.1). A Gemma 4 added before this is passed
  2,496 whatever its kind (E2B and E4B need 2,048; adding them again reads it). No migration.

- **NVIDIA agents keep their GPUs across the host's `systemctl daemon-reload`, and a lost GPU is reported** (#202).
  With `docker run --gpus all` alone, the NVIDIA runtime hook gives the agent's container its devices behind Docker's
  and systemd's back; the host's next `systemctl daemon-reload` took that access from new processes in the container
  (open handles kept working), so a new process workload failed with `cuInit: CUDA_ERROR_NO_DEVICE` while containers
  and the inventory looked fine. Now:
  - every NVIDIA agent command Forgeyard gives (Add a machine → Docker, the machine page's update command, the guide
    and the README) also passes the device nodes with `--device` (`/dev/nvidiactl`, `/dev/nvidia-uvm`,
    `/dev/nvidia-uvm-tools`, `/dev/nvidia-modeset` and each `/dev/nvidiaN`), which Docker records, so they stay. The
    update command names the nodes a 1.4.5 agent reports; for an older agent, and in the Add-a-machine form (before
    any inventory), a short shell loop lists the host's, skipping one the host does not have. The rest of the
    update command is unchanged. CDI (`--device nvidia.com/gpu=all`) is documented as the alternative;
  - the agent checks at start and every 5 minutes that a new process, run as its workload account the way a process
    workload starts, can open its GPU device nodes (NVIDIA: `/dev/nvidiactl`, `/dev/nvidia-uvm`, `/dev/nvidiaN`;
    AMD: `/dev/kfd` and the render nodes), and reports the result (`runtime_info.gpu_check`; a `gpu_check` message
    when it changes, to a server that lists the feature `gpu_check`). While it fails, Setup health shows an error
    (`machine-gpu-access-lost`: restart the agent container and update it with the machine page's command) and no
    process workload or process engine is placed on those GPUs, with the reason on the waiting replica; containers
    are not affected. Once the GPUs open again, what waited is placed.
  The guide's troubleshooting page explains the cause and the fix. No migration.

- **The acceptance scripts reach TLS replicas** (follow-up of #163). Since 1.4.5 an agent with `guard_tls` serves its
  replica ports over TLS only, so the scripts' direct calls to a replica's own port (the key guard's 401 without the
  internal key and with a client's key, vLLM's open paths) found the port closed and reported it unreachable or
  failed. A shared helper, `scripts/replica_port.py`, now calls those ports the way the gateway does: over TLS to the
  replica's address, with the machine's binding name for SNI and the host name check, trusting only Forgeyard's CA
  (`--ca`, or `FORGEYARD_REPLICA_CA` for a server with its own certificate or `TLS=off`, else the server's
  `/api/tls/ca.pem`); plain HTTP for an older agent's machine, as before. `accept_all`, `accept_x`, `accept_m4`,
  `accept_mm`, `accept_img`, `accept_tts`, `accept_video` and `accept_vision` use it. New checks on each TLS port:
  plain HTTP refused, the certificate verifies with the machine's name, another TLS machine's name (skipped with only
  one) and a name no machine has refused (only a host name mismatch counts). A plain machine gets an information line
  that its traffic is not encrypted. `accept_vision` no longer counts a port that does not answer as refused: only
  the key guard's 401 passes. `accept_all` skips only a port it cannot reach at all as another network's; a closed
  connection or a wrong certificate is a failure.

- **Fair waiting for a busy local tier** (#169). Text requests that wait for a free slot (a route's *Wait for a free
  local slot*) now wait in line, first come first served, and are woken when a slot is released, instead of
  polling every 25 ms, where whoever looked first after a release took the slot (a newcomer could starve those
  already waiting). At most 256 wait per route tier; one more does not wait and moves on at once (it spills, as
  when the wait is over). A client that goes away leaves the line. `local_busy` answers carry `Retry-After: 1`.
- **No request runs twice** (#168). A request moves to another replica (or provider) only when it provably never
  reached the first one: a connection that could not be made, no free connection, or a replica's key guard saying
  its engine is not running. A connection that breaks once the request was sent (`ReadError`,
  `RemoteProtocolError`, `WriteError`: the engine may be generating) is 502 and is not tried elsewhere; before, it
  was retried on the next replica, or the next cloud target, and could run twice. The same holds for video jobs
  and `/x/`. The agent's key guard now answers 503 with `X-Forgeyard-Not-Taken: engine-unreachable` (after reading
  the request) when its engine is not running, instead of closing without an answer, so failover to the next
  replica keeps working; behind an agent older than 1.4.5 that case is now a 502 until the agent reports the dead
  engine (seconds): update the agents.
- **A shorter, settable wait for a stream to start** (#168). Once a streamed request (`stream: true`, or speech with
  a `stream_format`) is written to a replica, the replica has the deployment's *Wait for the first answer*
  (`first_answer_timeout`, 120 s by default, 5 to 3,600, under **Advanced** in the deploy and change forms) for the
  status line and the stream's first bytes. Then the request is closed (the engine stops) with 504
  `first_answer_timeout`, never sent elsewhere; it used to wait `GATEWAY_READ_TIMEOUT` (600 s), and a stream that
  never started came back as a 200 that broke off. A non-streamed answer is the whole answer, so it keeps
  `GATEWAY_READ_TIMEOUT` as before: long non-streamed generations and transcriptions are not cut short. Image
  deployments keep their own *Timeout*, video jobs theirs. Changing only this parameter restarts nothing. No
  migration: it lives in the deployment's parameters.
- **Mixed server and agent versions keep working** (#170). A card of a vendor the server does not know (from a
  newer agent) is left out of the machine, with a warning in the server's log and an *unknown vendor* line under
  the machine page's **Detection notes**, instead of refusing the agent's hello. A message type either side does
  not know is ignored, with one warning per connection, instead of closing the socket. Before, both closed the
  connection with 4003, which an agent retries, so a newer agent reconnected forever. A known message that does
  not validate is still refused.

- **A machine that publishes its replicas on a loopback address is pointed out** (#171). An agent reached through
  an SSH tunnel or a proxy on its own host connects to `127.0.0.1`, publishes its replicas there, and the gateway
  then dials `127.0.0.1` on the server's host. A 1.4.5 agent reports that address and its own end of the
  connection; when that end is the peer the server sees, nothing sits between them and the agent runs on the
  server's own host. For any other machine on loopback the setup advisor warns (`machine-loopback-address`, a
  snoozable warning, also on the machine's page), unless every port of a range of up to 64 ports is forwarded to
  the server's host, as in the guide's tunnel. The machine page lists the address under **Agent → Replicas at**.
  Older agents report neither and are not checked. No migration: both values live in the machine's runtime
  details.

- **Cloud spend of answers without token counts survives a restart** (#172). Such an answer counts against the
  budgets at its reservation; that amount is in no usage row, so it lived only in memory and a restart forgot it.
  The ledger now keeps this month's total of it in one `server_settings` row (`budget_estimated_spend`), written
  every few seconds and on shutdown, and reads it back with the month. No migration.

- **install.sh checks everything it installs** (#172). It no longer pipes astral.sh's uv installer: it downloads
  uv 0.9.24's static release archive from GitHub and checks its SHA-256. The agent's dependencies are installed
  from two lists the server serves (`/install/agent-requirements.txt`, and `-nvidia` for NVML), checked against
  the SHA-256 the script names, with `--require-hashes`: the versions uv.lock pins, each file matching its PyPI
  hash; the agent's wheel follows with `--no-deps`. `python -m forgeyard.install.requirements` writes the lists
  from uv.lock; a test fails while they are out of date.

- **Structured output is never lost silently on a cloud spill** (#162). A request with a JSON `response_format`,
  vLLM's `structured_outputs` or `guided_*`, llama.cpp's `grammar` or `json_schema`, or a tool with `strict: true`
  skips every provider target that would drop or ignore it (every cloud kind drops the engine-only ones; Anthropic
  also ignores `json_object`, a schema without `strict` and strict tools; a model's `drop_params` counts too), where
  it used to get 200 with an unconstrained answer. With nothing else to serve it, a busy local tier takes it anyway
  and an unavailable one answers 503 naming the providers skipped; a cloud model only such providers serve answers
  400 `structured_output_not_supported`. Parameters left out on the way to a provider are named in the new
  `X-Forgeyard-Dropped-Params` header (also a `max_tokens` sent beside `max_completion_tokens`, which was dropped
  without a word).
- **The KV cache is estimated from what each kind of layer keeps** (#167), so models that fit are no longer
  refused. Sliding-window layers (Gemma 2, 3 and 4, gpt-oss, Mistral 7B v0.1) keep at most their window: on vLLM
  the window plus the tokens in flight (two batches of up to 8,192), on llama.cpp `window x sequences + 512` cells
  for all sequences, padded to 256. MLA models (DeepSeek V2 and V3, Kimi K2) keep one latent of
  `kv_lora_rank + qk_rope_head_dim` values per token and layer, with no separate V, on every GPU of a replica (a
  llama.cpp file needs `attention.key_length_mla`, which conversions since 2025 have). Hybrid and linear-attention
  models (Qwen3-Next, Granite 4 hybrids, Falcon-H1, Jamba, Nemotron-H) grow with the context on their attention
  layers only, plus a fixed *Recurrent state* per sequence (two on vLLM, for prefix caching), now its own line.
  Gemma 4's KV-shared layers keep nothing of their own, and its full-attention layers are counted with their own
  head size and KV heads. With fewer KV heads than GPUs, each GPU holds a whole head. Examples: Gemma 3 27B at a
  context of 131,072 on vLLM, 62 to 16.9 GiB of KV cache; DeepSeek-V3 at 8,192 x 4, 53.4 to 2.1 GiB; Gemma 4 12B
  at the defaults, 12.0 to 10.5 GiB (the recommended list's memory figures for Gemma 4 move with it). At vLLM's
  default context Gemma 3 and gpt-oss do not change: the window plus what is in flight covers it. Falcon-H1 goes up
  a little: its recurrent state was not counted. Plain models (Qwen3, Llama and the like) are estimated as before.
  No migration: the layout is read when a model is added, so a model added before this keeps its old estimate
  until it is added again.
- **Memory is never promised twice** (#166):
  - A GGUF model with some layers left on the CPU (*Layers on the GPU* below the model's) reserves the machine's RAM
    for them as well: those layers, the output layer and their KV cache (and recurrent state), listed in the
    estimate as `host_parts` and added up in its `ram`. A machine without that much RAM free is skipped with the
    reason ("needs 1.30 GiB of RAM for the layers left on the CPU, …"), and until the replica is in the agent's
    numbers that RAM is not promised to anything else. The token embeddings stay memory-mapped, as before.
  - On an APU whose GPU memory is the machine's RAM (a unified-memory card that reports its GTT pool; the agent
    picks GTT when it is larger than the BIOS carve-out), a reservation on the card counts against the RAM and one
    on the RAM against the card, and the card never offers more than the RAM has free. A card that reports its
    carve-out (`pool: vram`, as a Strix Halo with 96 GiB set aside) keeps memory Linux does not count as RAM, so the
    two stay apart. An agent that does not say which pool it reports is taken to share the RAM.
  - A deployment's estimate is made again from its recipe as it is now whenever a replica is placed (and when the
    deployment is edited, even if no parameter changed): a custom recipe whose overhead was edited, a built-in one
    changed by an upgrade, or a changed `GPU_CONTEXT_MIB` reach new placements. The deployment's events say when the
    amount changed; replicas that run keep what they reserved and are not restarted for it.

## [1.4.4] — 2026-11-21

More kinds of models, part 1. Zero-shot object detectors find the objects a request names: `/v1/vision/detect`
takes `labels` (Grounding DINO, MM-Grounding-DINO, OWLv2; #142). Text classifiers run on vLLM's pooling engine at
`/v1/classify` (sentiment, language, toxicity; #144), and image classifiers, with fixed classes or zero-shot
(CLIP, SigLIP 2), at `/v1/vision/classify` (#141). Each has its own kind, recommended models with permissive
licences, a Playground view and **Try it**. The built-in `vision` recipe now pins `forgeyard-vision` 1.4.4rc1,
the image published by the `v1.4.4rc1` pre-release, which runs both new vision tasks (#175). No setting and no
migration (the labels live in the catalog entry's details), and the agents need no update: the agent did not
change since 1.4.3, and a machine gets the new vision image like any other pinned engine image. Contributions
are now signed off under the DCO.

### Added

- **Contributions are signed off under the Developer Certificate of Origin** (DCO 1.1): every non-merge commit of a pull request needs a `Signed-off-by:` line with its author email (`git commit -s`); a new `DCO` workflow checks it, bots excepted ([CONTRIBUTING](CONTRIBUTING.md#licence)).
- **Text classification** (#144, vLLM part): a model kind of its own, *Text classification* (task `classify`). A
  sequence classifier with two labels or more (sentiment, language, toxicity…) is added to the catalog with its
  labels, deployed on `vllm-pooling` (vLLM's pooling runner, which picks the classify task by itself), listed under
  **Serving → Text classification**, tried in the **Playground** (texts, one per line; every label's probability as
  a bar, most likely first) and on the deployment's page (**Try it**), and called at **`POST /v1/classify`** in vLLM's
  shape (`input`: a text or up to 2,048; `data[{index, label, probs, num_classes}]`, `usage`). The gateway checks the
  body, sends the engine only `model`, `input`, `truncate_prompt_tokens` and `use_activation` at its `/classify`,
  counts prompt tokens like embeddings, and never sends it to a cloud provider. Three recommended models, MIT or
  Apache-2.0: multilingual sentiment (1 to 5 stars), language detection (20 languages) and toxic comments (6 labels,
  scored on their own). Hugging Face search has the task too. The guide says how a chat model classifies into labels
  you choose with structured outputs (`structured_outputs.choice`, or a JSON schema `enum`). No migration: the
  labels live in the catalog entry's details, like a vision model's classes.
- A chat model called at `/v1/classify` answers 400 `wrong_endpoint` with how to classify with structured outputs.
- **Image classification** (#141), a model kind of its own: *Image classification*, task `image-classify` (text
  classification, #144, is another kind), answered at `POST /v1/vision/classify` by the vision server.
  - Classifiers with fixed classes (`…ForImageClassification`: ViT, ConvNeXt V2, DINOv2…) answer their best
    classes; zero-shot ones (CLIP-like: CLIP, SigLIP, SigLIP 2, ALIGN, AltCLIP, Chinese-CLIP, MetaCLIP 2) score the
    `labels` each request sends, put in a `template` ("This is a photo of {}."), with a sigmoid each (SigLIP,
    `multi_label: true`) or a softmax (CLIP). `top_k` (5; zero-shot: all labels). `labels_required` /
    `labels_not_supported` as for detection; a timm checkpoint (`timm_wrapper`) is refused.
  - Keys, model lists, rpm and usage (one image, its kilopixels, busy time) as for the other vision routes;
    Hugging Face search asks for `image-classification` and `zero-shot-image-classification`; OpenCLIP's own
    copy beside LAION's transformers weights (`open_clip_*`) is neither read nor downloaded.
  - Recommended group *Image classification*: SigLIP 2 base, LAION CLIP ViT-B/32 (MIT), ViT base, ConvNeXt V2 tiny,
    DINOv2 small with its ImageNet head.
  - Playground: a classify view (labels for zero-shot models, scores as bars); Try it asks a zero-shot classifier
    to choose among three test classes. The vision image of 1.4.4 or later is needed (422 `vision_image_too_old`
    on an older one, which has no such task).
  - `scripts/accept_vision.py`: `siglip2-base`, `clip-vit-b-32-laion`, `vit-base-patch16-224`,
    `convnextv2-tiny-22k-224`.
- **Detectors that find what you name** (#142). Zero-shot (open-vocabulary) object detectors (Grounding DINO,
  MM-Grounding-DINO and LLMDet, OWL-ViT, OWLv2), refused by 1.4.3, are detection models now: the
  same `/v1/vision/detect` takes `labels`, the names to find (a JSON list, or a comma-separated form field;
  at most 32 of at most 64 characters), and answers boxes for those names in the usual shape. The vision
  server loads them with `AutoModelForZeroShotObjectDetection` and asks each family its own way (Grounding DINO
  one lower-case prompt, each box taking the name whose words score it highest; OWL one query per name, OWLv2's
  boxes scaled to the square it looks at). Without `labels` a zero-shot detector
  answers 400 `labels_required`; a detector with fixed classes given `labels` answers 400
  `labels_not_supported`. Default thresholds follow the family (0.3, OWL 0.1). OmDet-Turbo stays refused: its
  transformers port loads its backbone through timm, which the vision image does not include (the vision server
  now refuses any `use_timm_backbone` model at start).
  - The catalog marks them *Finds what you name* (`vision.zero_shot`, no classes); a row added before 1.4.3 is
    known by the config it kept (no migration). Hugging Face's search for detection also asks for
    `zero-shot-object-detection`.
  - Recommended: Grounding DINO tiny, MM-Grounding-DINO tiny and OWLv2 base (Apache-2.0, pinned). Grounding DINO
    and MM-Grounding-DINO are estimated with 512 MiB more (measured: 2.24 GiB peak on a CPU with 0.64 GiB of
    files; OWLv2 base 1.13 GiB).
  - Playground: a **Find these** box for them (comma-separated names, then **Find**; the score slider starts at
    0.3). **Try it** asks them for the test image's two shapes (or for the words sent as `input`).
  - They need a vision image from 1.4.4 on: on a recipe whose `forgeyard-vision` image is older, deploying one
    answers 422 `vision_image_too_old` (a pre-release tag such as `1.4.4rc1` counts as the release it leads to,
    1.4.4). The built-in recipe runs one (below).
  - `scripts/accept_vision.py` knows `grounding-dino-tiny`, `mm-grounding-dino-tiny` and `owlv2-base`: two cats,
    a remote and no giraffe on the COCO photo, `labels_required`, and `labels_not_supported` for RT-DETR.

### Changed

- **The built-in `vision` recipe pins `forgeyard-vision` 1.4.4rc1** (CPU `sha256:f4e5940b…`, linux/amd64 and arm64;
  `-cuda` `sha256:9e4ef32b…`), published by the `v1.4.4rc1` pre-release, so zero-shot detectors and image classifiers
  deploy on it. It was 1.4.0.
- A text classifier tagged *text classification* is read as one (1.4.3 refused it as a reranker): one output
  (`num_labels` 1) is still a reranker and two labels or more a classifier, and neither becomes the other.
  Refused as text classifiers, with the reason: zero-shot (NLI) models and DeBERTa, DistilBERT or BART classifiers,
  which vLLM 0.32 does not run (the transformers engine and zero-shot come in 1.5), and regression heads.
- A deployment that names no context starts at the model's own maximum when that is shorter than the engine's
  default (a 512-token classifier or cross-encoder on `vllm-pooling`, whose default is 8192), in the console's
  deploy form, the API and the suggestion shown when a model is added. A context that is named is checked as
  before.

### Fixed

- RoBERTa and XLM-RoBERTa models count their positions after the padding index, so 514 position embeddings hold
  512 tokens: the catalog now says 512 (BGE-M3 and its reranker: 8192, not 8194). Choosing the old maximum as the
  context would have overflowed the position table in vLLM. Models already in the catalog keep the number they were
  added with.
- The get-started page told vision examples to `pip install openai`; they use httpx, as rerank does.

## [1.4.3] — 2026-11-18

Every catalog model and every engine gets its own page in the console (#140): a model's page says where it
is, whether a copy fits on each machine, what uses it and which engines can run it; an engine's page lists its
variants, their images and which machines have them. Model and engine names link to these pages from
everywhere, and an admin can set a model's display name. Zero-shot detectors and text classifiers are refused
when added, instead of failing later as detection models or rerankers (#147); their support comes with 1.4.4.
No setting and no migration, and the agents need no update (an agent from 1.4.1 on already lists its images
for the engine pages).

### Added

- **A page per catalog model and per engine** (#140, layout A+). A model's page, `/models/<name>`: its facts (task,
  size, licence, what one copy needs, deployments), jump links, **Overview** (source, revision with the Hugging Face
  link, licence, task and its `/v1` path, architecture), **Machines** right after it (each machine's model cache
  entry with its size and what uses it, a download under way, whether a copy fits there now with each engine's
  defaults on a GPU or the CPU, and whether the engine variant's image or program is there; **Deploy here**,
  **Download here**), **Deployments**, **Engines** and **Files**, folded to one line (the files a machine downloads
  with their sizes, and the repository's other quantisations and projectors, not downloaded). **Deploy**,
  **Download to…** and **Remove** are at the top, and an admin sets the model's **display name** (its `title`; the
  name stays, since deployments record it). An engine's page, `/models/engines/<name>`: **Overview**, **Variants**
  (image or program, pinned by digest or by tag, what the machine needs, the offline commands), **Machines** (the
  variant each one would run and whether its image or program is there), **Parameters** folded to one line, and
  the deployments and catalog models that use it; admins **Edit** and **Delete** a custom engine and **Copy as a
  custom engine** a built-in one. Everyone signed in may look. Model and engine names link to the pages on the
  Catalog and Engines tabs, Serving, a deployment's page, a machine's model cache and **Download to…**.
- `GET /api/models/{name}` (by name, else by id): the model, its files, each machine's cache entry and engine,
  where it fits per engine and device (the deploy estimate, for everyone signed in to read), and its deployments.
  `GET /api/recipes/{name}` adds each machine's variant and whether its image or program is there, the deployments
  and the catalog models that use it; `?refresh=true` has the connected machines list their images first.
- The server keeps each machine's last image listing (`nodes.runtime_info["images"]`: id, tags, content id, size,
  when): every `image_listed` answer replaces it, a removal the agent confirms and an upload it loaded update it, and
  it outlives a reconnect, so an engine's page says which machines have its image while they are offline too. It
  is not in `GET /api/machines`. No migration (an existing JSON column).

### Changed

- A model can no longer be named `deploy`, `deployments`, `routes`, `engines`, `catalog`, `sources`,
  `recommended`, `search` or `inspect` (422 `reserved_name`): those are other pages under `/models` in the console,
  or other paths under `/api/models`.

### Fixed

- **Zero-shot detectors are no longer added as detection models** (#147). Grounding DINO, MM-Grounding-DINO and
  LLMDet, OWL-ViT, OWLv2 and OmDet-Turbo have architectures ending in `ForObjectDetection`, so the catalog took
  them as detection models, and their replicas failed: the vision server loads detectors with
  `AutoModelForObjectDetection`, which does not know them. They are now known by their `model_type` or
  architecture (transformers' zero-shot detection models, as of the 5.23.0 the vision image pins), and adding
  or re-tasking one answers 422 `not_a_vision_model`: "a zero-shot (open-vocabulary) detector … support comes
  with #142". The Add a model preview says so too. One added before this release stays in the catalog (no
  migration) and deploying it answers the same 422.
- **Text classifiers are no longer filed as rerankers** (#147). Every model Hugging Face tags
  `text-classification` was taken as a reranker, because many cross-encoder rerankers are tagged that way. The
  inspector now applies vLLM's rule to a `…ForSequenceClassification` model's `config.json`: one output
  (`num_labels` 1, or one `id2label` entry) is a reranker; two labels or more (sentiment, topic, NLI) is a text
  classifier, and inspecting or adding it as a reranker answers 422 `cannot_inspect` with its labels ("Text
  classification comes with #144"). bge-reranker, the ms-marco cross-encoders and causal-LM rerankers such as
  Qwen3-Reranker are added as before. Rows already in the catalog are not changed.

## [1.4.2] — 2026-11-18

A patch release from running 1.4 on real machines. A machine's page shows the exact command that updates its
agent, made from how the agent runs, and an agent behind the server says so (#121, #122). A machine's engine
images are listed and can be removed when nothing uses them, and **Copy from another machine** lists engine
images first (#123, #124). Placement counts a machine's free host ports (#125). An admin can download the secret
key and the CA as one passphrase-encrypted backup from the console, and `forgeyard secrets restore` puts them
back (#127). A *Docker Hub login* workflow catches a wrong Docker Hub secret before a release, not after the tag
(#128). The guide walks through a machine without internet access in one place (#129), and a relay whose source
breaks off reads clearly in the server's log (#130). `scripts/accept_all.py` checks relaying, image upload and
image copy (#126). No setting and no migration; update the agents to 1.4.2 so that they report how they run
and their port range, and can remove engine images (`image_remove`).

### Added

- **Download a backup of the secret key from the console** (#127). Admins only: **Download a backup…** on the
  setup advisor's "Back up the secret key" reminder, or **Download a key backup…** under **For admins** on
  **Trust this server**. The admin types their password again (checked like a sign-in: wrong ones count toward
  the same back-off and are audited as `secret_key.backup_failed`, answered 401 `wrong_password` so the console
  does not sign out) and a passphrase of their own, twice (12+ characters, not the password). The answer
  (`POST /api/secret-key/backup`, `Cache-Control: no-store`, an attachment named
  `forgeyard-key-backup-<key id>-<date>.fykey`) holds the secret key and, with Forgeyard's own CA, `ca.key` and
  `ca.crt`, sealed with AES-256-GCM under an Argon2id key (64 MiB, 3 passes, 4 lanes, random salt and nonce;
  the versioned header is authenticated too). Not the server certificate: the server makes it again from the CA.
  The server keeps neither the file nor the passphrase; the download is audited
  (`secret_key.backup_downloaded`, key id, never the passphrase) and ticks off the reminder for that key id.
  `GET /api/secret-key` says what a backup holds. The format is in the guide's reference.

- **`python -m forgeyard secrets restore FILE`** puts the key and the CA back (asks for the passphrase;
  `--data-dir`, `--passphrase-file`). It writes nothing on a wrong passphrase or a changed, cut-off or unknown
  file, never replaces a different key or CA without `--force` (which keeps the old files as
  `<name>.replaced-<time>`), and writes the keys with mode 600 in folders with mode 700.

- **Update an agent with the exact command, from its machine's page** (#121). An agent now reports how it runs,
  in `hello.install` (older servers ignore it): in a container, it reads its own container through the engine
  it already uses (`docker inspect` / `podman inspect` of the container it finds in `/proc/self/mountinfo`):
  name, image, network, restart policy, `--gpus` from the GPU requests, devices, `--group-add` ids, mounts
  (including the image's unnamed state volume, by name), the variables given with `-e` (the image's own left
  out), extra arguments and a few other options; installed with install.sh, its systemd unit, program and
  agent.toml; otherwise its checkout. It never reports the join token, its credential, or a variable whose
  name or value looks like a secret (named only), and nothing about a container that is not the agent image.
  The machine's page (admins, `GET /api/machines/{id}/agent-update`) shows **Update the agent**: for Docker,
  `docker pull` of the server's agent image, `docker rm -f` and the same `docker run` on it; for a machine that
  gets its files through the server, `docker save … | ssh … docker load` first (offered to the others too);
  for install.sh, the one-line install without a join token; for a checkout, `git checkout` and `uv sync`.
  Every reported value is checked again and shell-quoted; a secret variable is passed as `-e NAME="$NAME"`
  with a note to export it. An agent before 1.4.2 says that it does not report this, with the guide. Stored in
  the machine's existing `runtime_info` (key `install`), never shown in the machine list. No migration.

- **An agent behind the server says so** (#122). The Machines tiles and the machine's page show *agent 1.4.0,
  server 1.4.2: update*, opening the update command; also for an agent of the server's version that lacks a
  feature such an agent declares (built from older code). The machine list carries `agent_behind` and
  `server_version`; **Setup health**'s older-agent finding (V21) covers the missing features too and opens the
  machine's update command.

- **Remove engine images a machine no longer uses** (#123). A machine's page lists its **Engine images**: each image
  a recipe names, as its agent lists it now (a pinned image recognised by its recorded ids, a tag-only one by its
  tag), with its size, the recipes that name it and the deployments on that machine that use it, and the free space
  where the engine keeps its images when the agent can see it (`GET /api/machines/{id}/engine-images`, everyone
  signed in). The engine's other images are only counted. **Remove** (admins) asks in the row, then the agent runs
  `docker rmi` / `podman rmi` without `-f` (`POST /api/machines/{id}/engine-images/remove`, new agent feature
  `image_remove`: `image_remove` / `image_removed`); the console says how much was freed. Refused, with the reason,
  while a deployment there uses the image (409 `image_in_use`, naming it), for the image the agent runs from
  (`agent_image`, which a 1.4.2 agent now reports in `image_listed`), while any container of the engine uses it (the
  agent checks, naming the container), and never offered for an image no recipe names (`not_an_engine_image`). The
  agent removes only an image of its own listing, by its id (by its own tags when it has several). An older agent
  lists the images and says to update it. Audited as `node.image_removed`.

- **`scripts/accept_all.py` checks relaying, image upload and image copy** (#126): two new groups after `vision`.
  `relay`: on the CPU machine (`--relay-machine`) with its `fetch_via` set to `server`, **Download to…** of a 26 MB
  GGUF (`ggml-org/tiny-llamas`, `stories15M-q8_0.gguf`, model only) must end `done` via `server`, with the file at
  its size in the machine's model cache; then on a second machine (`--relay-second-machine`, default the second CPU
  machine, else the GPU machine) the same download must come from the first machine's cache (via `machine`, the
  source named, and the dialog naming it first). `images`: on a machine with a container engine (`--engine-machine`,
  default the GPU machine), its engine-image listing; an image file the script builds itself (a few KB, one layer,
  no Docker needed where it runs) uploaded and loaded (no recipe match, audited, only counted on the machine page,
  Remove refused as `not_an_engine_image`); copied to a second machine that loads images
  (`--second-engine-machine`; same content, audited); then removed with **Remove engine image**, for which a custom
  recipe names it for a few seconds (Forgeyard removes only images a recipe names). Everything is put back at the
  end, also after a failure: both machines' `fetch_via`, the model in their caches (and the part file of a download
  it broke off, unless the machine already had partial downloads: those are not the run's to delete, and the report
  says so), the image and the recipe (an agent older than 1.4.2 cannot remove it: the report says it stays). Without the machines or agent features they
  need, the checks are skipped with the reason.

### Changed

- **The guide walks through a machine without internet access in one place** (#129): the new how-to section
  *Run a machine without internet access* (en and zh-TW) goes from joining such a machine (only the server
  to reach; the port range through a firewall or an SSH tunnel, counted by placement) through its
  **Internet access for downloads**, models (through the server, from the internet or from another machine's
  cache, and where the progress says which), engine images (pinned ones through the server, the vision image
  too; tag-only ones uploaded or copied; removing old ones) and updating its agent (the carry command), to the
  troubleshooting it may need. The guide's index, Concepts, the related how-to sections and Troubleshooting
  link to it. Also fixed on the way: the relay section no longer says the vision image is tag only (pinned
  since 1.4.1); the offline AMD image-generation note says the image and the model come through the server
  with a 1.4 agent; the loaded-image check names its version (1.3) instead of "this release"; Troubleshooting
  explains the relay's *cut short* log line and offers copying a tag-only image; the guide index's How-to
  summary no longer lists services and tasks (gone from the console in 1.4) and names the 1.4 sections.

- **Copy an image lists engine images first** (#124). The **Copy from another machine** dialog shows the images a
  recipe names, and only those until **Show all images** is ticked (on a shared machine the other images are other
  people's).

- Placement counts a machine's free host ports (#125). The agent reports its port range
  (`FORGEYARD_PORT_RANGE`) in its hello (`runtime_info.ports`; older servers drop it), and the server counts
  the ports its replicas hold there: one per published port, two behind the agent's key guard (every model
  replica, an app exposed at `/x/`). A machine without enough free ports is skipped like one without memory,
  and the plan says why (*no free port: 3 of 3 in use (host ports 33000-33002)*); a replica with nowhere
  else to go waits unplaced with that reason instead of restarting in backoff on the machine. A replica the
  agent reports with *no free host port left* is taken off the machine when the server's count agrees.
  Agents older than 1.4.2 report no range and are not counted, as before. `forgeyard agent runtimes` shows
  the range. No setting and no migration.

- **A wrong Docker Hub secret shows up before a release, not after the tag** (#128). 1.4.0's publish failed
  half-way on *unauthorized: incorrect username or password*. A new workflow, *Docker Hub login*
  (`.github/workflows/dockerhub-login.yml`), runs on every push to `dev` and `main` (and by hand): with the
  secrets set it logs in to Docker Hub with the same pinned action as the publish workflow, asks Docker Hub's
  token service whether the token may push to `forgeyard`, `forgeyard-agent` and `forgeyard-vision`
  (`scripts/dockerhub_check.py`: a read-only token or another account's is granted pull only), pushes
  nothing and logs out; without them it warns *Docker Hub secrets not set: a release would not push images*
  and stays green. It is not a required check (it does not run on pull requests). CONTRIBUTING.md ›
  Releasing and docs/development.md: before tagging, its latest run on `main` must be green, and how to fix
  it when it is not.

### Fixed

- A relay whose source breaks off mid-file reads as such in the server's log (#130). The server writes one
  warning naming the file, the machine, the source (a host on the internet, or `machine <name>`) and the bytes
  sent (*Relay of acme/x@1a2b3c4d5e6f/model.gguf to gpu-02 cut short: the source broke off (…); 104857600 of
  2147483648 bytes sent from huggingface.co in 12.3 s.*), in place of uvicorn's *Exception in ASGI
  application … Response content shorter than Content-Length*, which read like a server bug. The answer still
  ends short of its Content-Length (the connection closes), so the agent asks for the rest again as before;
  only uvicorn's record of such an answer is dropped, every other one of its errors is kept.


## [1.4.1] — 2026-11-17

A patch release for machines without internet. A machine that gets its files through the server now gets a
model file from another machine that already has it in its cache, still through the server, before the
internet (#116); an admin can copy an engine image from one machine to another (#117). The vision image is
pinned by digest like every other engine, so a machine without registry access gets it through the server
(#115), and a fully named Docker Hub image (`docker.io/<org>/<name>`) can be relayed and pinned
(`split_image`). Test IDs are unique across the project (#114). No setting and no migration; rebuild the
agent images to get the new agent features (`relay_source`, `image_save`).

### Added

- **A model file from another machine, through the server** (#104, part 1). A machine that gets its files
  through the server (**Always through the server**, or **Auto** after the source could not be reached) now
  gets a model file from another machine that already has it in its cache before the internet. The source
  agent sends it outbound to its own server (agent feature `relay_source`: the server asks with `relay_send`
  over the WebSocket, the agent POSTs the bytes to `/agent/v1/relay-send/<ticket>` and answers `relay_sent`),
  and the server pipes it into the unchanged relay GET of the machine that asked, storing nothing: no agent
  opens a port, and the machine that asks needs only a 1.4 agent. The file is named to the source by the
  digest the server holds (the SHA-256 or git blob id of a Hugging Face file, the recorded SHA-256 of a URL
  model) and looked up only among what that agent found on its own disk; the source holds the model's lock
  while it sends, so Remove waits. The server picks a machine listing the GGUF file itself, then the one with
  fewer sends, then the latest heartbeat; one that does not have the file, already sends two or does not start
  within 10 seconds is skipped for the next, then the internet is used, before the first byte. The server
  hashes a whole file on its way and holds back the last piece until it matches: a machine whose copy does not
  match is not asked for that file for an hour, the audit log names it (`node.relay_copy_refused`), and the
  file starts over from elsewhere. `Range` resumes, the relay's cancel and limits apply, plus two sends at a
  time per source. Progress says *via the server, from <machine>*, a download's `via` is `machine` with its
  `source`, and **Download to…** names the machine that would send it. No setting and no migration. Engine
  archives keep coming from the internet through the server.
- **Copy an image from another machine** (#104, part 2). On a machine's page, **Engine images → Copy from another
  machine** (admins): pick a machine and one of the images its agent lists (`GET /api/machines/{id}/images`), and
  **Copy** (`POST /api/machines/{id}/images/copy`). The source agent (new feature `image_save`) saves the image
  whose id was asked for, one of its own, under its own tags, and POSTs the `docker save` stream, chunked, to
  `/agent/v1/image-send/<ticket>`; the server pipes it into the target's image upload (`image_load`, unchanged),
  keeping nothing. The answer says what was loaded, which recipe's image it is, and whether it is the image the
  source has (by content id). A save that breaks off never ends the target's stream cleanly, so nothing is loaded.
  The upload's limits apply, plus one copy at a time per source. Audited as `node.image_copied`. Never automatic:
  a tag-only image is trusted as the source machine has it.

### Changed

- **The vision image is pinned by digest, like every other engine** (#113). The built-in `vision` recipe
  names `docker.io/tonyhuang1101/forgeyard-vision:1.4.0@sha256:ab60eb21…` (CPU, linux/amd64 and arm64) and
  `…:1.4.0-cuda@sha256:77344971…` (NVIDIA, linux/amd64) instead of the image of the server's version
  (`forgeyard_image`), and `images.lock.json` records their ids (`scripts/pin_images.py`). So a copy
  loaded with `docker load` is checked by its ids, a machine without registry access gets the image
  through the server (#102), and a server upgrade alone no longer changes the image vision models run:
  after a release that changes `images/vision`, a small PR moves the pin (docs/development.md, *Pinned
  engine images*; CONTRIBUTING.md, *Releasing*). `forgeyard_image` still works in a custom recipe (a copy
  of 1.4.0's recipe), tag only, unchecked and not relayed.
- The ROADMAP's 1.4.1 row says what was decided: still through the server. Direct transfers between machines
  are in Later.
- The server accepts up to 32 features in an agent's hello (agents still send at most 16).

### Fixed

- An image named on Docker Hub in full (`docker.io/<org>/<name>:<tag>`) is read from Docker Hub's
  registry API (`registry-1.docker.io`) by the server's image relay and `scripts/pin_images.py`:
  `https://docker.io/v2/` is the website's redirect, so such a pinned image could not be relayed or pinned.

## [1.4.0] — 2026-11-17

Easier to see, and models on machines without internet. **Machines** are tiles, each with a page that
maps every card's memory to what holds it; **Serving** lists the running models by kind, and **Models**
is the library: Catalog, Engines (custom engines added and edited in the console) and Sources. Cloud
providers and cloud models are on **Cloud**, a deployment's cloud fallback is on its own page, and the
Playground has one model picker. Usage and cost are charted by day, week or month, and Usage's tables
stay short on a phone. Vision models (object detection, segmentation, depth) are a model kind of their
own at `/v1/vision/…`. **Download to…** puts a model and its engine on chosen machines before you deploy
it; a machine's page lists the models in its cache and removes them; a machine that cannot reach
Hugging Face, GitHub or a registry gets model files, engine archives and pinned engine images through
the server, which stores nothing, and admins can upload an image file to it. Placement avoids a machine
that could not fetch what a replica needs. Apps left the console, and their API, the templates and
`/x/` are deprecated (removed in 1.5). The API keys page folds revoked keys away, and revoked keys
leave the budgets. The settings deprecated in 1.3.1 are no longer read. Migration `0015`; rebuild the
agent images to get the new agent features.

### Added

- **Vision models under Models: object detection, segmentation and depth** (#86, part 1: the engine and
  the API). They are model kinds of their own (tasks `detect`, `segment`, `depth`), added from Hugging
  Face and deployed like any other model.
  - The catalog recognises them from `config.json`: an `…ForObjectDetection` architecture (RT-DETR,
    D-FINE, DETR without a timm backbone…), SAM 2 / 2.1, or an `…ForDepthEstimation` one (Depth
    Anything, DPT…); the search's tasks ask Hugging Face for object-detection, mask-generation and
    depth-estimation models, and a result shows its licence. **Permissive licences only** (Apache-2.0,
    MIT, BSD), as the 1.3 templates: another licence, or none, is 422 `not_a_vision_model` when it is
    added, and so is a model of another task or a DETR on a timm backbone.
  - A built-in recipe `vision` runs Forgeyard's own vision server (`images/vision`), now able to load the
    model from the machine's model cache (`--model`), so the cache page, offline machines (and *Download
    to…*, #35) work as for other models: the CUDA build on NVIDIA (7.5+, driver 580+, a shared card), the
    CPU build elsewhere. Its image is named by the server's version (`forgeyard_image`), not pinned by
    digest: it is built with the same release. The server asks for the replica's key
    (`VISION_API_KEY`) on every path but `/health`, behind the agent's key guard.
  - Estimate: the files plus 1 GiB on a GPU, 1.25 GiB of RAM on a CPU (measured: 0.66 to 1.12 GiB peak).
  - The gateway answers `POST /v1/vision/detect`, `/v1/vision/segment` and `/v1/vision/depth` by model
    name: multipart (`model`, an `image` file, the options) or JSON (`image` in base64), only `model`
    changed, the vision server's JSON passed back. API keys, their model lists and rpm apply; no cloud.
    Usage counts one image, its kilopixels and the replica's busy time (the existing `images`,
    `kilopixels` and `busy_ms` units: no migration). A model of another task is 400 `wrong_endpoint`;
    no image 400 `missing_image`.
  - **Try it** on a deployment sends a test image (the box around its red square for SAM 2); the
    Playground's options list the vision models, and the console reaches them at
    `/api/playground/vision/<task>`.
  - The three models of the 1.3 templates are recommended (group *Object detection, segmentation and
    depth*), at the same pinned revisions, on the CPU by default.
  - `scripts/accept_vision.py` and a `vision` group in `scripts/accept_all.py` check them on real
    machines. Apps made from the templates keep running as they are.
- **Vision models in the console** (#86, part 2). **Serving** groups detection,
  segmentation and depth in one **Vision** section, each row with its task and `/v1/vision/…` path;
  the **Catalog** shows a vision model's architecture and classes, a search result its licence, and
  says before adding why a vision model cannot be added (another task, a licence that is not
  permissive, a timm backbone), with **Add** disabled. The Playground's vision panel sends a vision
  deployment the picture as you (picked in the Playground's one model picker, #100). **Try it** on a vision deployment sends the test image. The example calls (Get
  started, API keys, a deployment's page) are curl and httpx with the image as a file field.

- **Download to…: a model, and its engine, on chosen machines before you deploy it** (part of #35).
  From **Models → Catalog** (a model's row) or a machine's page (**Download a model here…**), pick the
  machines: each says whether it fits (what it downloads, the free disk, the engine), is already there,
  is offline, has an agent too old for it, or lacks the disk. **Also the engine** (on by default)
  fetches, for the chosen recipe, what that machine would run: the engine archive of a process variant,
  or the image of a container variant with the 1.3.1 pull progress. Nothing is started.
  - Progress shows under the model's row and on each machine's page, with the words and bar of a
    deployment's download; **Cancel** stops it at once on the agent and keeps what is on disk, so asking
    again resumes. A download on a machine that goes offline goes on when its agent is back. Once done,
    the machine lists the model in its cache and placement prefers it (#71).
  - Admins and operators start and cancel (D9), audited as `model.download_requested` and
    `model.download_cancelled`. API: `GET /api/downloads/targets`, `POST /api/downloads`,
    `GET /api/downloads`, `POST /api/downloads/{id}/cancel`.
  - **URL models are checked (D8):** a single GGUF file from a URL has no published checksum, so the
    SHA-256 the agent computes after its first complete download is recorded in the catalog entry
    (`meta.files[0].sha256`, with the machine and time; audited as `model.checksum_recorded`), and
    every later download must match it.
  - **Internet access per machine** (`nodes.fetch_via`: `auto`, `server`, `direct`; admins only,
    `PUT /api/machines/{id}/fetch-via`, audited as `node.fetch_via_changed`), used by the relay through
    the server (below).
  - Agent protocol feature `prefetch`: `desired.downloads` beside the replicas, `status.downloads` back.
    The agent uses the code a replica's download uses (locks, resume, checksums, cancel) and runs at most
    two at a time. Agents before 1.4 are listed as "update the agent" (rebuild the agent image); an agent
    that comes back without the feature fails what it was asked, saying so.
  - Migration `0015`: table `model_downloads` (what, where, state, progress, who asked, when, why it
    failed), and `nodes.fetch_via`, `auto` for every machine. Finished downloads are kept 30 days, at
    most 20 per machine. The downgrade drops both.
- **Downloads through the server for machines that cannot reach the source** (part of #35, D1/D3). A
  machine with no internet access of its own (one behind an SSH tunnel) gets model files and
  engine archives **through the server**, which fetches them and passes the bytes on, storing nothing.
  The agent asks the way it already talks to the server: outbound HTTPS with its pinned CA and machine
  credential, so the tunnel that carries its connection carries this too.
  - **Internet access for downloads** on the machine's page (admins) now acts: **Auto** (the default)
    downloads directly and switches to the server after a network failure reaching the source (the
    name does not resolve, the connection is refused, reset or times out, the network is unreachable;
    never an HTTP error or a checksum), remembering the host for an hour; **Always through the server**
    never tries directly; **Direct only** never relays.
  - `GET /agent/v1/relay/{replica|download}/{id}/model[/{file}]` and `…/engine`: served only for what
    that machine's current desired state names (a replica placed there and wanted running, or a
    download to it under way), from the source URL the server builds from the catalog entry or recipe,
    with the server's (or the deployment's) Hugging Face token and its own model-source rules. `Range`
    is passed through, the body streamed in 1 MiB chunks with backpressure; a relay that is no longer
    wanted (download cancelled, deployment removed, machine revoked or set to Direct only) is closed
    within 2 s. Two relays per machine and four in all (429 with `Retry-After` beyond). One log line per
    file: what, to which machine, how much, how fast, how it ended.
  - The agent keeps its own resume, retries, cancel, progress and checks: a relayed file that fails its
    SHA-256 (or git blob id, or the engine's pinned SHA-256) is refused and deleted. The Hugging Face
    token is never sent to a machine set to Always through the server; nothing but `Range` goes from the
    agent to the relay.
  - Progress says **via the server** (deployment page, Library, machine page; `download.via` and the
    download's `via`). The Download to… dialog says *via the server* for such a machine.
  - Placement (#71): a machine whose agent relays and whose setting is not Direct only is no longer
    avoided for the model or the engine archive of a host it could not reach; the deployment's page says
    *… could not reach huggingface.co just now; the model comes through the server*. Engine images are
    not relayed yet (the next #35 change) and still count against it.
  - Agent protocol feature `relay`: listed by both sides; model and engine blocks carry `relay: {path,
    mode}`. Older agents are never sent it and download directly as before. Rebuild the agent image.
- **Engine images through the server, and image uploads** (part of #35, D4). A machine that cannot reach
  the registry gets a **pinned** engine image through the server too, layer by layer, the way it gets
  model files; and an admin can upload any image file to a machine from its page.
  - `GET /agent/v1/relay/{replica|download}/{id}/image/manifest` and `…/image/blobs/{digest}`: the
    manifest recorded for the machine's platform in `forgeyard/recipes/images.lock.json` (fetched by that
    digest, refused unless its bytes hash to it and it names the recorded config), and its config and
    layers by digest, never a digest the manifest does not name. From the registry's API with an
    anonymous pull token (Docker Hub, GHCR, quay.io), the server's egress rules, `Range` passed through,
    the token dropped at the CDN redirect; a whole blob is hashed on the way and its last piece held back
    unless it matches. Images named by a tag only are refused (*upload it instead*), and so is a machine
    whose architecture the image has no build for. The same desired-state rule, limits and log lines as
    model files.
  - The agent pulls first (**Auto**) and switches to the server when the pull cannot reach the registry
    (remembering the registry for an hour), or goes straight to the server (**Always through the
    server**). It checks the manifest against the recorded digests, every blob against its digest (a
    break resumes the layer from what is on disk, under `.partial/image-…` in the model cache), the
    config's content id and architecture, then streams an archive both Docker stores and Podman load (an
    OCI image layout plus the classic `manifest.json`, layers as the registry serves them) into `docker
    load` / `podman load`, tags it with the recipe's tag, runs it only when the #10 id check recognises it,
    and deletes the pieces. Progress: *Pulling the image via the server: 120 MiB of 300 MiB, 3 of 7
    layers*, then *loading it*.
  - Placement (#71): a machine whose agent relays images is no longer avoided for a pinned image's
    registry it could not reach (*… could not reach ghcr.io (for the engine image) just now; the engine
    image comes through the server*). A tag-only image still counts against it.
  - **Engine images** on a machine's page, with **Upload an image** (admins): a `docker save` file,
    gzip-compressed or not, sent with progress through the server, which keeps only a small buffer, into
    the agent's `docker load` / `podman load` as it arrives (a file that breaks off is never loaded). The
    dialog lists what was loaded and which recipe's image it is: checked by its recorded ids, named like a
    tag-only recipe image, or neither. `POST /api/machines/{id}/images`; one upload per machine and two in
    all; `IMAGE_UPLOAD_MAX_GB` (64); audited as `node.image_uploaded`.
  - Agent protocol features `relay_images` and `image_load` (listed by both sides; `image_load` /
    `image_loaded` messages). Older agents pull directly and cannot take uploads, and the machine's page
    says to update them. Rebuild the agent image.
  - The registry client that `scripts/pin_images.py` names images with moved into the package
    (`forgeyard/workloads/registry.py`).
- **Usage and cost over time** (#33). Both Usage tabs have a line chart (**Over time**, **Cost over
  time**): per day (30 days), week (13 weeks, from Monday) or month (12 months), UTC, in total or one
  line per key, model, provider or person (admins, with **Everyone**). The Requests tab charts
  requests, tokens (in + out, in, out) or errors, and each unit of the newer model kinds once some
  was counted (media items, characters, images, audio and video length, busy time, workload bytes);
  the Cost tab charts cost in US dollars. The five largest lines are drawn by name and the rest
  added up as *Other*; groups with none are left out. A line keeps its colour when another metric
  re-ranks the lines. Hover or the arrow keys read a period's values aloud and in a tooltip, the
  legend gives each line's total, and **Show the numbers** lists them as a table. The latest period,
  still going on, is drawn dashed.
  - `GET /api/usage/series?step=day|week|month&periods=N&split=none|key|model|provider|user&metric=…`
    sums the same daily usage rows as the tables, so no data changes: at most 366 days, 104 weeks or
    36 months. Whose usage follows `GET /api/usage`: your own, everyone's for admins with
    `everyone=true`.
- **A machine's page lists the models in its cache, with their sizes, and removes them** (part of
  #35). **Models in cache** shows each Hugging Face revision (and each GGUF file of a revision with
  several), single-file models from a URL and engine archives, with their sizes, the catalog models
  they are and the deployments there that use them; how much the cache takes on its disk and what is
  free; and the partial downloads.
  - **Remove** (admins and operators) deletes one like `hf cache rm`: the revision's links, its
    marker and refs, and only the blobs no other revision links to. **Remove partial downloads**
    deletes what unfinished downloads left. Each is audited as `model.cache_removed`, with the bytes
    freed.
  - Refused while a deployment on that machine uses it (409 `model_in_use`, naming it): the server
    checks, and the agent checks again before it deletes anything. Never while a download of the
    same repository (or, for partial downloads, any download) runs there: a download holds a shared
    lock that the removal takes exclusively, without waiting.
  - The agent only looks up the key among the models it found on its own disk; no path is ever made
    from what the server sends.
  - API: `GET /api/machines/{id}/cache`, `POST …/cache/remove` and `POST …/cache/remove-partial`.
    The machine list no longer carries the per-model detail.
  - Agent protocol feature `cache_admin` (`cache_remove`, `cache_prune`, `cache_removed`), and
    `model_cache` gains `models`, `engines_detail`, `used_bytes`, `partial_bytes`, `partial_files`
    (kept within 192 KiB, the largest models first). Agents before 1.4 are listed without sizes and
    without Remove; update them (rebuild the agent image) to remove models. No migration.
- **Placement knows what a machine can fetch** (#56). Among the machines that fit, a machine that
  could not reach a source a replica would download from there in the last hour (the model's host,
  the engine archive's, the image registry) comes last; then replicas spread over machines; then a
  machine that already has the model in its cache, then one that also has the engine archive or
  image; then binpack. The model cache used to count only on a tie.
  - A download that could not reach its source (DNS, connection refused or timed out, network
    unreachable) is remembered per machine and host for an hour, in memory. HTTP errors, a refused
    token, checksums and a full disk are not counted.
  - A replica in backoff because of such a failure is placed again on another machine that fits;
    a pinned deployment's replica stays and says why. On one machine, a later recipe variant that
    needs no such fetch (the process engine when ghcr.io is unreachable) is chosen over the first.
  - The deployment's and workload's pages say why a replica is where it is: *cpu-01 could not reach
    huggingface.co; placed on cpu-02 instead*. The API gives it as the replica's `placement_note`,
    and the placement preview gives `needs` and `unreachable` per machine.
  - Agents list the engine archives they unpacked (`model_cache.engines`); an engine image or
    archive also counts as on a machine once a replica started from it there. Older agents work
    as before.
- **A model workload names the deployment that created it** (part of #36): `GET /api/workloads`
  gives `deployment: {id, name, gpus}`. In the console a model is seen under Serving only (#81, #92).
- **Machines and the models' pages redesigned** (#34, #92). **Machines** is one tile per machine with a mark for its
  kind (NVIDIA GPU, AMD GPU, AMD APU, CPU only), its cards as slots filled from the bottom (what
  Forgeyard reserved, other use, free), free memory, how many models and apps run there
  and their names, heartbeat and agent version, under a count of machines per kind. A machine has
  its own page (`/machines/<id>`): a memory map that splits each card by what holds it, named and
  with what it reserved; what runs there, with **Deploy here**; GPU access
  and runtimes; the agent's details; **Revoke** and **Remove**; and only that machine's setup-health
  findings. **Serving** groups deployments by kind (chat, multimodal chat, embeddings,
  rerank, speech to text, text to speech, images, video, vision), each with its icon, a line on what it does
  and its path at `/v1`; a row says where the deployment runs (machine and cards), its memory and its
  state, and any download, wait or placement note. `GET /api/deployments` gives the model's
  `modalities`, so a chat model that reads images is listed as multimodal chat.

### Changed

- **One thing in one place: Serving runs the models, Models is the library, cloud settings are on
  Cloud** (#34, #36, #81, #92; apps left the console, #88). The console only; the API and the data are unchanged.
  - **Serving** (`/serving`) is a page of its own: the models running now, grouped by kind (the
    Deployments list of Models before), with **Deploy a model** (`/serving/deploy`). A deployment's
    page is `/serving/<id>` and it is changed at `/serving/<id>/edit`.
  - **Models** is the model library only, with three tabs: **Catalog** (the default: the models you
    can deploy, adding from the recommended list, a Hugging Face search or a source, *Download to…*,
    Deploy), **Engines** (the recipes: vLLM, llama.cpp, sd.cpp, speaches, vLLM-Omni, vision, their
    per-hardware variants and custom ones) and **Sources** (admins only: GGUF URL hosts, `local://`
    directories, the Hugging Face token). The console says *engine*; the API and the recipe files keep
    *recipe* (`/api/recipes`). An engine's card is short: its version, what it is, the hardware it runs
    on (NVIDIA, AMD, CPU, *shares a GPU*) and what it serves; the variants, images, requirements and
    offline commands are behind **Details**. Admins **Add a custom engine** (its recipe YAML, optionally
    started from a copy of a built-in engine under a free name, the server's refusal shown at the
    field) and **Edit** or **Delete** a custom one (`PUT` / `DELETE /api/recipes/<name>`; refused while
    a deployment uses it). A catalog row's source is short (the repository and, for a GGUF file, its
    quantisation such as `Q4_K_M`; a URL's host and file; a directory's name), the full source and
    revision in its tooltip, and its actions are stacked so none is clipped. The *Routes and cloud* tab of 1.3 is gone: most of its routes only
    repeated a deployment.
  - **A deployment's page holds its cloud fallback**: the tiers and the spill rules that were
    *Routing and cloud spill*, edited in place by admins and read-only for everyone else, plus the
    other names it also answers as. In the Serving list, a deployment with a cloud tier shows
    *→ <provider>*.
  - **Providers is now Cloud** (`/cloud`), with two tabs: **Providers**, and **Cloud models**, the
    names an admin made for a provider's model (*New cloud model*). A name an admin made for
    deployments only (several behind one name, or one under a second name) is listed there too, under
    *Other names for deployments*. A cloud model's page is `/cloud/models/<id>`, a provider's
    `/cloud/providers/<id>`.
  - **A model is seen under Serving only**: its deployment's page has its replicas, output and events,
    and no longer says *Runs as workload X*; an old link to a model's workload page opens the
    deployment. **Machines** still shows everything that holds a card: its tiles, memory map and
    *Running here* name models (linked to the deployment) and apps (named, not linked: #88).
  - **The Playground has one model picker and no tabs** (#100). The ready models (as before: a ready
    replica, or a cloud model the person may use) are listed grouped by kind with Serving's labels and
    icons (Chat, Multimodal chat, Embeddings, Rerank, Speech to text, Text to speech, Images, Video,
    Vision), each with its task (vision) or *local, then cloud* / *cloud only*; models with no ready
    replica are no longer listed. Picking one opens its panel, and the address keeps it
    (`/playground?model=<name>`, without a step in the history). The **Vision** tab is gone: its address
    `/playground?tab=vision` opens the first ready vision model, or the picker when there is none. With
    nothing ready, the page says so, names how many deployments are not ready (linking Serving), and
    sends admins and operators to **Models → Catalog**. The playground's own API is unchanged.
  - The menu is Machines, Serving, Models, Cloud (admins), Playground, API keys, Usage, Users and Audit
    log (admins), and the pages are numbered 01 to 09 in that order. "Route" and "workload" left the
    console's navigation.
  - 1.3's links open the new places, without a step in the history: `/models/deployments/<id>` (and
    `/edit`, keeping `#cloud-fallback`), `/models/deploy` (keeping `?model=` and `?machine=`),
    `/deployments`, `/models?tab=deployments` and `?tab=routes` (Serving), `?tab=catalog` (the
    Catalog), `/models/routes/<id>`, `/providers` and `/providers/<id>`, and `/workloads…` (a model's
    workload: its deployment; anything else: Machines). Setup-health findings
    link to Serving, a deployment's page or its cloud fallback, **Models → Sources** (the Hugging Face
    token, settings still read from `.env`), a cloud model or `/cloud/providers/<id>`, and show on those
    pages; Get started's steps open the Catalog and **Serving → Deploy a model**.
- **A deployment's workload is stopped, started and deleted only through its deployment** (#36):
  `POST /api/workloads/<id>/stop`, `…/start` and `DELETE /api/workloads/<id>` answer `409
  managed_by_deployment` (naming the deployment) for a model deployment's workload, which the console
  shows only as its deployment. Deleting the workload used to delete the deployment and its route with it;
  stopping it left the deployment's page out of step.
- **Revoked keys leave the budget lists and alerts** (part of #36): Usage → Cost (*Budgets this
  month*), the API keys page's budget meter and warnings, `GET /api/budgets`, and the 80% / 100%
  alerts of a key revoked before its alert was written. What a revoked key spent still counts in its
  person's and its provider's budgets.
- **API keys: revoked keys folded away, shorter rows** (#105). On a server with 172 keys, 163 of them
  revoked, the page was about 19,000 px tall on a desktop and 75,000 px on a phone. UI only; the API
  is unchanged.
  - The list shows the keys that still work. Revoked and expired keys are folded away under one row,
    **Show N revoked keys** (or *expired*, or *revoked or expired*), which opens them below the active
    ones and folds them again (**Hide revoked keys**). The same in *Mine* and *Everyone's*; switching
    between the two folds them again. When every key is revoked, the page says there are no active
    keys and still offers the row. Usage and the audit log still name them.
  - *Limits* reads short: only the limits that are set ("3 requests/min", "10k tokens/min"), or
    *No limits*; the exact values are in its tooltip, and a lock stays next to its limit.
  - Phones: every value of a key stays in its value column (the token limit, the key's prefix and a
    revoked key's "by …" used to wrap under the labels), and a revoked key's card has no empty action
    strip.
  - Machines: the summary above the tiles counts machines, not cards: *1 NVIDIA machine*, *1 AMD
    machine*, *2 CPU-only machines* (*AMD GPU* and *AMD APU* when a server has both).

### Deprecated

- **Apps: their API, the templates and `/x/`** (#88), removed in 1.5 (#89) with a migration that removes
  the apps left. Forgeyard is about running and managing models; an app (a workload that is not a
  model's) drifts from that. Until 1.5 they keep working, and say so:
  - the apps part of `/api/workloads` (create; read, expose, stop, start, delete and the logs of an app;
    the list while it holds an app), `GET /api/workloads/templates`, `/x/<name>/…` and the console's
    `POST /api/playground/vision/<name>/<task>` answer with `Deprecation: @1794787200` (RFC 9745) and
    `Link: </guide/en/reference#apps-deprecated>; rel="deprecation"`, errors included; no `Sunset` yet;
  - the server log warns once an hour at most per kind (apps, templates, `/x/`), naming the request;
  - **Setup health** warns (`apps-deprecated`) while any app exists, naming them.

  A key's `workloads` and `workload_list` settings stay in the API until 1.5. A model deployment's
  workload is not deprecated: it is how models run (fine-tuning in 1.9 will run the same way). Use a
  model deployment instead; a model no built-in engine runs gets a custom engine (**Models → Engines**).

### Removed

- **Apps in the console** (#88). The Apps pages (`/apps`, an app's page, New app and its templates), a
  key's **Apps at /x/** setting on API keys, and the exposed vision apps in **Playground → Vision**
  (vision models replace them, #86) are gone. `/apps…` and 1.3's `/workloads…` open a model's
  deployment, or Machines. **Machines** still names an app that holds a card (not linked), so a card in
  use is never shown free. `GET /api/keys` no longer lists the apps a key could name (`workloads`), and
  `GET /api/playground/vision/options` no longer lists the exposed vision apps (`workloads`).
- **The seven settings deprecated in 1.3.1 are no longer read** (#78): `SECRET_KEY_FILE`,
  `AGENT_HEARTBEAT_SECONDS`, `FORGEYARD_SETUP_TOKEN`, `USAGE_FLUSH_SECONDS`,
  `PROVIDER_COOLDOWN_SECONDS`, `PROVIDER_RETRY_AFTER_CAP` and `OPENROUTER_MODELS_URL`. The behaviour
  is the fixed one they already documented: the heartbeat is a third of `AGENT_OFFLINE_SECONDS` (at
  least 2 s), usage is written every 5 s, a failed provider target is tried last for 30 s (its
  `Retry-After` up to 5 min), a `Retry-After` up to 2 s is waited for once, prices come from
  OpenRouter's public list, the key file is `FORGEYARD_SECRET_KEY_FILE` and the setup token is the
  generated one.
  - One still set, in the environment or `.env`, is not ignored silently: the server logs
    *X is no longer read. X was removed in 1.4, so its value is ignored. Use Y instead …* at start,
    and Setup health lists it (`setting-removed`, which replaces `setting-deprecated`;
    `setup-token-left` is gone with its setting).
  - **Upgrade step:** rename `SECRET_KEY_FILE` to `FORGEYARD_SECRET_KEY_FILE`. Set alone to a key
    file other than `data/secret.key`, it now stops the start with a message that says so, and
    `secrets reset` refuses too, rather than the server looking for (or making) another key and
    calling the real one lost.

### Fixed

- **A pull that failed because the registry could not be reached is read as such, however long the engine's
  message.** Docker 29 puts the cause ("…: no such host") after the image reference twice over; the agent cut
  the message at 300 characters before reading it, so the cause was lost: the console never showed it and
  "Internet access: Auto" never switched to the server. Messages are kept whole until read, and the reason
  shown keeps their start and their end.
- **An error the agent did not expect while starting a replica is now that replica's reason** in the console
  ("the agent failed while starting it (…)"), followed by the usual backoff. It used to read "ended while the
  agent was not watching", with the cause only in the agent's log.
- **`agent init` and `install.sh` no longer write an invalid `agent.toml` when a tool's message has several
  lines.** A note in the file quoted, for example, `podman info`'s multi-line error on a host without a shared
  mount; its second line was not a comment, so the file was not valid TOML and the install stopped at
  "writing … agent.toml failed". Every note and header line is now folded into comment lines.
- **Stopping a replica's key guard no longer waits for a client that stopped reading.** Closing a guard
  (the agent stops, a replica is removed) used to close each stream gracefully, up to 2 s per side plus 5 s
  for the listener; it now aborts every open stream first, so it takes well under a second.
- **Usage's tables no longer go on for pages** (#82). With about 100 models the page was some 48,000
  px tall on a phone: every row wrapped its name over three or four lines and kept every column.
  - Every table on Usage (by model, key, person, day, source, local or cloud; on **Cost** by day,
    key, person, model, provider) lists its top 15 rows by the column it is sorted by, and adds up
    the rest in one last row, *N others* (latencies do not add up, so that row has none); **Show all
    N** lists every row. A column's heading sorts by it, again for the other way round. **Cost** is
    sorted by cost, a table by day starts with the latest day.
  - On a phone (760 px or less) each row is one line: the name, cut short with the whole name in its
    tooltip, and the number it is sorted by. Tapping it (or Enter) opens the other columns under it;
    **Sort by** chooses the order.
  - At desktop widths, a long name stays on one line (cut short, the whole name in its tooltip), and
    a table with more columns than fit scrolls sideways inside its frame instead of cutting off the
    last ones (Busy, Avg, p50 and p95, once images, video or workload traffic were counted).
  - With the data of a server with 88 models (Requests, by model, 7 days): 48,681 → 2,514 px tall at
    390 px, 7,561 → 2,075 px at 1,440 px; Cost by model 23,607 → 2,830 px at 390 px.
- **The catalog's Model column no longer collapses** to a few characters at desktop widths: the model
  library's table keeps its Model, Architecture and Recipes columns readable and fits at 1440 px.
- **A long command no longer fills the Workloads list on a phone**: at narrow widths it shows three lines
  and an ellipsis; the whole command is in its tooltip.
- **Tests that failed now and then on CI** wait for the state they need instead of a fixed time, or
  for the data a page fetches instead of reading it at once (image queue, video jobs, the route editor,
  Speak, a workload's output, and others found the same way). Test machines are heard from when made,
  so the liveness sweep no longer takes them offline in a slow test, and a killed process group is
  waited for until it is gone. `npm run test:jitter` runs the UI tests with every faked API answer
  late and out of order; docs/development.md says how to write tests that do not flake.

## [1.3.3] — 2026-11-15

The READMEs rewritten (what Forgeyard does, how to install it, a quick start), and the Python examples
and console snippets working with the current OpenAI SDK (3.51 and later).

### Changed

- **Both READMEs rewritten** (#32): badges (licence, CI, release, Docker Hub pulls), a one-line pitch,
  a console screenshot, the key features, installing the server and an agent, a quick start with the
  official OpenAI SDK, deployment options, the documentation, and the hardware and models tested
  (unchanged). The long status paragraph became a short "What's new in 1.3". The developer commands
  and the map of the code moved to `docs/development.md` and `docs/development.zh-TW.md`, linked from
  the READMEs and CONTRIBUTING.

### Fixed

- **The Python examples with the OpenAI SDK work with openai 3.51 and later.** That release builds the
  SDK on `httpx2` and no longer installs `httpx`, so `import httpx` in the quick start failed after a
  plain `pip install openai`. The quick start, the troubleshooting page, `docs/https-and-trust.md` and
  the design notes now pass `http_client=DefaultHttpxClient(verify=ca)`, the SDK's own client class,
  which every SDK version since 1.17 has. The console's own snippets (Playground → Code, and the
  *Trust this server* page) do the same; the rerank snippet, which calls `httpx` directly, says to
  `pip install httpx`.

## [1.3.2] — 2026-11-15

A dependency fix for the web build's lint tools: no change to the server, the agent or the console.

### Security

- **`minimatch` ≥ 11.0.1 in the web build's lint tools** (#31): versions 7 to 11.0.0 let an attacker who
  controls a glob pattern blow up memory and CPU. It came in only through eslint and typescript-eslint, which
  run at development time and are not part of the built console. eslint 10.15 uses minimatch 11;
  typescript-eslint 8.72 still asks for 10, so `web/package.json` overrides it to `^11.0.5` until it moves.
  `npm audit` reports 0 vulnerabilities.

## [1.3.1] — 2026-11-15

Change a deployment in place (GPU sharing, context, requests at once, the machine), and see what it
waits for: GPU sharing is pointed out when it would fit, a replica that its machine never picks up
says so, and pulling an engine image shows its progress like a model download, failing only when it
stops making progress. Removing a deployment stops its pull or download at once and says it was
cancelled. Simpler settings: one cloud policy, one server-wide Hugging Face token, agent defaults
that match the installer, and the settings removed in 1.4 deprecated. Also llama.cpp 1.0.0 in every
variant of the `llama-cpp` recipe, with an optional FP8 KV cache.

### Added

- **FP8 KV cache on llama.cpp** (#48): the `llama-cpp` recipe's *KV cache type* (`kv_cache`, under
  **Advanced**, default `f16`) can be `f8_e4m3`, llama.cpp 1.0.0's FP8 cache (`-ctk f8_e4m3 -ctv
  f8_e4m3`, K and V both). The estimate follows it: 1 byte a value instead of 2 (`… x 1 B (f8_e4m3)`),
  so Qwen3-4B at a context of 8,192 needs 576 MiB less a concurrent request (1.125 GiB of KV cache
  becomes 0.5625). The estimate also knows llama.cpp's other cache types for custom recipes (`q8_0` is
  34 bytes for 32 values, …) and refuses a type it does not know rather than guessing. Measured on the
  CPU process variant with Qwen3-1.7B Q4_K_M, a context of 8,192 and 8 threads: peak RSS 2.81 GiB in
  f16 and 2.35 GiB in FP8 (0.46 GiB less; the estimate says 0.44), but generation at 30 tokens/s
  instead of 42. `f16` passes no flag, so every existing deployment runs as before.
- **A recipe variant can refuse parameter values** (`unsupported: {kv_cache: [f8_e4m3]}`): a deployment
  with one of them is never placed on that variant, and the placement says why (`vulkan: kv_cache
  f8_e4m3 is not available on this variant`). The built-in `vulkan` variant refuses FP8: llama.cpp 1.0.0
  has no FP8 code for Vulkan, and llama-server aborted at startup with it (`cannot run the operation
  (SET_ROWS)`, the release's Vulkan build on Mesa's lavapipe). An FP8 deployment on an AMD APU is
  refused (409); a card the ROCm image is built for runs it on `rocm`.
- **Image pull progress** (#28). The agent pulls an engine image itself before `docker run`, through
  the engine's API on its socket (`POST /images/create`, Docker or Podman), and reports it like a model
  download: `pulling the image: 0.80 of 1.90 GiB (42%)`, each layer counted once ("Already exists"
  layers count as done), `3 of 7 layers` while some sizes are not known yet, `unpacking` at the end.
  The deployment and workload pages show a bar. Without the socket (a remote `DOCKER_HOST`, another
  Docker context) it pulls with the CLI, which reports layers only, and keeps the anonymous retry for a
  broken credential helper. A loaded image that matches its recorded ids (#10) is never pulled. A
  failed pull says which layer it was at and how far it got. `forgeyard agent runtimes` says which way
  the agent pulls.
- **`pull_stall_minutes`** (`FORGEYARD_PULL_STALL_MINUTES`, `--pull-stall-minutes`, default 5): an
  image pull fails when no new bytes arrive for that long (three times as long while it unpacks).
- **Change a deployment** (#26): **Edit** on a deployment's page, and `PATCH /api/deployments/{id}`
  for admins and operators. GPU sharing, GPUs per replica, context length, concurrency and the
  recipe's other parameters, the memory override, extra engine arguments, the number of replicas and
  the machine (*Automatic*, or *Pinned to* one machine) can be changed; the model, recipe and names
  stay. The new estimate and placement are checked before saving, with the same refusals as a deploy
  (409 `does_not_fit` unless `wait`), and `dry_run` shows the estimate, where each replica would go,
  what changes and what restarts without saving. Saving restarts the replicas on the new settings:
  several replicas one at a time (the next once the one before it is ready, so the model keeps
  answering; the page shows *updating: 1 of 2 on the new settings*), a single replica stopped and
  started again; changing only the number of replicas, or unpinning, restarts nothing. A stopped
  deployment is only saved. Audited as `deployment.changed`. A replica restarting on its own card
  counts its own memory there as free, so a bigger context that fits once it stops is accepted.
- **GPU sharing is pointed out when it would fit** (#27); chat recipes stay **Exclusive** by default.
  The deploy and edit pages say *This model needs X of a Y card; with Share VRAM the rest can hold
  other models. They will share compute.* when an exclusive model needs half its card or less, with a
  **Use Share VRAM** button; a refusal caused by exclusive cards when the memory is there says *fits if
  both share VRAM* and names the replica holding the card (`share_fits` per machine in the API); and
  Setup health has a note, `deployment-could-share`, for a running exclusive replica that reserves
  less than half of a card of 24 GiB or more.
- **A replica that no agent picks up says so** (#29): placed on a connected machine whose agent has
  not reported it for 2 minutes (after the placement or the agent's last connection), the deployment,
  workload and Models pages say *gpu-01's agent (1.2.0) has not taken this replica for 3 minutes;
  update the agent*, or, for an agent of the server's version, to restart it and look at its log
  (`not_picked_up` per replica in the API).

- **Simpler settings** (#30). One **Cloud policy** on **API keys** instead of two selects: *No cloud*,
  *People may opt in to spill*, *Spill by default*, *Cloud allowed*, or *Custom* (which shows the two
  selects). It stores the same two values as before. A pair that is no preset opens as *Custom*.
- **One Hugging Face token for the server** (#30): admins set it under **Models → Model sources**
  (`PUT`/`DELETE /api/hf-token`, audited as `hf_token.set` / `hf_token.cleared`). It is stored
  encrypted with the secret key like the other secrets and never returned, only whether it is set and
  its last four characters. Inspecting a Hugging Face model uses it, and the agent that downloads a
  Hugging Face model gets it with the download, unless the inspection or the deployment brings its
  own token. A deployment's own token stays an override under **Advanced**, and existing deployments
  keep theirs. It is never sent to an `https://` GGUF host. `secrets reset` drops it when the key is
  lost. Setup health: `gated-model-no-token` (V33).
- **Where a new provider is** (#30): *Outside your network (cloud)* is ticked from the kind and the
  base URL. OpenAI, Anthropic, Gemini, Azure and OpenRouter are outside. An OpenAI-compatible server
  is inside for a private address (RFC 1918, 100.64.0.0/10, loopback, link-local, IPv6 ULA) or a
  local name (a single label, `.local`, `.lan`, `.internal`, `.home.arpa`), outside for a public
  address, and otherwise judged by what its name resolves to on the server. When that cannot be told,
  it stays inside and the form says so. The form shows the reason and admins may change the tick;
  `POST /api/providers/where` gives it, and a provider created through the API without `external` gets
  it. Existing providers are untouched.
- **The deploy form's context length** shows *model max N · largest that fits here M* (#30), each a
  one-click value; the default context stays as it was. `context_hint` in
  `POST /api/deployments/estimate`.
- **Values from `.env` are marked** (#30): until an admin saves **Limits for keys**, **Cloud policy**
  or **Model sources**, those panels say which variables their values come from (`env_seeds` in the
  API).

### Changed

- **llama.cpp b12242 → 1.0.0** (#48) in every variant of the `llama-cpp` recipe: llama.cpp's first
  release with a semantic version (2026-11-13). Its tag is the commit of nightly build b12359, whose
  images and archives are the release's: the CUDA (still `server-cuda` = CUDA 12.8, driver ≥ 570),
  ROCm (7.2.1), Vulkan and CPU images are tagged `server-*-v1.0.0-b12359-b1b770d` and pinned by digest
  (their recorded ids are in `images.lock.json`), and the CPU process variant downloads
  `llama-b12359-bin-ubuntu-x64.tar.gz`, pinned by its SHA-256 (built on Ubuntu 22.04: glibc 2.34 and
  GLIBCXX_3.4.30 at most, as before, so it runs on Ubuntu 24.04 and Debian 13). The Dockerfiles are
  unchanged. Every flag Forgeyard passes is unchanged (checked against the release binary's
  `llama-server --help`, now a test fixture); the removed C API and `--defrag-thold` were never used.
  Text to speech keeps llama-server's own `/v1/audio/speech`, which it already used since b12242 (the
  release notes list it as new since 0.9.0): its request handling is the same at 1.0.0, which only adds
  the server-wide `--tts-lang` and `--tts-voice` defaults (the gateway still sets `lang` per request),
  so the formats (wav, pcm), streaming (`audio` only), the voices from `/props` and the voice-cloning
  refusals at the gateway are unchanged. The MoE expert cache is not used (every layer is offloaded).
  **The 1.0.0 server security fixes** (media URLs to private addresses refused unless
  `--media-allow-private-urls`, CORS and DNS rebinding, MCP tools) **are a further layer here, not the
  protection**: the engine listens on loopback behind the agent's key guard, and the gateway fetches
  media URLs itself and sends only `data:` URIs. `--cors-origins` stays `*`, which keeps the new Host
  check off for the key guard's requests. Measured on the CPU process variant (8 pinned threads),
  b12242 against 1.0.0 with Qwen3-1.7B Q4_K_M: `llama-bench` generates 43.2 and 43.0 against 43.2 and
  43.0 tokens/s (prompt 287 to 305 against 302 to 303); the same chat prompt through llama-server with
  the recipe's flags, 38.6 to 41.5 against 41.5 to 42.6 tokens/s, peak RSS 2.82 against 2.81 GiB.
  Accepted on the CPU process variant (`scripts/accept_all.py` models, gateway and tts groups, with
  balancing over two agents and failover when an engine is killed;
  `accept_mm.py` Qwen3-VL-2B and Qwen2.5-Omni-3B GGUF with image, video and audio; `accept_tts.py`
  Qwen3-TTS 1.7B GGUF and Chatterbox Turbo GGUF); the NVIDIA and AMD Vulkan variants on 1.0.0 are
  still to be accepted on real hardware (they were on b12242).
- **A pull no longer fails after a fixed 30 minutes** (#28). Seen for real: a 1.86 GB image at under
  1 MB/s timed out twice and never started. Only a stall fails it now; `docker run` itself, on the local
  image, has 10 minutes.
- **Protocol:** the server lists the feature `pull_progress`; only then does an agent send an image
  pull as a `download` with phase `image` (`layers`, `layers_done`, `unpacking`) and a reason per
  step. To an older server it says only `pulling the image`, so that server records no event per
  progress report. An older agent works as before, with "starting the container" while it pulls. **The
  agent image must be rebuilt** for real agents to get any of this.
- **A restarted replica goes back to the machine it ran on** (#26) when that machine still takes it,
  instead of the best fit elsewhere: after **Stop** then **Start**, after an edit, and for plain
  workloads too. A stopped, unpinned deployment no longer restarts on a machine that cannot reach its
  model while its old machine has room. The server keeps this in memory; a replica still waiting when
  the server restarts is placed by the usual rules.

- **Agent defaults match the installer** (#30): the model cache is `/srv/forgeyard-models` when the
  agent runs as root (`~/.local/share/forgeyard-models` otherwise), so a machine started without
  `models.cache` now serves models. Process workloads run as `forgeyard-run` when the agent runs as
  root and that account exists; the agent never creates it. `forgeyard agent config` shows both as
  `(default)`. An empty value (`--model-cache ""`, `FORGEYARD_MODEL_CACHE=`, `cache = ""`) still means
  "serve no models". `agent init` writes `~/.local/share/forgeyard-models` for a non-root agent
  (before: `~/.cache/forgeyard-models`).
- **Agents send a heartbeat every third of `AGENT_OFFLINE_SECONDS`** (at least every 2 seconds), 10
  seconds with the default 30, as before (#30).
- **The New user and Register forms ask for no email** (#30): nothing sends mail. The API still takes
  one and the column stays; Account shows it only when there is one.

### Deprecated

These still work in 1.3 and are **removed in 1.4**. The server logs a warning at start naming what
replaces each one, and Setup health lists it (`setting-deprecated`):

- `SECRET_KEY_FILE`: renamed `FORGEYARD_SECRET_KEY_FILE` (with both set, the new name wins).
- `AGENT_HEARTBEAT_SECONDS`: the heartbeat follows `AGENT_OFFLINE_SECONDS`.
- `FORGEYARD_SETUP_TOKEN`: use the printed setup token, or `ADMIN_USERNAME` and `ADMIN_PASSWORD`.
- `USAGE_FLUSH_SECONDS`, `PROVIDER_COOLDOWN_SECONDS`, `PROVIDER_RETRY_AFTER_CAP` and
  `OPENROUTER_MODELS_URL`: fixed at their defaults (5 s, 30 s, 2 s, OpenRouter's public list).

### Fixed

- **A cancelled pull says so** (#28): when a deployment is removed (stopped, changed) while its image
  pulls or its model downloads, the replica's last reason is `cancelled: the deployment was removed`
  (`… stopped`, `… changed`), never the offline advice "the image is not on this machine and could not
  be pulled".
- **Removing a deployment stops its model download at once and releases the model's lock.** Seen for
  real: the download went on writing for some seconds, and a new deployment of the same model waited on
  the lock. The cancel was only set by the next reconcile round, after the agent had looked at every
  running replica (one `docker inspect` each); it is now set as soon as the desired list arrives. It
  also ends a read waiting on a stalled connection (before: up to the 60 s socket timeout; the abort
  also works when the answer closes the connection), a retry's pause (up to 30 s), the checksum of a
  finished file, and a replica's wait for another one's download of the same model. When the agent
  stops, its downloads are cancelled too, instead of running on in their threads.
- **A replica restarted under the same id in a new generation keeps its internal key.** Found with
  #55 on a real run: an edit restarts a replica; the agent stored the new generation's key from the
  desired list, then dropped it while removing the old generation, so the new one waited ("waiting for
  the server …") for good. The agent now forgets a key (and a Hugging Face token) only when the
  replica id is no longer wanted at all. #55 also gives a restarted replica a new id on the server.
- **Model download progress never passes 100%.** Seen for real: `14.54 of 12.93 GiB (112%)` on a
  resume, with 11.66 GiB on disk. The files already complete were counted twice, once in the starting
  total and again as the loop passed them. Progress is now the bytes of that model on disk (finished
  and partial files), each counted once, and the agent, the server and the page also clamp it to the
  total.

## [1.3.0] — 2026-11-14

More kinds of models behind the same gateway: images, audio and video in chat; text to speech at
`/v1/audio/speech`; image generation at `/v1/images/generations`; video generation as jobs at
`/v1/videos`; and any service workload's own HTTP API at `/x/<name>`, with ready-made object
detection, segmentation and depth templates to try in the Playground's Vision tab. Also llama.cpp
b12242 with a built-in Vulkan variant for AMD APUs, built-in recipes on machines without registry
access, setup health checks, the server and agent images on Docker Hub, and `accept_all.py`, a full
regression run on real machines.

### Added

- **Video generation at `/v1/videos`** (#24), OpenAI's Videos API as asynchronous jobs: `POST /v1/videos`
  (JSON, multipart as OpenAI's SDK sends it, or a URL-encoded form: `prompt`, `model`, `seconds`, `size`,
  and `num_inference_steps`, `guidance_scale`, `seed`, `negative_prompt`) answers at once with a job;
  `GET /v1/videos/{id}` polls it (`queued`, `in_progress`, `completed`, `failed`); `GET
  /v1/videos/{id}/content` streams the MP4 (`Range` passed on); `GET /v1/videos` lists the key's own
  jobs; `DELETE /v1/videos/{id}` cancels or deletes. `input_reference` and the other image-to-video
  references are refused (400 `input_reference_not_supported`); thumbnails, `/v1/videos/sync` and remix
  are not offered.
  - **`vllm-omni-video`** (new recipe): diffusers text-to-video pipelines (Wan2.1-T2V-1.3B,
    Wan2.2-TI2V-5B) on NVIDIA with the same `vllm/vllm-omni:v0.32.0` image; the engine keeps its videos
    inside the replica's container, with its own sweep (`FILE_TTL`) behind the gateway's expiry. Frames
    are seconds x the model's frame rate rounded to 4k + 1 (5 s at 16 fps is 81).
  - **Jobs stay on the replica that makes them:** a new table `video_jobs` (migration `0014_video_jobs`;
    no existing row changes) holds the key or person, the deployment, the replica, the engine's job id,
    the status, the size and seconds asked, the timestamps, the expiry and the error; the gateway relays
    status, content and deletion from that replica only, and a server-side sweeper follows the jobs at
    work every few seconds. A job whose replica restarts or goes reports `failed` with the reason
    (`replica_restarted`, `replica_gone`, `video_lost`); a finished video's content then answers 410.
    Jobs survive a server restart. Ids are Forgeyard's own and random; another key's id answers 404.
    The prompt is not stored.
  - **Caps per deployment**, each with a working default: *Default size* (the model's own), *Default
    length* and *Longest video* (5 s), and under Advanced *Largest side*, *Frames per second*, steps,
    *Jobs at once* (8), *Jobs per key* (2; 429 `queue_full` / `too_many_jobs` with `Retry-After`),
    *Keep results* (1,440 minutes; then deleted on the replica, 410 `video_expired`), *Longest job*
    (3,600 s, `timed_out`), *Longest prompt* and *Offload to host memory*.
  - **Usage:** one request per job, recorded when it ends: the video's length in `media_ms` and the GPU
    time in `busy_ms`; a failed job counts as an error only; one deleted while at work as 499. No cloud.
  - **Memory estimate** for video: the weights in 16 bits, the activations per thousand tokens of the
    longest, largest video (latent frames x patches per frame) and one frame's VAE decode; first
    estimates (about 21.6 GiB for Wan2.1-1.3B, 32.8 GiB for Wan2.2-5B). Wan2.1-1.3B used 20.75 GiB on an A100
    (25 of 25 acceptance checks; 832x480 for 5 s in 136 s); Wan2.2-5B is not yet run.
  - **Catalog:** Hugging Face's `text-to-video` is the new `video` task; a diffusers repository naming
    `WanPipeline` is read as a video model with its own size, frame rate and size multiple. A **Video**
    group in the recommended list: Wan2.1-T2V-1.3B (pinned to `0fad780`) and Wan2.2-TI2V-5B, Apache-2.0.
  - **Playground → Video:** a prompt, the sizes and lengths the deployment takes, the job followed until
    it is made, the video played in the page with a download link, and the person's earlier videos;
    through `/api/playground/videos…` with the console's sign-in and CSRF rule, counted as console. A
    deployment's **Try it** asks a replica's video API for its jobs instead of making a video. **Usage**
    shows the video length.
  - `scripts/accept_video.py` (also the `video` group of `accept_all.py`) checks it on a real machine with
    the official SDK: a video made, followed and fetched as a real MP4 (its boxes read: size, frames,
    length), the caps, another key's 404, the per-key cap, deleting, usage, expiry, and a job failing
    when its deployment is stopped under it.
  - Video with stable-diffusion.cpp (AMD, CPU) is not in 1.3: its jobs return WebM, WebP or AVI inside
    the job's JSON, not an MP4 file. No agent change: agents of 1.3 serve it as they are.
- **Generic passthrough at `/x/<name>/…`** (#23): a service workload's own HTTP API behind the gateway,
  for programs with an API key, any method, the prefix stripped and the query kept.
  - **Exposing** a workload (Workloads → New workload → *Gateway*, or later on its page): admins and
    operators; audited. Settings beside the spec, changeable while it runs, the limits collapsed:
    port, read timeout (600 s), largest request (32 MiB), requests at once per replica and per key.
  - **Behind the agent's key guard**, like a model replica: the program on loopback (`${BIND_ADDRESS}`
    in a process's arguments), the guard on the published port, which checks the gateway's internal
    key and **removes** it; health checks never carry it either. Agents announce `workload_guard`;
    an exposed workload is placed only on them. Every port of an exposed workload is guarded.
  - **A key's new *Workloads* setting**: *None* (the default, and every existing key, migration
    `0013_passthrough`), *Listed workloads* or *Every exposed workload*; an admin's value on someone
    else's key is locked, like the cloud setting. 403 `workloads_not_allowed`, 404
    `workload_not_found`.
  - **APIs, not web pages:** `Content-Security-Policy: sandbox`, `nosniff`, `DENY`, `no-store`, CORP and
    `no-referrer` forced on every answer; `Set-Cookie`, `Access-Control-*`, HSTS, `Clear-Site-Data`,
    `Alt-Svc` and `X-Forgeyard-*` dropped; client credentials and forwarded headers replaced by fresh
    `X-Forwarded-*`, `X-Forwarded-Prefix` and `X-Request-Id`; `Location` rewritten under the prefix,
    redirects never followed. Dot segments and encoded separators are refused (400 `invalid_path`), not
    normalised. Answers stream as raw bytes. No WebSockets, gRPC or cloud spill in 1.3.
  - **Limits:** the key's requests per minute, 429 `workload_busy` and `key_busy` with `Retry-After`,
    413 `request_too_large`, 504 `upstream_timeout`; a client that goes away closes the upstream request.
  - **Usage** as the model `x:<name>`: requests, errors, bytes in and out and busy time (new columns on
    **Usage**), latency.
  - `scripts/accept_x.py` (also the `passthrough` group of `accept_all.py`) checks it on real machines.
- **Ready-made workload templates** (#23): **Workloads → Start from a template** fills the new-workload
  form, exposed at `/x/<name>`, on an NVIDIA GPU (shared by memory) or the CPU:
  - *Object detection*: RT-DETRv2 ResNet-18 (`POST /v1/detect`, boxes);
  - *Segmentation*: SAM 2.1 Hiera tiny (`POST /v1/segment` with a point or a box, masks);
  - *Depth estimation*: Depth Anything V2 Small (`POST /v1/depth`, a 16-bit depth PNG).
  All Apache-2.0, shown with each template (no Ultralytics YOLO, AGPL-3.0; no Depth Anything Base or
  Large, CC-BY-NC). They run Forgeyard's own **vision server image** (`images/vision`): the models baked
  in at pinned revisions, dependencies pinned with hashes, an unprivileged user; published with each
  release as `forgeyard-vision:X.Y.Z` (CPU, amd64 and arm64) and `X.Y.Z-cuda` (amd64, NVIDIA driver
  580+), built and smoke-tested in CI. `GET /api/workloads/templates`. `accept_x.py --templates` (and
  `accept_all.py --x-templates`) check them on a real machine: an image in, boxes, masks and depth out.
- **Playground → Vision** (#47): try an exposed vision workload from the console, as yourself, without an
  API key. Pick a workload (its task and model), drop or choose a picture (PNG, JPEG or WebP, up to the
  workload's limit), then: **detection** draws boxes with label and score, with a score slider;
  **segmentation** takes a click (a point) or a dragged box and lays the mask over the picture, with the
  other masks a button away; **depth** shows the depth map beside the photo, in colour or grey. With no
  exposed vision workload, the tab says how to start one from a template. Errors in plain words.
  - Through the console's own routes, `GET /api/playground/vision/options` and
    `POST /api/playground/vision/<name>/<task>`: the console's sign-in and CSRF rule, anyone signed in;
    only exposed workloads started with `--task detect|segment|depth`, and only their `/v1/<task>` (404
    `workload_not_found`, `unknown_task`). The request then follows the `/x/` rules: key guard, header
    rules, body limit, concurrency, timeouts, usage under `x:<name>` as *console*. `/x/` still takes API
    keys only.
  - At `/x/` too: `key_concurrency` is counted per person for the Playground (it has no key), and the
    console's `X-Forgeyard` header is removed like `X-Forgeyard-*`.

- **Image generation** at `POST /v1/images/generations`, OpenAI's request shape, images back as base64
  only, with two engines:
  - **`vllm-omni-image`** (new recipe): diffusers pipelines (Z-Image-Turbo, Stable Diffusion XL,
    FLUX.1-schnell, Qwen-Image) on NVIDIA with the same `vllm/vllm-omni:v0.32.0` image as text to speech,
    the pixel cap repeated in the engine (`--max-generated-image-size`), VAE slicing, optional model
    offload and VAE tiling.
  - **`sd-cpp`** (new recipe): stable-diffusion.cpp's `sd-server` on AMD GPUs and APUs (Vulkan, the
    render node only), NVIDIA GPUs (CUDA) and the CPU as a process without Docker. Its images are
    published only under rolling tags and are pinned by digest (`master-vulkan` at build 32d516c,
    `master-cuda` at build 3bad892, master-1094, with CUDA 12.6, so driver 560 or newer); the CPU
    process is release `master-1043-3be2378` (later Linux releases need glibc 2.43). The first
    `master-cuda` pin (build 465adf3) was replaced (#43): on an A100 it ran Z-Image-Turbo GGUF at about
    45 s a step and crashed (`unspecified launch failure`). With build 3bad892 the A100 makes a
    1024x1024 Z-Image-Turbo GGUF image in about 31 s.
    A single checkpoint runs with `-m`, a model with separate text encoders and VAE with
    `--diffusion-model`, `--llm` / `--t5xxl` / `--clip_l` and `--vae`; a random seed per request; on a
    GPU `--max-vram` from the reservation.
- **`response_format: url` is refused** (400 `response_format_not_supported`): Forgeyard keeps no copy
  of the images it makes. `stream` is refused too (`streaming_not_supported`).
- **Caps per deployment**, each with a working default: *Images per request* (`max_images`, 4), *Default
  size* (the model's own), and under Advanced *Largest side* (`max_side`, the model's own), *Default
  steps*, *Most steps* (`max_steps`, 50), *Longest prompt* (4,000), *Requests at once*, *Queue length*
  (8), *Timeout* (600 s for vLLM-Omni, 1,800 s for stable-diffusion.cpp), *Offload to host memory* and
  *VAE tiling*. Over a cap: 400 `too_many_images`, `image_too_large`, `invalid_size`, `too_many_steps`,
  `prompt_too_long`, `unsupported_output_format`.
- **A queue per deployment in the gateway:** image requests wait for a free replica in order; with the
  queue full, 429 `queue_full` with `Retry-After`; a request that waits longer than the deployment's
  timeout, 503 `queue_timeout`. Image requests get the deployment's own read timeout.
- Only fields Forgeyard knows reach the engine (`negative_prompt`, `num_inference_steps`,
  `guidance_scale`, `seed`, as fields for vLLM-Omni and as `<sd_cpp_extra_args>` for sd-server, which
  clients may not send themselves); vLLM-Omni's `lora` path, `extra_params` and system prompts never do.
  The answer keeps OpenAI's shape without the engines' extras; engine errors come back as
  `engine_error`. `/v1/images/edits` and `/v1/images/variations` answer 404 `endpoint_not_supported`.
- **Usage** counts `images`, their `kilopixels` (read from each image's header) and `busy_ms` (the
  replica's time × the GPUs it holds), shown on **Usage**. No tokens; local only (the new
  `openai-images` routes take no provider); no prompt filtering.
- **Catalog:** the new `image` task (Hugging Face's `text-to-image`) and `diffusers` format; the
  inspector reads a pipeline's components from model_index.json and their safetensors headers, and a
  GGUF / safetensors repository for stable-diffusion.cpp with its text encoder and VAE files found by
  name (or named, `components`). Estimate method `diffusers`: the components (in 16 bits for vLLM-Omni),
  activations for the caps, one VAE decode; model offload.
- **Recommended models:** an *Images* group with Z-Image-Turbo, Stable Diffusion XL base 1.0 and
  FLUX.1-schnell (gated) for vLLM-Omni, Z-Image-Turbo Q8_0 and FLUX.1-schnell Q4_0 GGUF for
  stable-diffusion.cpp, and Stable Diffusion 1.5 Q8_0 GGUF for the CPU; Apache-2.0 and OpenRAIL
  licences only, pinned to commits.
- **Playground: Image**, for image models: a prompt, the sizes the deployment takes, how many, and the
  images with a download link each. A deployment's **Try it** makes one 256x256 image and shows its size.
- The agent unpacks `.zip` engine releases (feature `engine_zip`); a `.zip` engine goes only to agents
  that list it, and an engine without an API key of its own (`sd-cpp`) only to agents with the key guard.
- `scripts/pin_images.py` keeps an image pinned on a rolling tag (it reports the move as information)
  unless `--move-rolling`.
- `scripts/accept_img.py`: the real-hardware acceptance of image generation with the official SDK
  (images that decode at the size asked, checked without Pillow; n; the caps; url refused; the queue;
  usage; the key guard; what the image shows, through a chat model that reads images), and an `img`
  group in `scripts/accept_all.py`.

- **Text to speech** at `POST /v1/audio/speech`, OpenAI's request shape, with three engines:
  - **`vllm-omni-tts`** (new recipe): Qwen3-TTS CustomVoice on NVIDIA with vLLM-Omni 0.32.0
    (`vllm/vllm-omni:v0.32.0`, pinned by digest), nine built-in voices, Chinese (with Mandarin
    dialects), English and eight more languages, style `instructions`, wav, pcm, flac, mp3 and opus,
    raw and SSE streaming. Its two stages (talker and audio decoder) share one card: the estimate adds
    the decoder (`codec_overhead`, 4.5 GiB) and each stage gets its share of the reservation through
    `--stage-overrides`.
  - **`llama-cpp`** now also serves `tts`: a TTS GGUF with its projector (Qwen3-TTS, Chatterbox) on
    llama.cpp b12242's `/v1/audio/speech`, on every variant (AMD Vulkan and ROCm, NVIDIA, the CPU),
    wav and pcm, raw streaming. The gateway sets `lang` from the text's script and `n_predict` from
    its length when a request leaves them out.
  - **`speaches-tts`** (new recipe): Kokoro-82M and Piper voices (a new model format, `onnx`) with the
    same speaches 0.8.3 images as faster-whisper, CPU and CUDA, mp3, flac, wav and pcm. English only:
    its released versions delete Chinese, Japanese and Korean characters, so such input is refused
    (400 `language_not_supported`) instead of answered with silence.
- **Voice cloning is blocked:** reference recordings (`ref_audio`, `speaker_ref_b64`, …), a voice given
  as audio or a link, Qwen3-TTS's `task_type: "Base"` and uploading or deleting voices answer 400
  `voice_cloning_not_supported`; nothing reaches an engine.
- The gateway checks a speech request before sending it (input, format, `speed`, `stream_format`),
  sends each deployment only what it can do (400 `unsupported_response_format`,
  `stream_format_not_supported`), caps the input per deployment (**Longest input**,
  `max_input_chars`, under Advanced: by default a quarter of the context for vLLM-Omni and llama.cpp,
  4,096 for speaches; 400 `input_too_long`), fills in the engine's default format, and replaces a
  missing voice or an OpenAI voice name the model lacks with its default voice, named in the new
  `X-Forgeyard-Voice` header. The audio streams through as the engine makes it.
- **Usage** counts the characters spoken (`characters`) and the audio's length (`media_ms`, read from
  wav and pcm headers or rates, flac, mp3, aac and opus framing, SSE deltas), shown on **Usage**. A
  key's **tpm counts one token per character** of speech, held before sending. Speech is local only:
  routes of the new `openai-speech` API take no provider.
- `GET /v1/audio/voices?model=` lists a speech model's voices (asked of a replica, kept 5 minutes),
  its default voice, formats, stream formats and input cap.
- **Playground: Speak**, for speech models: text with its character count against the cap, the
  model's voices, its formats, streaming, an audio player and a download link. A deployment's **Try
  it** speaks a short sentence and shows the audio's length.
- **Recommended models:** a *Text to speech* group with Qwen3-TTS 0.6B and 1.7B CustomVoice
  (vLLM-Omni), Qwen3-TTS 1.7B GGUF and Chatterbox Turbo (llama.cpp) and Kokoro 82M (speaches), each
  pinned to a commit, with its languages and licence (Apache-2.0 or MIT; a conversion without a
  licence of its own names its original in `license_from`). The catalog reads Qwen3-TTS's voices and
  talker, and Hugging Face's `text-to-speech` as the new `tts` task.
- `scripts/accept_tts.py`: the real-hardware acceptance of text to speech with the official SDK
  (Chinese and English, streaming, every format, voices, refusals, usage, the key guard, and an
  intelligibility check through speech to text), and a `tts` group in `scripts/accept_all.py`.
- **Engine images on machines without registry access.** A built-in recipe's image can be carried
  over as a file (`docker save` on a machine that can pull it, `docker load` on the one that
  cannot), and the recipe works as it is: no custom recipe naming the image by tag only. Recipes pin
  images as `tag@sha256:…`, which Docker finds by the digest only, and a loaded copy often lacks it
  (Docker's classic store drops it; its containerd store can give the copy an id of its own, seen on a
  real offline AMD APU machine: an id found in no registry). So `scripts/pin_images.py` now also
  records, in `forgeyard/recipes/images.lock.json`, every id a correct copy can show (the index, each
  platform's manifest and config digest) and a content id per platform (layers, platform,
  entrypoint, command, environment, user, working directory, stop signal); its check mode verifies
  them against the registry. When the pinned digest is not local but the tag is, the agent runs that
  image by its local id if it matches, never otherwise. A failed pull says the image is not on the
  machine and how to load it, or that a different image is loaded under the tag. Each recipe on
  **Models → Catalog and recipes** lists the commands for its images
  ([Offline machines](docs/guide/how-to.md#offline-machines)). Protocol: agents that list the new
  `image_ids` feature get the ids beside each replica's spec; older agents get exactly what they got
  before.
- **Setup health** for admins: Forgeyard checks its own setup for settings and combinations that
  are broken, risky or useless, from the settings, the database and the agents' reports, and says
  what to do with a link to the fix. About 40 checks, among them: a key that may spend on cloud
  providers with no budget, a route's cloud model without a price under a budget (402
  `budget_unpriced`), a cloud tier before the local one, a provider marked inside your network with
  a public address, a shared machine whose GPU access nobody chose, an agent older than the server,
  `HOST` on loopback while machines joined from elsewhere, a certificate that expires or does not
  name `PUBLIC_URL`, and keys that never expire and sat unused for 90 days. Shown under
  **Get started → Setup health**, as a count in the top bar and as a banner on the page concerned.
  Warnings and notes can be snoozed for 30 days per admin; errors cannot. `GET /api/advisor`.
- A reminder to **back up `data/secret.key`**, until an admin ticks *I have a backup of key id …*;
  it comes back when the key changes.
- The server warns at start about a name in `.env` or the environment that is not a setting ("did
  you mean …?"), settings that another one makes useless (`TLS_CA_FILE` without your own
  certificate, any `TLS_*` with `TLS=off`, `SECRET_KEY_FILE` next to `FORGEYARD_SECRET_KEY`), an
  offline time under 2.5 heartbeats, the private-address switches, `ADMIN_PASSWORD` or the setup
  token left after setup, and first-value settings (`MODEL_URL_HOSTS`, `GATEWAY_MAX_RPM`,
  `GATEWAY_CLOUD_MAX`…) that the database overrides.
- `.env.example` lists every setting, the common ones first and the advanced ones commented out at
  their defaults; a test keeps it, the code and the reference in step. The reference has a
  *Common settings* table, units, and what 0 and empty mean.
- `CONTRIBUTING.md`: rules for new settings.
- **`scripts/accept_all.py`, the full regression run** on real machines: one command checks every feature
  shipped so far, so each pull request and release can show the old ones still work. Seven groups, run in
  order and chosen with `--only` / `--skip`: `server` (HTTPS with the CA, security headers, 421, CSRF,
  sign-in back-off on a throwaway account, `/guide`, `/trust`, `/install.sh`), `machines` (online, the
  hardware, the GPU allowlist enforced, join commands pinning the CA), `workloads` (a process service,
  tasks with retries and `max_duration`, a container task, GPU isolation with `gpu_probe.py`), `models`
  (small models on the CPU and GPU machines, each skipped when its estimate does not fit; the estimate on
  the deployment page; Try it), `gateway` (`/v1` with the official SDK: every endpoint, streaming with
  and without usage, key allowlists, rpm, revoking, locked limits, the key guard, balancing and failover,
  the Playground, usage, a stopped deployment leaving the list), `cloud` (with `--cloud-provider`:
  spilling, keys that may not, local only, the cloud maximum, cost, key, person and provider budgets and
  their alerts, with exactly one request to the provider) and `console` (every main page as an admin and
  as a plain user at 1440 and 390 px, with Playwright). PASS, FAIL or SKIP with the reason per check, a
  table per group, totals and the time, `--out` JSON. Everything it makes is named `accept-<run>-…` and
  removed at the end, also after a failure or Ctrl-C; a provider budget it changes is put back. Guide:
  *How-to → Check a server end to end*.
- **Images, audio and video in chat** at `/v1/chat/completions` (and the Playground): `image_url`,
  `input_image`, `input_audio`, `audio_url`, `video_url` and `input_video` parts. The gateway rebuilds
  every media part in one shape (`image_url` and `video_url` with a `data:` URI, `input_audio` with
  base64) and keeps only the fields it checked; other part types and `*_embeds` answer 400
  `invalid_content_part`.
- **The gateway fetches media URLs itself**, through the egress rules: public addresses only
  (`MEDIA_ALLOW_PRIVATE_HOSTS` for a LAN image server; link-local and metadata addresses never), every
  redirect checked again (at most 3), `MEDIA_FETCH_MAX_MB` (20) per item, 20 seconds per item, the
  answer's type must match the part. `file://` and other schemes answer 400 `media_url_refused`.
- A request goes only to a deployment that takes what it carries: what the **model** takes (read
  from its `config.json`, or a GGUF model's projector), what the **recipe** takes (its new `media`
  block), and the deployment's **Images per request** (4) and **Videos per request** (0: video is off
  until enabled), in the deployment form's collapsed **Advanced** section. New codes:
  `media_not_supported`, `too_many_media_items`, `file_input_not_supported`, `invalid_media_data`,
  `media_fetch_failed`, `media_too_large` (413), `media_local_only`.
- **Body limit per deployment:** *Largest request* (`max_body_mb`, 64 MiB for vLLM and llama.cpp); the
  gateway reads up to the largest any deployment takes, then applies the model's own (413
  `request_too_large`). Recipes without the parameter keep `GATEWAY_MAX_BODY_MB`.
- **vLLM**: `--limit-mm-per-prompt` from those parameters; `--enable-prompt-tokens-details`.
- **llama.cpp**: GGUF catalog entries can carry a **projector file** (`mmproj-*.gguf`, F16 by
  default, or chosen, or none), downloaded with the model and passed as `--mmproj` (recipes:
  `optional_args` with `if_model: mmproj` and the `{mmproj_file}` placeholder). Images are scaled to
  at most *Largest image* (`image_tokens`, 1,024 tokens, Advanced; `--image-max-tokens`): without it a
  5 MB photo became 4,076 tokens and took 125 s on 8 CPU threads; with it 1,034 tokens and 21 s, the
  same answer.
- Measured on the CPU (Qwen3-VL 2B Q4_K_M with its F16 projector, llama.cpp b11977, 8 threads, context
  4,096 × 2): estimate 3.95 GiB; RSS 3.37 GiB idle, peak 3.86 GiB after a 1,024-token image. A 256 ×
  256 image takes 66 tokens and 1.1 s; llama-server's `prompt_tokens` include the image tokens.
- **The catalog shows each model's licence, whether it is gated, and what it takes besides text**,
  read from Hugging Face when it is added. The recommended list holds only allowed licences
  (permissive, OpenRAIL-style, or terms that allow commercial use: Gemma's terms and Meta's Llama 3.1 /
  3.2 licences stay) and adds a **Vision** group: Qwen3-VL 2B, 4B and 8B (vLLM), Qwen3-VL 2B GGUF
  (CPU) and 8B GGUF (llama.cpp on a GPU or an AMD APU), with their projectors.
- **The estimate counts the vision encoder:** a recipe's `vision_overhead` (vLLM profiles the
  encoder at startup before sizing the KV cache: 1.5 GiB to start with, to be calibrated on an A100)
  and `video_overhead` (1 GiB, when video is on); for GGUF the projector file itself plus llama.cpp's
  buffers.
- **Usage units for the whole of 1.3** (migration 0012): `media_items`, `characters`, `images`,
  `kilopixels`, `media_ms`, `bytes_in`, `bytes_out` and `busy_ms` per usage row, 0 on rows from
  before, in `GET /api/usage`. Chat fills `media_items` (**Usage** shows a Media column once there are
  any); speech, images, video and the passthrough fill the others.
- **llama.cpp on AMD GPUs through Vulkan, built in.** The `llama-cpp` recipe gains a `vulkan` variant
  (the official `server-vulkan` image, 0.3 GB, Mesa's RADV driver). AMD cards now get, in order:
  `rocm` for the Instinct cards (`gfx908`, `gfx90a`, `gfx942`, which have no Vulkan) and the discrete
  Radeon cards the ROCm image is built for (`gfx1030`, `gfx1100`–`gfx1102`, `gfx1200`, `gfx1201`);
  `vulkan` for every other AMD GPU, among them the APUs with unified memory (Strix Halo `gfx1151`,
  Strix Point `gfx1150`, Phoenix `gfx1103`) and cards the ROCm image lacks. The custom
  `llama-cpp-vulkan` recipe used so far on a Strix Halo is no longer needed (guide: *How-to → Add an
  AMD machine*, also for machines that cannot reach `ghcr.io`).
- Recipes: **`amd_kfd: false`** on an AMD container variant gives the container only its card's render
  node (`/dev/dri/renderD*`) and that node's group, not `/dev/kfd` (ROCm's compute interface); the
  `vulkan` variant uses it. The server marks such a card `"kfd": false` in the replica's GPU list; an
  older agent ignores the mark and passes `/dev/kfd` as before.
- Reference: *Built-in recipes*, every variant in order with where it runs and what it pins.
- **Playground:** attach images in the chat tab (sent as `data:` URIs) and see them in the transcript.
- Recipe parameters can be **advanced** (the deploy form's collapsed Advanced section), and a
  deployment made before a recipe gained a parameter renders its default.
- `scripts/accept_mm.py`: the real-hardware acceptance of media in chat, through the API and the official
  SDK, with idempotent cleanup.
- **Container images on Docker Hub**, for linux/amd64 and linux/arm64: the server
  (`docker.io/tonyhuang1101/forgeyard`, new `Dockerfile.server`) and the agent
  (`docker.io/tonyhuang1101/forgeyard-agent`). A release tag `vX.Y.Z` publishes both with
  `.github/workflows/publish-images.yml`, tagged `X.Y.Z`, `X.Y` and `latest` (a pre-release only
  `X.Y.Z`), with OCI labels, provenance and an SBOM, then pulls the amd64 images back by digest and
  smoke-tests them. Without the Docker Hub secrets or the namespace it builds and tests both and ends
  green with a notice instead of pushing. The namespace is one constant,
  `forgeyard/install/images.py: DOCKERHUB_NAMESPACE`.
- **The server image**: the web UI built in a node stage, exactly `uv.lock` (with PostgreSQL) on
  Python 3.13 slim, run as uid 10001, everything kept in a `/data` volume (database, `secret.key`,
  `tls/`), port 7860, a `HEALTHCHECK` on `/api/health`, the setup token in `docker logs`. Guide:
  *Run the server in Docker* (volume, `PUBLIC_URL`, backups, upgrading by tag, pinning a digest);
  the quick start and the README offer it as a two-command start.
- **`AGENT_IMAGE`** (server setting): the agent image **Add a machine → Docker** puts in its
  command; a mirror, a private registry, a tag or a digest. Empty: the published image at the
  server's own version. Anything that is not a plain image reference stops the server at start.
- CI: `server-image` builds the server image, lints both Dockerfiles with hadolint and runs
  `scripts/server_image_smoke.sh` (first start and setup through the API, HTTPS from the volume's
  CA, the health check, then a new container on the same volume keeps the owner, the CA and
  `secret.key`); `images-arm64` builds both images for linux/arm64.

- **Licences with terms are marked on the recommended list.** OpenRAIL (SDXL, SD 1.5), Gemma and Llama
  cards show the licence in a warning colour, say what it asks, and link to it (the original model's
  page for a conversion). Apache-2.0, MIT and BSD models are unchanged.

### Changed
- `speaches-tts` runs on the CPU only: on a real A100 Kokoro used no GPU memory in speaches' CUDA image
  (ONNX Runtime stayed on the CPU) while the deployment reserved the card; on a CPU it makes speech about
  four times faster than it plays.

- **llama.cpp b11977 → b12242** (2026-11-10) in every variant of the `llama-cpp` recipe: the CUDA
  (still CUDA 12.8, driver ≥ 570), ROCm (7.2.1), Vulkan and CPU images, pinned by digest, and the CPU
  release archive, pinned by its SHA-256. b12242 is the first build with published images after
  llama-server gained the OpenAI-compatible `/v1/audio/speech` endpoint (ggml-org/llama.cpp#31763, in
  b12238), which text to speech uses. Every flag Forgeyard passes is unchanged (checked against
  `llama-server --help` of the release). Measured on the CPU process variant (8 threads), b11977
  against b12242: Qwen3-1.7B Q4_K_M generates at the same speed within the noise of a shared machine
  (44.1 and 42.8 tokens/s in one round, 40.8 and 40.7 in the other); Qwen3-VL 2B reads an image by
  URL in the same 1,034 tokens, in 18 to 20 s on both; Qwen2.5-Omni 3B reads the same audio clip in
  779 tokens on both.
- **Video on llama.cpp with Qwen3-VL** now follows the model's own sampling (2 frames a second, in
  pairs, with timestamps; ggml-org/llama.cpp#31619), and *Video frames per second* applies only to
  models without a rate of their own. The 6-second sample clip on Qwen3-VL 2B takes 5,345 prompt
  tokens instead of 3,565, more than a 4,096-token context: give video deployments 8,192 or more
  (`scripts/accept_mm.py` does for GGUF video runs).
- **The llama.cpp estimate counts video**: 512 MiB more once *Videos per request* is 1 or more (the
  recipe's `video_overhead`, shown as *Video*). Measured on the CPU with Qwen3-VL 2B at a context of
  8,192: peak RSS 3.83 GiB without video and 4.24 GiB with the 6-second clip (4.15 on b11977), against
  an estimate of 3.95 GiB that did not count it.
- `COOKIE_SECURE` takes `auto`, `true` or `false` (also `yes`/`no`/`1`/`0`); anything else stops the
  start, instead of acting as `auto`. A setting the server cannot use is reported by name, without
  a traceback.
- The agent's `limits = auto` asks systemd for a throwaway scope (`systemd-run --scope true`) instead
  of looking for its files, so an agent in a container that sees the host's systemd uses rlimits
  instead of failing every process workload with *Failed to connect to bus*.
- Labels: budget fields say that $0 blocks all cloud spend and empty means no budget; a provider's
  *Answer timeout* shows the server's default; a route's *Wait for a free local slot* says it is in
  milliseconds; the GPU choice on **Machines** is called *GPU access*, like everywhere else.
- **Add a machine → Docker** pulls the published agent image of the server's version; building it
  moved to *Advanced / offline*, next to `docker save` / `docker load` for machines without registry
  access (with the tag to use when `AGENT_IMAGE` pins a digest). While nothing is published the page
  shows the build step as before.
- The agent image builds for linux/arm64 too: its ROCm helpers (libdrm) are installed on amd64 only;
  NVML stays on both. It now carries OCI labels (source, licence, version, revision).

### Fixed
- **A machine whose agent disconnected while the server was busy could stay "online"** until the
  offline timeout: when the connection's handler was cancelled (a server shutting down) before it
  recorded the machine offline, that step was skipped. It is now shielded from the cancel.
- **Video on llama.cpp** read 4 frames a second (llama-server's default), so a 6-second 720p clip took
  about 11,500 tokens and overran a 4,096-token context (found on a real CPU machine). The `llama-cpp`
  recipe gets *Video frames per second* (`video_fps`, 1 by default, advanced).
- `scripts/accept_mm.py` covers every medium on both engines: `--video-url sample` (a 6.5 MB clip) and
  an audio model for llama.cpp (Qwen2.5-Omni-3B GGUF); a model name with a dot no longer makes an
  invalid deployment name.
- **Large images on vLLM:** a phone photo sent to Qwen3-VL on vLLM became about 16,000 tokens and
  was refused by an 8,192-token context (found on a real A100). vLLM now gets the same *Largest image*
  cap as llama.cpp (`image_tokens`, 1,024 by default) as `--mm-processor-kwargs` `max_pixels`, for
  models whose image tokens grow with the resolution; the inspector records their pixels per token
  (`vision_tile_px`). The same photo then took 1,014 tokens and 2 s (FY-MM-025).
- **After a server restart, connected agents took no new work** until they were restarted: replicas
  placed on them stayed *pending* with no reason. The server numbered each connection's work lists
  from 1, and the agent kept the highest number across connections, silently dropping anything lower.
  The server now numbers them from the clock, so they keep growing (this also fixes agents up to
  1.2.0 without upgrading them), and the agent starts a new count on every connection and logs a list
  it drops (FY-WST-008, FY-SUP-015, FY-AGT-031). Found on real machines after updating the server.

- `PUT /api/keys/cloud` with only one of `default` and `max` reset the other one to `off`; a field
  left out now keeps its saved value. `PUT /api/keys/limits` does the same (`null` still clears one).
- The guide said the Docker form's server address defaults to `PUBLIC_URL`; with `PUBLIC_URL` empty
  it is the address you opened the page with.

### Security

- **Engines never fetch a URL from a request.** vLLM 0.32 and llama-server (b11977, b12242) download any http(s)
  media URL themselves, with no private-address filter (vLLM also follows redirects). Besides the
  gateway doing the fetching, the `vllm` and `vllm-pooling` recipes pass `--allowed-media-domains
  forgeyard.invalid` (a list that matches nothing turns engine fetches off) and
  `VLLM_MEDIA_URL_ALLOW_REDIRECTS=0`. llama-server has no such switch; only the gateway reaches it
  (the agent's key guard), and the gateway sends it only `data:` URIs and base64.
- **Media never go to a provider:** requests with images, audio, video or files are served by local
  deployments only; a route served only by providers answers 400 `media_local_only`, and on a mixed
  route they do not spill.


## [1.2.0] — 2026-11-11

Cloud model APIs behind the same gateway, local first: providers and tiered routes with spill rules,
a per-key cloud setting, cost in US dollars with prices, and monthly budgets. Also the first public
release: Apache-2.0, contributor and security files, and a documentation pass over the whole guide.

### Added
- **Open source under the Apache License 2.0** (`LICENSE`; also in the agent's wheel and the package
  metadata). `CONTRIBUTING.md`, `SECURITY.md` (private vulnerability reports, what Forgeyard assumes,
  known limits) and issue forms for bugs and feature requests.
- **Cloud providers** (admins, page **Providers**): OpenAI, Anthropic, Google Gemini, Azure OpenAI (v1
  API), OpenRouter, or any OpenAI-compatible server, each through its own OpenAI-compatible endpoint,
  with a small quirks table per kind (how the key is sent, engine-only parameters dropped, `max_tokens`
  as `max_completion_tokens` for OpenAI and Azure, Gemini's `models/` prefix, usage read back with
  cached and reasoning tokens). No native translators and no LiteLLM. The provider key is encrypted at
  rest, write-only (the last four characters are shown), never logged, audited or returned, and never
  copied by **Clone**. **Test connection** asks the configured base URL for `/models`; **Import from
  /models** lists what can be added. A provider can be marked as inside your network (a vLLM on your
  VPN): then it does not count as cloud.
- **Tiered routes.** A model name at `/v1` has targets in tiers: local deployments and provider models,
  with weights. Admins add a cloud tier to a deployment's route (**Routing and cloud spill**) or make
  routes of their own, such as a cloud-only model (**Models → Routes and cloud**).
- **Spill rules**, only before the first byte: to the next tier when the local tier is unavailable, busy
  (every replica at its deployment's concurrency; optional `wait_ms`) or answers 429/503; a prompt too
  long for the local context only when the route opts in. Never on other errors, a timeout after
  sending, a refused internal key, a client that went away, or mid-stream; a busy request whose cloud
  tier fails waits for local after all. Within a cloud tier: the next target on 429, 5xx or no
  connection, a 30 s cooldown, one short Retry-After wait (≤ 2 s).
- **A key's cloud setting**: Never (default; every existing key), Only to spill, Allowed. Cloud-only
  models are 404 and unlisted for keys that may not use them. Admins set the default and the most
  people may give their own keys (**API keys → Cloud for keys**); an admin's value on someone else's
  key is locked, like limits. The Playground lists only what the person may use (admins: everything)
  and shows who answered; its **Local only** box sends `X-Forgeyard-Local-Only: 1`.
- Headers: request `X-Forgeyard-Local-Only: 1`; answers `X-Forgeyard-Target`
  (`local:<deployment>#<replica>` or `provider:<provider>/<model>`) and `X-Forgeyard-Spilled`.
- **Egress rules** for providers: their own HTTP client, TLS verified, redirects never followed, no
  proxy from the environment (`EGRESS_PROXY`, `EGRESS_ALLOWED_HOSTS`, `EGRESS_CA_FILE`), https only,
  public addresses only for cloud providers, link-local and metadata addresses always refused, the
  checked address is the one connected to.
- Usage per target (**Usage → Local or cloud**), with cached and reasoning tokens and spilled requests.
- **Cost tracking** (USD; part B1). Every request is priced when it finishes and its cost is stored on
  its usage row in integer micro-dollars, so later price changes never rewrite history: 0 for local
  replicas and providers inside your network; the upstream's own figure when it reports one
  (OpenRouter's `usage.cost`); otherwise `(prompt − cached − cache writes) × input + cached × cached
  input + cache writes × cache write + completion × output` from the provider model's prices (reasoning
  tokens are inside the completion, billed once). A missing price makes the cost unknown, never 0:
  such requests are counted as *without a price*. Anthropic's endpoint (no cached-token details) and a
  missing cache price give estimates, counted as such. Cache writes are now read from usage
  (OpenRouter's `cache_write_tokens`, Anthropic's native `cache_creation_input_tokens`).
- **Usage → Cost**: cost per day, key, person, model or provider, the local and cloud parts, the share
  served locally, and the requests without a price with a link to set prices. `GET /api/usage` returns
  `cost_micros`, `unpriced`, `cost_reported` and `cost_estimated` per row and a local/cloud `split` in
  the totals; `group=provider` is new.
- **Prices per provider model** (admins): input, output, cached input and cache write in USD per
  million tokens, shown with their source and date. **Refresh prices from OpenRouter** (a provider, or
  every provider) reads OpenRouter's public model list without a key through the egress rules, matches
  models (an OpenRouter provider's by id; others by a suggested name that the admin confirms, or an id
  they type), shows old → new, and applies only the rows the admin ticks, only if OpenRouter still
  lists those prices; prices entered by hand are kept unless ticked. No background sync, no bundled
  price list. `POST /api/prices/openrouter/preview` and `/apply`; setting `OPENROUTER_MODELS_URL`.
- **Monthly budgets** (USD, UTC calendar month; part B2) per API key, person and provider, for requests
  to providers outside your network. Before a request is sent to one, its estimated cost (prompt size at
  about 3 bytes a token plus `max_tokens`, or `BUDGET_DEFAULT_MAX_TOKENS` without it, at the model's
  prices) is reserved against every budget that applies, in an in-memory ledger under a lock (seeded
  once a month from the usage rows), so concurrent requests cannot overspend; it is settled with the
  real cost when the request finishes and released when it fails. A budget that cannot cover a request
  makes the route local-only for that scope: a busy local tier is waited for, another provider in the
  tier serves, and `X-Forgeyard-Budget-Exhausted` (`key`, `person`, `provider:<name>`) says so; when
  nothing else can serve, **402** `budget_exhausted` (type `insufficient_quota`) names the budget, its
  spend and when it resets. Under a budget, a model without a price is blocked (402 `budget_unpriced`).
  Alerts at 80% and 100%: one audit event (`budget.warning`, `budget.exhausted`) per budget, month and
  threshold. Key owners set their key's budget unless an admin locked it; admins set people's (**Usage
  → Cost**) and providers' (the provider's page). Meters and warnings on **API keys**, **Usage → Cost**
  and the provider pages. `GET /api/budgets`, `PUT /api/budgets/people/{id}`,
  `PUT /api/budgets/providers/{id}`; `budget_micros` on `/api/keys`.
- Guide page **Cloud providers** (en, zh-TW): each provider, what each endpoint cannot do, the spill
  rules, the key setting, egress, troubleshooting. Settings `GATEWAY_CLOUD_DEFAULT`,
  `GATEWAY_CLOUD_MAX`, `EGRESS_*` and `PROVIDER_*`.
- **Machines → Add a machine → Docker is a form** that writes the complete `docker run`: the model
  directory on that machine (both sides of the `-v` and `FORGEYARD_MODEL_CACHE`), an optional machine
  name (`FORGEYARD_NAME`), the server address as that machine reaches it (a VPN, a forwarded port, another
  LAN address; a warning when its host is not in the server's certificate, with `TLS_EXTRA_NAMES`), and
  under *Advanced* a port range (`FORGEYARD_PORT_RANGE`). The command follows the form as you type, a
  value the agent would reject shows its error instead of a broken command, and the values are
  remembered in the browser. No more hand-editing the command.

### Changed
- Lowering *The most people may give their own keys* applies at once to people's own keys set higher:
  they work at the new maximum on every request (the API keys table shows it), and get their own
  setting back when it is raised. An admin's value and admins' own keys are not capped.
- Migration `0009_providers`: every route becomes one tier-0 target (its deployment, the same upstream
  model name), so existing routes behave exactly as before; `api_keys.cloud` is `off` for every
  existing key; usage rows get a target. The downgrade keeps deployments' routes and drops providers.
- `GET /api/routes` returns each route's targets, tiers and flags, and whether the signed-in person may
  use it; route management moved to `/api/routes/*` and `/api/route-options`.
- `python -m forgeyard secrets reset` also drops provider keys it cannot read.
- Migration `0011_budgets`: `api_keys.budget_micros` and `budget_locked_by`, `users.budget_micros`,
  `providers.budget_micros` (NULL, no budget, on every existing row) and the table `budget_alerts`.
  Gateway errors may carry extra headers and fields (402 is typed `insufficient_quota`).
- Migration `0010_cost`: `usage_daily` gets `cost_micros`, `unpriced`, `cost_reported` and
  `cost_estimated` (0 on existing rows), `provider_models` gets `price_ref` (the confirmed OpenRouter
  id). Clearing every price of a model clears its price source.
- Anthropic's native usage names (`input_tokens`, which leave the cache out) now count cache reads and
  writes into the prompt, like the OpenAI shape.
- The Docker commands on **Add a machine** and in the guide start with `sudo` (said once: leave it out
  as root or in the `docker` group), and the AMD command puts each `--group-add` on its own line.

### Fixed
- `/v1/models` lists a model only when a call from that key could be served: a `fallback` key reaches
  the cloud only after a local tier, so a route whose cloud tier comes first and whose deployment is
  stopped is no longer listed for it.
- An engine's or provider's own `Retry-After` on a 429 or 503 reaches the client with the answer.
- A cloud request a budget refused before anything was sent is counted under that provider (at no
  cost), not as local.
- A budget can no longer be set on a provider inside your network: requests to it cost nothing and
  it was never enforced (422 `not_cloud`).
- Stale text: the Users and Audit pages, the session limits on *My account* (now the server's own
  settings) and the sign-out messages; the audit log can be filtered by API keys, machines,
  workloads, deployments, models, recipes, routes, providers and budget alerts.
- Every page names itself in the browser tab ("API keys · Forgeyard"). After the guide, the tab used to
  keep the guide page's title on every page that followed.
- Gemini's thinking tokens are counted and priced. Its OpenAI-compatible endpoint shows them only in
  `total_tokens`, so the gateway counted a `gemini-2.5-flash` answer at less than half of what Google
  bills (found by a real request); the difference now counts as reasoning, priced as output.
- `/v1/models` no longer lists a model whose deployment was stopped, so clients stop offering a model
  that can only answer 503. It stays listed while its replicas are starting or restarting, and for keys
  that may use the cloud when its route has a cloud tier to spill to (or a provider inside your
  network). `GET /v1/models/{name}` answers 404 "is stopped" for it; calling it still answers 503 with
  the reason.


## [1.1.1] — 2026-11-11

AMD on real hardware. Fixed against a real Strix Halo machine (Radeon 8060S, gfx1151 APU, ROCm 7.0.2, amd-smi 26.0.2), where the agent image now reads the card fully through the amdsmi library.

First run on a real AMD machine (Ryzen AI MAX+ 395 / Radeon 8060S, gfx1151, ROCm 7.0.2, amd-smi
26.0.2, agent image 1.1.0); its tool output is now a test fixture (`tests/fixtures/strix-halo-gfx1151-amdsmi26`).

### Fixed
- **amd-smi 26 crashed the AMD collector** (`'str' object has no attribute 'get'`), so the agent fell
  back to `rocm-smi`. amd-smi prints `"N/A"` where a value or a whole section (`"usage": "N/A"`) is
  not supported; every section is now read defensively, in both the `{"gpu_data": [...]}` and the
  bare-list shapes. What could not be read is listed in the card's `detail.missing` instead.
- **The card's name was `N/A`.** A specific market or board name is used first; an APU whose
  names are generic ("AMD Radeon Graphics") takes the GPU from the CPU's brand string
  ("AMD RYZEN AI MAX+ 395 w/ Radeon 8060S" → "AMD Radeon 8060S"). A discrete card never does.
- **The key was `amd:0x0`.** amdsmi's UUID is the device id plus the card's serial number, and an
  APU has no serial, so `00ff1586-0000-1000-8000-000000000000` and rocm-smi's `0x0` are the same on
  every Strix Halo. A card is now keyed by its UUID only when it has a serial, else by its PCI address,
  and the key is the same whichever tool read it (a rocm-smi reading rebuilds amdsmi's UUID). The keys
  an older agent used go along in `detail.aliases`; the server then moves the card's row, its GPU
  allowlist entry and the claims of replicas running on it to the new key (audited as
  `machine.gpu_keys_changed`). It does so only for a key that disappeared, of the same vendor,
  claimed by exactly one card; anything ambiguous fails closed as before.
- **The driver showed the kernel version** (`7.0.0-38-generic`; amd-smi's is a whole `uname -v`).
  AMD cards report the ROCm version (from `<rocm>/.info/version`, else amdsmi, else
  `amd-smi version`); the Machines page and `forgeyard agent inventory` label it "ROCm" /
  `rocm=`. The kernel driver's string is kept in `detail.amdgpu_driver`.
- **The `amdsmi` library was never used in the agent image**, although the mounted ROCm ships it in
  `/opt/rocm/share/amd_smi`. When `import amdsmi` fails, the agent loads that copy (as `amd-smi`
  itself does) with `ROCM_PATH` pointing at that ROCm; any failure (missing or mismatched
  `libamd_smi.so`, a Python it does not support) is a reason and the CLI is used. What the library
  prints, from Python or from its C++ code on file descriptor 1, goes to stderr (`inventory --json`
  stays valid JSON).
- **The agent image lacked libdrm**, which `libamd_smi.so` loads at run time (`libdrm.so.2`, and the
  unversioned `libdrm_amdgpu.so` for the marketing name): amdsmi from the mounted ROCm then read the
  memory but no ASIC information ("Fail to open libdrm.so.2"). The image installs `libdrm2` and
  `libdrm-amdgpu1` with that link; the smoke test loads both.
- **A partial answer no longer wins.** That half-working amdsmi was taken as the answer: no name, no
  `gfx` target, no unified-memory flag. Now, while a card lacks its PCI address, gfx target, memory
  size or a name, the next sources fill the gaps field by field (amd-smi, rocm-smi, then the KFD
  topology, which alone gives the address and gfx target of a single GPU); the collector's source
  names every one that contributed (`via amdsmi+kfd`), what stays unknown is said, and the live
  metrics keep the merged keys.
- **The AMD `docker run` failed with `Unable to find group render`**: Docker looks group names up in
  the image. The Machines page, the guide and the image smoke test use the host's numeric ids,
  `--group-add "$(getent group video | cut -d: -f3)" --group-add "$(getent group render | cut -d: -f3)"`.
- **`docker run … forgeyard-agent:<version> agent inventory` failed**: the image's command already is
  `forgeyard agent`. The guide shows `… forgeyard-agent:<version> inventory`, and a redundant leading
  `agent` is now accepted.

## [1.1.0] — 2026-11-11

Easier to start and safe on the network: a first-run checklist and recommended models, an agent key guard in front of every model replica, HTTPS from Forgeyard's own CA, secrets encrypted at rest, a one-line agent install, an agent container image and a user guide in English and Traditional Chinese. Accepted on the real 8×A100 host (one shared card) plus a CPU machine.

### Added
- **Key guard in front of every model replica.** vLLM 0.32's `VLLM_API_KEY` only covers `/v1`, `/v2`,
  `/inference` and `/cohere`; `/invocations`, `/rerank`, `/pooling`, `/score`, `/classify` and
  `/tokenize` answered anyone who could reach a replica's port. Now the engine listens on loopback
  only (a process binds `127.0.0.1`, a container is published on `127.0.0.1:<internal port>`), and the
  agent listens on the replica's published port with a small streaming reverse proxy that requires
  `Authorization: Bearer <internal key>` on every path and method (401 `replica_key_required`
  otherwise; constant-time comparison). SSE, chunked and multipart bodies stream both ways; a client
  disconnect closes the engine's connection; hop-by-hop headers are dropped; an engine that is down
  gets the connection closed unanswered, so the gateway fails over as before. Health checks go to the
  engine's loopback port; nothing is open on the guard. The same mechanism for every recipe (the
  engines' own key variables stay as defence in depth; a recipe without `api_key_env` is guarded too).
  An adopted replica's guard opens again once the server has sent its key; while the agent is down the
  replica is unreachable from outside. Replicas an older agent started are restarted behind a guard;
  a process engine found listening beyond loopback is stopped and failed. Agent feature
  `replica_guard`; with it the server gives every model replica a key (`env` null when the engine
  reads none). The deployment page shows "key guard" per replica. `h11` is listed as a dependency (it
  was installed already).
- **Limits an admin sets on someone else's key are locked**: the owner can no longer change that
  value (403 `limit_locked`), can still revoke the key and set the other limit; the API keys page shows
  a lock with the admin's name, disables the field for the owner and offers admins *Unlock* (clearing
  the value, back to the default). Locking and unlocking are audited (`api_key.changed` with `locked` /
  `unlocked`). Migration `0006_key_locks`.
- `scripts/accept_m4.py`: the vLLM paths (`/invocations`, `/rerank`, `/pooling`) on every replica
  port are PASS checks expecting the guard's 401 (they were INFO lines), and a client's API key on a
  replica port must get 401 too; model allowlists are checked for real (a key limited to one deployment
  lists and reaches only that one, 403 `model_not_allowed` for the others; a key with no list made
  before the deployments sees and reaches all of them).
- **Get started** checklist, the home page after sign-in until it is done or hidden, and always
  under the account menu: six steps for admins and operators (add a machine, choose its GPUs, add a
  model, deploy it, create an API key, call `/v1`), three for users (create a key, call `/v1`, see
  usage). Each step's state comes from real state: a machine online; every machine with GPUs has an
  allowlist or a saved "all of them" (read from the audit log); a catalog entry; a deployment with a
  ready replica; an active key of the person's own; a request with one of their keys through the
  gateway; for users, having opened Usage. Steps only admins can do say so to operators. A Python
  and curl example for this server's `/v1` uses the ready deployment (chat first) and the key from
  `FORGEYARD_API_KEY`. `GET/PUT /api/onboarding`, `POST /api/onboarding/seen`; hiding is stored per
  person in the new `users.preferences` (migration `0007_preferences`).
- **Recommended models** on Add a model, from `forgeyard/models/recommended.yaml` (27 entries in four
  groups: Qwen3, other open chat models, speech to text, embeddings and rerank; Gemma 4 E2B, E4B,
  12B, 26B-A4B and 31B need no token, and vLLM 0.32.0 has both of their architectures), checked at load
  (catalog names, `hf://` sources, groups, a built-in recipe that serves the task and format, a GGUF
  file for GGUF entries only, a CPU variant for CPU entries, engine arguments) and by
  `scripts/check_recommended.py` against Hugging Face. Gated entries (Gemma 3, Llama) are marked as
  needing a token and the licence. `GET /api/models/recommended` (admins).
- **Hugging Face search** through the server: `GET /api/models/search?q=&task=&format=&limit=`
  (admins), one request per Hugging Face pipeline tag of the task (embeddings: feature-extraction
  and sentence-similarity; rerank: text-ranking and text-classification), over the guarded fetcher to
  the configured `HF_ENDPOINT` only, 10 s timeout, results trimmed (no chat templates), merged and
  sorted by downloads (for rerank, names containing "rerank" first), cached 5 minutes, 30 searches per minute per person; 503 `hub_unreachable`
  when Hugging Face cannot be reached. A result on the recommended list is added the way the list
  says.
- **Inspecting a model suggests how to run it**: `POST /api/models/inspect` also returns the recipe
  (the one asked for if it fits, else the first that serves the model), the device (GPU when an
  online machine has an allowed GPU, else the CPU when the recipe has a CPU variant), the estimate
  with the recipe's defaults, and the scheduler's verdict per machine, so the page shows "fits on …"
  before the model is added. The deploy page takes `?recipe=` and `?device=` from "Deploy it".

- **HTTPS out of the box, from Forgeyard's own certificate authority.** On the first start the server
  makes a CA (EC P-256, 10 years, key 0600 in `data/tls`) and a server certificate signed by it
  (397 days), naming `PUBLIC_URL`'s host, `ALLOWED_HOSTS`, `TLS_EXTRA_NAMES`, the host name, the
  machine's own addresses and loopback. It is renewed 60 days before expiry, or when a name is
  missing; a running server checks twice a day and switches certificates without a restart. Your own
  certificate: `TLS_CERT_FILE` / `TLS_KEY_FILE` (reloaded when the files change), with `TLS_CA_FILE`
  for the CA agents pin. A missing CA key next to existing certificates stops the start instead of
  making a new CA. See [docs/https-and-trust.md](docs/https-and-trust.md).
- **Agents pin the CA.** The join command carries `--ca-fingerprint sha256:…`. The agent fetches the
  CA, refuses it unless the fingerprint matches, joins and connects over `https://` / `wss://`
  verified against that CA only (not the system store), and keeps it as `server-ca.pem` in its state
  directory. `--ca-file` pins a CA file instead. **`forgeyard agent trust --server https://…
  --ca-fingerprint …`** switches an agent that joined over plain HTTP, keeping its credential. An old
  agent that cannot connect logs that command.
- **Trust this server** (`/trust`, public): why the browser warns, in plain words; the CA's
  fingerprint and expiry; downloads as PEM and DER; steps for Windows, macOS, Linux (Chrome and the
  system store), Firefox, iOS and Android, with the device's own steps opened first; curl and Python.
  Admins also see the server certificate's names and expiry, and the trust command. Linked from the
  sign-in page, the account menu, and the Machines page when machines are offline.
  `GET /api/tls`, `/api/tls/ca.pem` and `/api/tls/ca.crt`.
- `/v1` examples on the API keys page and in *Get started* trust the CA when the server uses its
  own: `curl --cacert forgeyard-ca.pem`, and the OpenAI SDK with
  `http_client=httpx.Client(verify=ssl.create_default_context(cafile="forgeyard-ca.pem"))`.
- **Secrets encrypted at rest**: Hugging Face tokens, model replicas' internal keys and workload
  environment values are stored with AES-256-GCM, each bound to its column, under a key that is not
  in the database: `data/secret.key` (0600, made on the first start), `SECRET_KEY_FILE`, or
  `FORGEYARD_SECRET_KEY`. Migration `0008_encrypt_secrets` encrypts existing rows (SQLite and
  PostgreSQL); a plain-text value afterwards is an error. The database records the key's id, so a
  missing or wrong key stops the start with what to do. `python -m forgeyard secrets reset --yes`
  starts over after a lost key: Hugging Face tokens dropped, model replicas placed again with new
  keys, and lost environment values emptied, with an event on each workload.
- **Engine images pinned by digest**: every built-in recipe image is `repo:tag@sha256:…` (the
  multi-architecture index digest of the tag, checked for linux/amd64 and, where a variant claims
  aarch64, linux/arm64). The agent pulls and runs the digest; the UI shows the tag.
  `scripts/pin_images.py` checks the digests against the registries, and `--write` re-resolves
  them when an engine is bumped.

- **Agent config file**: `/etc/forgeyard/agent.toml` (or `--config PATH`, `FORGEYARD_AGENT_CONFIG`) holds
  every agent setting: server, CA pin, name, labels, state directory, and under `[workloads]` the
  workload account, work directory, port range, bind address, container engine, limits and log size,
  under `[models]` the cache, local directories and private hosts. Each setting also has a
  `FORGEYARD_*` variable; a flag wins over the environment, the environment over the file (labels
  merge key by key). A wrong file is refused with every problem named (unknown settings with the
  closest name, wrong types, bad values, relative paths, two pins). `forgeyard agent init` writes a
  commented file from what it detects (GPUs, Docker or Podman and NVIDIA support, systemd, running in
  a container, a workload account) and prints it; `agent config [--get KEY]` shows the settings in
  effect and where each came from; `agent join` joins with the file's settings and exits.
- **One-line install served by the server**: `GET /install.sh` (HTTPS only, public like the CA). The
  command on the Machines page first downloads the CA, checks its SHA-256 against the fingerprint
  with `sed`, `base64` and `sha256sum -c` (no openssl), and only then fetches the script over a
  connection verified against that CA. The script (POSIX sh, shellcheck-clean) checks the system,
  downloads the agent **from the server** (`GET /install/forgeyard-<version>-py3-none-any.whl`, built
  from the running code, so the agent always matches the server; its SHA-256 is in the script),
  installs it in `/opt/forgeyard/venv` with uv, else a Python 3.13 already there, else after
  installing uv, links `/usr/local/bin/forgeyard`, creates the `forgeyard-run` account, writes
  `agent.toml` with `agent init`, joins, and installs the `forgeyard-agent` systemd service
  (`KillMode=process` so workloads survive agent restarts, `Restart=always`, no restart after a refused
  credential). Without systemd it says how to run the agent. Run again it upgrades and keeps the
  settings and the credential; `--uninstall [--purge]` removes it.
- **Agent container image**: `Dockerfile.agent` (multi-stage, base images pinned by digest, the same
  wheel, nvidia-ml-py, the docker CLI, tini, the `forgeyard-run` account, rlimits). Configured by a
  mounted `agent.toml` or `FORGEYARD_*` variables; joins on the first start with
  `FORGEYARD_JOIN_TOKEN` and keeps the credential in a volume. CI builds it and runs
  `scripts/agent_image_smoke.sh`: its contents, inventory and init in simulation, a real join to a
  server on the runner, and a re-created container that stays the same machine.
- **Add a machine** offers three ways, each with the token and the pinned fingerprint: one-line
  install (recommended), Docker (NVIDIA, AMD or CPU only, with the build command) and manual (a config
  file and the commands).
- **User guide** in English and Traditional Chinese (`docs/guide`, `docs/guide/zh-TW`, the same
  structure): quick start, concepts, how-to, troubleshooting from real incidents, and a reference of
  every server and agent setting. Served in the app at `/guide/<lang>/<page>` (public, rendered on the
  server without raw HTML or images, works offline) with a language switch and copy buttons; "How do
  I…?" links on Machines, Models, API keys, Get started and Trust this server, and a Guide entry in
  the account menu and on the sign-in page. `GET /api/guide`, `/api/guide/{lang}/{page}`. New
  dependency: `markdown-it-py`.

### Changed
- **A joined agent started again with its join settings just starts**: a join token is ignored (and
  the log says so) when the machine already joined the same server, so a container's
  `--restart always` or a re-run install never fails; server and CA values from the file or the
  environment that differ from what the machine joined are reported and ignored (`agent trust`
  changes them); a different pin given as a flag is still refused.
- The README is short and points to the guide; the details it held moved to `docs/design.md`
  (and `docs/design.zh-TW.md`).
- **HTTPS is the default.** Plain HTTP only with `TLS=off`, meant for running behind a proxy that
  terminates TLS (nginx and Caddy examples in the docs); while pages still arrive over plain HTTP,
  every admin sees a warning at the top of each page, and the startup log warns too. Session cookies
  are `Secure` under HTTPS (also behind a trusted proxy that says `X-Forwarded-Proto: https`).
  `Strict-Transport-Security` is sent only with your own certificate: with Forgeyard's CA the
  certificate warning must stay clickable until a device trusts the CA.
- An `http://` `PUBLIC_URL` kept from 1.0 is read as `https://` while TLS is on, with a warning, so
  join commands, set-password links and the gateway address keep working.
- New dependency: `cryptography` (CA, certificates, AES-GCM).
- `scripts/accept_m3.py` and `accept_m4.py` default to `https://127.0.0.1:7860` and take `--cacert`;
  the SDK gets the CA through its `http_client`.
- `npm run dev` proxies the API to `https://127.0.0.1:7860`.
- Spreading a deployment's replicas over machines is documented as the default (unchanged).
- Every empty page says what it is for and offers the next action: Machines (Add a machine, with
  how joining works), Workloads (New workload, or serve a model instead), Models (add a model first
  when the catalog is empty, else deploy one), the catalog, the deploy page with an empty catalog,
  API keys (Create a key), Usage (create a key, open the Playground) and the Playground (deploy a
  model, or who to ask). The Models page no longer says replicas answer only on their own ports.
- The Machines page's button reads "Add a machine", like the checklist.

### Fixed
- Tests no longer leave process workloads running: FY-RG-008/009 and the other tests that start
  real processes as the workload user only removed their directory when a scenario failed half-way,
  so on a busy host two stand-in engines (one on 0.0.0.0) kept running as `nobody`. They now kill
  what still runs from their directory, and two fixtures catch any test that leaves a process
  behind (killed, and reported as that test's error) plus leftovers of earlier runs.

## [1.0.0] — 2026-11-10

The MVP: milestones M0 to M4, each accepted on a real 8×A100 host (one shared card) plus a CPU machine.

### Added — M4: unified API (the MVP)
- **Gateway** at `/v1` on the server's own port, OpenAI-compatible: `GET /v1/models` (and
  `/v1/models/{model}`), `POST /v1/chat/completions`, `/v1/completions` (SSE streaming passed through
  as it arrives), `/v1/embeddings`, `/v1/rerank`, `/v1/score`, `/v1/audio/transcriptions` and
  `/translations` (multipart, the model field rewritten, the audio untouched). Only API keys open it,
  never the console cookie; no CSRF rule there, the host check applies; no CORS. Errors in OpenAI's
  shape: 401, 403 (model not allowed), 404 (unknown model), 400 (wrong endpoint), 429 with
  `Retry-After`, 503 (no ready replica, with each replica's state), 502, 504.
- **Routing**: least requests in flight per ready replica, ties in turn; a replica that cannot be
  connected to is skipped before anything reaches the client and tried last until its agent reports
  it ready again (at most 15 s); a client that disconnects closes the upstream request.
  `GATEWAY_CONNECT_TIMEOUT` (5 s), `GATEWAY_READ_TIMEOUT` (600 s), `GATEWAY_MAX_BODY_MB` (32).
- **API keys**: `fyk_` + 256 random bits, shown once (with curl and Python `openai` examples), stored
  as SHA-256 with a 12-character prefix; optional expiry and model allowlist; rpm and tpm per key, with
  admin-set defaults and caps (`GATEWAY_DEFAULT_RPM`/`_TPM`, `GATEWAY_MAX_RPM`/`_TPM` as initial
  values); revoke, expiry and a disabled owner take effect on the next request. Everyone manages
  their own keys; admins list and revoke all keys and change any key's limits. Audit events
  `api_key.created`, `api_key.changed`, `api_key.revoked`, `api_key_limits.changed`.
- **Limits**: sliding 60-second windows per key in the server's memory; tokens from the answers'
  `usage` (for streamed chats the gateway sets `stream_options.include_usage` and strips that chunk
  unless the client asked for it); `max_tokens` held while a request runs.
- **Usage statistics** per UTC day, source (API key or console), key, user and model: requests,
  errors, limit refusals, prompt and completion tokens, latency histogram (p50/p95); written every
  5 s (`USAGE_FLUSH_SECONDS`). `GET /api/usage` (own; admins everyone's), per deployment on its page.
- **Internal replica keys**: every model replica gets a random key per placement; the agent passes it
  to the engine through the environment only (`api_key_env` in recipes: `VLLM_API_KEY` for vLLM,
  `LLAMA_API_KEY` for llama.cpp, `API_KEY` for speaches), keeps it in memory only, and sends it with
  health checks (speaches guards `/health`); the gateway and *Try it* send it upstream. Never in the
  API, specs, events or logs. Agent feature `replica_keys` (protocol v1, compatible).
- **Playground** in the console (`/api/playground/…`, session + CSRF): chat with streaming,
  embeddings, rerank, speech to text; no API key is created; counted as "console".
- Pages **API keys**, **Usage**, **Playground**; a deployment's page shows its `/v1` model name and
  endpoint, its usage and each replica's requests and whether its engine requires the internal key.
- `scripts/accept_m4.py` (makes its own venv with the official `openai` SDK when needed): the
  real-hardware run.
- Migration `0005_gateway`. `httpx` is a runtime dependency; `openai` a dev dependency (tests).

### Changed — M4
- The request guard is a pure ASGI middleware (streamed answers pass straight through).
- Replicas of one deployment are spread over machines before binpacking.
- *Try it* sends the replica's internal key.

### Fixed — M4
- A process replica whose wrapper died left its engine running and holding the port, so every restart
  failed. Leftovers of the process group were only recognised by a marker in `/proc/<pid>/environ`,
  which a root agent in a container without `CAP_SYS_PTRACE` cannot read for another user's
  processes; the group itself is used then (unless its id was reused).

### Added — M3: model deployment
- **Catalog** of models (admins): `hf://<org>/<name>` pinned to the commit a revision resolves to, a
  GGUF file from an admin-allowed host, or `local://` under admin-allowed directories. Models are
  inspected without downloading the weights: file list and sizes, `config.json`, parameter counts
  from the safetensors headers, the GGUF metadata and exact tensor sizes by HTTP range reads. Tokens
  for gated repositories are used for the inspection only. Per-recipe engine arguments per model.
- **Recipes** as YAML (built-in and admin-added): tasks, formats, protocol per task, parameters,
  estimate method, health check with a start period, and variants per vendor / compute capability /
  gfx target / driver, each a pinned image or a pinned, SHA-256-checked release for a process.
  Built in: `vllm` (vLLM 0.32.0), `vllm-pooling` (embeddings and rerank on the same image),
  `llama-cpp` (b11977: CUDA, ROCm and CPU images, and a CPU process variant) and `faster-whisper`
  (speaches 0.8.3).
- **Estimates** before deploying: weights from parameters x bytes (FP8 aware) or GGUF tensor sizes,
  KV cache from layers x KV heads x head size x tokens, logits buffer, recipe overhead, CUDA context.
  A declared `vram` overrides it.
- **Scheduler** for model deployments: filter (variant for the hardware and driver, runtime,
  allowlist, memory), score (binpack, then a machine with the model already cached). Memory is the
  card's free memory as reported, minus reservations not yet visible there, minus a headroom
  (`VRAM_HEADROOM_MIB`, 512). Refused with every machine's reason and shortfall when nothing fits.
- **GPU sharing** (`share: vram`) enforced by reservation; vLLM's `--gpu-memory-utilization`
  computed from the reservation and the card's total. Replicas on one card start one at a time.
  Workloads can declare `gpus.vram` and `gpus.share` too; M2 workloads keep their behaviour.
- **Deployments**: a service workload (runtime `model`, rendered per replica for its machine and
  variant) plus a **gateway route** (served name, protocol, upstream model name) for M4;
  `GET /api/routes`. Each replica is reachable on its own port meanwhile; **Try it** sends one small
  request in the route's protocol (a bundled public-domain clip for speech).
- **Agent model cache** (`--model-cache DIR`): Hugging Face cache layout keyed by source and
  revision, shared by replicas, resumable downloads verified by SHA-256 or git blob id, progress
  reported, cancelled when unwanted, read-only files, the model's directory mounted read-only into
  containers (the only volume ever mounted); engines for process variants unpacked safely. Tokens
  stay in the agent's memory. `--model-local-dir`, `--allow-private-model-hosts`.
- **SSRF guard** for every model request on server and agent: https, every resolved address public
  (no private, loopback, link-local/metadata, CGNAT, reserved), connections pinned to the checked
  address, every redirect re-checked, credentials dropped when a redirect leaves the host.
- Models pages: deployments (download progress, endpoints), catalog and recipes (add a model with an
  inspection preview, custom recipes, model sources), deploy form with a live estimate and placement
  preview, deployment page (estimated vs live memory, endpoint, try it, output, events).
- API `/api/models` (+ `/inspect`), `/api/recipes`, `/api/model-sources`, `/api/deployments`
  (+ `/estimate`, `/stop`, `/start`, `/try`), `/api/routes`. Audit events `model.added`,
  `model.changed`, `model.removed`, `recipe.created`, `recipe.updated`, `recipe.deleted`,
  `model_sources.changed`, `deployment.created`, `deployment.stopped`, `deployment.started`,
  `deployment.deleted`.
- Agent protocol v1 extended compatibly: feature `models`; desired replicas carry a rendered spec,
  the model (with a token when needed) and an engine; status carries download progress and the model
  cache. M2 agents get specs without the new fields.
- `scripts/accept_m3.py`: the real-hardware run.
- Migration `0004_models`.

### Changed — M3
- The `/deployments` path now opens Models.
- Health checks have `start_period`: failures before the first success do not count during it.
- The agent's reconciler only holds new starts back while replicas are being stopped (a slow start,
  such as an image pull or a download, no longer delays other replicas).
- A container whose image is not on the machine yet still starts when the docker CLI's credential
  helper (`credsStore` / `credHelpers`) fails under the agent. That failure stopped even public
  images, such as the llama.cpp one on the first real run. The agent now pulls once more with a
  copy of the CLI config that leaves out the helpers and keeps everything else, then starts the
  container. Other start failures are reported as before.

### Added — M2: generic workloads
- Workloads: **services** (run until stopped, health-checked, restarted with backoff) and **tasks**
  (run to the end; `retries` with doubling backoff; `max_duration` stops and fails a run), 1-16
  fixed replicas, as a **container** (Docker or Podman CLI) or a **process**. A small explicit spec:
  name, kind, runtime, env, resources (cpu, memory, gpus by count or by index, vendor), ports, health,
  restart, max_duration, retries, replicas, machine.
- Placement: the chosen machine, or the first online machine with the runtime, free allowed GPUs and
  the declared CPU and memory. GPUs are exclusive. What does not fit waits as *pending* with the
  reason and is placed when room appears (also by a background sweep).
- Per-machine **GPU allowlist** (`PUT /api/machines/{id}/gpu-allowlist`, admins; Machines page →
  Change GPU access). Cards outside it are never assigned and are marked *not for Forgeyard*; a card
  in use cannot be taken off; audit event `machine.gpu_allowlist_changed` with before and after.
- Isolation: workloads start from an empty environment (never the agent's); GPU visibility by UUID
  (`CUDA_VISIBLE_DEVICES`/`NVIDIA_VISIBLE_DEVICES`, `ROCR_VISIBLE_DEVICES` + `HIP_VISIBLE_DEVICES`)
  for processes, `--gpus "device=<uuid>"` / CDI / `--device /dev/kfd` + the assigned render node for
  containers; empty lists and `NVIDIA_VISIBLE_DEVICES=void` without GPUs. Containers run with
  `--security-opt no-new-privileges`, never `--privileged`, ports published on one address.
- A root agent runs process workloads only as `--workload-user` (refused without one). Processes get
  their own process group, a systemd scope with CPU/memory limits on systemd hosts, rlimits otherwise.
- Desired-state reconciliation: the server sends each agent the full list of its replicas (spec and
  generation) on connect and on change; the agent converges, adopts what it started after a restart
  (pid + start time + boot id; container labels), never starts anything twice, stops before it
  starts, and reports per-replica status (pending, starting, running, healthy, unhealthy, backoff,
  exited, failed, stopped).
- Output: kept per replica on the agent (`--log-max-mb`, 10 MB), live tail on the workload page
  (server asks the agent over the WebSocket), last 100 lines kept on the server when a replica ends.
- Agent protocol v1 extended compatibly: `features` in hello/welcome, and `desired`, `status`,
  `logs_request`, `logs`. M1 agents keep working without work; M2 agents on an M1 server only report
  hardware.
- Agent options `--workload-user`, `--work-dir`, `--port-range`, `--bind-address`,
  `--container-engine`, `--limits`, `--log-max-mb`, `--no-workloads`; `forgeyard agent runtimes`.
- Workloads page (list with replicas, machine, GPUs, addresses), New workload form (with the spec it
  sends), and a workload page with replicas, events, live output, stop / start / delete.
- API `/api/workloads` (list, create, get, stop, start, delete, replica logs). Admins and operators
  run workloads; users see them without environment values or output. Audit events
  `workload.created`, `workload.stopped`, `workload.started`, `workload.deleted`.
- `scripts/gpu_probe.py`: which NVIDIA GPU a workload sees, through the CUDA driver only.
- Migration `0003_workloads`.

### Changed — M2
- The *Deployments* placeholder became **Workloads** (`/deployments` redirects); model deployments
  come with M3.
- The AMD collector records the KFD `unique_id` (as `rocr_uuid`) and `drm_render_minor` per card.
- Revoking or removing a machine sends its replicas back to pending (placed elsewhere, or waiting).

### Added — M1: machines join
- Agent in the same package: `python -m forgeyard agent` (also `python main.py agent`). It joins
  with a one-time token, keeps a WebSocket to the server and reconnects by itself (exponential
  backoff with jitter, at most 15 s).
- Join tokens: created by admins on the Machines page, single use, valid 15 minutes, shown once
  and stored as a SHA-256 hash, with the exact command to run. Unused tokens can be cancelled.
- Per-machine credential issued at join, stored hashed on the server and in a 0600 file on the
  machine. Revoking or removing a machine kills the credential and closes its connection at once.
- Agent protocol v1 over `/agent/v1/stream` (JSON `hello`, `heartbeat`, `inventory`, `welcome`,
  `error`, with application close codes), and `POST /agent/v1/join`. Agents authenticate with a
  Bearer credential only. A browser cookie never counts, a request with an `Origin` header is
  refused, and the host check (421) now covers WebSocket handshakes too.
- Heartbeat every 10 s. A server-side sweep marks a machine offline after 30 s of silence and
  closes the dead connection; machines start offline after a server restart.
- Inventory collectors: NVIDIA via NVML (`--extra nvidia`), AMD via the `amdsmi` library, the
  `amd-smi` CLI or `rocm-smi` (gfx target as `arch`; unified-memory APUs such as gfx1151 detected
  from the gfx target or the KFD topology), and CPU and RAM from `/proc`. All read-only, all fail
  soft.
- `python -m forgeyard agent inventory [--json] [--raw]` shows what the agent detects without
  joining. `--simulate-inventory` (with `FORGEYARD_AGENT_SIMULATION=1`) replays a fixture. Fixtures
  ship for 8 × A100 80GB, 2 × RTX 4090 and a Strix Halo APU, and the server marks such machines
  as simulated.
- Machines page: fleet totals, and for each machine its status, last heartbeat, agent version,
  labels, and every card's vendor, model, arch, free / total memory, unified-memory badge,
  driver, utilisation and temperature. It refreshes every 5 s. Admins add, revoke and remove
  machines; everyone signed in can look.
- Audit events `machine.join_token_created`, `machine.join_token_cancelled`, `machine.joined`,
  `machine.join_refused`, `machine.revoked`, `machine.removed`.
- Settings `AGENT_HEARTBEAT_SECONDS` (10) and `AGENT_OFFLINE_SECONDS` (30).

### Added — M0: skeleton and sign-in
- FastAPI server with SQLAlchemy 2 and Alembic (migrations run at startup); SQLite by default,
  PostgreSQL through `DATABASE_URL`.
- React + TypeScript + Vite web UI served by the server: setup, sign-in, request an account,
  set password, Machines and Deployments (empty until M1/M2), Users, My account and sessions,
  Audit log.
- First run: a one-time setup token printed in the log and kept in a 0600 secrets file, or an
  owner from `ADMIN_USERNAME` / `ADMIN_PASSWORD`.
- Accounts with roles admin, operator and user; a protected owner; argon2id passwords with a
  minimum length and a common-password check; admin-created accounts set their own password
  through a one-time link; optional self-registration with admin approval.
- Server-side sessions: sign-out, password change, disabling an account and admin sign-out end
  them immediately; 2 h idle and 7-day absolute limits; per-session sign-out.
- Host check (421), CSRF protection on API writes, per-IP request budget and sign-in backoff that
  never locks an account for good and never signs anyone out.
- Audit log of sign-ins and account changes.
- CI: ruff and pytest on SQLite and PostgreSQL 17, frontend lint, typecheck, tests and build.
