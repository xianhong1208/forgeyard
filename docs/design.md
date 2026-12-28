# How Forgeyard works, in detail

The design and behaviour of each part, for people who run Forgeyard seriously or work on it. To
set it up and use it, read the [guide](guide/README.md) first. [繁體中文](design.zh-TW.md)

## Machines

Each machine runs the **Forgeyard agent** (same repository, `python -m forgeyard agent`). The
agent dials out to the server, so the server never needs to reach the machine.

1. An admin opens **Machines → Add a machine** and gets a **one-time join token** (single use,
   valid 15 minutes, shown once, stored as a hash), with three ways to use it: the one-line install
   (`install.sh` served by the server: the agent of the server's version, `/etc/forgeyard/agent.toml`,
   a systemd service with `KillMode=process`), the agent's Docker image (`Dockerfile.agent`, published
   with every release; see [Container images](#container-images)), or a Forgeyard checkout with a
   config file. See the [guide](guide/quick-start.md#3-add-a-machine).
2. However it starts, the agent joins the same way, e.g. from a checkout:

   ```bash
   uv run --no-sync python -m forgeyard agent --server https://<server>:7860 --join-token fyj_… \
       --ca-fingerprint sha256:…
   ```

   The agent first fetches the server's CA and refuses it unless it matches the fingerprint; from
   then on it trusts **that CA only** (not the system's list), over `https://` and `wss://`, so a
   machine in the middle is refused. It then makes **this machine's key pair** and trades the token for the server
   keeping its public key (1.7.1; see [Machine identity](#machine-identity-a-key-pair-171-466)). The private key stays
   in its state directory (`/var/lib/forgeyard-agent` as root, else `~/.local/state/forgeyard-agent`;
   `--state-dir`) with mode 0600. Later starts need no token: `python -m forgeyard agent`.
3. The agent opens a WebSocket to `/agent/v1/stream` with a signed one-time challenge (before 1.7.1:
   `Authorization: Bearer <credential>`), sends its full inventory, then a heartbeat every 10 s with the values that change (free and
   used memory, utilisation, temperature; since 1.6.9 also uncorrectable ECC errors, row remapping and new
   NVIDIA Xid errors). It sends the full inventory again when the hardware
   changes.

- **Inventory:** NVIDIA through NVML (`nvidia-ml-py`): model, UUID, compute capability as `arch`
  (`8.0`), memory, driver. AMD through the `amdsmi` library that ships with ROCm, else the
  `amd-smi` CLI, else `rocm-smi`: `arch` is the gfx target (`gfx1100`, `gfx1151`). APUs such as
  Strix Halo are flagged **unified memory**, and their size is the larger of the VRAM carve-out
  and GTT (`detail.pool`). GTT is system RAM, so the scheduler counts such a card and the RAM
  row as one pool (1.4.5, #166: `placement.shares_ram`); a carve-out is outside MemTotal and
  stays apart. The CPU and system RAM always appear as one row. A collector that finds nothing
  reports why and never stops the agent. All of these are read-only: no GPU memory is
  allocated, and running processes are not touched.
- **`python -m forgeyard agent inventory [--json] [--raw]`** prints what the agent detects,
  without joining.
- **Online / offline:** the server marks a machine offline when nothing has arrived for 30 s.
  It checks this itself every 2 s, so a pulled cable or a frozen agent is caught even while
  the TCP connection still looks open. The agent reconnects by itself, with exponential
  backoff and jitter capped at 15 s.
- **Revoke and remove** (admins): the credential stops working and an open connection is
  closed at once (the agent exits). Everyone signed in can see the Machines page; only admins
  add, revoke and remove machines. Join tokens, joins, refused joins, revokes and removals are
  in the audit log.
- **Transport:** `wss://`, verified against the pinned CA (kept as `server-ca.pem` in the state
  directory). An agent that joined over plain HTTP (1.0) switches once with
  `python -m forgeyard agent trust --server https://<server>:7860 --ca-fingerprint sha256:…`, keeping
  its credential; until then it stays offline and its log says so. `--ca-file` pins a CA file of
  your own instead (a company CA, a TLS proxy). The host check applies to agents too, so an agent reaching the server by a name rather than an IP
  needs that name in `ALLOWED_HOSTS` (or as `PUBLIC_URL`). Agent endpoints never accept a
  browser's session cookie, and refuse any request carrying an `Origin` header.
- **Simulated inventory** (development and tests only): `--simulate-inventory nvidia-a100x8 |
  nvidia-rtx4090x2 | amd-gfx1151-apu | <file.json>` reports a fixture instead of real hardware.
  It works only with `FORGEYARD_AGENT_SIMULATION=1`, and the server marks such machines
  *simulated inventory*.

### Machine identity: a key pair (1.7.1, #466)

Before 1.7.1 a machine proved who it was with a bearer credential: a random secret the server stored as a SHA-256 and
the agent sent on every connection. Anyone who copied `credential.json` (from a backup, an image, a support bundle)
was that machine. Now the identity is an **Ed25519 key pair**: the secret never crosses the network, a recorded
connection cannot be used again, and the server stores nothing secret.

How established agents do it, and what we took:

- **GitHub Actions self-hosted runner.** `config.sh` makes an RSA key pair, registers the public key with the
  service and keeps the private key next to the runner (`.credentials_rsaparams`). The runner then gets short-lived
  OAuth access tokens with a JWT client assertion signed by that key (RFC 7523). Taken: the public key is registered
  at join, and the other connections use **short-lived tokens** the key-authenticated session hands out.
- **Tailscale.** Each node makes its own node key; the private half never leaves the node and the control server
  holds only public keys. Taken: the server keeps public keys only, and a new join makes a new key.
- **SSH public-key authentication.** The client signs data that includes the session identifier of this
  connection, so a signature is worthless on any other connection or server. Taken: the agent signs a **one-time
  nonce from the server**, together with the **host it dials** and the nonce's time.

The protocol:

- **Key:** `identity.key` in the state directory (PKCS #8 PEM, mode 0600). The public key travels as base64url of its
  32 raw bytes and is stored in `nodes.public_key` (unique). A machine holds a key or a bearer credential, never both.
  The `cryptography` package is already one of the agent's requirements (the replica TLS key, 1.4.5).
- **Join:** the agent makes a new key pair and sends `public_key` with the join token. A 1.7.1 server stores it and
  answers `credential: null`; an older server ignores the field and sends a credential, which the agent keeps.
- **Connect:** `POST /agent/v1/challenge` returns `{nonce, issued_at}` (valid 60 s, one use). Since 1.8.0 (#196) the
  nonce is signed, not stored: `c1.<16 random bytes>.<HMAC-SHA256 of it and issued_at>`, with a key derived from the
  secret key, so any server that shares the secret key takes a nonce another one issued; each server remembers the
  nonces used on it until they expire (before 1.8.0 the nonces were kept in the server's memory). The agent signs
  `forgeyard-agent-auth/1 \n machine id \n host \n nonce \n issued_at` (`protocol.auth_message`; the host lower case,
  without a default port) and opens the stream with `Authorization: Forgeyard-Key node=…, nonce=…, ts=…, sig=…`. The
  server uses the nonce up first, then checks its time, the Host header of the handshake against the signed host
  (a server that forwards another server's challenge gets a signature for its own name), and the signature against
  that machine's public key. A nonce that is not taken (expired, used, or signed with another secret key) gets 401
  `challenge_refused` (1.8.0), on which an agent from 1.8.0 fetches a new one. Any other failure is the same 401 as an
  unknown credential, except a signature that is valid
  for the host the agent says it dialled (`host=…`) but not for the Host header received: 401 `host_mismatch`,
  naming both, since only a proxy that rewrites the Host header causes it.
- **Relay, upload and tunnel requests** (`/agent/v1/relay…`, `image-upload`, `relay-send`, `image-send`, `tunnel`)
  carry a **session token** (`fys_…`, 10 minutes) as their bearer. The welcome hands out the first one and the
  server sends `session_token` with a new one every 5 minutes. Since 1.8.0 (#196) the token is signed, not stored
  (`fys_2.<machine id>.<expiry>.<random>.<HMAC-SHA256>`, with a key derived from the secret key for this purpose
  only), so it is good on every server that shares the secret key; the machine is checked on every use, so a revoked
  machine's tokens stop at once. Before 1.8.0 its hash was kept in one server's memory: a token from before the
  upgrade is refused (the server restarted anyway, and the agent's new connection gets a new token). A session token
  never opens a stream, so one taken from such a request cannot get the next. With several servers, a tunnel,
  upload or send request that reaches a server without the machine's stream is answered 409 `agent_elsewhere`; an
  agent from 1.8.0 then reconnects its stream (at most every 30 s), an older one logs the failed request.
- **Upgrade:** a 1.7.1 agent with a bearer credential makes a key pair, connects with the credential and sends
  `agent_key: {public_key, nonce, issued_at, signature, host}` in its hello: a challenge signed exactly as for a key
  sign-in. The server checks it with the same code as a key sign-in, against the Host header of the handshake that
  carries this hello, so a key is registered only when a key sign-in works over the same path. Behind a proxy that
  rewrites the Host header every key sign-in would get 401, and with the credential gone the machine would be locked
  out until it joins again. When the check passes, the server stores the key and clears `credential_hash` in the
  hello's transaction and says `agent_key: "registered"` in the welcome; the agent then removes the credential from
  `credential.json`. When it fails, nothing changes: the welcome says why (`agent_key: "host_mismatch"` with
  `agent_key_detail`, `bad_signature`, `challenge_refused`, `no_proof`, `public_key_in_use`), the agent logs it and
  keeps its credential, and Setup health's `agent-bearer` gives the reason (for a rewritten Host, both host names). If that welcome is lost, the next bearer connection gets 401 and the agent tries its key once.
  An older server drops `agent_key` and never says registered, so the agent keeps its credential there. Agents older
  than 1.7.1 send no key and keep their credential. `AGENT_KEY_REQUIRED=true` refuses every bearer credential (stream,
  relay, and a join without a key); Setup health's `agent-bearer` names each machine that still has one.
- **Replica certificates:** a key machine's binding name (security/replica_tls.py) is derived from its public key, so
  it changes once at the upgrade. The welcome of that connection already carries the new name, and the agent asks
  for a certificate at once.
- **Not covered:** the private key is a file, so a copy of the whole state directory still carries the identity (the
  check that refuses a second agent with the same identity, close code 4009, stays). Keeping the key in a TPM was left
  out of 1.7.1. A server downgraded below 1.7.1, or a backup restored from before a machine's upgrade, has only the
  old credential for it: that machine joins again.

## Workloads

A **workload** is something to run on your machines: a **service** (runs until stopped, is
health-checked and restarted) or a **task** (runs to the end, with retries and a time limit).
Each one has 1 to 16 **replicas**; each replica runs on one machine. Model deployments run as
workloads (runtime `model`); fine-tuning (1.8) will too.

**Apps leave Forgeyard** (#88, #89). A workload people run themselves, not a model's, was an *app*:
in the console under **Apps** (1.4, #81), made with `POST /api/workloads`, optionally exposed at
`/x/`. Forgeyard is about running and managing models, so 1.4 removed apps from the console (pages,
templates, a key's *Apps at /x/* setting, the Playground's vision apps) and deprecated the rest, with a
`Deprecation` header on every answer, a log warning and a Setup health finding. **1.5.3 removes them**
(#89): creating, exposing, stopping, starting and deleting one through `/api/workloads`,
`GET /api/workloads/templates`, `/x/` and the console's route to an exposed vision app answer **410
Gone** from 1.5.3 on, 1.6.0 included (`forgeyard/removed.py`: code `apps_removed`, the release and the guide's
section named in the body, `Deprecation` and `Link` headers; `/x/` keeps the gateway's error shape), and
404 from a later 1.6.x release. A 410 rather than a 404 so that a script that still calls them learns why. Migration
`0019_remove_apps` writes one audit entry per remaining app (`workload.removed_in_upgrade`: its spec
without environment values, where its replicas ran) and per API key that could call `/x/`
(`api_key.x_access_removed`), deletes the apps, and drops `workloads.gateway` and the keys' `workloads`,
`workload_list` and `workloads_locked_by`. Deleting rather than archiving: the audit log is where an
admin or an auditor already looks for what changed, it is kept for good, and an archive table would be a
second, half-working copy of a feature that is gone; the way back is the backup taken before the
upgrade. The agents stop the removed replicas the usual way (they leave the work list), never by a forced
kill. Setup health says what was removed for 30 days (`apps-removed`), and `forgeyard check-apps` lists
beforehand what an upgrade will remove. A key request that still sends `workloads: "none"` is taken;
anything asking for app access is refused (422 `apps_removed`). Reading the workloads stays
(`GET /api/workloads`, a replica's logs): every workload is now a model deployment's. Old console links
(`/apps…`, 1.3's `/workloads…`) open a model's deployment or Machines. A model deployment's workload is
seen under **Serving** only, and stopped, started and deleted through its deployment (the old
`/api/workloads/{id}/stop|start` and `DELETE` answer 410 naming it). The workload engine itself stays:
models run on it, and fine-tuning will. The spec:

```json
{"name": "web", "kind": "service",
 "runtime": {"type": "container", "image": "python:3.13-slim", "args": ["python", "-m", "http.server", "8000"]},
 "ports": [{"name": "http", "port": 8000}], "health": {"type": "http", "path": "/"},
 "resources": {"cpu": 1, "memory": "512Mi", "gpus": {"count": 0}}, "machine_id": null}
```

| Field | What |
|---|---|
| `runtime` | `{"type": "container", "image", "command"?, "args"?}` (Docker or Podman; `command` replaces the entrypoint) or `{"type": "process", "command", "args"?, "workdir"?}` |
| `env` | explicit variables only (see *Isolation*) |
| `resources` | `cpu` (cores), `memory` (`4Gi`, `512Mi` or bytes), `gpus`: `{"count": n}` or `{"indices": [2]}` (on a chosen machine), optional `"vendor": "nvidia"/"amd"` |
| `ports` | services: `[{"name", "port"}]`. The agent picks the **host port** from its range (30000-32767 by default) and the page shows the address. A process must listen on it: `$PORT`, or `${PORT}` / `${PORT_<NAME>}` in its arguments |
| `health` | services: `{"type": "http" or "tcp", "port", "path", "interval", "timeout", "failure_threshold", "initial_delay", "start_period"}`. Shown as healthy / unhealthy; it does not restart anything. Failures within `start_period` (before the first success) do not count |
| `restart` | services: `always` (default), `on-failure`, `never`. Restarts back off 1, 2, 4… s, at most 60 s |
| `max_duration`, `retries`, `retry_backoff` | tasks: a run longer than `max_duration` seconds is stopped and fails (no retry); a non-zero exit is retried `retries` times, `retry_backoff` seconds apart, doubling, at most 5 min |
| `replicas`, `machine_id` | how many copies; a machine, or `null` for the first online machine with room |

**Placement (M2):** the machine you chose, or the first online machine (by name) that has the
runtime, enough free GPUs on its allowlist, and the CPU and memory the spec declares (counted
against the replicas already there). GPUs are **exclusive**: one card, one replica. Something that
does not fit waits as *pending* with the reason, and is placed as soon as room appears. A workload
may also declare the memory it needs per card (`gpus.vram`) and share cards with others that do
(`gpus.share: vram`); model deployments use the M3 scheduler (see *Models*).

**Who:** admins and operators create, stop, start and delete workloads and read their output.
Everyone signed in sees the list, the status and the events, but not environment values or output
(either can hold secrets). Creating, stopping, starting and deleting are in the audit log.

**GPU allowlist per machine:** an admin chooses on the Machines page (**Change GPU access**) which
cards Forgeyard may assign on each machine; by default all. A card outside the list is never
assigned, whatever a spec asks; the page marks such cards *not for Forgeyard*. A card in use cannot
be taken off the list (stop its workload first), and every change is audited with before and after.

### Isolation

- **Empty environment.** A process gets `PATH`, `HOME` (its own empty directory), `LANG`,
  `USER`/`LOGNAME`, the declared `env`, its GPU and port variables and `FORGEYARD_REPLICA`,
  `FORGEYARD_WORKLOAD`, `FORGEYARD_REPLICA_INDEX`. A container gets the declared `env`, its GPU
  variables and identity; its image supplies the rest. Nothing of the agent's environment or the
  host's credentials ever reaches a workload. GPU variables and `FORGEYARD_*`/`PORT*` cannot be
  declared in a spec.
- **GPUs, process runtime:** `CUDA_VISIBLE_DEVICES` and `NVIDIA_VISIBLE_DEVICES` hold the
  assigned cards' **UUIDs** (CUDA numbers cards fastest-first, nvidia-smi by PCI bus, so an index
  can name a different card; a UUID cannot), with `CUDA_DEVICE_ORDER=PCI_BUS_ID`. AMD:
  `ROCR_VISIBLE_DEVICES` holds the ROCr UUIDs (`GPU-<KFD unique_id>`, the index when there is none)
  and `HIP_VISIBLE_DEVICES` the renumbered `0..n-1`. Without GPUs every list is empty
  (`NVIDIA_VISIBLE_DEVICES=void`), and on AMD the process also gets none of the device groups, so
  the kernel keeps it off `/dev/kfd`. This is cooperative for NVIDIA (`/dev/nvidia*` are usually
  world-readable); containers are enforced.
- **GPUs, container runtime:** `--gpus "device=<uuid>"` (NVIDIA Container Toolkit) or CDI
  `--device nvidia.com/gpu=<uuid>`; AMD: `--device /dev/kfd` plus only the assigned
  `/dev/dri/renderD*`. `NVIDIA_VISIBLE_DEVICES` is always set (`void` without GPUs), because CUDA
  images declare `all` and a host whose default Docker runtime is `nvidia` would otherwise expose
  every card.
- **Never root by default.** When the agent runs as root, process workloads run as
  `--workload-user` (an unprivileged account, e.g. `nobody` or a dedicated user); without it,
  process workloads are refused and the Machines page says why. An agent that is not root runs
  processes as its own user. Containers run with the engine's defaults plus
  `--security-opt no-new-privileges`, never `--privileged`, and (1.6.9) a 2 GiB `/dev/shm` (`--shm-size`; an engine
  on several GPUs needs more than the default 64 MiB).
- **Limits.** Processes run in their own process group. On a systemd host with a root agent they get
  a transient scope with `MemoryMax` and `CPUQuota`; otherwise only rlimits: no core dumps, and an
  address-space cap for memory on workloads without GPUs (GPU runtimes reserve huge address
  ranges). CPU is then not capped, only counted for placement. Containers get `--cpus` and
  `--memory`.
- **Ports.** Container ports are published on one address: the agent's own address towards the
  server (`--bind-address` to change it). The server dials a replica only on its machine's own connection address
  (or one inside `REPLICA_NETWORKS`) and on a port of the range the agent announced (1.6.5,
  `forgeyard/machines/replica_address.py`): the agent reports the address, the server decides.
- **Networks** (1.7, #461). No replica container joins the engine's default network, where every other container on
  the host could reach the engine's own port at the container's address, around the key guard. On Docker every replica
  joins one bridge, `forgeyard-replicas`, made by the agent when it is missing, with inter-container traffic off
  (`com.docker.network.bridge.enable_icc=false`); Docker keeps user-defined bridges apart, so containers on other
  networks cannot reach it either. A network of that name that lets containers talk is never joined: the replica fails
  to start, saying so. On Podman (no such bridge option) each replica gets a network of its own, named as its
  container, with `isolate=strict` (netavark 1.7, Podman 4.6) and the label `forgeyard.agent`; it goes when the replica
  is removed, and the agent removes its labelled networks that no container uses when it starts. Rejected: a network
  per replica on Docker (its default address pools hold about 30 networks, fewer on a host with Compose projects, and
  a replica would fail to start past that) and `--network none` (nothing could be published). No recipe needs two
  containers to talk: the gateway reaches each replica through its guard. The HIP probe (#427) keeps `--network none`.
  Containers an older agent started stay on the default network until their next start; the agent adopts them and
  logs a warning for each (`owned()` reports `isolated`). From 1.7.1 (#469) the status of such a replica carries
  `default_network: true` until its container starts again, and Setup health and the machine's page name its
  deployment (`replicas-default-network`). The server keeps this in memory only: each agent sends a full status when
  it connects. An older agent sends nothing and nothing is shown; an older server ignores the field.
- **The reverse tunnel** (1.7.0, #194, `forgeyard/machines/tunnel.py`, `forgeyard/agent/tunnel.py`). When the server
  does not dial a replica (its address refused) or cannot connect to it (`machines/reachability.py`), and the agent
  declares `tunnel` (in hello's `runtime_info`: its `features` stay at the 16 servers up to 1.4.0 accept), the gateway's requests to it go back over WebSockets the agent opens: the server sends
  `tunnel_open {tunnel: <id>}` on the stream, the agent connects to `/agent/v1/tunnel/<id>` with its credential, and
  each connection carries one HTTP exchange at a time (a JSON head, the body in binary frames, an `end` frame), kept
  idle for reuse up to 60 s, at most 4 idle per machine. The agent hands a request only to that replica's own key
  guard, by replica id. A machine's `reach_via` (auto, tunnel, direct) overrides the choice. Rejected: multiplexing
  over the control stream (a large answer would hold up heartbeats and orders) and a raw TCP tunnel (a second
  protocol through proxies that pass only HTTP and WebSocket).
- **Machine-side limits** (1.7.1, #468, `forgeyard/workloads/imagerules.py`). A machine's own agent settings may
  list the images it runs (`[workloads] allowed_images`, `FORGEYARD_ALLOWED_IMAGES`, `--allowed-image`): full
  image-name patterns and digests. The server cannot change them: they live only in the agent's config. No list: every
  image, as before. With a list the agent refuses, whatever the server sends: a replica whose image no entry allows
  (it ends `failed` for good, with a reason and the status `code` `image_not_allowed`, so it is never retried), a
  process workload unless `allow_processes` is set (`process_not_allowed`), a download or relay of such an image
  ("Download to…", the image relay, a version tried), and an uploaded or copied image file unless the file proves a
  listed digest (below). The agent reports the limits in hello's `runtime_info.limits` (`{workloads, images,
  processes}`; servers before 1.7.1 keep only the `runtime_info` keys they know, so they drop it); the server keeps
  them per machine, the machine page shows them, and both schedulers (`scheduler._runtime_problem`,
  `placement.runtime_problem`) leave the machine out for a variant or workload it would refuse, with the reason. An
  entry the server cannot read is dropped but the list stays, so a report never reads as fewer limits than the agent
  has. `--no-workloads` reports `{"workloads": false}`: the page says the machine reports hardware only.
  - *Matching.* References are normalised as Docker reads them (`ubuntu` is `docker.io/library/ubuntu:latest`,
    `index.docker.io` is `docker.io`, the registry host in lower case); patterns are not, and must name their
    registry (`vllm/*` is refused at start). The glob is GitLab Runner's `allowed_images` (doublestar: `*` and `?`
    stay within one path part, `**` crosses them, the whole reference must match). GitLab matches the name as
    written, so `ruby:*` there misses `docker.io/library/ruby:3`; normalising the reference and requiring full
    patterns removes that ambiguity. Buildkite's agent limits what it checks out with `--allowed-repositories`,
    regular expressions over the repository URL; rejected here because a missing anchor or an unescaped dot
    (`docker.io/vllm/.*` also matches `dockerXio/vllm/…`) allows more without a word. A digest entry matches a
    reference pinned by that digest, whatever its name. An empty list is refused at start (it would read as "every
    image"); at most 64 entries.
  - *Uploaded files* (`forgeyard/agent/workloads/archive.py`). The names inside an archive prove nothing, so an
    upload is matched by digest only, and only by digests the agent computes from the bytes it passes on to
    `docker load`: every member is hashed as it streams; `manifest.json` names each image's config, whose hash is the
    image Id; `index.json` and the blobs under `blobs/sha256/` add manifest and index digests, each only when the
    blob hashes to its name. Every image in the file must have a listed digest. The tar's end-of-archive blocks are
    held back until then: Docker (classic and containerd stores) and Podman read the whole tar before they load
    anything, so a refused file never gets its end and the engine is stopped while it waits (`load()`), loading
    nothing. A gzip file is checked through its decompressed tar, all gzip members (engines read them all), and the
    compressed chunk that holds the tar's end waits for the check with everything after it; bzip2, xz and zstd files
    are refused on a machine with a list (they cannot be checked).
  - *What it does not cover.* Images already on the machine and containers already running are not touched; a
    process workload's program is not an image (hence `allow_processes`). The list limits which images run, not what
    a running image does with the model, ports and GPUs it is given.
- Anyone who can create a workload can run code on the machines. That is why only admins and
  operators can.

### Desired state and the agent

The server keeps, per machine, the full list of replicas that should run there (spec and
generation) and sends it to the agent on connect and on every change (`desired`). The agent
compares it with what actually runs, stops what is not wanted, starts what is missing, applies the
restart, retry and time-limit rules and reports every replica's state (`status`). It never gets
commands such as "start X", so a lost message, a reconnect or an agent restart just converges
again.

- **Adoption:** the agent remembers each replica in `<state dir>/replicas/` (pid, its kernel start
  time and the boot id; container name). A restarted agent finds its processes (the same pids;
  never a stranger that reused a pid) and its containers (labels `forgeyard.agent`,
  `forgeyard.replica`, `forgeyard.generation`), takes them over and starts nothing twice. Until the
  server's first list arrives it only watches. **Stopping the agent leaves workloads running**;
  stop them from the UI.
- **Output:** a process writes straight to `<state dir>/logs/<replica>/output.log`, kept to the last
  `--log-max-mb` MB (10); containers use the engine's log driver with the same budget. The detail
  page shows a live tail: the browser asks the server every 2 s and the server asks the agent over
  its WebSocket. When a replica ends, its last 100 lines are kept on the server for the page.
- **Protocol:** still version 1, extended compatibly. The agent lists `features: ["workloads"]` in
  `hello`, the server answers with its own in `welcome`, and `desired`, `status`,
  `logs_request` / `logs` only flow when both have it. An M1 agent keeps working (it is just
  never given work); an M2 agent on an M1 server only reports hardware.
- **Agent options:** `--workload-user`, `--work-dir` (one directory per process replica; default
  next to the state directory, never inside it), `--port-range` (30000-32767),
  `--bind-address`, `--container-engine auto|docker|podman|none|<path>`,
  `--limits auto|systemd|rlimit`, `--log-max-mb`, `--no-workloads`; for models `--model-cache DIR`,
  `--model-local-dir DIR` (repeatable) and `--allow-private-model-hosts`. `python -m forgeyard agent
  runtimes [--workload-user …]` prints what it can run here without joining.

## Models

**Two pages in the console** (1.4, #92). **Serving** (`/serving`) is what runs now: the deployments
grouped by kind, with **Deploy a model** (`/serving/deploy`) and each deployment's page
(`/serving/<id>`, edited at `/serving/<id>/edit`). **Models** (`/models`) is the library: **Catalog**
(the default: the models that can be deployed, with *Download to…* and Deploy), **Engines** (the
recipes: the console says *engine*, the API and the YAML files keep *recipe*) and **Sources** (admins
only: GGUF URL hosts, `local://` directories, the Hugging Face token). The menu is Machines, Serving,
Models, Cloud, Playground, API keys, Usage, Users, Audit log, numbered 01 to 09 on each page. Only
addresses a released version had redirect: 1.3's `/models/deployments/<id>[/edit]`, `/models/deploy`,
`/models?tab=routes` and `?tab=deployments` open Serving; `?tab=catalog` is the Catalog; `/playground?tab=vision`
opens the Playground on the first ready vision model (or its picker, open, when there is none). The tab names
used only while 1.4 was made (`?tab=serving`, `library`, `model-library`) are gone.

**Serving → Deploy a model**: pick a model from the catalog and an engine, set the parameters, and
the page shows how much memory one replica needs and where it would go, before anything is created
or downloaded. A deployment is one service workload plus a
gateway route: programs reach it at `/v1` with its **model name** (see *Gateway and API keys*). Its
page shows that name, its usage, each replica and a small **Try it** that checks one replica directly.

- **Adding a model** (admins), three ways on **Models → Add a model** (the Catalog tab):
  - **Recommended**: a curated list ([forgeyard/models/recommended.yaml](../forgeyard/models/recommended.yaml),
    easy to edit) of models known to work with the built-in recipes, grouped: Qwen3 (chat 0.6B to
    32B, two GGUF builds for the CPU, Embedding and Reranker 0.6B / 4B), other open chat models
    (gpt-oss-20b, Gemma 4 E2B / E4B / 12B / 26B-A4B / 31B, Gemma 3 4B / 12B / 27B, Llama 3.2 3B and
    3.1 8B), speech to text (Whisper small and
    large-v3 turbo for faster-whisper) and BGE-M3 with its reranker. Each says its task, the
    recipe it is meant for, about how much it downloads and how much memory one copy needs. Gemma 3
    and Llama are **gated**: they need a Hugging Face token whose account accepted the licence
    (Gemma 4 is not). A **Vision** group (1.3) has Qwen3-VL 2B / 4B / 8B for vLLM and Qwen3-VL 2B / 8B
    as GGUF with their projector files for llama.cpp. A **Text to speech** group (1.3) has Qwen3-TTS
    0.6B / 1.7B CustomVoice for vLLM-Omni, Qwen3-TTS 1.7B as GGUF and Chatterbox Turbo for llama.cpp,
    and Kokoro-82M for speaches; speech entries are pinned to a commit, list the languages they
    speak, and a conversion without a licence of its own names the original it comes from
    (`license_from`), whose licence `scripts/check_recommended.py` reads. A **Video** group (1.3) has Wan2.1-T2V-1.3B (pinned to the commit used for
    the A100 acceptance) and Wan2.2-TI2V-5B for vLLM-Omni, pinned to a commit. An **Images** group (1.3) has
    Z-Image-Turbo, Stable Diffusion XL and FLUX.1-schnell for vLLM-Omni, Z-Image-Turbo and FLUX.1-schnell
    as GGUF with their text encoders and VAE for stable-diffusion.cpp, and Stable Diffusion 1.5 GGUF for
    the CPU; image entries are pinned to a commit, and a GGUF entry names its `components`. FLUX.1-dev,
    SD-Turbo, SDXL-Turbo and SD3.5 are left out by licence. Every entry names its **licence**, and the list
    may hold only licences that allow commercial use (`ALLOWED_LICENSES` in
    forgeyard/models/recommended.py): permissive ones (Apache-2.0, MIT, BSD), OpenRAIL-style ones, and
    model licences whose terms allow it. Gemma's terms (commercial use allowed, a prohibited-use policy
    that passes on to users, and Google's right to restrict use that breaks it) and Meta's Llama 3.1 /
    3.2 community licences (commercial use below 700 million monthly users, with attribution) stay on
    the list, marked gated, with their licence shown; licences that forbid commercial use (CC-BY-NC,
    research-only) may not be added.
    BGE-M3 is added at `refs/pr/130`, Hugging Face's own safetensors conversion (its main branch
    has PyTorch weights only). `python scripts/check_recommended.py` checks every entry against
    Hugging Face with Forgeyard's own inspector and estimator.
  - **Search Hugging Face**: the server asks `<HF_ENDPOINT>/api/models` (the browser never talks to
    Hugging Face), with filters for the task and the format (safetensors, GGUF, CTranslate2), most
    downloaded first (a rerank search also covers text classification, where many rerankers are
    filed, and lists names containing "rerank" first), and shows downloads, likes, last update, gated,
    and the size when Hugging Face reports it. Answers are cached for 5 minutes; 30 searches per minute per admin. Without internet
    the page says so and the recommended list (and adding by source) still work.
  - **Enter a source**, as below.

  Choosing a model inspects it (next point) and shows the recipe it would run with, what one copy
  reserves with that recipe's defaults (GPU or CPU, switchable when the recipe has both), and the
  machines it **fits on right now**, or why it fits nowhere, before anything is added.
- **Catalog** (admins): add `hf://<org>/<name>` (optionally a revision and, for GGUF repositories,
  the file), a GGUF URL from an allowed host, or `local://<dir>` under an allowed directory. The
  model is **inspected without downloading it**: the commit it pins to, the files and their size,
  `config.json`, the safetensors headers (parameter counts) or the GGUF header (read with HTTP range
  requests). A token for gated repositories is used for that only, never stored. Admins can add
  engine arguments per recipe to a model (Qwen3-Reranker needs vLLM's `--hf-overrides`).
  Inspection also reads (1.3) the **licence** (the card's `license`, its `license_name` for "other", or
  a `license:` tag), whether it is **gated**, and **what it takes besides text**: images from a
  `vision_config` or an image token, audio from an `audio_config`, video from a video token or a
  `video_preprocessor_config.json` (Omni models through `thinker_config`). A GGUF repository's
  **projector files** (`mmproj-*.gguf`) are not model choices: one is chosen with the model (F16 by
  default, else BF16, Q8_0, the first; or none), read for `clip.has_vision_encoder` /
  `clip.has_audio_encoder` (vision means images and video in llama.cpp), and downloaded with it.
  Catalog entries from before 1.3 have no such reading: unknown for safetensors (media are passed on
  and the engine answers), text only for GGUF.
  **Speech models (1.3):** Hugging Face's `text-to-speech` is the `tts` task. Qwen3-TTS's layer counts
  come from its `talker_config` (the language model that writes the audio codes; Omni chat models keep
  their own) and its built-in voices from `talker_config.spk_id`; a repository of `model.onnx` files
  is the `onnx` format (speaches' Kokoro and Piper; the whole repository is downloaded, README included,
  since speaches reads the card to choose how to run it), with a Piper voice's sample rate from its
  `config.json`. A TTS model's projector is its audio decoder, so it is stored as taking no media.
  **Image models (1.3):** Hugging Face's `text-to-image` is the `image` task. A repository with
  `model_index.json` is the new `diffusers` format: its components (the entries that are a
  `[library, class]` pair) are read from their safetensors headers (parameters, bytes, dtype), the
  download is model_index.json and the components' directories with one set of weights each (the plain
  files when fp16 variants sit beside them; nothing from the top level, where single-file checkpoints
  would double it), and a UNet's `sample_size` gives the native size (else 1024). A GGUF or safetensors
  repository read for the `image` task is a model for stable-diffusion.cpp: the chosen file and, found
  by name or named by the caller (`components`: `vae`, `llm`, `t5xxl`, `clip_l`, `clip_g`), the files
  beside it; with a text encoder among them the model is split (`--diffusion-model`), else a single
  checkpoint (`-m`); the native size comes from the name (Stable Diffusion 1.x 512) or is 1024.
  **Video models (1.3):** Hugging Face's `text-to-video` is the `video` task. A diffusers repository whose
  `model_index.json` names a text-to-video pipeline (`WanPipeline`, or a `…VideoPipeline` that is not
  image-to-video) is a video model: its components are read as for images, and its native size, frame
  rate and size multiple come from its VAE and transformer configs: the VAE packs 8 × 8 pixels (16 × 16
  for Wan2.2's, `scale_factor_spatial`) and the transformer 2 × 2 of those into a token, so Wan2.1 makes
  832x480 at 16 fps in multiples of 16, and Wan2.2-TI2V-5B (`expand_timesteps`) 1280x704 at 24 fps in
  multiples of 32. 1.5.5 (#143): the image-to-video pipelines vLLM-Omni 0.32.0 runs
  (`WanImageToVideoPipeline`, `SanaImageToVideoPipeline`, `HunyuanVideo15ImageToVideoPipeline`) are video
  models too, and `meta.video.image_input` says what a request may carry: `optional` (Wan2.2-TI2V-5B),
  `required` (those pipelines) or `none`; an entry without the key is read from its pipeline class
  (forgeyard/models/videoinput.py).
- **Recipes** are YAML ([forgeyard/recipes](../forgeyard/recipes)): tasks, formats, the protocol per
  task, parameters, the estimate method, a health check, and **variants** per hardware (vendor,
  NVIDIA compute capability or AMD gfx target, driver version), each a pinned container image or,
  for CPUs without Docker, a pinned release the agent downloads and checks against its SHA-256.
  Built-in images are pinned **by digest** as `repo:tag@sha256:…`: the agent pulls and runs the
  digest, so a tag moved on the registry cannot change what runs. The UI shows the tag. To bump
  an engine, change the tag, run `uv run --no-sync python scripts/pin_images.py --write` (it resolves
  the multi-architecture digest from Docker Hub or GHCR and checks the platforms each variant
  claims), and review the diff; without `--write` it checks that every digest still matches its
  tag. A test fails if a built-in image has no digest. Admins add custom recipes on **Models → Engines**
  (a digest is recommended there too). 1.3 adds to recipes: a `media` block (what the engine takes in
  chat: `inputs` of image, audio, video, and `files`), `advanced: true` on parameters (the deploy form's
  collapsed Advanced section), `optional_args` with `if_model` (`mmproj`, or a medium the model takes)
  and the `{mmproj_file}` placeholder, the estimate's `vision_overhead` / `video_overhead`, a `tts`
  block for text to speech (the formats the engine makes and its default, how it streams, the path
  that lists its voices, its default voice, the request fields the gateway fills in for it, whether
  it can speak Chinese, Japanese and Korean), the estimate's `codec_overhead` and the
  `{gpu_util_main}` / `{gpu_util_codec}` placeholders for two-stage engines. A
  deployment made before a recipe gained a parameter renders that parameter's default. Built in:

  | Recipe | Serves | Runs | Pinned |
  |---|---|---|---|
  | `vllm` | chat (safetensors) | NVIDIA, AMD | `vllm/vllm-openai:v0.35.0` (CUDA 13.0, driver ≥ 580), `v0.32.0-cu129` (driver 575–579: vLLM published no `-cu129` image after 0.33), `vllm/vllm-openai-rocm:v0.35.0` |
  | `vllm-pooling` | embeddings, rerank | NVIDIA, AMD, shares a GPU by default | the same images, `--runner pooling` |
  | `llama-cpp` | chat (GGUF) | NVIDIA, AMD (ROCm for Instinct and the discrete cards its image is built for, Vulkan for APUs and every other AMD GPU, with the render node only), CPU (container or process) | `ghcr.io/ggml-org/llama.cpp:server-{cuda,rocm,vulkan}-v1.0.0-b12359-b1b770d` and `server-v1.0.0-b12359-b1b770d` (llama.cpp 1.0.0, 1.3.1; b12242 before), release `b12359` for the process |
  | `faster-whisper` | speech to text | NVIDIA, CPU, shares a GPU by default | `ghcr.io/speaches-ai/speaches:0.8.3-cuda` / `-cuda-12.4.1` / `-cpu` |
  | `speaches-tts` (1.3) | text to speech (ONNX: Kokoro, Piper), English | CPU (container) only: ONNX Runtime ran Kokoro on the CPU even in the CUDA image | the speaches CPU image |
  | `vllm-omni-tts` (1.3) | text to speech (safetensors: Qwen3-TTS) | NVIDIA, one GPU, shares it by default | `vllm/vllm-omni:v0.32.0` (CUDA 13.0, driver ≥ 580), `vllm serve <model> --omni` |
  | `vllm-omni-image` (1.3) | images (diffusers pipelines) | NVIDIA, one GPU, shares it by default | the same `vllm/vllm-omni:v0.32.0` |
  | `vllm-omni-video` (1.3) | video (diffusers text-to-video pipelines: Wan) | NVIDIA, one GPU, shares it by default | the same `vllm/vllm-omni:v0.32.0` |
  | `sd-cpp` (1.3) | images (GGUF, single files) | NVIDIA (CUDA), AMD (Vulkan, render node only), CPU (process) | `ghcr.io/leejet/stable-diffusion.cpp:master-{cuda,vulkan}` by digest (rolling tags; the first CUDA pin crashed on an A100 and was replaced, #43), release `master-1043-3be2378` (.zip, glibc 2.39) for the process |

  `llama-cpp` also serves `tts` (a TTS GGUF with its projector) on every variant.
- **Estimate** (per replica, per GPU): safetensors = parameters × bytes (FP8 keeps embeddings in 16
  bits) + KV cache (2 × layers × KV heads × head size × context × concurrent sequences × bytes;
  1.4.5, #167: per layer kind, `forgeyard/models/kvlayout.py`: sliding-window layers hold at most
  window − 1 + 2 × `--max-num-batched-tokens` in flight per sequence (1.4.5, #201: the recipe passes it,
  2,048, at most concurrency × context, 2,496 for Gemma 4 with media, vLLM's own A100 choice; unset, vLLM picks
  it by card), MLA one latent of `kv_lora_rank +
  qk_rope_head_dim` values with no V and on every GPU, recurrent layers a fixed state per sequence,
  two with prefix caching, and KV-shared layers nothing; llama.cpp: sliding layers `window ×
  sequences + 512` cells padded to 256, MLA K only, recurrent state in 32-bit floats) +
  the recipe's engine overhead + the CUDA context (0.4 GiB, measured on an A100); GGUF = the exact
  tensor sizes of the offloaded layers + their KV cache + the logits buffer + overhead (the layers
  left on the CPU, the output layer unless all are offloaded, and their KV cache are the estimate's
  `ram`, reserved on the machine's RAM row: 1.4.5, #166); whisper =
  the model files + overhead. A declared `vram` replaces it (required for `local://` models).
  A model that takes images (1.3) adds the recipe's **vision term**: on vLLM `vision_overhead`
  (1.5 GiB: vLLM runs the vision encoder on the largest image at startup and keeps an encoder cache
  before it sizes the KV cache; the vision weights are already in the model's), plus
  `video_overhead` (1 GiB) when video is on; on llama.cpp the projector file as it is (it is loaded
  whole, onto the GPU by default) plus `vision_overhead` for its buffers (measured on the CPU). With
  images on, the estimate notes that images take context tokens.
  **Two-stage speech engines (1.3):** vLLM-Omni runs Qwen3-TTS as a talker (a language model, estimated
  like any safetensors model from its `talker_config`) and an audio decoder (code2wav) on the same
  card, each a vLLM engine that checks for its own `gpu_memory_utilization` of the card's total. The
  estimate adds the recipe's `codec_overhead` (4.5 GiB: the decoder stage, measured by vLLM-Omni at
  3.8 GiB on an A100 40GB, with its CUDA context), and rendering splits the reservation: the decoder
  gets its part as its own fraction, the talker the rest (`--stage-overrides`). A speaches TTS model is
  its files plus overhead, like Whisper.
  **Images (1.3, method `diffusers`):** the weights of every component (vLLM-Omni holds a pipeline in
  16 bits, so a float32 file counts half; stable-diffusion.cpp holds the files as stored), plus what the
  largest request the deployment allows takes: `activation_per_mp` × megapixels at *Largest side* ×
  *Images per request* when the engine makes a request's images together (vLLM-Omni) or × 1 when one
  after another (stable-diffusion.cpp), `vae_per_mp` × megapixels once, the overhead and the CUDA
  context. With *Offload to host memory* only the largest component counts. vLLM-Omni's diffusion
  pipelines read `--gpu-memory-utilization` only in their paged mode, so nothing reserves a fixed share:
  the caps, enforced by the gateway and repeated in the engine (`--max-generated-image-size`), are what
  bound the memory. stable-diffusion.cpp gets `--max-vram` from the reservation. Measured on the CPU
  (stable-diffusion.cpp): Stable Diffusion 1.5 and Z-Image-Turbo both grow linearly with the image,
  about 6.3 GiB per megapixel beyond their weights (its VAE decodes in 32 bits).
  **Video (1.3, method `diffusers`, a recipe with the `video` task):** the components' weights in 16
  bits, plus the longest, largest video the deployment allows: `activation_per_ktoken` (96 MiB) ×
  thousands of tokens, where tokens = latent frames × (W / 16) × (H / 16) for Wan2.1 (/ 32 for
  Wan2.2-5B) and latent frames = (frames − 1) / 4 + 1 (5 s of 832x480 at 16 fps: 81 frames, 21 latent,
  32,760 tokens), plus `vae_per_mp` (8 GiB) × one frame's megapixels (Wan's VAE decodes a few frames at
  a time), the overhead (1.5 GiB) and the CUDA context: about 21.6 GiB for Wan2.1-1.3B and 32.8 GiB for
  Wan2.2-TI2V-5B with the defaults. The activation and VAE terms are first estimates, to be calibrated
  on the A100 (`scripts/accept_video.py` reads the replica's own memory, below).
- **Measured per replica** (1.7.2, #283): on a shared card the card's used memory moves with every other tenant, so
  it cannot check an estimate. The agent reads what each replica's own processes hold with every heartbeat. The
  driver lists only the processes of the caller's process namespace, so the path depends on where the agent runs. An
  agent that sees the host's pids (on the host, or a container with `--pid=host`) reads NVML
  (`nvmlDeviceGetComputeRunningProcesses`) and matches the pids with the replica's: a process replica's process group
  and everything below it (from /proc), a container's processes from the engine's `top`. An agent in a container
  without `--pid=host` gets no process from NVML (1.7.2rc1 reported every container replica as `not_found` there);
  for a container replica it runs `nvidia-smi --query-compute-apps=gpu_uuid,used_memory` inside the replica's
  container (`docker|podman exec`, 5 s bound) and sums every line per card, since inside the container every process
  is the replica's own; when that fails the code is `nvidia_smi` and the reason names the step. A process replica it
  cannot match, and says so (`pid_namespace`). The heartbeat carries
  `{id, used, peak, gpus}` per live replica with GPUs, or `{id, code, reason}`; the server keeps the last one in
  `nodes.runtime_info["replica_memory"]` (no migration; a reconnect drops it) and the deployment page shows it against
  the estimate. `peak` is sampled, so a spike between two heartbeats can be missed. What cannot be measured (an older
  agent, an AMD card, a process whose memory the driver does not give) says why: never 0, never the card's delta. The
  image and video acceptance compare the replica's peak with the estimate and print it.
- **Scheduling**: filter (a recipe variant for the hardware and driver, the runtime, the GPU
  allowlist, enough memory), then score: **binpack** (the tightest card that fits; whole cards stay
  free for big models), and on a tie the machine that already **has the model cached**. Memory is
  what the agent reports **free** on the card (it may be shared with work outside Forgeyard), minus
  Forgeyard's reservations that are not in that number yet, minus `VRAM_HEADROOM_MIB` (512). Never
  the card's total. When nothing fits the deployment is refused and every machine says why and by
  how much (`wait: true` queues it instead). Replicas of one deployment go to **different machines**
  when they can (before binpack), so the gateway can balance and fail over between them. This
  spreading is the default and always on; replicas share a machine only when no other machine fits.
- **Sharing a GPU** (`share: vram`): several replicas on one card, each held to its own
  reservation; a shared card is never shared with an exclusive replica. vLLM's
  `--gpu-memory-utilization` is a fraction of the card's **total** memory and vLLM refuses to start
  unless that much is **free**, so a fixed 0.9 never starts on a shared card: Forgeyard sets it to
  (reservation − CUDA context) / total, rounded down. Since 0.34 vLLM can grow its KV cache past that
  fraction when the card has free memory, so Forgeyard starts vLLM 0.35 with `--no-enable-extensible-kv-cache`
  and the reservation stays a hard budget. Replicas on one card start one at a time (the
  next once the previous is healthy), so two engines never size themselves against the same free
  memory.
- **Model cache** on each machine (`agent --model-cache DIR`): keyed by source and revision, laid out
  like the Hugging Face cache, shared by every replica there, downloaded by the agent (resumable,
  every file checked against its SHA-256 or git blob id, progress on the page), mounted
  **read-only** into containers (the model's own directory, nothing else); files are read-only for
  processes too. Downloads go through the same guard as the server: https and public addresses
  only, every redirect checked (`--allow-private-model-hosts` for a LAN mirror).
- **Through the server** (1.4, #35; 1.4.1, #104): a machine set so, or one that could not reach the
  source, GETs its files from the server's relay, which fetches them and stores nothing. In 1.4.1 the
  relay first asks another machine whose cache has the model file to send it (`relay_send` over its
  WebSocket, then an outbound POST of the bytes): agents never accept connections from each other, so
  every byte still passes the server. The file is named to the source by the digest the server holds
  and looked up only among what that agent found on its own disk; the server hashes whole files on the
  way, holds back the last piece until the hash matches, and stops asking a source whose copy did not
  match; the fallback is machine, next machine, internet, decided before the first byte. Direct
  agent-to-agent transfers are left for Later.
- **Who:** admins manage the catalog, recipes and model sources; admins and operators deploy;
  everyone signed in sees deployments and can try them.

Real-hardware check: `scripts/accept_m3.py`.

### LoRA adapters (1.7.2, #471)

Forgeyard serves LoRA adapters that already exist (it does not train them). Decided with Tony on 2026-12-23: an
adapter is a catalog entry of its own, a deployment of the base chooses the adapters it serves, each adapter gets its
own model name and route, and a change of adapters restarts the replicas.

- **Catalog.** An adapter is a model with task `adapter` and `base_model_id`, the catalog model it runs on. Adding
  one reads its `adapter_config.json` and refuses what vLLM would refuse at startup (`peft_helper`: not LoRA, DoRA,
  `modules_to_save`, trained biases, layer replication, aLoRA, QALoRA, another initialisation, a rank over 512). The
  base must be a safetensors chat model of the Hugging Face repository the adapter names
  (`base_model_name_or_path`, case aside): two catalog entries of one repository at different revisions are both
  offered. A base with adapters, and an adapter a deployment serves, cannot be deleted; a task never changes to or
  from `adapter`.
- **Routes.** `gateway_routes.deployment_id` stays unique and keeps meaning *the deployment's own route*. An
  adapter's route has `adapter_deployment_id` and `adapter_id` instead, and one local target, the deployment, whose
  `upstream_model` is the adapter's model name: the gateway sends the request to the deployment's replicas with that
  name, and vLLM picks the adapter by it. Keys, `/v1/models`, usage and fallback tiers work on it as on any route;
  usage counts toward the deployment. Deleting the deployment deletes these routes first; the foreign keys have no
  ON DELETE (SQLite reads none from a column's own REFERENCES clause, which is how 0034 adds them without a rebuild).
- **Engine.** A recipe serves adapters when it has `lora_args` (only vLLM). The replica's arguments get
  `--enable-lora --max-loras N --max-lora-rank R --lora-modules name=${ADAPTER_PATH_i}…`: N is the number of adapters,
  R the smallest rank vLLM takes (1, 8, 16, 32, 64, 128, 256, 320, 512) that holds the largest. Adapters are loaded
  at startup (`init_static_loras` fails the start when one does not load), so no runtime loading endpoint is needed.
- **Estimate.** vLLM preallocates `max_loras × rank × (in + out)` values for every layer it can adapt
  (`create_lora_weights`), whatever the adapters target. Forgeyard adds `N × R × layers × (7h + 2q + 2kv + 3i) × dtype
  bytes` (h hidden size, q and kv the attention widths, i the MLP width), not divided over GPUs. MoE experts are not
  counted; not measured on a GPU yet.
- **Agent.** The replica's model block lists `adapters` (Hugging Face only, each with its name). The agent downloads
  each into the model cache with the model's token, never through the relay, then mounts each read-only at
  `/models/adapters/<i>` (a process gets the host path) and fills `${ADAPTER_PATH_i}`. A 1.7.2 agent says so in its
  hello (`runtime_info.adapters`, the feature `adapters`); a machine whose agent does not is not a place for a
  deployment with adapters, with the reason on the deploy page.
- **Later:** loading and unloading adapters without a restart (vLLM's runtime LoRA endpoints), adapters on other
  engines, adapters from URLs or local folders, and training.

### Fine-tuning (1.8.1, #41)

Single-machine LoRA/QLoRA fine-tuning of text chat models that vLLM serves, from a dataset to an adapter in the
catalog. Decided with Tony on 2026-12-24 (issue #41): our own trainer image (TRL + PEFT + bitsandbytes) chosen by a
recipe of kind `trainer`; three new tables and a `training_job_id` on GPU hours; training preemptible by serving, plus
a server-wide training window (community); adapters uploaded to the server and served through the relay; a console
API `/api/training/*` with OpenAI's field names and no `/v1` endpoint; chat JSONL and alpaca datasets checked on
upload; NVIDIA and AMD. Community gets the whole flow on one machine; the enterprise edition adds team GPU-hour quotas
and machine pools for training, approval, scheduled jobs and export of training audit events. The research
and the options weighed are on the issue.

**First part (this release): datasets, jobs and the seam.**

- **Datasets** (`forgeyard/training/datasets.py`). The console uploads the file as the request body; the server
  checks each line as it arrives (JSON object; chat: an optional first system message, then user and assistant in
  turns from the user, at least one assistant turn; alpaca: text `instruction` and `output`), converts alpaca rows
  to chat, and writes the chat rows to `data_dir/datasets/.<id>.part` (0600, the folder 0700), renamed to
  `<id>.jsonl` once the whole body passed. The first problem answers its code and line; at least 10 rows, at most
  200 MiB. A dataset does not depend on a base model: tokens are counted when a job starts (the trainer has the
  tokenizer).
- **Jobs** (`forgeyard/training/jobs.py`). OpenAI's vocabulary: `status` `queued | running | succeeded | failed |
  cancelled` (validating is not needed: the dataset was checked on upload), `method.type` `supervised` with
  `adapter` `lora | qlora`, `hyperparameters` `n_epochs`, `batch_size`, `learning_rate_multiplier` and the LoRA ones,
  each a value or `"auto"` (the recipe's default, resolved when the job starts), `seed`, `suffix`, `metadata`,
  `error {code, message, param}`, and events `{level, type message|metrics, message, data}`. The base must be a
  safetensors chat model from Hugging Face: the trained adapter names its repository, which 1.7.2's adapter check
  requires.
- **Ownership.** Like a deploy (`forgeyard/training/access.py`): a dataset or job belongs to a team (made by admins
  and the team's operators and managers) or to the person who made it; it is seen by admins, the team's operators
  and managers, or that person. Others get 404.
- **Data shape** (migration 0036). `datasets`, `training_jobs` (the placement columns `workload_id`, `node_id`,
  `estimate`, `checkpoint_step`, `adapter_model_id`, `preemptible` are there for the next part), `training_events`
  (`seq` per job). No foreign key to teams, people or catalog models: rows outlive them, as GPU-hour rows do;
  `base_model` keeps the base's name. `gpu_usage_daily.training_job_id` is 0 on deployment rows; a training job's
  rows will have `deployment_id` 0 and the job's id, so `gpu_hours.month_total(team_id=…)`, which the enterprise
  GPU-hour quota reads, counts training without a new reader. The column is not nullable and is part of the unique
  slot index: a nullable column there would make every deployment row a slot of its own (NULLs are never equal in a
  unique index), and `add_to_row` relies on the index to refuse a second insert by another server.
- **Extension hooks.** `training_admit(db, caller, job)` at creation: a refusal answers its status and code (quotas),
  `"hold"` stores the job as `pending_approval` (approval; the enterprise package moves it on). `training_hold(db,
  job, now)` in `startable`: a held job stays queued (schedules, per-team windows) and says the hook's reason as an
  event, "Held: ..." (#582); a running preemptible job a hook holds is stopped as at the training window's end and
  goes back to the queue (`window.hold_running`; a non-preemptible job runs to its end). The training dispatcher also asks `placement_check`, `placement_filter` and `gpu_filter`
  about a queued job (#582), with a `Training` context (`forgeyard/training/dispatch.py`: `kind` "training", the
  job, `team_id`, `device`, `gpus` 1 or 0, `amount` the estimate, one replica, no deployment) and `Ask(adding=1)`, so
  a team's machine pools, card reservations and GPU quotas apply to its jobs unchanged; a refusal keeps the job
  queued with the check's text, and a running job is never asked again. Without an extension every job is queued and
  startable. Training audit records (`training.*`) reach the audit export with no hook.
- **The seam.** `jobs.startable(db, now)` answers the queued jobs, oldest first, that no hook holds. The training
  dispatcher of the next part calls it each round, places a job as a task workload on cards no serving replica
  reserves, sets `running`, and stops the workload of a job cancelled while running.

**Second part: the trainer (#576).**

- **Image** (`images/train`): python 3.13 slim (pinned by digest) with torch 2.14.1 from PyTorch's index (+cpu,
  +cu130, +rocm7.2), transformers, PEFT, TRL, accelerate, datasets and bitsandbytes, pinned with hashes
  (`compile.sh`); no model inside, no network at run time, an unprivileged user. Licences: torch BSD-3-Clause, the
  Hugging Face libraries Apache-2.0, bitsandbytes MIT. Built per variant by `publish-images.yml`; CI's `train-image`
  job runs `selftest.py` (a real CPU run on a tiny random Qwen2: a LoRA run, SIGTERM then exit 75 with a checkpoint,
  the resume) in the pinned venv and in the CPU image. Layering on the pinned vLLM image (the research's size idea)
  was not taken: it would tie the trainer's torch to vLLM's, and the AMD and CPU builds have no such base.
- **The contract** (`images/train/forgeyard_train.py`): `--job <in>/job.json --model <base> --data <in> --out <out>`.
  In (read-only): `job.json` (method, resolved hyperparameters, `base_repo`, micro-batch, max length, seed,
  `save_minutes`) and `train.jsonl` (`valid.jsonl`). Out (writable, kept between attempts): `checkpoints/`,
  `metrics.jsonl` (one line per logged step: step, total_steps, epoch, loss, learning_rate, grad_norm, eval_loss,
  at), `adapter/` (adapter_config.json, adapter_model.safetensors) and `result.json` (steps, train_loss,
  trained_tokens). Exit 0: the adapter is there; 75: stopped by SIGTERM, with a checkpoint when training had begun;
  else failed. The adapter config is rewritten to what 1.7.2 checks: `base_model_name_or_path` = the base's repo,
  `modules_to_save` none, target modules by short name. A custom trainer recipe may run any program that keeps this
  contract. 1.8.2 (#605): job.json's `samples` (`{count, max_tokens, points, prompts}` or null) asks for sample
  answers in `samples.jsonl` (a prompts line, then one line per round: the base with the adapter disabled before the
  first step, then `points` evenly spaced steps, each also saved as a checkpoint and kept (other checkpoints rotate, the
  newest two kept); greedy, the job's seed, texts cut at 4,000 characters, a line at most 96 KiB). Optional: a trainer
  that writes none is still valid.
- **Recipe kind `trainer`** (`forgeyard/training/recipes.py`): separate from the engine recipes, so nothing that
  deploys ever sees one. Fields: `methods`, `defaults` (what "auto" means: 3 epochs, batch 16, lr 2e-4 times the
  multiplier, rank 16, alpha twice the rank, dropout 0.05), `micro_batch`, `max_length`, `save_minutes`,
  `stop_grace`, `estimate` overheads, `args` with `{model_path}`, `{job_in}`, `{job_out}` (rendered as
  `${MODEL_PATH}`, `${TRAIN_IN}`, `${TRAIN_OUT}` for the agent), and variants (`forgeyard_image: train | train-cuda |
  train-rocm`, the image at the server's version, or `image`, or an installed `command`), each with the methods it
  cannot run (`unsupported`). Custom trainer recipes are stored with the custom engine recipes (`kind: trainer` in the
  YAML) and left out of every engine list.
- **Estimate** (`forgeyard/training/estimate.py`): base weights (as stored; NF4 for QLoRA's linear layers; float32 on
  a CPU) + LoRA parameters with their gradients and AdamW state (16 bytes each, 10 with 8-bit AdamW) + activations
  (gradient checkpointing on GPUs) + float32 logits and their gradients + the recipe's overhead. Not calibrated yet:
  #583 measures the peak on the lab GPUs.

**Third part: jobs run (#577).**

- **Dispatcher** (`forgeyard/training/dispatch.py`, a leader-only loop every 5 s, `LEADER_WORK` "training"): follows
  the running jobs, then places `jobs.startable(db)` oldest first under the placement lock. Machines: online, with the
  agent feature `training` (declared as `runtime_info.training`), the team's when the team has machines, the last
  attempt's first. On a machine the first variant of the trainer that matches its hardware, trains the method and
  fits (`placement.fit`, plus the RAM pool for a CPU variant) runs. A GPU job takes one whole card (`share:
  exclusive`, `vram` = the estimate); a CPU job holds the estimate in the RAM pool (`Replica.vram`), not as
  `resources.memory`, which the process runtime turns into an address-space limit that a trainer's threads exceed.
- **Workload**: runtime `training`, kind task, `restart: never`, no retries, one replica created already placed, its
  model block the base. `placement.place_pending` skips such replicas; a replica that loses its machine sends the job
  back to the queue. The job's columns from phase 1 hold the rest (`workload_id`, `node_id`, `estimate` with the
  variant, `checkpoint_step`, `trained_tokens`); `hyperparameters` become the resolved numbers at the first start.
- **Agent** (`agent/workloads/training.py`): the desired replica carries `training` beside its spec (job, job.json,
  the dataset files with SHA-256 and server path, `stop_grace`). The agent makes `<model cache>/training/<job>/in`
  (job.json, the files fetched from `/agent/v1/training/<replica>/<file>` with its credential) and `out` (0777 inside
  0711: the trainer runs as another account), mounts them at /job/in (read-only) and /job/out, reports new metrics
  lines every 5 s at most, and the checkpoint step and `result.json` at the end. `desired.training_jobs` lists the
  job directories a machine keeps (jobs not finished that last ran there); the rest are removed. 1.8.2 (#605): new
  `samples.jsonl` lines go the same way as the status's `samples` (at most 12 lines and 256 KiB a status, a line over
  128 KiB left out); the server cuts texts at 4,000 characters and lists at 20, drops a line still over 128 KiB, and
  stores them as `samples` events (`forgeyard/training/samples.py`). An older server rebuilds the training block from
  numbers and never sees them; an older agent sends none.
- **Endings**: exit 0 succeeded; exit 75 back to `queued` (the next attempt prefers the machine with the checkpoint);
  other exits failed with the agent's reason and the last 20 log lines. Cancel removes the workload; the agent stops
  the trainer with the recipe's `stop_grace`. Metrics events: one per job every 10 s at most, every line with an
  evaluation loss, and the last line (the agent repeats it in each later status, so a throttled last line is not lost).
- **GPU hours**: training replicas are metered like deployments' replicas, in rows with deployment_id 0 and the job's
  id in `training_job_id` (the slot of 0036); the usage page groups them per job.

**Fourth part: the adapter (#578).**

- **Upload** (`training/agentapi.py`): when the trainer exits 0, the agent POSTs `adapter_config.json` and
  `adapter_model.safetensors` from `out/adapter` to `/agent/v1/training/<replica>/adapter/<file>` (its credential,
  Content-Length; three tries a file) and checks the size and SHA-256 the server answers, before it reports the
  replica ended; a failed upload fails the replica with the reason. The server takes it only for a training replica
  of that machine, not ended, of a running job, and only with room on its disk (a 1 GiB margin); each file goes
  through a `.part` into `data_dir/adapters/<job id>/` (0600 files, 0700 folders).
- **Landing** (`training/adapters.py`): the dispatcher turns a replica that exited 0 into a catalog entry: model kind
  `trained` (beside `hf`, `url`, `local`), task `adapter`, `base_model_id` the job's base, `meta.files` the two files
  with sizes and SHA-256, `meta.training_job` and `meta.training_job_id`, source `trained://<job>`. Its checks are
  1.7.2's (`models/adapters.py` summary and base_problem: LoRA that vLLM loads, trained on the base's repository)
  plus a safetensors header with tensors. The name is `<base>-<suffix or ft>-<6 characters of the job id>`, cut to
  64 characters, made unique. `training_jobs.adapter_model_id` (0036) points at it; the API's `fine_tuned_model` is
  its name while it is in the catalog. A check that fails fails the job (`adapter_missing`, `adapter_invalid`); a job
  that does not succeed has its uploaded files removed after the dispatcher's round commits.
- **Serving**: a deployment of the base adds it like any adapter (routes, vLLM's `--lora-modules`, the estimate's
  slots). Its model block is `{kind: trained, name, path: /agent/v1/training/adapter/<model id>, files}`; the agent
  fetches each file from the server into `<model cache>/trained/<24 hex of the files' SHA-256>` (0644 in 0755) and
  checks it, once per content. The server serves a file only to a machine with a replica (wanted, not ended) whose
  model block names that adapter. An agent before 1.8.1 refuses any adapter that is not from Hugging Face, so the
  scheduler places a deployment with a trained adapter only on machines with the feature `training`. Trained adapters
  are not offered for downloads ahead (`trained_adapter`); removing the catalog entry removes the folder. Not yet in
  backups (they hold `datasets/` since #575).

**Fifth part: serving comes first (#579).**

- **Which jobs** (`training/preempt.py` `releasable`): placed, not-ended replicas of training workloads still desired
  running whose job is `running` and `preemptible` (the 0036 column, default true; `false` only from an admin).
- **When**: `scheduler.place_replica` (every placement of a deployment's replica: create, scale, wake, a replica placed
  again) and `scheduler.preview` call `preempt.room` only when `choose` finds nothing. It evaluates the machines again
  with those replicas in placement's `release` (their holds ignored, the memory they use now credited back), takes
  the machine `choose` would pick, and adds that machine's releasable replicas newest-started first until
  `evaluate_node` fits: the fewest jobs, with the least lost work. No other machine's jobs are touched.
- **Stopping**: `preempt.stop` stops each workload like a person's Stop (`state.stop`): the replica leaves the
  machine's desired state, which also carries the serving replica, so one poke does both. The agent runs every stop
  before any start (`Supervisor.reconcile_once`), so the serving replica starts only after the trainer, given
  `stop_grace` after SIGTERM, saved and exited; no gate was added for it. `desired.training_jobs` still lists the job,
  so its directory and checkpoint stay. The agent's status for the removed trainer (`state: stopped`) carries its
  `training` part, so the server learns the step of the checkpoint saved on the way out.
- **Requeue** (`training/dispatch.py` `follow`): a job whose workload is no longer desired running is over once its
  replica is ended (final, or `stopped` when a full status no longer has it); exit 0 and `exited` still succeeds,
  anything else goes back to `queued` with its `checkpoint_step`. The serving replica holds the card from the moment
  it is placed, so the job cannot be placed back onto it in the next round; it prefers the same machine later.
- **The same device kind** (#592, Tony 2026-12-27): a job that ran before keeps the device kind of that attempt
  (`job.estimate.device`). `dispatch.place` skips the variants of the other kind, so a job stopped on a GPU waits for
  a GPU and never resumes on the CPU variant (float32, 1-2 orders of magnitude slower, holding the RAM the whole
  time); its waiting reason says so.
- **Preview**: each placed replica that would stop jobs carries `stops_training` (public job ids); `plan_for` drops it
  for a machine the caller does not see.
- **A trainer's reservation** (`workloads/state.py` apply_status): a replica without a health check is ready, so its
  reservation stops counting once the machine reports its memory again, as soon as it runs. A trainer's memory grows
  until its first step, so a training replica is ready only once its status carries a metrics line. Before that a
  CPU job's estimate counts in the RAM (a second job or a deployment cannot take it), and releasing the job credits
  nothing back.

**Sixth part: the training window (#580).**

- **The setting**: `training.run_window`, a `server_settings` row like `batch.run_window` (no migration), checked and
  evaluated by the same helpers, now in `forgeyard/runwindow.py` (batches import them from there). A missing row or a
  stored value that is not a window means always, so a server that never sets it behaves as before. Community, like
  batches' window (#41 decisions 3 and 8); per-team windows and per-job schedules stay behind `training_hold`.
- **API**: `GET /api/training/settings` for everyone signed in (`run_window`, `open`, `opens_at`), `PUT` for admins
  (the batch settings' permission), audited as `training.settings_changed`.
- **The round** (`training/dispatch.py` `tick`, now with an injectable `now`): the window is read once per round under
  the placement lock. While it is closed, `training/window.py` `close` stops every replica `preempt.releasable`
  returns (running preemptible jobs) with `state.stop`, as a deployment's preemption does, and gives each job a `warn`
  event whose `data.stopped_for` is `window`; a stopped workload is no longer releasable, so a job is stopped once.
  `follow` requeues it as for #579 and reads that event to say why. No job is placed; each startable job gets
  `Waiting for the training window: it opens at …` (written only when it is not already the job's newest event).
  When the window opens, the jobs are placed as usual and resume from `checkpoint_step`. A non-preemptible job is not
  releasable and runs to its end.

**Seventh part: the console (#581).** One Fine-tuning page (`web/src/pages/FineTuning.tsx`) beside Usage in the menu, for admins
and operators (`is_operator`); what each person sees is what the API answers them. Tabs Jobs and Datasets (upload
with the request body as the file, as the API takes it; a preview from `GET …/datasets/{id}/rows`, the first rows as
stored, at most 20); a new-job form that checks each field against the API's ranges before sending and puts a refusal
next to the field its `param` names; and a job's page. The page reads every event once (100 a page) and then the
newest page every 5 s while the job is not finished; the loss chart is built from the `metrics` events (a step
reported again after a resume keeps its newest values) with the usage charts' parts, its x axis running to
`total_steps`. The job answers the memory `estimate` it was placed with. "Deploy the adapter" opens the deploy form
with `?model=<base>&adapter=<adapter>` (1.7.2's flow); "Create again" fills the form from the job.

## Gateway and API keys

Every deployment answers at **`https://<server>:7860/v1`**, OpenAI-compatible, on the console's own
port: `GET /v1/models`, `POST /v1/chat/completions` and `/v1/completions` (streaming passed through),
`/v1/embeddings`, `/v1/rerank` and `/v1/score` (vLLM's shapes), `/v1/audio/transcriptions` and
`/translations` (multipart). The `model` is the deployment's served name. Any OpenAI client works:

```python
import ssl

from openai import DefaultHttpxClient, OpenAI

ca = ssl.create_default_context(cafile="forgeyard-ca.pem")   # the server's CA, from "Trust this server"
client = OpenAI(base_url="https://<server>:7860/v1", api_key="fyk_…", http_client=DefaultHttpxClient(verify=ca))
client.chat.completions.create(model="qwen3-4b", messages=[{"role": "user", "content": "Hi"}])
```

With your own publicly trusted certificate, leave out `ca` and `http_client`. `curl --cacert
forgeyard-ca.pem …` and `SSL_CERT_FILE=forgeyard-ca.pem` work as well. The examples on the API keys
page contain these lines whenever the server uses its own CA.

- **API keys** (page **API keys**): everyone creates their own; a key is `fyk_` + 43 random
  characters, **shown once** with a curl and a Python example; the server keeps its SHA-256 and a
  12-character prefix. Optional: an expiry, the models it may use (else every deployment, also later
  ones), requests and tokens per minute, its **cloud** setting and a monthly **budget** (see *Cloud
  providers and tiered routes*). Revoking, an expiry or a disabled account stop it on the next
  request. Admins see and revoke everyone's keys, change any key's limits, cloud setting and budget,
  and set the **defaults**
  (for keys without their own limit) and **caps** (the most people may give their own keys). Creating,
  changing and revoking keys are in the audit log.
- **Limits an admin sets are locked.** When an admin sets the requests or tokens per minute, the
  cloud setting or the monthly budget of someone else's key, its owner can no longer change that
  value (403 `limit_locked`); the key shows a
  lock with the admin's name. The owner can still revoke the key and set a limit no admin set. An
  admin changes a locked value at will and **unlocks** it by clearing it (back to the default, the
  owner's to set again). Locking and unlocking are in the audit log (`api_key.changed`, `locked` /
  `unlocked`). An admin's own keys are never locked.
- **Only keys on `/v1`**: the console's cookie is never read there (a web page cannot use a signed-in
  browser against it), so the console's CSRF rule does not apply; the host check (421) does. No CORS.
- **Routing:** the ready replicas of the model, fewest requests in flight first, ties in turn. If
  connecting to one fails before anything was sent back, the next is tried and the failed one goes
  last until its agent reports it ready again (at most 15 s). A client that disconnects closes the
  request upstream, so the engine stops. Timeouts: 5 s to connect, 600 s for the headers or the next
  piece of a stream (`GATEWAY_CONNECT_TIMEOUT`, `GATEWAY_READ_TIMEOUT`).
- **`/v1/models`** lists a route only when the key may see it (it has a target inside your network,
  or the key's cloud setting is `on`), the key's model list includes it, and it can serve: some tier
  has a deployment that is meant to run (starting and restarting count) or an enabled provider inside
  your network, or an enabled cloud target the key may reach: an `on` key on a route that is not local
  only, and a `fallback` key only when a local tier comes before the cloud tier (the same tiers a call
  may use). So a stopped model leaves the list; `GET /v1/models/{id}` says 404 "…is stopped", and a call
  to it anyway answers 503 `no_ready_replica` "The deployment is stopped."
- **Errors** in OpenAI's shape `{"error": {"message", "type", "param", "code"}}`, `type` following the
  status: 400 bad body or wrong endpoint for the model; 401 key missing, wrong, expired or revoked, or
  its account not active; 402 a budget (below); 404 unknown model, a model the key may not use (1.7.1: the
  same answer, so a key cannot learn which other models exist) or path; 413 body over `GATEWAY_MAX_BODY_MB`; 421
  foreign host name; 429 over a limit, with `Retry-After`; 502 replica or provider unreachable, refusing a key, redirecting or failing; 503 no
  ready replica (with each replica's state), no usable target, or this month's spend unreadable; 504
  no answer in time. Every `code` is listed in docs/guide/reference.md, and a test keeps that list
  complete. An engine's own error answers are passed on with their status and body (not its headers).
  A stream that breaks off after it started ends with an `upstream_stream_broken` error event.
- **Limits** per key, sliding windows over the last 60 s, counted in this server's memory (several
  servers sharing limits come later): requests per minute (refused requests do not count) and tokens
  per minute from the answers' `usage` (for a streamed chat the gateway asks the engine for its usage
  chunk and removes it unless the client asked for it); while a request runs, its `max_tokens` is held
  so parallel requests cannot all slip past.
- **Usage** (page **Usage**): requests, errors, limit refusals, prompt, completion, cached and
  reasoning tokens, spilled requests, latency p50/p95, per day, model, key, person, source (API key or
  playground) or local and cloud; its **Cost** tab adds the cost per day, key, person, model or
  provider (see *Cost*). Counted in memory and written every 5 s (`usage.FLUSH_SECONDS`), on shutdown
  and before a read, one row per UTC day, source, key, person, model and target. A client that went
  away (499) is not an error. Everyone sees their own; admins everyone's. A deployment's page shows
  its last 7 days.
- **Images, audio and video in chat (1.3,** forgeyard/gateway/media.py**).** vLLM 0.35 and llama-server
  (b11977, b12242) download any http(s) URL they find in a media part, with no private-address filter (vLLM
  also follows redirects), from inside your network; llama-server 1.0.0 refuses private addresses, which is
  a further layer, not the protection. So:
  - the gateway walks `messages[].content[]` and **rebuilds every media part** in one shape
    (`image_url` and `video_url` with a `data:` URI, `input_audio` with base64), keeping only the fields
    it checked; `input_image`, `input_video` and `audio_url` are accepted and converted. Text parts
    pass unchanged; other types and `*_embeds` are refused (`invalid_content_part`);
  - `http(s)` URLs are **fetched by the gateway** with the egress client (forgeyard/gateway/egress.py:
    `EGRESS_PROXY`, `EGRESS_CA_FILE`, `EGRESS_ALLOWED_HOSTS`): every address the name resolves to is
    checked, public only unless `MEDIA_ALLOW_PRIVATE_HOSTS`, link-local and metadata never; the
    connection goes to the checked address; redirects are followed by the gateway itself (at most 3),
    each checked again; `MEDIA_FETCH_MAX_MB` per item, 20 s per item; the content type must be the
    part's kind (an image answered as `application/octet-stream` is recognised by its magic number).
    The data replaces the URL. `file://` and every other scheme: `media_url_refused`;
  - the engines are hardened too: `vllm` and `vllm-pooling` run with `--allowed-media-domains
    forgeyard.invalid` (vLLM fetches every host when the list is empty; one that matches nothing
    refuses all) and `VLLM_MEDIA_URL_ALLOW_REDIRECTS=0`, and without `--allowed-local-media-path`;
    llama-server has no switch, and is reached only through the key guard, with data the gateway sent;
  - the route is narrowed (`fit_route`) to deployments that take what the request carries: the
    model's media (from its catalog entry), the recipe's `media.inputs`, the deployment's `images`
    (images and audio clips, 4) and `videos` (0: video off) counts, `files` only where a recipe says
    so (none built in: the gateway never converts a file). Otherwise `media_not_supported`,
    `too_many_media_items` or `file_input_not_supported`, before anything is fetched or sent;
  - **media never go to a provider** in 1.3 (neither cloud nor inside your network): their targets
    are left out; a route served only by providers answers `media_local_only`;
  - the spill rules count each media item as 1,600 tokens instead of its base64 size;
  - usage counts the media items (`media_items`); image tokens are in `prompt_tokens` as the engine
    reports them (vLLM with `--enable-prompt-tokens-details`).
- **Body limit per deployment (1.3).** A deployment's `max_body_mb` (64 MiB for vLLM and llama.cpp) is
  its limit; recipes without the parameter keep `GATEWAY_MAX_BODY_MB`. The gateway reads a body up to
  the largest limit of any deployment (read from the database at most every 5 s), then applies the
  route's own once it knows the model, again after media were inlined (413 `request_too_large`).
- **Usage units (1.3, migration 0012).** `usage_daily` has one column per unit of the new model
  kinds: `media_items`, `characters`, `images`, `kilopixels`, `media_ms`, `bytes_in`, `bytes_out`,
  `busy_ms`; default 0, so rows from before keep their meaning. Multimodal chat fills `media_items`;
  text to speech `characters` and `media_ms`; images `images`, `kilopixels` and `busy_ms`; videos
  `media_ms` and `busy_ms`; workloads at /x/ `bytes_in`, `bytes_out` and `busy_ms`.
- **Usage per deployment (1.7.0, migration 0030, #458).** A `usage_daily` row's slot is (day, source, key, user,
  served name, target, deployment), unique on `coalesce(deployment_id, 0)` so rows without a deployment (cloud
  targets, requests refused before one was chosen) are one slot too. Two local deployments under one served name
  (route tiers, weighted local targets) keep their own rows; readers sum rows, so one slot may have several. Rows from
  before 0030 keep the deployment of their day's last request. SQLite cannot reflect an expression index: a later
  migration must not rebuild `usage_daily` in batch mode, or the index is lost.
- **Text to speech (1.3,** forgeyard/gateway/speech.py**).** `POST /v1/audio/speech` takes OpenAI's
  request. The gateway checks it before anything is sent (an `input`, OpenAI's formats, `speed`,
  `stream_format`) and refuses **voice cloning**: any reference-recording field (`ref_audio`,
  `speaker_ref_b64`, …), a voice given as data or a link, `task_type: "Base"`, and uploading or deleting
  voices answer 400 `voice_cloning_not_supported` (vLLM-Omni's voice registry has no per-user
  ownership, and `ref_audio` URLs would make the engine fetch anything). The route is narrowed to the
  deployments that can take the request: within their *Longest input* (`max_input_chars`; 0 = a
  quarter of the context for engines that keep the text and the audio codes in one context, else
  4,096), a format and stream format their recipe lists, and no Chinese, Japanese or Korean for
  speaches (its releases delete those characters). Each deployment then gets its own body: its
  default `response_format` when none was asked (so the gateway knows what comes back), the recipe's
  default voice (or the first the engine lists; voices are asked of a replica and kept 5 minutes) in
  place of a missing one or an OpenAI name the model lacks, said in `X-Forgeyard-Voice`, and for
  llama.cpp `lang` from the text's script and `n_predict` (ten frames a character, at least 512, at
  most the context). The answer streams to the client chunk by chunk (raw audio) or event by event
  (vLLM-Omni's SSE) and is measured on the way: wav and pcm from the header or the stated rate, flac,
  mp3, aac and opus from their framing, SSE from the deltas' size. Usage counts the characters and
  the milliseconds of answered requests, and the key's tpm counts a character as a token, held
  before sending. Speech never goes to a provider (routes of `openai-speech` take no provider
  target). `GET /v1/audio/voices?model=` lists a model's voices in one shape (vLLM-Omni's uploaded
  voices left out) with what it makes.
- **Images (1.3,** forgeyard/gateway/imagegen.py**).** `POST /v1/images/generations` takes OpenAI's
  request and answers with base64 only: `response_format: url` is 400 `response_format_not_supported`
  (no images are kept, so there is no URL), and so is `stream`. Each deployment has caps with working
  defaults (*Images per request* 4, *Largest side* the model's own, *Most steps* 50, *Longest prompt*
  4,000); the route is narrowed to the deployments a request fits, else the most telling 400
  (`too_many_images`, `image_too_large`, `invalid_size` for a side that is not a multiple of 16, or 64
  for a UNet, `too_many_steps`, `prompt_too_long`). The engine gets only fields Forgeyard knows: for
  vLLM-Omni as fields with `response_format: b64_json` (its `lora` would load a path on the server);
  for sd-server inside the prompt as one `<sd_cpp_extra_args>` block the gateway builds (escaped, one
  line), which clients may not send themselves. A size left out is the deployment's default, always
  sent. **The queue:** a replica takes `concurrency` image requests (1); the rest wait in the gateway
  in order (tickets per route and tier, only the first may take a free slot), at most `queue` (8); one
  more is 429 `queue_full` with a Retry-After from a moving average of how long requests took; a
  request that waits longer than the deployment's `timeout` is 503 `queue_timeout`; one whose client
  goes away leaves the queue and never reaches the engine. The engine's answer is read whole, its
  extras dropped (sd-server's `generation_info`, vLLM-Omni's stage timings) and each image's size read
  from its header: usage counts `images`, `kilopixels` and `busy_ms` (the replica's time × the GPUs the
  deployment holds). Engine errors come back in OpenAI's shape (`engine_error`). No tokens, no cloud,
  no prompt filtering. `/variations` is 404 `endpoint_not_supported`. **Edits (1.5.5,**
  forgeyard/gateway/imageedit.py**)**: `POST /v1/images/edits` as multipart or OpenAI's JSON (`images[].image_url`,
  http(s) URLs fetched by the gateway under the media rules), each input's count, bytes, type (first bytes) and size
  (header only, never decoded) checked, routed to deployments whose model edits (catalog `meta.image.edit`, from the
  pipeline class), an explicit size always sent, the engine's request rebuilt with the checked files only (vLLM-Omni
  fetches its own `url` fields with no address filter); the same queue and usage, plus `media_items` and `bytes_in`.
- **Videos (1.3,** forgeyard/gateway/videogen.py, videojobs.py**).** `POST /v1/videos` takes OpenAI's
  Videos request (JSON, multipart as OpenAI's SDK sends it, or a URL-encoded form) and answers at once
  with a **job**: video takes minutes, and every video API (OpenAI's, Replicate's, fal's, Veo's) is
  asynchronous. Checks and caps work as for images (*Longest video* 5 s, *Largest side* the model's
  own and no more pixels a frame than the default size scaled to it, sizes a multiple of 16, or 32 for
  Wan2.2-5B, *Most steps* 50, *Longest prompt* 2,000; `video_too_long`, `video_too_large`,
  `invalid_size`, `too_many_steps`, `prompt_too_long`). vLLM-Omni's `image_reference`,
  `video_reference`, `audio_reference` and `input_references` are refused (`input_reference_not_supported`:
  the engine would fetch the URLs itself, following redirects). **A start image (1.5.5, #143)** is OpenAI's
  `input_reference`: a multipart file or JSON `{"image_url"}` (a data: URL, or an http(s) URL the gateway
  fetches under the media rules once the key may use the model), checked as an edit's input images are
  (bytes, magic bytes, the header's size against the deployment's `max_input_side`), refused by a model whose
  `image_input` is `none` and required by one whose is `required`. The engine gets multipart with only the
  prompt, its model name, the size (always), the frames (seconds × the deployment's frame rate, rounded to the
  4k + 1 Wan makes: 5 s at 16 fps is 81) and the frame rate, plus steps, guidance, seed, a negative prompt
  and the checked start image as the file `input_reference`; never a URL, `lora`, `extra_params` or frame
  interpolation paths. The start image counts `media_items` 1 and its `bytes_in` when the job is accepted.
  - **Job-to-replica affinity.** vLLM-Omni keeps a job in its memory (its `VIDEO_STORE`) and the file on
    its own disk (`VLLM_OMNI_SERVER_STORAGE__PATH`, here inside the container, so a stopped, restarted
    or moved replica takes its files with it). So a job belongs to one replica for its whole life: the
    gateway sends it to the ready replica with the fewest jobs (a replica that cannot be reached, or
    answers 429 or 503, is passed over) and asks that replica, and only that one, for its status, its
    content and its deletion. The engine makes one video at a time and queues the rest itself.
  - **The jobs table** (`video_jobs`, migration 0014, a new table) holds who asked (the key, or the
    person in the Playground), the deployment, the replica's uid and its generation and restarts then,
    the engine's job id, the status and progress, the size, seconds, frames and frame rate asked, the
    timestamps (created, started, completed, the deadline from the deployment's `timeout`, and
    `expires_at` from its `keep_minutes`), the error, and whether its file was removed and its usage
    counted. Clients see Forgeyard's own id (`video_` + 128 random bits); another key's id is 404 like
    a missing one. The prompt is not stored.
  - **The sweeper** (a task of the server, every 3 s) asks the replica of each job at work for its
    status (a client's GET of a job at work asks too, at most every 2 s): queued, in progress (when it
    starts), completed (its length, from the engine), failed (the engine's error). A replica that is
    gone (stopped, placed again: a new generation; deleted) or restarted (its restarts changed), or that
    answers 404 for the job, fails it with `replica_gone`, `replica_restarted` or `video_lost`; a
    replica that cannot be reached is asked again until the job's deadline, when the job is cancelled
    there and failed `timed_out`. Since the jobs are in the database and the replicas keep working, a
    restarted server picks them up. Results past `expires_at` are deleted on their replica and marked
    removed (content: 410); rows go a week after that. The engine's own `FILE_TTL` sweep (the deployment's
    `keep_minutes` and an hour) is the safety net behind it.
  - **Caps on jobs.** Admission is one step under a lock: a deployment's jobs waiting or being made at
    most `queue` (8), one key's (or person's) at most `jobs_per_key` (2); one more is 429 `queue_full`
    or `too_many_jobs` with a Retry-After from how long its videos took lately. The key's rpm counts
    the jobs asked for, not polls, lists or downloads.
  - **Content** is streamed from the replica as it comes (`aiter_raw`), as `video/mp4`, with `Range`
    passed on so a browser can seek; a job not made yet is 409 `video_not_ready`, a failed one 409
    `video_failed`, an expired one 410 `video_expired`, one whose replica went 410 `video_lost`.
    `variant=thumbnail`/`spritesheet` is 400 `variant_not_supported`. DELETE cancels or deletes on the
    replica (best effort: a replica that is gone took it already) and removes the row.
  - **Usage**: one request per job, recorded when it ends (whoever sees the end first records it, once):
    a made video counts `media_ms` (its length) and `busy_ms` (from when it was seen in progress to the
    end, × the GPUs the deployment holds); a failed one is an error and nothing else; one deleted while
    at work is 499. A refused request is counted when refused. No tokens, no cloud.
  - **Not `/v1/videos/sync`.** vLLM-Omni's synchronous route holds a connection for minutes, and any
    proxy or client timeout on the way breaks it; it answers 404 `endpoint_not_supported`, as does
    OpenAI's remix.
  - **Not stable-diffusion.cpp video.** Its native `/sdcpp/v1/vid_gen` is also asynchronous, but it makes
    WebM, animated WebP or MJPG AVI (no MP4) and returns the whole video as base64 inside the job's JSON,
    held in the engine's memory: it does not fit the same job model (one MP4 file per job, fetched and
    streamed with Range). Video on AMD and the CPU comes later.
- **Playground**: chat with streaming (and images attached, sent as `data:` URIs), embeddings, rerank, speech to text, text to speech (**Speak**: the model's voices and formats, a player) and images (**Image**: a prompt, the sizes the deployment takes, how many, the images with a download link each), videos (**Video**: a prompt, the sizes and lengths the deployment takes, the job followed until it is made, then played in the page with a download link, and the person's earlier videos) in the console, and vision models (boxes, a mask from a click or a box, a depth map; 1.3 had a **Vision** tab for exposed vision workloads instead). Since 1.4 (#100) there are no tabs: one model picker lists the ready models grouped by kind with Serving's labels and icons, and the model chosen opens its kind's panel; through
  the same routing, as the signed-in user (cookie and CSRF like the rest of the console). It creates
  no API key and counts as "console" in usage. Its cloud setting is `on` for admins and the server's
  most-allowed for everyone else; the person's budget applies, there is no key budget.
- **Replicas cannot be used around the gateway.** Every model replica gets an **internal key**, new
  with every placement. Only the gateway and *Try it* send it; it is never shown in the UI, the API,
  a spec or a log. The agent keeps it in memory only and enforces it with its **key guard**:
  - The **engine listens on loopback only**, on a port only the agent knows: a process binds
    `127.0.0.1` (the recipe's `{host}`), a container is published on `127.0.0.1:<internal port>`.
  - The agent itself listens on the replica's **published** address and port (the one the server and
    the gateway know) and passes a request on only with `Authorization: Bearer <internal key>`, on
    **every path and method** (key compared in constant time); everything else gets 401
    `replica_key_required` and never reaches the engine. This closes what the engines leave open:
    vLLM 0.35 checks its own key only on `/v1`, `/v2`, `/inference` and `/cohere`, so its
    `/invocations`, `/rerank`, `/score`, `/pooling`, `/classify` and `/tokenize` would answer anyone.
  - Bodies stream both ways as they come (SSE, chunked and multipart uploads, large answers); a client
    that disconnects closes the engine's connection; hop-by-hop headers are dropped. If the engine is
    down the guard closes the connection unanswered, so the gateway tries the next replica.
  - The guard has nothing open, not even `/health`: the agent checks health on the engine's loopback
    port. A process engine found listening beyond loopback (a recipe that ignores `{host}`) is
    stopped and failed.
  - The engines still get the key in their **environment** too (vLLM `VLLM_API_KEY`, llama.cpp
    `LLAMA_API_KEY`, speaches `API_KEY`; a recipe names its variable with `api_key_env`), never on the
    command line: defence in depth. A recipe without `api_key_env` is guarded the same way.
  - The guard lives in the agent. **While the agent is down, its replicas are unreachable from
    outside** (the engines keep running); a restarted agent adopts them and opens their guards again
    as soon as the server has sent their keys. Anyone who can run code on the machine itself (Forgeyard
    workloads there included) can reach the loopback port; there the engine's own key still guards
    its `/v1` routes.
  - Replicas started by an older agent are restarted behind a guard once the new agent has their key
    (same published port); those from before M4 have no key until they are placed again (stop and
    start the deployment). Plain workloads (not models) were guarded only when they were exposed at
    `/x/` (below; removed in 1.5.3).

Real-hardware check: `scripts/accept_m4.py`.

### Vision models (1.4, #86)

Object detection, segmentation and depth were 1.3 workload templates at `/x/` (an app with the model in
its image). In 1.4 they are model kinds (`detect`, `segment`, `depth`): the catalog reads the task from
`config.json` (`forgeyard/models/vision.py`, the same rule as the server's `task_of`), refuses licences
that are not permissive, and the built-in `vision` recipe runs the same vision server with `--model` on
the model-cache mount, so caching, offline machines and placement are those of every model. The gateway
gives them their own endpoints (`/v1/vision/<task>`, routes of api `vision-<task>`) instead of `/x/`:
multipart or JSON in, the server's JSON passed back, counted with the image units of 1.3 (`images`,
`kilopixels`, `busy_ms`), so there is no migration. The recipe's image is Forgeyard's own. In 1.4.0 it
was named by the server's version (`forgeyard_image`) rather than pinned by digest, since it is built by
the same release and its digest is not known before; that left it unchecked when loaded and unable to come
through the server. Since 1.4.1 (#113) the recipe pins it like every engine (`images.lock.json`), and a
PR after a release that changed `images/vision` moves the pin: a server upgrade alone does not change
it. `forgeyard_image` stays for custom recipes copied from 1.4.0. The server asks for `VISION_API_KEY` on every path but `/health`;
the baked-in models served the apps made from templates, removed in 1.5.3 (#89); the image still carries
them (dropping them changes the image, so it is left to a release that moves the vision pin anyway).

### Workloads at /x/ (1.3, generic passthrough; deprecated in 1.4, removed in 1.5.3)

**Removed in 1.5.3** (#89, see *Apps leave Forgeyard* above): `/x/` answers 410 and the templates are gone. What
follows is the record of what it was.

Anything that is not a chat, embedding, speech or image model (detection, segmentation, depth, a
Triton or KServe model, a FastAPI or BentoML service) runs as a service workload and is **exposed**
behind the gateway at **`https://<server>:7860/x/<name>/…`**, with the same API keys, limits and usage
as `/v1`. The research and the choices are in issue #23; the code is `forgeyard/gateway/passthrough.py`
and `forgeyard/workloads/expose.py`.

- **Setting:** a workload's `gateway` (`expose`, `port`, `read_timeout` 600 s, `max_body_mb` 32,
  `concurrency` per replica, `key_concurrency` per key), kept beside the spec, never in it (agents
  validate the spec with `extra="forbid"`), and changeable while it runs. Admins and operators set it;
  it is audited (`workload.gateway_changed`).
- **Behind the key guard:** an exposed replica gets an internal key at placement, sent as
  `replica_key {env: null, strip: true}` only to agents listing `workload_guard`; elsewhere it is not
  placed (reason given). The program listens on loopback (`${BIND_ADDRESS}` in a process's arguments;
  a container is published on loopback), the guard holds the published port and **removes the key**
  after checking it, and the agent's health checks never carry it. Exposing a running workload gives
  its placed replicas a key, and their agents restart them behind the guard. Turning exposure off
  closes `/x/` at once; the guard stays until the workload restarts (the safe direction).
- **Keys:** `api_keys.workloads` = `none` (default; every key from before 1.3, migration
  `0013_passthrough`) | `listed` (`workload_list`) | `all`, locked for the owner when an admin sets it
  on someone else's key, like the cloud setting. A key with `none` gets 403 `workloads_not_allowed`; a
  workload it may not call is 404 `workload_not_found`, the same as one that does not exist.
- **Requests:** `Authorization: Bearer fyk_…` only. The path is read from the raw request path; dot
  segments, encoded `.`, `/` or `\`, backslashes, control characters and non-ASCII bytes are refused
  (400 `invalid_path`), never normalised (httpx folds `..` while the program would decode `%2e%2e`).
  The prefix is stripped and the query kept. Hop-by-hop, `Authorization`, `Cookie`, `Forwarded`,
  `X-Forwarded-*`, `X-Real-IP` and `X-Forgeyard-*` are dropped; fresh `X-Forwarded-For/-Proto/-Host`,
  `X-Forwarded-Prefix` and `X-Request-Id` are set. The body is read up to `max_body_mb` (413), so a
  replica that cannot be connected to is skipped for the next.
- **Answers:** raw bytes (`aiter_raw`, so compressed bodies keep their `Content-Encoding` and
  `Content-Length`), streamed as they come. `Set-Cookie`, `Access-Control-*`, HSTS, `Clear-Site-Data`,
  `Alt-Svc`, `Service-Worker-Allowed`, reporting headers and `X-Forgeyard-*` are dropped, and
  `Content-Security-Policy: sandbox; default-src 'none'; frame-ancestors 'none'`, `nosniff`, `DENY`,
  `no-store`, `Cross-Origin-Resource-Policy: same-origin` and `Referrer-Policy: no-referrer` are
  **forced**: HTML or script served from `/x/` runs in an opaque origin, never as the console's (the
  console's CSRF check is a custom header plus same-origin, which same-origin script would pass).
  Redirects are not followed; `Location` / `Content-Location` on the workload are rewritten under
  `/x/<name>`. The guard's own refusal (its realm) becomes 502 `replica_refused_key`; the program's own
  401 passes. A stream that breaks off ends the connection unfinished.
- **Limits:** the key's rpm (no tpm), per-replica concurrency (429 `workload_busy`) and per-key
  concurrency (429 `key_busy`), `Retry-After: 1`; connect timeout `GATEWAY_CONNECT_TIMEOUT`, then
  `read_timeout` per read (504). A client that goes away closes the upstream request.
- **Usage:** model `x:<name>` in `usage_daily`, with `bytes_in`, `bytes_out` and `busy_ms` (columns
  from migration 0012), requests, errors and latency.
- **Not in 1.3:** WebSockets and gRPC (HTTP/2 trailers end to end), browser UIs (they need their own
  host names, a wildcard `*.x.<server>` certificate), bodies above the limit streamed through,
  units reported by the upstream, async job APIs, cloud spill.

**Ready-made templates** (`forgeyard/workloads/templates.py`, `GET /api/workloads/templates`): object
detection (RT-DETRv2 R18), segmentation (SAM 2.1 Hiera tiny) and depth (Depth Anything V2 Small), all
Apache-2.0 (no Ultralytics YOLO, AGPL-3.0; no Depth Anything Base or Large, CC-BY-NC). No official image
serves these with an HTTP API in a pinned, offline-capable way (Triton needs a model repository and
its images carry NVIDIA's container licence; TorchServe is archived; Hugging Face's inference toolkit
downloads the model at start), so Forgeyard ships its own small server: `images/vision` (FastAPI on
transformers), one image for the three tasks (`--task`), the models baked in at pinned revisions, the
dependencies pinned with hashes, the base by digest, an unprivileged user. Published with each release
as `forgeyard-vision:X.Y.Z` (CPU, amd64 and arm64) and `X.Y.Z-cuda` (torch cu130, amd64); CI builds the
CPU one and smoke-tests every task without the network. A template is a normal workload spec (the
CUDA build on one NVIDIA card shared by memory, or the CPU build) with `gateway.expose` on; the
console fills the new-workload form with it. Offline: `docker save` / `docker load` of the tag.

Real-hardware check: `scripts/accept_x.py` (`--templates`).

## Cloud providers and tiered routes (1.2)

The gateway can also send requests to model APIs outside Forgeyard, local first. Decided on
2026-11-11 after a study of LiteLLM, OpenRouter, Portkey, Envoy's AI gateway, Kong and GPUStack.

- **OpenAI-compatible upstreams only.** Forgeyard speaks the OpenAI shape to each provider's own
  compatibility endpoint (OpenAI, Anthropic `…/v1/`, Gemini `…/v1beta/openai/`, Azure OpenAI's v1 API,
  OpenRouter, any OpenAI-compatible server) and passes answers back unchanged. A small **quirks
  table** per kind (`forgeyard/gateway/quirks.py`) covers what differs: how the key is sent (Bearer,
  Azure's `api-key`, Anthropic's `x-api-key` and version), engine-only parameters dropped
  (`chat_template_kwargs`, `top_k`, `guided_*`, llama.cpp samplers…), `max_tokens` renamed for OpenAI
  and Azure, Gemini's `models/` prefix, and how `usage` is read back (cached and reasoning tokens;
  Anthropic's are always empty). No native translators: what each endpoint loses is documented
  (docs/guide/cloud-providers.md) instead of hidden. **No LiteLLM**, as a library or a sidecar: it
  was compromised on PyPI twice in 2026 (1.82.7/1.82.8 in March through a compromised CI tool; 1.107.0
  and its Docker images in October, which read a proxy's credential tables), and its key and budget
  system would duplicate Forgeyard's.
- **Providers** (`providers`, `provider_models`; page **Cloud → Providers**, admins only). A provider is a
  kind, a base URL, an encrypted key, up to 16 extra headers (not secret; the names that carry keys,
  `Host` and `Cookie` are refused), an optional answer timeout (1–3600 s), whether it is **outside
  your network** (the kind's default: every kind but *OpenAI-compatible server*) and, only then not,
  whether plain http is allowed. Its models each serve `openai-chat` or `openai-embeddings`, may drop
  more parameters (`drop_params`), and carry prices. **Test connection** asks `GET {base}/models` with
  the key; **Import from /models** lists what to add. A provider whose models are in a route cannot
  be deleted (409). **Clone** copies it with its models, prices and budget, without its key and disabled.

  | Kind | Key sent as | Differences |
  |---|---|---|
  | OpenAI | `Authorization: Bearer` | `max_tokens` sent as `max_completion_tokens` |
  | Anthropic | Bearer, `x-api-key`, `anthropic-version: 2023-06-01` | no embeddings; usage has no cached tokens (`reports_cached` false); `response_format: {"type": "text"}` dropped |
  | Google Gemini | Bearer | `models/` removed from listed ids |
  | Azure OpenAI | `api-key` | your own base URL (the v1 API); `max_tokens` renamed |
  | OpenRouter | Bearer | keeps `top_k`, `min_p`, `repetition_penalty`; reports each request's cost |
  | OpenAI-compatible server | Bearer, key optional | inside your network by default; drops nothing |

  Every kind but the last drops engine-only parameters (`chat_template_kwargs`, `guided_*`,
  llama.cpp's samplers, `top_k`…) on the way out.
- **Usage read back** (`quirks.read_usage`): `prompt_tokens`, `completion_tokens`, cached
  (`prompt_tokens_details.cached_tokens`), cache writes (OpenRouter's `cache_write_tokens`), reasoning
  (`completion_tokens_details.reasoning_tokens`), a reported `usage.cost`, and Anthropic's native names
  (`input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, the prompt
  then being all three inputs). **Gemini's** compatibility endpoint leaves thinking tokens out of
  `completion_tokens` and counts them only in `total_tokens`: when `total_tokens` is more than prompt
  plus completion, the difference is added to the completion and to the reasoning tokens, so it is
  priced as output, as Google bills it. Cached tokens are capped at the prompt, reasoning at the
  completion. Rate limits count prompt plus completion from the same reading.
- **Routes and targets.** A route is a served name with targets in tiers (`route_targets`): local
  deployments and provider models, each with an on/off switch; provider targets also have a weight
  (1–100). A deployment creates its own route (tier 0: itself), cannot lose that target, and deletes
  the route with itself; admins add tiers or create routes of their own (cloud only, or several
  deployments behind one name). At most 8 tiers and 32 targets; a served name is unique across
  routes; provider targets only on chat or embedding routes, with a matching model. Everyone signed in
  reads routes (with whether each is usable, and its kind: local, mixed or cloud); admins change them
  (`route.created`, `route.changed`, `route.deleted` in the audit log). Migration 0009 turned every
  existing route into one tier-0 target with the same upstream model name, so they behave exactly as
  before.
- **Where the console shows them** (1.4, #81). A deployment's own route is its **routing and fallback**
  ("cloud fallback" until 1.5.4: a later tier may hold another local deployment too), edited on the
  deployment's page, and the Serving list marks one with a cloud tier (*→ Gemini*). A route an
  admin made is on **Cloud → Cloud models**: a *cloud model* when a provider's model is in it, else
  under *Other names for deployments*; each deployment's page links the names it also answers as. The
  console says "routing and fallback" and "cloud model"; "route" stays the API's word (`/api/routes`). The
  old addresses (`?tab=routes`, `/models/routes/<id>`, `/providers…`) redirect.
- **Spill rules, only before the first byte.** The next tier is used when this one is *unavailable*
  (no ready replica, every connection failed), *busy* (every ready replica has as many requests in
  flight through this server as its deployment's `concurrency`; the slot is taken atomically, so two
  requests cannot both get the last one; `wait_ms` waits for one first) or *refusing* (429 or 503).
  *Too long* (estimated prompt plus `max_tokens` over the deployment's `context`) only when the route
  opts in. Never on another 4xx, a timeout once the request was sent, a replica refusing the internal
  key, a client that went away, or mid-stream. The concurrency cap, `wait_ms` (0–10,000 ms, polled
  every 25 ms) and the too-long check apply only when something can follow, in this tier or a later
  one; a deployment without `concurrency` is never busy, one without `context` always fits. The prompt
  is estimated as its UTF-8 size (messages, prompt or input) ÷ 3, plus `max_completion_tokens` or
  `max_tokens`. If local was busy and every later tier failed, the request goes to the least-loaded
  local replica after all, past its `concurrency` (the engine queues it), and `X-Forgeyard-Spilled` is
  dropped. A local 429 or 503 that nothing else could replace is passed on.
- **The cloud tier** tries its targets by weight (a weighted shuffle); one that answers 429 or 5xx,
  cannot be reached, redirects or is refused by the egress rules cools down for
  30 s (`balancer.PROVIDER_COOLDOWN`, or its `Retry-After` / `retry-after-ms`, up to 5 min) and is
  tried last, not skipped. When nothing else is left (the last tier), a `Retry-After` up to
  2 s (`proxy.RETRY_AFTER_CAP`) is waited for once. Provider answers become: 429 → 429
  `provider_rate_limited` (with its `Retry-After`); 5xx → 502 `provider_error`; 401, 403 or 407 → 502
  `provider_auth_failed` at once, without trying another target (never a 401 the client would blame
  on its own key); a redirect → 502 `provider_redirect`, never followed; any other 4xx keeps its status
  and the provider's `code`, with the provider's name before its message and anything that looks like
  a key removed. A timeout after sending is 504 `provider_timeout`, with no fallback.
- **Who may send data out.** Each API key has `cloud` = `off` (every key from before 1.2, and the
  default) / `fallback` (only as a spill target: a cloud target is used only in a tier after one that
  has a deployment or a provider inside your network, so not in the same tier as the local one) /
  `on` (cloud-only models too). A cloud-only model is 404 and unlisted for `off` and `fallback` keys.
  Admins set the default and the most a user may give their own key (`GATEWAY_CLOUD_DEFAULT` and
  `GATEWAY_CLOUD_MAX` at first, then stored; the default may not be above the most; audit
  `api_key_cloud.changed`). Changing them rewrites no key, but the most is applied on every request: a
  person's own key set above it works at the most (`effective_cloud` in the key list) until it is
  raised again; an admin's locked value and an admin's own key are not capped. An admin's value on someone else's key is
  locked, like limits; a user who clears their key's value gets the default. A provider marked as
  inside your network (a vLLM on your VPN) is not cloud. A route marked `local_only` and a request with
  `X-Forgeyard-Local-Only: 1` (or `true`, `yes`, `on`) never use cloud targets. Only chat,
  completions and embeddings go to providers. Answers carry `X-Forgeyard-Target`, after a spill
  `X-Forgeyard-Spilled` (`unavailable`, `busy`, `refused`, `too_long` or `budget`), and
  `X-Forgeyard-Budget-Exhausted` when a budget kept the request from a provider.
- **Egress.** A separate HTTP client for providers: TLS verified (plus `EGRESS_CA_FILE`), redirects
  never followed, never a proxy from the environment (`EGRESS_PROXY` instead), `EGRESS_ALLOWED_HOSTS`.
  https only; cloud providers must resolve to public addresses; private addresses for providers inside
  your network, plain http only when an admin allows it for one (and never to a public address);
  link-local, metadata (169.254.169.254, fd00:ec2::254, 100.100.100.200), multicast, reserved and
  unspecified addresses always refused; CGNAT (100.64.0.0/10) counts as private. A base URL with
  credentials, a query or a fragment is refused. The name is resolved (cached 30 s) and checked before
  every request, and the connection goes to the checked address (TLS still verifies the name). With
  `EGRESS_PROXY`, the proxy resolves names, so only IP addresses are checked and
  `EGRESS_ALLOWED_HOSTS` is what limits names. Timeouts: `PROVIDER_CONNECT_TIMEOUT` (10 s),
  `PROVIDER_READ_TIMEOUT` (300 s, or the provider's own).
- **Provider keys** are `EncryptedText("providers.api_key")`: write-only (the API shows the last four
  characters), never logged, audited or returned, never copied by **Clone** (the copy starts without a
  key, disabled), and dropped by `secrets reset`.
- **Usage** rows carry the target (`local` or `pm:<provider model id>`), cached and reasoning tokens,
  how many requests spilled, and the cost, so cost can be shown per provider and model.
- **Cost** (`forgeyard/gateway/pricing.py`), in US dollars only. A request is priced once, when it
  finishes; changing a price later never rewrites what was counted.
  - Local replicas and providers inside your network cost 0.
  - A cost the upstream reports (`usage.cost`, OpenRouter) is used as it is.
  - Otherwise: (prompt − cached − cache writes) × input + cached × cached input + cache writes × cache
    write + completion × output, with prices in micro-USD per million tokens. Reasoning tokens are
    inside the completion, billed once at the output price.
  - No input or output price for the tokens used: the cost is unknown (NULL, counted as *unpriced*),
    not 0. No cached or cache-write price: the input price, and the cost is marked *estimated*; so is
    every request with a prompt to a kind that does not report cached tokens (Anthropic).
  - No tokens at all: 0 when the upstream refused or failed (providers do not bill those); unpriced
    when it answered (a stream closed before the usage arrived).
  - Costs are summed in pico-USD and written as whole micro-USD per usage row, the rounding remainder
    carried, so many tiny requests add up exactly.
- **Prices** live on provider models: input, output, cached input and cache write, each optional,
  with where they came from (`manual` or `openrouter`), when, and the OpenRouter id they match. Only
  models of providers outside your network are priced. **Refresh prices from OpenRouter** (admins,
  `forgeyard/api/prices.py`) reads OpenRouter's public model list (`https://openrouter.ai/api/v1/models`, no key,
  through the egress rules) and returns a preview: each model, its match and old and new prices. The
  match is `confirmed` (the stored id), `exact` (an OpenRouter provider's own id), `suggested` (the
  kind's OpenRouter vendor plus the name as is, without a date suffix, or with version dashes as dots;
  or the name itself when it has a `/`), `not_listed` or `none`; an admin may type an id to compare.
  **Apply** reads the list again and writes only the ticked rows whose prices are still those shown
  (else skipped as `changed`), overwrites a manual price only when asked, and records
  `provider.prices_refreshed`. OpenRouter's per-token strings are converted exactly; negative
  ("variable") or unreadable prices are unknown. No background sync and no bundled price list.
- **Budgets** (`forgeyard/gateway/budgets.py`, `forgeyard/api/budgets.py`): what cloud requests may
  cost per UTC calendar month, in micro-USD (up to 10^15), on an **API key** (its owner, or an admin,
  which locks it), a **person** (admins, `user.budget_changed`) or a **provider** (admins,
  `provider.changed`); null removes one. They apply only to providers outside your network.
  - **Ledger.** One in-memory ledger in the server process, under a lock: this month's spent and
    reserved amounts per key, person and provider, in pico-USD. It is seeded once a month, lazily,
    from `usage_daily.cost_micros` (after writing what the usage recorder still holds; a provider's
    spend through its provider models), and read off the event loop before routing when any budget
    applies. If it cannot be read, no cloud request is sent under a budget (503
    `budget_unavailable`).
  - **Reserve.** Before a request is sent to a provider outside your network, its largest cost is
    estimated: the prompt as ceil(UTF-8 size of messages, prompt, input, tools and functions ÷ 3),
    plus (`max_completion_tokens` or `max_tokens`, else `BUDGET_DEFAULT_MAX_TOKENS` = 4096) × `n` (2–128)
    completion tokens (none for embeddings), at the model's prices. It is reserved against every budget
    that applies at once; if spent + reserved + this request is more than one of them, or the model has
    no price (also for OpenRouter, which reports cost only afterwards), that target is skipped, and the
    next target, tier or a busy local replica may still serve it.
  - **Settle and release.** When the request finishes, its reservation is replaced by its real cost,
    added to the key, the person and the provider (under the same lock as counting its usage, so the
    seeding sees it exactly once). A failed or refused request releases its reservation. An answered
    request whose cost is unknown counts at its reservation, in memory only, until the server restarts.
  - **402.** When nothing else can serve: `402` (type `insufficient_quota`), code `budget_exhausted` or
    `budget_unpriced`, with an extra `budget` object (scope, name, budget, spent, reserved and request
    in micro-USD, month and `resets_at`) and `X-Forgeyard-Budget-Exhausted` (`key`, `person`,
    `provider:<name>`); that header also comes on a successful answer from another target. 402 because
    OpenAI's SDKs retry 429 but not 402, and retrying cannot help before the month ends.
  - **Alerts.** At 80% and 100% of a budget, once per scope, month and threshold: the `budget_alerts`
    table (unique, so also once across restarts) and an audit event `budget.warning` or
    `budget.exhausted` (actor `forgeyard`). Checked when a request is reserved and settled, so a budget
    lowered below the month's spend alerts on its next request; a refusal while spend and reservations
    are past 80% counts as 100%. Written with the usage, every 5 s, and on shutdown.
  - `GET /api/budgets` (admins: `?everyone=true`) gives the month, `resets_at` and, per key, person
    and provider, the budget, spent, reserved, the share used and a level (`ok`, `warning` from 80%,
    `exhausted` from 100%; a budget of 0 is exhausted). The API keys page, **Usage → Cost** (*Budgets
    this month*) and a provider's page show them.
- **Not in 1.2:** native Anthropic or Gemini translators and a `/v1/messages` passthrough; the
  Responses API, batch, files, images (and in 1.3 requests with media stay local); cloud rerank, score or audio; fallback mid-stream; cost-,
  latency- or semantic routing between clouds; sticky routing; Entra ID, Vertex or Bedrock auth.

## Accounts and sign-in

- **Roles:** `admin` manages users, machines and their GPU allowlists, the model catalog, recipes
  and sources, cloud providers, routes and prices, the cloud setting for keys, and people's and
  providers' budgets, and sees the audit log; `operator` runs workloads and deploys models (1.7.1, #465: a team role, member < operator < manager; install-wide
  roles are `admin` and `user`, and `users.pool_operator` makes someone an operator of the shared pool, the machines
  in no team; machines belong to teams through `node_teams` and are seen only by admins, their teams' operators and,
  in no team, every operator; forgeyard/machines/sight.py); `user` can
  look, use deployed models through the playground and their own API keys, and see their own usage. The **owner** (the first account) is always an
  admin and cannot be demoted, disabled or deleted, and only the owner can get a set-password link for the owner or
  change the owner's two-factor sign-in (1.6.5), so nobody can lock administration out. On the server host,
  `forgeyard users password-link` and `users reset-mfa` are the owner's way back in.
- **Passwords:** argon2id; at least 12 characters; common passwords (also with digits or
  symbols tacked on) and passwords containing the username are refused.
- **New users** are created by an admin, who gets a **one-time link** (72 h) to send them; the
  person sets their own password there. Admins can issue a reset link (24 h) the same way. The
  token sits in the URL fragment, so it never reaches server logs or a `Referer`.
- **Self-registration** is off. `REGISTRATION=approval` lets people request an account; it waits
  as *pending* until an admin approves it.
- **Sessions are server-side.** The cookie (`HttpOnly`, `SameSite=Strict`, `Secure` over HTTPS)
  holds a random token; the database keeps only its SHA-256. Signing out, changing a password,
  disabling an account or an admin's *Sign out* end the session on the very next request — a
  copied cookie stops working. Sessions end after 2 h idle and 7 days at most, checked on the
  server. *My account* lists your sessions and signs any of them out.
- **Rate limits:** after 5 failed sign-ins on an account each further try waits (2 s, doubling,
  at most 5 min); an IP with 30 failures in 15 min waits too. Nothing is ever locked for good, and
  a limit never signs anyone out. `X-Forwarded-For` counts only from `TRUSTED_PROXIES`.
- **Request guards:** a request for a host name that is not ours gets **421** (DNS rebinding);
  writes to `/api` need the `X-Forgeyard: 1` header and, when the browser sends one, a
  same-origin `Origin` / `Referer`.
- **Audit log:** sign-ins, failed sign-ins, every account change, and changes to machines, models,
  recipes, deployments, workloads, keys, providers, routes and prices, plus budget alerts, with who,
  what and from where.
- **Secrets at rest:** Hugging Face tokens, replicas' internal keys, workload environment values and
  cloud providers' API keys are stored encrypted (AES-256-GCM) with a server key that is not in the database
  (`data/secret.key`, mode 0600, or `FORGEYARD_SECRET_KEY_FILE` / `FORGEYARD_SECRET_KEY`). The server refuses
  to start with a missing or wrong key, instead of making a new one over the old secrets. If the
  key is lost, `python -m forgeyard secrets reset --yes` starts over: the tokens and provider keys are
  entered again, and the replicas restart with new keys. Passwords, sessions, API keys and join tokens are
  hashed, not encrypted.
- The UI goes to the sign-in page only on **401**, never on 403, 429 or a server error, and comes
  back to the page you were on afterwards.

## Container images

Two images, both built from this repository and published on Docker Hub by
`.github/workflows/publish-images.yml` when a release tag `vX.Y.Z` is pushed:
`docker.io/tonyhuang1101/forgeyard` (the server, `Dockerfile.server`) and
`docker.io/tonyhuang1101/forgeyard-agent` (`Dockerfile.agent`).

- **One place for the names.** `forgeyard/install/images.py` holds the Docker Hub namespace
  (`DOCKERHUB_NAMESPACE`) and the repository names. The publish workflow reads them from there
  (`scripts/publish_plan.py`), and so does the server when it writes the agent's `docker run` on
  **Add a machine**. An empty namespace means nothing is published: the page then names a local
  build, `forgeyard-agent:<version>`, and shows its `docker build`.
- **The agent's tag is the server's version**, so a machine always runs the agent of its server.
  `AGENT_IMAGE` overrides the repository (a mirror, a private registry), the tag or adds a digest;
  it is checked against Docker's reference grammar at start, since it goes into a pasted command.
- **Platforms:** linux/amd64 and linux/arm64, built with buildx (arm64 under QEMU on the runner).
  The server's web UI is built once, on the build platform, in a node stage: its output is the same
  for every platform. The agent's ROCm helpers (libdrm) are amd64 only, like ROCm; NVML comes from a
  pure-Python package on both.
- **The server image** installs exactly `uv.lock` (no dev group, with PostgreSQL), runs as uid
  10001, keeps `DATA_DIR=/data` in a volume and listens on `0.0.0.0:7860`. Its `HEALTHCHECK`
  (`forgeyard/install/healthcheck.py`) asks `/api/health` over the container's loopback without
  verifying the certificate: nothing leaves the container and no credential is sent, while
  verifying would fail for reasons unrelated to health (a certificate of your own names the public
  host).
- **Tags:** `X.Y.Z`, `X.Y` and `latest`; a pre-release only `X.Y.Z`. A tag that does not match
  `forgeyard/__init__.py` stops the workflow. Every image has OCI labels, provenance (`mode=max`)
  and an SBOM, and from 1.7.1 a cosign keyless signature (the job gets `id-token: write`; cosign is installed before
  the Docker Hub login and only `cosign sign` runs between the last push and the logout; each signature is then
  verified with the command in SECURITY.md). After the push the amd64 images are pulled back by digest and run through the same
  smoke tests as CI (`scripts/agent_image_smoke.sh`, `scripts/server_image_smoke.sh`); the digests
  go to the run's summary.
- **Without the Docker Hub secrets** (`DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN`) or the namespace, or
  when run by hand on a branch, the workflow builds both images for both platforms, smoke-tests the
  amd64 ones and ends green with a notice saying why nothing was pushed.

## Settings and the setup advisor (1.3)

- **Validation at start.** A value the server cannot use stops it with the setting's name and the
  values it takes (`TLS`, `REGISTRATION`, `COOKIE_SECURE`, the cloud levels, numbers, and only one
  of `TLS_CERT_FILE` / `TLS_KEY_FILE`). Everything else that is surprising is a warning, never a
  refusal: `forgeyard/settings_check.py` finds names in `.env` or the environment that are not
  settings (with "did you mean", like the agent), settings another one makes useless (`TLS_*` with
  `TLS=off`, `TLS_CA_FILE` without an own certificate, both secret-key settings), risky values (an
  offline time under 2.5 heartbeats, the private-address switches, `COOKIE_SECURE=false` over
  HTTPS), setup values left after setup, and env seeds the database overrides. The server logs
  each one at start (`Settings: …`).
- **The advisor** (`forgeyard/advisor.py`, `GET /api/advisor`, admins only) runs a list of small
  checks over the settings, the database and the agents' last reports when the page asks; it stores
  nothing of its own. A finding is `{id, severity, title, detail, fix_url, fix_label, scope, pages}`:
  `scope` names the object (`machine:3`, `key:12`, `route:4`), `pages` where the UI shows it as a
  banner. *error* is broken or unsafe now, *warning* likely to cost money, leak or break, *info*
  useless or surprising. A check that raises is logged and skipped, so one bug never hides the
  rest. The list of checks is in the guide's reference (*Setup health checks*); a test keeps it
  complete.
- **Where it shows** (decision D8): **Get started → Setup health** lists everything, the top bar
  shows the number of errors and warnings, and each page (Machines, Serving, API keys, Cloud, a
  cloud model, a deployment, Users) shows its own as a banner. Plain users and operators see none of it.
- **Snoozing** is per admin and per finding (`id@scope`), for 30 days, in the user's `preferences`
  JSON (`advisor_snoozed`), so no migration. Errors cannot be snoozed. A snoozed finding that still
  applies comes back after 30 days.
- **Secret-key backup** (decision D5): a warning until an admin ticks *I have a backup of key id X*.
  The tick is one `server_settings` row (`secret_key_backup`: the key id, who and when), compared
  with the current key id, so a new key brings the reminder back. A stale id is refused (409). Since
  1.4.2 (#127) the key also leaves the server one way: an admin, after typing their password again
  (sign-in back-off, audited), downloads it with the CA's key and certificate sealed under a
  passphrase they choose (Argon2id + AES-256-GCM, versioned authenticated header); the download
  writes the same row (`how: download`) and is audited. `secrets restore` puts it back.
- **Rules for new settings** are in `CONTRIBUTING.md`: a default that works, documented (a test
  compares `Settings` with `.env.example` and the reference), advanced unless essential, and an
  advisor check when getting it wrong is risky.

## Backups, restore and upgrade checks (1.7.0, #195)

- **One archive, made online.** `forgeyard/backup/make.py` copies SQLite with `VACUUM INTO` (one consistent snapshot
  while the server writes; `PRAGMA quick_check` on the copy) and puts it in a tar with `secret.key`, the CA and the
  batch files the copy names, then `manifest.json` last (each member's SHA-256). PostgreSQL is the operator's
  `pg_dump` (`--pg-dump-file`); the server does not run it in the community edition.
- **Sealed in chunks.** A random data key per archive; the gzip stream is cut into 1 MiB chunks, each AES-256-GCM
  with a counter nonce and a last-chunk flag, the header's hash as associated data. A changed header, reordered chunks
  or a cut-off file is refused before anything is written. Recipients wrap the data key: the passphrase recipient
  with an Argon2id key (the `.fykey` parameters); extensions add theirs (`backup_recipients`, `backup_unwrap`).
- **The server keeps the derived key, not the passphrase**, sealed with `secret.key` (`server_settings`
  `backup_key`), so the schedule needs nobody. The emergency kit is that key as a text file. Setting it asks for the
  admin's password (or the MFA code without one), like the key backup download.
- **Schedule.** One loop wakes every minute; a backup is due when the hour has come today and the last run
  (`backup_runs`) started before it. Daily at 03:00, keep 7, off until a passphrase is set. Retention deletes only
  files named like archives; an extension can choose instead (`backup_retention`).
- **Restore refuses, never guesses.** A newer server version, a database revision this install does not know, a
  member whose hash differs from the manifest, a non-empty data folder: refused with nothing written. An older
  archive is fine: the next start migrates it. The restore writes `data/restored.json`; the first start reads it,
  ends every session, audits `server.restored`, writes the `restored` setting (shown on Backups and in Setup health
  until an admin marks it reviewed) and removes the marker. `--copy` also holds every outbound message
  (`notify.sending()` and extension exporters check `backup.state.outbound_held()`) until an admin clears it.
- **Split state is refused at start.** The database records its CA's fingerprint (`ca_fingerprint`); a missing or
  different `tls/` stops the server (exit 2), and `tls.ensure` and the replica CA refuse to make a new one while a
  fingerprint is recorded. `tls forget-ca` is the explicit way out. Extensions add their own checks (`start_check`).
- **Upgrade check.** Each migration declares `forgeyard_effect` (`additive`, `rewrites`, `removes`) and a note; a
  test fails on one that does not. `check-upgrade` opens the database read-only and lists pending migrations, agents
  behind the server, extensions and the newest archive, exit 0/1/2; the server logs the same before it migrates.
  `UPGRADE_REQUIRE_BACKUP_HOURS` turns "no recent backup" from a warning into a refusal.

## Several servers on one database (1.8.0, #196)

Enterprise edition (`high_availability`); the community holds the hooks (`forgeyard/extensions.py`, "Several servers
on one database") and behaves as before without them. Decided on #196: PostgreSQL only, no other service.

- **One leader** (a lease row) runs the work that must happen once: liveness moves, trials, batches, videos, alerts,
  backups, the prunes, GPU hours held, the autoscaler and the idle sweeper (`LEADER_WORK`). Placement takes a
  transaction-level advisory lock across servers. A machine's desired state reaches its agent on any server through
  a per-machine revision polled every second (`agent_poke`).
- **Budgets are exact.** A `budget_store` keeps each scope's monthly spend and every server's reservations in flight.
  A reservation locks the budgets' counter rows in a fixed order and checks spent + the live servers' holds + this
  request before it adds its hold; settling adds the cost and removes the hold in one transaction (written a moment
  later, so it can only refuse sooner). A dead server's holds stop counting after 15 s.
- **Rate limits are approximate.** Each server counts its own windows (`gateway/limits.py`) and adds the other servers'
  last report (`peers`, every second). Overshoot: what the other servers admit in about two report intervals.
- **Load is shared as reports, not locks.** Requests in flight per replica, drains, lines and deployment use come from
  the same reports: least load and the autoscaler count every server, a drain is done when every live server has seen
  it with nothing in flight, the concurrency cap stays per server.
- **Settings kept in memory** (`SHARED_SETTINGS`) are read again on every server when one changes them
  (`settings_changed`, a revision per setting).
- **Pages read shared state** (#546). The deployment page's autoscaling status is the leader's
  (`Autoscaler.report()` in its row, `Peers.scaling` elsewhere). What a page says about a machine (`connected`, a
  stop's or a download's reason, not picked up) counts an agent connected to any server (`hub.connected_anywhere`:
  connected here, or online while held elsewhere); `on_other_server` marks the second case.
- **Counts that allow one more row** (a key's active batches) take a lock across servers (`lock`).
- **Requests to an agent** need the server that holds its stream: the agent's own connections get 409
  `agent_elsewhere` elsewhere (the load balancer keeps `/agent/v1` on one server by source address), console actions
  get 409 `agent_on_other_server`.
- **Replicas reached through an agent's tunnel** answer through any server (1.8.1, #547): on a server that does not
  hold the agent's stream, the gateway's tunnel transport asks the `forward_tunnel` hook, and the enterprise package
  sends the request to the holding server's `FORGEYARD_INTERNAL_URL` (same port, each hop signed with a key derived
  from `secret.key`, bodies streamed both ways). The receiver serves it through its own tunnel or not at all, never
  forwarding it again. Without the hook nothing changes.
