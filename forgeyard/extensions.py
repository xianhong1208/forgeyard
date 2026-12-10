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
| `placement_filter(fn(db, ctx, nodes) -> nodes)` | scheduler.evaluate(): machines left out are refused with a reason | every machine |
| `placement_check(fn(db, ctx, ask) -> None or (code, text))` | scheduler.preview() (deploy, edit, trials, model pages), scheduler.place_replica() (start, wake, restart, move, new replicas), autoscale's room check | allowed |
| `gateway_check(fn(caller, route) -> None or (status, code, text[, extra]))` | the gateway, before the key's rate limits and before routing (forward(), video jobs) | allowed |
| `usage_observer(fn(rows))` | the usage recorder, after each write: the counts it added | — |
| `findings(fn(advisor_ctx) -> findings)` | the setup advisor | none |
| `features(names)` | GET /api/info `features`: which pages the console shows | [] |
| `audit_actions(prefixes)` | GET /api/info `audit_actions`: the audit page's action filter | [] |
| `switch_policy(fn(db, deployment, recipe) -> None or (code, text))` | changing a deployment's engine version | allowed |
| `background(fn(db), seconds)` (1.6.3) | the app's lifespan: one task per job, every `seconds` (the first run `seconds` after the start), each run in a worker thread with its own session (committed when `fn` returns, rolled back when it raises); a run that raises is logged and the job runs again next time | no job |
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

**Batches** (1.6.6, #192; forgeyard/gateway/batches.py). `batch_admit` gets the caller (a KeyCaller) and the Batch
row about to be stored (its key, team, endpoint, model, `total` lines, completion window); it runs in a worker thread
and may read the database. `batch_order` runs on the event loop, from memory, and must not block: `candidates` are
`batches.Candidate` objects (`id`, `public_id`, `key_id`, `user_id`, `team_id`, `model`, `created_at`, `pending`: lines
not started yet), oldest first; the answer is the order to serve them in. A candidate the answer leaves out is served
after the ones it names, so a hook cannot make a batch disappear. `batch_hold` gets the Batch and Deployment rows in a
worker thread; a held batch keeps its lines waiting (its window still counts). A hook that raises is logged and
ignored: admitted, oldest first, not held.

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

Community code never checks a licence; it only asks the registry.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from forgeyard import __version__

log = logging.getLogger("forgeyard")

GROUP = "forgeyard.extensions"
COMMUNITY = "community"
COMMUNITY_PROVIDERS = 1   # identity providers without an extension (identity_provider_limit)


@dataclass(frozen=True)
class Ask:
    """What a placement check is asked (1.6.2, #190): how many replicas this placement adds to what the deployment
    holds now, which of its replicas stop holding for it (an edit's preview), and whether existing replicas are placed
    again rather than started. See the table in this module's docstring."""
    adding: int
    release: frozenset[int] = frozenset()
    replacing: bool = False


# The fields of a gateway error body that a gateway check's extra fields cannot replace (forgeyard/gateway/errors.py).
GATEWAY_ERROR_FIELDS = ("message", "type", "param", "code")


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
    placement_checks: list[Callable] = field(default_factory=list)
    gateway_checks: list[Callable] = field(default_factory=list)
    usage_observers: list[Callable] = field(default_factory=list)
    finding_checks: list[Callable] = field(default_factory=list)
    feature_names: list[str] = field(default_factory=list)
    audit_prefixes: list[str] = field(default_factory=list)
    switch_policies: list[Callable] = field(default_factory=list)
    background_jobs: list[tuple[Callable, float]] = field(default_factory=list)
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

    def reset(self) -> None:
        self.__init__()

    # ---------------------------------------------------------------- what an extension registers
    def router(self, router) -> None:
        self.routers.append(router)

    def migrations(self, path) -> None:
        self.migration_paths.append(str(Path(path)))

    def placement_filter(self, fn: Callable) -> None:
        self.placement_filters.append(fn)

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

    def background(self, fn: Callable, seconds: float) -> None:
        self.background_jobs.append((fn, float(seconds)))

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

    # ---------------------------------------------------------------- what community code asks
    def allowed_nodes(self, db, ctx, nodes: list) -> list:
        for fn in self.placement_filters:
            try:
                nodes = list(fn(db, ctx, nodes))
            except Exception:
                log.exception("Extension placement filter %s failed; every machine stays", _name(fn))
        return nodes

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


async def run_background(fn: Callable, seconds: float) -> None:
    """One extension job, every `seconds`, in a worker thread with its own session, until the server stops."""
    while True:
        await asyncio.sleep(seconds)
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
