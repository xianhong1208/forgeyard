"""Backups in the console (1.7.0, #195). Admins only.

- `GET /api/backups`: whether a passphrase is set, the schedule and the next run, the backup folder, the archives
  there (from their headers), the last runs, the restore state (a restored copy held, a review to do), and what this
  server knows before an upgrade (agents behind it, the command that checks the rest).
- `POST /api/backups/passphrase`: set (or change) the backup passphrase, with the admin's password again (as a key
  backup download: forgeyard/api/secret_key.py). Answers the emergency kit (the passphrase's key as a text file), once,
  with Cache-Control: no-store. Neither is kept in any log.
- `PUT /api/backups/schedule`: on or off, the hour (server time), how many archives to keep.
- `POST /api/backups/run`: make one now (in a worker thread; 409 while one runs, or without a passphrase).
- `GET /api/backups/files/{name}`: download an archive (sealed: it opens only with the passphrase or the kit).
- `POST /api/backups/restored/release` and `.../reviewed`: clear a restored copy's hold on notifications and exports;
  mark the review of keys and machines done.

Every change is audited (`backup.*`).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard import __version__, audit, extensions
from forgeyard.api.deps import Caller, fail, require_admin
from forgeyard.api.secret_key import confirm_admin
from forgeyard.backup import archive, keys, make, runs, state
from forgeyard.config import get_settings
from forgeyard.db import BackupRun, Node, get_db, new_session, utcnow
from forgeyard.security import crypto, keybackup, mfa

router = APIRouter(prefix="/api/backups", tags=["backups"])

RUNS_SHOWN = 20


def _upgrade(db: DbSession) -> dict:
    from forgeyard.install import update

    behind = []
    for n in db.scalars(select(Node).where(Node.status != "revoked").order_by(Node.name)):
        why = update.behind(n, __version__)
        if why:
            behind.append({"machine": n.name, **why})
    return {"version": __version__, "agents_behind": behind,
            "command": "python -m forgeyard check-upgrade",
            "docker": "docker run --rm -v <data volume>:/data <new server image> python -m forgeyard check-upgrade"}


@router.get("")
def backups_info(caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    s = get_settings()
    try:
        stored = keys.stored(db)
        keys.server_key(db)
        readable = True
    except (crypto.SecretError, crypto.SecretKeyError, archive.ArchiveError):
        readable = False
    rows = db.scalars(select(BackupRun).order_by(BackupRun.started_at.desc(), BackupRun.id.desc()).limit(RUNS_SHOWN))
    nxt = runs.next_run(db, runs.local_now())
    return {
        "passphrase": {"set": stored is not None, "readable": readable,
                       "set_by": (stored or {}).get("set_by"), "set_at": (stored or {}).get("set_at")},
        "passphrase_min": keybackup.PASSPHRASE_MIN,
        "has_password": caller.user.password_hash is not None,
        "has_mfa": mfa.has_factor(db, caller.user.id),
        "schedule": runs.schedule(db),
        "next_run": nxt.isoformat() if nxt else None,
        "folder": str(make.folder(s)),
        "database": "sqlite" if s.db_url.startswith("sqlite") else "postgresql",
        "archives": [d for d in (make.describe(p) for p in make.archives(s)) if d],
        "runs": [runs.as_dict(r) for r in rows],
        "running": runs._lock.locked(),
        "restored": state.restored(db),
        "outbound_held": state.outbound_held(),
        "upgrade": _upgrade(db),
    }


class PassphraseIn(BaseModel):
    password: Optional[str] = Field(default=None, max_length=1024)
    passphrase: str = Field(max_length=keybackup.PASSPHRASE_MAX)
    passphrase_confirm: str = Field(max_length=keybackup.PASSPHRASE_MAX)
    code: Optional[str] = Field(default=None, max_length=64)


@router.post("/passphrase")
def set_passphrase(body: PassphraseIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    confirm_admin(db, caller, body, failed="backup.passphrase_failed", then="set the backup passphrase")
    replaced = keys.stored(db) is not None
    pk = keys.set_passphrase(db, body.passphrase, caller.user.username)
    audit.record(db, "backup.passphrase_set", actor=caller.user, ip=caller.ip, replaced=replaced)
    db.commit()
    now = datetime.now(timezone.utc)
    kit = archive.kit_text(pk, made_at=now.isoformat(timespec="seconds"), server=get_settings().public_url or "")
    name = f"forgeyard-backup-kit-{now:%Y%m%d}.txt"
    return Response(kit, media_type="text/plain; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store", "Pragma": "no-cache"})


class ScheduleIn(BaseModel):
    enabled: bool
    hour: int = Field(ge=0, le=23)
    keep: int = Field(ge=1, le=runs.KEEP_MAX)


@router.put("/schedule")
def set_schedule(body: ScheduleIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    before = runs.schedule(db)
    after = runs.set_schedule(db, caller.user.username, enabled=body.enabled, hour=body.hour, keep=body.keep)
    audit.record(db, "backup.schedule_changed", actor=caller.user, ip=caller.ip,
                 changes={k: [before[k], after[k]] for k in after if before.get(k) != after[k]})
    db.commit()
    return {"schedule": after}


def _run_now(by: str) -> dict:
    result = runs.run("manual", by)
    db = new_session()
    try:
        audit.record(db, "backup.made" if result["ok"] else "backup.failed", actor_name=by, target=result["file"],
                     bytes=result["bytes"], error=result["detail"].get("error"))
        db.commit()
    finally:
        db.close()
    return result


@router.post("/run")
async def run_now(caller: Caller = Depends(require_admin)):
    try:
        result = await asyncio.to_thread(_run_now, caller.user.username)
    except runs.Busy as e:
        raise fail(409, "backup_running", str(e)) from None
    except runs.NoPassphrase as e:
        raise fail(409, "backup_passphrase_unset", str(e)) from None
    except (crypto.SecretError, crypto.SecretKeyError, archive.ArchiveError):
        raise fail(409, "backup_passphrase_unreadable", "The stored backup passphrase cannot be read with this "
                                                        "server's secret key: set it again.") from None
    return {"run": result}


@router.get("/files/{name}")
def download(name: str, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    found = next((p for p in make.archives() if p.name == name), None)
    if found is None:
        raise fail(404, "not_found", "No such archive in the backup folder.")
    audit.record(db, "backup.downloaded", actor=caller.user, ip=caller.ip, target=name)
    db.commit()
    return FileResponse(found, media_type="application/octet-stream", filename=name,
                        headers={"Cache-Control": "no-store"})


def _restored_or_404(db: DbSession) -> dict:
    info = state.restored(db)
    if not info:
        raise fail(404, "not_restored", "This server's data was not restored from a backup.")
    return info


@router.post("/restored/release")
def release(caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    _restored_or_404(db)
    value = state.set_restored(db, caller.user.username, held=False, released_by=caller.user.username,
                               released_at=utcnow().isoformat())
    audit.record(db, "backup.copy_released", actor=caller.user, ip=caller.ip)
    db.commit()
    extensions.registry.setting_changed("restored")   # 1.8.0 (#196): the other servers release their hold too
    return {"restored": value, "outbound_held": state.outbound_held()}


@router.post("/restored/reviewed")
def reviewed(caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    _restored_or_404(db)
    value = state.set_restored(db, caller.user.username, reviewed={"by": caller.user.username,
                                                                  "at": utcnow().isoformat()})
    audit.record(db, "backup.restore_reviewed", actor=caller.user, ip=caller.ip)
    db.commit()
    return {"restored": value}
