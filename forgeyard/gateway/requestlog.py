"""The request log (1.6.3, #40): one row per gateway request, metadata only (the `request_log` table).

**What a row holds.** When the answer ended, the answer's `X-Request-Id`, who sent it (source, API key, team, person),
the endpoint and model, where it was served (deployment, machine and replica, or a provider model as `pm:<id>`), the
route's tier, why it spilled, the HTTP status and Forgeyard's own error code, tokens, latency, time to first byte, time
spent waiting (in line for a slot, in the image queue, for a model to wake), body sizes, cost, and the client's address
only while an admin turned `request_log.ip` on. The rule is "only values the gateway produced or bounded": **never**
the prompt, messages, files or media, the output, any header, a query string, the OpenAI `user` field, tool or
`metadata` fields, or an error's text (not even a provider's); the only client text is the model name (cut to 128).

**The id.** `X-Request-Id` goes on every /v1 answer (and the Playground's), errors included, made by `RequestIds`
(the outermost middleware, so a 421 or 429 from the guards and an unexpected 500 carry it too). It is a ULID: 26
characters of Crockford base32, the first 10 the time in milliseconds, so ids sort by time; the other 80 bits random.
A client's own X-Request-Id is not read.

**The way a row takes.** `proxy.record()` (every /v1 request ends there) hands its facts to `note()`, on the event loop
and without I/O. Inside a request the row waits for the answer's last byte (the middleware counts the bytes in and out),
then goes into a bounded memory queue (MAX_QUEUE rows; a full queue drops its oldest row and counts it:
`forgeyard_request_log_dropped_total`, a Setup health warning). A finished video job, which no answer carries, goes
straight in with an id of its own. The usage writer's 5-second loop writes the queue after the usage rows, in its own
transactions of at most BATCH rows each (one executemany); a failed write puts the rows back, so a database that cannot
be written to only fills the queue, which then drops the oldest. **A request never waits for the log and is never
refused because of it.** Usage, budgets and quotas keep reading `usage_daily`, which never drops anything.

One writer, one transaction at a time: ids grow in the order rows were written, on both databases.

**Retention.** Rows older than `request_log.retention_days` (7 by default) are deleted every hour, at most SLICE rows
per transaction, oldest ids first, so SQLite's write lock is never held for long.

**Settings** (`server_settings` rows, {"value": …}): `request_log.enabled` (on by default), `request_log.retention_days`,
`request_log.ip` (off by default). The gateway reads a copy kept in memory, refreshed on every write and when an admin
changes them, never the database on a request.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session as DbSession

from forgeyard import metrics
from forgeyard.db import RequestLog, ServerSetting, new_session, utcnow

log = logging.getLogger("forgeyard")

MAX_QUEUE = 200_000         # rows waiting in memory (200 s at 1,000 requests/s; tens of MB)
BATCH = 5_000               # rows per INSERT (executemany) and transaction
SLICE = 10_000              # rows per DELETE when pruning
SLICE_PAUSE = 0.05          # seconds between two DELETEs, so other writers get the SQLite lock in between
PRUNE_SECONDS = 3600.0      # how often old rows are deleted
PRUNE_FIRST = 60.0          # the first prune after a start
DEFAULT_RETENTION_DAYS = 7
MAX_RETENTION_DAYS = 365

ENABLED_KEY = "request_log.enabled"
RETENTION_KEY = "request_log.retention_days"
IP_KEY = "request_log.ip"

# The columns of a queued row, in order (a tuple per row keeps 200,000 of them small).
COLUMNS = ("at", "request_id", "source", "key_id", "team_id", "user_id", "endpoint", "model", "deployment_id",
           "node_id", "replica_id", "target", "tier", "spilled", "stream", "status", "error_code", "prompt_tokens",
           "completion_tokens", "cached_tokens", "reasoning_tokens", "latency_ms", "first_byte_ms", "wait_ms",
           "bytes_in", "bytes_out", "cost_micros", "ip")
# Paths whose answers carry X-Request-Id: the gateway and the Playground (which goes through the same code).
PLAYGROUND = "/api/playground/"


# ------------------------------------------------------------------ ids
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_PAIRS = [a + b for a in _CROCKFORD for b in _CROCKFORD]   # every 10 bits as two characters
_random = bytearray()
_random_lock = threading.Lock()


def _random_80() -> int:
    """80 random bits from the OS, read 4 KiB at a time (one system call per 400 ids, not one per id)."""
    global _random
    with _random_lock:
        if len(_random) < 10:
            _random = bytearray(os.urandom(4000))
        bits = int.from_bytes(_random[-10:], "big")
        del _random[-10:]
    return bits


def new_id(now: Optional[float] = None) -> str:
    """A ULID: 48 bits of milliseconds since 1970 and 80 random bits, as 26 characters of Crockford base32 (the 128
    bits behind two zero bits, ten bits at a time)."""
    ms = int((time.time() if now is None else now) * 1000) & ((1 << 48) - 1)
    n = (ms << 80) | _random_80()
    return "".join([_PAIRS[(n >> shift) & 1023] for shift in range(120, -1, -10)])


# ------------------------------------------------------------------ settings
@dataclass(frozen=True)
class LogSettings:
    enabled: bool = True
    retention_days: int = DEFAULT_RETENTION_DAYS
    ip: bool = False

    def out(self) -> dict:
        return {"enabled": self.enabled, "retention_days": self.retention_days, "ip": self.ip}


def _value(db: DbSession, key: str):
    row = db.get(ServerSetting, key)
    return row.value.get("value") if row is not None and isinstance(row.value, dict) else None


def load_settings(db: DbSession) -> LogSettings:
    enabled, days, ip = _value(db, ENABLED_KEY), _value(db, RETENTION_KEY), _value(db, IP_KEY)
    ok_days = isinstance(days, int) and not isinstance(days, bool) and 1 <= days <= MAX_RETENTION_DAYS
    return LogSettings(enabled=enabled if isinstance(enabled, bool) else True,
                       retention_days=days if ok_days else DEFAULT_RETENTION_DAYS,
                       ip=ip if isinstance(ip, bool) else False)


def save_settings(db: DbSession, new: LogSettings, by: str) -> None:
    """Store every setting that differs from what is stored (the caller commits and audits)."""
    for key, value in ((ENABLED_KEY, new.enabled), (RETENTION_KEY, new.retention_days), (IP_KEY, new.ip)):
        row = db.get(ServerSetting, key)
        if row is None:
            row = ServerSetting(key=key)
            db.add(row)
        row.value = {"value": value}
        row.updated_by = by
        row.updated_at = utcnow()
    db.flush()


class _Current:
    """The settings the gateway uses, in memory."""

    def __init__(self):
        self.value = LogSettings()

    def refresh(self, db: Optional[DbSession] = None) -> LogSettings:
        own = db is None
        db = db or new_session()
        try:
            self.value = load_settings(db)
        finally:
            if own:
                db.close()
        return self.value

    def reset(self) -> None:
        self.value = LogSettings()


current = _Current()


# ------------------------------------------------------------------ the queue
class Queue:
    """Rows waiting to be written: at most `size`; a full queue drops its oldest row, and counts it."""

    def __init__(self, size: int = MAX_QUEUE):
        self.size = size
        self._rows: deque = deque()
        self._lock = threading.Lock()
        self.dropped = 0
        self.first_drop: Optional[datetime] = None
        self.last_drop: Optional[datetime] = None

    def __len__(self) -> int:
        return len(self._rows)

    def _dropped(self, n: int) -> None:
        if n <= 0:
            return
        self.dropped += n
        self.last_drop = utcnow()
        self.first_drop = self.first_drop or self.last_drop
        metrics.request_log_dropped(n)

    def add(self, row: tuple) -> None:
        with self._lock:
            if len(self._rows) >= self.size:
                self._rows.popleft()
                self._dropped(1)
            self._rows.append(row)

    def take(self, n: int) -> list[tuple]:
        with self._lock:
            k = min(n, len(self._rows))
            return [self._rows.popleft() for _ in range(k)]

    def put_back(self, rows: list[tuple]) -> None:
        """Rows a write failed for, back in front of the newer ones; what does not fit is the oldest, dropped."""
        with self._lock:
            self._rows.extendleft(reversed(rows))
            over = len(self._rows) - self.size
            for _ in range(max(0, over)):
                self._rows.popleft()
            self._dropped(over)

    def reset(self) -> None:
        with self._lock:
            self._rows.clear()
            self.dropped = 0
            self.first_drop = self.last_drop = None

    def drops(self) -> dict:
        return {"dropped": self.dropped, "first_dropped_at": self.first_drop, "last_dropped_at": self.last_drop}


queue = Queue()


# ------------------------------------------------------------------ rows from requests
class Pending:
    """One request's id and, until its answer has been sent, its rows (bytes in and out are added at the end)."""

    __slots__ = ("request_id", "rows", "bytes_in", "bytes_out", "closed")

    def __init__(self, request_id: str):
        self.request_id = request_id
        self.rows: list[dict] = []
        self.bytes_in = 0
        self.bytes_out = 0
        self.closed = False


_pending: contextvars.ContextVar[Optional[Pending]] = contextvars.ContextVar("forgeyard_request_log", default=None)


def request_id() -> Optional[str]:
    """The X-Request-Id of the request being answered, if any."""
    p = _pending.get()
    return p.request_id if p is not None else None


def _row(fields: dict, request_id: str, bytes_in: int, bytes_out: int, ip: Optional[str]) -> tuple:
    f = {**fields, "at": utcnow(), "request_id": request_id, "bytes_in": bytes_in, "bytes_out": bytes_out, "ip": ip}
    return tuple(f.get(c) for c in COLUMNS)


def note(*, source: str, key_id: int, user_id: int, team_id: Optional[int] = None, endpoint: str, model: str,
         deployment_id: Optional[int], status: int, latency_ms: float, prompt_tokens: int = 0,
         completion_tokens: int = 0, cached_tokens: int = 0, reasoning_tokens: int = 0, target: str = "local",
         spilled: Optional[str] = None, error_code: Optional[str] = None, node_id: Optional[int] = None,
         replica_id: Optional[int] = None, tier: Optional[int] = None, stream: bool = False,
         first_byte_ms: Optional[float] = None, wait_ms: float = 0, cost_micros: int = 0,
         own_id: bool = False) -> None:
    """One finished request (or video job, with `own_id`: no answer carries it, so it gets an id of its own). No I/O;
    never raises (a log bug must not fail a request)."""
    try:
        if not current.value.enabled:
            return
        fields = {"source": (source or "")[:8], "key_id": int(key_id or 0), "team_id": team_id or None,
                  "user_id": int(user_id or 0), "endpoint": (endpoint or "")[:24], "model": (model or "")[:128],
                  "deployment_id": deployment_id, "node_id": node_id, "replica_id": replica_id,
                  "target": (target or "local")[:32], "tier": tier, "spilled": (spilled or None) and spilled[:16],
                  "stream": bool(stream), "status": int(status), "error_code": (error_code or None) and error_code[:48],
                  "prompt_tokens": max(0, int(prompt_tokens or 0)),
                  "completion_tokens": max(0, int(completion_tokens or 0)),
                  "cached_tokens": max(0, int(cached_tokens or 0)), "reasoning_tokens": max(0, int(reasoning_tokens or 0)),
                  "latency_ms": max(0, int(latency_ms)),
                  "first_byte_ms": None if first_byte_ms is None else max(0, int(first_byte_ms)),
                  "wait_ms": max(0, int(wait_ms or 0)), "cost_micros": max(0, int(cost_micros or 0))}
        p = None if own_id else _pending.get()
        if p is not None and not p.closed:
            p.rows.append(fields)   # written once its answer is sent, with the bytes
        else:
            queue.add(_row(fields, p.request_id if p is not None else new_id(), 0, 0, None))
    except Exception:
        log.exception("The request log could not take a request's row")


def _finish(p: Pending, scope) -> None:
    p.closed = True
    if not p.rows:
        return
    ip = None
    if current.value.ip:
        from starlette.requests import Request

        from forgeyard.security.client import client_ip

        try:
            ip = client_ip(Request(scope))[:45]
        except Exception:
            ip = None
    for fields in p.rows:
        queue.add(_row(fields, p.request_id, p.bytes_in, p.bytes_out, ip))
    p.rows = []


def logged_path(path: str) -> bool:
    return path == "/v1" or path.startswith("/v1/") or path.startswith(PLAYGROUND)


class RequestIds:
    """Pure ASGI, the outermost middleware: an X-Request-Id on every /v1 (and Playground) answer, its body bytes
    counted, and the request's row queued once its last byte is sent. An exception that would end in the server's own
    500 gets that same 500 here, with the id (the error is still raised, and logged as before)."""

    HEADER = b"x-request-id"

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not logged_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        p = Pending(new_id())
        header = (self.HEADER, p.request_id.encode("ascii"))
        started = False
        token = _pending.set(p)

        async def counted_receive():
            message = await receive()
            if message.get("type") == "http.request":
                p.bytes_in += len(message.get("body") or b"")
            return message

        async def with_id(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message = {**message, "headers": [*(message.get("headers") or []), header]}
            elif message["type"] == "http.response.body":
                p.bytes_out += len(message.get("body") or b"")
            await send(message)

        try:
            await self.app(scope, counted_receive, with_id)
        except Exception:
            if not started:   # what Starlette's ServerErrorMiddleware would send, with the id
                body = b"Internal Server Error"
                await with_id({"type": "http.response.start", "status": 500,
                               "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                           (b"content-length", str(len(body)).encode())]})
                await with_id({"type": "http.response.body", "body": body})
            raise
        finally:
            _pending.reset(token)
            try:
                _finish(p, scope)
            except Exception:
                log.exception("The request log could not take a request's row")


# ------------------------------------------------------------------ writing and pruning
_write_lock = threading.Lock()


def write() -> int:
    """Write the queued rows, BATCH at a time, each batch in its own transaction; returns the rows written. Also takes
    a fresh copy of the settings. A failed write puts its rows back and raises."""
    total = 0
    with _write_lock:
        while True:
            batch = queue.take(BATCH)
            if not batch:
                break
            db = new_session()
            try:
                db.execute(insert(RequestLog), [dict(zip(COLUMNS, r)) for r in batch])
                db.commit()
            except Exception:
                db.rollback()
                queue.put_back(batch)
                raise
            finally:
                db.close()
            total += len(batch)
            metrics.request_log_rows(len(batch))
            if len(batch) < BATCH:
                break
    return total


def write_and_refresh() -> int:
    """The usage writer's step after the usage rows: the queue, then the settings (each on its own, so a failure of one
    does not stop the other)."""
    try:
        return write()
    finally:
        try:
            current.refresh()
        except Exception:
            log.exception("Reading the request log settings failed")


def prune(now: Optional[datetime] = None, *, slice_rows: int = SLICE, pause: float = SLICE_PAUSE) -> int:
    """Delete rows older than the retention, oldest ids first, at most `slice_rows` per transaction. Returns how many."""
    cutoff = (now or utcnow()) - timedelta(days=current.value.retention_days)
    deleted = 0
    while True:
        with _write_lock:
            db = new_session()
            try:
                ids = select(RequestLog.id).where(RequestLog.at < cutoff).order_by(RequestLog.id).limit(slice_rows)
                hi = db.scalar(select(func.max(ids.subquery().c.id)))
                if hi is None:
                    break
                n = db.execute(delete(RequestLog).where(RequestLog.id <= hi, RequestLog.at < cutoff)).rowcount
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()
        deleted += n
        if n < slice_rows:
            break
        time.sleep(pause)
    if deleted:
        log.info("The request log: %s rows older than %s days deleted.", deleted, current.value.retention_days)
    return deleted


async def prune_forever() -> None:
    await asyncio.sleep(PRUNE_FIRST)
    while True:
        try:
            await asyncio.to_thread(prune)
        except Exception:
            log.exception("Pruning the request log failed; trying again in an hour")
        await asyncio.sleep(PRUNE_SECONDS)


# ------------------------------------------------------------------ export rows
# The fields of one exported row, in order: the CSV header and the keys of each JSON line. Names come from the rows
# they point at and are null once those are deleted (rows outlive keys, teams, people, deployments and machines); the
# ids stay. `key` is the key's public id, as everywhere in the API; `target_name` is a provider model's
# "<provider>/<model>" (null for local answers).
EXPORT_FIELDS = ("id", "at", "request_id", "source", "key", "key_name", "key_prefix", "team_id", "team", "user_id",
                 "user", "endpoint", "model", "deployment_id", "deployment", "machine_id", "machine", "replica_id",
                 "target", "target_name", "tier", "spilled", "stream", "status", "error_code", "prompt_tokens",
                 "completion_tokens", "cached_tokens", "reasoning_tokens", "latency_ms", "first_byte_ms", "wait_ms",
                 "bytes_in", "bytes_out", "cost_micros", "ip")


@dataclass
class Names:
    """What the ids of some rows name: an ApiKey, Team, User, Deployment and Node by id (forgeyard.db rows)."""

    keys: dict
    teams: dict
    users: dict
    deployments: dict
    machines: dict
    targets: Optional[dict] = None    # "pm:<id>" -> "<provider>/<model>" (only the provider models that still exist)


def names_for(db: DbSession, rows) -> Names:
    """The names of what `rows` point at, in six queries."""
    from forgeyard.db import ApiKey, Deployment, Node, Team, User
    from forgeyard.gateway.usage import target_info

    def by_id(model, ids) -> dict:
        ids = {i for i in ids if i}
        return {r.id: r for r in db.scalars(select(model).where(model.id.in_(ids))).all()} if ids else {}

    rows = list(rows)
    return Names(keys=by_id(ApiKey, (r.key_id for r in rows)), teams=by_id(Team, (r.team_id for r in rows)),
                 users=by_id(User, (r.user_id for r in rows)),
                 deployments=by_id(Deployment, (r.deployment_id for r in rows)),
                 machines=by_id(Node, (r.node_id for r in rows)),
                 targets={t: i.name for t, i in target_info(db, {r.target for r in rows}).items()
                          if t.startswith("pm:") and i.provider_id.startswith("p:")})


def export_row(row: RequestLog, names: Optional[Names] = None) -> dict:
    """One row as a flat dict of EXPORT_FIELDS (JSON values: str, int, bool or None; `at` in ISO 8601 UTC). The one
    serialiser of the request log outside the console: the CSV and JSON-lines downloads (and an extension's export)
    use it, so they agree field for field. Without `names` the names (and the key's public id) are null."""
    from forgeyard.db import as_utc

    n = names or Names({}, {}, {}, {}, {}, {})
    k, t, u = n.keys.get(row.key_id), n.teams.get(row.team_id), n.users.get(row.user_id)
    d, m = n.deployments.get(row.deployment_id), n.machines.get(row.node_id)
    at = as_utc(row.at)
    return {
        "id": row.id, "at": at.isoformat().replace("+00:00", "Z") if at else None, "request_id": row.request_id,
        "source": row.source, "key": k.public_id if k else None, "key_name": k.name if k else None,
        "key_prefix": k.prefix if k else None, "team_id": row.team_id, "team": t.name if t else None,
        "user_id": row.user_id or None, "user": u.username if u else None, "endpoint": row.endpoint,
        "model": row.model, "deployment_id": row.deployment_id, "deployment": d.name if d else None,
        "machine_id": row.node_id, "machine": m.name if m else None, "replica_id": row.replica_id,
        "target": row.target, "target_name": (n.targets or {}).get(row.target), "tier": row.tier,
        "spilled": row.spilled, "stream": bool(row.stream),
        "status": row.status, "error_code": row.error_code, "prompt_tokens": row.prompt_tokens,
        "completion_tokens": row.completion_tokens, "cached_tokens": row.cached_tokens,
        "reasoning_tokens": row.reasoning_tokens, "latency_ms": row.latency_ms, "first_byte_ms": row.first_byte_ms,
        "wait_ms": row.wait_ms, "bytes_in": row.bytes_in, "bytes_out": row.bytes_out, "cost_micros": row.cost_micros,
        "ip": row.ip,
    }


def id_time(request_id: str) -> Optional[datetime]:
    """When an id was made (its first ten characters), or None when it is not an id of ours."""
    if len(request_id) != 26 or any(c not in _CROCKFORD for c in request_id) or request_id[0] not in "01234567":
        return None
    ms = 0
    for ch in request_id[:10]:
        ms = ms * 32 + _CROCKFORD.index(ch)
    from datetime import timezone

    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def reset() -> None:
    """Tests: a server that just started."""
    queue.reset()
    current.reset()

