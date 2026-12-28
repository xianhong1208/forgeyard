"""Extensions (1.6.1, #190): code distributed separately from this repository (the enterprise edition's package)
that adds to the server through a small, internal interface.

This is not a public plugin API. It is versioned to the exact release: an extension names the one Forgeyard version
it was built for (`requires`), and the server refuses to start with any other, so a hook may change in any release.

**Loading.** At startup (create_app) every entry point in the group `forgeyard.extensions` is loaded, by name. Its
object, or the object its callable returns, has `name`, `version`, `requires`, optionally `edition` ("enterprise"),
and `register(reg)`, which calls the registration methods below. The server logs `extension loaded: <name>
<version>`; GET /api/info names the edition and the features, and Setup health lists the extensions (admins).

**Hooks.** Each has a community default, used when no extension registered one, and nothing else changes then:

| Registration | Called by | Without an extension |
|---|---|---|
| `router(APIRouter)` | create_app, after the community routers | no route |
| `migrations(path)` | migrate.upgrade(): the path joins Alembic's version locations; `upgrade heads` | `heads` = `head` |
| `placement_filter(fn(db, ctx, nodes) -> nodes)` | scheduler.evaluate(): machines left out are refused with a reason; (1.8.1, #582) the training dispatcher, over a job's machines | every machine |
| `gpu_filter(fn(db, ctx, node, cards) -> cards or (cards, reason))` (1.7.1, #465) | scheduler.evaluate_node(): the GPUs of a machine (Accelerator rows, already on the machine's GPU allowlist and the deployment's GPU choice) the deployment may use; the others are never picked, and a machine left with none says the filter's reason, or "none of the GPUs it may use here"; (1.8.1, #582) the training dispatcher, for a job's GPU variant | every card |
| `placement_check(fn(db, ctx, ask) -> None or (code, text))` | scheduler.preview() (deploy, edit, trials, model pages), scheduler.place_replica() (start, wake, restart, move, new replicas), autoscale's room check; (1.8.1, #582) the training dispatcher, before it places a queued job (a refusal keeps it queued with the text) | allowed |
| `gateway_check(fn(caller, route) -> None or (status, code, text[, extra]))` | the gateway, before the key's rate limits and before routing (forward(), video jobs) | allowed |
| `usage_observer(fn(rows))` | the usage recorder, after each write: the counts it added | — |
| `findings(fn(advisor_ctx) -> findings)` | the setup advisor | none |
| `features(names)` | GET /api/info `features`: which pages the console shows | [] |
| `audit_actions(prefixes)` | GET /api/info `audit_actions`: the audit page's action filter | [] |
| `switch_policy(fn(db, deployment, recipe) -> None or (code, text))` | changing a deployment's engine version | allowed |
| `background(fn(db), seconds, leader_only=False)` (1.6.3; `leader_only` 1.8.0) | the app's lifespan: one task per job, every `seconds` (the first run `seconds` after the start), each run in a worker thread with its own session (committed when `fn` returns, rolled back when it raises); a run that raises is logged and the job runs again next time; a `leader_only` job skips a run while `is_leader("extension:<its name>")` says no | no job |
| `retention_floor(fn(db, stream) -> None or int)` (1.6.3) | the request log's hourly prune (`stream` "requests"): rows with an id at or above the lowest floor are kept until they are HARD_CAP_DAYS past the retention | prune by age only |
| `notify_defaults(dict)` (1.6.4) | the notification kinds (forgeyard/notify/kinds.py): {finding id: {"on", "severity", "repeat_hours", "resolve", "templates", "label", "description"}} makes each of the extension's Setup health findings a kind of its own | its findings follow `setup.error` / `setup.warning` |
| `notify_route(fn(db, alert, channels) -> channels)` (1.6.4) | the alert evaluator, before a message is queued: the channels (NotifyChannel rows) this alert goes to | the channels that take its kind |
| `notify_hold(fn(db, alert, now) -> None or reason)` (1.6.4) | the alert evaluator: an alert held (a maintenance window) sends nothing until no hook holds it; one still firing then is sent | never held |
| `batch_admit(fn(db, caller, batch) -> None or (status, code, text))` (1.6.6) | POST /v1/batches, before the batch is stored: a refusal answers that status and code (team batch quotas) | admitted |
| `batch_order(fn(candidates) -> candidates)` (1.6.6) | the batch dispatcher, each round: the order in which batches with lines waiting take spare slots (priority classes) | oldest first |
| `batch_hold(fn(db, batch, deployment, now) -> None or reason)` (1.6.6) | the batch dispatcher, every few seconds: a batch held off a deployment (a window) starts no line there until no hook holds it | never held |
| `sso_resolve(fn(db, provider, claims) -> User or None)` (1.6.8) | single sign-on (forgeyard/api/sso.py), when no account is linked to the provider's `(issuer, sub)` yet, before the e-mail domain check and before a new account is made: the account to link it to | a new account |
| `sso_signed_in(fn(db, user, provider, claims))` (1.6.8) | single sign-on, after the session is made and before it is committed (group sync) | — |
| `login_check(fn(db, user, method) -> None or (code, text))` (1.6.8) | password sign-in (`method` "password"), its two-factor step ("code") and self-registration ("register", `user` None): a refusal answers 403 with that code; a check refusing "register" also makes `GET /api/auth/state` answer `registration: "off"` | allowed |
| `user_lock(fn(db, user) -> None or source)` (1.6.8) | the users API: what manages an account ("Okta directory"); a managed account's e-mail cannot be changed nor the account deleted there (409 `managed_by_directory`); every user's `managed_by` | not managed |
| `identity_provider_limit(fn(db) -> int)` (1.6.8) | the identity provider admin API (forgeyard/api/sso.py): how many providers admins may set up; the largest answer counts | 1 |
| `cloud_tiers(async fn(ctx) -> None or (status, code, text))` (1.7.0) | the gateway, before the first tier is tried, when a tier the request may use has a provider outside your network: an answer keeps the request inside your network (every such provider is left out; `status`, `code` and `text` answer it when nothing else is left). **Fails closed** | nothing kept local |
| `cloud_body(async fn(ctx) -> None or dict or (status, code, text))` (1.7.0) | the gateway, once per request, just before its body is first sent to a provider outside your network (`CloudSending._send_cloud`): a dict is the body to send instead (the same shape); a 3-tuple refuses the request. **Fails closed** | the body as it came |
| `answer_tap(fn(ctx) -> None or tap)` (1.7.0) | the gateway, each time a body is sent to a provider outside your network: the tap gets the bytes of the answer the client gets (`tap.feed(bytes)`) and how it ended (`tap.end(status, truncated)`). Fails open | — |
| `backup_files(fn(settings) -> paths)` (1.7.0) | making a backup archive (forgeyard/backup/make.py): files under the data folder that go into it as `files/<path>` and that a restore puts back | none |
| `backup_pg_dump(fn(settings, dest))` (1.7.0) | making an archive of a PostgreSQL server without `--pg-dump-file`: write a dump to `dest` (it goes in as `pg.dump`); raising fails the backup | the archive holds no database |
| `backup_recipients(fn(dek) -> (recipients, keep_passphrase))` (1.7.0) | making an archive: more recipients (header dicts with a `type` of the extension's own) that hold the data key; `keep_passphrase` False leaves the passphrase's recipient out | the passphrase only |
| `backup_unwrap(fn(recipient, identity) -> dek or None)` (1.7.0) | `forgeyard restore --identity FILE`: the data key from a recipient of the extension's type and the file's bytes | — |
| `backup_made(fn(db, made))` (1.7.0) | after an archive is made by the server (scheduled or from the console), in the backup thread: `made` is a `forgeyard.backup.make.Made` (path, bytes, sha256, manifest, and the data key for a rehearsal); a hook that raises is logged and recorded on the run | — |
| `backup_retention(fn(paths) -> paths to delete)` (1.7.0) | after each archive: which of the archives (newest first) to remove | the oldest beyond the schedule's `keep` |
| `start_check(fn(settings) -> None or text)` (1.7.0) | every start, after the secret key's check and before anything is made: a text refuses the start (a piece of the data that is missing) | allowed |
| `restored(fn(db, info))` (1.7.0) | the first start after `forgeyard restore`, in the transaction that ends every session: `info` is the restore marker (archive, created_at, server_version, copy) | — |
| `leader(fn(name) -> bool)` (1.8.0, #196) | each tick of the leader-only work (`LEADER_WORK` below) and of a `leader_only` background job: False skips that tick on this server. Every hook must answer True; one that raises counts as False | always True |
| `placement_lock(fn(db) -> context manager)` (1.8.0, #196) | `forgeyard.workloads.placement.locked(db)`, inside the process-wide placement lock: every placement pass (`place_pending`), and the autoscaler, the idle sweeper, a wake and a trial's placement preview while they hold it. `db` is the caller's session; a transaction-level lock taken there lasts until that session's transaction ends (`place_pending` commits inside it), which can be after the block (the idle sweeper's skipped deployments, a trial's preview), when the process-wide lock is already free: take the lock on a connection of the hook's own and give it back when the block ends. A hook that raises stops that placement (fails closed) | the process-wide lock only |
| `startup_offline(fn(db))` (1.8.0, #196) | the server's start, instead of marking every machine offline: the hook marks offline the machines no running server holds (the caller commits). A hook that raises stops the start | every machine is marked offline |
| `several_servers(fn() -> bool)` (1.8.0, #196) | once, at the server's start on PostgreSQL, before the migrations (forgeyard/serverlock.py): True from every hook lets this server share its database with other servers that answer True (it takes the server lock in shared mode); otherwise it holds the database alone and refuses to start next to any other server. A hook that raises counts as False | the server runs alone on its database |
| `stopping(fn())` (1.8.0, #196) | the server's shutdown, after its loops have stopped and its counts were written, before it gives the server lock back: hand over what this server holds (a leader lease). A hook that raises is logged and the next one runs | nothing |
| `agent_poke(fn(node_id))` (1.8.0, #196) | `forgeyard.machines.hub.Hub.poke`, after a change to a machine's desired state was committed (a placement, a stop, a deleted deployment, a cancelled download ...), whether or not its agent is connected to this server, after this server poked its own connection: tell the servers that hold the agent, which call `hub.poke_here(node_id)`. Called from any thread, also on the event loop: do not wait on the database there. A hook that raises is logged (at most once a minute) and the next one runs | only an agent connected to this server is told |
| `budget_store(fn() -> store or None)` (1.8.0, #196) | the budget ledger (forgeyard/gateway/budgets.py), at each reservation, settlement, release and reading: a store (the `BudgetStore` protocol there) keeps the month's spend and the reservations in flight where every server sees them, so one budget cannot be spent twice on two servers. The first hook that answers a store is used; None from every hook: the ledger in this process | the ledger in this process |
| `peers(fn() -> view or None)` (1.8.0, #196) | the gateway and the scheduling loops, at each use: what the other servers on the database report (the `Peers` class below: their rpm/tpm windows per key, requests in flight per replica, lines, drains, the use of each deployment, and (#546) the leader's autoscaling status, which the deployment page shows on every server). The first hook that answers a view is used | `NO_PEERS` (nothing from elsewhere) |
| `settings_changed(fn(name))` (1.8.0, #196) | after a change to a setting this server keeps in memory was committed (`SHARED_SETTINGS`): the hook tells the other servers, which call `reload_setting(name)`. One that raises is logged | — |
| `lock(fn(name, db) -> context manager)` (1.8.0, #196) | `registry.locked(name, db)` around a count and the row it allows (`LOCKS`): a lock in the caller's transaction, given back when the caller commits or rolls back at the end of the block. A hook that raises refuses the action | the process-wide lock of that action only |
| `forward_tunnel(async fn(request, node_id, uid) -> httpx.Response or None)` (1.8.1, #547) | the gateway's request to a replica reached through its agent's tunnel (`machines/tunnel.py` TunnelTransport), when the machine's agent stream is not connected to this server and the request is not itself a forwarded one, and (#572) when the stream closed while a tunnel was being opened on it (the agent moved away; nothing was sent): hand it to the server that holds the stream. The first answer that is not None is used | as without a hook: the agent is not connected here, the replica is not reached (502 `upstream_unreachable` when no other replica answers) |
| `agent_request(fn(node_id, message, timeout) -> answer dict or None)` (1.8.1, #571) | a console action that asks an agent one message and waits for its answer (a live log tail, a cache removal or prune, an engine image list or removal; the types in `AGENT_REQUESTS`) when the machine's agent stream is held by another server (`hub.held_elsewhere`): send `message` to that agent and return its answer (the dict the agent sent). Runs in a worker thread and may block up to `timeout` seconds; raise TimeoutError when the agent did not answer in time, ConnectionError when it cannot be reached. The first answer that is not None is used | 409 `agent_on_other_server` (a log tail shows the lines kept instead) |
| `training_admit(fn(db, caller, job) -> None or (status, code, text) or "hold")` (1.8.1, #41) | POST /api/training/jobs, before the job is stored: a refusal answers that status and code (team GPU-hour quotas); "hold" stores it as `pending_approval` (approval), and the extension moves it on | admitted, `queued` |
| `training_hold(fn(db, job, now) -> None or reason)` (1.8.1, #41) | `forgeyard.training.jobs.startable`, which the training dispatcher calls each round: a held job stays queued and is not placed until no hook holds it (schedules, per-team windows); (#582) also asked each round about every running preemptible job, and one held is stopped as at the training window's end (it saves a checkpoint and goes back to the queue) | never held |

Also part of the interface (1.7.0): `forgeyard.backup.state.outbound_held()` is True on a restored copy (`restore --copy`)
until an admin clears it; an extension that sends anything out of the server (an exporter) checks it and sends nothing.

**Batches** (1.6.6, #192; forgeyard/gateway/batches.py). `batch_admit` gets the caller (a KeyCaller) and the Batch
row about to be stored (its key, team, endpoint, model, `total` lines, completion window); it runs in a worker thread
and may read the database. `batch_order` runs on the event loop, from memory, and must not block: `candidates` are
`batches.Candidate` objects (`id`, `public_id`, `key_id`, `user_id`, `team_id`, `model`, `created_at`, `pending`: lines
not started yet), oldest first; the answer is the order to serve them in. A candidate the answer leaves out is served
after the ones it names, so a hook cannot make a batch disappear. `batch_hold` gets the Batch and Deployment rows in a
worker thread; a held batch keeps its lines waiting (its window still counts). A hook that raises is logged and
ignored: admitted, oldest first, not held.

**Training** (1.8.1, #41; forgeyard/training/jobs.py). `training_admit` gets the console caller
(`forgeyard.api.deps.Caller`) and the TrainingJob row about to be stored (its team, base model, dataset, method and
hyperparameters; no id yet). A refusal (status 400-599) wins over "hold" from another hook. `training_hold` gets the
queued TrainingJob. Both run in a worker thread and may read the database; a hook that raises is logged and ignored:
admitted, not held; a held job's reason becomes a job event ("Held: <reason>", once while it lasts). A job the extension
holds as `pending_approval` is moved on by the extension itself (status `queued`, or `cancelled` with its
`finished_at`). Training audit records are `training.*` (`audit.rows_after`). The training dispatcher asks
`placement_check`, `placement_filter` and `gpu_filter` about a job (1.8.1, #582) with a `ctx` that is a
`forgeyard.training.dispatch.Training`: `ctx.kind` "training", `ctx.job` the TrainingJob, `ctx.team_id`, `ctx.device`
(the variant tried: gpu or cpu), `ctx.gpus` (1 or 0), `ctx.share` "exclusive", `ctx.amount` (the training estimate),
`ctx.replicas` 1, `ctx.machine_id` and `ctx.deployment` None; `ask` is `Ask(adding=1)`. A running job is never asked
again, so a check never stops one.

**Identity** (1.6.8, #336). `sso_resolve` gets the IdentityProvider row and the ID token's verified claims; an
answer that is a User row of the same session (one the hook added is flushed) gets the provider account linked to it
(a UserIdentity row, audited `user.sso_linked` with `via` "extension"), and the sign-in then goes on as for an account already linked: a pending or
disabled account is refused (and the link is not kept), the provider's role mapping applies. Anything else, or a hook
that raises, is logged and ignored: a new account is made as without an extension. `sso_signed_in` runs in its own
savepoint: a hook that raises is logged, its writes are rolled back and the sign-in still succeeds. `login_check` runs
after the password and the account's status were checked and before the two-factor challenge or the session; a
refusal is not counted as a failed sign-in and is audited `auth.login_refused` with its code. It is not asked for the
first owner (/setup), single sign-on or set-password links (they start no session). A check that raises is logged and
allows (an extension's bug must not lock everyone out). `user_lock` answers the name of what manages the account, or
None; one that raises is logged and counts as None. Role and status changes stay allowed on a managed account. `identity_provider_limit`
answers a whole number; an answer below 1, not a whole number, or a hook that raises, counts as 1. A limit lowered
later removes no provider: it only refuses new ones.

A directory sync changes an account's status with `forgeyard.accounts.set_status(db, user, status)`, part of this
interface: the users API uses it too. It answers the changes made (`{"status": [before, after], "sessions_ended": n}`,
`{}` when the status is already that), ends every session of an account it disables, and raises
`accounts.OwnerProtected` for the owner, whose status never changes.

**Notifications** (1.6.4, #191). A route or hold hook that raises is logged and ignored: the alert goes to the
channels that take its kind, unheld (an extension's bug must not stop alerts). A route hook answers channel rows; it
may add channels that do not take the kind (routing rules); anything else, and a channel turned off, is dropped.
Escalation needs no hook: an extension's `background` job reads `notify_alerts` and queues more messages with
`forgeyard.notify.enqueue(db, alert_id, channel_id, event)`, part of this interface like `rows_after`. `alert` is the
NotifyAlert row (kind, scope, severity, state, facts, since_at, fired_at).

A kind's `label` and `description` (1.6.4) are {"en": str, "zh-TW": str}: GET /api/notify/kinds returns them, the
console's Events tab names the kind with them and grouped messages put the label in their title (English when a
language is missing, the finding id when none is given). `repeat_hours` counts for `"severity": "error"` only: on a
warning or info kind it is dropped at registration with one log line (only errors are sent again).

A gateway check's optional 4th element (1.6.2), a dict, adds fields to the error body next to `message`, `type`,
`param` and `code` (as a budget's refusal carries its numbers), e.g. `{"resets_at": "2026-12-01T00:00:00Z"}`; it
cannot replace those four. A 3-tuple adds none.

A gateway check runs on the event loop for every request: it must answer from memory and never block (no database,
no network). A hook that raises is logged and treated as allowing (a placement or request goes on): an extension's
bug must not stop models from serving.

**What a placement check is asked** (1.6.2, #190). `ctx` (forgeyard.models.catalog.Context) is the deployment as it
would run: `ctx.team_id` is its team (the one a deploy or an estimate names; in an edit's preview the new team when
the edit changes it), `ctx.replicas` how many replicas it would have, `ctx.deployment` the row (before it exists, an
object with `served_name` only). `ask` (`Ask` below) is what this placement adds:

| Call | `ask.adding` | `ask.release` | `ask.replacing` |
|---|---|---|---|
| preview of a deploy, an estimate, a trial, a model page | ctx.replicas | empty | False |
| preview of an edit | ctx.replicas minus the replicas it releases (at least 0) | the deployment's replica ids | True |
| place_replica, a new replica (deploy, start, wake, a replica an edit or autoscale added) | 1 | empty | False |
| place_replica, a replica placed again (an edit's rolling restart, offline move, failed download, out of ports, its machine removed) | 0 | empty | True |
| autoscale's room check for one more replica | 1 | empty | False |

So "refuse when `ask.adding` > 0" never stops a running replica from serving: a replica placed again adds nothing.
Which replicas are placed again is kept in memory (like the machine a restarted replica ran on): after a server
restart, a replica still waiting to be placed again is asked as a new one.

The machine filter gets the same `ctx` (with `team_id`).

**GPU hours** (1.6.1) are read, not observed: the usage observer gets the request rows only. An extension that
enforces GPU-hour quotas (at placement, through `placement_check`) reads this month's GPU time of a team with
`forgeyard.workloads.gpu_hours.month_total(db, team_id=…)["gpu_ms"]`, from the database, at most one write (5 s) behind.

**Reading the logs** (1.6.3, #40): an exporter or a checkpoint writer reads rows by cursor, never through a hook (rows
are in the database within 5 seconds; an in-memory observer would lose a batch on a crash). The read helpers are part
of this interface:

- `forgeyard.gateway.requestlog.rows_after(db, after_id, limit)` and
  `forgeyard.audit.rows_after(db, after_id, limit, horizon_s, recheck)` answer a `forgeyard.exports.Page`: `rows`,
  the export events of the rows after `after_id` in the order to send them; `cursor`, the `after_id` of the next call;
  `missing`, the audit ids below the cursor not seen yet, to pass back as `recheck` (the audit log is written in its
  callers' transactions, so on PostgreSQL a lower id can commit after a higher one; the request log has one writer
  and never has any).
- An export event is `{"schema": 1, "stream": "requests" | "audit", "id": "<install id>:<stream>:<row id>", "row":
  {...}}` (forgeyard/exports.py); `row` is `requestlog.export_row(row)` or `audit.export_row(event)`, the same fields a
  download has, and `id` is stable, for a receiver to drop duplicates by.
- A retention floor of `n` keeps request-log rows with ids from `n` up; a floor that raises keeps every row, both
  only until HARD_CAP_DAYS past the retention, when the oldest go anyway (the prune logs how many of them a floor
  still asked for). The audit log is kept forever and never pruned.

**What leaves your network** (1.7.0, #193: masking personal data before a request goes to a cloud provider). Three
gateway hooks get a `CloudBody` (below): the caller (a KeyCaller: key, team, person), the route's served name, the
endpoint, `obj` (a deep copy of the body as the client sent it, one of the five shapes `forgeyard.gateway.texts.walk`
reads: use it, part of this interface, rather than parsing the bodies), the request's X-Request-Id, the provider
(`target`: id, name, kind, model; None in `cloud_tiers`) and `state`, a dict the extension keeps for the request (one
scan can serve both hooks). Only providers outside your network (a provider's `external`) are covered; a provider
inside it, a local deployment, a batch line, an image, audio or video request never call them (those never reach a
provider outside your network).

- `cloud_body` runs once per request, the first time the request is about to go to such a provider, after its
  budget reservation (a request a local replica serves is never asked). Its answer is kept for the request: a second
  provider gets the same body. `None` sends the body as it came; a dict is sent instead (`model` is then set and the
  provider kind's quirks applied, as for any body); `(status, code, text)` refuses the request with that error and
  sends it nowhere else. Several hooks run in turn, each given the body the one before answered (as `ctx.obj`).
- `cloud_tiers` runs once per request, next to the structured-output check, before the first tier is tried, when a
  tier the request may use has such a provider. `(status, code, text)` keeps the request inside your network: those
  providers are left out, the answer names `code` in `X-Forgeyard-Kept-Local`, and when nothing is left the request
  is answered `status`, `code` and `text`.
- **Both fail closed, unlike every other hook.** A hook that raises, takes longer than CLOUD_HOOK_TIMEOUT_S or answers
  anything else is logged (with its traceback at most once a minute per hook) and counted
  (`forgeyard_cloud_hook_failures`), and the request is not sent to a provider outside your network: a local tier
  (or a provider inside your network) still serves it; with none, 503 `pii_filter_unavailable`. Every other hook
  fails open because an extension's bug must not stop models from serving; here a bug that sent unmasked personal
  data out could not be undone, and a refused request can be tried again.
- Both are coroutines and run on the event loop: work that takes CPU time (a scan of a long body) goes to a worker
  thread (`asyncio.to_thread`), a call to another service needs its own timeout. An exception's message is logged:
  never put request content in it.
- `answer_tap` is asked each time a body is sent to such a provider (before it is sent), with `ctx.target` that
  provider and `ctx.sent` the exact bytes sent. A tap it answers gets, on the event loop, the bytes of the answer as
  the client gets them (a stream piece by piece, at most ANSWER_TAP_MAX_BYTES in all), then `end(status, truncated)`
  once: the answer's status, or the provider's status or Forgeyard's error status when that send failed (499: the
  client went away). `feed` and `end` must not block (hand writing to a worker thread). It fails open: a hook or a
  tap that raises is logged and dropped, and the answer is never held up.

**Several servers on one database** (1.8.0, #196). The hooks above let the enterprise package run more than one server
on one PostgreSQL database; without them a server behaves as it always has. The leader hook is asked by name, once per
tick, by the work that must run on one server only (`LEADER_WORK`): "liveness moves" (replicas moved off a machine
offline for 10 minutes; the offline marking itself runs on every server), "trials" (engine trials, and ending the
trials left running at a start), "training" (1.8.1: the training dispatcher, forgeyard/training/dispatch.py), "batches" (the batch dispatcher; a server that stops leading reads the batches again
before its next round as leader), "videos" (the video job sweeper), "alerts" (the alert evaluator; a skipped tick still
counts as a round for the heartbeat), "backups" (the backup schedule), "request log prune", "batch files prune" and
"notifications prune", "autoscale" (the autoscaler; a server that stops leading ends its drains and forgets its load
samples, as a restart does) and "sleep" (the idle sweeper). The usage writer, which runs on every server, asks "gpu hours" at each write: the GPU time
replicas hold (`gpu_ms`, `ram_mib_ms`) is added by the leader only, since every server's meter sees every replica,
while each server adds the busy time of its own requests (forgeyard/workloads/gpu_hours.py). A `leader_only`
background job is asked as "extension:<its name>". Everything else runs on every server: the usage and request-log writers (usage rows are added to in the database, `forgeyard.db.add_to_row`,
so two writers lose nothing), the TLS renewer, replica reachability and the notification sender (rows are claimed one
server at a time). The heartbeat ping is not asked: each server pings for itself. On PostgreSQL a server holds the database's server lock from its start (forgeyard/serverlock.py): alone,
so a second server refuses to start, unless every `several_servers` hook answers True; then it holds the lock in
shared mode next to other such servers, and still refuses to start next to a server that holds it alone. A running
server checks its lock every few seconds and takes it again when its connection ended (#542); when another server took
the database meanwhile, it stops. At the shutdown the `stopping` hooks run (hand the leader lease over) before the lock is given back.
An agent is connected to one server: a change to its machine made on another server reaches it through the
`agent_poke` hook. Agent session tokens and challenges are signed with a key derived from the secret key
(machines/agentkey.py), so any server takes them; the agent's other connections (tunnel, uploads, image and file
sends) need the server that holds its stream, and another one answers them 409 `agent_elsewhere` (hub.elsewhere).
A single sign-on started on one server finishes on any other (security/sso.py: the half-done sign-in is in the
browser's cookie, encrypted).
What one server keeps in memory and the others must see goes through four more hooks. `budget_store`: the month's
spend and the reservations in flight, so a budget is exact across servers (forgeyard/gateway/budgets.py). `peers`: the
other servers' rpm/tpm windows (approximate: each server reports its own about every second), requests in flight per
replica (least load across servers, the autoscaler's load), the replicas another server drains, the use of each
deployment (the idle sweeper), the lines and (#546) where the leader's autoscaler stands on each deployment
(`Autoscaler.report()` there, `scaling` here), so the deployment page shows the same load on every server. `settings_changed`: a setting kept in memory (`SHARED_SETTINGS`) changed
here, so the other servers read it again (`reload_setting`). `lock`: a count and the row it allows ("batch create")
under one lock across servers. A console action that asks an agent something (a log tail, a cache or image removal,
an image list or copy, an upload) needs the server that holds its stream; on another server it is answered 409
`agent_on_other_server` (a log tail shows the lines kept instead), `hub.held_elsewhere`. 1.8.1 (#571): the actions
that are one message and one answer (`AGENT_REQUESTS`: log tail, cache removal and prune, engine image list and
removal) go through `hub.reach(node)`, which gives a `Remote` when `agent_request` hooks exist; the hook sends the
message to the server that holds the stream. An upload and an image copy still answer 409 there. What the pages say about a
machine (`connected`, a stop's or a download's reason, a replica not picked up) counts an agent connected to any
server (`hub.connected_anywhere`, #546).

**Forwarding to the server that holds a tunnel** (1.8.1, #547). A replica reached through its agent's tunnel
answers only on the server that holds the agent's stream. TunnelTransport asks the `forward_tunnel` hooks when that
stream is not connected here, and (#572) when the stream closed while the transport waited for a tunnel it asked for
on it (the agent moves to another server; the request was not sent, so it may still go elsewhere): `request` is the httpx.Request the gateway built for the replica (its URL names the
machine and the replica, `tunnel.host_for`; its body streams, `request.stream`; its read timeout is in
`request.extensions["timeout"]`), `node_id` and `uid` the machine and the replica. A hook answers an httpx.Response
whose body streams (the gateway passes it on as from the replica), None (not handled: the next hook, then the
community's path), or raises: `TunnelForwardError` (below; an httpx.ConnectError, so nothing reached an engine and the
gateway tries the next replica; when none is left the client gets its status, code and text), or an httpx error as a
direct connection raises it (a read timeout, a connection that broke after the request was sent). Any other exception
is logged and counts as a TunnelForwardError with `upstream_unreachable`. The hook runs on the event loop: database
reads go to a worker thread. A TunnelTransport made with `forward=False` never asks the hooks: the receiving server
serves a forwarded request through its own tunnel or not at all, never forwarding it again.
The hop's headers start with FORWARDED_HEADER_PREFIX. The guard (security/middleware.py) removes every such header
from a request whose path is not under FORWARD_PATH, so a client cannot send them to any other route; the
extension's route under FORWARD_PATH checks them itself.

Community code never checks a licence; it only asks the registry.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import httpx

from forgeyard import __version__

log = logging.getLogger("forgeyard")

GROUP = "forgeyard.extensions"
COMMUNITY = "community"
COMMUNITY_PROVIDERS = 1   # identity providers without an extension (identity_provider_limit)
# 1.8.0 (#196): the names the leader hook is asked with (the module docstring says what each one is)
LEADER_WORK = ("liveness moves", "trials", "training", "batches", "videos", "alerts", "backups", "request log prune",
               "batch files prune", "notifications prune", "autoscale", "sleep")
# 1.8.0 (#196): the settings a server keeps in memory and reads again when another server changed them
# (`reload_setting`): the request log's settings, the recorded ids of engine copies' images, a restored copy's hold.
SHARED_SETTINGS = ("request log", "image pins", "restored")
# 1.8.0 (#196): the actions that count rows and add one under a lock (`registry.locked`): a new batch (at most
# MAX_ACTIVE per key, forgeyard/gateway/batches.py).
LOCKS = ("batch create",)
# 1.8.1 (#547): forwarding a tunnel request to the server that holds the agent's stream (`forward_tunnel`). The
# extension's route lives under FORWARD_PATH; headers that start with FORWARDED_HEADER_PREFIX reach no other route.
FORWARD_PATH = "/internal/forward/"
# 1.8.1 (#571): the agent messages a console action may send to an agent whose stream another server holds
# (`agent_request`): one message, one answer. An extension that serves them for another server refuses any other type.
AGENT_REQUESTS = ("logs_request", "cache_remove", "cache_prune", "image_list", "image_remove")
FORWARDED_HEADER_PREFIX = "x-forgeyard-forwarded"


@dataclass(frozen=True)
class Ask:
    """What a placement check is asked (1.6.2, #190): how many replicas this placement adds to what the deployment
    holds now, which of its replicas stop holding for it (an edit's preview), and whether existing replicas are placed
    again rather than started. See the table in this module's docstring."""
    adding: int
    release: frozenset[int] = frozenset()
    replacing: bool = False


class Peers:
    """What the other servers on the database report (1.8.0, #196), as one server sees it: the `peers` hook's view.
    This default is a server that runs alone: nothing from elsewhere, so every number below adds nothing. A view
    answers from memory (it is asked on the gateway's hot path); its numbers are as old as the last report it read.

    - `limits(key_id)`: (requests, tokens) of the key in the other servers' rpm/tpm windows (forgeyard/gateway/limits.py).
    - `in_flight(uid)`, `live_in_flight(uid)`: requests the other servers have in flight on a replica, and of those the
      ones that are not batch lines (forgeyard/gateway/balancer.py).
    - `waiting()`: {"<served name>#<tier>": requests} waiting in the other servers' lines and image queues.
    - `draining(uid)`: another server drains the replica (its autoscaler removes it): this server sends it nothing new.
    - `drained(uid)`: every other server has seen this server's drain of the replica and has nothing in flight on it.
    - `idle(dep_id)`: (requests under way, last use or None) of a deployment on the other servers
      (forgeyard/workloads/sleep.py).
    - `scaling(dep_id)` (#546): where the autoscaler of the server that leads stands on the deployment, as that
      server last reported it (`forgeyard.workloads.autoscale.Autoscaler.report()`: load, wanted, room, paused, last,
      draining, JSON values), or None. A server that does not lead shows it on the deployment page."""

    def limits(self, key_id: int) -> tuple[int, int]:
        return 0, 0

    def in_flight(self, uid: str) -> int:
        return 0

    def live_in_flight(self, uid: str) -> int:
        return 0

    def waiting(self) -> dict:
        return {}

    def draining(self, uid: str) -> bool:
        return False

    def drained(self, uid: str) -> bool:
        return True

    def idle(self, dep_id: int) -> tuple[int, Any]:
        return 0, None

    def scaling(self, dep_id: int) -> Optional[dict]:
        return None


NO_PEERS = Peers()


# The fields of a gateway error body that a gateway check's extra fields cannot replace (forgeyard/gateway/errors.py).
GATEWAY_ERROR_FIELDS = ("message", "type", "param", "code")


# 1.7.0 (#193): what leaves your network.
CLOUD_HOOK_TIMEOUT_S = 10.0          # a cloud_body or cloud_tiers hook that takes longer has failed (closed)
ANSWER_TAP_MAX_BYTES = 8 * 1024**2   # the answer bytes a tap gets at most; the rest is not fed (end: truncated)
FILTER_UNAVAILABLE = "pii_filter_unavailable"
LOG_EVERY_S = 60.0                   # a failing cloud hook's traceback is logged at most this often


@dataclass(frozen=True)
class CloudProvider:
    """The provider a request is about to go to (1.7.0): never its key."""
    id: int
    name: str
    kind: str
    model: str


@dataclass
class CloudBody:
    """What the cloud hooks are asked (1.7.0, #193): see "What leaves your network" in this module's docstring."""
    caller: Any
    route: str
    endpoint: str
    obj: dict
    request_id: Optional[str] = None
    target: Optional[CloudProvider] = None
    sent: Optional[bytes] = None
    state: dict = field(default_factory=dict)


class CloudHookFailed(Exception):
    """A cloud_body or cloud_tiers hook raised, timed out or answered something else: the request is not sent to a
    provider outside your network. The message says which kind of failure, never the request's content."""


class Taps:
    """The answer taps of one send to a provider (1.7.0): fed what the client gets, up to ANSWER_TAP_MAX_BYTES, and
    ended once. A tap that raises is dropped."""

    def __init__(self, taps: list):
        self.taps = list(taps)
        self.left = ANSWER_TAP_MAX_BYTES
        self.truncated = False
        self.ended = False

    def feed(self, data: bytes) -> None:
        if not data or not self.taps or self.ended:
            return
        part = data[:max(0, self.left)]
        if len(part) < len(data):
            self.truncated = True
        if not part:
            return
        self.left -= len(part)
        for tap in list(self.taps):
            try:
                tap.feed(part)
            except Exception:
                log.exception("Extension answer tap %s failed; it gets nothing more of this answer", _name(tap))
                self.taps.remove(tap)

    def end(self, status: int) -> None:
        if self.ended:
            return
        self.ended = True
        for tap in self.taps:
            try:
                tap.end(int(status), self.truncated)
            except Exception:
                log.exception("Extension answer tap %s failed at the end of an answer", _name(tap))


def _refusal(answer: Any) -> bool:
    return (isinstance(answer, tuple) and len(answer) == 3 and isinstance(answer[0], int)
            and not isinstance(answer[0], bool) and 400 <= answer[0] <= 599 and isinstance(answer[1], str)
            and bool(answer[1]) and isinstance(answer[2], str))


class TunnelForwardError(httpx.ConnectError):
    """1.8.1 (#547): a forward_tunnel hook could not hand the request to the server that holds the agent's stream, and
    nothing reached an engine. The gateway tries the next replica; when none is left, the client gets `status`,
    `code` and `text`."""

    def __init__(self, status: int, code: str, text: str):
        super().__init__(text)
        self.status, self.code, self.text = status, code, text


class ExtensionError(RuntimeError):
    """An extension that cannot be loaded: the server does not start."""


@dataclass
class Loaded:
    name: str
    version: str


@dataclass
class Registry:
    loaded: list[Loaded] = field(default_factory=list)
    edition: str = COMMUNITY
    routers: list = field(default_factory=list)
    migration_paths: list[str] = field(default_factory=list)
    placement_filters: list[Callable] = field(default_factory=list)
    gpu_filters: list[Callable] = field(default_factory=list)
    placement_checks: list[Callable] = field(default_factory=list)
    gateway_checks: list[Callable] = field(default_factory=list)
    usage_observers: list[Callable] = field(default_factory=list)
    finding_checks: list[Callable] = field(default_factory=list)
    feature_names: list[str] = field(default_factory=list)
    audit_prefixes: list[str] = field(default_factory=list)
    switch_policies: list[Callable] = field(default_factory=list)
    background_jobs: list[tuple[Callable, float]] = field(default_factory=list)
    leader_only_jobs: list[Callable] = field(default_factory=list)   # 1.8.0 (#196): of background_jobs, the leader's
    retention_floors: list[Callable] = field(default_factory=list)
    notify_default_specs: dict = field(default_factory=dict)
    notify_routes: list[Callable] = field(default_factory=list)
    notify_holds: list[Callable] = field(default_factory=list)
    batch_admits: list[Callable] = field(default_factory=list)
    batch_orders: list[Callable] = field(default_factory=list)
    batch_holds: list[Callable] = field(default_factory=list)
    sso_resolvers: list[Callable] = field(default_factory=list)
    sso_sign_in_hooks: list[Callable] = field(default_factory=list)
    login_checks: list[Callable] = field(default_factory=list)
    user_locks: list[Callable] = field(default_factory=list)
    provider_limits: list[Callable] = field(default_factory=list)
    cloud_bodies: list[Callable] = field(default_factory=list)
    cloud_tier_checks: list[Callable] = field(default_factory=list)
    answer_taps: list[Callable] = field(default_factory=list)
    backup_file_hooks: list[Callable] = field(default_factory=list)
    backup_pg_dumps: list[Callable] = field(default_factory=list)
    backup_recipient_hooks: list[Callable] = field(default_factory=list)
    backup_unwrappers: list[Callable] = field(default_factory=list)
    backup_made_hooks: list[Callable] = field(default_factory=list)
    backup_retention_hooks: list[Callable] = field(default_factory=list)
    start_checks: list[Callable] = field(default_factory=list)
    restored_hooks: list[Callable] = field(default_factory=list)
    leaders: list[Callable] = field(default_factory=list)
    placement_locks: list[Callable] = field(default_factory=list)
    startup_offline_hooks: list[Callable] = field(default_factory=list)
    several_servers_hooks: list[Callable] = field(default_factory=list)
    stopping_hooks: list[Callable] = field(default_factory=list)
    agent_poke_hooks: list[Callable] = field(default_factory=list)
    budget_stores: list[Callable] = field(default_factory=list)
    peer_hooks: list[Callable] = field(default_factory=list)
    settings_hooks: list[Callable] = field(default_factory=list)
    locks: list[Callable] = field(default_factory=list)
    forward_tunnel_hooks: list[Callable] = field(default_factory=list)   # 1.8.1 (#547)
    agent_request_hooks: list[Callable] = field(default_factory=list)    # 1.8.1 (#571)
    training_admits: list[Callable] = field(default_factory=list)        # 1.8.1 (#41)
    training_holds: list[Callable] = field(default_factory=list)         # 1.8.1 (#41)
    hook_logged: dict = field(default_factory=dict)   # a failing cloud hook's name -> when its traceback was logged

    def reset(self) -> None:
        self.__init__()

    # ---------------------------------------------------------------- what an extension registers
    def router(self, router) -> None:
        self.routers.append(router)

    def migrations(self, path) -> None:
        self.migration_paths.append(str(Path(path)))

    def placement_filter(self, fn: Callable) -> None:
        self.placement_filters.append(fn)

    def gpu_filter(self, fn: Callable) -> None:
        self.gpu_filters.append(fn)

    def placement_check(self, fn: Callable) -> None:
        self.placement_checks.append(fn)

    def gateway_check(self, fn: Callable) -> None:
        self.gateway_checks.append(fn)

    def usage_observer(self, fn: Callable) -> None:
        self.usage_observers.append(fn)

    def findings(self, fn: Callable) -> None:
        self.finding_checks.append(fn)

    def features(self, names: Iterable[str]) -> None:
        self.feature_names.extend(n for n in names if n not in self.feature_names)

    def audit_actions(self, prefixes: Iterable[str]) -> None:
        self.audit_prefixes.extend(p for p in prefixes if p not in self.audit_prefixes)

    def switch_policy(self, fn: Callable) -> None:
        self.switch_policies.append(fn)

    def background(self, fn: Callable, seconds: float, leader_only: bool = False) -> None:
        self.background_jobs.append((fn, float(seconds)))
        if leader_only:
            self.leader_only_jobs.append(fn)

    def retention_floor(self, fn: Callable) -> None:
        self.retention_floors.append(fn)

    def notify_defaults(self, specs: dict) -> None:
        for name, spec in (specs or {}).items():
            if not isinstance(spec, dict):
                continue
            spec = dict(spec)
            # Only errors are sent again while they last (forgeyard/notify/events.py): a warning's or a note's
            # repeat_hours would be shown and never happen, so it is dropped here, once, with a log line.
            if spec.get("severity", "warning") != "error" and "repeat_hours" in spec:
                log.warning("Extension notification kind %s: repeat_hours is ignored, only errors are sent again "
                            "(severity %s)", name, spec.get("severity", "warning"))
                del spec["repeat_hours"]
            self.notify_default_specs[str(name)] = spec

    def notify_route(self, fn: Callable) -> None:
        self.notify_routes.append(fn)

    def notify_hold(self, fn: Callable) -> None:
        self.notify_holds.append(fn)

    def batch_admit(self, fn: Callable) -> None:
        self.batch_admits.append(fn)

    def batch_order(self, fn: Callable) -> None:
        self.batch_orders.append(fn)

    def batch_hold(self, fn: Callable) -> None:
        self.batch_holds.append(fn)

    def sso_resolve(self, fn: Callable) -> None:
        self.sso_resolvers.append(fn)

    def sso_signed_in(self, fn: Callable) -> None:
        self.sso_sign_in_hooks.append(fn)

    def login_check(self, fn: Callable) -> None:
        self.login_checks.append(fn)

    def user_lock(self, fn: Callable) -> None:
        self.user_locks.append(fn)

    def identity_provider_limit(self, fn: Callable) -> None:
        self.provider_limits.append(fn)

    def cloud_body(self, fn: Callable) -> None:
        self.cloud_bodies.append(fn)

    def cloud_tiers(self, fn: Callable) -> None:
        self.cloud_tier_checks.append(fn)

    def answer_tap(self, fn: Callable) -> None:
        self.answer_taps.append(fn)

    def backup_files(self, fn: Callable) -> None:
        self.backup_file_hooks.append(fn)

    def backup_pg_dump(self, fn: Callable) -> None:
        self.backup_pg_dumps.append(fn)

    def backup_recipients(self, fn: Callable) -> None:
        self.backup_recipient_hooks.append(fn)

    def backup_unwrap(self, fn: Callable) -> None:
        self.backup_unwrappers.append(fn)

    def backup_made(self, fn: Callable) -> None:
        self.backup_made_hooks.append(fn)

    def backup_retention(self, fn: Callable) -> None:
        self.backup_retention_hooks.append(fn)

    def start_check(self, fn: Callable) -> None:
        self.start_checks.append(fn)

    def restored(self, fn: Callable) -> None:
        self.restored_hooks.append(fn)

    def leader(self, fn: Callable) -> None:
        self.leaders.append(fn)

    def placement_lock(self, fn: Callable) -> None:
        self.placement_locks.append(fn)

    def startup_offline(self, fn: Callable) -> None:
        self.startup_offline_hooks.append(fn)

    def several_servers(self, fn: Callable) -> None:
        self.several_servers_hooks.append(fn)

    def stopping(self, fn: Callable) -> None:
        self.stopping_hooks.append(fn)

    def agent_poke(self, fn: Callable) -> None:
        self.agent_poke_hooks.append(fn)

    def budget_store(self, fn: Callable) -> None:
        self.budget_stores.append(fn)

    def peers(self, fn: Callable) -> None:
        self.peer_hooks.append(fn)

    def settings_changed(self, fn: Callable) -> None:
        self.settings_hooks.append(fn)

    def lock(self, fn: Callable) -> None:
        self.locks.append(fn)

    def forward_tunnel(self, fn: Callable) -> None:
        self.forward_tunnel_hooks.append(fn)

    def agent_request(self, fn: Callable) -> None:
        self.agent_request_hooks.append(fn)

    # ---------------------------------------------------------------- what community code asks
    def training_admit(self, fn: Callable) -> None:
        self.training_admits.append(fn)

    def training_hold(self, fn: Callable) -> None:
        self.training_holds.append(fn)

    def is_leader(self, name: str) -> bool:
        """1.8.0 (#196): may this server run the work `name` (a leader-only loop's tick) now? True without a hook; with
        hooks, only when every one says so. A hook that raises counts as False (logged at most once a minute): two
        servers both running the work would place, send or prune twice."""
        for fn in self.leaders:
            try:
                if not fn(name):
                    return False
            except Exception:
                key = f"leader:{_name(fn)}"
                now = time.monotonic()
                last = self.hook_logged.get(key)
                if last is None or now - last >= LOG_EVERY_S:
                    self.hook_logged[key] = now
                    log.exception("Extension leader hook %s failed; %s is skipped on this server", _name(fn), name)
                return False
        return True

    @contextlib.contextmanager
    def placement_mutex(self, db):
        """1.8.0 (#196): every placement_lock hook's context manager, entered in turn with the caller's session (held
        inside the process-wide placement lock: forgeyard.workloads.placement.locked). A hook that raises stops the
        placement: placing without the lock could give one card to two replicas."""
        with contextlib.ExitStack() as stack:
            for fn in self.placement_locks:
                stack.enter_context(fn(db))
            yield

    def offline_at_start(self, db) -> bool:
        """1.8.0 (#196): run the startup_offline hooks, which mark the machines whose agents are not connected to any
        server offline themselves; False when none is registered (the caller marks every machine offline)."""
        for fn in self.startup_offline_hooks:
            fn(db)
        return bool(self.startup_offline_hooks)

    def shares_database(self) -> bool:
        """1.8.0 (#196): may this server share its PostgreSQL database with other servers? Only when a several_servers
        hook is registered and every one says so; a hook that raises counts as False (the server then runs alone,
        which refuses a second server rather than letting two servers place on one database)."""
        if not self.several_servers_hooks:
            return False
        for fn in self.several_servers_hooks:
            try:
                if not fn():
                    return False
            except Exception:
                log.exception("Extension several_servers hook %s failed; this server runs alone on its database",
                              _name(fn))
                return False
        return True

    def agent_poked(self, node_id: int) -> None:
        """1.8.0 (#196): run the agent_poke hooks for a machine whose desired state changed. One that raises is logged
        at most once a minute; the change is committed already, and this server poked its own connection."""
        for fn in self.agent_poke_hooks:
            try:
                fn(node_id)
            except Exception:
                key = f"agent_poke:{_name(fn)}"
                now = time.monotonic()
                last = self.hook_logged.get(key)
                if last is None or now - last >= LOG_EVERY_S:
                    self.hook_logged[key] = now
                    log.exception("Extension agent_poke hook %s failed: machine %s's agent may hear of its change "
                                  "only at its next one", _name(fn), node_id)

    def shared_budgets(self):
        """1.8.0 (#196): the budget store a budget_store hook answers (the first that answers one), or None: the
        ledger keeps the budgets in this process. A hook decides once, at the server's start, whether it answers."""
        for fn in self.budget_stores:
            store = fn()
            if store is not None:
                return store
        return None

    def peer_view(self) -> Peers:
        """1.8.0 (#196): what the other servers on the database report (the first peers hook that answers a view),
        or NO_PEERS."""
        for fn in self.peer_hooks:
            view = fn()
            if view is not None:
                return view
        return NO_PEERS

    def setting_changed(self, name: str) -> None:
        """1.8.0 (#196): a setting in SHARED_SETTINGS was changed and committed here: the settings_changed hooks tell
        the other servers. One that raises is logged (the other servers then read it at their next start)."""
        for fn in self.settings_hooks:
            try:
                fn(name)
            except Exception:
                log.exception("Extension settings_changed hook %s failed: other servers may keep the old %s "
                              "settings until they restart", _name(fn), name)

    @contextlib.contextmanager
    def locked(self, name: str, db):
        """1.8.0 (#196): every lock hook's context manager for the action `name` (LOCKS), entered in turn with the
        caller's session; the caller holds its own process-wide lock around it and ends its transaction inside the
        block. A hook that raises refuses the action."""
        with contextlib.ExitStack() as stack:
            for fn in self.locks:
                stack.enter_context(fn(name, db))
            yield

    async def tunnel_forwarded(self, request, node_id: int, uid: str):
        """1.8.1 (#547): the first answer of the forward_tunnel hooks for a tunnel request whose agent stream is not
        connected here, or None (no hook, or none handled it). A TunnelForwardError or an httpx error a hook raises goes
        to the gateway; any other exception is logged and becomes a TunnelForwardError (nothing was sent)."""
        for fn in self.forward_tunnel_hooks:
            try:
                answer = await fn(request, node_id, uid)
            except httpx.HTTPError:
                raise
            except Exception:
                log.exception("Extension forward_tunnel hook %s failed for machine %s", _name(fn), node_id)
                raise TunnelForwardError(502, "upstream_unreachable",
                                         f"Forwarding the request to the server that holds machine {node_id}'s agent "
                                         "failed (see the server log).") from None
            if answer is not None:
                return answer
        return None

    def agent_requested(self, node_id: int, message: dict, timeout: float) -> Optional[dict]:
        """1.8.1 (#571): the agent's answer to `message` (a type in AGENT_REQUESTS) from the first agent_request hook
        that handles it, or None. A hook's exception reaches the caller (the console says the agent did not answer);
        one other than a timeout or a connection error is logged first."""
        if message.get("type") not in AGENT_REQUESTS:
            raise ValueError(f"agent message {message.get('type')!r} is not one another server may send")
        for fn in self.agent_request_hooks:
            try:
                answer = fn(node_id, message, timeout)
            except (TimeoutError, ConnectionError):
                raise
            except Exception:
                log.exception("Extension agent_request hook %s failed for machine %s", _name(fn), node_id)
                raise
            if answer is not None:
                return answer
        return None

    def server_stopping(self) -> None:
        """1.8.0 (#196): run the stopping hooks at the server's shutdown; one that raises is logged."""
        for fn in self.stopping_hooks:
            try:
                fn()
            except Exception:
                log.exception("Extension stopping hook %s failed", _name(fn))

    def allowed_nodes(self, db, ctx, nodes: list) -> list:
        for fn in self.placement_filters:
            try:
                nodes = list(fn(db, ctx, nodes))
            except Exception:
                log.exception("Extension placement filter %s failed; every machine stays", _name(fn))
        return nodes

    def allowed_gpus(self, db, ctx, node, cards: list) -> tuple[list, Optional[str]]:
        """1.7.1 (#465): the cards (Accelerator rows) of `node` this deployment may use, after every GPU filter, and
        the reason the last filter gave with its cards (a filter answers cards, or (cards, reason)), else None."""
        reason: Optional[str] = None
        for fn in self.gpu_filters:
            try:
                out = fn(db, ctx, node, cards)
                said = None
                if isinstance(out, tuple):
                    out, said = out
                cards = list(out)
                reason = str(said)[:200] if said else reason
            except Exception:
                log.exception("Extension GPU filter %s failed; every card stays", _name(fn))
        return cards, reason

    def placement_refused(self, db, ctx, ask: Ask) -> Optional[tuple[str, str]]:
        return self._first(self.placement_checks, "placement check", db, ctx, ask)

    def gateway_refused(self, caller, route) -> Optional[tuple[int, str, str, dict]]:
        """(status, code, text, extra fields of the error body) when a gateway check refuses the request, else None.
        A check may answer three elements (no extra fields) or four (1.6.2); the error's own fields stay its own."""
        if not self.gateway_checks:
            return None
        why = self._first(self.gateway_checks, "gateway check", caller, route)
        if why is None:
            return None
        extra = why[3] if len(why) > 3 and isinstance(why[3], dict) else {}
        return why[0], why[1], why[2], {k: v for k, v in extra.items() if k not in GATEWAY_ERROR_FIELDS}

    def switch_refused(self, db, deployment, recipe) -> Optional[tuple[str, str]]:
        return self._first(self.switch_policies, "engine switch policy", db, deployment, recipe)

    def usage_written(self, rows: list[dict]) -> None:
        for fn in self.usage_observers:
            try:
                fn(rows)
            except Exception:
                log.exception("Extension usage observer %s failed", _name(fn))

    def lowest_floor(self, db, stream: str) -> Optional[int]:
        """The lowest id a retention floor asks to keep (None: no floor; 0 when a floor raised: keep every row)."""
        floors = []
        for fn in self.retention_floors:
            try:
                floor = fn(db, stream)
            except Exception:
                log.exception("Extension retention floor %s failed; keeping every %s row", _name(fn), stream)
                floor = 0
            if floor is not None:
                floors.append(int(floor))
        return min(floors) if floors else None

    def notify_kinds(self) -> dict:
        return dict(self.notify_default_specs)

    def notify_channels(self, db, alert, channels: list) -> list:
        """The channels an alert goes to: those that take its kind, as each route hook narrows or widens them."""
        if not self.notify_routes:
            return channels
        from forgeyard.db import NotifyChannel

        allowed = {c.id: c for c in channels}
        for fn in self.notify_routes:
            try:
                answer = fn(db, alert, list(channels))
            except Exception:
                log.exception("Extension notification route %s failed; the alert goes to its kind's channels",
                              _name(fn))
                continue
            channels = [c for c in (answer or []) if isinstance(c, NotifyChannel) and c.enabled]
            allowed = {c.id: c for c in channels}
        return list(allowed.values())

    def notify_held(self, db, alert, now) -> Optional[str]:
        """Why an alert is held now (a maintenance window), or None."""
        for fn in self.notify_holds:
            try:
                why = fn(db, alert, now)
            except Exception:
                log.exception("Extension notification hold %s failed; the alert is not held", _name(fn))
                continue
            if why:
                return str(why)
        return None

    def batch_refused(self, db, caller, batch) -> Optional[tuple[int, str, str]]:
        """(status, code, text) when a hook refuses a new batch (1.6.6), else None."""
        why = self._first(self.batch_admits, "batch admission", db, caller, batch)
        return (int(why[0]), str(why[1]), str(why[2])) if why else None

    def batch_ordered(self, candidates: list) -> list:
        """The batches with lines waiting, in the order to serve them (1.6.6): each hook reorders; what a hook leaves
        out keeps its place after the ones it names."""
        for fn in self.batch_orders:
            try:
                answer = list(fn(list(candidates)))
            except Exception:
                log.exception("Extension batch order %s failed; oldest first", _name(fn))
                continue
            known = {id(c) for c in candidates}
            named = list({id(c): c for c in answer if id(c) in known}.values())
            seen = {id(c) for c in named}
            candidates = named + [c for c in candidates if id(c) not in seen]
        return candidates

    def batch_held(self, db, batch, deployment, now) -> Optional[str]:
        """Why a batch may start no line on a deployment now (1.6.6), or None."""
        for fn in self.batch_holds:
            try:
                why = fn(db, batch, deployment, now)
            except Exception:
                log.exception("Extension batch hold %s failed; the batch is not held", _name(fn))
                continue
            if why:
                return str(why)
        return None

    def training_admitted(self, db, caller, job):
        """None (admitted), "hold" (stored as pending_approval) or (status, code, text) for a new training job
        (1.8.1). A refusal from any hook wins over a hold."""
        held = False
        for fn in self.training_admits:
            try:
                answer = fn(db, caller, job)
            except Exception:
                log.exception("Extension training admission %s failed; admitted", _name(fn))
                continue
            if answer == "hold":
                held = True
            elif _refusal(answer):
                return int(answer[0]), str(answer[1]), str(answer[2])
            elif answer:
                log.error("Extension training admission %s answered %r; admitted", _name(fn), answer)
        return "hold" if held else None

    def training_held(self, db, job, now) -> Optional[str]:
        """Why a queued training job may not be placed now (1.8.1), or None."""
        for fn in self.training_holds:
            try:
                why = fn(db, job, now)
            except Exception:
                log.exception("Extension training hold %s failed; the job is not held", _name(fn))
                continue
            if why:
                return str(why)
        return None

    def sso_account(self, db, provider, claims: dict):
        """The existing account a sign-in through `provider` belongs to (1.6.8), or None: make a new one."""
        from sqlalchemy.orm import object_session

        from forgeyard.db import User

        for fn in self.sso_resolvers:
            try:
                user = fn(db, provider, claims)
            except Exception:
                log.exception("Extension SSO account resolver %s failed; a new account is made", _name(fn))
                continue
            if user is None:
                continue
            if isinstance(user, User) and object_session(user) is db:
                return user
            log.warning("Extension SSO account resolver %s answered %r, not a user of this session; ignored",
                        _name(fn), type(user).__name__)
        return None

    def after_sso_sign_in(self, db, user, provider, claims: dict) -> None:
        """Each sso_signed_in hook, in its own savepoint (1.6.8): one that raises loses its writes, not the sign-in."""
        for fn in self.sso_sign_in_hooks:
            try:
                with db.begin_nested():
                    fn(db, user, provider, claims)
            except Exception:
                log.exception("Extension SSO sign-in hook %s failed; its changes were rolled back", _name(fn))

    def login_refused(self, db, user, method: str) -> Optional[tuple[str, str]]:
        """(code, text) when a hook refuses this sign-in or registration (1.6.8), else None."""
        why = self._first(self.login_checks, "login check", db, user, method)
        return (str(why[0]), str(why[1])) if why else None

    def managed_by(self, db, user) -> Optional[str]:
        """What manages this account (1.6.8: a directory), or None."""
        for fn in self.user_locks:
            try:
                source = fn(db, user)
            except Exception:
                log.exception("Extension user lock %s failed; the account counts as not managed", _name(fn))
                continue
            if source:
                return str(source)
        return None

    def max_identity_providers(self, db) -> int:
        """How many identity providers admins may set up (1.6.8): 1, or the largest number a hook allows."""
        most = COMMUNITY_PROVIDERS
        for fn in self.provider_limits:
            try:
                n = fn(db)
            except Exception:
                log.exception("Extension identity provider limit %s failed; it allows no more", _name(fn))
                continue
            if isinstance(n, int) and n > most:
                most = n
        return most

    async def cloud_content(self, ctx: CloudBody):
        """The body to send to a provider outside your network (1.7.0): `ctx.obj` as each cloud_body hook answers it,
        or a refusal (status, code, text). Raises CloudHookFailed when a hook fails: the request is not sent."""
        for fn in self.cloud_bodies:
            answer = await self._cloud_hook(fn, "cloud_body", ctx)
            if answer is None:
                continue
            if isinstance(answer, dict):
                ctx.obj = answer
                continue
            if _refusal(answer):
                return answer
            self._hook_failed(fn, "cloud_body", f"answered {type(answer).__name__}")
        return ctx.obj

    async def kept_local(self, ctx: CloudBody) -> Optional[tuple[int, str, str]]:
        """(status, code, text) when a cloud_tiers hook keeps the request inside your network (1.7.0), else None.
        Raises CloudHookFailed when a hook fails."""
        for fn in self.cloud_tier_checks:
            answer = await self._cloud_hook(fn, "cloud_tiers", ctx)
            if answer is None:
                continue
            if _refusal(answer):
                return answer
            self._hook_failed(fn, "cloud_tiers", f"answered {type(answer).__name__}")
        return None

    def taps(self, ctx: CloudBody) -> Optional[Taps]:
        """The answer taps for one send to a provider outside your network (1.7.0), or None."""
        taps = []
        for fn in self.answer_taps:
            try:
                tap = fn(ctx)
            except Exception:
                log.exception("Extension answer tap %s failed; this answer is not tapped", _name(fn))
                continue
            if tap is not None:
                taps.append(tap)
        return Taps(taps) if taps else None

    async def _cloud_hook(self, fn: Callable, what: str, ctx: CloudBody):
        try:
            return await asyncio.wait_for(fn(ctx), CLOUD_HOOK_TIMEOUT_S)
        except asyncio.TimeoutError:
            self._hook_failed(fn, what, f"took longer than {CLOUD_HOOK_TIMEOUT_S:g} s")
        except Exception as e:
            self._hook_failed(fn, what, f"raised {type(e).__name__}", exc=e)

    def _hook_failed(self, fn: Callable, what: str, why: str, exc: Optional[BaseException] = None):
        from forgeyard import metrics

        metrics.cloud_hook_failed(what)
        name = _name(fn)
        now = time.monotonic()
        last = self.hook_logged.get(name)
        if last is None or now - last >= LOG_EVERY_S:
            self.hook_logged[name] = now
            log.error("Extension %s hook %s failed (%s); the request is not sent outside your network", what, name,
                      why, exc_info=exc)
        else:
            log.warning("Extension %s hook %s failed (%s); the request is not sent outside your network", what, name,
                        why)
        raise CloudHookFailed(why)

    def _first(self, fns: list[Callable], what: str, *args) -> Optional[tuple]:
        for fn in fns:
            try:
                why = fn(*args)
            except Exception:
                log.exception("Extension %s %s failed; allowing", what, _name(fn))
                continue
            if why:
                return tuple(why)
        return None


def _name(fn: Callable) -> str:
    return f"{getattr(fn, '__module__', '?')}.{getattr(fn, '__qualname__', repr(fn))}"


registry = Registry()


def reload_setting(name: str) -> None:
    """1.8.0 (#196): read a setting in SHARED_SETTINGS again from the database (another server changed it). What an
    extension calls when its settings_changed hook hears of a change made elsewhere."""
    from forgeyard.db import new_session

    db = new_session()
    try:
        if name == "request log":
            from forgeyard.gateway import requestlog

            requestlog.current.refresh(db)
        elif name == "image pins":
            from forgeyard.workloads import pins

            pins.refresh(db)
        elif name == "restored":
            from forgeyard.backup import state

            state.load(db)
        else:
            raise ValueError(f"not a shared setting: {name!r}")
    finally:
        db.close()


def _run_once(fn: Callable) -> None:
    from forgeyard.db import new_session

    db = new_session()
    try:
        fn(db)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


async def run_background(fn: Callable, seconds: float, leader_only: bool = False) -> None:
    """One extension job, every `seconds`, in a worker thread with its own session, until the server stops. A
    leader-only job (1.8.0, #196) skips a run while `registry.is_leader(<its name>)` says no."""
    while True:
        await asyncio.sleep(seconds)
        if leader_only and not registry.is_leader(f"extension:{_name(fn)}"):
            continue
        try:
            await asyncio.to_thread(_run_once, fn)
        except Exception:
            log.exception("Extension background job %s failed; it runs again in %s s", _name(fn), seconds)


def discover() -> list[EntryPoint]:
    """The installed entry points of the group, by name."""
    return sorted(entry_points(group=GROUP), key=lambda ep: ep.name)


def _describe(ep: EntryPoint, obj: Any) -> tuple[str, str, str]:
    try:
        obj.register
        return str(obj.name), str(obj.version), str(obj.requires)
    except AttributeError as e:
        raise ExtensionError(f"The extension {ep.name} ({ep.value}) has no {e.name!r}: it needs name, version, "
                             "requires and register(reg).") from None


def load(version: str = __version__) -> Registry:
    """Load every installed extension into the registry (emptied first). Raises ExtensionError when one was built
    for another Forgeyard version, or cannot be loaded."""
    registry.reset()
    for ep in discover():
        try:
            obj = ep.load()
        except Exception as e:
            raise ExtensionError(f"The extension {ep.name} ({ep.value}) could not be loaded: {e}") from e
        ext = obj() if callable(obj) and not hasattr(obj, "register") else obj
        name, ext_version, requires = _describe(ep, ext)
        if requires != version:
            raise ExtensionError(
                f"The extension {name} {ext_version} was built for Forgeyard {requires}, and this server is Forgeyard "
                f"{version}. Install the {name} release built for {version}, or remove it.")
        ext.register(registry)
        if getattr(ext, "edition", None):
            registry.edition = str(ext.edition)
        registry.loaded.append(Loaded(name, ext_version))
        log.info("extension loaded: %s %s", name, ext_version)
    return registry
