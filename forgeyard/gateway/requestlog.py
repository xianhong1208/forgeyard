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

**Requests refused before a key was checked** (an unknown, missing, revoked or expired key, the host check's 421, an
unknown endpoint, …) get a row too (decided 2026-11-30): key 0, person 0, no team, the endpoint (a known one, else
empty: a path is the client's text), no model (the body was never read), the status and Forgeyard's error code (read
from the first ERROR_HEAD bytes of the answer). Only admins see them. `RequestIds` makes that row in one place: an
answer of 400 or above that no row was noted for. At most UNKEYED_PER_MINUTE of them are kept in each minute for the
whole server (`Unkeyed`: fixed one-minute windows, a few integers of memory however many requests come); the others
are counted per minute (`forgeyard_request_log_unkeyed_not_logged_total`, the Requests page), so a flood of bad keys
can never push real rows out of the queue. A request whose key was accepted (`caller_known`) and that ended in an
error without a row (a body too large or not JSON, `GET /v1/models/<model>` for an unknown model, …) gets the same
fallback row with its key, outside that limit, like every other row of that key.

**Retention.** Rows older than `request_log.retention_days` (7 by default) are deleted every hour, at most SLICE rows
per transaction, oldest ids first, so SQLite's write lock is never held for long. An extension's retention floor
(forgeyard/extensions.py) keeps the rows from its id up (an exporter's rows not delivered yet), but never longer than
HARD_CAP_DAYS past the retention.

**Reading** (the extension interface): `rows_after(db, after_id, limit)` answers the rows after a cursor as export
events (forgeyard/exports.py); `export_row(row)` is the one serialiser of a row, for downloads and exports alike.

**Settings** (`server_settings` rows, {"value": …}): `request_log.enabled` (on by default), `request_log.retention_days`,
`request_log.ip` (off by default). The gateway reads a copy kept in memory, refreshed on every write and when an admin
changes them, never the database on a request. With several servers on one database (1.8.0, #196), a change made on
another server is read here too once an extension's settings_changed hook says so (forgeyard.extensions.reload_setting).
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, delete, func, insert, select
from sqlalchemy.orm import Session as DbSession

from forgeyard import exports, extensions, metrics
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
HARD_CAP_DAYS = 30          # how long past the retention an extension's retention floor can keep rows

ENABLED_KEY = "request_log.enabled"
RETENTION_KEY = "request_log.retention_days"
IP_KEY = "request_log.ip"

# The columns every row exports and downloads, in order.
COLUMNS = ("at", "request_id", "source", "key_id", "team_id", "user_id", "endpoint", "model", "deployment_id",
           "node_id", "replica_id", "target", "tier", "spilled", "stream", "status", "error_code", "prompt_tokens",
           "completion_tokens", "cached_tokens", "reasoning_tokens", "latency_ms", "first_byte_ms", "wait_ms",
           "bytes_in", "bytes_out", "cost_micros", "ip")
# The columns of a queued row, in order (a tuple per row keeps 200,000 of them small). 1.6.6 (#192): `batch_id`, which
# export_row adds only to a batch line's row, so every other row exports exactly as before (an extension's checkpoints
# hash the export events of rows written by an older version).
STORED = COLUMNS + ("batch_id",)
# Paths whose answers carry X-Request-Id: the gateway and the Playground (which goes through the same code).
PLAYGROUND = "/api/playground/"
UNKEYED_PER_MINUTE = 60     # rows a minute for requests refused before a key was checked, whole server (not a setting)
UNKEYED_MINUTES = 60        # how many of the latest minutes over that limit the Requests page can list
ERROR_HEAD = 4096           # bytes of an error answer kept to read its error code
# /v1 paths that are not one of route.ENDPOINTS, as their row names them (anything else: empty).
_OTHER_ENDPOINTS = ("models", "videos", "audio/voices", "images/variations", "files")
_CODE_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_.-")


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


# ------------------------------------------------------------------ requests refused before a key was checked
class Unkeyed:
    """How many rows of requests refused before a key was checked a minute may add: `per_minute` in each UTC minute
    (fixed windows of `clock()`), for the whole server. Over that, `take()` says no and counts it: in all, the first and
    last time, and per minute for the latest UNKEYED_MINUTES such minutes. Its memory never grows with the traffic."""

    def __init__(self, per_minute: int = UNKEYED_PER_MINUTE, clock=time.time):
        self.per_minute = per_minute
        self.clock = clock
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._minute: Optional[int] = None
            self._used = 0
            self.skipped = 0
            self.first_skip: Optional[datetime] = None
            self.last_skip: Optional[datetime] = None
            self._minutes: deque = deque(maxlen=UNKEYED_MINUTES)   # [minute number, how many were not logged]

    def take(self) -> bool:
        now = self.clock()
        minute = int(now // 60)
        with self._lock:
            if minute != self._minute:
                self._minute, self._used = minute, 0
            if self._used < self.per_minute:
                self._used += 1
                return True
            self.skipped += 1
            self.last_skip = datetime.fromtimestamp(now, timezone.utc)
            self.first_skip = self.first_skip or self.last_skip
            if self._minutes and self._minutes[-1][0] == minute:
                self._minutes[-1][1] += 1
            else:
                self._minutes.append([minute, 1])
        metrics.request_log_unkeyed_not_logged(1)
        return False

    def out(self) -> dict:
        with self._lock:
            minutes = [{"minute": datetime.fromtimestamp(m * 60, timezone.utc), "not_logged": n}
                       for m, n in self._minutes]
        return {"not_logged": self.skipped, "first_at": self.first_skip, "last_at": self.last_skip,
                "per_minute": self.per_minute, "minutes": minutes}


unkeyed = Unkeyed()


def _endpoint(path: str) -> str:
    """A /v1 path's endpoint as rows name it: one the gateway serves, else empty (the path is the client's text)."""
    from forgeyard.gateway.route import ENDPOINTS

    rest = path[len("/v1/"):] if path.startswith("/v1/") else ""
    if rest in ENDPOINTS:
        return rest
    return next((e for e in _OTHER_ENDPOINTS if rest == e or rest.startswith(e + "/")), "")


def _error_code(head: bytes) -> Optional[str]:
    """Forgeyard's error code in an error answer's JSON (`error.code`, or `detail.code` for the console's errors), when
    it looks like one of ours (lower case letters, digits, `_.-`); else None."""
    try:
        obj = json.loads(head)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    for outer in ("error", "detail"):
        inner = obj.get(outer)
        code = inner.get("code") if isinstance(inner, dict) else None
        if isinstance(code, str) and 0 < len(code) <= 48 and set(code) <= _CODE_CHARS:
            return code
    return None


# ------------------------------------------------------------------ rows from requests
class Pending:
    """One request's id and, until its answer has been sent, its rows (bytes in and out are added at the end); for the
    row of an error answer no row was noted for: when it started, its status, the start of its body and the caller
    once its key (or Playground session) was accepted."""

    __slots__ = ("request_id", "rows", "bytes_in", "bytes_out", "closed", "started", "status", "head", "caller", "code")

    def __init__(self, request_id: str):
        self.request_id = request_id
        self.rows: list[dict] = []
        self.bytes_in = 0
        self.bytes_out = 0
        self.closed = False
        self.started = time.monotonic()
        self.status = 0
        self.head = b""
        self.caller = None
        self.code: Optional[str] = None   # 1.7.1 (#467): the code to keep when the answer's hides it


_pending: contextvars.ContextVar[Optional[Pending]] = contextvars.ContextVar("forgeyard_request_log", default=None)


def request_id() -> Optional[str]:
    """The X-Request-Id of the request being answered, if any."""
    p = _pending.get()
    return p.request_id if p is not None else None


def caller_known(caller) -> None:
    """The request being answered has a caller whose key (or Playground session) was accepted (a KeyCaller)."""
    p = _pending.get()
    if p is not None:
        p.caller = caller


def logged_code(code: str) -> None:
    """The request being answered failed with `code`, though its answer says something else (#467)."""
    p = _pending.get()
    if p is not None:
        p.code = code


def _row(fields: dict, request_id: str, bytes_in: int, bytes_out: int, ip: Optional[str]) -> tuple:
    f = {**fields, "at": utcnow(), "request_id": request_id, "bytes_in": bytes_in, "bytes_out": bytes_out, "ip": ip}
    return tuple(f.get(c) for c in STORED)


def note(*, source: str, key_id: int, user_id: int, team_id: Optional[int] = None, endpoint: str, model: str,
         deployment_id: Optional[int], status: int, latency_ms: float, prompt_tokens: int = 0,
         completion_tokens: int = 0, cached_tokens: int = 0, reasoning_tokens: int = 0, target: str = "local",
         spilled: Optional[str] = None, error_code: Optional[str] = None, node_id: Optional[int] = None,
         replica_id: Optional[int] = None, tier: Optional[int] = None, stream: bool = False,
         first_byte_ms: Optional[float] = None, wait_ms: float = 0, cost_micros: int = 0,
         own_id: bool = False, request_id: Optional[str] = None, batch_id: Optional[int] = None) -> None:
    """One finished request (or video job, with `own_id`: no answer carries it, so it gets an id of its own). No I/O;
    never raises (a log bug must not fail a request). 1.6.6 (#192): a batch line (`batch_id`) carries the id it was
    given (`request_id`: the output line names it), with `own_id`."""
    try:
        if not current.value.enabled:
            return
        fields = _fields(source=source, key_id=key_id, user_id=user_id, team_id=team_id, endpoint=endpoint,
                         model=model, deployment_id=deployment_id, status=status, latency_ms=latency_ms,
                         prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, cached_tokens=cached_tokens,
                         reasoning_tokens=reasoning_tokens, target=target, spilled=spilled, error_code=error_code,
                         node_id=node_id, replica_id=replica_id, tier=tier, stream=stream, first_byte_ms=first_byte_ms,
                         wait_ms=wait_ms, cost_micros=cost_micros, batch_id=batch_id)
        p = None if own_id else _pending.get()
        if p is not None and not p.closed:
            p.rows.append(fields)   # written once its answer is sent, with the bytes
        else:
            queue.add(_row(fields, p.request_id if p is not None else (request_id or new_id()), 0, 0, None))
    except Exception:
        log.exception("The request log could not take a request's row")


def _fields(*, source, key_id, user_id, team_id, endpoint, model, deployment_id, status, latency_ms, prompt_tokens=0,
            completion_tokens=0, cached_tokens=0, reasoning_tokens=0, target="local", spilled=None, error_code=None,
            node_id=None, replica_id=None, tier=None, stream=False, first_byte_ms=None, wait_ms=0,
            cost_micros=0, batch_id=None) -> dict:
    """A row's fields, each bounded."""
    return {"source": (source or "")[:8], "key_id": int(key_id or 0), "team_id": team_id or None,
            "user_id": int(user_id or 0), "endpoint": (endpoint or "")[:24], "model": (model or "")[:128],
            "deployment_id": deployment_id, "node_id": node_id, "replica_id": replica_id,
            "target": (target or "local")[:32], "tier": tier, "spilled": (spilled or None) and spilled[:16],
            "stream": bool(stream), "status": int(status), "error_code": (error_code or None) and error_code[:48],
            "prompt_tokens": max(0, int(prompt_tokens or 0)),
            "completion_tokens": max(0, int(completion_tokens or 0)),
            "cached_tokens": max(0, int(cached_tokens or 0)), "reasoning_tokens": max(0, int(reasoning_tokens or 0)),
            "latency_ms": max(0, int(latency_ms)),
            "first_byte_ms": None if first_byte_ms is None else max(0, int(first_byte_ms)),
            "wait_ms": max(0, int(wait_ms or 0)), "cost_micros": max(0, int(cost_micros or 0)),
            "batch_id": batch_id}


def _unnoted(p: Pending, path: str) -> Optional[dict]:
    """The row of an error answer (400 and above) no row was noted for: with its caller once a key or Playground session
    was accepted, else (only on /v1) a key-less one, if `unkeyed` still takes one this minute. None: no row."""
    if p.status < 400 or not current.value.enabled:
        return None
    c = p.caller
    if c is None and not (path == "/v1" or path.startswith("/v1/")):
        return None          # the Playground's 401: the console's sign-in, not a gateway request
    if c is None and not unkeyed.take():
        return None
    return _fields(source=c.source if c is not None else "api", key_id=c.key_id if c is not None else 0,
                   user_id=c.user_id if c is not None else 0,
                   team_id=(c.team_id or None) if c is not None and c.source == "api" else None,
                   endpoint=_endpoint(path), model="", deployment_id=None, status=p.status,
                   latency_ms=(time.monotonic() - p.started) * 1000, error_code=p.code or _error_code(p.head))


def _finish(p: Pending, scope) -> None:
    p.closed = True
    if not p.rows:
        fields = _unnoted(p, scope.get("path", ""))
        if fields is None:
            return
        p.rows = [fields]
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
                p.status = int(message.get("status") or 0)
                message = {**message, "headers": [*(message.get("headers") or []), header]}
            elif message["type"] == "http.response.body":
                chunk = message.get("body") or b""
                p.bytes_out += len(chunk)
                if p.status >= 400 and len(p.head) < ERROR_HEAD:   # an error's code, should no row name it
                    p.head += chunk[:ERROR_HEAD - len(p.head)]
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
                db.execute(insert(RequestLog), [dict(zip(STORED, r)) for r in batch])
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


def _delete_slices(where, slice_rows: int, pause: float) -> int:
    """Delete the rows `where` matches, oldest ids first, at most `slice_rows` per transaction."""
    deleted = 0
    while True:
        with _write_lock:
            db = new_session()
            try:
                ids = select(RequestLog.id).where(where).order_by(RequestLog.id).limit(slice_rows)
                hi = db.scalar(select(func.max(ids.subquery().c.id)))
                if hi is None:
                    break
                n = db.execute(delete(RequestLog).where(RequestLog.id <= hi, where)).rowcount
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
    return deleted


def _floor() -> Optional[int]:
    db = new_session()
    try:
        return extensions.registry.lowest_floor(db, exports.REQUESTS)
    finally:
        db.close()


def prune(now: Optional[datetime] = None, *, slice_rows: int = SLICE, pause: float = SLICE_PAUSE) -> int:
    """Delete rows older than the retention, oldest ids first, at most `slice_rows` per transaction. Returns how many.
    An extension's retention floor keeps the rows from its id up, until they are HARD_CAP_DAYS past the retention."""
    now = now or utcnow()
    days = current.value.retention_days
    cutoff = now - timedelta(days=days)
    floor = _floor()
    if floor is None:
        deleted = _delete_slices(RequestLog.at < cutoff, slice_rows, pause)
    else:
        deleted = _delete_slices(and_(RequestLog.at < cutoff, RequestLog.id < floor), slice_rows, pause)
        capped = _delete_slices(RequestLog.at < cutoff - timedelta(days=HARD_CAP_DAYS), slice_rows, pause)
        if capped:
            log.warning("The request log: %s rows from id %s that an extension still needed to keep were more than %s "
                        "days past the retention and were deleted.", capped, floor, HARD_CAP_DAYS)
        deleted += capped
    if deleted:
        log.info("The request log: %s rows older than %s days deleted.", deleted, days)
    return deleted


async def prune_forever() -> None:
    await asyncio.sleep(PRUNE_FIRST)
    while True:
        try:
            if extensions.registry.is_leader("request log prune"):   # 1.8.0 (#196): one server of several
                await asyncio.to_thread(prune)
        except Exception:
            log.exception("Pruning the request log failed; trying again in an hour")
        await asyncio.sleep(PRUNE_SECONDS)


# ------------------------------------------------------------------ reading (part of the extension interface)
def export_row(row: RequestLog) -> dict:
    """A row's fields as a download and an export carry them: every column, the row's id as `row_id`, the time as
    exports.stamp writes it, and (1.6.6) `batch_id` on a batch line's row only. Includes the client address (`ip`, null unless an admin turned it on): drop it before
    showing a row to someone who is not an admin."""
    out = {"row_id": row.id}
    for c in COLUMNS:
        out[c] = getattr(row, c)
    out["at"] = exports.stamp(row.at)
    if row.batch_id is not None:
        out["batch_id"] = row.batch_id   # 1.6.6: a batch line's batch; other rows keep the shape they always had
    return out


def rows_after(db: DbSession, after_id: int, limit: int = 500) -> exports.Page:
    """The rows after `after_id`, oldest first, at most `limit`, as export events. Ids grow in the order rows were
    committed (one writer), so a reader that moves its cursor to `Page.cursor` never misses one."""
    found = db.scalars(select(RequestLog).where(RequestLog.id > after_id).order_by(RequestLog.id).limit(limit)).all()
    if not found:
        return exports.Page([], after_id)
    install = exports.install_id(db)
    return exports.Page([exports.event(install, exports.REQUESTS, export_row(r)) for r in found], found[-1].id)


def reset() -> None:
    """Tests: a server that just started."""
    queue.reset()
    current.reset()
    unkeyed.reset()
    unkeyed.clock = time.time

