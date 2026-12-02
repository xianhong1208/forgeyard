"""Batches through the console's API (1.6.6, #192; forgeyard/gateway/batchfiles.py).

`GET /api/batches/settings` (admins): how many days batch files are kept (1 to 30, 7 by default), how much the server
keeps for them (`storage_gb`, 20 by default), how much they take now (`used_bytes`), and (1.6.6 PR 2) the longest
completion window a batch may ask for (`max_window_days`, 1 to 30, 7 by default; a running batch keeps its own), and
(1.6.6 PR 3) the server-wide run window (`run_window`: `{"start": "HH:MM", "end": "HH:MM", "tz": "<time zone>"}`, or
null for any time: outside it no batch line starts). `PUT` changes them (a field left out keeps its value; `run_window:
null` removes the window); each change is in the audit log (`batch.settings_changed`). A new retention applies to files
made after it: a file's `expires_at` is fixed when it is made.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as DbSession

from forgeyard import audit
from forgeyard.api.deps import Caller, fail, require_admin
from forgeyard.db import get_db
from forgeyard.gateway import batchfiles

router = APIRouter(prefix="/api/batches", tags=["batches"])


class SettingsIn(BaseModel):
    retention_days: Optional[int] = Field(default=None, ge=batchfiles.MIN_RETENTION_DAYS,
                                          le=batchfiles.MAX_RETENTION_DAYS)
    storage_gb: Optional[int] = Field(default=None, ge=1, le=batchfiles.MAX_STORAGE_GB)
    max_window_days: Optional[int] = Field(default=None, ge=1, le=batchfiles.MAX_WINDOW_DAYS)
    run_window: Any = None


def _out(db: DbSession) -> dict:
    return {"settings": batchfiles.load_settings(db).out(), "used_bytes": batchfiles.used_bytes(db),
            "max_retention_days": batchfiles.MAX_RETENTION_DAYS}


@router.get("/settings")
def get_settings_(_: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    return _out(db)


@router.put("/settings")
def set_settings(body: SettingsIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    changes = body.model_dump(exclude_none=True)
    if "run_window" in body.model_fields_set:   # null is a value here: no window
        window = body.run_window
        if isinstance(window, dict) and "tz" not in window:
            window = {**window, "tz": "UTC"}
        if why := batchfiles.check_run_window(window):
            raise fail(422, "bad_run_window", why, field="run_window")
        changes["run_window"] = window
    if not changes:
        raise fail(422, "nothing_to_change", "Send retention_days, storage_gb, max_window_days or run_window.")
    before = batchfiles.load_settings(db)
    after = replace(before, **changes)
    if after != before:
        batchfiles.save_settings(db, after, caller.user.username)
        audit.record(db, "batch.settings_changed", actor=caller.user, ip=caller.ip, before=before.out(),
                     after=after.out())
        db.commit()
    return _out(db)
