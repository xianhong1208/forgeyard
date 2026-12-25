"""The Batch API (1.6.6, #192): OpenAI's /v1/batches, run by the gateway on spare slots of local deployments.

**What it serves.** `POST /v1/batches` (`input_file_id`, `endpoint`, `completion_window`, optional `metadata` and
`output_expires_after`), `GET /v1/batches/{id}`, `GET /v1/batches` (`limit` 1 to 100, 20 by default, `after`, newest
first) and `POST /v1/batches/{id}/cancel`, in OpenAI's shapes, so the official SDKs work unchanged. A batch belongs to
the API key that made it: another key's id answers 404 `batch_not_found`, the same as an id that never existed.

**Creating one** checks what the request says at once (400 with the field): the endpoint is one of
/v1/chat/completions, /v1/completions and /v1/embeddings; the input file is one of this key's live files of purpose
`batch` (404 `file_not_found` otherwise, as /v1/files answers); `completion_window` is `"24h"` or a longer `<n>h` /
`<n>d` up to the admin's `batch.max_window_days` (7 days by default); `metadata` holds at most 16 pairs of strings
(keys up to 64 characters, values up to 512); `output_expires_after` has OpenAI's shape (anchor `created_at`, 1 hour to
30 days). A key has at most MAX_ACTIVE batches that are not over (429 `too_many_active_batches`). An extension's
`batch_admit` hook may refuse it (forgeyard/extensions.py). The batch starts as `validating`.

**Validating** (the dispatcher, in a worker thread) reads the input file: every line's `url` is the batch's endpoint,
every line names the same `model`, that model is one this key may call at this endpoint (the key's allowlist, as a live
request) and one a local deployment serves (`no_local_target` otherwise) that can take batch lines (`no_batch_slots`
when every one has a concurrency of 1, whose only slot the reserve keeps for live requests; 1.6.8, #418;
`batch_max_inflight` 0 is a pause, not this: the batch waits), no
line asks for `stream: true`, and lines carry text only (chat content
parts of type `text`, embeddings of strings or token ids: the gateway fetches media for live requests, and a batch line
must not make an engine fetch a URL). The first 100 problems go into `errors` (with their line numbers) and the batch
is `failed`; otherwise it is `in_progress`.

**The states.** validating → in_progress → finalizing → completed; validating → failed; in_progress (or validating)
→ expired once its window ends; validating or in_progress → cancelling → cancelled. Nothing else (`move`). A cancel
of a batch that is over (or finalizing) answers 409 `batch_not_cancellable`; of one already cancelling, the batch.

**Results.** Each line's answer is appended to the output file as the engine gave it, any status: `{"id":
"batch_req_…", "custom_id", "response": {"status_code", "request_id", "body"}, "error": null}`. A line Forgeyard could
not get an answer for (the connection broke after it was sent, a timeout, the replica refused the gateway's key) goes
to the error file with Forgeyard's own code: `{"id", "custom_id", "response": null, "error": {"code", "message"}}`;
so do lines that never ran (`batch_expired`, `batch_cancelled`, or the key's code when it was revoked). The output and
error files are files of purpose `batch_output` (forgeyard/gateway/batchfiles.py): the batch's key owns them, they count
in the server's storage for batch files, and they expire `batch.retention_days` after the batch ends. A file id is set
before the batch says `completed`, `expired` or `cancelled`. `request_counts.completed` counts the answers with a 2xx
status, `failed` the other answers and the lines in the error file that ran; lines that never ran count in neither.

**Usage.** Every line that ran is counted like a request, through proxy.record(): usage (source `batch`, its key, its
key's team), the request log (source `batch`, `batch_id`; the row's id is the output line's `response.request_id`) and
/metrics. Batch lines are not counted against the key's rpm or tpm (OpenAI's rule too). An extension's gateway check
(a token quota) is asked before each line; a refusal pauses the batch for PAUSE_SECONDS (the line is not failed), until
the quota allows it or the window ends. Budgets never apply: batch lines never leave for a cloud provider.

**The dispatcher** (`Dispatcher`, one task in the app's lifespan) starts lines on spare slots only. A line may take a
slot on a replica when (1) the replica is ready, not being drained, of a deployment in one of the route's tiers (local
deployments only, never a provider: no cloud spill), and no `batch_hold` hook holds the batch off that deployment; (2) no
live request waits in that tier's fair line (forgeyard/gateway/waiting.py) or wake line, checked under the line's lock
with the slot taken; (3) live and batch requests in flight on the replica stay below `concurrency − reserve`, where the
reserve is RESERVE_SHARE of `concurrency` rounded up, at least 1 (vLLM's 4: 3 for batches; llama.cpp's 2: 1; a
deployment of 1: none); (4) batch lines in flight on the deployment stay below its **batch share**: what rule 3
leaves on its ready replicas, at most its `batch_max_inflight` parameter (0: no batch line there), and **halved** when
a live request had to wait on its tier (in the fair line, or sent to a replica with no free slot, so it waits in the
engine's queue): at most once per RECOVER_SECONDS while live requests keep waiting, one slot back per RECOVER_SECONDS
without a live wait, until it is whole again; (5) the time is inside the admin's run window (`batch.run_window`, on
its own time zone; none: any time). Outside the window lines in flight finish and no new one starts; a batch's
`expires_at` counts as always. **Keys take turns** (round-robin, one line each, from the key after the one served
last), so one key's 50,000 lines do not hold back another's 100; a key's own batches go in `batch_order`'s order
(oldest first without an extension). Batch slots are marked in the balancer, so the autoscaler does not count them as
load, and lines count as use of their deployment (it does not fall asleep under a batch). **Waking:** a batch with a
line to start whose route has no ready replica it may use wakes the asleep deployments of the first tier that has
one, as a live request does: once at its first line (`woken`, kept in the row), and once more at each opening of
the admin's run window (so a window closed longer than the deployment's `idle_minutes` does not leave the batch waiting
until it expires; the time of its last wake is kept in memory: after a restart a batch may wake once more in the
current opening); then the normal sleep rules apply. A line a
replica provably never received (the connection could not be made, the replica's guard says its engine is down) waits
for another turn.

**Progress** (`Dispatcher.progress`, for the console; OpenAI's batch object has no such field): lines finished per
minute over the last RATE_SECONDS (or since the batch's first line here, when shorter), and the end that rate gives
for the lines left.

**Restarts.** The batch row (status, counts every FLUSH_SECONDS) and the output and error files (each line appended as
it finishes) are the state. When the server starts, every batch that was in progress is opened again: its output and
error files are read (a torn last line is cut off), the counts are worked out from them, and the lines with no result
run. A line that was in flight when the server stopped has no result, so it runs again: **at least once**.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.orm.attributes import set_committed_value
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from forgeyard import extensions, metrics
from forgeyard.config import get_settings
from forgeyard.db import Batch, BatchFile, Deployment, as_utc, new_session, utcnow
from forgeyard.gateway import batchfiles, quirks, requestlog, waiting, waking
from forgeyard.gateway.balancer import balancer
from forgeyard.gateway.body import Parsed, upstream_body
from forgeyard.gateway.errors import GatewayError
from forgeyard.gateway.keys import KeyCaller, caller_of_key
from forgeyard.gateway.route import UPSTREAM_PATHS, Route, check_access, load_route
from forgeyard.gateway.upstream import RETRYABLE, client, not_taken
from forgeyard.workloads.sleep import idle

log = logging.getLogger("forgeyard.gateway")

MAX_ACTIVE = 10                   # batches of one key that are not over
ACTIVE = ("validating", "in_progress", "finalizing", "cancelling")
FINAL = ("completed", "failed", "expired", "cancelled")
STATUSES = ACTIVE + FINAL
# The only moves a batch makes (`move`).
MOVES = {"validating": {"in_progress", "failed", "cancelling", "expired"},
         "in_progress": {"finalizing", "cancelling", "expired"},
         "finalizing": {"completed"},
         "cancelling": {"cancelled"}}
STAMP = {"in_progress": "in_progress_at", "finalizing": "finalizing_at", "completed": "completed_at",
         "failed": "failed_at", "expired": "expired_at", "cancelling": "cancelling_at", "cancelled": "cancelled_at"}
META_PAIRS, META_KEY, META_VALUE = 16, 64, 512
LIST_DEFAULT, LIST_MAX = 20, 100
MAX_ERRORS = 100
BODY_MAX = 64 * 1024              # a create request's JSON
RESERVE_SHARE = 0.25              # of a replica's concurrency, kept for live requests (at least 1)
SYNC_SECONDS = 2.0                # the dispatcher reads new, cancelled and expired batches, keys and routes this often
TICK_SECONDS = 1.0                # and looks for spare slots at least this often (and whenever a slot is freed)
FLUSH_SECONDS = 5.0               # a running batch's counts are written this often
PAUSE_SECONDS = 30.0              # a batch a quota refused tries again after this
RECOVER_SECONDS = 10.0            # a halved batch share gets one slot back after this long without a live wait
RATE_SECONDS = 300.0              # a batch's rate: the lines it finished in this recent window
INLINE_READ = 1024**2             # a line up to this is read on the event loop; a longer one in a thread
NOT_RUN = ("batch_expired", "batch_cancelled", "revoked_api_key", "expired_api_key", "account_disabled")
_WINDOW = re.compile(r"([1-9][0-9]{0,3})([hd])")
_create_lock = threading.Lock()


def endpoint_name(url: str) -> str:
    """/v1/chat/completions -> chat/completions (the gateway's endpoint names)."""
    return url[len("/v1/"):]


def new_public_id() -> str:
    return "batch_" + secrets.token_hex(16)


def reserve(concurrency: Optional[int]) -> int:
    return max(1, math.ceil((concurrency or 1) * RESERVE_SHARE))


def batch_cap(concurrency: Optional[int]) -> int:
    """How many requests (live and batch) a replica may have in flight for a batch line to start: its concurrency less
    the reserve. 0: batches never run there. A deployment without a concurrency counts as 1 (what its engine runs)."""
    c = concurrency or 1
    return max(0, c - reserve(c))


class Moved(Exception):
    """The batch's state changed in the database since it was read (a cancel and the dispatcher at once)."""


def move(db, row: Batch, to: str, now: datetime) -> None:
    """The batch's next state, and the time it reached it, written only if the row still has the state it was read
    with (Moved otherwise: the caller rolls back and reads it again), so a cancel and the dispatcher never undo each
    other's move. A move the state machine does not have raises ValueError."""
    if to not in MOVES.get(row.status, ()):
        raise ValueError(f"batch {row.public_id}: {row.status} -> {to} is not a move a batch makes")
    done = db.execute(update(Batch).where(Batch.id == row.id, Batch.status == row.status)
                      .values({"status": to, STAMP[to]: now}).execution_options(synchronize_session=False))
    if done.rowcount != 1:
        raise Moved(row.public_id)
    set_committed_value(row, "status", to)
    set_committed_value(row, STAMP[to], now)


def _ts(value: Optional[datetime]) -> Optional[int]:
    return int(as_utc(value).timestamp()) if value is not None else None


# ------------------------------------------------------------------ the API
def batch_out(b: Batch, ids: dict[int, str], live: Optional["Counts"] = None) -> dict:
    """OpenAI's batch object. `ids`: public ids of its files; `live`: the dispatcher's counts while it runs."""
    c = live or Counts(b.completed, b.failed, b.prompt_tokens, b.completion_tokens, b.cached_tokens, b.reasoning_tokens)
    return {"id": b.public_id, "object": "batch", "endpoint": b.endpoint, "model": b.model,
            "errors": {"object": "list", "data": list(b.errors)} if b.errors else None,
            "input_file_id": ids.get(b.input_file_id), "completion_window": b.completion_window, "status": b.status,
            "output_file_id": ids.get(b.output_file_id) if b.output_file_id else None,
            "error_file_id": ids.get(b.error_file_id) if b.error_file_id else None,
            "created_at": _ts(b.created_at), "in_progress_at": _ts(b.in_progress_at), "expires_at": _ts(b.expires_at),
            "finalizing_at": _ts(b.finalizing_at), "completed_at": _ts(b.completed_at), "failed_at": _ts(b.failed_at),
            "expired_at": _ts(b.expired_at), "cancelling_at": _ts(b.cancelling_at),
            "cancelled_at": _ts(b.cancelled_at),
            "request_counts": {"total": b.total, "completed": c.completed, "failed": c.failed},
            "usage": {"input_tokens": c.prompt, "input_tokens_details": {"cached_tokens": c.cached},
                      "output_tokens": c.completion, "output_tokens_details": {"reasoning_tokens": c.reasoning},
                      "total_tokens": c.prompt + c.completion},
            "metadata": b.meta}


def file_ids(db, rows: list[Batch]) -> dict[int, str]:
    want = {i for b in rows for i in (b.input_file_id, b.output_file_id, b.error_file_id) if i}
    if not want:
        return {}
    return dict(db.execute(select(BatchFile.id, BatchFile.public_id).where(BatchFile.id.in_(want))).all())


def _bad(code: str, message: str, param: str) -> GatewayError:
    return GatewayError(400, code, message, param=param)


def window_of(value, max_days: int) -> timedelta:
    """A completion_window: "24h", or longer as <n>h or <n>d, up to the admin's longest."""
    m = _WINDOW.fullmatch(value) if isinstance(value, str) else None
    hours = int(m.group(1)) * (24 if m.group(2) == "d" else 1) if m else 0
    if not 24 <= hours <= max_days * 24:
        raise _bad("invalid_completion_window", f"completion_window must be \"24h\", or a longer window such as "
                                                f"\"48h\" or \"7d\", at most {max_days} days here.", "completion_window")
    return timedelta(hours=hours)


def check_metadata(value) -> Optional[dict]:
    if value is None:
        return None
    if not isinstance(value, dict) or len(value) > META_PAIRS or not all(
            isinstance(k, str) and isinstance(v, str) and len(k) <= META_KEY and len(v) <= META_VALUE
            for k, v in value.items()):
        raise _bad("invalid_metadata", f"metadata: at most {META_PAIRS} pairs of strings, keys up to {META_KEY} "
                                       f"characters and values up to {META_VALUE}.", "metadata")
    return dict(value)


def check_output_expires(value) -> Optional[int]:
    """OpenAI's output_expires_after: the seconds after which the batch's output and error files expire (the server's
    retention still caps it, as for an uploaded file's expires_after). None when not given."""
    if value is None:
        return None
    seconds = value.get("seconds") if isinstance(value, dict) else None
    if not isinstance(value, dict) or value.get("anchor") != "created_at" or not isinstance(seconds, int) \
            or isinstance(seconds, bool) or not batchfiles.EXPIRES_MIN <= seconds <= batchfiles.EXPIRES_MAX:
        raise _bad("invalid_expires_after", "output_expires_after: {\"anchor\": \"created_at\", \"seconds\": 3600 to "
                                            "2592000}.", "output_expires_after")
    return seconds


def _first_model(path: Path) -> str:
    """The model of the file's first request line (the batch's `model` until validation has read every line)."""
    try:
        with open(path, "rb") as f:
            for raw in f:
                if raw.strip():
                    body = json.loads(raw).get("body") or {}
                    model = body.get("model") if isinstance(body, dict) else None
                    return model.strip()[:128] if isinstance(model, str) else ""
    except (OSError, ValueError, AttributeError):
        pass
    return ""


def _create(caller: KeyCaller, ask: dict) -> dict:
    url = ask.get("endpoint")
    if url not in batchfiles.URLS:
        raise _bad("invalid_endpoint", "endpoint must be one of " + ", ".join(batchfiles.URLS) + ".", "endpoint")
    fid = ask.get("input_file_id")
    if not isinstance(fid, str) or not fid:
        raise _bad("invalid_request", "input_file_id: the id of a file you uploaded with purpose=batch.",
                   "input_file_id")
    meta = check_metadata(ask.get("metadata"))
    out_seconds = check_output_expires(ask.get("output_expires_after"))
    db = new_session()
    try:
        conf = batchfiles.load_settings(db)
        window = window_of(ask.get("completion_window"), conf.max_window_days)
        now = utcnow()
        f = db.scalar(select(BatchFile).where(BatchFile.public_id == fid, BatchFile.owner_key_id == caller.key_id,
                                              BatchFile.deleted_at.is_(None), BatchFile.expires_at > now))
        if f is None:
            raise GatewayError(404, "file_not_found", f"No file {fid[:48]!r} for this key. GET /v1/files lists yours.",
                               param="input_file_id")
        if f.purpose != batchfiles.PURPOSE:
            raise _bad("invalid_input_file", f"{fid} is a batch's {f.purpose} file; a batch reads a file uploaded "
                                             "with purpose=batch.", "input_file_id")
        model = _first_model(get_settings().data_dir / f.path)
        # The count and the new row together: two requests cannot both take the last place; 1.8.0 (#196): on two
        # servers either (an extension's lock in this transaction, given back by the commit or the close below).
        with _create_lock, extensions.registry.locked("batch create", db):
            active = db.scalar(select(func.count()).select_from(Batch).where(Batch.key_id == caller.key_id,
                                                                            Batch.status.in_(ACTIVE)))
            if active >= MAX_ACTIVE:
                raise GatewayError(429, "too_many_active_batches",
                                   f"This API key has {active} batches that are not over; at most {MAX_ACTIVE}. "
                                   "Wait for one to end, or cancel one.")
            row = Batch(public_id=new_public_id(), key_id=caller.key_id, user_id=caller.user_id or None,
                        team_id=caller.team_id or None, endpoint=url, model=model, input_file_id=f.id,
                        completion_window=ask["completion_window"], status="validating", created_at=now,
                        expires_at=now + window, total=f.lines, completed=0, failed=0, prompt_tokens=0,
                        completion_tokens=0, cached_tokens=0, reasoning_tokens=0, errors=None, meta=meta,
                        woken=False, output_expires_seconds=out_seconds)
            why = extensions.registry.batch_refused(db, caller, row)
            if why is not None:
                raise GatewayError(*why)
            db.add(row)
            db.commit()
        return batch_out(row, {f.id: f.public_id})
    finally:
        db.close()


async def create(request: Request, caller: KeyCaller) -> dict:
    """POST /v1/batches."""
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > BODY_MAX:
            raise GatewayError(413, "request_too_large", "A batch request is a small JSON object.")
    try:
        ask = json.loads(raw or b"null")
    except (ValueError, UnicodeDecodeError):
        raise GatewayError(400, "invalid_json", "The request body is not valid JSON.") from None
    if not isinstance(ask, dict):
        raise GatewayError(400, "invalid_request", "The request body must be a JSON object.")
    out = await run_in_threadpool(_create, caller, ask)
    dispatcher.poke(sync=True)
    return out


def _not_found(public_id: str) -> GatewayError:
    return GatewayError(404, "batch_not_found", f"No batch {public_id[:48]!r} for this key. GET /v1/batches lists "
                                                "yours.", param="batch_id")


def _own(db, caller: KeyCaller, public_id: str) -> Batch:
    row = db.scalar(select(Batch).where(Batch.public_id == public_id, Batch.key_id == caller.key_id))
    if row is None:
        raise _not_found(public_id)
    return row


def _retrieve(caller: KeyCaller, public_id: str) -> dict:
    db = new_session()
    try:
        row = _own(db, caller, public_id)
        return batch_out(row, file_ids(db, [row]), dispatcher.counts(row.id))
    finally:
        db.close()


async def retrieve(public_id: str, caller: KeyCaller) -> dict:
    return await run_in_threadpool(_retrieve, caller, public_id)


def _list(caller: KeyCaller, limit: int, after: Optional[str]) -> dict:
    db = new_session()
    try:
        q = select(Batch).where(Batch.key_id == caller.key_id)
        if after:
            cursor = db.scalar(select(Batch.id).where(Batch.public_id == after, Batch.key_id == caller.key_id))
            if cursor is None:
                raise GatewayError(400, "invalid_request", "after: not one of your batches.", param="after")
            q = q.where(Batch.id < cursor)
        rows = db.scalars(q.order_by(Batch.id.desc()).limit(limit + 1)).all()
        ids = file_ids(db, rows[:limit])
        data = [batch_out(b, ids, dispatcher.counts(b.id)) for b in rows[:limit]]
    finally:
        db.close()
    return {"object": "list", "data": data, "first_id": data[0]["id"] if data else None,
            "last_id": data[-1]["id"] if data else None, "has_more": len(rows) > limit}


async def listing(caller: KeyCaller, limit: Optional[str], after: Optional[str]) -> dict:
    try:
        n = int(limit) if limit not in (None, "") else LIST_DEFAULT
    except ValueError:
        n = -1
    if not 1 <= n <= LIST_MAX:
        raise GatewayError(400, "invalid_request", f"limit: 1 to {LIST_MAX}.", param="limit")
    return await run_in_threadpool(_list, caller, n, after or None)


def cancel_found(db, find: Callable[[], Batch]) -> Batch:
    """Move the batch `find` loads (it raises when there is none) to `cancelling`, and return it; a batch that is
    over (or finalizing) is 409 `batch_not_cancellable`, one already cancelling is returned as it is. The caller
    commits nothing more and pokes the dispatcher. /v1/batches/{id}/cancel and the console's cancel share it."""
    while True:
        row = find()
        if row.status not in ("validating", "in_progress"):
            break
        try:
            move(db, row, "cancelling", utcnow())
            db.commit()
            break
        except Moved:   # the dispatcher moved it meanwhile: look again
            db.rollback()
    if row.status != "cancelling":
        raise GatewayError(409, "batch_not_cancellable", f"The batch is {row.status}; only a batch that is "
                                                         "validating or in progress can be cancelled.")
    return row


def _cancel(caller: KeyCaller, public_id: str) -> dict:
    db = new_session()
    try:
        row = cancel_found(db, lambda: _own(db, caller, public_id))
        return batch_out(row, file_ids(db, [row]), dispatcher.counts(row.id))
    finally:
        db.close()


async def cancel(public_id: str, caller: KeyCaller) -> dict:
    """POST /v1/batches/{id}/cancel: no new line starts; lines in flight finish; then `cancelled`."""
    out = await run_in_threadpool(_cancel, caller, public_id)
    dispatcher.poke(sync=True)
    return out


# ------------------------------------------------------------------ reading an input file
@dataclass
class Entry:
    n: int             # the line number, from 1
    offset: int
    length: int
    custom_id: str


def _problem(problems: list, n: Optional[int], code: str, message: str, param: Optional[str] = None) -> None:
    if len(problems) < MAX_ERRORS:
        problems.append({"code": code, "message": message, "param": param, "line": n})


def _text_only(url: str, body: dict) -> bool:
    if url == "/v1/embeddings":
        x = body.get("input")
        if isinstance(x, str):
            return True
        return isinstance(x, list) and all(isinstance(i, (str, int)) or (isinstance(i, list) and all(
            isinstance(t, int) for t in i)) for i in x)
    if url == "/v1/chat/completions":
        for m in body.get("messages") or []:
            content = m.get("content") if isinstance(m, dict) else None
            if isinstance(content, list) and any(not isinstance(p, dict) or p.get("type") != "text" for p in content):
                return False
    return True


def read_input(path: Path, url: str) -> tuple[list[Entry], set[str], list[dict]]:
    """Every request line of an input file (where it is, its custom_id), the models the lines name, and the first
    problems a batch for `url` would have with them."""
    entries: list[Entry] = []
    models: set[str] = set()
    problems: list[dict] = []
    offset, n = 0, 0
    with open(path, "rb") as f:
        for raw in f:
            n += 1
            here, offset = offset, offset + len(raw)
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw)
                body, cid = obj["body"], obj["custom_id"]
                if not isinstance(body, dict):
                    raise TypeError
            except (ValueError, KeyError, TypeError):
                _problem(problems, n, "invalid_json_line", "not a request line.")
                continue
            if obj.get("url") != url:
                _problem(problems, n, "invalid_url", f"url must be {url}, the batch's endpoint.", "url")
            model = body.get("model")
            if not isinstance(model, str) or not model.strip():
                _problem(problems, n, "missing_model", "body.model: the model to call.", "body.model")
            else:
                if models and model.strip() not in models:
                    _problem(problems, n, "mismatched_model", "every line of a batch calls the same model.",
                             "body.model")
                models.add(model.strip())
            if body.get("stream") is True:
                _problem(problems, n, "stream_not_supported", "a batch line is answered whole: leave stream out.",
                         "body.stream")
            if not _text_only(url, body):
                _problem(problems, n, "media_not_supported", "batch lines carry text only (no images, audio or "
                                                             "files).", "body")
            entries.append(Entry(n, here, len(raw), cid))
    return entries, models, problems


def _cut_torn(path: Path) -> None:
    """A line cut off when the server stopped mid-write is dropped (its request runs again)."""
    try:
        data_end = path.stat().st_size
    except FileNotFoundError:
        return
    if not data_end:
        return
    with open(path, "rb+") as f:
        f.seek(data_end - 1)
        if f.read(1) == b"\n":
            return
        keep, pos = 0, data_end
        while pos > 0:
            step = min(65536, pos)
            pos -= step
            f.seek(pos)
            chunk = f.read(step)
            i = chunk.rfind(b"\n")
            if i >= 0:
                keep = pos + i + 1
                break
        f.truncate(keep)


# ------------------------------------------------------------------ a running batch
@dataclass
class Counts:
    completed: int = 0
    failed: int = 0
    prompt: int = 0
    completion: int = 0
    cached: int = 0
    reasoning: int = 0


@dataclass
class Candidate:
    """What `batch_order` sees of a batch with lines waiting (forgeyard/extensions.py)."""
    id: int
    public_id: str
    key_id: int
    user_id: Optional[int]
    team_id: Optional[int]
    model: str
    created_at: datetime
    pending: int


@dataclass
class Run:
    id: int
    public_id: str
    key_id: int
    user_id: Optional[int]
    team_id: Optional[int]
    url: str
    model: str
    created_at: datetime
    expires_at: datetime
    input_fd: int
    out_path: Path
    err_path: Path
    pending: deque
    counts: Counts = field(default_factory=Counts)
    out_lines: int = 0
    err_lines: int = 0
    inflight: int = 0
    caller: Optional[KeyCaller] = None
    route: Optional[Route] = None
    held: set = field(default_factory=set)       # deployments a hook holds it off
    skip: set = field(default_factory=set)       # replicas that did not take a line since the last sync
    paused_until: float = 0.0                    # monotonic: a quota refused it
    stop: Optional[tuple[str, str]] = None       # (final status, the code of lines that never ran)
    finishing: bool = False
    dirty: bool = False
    flushed: float = 0.0
    woken: bool = False                          # it woke its deployment once (the row's `woken`)
    woke_at: Optional[datetime] = None           # when it last woke one here (None: not since this server started)
    first_line: Optional[float] = None           # monotonic: its first line started here (the rate's start)
    finished: deque = field(default_factory=deque)   # monotonic: when its lines finished, the last RATE_SECONDS
    _out_fd: Optional[int] = None
    _err_fd: Optional[int] = None

    @property
    def endpoint(self) -> str:
        return endpoint_name(self.url)

    def candidate(self) -> Candidate:
        return Candidate(self.id, self.public_id, self.key_id, self.user_id, self.team_id, self.model,
                         self.created_at, len(self.pending))

    def _append(self, which: str, obj: dict) -> None:
        line = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        attr, path = ("_out_fd", self.out_path) if which == "out" else ("_err_fd", self.err_path)
        fd = getattr(self, attr)
        if fd is None:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_CLOEXEC, 0o600)
            setattr(self, attr, fd)
        view = memoryview(line)
        while view:
            view = view[os.write(fd, view):]
        if which == "out":
            self.out_lines += 1
        else:
            self.err_lines += 1
        self.dirty = True

    def ran(self, now: float) -> None:
        """A line of it finished here (answered or failed): the rate counts it."""
        self.finished.append(now)
        while self.finished and self.finished[0] < now - RATE_SECONDS:
            self.finished.popleft()

    def answered(self, cid: str, rid: str, status: int, body) -> None:
        self._append("out", {"id": "batch_req_" + secrets.token_hex(16), "custom_id": cid,
                             "response": {"status_code": status, "request_id": rid, "body": body}, "error": None})

    def errored(self, cid: str, code: str, message: str) -> None:
        self._append("err", {"id": "batch_req_" + secrets.token_hex(16), "custom_id": cid, "response": None,
                             "error": {"code": code, "message": message}})

    def sync_files(self) -> None:
        for fd in (self._out_fd, self._err_fd):
            if fd is not None:
                os.fsync(fd)

    def close(self) -> None:
        for attr in ("_out_fd", "_err_fd", "input_fd"):
            fd = getattr(self, attr)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, attr, None)


def _paths(public_id: str) -> tuple[Path, Path]:
    where = batchfiles.ensure_folder()
    return where / f"{public_id}.output.jsonl", where / f"{public_id}.errors.jsonl"


def _done(path: Path, counts: Counts, output: bool) -> tuple[set[str], int]:
    """The custom_ids an output or error file has a result for, adding what they say to `counts`."""
    done: set[str] = set()
    lines = 0
    if not path.exists():
        return done, 0
    _cut_torn(path)
    with open(path, "rb") as f:
        for raw in f:
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            lines += 1
            done.add(obj.get("custom_id"))
            if output:
                resp = obj.get("response") or {}
                ok = 200 <= int(resp.get("status_code") or 0) < 300
                counts.completed += ok
                counts.failed += not ok
                body = resp.get("body")
                u = quirks.read_usage(body.get("usage") if isinstance(body, dict) else None)
                counts.prompt += u.prompt
                counts.completion += u.completion
                counts.cached += u.cached
                counts.reasoning += u.reasoning
            elif (obj.get("error") or {}).get("code") not in NOT_RUN:
                counts.failed += 1
    return done, lines


def _open_run(row: Batch, path: Path, entries: list[Entry], resume: bool) -> Run:
    out_path, err_path = _paths(row.public_id)
    run = Run(id=row.id, public_id=row.public_id, key_id=row.key_id, user_id=row.user_id, team_id=row.team_id,
              url=row.endpoint, model=row.model, created_at=as_utc(row.created_at), expires_at=as_utc(row.expires_at),
              input_fd=os.open(path, os.O_RDONLY | os.O_CLOEXEC), out_path=out_path, err_path=err_path,
              pending=deque(), woken=bool(row.woken))
    done: set[str] = set()
    if resume:
        d1, run.out_lines = _done(out_path, run.counts, True)
        d2, run.err_lines = _done(err_path, run.counts, False)
        done = d1 | d2
    else:
        for p in (out_path, err_path):
            p.unlink(missing_ok=True)
    run.pending.extend(e for e in entries if e.custom_id not in done)
    run.flushed = time.monotonic()
    return run


# ------------------------------------------------------------------ the dispatcher
class Dispatcher:
    """Batches in progress, and the lines they start on spare slots (see the module's docstring)."""

    def __init__(self):
        self.runs: dict[int, Run] = {}
        self.tasks: set[asyncio.Task] = set()
        self.slots: dict[int, int] = {}              # batch lines in flight per deployment id
        self.names: dict[int, str] = {}              # deployment id -> name (/metrics)
        self._event: Optional[asyncio.Event] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._sync_due = True
        self._next_sync = 0.0
        self.rounds = 0                              # rounds done (a test waits for some to pass)
        self._routes: dict = {}
        self.run_window: Optional[dict] = None       # the admin's run window (None: any time), read at each sync
        self.shares: dict[int, Share] = {}           # deployment id -> its batch share while halved
        self.groups: dict[int, object] = {}          # deployment id -> its LocalGroup, as of the last sync
        self._seen: dict[str, int] = {}              # fair line -> its `waits` when last looked at
        self.last_key: Optional[int] = None          # the key that started the last line (round-robin)

    def reset(self) -> None:
        for run in self.runs.values():
            run.close()
        self.__init__()

    # -------------------------------------------------------------- from other threads
    def poke(self, sync: bool = False) -> None:
        """Look for spare slots now (`sync`: read the batches again first). From any thread."""
        if sync:
            self._sync_due = True
        loop, event = self._loop, self._event
        if loop is None or event is None:
            return
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:   # the loop is closed
            pass

    def slot_freed(self, uid: str) -> None:
        self.poke()

    def counts(self, batch_id: int) -> Optional[Counts]:
        run = self.runs.get(batch_id)
        return replace(run.counts) if run is not None else None

    def progress(self, batch_id: int) -> Optional[dict]:
        """A running batch's rate and estimated end (part 4's console reads it; not in OpenAI's batch object), or None
        when this dispatcher does not run it."""
        run = self.runs.get(batch_id)
        if run is None:
            return None
        return estimate(list(run.finished), run.first_line, time.monotonic(), len(run.pending) + run.inflight,
                        time.time())

    def in_flight(self) -> dict[str, int]:
        """Batch lines in flight per deployment name (/metrics)."""
        return {self.names.get(d, str(d)): n for d, n in self.slots.items()}

    # -------------------------------------------------------------- the loop
    async def run_forever(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._event = event = asyncio.Event()
        balancer.listen(self.slot_freed)
        try:
            while True:
                try:
                    if extensions.registry.is_leader("batches"):   # 1.8.0 (#196): one dispatcher of several servers
                        await self.round()
                    else:
                        self._sync_due = True   # leading again: the batches are read from the database first
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("The batch dispatcher failed a round; trying again")
                    self._sync_due = True
                try:
                    await asyncio.wait_for(event.wait(), TICK_SECONDS)
                except asyncio.TimeoutError:
                    pass
                event.clear()
        finally:
            for t in list(self.tasks):
                t.cancel()
            for t in list(self.tasks):
                try:
                    await t
                except BaseException:
                    pass
            balancer.unlisten(self.slot_freed)
            self.reset()   # a line in flight has no result: it runs again after the start (at least once)

    async def round(self) -> None:
        self.rounds += 1
        now = time.monotonic()
        if self._sync_due or now >= self._next_sync:
            self._sync_due = False
            self._next_sync = now + SYNC_SECONDS
            await self.sync()
        self.dispatch()
        for run in [r for r in self.runs.values() if not r.finishing and r.inflight == 0
                    and (r.stop is not None or not r.pending)]:
            run.finishing = True
            try:
                await asyncio.to_thread(self._finish, run)
            except Exception:
                run.finishing = False
                raise
            self.runs.pop(run.id, None)

    # -------------------------------------------------------------- reading the database (a worker thread)
    async def sync(self) -> None:
        known = {r.id: (r.key_id, r.model, r.url, r.stop) for r in self.runs.values()}
        flush = {r.id: (replace(r.counts), r) for r in self.runs.values()
                 if r.dirty and time.monotonic() - r.flushed >= FLUSH_SECONDS}
        for _, r in flush.values():
            r.dirty = False
        found = await asyncio.to_thread(self._read, known, {i: c for i, (c, _) in flush.items()})
        for _, r in flush.values():
            r.flushed = time.monotonic()
        self.run_window = found.run_window
        for run in found.new:
            self.runs[run.id] = run
        for bid, look in found.looks.items():
            run = self.runs.get(bid)
            if run is None:
                continue
            run.skip.clear()
            if look.caller is not None:
                run.caller = look.caller
            if look.stop is not None and run.stop is None:
                run.stop = look.stop
            if look.route_error is not None and run.stop is None:
                code, message = look.route_error
                while run.pending:   # the model is gone for this key: its lines fail, the batch completes
                    entry = run.pending.popleft()
                    run.errored(entry.custom_id, code, message)
                    run.counts.failed += 1
                    metrics.batch_lines("failed")
            run.route = look.route
            run.held = look.held
            for tier in (look.route.tiers if look.route else []):
                for g in tier.locals:
                    self.names[g.deployment_id] = g.name
                    self.groups[g.deployment_id] = g

    def _read(self, known: dict, flush: dict) -> "Found":
        """New, cancelled and expired batches, keys, routes and holds; counts written."""
        now = utcnow()
        found = Found()
        db = new_session()
        try:
            for bid, c in flush.items():
                row = db.get(Batch, bid)
                if row is not None:
                    _write_counts(row, c)
            db.commit()
            found.run_window = batchfiles.load_settings(db).run_window
            ids = db.scalars(select(Batch.id).where(Batch.status.in_(ACTIVE)).order_by(Batch.id)).all()
            self._routes = {}   # a model's route, loaded once per read
            for bid in ids:
                run = None
                try:
                    row = db.get(Batch, bid, populate_existing=True)
                    if row is None or row.status not in ACTIVE:
                        continue
                    if bid not in known:
                        run = self._start(db, row, now)
                        db.commit()
                        if run is None:
                            continue
                    look = self._look(db, row, now)
                    db.commit()
                except Moved:
                    # A cancel came in at the same time: this batch is read again next round.
                    db.rollback()
                    if run is not None:
                        run.close()
                    self._sync_due = True
                    continue
                if run is not None:
                    found.new.append(run)
                found.looks[bid] = look
        finally:
            db.close()
        return found

    def _start(self, db, row: Batch, now: datetime) -> Optional[Run]:
        """A batch this dispatcher does not run yet: validated (new), or opened again (after a start)."""
        f = db.get(BatchFile, row.input_file_id)
        path = get_settings().data_dir / f.path if f is not None else None
        if row.status == "cancelling" and row.in_progress_at is None:
            move(db, row, "cancelled", now)   # cancelled while it was validating: no line ran
            return None
        if path is None or not path.is_file():
            # The input is gone (deleted, or expired, while the server was stopped): nothing more can run.
            _add_error(row, "file_not_found", "The input file was deleted before the batch could read it.",
                       "input_file_id")
            if row.status == "validating":
                move(db, row, "failed", now)
                return None
            run = _open_empty(row)
            return run
        if row.status != "validating":
            entries, _, _ = read_input(path, row.endpoint)
            run = _open_run(row, path, entries, resume=True)
            if row.status == "cancelling":
                run.stop = ("cancelled", "batch_cancelled")
            log.info("Batch %s opened again after a start: %d lines to run", row.public_id, len(run.pending))
            return run
        entries, models, problems = read_input(path, row.endpoint)
        if not problems and models:
            model = next(iter(models))
            row.model = model[:128]
            try:
                caller = caller_of_key(db, row.key_id, now=now)
                route = check_access(caller, load_route(db, model), model, endpoint_name(row.endpoint))
                if not any(t.locals for t in route.tiers):
                    _problem(problems, None, "no_local_target", f"{model!r} is served here only by providers; batch "
                                                                "lines run on this server's deployments only.",
                             "body.model")
                elif not any(batch_cap(g.concurrency) >= 1 for t in route.tiers for g in t.locals):
                    _problem(problems, None, "no_batch_slots",
                             f"{model!r} is served here only by deployments that answer one request at a time, and "
                             "the reserve keeps that slot for live requests: no batch line would ever start.",
                             "body.model")
            except GatewayError as e:
                _problem(problems, None, e.code, e.message, "body.model")
        if not entries:
            _problem(problems, None, "empty_file", "The input file holds no request.", "input_file_id")
        if problems:
            row.errors = problems
            move(db, row, "failed", now)
            return None
        row.total = len(entries)
        move(db, row, "in_progress", now)
        return _open_run(row, path, entries, resume=False)

    def _look(self, db, row: Batch, now: datetime) -> "Look":
        look = Look()
        if row.status == "cancelling":
            look.stop = ("cancelled", "batch_cancelled")
        elif as_utc(row.expires_at) <= now:
            look.stop = ("expired", "batch_expired")
        try:
            look.caller = replace(caller_of_key(db, row.key_id, now=now), source="batch")
        except GatewayError as e:
            # The key was revoked, expired or its person disabled: the batch stops at once, as its requests would.
            if look.stop is None:
                _add_error(row, e.code, f"The batch was cancelled: {e.message}", None)
                if row.status in ("validating", "in_progress"):
                    move(db, row, "cancelling", now)
                look.stop = ("cancelled", e.code)
            return look
        try:
            if row.model not in self._routes:
                self._routes[row.model] = load_route(db, row.model)
            look.route = check_access(look.caller, self._routes[row.model], row.model, endpoint_name(row.endpoint))
        except GatewayError as e:
            look.route_error = (e.code, e.message)
            return look
        if extensions.registry.batch_holds:
            for tier in look.route.tiers:
                for g in tier.locals:
                    d = db.get(Deployment, g.deployment_id)
                    if d is not None and extensions.registry.batch_held(db, row, d, now):
                        look.held.add(g.deployment_id)
        return look

    # -------------------------------------------------------------- finishing (a worker thread)
    def _finish(self, run: Run) -> None:
        status, code = run.stop or ("completed", "")
        message = {"batch_expired": "The batch's completion window ended before this line ran.",
                   "batch_cancelled": "The batch was cancelled before this line ran."}.get(
            code, "The batch was stopped before this line ran.")
        never = len(run.pending)
        while run.pending:
            run.errored(run.pending.popleft().custom_id, code, message)
        if never:
            metrics.batch_lines("expired" if status == "expired" else "cancelled", never)
        run.sync_files()
        run.close()
        while True:
            try:
                self._close(run, status)
                return
            except Moved:   # a cancel came in at the same time: decide again with the state it left
                continue

    def _close(self, run: Run, status: str) -> None:
        now = utcnow()
        db = new_session()
        try:
            row = db.get(Batch, run.id)
            if row is None:
                return
            if row.status == "cancelling":
                status = "cancelled"   # a cancel that came in meanwhile wins (its lines are all written)
            elif row.status == "finalizing":
                status = "completed"   # every line had run before the server stopped
            if status == "completed" and row.status == "in_progress":
                move(db, row, "finalizing", now)
                db.commit()
            conf = batchfiles.load_settings(db)
            for path, lines, attr, name in ((run.out_path, run.out_lines, "output_file_id", "output"),
                                            (run.err_path, run.err_lines, "error_file_id", "errors")):
                if lines and getattr(row, attr) is None:
                    f = _file_row(row, path, lines, name, now, conf)
                    db.add(f)
                    db.flush()
                    setattr(row, attr, f.id)
            _write_counts(row, run.counts)
            if status == "cancelled" and row.status == "in_progress":
                move(db, row, "cancelling", now)   # stopped by the server (the key was revoked)
            move(db, row, status, now)
            db.commit()
            log.info("Batch %s %s: %d completed, %d failed", row.public_id, row.status, row.completed, row.failed)
        except Moved:
            db.rollback()
            raise
        finally:
            db.close()

    # -------------------------------------------------------------- starting lines (the event loop)
    def dispatch(self) -> None:
        now = time.monotonic()
        self._back_off(now)
        if not batchfiles.window_open(self.run_window, utcnow()):
            return   # outside the admin's run window: lines in flight finish, no new one starts
        ready = [r for r in self.runs.values() if r.stop is None and not r.finishing and r.pending
                 and r.route is not None and r.caller is not None and r.paused_until <= now]
        if not ready:
            return
        by_id: dict[int, Run] = {}
        cands = []
        for r in ready:
            c = r.candidate()
            by_id[id(c)] = r
            cands.append(c)
        runs: list[Run] = []
        for c in extensions.registry.batch_ordered(cands):
            run = by_id[id(c)]
            why = extensions.registry.gateway_refused(run.caller, run.route)
            if why is not None:
                # A quota (an extension's gateway check) refused it: the batch waits, its lines are not failed.
                run.paused_until = now + PAUSE_SECONDS
                log.info("Batch %s paused for %g s: %s (%s)", run.public_id, PAUSE_SECONDS, why[1], why[2])
                continue
            self._wake_once(run)
            runs.append(run)
        # Keys take turns, one line each (round-robin, from the key after the last one served); within a key, its
        # batches in batch_order's order (oldest first). A key whose batches can start nothing leaves the round.
        keys = list(dict.fromkeys(r.key_id for r in runs))
        if self.last_key in keys:
            i = keys.index(self.last_key) + 1
            keys = keys[i:] + keys[:i]
        while keys:
            for k in list(keys):
                if any(self._one(r) for r in runs if r.key_id == k and r.pending):
                    self.last_key = k
                else:
                    keys.remove(k)

    def _one(self, run: Run) -> bool:
        """Start one line of `run` on a spare slot (rules 1 to 3, the deployment's batch share); whether it did."""
        route = run.route
        for tier in route.tiers:
            key = f"{route.served_name}#{tier.index}"
            if waking.lengths().get(key):
                continue   # a live request waits for the model to wake
            line = waiting.line(key)
            for g in tier.locals:
                if g.deployment_id in run.held:
                    continue
                cap = batch_cap(g.concurrency)
                if cap < 1 or self.slots.get(g.deployment_id, 0) >= self.share(g):
                    continue
                for t in balancer.order(f"batch:{key}", [t for t in g.replicas if t.uid not in run.skip]):
                    if line.if_empty(lambda uid=t.uid: balancer.try_acquire(uid, cap, batch=True)):
                        self._start_line(run, run.pending.popleft(), g, t, tier.index)
                        return True
        return False

    # -------------------------------------------------------------- the batch share of a deployment
    def full_share(self, g) -> int:
        """Batch lines the deployment may have in flight with no live request waiting: what the reserve leaves on its
        ready replicas, and at most its `batch_max_inflight`."""
        n = batch_cap(g.concurrency) * len(g.replicas)
        return n if g.batch_max is None else min(n, g.batch_max)

    def share(self, g) -> int:
        """Batch lines the deployment may have in flight now: its full share, or less while it is halved."""
        full = self.full_share(g)
        s = self.shares.get(g.deployment_id)
        return full if s is None else min(full, s.limit)

    def _back_off(self, now: float) -> None:
        """A live request that had to wait on a tier (in the gateway's fair line, or sent to a replica with no free
        slot) halves the batch share of the tier's deployments, at most once per RECOVER_SECONDS while live requests
        keep waiting; each RECOVER_SECONDS without a live wait gives one slot back, up to the full share."""
        tiers: dict[str, set] = {}
        for run in self.runs.values():
            for tier in (run.route.tiers if run.route is not None else []):
                tiers.setdefault(f"{run.route.served_name}#{tier.index}", set()).update(
                    g.deployment_id for g in tier.locals)
        for key, deps in tiers.items():
            ln = waiting.line(key)
            waits, before = ln.waits, self._seen.get(key)
            self._seen[key] = waits
            if not len(ln) and (before is None or waits == before):
                continue
            for dep in deps:
                g = self.groups.get(dep)
                s = self.shares.get(dep)
                if s is None:
                    if g is not None:
                        self.shares[dep] = Share(self.full_share(g) // 2, now, now)
                elif now - s.changed >= RECOVER_SECONDS:
                    s.limit, s.changed, s.waited = s.limit // 2, now, now
                else:
                    s.waited = now
        for dep, s in list(self.shares.items()):
            g = self.groups.get(dep)
            if g is None:
                del self.shares[dep]
                continue
            if now - max(s.changed, s.waited) >= RECOVER_SECONDS:
                s.limit, s.changed = s.limit + 1, now
                if s.limit >= self.full_share(g):
                    del self.shares[dep]

    # -------------------------------------------------------------- waking an asleep deployment
    def _wake_once(self, run: Run) -> None:
        """A batch with lines to start whose route has no ready replica it may use, and an asleep deployment it may
        use, wakes that deployment's tier, the way a live request does: once at its start (its `woken`), and once in
        each opening of the run window (1.6.6, decided on #192): not again when it last woke in the current one."""
        now = utcnow()
        opened = batchfiles.window_opened(self.run_window, now)
        if run.woken and (opened is None or (run.woke_at is not None and run.woke_at >= opened)):
            return
        usable = [[g for g in tier.locals if g.deployment_id not in run.held and batch_cap(g.concurrency) >= 1
                   and g.batch_max != 0] for tier in run.route.tiers]
        if any(g.replicas for groups in usable for g in groups):
            return
        asleep = next(([g for g in groups if g.asleep] for groups in usable if any(g.asleep for g in groups)), [])
        if not asleep:
            return
        run.woken, run.woke_at = True, now
        task = asyncio.ensure_future(self._wake(run, asleep))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _wake(self, run: Run, groups: list) -> None:
        try:
            await asyncio.to_thread(_mark_woken, run.id)
            log.info("Batch %s wakes %s", run.public_id, ", ".join(g.name for g in groups))
            await waking.ask(groups, f"batch {run.public_id}")
        except Exception:
            log.exception("Batch %s could not wake its deployment", run.public_id)

    def _start_line(self, run: Run, entry: Entry, g, t, tier: int) -> None:
        if run.first_line is None:
            run.first_line = time.monotonic()
        run.inflight += 1
        self.slots[g.deployment_id] = self.slots.get(g.deployment_id, 0) + 1
        task = asyncio.ensure_future(self._line(run, entry, g, t, tier))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _line(self, run: Run, entry: Entry, g, t, tier: int) -> None:
        from forgeyard.gateway.proxy import record

        started = time.monotonic()
        using = idle.begin([g.deployment_id])
        try:
            raw = os.pread(run.input_fd, entry.length, entry.offset) if entry.length <= INLINE_READ else \
                await asyncio.to_thread(os.pread, run.input_fd, entry.length, entry.offset)
            body = json.loads(raw)["body"]
            data, _ = upstream_body(Parsed(model=run.model, obj=body), run.endpoint, g.upstream_model)
            headers = {"Content-Type": "application/json", "Accept": "application/json",
                       "Accept-Encoding": "identity", "User-Agent": "forgeyard-gateway"}
            if t.secret:
                headers["Authorization"] = f"Bearer {t.secret}"
            http = client()
            path = UPSTREAM_PATHS.get(run.endpoint, f"/v1/{run.endpoint}")
            req = http.build_request("POST", f"{t.url}{path}", content=data, headers=headers, extensions=t.ext)
            rid = requestlog.new_id()
            failure: Optional[tuple[int, str, str]] = None
            response = None
            try:
                response = await http.send(req)
            except RETRYABLE:
                failure = (0, "", "")
            except httpx.TimeoutException:
                failure = (504, "upstream_timeout", f"The replica did not answer within "
                                                    f"{get_settings().gateway_read_timeout:g} s.")
            except httpx.HTTPError as e:
                failure = (502, "upstream_error", f"The request to the replica failed ({type(e).__name__}); it was "
                                                  "not sent again, since the replica may have run it.")
            if (failure is not None and failure[0] == 0) or (response is not None and not_taken(response)):
                # It provably never reached an engine: back in line, and that replica is skipped until the next sync.
                balancer.failed(t.uid)
                run.skip.add(t.uid)
                run.pending.appendleft(entry)
                return
            if response is not None and response.status_code in (401, 403):
                failure = (502, "replica_refused_key", "The replica refused the gateway's internal key. Stop and "
                                                       "start the deployment to give it a new one.")
            common = dict(target="local", endpoint=run.endpoint, node_id=t.node_id, replica_id=t.replica_id, tier=tier,
                          batch_id=run.id, request_id=rid)
            if failure is not None:
                status, code, message = failure
                run.errored(entry.custom_id, code, message)
                run.ran(time.monotonic())
                run.counts.failed += 1
                metrics.batch_lines("failed")
                record(run.caller, run.model, g.deployment_id, status, started, error_code=code, **common)
                return
            status = response.status_code
            try:
                answer = response.json()
            except ValueError:
                answer = response.text
            u = quirks.read_usage(answer.get("usage") if status == 200 and isinstance(answer, dict) else None)
            run.answered(entry.custom_id, rid, status, answer)
            run.ran(time.monotonic())
            ok = 200 <= status < 300
            run.counts.completed += ok
            run.counts.failed += not ok
            for name, n in (("prompt", u.prompt), ("completion", u.completion), ("cached", u.cached),
                            ("reasoning", u.reasoning)):
                setattr(run.counts, name, getattr(run.counts, name) + n)
            metrics.batch_lines("completed" if ok else "failed")
            record(run.caller, run.model, g.deployment_id, status, started, u.prompt, u.completion, cached=u.cached,
                   reasoning=u.reasoning, **common)
        finally:
            balancer.release(t.uid, batch=True)
            idle.end(using, used=True)
            run.inflight -= 1
            self.slots[g.deployment_id] = max(0, self.slots.get(g.deployment_id, 0) - 1)
            self.poke()


@dataclass
class Look:
    caller: Optional[KeyCaller] = None
    route: Optional[Route] = None
    route_error: Optional[tuple[str, str]] = None
    held: set = field(default_factory=set)
    stop: Optional[tuple[str, str]] = None


@dataclass
class Found:
    new: list = field(default_factory=list)
    looks: dict = field(default_factory=dict)
    run_window: Optional[dict] = None


@dataclass
class Share:
    """A deployment's batch share while live requests made it back off (`Dispatcher._back_off`)."""
    limit: int           # batch lines in flight at most
    changed: float       # monotonic: last halved, or given a slot back
    waited: float        # monotonic: a live request last waited


def estimate(finished: list, since: Optional[float], now: float, left: int, wall: float) -> dict:
    """A batch's rate (lines finished per minute over the last RATE_SECONDS, or since its first line here when that is
    shorter) and when it would end at that rate (unix seconds; None while nothing finished lately)."""
    recent = sum(1 for t in finished if t >= now - RATE_SECONDS)
    span = min(RATE_SECONDS, now - since) if since is not None else 0.0
    rate = recent * 60.0 / span if span > 0 and recent else 0.0
    return {"lines_per_minute": round(rate, 2),
            "estimated_end_at": int(wall + left * 60.0 / rate) if rate > 0 else None}


def _mark_woken(batch_id: int) -> None:
    db = new_session()
    try:
        db.execute(update(Batch).where(Batch.id == batch_id).values(woken=True)
                   .execution_options(synchronize_session=False))
        db.commit()
    finally:
        db.close()


def _open_empty(row: Batch) -> Run:
    """A batch whose input is gone: what it finished stays, nothing more runs."""
    out_path, err_path = _paths(row.public_id)
    run = Run(id=row.id, public_id=row.public_id, key_id=row.key_id, user_id=row.user_id, team_id=row.team_id,
              url=row.endpoint, model=row.model, created_at=as_utc(row.created_at), expires_at=as_utc(row.expires_at),
              input_fd=os.open(os.devnull, os.O_RDONLY), out_path=out_path, err_path=err_path, pending=deque())
    _, run.out_lines = _done(out_path, run.counts, True)
    _, run.err_lines = _done(err_path, run.counts, False)
    if row.status == "cancelling":
        run.stop = ("cancelled", "batch_cancelled")
    return run


def _add_error(row: Batch, code: str, message: str, param: Optional[str]) -> None:
    errors = list(row.errors or [])
    if len(errors) < MAX_ERRORS:
        errors.append({"code": code, "message": message, "param": param, "line": None})
    row.errors = errors


def _write_counts(row: Batch, c: Counts) -> None:
    row.completed, row.failed = c.completed, c.failed
    row.prompt_tokens, row.completion_tokens = c.prompt, c.completion
    row.cached_tokens, row.reasoning_tokens = c.cached, c.reasoning


def _file_row(row: Batch, path: Path, lines: int, name: str, now: datetime, conf) -> BatchFile:
    sha = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        while chunk := f.read(1024**2):
            sha.update(chunk)
            size += len(chunk)
    return BatchFile(public_id=batchfiles.new_public_id(), owner_key_id=row.key_id, user_id=row.user_id,
                     team_id=row.team_id, purpose=batchfiles.OUTPUT_PURPOSE, filename=f"{row.public_id}_{name}.jsonl",
                     bytes=size, lines=lines, sha256=sha.hexdigest(), path=f"{batchfiles.DIR}/{path.name}",
                     created_at=now, expires_at=now + _output_keep(row, conf))


def _output_keep(row: Batch, conf) -> timedelta:
    """How long an output or error file is kept: the server's retention, or the batch's output_expires_after when
    shorter."""
    keep = timedelta(days=conf.retention_days)
    if row.output_expires_seconds:
        keep = min(keep, timedelta(seconds=row.output_expires_seconds))
    return keep


dispatcher = Dispatcher()


async def run_forever() -> None:
    """The app's dispatcher, from its start to its stop (a fresh one each start: nothing is carried over in memory)."""
    global dispatcher
    dispatcher = Dispatcher()
    await dispatcher.run_forever()


def status_counts(db) -> dict[str, int]:
    """Batches by status (/metrics)."""
    out = {s: 0 for s in STATUSES}
    for status, n in db.execute(select(Batch.status, func.count()).group_by(Batch.status)).all():
        if status in out:
            out[status] = n
    return out
