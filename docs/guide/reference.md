# Reference

Every setting of the server and the agent, the command line, and where things are kept.

## Server settings

The server reads its settings from environment variables, or from a `.env` file in the folder it
starts in (`.env.example` lists them with comments, the common ones first). Restart the server
after a change.

The server checks its settings when it starts:

- **A value it cannot use stops the start** with the setting's name and the values it takes:
  `TLS`, `REGISTRATION`, `COOKIE_SECURE`, `GATEWAY_CLOUD_DEFAULT`, `GATEWAY_CLOUD_MAX`, a number
  that is not a number, and only one of `TLS_CERT_FILE` and `TLS_KEY_FILE`.
- **Anything surprising is logged as a warning** and shown to admins under
  [Setup health](#setup-health-checks): a name that is not a setting ("did you mean"), a setting
  that another one makes useless, risky combinations, and a
  [setting removed in 1.4](#removed-settings) that is still set, named with what replaces it. The
  one exception: a removed `SECRET_KEY_FILE` that would now mean another key file stops the start.

### Common settings

Most installations set only some of these. Everything after this table is advanced: the defaults
are fine for almost everyone.

| Variable | Default | What it does |
|---|---|---|
| `HOST` | `127.0.0.1` | Where to listen. `0.0.0.0` opens it to the network, which a machine other than this one needs to join |
| `PORT` | `7860` | The port, for the web UI, the API, `/v1` and the agents |
| `PUBLIC_URL` | — | The address people and agents use, e.g. `https://192.168.1.20:7860`. Join commands, set-password links and the gateway address use it; its host is always accepted and is in the certificate. Empty: the address each browser opened Forgeyard with, which other machines cannot use when that was `127.0.0.1` |
| `DATA_DIR` | `data` | The database (SQLite), `secret.key`, `tls/` and the setup token. A relative path is relative to the folder the server starts in |
| `DATABASE_URL` | — | Empty: SQLite in `DATA_DIR`. PostgreSQL: `postgresql+psycopg://user:password@host:5432/forgeyard` (after `uv sync --extra server --extra postgres`). One server per database: a second server on the same database refuses to start ([how-to](how-to.md#run-one-server-per-database)) |
| `TLS` | `on` | `on`: HTTPS with Forgeyard's own CA (made in `data/tls/`) or your certificate. `off`: plain HTTP, only behind a proxy that handles HTTPS |
| `TLS_CERT_FILE`, `TLS_KEY_FILE` | — | Your own certificate and key: both or neither (one alone stops the start). Checked every 12 hours and reloaded when they changed. Ignored with `TLS=off` |
| `TLS_CA_FILE` | — | With your own certificate: the CA that issued it. Agents pin it and **Trust this server** offers it. Ignored without your own certificate |
| `REGISTRATION` | `off` | `approval`: people can ask for an account, which waits for an admin |
| `HF_ENDPOINT` | `https://huggingface.co` | Where Hugging Face models are inspected and downloaded from (a mirror can go here) |
| `EGRESS_PROXY` | — | Send provider requests through this proxy (`http://host:port`). A proxy from the environment is never used |

### Network and addresses

| Variable | Default | What it does |
|---|---|---|
| `ALLOWED_HOSTS` | — | More host names to answer to, comma-separated. `localhost` and IP addresses always work; any other name gets 421 |
| `TRUSTED_PROXIES` | — | Proxies whose `X-Forwarded-For` and `X-Forwarded-Proto` are believed, comma-separated IPs |
| `REPLICA_NETWORKS` | — | Networks where machines may publish replicas on another address than the one they connect from, comma-separated CIDRs or addresses (1.6.5). Empty: a replica's address must be the address its machine connects to the server from. See [The server refuses the address a machine reported](troubleshooting.md#the-server-refuses-the-address-a-machine-reported) |
| `METRICS_TOKEN` | — | `GET /metrics` (Prometheus). Empty: only a direct request from the server's own host may read it (403 otherwise). Set: every scrape needs `Authorization: Bearer <token>`, from anywhere (401 otherwise). See [Metrics](#metrics) |

### HTTPS

| Variable | Default | What it does |
|---|---|---|
| `TLS_EXTRA_NAMES` | — | More names or IP addresses for Forgeyard's own server certificate, comma-separated. Ignored with your own certificate |

`TLS`, `TLS_CERT_FILE`, `TLS_KEY_FILE` and `TLS_CA_FILE` are under [Common settings](#common-settings).

Traffic from the gateway to the replicas (1.4.5) is encrypted whatever these say: Forgeyard's CA in `data/tls`
signs each agent's replica certificate (it is made there on first use with your own certificate or `TLS=off`).
There is nothing to set; see [Deployments and the gateway](concepts.md#deployments-and-the-gateway).

### Data and secrets

| Variable | Default | What it does |
|---|---|---|
| `FORGEYARD_SECRET_KEY_FILE` | `data/secret.key` | The key that encrypts stored secrets (Hugging Face tokens, provider keys, replica keys, workload environment values). Back it up apart from the database |
| `FORGEYARD_SECRET_KEY` | — | The key itself (base64 of 32 bytes), instead of a file. Set one of the two: with both, this one is used and the file is ignored |

### Accounts and sign-in

| Variable | Default | What it does |
|---|---|---|
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | — | Create the owner on the first start, instead of the setup page. Read only then: remove them afterwards |
| `SESSION_IDLE_MINUTES` | `120` | Signed out after this long without a request |
| `SESSION_MAX_DAYS` | `7` | Signed out after this long in any case |
| `COOKIE_SECURE` | `auto` | `auto`: `Secure` cookies whenever the browser talks HTTPS; `true` or `false` to force. Any other value stops the start |
| `RATE_LIMIT_PER_MINUTE` | `600` | Requests per minute per address to the web UI's API, `/api` (0: no limit). The gateway, `/v1`, has per-key limits instead |
| `LOGIN_FREE_FAILURES` | `5` | Failed sign-ins per account before each further try waits (2 s, doubling, at most 5 min) |
| `LOGIN_IP_FAILURES` | `30` | Failed sign-ins per address within 15 minutes before that address waits |
| `SSO_CA_FILE` | empty | Single sign-on (1.6.0): a CA file to trust for the identity provider on top of the system's, for a provider inside your network with your own CA (a company CA). Calls to the provider go out directly, never through `EGRESS_PROXY`. The provider itself is set on **Users → Sign-in** |

Required two-factor sign-in (1.6.0) is not an environment setting: admins set it on **Users → Sign-in** (`GET` / `PUT
/api/users/mfa-policy` with `mfa_required` = `off`, `admins` or `everyone`, and `mfa_grace_days`, 0 to 90, default
7). While a person's setup is overdue, the console's API answers `403 mfa_enrolment_required` to everything but
`GET /api/auth/state`, `GET /api/auth/me`, `POST /api/auth/logout`, `GET /api/auth/mfa/factors`, `POST
/api/auth/mfa/totp/start` and `POST /api/auth/mfa/totp`. Each user carries `mfa_enrolment`: `null`, or `{"by": …,
"due": …}` while it is required of them and they have no authenticator. API keys (`/v1`) are not affected.

Single sign-on (1.6.0) is not an environment setting either, apart from `SSO_CA_FILE`: admins set the identity
provider on **Users → Sign-in** (`GET` / `PUT` / `DELETE /api/identity-provider`, and `POST /api/identity-provider/check` with
`{"issuer"}` to read its discovery document). `client_secret` is write-only: left out of a `PUT` it is kept, `""`
removes it, and answers only say `has_client_secret`. Left out of a `PUT` that moves the issuer to another origin
(scheme, host or port), it is removed instead (1.6.5): the answer's `dropped_secrets` is then `["client_secret"]`. `new_accounts` is `approve` (default) or `automatic`, which
needs `allowed_domains`; `role_claim` with `role_mapping` (`{"<claim value>": "admin" | "operator" | "user"}`) sets
roles at each sign-in (since 1.7.1 `operator` means a user who may deploy on shared machines, `pool_operator`). Since 1.6.8 every provider has an id: `GET /api/identity-provider` also lists `providers` and
`max_providers` (1 in the community edition, an extension may allow more), `POST /api/identity-provider` adds one
(`409 provider_limit` past the limit), and `PUT` / `DELETE /api/identity-provider/<id>` change and remove one; the
routes without an id work on the first provider, as before. The sign-in itself is `POST /api/auth/sso/start`
(`purpose`: `login`, `link` or `reauth`; `provider_id`, which may be left out while one provider is enabled, else
`422 provider_required`)
and `POST /api/auth/sso/finish` from the web UI's `/sso/callback` page; `GET /api/auth/sso/identities` and `POST
/api/auth/sso/unlink` are My account's. `GET /api/auth/state` carries `sso` (`{"name"}` of the first enabled provider, or `null`), `sso_providers` (1.6.8:
`[{"id", "name"}]`, every enabled provider) and `session`
(`auth_method`: `password` or `sso`, and `fresh_until`). Error codes: `sso_not_configured`, `sso_unavailable`,
`sso_provider_unreachable`, `sso_state_invalid`, `sso_denied`, `sso_token_failed`, `sso_token_invalid` (with
`reason`: `alg`, `signature`, `iss`, `aud`, `exp`, `iat`, `nonce` or `sub`), `sso_not_fresh`, `sso_domain_not_allowed`,
`sso_email_unverified`, `sso_wrong_account`, `pending_approval`, `account_disabled`, `identity_in_use`,
`identity_already_linked`, `no_linked_identity`, `last_way_in`, `fresh_sign_in_required`. Audit actions:
`auth.sso_login`, `auth.sso_login_failed`, `user.registered` (`via: sso`), `user.identity_linked`,
`user.identity_unlinked`, `idp.created`, `idp.changed`, `idp.deleted`.

### Machines

| Variable | Default | What it does |
|---|---|---|
| `AGENT_OFFLINE_SECONDS` | `30` | A machine with nothing heard for this long shows offline. Agents send a heartbeat every third of it (at least every 2 seconds) |
| `AGENT_OFFLINE_MOVE_SECONDS` | `600` | A machine offline for this long (from its last heartbeat, or from the server's start when that is later) has the replicas of its unpinned deployments placed again on machines that fit; deployments pinned to it wait. `0`: replicas always wait for their machine ([details](how-to.md#when-a-machine-stays-offline)) |
| `IMAGE_UPLOAD_MAX_GB` | `64` | The largest image file an admin may upload to a machine from its page (**Engine images** → **Upload an image**), in GiB. The file is streamed through the server to the agent, never stored |
| `AGENT_IMAGE` | — | The agent image in **Add a machine** → **Docker**. Empty: the published `docker.io/tonyhuang1101/forgeyard-agent` at this server's version, or a local build while none is published. Set a mirror or a private registry (`registry.example.org/forgeyard/forgeyard-agent`; the tag is still the server's version), or add `:TAG` or `@sha256:DIGEST` to pin one. Only a plain image reference is accepted |
| `BOOTSTRAP_JOIN_TOKEN` | — | The single-host install's join token ([quick start](quick-start.md#on-one-host-with-docker)): `compose/install.sh` writes it to `.env`, and the server and its agent read the same value. `fyj_` and at least 32 letters, digits, `-` or `_`. It admits one machine, once, and only on a server that has no machine yet; until it is used it is valid for 15 minutes after each start. Taken and listed like any join token (only its hash is stored, **created by** `BOOTSTRAP_JOIN_TOKEN`). The server does not start when the value is malformed, when it is set for the first time on a server that already has machines, or when it differs from the one a machine already used (or an admin cancelled); empty, it is off |
| `AGENT_KEY_REQUIRED` | `false` | Refuse every machine's bearer credential: only agents that hold a key pair (1.7.1 and later) connect, and a join token works only for them. Agents of 1.7.1 replace their bearer credential with a key pair the first time they connect, so turn this on once **Setup health** names no machine that still uses a bearer credential ([how-to](how-to.md#refuse-bearer-credentials)). A machine that still has one cannot connect while it is on: update its agent and [join it again](how-to.md#refuse-bearer-credentials) |

### Models

| Variable | Default | What it does |
|---|---|---|
| `MODEL_ALLOW_PRIVATE_HOSTS` | `false` | Allow model sources on private addresses and plain http (a LAN mirror; agents need `allow_private_hosts` too). Also applies to the check for newer engine versions |
| `MODEL_URL_HOSTS` | — | Hosts allowed for `https://` GGUF sources, comma-separated. Only the first value: once an admin saves **Models → Sources**, the database wins. Until then the panel marks it *from .env* |
| `MODEL_LOCAL_DIRS` | — | Directories allowed for `local://` models, comma-separated. Only the first value, like `MODEL_URL_HOSTS` |
| `GPU_CONTEXT_MIB` | `400` | GPU memory a replica's CUDA context takes on top of its own |
| `VRAM_HEADROOM_MIB` | `512` | Memory always left free on a card when placing replicas |

### Gateway

| Variable | Default | What it does |
|---|---|---|
| `GATEWAY_CONNECT_TIMEOUT` | `5` | Seconds to connect to a replica before trying the next one |
| `GATEWAY_READ_TIMEOUT` | `600` | Seconds a replica may take for a non-streamed answer's headers, or for each piece of a stream after its first (a stream's first bytes: the deployment's *Wait for the first answer*, 120 s by default, see [Retries and the wait for a first answer](#retries-and-the-wait-for-a-first-answer)) |
| `GATEWAY_MAX_BODY_MB` | `32` | The largest request body (an audio file for transcription is the big one). A deployment whose recipe has the *Largest request* parameter (`max_body_mb`, 64 by default for vLLM and llama.cpp) takes up to that instead |
| `GATEWAY_DEFAULT_RPM`, `GATEWAY_DEFAULT_TPM` | `0` | Requests and tokens per minute for keys without their own limit (0: none). Admins change them on **API keys** |
| `GATEWAY_MAX_RPM`, `GATEWAY_MAX_TPM` | `0` | The most anyone may give their own key (0: no cap) |

### Media in chat

| Variable | Default | What it does |
|---|---|---|
| `MEDIA_FETCH_MAX_MB` | `20` | The most the gateway downloads for one media URL (an `https://` image in a chat request) before it refuses it (413 `media_too_large`) |
| `MEDIA_ALLOW_PRIVATE_HOSTS` | `false` | Let media URLs point at private or loopback addresses (an image server on your LAN). Link-local and metadata addresses stay refused |

Media URLs also follow `EGRESS_PROXY`, `EGRESS_ALLOWED_HOSTS` and `EGRESS_CA_FILE` below. See
[Images, audio and video in chat](#images-audio-and-video-in-chat).

### Cloud providers

| Variable | Default | What it does |
|---|---|---|
| `GATEWAY_CLOUD_DEFAULT` | `off` | The cloud setting a new API key gets: `off`, `fallback` or `on`. Admins change it on **API keys** (stored in the database); existing keys keep theirs |
| `GATEWAY_CLOUD_MAX` | `off` | The most anyone may give their own key, also applied to existing keys on every request. Admins may give any key anything |
| `EGRESS_ALLOWED_HOSTS` | empty | Only these provider hosts, comma-separated (`*.example.org` for subdomains). Empty: any |
| `EGRESS_CA_FILE` | empty | A CA file to trust for providers on top of the system's (a company proxy that inspects TLS) |
| `PROVIDER_ALLOW_PRIVATE_HOSTS` | `false` | Let providers outside your network use private or loopback addresses and plain http. For testing with a stand-in only; link-local and metadata addresses stay refused |
| `PROVIDER_CONNECT_TIMEOUT` | `10` | Seconds to connect to a provider before trying the next target |
| `PROVIDER_READ_TIMEOUT` | `300` | Seconds a provider may take for its answer's headers or the next piece of a stream (a provider can set its own) |
| `BUDGET_DEFAULT_MAX_TOKENS` | `4096` | Budgets reserve a cloud request's estimated cost before it is sent. A request without `max_tokens` is estimated with an answer of this many tokens |

`EGRESS_PROXY` is under [Common settings](#common-settings). `GATEWAY_DEFAULT_*`, `GATEWAY_MAX_*`,
`GATEWAY_CLOUD_DEFAULT` and `GATEWAY_CLOUD_MAX` are only first values too: once an admin saves
**API keys → Limits for keys** or **Cloud policy**, the database wins, and Setup health says so
when the environment still holds another value. Until an admin saves, those panels mark the values
that came from the environment as *from .env*.

### Notifications

| Variable | Default | What it does |
|---|---|---|
| `FORGEYARD_NOTIFY` | `on` | 1.6.4: `off` (or `false`, `no`, `0`) on a copy of a server's data, such as a restored backup or a test or staging server: it sends no alert, no test message (409 `notify_off`) and no heartbeat ping, and drops the messages its outbox still holds instead of sending them. Alerts are still worked out and listed. Anything else sends; a value that is neither on nor off is logged at start. Read at start. See [Copies of a server](notifications.md#copies-of-a-server) |

The channels, event kinds and heartbeat URL are set on **Notifications**, not here.

### Backups

| Variable | Default | What it does |
|---|---|---|
| `BACKUP_DIR` | `data/backups` | 1.7.0: where backup archives go (folder mode 700, files 600). Another disk or a mounted share keeps them when the data disk is lost; on the data's own file system Setup health says so (`backup-same-disk`). The copies made before a migration stay in `data/backups/` |
| `UPGRADE_REQUIRE_BACKUP_HOURS` | `0` | 1.7.0: a start that would migrate the database is refused (nothing changed) unless an archive that holds the database, at most this many hours old, is in the backup folder. `0`: never refused; the start logs a warning when there is none |

The passphrase, the schedule (daily at 03:00 server time, keep 7) and **Back up now** are on **Backups** (admins); see
[Back up and restore](how-to.md#back-up-and-restore).

### Removed settings

**Removed in 1.4.** These settings were deprecated in 1.3.1 and are no longer read. A server that
still has one set, in the environment or in `.env`, logs a warning at start that it is ignored and
what to use instead, and Setup health lists it (`setting-removed`) until you remove it.

- `SECRET_KEY_FILE`: use `FORGEYARD_SECRET_KEY_FILE`, the same value under its new name. If
  `SECRET_KEY_FILE` names a key file other than `data/secret.key` and neither
  `FORGEYARD_SECRET_KEY_FILE` nor `FORGEYARD_SECRET_KEY` is set, **the server refuses to start**
  instead of using (or making) a different key, and says to rename it. Nothing is changed until
  you do; `secrets reset` refuses too.
- `AGENT_HEARTBEAT_SECONDS`: agents send a heartbeat every third of `AGENT_OFFLINE_SECONDS`, at
  least every 2 seconds (10 seconds by default).
- `FORGEYARD_SETUP_TOKEN`: the server prints a random setup token (and keeps it in
  `data/secrets.json` until setup). For an unattended first start use `ADMIN_USERNAME` and
  `ADMIN_PASSWORD`.
- `USAGE_FLUSH_SECONDS`: usage counted in memory is written to the database every 5 seconds.
- `PROVIDER_COOLDOWN_SECONDS`: a provider target that answered 429 or 5xx, or could not be reached,
  is tried last for 30 seconds (longer if its `Retry-After` says so, up to 5 minutes).
- `PROVIDER_RETRY_AFTER_CAP`: when no other target is left, a `Retry-After` of up to 2 seconds is
  waited for once.
- `OPENROUTER_MODELS_URL`: **Refresh prices from OpenRouter** always reads OpenRouter's public list
  (only when an admin asks; no key is sent).

### Units, zero and empty

| Kind | How it is written |
|---|---|
| Durations | Seconds, unless the name says `MINUTES` or `DAYS`. A route's *Wait for a free local slot* is in milliseconds |
| Sizes | `_MIB` is mebibytes. `GATEWAY_MAX_BODY_MB` and the agent's `log_max_mb` are mebibytes too, despite the name. Sizes typed in forms take `8Gi` (GiB); `8G` and `8GB` are decimal (10⁹ bytes) |
| Money | US dollars in the web UI; micro-dollars (`_micros`) in the API; prices per million tokens |
| Rates | Per minute; `LOGIN_IP_FAILURES` counts within 15 minutes |

| Setting | `0` means | Empty means |
|---|---|---|
| `GATEWAY_DEFAULT_*`, `GATEWAY_MAX_*`, **Limits for keys** | No limit | No limit |
| A key's own requests or tokens per minute | Refused (at least 1) | The server's default |
| A budget (key, person, provider) | **$0: every cloud request it applies to is blocked** | No budget |
| `RATE_LIMIT_PER_MINUTE` | Off | — |
| A route's *Wait for a free local slot* | Spill at once | — |

The headers and error codes of `/v1` are listed under [The gateway (/v1)](#the-gateway-v1).

## Agent settings

The agent reads `/etc/forgeyard/agent.toml` when it exists (another file with `--config PATH` or
`FORGEYARD_AGENT_CONFIG`), then `FORGEYARD_*` environment variables, then flags. **A flag wins over
the environment, the environment over the file, the file over the default.** Labels are merged key
by key in the same order.

`forgeyard agent init` writes a complete file from what it finds on the machine, every setting
explained. `forgeyard agent config` shows what is in effect and where each value came from, and
refuses a file with a mistake, naming it (an unknown setting, with the closest correct name; a
wrong type; a bad value).

| Setting (`agent.toml`) | Environment | Flag | Default | What it does |
|---|---|---|---|---|
| `server` | `FORGEYARD_SERVER` | `--server` | — | The server's address, as the Machines page shows it. |
| `ca_fingerprint` | `FORGEYARD_CA_FINGERPRINT` | `--ca-fingerprint` | — | Pin the server's certificate authority by its SHA-256 fingerprint (from the join command). Only certificates it signed are accepted. |
| `ca_file` | `FORGEYARD_CA_FILE` | `--ca-file` | — | Or pin this CA file instead (a company CA, a TLS proxy's). Not both. |
| `name` | `FORGEYARD_NAME` | `--name` | — | The machine's name on the server. Default: the host name. |
| `state_dir` | `FORGEYARD_AGENT_STATE_DIR` | `--state-dir` | — | Where the machine's credential, the pinned CA and the replicas' records are kept (mode 0700). Default: /var/lib/forgeyard-agent as root, else ~/.local/state/forgeyard-agent. |
| `log_level` | `FORGEYARD_LOG_LEVEL` | `-v` | `info` | info, or debug for every message (-v). |
| `labels` | `FORGEYARD_LABELS` | `--label` | — | Labels shown on the Machines page, e.g. { rack = "a" }. Environment: rack=a,room=2. Merged key by key: a flag wins over the environment, the environment over the file. |
| `[workloads]` `enabled` | `FORGEYARD_WORKLOADS` | `--no-workloads` | `true` | false: only report hardware, run nothing. |
| `[workloads]` `user` | `FORGEYARD_WORKLOAD_USER` | `--workload-user` | `forgeyard-run` if it exists (as root) | The unprivileged account processes (engines) run as when the agent runs as root. Default: forgeyard-run if that account exists (never created by the agent); without one, a root agent refuses process apps. |
| `[workloads]` `work_dir` | `FORGEYARD_WORK_DIR` | `--work-dir` | — | One directory per process replica. Default: next to the state directory (<state_dir>-work). |
| `[workloads]` `port_range` | `FORGEYARD_PORT_RANGE` | `--port-range` | `30000-32767` | Host ports for services and model replicas. |
| `[workloads]` `bind_address` | `FORGEYARD_BIND_ADDRESS` | `--bind-address` | — | The address published ports listen on. Default: this machine's address towards the server. |
| `[workloads]` `container_engine` | `FORGEYARD_CONTAINER_ENGINE` | `--container-engine` | `auto` | auto (docker, then podman), docker, podman, none, or the engine CLI's path. |
| `[workloads]` `limits` | `FORGEYARD_LIMITS` | `--limits` | `auto` | How processes are limited: systemd (a scope with CPU and memory caps; root on a systemd host), rlimit (no systemd, e.g. in a container), or auto. |
| `[workloads]` `log_max_mb` | `FORGEYARD_LOG_MAX_MB` | `--log-max-mb` | `10` | Output kept per replica, in MB. |
| `[workloads]` `pull_stall_minutes` | `FORGEYARD_PULL_STALL_MINUTES` | `--pull-stall-minutes` | `5` | An image pull fails when no new bytes arrive for this many minutes (three times as long while it unpacks). A slow pull that keeps moving is never stopped. |
| `[workloads]` `allowed_images` | `FORGEYARD_ALLOWED_IMAGES` | `--allowed-image` | — | Run only these images: full image-name patterns (`docker.io/vllm/*`; `*` stays within one path part, `**` crosses them) and digests (`sha256:…`). Uploaded image files are matched by digest only. Not set: every image. The server cannot change it. Environment: comma-separated. See [Limit what a machine runs](how-to.md#limit-what-a-machine-runs). |
| `[workloads]` `allow_processes` | `FORGEYARD_ALLOW_PROCESSES` | `--allow-processes` | `false` | With `allowed_images` set, also run process workloads (programs on this machine, which no image list covers). Without `allowed_images` every workload runs and this is not used. |
| `[models]` `cache` | `FORGEYARD_MODEL_CACHE` | `--model-cache` | `/srv/forgeyard-models` (as root) | Where models and engines are downloaded and kept. Default: /srv/forgeyard-models as root, else ~/.local/share/forgeyard-models. Empty (""): this machine serves no models. In the Docker image it must be the same path inside and outside the container. |
| `[models]` `local_dirs` | `FORGEYARD_MODEL_LOCAL_DIRS` | `--model-local-dir` | — | Directories local:// models may come from on this machine. Environment: comma-separated. |
| `[models]` `allow_private_hosts` | `FORGEYARD_ALLOW_PRIVATE_MODEL_HOSTS` | `--allow-private-model-hosts` | `false` | Allow model downloads from private addresses and plain http (a LAN mirror only). |

**Two defaults depend on the machine** and match what `install.sh` sets up: the model cache is
`/srv/forgeyard-models` when the agent runs as root (`~/.local/share/forgeyard-models` otherwise),
and processes run as `forgeyard-run` when the agent runs as root and that account exists.
The agent never creates the account; `install.sh` and the agent image do. `forgeyard agent config`
shows these as `(default)`. To keep a machine from serving models, set the cache to an empty value
(`--model-cache ""`, `FORGEYARD_MODEL_CACHE=` or `cache = ""`).

`server`, `ca_fingerprint`, `ca_file` and `name` are used to join. Once the machine has joined, its
state directory says which server it talks to and which CA it trusts: a different value in the file
or the environment is reported and ignored, and `forgeyard agent trust` changes it.

A join token is never written to the file. Give it with `--join-token` or `FORGEYARD_JOIN_TOKEN`;
it is used once. When the machine has already joined, a token is ignored (and the log says so), so
the same command or container can be started again.

An example file:

```toml
server = "https://192.168.1.20:7860"
ca_fingerprint = "sha256:3f9a…"
name = "gpu-01"
labels = { rack = "a", room = "lab" }

[workloads]
user = "forgeyard-run"
port_range = "30000-32767"
container_engine = "docker"
limits = "auto"

[models]
cache = "/srv/forgeyard-models"
local_dirs = ["/data/models"]
```

### Other variables the agent reads

These are not settings in `agent.toml`:

| Variable | What it does |
|---|---|
| `FORGEYARD_AGENT_CONFIG` | The settings file, instead of `/etc/forgeyard/agent.toml` (same as `--config PATH`) |
| `FORGEYARD_JOIN_TOKEN` | The one-time join token (same as `--join-token`) |
| `DOCKER_HOST`, `DOCKER_CONFIG`, `CONTAINER_HOST`, `XDG_RUNTIME_DIR` | Passed on to the `docker` or `podman` command, so a non-default engine socket or configuration works. Nothing else of the agent's environment reaches the engine |
| `ROCM_PATH`, `ROCM_HOME` | Where ROCm is installed, when it is not `/opt/rocm` (AMD cards) |
| `FORGEYARD_AGENT_SIMULATION` | `1` allows `--simulate-inventory FIXTURE`: the agent reports recorded hardware instead of its own. For development and tests only; the server marks such a machine as simulated |
| `FORGEYARD_AGENT_SYSFS` | With `FORGEYARD_AGENT_SIMULATION=1` only: a directory laid out like `/sys/bus/pci/devices` that a simulated agent counts the host's GPUs in (1.5.4). Without it a simulated agent does not count them |

## The gateway (/v1)

Programs call the models at `https://<server>:7860/v1` with an API key:
`Authorization: Bearer fyk_…` (on Anthropic's `/v1/messages` paths also `x-api-key: fyk_…`, 1.6.7). The gateway
takes no cookies and sends no CORS headers, so a web page cannot use a signed-in browser against it.

### Endpoints

| Endpoint | What it serves | Cloud providers |
|---|---|---|
| `GET /v1/models` | The models this key may use. Leaves out a model that does not exist for the key (cloud-only, and the key's cloud setting is not **Local first, plus cloud models**), a model outside the key's model list, and a model whose deployments are all stopped (unless a provider the key may use can still serve it) | — |
| `GET /v1/models/{model}` | One model, in the same shape. 404 `model_not_found` for a model that is missing, hidden from this key, outside the key's model list (1.7.1) or stopped | — |
| `POST /v1/chat/completions` | Chat models (vLLM, llama.cpp, provider chat models). `stream: true` streams server-sent events | yes |
| `POST /v1/completions` | The same models, with a plain `prompt` | yes |
| `POST /v1/messages` | 1.6.7: Anthropic's Messages API for the same models, passed to a local replica or an Anthropic provider. See [Anthropic's Messages API](#anthropics-messages-api) | Anthropic only |
| `POST /v1/messages/count_tokens` | 1.6.7: a Messages request's input tokens, counted by the replica or by Anthropic | Anthropic only |
| `POST /v1/responses` | 1.6.7: OpenAI's Responses API for the same models, passed to a local replica or an OpenAI or Azure OpenAI provider; stateless (nothing is stored). See [OpenAI's Responses API](#openais-responses-api) | no |
| `GET`, `DELETE /v1/responses/{id}`, `POST …/{id}/cancel`, `GET …/{id}/input_items` | 1.6.7: always 404 `response_not_stored`: Forgeyard stores no response | — |
| `POST /v1/embeddings` | Embedding models; 1.5.4: images too, as typed items, for CLIP-like models and DINOv2. See [Embeddings](#embeddings) | yes (texts only) |
| `POST /v1/rerank` | Rerankers (vLLM's rerank API) | no |
| `POST /v1/score` | Rerankers (vLLM's score API) | no |
| `POST /v1/audio/transcriptions` | Speech to text (faster-whisper), as `multipart/form-data` with a `model` field | no |
| `POST /v1/audio/translations` | Speech to English text, as above | no |
| `POST /v1/audio/speech` | Text to speech (1.3): OpenAI's request, the audio back as it is made. See [Text to speech](#text-to-speech) | no |
| `GET /v1/audio/voices?model=<model>` | A speech model's voices, its default voice, the formats it makes, how it streams and its input cap | — |
| `POST /v1/audio/voices`, `DELETE /v1/audio/voices/{name}` | Uploading or deleting a voice (voice cloning): always 400 `voice_cloning_not_supported` in 1.3 | — |
| `POST /v1/images/generations` | Image generation (1.3): OpenAI's request, images back as base64 (`b64_json`) only. See [Images](#images) | no |
| `POST /v1/images/edits` | Image edits (1.5.5): the prompt and the images to edit, as `multipart/form-data` (what OpenAI's SDK sends) or JSON with `images[].image_url`; images back as base64. See [Image edits](#image-edits) | no |
| `POST /v1/images/variations` | Not offered, as at OpenAI: always 404 `endpoint_not_supported`. Send the image to `/v1/images/edits` with `n` and a prompt instead | — |
| `POST /v1/videos` | Video generation (1.3): asks for a video, answers at once with the job. JSON, `multipart/form-data` (what OpenAI's SDK sends) or a URL-encoded form. 1.5.5: a start image as `input_reference` (image to video). See [Video](#video) | no |
| `GET /v1/videos` | The key's own videos, newest first: `limit` (1 to 100, 20), `after` (the last id seen), `order` (`desc` or `asc`) | — |
| `GET /v1/videos/{id}` | One video job: its status and progress | — |
| `GET /v1/videos/{id}/content` | The finished video, `video/mp4`, streamed from the replica that made it. `variant=video` only; `Range` requests answer 206 | — |
| `DELETE /v1/videos/{id}` | Cancels a job at work, or deletes a finished video, on its replica | — |
| `POST /v1/videos/sync`, `POST /v1/videos/{id}/remix` | Not offered: always 404 `endpoint_not_supported` | — |
| `POST /v1/vision/detect` | Object detection (1.4): one image, boxes, labels and scores back; a zero-shot detector (1.4.4) is told what to find with `labels`. See [Vision](#vision) | no |
| `POST /v1/vision/segment` | Segmentation with SAM 2 (1.4): one image and a point or a box, masks as PNGs back | no |
| `POST /v1/vision/depth` | Depth estimation (1.4): one image, a 16-bit depth map back | no |
| `POST /v1/vision/classify` | Image classification (1.4.4): one image, the best classes and their scores back; a zero-shot classifier (CLIP, SigLIP) is given the `labels` to choose from | no |
| `POST /v1/classify` | Text classification (1.4.4): texts, each one's label and probabilities back; 1.5.4: zero-shot models are told the `labels`. See [Text classification](#text-classification) | no |
| `POST /v1/files` | 1.6.6: uploads a Batch API input file (`purpose=batch`, JSONL), as `multipart/form-data` (what OpenAI's SDK sends). See [Batch files](#batch-files) | — |
| `GET /v1/files` | The key's own files, newest first: `purpose`, `limit` (1 to 10,000, 10,000), `after` (the last id seen), `order` (`desc` or `asc`) | — |
| `GET /v1/files/{id}` | One file: OpenAI's file object, `status` always `processed` | — |
| `GET /v1/files/{id}/content` | The file's bytes, as uploaded | — |
| `DELETE /v1/files/{id}` | Deletes the file and its content at once | — |
| `POST /v1/batches` | 1.6.6: runs a batch file's requests on spare local slots: `input_file_id`, `endpoint`, `completion_window`, optional `metadata`. See [Batches](#batches) | — |
| `GET /v1/batches` | The key's own batches, newest first: `limit` (1 to 100, 20), `after` (the last id seen) | — |
| `GET /v1/batches/{id}` | One batch: OpenAI's batch object (status, counts, usage, file ids) | — |
| `POST /v1/batches/{id}/cancel` | Stops the batch: no new line starts, lines in flight finish, then `cancelled` | — |

Any other path under `/v1` answers 404 `unknown_endpoint`.

What the gateway does with a request:

- It reads `model` from the body and sends the request to that model's route. A model served at
  another endpoint (an embedding model at `/v1/chat/completions`) answers 400 `wrong_endpoint`.
- It replaces `model` with the name the replica or the provider expects, adds the replica's internal
  key or the provider's key, and passes nothing else of yours on: not your API key, not your other
  headers.
- `max_tokens` (or `max_completion_tokens`) counts against the key's tokens per minute when the
  request arrives, and sets the most a request may cost under a budget. For text to speech, each
  character of `input` counts as one token instead (see [Text to speech](#text-to-speech)); an image
  request counts no tokens (see [Images](#images)).
- A streamed chat or completion gets a final usage chunk (`stream_options.include_usage`) so that
  tokens are counted. If you did not ask for it, the gateway removes it again.
- The body may be at most `GATEWAY_MAX_BODY_MB` (32 MB), or the model's own *Largest request*
  (`max_body_mb`, 64 MB by default for vLLM, llama.cpp and, 1.5.5, image deployments).
- If you close the connection, the gateway closes its request upstream at once, so the engine stops
  generating.

### Retries and the wait for a first answer

- **A request runs at most once.** The gateway tries another replica (or provider) only when the
  request provably never reached the first one: the connection could not be made (nothing listens,
  refused, `GATEWAY_CONNECT_TIMEOUT`), no connection was free, or the replica's key guard answered
  that its engine is not running (503 with `X-Forgeyard-Not-Taken`, from agents of 1.4.5 on). A
  connection that breaks once the request was sent, while it was being written or while the answer
  was awaited, is 502 `upstream_error` (`provider_error` for a provider) and is not tried anywhere
  else: the engine may have started on it, and a generation or a paid cloud request would run twice.
  Retry it yourself if that is safe. An agent older than 1.4.5 closes the connection when its engine
  is not running, which now reads as such a break: update agents to keep the failover in the few
  seconds before an agent reports a dead engine.
- **The first answer of a stream.** Once a streamed request (`stream: true`, or speech with a
  `stream_format`) was written to a replica, the replica has the deployment's *Wait for the first
  answer* (`first_answer_timeout`, **120 s** by default, 5 to 3,600) for the status line and the
  stream's first bytes. After that the request is closed, so the engine stops, and the answer is 504
  `first_answer_timeout`; it is never sent to another replica. Once a stream has started, each later
  piece may take up to `GATEWAY_READ_TIMEOUT` (600 s); a wait set above that is honoured for the first
  bytes. **A non-streamed answer is the whole answer, so the wait does not apply to it**: it keeps
  `GATEWAY_READ_TIMEOUT` (504 `upstream_timeout`), and long non-streamed generations and long
  transcriptions are not cut short. Image requests keep their deployment's own *Timeout*; video jobs
  their own; `first_answer_timeout` is refused for those deployments. It is under **Advanced** in the
  deploy and change forms; changing it restarts nothing.

### Images, audio and video in chat

`POST /v1/chat/completions` takes OpenAI's content parts. What the gateway accepts and what it sends
on:

| Part | Accepted as | Sent to the engine as |
|---|---|---|
| Text | `text`, `input_text`, `refusal` | unchanged |
| Image | `image_url` (`{"url": …, "detail"}` or a bare string), `input_image` | `image_url` with a `data:` URI |
| Audio | `input_audio` (`{"data": <base64>, "format"}`, or a `data:audio/…` URI), `audio_url` | `input_audio` with base64 `data` |
| Video | `video_url`, `input_video` | `video_url` with a `data:` URI |
| File (PDF) | `file` with `file_data` as a `data:` URI | unchanged, only to a recipe that takes files (no built-in one does) |

- A media URL may be a `data:` URI (base64, of the part's kind) or an `http(s)` URL. **The gateway
  fetches URLs itself** and sends the engine a `data:` URI: engines never fetch anything. It follows
  the egress rules: public addresses only (private ones with `MEDIA_ALLOW_PRIVATE_HOSTS`; link-local
  and metadata addresses never), at most 3 redirects, each checked again, `MEDIA_FETCH_MAX_MB` per
  item, 20 seconds per item, and the answer must be of the part's kind (`image/…` for an image).
  `file://` and every other scheme answer 400 `media_url_refused`.
- The request goes only to a deployment that takes what it carries: its model takes that medium
  (read from the model's `config.json`, or its projector file for GGUF), its recipe does, and it is
  within the deployment's *Images per request* (images and audio clips, 4 by default) and *Videos
  per request* (0 by default: video is off until enabled). Otherwise 400 `media_not_supported` or
  `too_many_media_items`.
- **Requests with media never go to a cloud provider** (nor to a provider inside your network), in
  1.3. A route served only by providers answers 400 `media_local_only`; on a mixed route they never
  spill.
- Usage counts the media items (`media_items` in `GET /api/usage`). Image tokens are in
  `prompt_tokens` as the engine reports them.

The deployment parameters, under **Advanced** in the deploy form (recipes `vllm` and `llama-cpp`):

| Parameter | Default | What it does |
|---|---|---|
| `images` (*Images per request*) | `4` | The most images, and audio clips, one request may carry; 0 turns them off. Passed to vLLM in `--limit-mm-per-prompt` |
| `videos` (*Videos per request*) | `0` | Video is off until this is 1 or more. On vLLM it reserves memory for a long video at startup |
| `video_fps` (*Video frames per second*, `llama-cpp` only) | `1` | Frames read from each second of a video (`--video-fps`), for models without a rate of their own; each frame costs about as much as an image. Qwen3-VL reads 2 frames a second whatever this says (llama.cpp b12242 and 1.0.0): a 6-second clip took 5,345 tokens on Qwen3-VL 2B. Give video deployments a context of 8,192 or more |
| `max_body_mb` (*Largest request*) | `64` | The largest request the gateway sends this deployment, in MiB (413 above) |
| `image_tokens` (*Largest image*) | `1024` | Each image is scaled down to at most this many tokens: about 1024 × 1024 pixels on Qwen3-VL. On `llama-cpp` through `--image-max-tokens`; on `vllm` through `--mm-processor-kwargs` `max_pixels`, for models whose image tokens grow with the resolution (Qwen-VL; Gemma takes a fixed number per image). Without it a 5 MB photo became about 4,000 tokens on llama.cpp (125 s on 8 CPU threads) and about 16,000 on vLLM, more than an 8,192-token context. A model added before this setting existed is not capped on vLLM until it is added again |

A recipe without these parameters gets 4 images or audio clips, no video and `GATEWAY_MAX_BODY_MB`.

### Text to speech

`POST /v1/audio/speech` takes OpenAI's request and answers with the audio itself (not JSON), passed
through as the engine makes it. Three engines serve it (recipes `vllm-omni-tts`, `llama-cpp` with a
TTS GGUF, `speaches-tts`); local deployments only, never a cloud provider.

| Field | What the gateway does |
|---|---|
| `model` | The speech model's name, as usual |
| `input` | Required, at most the deployment's *Longest input* (`max_input_chars`; 0 means a quarter of the context length for vLLM-Omni and llama.cpp, 1,024 at their default, and 4,096 for speaches). Longer: 400 `input_too_long` |
| `voice` | One of the model's voices (`GET /v1/audio/voices`), as a name or `{"id": …}`. OpenAI's names (`alloy`, `nova`, …) that the model does not have, or no voice, get the recipe's default voice or the first the engine lists; the answer names it in `X-Forgeyard-Voice` (`default` when the model has no voices of its own and speaks with its one voice) |
| `response_format` | `mp3`, `opus`, `aac`, `flac`, `wav` or `pcm`, of those the engine makes; others 400 `unsupported_response_format`. Left out: the engine's default (vLLM-Omni and llama.cpp `wav`, speaches `mp3`), not OpenAI's `mp3` |
| `stream_format` | `audio`: raw audio as it is made (a streamed WAV declares an unknown size). `sse`: OpenAI's `speech.audio.delta` / `speech.audio.done` events (vLLM-Omni only). Left out: the whole file. An engine that cannot: 400 `stream_format_not_supported`. `stream: true` means `stream_format: audio` |
| `speed` | 0.25 to 4, passed on (llama.cpp takes only 1.0, speaches 0.5 to 2 for Kokoro) |
| `instructions` | Passed on: vLLM-Omni Qwen3-TTS uses it (style and emotion), the others ignore it |
| `language`, `lang`, `sample_rate`, `seed`, … | Passed on. For llama.cpp the gateway sets `lang` (`zh`, `ja`, `ko`) from the text's script and `n_predict` (ten audio frames a character, at least 512, at most the context) when you leave them out |

**Voice cloning is not available in 1.3.** A reference recording (`ref_audio`, `ref_text`,
`speaker_ref_b64`, `speaker_embedding`, …), a voice given as audio data or a link, Qwen3-TTS's
`task_type: "Base"`, and uploading or deleting voices answer 400 `voice_cloning_not_supported`.
Nothing of it reaches an engine.

What is counted, per request that was answered (in `GET /api/usage` and on **Usage**):

| Unit | How |
|---|---|
| `characters` | The input's characters (Unicode code points), counted before sending |
| `media_ms` | The audio's length in milliseconds, read as it passes: `wav` from its header (or the bytes after it, when streamed), `pcm` from its size and the sample rate the answer states (`x-audio-sample-rate`, or `rate=` in its type; else the voice's own), `flac` from its STREAMINFO, `mp3` and `aac` by counting frames, `opus` from the last Ogg page; SSE from the size of the `pcm` deltas. Nothing for other answers |
| tokens | Only what the engine reports: vLLM-Omni's `x-vllm-omni-input-tokens` and `-output-tokens`, or the usage of `speech.audio.done` |

**Limits:** rpm as for every request; **tpm counts one token per character of `input`**, held when
the request arrives (a 15-character request needs 15 tokens of room). Budgets apply to cloud spend
only, and speech never goes to the cloud. A key's model list applies to speech and to the voice list.

`GET /v1/audio/voices?model=<model>` answers
`{"object": "list", "model", "voices": [{"id", "name", "language"?, "gender"?}], "default", "formats",
"default_format", "stream_formats", "max_input_chars"}`, asked of a ready replica and kept for 5
minutes. Voices uploaded to an engine are never listed.

### Images

`POST /v1/images/generations` takes OpenAI's request and answers OpenAI's JSON with the images as
base64. Two engines serve it (recipes `vllm-omni-image` for diffusers pipelines on NVIDIA,
`sd-cpp` for stable-diffusion.cpp on AMD with Vulkan, NVIDIA and the CPU); local deployments only,
never a cloud provider.

| Field | What the gateway does |
|---|---|
| `model` | The image model's name, as usual |
| `prompt` | Required, at most the deployment's *Longest prompt* (`max_prompt_chars`, 4,000). Longer: 400 `prompt_too_long`. Engine settings inside it (`<sd_cpp_extra_args>`) are refused: use the fields below |
| `n` | 1 to the deployment's *Images per request* (`max_images`, 4 by default); more: 400 `too_many_images`. Left out: 1 |
| `size` | `WIDTHxHEIGHT`, or `auto` or left out for the deployment's *Default size* (the model's own: 512x512 for Stable Diffusion 1.5, 1024x1024 for SDXL, Z-Image and FLUX). Each side at most *Largest side* (`max_side`, 0 = the model's own); larger: 400 `image_too_large`. Each side a multiple of 16 (diffusion transformers) or 64 (Stable Diffusion's UNet); else 400 `invalid_size` |
| `response_format` | Left out or `b64_json`. **`url` is refused** with 400 `response_format_not_supported`: Forgeyard keeps no copy of the images it makes, so there is no URL to give. Decode `data[].b64_json` |
| `output_format` | `png` (the default), `jpeg` or `webp`; others 400 `unsupported_output_format`. `output_compression` (0 to 100) for jpeg and webp |
| `num_inference_steps` | Denoising steps, at most the deployment's *Most steps* (`max_steps`, 50); more: 400 `too_many_steps`. Left out: the deployment's *Default steps*, else the model's own |
| `negative_prompt`, `guidance_scale`, `seed` | Passed on: as fields to vLLM-Omni, inside the prompt as stable-diffusion.cpp's `<sd_cpp_extra_args>` (built by the gateway). Without `seed` every request is a new image |
| `true_cfg_scale` | vLLM-Omni only (Qwen-Image); stable-diffusion.cpp ignores it |
| `quality`, `style`, `background`, `moderation`, `user` | Accepted and ignored |
| `stream` | Refused (400 `streaming_not_supported`): the answer comes when the images are made |

Nothing else reaches the engine: fields an engine would take but Forgeyard does not offer (vLLM-Omni's
`lora` with a path on the server, its `extra_params` and system prompts) are left out.

The answer: `{"created", "data": [{"b64_json"}], "output_format", "size"}`. The engines' own extras
(stable-diffusion.cpp's `generation_info` with the prompt and settings, vLLM-Omni's stage timings) are
not passed on. An engine's error comes back in OpenAI's shape with its status and the code
`engine_error`.

**The queue.** A deployment works on *Requests at once* (`concurrency`, 1) per replica; the others wait
in the gateway, first come first served, at most *Queue length* (`queue`, 8) of them. One more gets 429
`queue_full` with `Retry-After` (from how long its requests took lately). A request that waits longer
than the deployment's *Timeout* gets 503 `queue_timeout`; once a replica has it, the gateway waits up
to that *Timeout* (`timeout`: 600 s for vLLM-Omni, 1,800 s for stable-diffusion.cpp) for the images,
then 504 `upstream_timeout`. A client that gives up while waiting leaves the queue; its request never
reaches the engine.

**No prompt filtering.** The gateway checks the request's shape and the deployment's caps, not what the
prompt asks for. If a deployment needs a safety filter, put one in front of it.

What is counted, per request that was answered (in `GET /api/usage` and on **Usage**):

| Unit | How |
|---|---|
| `images` | The images in the answer |
| `kilopixels` | Their width x height / 1,000, read from each image's own header (PNG, JPEG, WebP), else the size asked |
| `busy_ms` | The time the replica worked on the request (from sending it to the last byte of the answer), times the GPUs the deployment holds (1 on a CPU): GPU time |
| tokens | None. A key's tokens per minute does not apply; its requests per minute does |

A model that only edits images (Qwen-Image-Edit, LongCat-Image-Edit) makes nothing from text alone: a generation for it
is 400 `generation_not_supported`, saying to use `/v1/images/edits`.

### Image edits

`POST /v1/images/edits` (1.5.5) takes the images to edit and a prompt that says what to change, and answers like
`/v1/images/generations`. The same two engines serve it, for the models that edit: FLUX.2 [klein] (which also makes
images from text), Qwen-Image-Edit, LongCat-Image-Edit, FLUX.1 Kontext. A model page says whether its model edits and
how many input images it takes: a diffusers pipeline says it itself (`model_index.json`); for a stable-diffusion.cpp
file it is read from its name ("edit", "kontext", FLUX.2 / klein), and an admin can say it when adding the model
(`image_edit`: how many images, 0 for none; `image_generate`: whether it makes images from text). Local deployments
only.

Two request shapes, as OpenAI's API takes them:

- **`multipart/form-data`** (what OpenAI's SDK sends for `client.images.edit`): `model`, `prompt`, the images as files
  named `image` or `image[]`, and the fields of a generation as form fields.
- **JSON**: `"images": [{"image_url": "data:image/png;base64,…"}, {"image_url": "https://…"}]`. A data: URL is used as
  it is; an http(s) URL is fetched **by the gateway**, under the same rules as media in chat (see
  [Images, audio and video in chat](#images-audio-and-video-in-chat): public addresses only unless
  `MEDIA_ALLOW_PRIVATE_HOSTS`, every redirect checked, at most `MEDIA_FETCH_MAX_MB`), and only once the key is known to
  be allowed the model. `file_id` is refused: 400 `file_id_not_supported` (Forgeyard keeps no uploaded files).

| Field | What the gateway does |
|---|---|
| `image`, `image[]` (multipart), `images` (JSON) | 1 to the deployment's *Input images* (`max_input_images`, 1 by default, at most what the model takes; FLUX.2 [klein] takes 4, Qwen-Image-Edit 1); more: 400 `too_many_input_images`; none: 400 `missing_image`. Each one a PNG, JPEG or WebP (read from its first bytes; HEIC, GIF and others: 400 `unsupported_image_format`), at most `MEDIA_FETCH_MAX_MB` (413 `media_too_large`), no wider or taller than the deployment's *Largest input* (`max_input_side`: 2,048 for vLLM-Omni, 1,024 for stable-diffusion.cpp); larger: 400 `input_image_too_large`. The size is read from the image's header, never by decoding it: a header that cannot be read is 400 `invalid_image` |
| `mask` | Refused: 400 `mask_not_supported`. Edits follow the prompt; inpainting with a mask is not offered yet |
| `prompt`, `n`, `num_inference_steps`, `negative_prompt`, `guidance_scale`, `true_cfg_scale`, `seed`, `response_format`, `stream` | As for [Images](#images), with the same caps |
| `size` | As for [Images](#images). **Left out (or `auto`), the first input's shape** at the deployment's *Default size* in pixels, within its *Largest side*, each side a multiple of what the model takes: an 800x600 photo becomes 1024x768 on a 1024x1024 deployment. A size is always sent to the engine, which would otherwise make the first input's full size |
| `output_format` | What the engine makes for edits: `png`, `jpeg` or `webp` on vLLM-Omni; `png` or `jpeg` on stable-diffusion.cpp (others: 400 `unsupported_output_format`) |
| `quality`, `background`, `input_fidelity`, `moderation`, `user` | Accepted and ignored |

The engine gets a new request built by the gateway: the fields above and the checked images as `image[]` files.
Nothing else reaches it: not a URL (vLLM-Omni would fetch its own `url` fields, string `mask_image` and
`reference_image` from inside your network), not a mask, a LoRA path or any other field.

The order of the checks: first the request's shape as it is read (`mask`, `file_id`, a URL of another scheme, a data:
URL that is not base64, a file under another name), then the model and the key's access to it. **A model that edits
nothing is 400 `edits_not_supported`** (saying to use `/v1/images/generations`) whether or not the request has images,
and none of its URLs is fetched. Only then are the images counted (`missing_image`, `too_many_input_images`), their
URLs fetched, each one checked, and the deployments' caps applied.

Edits share the image queue, *Timeout* and answer of [Images](#images). They are counted as images are, plus:

| Unit | How |
|---|---|
| `media_items` | The input images |
| `bytes_in` | Their size in bytes |

Nothing of an edit is kept: not the prompt, not the input images (no log line, no file, no row). **No content
filtering**: Forgeyard checks the request's shape, not what the images show or the prompt asks; an edit model changes
real photos realistically, so a deployment open to others needs a filter in front of it and its operator's rules.

The memory a deployment reserves counts the input images too: *Input images* x what each takes, once per request
(1.7.2: not again for each image made), and on stable-diffusion.cpp one VAE encode (on vLLM-Omni the encode reuses the
decode's memory). vLLM-Omni's edit pipelines resize each input to about a megapixel, stable-diffusion.cpp works on it at
the size it comes, so there *Largest input* raises the estimate with its square.

### Video

`POST /v1/videos` takes OpenAI's Videos request and answers at once with a **job**; the video is made on
one replica, which keeps it. Poll `GET /v1/videos/{id}` until `status` is `completed` or `failed`, then
fetch `GET /v1/videos/{id}/content`. One engine serves it (recipe `vllm-omni-video`, vLLM-Omni on
NVIDIA); local deployments only, never a cloud provider.

| Field | What the gateway does |
|---|---|
| `model` | The video model's name, as usual |
| `prompt` | Required, at most the deployment's *Longest prompt* (`max_prompt_chars`, 2,000). Longer: 400 `prompt_too_long` |
| `seconds` | A whole number of seconds, as a number or a string (`"5"`), 1 to the deployment's *Longest video* (`max_seconds`, 5); more: 400 `video_too_long`. Left out: *Default length* (`seconds`, 5). Frames are seconds x the frame rate, rounded to the counts the model makes (Wan: 4k + 1, so 5 s at 16 fps is 81 frames) |
| `size` | `WIDTHxHEIGHT`, or left out for *Default size* (the model's own: 832x480 for Wan2.1, 1280x704 for Wan2.2). Each side at most *Largest side* (`max_side`, 0 = the model's own long side), and no more pixels a frame than the default size scaled to that side; larger: 400 `video_too_large`. Sides are multiples of 16 (32 for Wan2.2-5B); else 400 `invalid_size` |
| `num_inference_steps` | Denoising steps, at most *Most steps* (`max_steps`, 50); more: 400 `too_many_steps`. Left out: *Default steps*, else the model's own |
| `negative_prompt`, `guidance_scale`, `seed` | Passed on |
| `input_reference` | The start image (1.5.5, image to video): a file in `multipart/form-data` (what OpenAI's SDK sends), or in JSON `{"image_url": "data:image/png;base64,…"}` or an `http(s)` URL that **the gateway fetches** (never the engine) under the rules of [media in chat](#images-audio-and-video-in-chat), only once the key is known to be allowed the model. `file_id`: 400 `file_id_not_supported`. One image only (two files: 400 `too_many_input_images`). It is checked as an edit's input images are: PNG, JPEG or WebP by its first bytes (400 `unsupported_image_format`), at most `MEDIA_FETCH_MAX_MB` (413 `media_too_large`), its size read from its header and never decoded (400 `invalid_image` when it cannot be read), no wider or taller than the deployment's *Largest start image* (`max_input_side`, 2,048; larger: 400 `input_image_too_large`). The engine scales it to the video's size |
| `image_reference`, `video_reference`, `audio_reference`, `input_references` (vLLM-Omni's) | Refused with 400 `input_reference_not_supported`: the engine would fetch those URLs itself or read videos and sound |
| `quality`, `user` | Accepted and ignored |

Nothing else reaches the engine: the gateway sends only the prompt, the model, the size, the frames,
the frame rate and the fields above, and the checked start image as the file `input_reference` (never a
URL, never vLLM-Omni's `lora`, `extra_params`, frame interpolation paths or other files). The size is always
sent: without one the engine would make the start image's size.

**Which models take a start image** (1.5.5) is read from the model's diffusers pipeline and shown in the
catalog (`video.image_input`):

| `image_input` | Models | A request |
|---|---|---|
| `optional` | Wan2.2-TI2V-5B (`WanPipeline` with `expand_timesteps`) | With or without `input_reference` |
| `required` | Image-to-video pipelines vLLM-Omni 0.32.0 runs: `WanImageToVideoPipeline` (Wan2.2-I2V-A14B), `SanaImageToVideoPipeline`, `HunyuanVideo15ImageToVideoPipeline` | Without one: 400 `input_reference_required` |
| `none` | Other text-to-video pipelines (Wan2.1-T2V-1.3B) | With one: 400 `input_reference_not_supported` |

What the model does comes first: once the key may use the model, a start image to a model that takes none is
refused before the image is checked or its URL fetched. A Wan2.2-TI2V-5B entry added before 1.5.5 takes start
images without being added again. Other
image-to-video and video-to-video pipelines cannot be added as video models. The memory estimate does not
change with a start image (Wan2.2-TI2V-5B puts it in place of the first latent frame, and its encode runs
before the denoiser); this is not yet measured.

**The job** has OpenAI's shape: `{"id", "object": "video", "model", "status", "progress", "created_at",
"completed_at", "expires_at", "size", "seconds", "quality", "remixed_from_video_id", "error"}`.

- `id` is Forgeyard's own (`video_` and 32 random hex digits), never the engine's. Another key's id
  answers 404 `video_not_found`, exactly as an id that does not exist.
- `status` is `queued`, `in_progress`, `completed` or `failed`. `progress` is what the engine reports:
  vLLM-Omni says 0 until the video is made, then 100.
- `seconds` is a string, as in OpenAI's API. `expires_at` is set once the job ends: the deployment's
  *Keep results* later.
- `error` (`{"code", "message"}`) once `failed`:

| `error.code` | Means |
|---|---|
| `generation_failed` | The engine failed the video; its message follows |
| `timed_out` | Not done within the deployment's *Longest job* (`timeout`); the gateway cancelled it on the replica |
| `replica_restarted` | The replica's engine restarted: its jobs (kept in its memory) went with it |
| `replica_gone` | The replica was stopped, placed again or deleted |
| `video_lost` | The replica no longer knows the job (its engine restarted) |

The prompt is not stored. A job's row stays a week after its result expired, then goes.

**Content.** `GET /v1/videos/{id}/content` streams the MP4 from the replica that made it, as
`video/mp4` with `Content-Disposition: inline`. `variant=thumbnail` and `variant=spritesheet` answer 400
`variant_not_supported` (the engine makes the video only). A job not made yet answers 409
`video_not_ready`, a failed one 409 `video_failed`, an expired one 410 `video_expired`, and one whose
replica restarted or was stopped since 410 `video_lost`.

**Deleting.** `DELETE /v1/videos/{id}` cancels a job at work on its replica, or deletes a finished
video there, and removes the job: `{"id", "object": "video.deleted", "deleted": true}`.

**Jobs at once.** A replica makes one video at a time; the others wait on it. The gateway sends a job
to the ready replica with the fewest jobs. A deployment takes at most *Jobs at once* (`queue`, 8)
waiting or being made, and of those *Jobs per key* (`jobs_per_key`, 2) from one key (or one person in
the Playground). One more gets 429 `queue_full` or `too_many_jobs` with `Retry-After` (from how long
its videos took lately). The key's requests per minute count each job asked for; polls, lists and
downloads do not.

**Expiry.** A result can be fetched for *Keep results* (`keep_minutes`, 1,440); then the server deletes it
on the replica. The engine also deletes its own files an hour after that (`VLLM_OMNI_SERVER_STORAGE__FILE_TTL`),
and keeps them inside the replica's container, so a stopped or restarted replica leaves none behind.

The deployment parameters (recipe `vllm-omni-video`):

| Parameter | Default | What it does |
|---|---|---|
| `default_size` (*Default size*) | `auto` | The size of requests that give none; `auto` is the model's own |
| `seconds` (*Default length*) | `5` | The length of requests that give none |
| `max_seconds` (*Longest video*) | `5` | Longer requests: 400. The memory estimate is sized for it |
| `max_side` (*Largest side*, Advanced) | `0` | The widest or tallest video, in pixels; 0 is the model's own |
| `fps` (*Frames per second*, Advanced) | `0` | 0 is the model's own (16 for Wan2.1, 24 for Wan2.2) |
| `steps`, `max_steps` (Advanced) | `0`, `50` | Default steps (0: the model's own) and the most a request may ask |
| `queue` (*Jobs at once*, Advanced) | `8` | Jobs waiting or being made on the deployment |
| `jobs_per_key` (*Jobs per key*, Advanced) | `2` | Of those, one key's or one person's |
| `keep_minutes` (*Keep results*, Advanced) | `1440` | How long a finished video can be fetched |
| `timeout` (*Longest job*, Advanced) | `3600` | Seconds from asking; a job still at work then is cancelled and failed |
| `max_prompt_chars` (*Longest prompt*, Advanced) | `2000` | Longer prompts: 400 |
| `max_input_side` (*Largest start image*, Advanced) | `2048` | Image to video (1.5.5): the widest or tallest start image, read from its header; larger: 400 |
| `offload` (*Offload to host memory*, Advanced) | `none` | `model`: only the component at work on the card (`--enable-cpu-offload`); slower |

What is counted, **once per job, when it ends** (in `GET /api/usage` and on **Usage**):

| Unit | How |
|---|---|
| requests | One per job. A finished one counts as answered; a failed one as an error and nothing else; one deleted while at work as 499 (not an error). A refused request (400, 404, 429) is counted when it is refused |
| `media_ms` | The video's length in milliseconds, as the engine reports it (else frames / frames per second) |
| `busy_ms` | From when the job was seen in progress until it was done, times the GPUs the deployment holds: GPU time |
| `media_items`, `bytes_in` | A start image (1.5.5): 1 and its bytes, counted when the job is accepted (the engine has it then), whatever becomes of the job, without counting another request |
| tokens | None |

The Playground's **Video** panel uses `/api/playground/videos` (`POST`, `GET`), `GET
/api/playground/videos/options?model=<model>`, `GET` and `DELETE /api/playground/videos/{id}` and `GET
/api/playground/videos/{id}/content`: the same rules, as the signed-in person (the options also say
`image_input` and `max_input_side` over the model's deployments, 1.5.5) (the session cookie and
the console's `X-Forgeyard: 1` header), for that person's own jobs, counted as console. The jobs are kept
in the server's database (table `video_jobs`, migration `0014`).

### Vision

`POST /v1/vision/detect`, `/v1/vision/segment`, `/v1/vision/depth` (1.4) and `/v1/vision/classify` (1.4.4,
image classification, task `image-classify`) take one image for a
vision model and answer JSON. They are Forgeyard's own API (the OpenAI SDK has none): any HTTP client
works. One engine serves them, Forgeyard's own vision server (recipe `vision`, the image
`forgeyard-vision` pinned by digest: the CUDA build on NVIDIA, the CPU build elsewhere), with the
model from the machine's model cache. Local deployments only, never a cloud provider.

The request is `multipart/form-data` with `model`, the image as a file field `image` and the options
as fields, or JSON with `model`, `image` (base64, or a `data:` URI) and the options. PNG, JPEG or WebP,
at most 20 MiB and 40 megapixels. The gateway checks that there is a model and an image, changes only
`model`, and passes the rest to the replica as it came; a model of another task answers 400
`wrong_endpoint` (the message names its endpoint).

| Endpoint | Options | Answer |
|---|---|---|
| `detect` | `threshold` (0 to 1; 0.5, for a zero-shot detector 0.3, OWL 0.1), `max_detections` (1 to 1,000, 100); `labels` (1.4.4): what a zero-shot detector is to find, a list of names or a comma-separated string, at most 32 of at most 64 characters | `detections`: `[{"label", "score", "box": [x0, y0, x1, y1]}]`, best first, in the image's pixels; a zero-shot detector's `label` is one of the names sent, as sent |
| `segment` | `points` (`[[x, y], …]`, at most 16) with `labels` (1 inside, 0 outside; all 1 when left out), or `box` (`[x0, y0, x1, y1]`); `multimask` (`true`: three candidate masks) | `masks`: `[{"score", "area", "box", "png"}]`, best first; each mask a 1-bit PNG of the image's size, base64 |
| `depth` | none | `depth_png` (a 16-bit grey PNG of the image's size, base64, nearer is brighter), `min`, `max`, `unit` (relative depth, not metres) |
| `classify` | `top_k` (1 to 1,000; 5, a zero-shot classifier all its labels); `labels` (zero-shot classifiers only, and required there: the labels to choose from, as for `detect`); `template` (zero-shot: `This is a photo of {}.`, one `{}` where the label goes, at most 200 characters) | `labels`: `[{"label", "score"}]`, best first; `multi_label` (`true`: each score stands alone, a sigmoid, as SigLIP's and multi-label classifiers'; `false`: the scores share 1) |

Every answer also has `model`, `width`, `height` (the image's) and `ms` (the model's time). The vision
server's errors (`{"error": {"message", "code"}}`) come back with their status: 400 `invalid_image`,
`invalid_option`, `missing_prompt` (segment without a point or a box), `labels_required` (a zero-shot
detector without `labels`), `labels_not_supported` (`labels` for a detector or classifier with fixed classes; 1.4.4 for both), 413
`image_too_large`.

**Zero-shot detectors (1.4.4, #142)** (Grounding DINO, MM-Grounding-DINO and LLMDet, OWL-ViT, OWLv2) find
what each request names instead of a fixed list of classes: the catalog marks them
*Finds what you name* (`vision.zero_shot`). Send plain names, `labels: ["cat", "remote control"]` (or a form
field `labels=cat, remote control`); repeats and empty names are dropped. The vision server asks each family
its own way (Grounding DINO one lower-case prompt, "cat. remote control.", and each box takes the name whose
words score it highest; OWL one query per name), so a name comes back as it was sent. Their scores run lower
than a fixed detector's: start at 0.3 (Grounding DINO) or 0.1 to 0.2 (OWLv2). They need a vision image from
1.4.4 on, which the built-in recipe runs (it pins `forgeyard-vision` 1.5.4rc1); on a custom recipe that names an
older one, deploying one answers 422 `vision_image_too_old` (a local build is taken as it is).

What is counted, per request that was answered (in `GET /api/usage` and on **Usage**):

| Unit | How |
|---|---|
| `images` | 1: the image looked at |
| `kilopixels` | Its width x height / 1,000, from the answer |
| `busy_ms` | The time the replica worked on it |
| tokens | None. A key's tokens per minute does not apply; its requests per minute and its model list do |

A replica works on one image at a time and keeps the others waiting in order; more throughput is more
replicas. Which models are vision models, and the licence rule, are under [Built-in recipes](#built-in-recipes).

### Embeddings

`POST /v1/embeddings` takes OpenAI's request: `input` is a text, a list of texts, or token ids, and every OpenAI
client works unchanged. Since 1.5.4 (#141) `input` may also hold **typed items** (Jina's shape), mixed with plain
strings in one list:

```json
{"model": "photos", "input": ["a red bicycle", {"text": "a cat on a sofa"},
                              {"image": "data:image/png;base64,iVBOR…"}, {"image": "https://example.com/cat.jpg"}]}
```

| Item | What |
|---|---|
| a string, or `{"text": "…"}` | A text. A `{"text"}` item is sent on as a plain string, so a request of texts only is an OpenAI request wherever it goes |
| `{"image": "…"}` | An image: a `data:image/…;base64,` URI, bare base64, or an `http(s)` URL that **the gateway fetches** (the engine never does) under the rules of [media in chat](#images-audio-and-video-in-chat): public addresses only unless `MEDIA_ALLOW_PRIVATE_HOSTS`, at most `MEDIA_FETCH_MAX_MB`, every redirect checked, and the answer must be an image. Other schemes are refused |

At most 2,048 items; each object has exactly one key. With the OpenAI Python SDK, send typed items with
`extra_body={"input": [...]}` (or `client.post`), since its `input` takes strings only. `encoding_format` (`float`,
`base64`) and `dimensions` (only the model's own size) are passed on.

Who takes what, from the deployment's catalog entry:

- **Images** need a model that embeds them: a CLIP-like model (CLIP, SigLIP, SigLIP 2, …) or DINOv2 on Forgeyard's
  transformers server (recipe `transformers`). At most the deployment's *Images per request* (`max_images`, 32), each
  at most 20 MiB and 40 megapixels.
- **Texts** need a model that embeds texts: an image-only model (DINOv2) refuses them, plain strings included.
  CLIP-like models cut texts to their length (CLIP 77 tokens, SigLIP 64) and say how many in
  `usage.truncated_inputs`: for documents, use a text embedding model.
- **A request with images never goes to a cloud provider**: no provider takes typed items, and another model's
  vectors would not match an index made with this one. On a route with a cloud tier, a request of texts only may
  still spill as before.

The answer is OpenAI's: `data[]` in the order of `input`, every vector L2-normalised (cosine similarity = dot
product); a CLIP-like model puts texts and images in one space, so a text finds images.

| Unit | How |
|---|---|
| tokens | `prompt_tokens` from the engine's answer (the texts). A key's tokens per minute applies |
| `images`, `kilopixels` | For a request with images: the images embedded and their width x height / 1,000, from the engine's answer |
| `busy_ms` | The time a transformers-server replica worked on the request |

### Text classification

`POST /v1/classify` (1.4.4) takes texts for a text classification model and answers in vLLM's shape. It is
Forgeyard's own API (the OpenAI SDK has none). The engine is vLLM's pooling runner (recipe `vllm-pooling`), or since
1.5.4 Forgeyard's transformers server (recipe `transformers`: DeBERTa, DistilBERT and NLI zero-shot models); the
gateway sends the request to the replica's `/classify`. Local deployments only, never a cloud provider.

| Field | What |
|---|---|
| `model` | The model's name |
| `input` | A text, or a list of 1 to 2,048 texts; none of them empty. Token ids are refused |
| `truncate_prompt_tokens` | Optional: cut each text to this many tokens (at least 1), or -1 for the model's maximum. Without it, a text longer than the deployment's context is refused by the engine |
| `use_activation` | Optional, `true` or `false`: `false` gives the raw scores (logits) instead of probabilities (fixed-label models only) |
| `labels` | Zero-shot models only (1.5.4): the labels to choose from, 1 to 32 names of 1 to 64 characters of plain text, each once (case does not matter): the probabilities follow their order |
| `multi_label` | Zero-shot, optional: `true` scores each label on its own (entailment against contradiction), so several can fit; `false` (the default) shares the probability among the labels |
| `hypothesis_template` | Zero-shot, optional: the sentence each label is put into, one line of at most 200 characters with one `{}` (default `"This text is about {}."`). For Chinese labels a Chinese template reads better, e.g. `"這段文字是關於{}。"` |

The gateway sends only these fields (any other is dropped); `messages` (vLLM's chat form) answers 400.
A zero-shot model (an NLI model, its catalog entry says `classify.zero_shot`) runs once per text and label: texts x
labels may be at most the deployment's *Zero-shot pairs per request* (`max_pairs`, 256). Sent to a model with fixed
labels, `labels` answers 400 `labels_not_supported`; a zero-shot model without them 400 `labels_required`;
`multi_label` or `hypothesis_template` without `labels` 400 `invalid_request`. An English-only zero-shot model does
badly on Chinese text: the catalog shows each model's languages. A
model of another kind answers 400 `wrong_endpoint` naming its endpoint (for a chat model, also how it
classifies with structured outputs).

The answer: `data` holds one entry per text, in order: `index`, `label` (the most likely), `probs` (every
label's probability, in the order of the model's `config.json`; a `multi_label_classification` model
scores each on its own, so they do not add up to 1) and `num_classes`; and `usage` with `prompt_tokens`.
The label names are on the catalog entry (`GET /api/models/<name>`, `classify.label_names`). A zero-shot answer's
`probs` follow the request's `labels`, which it echoes with `multi_label`.

| Unit | How |
|---|---|
| tokens | `prompt_tokens` from the engine's answer, as for embeddings (zero-shot: the tokens of every text and label pair). A key's tokens per minute applies |
| `busy_ms` | The time a transformers-server replica worked on the request (1.5.4) |

### Batch files

1.6.6 (#192): `/v1/files` takes the input files of OpenAI's Batch API, the way OpenAI does: one JSON request per line,
uploaded with `purpose=batch`. [Batches](#batches) (`/v1/batches`) run them.

```python
from openai import OpenAI

client = OpenAI(base_url="https://<server>:7860/v1", api_key="fyk_…")
f = client.files.create(file=open("requests.jsonl", "rb"), purpose="batch")
print(f.id, f.bytes, f.expires_at)
```

Each line of the file is one request:

```json
{"custom_id": "q-1", "method": "POST", "url": "/v1/chat/completions", "body": {"model": "chat", "messages": [{"role": "user", "content": "Hello"}]}}
```

**What is checked at upload.** Every line, as it arrives: it is JSON and an object; `custom_id` is a string of 1 to 512
characters, used once in the file; `method` is `POST`; `url` is `/v1/chat/completions`, `/v1/completions` or
`/v1/embeddings`; `body` is an object. Blank lines are skipped. The first problem answers 400 with its code and the
line number in `error.line` (lines count from 1, blank ones too), and nothing is kept. The model and the rest of each
body are checked when a batch is made from the file.

| Limit | Value |
|---|---|
| One file | 200 MiB (413 `file_too_large`) and 50,000 request lines (413 `too_many_lines`) |
| One line | `GATEWAY_MAX_BODY_MB`, the most one request may be (400 `line_too_large`) |
| Every batch file of the server together | `storage_gb`, 20 GiB by default (413 `storage_full`): input, output and error files not deleted |
| How long a file is kept | `retention_days`, 7 days by default (an admin sets 1 to 30). A client's `expires_after` (`{"anchor": "created_at", "seconds": 3600 to 2592000}`) is honoured when it is shorter |

`expires_at` is fixed when the file is made: a later change of the retention applies to new files. Expired files
answer 404 at once; their content is deleted within the hour. A file deleted with `DELETE /v1/files/{id}` loses its
content at once.

**Who sees a file.** Only the API key that uploaded it: another key's id answers 404 `file_not_found`, the same as an
id that never existed. The files of a key that was revoked stay until they expire, and nobody can read them. The file object is OpenAI's (`id` `file-…`, `object`, `bytes`, `created_at`, `expires_at`,
`filename`, `purpose`, `status` `processed`), so OpenAI's SDK works unchanged, `files.wait_for_processing()` included.
Uploads, lists, reads and deletes are not model requests: they leave no row in the [request log](#the-request-log),
except a refused one (its row names the endpoint `files` and the error code, never the file's content).

**At rest.** Batch files are prompt and answer content, the first that Forgeyard keeps on disk: under
`data/batches/` (in the server image, `/data/batches/`), mode 0600 in a folder of mode 0700, readable only by the
server's account. They are **not encrypted**: put the data directory on an encrypted disk (LUKS, an encrypted cloud
volume) if prompts must be protected at rest, and remember that backups of the data directory hold these files too.
They are never in the database.

**Settings** (admins): `GET /api/batches/settings` answers `retention_days`, `storage_gb`, `max_window_days` (the
longest completion window a batch may ask for, see [Batches](#batches)), `run_window` (when batch lines may start,
see [Batches](#batches)) and `used_bytes`; `PUT /api/batches/settings` with any of the four fields changes it (each
change is in the audit log as
`batch.settings_changed`, with the values before and after). Setup health warns when batch files take 80 % of
`storage_gb` (`batch-storage-high`) and reports an error at 100 % (`batch-storage-full`).

```bash
curl -X PUT https://<server>:7860/api/batches/settings -b cookies.txt -H 'Content-Type: application/json' \
  -H 'X-Forgeyard: 1' -d '{"retention_days": 3, "storage_gb": 50}'
```

### Batches

1.6.6 (#192): `/v1/batches` runs the requests of a [batch file](#batch-files) the way OpenAI's Batch API does, on the
slots your deployments have to spare. Results come back in an output file; you poll the batch until it is over.

```python
import json, time
from openai import OpenAI

client = OpenAI(base_url="https://<server>:7860/v1", api_key="fyk_…")
f = client.files.create(file=open("requests.jsonl", "rb"), purpose="batch")
b = client.batches.create(input_file_id=f.id, endpoint="/v1/chat/completions", completion_window="24h")
while (b := client.batches.retrieve(b.id)).status not in ("completed", "failed", "expired", "cancelled"):
    time.sleep(30)
for line in client.files.content(b.output_file_id).text.splitlines():
    r = json.loads(line)
    print(r["custom_id"], r["response"]["status_code"])
```

**Creating a batch.** `endpoint` is `/v1/chat/completions`, `/v1/completions` or `/v1/embeddings`;
`input_file_id` is a file this key uploaded with `purpose=batch` (404 `file_not_found` otherwise, as `/v1/files`
answers); `completion_window` is `"24h"`, or a longer `<n>h` or `<n>d` up to the admin's `max_window_days` (7 days by
default, 1 to 30); `metadata` holds at most 16 pairs of strings (keys up to 64 characters, values up to 512).
`output_expires_after` (`{"anchor": "created_at", "seconds": 3600 to 2592000}`) sets how long the batch's output and
error files are kept after each is made; the server's `retention_days` still caps it (as for an upload's
`expires_after`), and without it they keep `retention_days`. A key has at most **10 batches that are not over** (429
`too_many_active_batches`). The answer is the batch, `validating`.

**Validation** reads every line: its `url` is the batch's endpoint; every line names the same `model`; that model is
one the key may call at that endpoint and one a deployment of this server serves (a model only cloud providers serve
fails with `no_local_target`) and that can take batch lines (a model whose deployments all answer one request at a time, a concurrency of 1, fails
with `no_batch_slots`: the reserve keeps that slot for live requests, so no line would ever start; `batch_max_inflight`
0 only pauses batches there);
no line asks for `stream: true`; lines carry text only (no images, audio or files in
chat, only strings or token ids to embed: the engine never gets a URL to fetch). A batch with problems ends `failed`,
with the first 100 in `errors` (`code`, `message`, `param`, `line`); otherwise it is `in_progress`.

**States.** `validating` → `in_progress` → `finalizing` → `completed`. `failed`: validation found problems. `expired`:
the window ended first; lines in flight finish and are kept, the rest are listed in the error file with
`batch_expired`. `cancelling` → `cancelled`: after `POST /v1/batches/{id}/cancel`; no new line starts, lines in
flight finish and are kept, the rest get `batch_cancelled`. A cancel of a batch that is over answers 409
`batch_not_cancellable`. When the API key is revoked or expires, or its person is disabled, the server cancels its
batches within seconds: the rest of the lines get the key's code (`revoked_api_key`, …) and `errors` says why.

**Results.** The output file has one line per request that got an answer from the engine, whatever its status:

```json
{"id": "batch_req_…", "custom_id": "q-1", "response": {"status_code": 200, "request_id": "01J…", "body": {…}}, "error": null}
```

The error file has the lines with no answer: Forgeyard's own code in `error` (`upstream_error`, `upstream_timeout`,
`replica_refused_key`, `batch_expired`, `batch_cancelled`, `model_not_found` when the model was removed meanwhile,
…) and `response: null`. Lines are in the order they finished, not the input's: match them by `custom_id`. Both
files are files of purpose `batch_output` that belong to the batch's key, count in `storage_gb` and expire
`retention_days` after the batch ended; their ids are set before the batch says it is over.
`request_counts.completed` counts the answers with a 2xx status, `failed` the other answers and the lines in the error
file that were tried; lines that never ran count in neither. `usage` adds up the tokens the engine reported.

**Sharing a deployment with live requests.** Batch lines use spare slots only. On each replica, a quarter of its
*Concurrent requests* (`concurrency`), at least 1, is kept for live requests: a batch line starts only while live and
batch requests in flight there are fewer than `concurrency` less that reserve.

| `concurrency` | Batch lines at most, per replica |
|---|---|
| 1 (image engines, a deployment without the setting) | 0: batches do not run there |
| 2 (llama.cpp's default) | 1 |
| 4 (vLLM's default) | 3 |
| 32 (vLLM pooling, embeddings) | 24 |

A batch line also starts only while no live request waits for a slot on that tier (or for the model to wake). Batch
lines never go to a cloud provider, or to a server of yours registered as a provider: only to the route's
deployments, in any tier. Batch lines do not count as autoscaling load; they do count as use, so a deployment does
not fall asleep under a batch.

**Backing off.** When a live request has to wait on a tier (in the gateway's line for a free slot, or sent to a
replica whose slots are all taken, so it waits in the engine's own queue), the **batch share** of the tier's
deployments halves: a deployment with 3 batch slots runs at most 1 batch line. While live requests keep waiting it
halves again at most every 10 seconds; each 10 seconds without a live wait gives one slot back, until the share is
whole. Lines in flight are never stopped: the share only holds back new ones.

**`batch_max_inflight`** (a deployment parameter, 0 to 1,024; changing it restarts nothing) caps the batch lines in
flight on the whole deployment below what the reserve leaves; 0 runs no batch line there. Left out: the reserve's
share. Set it with the deployment's other parameters, for example
`PATCH /api/deployments/{id}` with `{"params": {"batch_max_inflight": 2}}`; `null` removes it.

**Fair turns.** API keys take the spare slots in turn, one line each, so one key's 50,000 lines do not hold back
another key's 100. A key's own batches go oldest first (an extension's `batch_order` may change that order).

**Asleep deployments.** A batch with a line to start whose model has no running replica wakes its asleep deployment,
as a live request does (the deployment's event says "Woken by batch batch_…"). It does so **once** at its first line,
and with a [run window](#batches), **once more at each opening of the window**: a deployment that fell asleep while
the window was closed (longer than its `idle_minutes`) is woken when the window opens again, instead of the batch
waiting until it expires. Within one opening it wakes the deployment once; afterwards the deployment follows its
normal sleep rules. The time of the last wake is kept in memory, so after a server restart a batch may wake its
deployment once more in the current opening. A stopped deployment is never started by a batch.

**Run window.** An admin may let batch lines start only between two times of day, server-wide:

```bash
curl -X PUT https://<server>:7860/api/batches/settings -b cookies.txt -H 'Content-Type: application/json' \
  -H 'X-Forgeyard: 1' -d '{"run_window": {"start": "20:00", "end": "08:00", "tz": "Asia/Taipei"}}'
```

`start` is in the window and `end` is not; an `end` before the `start` runs over midnight. The times are read on the
clock of `tz`, an IANA time zone name (UTC when left out), not on the server's own time zone setting, so the window
does not move when the server's container runs in UTC. `{"run_window": null}` removes it (batch lines start at any
time, the default). Outside the window no new line starts; lines in flight finish. A batch's `completion_window` still
counts outside the run window: a batch that does not fit expires as usual, with what it finished.

**Progress.** The server keeps each running batch's rate (lines finished per minute over the last 5 minutes) and the
end that rate gives for the lines left, for the console's Batches page. OpenAI's batch object has no field for it, so
`/v1/batches` does not show it: the object stays exactly OpenAI's.

**The Batches page through the API** (1.6.6). The console's **Batches** page reads these, with the session cookie as
the other console APIs. Who sees which batches is as on the [request log](#the-request-log-through-the-api): your own
(your personal keys' batches), everyone's for admins with `everyone=true`, a team's (its keys' batches) for admins and
the team's managers with `team=<name>` (403 `not_team_manager` for a member, 404 `team_not_found` otherwise).

| Call | What it does |
|---|---|
| `GET /api/batches` | Batches newest first: each is OpenAI's batch object plus `key` (`id`, `name`, `prefix`), `user`, `team`, `progress` (`lines_per_minute`, `estimated_end_at`; `null` unless it runs on this server now) and `mine`, and `waiting_for_window` (true while the batch is `validating` or `in_progress` and the run window is closed), `window_opens_at` (when it next opens, Unix seconds) and `window_tz` (the window's time zone; both `null` unless waiting). `limit` (50 by default, at most 200) and `before` (the last row's `row_id`; the answer's `next_before` is the next page's) |
| `GET /api/batches/{id}` | One batch among those you may open (your own, the teams you manage, everyone's for admins), with `output_file` and `error_file` (`id`, `bytes`, `lines`, `expires_at`, `kept`); 404 `batch_not_found` otherwise, whether it never existed or is someone else's |
| `POST /api/batches/{id}/cancel` | The same batches: no new line starts, lines in flight finish, then `cancelled`; 409 `batch_not_cancellable` once it is over. Audited as `batch.cancelled` |
| `GET /api/batches/{id}/output`, `GET /api/batches/{id}/errors` | The result files, as JSONL. **Only for the person whose personal key made the batch**: they hold prompts and answers, so an admin or a team's manager who may see the batch gets 403 `not_batch_owner`. A team key's results are read with that key (`GET /v1/files/{id}/content`). 404 `batch_file_not_found`: not made yet, or no longer kept |

The request log takes `batch=<batch id>` to list a batch's lines, and the Usage chart splits by source
(`GET /api/usage/series?split=source`: `api`, `batch` and `console`).

**Usage and limits.** Each line that ran is a request in Usage and in the [request log](#the-request-log) with
source `batch` (its key, its key's team, `batch_id`; the row's `request_id` is the output line's
`response.request_id`) and in `/metrics` (`source="batch"`). Batch lines are not counted against the key's requests
or tokens per minute. They are counted in usage and in team token quotas: when a quota refuses the key, the batch waits
(its lines are not failed) and tries again every 30 seconds until the quota allows it or the window ends. Budgets do
not apply: batch lines never reach a cloud provider.

**A restart.** The batch's state and its output and error files are on disk, each line written as it finishes. After
a restart, batches that were in progress go on: a line that was cut off mid-write is dropped, and the lines in flight
when the server stopped run again. **Each line runs at least once**: one in flight at a stop may have run twice; its
output line is written once.

### Anthropic's Messages API

`POST /v1/messages` and `POST /v1/messages/count_tokens` (1.6.7) take Anthropic's Messages request for a chat model
(a route at `/v1/chat/completions`) and pass it to a local replica, which answers it itself (vLLM 0.35 and llama.cpp
1.0.0 both serve these paths), or to an Anthropic provider's own Messages API. The body goes as you sent it with only
`model` replaced, and the answer or stream comes back as the engine or Anthropic sends it. The how-to [Use the Anthropic Messages API](how-to.md#use-the-anthropic-messages-api)
shows the Anthropic Python SDK.

- **The key:** `x-api-key: fyk_…` (what Anthropic's SDKs send) or `Authorization: Bearer fyk_…`. `x-api-key` is
  taken on these two paths only. Your key never leaves Forgeyard. A local replica gets none of your headers.
- **As for a chat request:** the key's model list and cloud setting, requests and tokens per minute (`max_tokens`
  counts), the line for a busy deployment, waking a sleeping one, balancing over the replicas, spilling between local
  tiers, and **Spill a long prompt** (the estimate counts `messages`, `system` and `max_tokens`).
- **Providers: Anthropic only.** A provider of kind **Anthropic** gets the request at its own `/v1/messages` (not
  the OpenAI compatibility endpoint that chat requests use), so prompt caching, thinking and `document` blocks work
  as Anthropic documents them. It is sent with the provider's key as `x-api-key`, your `anthropic-version` (or
  `2023-06-01` when you send none) and your `anthropic-beta` (added to the provider's own extra `anthropic-beta`
  header, if it has one); nothing else of yours. The body goes as you sent it: only `model` is replaced and the
  provider model's own drop list left out (named in `X-Forgeyard-Dropped-Params`); engine parameters are not removed,
  since `top_k` is Anthropic's own. The same rules as a chat request to a provider apply: the key's cloud setting
  (**Local only**: never; **Local first, cloud when busy**: only after a local tier; **Local first, plus cloud models**: also models only providers serve),
  `X-Forgeyard-Local-Only`, **Local only** routes, the order of the tiers and spilling between them, budgets,
  cooldowns, and no images to providers (a request with an `image` block keeps to local deployments; 400
  `media_local_only` for a model only providers serve). Other kinds of provider (OpenAI, Azure, Gemini, OpenRouter,
  OpenAI-compatible servers, also inside your network) are skipped: a model only they serve answers 400
  `endpoint_local_only`, and a fallback key's request never spills to them.
- **Tools:** a request with `tools` (and `tool_choice` other than `{"type": "none"}`) goes only to deployments that
  call tools, as at `/v1/chat/completions`; with none, 400 `tools_not_supported`. `count_tokens` too, since vLLM
  checks tools there as well.
- **Images:** `image` blocks, also inside a `tool_result`, follow the [media rules](#images-audio-and-video-in-chat):
  only deployments that take that many images get the request (400 `media_not_supported`, `too_many_media_items`
  otherwise). A `base64` source goes as sent (its `media_type` must be an image type); a `url` source is fetched by
  the gateway, never by the engine, and sent as a `data:` URI in the same source. Any other source is 400
  `invalid_content_part`. Each engine decides what else it takes: vLLM 0.35 refuses `document` blocks.
- **Usage:** a plain answer's `usage`; a stream's input tokens from `message_start` and output tokens from
  `message_delta`. `cache_read_input_tokens` counts as cached prompt tokens. From Anthropic, the prompt is
  `input_tokens` plus `cache_read_input_tokens` plus `cache_creation_input_tokens`, and the cost uses the model's input,
  cache-read, cache-write and output prices (computed, not an estimate: the Messages API reports the cache, the
  compatibility endpoint does not). `count_tokens` is logged and counted as one request with 0 tokens; at Anthropic it
  is free, so it reserves no budget and costs 0. The [request log](#the-request-log) names the endpoint `messages` or
  `messages/count_tokens`.
- **Errors** have Anthropic's shape, with Forgeyard's `code` (and `param`, when there is one) inside `error`:

  ```json
  {"type": "error", "error": {"type": "not_found_error", "message": "The model 'x' does not exist. GET /v1/models lists yours.", "code": "model_not_found", "param": "model"}}
  ```

  `error.type` follows the status: 400 `invalid_request_error`, 401 `authentication_error`, 402 `billing_error`,
  403 `permission_error`, 404 `not_found_error`, 413 `request_too_large`, 429 `rate_limit_error`, 504
  `timeout_error`, any other of 500 and above `api_error`. `code` is one of the [error codes](#errors). An engine's
  error in OpenAI's shape (llama.cpp's) is rewritten the same way; vLLM's is already in this shape. A stream that
  breaks off ends with an `event: error` whose `code` is `upstream_stream_broken`.
- **Not offered:** Message Batches (`/v1/messages/batches`) and any other path under `/v1/messages/` (404
  `unknown_endpoint`); these endpoints in a [batch](#batches) (400 `invalid_endpoint`, `invalid_url`); the
  Playground.

### OpenAI's Responses API

`POST /v1/responses` (1.6.7) takes OpenAI's Responses request for a chat model (a route at `/v1/chat/completions`)
and passes it to a local replica, which answers it itself (vLLM 0.35 serves the path, and llama.cpp 1.0.0 turns it
into a chat completion inside the engine), or to an OpenAI or Azure OpenAI provider's own Responses API. The body goes
as you sent it with only `model` replaced and `store` set to `false`, and the answer or stream comes back as the engine
or provider sends it. Errors have OpenAI's shape, as on
`/v1/chat/completions`. The how-to [Use the Responses API](how-to.md#use-the-responses-api) shows the OpenAI Python
SDK.

- **Stateless.** Forgeyard keeps no response and no conversation, so a client sends the whole conversation as
  `input` each time: its earlier messages, the model's output items, function calls and their outputs (what OpenAI
  calls replayed input, and what Codex does over HTTP). Refused with 400 `response_state_not_supported`, naming the
  field: `previous_response_id`, `conversation`, `background: true` (a response fetched later) and an `item_reference`
  in `input`. `store` is accepted and ignored: the engine or provider always gets `store: false`, so it keeps nothing either
  (OpenAI and Azure keep a stored response for 30 days by default).
  Retrieving, deleting or cancelling a response and listing its input items (`GET`/`DELETE /v1/responses/{id}`,
  `POST /v1/responses/{id}/cancel`, `GET /v1/responses/{id}/input_items`) answer 404 `response_not_stored`; any
  other path under `/v1/responses/` (such as `input_tokens`) is 404 `unknown_endpoint`. The `id` of an answer is the
  engine's and names nothing Forgeyard can find again.
- **As for a chat request:** the key's model list, requests and tokens per minute (`max_output_tokens` counts as
  `max_tokens` does), the line for a busy deployment, waking a sleeping one, balancing over the replicas, spilling
  between local tiers, and **Spill a long prompt** (the estimate counts `input`, `instructions` and
  `max_output_tokens`).
- **Providers:** only those of kind **OpenAI** and **Azure OpenAI** take it, at their own `{base URL}/responses`
  (Azure's v1 API: `https://<resource>.openai.azure.com/openai/v1/responses`, no `api-version`). The body loses what
  a chat request to that provider loses: the engine-only parameters (`top_k`, `min_p`, … named in
  `X-Forgeyard-Dropped-Params`) and the provider model's drop list; the provider's key goes as the kind sends it
  (OpenAI `Authorization: Bearer`, Azure `api-key`), never your Forgeyard key. The rules of a chat request to a
  provider apply: the key's cloud setting (`off`, `fallback` after a local tier, `on`),
  `X-Forgeyard-Local-Only` and local-only routes, no images or files to providers (400 `media_local_only` for a model
  only providers serve), budgets, cooldowns and spilling between tiers. Providers of other kinds (Anthropic, Gemini,
  OpenRouter, another OpenAI-compatible server) are skipped: a key's **Local first, cloud when busy** (`fallback`) never spills to
  them for this endpoint, a provider inside your network of another kind does not count as a local tier for it, and a model only
  they serve answers 400 `endpoint_local_only`; use `/v1/chat/completions` for it.
- **Tools:** `function` tools only. Built-in tools (`web_search`, `file_search`, `code_interpreter`,
  `computer_use_preview`, `image_generation`, `mcp`, `local_shell` and any other type) run at OpenAI, and no local
  engine runs them: vLLM opens no tool session without a tool server and llama.cpp drops them without a word, so the
  gateway answers 400 `tool_type_not_supported` naming the type. They are refused for OpenAI and Azure providers too:
  there they would run at the provider and be billed apart from tokens, which Forgeyard's budgets do not count. A request with function tools (and `tool_choice`
  other than `"none"`) goes only to deployments that call tools, as at `/v1/chat/completions`; with none, 400
  `tools_not_supported`. The model's call comes back as a `function_call` output item; your program runs it and
  sends the result as a `function_call_output` item in the next request's `input`.
- **Images and files:** `input_image` parts, in a message's `content` and in a `function_call_output`'s `output`,
  follow the [media rules](#images-audio-and-video-in-chat): only deployments that take that many images get the
  request (400 `media_not_supported`, `too_many_media_items` otherwise). An `image_url` that is a `data:` URI goes as
  sent; an http(s) URL is fetched by the gateway, never by the engine, and sent as a `data:` URI in the same part.
  An `input_file` goes only to deployments that take files, and only with its content as a base64 `data:` URI in
  `file_data`. A `file_id`, a `file_url` and any other part type are 400 (`invalid_content_part`,
  `invalid_media_data`). llama.cpp 1.0.0 answers 400 to every `input_file`.
- **Usage:** a plain answer's `usage`; a stream's from the `response` of its `response.completed` event (or
  `response.incomplete`, `response.failed`). `input_tokens` is the whole prompt; `input_tokens_details.cached_tokens`
  counts as cached prompt tokens and `output_tokens_details.reasoning_tokens` as reasoning tokens (llama.cpp reports
  no reasoning tokens). At a provider the cost is the uncached input at the model's input price, the cached input at
  its cache-read price and the output (reasoning included) at its output price. The [request log](#the-request-log)
  names the endpoint `responses`, and the provider model as the target.
- **Streams** pass through event by event (`event:` and `data:` lines unchanged). A stream that breaks off ends with
  an `error` event (`code` `upstream_stream_broken`) and a `response.failed` event for the same response id, with
  `sequence_number`s after the last one passed.
- **Not offered:** this endpoint in a [batch](#batches) (400 `invalid_endpoint`, `invalid_url`), the Playground,
  WebSocket mode.

### Headers

| Header | Direction | Value |
|---|---|---|
| `Authorization` | request | `Bearer fyk_…`: your API key |
| `x-api-key` | request | 1.6.7, on `/v1/messages` and `/v1/messages/count_tokens` only: `fyk_…`, your API key, as Anthropic's SDKs send it (`Authorization` wins when both are there) |
| `X-Forgeyard-Local-Only` | request | `1` (or `true`, `yes`, `on`): no cloud provider for this request. It never widens what the key may do |
| `X-Forgeyard-Target` | answer | Who answered: `local:<deployment>#<replica>` or `provider:<provider>/<model>`. Never a key |
| `X-Forgeyard-Replica` | answer | For a local answer: `<model>#<replica>` |
| `X-Forgeyard-Spilled` | answer | Why the request left the first tier: `unavailable`, `busy`, `refused`, `too_long` or `budget`. Missing when the first tier answered |
| `X-Forgeyard-Voice` | answer | Text to speech: the voice the gateway chose because the request named none, or an OpenAI voice the model does not have; `default` when the model has only its own voice |
| `X-Forgeyard-Dropped-Params` | answer | The request parameters Forgeyard left out on the way to the provider that answered (engine-only ones such as `top_k`, `chat_template_kwargs`; a model's own drop list), comma-separated. Also on that provider's error. Missing when nothing was left out ([structured output](cloud-providers.md#when-a-request-spills) is never left out: such a request skips that provider) |
| `X-Forgeyard-Forwarded` | request | 1.8.1: only between servers that share a database (enterprise edition), on a request forwarded to the server that holds an agent's tunnel, with `X-Forgeyard-Forwarded-At`, `-Nonce`, `-Timeout` and `-Signature`. Removed from every client request: sending them changes nothing |
| `X-Forgeyard-Kept-Local` | answer | 1.7.0: an extension (the enterprise edition's personal-data policy) kept this request inside your network: no provider outside it was tried. Its value is the extension's code; `pii_filter_unavailable` when the extension's check could not run. Missing otherwise |
| `X-Forgeyard-Budget-Exhausted` | answer | The budgets that kept the request from a cloud provider, comma-separated: `key`, `person`, `team` (1.6.1) or `provider:<name>`. Also on a successful answer that another target served |
| `X-Request-Id` | answer | 1.6.3: every answer of `/v1` (and of the Playground), errors included: 26 characters (a ULID: the first 10 the time, so ids sort by time). Quote it to an admin, who finds the request in the [request log](#the-request-log). A client's own `X-Request-Id` is not read |
| `Retry-After` | answer | Seconds to wait, on 429 `rate_limit_exceeded`, on 429 `provider_rate_limited` when the provider said, on 503 `local_busy` (1), and on a replica's or provider's own 429 or 503 passed on as it was |

### Errors

Errors have OpenAI's shape, so every OpenAI client library reads them (on `/v1/messages` and
`/v1/messages/count_tokens`, Anthropic's shape with the same `code`: see [Anthropic's Messages API](#anthropics-messages-api)):

```json
{"error": {"message": "This API key was revoked.", "type": "authentication_error", "param": null, "code": "revoked_api_key"}}
```

`type` follows the status (`invalid_request_error`, `authentication_error`, `insufficient_quota`,
`permission_error`, `rate_limit_error`, `upstream_error`, `service_unavailable`). Handle errors by
`code`:

| Status | `code` | Means | What to do |
|---|---|---|---|
| 400 | `invalid_json` | The body is not JSON | Send JSON |
| 400 | `invalid_request` | No `model`, a body that is not an object, or audio not sent as `multipart/form-data`; for speech, no `input`, a `speed` outside 0.25 to 4, another `stream_format`, or `GET /v1/audio/voices` without `model` | Fix the request |
| 400 | `wrong_endpoint` | The model is served at another endpoint; the message names it | Use that endpoint |
| 400 | `context_length_exceeded` | Only on a route with **Spill a prompt that is too long**: the prompt does not fit the local context, and nothing else could take it | Shorten the prompt or lower `max_tokens` |
| 400 | `invalid_content_part` | A content part that is not an object with a `type`, a type the gateway does not take (`*_embeds`, unknown ones), or a media part without its URL | Use the parts listed under [Images, audio and video in chat](#images-audio-and-video-in-chat) |
| 400 | `invalid_media_data` | A `data:` URI that is not base64, or not of the part's kind (an image part with `data:text/plain`), or a `file` part without a `data:` URI; an embeddings image item that is neither base64, a `data:` URI nor a URL (1.5.4) | Send `data:<type>;base64,…` |
| 400 | `media_url_refused` | A media URL with another scheme than http(s) or `data:` (`file://`…), credentials, or a host that resolves to a private, loopback, link-local or metadata address, also after a redirect; a URL in `input_audio.data` | Send a public URL or a `data:` URI |
| 400 | `media_fetch_failed` | The gateway could not fetch a media URL: no answer, a status other than 200, more than 3 redirects, more than 20 seconds, or not of the part's kind | Check the URL, or send the file as a `data:` URI |
| 400 | `media_not_supported` | The model does not take that medium (images to a text model, video while *Videos per request* is 0); the message says what it takes | Use a model that takes it, or enable video on the deployment |
| 400 | `too_many_media_items` | More images (or audio clips, or videos) than the deployment's *Images per request* or *Videos per request* | Send fewer, or raise the parameter |
| 400 | `file_input_not_supported` | A `file` part (PDF) to a model whose recipe does not take files; the gateway does not convert files | Send the pages as images, or the text |
| 400 | `media_local_only` | A request with media to a model served only by providers | Use a local model |
| 400 | `input_too_long` | Text to speech: `input` is longer than the deployment's *Longest input* | Split the text, or raise `max_input_chars` |
| 400 | `unsupported_response_format` | Text to speech: a `response_format` that is not OpenAI's, or that the engine does not make; the message lists what it makes | Ask for one of those |
| 400 | `stream_format_not_supported` | Text to speech: `stream_format` the engine does not offer (`sse` on llama.cpp or speaches) | Leave it out, or use `audio` |
| 400 | `language_not_supported` | Text to speech: Chinese, Japanese or Korean text to speaches, which deletes those characters | Use a Qwen3-TTS deployment |
| 400 | `voice_cloning_not_supported` | Text to speech: a reference recording, a voice given as audio or a link, `task_type: "Base"`, or uploading a voice. Not in 1.3 | Use one of the model's voices |
| 400 | `response_format_not_supported` | Images: `response_format: url`. Images come back as base64 only | Leave it out, or ask for `b64_json` |
| 400 | `streaming_not_supported` | Images and vision: `stream: true` | Leave it out |
| 400 | `missing_image` | Vision: no file field `image`, or JSON without `image`. Image edits (1.5.5): no input image | Send the image |
| 400 | `generation_not_supported` | Images (1.5.5): the model only edits images (Qwen-Image-Edit) | Send the image with the prompt to `/v1/images/edits` |
| 400 | `edits_not_supported` | Image edits (1.5.5): the model makes images from text and edits none | Use `/v1/images/generations`, or a model that edits |
| 400 | `mask_not_supported` | Image edits (1.5.5): a `mask` | Leave it out and say the change in the prompt |
| 400 | `file_id_not_supported` | Image edits (1.5.5): an `images` entry with `file_id`. Videos (1.5.5): `input_reference` with `file_id` | Send the image as `image_url` or a file |
| 400 | `too_many_input_images` | Image edits (1.5.5): more input images than the deployment's *Input images* (or than 16). Videos (1.5.5): more than one `input_reference` file | Send fewer, or raise `max_input_images` |
| 400 | `input_image_too_large` | Image edits (1.5.5): an input wider or taller than the deployment's *Largest input*. Videos (1.5.5): a start image over *Largest start image* | Scale it down, or raise `max_input_side` |
| 400 | `unsupported_image_format` | Image edits and video start images (1.5.5): an image that is not PNG, JPEG or WebP (a HEIC photo, a GIF) | Convert it |
| 400 | `invalid_image` | Image edits and video start images (1.5.5): an image whose header does not say its size, or a data: URL that is not base64 | Send the file again |
| 400 | `labels_required` | Vision (1.4.4): a zero-shot detector was not told what to find, or a zero-shot classifier not given its labels; text classification (1.5.4): a zero-shot model without `labels` | Send `labels` |
| 400 | `labels_not_supported` | Vision (1.4.4): `labels` for a detector or classifier with fixed classes; text classification (1.5.4): `labels` for a model with fixed labels | Leave `labels` out, or use a zero-shot model |
| 400 | `too_many_pairs` | Text classification (1.5.4): texts x `labels` over the zero-shot deployment's *Zero-shot pairs per request* | Send fewer texts or labels, or raise `max_pairs` |
| 400 | `images_not_supported` | Embeddings (1.5.4): `{"image"}` items for a model that embeds texts only, or served by providers only | Use a CLIP-like model or DINOv2 on the transformers server |
| 400 | `text_not_supported` | Embeddings (1.5.4): texts for an image-only model (DINOv2) | Send images, or use a CLIP-like model |
| 400 | `too_many_images` | Images: `n` over the deployment's *Images per request*. Embeddings (1.5.4): more `{"image"}` items than the deployment's *Images per request* | Ask for fewer, or raise `max_images` |
| 400 | `image_too_large` | Images: a side over the deployment's *Largest side* | Ask for a smaller size, or raise `max_side` |
| 400 | `invalid_size` | Images: `size` is not `WIDTHxHEIGHT` (each side 64 to 8,192), or a side is not a multiple of what the model takes (16 or 64; the message says). Videos: the same, each side 64 to 2,048, multiples of 16 or 32 | Use a size like the one the message suggests |
| 400 | `unsupported_output_format` | Images: an `output_format` other than png, jpeg or webp, or one the engine does not make | Ask for png |
| 400 | `too_many_steps` | Images and videos: `num_inference_steps` over the deployment's *Most steps* | Ask for fewer, or raise `max_steps` |
| 400 | `prompt_too_long` | Images and videos: `prompt` or `negative_prompt` longer than the deployment's *Longest prompt* | Shorten it, or raise `max_prompt_chars` |
| 400 | `video_too_long` | Videos: `seconds` over the deployment's *Longest video* | Ask for fewer seconds, or raise `max_seconds` |
| 400 | `video_too_large` | Videos: a side over *Largest side*, or more pixels a frame than the default size scaled to it | Ask for a smaller size, or raise `max_side` |
| 400 | `input_reference_not_supported` | Videos: `input_reference` for a model that makes videos from text only (1.5.5), or `image_reference`, `video_reference`, `audio_reference`, `input_references` (never taken) | Leave it out, or send the start image as `input_reference` to a model that takes one |
| 400 | `input_reference_required` | Videos (1.5.5): no `input_reference` for an image-to-video model | Send the start image |
| 400 | `variant_not_supported` | Videos: `variant=thumbnail` or `spritesheet`; the engine makes the video only | Ask for `variant=video` |
| 4xx/5xx | `engine_error` | Images and videos: the engine refused or failed the request; its status and message are passed on | Read the message; an out-of-memory error means a smaller size or fewer images |
| 400 | `tools_not_supported` | A chat request with `tools` (and `tool_choice` not `"none"`) for a model whose every target is a deployment that cannot call tools: a vLLM model of a family with no tool-call parser (Gemma 3). The message names the model and its deployment. Nothing reaches the engine (1.6.7) | Send the request without `tools`, add a target that calls tools to the route, or give the deployment a parser in its extra engine arguments |
| 400 | `structured_output_not_supported` | The request asks for structured output (`response_format` JSON, `structured_outputs`, `guided_*`, `grammar`, `json_schema`, a strict tool) and every provider that serves the model would drop or ignore it. The message names them and the parameter | Leave the parameter out, or use a target that takes it (an OpenAI-compatible server, a local deployment) |
| 400 | `cloud_only_model` | Only a cloud provider serves the model, but the request has `X-Forgeyard-Local-Only` or the route is **Local only** | Drop the header, or use a local model |
| 400 | `endpoint_local_only` | `/v1/messages` or `/v1/messages/count_tokens` (1.6.7) for a model that only providers other than Anthropic serve: these endpoints reach local deployments and Anthropic providers only. `/v1/responses` (1.6.7) for a model that only providers other than OpenAI and Azure OpenAI serve: it reaches local deployments and those providers only | Use `/v1/chat/completions` for this model, or add a deployment (or, for Messages, an Anthropic model; for Responses, an OpenAI or Azure OpenAI model) to its route |
| 400 | `response_state_not_supported` | `/v1/responses` (1.6.7) with `previous_response_id`, `conversation`, `background: true` or an `item_reference` input item: each needs a stored response, and Forgeyard stores none. `param` names the field | Send the whole conversation as `input` (earlier output items, function calls and outputs included); stream instead of `background` |
| 400 | `tool_type_not_supported` | `/v1/responses` (1.6.7) with a built-in tool (`web_search`, `file_search`, `code_interpreter`, `mcp`, …): no local engine runs them, and Forgeyard does not send them to providers either. The message names the types | Send `function` tools only, and run the tool in your program |
| 400 | `unsupported_purpose` | Files (1.6.6): a `purpose` other than `batch` | Upload Batch API input files with `purpose=batch` |
| 400 | `invalid_json_line` | Files (1.6.6): a line that is not JSON, or not an object; `error.line` names it | Write one JSON object per line |
| 400 | `invalid_custom_id` | Files (1.6.6): a line without `custom_id`, or one that is not a string of 1 to 512 characters | Give every line its own `custom_id` |
| 400 | `duplicate_custom_id` | Files (1.6.6): a `custom_id` used on an earlier line | Make each `custom_id` unique in the file |
| 400 | `invalid_method` | Files (1.6.6): a line whose `method` is not `POST` | Send `"method": "POST"` |
| 400 | `invalid_url` | Files (1.6.6): a line whose `url` is not `/v1/chat/completions`, `/v1/completions` or `/v1/embeddings` | Use one of those |
| 400 | `invalid_body` | Files (1.6.6): a line whose `body` is not an object | Put the request in `body` |
| 400 | `line_too_large` | Files (1.6.6): one line is longer than `GATEWAY_MAX_BODY_MB` | Shorten that request |
| 400 | `empty_file` | Files (1.6.6): the file holds no request (empty, or blank lines only) | Send the requests |
| 400 | `invalid_expires_after` | Files (1.6.6): `expires_after[anchor]` is not `created_at`, or `expires_after[seconds]` is not 3,600 to 2,592,000. Batches: the same for `output_expires_after` | Fix it, or leave it out |
| 400 | `invalid_endpoint` | Batches (1.6.6): `endpoint` is not `/v1/chat/completions`, `/v1/completions` or `/v1/embeddings` | Use one of those |
| 400 | `invalid_completion_window` | Batches (1.6.6): `completion_window` is not `24h`, or a longer `<n>h` / `<n>d` up to `max_window_days` | Ask for `24h`, or a window the server allows |
| 400 | `invalid_metadata` | Batches (1.6.6): `metadata` is not at most 16 pairs of strings (keys up to 64 characters, values up to 512) | Send fewer or shorter labels |
| 400 | `invalid_input_file` | Batches (1.6.6): `input_file_id` names a batch's output or error file | Upload the requests with `purpose=batch` |
| 401 | `missing_api_key` | No `Authorization: Bearer` header (on `/v1/messages*` neither that nor `x-api-key`) | Send the key |
| 401 | `invalid_api_key` | Not a Forgeyard key, or no such key | Check the key |
| 401 | `revoked_api_key` | The key was revoked | Create a new key |
| 401 | `expired_api_key` | The key is past its expiry | Create a new key |
| 401 | `account_disabled` | The key's owner is disabled or waiting for approval (never for a team key: it belongs to its team) | Ask an admin |
| 402 | `budget_exhausted` | A monthly budget kept the request from every provider that could serve it, and nothing local could. The `budget` object says which and when it resets | Wait for the month to end, raise the budget, or use a local model. Do not retry |
| 402 | `budget_unpriced` | A budget applies, and the provider's model has no price, so its cost cannot be reserved | An admin sets its prices |
| 404 | `model_not_found` | No such model for this key: it does not exist, the key is limited to other models (1.7.1: the same answer, so a key cannot learn which other models are deployed; the request log keeps `model_not_allowed`), or it is cloud-only and the key's cloud setting is not **Local first, plus cloud models**. From `GET /v1/models/{model}`, also a stopped model | Check `GET /v1/models` |
| 404 | `unknown_endpoint` | The gateway has no such path | Use an endpoint above |
| 404 | `response_not_stored` | 1.6.7: `GET`/`DELETE /v1/responses/{id}`, `…/cancel`, `…/input_items`: Forgeyard stores no response | Use the answer of `POST /v1/responses` as it comes |
| 404 | `endpoint_not_supported` | `/v1/images/variations`, `/v1/videos/sync` or `/v1/videos/{id}/remix`: not offered | Use `/v1/images/edits` with `n` and a prompt, or a job at `/v1/videos` |
| 404 | `video_not_found` | Videos: no such video for this key (another key's id answers the same) | Check `GET /v1/videos` |
| 404 | `file_not_found` | Files (1.6.6): no such file for this key: another key's, deleted or expired (all answer the same) | Check `GET /v1/files` |
| 404 | `batch_not_found` | Batches (1.6.6): no such batch for this key (another key's id answers the same) | Check `GET /v1/batches` |
| 409 | `batch_not_cancellable` | Batches (1.6.6): a cancel of a batch that is finalizing or over | Nothing to do: read its results |
| 409 | `video_not_ready` | Videos: the content of a job still `queued` or `in_progress` | Poll until it is `completed` |
| 409 | `video_failed` | Videos: the content of a failed job | Read the job's `error`, and ask again |
| 410 | `video_expired` | Videos: the result is older than the deployment's *Keep results* and was deleted | Ask for it again |
| 410 | `video_lost` | Videos: the replica that made it restarted or was stopped, and its files went with it | Ask for it again |
| 413 | `request_too_large` | The body (with media URLs fetched and inlined) is larger than the model's *Largest request* or `GATEWAY_MAX_BODY_MB` | Send less or smaller images, or raise the parameter or the setting |
| 413 | `media_too_large` | A media URL's file is larger than `MEDIA_FETCH_MAX_MB` | Send a smaller file, or raise the setting |
| 413 | `file_too_large` | Files (1.6.6): a file over 200 MiB, or a body over that and its multipart framing | Split the file |
| 413 | `too_many_lines` | Files (1.6.6): more than 50,000 request lines | Split the file |
| 413 | `storage_full` | Files (1.6.6): the batch files of the server already take its storage for them (`storage_gb`) | Delete files you no longer need, or ask an admin |
| 421 | `host_not_allowed` | The server does not answer to the host name in the URL | Use its address, or add the name to `ALLOWED_HOSTS` |
| 429 | `rate_limit_exceeded` | Over the key's requests or tokens per minute | Wait `Retry-After` seconds |
| 429 | `provider_rate_limited` | Every cloud target that could serve it was rate limited | Wait `Retry-After` seconds, if given |
| 429 | `queue_full` | Images: every replica is busy and the deployment's queue is full. Videos: the deployment holds *Jobs at once* | Wait `Retry-After` seconds |
| 429 | `too_many_active_batches` | Batches (1.6.6): this key already has 10 batches that are not over | Wait for one to end, or cancel one |
| 429 | `too_many_jobs` | Videos: this key (or person) already has *Jobs per key* videos waiting or being made on the deployment | Wait `Retry-After` seconds, or delete one |
| 500 | `file_content_missing` | Files (1.6.6): the file's record is there but its content is not on disk (the data directory was changed by hand); the server logs it | An admin checks `data/batches/` |
| 502 | `upstream_unreachable` | No replica could be connected to, or every one's engine was not running | Usually its agent or engine restarted; it recovers by itself. Check the deployment |
| 502 | `tunnel_on_other_server` | 1.8.1, several servers on one database (enterprise edition): the replica is reached through its agent's tunnel, the agent is connected to another server, and the request could not be forwarded there (that server has no `FORGEYARD_INTERNAL_URL`, cannot be reached at it, or refused the request). The message names the server | An admin sets `FORGEYARD_INTERNAL_URL` on every server ([how](how-to.md#replicas-reached-through-the-agents-tunnel)) |
| 502 | `upstream_error` | The connection to the replica broke after the request was sent, or while the answer was coming. It is not sent to another replica, which could run it twice | Retry if that is safe |
| 502 | `replica_refused_key` | The replica refused the gateway's internal key | Stop and start the deployment |
| 502 | `provider_auth_failed` | The provider refused Forgeyard's key for it. Never passed on as 401, which would make you doubt your own key | An admin fixes the provider's key |
| 502 | `provider_blocked` | The egress rules refused the provider's address before anything was sent | An admin checks the provider's base URL and `EGRESS_*` |
| 502 | `provider_redirect` | The provider answered with a redirect, which is never followed | An admin checks the provider's base URL |
| 502 | `provider_unreachable` | The provider could not be reached | Retry later |
| 502 | `provider_error` | The provider answered 5xx, or the request to it failed | Retry later |
| 503 | `replica_moved` | 1.8.1, several servers on one database: the agent moved to another server while the request was forwarded | Retry |
| 503 | `no_ready_replica` | The model exists, but no replica is ready: downloading, starting, stopped, or its machine is offline. The message gives each replica's state | Wait, or start the deployment |
| 503 | `model_waking` | 1.5.0: the model's deployment was asleep (*Sleep when idle*) and the request woke it, but it was not ready within the deployment's `wake_wait` (5 minutes by default), or too many requests (256) wait for it already. `Retry-After`: its last start time minus what has passed | Retry after the time given; give clients a longer timeout, or the route a cloud tier ([Sleep when idle](#sleep-when-idle)) |
| 503 | `cannot_wake` | 1.5.0: the model was asleep and cannot wake now; the message says why: *Cannot be placed: …* (no machine has room for it any more), *it is pinned to …, which is offline*, or its engine failing (*replica 0 on …: backoff …*). Answered at once, not after the wait | Free memory, bring the machine back, or look at the deployment's events; the deployment stays woken and starts when it can |
| 503 | `local_busy` | Every replica was at its *Concurrent requests* and nothing else could take the request. The gateway then sends it to a local replica anyway, where the engine queues it, so you should not normally see it. Carries `Retry-After: 1` | Retry after `Retry-After` seconds |
| 503 | `no_target` | Every target of the route is disabled, or none serves this endpoint | An admin checks the route |
| 503 | `budget_unavailable` | This month's spend could not be read, so no cloud request is sent under a budget | Retry shortly |
| 503 | `pii_filter_unavailable` | 1.7.0: an extension's check of what a request would send outside your network (the enterprise edition's personal-data masking) could not run, so it was sent to no provider outside your network, and nothing inside it could serve it | Retry shortly; an admin checks the extension's filter or DLP service |
| 503 | `queue_timeout` | Images: the request waited longer than the deployment's *Timeout* for a free replica | Retry later, or add a replica |
| 504 | `first_answer_timeout` | Streamed requests only: the replica took the request but sent no status line and first bytes within the deployment's *Wait for the first answer* (120 s by default). Stopped, never sent to another replica | Retry later, or raise the deployment's wait (a long prompt takes long before its first token) |
| 504 | `upstream_timeout` | The replica gave no non-streamed answer, or no next piece of a stream, within `GATEWAY_READ_TIMEOUT`; for images, no answer within the deployment's *Timeout*; for a video, it did not take the job within 60 s | Lower `max_tokens`, or raise the setting; for images, a smaller size or fewer steps |
| 504 | `provider_timeout` | The provider did not answer in time (`PROVIDER_READ_TIMEOUT`, or the provider's own timeout) | Retry later |

Two more cases:

- **An error from the engine or the provider itself** is passed on with its own status. A replica's
  answer is passed on unchanged (for example vLLM's 400 when a prompt is too long). A provider's
  other 4xx keeps its status and its `code`, with the provider's name before its message and anything that
  looks like a key removed. A replica's 429 or 503 is passed on when no other replica or tier could
  take the request.
- **A stream that breaks off** after it started cannot change its status any more. The gateway ends
  it with one last event, an error with the code `upstream_stream_broken`:
  `data: {"error": {…, "code": "upstream_stream_broken"}}`.

## Metrics

`GET /metrics` answers in the Prometheus text format (`text/plain`), uncached. How to scrape it:
[Scrape Forgeyard with Prometheus](how-to.md#scrape-forgeyard-with-prometheus).

| Answer | When |
|---|---|
| 200 | `METRICS_TOKEN` is empty and the request comes straight from the server's host (a loopback address, and no `X-Forwarded-For`, `Forwarded` or `X-Real-IP` header); or `METRICS_TOKEN` is set and the request carries `Authorization: Bearer <METRICS_TOKEN>` |
| 401 `metrics_token_required` | `METRICS_TOKEN` is set and the request has no Bearer token or another one (the same answer either way), with `WWW-Authenticate: Bearer realm="metrics"` |
| 403 `metrics_local_only` | `METRICS_TOKEN` is empty and the request comes from another address or through a proxy |
| 421 | the request's host name is not one the server answers to (`ALLOWED_HOSTS`), as for every path |

The gateway's metrics count the requests that the usage counts (`/v1`, the Playground and video jobs), when
they end:

| Metric | Type | Labels | What it is |
|---|---|---|---|
| `forgeyard_gateway_requests_total` | counter | `endpoint`, `model`, `status`, `source`, `target` | Finished requests. `endpoint`: `chat/completions`, `embeddings`, `audio/speech`, `videos`, `x` (the passthrough), … `status`: the HTTP status (499: the client went away). `source`: `api` (an API key), `console` (the Playground) or (1.6.6) `batch` (a line of a batch). `target`: `local` or `provider` |
| `forgeyard_gateway_request_duration_seconds` | histogram | `endpoint`, `model` | From the request's arrival to its end; for a video job, from its creation to its end |
| `forgeyard_gateway_time_to_first_byte_seconds` | histogram | `endpoint`, `model` | From the request's arrival to the first bytes of the answer from the replica or provider: a stream's first chunk, otherwise its status line. Only requests that got an answer |
| `forgeyard_gateway_tokens_total` | counter | `model`, `direction` | Tokens the engine or provider reported: `in` the prompt, `out` the completion |
| `forgeyard_gateway_spills_total` | counter | `model`, `reason` | Requests that left their route's first tier, with why: `unavailable`, `busy`, `waking` (1.5.0), `refused`, `too_long`, `budget` |
| `forgeyard_gateway_waiting` | gauge | `model` | Requests waiting in line for a free local slot now (all the route's tiers) |
| `forgeyard_gateway_wait_seconds` | histogram | `model` | How long each request waited in that line before it got a slot or moved on |
| `forgeyard_gateway_waking` | gauge | `model` | 1.5.0: requests waiting for their asleep model to wake now |
| `forgeyard_gateway_wake_wait_seconds` | histogram | `model` | 1.5.0: how long each of them waited (then served, or it gave up) |
| `forgeyard_deployment_wakes_total` | counter | `deployment`, `by` | 1.5.0: asleep deployments woken, `by` `request` or `person` (Start, Wake now) |
| `forgeyard_autoscale_total` | counter | `deployment`, `direction` | 1.5.0: replicas the autoscaler added (`up`) and removed after draining them (`down`) |
| `forgeyard_request_log_rows_total` | counter | | 1.6.3: rows written to the [request log](#the-request-log) |
| `forgeyard_request_log_dropped_total` | counter | | 1.6.3: requests the request log dropped because its queue in memory was full (the requests were answered and are in Usage) |
| `forgeyard_request_log_unkeyed_not_logged_total` | counter | | 1.6.3: requests refused before a key was checked that got no row, over the 60 such rows kept a minute |
| `forgeyard_batch_lines_total` | counter | `status` | 1.6.6: lines of [batches](#batches): `completed` (a 2xx answer), `failed` (another answer, or none could be had), `expired` and `cancelled` (never ran) |
| `forgeyard_batches` | gauge | `status` | 1.6.6: batches by status (`validating`, `in_progress`, `finalizing`, `cancelling`, `completed`, `failed`, `expired`, `cancelled`) |
| `forgeyard_batch_slots_in_flight` | gauge | `deployment` | 1.6.6: batch lines in flight now on a deployment's replicas |
| `forgeyard_cloud_hook_failures_total` | counter | `hook` | 1.7.0: an extension's `cloud_body` or `cloud_tiers` hook failed (raised, timed out, answered something else); each time the request was not sent to a provider outside your network |

When a replica of a model deployment becomes ready (1.5.0):

| Metric | Type | Labels | What it is |
|---|---|---|---|
| `forgeyard_replica_start_seconds` | histogram | `recipe`, `model` | How long the start took: from its agent beginning it (the model's files, the image, the engine) to its first healthy answer. From an agent older than 1.5.0, the engine's part only ([See how long a model takes to start](how-to.md#see-how-long-a-model-takes-to-start)) |

GPU time model replicas held (1.6.1, [GPU hours](concepts.md#gpu-hours)), added every 5 seconds when the server writes
it:

| Metric | Type | Labels | What it is |
|---|---|---|---|
| `forgeyard_gpu_seconds_total` | counter | `deployment`, `gpu_model` | GPU-seconds held, weighted by each replica's share of a card (an exclusive card 1, 20 of 80 GiB 0.25). Not while a replica downloads or its deployment is asleep, and not while the server is down. `rate(forgeyard_gpu_seconds_total[1h])` = GPUs held on average |

Read from the database at each scrape:

| Metric | Labels | What it is |
|---|---|---|
| `forgeyard_replicas` | `deployment`, `state` | Replicas of each model deployment by state: `pending`, `starting`, `running`, `healthy`, `unhealthy`, `backoff`, `exited`, `failed`, `stopping`, `stopped` |
| `forgeyard_deployment_replicas` | `deployment`, `kind` | 1.5.0: replicas of each deployment, `desired` (the replicas it should run now; 0 while stopped or asleep), `ready`, `draining` (being removed by the autoscaler) and, with automatic replicas, `wanted` (what its load asks for, within its bounds) |
| `forgeyard_deployment_load` | `deployment` | 1.5.0: with automatic replicas, requests in flight on its replicas plus those waiting for a slot, as last sampled |
| `forgeyard_machines` | `status` | Machines `online`, `offline` and `revoked` |
| `forgeyard_machine_up` | `machine` | 1 while the machine's agent is connected, else 0 |
| `forgeyard_gpu_memory_total_bytes`, `forgeyard_gpu_memory_free_bytes` | `machine`, `gpu` | A card's memory and its free memory, as its agent last reported them (`gpu`: its index) |
| `forgeyard_gpu_memory_reserved_bytes` | `machine`, `gpu` | What Forgeyard's replicas reserve on the card: what placement counts |
| `forgeyard_machine_memory_total_bytes`, `forgeyard_machine_memory_free_bytes`, `forgeyard_machine_memory_reserved_bytes` | `machine` | The same for the machine's RAM (CPU replicas, and layers a GPU replica keeps on the CPU) |
| `forgeyard_cloud_spend_usd` | `provider` | What each provider cost this UTC month, as the budgets count it |
| `forgeyard_provider_budget_usd` | `provider` | A provider's monthly budget, when it has one |
| `forgeyard_budgets_reached` | `scope`, `threshold` | How many `key`, `person` and `provider` budgets reached `80` or `100` percent this month (never which) |
| `forgeyard_build_info` | `version` | Always 1: the server's version |

Plus `process_*` (the server's CPU time, memory, open files). A `model` label is a served name the gateway has a
route for: a request for a model nobody serves counts as `_unknown`, never under the name the client sent; a
`recipe` label is a recipe's name. No
label holds an API key, a key's id or name, a person or a prompt. Counters start from 0 when the server restarts.

## The request log

1.6.3: one row for each gateway request (`/v1` and the Playground) and each finished video job, kept 7 days by
default. It answers "which key sent this, and what happened to it": an `X-Request-Id` a person quotes leads to its row.
What it records and what it never records: [The request log](concepts.md#the-request-log).

| Field | What it is |
|---|---|
| `id` | The row's number. Rows come newest first; ids are never given out twice |
| `at` | When the answer ended (a video job: when it finished) |
| `request_id` | The answer's `X-Request-Id`. A finished video job, which no answer carries, has one of its own |
| `source` | `api` (an API key), `console` (the Playground) or (1.6.6) `batch` (a line of a [batch](#batches)) |
| `key`, `team`, `user` | The API key (`id`, `name`, `prefix`; none for the Playground), a team key's team, and the key's owner or the person signed in. A name is `null` once what it names was deleted. A request refused before a key was checked has no key, no team and person 0 |
| `endpoint`, `model` | `chat/completions`, `embeddings`, `videos`, `models`, …, and the model name the request asked for. Both are empty when the gateway did not get that far: an endpoint it does not have (the path is not kept), or a body it did not read |
| `deployment`, `machine`, `replica_id` | Where it was served locally |
| `target`, `target_name`, `tier`, `spilled` | `local`, or `pm:<provider model id>` for a provider; that provider model as `<provider>/<model>` (`null` for local answers and once it was deleted); the route's tier it was last tried in (0: the first); why it left the first tier (`unavailable`, `busy`, `waking`, `refused`, `too_long`, `budget`) |
| `stream` | The client asked for a stream |
| `status`, `error_code` | The HTTP status (499: the client went away) and Forgeyard's own error `code` ([Errors](#errors)); `null` when the error came from the engine or provider (their text is never kept) |
| `prompt_tokens`, `completion_tokens`, `cached_tokens`, `reasoning_tokens` | As the engine or provider reported them, counted as Usage counts them: thinking that a provider shows only in `total_tokens` (Gemini) is in `completion_tokens` and `reasoning_tokens` ([Cost and prices](cloud-providers.md#cost-and-prices)) |
| `latency_ms`, `first_byte_ms`, `wait_ms` | The whole request, until the first bytes of the answer, and the time it waited (in line for a slot, in the image queue, for its model to wake, for a provider's short `Retry-After`) |
| `bytes_in`, `bytes_out` | The sizes of the request's body and of the answer's |
| `cost_micros` | What a provider outside your network cost, in millionths of a dollar (0 for local answers) |
| `ip` | The client's address, only while an admin turned it on; shown to admins only |
| `batch_id` | 1.6.6: the batch a `batch` row came from (its number, not its `batch_…` id). Only in JSON downloads and exports, and only on batch rows: every other row keeps the fields it had, so exports and checkpoints of older rows read the same |

Rows are written every 5 seconds, after the usage. Until then they wait in memory, at most 200,000: when the
database cannot keep up or cannot be written to, the oldest are dropped and counted (`not_logged` below, the metric
`forgeyard_request_log_dropped_total`, the Setup health warning `request-log-dropped`). A request is never held up or
refused because of the log. Usage, budgets and quotas never depend on it: they count every request.

A request refused before its key was checked (401 `missing_api_key`, `invalid_api_key`, `revoked_api_key`,
`expired_api_key` or `account_disabled`, 421 `host_not_allowed`, 404 `unknown_endpoint`, …) gets a row with `key_id`
0, `user_id` 0 and no team: only admins see it, in everyone's rows, by its id and with `key=none`. At most 60 such
rows are kept in each minute for the whole server (a fixed limit, not a setting); the requests over it are counted per
minute (`unkeyed_not_logged` below, the metric `forgeyard_request_log_unkeyed_not_logged_total`, a line on the
request log page). The limit never slows down or refuses a request, and a flood of bad keys can never push other rows out
of the memory queue. A request whose key was accepted and that ended in an error before the gateway read its model
(413 `request_too_large`, 400 `invalid_json`, a model `GET /v1/models/<model>` does not know, …) gets a row with its
key, outside that limit, like the key's other rows.

Every hour the rows older than the retention are deleted, 10,000 at a time. A SQLite file does not shrink: it stays at
the size of one retention period. At 10 requests a second, 7 days take about 2 GB.

### The request log through the API

`GET /api/requests` lists rows, newest first. Who sees which rows is as on the Usage page:

| Parameter | What it does |
|---|---|
| (none) | Your own rows: your API keys' and your Playground's |
| `everyone=true` | Admins: everyone's |
| `team=<name>` | A team's rows (its keys' requests), for admins and the team's managers (403 `not_team_manager` for a member, 404 `team_not_found` otherwise) |
| `since`, `until` | Rows that ended at or after `since` and before `until` (ISO 8601 times) |
| `key` | An API key's id, or `none`: the requests refused before a key was checked (admins, with `everyone=true`) |
| `user` | A person's username |
| `model`, `deployment`, `machine`, `status`, `error_code` | A model name, a deployment's id, a machine's id, an HTTP status, an error code |
| `batch` | 1.6.6: a batch's id (`batch_…`): its lines' rows (each row of a batch line names its `batch_id`) |
| `errors=true` | Only answers with a status of 400 or above |
| `limit`, `before` | Up to `limit` rows (100 by default, at most 1,000) with an id below `before`: pass the answer's `next_before` for the next page (`null` on the last) |

A filter only narrows what you may see. Sign in once with a cookie jar, as for the other console APIs. The answer also holds `settings`, `not_logged` (`dropped`, and the first and
last time a row was dropped since the server started), `unkeyed_not_logged` (admins only, `null` for others: how many
requests refused before a key was checked got no row since the server started, `first_at`, `last_at`, `per_minute`,
and `minutes`: the latest 60 minutes that had any, each with its `not_logged`) and `teams` (the teams whose rows you
may ask for: every team for admins, the teams you manage for others).

`GET /api/requests/<request id>` (1.6.3) answers `{"request": …}`: the row of one `X-Request-Id` (any case), among
every row you may see: your own, the teams you manage, and everyone's for admins. Anything else, including an id
older than the retention or someone else's, is 404 `request_not_found`; something that is not a request id is 422
`bad_request_id`. It reads only rows that ended within a day of the time the id names, so it stays fast on a large
log.

`GET /api/requests/download?format=csv` (or `format=jsonl`) takes the same parameters as the list (not `limit` or
`before`) and answers a file with the newest rows of the filter, at most 100,000. `X-Forgeyard-Rows` says how many
rows it holds, and `X-Forgeyard-More` is `true` when the filter has older rows it leaves out. CSV has a header row; JSON
lines have one object per row. Both hold each row as stored, with the same fields in this order (the format an extension's export uses too):
`row_id`, `at` (UTC, `YYYY-MM-DDTHH:MM:SS.ffffffZ`), `request_id`, `source`, `key_id`, `team_id`, `user_id`,
`endpoint`, `model`, `deployment_id`, `node_id` (the machine), `replica_id`, `target`, `tier`, `spilled`, `stream`,
`status`, `error_code`, `prompt_tokens`, `completion_tokens`, `cached_tokens`, `reasoning_tokens`, `latency_ms`,
`first_byte_ms`, `wait_ms`, `bytes_in`, `bytes_out`, `cost_micros`, and `ip` for admins only. They are ids, not names
(`key_id` is the key's number inside Forgeyard, 0 for the Playground; `user_id` 0 means no person: a team key's request, whose team is `team_id`, as Usage counts it under the team): the page and `GET /api/requests` show the names.
In CSV an empty cell is `null`, `true` and `false` are written as such, and a text cell that a spreadsheet would run as
a formula (it starts with `=`, `+`, `-` or `@`; only the model name can) gets a leading `'`. Each download is in the audit log as `request_log.downloaded`, with the format, the filter and the number of
rows, never the rows.

Admins read and change the settings with `GET /api/requests/settings` and `PUT /api/requests/settings` (a field left
out keeps its value); each change is in the audit log as `request_log.settings_changed`, with the values before and
after:

| Setting | Default | What it does |
|---|---|---|
| `enabled` | `true` | Off: no rows are written (the answers keep their `X-Request-Id`; the rows already written stay until the retention deletes them) |
| `retention_days` | `7` | How long rows are kept, 1 to 365 days |
| `ip` | `false` | On: rows of requests that end from now on keep the client's address (through `TRUSTED_PROXIES`, as the audit log does). An address is personal data |

```bash
SERVER=https://192.168.1.20:7860
curl -s --cacert forgeyard-ca.pem -c fy.cookies -H "X-Forgeyard: 1" -H "Content-Type: application/json" \
  -d '{"username": "admin", "password": "…"}' "$SERVER/api/auth/login" > /dev/null
# The last 20 requests for the model chat that ended in 503
curl -s --cacert forgeyard-ca.pem -b fy.cookies "$SERVER/api/requests?everyone=true&model=chat&status=503&limit=20" \
  | jq '.requests[] | {at, request_id, key: .key.name, error_code, machine: .machine.name}'
# One request a person quoted, then a day of errors as a spreadsheet
curl -s --cacert forgeyard-ca.pem -b fy.cookies "$SERVER/api/requests/01JD8M5Q2W7R9X3K4Z6V0B1N2P" | jq .request
curl -s --cacert forgeyard-ca.pem -b fy.cookies -o errors.csv \
  "$SERVER/api/requests/download?format=csv&everyone=true&errors=true&since=2026-11-28T00:00:00Z"
rm fy.cookies
```

## Apps (removed)

**Removed in 1.5.3** (#89), after being deprecated in 1.4 (#88). An app was a workload that is not a model: your own
container or process, made through `POST /api/workloads`, perhaps from a template, and perhaps exposed behind the
gateway at `/x/<name>/`. Forgeyard is about running and managing models, so apps, the templates and `/x/` are gone.
The upgrade to 1.5.3 removes the apps that are left and writes down each one in the audit log.

**Use instead:** deploy what you need as a model under **Serving**. A model that no built-in engine runs gets a
custom engine (**Models → Engines**, a recipe). The [vision models](#vision) replace the 1.3 vision templates:
detection, segmentation, depth and image classification models deployed from **Models**, called at
`/v1/vision/<task>`.

### What answers 410

These addresses answer **410 Gone** in 1.5.3 and later, 1.7.2 included, so a script or program that still calls them
learns why. A later release makes them ordinary 404s; its release notes will say so.

| Address | Was |
|---|---|
| `POST /api/workloads` | Creating an app |
| `GET /api/workloads/templates` | The 1.3 templates |
| `PUT /api/workloads/{id}/gateway` | Exposing an app at `/x/` |
| `POST /api/workloads/{id}/stop`, `POST /api/workloads/{id}/start`, `DELETE /api/workloads/{id}` | Stopping, starting and deleting an app. For a model deployment's workload the answer names its deployment (`deployment: {id, name}`): stop, start or delete the deployment instead |
| `/x` and `/x/…`, any method | The passthrough to apps |
| `POST /api/playground/vision/<name>/<task>` | The console's route to an exposed vision app |

The console's API answers in its usual shape, with `code` `apps_removed`:

```json
{"detail": {"code": "apps_removed",
            "message": "Apps (workloads that are not models) and their part of /api/workloads were removed in Forgeyard 1.5.3: deploy a model instead (…). See /guide/en/reference#apps-removed and the release notes, https://github.com/xianhong1208/forgeyard/releases/tag/v1.5.3",
            "removed_in": "1.5.3", "see": "/guide/en/reference#apps-removed",
            "release_notes": "https://github.com/xianhong1208/forgeyard/releases/tag/v1.5.3"}}
```

`/x/` answers in the gateway's (OpenAI's) error shape, as it always did:

```json
{"error": {"message": "The gateway's /x/<name>/ passthrough to apps was removed in Forgeyard 1.5.3: call a model deployment at /v1 instead. …",
           "type": "invalid_request_error", "param": null, "code": "apps_removed", "removed_in": "1.5.3",
           "see": "/guide/en/reference#apps-removed",
           "release_notes": "https://github.com/xianhong1208/forgeyard/releases/tag/v1.5.3"}}
```

Every 410 carries these headers: `Deprecation` (RFC 9745, the date the removal was announced) and a `Link` to this
section and to the release notes.

```http
HTTP/1.1 410 Gone
Deprecation: @1794787200
Link: </guide/en/reference#apps-removed>; rel="deprecation"; type="text/html", <https://github.com/xianhong1208/forgeyard/releases/tag/v1.5.3>; rel="help"
```

### What stays

Reading the workloads stays: `GET /api/workloads`, `GET /api/workloads/{id}` and
`GET /api/workloads/{id}/replicas/{n}/logs`. Every workload is now a model deployment's (runtime `model`, an engine
trial's too); the console reads them to show what runs where and a replica's output. A workload no longer has a
`gateway` field, and `GET /api/workloads/{id}` no longer returns `gateway_base` or `trust_url`.
`GET /api/playground/vision/options` returns `models` only (no `tasks`).

### API keys' workloads setting

A key no longer has the `workloads` setting (which apps at `/x/` it could call): `/api/keys` no longer returns
`workloads`, `workload_list` or `workloads_locked_by`. A request that still sends `workloads` as `"none"` or `null`,
or `workload_list` as `null` or `[]` (an older form or script sending its default), is taken as before, without
them. Anything that asks for access to apps (`"listed"`, `"all"`, a list of names) is refused with 422
`apps_removed`, with the same `removed_in`, `see` and `release_notes`. The key itself keeps working for models.

### What the upgrade does

When the 1.5.3 server starts, it migrates the database (migration `0019_remove_apps`) before it serves anything:

1. **One audit entry per app**, action `workload.removed_in_upgrade`, by `forgeyard`, the app's name as the target.
   Its details: `reason`, `workload_id`, `kind`, `runtime`, `desired_state`, `created_by`, `owner`, `created_at`,
   `image` or `command`, `ports`, `env_names` (the names of its environment variables, never their values),
   `replicas`, `gpus`, `machine` (when it was pinned), `exposed_at` (`/x/<name>`, when it was exposed) and `placed`
   (where each replica ran: machine, state, GPUs, container or pid). A detail it did not have is left out.
2. **The apps are deleted**, with their replicas and events. Nothing is force-killed: a deleted replica leaves the
   work list its machine's agent is sent, and the agent stops and removes what it no longer wants as soon as it is
   sent that list, as when an app was deleted before. Agents get it when they reconnect to the upgraded server; a
   machine that is offline then stops its apps when it comes back.
3. **One audit entry per API key** whose `/x/` setting was not *none*, action `api_key.x_access_removed`, the key's
   name as the target: `reason`, `key`, `prefix`, `owner`, `workloads` (`listed` or `all`), `workload_list`,
   `locked_by` and `revoked` (a revoked key is recorded too).
4. The columns `api_keys.workloads`, `api_keys.workload_list`, `api_keys.workloads_locked_by` and `workloads.gateway`
   are dropped.

Model deployments, their workloads and engine trials are never touched. For 30 days after the upgrade, **Setup
health** shows `apps-removed` (info) with what was removed and a link to the audit log, which keeps the entries
for good (a revoked key's entry is only in the audit log: it lost nothing it could still use).

### Before you upgrade

See what the upgrade will remove, and deploy what you still need as a model first.

**On the running 1.5.2 server**, through its API as an admin (sign in once with a cookie jar; writes such as the
sign-in send the `X-Forgeyard: 1` header):

```bash
SERVER=https://192.168.1.20:7860
curl -s --cacert forgeyard-ca.pem -c fy.cookies -H "X-Forgeyard: 1" -H "Content-Type: application/json" \
  -d '{"username": "admin", "password": "…"}' "$SERVER/api/auth/login" > /dev/null
# The apps: every workload that is not a model's
curl -s --cacert forgeyard-ca.pem -b fy.cookies "$SERVER/api/workloads" \
  | jq '.workloads[] | select(.runtime != "model") | {id, name, kind, runtime, desired_state, created_by, exposed: .gateway.exposed}'
# The API keys that could call /x/
curl -s --cacert forgeyard-ca.pem -b fy.cookies "$SERVER/api/keys?all=true" \
  | jq '.keys[] | select(.workloads != "none") | {name, prefix, owner: .user.username, workloads, workload_list, status}'
rm fy.cookies
```

**Or with the 1.5.3 code, before its server first starts** (it migrates at once): `forgeyard check-apps` reads the
server's database with the same settings as the server (`DATA_DIR`, `DATABASE_URL`) and changes nothing. It lists
the apps and keys the upgrade will remove and exits with 1 when there is any, 0 when there is nothing (`--json` for
a script). Run on a database that is already upgraded, it lists what the upgrade removed, from the audit log.

```bash
uv run --no-sync python -m forgeyard check-apps
docker run --rm -v forgeyard-data:/data tonyhuang1101/forgeyard:1.5.3 python -m forgeyard check-apps
```

(With PostgreSQL, pass the same `DATABASE_URL` the server uses, e.g. `-e DATABASE_URL=…` for Docker.)

Then **take a backup**, as in [Back up and restore](how-to.md#back-up-and-restore): the database and
`data/secret.key`.

### The way back

Going back to 1.5.2 cannot bring the removed apps back: their rows are deleted, and the audit entries only say what
they were. The migration's downgrade adds the dropped columns back (every key *none*, nothing exposed) and nothing
else. The way back is the backup taken before the upgrade: stop the server, restore the database and
`data/secret.key`, and run 1.5.2 again. The agents do not need to change: they run what the restored server sends
them.

## A replica's environment

A replica (an engine's process or container) starts with an empty environment. It gets only what its engine's spec
declares, plus:

| Variable | Value |
|---|---|
| `FORGEYARD_WORKLOAD` | The workload's name (its deployment's) |
| `FORGEYARD_REPLICA` | The replica's id |
| `FORGEYARD_REPLICA_INDEX` | The replica's number, from 0 |
| `PORT`, `PORT_<NAME>` | For each declared port: a process gets the host port it must listen on; a container gets its own port (the engine maps the host port to it). `PORT` is the first one |
| `CUDA_VISIBLE_DEVICES`, `NVIDIA_VISIBLE_DEVICES`, `CUDA_DEVICE_ORDER` | NVIDIA: the UUIDs of its cards only. A replica without GPUs sees none |
| `ROCR_VISIBLE_DEVICES`, `HIP_VISIBLE_DEVICES` | AMD: its cards only |
| `PATH`, `HOME`, `LANG`, `USER`, `LOGNAME` | A process only: a basic `PATH`, its own directory as `HOME`, `LANG=C.UTF-8`, and the workload account |

A spec that sets a GPU variable (also `HIP_VISIBLE_DEVICES` and `GPU_DEVICE_ORDINAL`), `PORT`, or
any name that starts with `FORGEYARD_` or `PORT_` is refused. In a process's arguments and in
environment values, `${PORT}` and `${PORT_<NAME>}` become the port. In a process's arguments,
`${BIND_ADDRESS}` becomes the address it should listen on: `127.0.0.1` behind the agent's key guard,
else the agent's address.

## Change a deployment through the API

`PATCH /api/deployments/{id}`, for admins and operators, with a console session (the same requests
the **Edit** page makes; writes also send the `X-Forgeyard: 1` header). A field left out keeps its
value.

| Field | Value |
|---|---|
| `params` | The parameters to change: the recipe's own (`context`, `concurrency`…), `gpus`, `share` (`exclusive` or `vram`), `vram` (memory per device, e.g. `"20Gi"`), `extra_args` (a list), `first_answer_timeout` (seconds, 5 to 3,600; not for image and video deployments; changing only it restarts nothing), (1.5.0) `sleep_when_idle`, `idle_minutes` and `wake_wait` ([Sleep when idle](#sleep-when-idle)), and the automatic replicas' `autoscale`, `min_replicas`, `max_replicas`, `autoscale_target`, `scale_up_seconds` and `scale_down_minutes` ([Automatic replicas](#automatic-replicas)); changing those restarts nothing. Only the names sent change; a name sent as `null` goes back to the recipe's default (`vram`: back to the estimate) |
| `replicas` | 1 to 16. With automatic replicas on (1.5.0), only the number it has now (else 422 `replicas_automatic`): change `min_replicas` and `max_replicas` instead ([Automatic replicas](#automatic-replicas)) |
| `machine_id` | A machine's id pins the deployment there; `null` makes it automatic |
| `gpu_keys` | (1.7.0) The cards of that machine it may use, by key; `null` or `[]`: Automatic ([Choose the GPUs of a deployment](#choose-the-gpus-of-a-deployment)). Left out: kept, unless `machine_id` changes, which sets it back to Automatic |
| `wait` | `true`: save even though it does not fit now; the restarted replicas wait for room |
| `dry_run` | `true`: only check. The answer is the same, without `deployment`, and nothing is saved |
| `adapters` | (1.7.2) The LoRA adapters it serves from now on, all of them: `[{model, served_name}]`, `[]` for none ([LoRA adapters through the API](#lora-adapters-through-the-api)). Left out: kept. A change restarts the replicas |
| `recipe` | (1.5.2) Another version of its engine: the built-in recipe it runs or was copied from, or a copy of that built-in (`based_on`), which serves the model with the same protocol. The name, served name, keys and routes stay; the estimate is made again with it; parameters it does not take are dropped (`dropped`) |

The model, the name and the served name cannot be changed (422). The answer:

| Field | What it is |
|---|---|
| `estimate` | The new estimate |
| `placement` | Where each replica would go, as for a deploy; `previous` marks a replica that stays on its machine, and `share_hint` is set when an exclusive model needs half its card or less |
| `changes` | `{name: {before, after}}` for each parameter, `replicas`, `machine_id`, (1.7.0) `gpu_keys` and (1.7.2) `adapters` (their model names) that changes; `{}` when nothing does |
| `restart` | `rolling` (one replica at a time), `all` (the only replica restarts), `none`, `on_start` (stopped: the settings apply when it starts), or (1.5.0) `on_wake` (asleep: the settings apply when it wakes) |
| `restart_text` | The same in a sentence |
| `recipe` | (1.5.2) The engine it would run |
| `dropped` | (1.5.2) Parameters it had that this engine does not take: they are dropped |
| `outage` | (1.5.2) When `restart` is `all` (the only running replica restarts): `{seconds, source, first_start, image_missing, avoid, cloud, text}`. `seconds` is about how long the model will not answer, from `source`: `last_start` (its own), `engine` (the middle value of the latest starts of the other deployments of this engine) or `typical`. `first_start`: the engine changes, and a new version can take longer on its first start. `image_missing`: machines of its replicas without the new engine's image. `avoid`: `add_replica`, `autoscale` (or `min_replicas` when automatic replicas are on), and `cloud` when its route has a cloud tier. Otherwise `null` |
| `deployment` | The deployment after saving (not on a dry run) |

| Status | `code` | When |
|---|---|---|
| 409 | `does_not_fit` | The deployment runs and the new settings fit nowhere now; `machines` says why for each machine, as for a deploy. Nothing is saved |
| 409 | `recipe_gone` | Its recipe no longer exists |
| 422 | `invalid_params` | A parameter is unknown or out of its range |
| 422 | `cannot_estimate` | The new parameters cannot be estimated for this model |
| 422 | `engine_not_related`, `incompatible`, `engine_not_compatible` | (1.5.2) `recipe` is not its built-in engine or a copy of it; does not serve the model; or answers it with another protocol, which would change the route |
| 404 | `not_found`, `machine_not_found`, `recipe_not_found` | No such deployment, no such machine for `machine_id`, or no such engine for `recipe` |
| 403 | | Not an admin or an operator |

Each saved change is audited as `deployment.changed`, with the changes and the restart (1.5.2: with
another engine, `recipe: {from, to}`, `engine_versions: {from, to}` and `dropped`). `GET
/api/deployments/{id}` also gives (1.5.2) `engine` (`{name, title, version, builtin, based_on}`) and `engines` (the
versions it can move to, with `current`), `pinned` (the machine chosen, or `null`), `rollout` (while replicas
restart: `{generation, updated, total, next}`) and, per replica, `not_picked_up`: set when the replica
was placed on a connected machine whose agent has not reported it for 2 minutes
([A replica stays pending](troubleshooting.md#a-replica-stays-pending)), and (1.4)
`placement_note`: why the replica is on its machine when a machine that could not fetch what it needs
decided it, such as *cpu-01 could not reach huggingface.co; placed on cpu-02 instead*
([A machine cannot reach Hugging Face](troubleshooting.md#a-machine-cannot-reach-hugging-face)). The
deployment's `workload` (as in `GET /api/workloads/{id}`) names it back: `deployment: {id, name}`. Each replica that
holds a GPU (1.7.2, #283) has `gpu_memory`: what its own processes hold there, as its agent reads it per process
with every heartbeat (through NVML; an agent in a container without `--pid=host` runs `nvidia-smi` inside a container
replica instead): `{measured: true, used, peak, at, gpus: [{key, index, used}]}` (bytes; `peak` is the
highest reading since the replica became ready, `null` before; a spike shorter than a heartbeat can be missed), or
`{measured: false, code, reason}`: `not_reported` (its agent is older than 1.7.2), `no_reading`, `not_nvidia` (only
NVIDIA cards report each process's memory), `nvml`, `pid_namespace` (a process replica of an agent in a container
without `--pid=host`), `pids`, `nvidia_smi` (`nvidia-smi` inside the replica's container failed: not in the image,
timed out, an error, or output it could not read; the reason says which), `no_process_memory` (the driver does not give it: no permission, MIG, vGPU) or
`not_found` (none of its processes holds GPU memory yet). It is never the card's used memory, which on a shared card
moves with other work. `null` for a replica without a GPU or not running. In
`placement`, each machine and each placed replica lists `needs` (what it would download there:
`model`, `engine`, `image`) and, when that machine could not reach one of those sources in the last
hour, `unreachable`.

### Choose the GPUs of a deployment

1.7.0 ([how-to](how-to.md#run-a-deployment-on-chosen-gpus)). `POST /api/deployments` (and `/estimate`) and `PATCH
/api/deployments/{id}` take `gpu_keys`: the cards of the machine named in `machine_id` that its replicas may use, as
the accelerator keys of `GET /api/machines` (`"nvidia:GPU-<uuid>"`, the keys of the machine's GPU allowlist; never an
index, which can change after a reboot). `[]` (the default) is Automatic: any allowed card, as before 1.7.0. A replica
takes as many of the chosen cards as `gpus` says; if they cannot hold it, it stays unplaced with the reason, ending
*(its GPU choice: #4 only)*, and is never placed on another card.

| Status | `code` | When |
|---|---|---|
| 422 | `gpu_choice_needs_machine` | `gpu_keys` without `machine_id` |
| 422 | `gpu_choice_cpu` | `gpu_keys` for a deployment with `gpus: 0` |
| 422 | `unknown_gpu` | A key the machine does not report as a GPU |
| 422 | `gpu_not_allowed` | A card not in the machine's GPU access (its allowlist) |
| 422 | `too_few_gpus` | Fewer cards than `gpus` |

A change may send back a key that has left the machine or its allowlist since; only keys new to the choice are
checked. Every deployment (in the list and alone) has `gpu_keys` and `gpu_choice`: `[{key, index, vendor, model,
state}]` per chosen card, with `state` `ok`, `not_allowed` (taken off the GPU allowlist) or `gone` (the machine no
longer reports it; `index` and `model` are `null`). Then a replica that cannot be placed says so: *chosen GPU #4 is no
longer allowed for Forgeyard here; it needs 1 GPU of its GPU choice, 0 left*. The deploy and change are audited with
`gpu_keys`. An agent that reports a card under a new key (`detail.aliases`) carries the choice over, as it does the
allowlist.

(1.5.0) Every deployment, in the list and alone, also has `last_start`: how long its latest start
took, `{seconds, phases, source, at, replica}`, from its events. `phases` holds the parts an agent
tells apart, `model`, `waiting`, `image` and `engine`, which add up to `seconds`; `source` is `agent`,
or `server` when the agent is older than 1.5.0 and the server measured the engine's part only. It is
`null` until a replica has become ready since 1.5.0
([See how long a model takes to start](how-to.md#see-how-long-a-model-takes-to-start)).

### Sleep when idle

1.5.0 ([concepts](concepts.md#sleep-when-idle)). Three parameters of every deployment, set on deploy
(`POST /api/deployments`, in `params`) or with a change; the server reads them, so changing them restarts nothing:

| Parameter | Value |
|---|---|
| `sleep_when_idle` | `true` turns it on; `false` (or `null`, or leaving it out) turns it off. Off by default, also for deployments made before 1.5.0. Kept in `params` only while on |
| `idle_minutes` | Minutes without a request before it sleeps: 1 to 1,440, **30** when left out. Kept while sleep is off too, for when it is turned on |
| `wake_wait` | Seconds a request waits for the asleep model to wake before 503 `model_waking`: 10 to 1,800, **300** when left out |

Anything else is 422 `invalid_params` (`"yes"`, `1`, `0`, `1441`, `1.5`; `wake_wait` `9` or `1801`).

An asleep deployment's workload has `desired_state` **`asleep`** and `status` `asleep` (`stopping` until its
agents confirm), beside `running` and `stopped`; its replicas are `stopped`. Scripts that read `desired_state`
should treat an unknown value as not running. `GET /api/deployments` and `GET /api/deployments/{id}` give each
deployment a `sleep` object:

| Field | What it is |
|---|---|
| `on`, `idle_minutes`, `wake_wait` | The settings (30 minutes and 300 seconds when not set) |
| `asleep` | It is asleep now |
| `last_request_at` | The last request this server saw for it since it started, or `null` |
| `since` | From when its idle time counts: the last request, its last start or change, a replica becoming ready, or the server's start, whichever is latest |
| `sleeps_at` | When it goes to sleep if nothing uses it (only while it runs with sleep on), checked every 30 s |
| `held_by` | Why it does not sleep right now although it may be idle long enough: *a request is in flight*, *a replica is starting*, *an edit is restarting its replicas*, *a video is waiting or being made*, *a finished video is kept until …*; `null` otherwise |
| `waking` | While a request (or Wake now) woke it and no replica is ready yet: `{since, by, waiting, expected_seconds}`: when the wake began, who woke it (*a request (key laptop)*, *a request from the Playground (owner)*, or the person's user name), how many requests wait for it, and how long its start is expected to take (its last start, 30 s when none was measured). `null` otherwise (this server's memory: `null` after a restart) |
| `asleep_since` | Since when it is asleep (its *Asleep* event), or `null` |
| `wakes` | How many times it was woken in the last 24 hours (its events) |

`POST /api/deployments/{id}/start` on an asleep deployment wakes it (event *Woken by …*, audited as
`workload.started` with `woken: true` and `deployment.started`); `POST …/stop` makes it stopped (event *Stopped by
… (it was asleep)*). Going to sleep is the event *Asleep: no requests for N min; frees …* and is not audited. `POST
…/try` on an asleep deployment answers 409 `model_asleep`. A request through the gateway (also `POST /v1/videos`)
wakes it: the event *Woken by a request (key …)* (not audited), then it waits for a ready replica, spills to a cloud
tier the key may use (`X-Forgeyard-Spilled: waking`), or answers 503 `cannot_wake` / `model_waking`
([Errors](#errors)). `/v1/models`, health checks and the console's pages never wake it, nor a stopped deployment.

**Downgrade:** a server older than 1.5.0 reads `asleep` as stopped: the model is not listed, a request answers 503
`no_ready_replica` *The deployment is stopped*, and Start starts it.

### Automatic replicas

1.5.0 ([concepts](concepts.md#automatic-replicas)). Parameters of every deployment but video ones, set on deploy
(`POST /api/deployments`, in `params`) or with a change; the server reads them, so changing them restarts nothing:

| Parameter | Value |
|---|---|
| `autoscale` | `true` turns automatic replicas on; `false` (or `null`, or leaving it out) turns them off. Off by default, also for deployments made before 1.5.0. Kept in `params` only while on. A video deployment refuses it (422) |
| `min_replicas` | The fewest replicas: 1 to 16, **1** when left out; 0 only with `sleep_when_idle` on (it then goes to 0 only by sleeping, and runs at least 1 while awake) |
| `max_replicas` | The most: 1 to 16, **2** when left out; at least `min_replicas` |
| `autoscale_target` | The load one replica takes, in percent of its `concurrency` (1 when the recipe has none): 20 to 100, **80** when left out |
| `scale_up_seconds` | How long the load must be above the target before one more replica: 10 to 600, **60** when left out. At twice the target, 10 seconds |
| `scale_down_minutes` | How long one replica fewer must have been enough before one is removed: 1 to 120, **10** when left out |

`min_replicas`, `max_replicas` and the others are kept while `autoscale` is off too, for when it is turned on.
Anything else is 422 `invalid_params`. A deploy with `autoscale` on starts `min_replicas` replicas (at least 1),
whatever `replicas` says; a change that turns it on or changes the bounds brings the number into them at once. While
it is on, a change may not set another `replicas` number (422 `replicas_automatic`).

The load is the requests in flight on its replicas (not on a replica being drained) plus those waiting in the gateway's line for a slot of a route
tier it is in (in equal parts when the tier has several deployments) and in its image queue, sampled every 2
seconds by the server. One replica is added when the average over `scale_up_seconds` is above `ready replicas ×
concurrency × autoscale_target %`, or the average over 10 s is at least twice that, never above `max_replicas`,
only while no replica is starting, and only when one more fits on an online machine now (the pinned one when
pinned). One is removed when, for `scale_down_minutes` after the last change, the average would have been at most
what one replica fewer takes at the target, and that one fewer would not want one more at once; never below `min_replicas` (at least 1). The newest replica is removed:
the gateway first stops sending it requests, waits until nothing is in flight on it (at most 30 minutes), then its
row goes and its agent stops it. Nothing changes while an edit restarts the replicas, a replica's machine is
offline, or within 2 minutes after the deployment was started, woken or changed. Requests in an asleep
deployment's wake line are not part of the load: the wake starts its replicas already, and once one is ready they
move on to the normal path, where they count.

`GET /api/deployments` and `GET /api/deployments/{id}` give each deployment an `autoscale` object:

| Field | What it is |
|---|---|
| `on`, `min`, `max`, `target`, `scale_up_seconds`, `scale_down_minutes` | The setting (the defaults when not set) |
| `capacity` | Its `concurrency` (1 when it has none) |
| `replicas`, `ready` | Its replicas now (not ended), and those ready |
| `load`, `per_replica` | The average load over `scale_up_seconds`, and that per ready replica (not drained); `null` until sampled |
| `wanted` | What the load asks for, within the bounds |
| `draining` | The replica being drained: `{replica, since, in_flight}`, or `null` |
| `room` | Why the one more it wants does not fit now (*Wants 3 replicas, room for 2: …*), or `null` |
| `paused` | Why it does not scale right now (*an edit is restarting its replicas*, *a replica's machine is offline*, *it was started, woken or changed less than 2 minutes ago*), or `null` |
| `last` | The last decision `{at, text}` the autoscaler made, or `null` |

With several servers on one database (enterprise, 1.8.0) the autoscaler runs on the leader, and every server shows
the leader's `load`, `wanted`, `draining`, `room`, `paused` and `last` (reported about every second; `per_replica`,
`ready` and `in_flight` are counted where the page is answered).

Every decision is an event of the deployment (kind `scaled`): *Scaled up to N: …*, *Wants N replicas, room for
M: …* (once while it does not fit), *Draining replica N: …*, *Kept replica N: …*, *Removed replica N after
draining for … s*, *Asleep with N replicas (its minimum)*. They are not audited. The load samples, drains and
decisions live in the server's memory: after a restart the windows start again and no replica is removed by a
drain that was under way.

## LoRA adapters through the API

(1.7.2) A LoRA adapter is a catalog model with `task` `adapter` and a `base`: the catalog model it runs on
([Serve LoRA adapters](how-to.md#serve-lora-adapters)). The same requests as the console, for admins (deployments: admins
and operators), with a console session and the `X-Forgeyard: 1` header on writes.

`POST /api/models/inspect` with an adapter's repository answers `meta.adapter` (`{peft_type, rank, alpha,
target_modules, base_model}`, from its `adapter_config.json`), `suggestion: null` and `bases`: the names of the catalog
models it can be added for. `POST /api/models` adds it with `"base": "<catalog model>"` (name or id); `task` may be
left out or be `adapter`. A model's `adapter` and `base` (`{id, name}`) are set for adapters and `null` for other
models.

`POST /api/deployments` and `POST /api/deployments/estimate` take `adapters`: up to 16 `{model, served_name}`, the
model an adapter of the deployment's model (name or id), `served_name` the model name it answers to (default: its
catalog name). `GET /api/deployments/{id}` lists them as `adapters: [{served_name, model: {id, name, title, source},
rank}]`. Each has a route in `GET /api/routes` with `adapter: {id, name, deployment_id}`; its tiers can be changed like
any route's, and it goes away with the deployment or when the adapter is taken off it.

vLLM starts with `--enable-lora --max-loras <adapters> --max-lora-rank <rank> --lora-modules <name>=<path>…`. The
recipe field `lora_args` says how: a recipe without it serves no adapters.

| Status | `code` | When |
|---|---|---|
| 422 | `not_an_adapter` | Added with a `base`, but the repository is not a LoRA adapter; or a deployment names a model that is not an adapter |
| 422 | `is_an_adapter` | Added with a `task` other than `adapter` |
| 422 | `adapter_base_required` | An adapter added without `base` |
| 422 | `adapter_base_mismatch` | `base` is not a safetensors chat model of the repository the adapter names; or a deployment names an adapter of another model |
| 422 | `adapter_not_lora`, `adapter_not_supported`, `adapter_rank` | The adapter is not LoRA; uses what vLLM refuses (DoRA, `modules_to_save`, trained biases, a layer replication, another initialisation); or its rank is above 512 |
| 422 | `adapters_not_supported` | The deployment's engine serves no adapters (only vLLM does) |
| 422 | `duplicate_adapter`, `bad_served_name` | An adapter listed twice; a model name that is not letters, digits and `. _ : / -` (at most 128) |
| 422 | `bad_task` | A change of `task` to or from `adapter` |
| 409 | `served_name_taken` | An adapter's model name is the deployment's, another adapter's or another route's |
| 409 | `model_in_use` | Deleting an adapter that deployments serve |
| 409 | `base_has_adapters` | Deleting a model whose adapters are in the catalog |
| 409 | `adapter_route` | Deleting an adapter's route on its own (`DELETE /api/routes/{id}`) |
| 404 | `base_not_found`, `model_not_found` | No such catalog model for `base`, or for an adapter of a deployment |

A machine takes a deployment with adapters only when its agent fetches them (1.7.2 or later); otherwise its
`reason` says so.

## Fine-tuning through the API

(1.8.1) Training datasets and LoRA/QLoRA training jobs, with the field names of OpenAI's fine-tuning API. Each job
names the [trainer recipe](#trainer-recipes) that runs it, and runs on a machine whose agent trains (below). There is no
`/v1/fine_tuning` endpoint: these are
console requests, with a console session and the `X-Forgeyard: 1` header on writes. Times are Unix seconds.

**Who.** Admins and operators train, as they deploy ([Teams](concepts.md#teams)). A dataset or a job belongs to a
team (`team`, its name: admins and the team's operators and managers make it) or, without one, to the person who made
it (admins and operators). Admins see every one; a team's operators and managers see the team's; a person sees their
own. Anyone else gets 404 for it, as if it did not exist.

| Request | What |
|---|---|
| `POST /api/training/datasets` | Upload a dataset: the body is the JSONL file; `?name=` (default: the file name), `?team=`, header `X-Filename`. Answers 201 with the dataset |
| `GET /api/training/datasets` | `{"datasets": [...]}`, newest first |
| `GET /api/training/datasets/{id}` | `{"dataset": {...}}` |
| `GET /api/training/datasets/{id}/rows` | `{"object": "list", "data": [{"messages": [...]}, ...], "has_more"}`: the first rows as stored (an alpaca file's rows converted to chat); `limit` (1-20, 5). The console's preview |
| `DELETE /api/training/datasets/{id}` | Deletes it and its file. Refused while a job that is not finished uses it |
| `POST /api/training/jobs` | Make a job (below). Answers 201 with the job |
| `GET /api/training/jobs` | `{"object": "list", "data": [...], "has_more"}`, newest first; `limit` (1-100, 20) and `after` (a job's id) |
| `GET /api/training/jobs/{id}` | The job |
| `POST /api/training/jobs/{id}/cancel` | Cancels a job that is not finished; answers the job |
| `POST /api/training/jobs/{id}/retry` | A `failed` job back to the queue, the same job: from its checkpoint while it is kept, else from step 0 (below). Who may: as cancel; answers the job |
| `POST /api/training/jobs/{id}/restart` | Start over from step 0 on any machine: a `failed` job, or a `queued` one that waits for the machine with its checkpoint. Who may: as cancel; answers the job |
| `GET /api/training/jobs/{id}/events` | `{"object": "list", "data": [...], "has_more"}`, newest first; `limit` (1-100, 20) and `after` (an event's id). Only `message` and `metrics` events |
| `GET /api/training/jobs/{id}/system` | The job's system samples (below): `{"object": "list", "data": [...], "total", "thinned"}`, oldest first, at most 2,000; a longer job's are evenly thinned (the first and the last kept), `total` counts every stored sample |
| `GET /api/training/trainers` | `{"object": "list", "data": [...]}`: the [trainer recipes](#trainer-recipes) a job may name, the built-in `trl-lora` first. Everyone signed in |
| `GET /api/training/settings` | The training window and how long a failed job's checkpoints are kept: `{"run_window", "open", "opens_at", "failed_checkpoint_days"}` (below). Everyone signed in |
| `PUT /api/training/settings` | `{"run_window": {"start": "HH:MM", "end": "HH:MM", "tz": "<time zone>"}}` or `{"run_window": null}`, and/or `{"failed_checkpoint_days": <0-90>}`; only the fields named change; answers like `GET`. Admins only |

**Datasets.** One JSON object per line, every line in one format; blank lines are skipped. *Chat*, OpenAI's format:
`{"messages": [{"role": "system", "content": "..."}, {"role": "user", ...}, {"role": "assistant", ...}]}`. A system
message may come first only; then user and assistant take turns, starting with the user, with at least one assistant
turn. Only `role` and `content` are kept. *Alpaca*: `{"instruction", "input", "output", "system"}`, `input` and
`system` optional; it is converted to chat on upload (the system message, the user's turn with the instruction and,
on the next line, the input, then the output as the assistant's turn). A file needs at least 10 examples and is at
most 200 MiB. It is stored as chat JSONL in the data directory (`datasets/`, readable only by the server's account).

A dataset: `{id, object: "training.dataset", name, filename, format (what was uploaded: chat or alpaca), rows, bytes,
sha256 (of the stored chat file), report: {roles: {system, user, assistant}, longest_row_chars}, team, created_by,
created_at}`.

```bash
curl -s --cacert forgeyard-ca.pem -b fy.cookies -H "X-Forgeyard: 1" -H "X-Filename: sql.jsonl" \
  --data-binary @sql.jsonl "$SERVER/api/training/datasets?name=sql-answers&team=ml"
```

**Jobs.** The request takes `model` (the base: a catalog model's name or id, a safetensors chat model from Hugging
Face), `training_file` and optional `validation_file` (dataset ids), `suffix` (1-64 letters, digits, `.`, `_`, `-`),
`seed` (0 to 2147483647; random when left out), `metadata` (up to 16 pairs of text), `team`, `trainer` (a
[trainer recipe](#trainer-recipes); default `trl-lora`), `preemptible` (default `true`; only an admin may set `false`,
see below), and `method`:

```json
{"type": "supervised", "supervised": {"adapter": "qlora", "hyperparameters": {"n_epochs": 3, "lora_rank": 16}}}
```

`adapter` is `lora` (16-bit base, the default) or `qlora` (4-bit base). Each hyperparameter is `"auto"` (the default:
the trainer's choice when the job starts) or a value: `n_epochs` 1-50, `batch_size` 1-256, `learning_rate_multiplier`
above 0 up to 10, `lora_rank` one of 1, 8, 16, 32, 64, 128, 256, 320, 512 (the ranks vLLM serves), `lora_alpha`
1-1024, `lora_dropout` 0-0.5.

A job is OpenAI's `fine_tuning.job`: `{id ("ftjob-..."), object, created_at, finished_at, model, fine_tuned_model,
status, training_file, validation_file, hyperparameters, method, result_files, trained_tokens, error, seed, suffix,
metadata, estimated_finish}`, plus `team`, `created_by`, `started_at`, `trainer`, `preemptible` and `estimate` (the memory the job was placed with: `{device, amount, parts, variant}`, each part `{label, bytes, detail, key, vars}`: `key` names the part and `vars` holds the numbers in `detail`; `null` until it first runs). `status`: `queued`, `running`, `succeeded`,
`failed` or `cancelled`; `pending_approval` only when an extension holds new jobs for approval (the enterprise
edition). An event: `{object: "fine_tuning.job.event", id ("ftevent-<n>"), created_at, level (info, warn, error),
type (message, metrics), message, data}`. A `message` event's `data` carries `code` (`created`, `pending_approval`,
`started`, `requeued`, `stopping`, `window_stopping`, `waiting`, `window_waiting`, `no_trainer`, `finished`, `failed`,
`recipe_gone`, `base_gone`, `cancelled`) and the values in its message, for a client that words it itself.

**System samples** (1.8.1). While a job runs, the server keeps one sample of its machine every 15 seconds at most,
from the heartbeats the agent already sends (no agent update): events of type `system`, which the events list never
answers. Each item of `GET /api/training/jobs/{id}/system` is `{at, device, ...}`, `at` in Unix seconds (to the
millisecond). A GPU job: `device` `gpu`, `gpus` (the cards the job holds: `[{key, index, used, total, utilization}]`,
bytes and percent, null where the agent reports none) and `replica_memory` (the bytes the job's own processes hold on
them), or `replica_memory: null` with `replica_memory_code` saying why (`not_reported`: the agent is older than 1.7.2;
`no_reading`, or the agent's own code as on a deployment's page). A CPU job: `device` `cpu` and `cpu_utilization` (the
whole machine's, in percent; agents report no process RAM).

**Where and how a job runs.** Every 5 seconds the server places queued jobs, oldest first, on an online machine
whose agent trains (1.8.1 and later: an older agent is never sent a job), on the job's team's machines when the team
has some, trying the machine of the job's last attempt first. There the first variant of the trainer recipe that
matches the hardware, trains the job's method and fits runs the job: a GPU variant takes one whole card with the
training estimate free (the job's `estimate`), a CPU variant holds the estimate in the machine's RAM. While no machine
fits, the job stays `queued` with an event saying why. The agent downloads the base model as for a deployment, fetches
the dataset from the server (`GET /agent/v1/training/<replica>/train.jsonl`, with its machine credential, checked
against its SHA-256), and keeps the job's files in its model cache (`training/<job>/`) until the job is finished.
When the job starts, `hyperparameters` show the numbers it runs with. Its events: `Started on <machine> (...)`;
while the machine downloads the base model or pulls the trainer image before the first step, one event for each
(`data.code` `preparing`, `phase` `model` or `image`, `machine`, `bytes` or null while the size is not known yet);
then `metrics` events (`data`: `step`, `total_steps`, `train_loss`, `valid_loss`, `epoch`, `learning_rate`,
`grad_norm`), at most one every 10 seconds plus each evaluation, the last step, and the step a stopped job stopped on
(that one needs a 1.8.1 agent); a line the agent sends again is not stored twice. A `Stopping: ...` event (a
deployment, the training window) says what the job resumes from: its checkpoint's step (`resume_step`), the
checkpoint the trainer saves as it stops (`resume_from` `stop`: training had begun, no checkpoint yet), or step 0
(`resume_from` `start`: the trainer was still loading). Exit 0: `succeeded`, with
`trained_tokens`; exit 75 (the trainer saved a checkpoint and stopped): back to `queued`, resuming from
`checkpoint_step` on that machine; anything else: `failed`, `error.code` `training_failed` and in `error.message` the
reason and the last 20 lines of the trainer's log. Cancelling a running job stops its trainer (after the recipe's
`stop_grace`). A job's GPU time (a CPU job's RAM time) is counted in the usage rows as `training job <id>`.

**The adapter.** When the trainer exits 0 the agent sends the adapter to the server (`POST
/agent/v1/training/<replica>/adapter/<file>`), which keeps it in `data_dir/adapters/` and adds it to the model catalog
for the job's base: task `adapter`, `kind` `trained`, named `<base>-<suffix or ft>-<6 characters of the job id>` (for
example `smollm2-135m-sums-ab12cd`). Only then is the job `succeeded`; its `fine_tuned_model` is that name while the
entry is in the catalog, and its last event says so. Deploy it like any adapter: a vLLM deployment of the base with
`adapters: [{"model": "<name>"}]` serves it at `/v1` under its served name. The machine fetches it from the server
(`GET /agent/v1/training/adapter/<model id>/<file>`, its machine credential), so it does not need Hugging Face for it;
only machines whose agent trains (1.8.1 and later) are places for such a deployment. A trained adapter cannot be
downloaded ahead (`trained_adapter`); removing it from the catalog removes its files. Backups do not include
`data_dir/adapters/` yet.

**Serving comes first.** A running job is preemptible unless an admin created it with `preemptible: false`. When a
deployment's replica fits on no machine (a new deployment, more replicas, a deployment waking up or placed again),
the server looks at the room preemptible jobs hold: on the machine it would choose once they stop, it stops the
fewest of them that make the replica fit, newest first (they lost the least work). The replica is placed there at
once; its `placed` event names the jobs it stops, and so does each placed replica of the estimate's preview
(`stops_training`, for the machines you see). Each job gets a `warn` event (`Stopping: deployment <name> needs
<machine>; ...`), its trainer gets the recipe's `stop_grace` to save a checkpoint, and the agent starts the serving
replica only after the trainer has exited. The job then goes back to `queued` (`Back in the queue: a deployment needed
its machine; it resumes from step <n>`) and resumes from its checkpoint on that machine once there is room again (see
*Where a job with a checkpoint runs*, below). A job with `preemptible: false` is never stopped this way; a deployment that
would need its room waits or is refused like any deployment that does not fit.

**The training window.** An admin may limit training to some hours of the day for the whole server, for example
nights: `PUT /api/training/settings` with `{"run_window": {"start": "20:00", "end": "08:00", "tz": "Asia/Taipei"}}`
(`tz` is `UTC` when left out; the window runs over midnight when the end is before the start; `null` removes it).
Without a window jobs run at any time. `GET` answers `run_window`, `open` (now) and `opens_at` (Unix seconds, while it
is closed). Outside the window no job starts: a queued job has an event `Waiting for the training window: it opens at
<HH:MM> (<tz>).` When the window closes, each running preemptible job gets a `warn` event (`Stopping: the training
window (<start> to <end>, <tz>) is closed now; ...`), its trainer gets `stop_grace` to save a checkpoint, and the job goes back to
`queued` (`Back in the queue: the training window closed; it resumes from step <n>`); it resumes from that checkpoint
when the window opens again. A job with `preemptible: false` runs to its end.

**Where a job with a checkpoint runs** (1.8.1). A checkpoint is only on the machine of the job's last attempt. A queued
job with `checkpoint_step` runs only on that machine: while it is online the job waits for room there; while it is
offline the job waits for it to come back. Its event says so (`data.code` `checkpoint_waiting`, with `machine`, `step`,
`online` and, while it is offline, `until`): `Waiting for <machine>, which holds its checkpoint at step <n>: ...`. When
the machine was removed or revoked, or has been offline longer than `failed_checkpoint_days` (below) counted from when
the job stopped, the checkpoint counts as lost: the job starts from step 0 on any machine, with a `warn` event
(`data.code` `checkpoint_lost`, `reason` `machine_removed` or `expired`). A job never says it resumes from a step on a
machine that does not have that checkpoint. The owner can start over at once instead (`POST …/restart`).

**Retry a failed job.** A failed job's machine keeps its checkpoints for `failed_checkpoint_days` (7 unless an admin
changes it: `PUT /api/training/settings` with `{"failed_checkpoint_days": 14}`, a whole number from 0 to 90; 0
deletes them as soon as a job fails, as before 1.8.1); after that the machine deletes them. `POST
/api/training/jobs/{id}/retry` puts a `failed` job back in the queue: the same id, its metrics, events and GPU hours
kept, `error` and `finished_at` cleared, and an event `Retried by <user>; it resumes from step <n> on <machine>.`
(`data.code` `retried`, `resume_step`, `machine`), or `...; no checkpoint left, it starts from step 0.` (`resume_step`
null, `reason` `expired`, `machine_removed` or `none`). It then waits for that machine as above. `POST …/restart`
drops the checkpoint and runs from step 0 on any machine (`data.code` `restarted`, `dropped_step`). After such a
fresh start (start over, a retry with no checkpoint left, a lost checkpoint) the job's directory on the machine gets a
new name, `<job id>R<n>`, so a trainer that lands on the old machine never finds the old checkpoint; the old
directory is no longer kept and the agent removes it. Retries are by
hand; nothing is retried on its own. A job answers `checkpoint` (where it would resume from: `{"step", "machine",
"online", "kept_until"}`, or null) and, when it is failed, `retry_refused` (`{"code", "message"}` or null). Every
job answers `run_seconds`: how long it trained, the sum of its attempts' spans from the attempt's first `metrics`
event (its first step) to the event that took it off its machine (null before it first starts, 0 while its first
attempt prepares), so neither the time a failed job sat before a retry nor the time spent downloading the base model
or pulling the trainer image is counted. After `restart` only the attempts after it count (0 until the new attempt
reaches a step); a `retry` keeps counting the attempts before it. The download is one `preparing` event per phase per attempt. A job waiting for a machine stores one waiting event per reason; the free memory, cores or cards in the text
are the figures of the moment the event was stored.

The audit log records `training.dataset_uploaded`, `training.dataset_deleted`, `training.job_created`,
`training.job_cancelled`, `training.job_retried` (with `resume_step`), `training.job_restarted` (with `was` and
`dropped_step`) and `training.settings_changed` (the fields that changed, before and after).

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_json`, `not_object` | A line is not JSON, or not a JSON object (`line`: its number, from 1) |
| 400 | `unknown_format`, `mixed_formats` | A line is neither chat (`messages`) nor alpaca (`instruction`, `output`); or its format is not the file's |
| 400 | `invalid_messages`, `bad_role`, `invalid_content` | `messages` is not a list of objects; a role other than system, user, assistant; content that is not text or is empty |
| 400 | `bad_role_order`, `no_assistant_turn` | A system message after the first message, or user and assistant not taking turns from the user; no assistant message |
| 400 | `invalid_alpaca` | `instruction` or `output` missing or empty; `input` or `system` not text |
| 400 | `too_few_examples` | Fewer than 10 examples |
| 413 | `file_too_large` | Over 200 MiB |
| 403 | `forbidden`, `not_team_operator` | Not an admin or an operator; not an operator of the team named |
| 403 | `not_admin` | `preemptible: false` from someone who is not an admin (`param`: `preemptible`) |
| 404 | `team_not_found`, `dataset_not_found`, `job_not_found`, `model_not_found` | No such team (or one you are not in), dataset, job or catalog model you can see |
| 404 | `trainer_not_found` | No trainer recipe of that name |
| 409 | `dataset_in_use` | Deleting a dataset that a job that is not finished uses (`jobs` names them) |
| 409 | `job_finished` | Cancelling a job that has succeeded, failed or been cancelled |
| 409 | `job_not_failed`, `cannot_restart` | 1.8.1: retrying a job that is not failed; starting over a job that is neither failed nor queued waiting for the machine with its checkpoint |
| 409 | `dataset_gone`, `base_gone`, `recipe_gone` | 1.8.1: retrying or starting over a job whose dataset was deleted, whose base model left the catalog or whose trainer recipe no longer exists |
| 422 | `model_not_trainable` | The base is not a safetensors chat model from Hugging Face |
| 422 | `model_lacks_num_hidden_layers`, `model_lacks_hidden_size`, `model_lacks_vocab_size`, `model_lacks_parameter_count` | 1.8.1: the base's catalog entry lacks that size (from its `config.json` or safetensors headers), so the memory estimate cannot be made. An entry added before 1.7.2 has no `intermediate_size`; that one is worked out from the parameter count, as for adapter slots |
| 422 | `bad_failed_checkpoint_days`, `no_settings` | 1.8.1: `failed_checkpoint_days` is not a whole number from 0 to 90; a `PUT /api/training/settings` that names no field |
| 422 | `bad_run_window` | `run_window` is not `{"start": "HH:MM", "end": "HH:MM", "tz"}` with a different start and end and a known time zone, or null |
| 422 | `unsupported_method`, `invalid_hyperparameter` | A method other than supervised LoRA or QLoRA; a hyperparameter that is unknown or out of its range (`param` names it) |
| 422 | `method_not_supported` | The trainer does not list the adapter (`lora` or `qlora`) in its `methods` |
| 422 | `invalid_suffix`, `invalid_seed`, `invalid_metadata`, `invalid_after` | A field outside the limits above; an `after` that is not an event's id |

A failed job's `error.code`: `training_failed` (the trainer exited with another code, or the adapter could not be sent),
`adapter_missing` (the trainer succeeded but the adapter is not on the server), `adapter_invalid` (an adapter vLLM would
not serve for the base: not LoRA, DoRA, trained on another model, weights that are not safetensors), `not_found` (its
trainer recipe or base model was removed), `estimate_failed` (the base lacks the sizes the estimate needs).

## Teams through the API

Teams (1.6.1; [Teams](concepts.md#teams)). A team's `name` follows the username rule (2-64 characters: `a-z`, `0-9`,
`.`, `_`, `-`); `title` is what pages show.

| Request | Who | What |
|---|---|---|
| `GET /api/teams` | everyone | Admins: every team; others: the teams they are in. Each has `my_role` (`member`, `operator`, `manager` or `null`), `can_manage`, counts of `members`, `managers`, working `keys` and `deployments`, and `budget` (this month's spend) |
| `POST /api/teams` | admins | `{"name", "title", "budget_micros"}`; 201. `422 bad_team_name`, `409 team_name_taken` |
| `GET /api/teams/{name}` | admins and members | The above with `member_list`, `deployment_list`, for admins and managers `key_list`, and `machine_list` (`[{id, name, status}]`; `null` for a member who is not an operator or manager). Someone outside the team gets `404 not_found` |
| `PATCH /api/teams/{name}` | admins | `name`, `title`, `budget_micros` (micro-USD a month; `null`: none). A field left out keeps its value |
| `DELETE /api/teams/{name}` | admins | `409 team_has_keys` (with `keys`) while one of its keys works; `409 team_has_deployments` (with `deployments`) while a deployment belongs to it. Its revoked and expired keys go with it |
| `PUT /api/teams/{name}/members/{username}` | admins; managers | `{"role": "member"}`, `{"role": "operator"}` or `{"role": "manager"}`. Managers add people as members only: anything else is `403 admins_only`. `404 no_such_user`; a member who is not a manager gets `403 not_team_manager` |
| `DELETE /api/teams/{name}/members/{username}` | admins; managers | Managers remove members, not managers (`403 admins_only`). `404 not_a_member` |

Elsewhere:

- `POST /api/keys` with `"team": "<name>"` makes a team key (the team's managers and admins; `403 not_team_manager`
  for a member, `404 team_not_found` outside the team). Every key answer has the key's `team` (`{id, name, title}` or
  `null`) and `created_by`; a team key's `user` is `{"id": null, "username": null}`. `GET /api/keys` also lists the
  keys of the teams you manage, and `teams`: the teams you may make keys for.
- `POST /api/deployments` and `PATCH /api/deployments/{id}` take `team` (a name; `null` on a change: none). Since
  1.7.1 the caller must be an operator or manager of that team (`403 not_team_operator`; `404 team_not_found`
  outside it); a deployment in no team needs an operator of any team or a person who may deploy on shared machines (`pool_operator`). A machine the caller
  cannot see is `404 machine_not_found`. A deployment answers `team` and `can_manage`; its team's operators and
  managers stop, start, change (engine version and extra args included) and delete it; others get `403 forbidden`.
- `PUT /api/machines/{id}/teams` with `{"teams": ["<name>", …]}` (admins, 1.7.1): the teams the machine belongs to
  (`[]`: none, the shared pool). `404 team_not_found`. Audit action `machine.teams_changed` with `before` and `after`.
  A team with machines places its deployments only on them; a team without machines and a deployment without a
  team place anywhere.
- Who sees a machine (1.7.1): admins see all. A team's operators and managers see that team's machines, and every
  operator (of any team, or with `pool_operator`) also sees the machines in no team. Others see none: a hidden
  machine answers `404 not_found`, and where an answer names one (a replica, an event, a download, a request) its
  machine fields are `null` and its name, host name and address are replaced. Non-admins never get a machine's
  `hostname`, `ip`, `runtime_info`, network settings or endpoint addresses.
- `GET /api/usage` and `GET /api/usage/series` take `team=<name>` (admins and the team's managers; else `403
  not_team_manager` or `404 team_not_found`), and `group=team` / `split=team`. `GET /api/usage` answers `team` and
  `teams` (the teams whose usage you may see).
- `GET /api/budgets` lists `teams` with their budgets: the ones you manage, or every team for admins with
  `?everyone=true`.

GPU hours (1.6.1, [GPU hours](concepts.md#gpu-hours)):

- `GET /api/usage/gpu?days=7&group=deployment` (`days` 1-366; `group` `deployment`, `team`, `machine` or `gpu_model`;
  `team=<name>`): `{from, to, days, group_by, total, rows, team, teams, everything, counting_since}`. Each row and the
  total have `gpu_ms` (GPU-milliseconds, weighted by share), `busy_ms` (the busy part of it), `busy_share` (`busy_ms` ÷
  `gpu_ms`, `null` without GPU time), `ram_mib_ms` and `cpu_busy_ms` (CPU replicas); rows by GPU model also `vendor`.
  Admins and people who may deploy on shared machines (`pool_operator`) see every deployment's, or one team's with `team=`; a team's managers only their team's, with
  `team=` (`403 not_team_manager` for a member, `404 team_not_found` outside the team, `403 forbidden` without
  `team=`). `422 bad_group`. `counting_since`: when this server started counting (time before it is not counted).
- `GET /api/deployments/{id}` has `usage.gpu`: this UTC month's `gpu_ms`, `busy_ms`, `busy_share`, `ram_mib_ms`,
  `month` and `counting_since`.

Audit actions: `team.created`, `team.changed` (with `changes`), `team.deleted`, `team.member_added`,
`team.member_changed`, `team.member_removed`. `api_key.created`, `api_key.changed`, `api_key.revoked`,
`deployment.created` and `deployment.changed` name the `team`. A team's budget alerts have `scope: team`.

## A machine's model cache through the API

For a console session, like the other `/api` requests (writes also send the `X-Forgeyard: 1`
header). Everyone signed in can look; admins and operators can remove.

| Request | What it does |
|---|---|
| `GET /api/machines/{id}/cache` | The models in that machine's cache, as its agent last reported them |
| `POST /api/machines/{id}/cache/remove` with `{"key": "<key>"}` | Removes one entry: a revision, one GGUF file of it, a URL model or an engine |
| `POST /api/machines/{id}/cache/remove-partial` | Removes what unfinished downloads left |

The listing has `free_bytes` and `total_bytes` (the cache's disk), `used_bytes` (what the cache takes
on it, counting shared files once), `partial_bytes` and `partial_files`, `sizes` (false for an agent
older than 1.4, which lists only keys) and `remove_note` (why nothing can be removed now, or `null`).
`models` lists each entry:

| Field | What it is |
|---|---|
| `key` | What to send to remove it: `hub/models--<org>--<name>@<commit>` for a Hugging Face revision, `url/<id>` for a single file from a URL |
| `kind` | `hf` or `url` |
| `repo`, `revision`, `file` | The repository and commit, or the file name of a URL model |
| `bytes`, `files` | Its size and number of files. A file that two revisions share counts in both |
| `parts` | For a revision with GGUF files: each file (a split model once, with all its parts) with its own `key`, `bytes`, `catalog` and `used_by`. Removing the last one removes the revision |
| `catalog` | The catalog models it is |
| `used_by` | The deployments on that machine that use it |

`engines` lists the engine archives (`key` `engine/<first 16 hex digits of the archive's SHA-256>`,
`name`, `bytes`, `used_by`). A removal answers `freed_bytes` (what was freed on the disk) and the
listing afterwards (`cache`).

| Status | `code` | When |
|---|---|---|
| 409 | `model_in_use` | A deployment on that machine uses it; `in_use` names them. The agent checks again before it deletes anything |
| 409 | `cache_busy` | A download of that model (or, for partial downloads, any download) is in progress there |
| 409 | `machine_offline`, `agent_too_old`, `agent_no_answer` | The agent is not connected, does not support removing (before 1.4), or did not answer within a minute |
| 409 | `agent_on_other_server` | Several servers (enterprise, 1.8.0): the machine is online, but its agent is connected to another server |
| 409 | `cache_remove_failed` | The agent could not delete it; the message says why |
| 404 | `not_in_cache` | The machine does not report that key |
| 403 | | Not an admin or an operator |

Each removal is audited as `model.cache_removed` with the machine, the key, the model and
`freed_bytes`. Behind it is the agent protocol feature `cache_admin` (agents from 1.4): the agent
lists its cache with sizes, removes on request, and refuses while a replica there uses the files or
while one of their downloads runs.

## Download a model ahead through the API

For a console session, like the other `/api` requests (writes also send the `X-Forgeyard: 1`
header). Everyone signed in can look; admins and operators start and cancel downloads.

| Request | What it does |
|---|---|
| `GET /api/downloads/targets?model_id=<id>&recipe=<name>&engine=true` | Each machine, and whether it can take this model (and the recipe's engine) |
| `POST /api/downloads` with `{"model_id": <id>, "machine_ids": [<id>, …], "engine": true, "recipe": "<name>"}` | Starts a download on each machine that can take it; `engine` is on by default, and `recipe` defaults to the first recipe that serves the model |
| `GET /api/downloads/targets?recipe=<name>` | (1.5.2) Without `model_id`: each machine, and whether it can take this engine alone |
| `POST /api/downloads` with `{"recipe": "<name>", "machine_ids": [<id>, …]}` | (1.5.2) Without `model_id`: the engine alone (the image or program of the variant each machine would run) |
| `GET /api/downloads?model_id=<id>&machine_id=<id>&engine=<name>` | The downloads under way first, then the finished ones (the last 100); `engine`: only those of that engine alone |
| `POST /api/downloads/{id}/cancel` | Cancels one under way; its agent stops it at once and keeps what is on disk |
| `PUT /api/machines/{id}/fetch-via` with `{"fetch_via": "auto"}` | Admins only: how that machine fetches models and engine archives: `auto` (directly, through the server after a network failure), `server` (always through the server) or `direct` (never through it). Its agent gets the new way at once |

Each machine in `targets` has a `state`: `ok`, `cached` (already there), `downloading`, `too_old` (an
agent before 1.4), `no_cache`, `offline`, `no_space` (the model plus a 1 GiB margin is more than the
cache's free disk), `revoked` or (1.5.2, an engine alone) `no_engine` (no variant of it runs there), with a `note` saying why; `need_bytes` and `free_bytes`; and, with
the engine, `variant` and `engine` (`kind` `archive` or `image`, `name`, `cached`), or `engine_note`
when no variant of the recipe runs there; and `via`, how the model would come (`direct`, `auto` or
`server`), with `from_machine` (1.4.1) naming the machine that would send it through the server, or null. The variant is the one the machine would run: a GPU variant
when it has an allowed card that the variant supports, else a CPU one, and one its runtime can run.

A download has `id`, `model` (null for an engine alone), `engine_only` (1.5.2), `machine` (with `connected`: its agent is connected to a server; 1.8.0, with several servers, to any of them), `file`, `recipe` (null: the model only),
`state` (`queued`, `downloading`, `done`, `failed` or `cancelled`), `download` (the progress, the same
shape as a deployment replica's, with `via: "server"` while the bytes come through the server),
`reason`, `via` (`direct`, `server` once it came through the server, or `machine` once the model came from
another machine's cache through the server, with `source: {id, name}`), `requested_by`,
`created_at`, `finished_at` and `waiting` (the machine is offline). Finished ones are kept 30 days, at
most 20 per machine.

| Status | `code` | When |
|---|---|---|
| 409 | `nothing_to_download` | No machine can take it; `skipped` lists each with its `state` and `reason` |
| 409 | `download_finished` | Cancel of a download that already ended |
| 422 | `local_model` | A local model is a directory on the machines: there is nothing to download |
| 422 | `trained_adapter` | An adapter made by a training job: a machine fetches it from the server when a deployment serves it |
| 422 | `recipe_not_compatible`, `bad_fetch_via` | The recipe does not serve the model; a `fetch_via` that is not one of the three |
| 422 | `model_or_engine` | (1.5.2) Neither a model nor an engine named, or `engine: false` without a model |
| 404 | `not_found` | No such model, machine or download |
| 403 | | Not an admin or an operator (not an admin, for `fetch-via`) |

Audit events: `model.download_requested` (one per machine, with the model and the engine),
`model.download_cancelled`, (1.5.2) `engine.download_requested` (one per machine, with `recipe`, `version`, `variant`
and `engine`, the image or archive) and `engine.download_cancelled`, `node.fetch_via_changed`, and `model.checksum_recorded` when the SHA-256 of
a URL model is recorded: a single GGUF file from a URL has no published checksum, so the first one an
agent computes after a complete download is kept in the catalog entry (`files[0].sha256` of the model's
metadata, with `sha256_from`, the machine, and `sha256_at`), and every later download must match it. A
different one reported later is logged and never replaces it.

Behind it is the agent protocol feature `prefetch` (agents and servers from 1.4). The server lists each
queued or downloading row in `desired.downloads`, beside the replicas: `{id, model, engine?, image?,
image_ids?}` (a Hugging Face model's block carries the server's token for gated repositories, kept in
memory only, as for replicas). The agent fetches it with the code a replica's download uses (the same
locks, resume from partial files, checksums and cancel; an image with the pull progress of 1.3.1),
starts nothing, runs at most two at a time and reports `status.downloads` (`{id, state, reason,
download}`); a download missing from the next list is cancelled. Migration `0015` adds the table
`model_downloads` and the column `nodes.fetch_via` (`auto` for every existing machine).

(1.5.2) An engine alone is a row without a model: its item in `desired.downloads` has no `model` block, only the
`engine` archive (with its SHA-256) or the `image` (with `image_ids`, and `image_relay` where the machine fetches
images through the server; a copy's image by the ids in `image_pins`). Agents with `prefetch` take it as it is. The
engine page (`GET /api/recipes/{name}`) adds `can_download`, `downloads` (that engine's, newest first) and, per
machine, `download` (one under way there), and for a copy `caught_up`: `{builtin, title, version, same}` when its
built-in engine now runs the copy's version or a newer one, else `null`. Migration `0017_engine_downloads` makes
`model_downloads.model_id` nullable (every existing row is unchanged; on SQLite the table is rebuilt, which is safe
because nothing references it); going down deletes the engine-only rows and makes it NOT NULL again.

### Downloads through the server (the relay)

The agent protocol feature `relay` (agents and servers from 1.4). To an agent that lists it, on a
machine whose `fetch_via` is `auto` or `server`, every model block (Hugging Face or URL) and engine
archive block of a desired replica or download carries `relay: {path, mode}`: `mode` is `server`
(always through the server; set so, or `auto` with a network failure to that host remembered in the
last hour) or `auto` (directly first, through the server after a network failure). A `server` model
block carries no `token`. The agent then fetches from its own server, never from a host the server
names:

| Request | What it returns |
|---|---|
| `GET /agent/v1/relay/{replica\|download}/{id}/model/{file path}` | One file of a Hugging Face model |
| `GET /agent/v1/relay/{replica\|download}/{id}/model` | The file of a URL model |
| `GET /agent/v1/relay/{replica\|download}/{id}/engine` | The engine archive of a process variant |

`{id}` is the replica's or the download's id from the desired list. The request carries the machine
credential (`Authorization: Bearer …`) and at most one `Range: bytes=N-` (or `N-M`), which is passed
on to the source; the answer is the source's 200 or 206 with `Content-Length` and `Content-Range`,
streamed and stored nowhere. Browsers (any `Origin`) are refused.

The server serves only what the machine's **current** desired state names: a replica placed there
and wanted running, or a download to it that is queued or under way, and only a file that model
lists. It builds the source URL itself from the catalog entry or the recipe, with its own Hugging Face
token (or the deployment's) and its own model-source rules (`MODEL_ALLOW_PRIVATE_HOSTS`, the URL
hosts). It checks every 2 seconds that the relay is still wanted, and closes it when not.

| Status | `code` | When |
|---|---|---|
| 401 | `credential_refused` | No credential, or a revoked one |
| 403 | `relay_off` | The machine is set to `direct`, or its agent does not speak `relay` |
| 403 | `browser_refused` | The request has an `Origin` |
| 403 | `source_refused` | The source refused access (a gated model without a token that works) |
| 403 | `source_blocked` | The source's address is not allowed by the server's rules |
| 404 | `relay_not_wanted` | Nothing in the machine's desired state has that id, file or engine |
| 416 | `bad_range`, `range_not_satisfiable` | More than one range, or past the end |
| 429 | `relay_busy` | Two relays under way for that machine, or four in all; `Retry-After: 5` |
| 502 | `source_unreachable`, `source_failed` | The server could not reach the source, or it answered an error |

The agent stops on 401, 403 and 404 (with the server's words), waits out 429 without counting it as a
try, and retries the rest like a network error. Its progress then has `download.via: "server"`.

**From another machine** (the protocol feature `relay_source`, agents and servers from 1.4.1). Before the
server opens a model file's source, it asks another machine that has it. The candidates are the other
machines that are connected, whose agent lists `relay_source`, whose reported cache (`model_cache.cached`)
has the model's revision (a URL model: its key, listed in `model_cache.models` with the SHA-256 the server
recorded), and that are not marked for that file. A machine listing the GGUF file's own key comes first,
then the one with fewer sends under way, then the latest heartbeat. The request of the machine that asks
does not change.

The server sends the chosen machine `relay_send {request_id, path, item, offset, length}` over its
WebSocket. `item` describes the file by the digest the server holds: `{kind: "hf", repo, revision, file,
blob, size}` (`blob` is the SHA-256 of an LFS file, else its git blob id) or `{kind: "url", dir, sha256,
size}`. The agent looks it up only among the models it found on its own disk (the revision's marker lists
the file, its snapshot link points at that blob, a regular file of that size inside the cache; a URL model's
marker has that SHA-256), holds the model's files lock while it sends (a removal answers `busy`), and
POSTs bytes `offset` to `offset + length - 1`:

| Request | What it does |
|---|---|
| `POST /agent/v1/relay-send/{ticket}` | The bytes, with the machine credential and `Content-Length` = `length`; answered `{"ok": true, "bytes": n}` once all of them were passed on |

Every answer closes the connection (`Connection: close`), so a source whose send was ended early (the machine
that asked went away, the download was cancelled) stops writing at once.

It then answers `relay_sent {request_id, ok, code, reason, bytes}`, `code` being `not_found`, `busy` (two
sends under way), `corrupt` (a whole file it sent does not hash to its digest) or `failed`. The server
pipes the body into the asking machine's answer through a queue of at most 64 pieces; `Content-Length` and
`Content-Range` are its own, from the file's size. A machine that answers `not_found` or `busy`, or sends
nothing within 10 seconds (it is then not asked for that file for 10 minutes), is skipped for the next
one, then the source on the internet as above. A whole file is hashed on its way, and its last piece held
back until it matches: a machine whose copy does not match is not asked for that file for an hour, the
audit log records `node.relay_copy_refused` (the machine, the file, the machine that asked, both digests),
a deployment's events say so too, and the next request for that file from the machine that asked is
answered whole (200, ignoring its `Range`), so it starts the file over. At most two sends per machine.

| Status | `code` | When |
|---|---|---|
| 401 | `credential_refused` | No credential, or a revoked one |
| 403 | `browser_refused` | The request has an `Origin` |
| 404 | `send_not_found` | No send from this machine with that ticket (another machine's credential, a ticket that ended) |
| 409 | `send_claimed`, `send_ended` | A second POST for the ticket; the send ended before all its bytes were passed on |
| 400 | `send_length` | A `Content-Length` other than the length asked for |

Progress through the server then carries `download.source`, the sending machine's name (set by the server;
an agent cannot), and a download's `via` becomes `machine` with `source: {id, name}`. In the targets of
Download to…, `from_machine` names the machine that would send the model to a machine that gets it through
the server.

**Engine images** (the protocol feature `relay_images`, agents and servers from 1.4). To an agent that
also lists it, a desired replica (beside its `spec`) or download whose engine image is pinned by digest
and recorded in `forgeyard/recipes/images.lock.json` carries `image_relay: {path, mode}` with the same
modes; `path` is `/agent/v1/relay/{replica|download}/{id}/image`. A tag-only image never gets it.

| Request | What it returns |
|---|---|
| `GET /agent/v1/relay/{replica\|download}/{id}/image/manifest` | The recorded manifest of the machine's platform (from its agent's `platform.arch`), the registry's exact bytes, with `Docker-Content-Digest` and `Forgeyard-Platform` (`linux/amd64`) |
| `GET /agent/v1/relay/{replica\|download}/{id}/image/blobs/{digest}` | That manifest's config or one of its layers, by digest; `Range` as above |

The server fetches the manifest by its recorded digest and refuses it unless its bytes hash to it and
it names the recorded config; it keeps it in memory. Blobs come from the registry's API with an
anonymous pull token (Docker Hub, GHCR, quay.io and other registries that hand them out), through the
same egress rules as model files; the token is dropped when the registry redirects to its CDN. A whole
blob is hashed on its way through and its last piece is sent only when the hash matches. The agent
checks the manifest's digest against the recorded ids, every blob against its digest, the config's
content id against the recorded ones and its architecture against the machine's, then loads an
archive that holds an OCI image layout (`oci-layout`, `index.json`, `blobs/sha256/…`) and the classic
`manifest.json`, tags it `repo:tag` and runs the `image_ids` check on it. Its progress is a
`download` with `phase: "image"`, `layers`, `layers_done`, `via: "server"`, and `unpacking` while it loads.

| Status | `code` | When |
|---|---|---|
| 403 | `relay_off` | The machine is set to `direct`, or its agent does not speak `relay_images` |
| 404 | `relay_not_in_image` | The digest is not the config or a layer of that manifest |
| 409 | `relay_image_not_pinned` | The image is not pinned by digest with recorded ids: upload it instead |
| 409 | `relay_no_platform` | The image has no build for the machine's architecture |
| 502 | `source_failed` | The registry's manifest does not hash to the recorded digest, or names another config |

### Uploading an image file to a machine

`POST /api/machines/{id}/images` (admins). The body is the file `docker save` or `podman save` wrote,
gzip-compressed or not, with `Content-Length` (411 without it) and at most `IMAGE_UPLOAD_MAX_GB`
(413); `X-Filename` (URL-encoded) names it in the audit log. The server sends the agent `image_load
{request_id, path, size, name}` (protocol feature `image_load`); the agent fetches `GET
/agent/v1/image-upload/{ticket}` with its credential (once; another machine's credential gets 404),
streams it into `docker load` / `podman load`, and answers `image_loaded {request_id, ok, reason,
images: [{id, tags, content, os, architecture}]}`. The answer to the browser is `{ok, bytes, images}`,
each image with `matches: [{recipe, variant, image, how}]`: `how` is `checked` (its id or content id is
one recorded for that recipe's pinned image) or `tag` (a tag-only recipe image named like one of its
tags).

| Status | `code` | When |
|---|---|---|
| 409 | `machine_offline`, `agent_cannot_load` | The agent is not connected, or has no container engine or is older than 1.4 |
| 409 | `agent_on_other_server` | Several servers (enterprise, 1.8.0): the machine is online, but its agent is connected to another server |
| 409 | `upload_busy` | An upload to that machine is under way (429: two in all) |
| 400 | `upload_short`, `upload_broken` | The body ended early or broke off |
| 504 | `agent_no_fetch`, `agent_stalled` | The agent did not start fetching within 30 s, or took nothing for 2 minutes |
| 422 | `image_load_failed` | The engine could not load it (the agent's words) |

Audited as `node.image_uploaded` (the file name, its size, `ok`, the images loaded or why not).

### Copying an image from another machine

`GET /api/machines/{id}/images` (admins) asks that machine's agent for the images in its engine (protocol
feature `image_save`, agents from 1.4.1: `image_list {request_id}`, answered by `image_listed {request_id, ok,
reason, images}`) and answers `{machine_id, images: [{id, tags, content, size, created, os, architecture,
matches}]}`, at most 256.

`POST /api/machines/{id}/images/copy` with `{"source_id": 2, "image": "sha256:…"}` (admins) copies one of them to
machine `id`. The server sends the source `image_save {request_id, path, image}`; its agent saves the image whose
id is `image` (one of its own: never a name from the server) under its own tags, with `docker save` (Podman:
`podman save --multi-image-archive` for several tags), and POSTs it, chunked, to `/agent/v1/image-send/{ticket}`
with its credential (once; another machine's credential gets 404, a second POST 409, a browser 403; every answer
closes the connection, so a source whose send was ended early stops at once). The server
pipes it into the target's `image_load` as for an upload (without `size`; the answer to the target is chunked and
never ends cleanly when the source broke off), and the source answers `image_saved {request_id, ok, reason, bytes,
image}`. The answer is `{ok, bytes, images, source: {id, name}, saved}`, each image with `matches` and
`same_as_source` (its content id, else its id, equals the source's; null when there is nothing to compare).

| Status | `code` | When |
|---|---|---|
| 422 | `bad_image`, `same_machine` | The image is not named by its id; the source is the target |
| 409 | `source_offline`, `source_cannot_save` | The source is not connected, or has no container engine or is older than 1.4.1 |
| 409 | `agent_on_other_server` | Several servers (enterprise, 1.8.0): the machine is online, but its agent is connected to another server |
| 409 | `source_busy` | The source is already sending an image |
| 409 | `machine_offline`, `agent_cannot_load`, `upload_busy` | The target, as for an upload (429: two in all) |
| 409 | `image_save_failed` | The source could not save it (its words) before sending a byte: not one of its images, or its engine failed |
| 504 | `source_no_send` | The source did not start sending within 2 minutes |
| 400 | `upload_broken` | The source stopped part way, or the server stopped a source that sent nothing for 2 minutes; nothing was loaded. When the source's own answer says why (`docker save failed: …`), the message has its words (the server waits up to 10 s for them, #215) |
| 413 | `upload_too_large` | The image is larger than `IMAGE_UPLOAD_MAX_GB` |
| 422 | `image_load_failed` | The target's engine could not load it (the agent's words) |

Audited as `node.image_copied` (the target; `from_machine`, the image asked for, its size, `ok`, the images
loaded with their content ids, or why not). Refusals before a byte moved are not audited.

### A machine's engine images through the API

`GET /api/machines/{id}/engine-images` (everyone signed in, 1.4.2) asks that machine's agent for the images in
its engine (`image_list`, as above) and answers `{machine_id, listed, note, images, others, free_bytes,
total_bytes, can_remove, remove_note}`. `images` holds only the images a recipe names, largest first, each as
listed plus `matches`, `used_by` (the deployments on that machine whose replica runs it: `[{name, kind, id}]`),
`agent` (the agent runs from it) and `remove_note` (why it cannot be removed now, or null). `others` counts the
engine's other images. `free_bytes` / `total_bytes`: where the engine keeps its images, when the agent can see
that directory, else null. `listed` false with a `note` when the agent is offline, cannot list (no container
engine, older than 1.4.1) or failed.

`POST /api/machines/{id}/engine-images/remove` with `{"image": "sha256:…"}` (admins) removes one. The server lists
the machine's images again and refuses before asking the agent; then it sends `image_remove {request_id, image}`
(protocol feature `image_remove`, agents from 1.4.2). The agent removes only an image of its own listing, never
the image it runs from, one its replicas use or one any container of the engine uses; it runs `docker rmi` /
`podman rmi` without `-f` (by the image's tags when it has several) and answers `image_removed {request_id, ok,
code, reason, in_use, image, freed_bytes, free_bytes, total_bytes}`. A 1.4.2 agent's `image_listed`
also carries `agent_image` (the id of the image it runs from) and `free_bytes` / `total_bytes`. The answer is
`{ok, image, freed_bytes, free_bytes, total_bytes}`: `freed_bytes` is the image's size (at most that came back:
layers another image shares stay); `free_bytes` / `total_bytes` are the space after, when the agent can see it.

| Status | `code` | When |
|---|---|---|
| 422 | `bad_image` | The image is not named by its id |
| 409 | `machine_offline`, `agent_too_old` | The agent is not connected, or older than 1.4.2 |
| 409 | `agent_on_other_server` | Several servers (enterprise, 1.8.0): the machine is online, but its agent is connected to another server |
| 404 | `image_not_found` | The machine does not list that id (any more) |
| 409 | `not_an_engine_image` | No recipe names the image: it is not Forgeyard's to remove |
| 409 | `agent_image` | The agent runs from that image |
| 409 | `image_in_use` | A deployment on that machine uses it (`in_use` names them), or a container of the engine does (the agent's words) |
| 409 | `image_remove_failed` | The engine did not remove it (its words) |
| 504 | `agent_no_answer` | The agent did not answer within 5 minutes |

Audited as `node.image_removed` (the image, its tags, the recipes that name it, `ok`, the bytes freed, or the
agent's `code` and reason) for every removal the agent was asked for; refusals before that are not audited.

## GPUs added, removed or not seen

From 1.5.4 (no migration: everything below lives in the machine's `runtime_info`, which the agent's hello already
fills, and in the audit log). How to act on it: [Add or remove a GPU on a machine](how-to.md#add-or-remove-a-gpu-on-a-machine).

**What the agent counts.** At every connection the agent lists the host's PCI functions in `/sys/bus/pci/devices`,
which a container sees whole, and counts the GPUs: NVIDIA (vendor `0x10de`) with class `0x0300` (VGA) or `0x0302` (3D
controller); AMD (vendor `0x1002`) with class `0x0300`, `0x0302`, `0x0380` (Instinct MI100–MI250) or `0x1200` (MI300).
A card's audio, USB-C and similar functions, an NVSwitch, and SR-IOV virtual functions do not count; an APU's graphics
is one GPU, like a separate card. It sends `runtime_info.gpu_census`, which `GET /api/machines/{id}` shows:

```json
{"host_gpus": 9, "visible_gpus": 8, "missing": ["0000:c1:00.0"],
 "vendors": {"nvidia": {"host": 9, "visible": 8, "missing": ["0000:c1:00.0"]}}}
```

`visible` counts the GPUs the agent's NVML or amd-smi lists; `missing`, the host's PCI addresses none of them has.
`limited_by`, when present, says what limits the agent to some of that vendor's GPUs on purpose: its environment
(`NVIDIA_VISIBLE_DEVICES` other than `all`, `CUDA_VISIBLE_DEVICES`, `ROCR_VISIBLE_DEVICES`, `HIP_VISIBLE_DEVICES`,
`GPU_DEVICE_ORDINAL`), or, added by the server from the agent's install report, its container's `--gpus "device=…"`
or `--gpus N`. Setup health warns only when the agent sees some but not all of a vendor's GPUs and nothing limits it.
An agent that sees none of them is taken to run without them on purpose (a CPU-only agent on a GPU host), and one
limited on purpose is left alone; the machine's page says either quietly. Servers before 1.5.4 drop the field, and
agents before 1.5.4 send nothing (no finding then).

**What the server records.** It keeps the GPUs a machine last reported, by key (the UUID; an AMD card's PCI address),
and when a report adds or removes one it appends to `runtime_info.gpu_changes` (the last 20):

```json
{"at": "2026-11-24T09:12:03+00:00", "gpus": 9,
 "added": [{"key": "nvidia:GPU-…", "vendor": "nvidia", "index": 8, "model": "NVIDIA A100 80GB PCIe",
            "vram_total": 85899345920, "pci_bus_id": "00000000:C1:00.0"}],
 "removed": []}
```

A removed card also names the deployments placed on it (`deployments`) in the audit entry and Setup health, not in
`GET /api/machines`. Not a change: the first report of a machine (or the first after the upgrade to 1.5.4), a card
reported under a new key that names its old one, and cards of a vendor whose collector failed in that report. Each
change is audited as `node.gpus_changed` (actor `agent`): `added`, `removed` and `gpus`, the machine's GPU count
after it. The Setup health checks are `machine-gpus-hidden`, `machine-gpu-not-allowed`, `machine-gpu-added` and
`machine-gpu-removed` ([table](#setup-health-checks)).

## Notifications through the API

1.6.4. Admins only (others get 403 `forbidden`). Secrets are write-only: an answer has `secret_hints` (a URL as
`scheme://host/…last4`, a token as `…last4`, a password, signing secret or header values as `set`), never the secret.
How to set up each kind: [Notifications](notifications.md).

| Method and path | What it does |
|---|---|
| `GET /api/notify/channels` | The channels, the kinds (`discord`, `slack`, `telegram`, `line`, `teams`, `email`, `webhook`, `ntfy`, `pagerduty`) with their messages a minute and defaults, and the languages (`en`, `zh-TW`) |
| `POST /api/notify/channels` | Add one: `name`, `kind`, `language`, `inside_network`, `enabled`, `config` (what is not secret), `secret`, and (1.6.4) `kinds` (the event kinds it takes; null: every kind that is on) and `quiet` (`{"start": "22:00", "end": "07:00", "tz": "Asia/Taipei"}` or null). 201; 409 `name_taken`; 422 `bad_kind`, `bad_language`, `bad_quiet`, or `bad_setting` with the `field` |
| `PATCH /api/notify/channels/{id}` | Change one. `config`, when given, replaces the settings; `secret` is merged: a value replaces, `""` removes an optional one, a secret not sent is kept. Except (1.6.5) when the address moves to another origin (scheme, host or port; for `email` another host, port or security): then only the secrets sent with the change are kept, the answer's `dropped_secrets` names the others, and a required one not sent again is 422 `secret_needed_for_new_address` with the `field` |
| `DELETE /api/notify/channels/{id}` | Delete one, with its sent log |
| `POST /api/notify/channels/{id}/test` | Send a test message now and wait for the answer (10 s at most): `ok`, `status` (`sent` or `dropped`), `code` and `error` when it failed, `ms`. Never retried; counts against the channel's messages a minute. 409 `notify_off` on a server started with [`FORGEYARD_NOTIFY=off`](#notifications): nothing is sent or recorded |
| `GET /api/notify/deliveries` | The sent log, newest first: `channel_id`, `status` (`pending`, `failed`, `sent`, `dropped`), `before` (the last page's `next_before`), `limit` (at most 200). Also `counts` by status and `kept_days` (30); an alert's message has `alert_kind` and `alert_scope` |
| `GET /api/notify/kinds` | 1.6.4: the event kinds: `on`, `threshold` with `threshold_range` and `unit` where a kind has one, `severity`, `wait_seconds`, `repeat_hours`, `resolve`, `channels` (the ids of the channels that take it), and `label` and `description` (an extension's kind: its words per language, `{"en": …, "zh-TW": …}`; `null` for built-in kinds and when it gave none) |
| `PATCH /api/notify/kinds/{kind}` | Change a kind: `on`, `threshold`, `channels` (the ids that take it; replaces the list). 404 `not_found`; 422 `bad_threshold`, `bad_channel` |
| `GET /api/notify/alerts` | The alerts now (`pending`, `firing`; `state=all` adds those resolved in the last 30 days): `kind`, `scope`, `severity`, `state`, `facts`, `since_at`, `fired_at`, `resolved_at`, `muted_until`, `flapping`, `held`. Also `evaluated_at`, `every_seconds` (15), `advisor_ms` (the last background Setup health run) and `channels_on` |
| `POST /api/notify/alerts/{id}/mute` | Mute one alert: `hours` 1, 8 or 24 (0 unmutes). 422 `bad_hours` |

`config` and `secret` of each kind:

| Kind | `config` | `secret` |
|---|---|---|
| `discord`, `slack`, `teams` | — | `url` |
| `telegram` | `chat_id`, `api_url` (default `https://api.telegram.org`) | `bot_token` |
| `line` | `to` (user ids, at most 20), `api_url` (default `https://api.line.me`) | `access_token` |
| `email` | `host`, `port` (587), `security` (`starttls`, `tls`, or `none` inside your network), `username`, `sender`, `to` (at most 20) | `password` |
| `webhook` | `url` | `signing_secret` (at least 16 characters), `headers` (name: value) |
| `ntfy` | `server` (default `https://ntfy.sh`), `topic` | `token` |
| `pagerduty` | `api_url` (default `https://events.pagerduty.com/v2/enqueue`) | `routing_key` |

A failed send's `code`: `refused` (a 4xx: not retried), `rate_limited` (429), `server_error` (5xx or 408),
`unreachable`, `timeout`, `redirect` (never followed), `egress_refused`, `line_monthly_limit`, and for e-mail
`auth_failed`, `recipients_refused`, `no_starttls`, `smtp_error`, `tls_failed`.

Audit log actions: `notify.channel_created`, `notify.channel_changed` (which settings, and which secrets were set,
replaced or removed, never their values), `notify.channel_deleted`, `notify.channel_tested`, `notify.kinds_changed`
(a kind's on/off, threshold and channels), `notify.alert_muted`.

Event kinds (their defaults: [Alerts](notifications.md#alerts)): `machine.offline`, `machine.gpu_lost`,
`machine.gpus_changed`, `machine.agent_outdated`, `gpu.temperature`, `gpu.ecc` and `gpu.xid` (1.6.9), `deployment.failing`, `deployment.cannot_place`,
`deployment.slow_wake`, `cache.full`, `budget.80`, `budget.100`, `provider.errors`, `gateway.error_rate`,
`setup.error`, `setup.warning`, `notify.channel_failing`, `batch.expired` (1.6.6). An alert's key is `<kind>@<scope>`; a Setup health finding's
scope is the finding's own key (`<id>@<scope>`).

A webhook channel's requests carry `X-Forgeyard-Timestamp` (Unix seconds) and `X-Forgeyard-Signature`
(`sha256=` and the hex HMAC-SHA256 of `<timestamp>.<body>` with the signing secret):
[Check a webhook's signature](notifications.md#check-a-webhooks-signature).

## Setup health checks

Admins see these under **Get started → Setup health**, as a count in the top bar (errors and
warnings) and as a banner on the page concerned. Users and operators see none of them. Every check
runs when the page asks, from the settings, the database and the agents' last reports. *Errors*
stay until fixed; an admin may snooze a *warning* or a *note* (`info` in the API) for 30 days, for themselves only. How
to use it: [Check the setup health](how-to.md#check-the-setup-health).

| Id | Severity | When |
|---|---|---|
| `setting-unknown` | warning | A name in `.env`, or one in the environment that starts like a setting (`GATEWAY_`, `PROVIDER_`, `EGRESS_`…) or is very close to one, is not a setting. It says which setting you probably meant |
| `tls-setting-ignored` | warning | `TLS_*` set with `TLS=off`; `TLS_CA_FILE` without your own certificate; `TLS_EXTRA_NAMES` with your own certificate |
| `setting-removed` | warning | A [setting removed in 1.4](#removed-settings) is still set, so it is ignored. The finding names what replaces it or what happens instead |
| `secret-key-both` | warning | Both `FORGEYARD_SECRET_KEY` and `FORGEYARD_SECRET_KEY_FILE` are set |
| `heartbeat-flapping` | warning | `AGENT_OFFLINE_SECONDS` is under 2.5 heartbeats (under 5 seconds: the shortest heartbeat is 2 seconds) |
| `private-hosts-allowed` | warning | `MODEL_ALLOW_PRIVATE_HOSTS`, `PROVIDER_ALLOW_PRIVATE_HOSTS` or `MEDIA_ALLOW_PRIVATE_HOSTS` is on |
| `cookie-not-secure` | warning | `COOKIE_SECURE=false` while the server speaks HTTPS |
| `admin-password-left` | warning | `ADMIN_PASSWORD` is still set after the owner exists |
| `env-seed-ignored` | note | A first-value setting (`MODEL_URL_HOSTS`, `MODEL_LOCAL_DIRS`, `GATEWAY_DEFAULT_*`, `GATEWAY_MAX_*`, `GATEWAY_CLOUD_*`) differs from what an admin saved, which wins |
| `secret-key-backup` | warning | No admin has confirmed a backup of the current secret key. **Download a backup…** (a passphrase-encrypted file, see [The key backup file](#the-key-backup-file)) or **I have a backup of key id …** ticks it off; it comes back when the key changes |
| `machines-in-no-team` | info | Teams exist and some machines are in no team. Those machines are the shared pool: every operator sees them and deploys on them. An admin puts a machine in a team on its page; then only that team's operators (and admins) see and use it |
| `host-loopback` | error | `HOST` is a loopback address, but a machine joined from another address (and no proxy is in front) |
| `public-url-unset` | note | `PUBLIC_URL` is empty on a server other machines can reach. A warning when you opened the page as `127.0.0.1` or `localhost` |
| `proxy-certificate` | info | `PUBLIC_URL` (or an address a join dialog was opened at) answers with a certificate the server's CA did not sign: a proxy in front ends TLS (Cloudflare, ngrok). Join commands for it carry no CA fingerprint. A warning when no system trust store accepts that certificate either, since agents would refuse it (1.7.0, [how it works](how-to.md#use-your-own-certificate-or-a-reverse-proxy)) |
| `certificate-name-missing` | error | Your own certificate does not name `PUBLIC_URL`'s host |
| `certificate-expiring` | warning | Your own certificate expires within 30 days, or Forgeyard's CA within 90. An error within 14 days |
| `registrations-pending` | note | People are waiting for approval |
| `admins-without-mfa` | note | Admins sign in with a password alone (no two-factor sign-in). A warning while two-factor sign-in is required of admins |
| `mfa-setup-pending` | note | Two-factor sign-in is required, and some people it covers have not added it: how many are still in the grace period (and when the first one ends) and how many are past it ([Require two-factor for everyone](how-to.md#require-two-factor-for-everyone)) |
| `agent-outdated` | warning | A machine's agent is older than the server. An error when its protocol is older |
| `agent-bearer` | warning | A machine still proves who it is with a bearer credential (its agent is older than 1.7.1): anyone with a copy of its `credential.json` can act as it. An error when `AGENT_KEY_REQUIRED` is on, since it cannot connect then |
| `replica-traffic-plain` | warning | Traffic to a machine is not encrypted: its agent is older than 1.4.5 and is reached over plain HTTP; the fix opens its update command ([more](troubleshooting.md#traffic-to-a-machine-is-not-encrypted)) |
| `replica-certificate` | error | A machine whose agent serves its replicas over TLS has no certificate from this server, or it expired or is not being renewed (fewer than 3 days left): its replicas cannot be reached ([what to do](troubleshooting.md#a-machine-has-no-certificate-for-its-replicas)) |
| `gpus-shared-no-allowlist` | warning | Cards of a machine hold at least 1 GiB more than Forgeyard reserved there, and nobody chose its GPU access |
| `machine-no-models` | note | An online agent has no model cache, so no model is placed there. A warning when it has GPUs |
| `apps-removed` | info | The 1.5.3 upgrade removed apps or API keys' `/x/` access ([Apps (removed)](#apps-removed)); shown for 30 days after it, naming them, with a link to the audit log |
| `process-workloads-off` | note | An online agent refuses to run processes; the finding gives its reason |
| `model-cache-full` | warning | A machine's model cache disk has less than 10% free |
| `machine-simulated` | warning | A machine reports simulated hardware |
| `machine-offline-with-replicas` | warning | A machine has been offline for over 5 minutes with replicas placed on it |
| `machine-loopback-address` | warning | A machine that is not the server's host publishes its replicas on a loopback address (through a tunnel or a proxy), and its port range is not forwarded to the server's host ([what to do](troubleshooting.md#a-machine-publishes-its-replicas-on-a-loopback-address)) |
| `replica-address-refused` | error | A machine's agent reported a replica address the server does not dial: not an IP address, neither the address the machine connects from nor in `REPLICA_NETWORKS`, or a port outside its range (1.6.5). Its replicas get no requests ([what to do](troubleshooting.md#the-server-refuses-the-address-a-machine-reported)) |
| `replica-via-tunnel` | info | The gateway reaches a machine's replicas through connections its agent opens to the server, because the server does not accept or cannot connect to their ports, or the machine is set to the tunnel (1.7.0). Nothing needs doing ([how it works](how-to.md#run-the-server-and-the-gpus-on-different-networks)) |
| `replicas-default-network` | warning | A machine runs replicas in containers an agent before 1.7 started on the container engine's default network, where other containers on that machine can reach the engine without its key; it names their deployments (1.7.1). Stop, then Start each to move it to Forgeyard's own network ([what to do](troubleshooting.md#a-machine-runs-replicas-on-the-default-network)) |
| `replica-unreachable` | error | A machine reports a healthy replica, but the server's TCP connections to its port fail twice in a row (checked every 15 s; 1.6.10). Requests to it answer 502: a firewall or NAT between the server and the machine ([what to do](troubleshooting.md#a-healthy-replica-answers-502)) |
| `machine-gpu-access-lost` | error | New processes on an online machine cannot open its GPUs (the agent checks every 5 minutes as its workload account; an agent container started with `--gpus` alone loses that access when the host runs `systemctl daemon-reload`). Process workloads are not placed on those GPUs meanwhile; the fix opens the machine's update command ([what to do](troubleshooting.md#new-processes-on-a-machine-cannot-open-its-gpus)) |
| `machine-gpus-hidden` | warning | An online machine's host has more GPUs of a vendor on its PCI bus than its agent sees (agents from 1.5.4 count them), the agent sees some of them, and nothing limits it to those, with the PCI address of each one it does not see: usually a GPU installed after the agent container was created. An agent that sees none of them (a CPU-only agent on a GPU host) or was limited to some on purpose is not warned; the machine's page says so. The fix opens the machine's update command ([what to do](how-to.md#add-or-remove-a-gpu-on-a-machine)) |
| `machine-gpu-not-allowed` | warning | In the last 7 days a GPU appeared on a machine that has a GPU access list, and it is not on the list: Forgeyard does not use it until an admin allows it |
| `machine-gpu-added` | note | In the last 7 days a GPU appeared on a machine without a GPU access list: placement already uses it |
| `machine-gpu-removed` | warning | In the last 7 days a machine stopped reporting a GPU, with the deployments that were placed on it (they keep their place until restarted) |
| `replica-margin-low` | warning | A card with a running replica has less free than `VRAM_HEADROOM_MIB` (at least 256 MiB) |
| `deployment-waiting` | warning | A replica has waited for a machine for over 15 minutes |
| `deployment-could-share` | note | A running exclusive replica reserves less than half of a card of 24 GiB or more: with Share VRAM the rest could hold other models |
| `deployment-idle-awake` | note | 1.5.0: a running deployment with *Sleep when idle* off had no request for 3 days (Usage's last day, what the server saw since it started, or since it was deployed, started or changed) and holds GPU memory: let it sleep when idle? |
| `deployment-wakes-often` | note | 1.5.0: a deployment with *Sleep when idle* on was woken more than 10 times in the last 24 hours and its last start took over a minute: raise its idle time |
| `extra-args-override` | warning | A deployment's extra engine arguments repeat a flag Forgeyard sets (memory, context, address, key) |
| `gated-model-no-token` | note | A deployment of a gated Hugging Face model has no token of its own, and the server has none. An error once its download was refused |
| `key-cloud-without-budget` | warning | A key may use the cloud (also through the server's default) and reaches a provider, but no budget applies: none on the key, its person or the provider |
| `cloud-model-unpriced` | error | A route's provider model has no input or output price while any budget exists: its requests answer 402 `budget_unpriced` |
| `cloud-model-cost-unknown` | note | The same without budgets: its cost is unknown |
| `provider-no-key` | error | An enabled provider whose kind needs an API key has none |
| `provider-blocked-by-egress` | error | A provider's host is not in `EGRESS_ALLOWED_HOSTS` |
| `provider-inside-public-address` | warning | A provider marked as inside your network resolves only to public addresses |
| `cloud-default-open` | note | New keys get more than **Local only**, or people may set their own keys to **Local first, plus cloud models**. A warning when a key also has no budget |
| `cloud-unreachable` | note | Routes have cloud targets, but no key may use the cloud |
| `route-cloud-before-local` | warning | A route's cloud tier comes before its first local tier |
| `route-cloud-never-used` | note | A **Local only** route has cloud targets, or a spill rule has no tier after the local one |
| `route-no-target` | error | No target of a route can answer: every one is disabled, or its provider is |
| `route-local-stopped` | warning | A route with local and cloud tiers whose local deployments are all stopped |
| `budget-zero` | note | A budget is $0, which blocks every cloud request it applies to |
| `prices-stale` | note | Prices from OpenRouter of a model a route uses are over 60 days old |
| `keys-idle-never-expire` | note | Keys that never expire were not used for 90 days |
| `request-log-dropped` | warning | 1.6.3: since the server started, the [request log](#the-request-log)'s queue in memory was full and dropped rows (the requests were answered and counted in Usage): the database could not keep up or could not be written to |
| `request-log-large` | note | 1.6.3: on SQLite, the request log holds about 5 GiB or more (estimated from its rows): use PostgreSQL or keep fewer days |
| `batch-storage-high` | warning | 1.6.6: batch files take 80 % or more of the storage the server keeps for them (`storage_gb`, [Batch files](#batch-files)) |
| `batch-storage-full` | error | 1.6.6: batch files take all of that storage: uploads to `/v1/files` answer 413 `storage_full` until files are deleted, expire, or the storage is raised |
| `notify-channel-failing` | warning | 1.6.4: a notification channel's alert messages have failed for an hour or more and none has gone through since (a revoked webhook, a changed password, a used-up LINE quota); the alert also goes to the other channels. Fix it on [Notifications](notifications.md), then send a test |
| `notify-off` | info | 1.6.4: the server was started with `FORGEYARD_NOTIFY=off`: no alert, test message or heartbeat ping goes out. Right on a copy of a server's data; on the server people rely on, remove the setting and restart ([Copies of a server](notifications.md#copies-of-a-server)) |
| `backup-passphrase` | warning | 1.7.0: no backup passphrase is set, so no scheduled backup is made. Set one on **Backups** |
| `backup-passphrase-unreadable` | error | 1.7.0: the stored backup passphrase cannot be read with this server's secret key (the key changed since): set it again |
| `backup-failed` | error | 1.7.0: the last backup (scheduled, from the console or `forgeyard backup`) failed; the finding quotes the error. Gone after the next good one |
| `backup-stale` | warning | 1.7.0: scheduled backups are on and a passphrase is set, but no archive was made in the last two days |
| `backup-no-database` | warning | 1.7.0: the server uses PostgreSQL, so archives hold the secret key, the CA, batch and dataset files but not the database: back it up with `pg_dump` (or pass one with `forgeyard backup --pg-dump-file`) |
| `backup-same-disk` | note | 1.7.0: the backup folder is on the data's own file system: a lost disk loses both. Set `BACKUP_DIR`, or copy the archives elsewhere |
| `restored-review` | warning | 1.7.0: the data was restored from a backup: API keys, accounts and machine credentials revoked or removed after the backup was made are valid again. Review them, then **Mark reviewed** on **Backups** |
| `restored-copy` | warning | 1.7.0: restored with `forgeyard restore --copy`: no notification, heartbeat ping or enterprise export goes out until an admin clears it on **Backups** |

## Command line

### The server

| Command | What it does |
|---|---|
| `uv run python main.py` | Start the server (same as `python -m forgeyard serve`, or `python -m forgeyard` alone). Database changes run on start |
| `python -m forgeyard secrets reset --yes` | The secret key is lost: make a new one and drop what it encrypted (stop the server first). Without `--yes` it only says what it would drop |
| `python -m forgeyard secrets restore FILE` | Put back the secret key and the CA from a key backup downloaded from the console (stop the server first). Asks for the passphrase. `--data-dir DIR`: another data folder; `--force`: replace a different key or CA already there (the old files are kept as `<name>.replaced-<time>`); `--passphrase-file PATH`: the passphrase from a file's first line. Exit 2, nothing written, on a wrong passphrase, a damaged file or a different key already there. When it is done it reminds you that a copy next to a running server needs [`FORGEYARD_NOTIFY=off`](#notifications) |
| `python -m forgeyard users reset-mfa NAME` | Remove an account's two-factor sign-in (authenticators, recovery codes) and end its sessions, for someone, the owner included, who lost both the phone and the codes ([how](how-to.md#if-you-lose-your-authenticator-and-recovery-codes)). Audited as `user.mfa_reset` with the actor `cli`. Works with the server running; needs no secret key. Exit 2: no such account or no database there; 0: done, or nothing to remove |
| `python -m forgeyard users password-link NAME` | Print a one-time set-password link (24 hours) for an account, the owner included, for someone who lost the password ([how](how-to.md#if-the-owner-loses-the-password)). Setting a password with it ends the account's sessions. The link uses `PUBLIC_URL`, else `https://localhost:<PORT>` (`http://` with `TLS=off`): change the address if that is not how you reach Forgeyard. Audited as `user.password_link_issued` with the actor `cli`. Works with the server running; needs no secret key. Exit 2: no such account, an account waiting for approval, or no database there |
| `python -m forgeyard check-apps` | Lists what upgrading to 1.5.3 removes (apps, API keys' `/x/` access), or removed, without changing anything ([Before you upgrade](#before-you-upgrade)). Exit 1: something will be removed; 0: nothing will, or the database is already upgraded. `--json`: machine-readable |
| `python -m forgeyard backup` | 1.7.0: make a backup archive now ([The backup archive](#the-backup-archive)) in `BACKUP_DIR` (or `--out DIR`), sealed with the backup passphrase set on **Backups**; without one it asks for a passphrase (`--passphrase-file PATH`: from a file's first line). Works with the server running (SQLite is copied with `VACUUM INTO`). PostgreSQL: `--pg-dump-file FILE` puts a `pg_dump` you made into the archive; without it the archive holds everything but the database. Exit 2: it failed, nothing left behind |
| `python -m forgeyard restore FILE` | 1.7.0: put back an archive into an empty data folder (stop the server first). Opens it with the passphrase (asked, or `--passphrase-file PATH`), `--kit FILE` (the emergency kit) or `--identity FILE` (an enterprise offline key). Refuses, writing nothing, an archive made by a newer Forgeyard, one whose database this version does not know (an enterprise database without the package), a changed or cut-off file, and a data folder that holds data (`--force` moves it into `data/replaced-<time>/` first). `--copy`: the server it came from still runs, so this one sends no notification, heartbeat or export until an admin clears it. `--data-dir DIR`: another data folder. The next start ends every session and asks an admin to review keys and machines. `--check`: open and check it in a temporary folder, restore nothing (exit 0 restorable, 1 with a warning such as missing batch or dataset files, 2 not) |
| `python -m forgeyard check-upgrade` | 1.7.0: run with the **new** version against the server's data before its first start (read only): the migrations its start would run with each one's effect (`additive`, `rewrites`, `removes`), agents to update, the extension package, removed settings, the newest backup and free disk. Exit 0: nothing needs a step; 1: something needs you first; 2: it cannot run (no database, or a database newer than this version: a downgrade). `--json`: machine-readable |
| `python -m forgeyard tls forget-ca --yes` | 1.7.0: forget the CA this database belongs with, so the next start makes a new one when `data/tls/` is empty (or takes the one there). Every agent and browser must then trust it again. Audited as `tls.ca_forgotten` |
| `python -m forgeyard --version` | The version |

### The key backup file

**Download a backup…** (admins, 1.4.2) answers `POST /api/secret-key/backup` (JSON `password`,
`passphrase`, `passphrase_confirm`) with `forgeyard-key-backup-<key id>-<YYYYMMDD>.fykey`,
`Content-Disposition: attachment` and `Cache-Control: no-store`. The password is checked like a
sign-in (the same back-off; a wrong one answers 401 `wrong_password` and is audited as
`secret_key.backup_failed`); the passphrase needs 12 to 1024 characters, more than two different
ones, and must not be the password (422). `GET /api/secret-key` says what a backup holds. The file:

| Bytes | What |
|---|---|
| 0–7 | `FYKEYBK` and a zero byte |
| 8–9 | N, the header's length (big-endian) |
| 10 … 10+N | The header, UTF-8 JSON: `format` `forgeyard-key-backup`, `version` 1, `kdf` (`name` `argon2id`, `memory_kib` 65536, `iterations` 3, `lanes` 4, `salt`: 16 random bytes, base64), `cipher` (`name` `aes-256-gcm`, `nonce`: 12 random bytes, base64), `kid`, `created_at` |
| the rest | AES-256-GCM ciphertext, then its 16-byte tag |

The 32-byte encryption key is Argon2id (RFC 9106) of the passphrase, normalised to Unicode NFC and
encoded as UTF-8, with the header's salt and parameters. The associated data is every byte before
the ciphertext, so a changed header fails like a changed ciphertext. The plain text is JSON:
`kid`, `secret_key` (base64url, as in `secret.key`), `tls` (`{"ca.key": PEM, "ca.crt": PEM}`, or
`null` without Forgeyard's own CA), `created_at` and `server_version`. `secrets restore` reads
version 1 only, refuses KDF parameters below these or above 1 GiB of memory, 16 passes or 16 lanes,
and checks that the key matches its id and the CA's key matches its certificate before it writes
anything.

### The backup archive

`forgeyard backup`, the schedule and **Back up now** (1.7.0) write `forgeyard-backup-<version>-<UTC time>.fybak`:

| Bytes | What |
|---|---|
| 0–7 | `FYBACKUP` |
| 8–11 | N, the header's length (big-endian) |
| 12 … 12+N | The header, UTF-8 JSON readable without a key: `format` `forgeyard-backup`, `version` 1, `created_at`, `server_version`, `edition`, `database` (whether the database is in it), `cipher` (`name` `aes-256-gcm-chunks`, `chunk_bytes`, `nonce_prefix`: 7 random bytes), `recipients` |
| the rest | The body: a gzip-compressed tar in chunks of `chunk_bytes`, each sealed with AES-256-GCM |

Every archive has its own random 32-byte data key. Chunk *i* uses the nonce `nonce_prefix`, *i* (4 bytes, big-endian)
and 1 on the last chunk (0 on the others), and the SHA-256 of every byte before the body as associated data: a changed
header or chunk, chunks in another order and a cut-off file are all refused. A `passphrase` recipient holds the data
key sealed (AES-256-GCM, associated data `forgeyard-backup-key`) with the passphrase's key: Argon2id of the
passphrase with the recipient's `kdf`, the same parameters as [the key backup file](#the-key-backup-file). The server
keeps that key, not the passphrase, sealed with its secret key (`server_settings` row `backup_key`), so schedules run
unattended. The emergency kit is that key in a small JSON text file. The enterprise edition adds recipients of its
own (an offline public key).

The tar holds `forgeyard.db` (a `VACUUM INTO` copy that passed `PRAGMA quick_check`) or `pg.dump` (PostgreSQL, when
given), `secret.key`, `files/tls/ca.key` and `files/tls/ca.crt`, `files/batches/…` (the batch files the database copy
names), `files/datasets/…` (1.8.1: the training dataset files of the rows not deleted), `files/adapters/<job id>/…` (1.8.1: both files of each trained adapter in the catalog), an extension's `files/…`, and last `manifest.json`: the version, edition and extensions, the database's
revisions, the secret key's id and the CA's fingerprint (and those the database records), each member's SHA-256 and
size, counts, the batch, dataset and trained adapter files that were missing (`missing_batch_files`, `missing_dataset_files`, `missing_adapter_files`), and the names (never the values) of the settings that were set. Not in
it: `.env`, `secrets.json`, the copies made before migrations, other archives.

### The agent

Installed with the one-line install, the agent's command is `forgeyard` (in `/usr/local/bin`); from
a checkout it is `uv run --no-sync python -m forgeyard`. Every command takes the flags of the
[agent settings](#agent-settings), before or after the command's name, and `-v` (`--verbose`) for debug output.
`--fingerprint` is another name for `--ca-fingerprint`. In the agent's Docker image the command is
already `forgeyard agent`, so add only the rest (`… forgeyard-agent:<version> inventory`).

| Command | What it does |
|---|---|
| `forgeyard agent` | Run the agent (the service runs `forgeyard agent --config /etc/forgeyard/agent.toml`). With a join token and no credential yet, it joins first; `--rejoin` joins again as a new machine |
| `forgeyard agent init [--print] [--force]` | Write `/etc/forgeyard/agent.toml` from what is detected (GPUs, Docker or Podman, systemd, a workload account), and print it. `--print` only prints. Flags given here (`--server`, `--ca-fingerprint`, `--model-cache`…) go into the file |
| `forgeyard agent join --join-token fyj_…` | Join with the file's settings, save the credential and exit. Already joined: nothing to do; `--rejoin` joins again as a new machine |
| `forgeyard agent config [--get KEY]` | Every setting in effect and where it came from; `--get models.cache` prints one value |
| `forgeyard agent trust --server https://… [--ca-fingerprint …]` | Switch a joined machine to another address or CA, keeping its credential |
| `forgeyard agent inventory [--json] [--raw]` | What the agent detects (GPUs, CPU, memory), without joining |
| `forgeyard agent runtimes [--json]` | What it can run here (processes, containers, NVIDIA in containers), without joining |
| `forgeyard --version` | The agent's version |

### The install script

`curl … https://<server>/install.sh | sudo sh -s -- OPTIONS`:

| Option | What it does |
|---|---|
| `--join fyj_…` | The join token (first install). Also `--join-token` |
| `--ca-fingerprint sha256:…` | The server CA's fingerprint: checked before anything is downloaded, then pinned by the agent. Also `--fingerprint` |
| `--ca-file PEM` | Pin this CA file instead |
| `--server URL` | The server's address (default: the server the script came from) |
| `--name NAME`, `--label KEY=VALUE` | The machine's name and labels (first install) |
| `--model-cache DIR` | Where models go (default `/srv/forgeyard-models`) |
| `--workload-user USER` | The account processes run as (default `forgeyard-run`, created when missing) |
| `--no-start` | Install and join, but do not start the service |
| `--rejoin` | Join again as a new machine |
| `--uninstall [--purge]` | Remove the service and the program; `--purge` also deletes the settings and the credential |
| `-h`, `--help` | The options |

Run again, it upgrades the agent to the server's version and keeps the settings and the credential.
It needs Linux on x86_64 or aarch64, root, `curl`, and access to PyPI for the agent's few
dependencies. It uses `uv` when it is installed, else a Python 3.13 or newer that is already there,
else it installs `uv` into `/opt/forgeyard/bin`, which brings its own Python. Without systemd it
installs everything and prints how to start the agent.

What it downloads is checked (1.4.5): the agent and the list of its dependencies come from the server,
each checked against the SHA-256 the script names; the dependencies come from PyPI at the versions the
server's release was tested with, each file checked against its published hash (`--require-hashes`,
nothing else installed with them); and the `uv` it installs is a fixed release (0.9.24) downloaded from
GitHub and checked against its SHA-256, not an install script. A machine that reaches PyPI through a
mirror (`UV_INDEX_URL`, `PIP_INDEX_URL`) still gets the same files, or none.

## Built-in recipes

A recipe's variants are tried in order; the first one whose `when` matches a card (or the CPU) and
whose runtime works on the machine runs the replica. A deployment cannot pick a variant; a custom
recipe with only the variants you want can.

| Recipe | Variant | Runs on | Image or release |
|---|---|---|---|
| `vllm`, `vllm-pooling` | `cuda`, `cuda-12.9`, `rocm` | NVIDIA (compute capability 7.0+, driver 580+, or 575+ for `cuda-12.9`); AMD `gfx90a`, `gfx942`, `gfx950`, `gfx1100`, `gfx1101`, `gfx1150`, `gfx1151`, `gfx1200`, `gfx1201` | `vllm/vllm-openai:v0.35.0` (CUDA 13); `cuda-12.9` stays on `vllm/vllm-openai:v0.32.0-cu129` (vLLM published no `-cu129` image after 0.33); `vllm/vllm-openai-rocm:v0.35.0` |
| `llama-cpp` | `cuda` | NVIDIA, compute capability 5.0+, driver 570+ | `ghcr.io/ggml-org/llama.cpp:server-cuda-v1.0.0-b12359-b1b770d` (CUDA 12.8) |
| | `rocm` | AMD `gfx908`, `gfx90a`, `gfx942`, `gfx1030`, `gfx1100`, `gfx1101`, `gfx1102`, `gfx1200`, `gfx1201` | `…:server-rocm-v1.0.0-b12359-b1b770d` (ROCm 7.2.1) |
| | `vulkan` | any other AMD GPU: APUs (`gfx1151`, `gfx1150`, `gfx1103`, …) and cards the ROCm image lacks. Only the card's render node, no `/dev/kfd` | `…:server-vulkan-v1.0.0-b12359-b1b770d` (Mesa RADV) |
| | `cpu`, `cpu-process` | x86_64 and aarch64 in a container; x86_64 as a process without Docker | `…:server-v1.0.0-b12359-b1b770d`; release `v1.0.0` (its archives are build `b12359`'s), `llama-b12359-bin-ubuntu-x64.tar.gz`, checked against its SHA-256 (glibc 2.34 or newer: Ubuntu 22.04 and later, Debian 12 and later) |
| `faster-whisper` | `cuda`, `cuda-12.4`, `cpu` | NVIDIA, CPU | `ghcr.io/speaches-ai/speaches:0.8.3-*` |
| `speaches-tts` (1.3) | `cpu` | CPU (in a container), on any machine | the same `ghcr.io/speaches-ai/speaches:0.8.3-cpu` image as faster-whisper. CPU only: Kokoro and Piper run on ONNX Runtime and make speech faster than it plays there; in the CUDA image Kokoro still used the CPU |
| `vllm-omni-tts` (1.3) | `cuda` | NVIDIA, compute capability 7.5+, driver 580+ (one GPU) | `vllm/vllm-omni:v0.32.0` (CUDA 13.0) |
| `vllm-omni-image` (1.3) | `cuda` | NVIDIA, compute capability 7.5+, driver 580+ (one GPU) | the same `vllm/vllm-omni:v0.32.0` |
| `vllm-omni-video` (1.3) | `cuda` | NVIDIA, compute capability 7.5+, driver 580+ (one GPU) | the same `vllm/vllm-omni:v0.32.0` |
| `sd-cpp` (1.3) | `cuda` | NVIDIA, compute capability 5.0+, driver 560+ | `ghcr.io/leejet/stable-diffusion.cpp:master-cuda` (build `3bad892`, CUDA 12.6) |
| | `vulkan` | every AMD GPU and APU. Only the card's render node, no `/dev/kfd` | `…:master-vulkan` (build `32d516c`, Mesa RADV) |
| | `cpu-process` | x86_64 as a process without Docker (glibc 2.39 or newer: Ubuntu 24.04, Debian 13) | release `master-1043-3be2378`, `sd-master-3be2378-bin-Linux-Ubuntu-24.04-x86_64.zip`, checked against its SHA-256. Needs a 1.3 agent (it unpacks `.zip`) |
| `vision` (1.4) | `cuda` | NVIDIA, compute capability 7.5+, driver 580+ (one GPU, shared by memory) | Forgeyard's own `docker.io/tonyhuang1101/forgeyard-vision:1.5.4rc1-cuda` (torch +cu130) |
| | `cpu` | x86_64 and aarch64 in a container, on any machine (also AMD ones: there is no ROCm build yet) | `…/forgeyard-vision:1.5.4rc1` (linux/amd64 and arm64) |
| `transformers` (1.5.4) | `cuda`, `cpu` | as `vision` | the same image as `vision` (pinned to the same digests) |

`vllm` and `vllm-pooling` (1.5.0) declare `engine_cache: {env: VLLM_CACHE_ROOT, enabled: true}`: vLLM's
compile cache is kept between starts, in a directory per replica on its machine, so a restart or a wake loads
what the first start compiled ([Keep vLLM's compile cache between starts](how-to.md#keep-vllms-compile-cache-between-starts)).
A custom recipe can turn it off with `enabled: false`, or on for another engine with `enabled: true` (container
variants only).

`vllm-pooling` serves a sequence-classification model (`…ForSequenceClassification`) as a reranker only
when it has one output, as vLLM decides: `id2label` in its `config.json` has one entry, or `num_labels` is 1
(1.4.3, #147). One with two labels or more is a text classifier (task `classify`, 1.4.4): inspecting or adding
it as a reranker answers 422 `cannot_inspect` with its labels. A reranker that is a language model
(Qwen3-Reranker) is not affected.

As a text classifier (1.4.4, #144), `vllm-pooling` takes an architecture that vLLM 0.35.0 and 0.32.0 (the `cuda-12.9`
variant) both run natively with a classification head: `BertForSequenceClassification`, `RobertaForSequenceClassification`,
`XLMRobertaForSequenceClassification`, `ModernBertForSequenceClassification`,
`GteNewForSequenceClassification`, `GPT2ForSequenceClassification`,
`LlamaBidirectionalForSequenceClassification` (vLLM 0.35 dropped `JambaForSequenceClassification`, and its new `GteForSequenceClassification` waits until every variant has it). vLLM's
pooling runner picks the classify task by itself for them (no flag). Refused when added, with the reason (422
`cannot_inspect`): one output (a reranker) and a regression head. Since 1.5.4 a zero-shot (NLI) model (labels such as entailment and contradiction) and any other
architecture (DeBERTa, DistilBERT, BART) are added and served by the `transformers` recipe only (`vllm-pooling` is
not offered for them, and deploying one on it answers 422 `incompatible`). A repository without a
`config.json` to read (GGUF, ONNX) answers 422 `not_a_text_classifier`. A model added as another kind
cannot become a text classifier (its labels were not read: add it again), and a text classifier cannot
become a reranker.

The context of a deployment that names none starts at the model's own maximum when that is shorter than
the recipe's default (1.4.4): a 512-token BERT classifier gets `--max-model-len 512`, not 8192. RoBERTa and
XLM-RoBERTa models count their positions after the padding index, so 514 position embeddings hold 512
tokens (BGE-M3: 8192).

`vllm` passes `--max-num-batched-tokens`, the tokens vLLM works on in one step (1.4.5, #201): 2,048, at most
*Concurrent requests* x *Context length*, and 2,496 for Gemma 4 12B, 26B-A4B and 31B while the deployment takes
images, audio or video (vLLM never splits one of their images or videos over two steps, and its longest, a
32-frame video, is 2,496 tokens). That is what vLLM 0.32.0 chooses by itself on an A100 and on cards under 70 GB.
Left to itself it would choose 8,192 on an H100 or H200 and 16,384 from 160 GB, and the estimate, made before a
card is chosen, could not know which: a sliding-window layer (Gemma, gpt-oss) keeps its window plus two such steps
per request, so Gemma 4 12B at 16,384 x 1 was estimated at 5.25 GiB of KV cache where vLLM used 2.09. Now the two
agree on every card. On an H100 or H200 a long prompt is read in more, smaller steps than vLLM would choose there.

`vllm` starts a chat model with a tool-call parser, and a reasoning parser for the models that think, chosen by
the model's family (1.6.7, #378). The family is read from the `model_type` in the model's `config.json` (for Llama
also its 128,256-token vocabulary), so a model added from Hugging Face gets the same flags as the recommended one.
Whether a model thinks is read from its chat template when it is added (`chat_template.jinja`, else
`tokenizer_config.json`): a template with `</think>` or `<|think|>` thinks. Qwen3-Coder and Qwen3-*-Instruct-2507
are Qwen3 models whose templates have neither, so they get no reasoning parser (with one vLLM would return their
whole answer in `reasoning`). A model added before 1.6.7 is not known to think and gets none: remove it from the
catalog and add it again to get one.

| Family (`model_type`) | Flags `vllm` adds |
|---|---|
| Qwen3 (`qwen3`, `qwen3_moe`) | `--enable-auto-tool-choice --tool-call-parser hermes`, and `--reasoning-parser qwen3` if it thinks |
| Qwen3-VL (`qwen3_vl`, `qwen3_vl_moe`) | `--enable-auto-tool-choice --tool-call-parser hermes` |
| gpt-oss (`gpt_oss`) | `--enable-auto-tool-choice --tool-call-parser openai` |
| Gemma 4 (`gemma4`, `gemma4_unified`) | `--enable-auto-tool-choice --tool-call-parser gemma4`, and `--reasoning-parser gemma4` if it thinks |
| Llama 3.x (`llama`, vocabulary 128,256) | `--enable-auto-tool-choice --tool-call-parser llama3_json` |
| any other (Gemma 3, Mistral, Llama 2…) | none |

A flag in the deployment's *Extra engine arguments* or the model's engine arguments replaces the one of the
table it names (`--tool-call-parser qwen3_coder`, or `--reasoning-parser=deepseek_r1`); the others stay. The
recommended Qwen3-Coder entries (a `qwen3_moe` model) carry `--tool-call-parser qwen3_coder` as their engine
arguments, so they get Qwen's parser for their XML tool calls instead of `hermes`. These
flags are applied when a replica starts: a running deployment gets them at its next start. With a reasoning
parser vLLM returns the thinking in `reasoning` (`message.reasoning`, `delta.reasoning`), not in `content`;
llama.cpp returns it in `reasoning_content`. A custom recipe uses the same mechanism with `if_family` (and
`if_model: thinks`) in `optional_args` and `tools_arg` (the flag without which the gateway does not send it requests with `tools`).

`llama-cpp` serves text to speech too, with a TTS GGUF and its projector, on every variant above.

`llama-cpp` runs llama.cpp **1.0.0** (1.3.1), its first release with a semantic version. The release's
images and archives are those of the nightly build of the same commit, `b12359`, so the image tags
name the version, the build and the commit (`server-vulkan-v1.0.0-b12359-b1b770d`), and
`llama-server --version` says `1.0.0-dev (build 12359)`. Until 1.3.0 it ran build `b12242`. Every flag
the recipe passes is the same in both. Its *KV cache type* (`kv_cache`, under **Advanced**) is `f16`
by default; `f8_e4m3` (FP8, new in llama.cpp 1.0.0) stores the KV cache in one byte a value instead of
two, so the estimate's KV cache halves: for Qwen3-4B at a context of 8,192, 1.125 GiB a sequence
becomes 0.5625 GiB (576 MiB less a concurrent request). FP8 has kernels for the CPU, CUDA and ROCm;
llama.cpp has none for Vulkan, so leave it at `f16` there. Some architectures refuse it (MLA models
such as DeepSeek), and the replica then fails to start: set it back to `f16`.

stable-diffusion.cpp publishes its images only under tags that move with every build (`master-vulkan`,
`master-cuda`). The recipe pins the builds that were checked by digest; `scripts/pin_images.py` keeps
them (it reports that the tag moved on as information) unless it is run with `--move-rolling`. Its later
Linux releases are built on Ubuntu 26.04 (glibc 2.43), which is why the CPU process is an earlier build;
its OpenAI API is the same. `sd-server` has no API key: an agent without the key guard (before 1.1) gets
no `sd-cpp` replica. The first CUDA pin (build `465adf3`) crashed with Z-Image-Turbo on an A100
([#43](https://github.com/xianhong1208/forgeyard/issues/43)); build `3bad892` replaced it.

Every image is pinned by digest as well (`tag@sha256:…`); the tag is what the pages show.
`scripts/pin_images.py` records in `forgeyard/recipes/images.lock.json` the ids a correct copy of each
image can show (index, manifest and config digests, and a content id per platform), so a copy loaded
with `docker load` on a machine without registry access is checked and used:
[Offline machines](how-to.md#offline-machines).

A variant's fields: `name`, `when` (`vendor`: `nvidia`, `amd` or `cpu`; `arch`: AMD gfx targets or
CPU architectures; `compute_capability` and `driver`: comparisons such as `>=8.0`), `runtime`
(`container` or `process`), `image` and `entrypoint` (container), `engine` (`url`, `sha256`,
`binary`: a release the agent downloads) or `command` (an installed program) for a process, `args`
and `env` to replace the recipe's, and `amd_kfd` (AMD containers; `true` by default: `/dev/kfd` and
the card's render node; `false`: the render node only, for engines that use only Vulkan), and `unsupported` (1.3.1: parameter
values the variant cannot run, such as `{kv_cache: [f8_e4m3]}`; a deployment with one of them is never
placed on it, and the placement says why).

The `vision` recipe (1.4) runs Forgeyard's own vision server with `--task {task}` (the model's task,
a placeholder of its own) and `--model {model_path}`. Its image is pinned by digest like every other
engine's (1.4.1), so a loaded copy is checked by its recorded ids and a machine without registry access
gets it through the server. A server upgrade does not change it: when a release changes the vision server,
the pin moves to the new image in a later version. A custom recipe may still name the image of the
server's own version, tag only, with `forgeyard_image: vision` (or `vision-cuda`) instead of `image` (how
1.4.0's `vision` recipe named it); such an image is neither checked nor relayed. A model is a vision model when its
`config.json` names an `…ForObjectDetection` architecture (detect: RT-DETR, D-FINE, DETR without a timm
backbone…), SAM 2 or 2.1 (segment) or an `…ForDepthEstimation` one (depth: Depth Anything, DPT…). A
Hugging Face vision model is only added with a permissive licence (Apache-2.0, MIT, BSD): another
licence, or none, answers 422 `not_a_vision_model` (Depth Anything V2 Base and Large are CC-BY-NC-4.0,
Ultralytics' YOLO checkpoints AGPL-3.0). A zero-shot (open-vocabulary) detector, one of transformers'
zero-shot detection models known by its `model_type` or architecture (Grounding DINO, MM-Grounding-DINO and
LLMDet, OmDet-Turbo, OWL-ViT, OWLv2), is a detect model marked `zero_shot` (1.4.4, #142; 1.4.3 refused them,
and one added before 1.4.3 is known by the config the catalog kept, with no migration). OmDet-Turbo is refused
like DETR with a timm backbone: its transformers port loads its backbone through timm (422 `not_a_vision_model`
when added, or when one kept from before 1.4.3 is deployed). An image classifier (1.4.4, #141, task
`image-classify`) is a model whose `config.json` names an `…ForImageClassification` architecture (fixed classes:
ViT, ConvNeXt V2, DINOv2…; a timm checkpoint, `timm_wrapper`, is refused) or a CLIP-like one (marked `zero_shot`:
CLIP, SigLIP, SigLIP 2, ALIGN, AltCLIP, Chinese-CLIP, MetaCLIP 2), served as `vision-classify`. Zero-shot
detectors and image classifiers run on a vision image from 1.4.4 on: on a recipe whose `forgeyard-vision`
image is older, deploying or estimating one answers 422 `vision_image_too_old`, naming both versions (a
pre-release such as `1.4.4rc1` counts as the release it leads to, 1.4.4); an image of another name (a local
build) is taken as it is. OpenCLIP's own weights beside a CLIP repository's transformers ones (`open_clip_*`)
are neither read nor downloaded.
Estimate: the files plus 1 GiB on a GPU (and the CUDA context),
1.25 GiB of RAM on a CPU, measured with the three recommended models (peak 0.66 to 1.12 GiB on a CPU);
Grounding DINO and MM-Grounding-DINO add 512 MiB (their text encoder and 800-pixel features: peak 2.24 GiB on a
CPU with 0.64 GiB of files, 1.4.4).

The `transformers` recipe (1.5.4, #141 and #144) runs the same Forgeyard image as `vision`, with `--task embed` or
`--task classify`: image embeddings at `/v1/embeddings` and text classification at `/v1/classify`. It is offered for
an `embed` model that is CLIP-like (CLIP, SigLIP, SigLIP 2, ALIGN, AltCLIP, Chinese-CLIP, MetaCLIP 2: texts and
images in one space) or DINOv2 (`Dinov2Model`, images only), and for every `classify` model (fixed labels:
DistilBERT, DeBERTa, BERT, RoBERTa, XLM-R…; or zero-shot with an NLI model, whose labels come with each request), and
listed after the other recipes that serve the model: a text embedding model keeps `vllm-pooling` only, and deploying
one on `transformers` answers 422 `incompatible`.

Which engine a model is offered, and so its default (the first of its recipes: the deploy form, the add preview),
1.5.4: `vllm-pooling` keeps every model it served before (text embedders, BERT, RoBERTa, XLM-R and the other
classifiers of vLLM's list), first; it is not offered an image embedder (CLIP-like, DINOv2), an NLI model or a
classifier of another architecture, which the transformers server alone serves. A multimodal embedding model that vLLM
serves with chat-style messages (Qwen3-VL-Embedding, GME: a vision tower in a model added as `embed`) is refused when
added (422 `no_engine`): it is planned for a later 1.5 patch. An entry added before 1.5.4 that `vllm-pooling` does not
run is refused on it at deploy (422 `incompatible`). The catalog keeps what an embedding model takes (`embed`: its
family, `modalities` text and image, image or text, its vector size and text length) and the languages its card names
(`languages`; the recommended list gives them when the card names none). The recommended list adds two zero-shot
classifiers (`bge-m3-zeroshot-v2.0-c`, multilingual; `roberta-base-zeroshot-v2.0-c`, English only; MIT weights trained
on commercially friendly data only) and SigLIP 2 base, CLIP ViT-B/32 LAION-2B and DINOv2 small as embedding models
(Apache-2.0 and MIT; one repository may be listed once per task, so SigLIP 2 and CLIP are there as image classifiers
too). No code from a model's repository is run: a `config.json` with
`auto_map` stops the replica at start. Parameters (advanced): `threads` (4, a CPU's torch threads), `max_images`
(32, images per embeddings request, each at most 20 MiB and 40 megapixels) and `max_pairs` (256: a zero-shot model
runs once per text and label, so texts x labels per request is at most this). The server itself:

- `POST /v1/embeddings`: `input` is a text, or a list of texts, `{"text": …}` and `{"image": "<base64 or data:
  URI>"}` items (the Jina shape; the gateway fetches image URLs, the engine never does); answered in OpenAI's shape,
  each vector L2-normalised, in the order sent; `encoding_format` `float` or `base64`; `dimensions` only the model's
  own. Texts are cut to the model's length (CLIP 77 tokens, SigLIP 64) and counted in `usage.truncated_inputs`;
  `usage` also counts `images` and `kilopixels`. An image-only model (DINOv2) refuses texts (400
  `text_not_supported`).
- `POST /classify` (and `/v1/classify`): vLLM's request and answer (`input`, `truncate_prompt_tokens`,
  `use_activation`; `data[index, label, probs, num_classes]`, `usage`). A zero-shot model also takes `labels`
  (required, at most 32 distinct names), `multi_label` (false) and `hypothesis_template` (`"This text is about {}."`)
  and answers transformers' zero-shot pipeline: `probs` in the request's label order, which the answer echoes
  (`labels`, `multi_label`); single-label probabilities add up to 1. A fixed-label model given `labels` answers 400
  `labels_not_supported`, a zero-shot one without them `labels_required`; too many pairs `too_many_pairs`.

On a CPU it holds the weights in float32 (half precision is several times slower there: a bge-m3 NLI pass took 1.4 s
in float16, 0.2 s in float32 on four threads), so the estimate counts a 16-bit checkpoint's parameters at 4 bytes each
(recipe estimate field `cpu_float32`) plus 1.25 GiB; on a GPU the files plus 1 GiB, like `vision`. The tasks need a
vision image from 1.5.4 on, which the built-in recipe pins (`forgeyard-vision` 1.5.4rc1); on a custom recipe that names
an older one, deploying or estimating answers 422 `vision_image_too_old`. The gateway's side: [Embeddings](#embeddings) and
[Text classification](#text-classification).

A video recipe (1.3) has a `video` block: `request: vllm-omni` (vLLM-Omni's asynchronous jobs) and
`frames_step` (4: the engine makes k x 4 + 1 frames). It serves only the `video` task, as
`openai-videos`, and its `{keep_seconds}` placeholder is the deployment's `keep_minutes` and an hour.

### Trainer recipes

(1.8.1) A trainer recipe (`kind: trainer`) says how a [training job](#fine-tuning-through-the-api) runs. It is not an
engine: no deployment can name it, and engine lists never show it. The built-in one is `trl-lora` (Forgeyard's
trainer image, TRL and PEFT); a custom one is added, changed and deleted through `/api/recipes` like a custom engine
recipe, with `kind: trainer` in its YAML. A recipe keeps its kind (`422 kind_changed`), and one that a job that is not
finished names cannot be deleted (`409 recipe_in_use`, `jobs` names them).

| Field | What |
|---|---|
| `name`, `title`, `description` | as in an engine recipe |
| `methods` | the adapters it trains: `lora`, `qlora` |
| `defaults` | what `"auto"` means: `n_epochs` (3), `batch_size` (16), `learning_rate` (2e-4, multiplied by the job's `learning_rate_multiplier`), `lora_rank` (16), `lora_alpha` (0: twice the rank), `lora_dropout` (0.05) |
| `micro_batch`, `max_length`, `save_minutes` | examples per step on the device (the rest by gradient accumulation), tokens per example, minutes between checkpoints |
| `stop_grace` | seconds between asking the trainer to stop and killing it, so it can save a checkpoint (120) |
| `estimate` | `overhead` and `cpu_overhead`, added to the memory estimate |
| `args`, `env` | the program's arguments and environment; `args` may use `{model_path}`, `{job_in}` and `{job_out}` |
| `variants` | as in an engine recipe (`when`, `runtime`, `image` or `command`, `entrypoint`, `env`), plus `forgeyard_image` (`train`, `train-cuda`, `train-rocm`: Forgeyard's trainer image at the server's version) and `unsupported` (methods this variant cannot train) |

The program reads `{job_in}/job.json` (method, the resolved hyperparameters, `base_repo`, `micro_batch`,
`max_length`, `seed`, `save_minutes`) and `train.jsonl` (and `valid.jsonl`), and writes into `{job_out}`:
`checkpoints/`, `metrics.jsonl` (one line per logged step: `step`, `total_steps`, `epoch`, `loss`, `learning_rate`,
`grad_norm`, `eval_loss`, `at`), `adapter/` (`adapter_config.json`, `adapter_model.safetensors`) and `result.json`.
Exit 0: the adapter is written; 75: stopped by SIGTERM, with a checkpoint when training had started; anything else:
failed.

| `trl-lora` variant | Runs on | Image |
|---|---|---|
| `cuda` | NVIDIA, compute capability 7.0+, driver 580+ | `docker.io/tonyhuang1101/forgeyard-train:<server version>-cuda` (torch +cu130) |
| `rocm` | AMD (LoRA only) | `…/forgeyard-train:<server version>-rocm` (torch +rocm7.2) |
| `cpu` | x86_64 and aarch64 in a container (LoRA only; slow, for small models and tests) | `…/forgeyard-train:<server version>` |

### Newer versions of the built-in recipes

1.5.2 (#95). `POST /api/engine-updates/check` (admins) asks, now, every built-in recipe's own image
repositories (`GET /v2/<repo>/tags/list`, following `Link: rel="next"`: GHCR answers 1,000 tags a page;
`HEAD` of a candidate tag for its digest, which Docker Hub does not count as a pull) and GitHub's releases
(anonymous: 60 requests an hour per address; a check makes about five). Through the server's model-source rules
(https and public addresses; `MODEL_ALLOW_PRIVATE_HOSTS`), at most 20 seconds a request and 90 seconds in all,
at most 30 pages of tags per repository. It answers 200 with the result even when a registry fails (that engine
says `could_not_check`), and 409 `check_running` while another check runs. The `vision` recipe is not checked.

`GET /api/engine-updates` (everyone signed in) returns `{"result": …, "can_check": bool}`, `result` being null
before the first check. The result is kept in one `server_settings` row, `engine_updates` (no migration), and each
check is audited as `recipe.updates_checked` with the newer versions per recipe.

```json
{"checked_at": "…", "checked_by": "admin", "seconds": 21.4, "github_requests": 5,
 "engines": {"vllm": {"recipe": "vllm", "version": "0.35.0", "kind": "release", "status": "newer",
   "newest": "0.36.0", "errors": [], "candidates": [
     {"version": "0.36.0", "kind": "release",
      "release": {"tag": "v0.36.0", "url": "https://github.com/vllm-project/vllm/releases/tag/v0.36.0", "published_at": "…"},
      "variants": [
        {"name": "cuda", "available": true, "tag": "v0.36.0", "digest": "sha256:…", "image": "vllm/vllm-openai:v0.36.0@sha256:…"},
        {"name": "cuda-12.9", "available": false, "why": {"code": "no_image", "tag": "v0.36.0-cu129", "last": "0.32.0", "text": "…"}}],
      "mentions": [{"flag": "--gpu-memory-utilization", "lines": 5, "excerpts": ["…"]}]}]}}}
```

| Field | Values |
|---|---|
| `status` | `newer`, `newer_build` (a moving tag points at a later image), `up_to_date`, `partly_checked`, `could_not_check`, `not_checked` (the vision image) |
| `kind` | `release` (tags carry the version), `rolling` (moving tags only: stable-diffusion.cpp), `own` |
| `candidates` | newest first, at most 8: stable versions greater than the recipe's `version`, found as tags of each variant's form (the built-in tag with its version replaced; llama.cpp's `-b<build>-<commit>` optional). Release candidates, nightlies and other tags never match |
| `variants[].why.code` | `no_image`, `tag_unversioned`, `registry_error`, `digest_failed`; process variants: `installed_command`, `not_github`, `release_unknown`, `no_release`, `no_archive`, `no_sha256`, `github_error`; moving tags: `not_moved`, `not_newer`, `other_build` |
| `mentions` | the recipe's `--flags` (also in `snake_case` when two words or more) and environment variables that the release notes name, up to three lines each; `notes` instead when the notes could not be read (`no_notes`, `github_error`) |
| `upstream` | `release_without_image`: GitHub has a newer stable release whose images are not published yet |

`GET /api/engine-updates` also returns `signatures`: per built-in recipe, what its engine's project signs
(`{"signed": true, "kind": "github-attestation", "repository": "ggml-org/llama.cpp"}`, or `{"signed": false, "text": …}`).

#### Trying a version: engine copies

`POST /api/recipes/{name}/try {"version": "0.36.0", "name": "vllm-0-36-0"}` (admins; `name` optional) makes a custom
recipe from the built-in `{name}` for a version the last check found, and answers 201 with the new recipe, the
variants left out and the signatures. It takes a version, never an image: each variant's tag comes from the stored
result, checked again against the built-in variant's own tag form; the registry and repository always come from
the built-in variant's image. Each included image's digest is resolved again (a tag that moved since the check is a
409 `digest_moved`), its recorded ids are read from the registry by digest, as `scripts/pin_images.py` does for
the lock file (`forgeyard/workloads/pinning.py`), and its signature is verified where the project publishes one.
A process archive's SHA-256 is read again from GitHub.

| Answer | Code | When |
|---|---|---|
| 409 | `check_again` | no check result for that version, the built-in changed since the check, or the stored answer is not one Forgeyard can use |
| 409 | `name_taken`, `builtin_name`, `not_builtin`, `try_running`, `digest_moved` | as named (`digest_moved` names the `variant`) |
| 422 | `invalid_name`, `nothing_to_pin`, `signature_failed`, `signature_missing` | a signature that does not verify, or a signing project with no attestation for that digest |
| 502 | `cannot_verify`, `registry_error`, `github_error` | GitHub, Sigstore's trust root or a registry could not be reached, or (`cannot_verify`) this server has no sigstore: nothing is made. `cannot_verify` carries `can_override` |

`"allow_unverified": true` makes the copy although its signatures could not be checked (`cannot_verify` only, and only
while `can_override` is true): each signed image and archive records `{"status": "not_verified", "reason",
"overridden_by", "at"}`, the console shows it as *Not verified*, and `recipe.created` carries `"unverified_override":
true` and the variants (`not_verified`). A signature that fails, or is missing for a project that signs, is never
overridden.

The copy is the built-in's YAML text with a header comment, `name`, `title` (`vLLM 0.36.0`), `version`, the new
images (`repo:tag@sha256:…`) and archives, the left-out variants removed, and two fields (custom recipes only):

| Field | Meaning |
|---|---|
| `based_on` | the built-in recipe (same `engine`) it came from. A catalog model's `engine_args` for that recipe apply to the copy too, unless the model has an entry of the copy's own name |
| `copy` | `from_version`, `kind` (`release` or `build`), `made_at`, `made_by`, `left_out` (`variant`, `code`, `text`, `params`), `archives` (`variant`, `release`, `signature`) |

Audited as `recipe.created` with `based_on`, `from_version`, `version`, `images`, `left_out` and `signatures`. Copies
are changed and deleted as any custom recipe.

**`image_pins`** (migration `0016_image_pins`, additive): one row per pinned image reference (`ref`, primary key),
shared by the copies that name it: `entry` (`{"index", "platforms": {"linux/amd64": {"manifest", "config",
"content"}}}`, the shape of `forgeyard/recipes/images.lock.json`), `signature`, `recorded_by`, `recorded_at`. Every
reader of recorded ids reads the lock file first, then this table (`images.entry_for`): the relay through the
server, the ids sent with a replica or a download for a `docker load`ed copy, a machine's engine images and their
removal, an engine page's presence. The server holds the rows in memory (loaded at start, reloaded after each
change); a row that no custom recipe names any more is removed when a recipe is changed or deleted. Going down to
0015 drops the table: copies then pull their images directly, by digest. `GET /api/recipes/{name}` adds `pins`: per
variant, the row's `signature`, `recorded_at` and `recorded_by`.

**Signatures.** Verified on the server only (agents run the digest the server pinned), with
[sigstore-python](https://github.com/sigstore/sigstore-python) (Apache-2.0). It is the server's own extra
(`uv sync --extra server`; the server image has it): the agent's wheel and image do not carry it, and a server
without it cannot check signatures (`cannot_verify`).

| Engine | Published | Checked |
|---|---|---|
| llama.cpp | GitHub artifact attestations (SLSA provenance in a Sigstore bundle) for its images and release archives | the bundle from `GET https://api.github.com/repos/ggml-org/llama.cpp/attestations/sha256:<hex>` (anonymous): the certificate chains to Fulcio and was valid when the entry was logged in Rekor (inclusion proof and checkpoint), the DSSE signature, the OIDC issuer `https://token.actions.githubusercontent.com`, the source repository, the signer being a workflow file of that same repository, a SLSA provenance v1 statement whose subject is that digest |
| vLLM, vLLM-Omni, speaches | nothing | recorded as `{"status": "unsigned", "note": …}` |
| stable-diffusion.cpp | an unsigned BuildKit provenance manifest | recorded as unsigned |

A verified image or archive records `{"status": "verified", "repository", "workflow", "ref", "commit", "run",
"predicate", "issuer", "log_index", "signed_at"}`. The trust root (Fulcio's certificates, Rekor's and the CT logs'
keys) comes from Sigstore's TUF repository, `https://tuf-repo-cdn.sigstore.dev`, refreshed through the same network
rules (kept for 5 minutes, metadata in `DATA_DIR/sigstore/`); the first refresh starts from the root shipped with
sigstore-python. A refresh that fails is `cannot_verify`. A server that reaches only its registries (an
air-gapped site with a mirror) cannot verify a signed engine's version: an admin may make the copy anyway, and it
stays marked *Not verified*.

### Trial runs through the API

1.5.2 (#95). A trial deploys one catalog model with an engine on one machine for a few minutes, checks it and removes
it ([how-to](how-to.md#try-out-a-new-engine-version-before-switching)).

| Request | Who | What |
|---|---|---|
| `POST /api/recipes/{name}/trials {"model", "machine_id", "params"?, "timeout_minutes"?, "dry_run"?}` | admins, operators | 201 `{"trial": …}`. `params` left out: those of a deployment of the model on the built-in engine (`params_from`), else the engine's defaults; `gpus` follows the machine's variant. Sleep, automatic replicas and `first_answer_timeout` are dropped. `timeout_minutes` bounds the start (30 by default, 5 to 180); measuring and asking have 15 minutes of their own. `dry_run`: 200 with `estimate`, `placement`, `params`, `params_from`, `engine_on` (whether its image is on the machine), `running` and `limit`; nothing is made |
| `GET /api/recipes/{name}/trials` | everyone signed in | the latest 50, newest first, and `can_run`; still answers after the recipe is deleted |
| `GET /api/engine-trials/{id}` | everyone signed in | one trial, with its `events` (the temporary deployment's last 15), `log_tail` (the replica's last output), `requests` and `memory` (each reading) |
| `POST /api/engine-trials/{id}/cancel` | admins, operators | removes its deployment; 409 `not_running` once it has ended |

Refusals: 404 `not_found`, `model_not_found`, `machine_not_found`; 422 `incompatible` (the engine does not serve the
model), `invalid_params`; 409 `machine_offline`, `does_not_fit` (with `machines` and `estimate`, as a deploy),
`trial_running` (one per engine), `too_many_trials` (four on a server). While a trial runs, `DELETE` of its recipe or
its model answers 409 `trial_running`.

```json
{"trial": {"id": 7, "recipe": "vllm-0-36-0", "builtin": "vllm", "engine_version": "0.36.0",
  "model": {"id": 1, "name": "qwen3-0.6b", "task": "chat"}, "machine": {"id": 2, "name": "gpu-01"},
  "gpus": [{"key": "nvidia:GPU-…", "index": 4, "model": "NVIDIA A100 80GB PCIe"}],
  "params": {"context": 4096, "concurrency": 4, "gpus": 1, "share": "vram"}, "params_from": "chat",
  "estimate": 5948108800, "reserved": 5948108800, "state": "passed", "phase": null,
  "start": {"seconds": 95.2, "phases": {"image": 2.1, "engine": 93.1}, "source": "agent"},
  "measured": 5551245721, "p50_ms": 120, "p95_ms": 180, "first_answer": "A GPU is a processor …",
  "checks": [{"id": "memory", "label": "Memory", "value": 5551245721, "expected": "at most 5.54 GiB (reserved; estimate 5.54 GiB)",
              "ok": true, "note": "Approximate: …", "codes": [{"code": "approximate"}]}],
  "why": null, "summary": "Passed: ready in 95 s, 6/6 answers, p50 120 ms, +5.17 GiB of 5.54 GiB reserved.",
  "comparison": {"builtin": "vllm", "deployment": {"id": 3, "name": "chat", "reserved": 5948108800, "start_seconds": 112.0,
                                                    "same_machine": true}, "trial": null}}}
```

| Field | Values |
|---|---|
| `state` | `running`, `passed` (no check failed), `failed`, `cancelled` |
| `phase` | while running: `starting`, `measuring` (memory readings after it is ready), `asking`, `settling` (one reading after the answers) |
| `checks[].id` | `started`, `memory`, `answers`, `latency`, `same_answer`; `ok` is `true`, `false` or `null` (not checked, the note says why) |
| `checks[].codes` | what the note says, for the console's translation: `slower`, `log`, `timeout_reason`, `not_run`, `approximate`, `approximate_ram`, `cards`, `after_answers`, `over`, `not_measured`, `went_down`, `went_down_ram`, `first_answer`, `error`, `not_asked` (`why`: `video`, `none`), `no_address`, `no_answer`, `same`, `different` |
| `memory_unmeasured` | why the memory has no number: `went_down` (other work on the card released memory during the trial, so the difference would be negative), `went_down_ram` (the same for the machine's RAM), `no_readings`; then `measured` is null and the summary says it in words, never as a number |
| `why` | why it failed or ended early: `start_failed`, `unplaced`, `timeout` (`phase`, `minutes`), `gone`, `error`, `restarted`, `stopped`, `not_ready`, `checks` (`checks`: the failed ids), `cancelled` (`who`) |

The memory check takes the machine's readings of the replica's card (or of its RAM) before the engine was launched
and after it was ready, three each when they come in time (the agent sends them with its heartbeat), and fails when
the largest difference, including one reading after the answers, exceeds what the replica reserved by more than 5%.
It is approximate on a card other work uses (more than 512 MiB in use before, or another Forgeyard replica there).

**Data.** Table `engine_trials` (migration `0018_engine_trials`, additive: going down drops it, so finish or cancel
trials first): one row per trial with the recipe and its built-in (`builtin`), `engine`, `engine_version`, `model_id`
and `model_name`, `task`, `node_id` and `machine_name` (the names outlive the model and the machine), `gpus`, `params`,
`estimate`, `reserved`, `deployment_id` (the temporary deployment while it exists), `requested_by`, `created_at`,
`ready_at`, `finished_at`, `deadline_at`, `state`, `phase`, `checks`, `comparison`, `measurements` and `summary`. The
temporary deployment is an ordinary `deployments` row without a gateway route, named `trial-<id>-<4 hex>` and pinned
to the machine; every list, loop and check that should not see it leaves out the deployments `engine_trials`
names. A server that starts with a trial still `running` ends it as `failed` (`why.code` `restarted`) and removes
its deployment. Audited as `engine_trial.started`, `engine_trial.finished` (`state`, `failed` checks) and
`engine_trial.cancelled`.

## Container images

Each release publishes two images on Docker Hub, built by CI from the release's tag (and the vision
server's, `docker.io/tonyhuang1101/forgeyard-vision`, `X.Y.Z` and `X.Y.Z-cuda`, which the `vision` recipe
pins by digest; and, 1.8.1, the trainer's, `docker.io/tonyhuang1101/forgeyard-train`, `X.Y.Z`, `X.Y.Z-cuda` and
`X.Y.Z-rocm`, which the `trl-lora` [trainer recipe](#trainer-recipes) names):

| Image | What | Platforms |
|---|---|---|
| `docker.io/tonyhuang1101/forgeyard` | The server (`Dockerfile.server`) | linux/amd64, linux/arm64 |
| `docker.io/tonyhuang1101/forgeyard-agent` | The agent (`Dockerfile.agent`) | linux/amd64, linux/arm64 (AMD GPUs: amd64 only) |

- **Tags**: `1.7.1` (exactly that release), `1.7` (its newest patch release), `latest` (the newest
  release). A pre-release only gets its own version. Each image carries OCI labels (source,
  licence, version, revision), its build provenance and an SBOM.
- **The server image** runs `python main.py` as the account `forgeyard` (uid 10001), with
  `DATA_DIR=/data` (a volume), `HOST=0.0.0.0` and `PORT=7860` (exposed), and a health check on
  `/api/health`. [Run the server in Docker](how-to.md#run-the-server-in-docker).
- **The agent image** runs `forgeyard agent` behind `tini`, as root (it drives the host's Docker),
  with `FORGEYARD_LIMITS=rlimit`, the workload account `forgeyard-run` (uid 990) and a volume at
  `/var/lib/forgeyard-agent`. [Run the agent in Docker](how-to.md#run-the-agent-in-docker).
- **Which agent image a server names**: [`AGENT_IMAGE`](#machines), else the published one at the
  server's version. When nothing is published (the namespace in `forgeyard/install/images.py` is
  empty) and `AGENT_IMAGE` is not set, it names a local build, `forgeyard-agent:<version>`, and
  **Add a machine** shows how to build it.

## Files and directories

On the server, in its folder (in the server image: in the `/data` volume, without `data/`):

| Path | What |
|---|---|
| `.env` | Settings |
| `data/forgeyard.db` | The database (SQLite) |
| `data/secret.key` | The key that encrypts stored secrets (0600) |
| `data/tls/ca.crt`, `ca.key` | Forgeyard's certificate authority (the key 0600) |
| `data/tls/server.crt`, `server.key` | The server certificate, renewed by itself |
| `data/secrets.json` | The one-time setup token, until setup is done |
| `data/batches/` | 1.6.6: Batch API files (0700; each file 0600): prompt and answer content, not encrypted, deleted when they expire ([Batch files](#batch-files)) |

On a machine installed with the one-line install:

| Path | What |
|---|---|
| `/etc/forgeyard/agent.toml` | The agent's settings |
| `/var/lib/forgeyard-agent/` | The credential (`credential.json`, 0600), the pinned CA (`server-ca.pem`), the replicas' records and logs |
| `/var/lib/forgeyard-agent-work/` | One working directory per process replica |
| `/srv/forgeyard-models/` | The model cache; (1.5.0) its `engine-cache/` holds the engines' compile caches of recipes that keep them |
| `/opt/forgeyard/` | The agent program: its Python environment and the downloaded wheel |
| `/usr/local/bin/forgeyard` | The `forgeyard` command |
| `/etc/systemd/system/forgeyard-agent.service` | The service (`KillMode=process`, `Restart=always`) |

## Ports

| Port | Where | What |
|---|---|---|
| `7860` | server | Web UI, API, `/v1`, the agents' WebSocket, `/install.sh` (one port, HTTPS) |
| `30000–32767` | machines | Published ports of services and model replicas (the agent's `port_range`); the server must be able to reach them |

Agents need no inbound port of their own: they connect to the server.
