"""Batch files (1.6.6, #192): OpenAI's Files API at /v1/files, for the Batch API's input files (purpose `batch`).

**What it serves.** `POST /v1/files` (multipart: `file`, `purpose=batch`, optional `expires_after[anchor]=created_at`
and `expires_after[seconds]`), `GET /v1/files` (`purpose`, `limit` 1 to 10,000, `order`, `after`), `GET
/v1/files/{id}`, `GET /v1/files/{id}/content` and `DELETE /v1/files/{id}`, in OpenAI's shapes: a file object answers
`status: "processed"` (OpenAI's SDK waits for it). Other purposes answer 400 `unsupported_purpose`. A batch's output
and error files (purpose `batch_output`) are written by the batch (forgeyard/gateway/batches.py) into the same table and
folder, owned by the batch's key and kept the same retention from the batch's end; they are listed, read and deleted
the same way.

**Who sees a file.** The API key that made it, as video jobs: another key's id, or an id that never existed, was
deleted or expired, answers 404 `file_not_found` the same way. Only API keys use /v1 (the Playground has no files).

**The upload** is read as it arrives (forgeyard/gateway/multipart.Stream), never held in memory whole: the file part
goes straight into `data_dir/batches/.<id>.part` (mode 0600, the folder 0700), and each line is checked as it
arrives, as OpenAI checks a batch file: JSON, an object, a `custom_id` (a string of 1 to 512 characters, unique in the
file), `method` POST, `url` one of the three endpoints a batch may call, `body` an object. Blank lines are skipped. The
first problem answers 400 with its code and `line` (the line number, from 1); the rest of the body is read and thrown
away first, so a client still sending gets the answer instead of a broken connection. At most 200 MiB and 50,000
request lines (413 `file_too_large`, `too_many_lines`), one line at most the gateway's request cap (400
`line_too_large`: a line is a request). The work runs in a thread, a MiB at a time: the event loop, and with it every
live request, never parses the file. When it is whole the file is synced to disk and renamed to `<id>.jsonl`; its
size, request lines and SHA-256 are in its row.

**Storage.** All batch files of the server together (input, output and error files not deleted) may take
`batch.storage_gb` (20 GiB by default). An upload reserves its declared size (or the largest a file may be) before a
byte is written, so two uploads cannot both pass the last free space; past the cap it answers 413 `storage_full`.
Setup health warns at 80 % and reports an error at 100 % (forgeyard/advisor.py).

**Retention.** A file expires `batch.retention_days` after it was made (7 by default; an admin sets 1 to 30). A
client's `expires_after` (1 hour to 30 days, as OpenAI) is honoured within that: the shorter one wins. `expires_at`
is fixed when the file is made (a later change of the setting applies to new files). Every hour the server deletes the
content of files that expired (the row keeps `deleted_at`), drops rows deleted for ROW_DAYS that no batch names,
removes upload leftovers (`.part` files of uploads that died with a server) and, as a last guard, any file in the
folder that no row names and that is older than the longest retention. A file deleted by its owner loses its content
at once.

**At rest.** These files are prompt and answer content: the first that Forgeyard keeps on disk. They are plain files
(not encrypted), readable only by the server's account; the docs advise disk encryption.

**Settings** (`server_settings` rows, {"value": …}): `batch.retention_days`, `batch.storage_gb`, and (1.6.6 PR 2) the
longest completion window a batch may ask for, `batch.max_window_days` (1 to 30, 7 by default), and (1.6.6 PR 3) the
server-wide run window, `batch.run_window` (`{"start": "HH:MM", "end": "HH:MM", "tz": "<time zone>"}`, or null: batch
lines start at any time); read from the database when a file or a batch is made or pruned (rare) and by the batch
dispatcher every few seconds, never on a live request.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import string
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DbSession
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse

from forgeyard import extensions
from forgeyard.config import get_settings
from forgeyard.db import Batch, BatchFile, ServerSetting, as_utc, new_session, utcnow
from forgeyard.gateway import multipart
from forgeyard.gateway.errors import GatewayError
from forgeyard.gateway.keys import KeyCaller

log = logging.getLogger("forgeyard.gateway")

PURPOSE = "batch"                 # what /v1/files takes
OUTPUT_PURPOSE = "batch_output"   # a batch's output and error files
URLS = ("/v1/chat/completions", "/v1/completions", "/v1/embeddings")   # what a batch line may call
MAX_BYTES = 200 * 1024**2         # one file (OpenAI: 200 MB)
MAX_LINES = 50_000                # request lines in one file
MAX_CUSTOM_ID = 512
OVERHEAD = 64 * 1024              # multipart framing and plain fields, on top of the file
FIELD_MAX = 1024                  # bytes of one plain field
FEED = 1024**2                    # bytes handed to the worker thread at a time
DIR = "batches"
FILENAME_MAX = 255
DEFAULT_RETENTION_DAYS, MIN_RETENTION_DAYS, MAX_RETENTION_DAYS = 7, 1, 30
DEFAULT_STORAGE_GB, MAX_STORAGE_GB = 20, 100_000
DEFAULT_WINDOW_DAYS, MAX_WINDOW_DAYS = 7, 30   # the longest completion_window a batch may ask for (1.6.6 PR 2)
RETENTION_KEY = "batch.retention_days"
STORAGE_KEY = "batch.storage_gb"
WINDOW_KEY = "batch.max_window_days"
RUN_WINDOW_KEY = "batch.run_window"             # 1.6.6 PR 3: batches run only between these times (None: always)
EXPIRES_MIN, EXPIRES_MAX = 3600, 30 * 86400     # a client's expires_after, as OpenAI
LIST_MAX = 10_000                 # GET /v1/files: limit 1 to 10,000, default 10,000 (OpenAI's)
PRUNE_SECONDS = 3600.0
PRUNE_FIRST = 60.0
ROW_DAYS = 7                      # a deleted file's row is kept this long (while no batch names it)
PART_HOURS = 6                    # an upload leftover older than this is removed
ORPHAN_DAYS = MAX_RETENTION_DAYS + 1
WARN_SHARE = 0.8                  # Setup health warns past this share of the storage cap
GIB = 1024**3
_ID_CHARS = string.ascii_letters + string.digits


def new_public_id() -> str:
    return "file-" + "".join(secrets.choice(_ID_CHARS) for _ in range(24))


def folder() -> Path:
    return get_settings().data_dir / DIR


def ensure_folder() -> Path:
    path = folder()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def line_limit() -> int:
    """The longest line: one request, so the gateway's request cap, and a little for its custom_id and url."""
    return get_settings().gateway_max_body_mb * 1024**2 + OVERHEAD


# ------------------------------------------------------------------ settings
@dataclass
class FileSettings:
    retention_days: int = DEFAULT_RETENTION_DAYS
    storage_gb: int = DEFAULT_STORAGE_GB
    max_window_days: int = DEFAULT_WINDOW_DAYS     # a batch's completion_window: "24h" up to this
    run_window: Optional[dict] = None              # {"start": "HH:MM", "end": "HH:MM", "tz": "UTC"}; None: always

    @property
    def storage_bytes(self) -> int:
        return self.storage_gb * GIB

    def out(self) -> dict:
        return {"retention_days": self.retention_days, "storage_gb": self.storage_gb,
                "max_window_days": self.max_window_days, "run_window": self.run_window}


def _value(db: DbSession, key: str):
    row = db.get(ServerSetting, key)
    return row.value.get("value") if row is not None and isinstance(row.value, dict) else None


def _int_in(value, lo: int, hi: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and lo <= value <= hi


def load_settings(db: DbSession) -> FileSettings:
    days, gb, window = _value(db, RETENTION_KEY), _value(db, STORAGE_KEY), _value(db, WINDOW_KEY)
    run = _value(db, RUN_WINDOW_KEY)
    return FileSettings(retention_days=days if _int_in(days, MIN_RETENTION_DAYS, MAX_RETENTION_DAYS)
                        else DEFAULT_RETENTION_DAYS,
                        storage_gb=gb if _int_in(gb, 1, MAX_STORAGE_GB) else DEFAULT_STORAGE_GB,
                        max_window_days=window if _int_in(window, 1, MAX_WINDOW_DAYS) else DEFAULT_WINDOW_DAYS,
                        run_window=run if check_run_window(run) is None else None)


_HHMM = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")


def check_run_window(value) -> Optional[str]:
    """Why `value` is not a run window ({"start": "HH:MM", "end": "HH:MM", "tz": a time zone name}, start and end
    different), or None. None itself (always) is fine."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"start", "end", "tz"}:
        return "run_window: {\"start\": \"HH:MM\", \"end\": \"HH:MM\", \"tz\": \"UTC\"}, or null for always"
    start, end, tz = value["start"], value["end"], value["tz"]
    if not all(isinstance(x, str) and _HHMM.fullmatch(x) for x in (start, end)):
        return "run_window: start and end as HH:MM, e.g. 20:00 and 08:00"
    if start == end:
        return "run_window: the start and the end must differ"
    try:
        if not isinstance(tz, str) or not tz or len(tz) > 64:
            raise ValueError
        ZoneInfo(tz)
    except (ValueError, ZoneInfoNotFoundError):
        return "run_window: tz must be a time zone name, e.g. Asia/Taipei or UTC"
    return None


def window_open(window: Optional[dict], now: datetime) -> bool:
    """Whether batch lines may start at `now` (aware): always without a window; else from its start (included) to its
    end (left out), on the window's own clock, over midnight when the end is before the start."""
    if window is None:
        return True
    local = now.astimezone(ZoneInfo(window["tz"]))
    cur = local.hour * 60 + local.minute
    start, end = (int(window[k][:2]) * 60 + int(window[k][3:]) for k in ("start", "end"))
    return start <= cur < end if start < end else (cur >= start or cur < end)


def window_opened(window: Optional[dict], now: datetime) -> Optional[datetime]:
    """When the run window's current opening began (aware, on the window's clock), or None without a window and
    outside it. A batch wakes its asleep deployment at most once per opening (batches.Dispatcher._wake_once)."""
    if window is None or not window_open(window, now):
        return None
    local = now.astimezone(ZoneInfo(window["tz"]))
    start = local.replace(hour=int(window["start"][:2]), minute=int(window["start"][3:]), second=0, microsecond=0)
    return start if start <= local else start - timedelta(days=1)


def window_opens_at(window: Optional[dict], now: datetime) -> Optional[datetime]:
    """When the run window next opens (aware, on the window's clock) while it is closed at `now`; None without a
    window and inside it. The console's Batches page says a waiting batch waits for it (forgeyard/api/batches.py)."""
    if window is None or window_open(window, now):
        return None
    local = now.astimezone(ZoneInfo(window["tz"]))
    start = local.replace(hour=int(window["start"][:2]), minute=int(window["start"][3:]), second=0, microsecond=0)
    return start if start > local else start + timedelta(days=1)


def save_settings(db: DbSession, new: FileSettings, by: str) -> None:
    """Store the settings (the caller commits and audits)."""
    for key, value in ((RETENTION_KEY, new.retention_days), (STORAGE_KEY, new.storage_gb),
                       (WINDOW_KEY, new.max_window_days), (RUN_WINDOW_KEY, new.run_window)):
        row = db.get(ServerSetting, key)
        if row is None:
            row = ServerSetting(key=key)
            db.add(row)
        row.value = {"value": value}
        row.updated_by = by
        row.updated_at = utcnow()
    db.flush()


def _settings() -> FileSettings:
    db = new_session()
    try:
        return load_settings(db)
    finally:
        db.close()


# ------------------------------------------------------------------ storage
def used_bytes(db: DbSession) -> int:
    """What the batch files not deleted take on disk."""
    return int(db.scalar(select(func.coalesce(func.sum(BatchFile.bytes), 0)).where(BatchFile.deleted_at.is_(None))))


class _Reservations:
    """Bytes promised to uploads still arriving: an upload takes its share before it writes a byte."""

    def __init__(self):
        self._lock = threading.Lock()
        self._held: dict[str, int] = {}

    def take(self, n: int, cap: int) -> str:
        db = new_session()
        try:
            used = used_bytes(db)
        finally:
            db.close()
        with self._lock:
            if used + sum(self._held.values()) + n > cap:
                raise GatewayError(413, "storage_full", f"The server's storage for batch files ({cap // GIB} GiB) "
                                                        "is full. Delete files you no longer need (DELETE "
                                                        "/v1/files/{id}), or ask an admin to raise it.",
                                   param="file")
            token = uuid.uuid4().hex
            self._held[token] = n
            return token

    def release(self, token: Optional[str]) -> None:
        with self._lock:
            self._held.pop(token, None)

    def held(self) -> int:
        with self._lock:
            return sum(self._held.values())

    def reset(self) -> None:
        with self._lock:
            self._held.clear()


reservations = _Reservations()
_uploading: set[str] = set()          # the .part names of uploads arriving now (never pruned)


def reset() -> None:
    reservations.reset()
    _uploading.clear()


# ------------------------------------------------------------------ an upload
def _bad_line(n: int, code: str, what: str) -> GatewayError:
    return GatewayError(400, code, f"Line {n}: {what}", param="file", extra={"line": n})


class Upload:
    """One upload: the multipart handler that writes the file part to its .part file and checks it line by line.
    Runs in a worker thread (feed); the first problem is kept in `error` and everything after it is ignored."""

    def __init__(self, where: Path, limit: int):
        self.public_id = new_public_id()
        self.part = where / f".{self.public_id}.part"
        self.final = where / f"{self.public_id}.jsonl"
        self.limit = limit
        _uploading.add(self.part.name)
        self.fd: Optional[int] = os.open(self.part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        self.sha = hashlib.sha256()
        self.bytes = 0
        self.lines = 0
        self.line_no = 0
        self.pending = bytearray()
        self.seen: set[bytes] = set()
        self.fields: dict[str, str] = {}
        self.filename: Optional[str] = None
        self.files = 0
        self.current: Optional[str] = None      # "file", a field's name, or None (a part ignored)
        self.field = bytearray()
        self.error: Optional[GatewayError] = None
        self.done = False

    # -- the multipart handler
    def begin(self, name: str, filename: Optional[str]) -> None:
        if filename is not None:
            if name != "file":
                self.current = None
                return
            self.files += 1
            if self.files > 1:
                raise GatewayError(400, "invalid_request", "Send one file per upload.", param="file")
            self.current = "file"
            self.filename = filename
            return
        self.current = name
        self.field = bytearray()

    def data(self, chunk: bytes) -> None:
        if self.current == "file":
            self._write(chunk)
        elif self.current is not None:
            self.field += chunk
            if len(self.field) > FIELD_MAX:
                raise GatewayError(400, "invalid_request", f"The field {self.current!r} is too long.",
                                   param=self.current)

    def end(self) -> None:
        if self.current == "file":
            if self.pending:
                self._line(bytes(self.pending))
                self.pending.clear()
        elif self.current is not None:
            value = self.field.decode("utf-8", "replace").strip()
            self.fields[self.current] = value
            if self.current == "purpose":
                check_purpose(value)   # before the file, when the client sends it first (OpenAI's SDK does)
        self.current = None

    # -- the file part
    def _write(self, chunk: bytes) -> None:
        self.bytes += len(chunk)
        if self.bytes > MAX_BYTES:
            raise GatewayError(413, "file_too_large", f"A batch file is at most {MAX_BYTES // 1024**2} MiB.",
                               param="file")
        view = memoryview(chunk)
        while view:
            n = os.write(self.fd, view)
            view = view[n:]
        self.sha.update(chunk)
        self.pending += chunk
        start = 0
        while True:
            i = self.pending.find(b"\n", start)
            if i < 0:
                break
            self._line(bytes(self.pending[start:i]))
            start = i + 1
        del self.pending[:start]
        if len(self.pending) > self.limit:
            raise _bad_line(self.line_no + 1, "line_too_large",
                            f"longer than {self.limit // 1024**2} MiB, the most one request may be.")

    def _line(self, raw: bytes) -> None:
        self.line_no += 1
        n = self.line_no
        if len(raw) > self.limit:
            raise _bad_line(n, "line_too_large", f"longer than {self.limit // 1024**2} MiB, the most one request may be.")
        if not raw.strip():
            return
        self.lines += 1
        if self.lines > MAX_LINES:
            raise GatewayError(413, "too_many_lines", f"A batch file holds at most {MAX_LINES:,} requests.",
                               param="file", extra={"line": n})
        try:
            obj = json.loads(raw)   # bytes: UTF-8, also with the byte order mark Windows Notepad writes
        except (ValueError, UnicodeDecodeError):
            raise _bad_line(n, "invalid_json_line", "not valid JSON (one request per line, as JSON).") from None
        if not isinstance(obj, dict):
            raise _bad_line(n, "invalid_json_line", "not a JSON object.")
        cid = obj.get("custom_id")
        if not isinstance(cid, str) or not cid:
            raise _bad_line(n, "invalid_custom_id", "custom_id must be a string, not empty.")
        if len(cid) > MAX_CUSTOM_ID:
            raise _bad_line(n, "invalid_custom_id", f"custom_id is longer than {MAX_CUSTOM_ID} characters.")
        digest = hashlib.blake2b(cid.encode("utf-8", "surrogatepass"), digest_size=16).digest()
        if digest in self.seen:
            raise _bad_line(n, "duplicate_custom_id", f"custom_id {cid[:64]!r} is used on an earlier line.")
        self.seen.add(digest)
        if obj.get("method") != "POST":
            raise _bad_line(n, "invalid_method", "method must be \"POST\".")
        if obj.get("url") not in URLS:
            raise _bad_line(n, "invalid_url", "url must be one of " + ", ".join(URLS) + ".")
        if not isinstance(obj.get("body"), dict):
            raise _bad_line(n, "invalid_body", "body must be a JSON object (the request).")

    # -- in the worker thread
    def feed(self, parser: multipart.Stream, chunk: bytes, last: bool = False) -> None:
        if self.error is not None:
            return
        try:
            if chunk:
                parser.feed(chunk)
            if last:
                parser.close()
        except GatewayError as e:
            self.fail(e)
        except multipart.MultipartError as e:
            self.fail(GatewayError(400, "invalid_request", f"The multipart body could not be read: {e}."))

    def fail(self, error: GatewayError) -> None:
        if self.error is None:
            self.error = error
        self.discard()   # its disk space back at once; the rest of the body is only read

    def discard(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if not self.done:
            self.part.unlink(missing_ok=True)
        _uploading.discard(self.part.name)

    def finish(self, caller: KeyCaller, conf: FileSettings) -> BatchFile:
        """The checked upload: its fields, then the file synced, renamed and recorded."""
        purpose = self.fields.get("purpose")
        if purpose is None:
            raise GatewayError(400, "invalid_request", "Send purpose=batch with the file.", param="purpose")
        check_purpose(purpose)
        if self.files == 0:
            raise GatewayError(400, "invalid_request", "Send the file as the multipart field 'file'.", param="file")
        if self.lines == 0:
            raise GatewayError(400, "empty_file", "The file holds no request.", param="file")
        keep = expires_after(self.fields, conf)
        os.fsync(self.fd)
        os.close(self.fd)
        self.fd = None
        os.replace(self.part, self.final)
        self.done = True
        _uploading.discard(self.part.name)
        now = utcnow()
        row = BatchFile(public_id=self.public_id, owner_key_id=caller.key_id, user_id=caller.user_id or None,
                        team_id=caller.team_id or None, purpose=PURPOSE, filename=clean_filename(self.filename),
                        bytes=self.bytes, lines=self.lines, sha256=self.sha.hexdigest(),
                        path=f"{DIR}/{self.final.name}", created_at=now, expires_at=now + keep)
        db = new_session()
        try:
            db.add(row)
            db.commit()
            db.refresh(row)
            db.expunge(row)
        except Exception:
            self.final.unlink(missing_ok=True)
            raise
        finally:
            db.close()
        return row


def check_purpose(value: str) -> None:
    if value != PURPOSE:
        raise GatewayError(400, "unsupported_purpose", f"Forgeyard takes files for purpose {PURPOSE!r} only (the "
                                                       f"Batch API), not {value[:40]!r}.", param="purpose")


def expires_after(fields: dict, conf: FileSettings) -> timedelta:
    """How long the file is kept: the server's retention, or the client's expires_after when it is shorter."""
    keep = timedelta(days=conf.retention_days)
    anchor, seconds = fields.get("expires_after[anchor]"), fields.get("expires_after[seconds]")
    if anchor is None and seconds is None:
        return keep
    if anchor != "created_at":
        raise GatewayError(400, "invalid_expires_after", "expires_after[anchor] must be \"created_at\".",
                           param="expires_after")
    try:
        n = int(seconds or "")
    except ValueError:
        n = -1
    if not EXPIRES_MIN <= n <= EXPIRES_MAX:
        raise GatewayError(400, "invalid_expires_after", f"expires_after[seconds] must be {EXPIRES_MIN} to "
                                                         f"{EXPIRES_MAX} (1 hour to 30 days).", param="expires_after")
    return min(keep, timedelta(seconds=n))


def clean_filename(name: Optional[str]) -> str:
    """The name as the client sent it, without folders or control characters, at most 255 characters."""
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(c for c in base if c.isprintable()).strip()
    return base[:FILENAME_MAX] or "upload.jsonl"


async def upload(request: Request, caller: KeyCaller) -> dict:
    """POST /v1/files."""
    ctype = request.headers.get("content-type", "")
    if "multipart/form-data" not in ctype.lower():
        raise GatewayError(400, "invalid_request", "Upload the file as multipart/form-data: the fields file and "
                                                   "purpose=batch.")
    try:
        multipart.boundary_of(ctype)
    except multipart.MultipartError as e:
        raise GatewayError(400, "invalid_request", f"The multipart body could not be read: {e}.") from None
    declared = request.headers.get("content-length", "")
    declared = int(declared) if declared.isdigit() else None
    if declared is not None and declared > MAX_BYTES + OVERHEAD:
        raise GatewayError(413, "file_too_large", f"A batch file is at most {MAX_BYTES // 1024**2} MiB.",
                           param="file")
    conf = await run_in_threadpool(_settings)
    token = await run_in_threadpool(reservations.take, declared or MAX_BYTES + OVERHEAD, conf.storage_bytes)
    up: Optional[Upload] = None
    try:
        where = await run_in_threadpool(ensure_folder)
        up = await run_in_threadpool(Upload, where, line_limit())
        parser = multipart.Stream(ctype, up)
        buf, total = bytearray(), 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > MAX_BYTES + OVERHEAD:
                up.fail(GatewayError(413, "file_too_large", f"A batch file is at most {MAX_BYTES // 1024**2} MiB.",
                                     param="file"))
                break
            if up.error is not None:
                continue   # read and thrown away: the client gets the answer, not a broken connection
            buf += chunk
            if len(buf) >= FEED:
                await run_in_threadpool(up.feed, parser, bytes(buf))
                buf.clear()
        await run_in_threadpool(up.feed, parser, bytes(buf), True)
        if up.error is not None:
            raise up.error
        row = await run_in_threadpool(up.finish, caller, conf)
        return file_out(row)
    finally:
        reservations.release(token)
        if up is not None:
            await run_in_threadpool(up.discard)


# ------------------------------------------------------------------ reading, listing, deleting
def _ts(value: Optional[datetime]) -> Optional[int]:
    return int(as_utc(value).timestamp()) if value is not None else None


def file_out(f: BatchFile) -> dict:
    return {"id": f.public_id, "object": "file", "bytes": f.bytes, "created_at": _ts(f.created_at),
            "expires_at": _ts(f.expires_at), "filename": f.filename, "purpose": f.purpose, "status": "processed",
            "status_details": None}


def _live(caller: KeyCaller, now: datetime) -> tuple:
    return (BatchFile.owner_key_id == caller.key_id, BatchFile.deleted_at.is_(None), BatchFile.expires_at > now)


def _not_found(public_id: str) -> GatewayError:
    return GatewayError(404, "file_not_found", f"No file {public_id[:48]!r} for this key. GET /v1/files lists "
                                               "yours.", param="file_id")


def _own(caller: KeyCaller, public_id: str) -> BatchFile:
    db = new_session()
    try:
        row = db.scalar(select(BatchFile).where(BatchFile.public_id == public_id, *_live(caller, utcnow())))
        if row is None:
            raise _not_found(public_id)
        db.expunge(row)
        return row
    finally:
        db.close()


async def retrieve(public_id: str, caller: KeyCaller) -> dict:
    return file_out(await run_in_threadpool(_own, caller, public_id))


def _list(caller: KeyCaller, purpose: Optional[str], limit: int, after: Optional[str], order: str) -> dict:
    db = new_session()
    try:
        q = select(BatchFile).where(*_live(caller, utcnow()))
        if purpose:
            q = q.where(BatchFile.purpose == purpose)
        if after:
            # A cursor stays good after its file was deleted or expired: any file of this key.
            cursor = db.scalar(select(BatchFile.id).where(BatchFile.public_id == after,
                                                          BatchFile.owner_key_id == caller.key_id))
            if cursor is None:
                raise GatewayError(400, "invalid_request", "after: not one of your files.", param="after")
            q = q.where(BatchFile.id < cursor) if order == "desc" else q.where(BatchFile.id > cursor)
        q = q.order_by(BatchFile.id.desc() if order == "desc" else BatchFile.id.asc()).limit(limit + 1)
        rows = db.scalars(q).all()
        data = [file_out(f) for f in rows[:limit]]
    finally:
        db.close()
    return {"object": "list", "data": data, "first_id": data[0]["id"] if data else None,
            "last_id": data[-1]["id"] if data else None, "has_more": len(rows) > limit}


async def listing(caller: KeyCaller, purpose: Optional[str], limit: Optional[str], after: Optional[str],
                  order: Optional[str]) -> dict:
    try:
        n = int(limit) if limit not in (None, "") else LIST_MAX
    except ValueError:
        n = -1
    if not 1 <= n <= LIST_MAX:
        raise GatewayError(400, "invalid_request", f"limit: 1 to {LIST_MAX}.", param="limit")
    order = (order or "desc").lower()
    if order not in ("asc", "desc"):
        raise GatewayError(400, "invalid_request", "order: asc or desc.", param="order")
    return await run_in_threadpool(_list, caller, purpose or None, n, after or None, order)


async def content(public_id: str, caller: KeyCaller) -> FileResponse:
    row = await run_in_threadpool(_own, caller, public_id)
    path = get_settings().data_dir / row.path
    if not await run_in_threadpool(path.is_file):
        # A row without its file: a state that should never exist (the disk was changed by hand). Said, not hidden.
        log.error("Batch file %s: its row names %s, which is not on disk", row.public_id, row.path)
        raise GatewayError(500, "file_content_missing", f"The content of {row.public_id} is missing on the server.")
    return FileResponse(path, media_type="application/octet-stream")


def _delete(caller: KeyCaller, public_id: str) -> dict:
    db = new_session()
    try:
        row = db.scalar(select(BatchFile).where(BatchFile.public_id == public_id, *_live(caller, utcnow())))
        if row is None:
            raise _not_found(public_id)
        row.deleted_at = utcnow()
        path = row.path
        db.commit()
    finally:
        db.close()
    (get_settings().data_dir / path).unlink(missing_ok=True)
    return {"id": public_id, "object": "file", "deleted": True}


async def remove(public_id: str, caller: KeyCaller) -> dict:
    """DELETE /v1/files/{id}: its content gone from disk at once; the row stays for the batches that name it."""
    return await run_in_threadpool(_delete, caller, public_id)


# ------------------------------------------------------------------ pruning
@dataclass
class Pruned:
    expired: int = 0       # files whose content was deleted because they expired
    rows: int = 0          # rows dropped
    leftovers: int = 0     # files no row names (upload leftovers, orphans)


def prune(now: Optional[datetime] = None) -> Pruned:
    """Expired files' content deleted, old deleted rows that no batch names dropped, and files nobody names removed."""
    now = now or utcnow()
    out = Pruned()
    data = get_settings().data_dir
    db = new_session()
    try:
        expired = db.scalars(select(BatchFile).where(BatchFile.deleted_at.is_(None), BatchFile.expires_at <= now)).all()
        for row in expired:
            (data / row.path).unlink(missing_ok=True)
            row.deleted_at = now
            out.expired += 1
        db.commit()
        named = select(Batch.id).where(or_(Batch.input_file_id == BatchFile.id, Batch.output_file_id == BatchFile.id,
                                           Batch.error_file_id == BatchFile.id))
        old = db.scalars(select(BatchFile).where(BatchFile.deleted_at <= now - timedelta(days=ROW_DAYS),
                                                 ~named.exists())).all()
        for row in old:
            db.delete(row)
            out.rows += 1
        db.commit()
        live = {Path(p).name for p in db.scalars(select(BatchFile.path).where(BatchFile.deleted_at.is_(None)))}
    finally:
        db.close()
    where = data / DIR
    if where.is_dir():
        wall = now.timestamp()
        for entry in where.iterdir():
            if not entry.is_file() or entry.name in live or entry.name in _uploading:
                continue
            try:
                age = wall - entry.stat().st_mtime
            except FileNotFoundError:   # deleted by its owner meanwhile
                continue
            if entry.name.endswith(".part") and age > PART_HOURS * 3600:
                entry.unlink(missing_ok=True)
                out.leftovers += 1
            elif not entry.name.endswith(".part") and age > ORPHAN_DAYS * 86400:
                log.warning("Batch files: %s is named by no file record; deleted (older than %d days)", entry.name,
                            ORPHAN_DAYS)
                entry.unlink(missing_ok=True)
                out.leftovers += 1
    if out.expired or out.rows or out.leftovers:
        log.info("Batch files: %d expired, %d records dropped, %d leftovers removed", out.expired, out.rows,
                 out.leftovers)
    return out


async def prune_forever() -> None:
    await asyncio.sleep(PRUNE_FIRST)
    while True:
        try:
            if extensions.registry.is_leader("batch files prune"):   # 1.8.0 (#196): one server of several
                await asyncio.to_thread(prune)
        except Exception:
            log.exception("Pruning batch files failed")
        await asyncio.sleep(PRUNE_SECONDS)

