"""The agent <-> server protocol, shared by both sides.

Transport: the agent dials out over WebSocket to /agent/v1/stream and authenticates with
`Authorization: Bearer <machine credential>`, or (1.7.1, #466) with a signed one-time challenge:
`Authorization: Forgeyard-Key …` (see CHALLENGE_PATH; design.md "Machine identity"). Every message is one JSON
object with the protocol version `v` and a `type`:

agent -> server
  hello      first message on every connection: agent version, host, labels, whether the
             inventory is simulated, and the full inventory. (1.4.2) `runtime_info.ports` ({low, high}):
             the host port range replicas are published on, which placement counts; older servers drop it.
             (1.4.2) `install`: how the agent runs (agent/how_it_runs.py: its container's `docker run`
             options, install.sh, or a checkout), for its update command; no secrets. Older servers ignore it.
             (1.4.5) `runtime_info.address`: the address replicas are published on (what the gateway dials), and
             `runtime_info.connection` ({address, port}): the agent's own end of this connection, which the
             server compares with the peer it sees (same: the agent runs on the server's host) and does not
             keep. Older servers drop both. (1.7.1, #468) `runtime_info.limits` ({workloads, images?,
             processes?}): what the machine's own agent settings let it run (workloads/imagerules.py); older
             servers drop it. A replica the agent refuses for it reports `code` image_not_allowed or
             process_not_allowed in its status (older servers ignore the field)
  heartbeat  every 10 s: only the values that change (free/used memory, utilisation, temperature). (1.7.2, #283)
             `replicas`: each live replica with GPUs and the memory its own processes hold there
             ({id, used, peak, gpus: [{key, used}]}, bytes; or {id, code, reason} when it cannot be measured; see
             agent/gpu_memory.py); older servers ignore it, older agents leave it out
  inventory  the full inventory again, sent when the hardware changed

  status     (M2) replica states: after every desired, and whenever one changes. `full` lists
             every replica the agent knows. (M3) a replica may carry `download` progress, and the
             message `model_cache` (free space, the cached models) when that changed. (1.3.1) an
             image pull is reported as a `download` with phase "image" (see "pull_progress"). (1.4)
             `model_cache.engines` lists the engine archives unpacked there (first 16 hex digits of
             their SHA-256); older servers ignore it. (1.5.0, "start_times") a replica that became ready carries
             `start` {seconds, phases}: how long that start took. (1.7.1) a replica whose container an agent before 1.7
             started on the container engine's default network carries `default_network: true` until it starts
             again (machines/default_network.py); older servers ignore it
  logs       (M2) answer to a logs_request: the last lines of a replica's output
  image_loaded (1.4) answer to image_load: ok or why not, and each image loaded (id, tags, content id)
  relay_sent (1.4.1) answer to relay_send: how the send of a cached model file ended (ok, or not_found |
             busy | corrupt | failed, and why)
  image_listed (1.4.1) answer to image_list: the images in the agent's container engine
  image_saved (1.4.1) answer to image_save: how the send of an image ended, and which image it was
  image_removed (1.4.2) answer to image_remove: removed (the image, the bytes freed, the space after) or why not
  cert_request (1.4.5, "guard_tls") a CSR for the key the agent's replica guards serve TLS with
  gpu_check  (1.4.5, "gpu_check") whether a new process can still open the machine's GPUs, when that changed
             (see FEATURE_GPU_CHECK); hello's `runtime_info.gpu_check` carries it too
  cache_removed (1.4) answer to cache_remove / cache_prune: ok, the bytes freed or why not, and the
             model cache as it is afterwards. (1.4) `model_cache` also lists each model with its size
             (`models`, `engines_detail`, `used_bytes`, `partial_bytes`); older servers ignore them
             (1.4, "prefetch") `status.downloads` reports each download asked for in `desired.downloads`:
             {id, state (queued | downloading | done | failed | cancelled), reason, download}

server -> agent
  welcome    answer to hello: machine id and name, heartbeat interval, offline threshold,
             and (M2) the features the server speaks
  desired    (M2) every replica this machine should run, with its full spec and generation; sent
             right after welcome and whenever it changes. The agent converges on it; it is
             idempotent, so a restart or reconnect just converges again. (1.4, "prefetch") beside the
             replicas, `downloads`: what to download into the model cache without starting anything.
             (1.5.0) a replica's `engine_cache` {key, env} and the message's
             `engine_caches`: the engine compile caches the machine keeps
  logs_request (M2) the last N lines of one replica's output
  cache_remove / cache_prune (1.4, "cache_admin") remove one model, or the partial downloads, from
             the agent's model cache; answered by `cache_removed` (agent -> server)
  image_load (1.4, "image_load") an admin uploaded an image file to this machine: fetch it from `path`
             on the server and load it into the container engine; answered by `image_loaded`
  relay_send (1.4.1, "relay_source") another machine needs a model file this agent has in its cache: send it
             to `path` on the server; answered by `relay_sent`
  image_list / image_save (1.4.1, "image_save") list the images in the container engine; `docker save` one
             of them to `path` on the server (an admin copies it to another machine); answered by
             `image_listed` / `image_saved`
  image_remove (1.4.2, "image_remove") remove one engine image by its id (an admin asked); answered by
             `image_removed`
  certificate (1.4.5, "guard_tls") answer to cert_request: the signed certificate chain, or why not
  error      a refused message; the server closes the connection after it
  session_token (1.7.1, #466) {token, expires_in}: a new short-lived token for the relay, upload and tunnel
             requests, sent before the last one expires; only to an agent whose hello carried `agent_key`

(1.7.1, #466) hello's `agent_key: {public_key}` (Ed25519, raw, base64url): on a connection opened with a bearer
credential the server stores the key and clears the credential in the same transaction, and the welcome says
`agent_key: "registered"`; the agent then forgets its credential. The welcome to such an agent also carries
`session_token`. Older servers drop both keys, and the agent keeps its bearer credential.

HTTP (1.4, "relay"): GET /agent/v1/relay/{replica|download}/{id}/model[/{file path}] and …/engine, with
the machine credential as a Bearer token and an optional `Range`: the bytes of a model file or engine
archive the machine's desired state names, streamed from their source by the server, stored nowhere.
(1.4, "relay_images") …/image/manifest and …/image/blobs/<digest>: a pinned engine image's manifest for the
machine's platform, and its config and layers by digest. (1.4, "image_load") GET
/agent/v1/image-upload/<ticket>: the bytes of an image file an admin is uploading to this machine.
(1.4.1, "relay_source") POST /agent/v1/relay-send/<ticket>: the bytes of a cached model file, from the machine
that has it, which the server pipes into another machine's relay GET. (1.4.1, "image_save") POST
/agent/v1/image-send/<ticket>: an image `docker save` writes, chunked, which the server pipes into another
machine's image-upload GET.

Models (M3) extend it the same way: an agent started with a model cache lists "models"; only
then does the server place model deployments there, and its desired replicas carry a rendered
`spec`, the `model` to fetch (with a token for gated repositories, never stored by the agent) and
an `engine` for process variants.

The gateway (M4) adds "replica_keys": a desired model replica then carries `replica_key` ({env,
value}), the internal key its engine must require. The agent keeps it in memory only, puts it in the
engine's environment (never on a command line) and sends it with the replica's health checks.
An agent that also lists "replica_guard" puts its key guard in front of every replica that has a key
(the engine on loopback, the guard on the published port, every path requiring the key); such an
agent gets a key for every model replica, with `env` null when the recipe's engine reads none.

An agent that lists "image_ids" can run an engine image loaded with `docker load` on a machine that
cannot reach the registry: a desired replica whose image is in forgeyard/recipes/images.lock.json then
carries `image_ids` ({ids, content}: the digests and content ids a correct copy can show), next to
`spec` and never inside it, which older agents validate with extra="forbid". They get no such key.

An agent that lists "workload_guard" (1.3) also guards plain service workloads exposed at /x/<name>:
their desired replica carries `replica_key` with `env` null and `strip` true, and its guard removes
the internal key before a request reaches the program. Exposed workloads are placed only on such
agents.

Workloads extend version 1 compatibly instead of bumping it. Each side lists its `features` (the
agent in hello, the server in welcome), and `desired` / `status` / `logs` flow only when both list
"workloads". An M1 agent (no features) keeps working with this server and is never sent work; an
M2 agent talking to an M1 server never sends status, which that server would refuse.

Mixed versions (1.4.5, #170): each side ignores a message type it does not know (AGENT_MESSAGES on the server,
SERVER_MESSAGES on the agent), with one warning per type and connection, and the server leaves out an accelerator
whose `vendor` it does not know (warning, and an "unknown vendor" detection note on the machine) instead of refusing
the hello. A known message that does not validate, or one sent without the feature it needs, is still refused
(4003).

Close codes the agent acts on (4000-4999 are application codes):
  4001 revoked or removed: the credential is dead, stop
  4002 protocol version not supported: upgrade the agent, stop
  4003 a message the server could not accept: reconnect
  4008 the server heard nothing for the offline threshold: reconnect
  4009 another agent connected with the same credential: stop
  1012 the server is restarting: reconnect
"""

from __future__ import annotations

import re

PROTOCOL_VERSION = 1

STREAM_PATH = "/agent/v1/stream"
JOIN_PATH = "/agent/v1/join"
# 1.7.1 (#466): the machine's identity is an Ed25519 key pair (agent/identity.py, machines/agentkey.py). The agent
# asks this path for a one-time challenge, signs it (auth_message) and opens the stream with
# `Authorization: Forgeyard-Key node=<id>, nonce=<nonce>, ts=<issued_at>, sig=<signature>`.
CHALLENGE_PATH = "/agent/v1/challenge"
KEY_SCHEME = "forgeyard-key"
# A short-lived token the server hands a key-holding agent over its stream (welcome, then `session_token`), sent as
# `Authorization: Bearer` on the relay, upload and tunnel requests instead of a long-lived credential.
SESSION_PREFIX = "fys_"
# 1.8.0 (#196): the code of a 409 on the tunnel, upload and send requests when they reach a server that does not hold
# the machine's stream (several servers behind a load balancer): the agent reconnects its stream.
ELSEWHERE = "agent_elsewhere"

CLOSE_REVOKED = 4001
CLOSE_PROTOCOL = 4002
CLOSE_BAD_MESSAGE = 4003
CLOSE_TIMEOUT = 4008
CLOSE_REPLACED = 4009
CLOSE_RESTART = 1012

# 1.4.5 (#170): the message types each side knows. A side ignores a type it does not know, with a warning, so an
# agent newer than its server (or older) keeps working: what it adds is gated by `features` anyway. The same holds
# for a card of a `vendor` outside VENDORS: the server leaves that card out and keeps the rest of the hello.
AGENT_MESSAGES = ("hello", "heartbeat", "inventory", "status", "logs", "cache_removed", "image_loaded", "relay_sent",
                  "image_listed", "image_saved", "image_removed", "cert_request", "gpu_check")
SERVER_MESSAGES = ("welcome", "error", "desired", "logs_request", "cache_remove", "cache_prune", "image_load",
                   "relay_send", "image_list", "image_save", "image_remove", "certificate", "tunnel_open",
                   "session_token")

# The agent stops on these instead of reconnecting.
FATAL_CLOSE_CODES = {CLOSE_REVOKED, CLOSE_PROTOCOL, CLOSE_REPLACED}

# Largest single message the server accepts (a full inventory is a few KB).
MAX_MESSAGE_BYTES = 512 * 1024

VENDORS = ("nvidia", "amd", "cpu")

FEATURE_WORKLOADS = "workloads"
FEATURE_MODELS = "models"
# M4: the agent gives model replicas their internal key (environment only, memory only) and sends it
# with health checks. Only agents that list it are sent keys; replicas elsewhere run without one.
FEATURE_REPLICA_KEYS = "replica_keys"
# The agent guards each keyed replica's published port itself (agent/workloads/guard.py).
FEATURE_REPLICA_GUARD = "replica_guard"
# The agent checks a loaded image's tag against the recorded ids of a pinned image (workloads/images.py)
# before it runs it without a pull. Only agents that list it are sent the ids.
FEATURE_IMAGE_IDS = "image_ids"
# 1.3: the agent unpacks process engines published as .zip archives (stable-diffusion.cpp's releases),
# not only .tar.gz. A process variant whose engine is a .zip goes only to agents that list it.
FEATURE_ENGINE_ZIP = "engine_zip"
# 1.3: the agent's guard also fronts exposed workloads (/x/<name>) and strips the internal key from
# what it passes on (`replica_key.strip`). Exposed workloads are placed only on agents that list it.
FEATURE_WORKLOAD_GUARD = "workload_guard"
# 1.3.1: the server shows image pull progress. Listed by the server only: an agent then reports a pull
# like a download (`download.phase` "image", with `layers` / `layers_done` and `unpacking`, and the
# reason "pulling the image: …"). To an older server, which records every new reason as an event, the
# agent says only "pulling the image".
FEATURE_PULL_PROGRESS = "pull_progress"
# 1.4: the agent lists the models in its cache with their sizes (`model_cache.models`, `engines_detail`,
# `used_bytes`, `partial_bytes`) and removes one on request: `cache_remove {request_id, key}` or
# `cache_prune {request_id}` (the partial downloads), answered by `cache_removed {request_id, ok,
# freed_bytes, code, reason, in_use, model_cache}`. Listed by both sides; only an agent that lists it is
# asked. The agent refuses ("in_use") while a replica there uses the files, and ("busy") while one of
# their downloads runs.
FEATURE_CACHE_ADMIN = "cache_admin"
# 1.4 ("Download to…", issue #35): the server lists downloads beside the replicas in `desired`:
# `downloads: [{id, model, engine?, image?, image_ids?}]` (a Hugging Face model's `token` inside `model`, as
# for replicas: memory only). The agent fetches each into its model cache with the code a replica uses (the
# same locks, resume, checksums and cancel; an image with the 1.3.1 pull), starts nothing, and reports
# `status.downloads: [{id, state, reason, download}]`. A download missing from the next list is cancelled.
# Listed by both sides; only an agent that lists it is sent downloads, and only to a server that lists it
# does the agent report them.
FEATURE_PREFETCH = "prefetch"
# 1.4 (issue #35, D1/D3): the server relays model files and engine archives to a machine that cannot reach
# their source, storing nothing. To an agent that lists it, on a machine whose `fetch_via` is "auto" or
# "server", a desired replica's or download's `model` and `engine` blocks carry `relay: {path, mode}`: the
# path on the server (RELAY_PATH/<replica|download>/<id>/<model|engine>; a Hugging Face file is
# `<path>/<file path>`) and the mode, "server" (always through the server: the model block then carries no
# `token`, the server adds its own) or "auto" (directly first, through the server after a network failure).
# The agent GETs `<its own server URL><path>` with its machine credential and the CA it pins, sending only
# `Range`; the server serves only what that machine's desired state names, from the source the catalog or
# recipe gives (never a URL from the agent). The agent's resume, retries, cancel and checks are unchanged.
# Progress through the server says `download.via` "server". Listed by both sides.
FEATURE_RELAY = "relay"
RELAY_PATH = "/agent/v1/relay"
# 1.4 (issue #35 PR 4, D4): engine images through the server too. To an agent that lists it (and "relay"), a
# desired replica's or download's *pinned* image (one in forgeyard/recipes/images.lock.json) gets
# `image_relay: {path, mode}` beside `spec` (RELAY_PATH/<replica|download>/<id>/image), with the modes of
# "relay". The agent GETs `<path>/manifest` (its platform's manifest, which must hash to a recorded manifest
# digest) and `<path>/blobs/<digest>` (the config, then each layer, resumable, each checked against its
# digest), builds an archive `docker load` / `podman load` accept, loads it and runs the "image_ids" check on
# what it loaded. The server serves only the digests that manifest names. Tag-only images never get it.
# Progress says `download.via` "server". Listed by both sides.
FEATURE_RELAY_IMAGES = "relay_images"
# 1.4 (issue #35 PR 4): an admin uploads an image file (`docker save`, optionally gzip) to a machine from the
# console. The server sends `image_load {request_id, path, size, name}`; the agent GETs `<its server><path>`
# (IMAGE_UPLOAD_PATH/<ticket>, with its credential), streams the body into `docker load` / `podman load`
# and answers `image_loaded {request_id, ok, reason, images: [{id, tags, content, os, architecture}]}`. The
# server keeps nothing but a small buffer. Listed by both sides; only an agent that lists it is asked.
FEATURE_IMAGE_LOAD = "image_load"
IMAGE_UPLOAD_PATH = "/agent/v1/image-upload"
# 1.4.1 (issue #104): a machine that gets its files through the server gets a model file from another machine
# that has it in its cache, still through the server, before the internet. An agent that lists it may be asked
# `relay_send {request_id, path, item, offset, length}`: `item` names one verified file of its cache ({kind: "hf",
# repo, revision, file, blob, size} or {kind: "url", dir, sha256, size}), which the agent looks up only among what
# it found on its own disk. It POSTs bytes offset..offset+length-1 of it to `<its own server><path>`
# (RELAY_SEND_PATH/<ticket>, its machine credential, the CA it pins, Content-Length = length), and answers
# `relay_sent {request_id, ok, code, reason, bytes}` (code not_found | busy | corrupt | failed). The server
# pipes the body into the other machine's relay GET (unchanged), hashing whole files on the way; a source whose
# bytes do not match is not asked for that file again for an hour. Listed by both sides; only an agent that
# lists it is asked, at most 2 sends at a time.
FEATURE_RELAY_SOURCE = "relay_source"
RELAY_SEND_PATH = "/agent/v1/relay-send"
# 1.4.1 (issue #104, Q4): an admin copies an engine image from one machine to another. To an agent that lists it
# (it has a container engine), the server sends `image_list {request_id}`, answered by `image_listed {request_id,
# ok, reason, images: [{id, tags, content, size, created, os, architecture}]}`, and `image_save {request_id, path,
# image}`: the agent saves the image whose id is `image` (one of its own: it never saves a name the server sends)
# with its own tags, `docker save` / `podman save`, and POSTs the archive, chunked, to `<its own server><path>`
# (IMAGE_SEND_PATH/<ticket>, its credential, the CA it pins); it answers `image_saved {request_id, ok, reason,
# bytes, image}`. The server pipes the body into the other machine's "image_load" (unchanged), keeping nothing.
# Listed by both sides; only an agent that lists it is asked.
FEATURE_IMAGE_SAVE = "image_save"
IMAGE_SEND_PATH = "/agent/v1/image-send"
# 1.4.2 (issue #123): an admin removes an engine image a machine no longer uses. To an agent that lists it (it has a
# container engine), `image_listed` also carries `agent_image` (the id of the image the agent runs from, when it runs
# in a container of that engine) and `free_bytes` / `total_bytes` (where the engine keeps its images, when the agent
# can see it). The server sends `image_remove {request_id, image}`, `image` an id from that listing; the agent removes
# only an image of its own listing, never its own image, never one a replica there uses or any container of the
# engine uses (refused first; then `docker rmi` / `podman rmi` without -f, by the image's own tags when it has
# several), and answers `image_removed {request_id, ok, code, reason, in_use, image, freed_bytes,
# free_bytes, total_bytes}` (code not_found | agent_image | in_use | failed). The server offers only images a recipe
# names. Listed by both sides; only an agent that lists it is asked.
FEATURE_IMAGE_REMOVE = "image_remove"
# 1.4.5 (issue #163): TLS from the gateway to every replica. An agent that lists it (it has the `cryptography`
# package) serves its key guards with TLS once the server lists it too, with a certificate Forgeyard's CA signs:
#   - the welcome carries `replica_tls: {name, ca}`: the machine's binding name (the only name in its certificate,
#     security/replica_tls.py `binding_name`) and the SHA-256 fingerprint of the CA that signs it;
#   - the agent makes a new EC P-256 key (it never leaves the machine) and sends `cert_request {request_id, csr}`
#     when it has no certificate for that name and CA, or one with fewer than RENEW_BEFORE_DAYS left (checked at
#     every welcome and every hour); the server answers `certificate {request_id, ok, chain, name, not_after, ca}`
#     (the leaf, then the CA) or `{ok: false, code, reason}` (code too_often | refused | failed). The server takes
#     only the CSR's public key: the name and everything else in the certificate are its own;
#   - hello's `runtime_info.tls` ({serial, not_after, name, ca}) says which certificate the guards serve now.
# The gateway then dials that machine's replicas at https:// and accepts only a chain to Forgeyard's CA naming
# that machine's binding name. An agent without it (older than 1.4.5) is dialled over plain HTTP, and the setup
# advisor says so ("traffic to this machine is not encrypted: update the agent"). A server without it gets plain
# HTTP from every agent: the agent's guards serve TLS only when the server listed it in the welcome.
FEATURE_GUARD_TLS = "guard_tls"
# 1.4.5 (issue #202): an agent with process workloads and GPUs probes, at start and every 5 minutes, whether a new
# process running as its workload account can still open the GPU device nodes (agent/gpu_check.py: after the host's
# `systemctl daemon-reload` an agent container started with `--gpus all` alone keeps its open handles but loses new
# opens). hello's `runtime_info.gpu_check` carries the result ({ok, at, user, devices: [{path, vendor, ok, error}],
# reason}), and to a server that lists this feature the agent sends `gpu_check {gpu_check}` whenever the verdict or the
# failing devices change (`{"ok": null}`: nothing to check any more). While it fails the server places no process
# workload on that machine's GPUs (containers are not affected) and the setup advisor shows an error. Server only.
FEATURE_GPU_CHECK = "gpu_check"
# 1.5.0 (issue #37, faster starts): how long each start takes. Listed by the server only: an agent's hello stays at the
# 16 features servers up to 1.4.0 accept (HelloIn.features was max_length 16 until 1.4.1). A 1.5.0 agent whose server
# lists it:
#   - checks a starting service's health every FAST_HEALTH_INTERVAL (1 s) instead of its `interval` until the first
#     healthy answer, while still within its `start_period` (where failures do not count, so a faster probe can never
#     mark it unhealthy sooner); then at `interval` as before;
#   - reports, on each replica that became ready (healthy, or running without a health check), `start: {seconds,
#     phases}`: the seconds from the moment it began starting this replica to that first healthy answer, and the
#     parts it can tell apart (`model`: the model and engine archive into the model cache; `waiting`: another replica
#     loading on a shared GPU; `image`: checking or pulling the image; `engine`: from launching the engine to its
#     first healthy answer). The parts add up to `seconds`.
# The server records each start in the deployment's events ("ready in 74.2 s (…)"), in the histogram
# `forgeyard_replica_start_seconds` and the deployment API's `last_start`. From an older agent (it keeps its own
# cadence and sends no `start`) the server measures only the engine's part, from the agent's `started_at` to the
# status that says it is ready. A 1.5.0 agent talking to an older server behaves as before 1.5.0.
FEATURE_START_TIMES = "start_times"
FAST_HEALTH_INTERVAL = 1.0
# 1.5.0 (issue #37): an engine's compile cache kept between starts, for recipes whose `engine_cache` is enabled
# (vLLM's VLLM_CACHE_ROOT: torch.compile graphs and their Inductor and Triton kernels). A desired container replica of
# such a recipe carries `engine_cache: {key, env}` beside `spec` (never in it): a 1.5.0 agent with a model cache keeps
# a directory <model cache>/engine-cache/<key> (mode 0700, for that replica only: the key names the deployment, the
# replica's ordinal and its image), mounts it writable into the container at ENGINE_CACHE_MOUNT, and sets the variable
# `env` to that path. `desired.engine_caches` lists the key prefix (ENGINE_CACHE_PREFIX_PARTS dash-separated parts:
# the deployment) of every deployment that may keep one: the agent removes a directory whose deployment is not listed
# (it was deleted, or its recipe turned the cache off), and the other directories of a replica that is wanted with a
# new key (a new recipe version or image), never one a replica there has or is wanted with. No feature: an agent
# older than 1.5.0 ignores both (they are beside the spec and the replica list) and its engines compile as before.
ENGINE_CACHE_MOUNT = "/forgeyard/engine-cache"
ENGINE_CACHE_PREFIX_PARTS = 2
# <deployment id>-<its creation time, hex>-<ordinal>-<12 hex digits of the image's SHA-256> (forgeyard/models/enginecache.py)
ENGINE_CACHE_KEY_RE = re.compile(r"^[0-9]{1,12}-[0-9a-f]{1,16}-[0-9]{1,4}-[0-9a-f]{12}$")
ENGINE_CACHE_PREFIX_RE = re.compile(r"^[0-9]{1,12}-[0-9a-f]{1,16}$")
# 1.7.0 (#194): the reverse tunnel. When the gateway cannot dial a replica (the machine is behind NAT or a firewall,
# or the server behind a proxy such as Cloudflare: its connection arrives from another address than the one it
# publishes on), the server sends `tunnel_open {tunnel: <id>}` on the agent's stream, and the agent opens a WebSocket
# to TUNNEL_PATH with its machine credential, through the CA it pins, like everything else it sends the server. On
# it, the server sends one HTTP request at a time (a `request` text frame: replica uid, method, path, headers; the
# body as binary frames; an `end` frame), and the agent answers it from that replica's key guard on its own machine
# (a `response` frame: status, headers; the body as binary frames; `end`, or `error` instead). The agent forwards
# only to its own replicas' guards, which check the internal key as for a direct request. A tunnel that finished
# its exchange waits for the next request (the server keeps a few per machine); an idle one is closed after
# TUNNEL_IDLE_SECONDS. An agent without the feature, or a server without it, keeps the direct connection.
# The agent declares it as hello's `runtime_info.tunnel: true`, not in `features`: those stay at the 16 servers up to
# 1.4.0 accept. The server (messages.HelloIn) then treats it as the feature "tunnel"; older servers drop the key.
FEATURE_TUNNEL = "tunnel"
TUNNEL_PATH = "/agent/v1/tunnel"
TUNNEL_IDLE_SECONDS = 90.0
# 1.7.2 (#471): LoRA adapters. A desired model replica's `model` block may carry `adapters: [{name, kind, repo,
# revision, ref, endpoint, files}]`: Hugging Face models the agent fetches into its model cache beside the model (the
# same code, locks, checks and progress; never through the server's relay), then gives the engine as ${ADAPTER_PATH_<i>}
# in its arguments (the i-th adapter's directory: its own read-only mount at /models/adapters/<i> in a container, the
# cache directory for a process). The engine is not started until every adapter is there. The agent declares it as
# hello's `runtime_info.adapters: true` (its `features` stay at the 16 servers up to 1.4.0 accept); the server
# (messages.HelloIn) then treats it as the feature "adapters", and places a deployment with adapters only on machines
# that have it, so an older agent never starts the engine without them. Older servers drop the key and never send
# adapters.
FEATURE_ADAPTERS = "adapters"
MAX_ADAPTERS = 16
ADAPTER_PATH_VAR = "ADAPTER_PATH_{}"
# The name an engine serves an adapter under: a served name (api/deployments.py SERVED_NAME_RE): never `=` or a space.
ADAPTER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
# 1.8.1 (#41, #577): fine-tuning. A desired replica of a training workload (Workload.runtime "training", a task) carries
# beside its spec a `training` block: {job, files: [{name: train.jsonl|valid.jsonl, sha256, size, path}], job_json}.
# The agent makes <model cache>/training/<job>/in (job.json, and each file fetched from the server at `path` with its
# machine credential, checked against its SHA-256) and .../out (writable by the workload, kept between attempts so a
# stopped job resumes from its checkpoint), gives the trainer ${TRAIN_IN} and ${TRAIN_OUT} (/job/in read-only and /job/out
# in a container, the directories themselves for a process), and reports the trainer's progress as the replica
# status's `training`: {metrics: [...], checkpoint_step, result}. `desired.training_jobs` lists the jobs whose
# directories the machine keeps; the agent removes the others. The agent declares it as hello's
# `runtime_info.training: true` (outside `features`, like "adapters"); the server places training only on machines
# that have it, so an older agent is never sent a training replica.
FEATURE_TRAINING = "training"
TRAINING_PATH = "/agent/v1/training"
TRAIN_IN_VAR, TRAIN_OUT_VAR = "TRAIN_IN", "TRAIN_OUT"
TRAIN_IN_MOUNT, TRAIN_OUT_MOUNT = "/job/in", "/job/out"
TRAIN_FILES = ("train.jsonl", "valid.jsonl")
MAX_TRAINING_METRICS = 50   # metrics lines in one replica status
EXIT_PREEMPTED = 75         # the trainer stopped on SIGTERM (EX_TEMPFAIL), with a checkpoint once training started
# 1.8.1 (#578): the trained adapter. After the trainer exits 0, the agent POSTs each of ADAPTER_FILES from out/adapter to
# TRAINING_PATH/<replica id>/adapter/<file> (its credential, Content-Length; the answer names the SHA-256 the server
# stored, which the agent checks) before it reports the replica ended. The server makes a catalog entry of model kind
# TRAINED_KIND (task "adapter") from them. A deployment's model block names such an adapter as {kind: "trained", name,
# path: TRAINING_PATH/adapter/<model id>, files: [{path, size, sha256}]}; the agent fetches each file from the server
# into <model cache>/trained/<SHA-256 of the weights, 24 hex> and checks it. Only an agent with the feature "training"
# knows that kind: the scheduler places a deployment serving a trained adapter only on such machines.
TRAINED_KIND = "trained"
ADAPTER_FILES = ("adapter_config.json", "adapter_model.safetensors")
# 1.8.2 (#605): sample answers. The trainer writes out/samples.jsonl (images/train/forgeyard_train.py): one line with the
# prompts, then one line per round. The agent sends new lines as the training status's `samples`, at most
# MAX_SAMPLE_LINES (every line a job can have) and MAX_SAMPLES_STATUS bytes a status (the rest goes with the next
# one), and leaves out (with a log line) a line over MAX_SAMPLES_LINE bytes. The server keeps
# at most MAX_SAMPLE_PROMPTS prompts or answers a line and MAX_SAMPLE_TEXT characters a text (cut, marked), and drops
# a line that is still over MAX_SAMPLES_LINE bytes. An older server rebuilds the training block from numbers and never
# sees them; an older agent never sends them.
MAX_SAMPLE_LINES = 12
MAX_SAMPLES_STATUS = 256 * 1024
MAX_SAMPLES_LINE = 128 * 1024
MAX_SAMPLE_PROMPTS = 20
MAX_SAMPLE_TEXT = 4000
SERVER_FEATURES = (FEATURE_WORKLOADS, FEATURE_MODELS, FEATURE_REPLICA_KEYS, FEATURE_PULL_PROGRESS,
                   FEATURE_CACHE_ADMIN, FEATURE_PREFETCH, FEATURE_RELAY, FEATURE_RELAY_IMAGES, FEATURE_IMAGE_LOAD,
                   FEATURE_RELAY_SOURCE, FEATURE_IMAGE_SAVE, FEATURE_IMAGE_REMOVE, FEATURE_GUARD_TLS,
                   FEATURE_GPU_CHECK, FEATURE_START_TIMES, FEATURE_TUNNEL)
# How a machine fetches models and engines (nodes.fetch_via, 1.4): directly first and through the server after
# a network failure; always through the server; never through the server.
FETCH_VIA = ("auto", "server", "direct")
# How the gateway reaches a machine's replicas (nodes.reach_via, 1.7.0, #194): directly when the server can, else
# through the agent's tunnel; always through the tunnel; never through it.
REACH_VIA = ("auto", "tunnel", "direct")
# What an agent reports of a download (1.4, prefetch). "queued": waiting for another download on that machine.
DOWNLOAD_STATES = ("queued", "downloading", "done", "failed", "cancelled")
RUNTIMES = ("process", "container")

# What the agent reports per replica. Server-only states: "stopping" (asked, not confirmed yet).
REPLICA_STATES = ("pending", "starting", "running", "healthy", "unhealthy", "backoff", "exited", "failed",
                  "stopped")
# Largest log tail one answer carries (the message must stay under MAX_MESSAGE_BYTES).
MAX_LOG_CHARS = 200_000


def auth_host(host: str) -> str:
    """The server's host as both sides name it in a signed challenge: lower case, without a default port (the agent
    signs what it dials, the server checks the Host header of the request that carries the signature)."""
    host = (host or "").strip().lower()
    for default in (":443", ":80"):
        if host.endswith(default):
            return host[: -len(default)]
    return host


def auth_message(node_id: int, host: str, nonce: str, issued_at: int) -> bytes:
    """1.7.1 (#466): what the agent signs to open its stream: the server's one-time nonce and when it was issued,
    bound to this machine and to the server's host, so a signature is good for one connection to one server."""
    return f"forgeyard-agent-auth/1\n{int(node_id)}\n{auth_host(host)}\n{nonce}\n{int(issued_at)}".encode()
