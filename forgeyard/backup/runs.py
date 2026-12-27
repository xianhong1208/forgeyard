"""Backups the server makes: on a schedule and from the console (1.7.0, #195).

The schedule is the `server_settings` row "backup_schedule" = {"enabled", "hour", "keep"}; without it: on, at 03:00
server time, keeping 7 archives. It only runs once an admin set a backup passphrase (forgeyard/backup/keys.py); until
then Setup health asks for one. Every minute the server checks whether today's run is due (the hour has come and no
scheduled run started today, server time), so a server that was down at 03:00 makes it when it comes back that day.

One backup runs at a time (a second one is refused while one runs). Each is a `backup_runs` row: kind, times, the
archive's name, size and SHA-256, or the error. After a good one the oldest archives beyond `keep` are removed
(an extension may decide instead) and the extensions' `backup_made` hooks run (uploads, rehearsals); a hook that
fails is logged and recorded on the run, and the archive stays.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard import extensions
from forgeyard.backup import keys, make
from forgeyard.db import BackupRun, ServerSetting, as_utc, new_session, utcnow

log = logging.getLogger("forgeyard")

SETTING = "backup_schedule"
DEFAULTS = {"enabled": True, "hour": 3, "keep": 7}
KEEP_MAX = 365
CHECK_SECONDS = 60.0
STALE = timedelta(days=2)

_lock = threading.Lock()


class Busy(Exception):
    """Another backup is running."""


class NoPassphrase(Exception):
    """No backup passphrase is set: nothing can seal an archive."""


def schedule(db: DbSession) -> dict:
    row = db.get(ServerSetting, SETTING)
    value = dict(row.value or {}) if row is not None and isinstance(row.value, dict) else {}
    return {**DEFAULTS, **{k: v for k, v in value.items() if k in DEFAULTS}}


def set_schedule(db: DbSession, by: str, *, enabled: bool, hour: int, keep: int) -> dict:
    row = db.get(ServerSetting, SETTING)
    if row is None:
        row = ServerSetting(key=SETTING)
        db.add(row)
    row.value, row.updated_by, row.updated_at = {"enabled": enabled, "hour": hour, "keep": keep}, by, utcnow()
    return dict(row.value)


def local_now() -> datetime:
    return datetime.now().astimezone()


def last_run(db: DbSession, kinds: tuple[str, ...] = make.KINDS, *, ok: Optional[bool] = None) -> Optional[BackupRun]:
    q = select(BackupRun).where(BackupRun.kind.in_(kinds))
    if ok is not None:
        q = q.where(BackupRun.ok.is_(ok))
    return db.scalar(q.order_by(BackupRun.started_at.desc(), BackupRun.id.desc()).limit(1))


def due(db: DbSession, now: datetime) -> bool:
    """Today's scheduled run is due at `now` (aware, server time)."""
    sched = schedule(db)
    if not sched["enabled"] or now.hour < int(sched["hour"]):
        return False
    last = last_run(db, ("scheduled",))
    return last is None or as_utc(last.started_at).astimezone(now.tzinfo).date() < now.date()


def next_run(db: DbSession, now: datetime) -> Optional[datetime]:
    sched = schedule(db)
    if not sched["enabled"] or keys.stored(db) is None:
        return None
    today = now.replace(hour=int(sched["hour"]), minute=0, second=0, microsecond=0)
    if due(db, now):
        return now
    last = last_run(db, ("scheduled",))
    ran_today = last is not None and as_utc(last.started_at).astimezone(now.tzinfo).date() == now.date()
    return today + timedelta(days=1) if ran_today or now >= today else today


def run(kind: str, by: str, *, settings=None) -> dict:
    """Make one archive now. Busy while another runs; NoPassphrase without a passphrase. The run's row as a dict
    (also when the backup failed: `ok` False and `detail.error`)."""
    if not _lock.acquire(blocking=False):
        raise Busy("A backup is running already.")
    try:
        return _run(kind, by, settings)
    finally:
        _lock.release()


def _run(kind: str, by: str, settings) -> dict:
    db = new_session()
    try:
        pk = keys.server_key(db)
        if pk is None:
            raise NoPassphrase("Set a backup passphrase first (Backups).")
        row = BackupRun(kind=kind, by=by, started_at=utcnow(), detail={})
        db.add(row)
        db.commit()
        try:
            made = make.make(pk, kind=kind, settings=settings)
        except make.BackupFailed as e:
            row.ok, row.finished_at, row.detail = False, utcnow(), {"error": str(e)}
            db.commit()
            log.error("Backup (%s) failed: %s", kind, e)
            return as_dict(row)
        detail: dict = {"seconds": round(made.seconds, 3), "database": bool(made.manifest["db"]["member"]),
                        "missing_batch_files": len(made.manifest["missing_batch_files"]),
                        "missing_dataset_files": len(made.manifest["missing_dataset_files"]),
                        "missing_adapter_files": len(made.manifest["missing_adapter_files"])}
        try:
            detail["removed"] = make.prune(int(schedule(db)["keep"]), settings)
        except OSError as e:
            detail["prune_error"] = str(e)
        row.ok, row.finished_at, row.file, row.bytes, row.sha256 = True, utcnow(), made.path.name, made.bytes, made.sha256
        row.detail = detail
        db.commit()
        log.info("Backup (%s) made: %s, %.1f MB in %.1f s.", kind, made.path, made.bytes / 1e6, made.seconds)
        hooks = []
        for fn in extensions.registry.backup_made_hooks:
            try:
                fn(db, made)
                db.commit()
            except Exception as e:
                db.rollback()
                log.exception("Extension backup hook %s failed", extensions._name(fn))
                hooks.append({"hook": extensions._name(fn), "error": f"{type(e).__name__}: {e}"})
        if hooks:
            row = db.get(BackupRun, row.id)
            row.detail = {**detail, "hooks": hooks}
            db.commit()
        return as_dict(row)
    finally:
        db.close()


def as_dict(r: BackupRun) -> dict:
    return {"id": r.id, "kind": r.kind, "started_at": as_utc(r.started_at).isoformat() if r.started_at else None,
            "finished_at": as_utc(r.finished_at).isoformat() if r.finished_at else None, "ok": r.ok, "file": r.file,
            "bytes": r.bytes, "sha256": r.sha256, "by": r.by, "detail": dict(r.detail or {})}


def tick(now: Optional[datetime] = None) -> Optional[dict]:
    """One check of the schedule: makes today's archive when it is due. None when nothing ran."""
    now = now or local_now()
    db = new_session()
    try:
        if keys.stored(db) is None or not due(db, now):
            return None
    finally:
        db.close()
    try:
        return run("scheduled", "scheduler")
    except (Busy, NoPassphrase):
        return None


async def run_forever(every: float = CHECK_SECONDS) -> None:
    while True:
        await asyncio.sleep(every)
        if not extensions.registry.is_leader("backups"):   # 1.8.0 (#196): one server of several makes the backups
            continue
        try:
            await asyncio.to_thread(tick)
        except Exception:
            log.exception("The backup schedule's check failed; it runs again in %s s", every)


def stale(db: DbSession, now: Optional[datetime] = None) -> bool:
    """No good archive for STALE while the schedule is on and a passphrase is set."""
    now = now or datetime.now(timezone.utc)
    if not schedule(db)["enabled"] or keys.stored(db) is None:
        return False
    last = last_run(db, ok=True)
    since = as_utc(last.started_at) if last else as_utc((db.get(ServerSetting, keys.SETTING)).updated_at)
    return now - since > STALE
