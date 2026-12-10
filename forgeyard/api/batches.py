"""Batches through the console's API (1.6.6, #192; forgeyard/gateway/batchfiles.py).

`GET /api/batches/settings` (admins): how many days batch files are kept (1 to 30, 7 by default), how much the server
keeps for them (`storage_gb`, 20 by default), how much they take now (`used_bytes`), and (1.6.6 PR 2) the longest
completion window a batch may ask for (`max_window_days`, 1 to 30, 7 by default; a running batch keeps its own), and
(1.6.6 PR 3) the server-wide run window (`run_window`: `{"start": "HH:MM", "end": "HH:MM", "tz": "<time zone>"}`, or
null for any time: outside it no batch line starts). `PUT` changes them (a field left out keeps its value; `run_window:
null` removes the window); each change is in the audit log (`batch.settings_changed`). A new retention applies to files
made after it: a file's `expires_at` is fixed when it is made.

The Batches page (1.6.6 PR 4). Who sees which batches is the request log's rule (forgeyard/api/requests.py): your own
(the batches of your personal keys), everyone's for admins with ?everyone=true, a team's (its keys' batches) for admins
and the team's managers with ?team=<name>.

- `GET /api/batches`: batches newest first, paged by `before` (the last row's `id`), each OpenAI's batch object plus
  who made it (key, person, team), its progress while it runs here (`lines_per_minute`, `estimated_end_at`) and
  `mine` (yours: you may download its results).
  Also (1.6.x) `waiting_for_window`: true while the batch is `validating` or `in_progress` and the admin's run window
  is closed, with `window_opens_at` (Unix seconds) and `window_tz` (the window's time zone), else false and nulls;
  for everyone who sees the batch, admin or not.
- `GET /api/batches/{id}`: one batch among every one the caller may see (their own, the teams they manage, everyone's
  for admins), with its errors and its output and error files; 404 `batch_not_found` otherwise, whether it never
  existed or is someone else's.
- `POST /api/batches/{id}/cancel`: the same batches; no new line starts, lines in flight finish, then `cancelled`.
  409 `batch_not_cancellable` once it is over. In the audit log (`batch.cancelled`).
- `GET /api/batches/{id}/output` and `/errors`: the result files, for the batch's owner only (the person whose
  personal key made it): they hold prompts and answers. Anyone else who may see the batch gets 403 `not_batch_owner`;
  a file not made yet or no longer kept is 404 `batch_file_not_found`. A team key's results are read with that key
  (/v1/files/{id}/content).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, true
from sqlalchemy.orm import Session as DbSession
from starlette.responses import FileResponse

from forgeyard import audit, teams as tm
from forgeyard.api.deps import Caller, current, fail, require_admin
from forgeyard.api.keys import _usage_team, _usage_teams
from forgeyard.config import get_settings
from forgeyard.db import ApiKey, Batch, BatchFile, Team, User, as_utc, get_db, utcnow
from forgeyard.gateway import batchfiles, batches as gbatches
from forgeyard.gateway.errors import GatewayError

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


# ------------------------------------------------------------------ the Batches page
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def _visible(db: DbSession, caller: Caller):
    """Every batch the caller may open by id: their own, their managed teams', everyone's for admins."""
    if caller.user.role == "admin":
        return true()
    managed = tm.managed_ids(db, caller.user)
    own = Batch.user_id == caller.user.id
    return or_(own, Batch.team_id.in_(managed)) if managed else own


def _not_found() -> Exception:
    return fail(404, "batch_not_found", "No such batch.")


def _find(db: DbSession, caller: Caller, public_id: str) -> Batch:
    row = db.scalar(select(Batch).where(Batch.public_id == public_id, _visible(db, caller)))
    if row is None:
        raise _not_found()
    return row


WAITS_FOR_WINDOW = ("validating", "in_progress")   # the statuses in which a batch may still start lines


def _waiting(b: Batch, window: Optional[dict], opens) -> dict:
    """`waiting_for_window`: the batch may still start lines and the run window is closed now; then `window_opens_at`
    (Unix seconds) and `window_tz` (the window's time zone) say when it opens; both null otherwise."""
    waiting = opens is not None and b.status in WAITS_FOR_WINDOW
    return {"waiting_for_window": waiting, "window_opens_at": int(opens.timestamp()) if waiting else None,
            "window_tz": window["tz"] if waiting else None}


def _rows_out(db: DbSession, rows: list[Batch], caller: Caller, detail: bool = False) -> list[dict]:
    def by_id(model, ids) -> dict:
        ids = {i for i in ids if i}
        return {r.id: r for r in db.scalars(select(model).where(model.id.in_(ids))).all()} if ids else {}

    keys, users = by_id(ApiKey, (b.key_id for b in rows)), by_id(User, (b.user_id for b in rows))
    teams = by_id(Team, (b.team_id for b in rows))
    ids = gbatches.file_ids(db, rows)
    files = by_id(BatchFile, (i for b in rows for i in (b.output_file_id, b.error_file_id))) if detail else {}
    now = utcnow()
    # A batch that may still start lines waits while the admin's run window is closed (one clock, the server's).
    window = batchfiles.load_settings(db).run_window
    opens = batchfiles.window_opens_at(window, now)
    out = []
    for b in rows:
        k, u = keys.get(b.key_id), users.get(b.user_id)
        o = gbatches.batch_out(b, ids, gbatches.dispatcher.counts(b.id))
        o.update({
            # Rows outlive keys, people and teams: a name is null once its row is gone.
            "key": {"id": k.public_id if k else None, "name": k.name if k else None, "prefix": k.prefix if k else None},
            "user": {"id": b.user_id, "username": u.username if u else None} if b.user_id else None,
            "team": tm.brief(teams.get(b.team_id)) if b.team_id else None,
            "progress": gbatches.dispatcher.progress(b.id),
            "mine": b.user_id is not None and b.user_id == caller.user.id,
            **_waiting(b, window, opens),
        })
        if detail:
            for name, fid in (("output_file", b.output_file_id), ("error_file", b.error_file_id)):
                f = files.get(fid)
                o[name] = None if f is None else {
                    "id": f.public_id, "bytes": f.bytes, "lines": f.lines,
                    "expires_at": int(as_utc(f.expires_at).timestamp()),
                    "kept": f.deleted_at is None and as_utc(f.expires_at) > now}
        out.append(o)
    return out


@router.get("")
def list_batches(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    before: Optional[int] = Query(None, ge=1, description="Batches with an id below this (paging)."),
    everyone: bool = Query(False, description="Admins: everyone's batches."),
    team: Optional[str] = Query(None, max_length=64, description="A team's batches (admins and its managers)."),
    caller: Caller = Depends(current),
    db: DbSession = Depends(get_db),
):
    the_team = _usage_team(db, team, caller)
    admin = caller.user.role == "admin"
    stmt = select(Batch)
    if the_team is not None:
        stmt = stmt.where(Batch.team_id == the_team.id)
    elif not (everyone and admin):
        stmt = stmt.where(Batch.user_id == caller.user.id)
    if before:
        stmt = stmt.where(Batch.id < before)
    rows = db.scalars(stmt.order_by(Batch.id.desc()).limit(limit + 1)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    data = _rows_out(db, rows, caller)
    for o, b in zip(data, rows):
        o["row_id"] = b.id
    return {"batches": data, "next_before": rows[-1].id if more else None,
            "everyone": the_team is None and everyone and admin, "team": tm.brief(the_team),
            "teams": _usage_teams(db, caller), "is_admin": admin}


@router.get("/{public_id}")
def get_batch(public_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    return {"batch": _rows_out(db, [_find(db, caller, public_id)], caller, detail=True)[0]}


@router.post("/{public_id}/cancel")
def cancel_batch(public_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    try:
        row = gbatches.cancel_found(db, lambda: _find(db, caller, public_id))
    except GatewayError as e:
        raise fail(e.status, e.code, e.message)
    audit.record(db, "batch.cancelled", actor=caller.user, ip=caller.ip, batch=row.public_id,
                 owner=row.user_id, team=row.team_id)
    db.commit()
    gbatches.dispatcher.poke(sync=True)
    return {"batch": _rows_out(db, [row], caller, detail=True)[0]}


def _download(db: DbSession, caller: Caller, public_id: str, which: str) -> FileResponse:
    row = _find(db, caller, public_id)
    if row.user_id is None or row.user_id != caller.user.id:
        raise fail(403, "not_batch_owner", "Only the person whose API key made the batch downloads its results.")
    fid = row.output_file_id if which == "output" else row.error_file_id
    f = db.get(BatchFile, fid) if fid else None
    if f is None or f.deleted_at is not None or as_utc(f.expires_at) <= utcnow():
        raise fail(404, "batch_file_not_found", f"The batch has no {which} file now: not made yet, or no longer kept.")
    path = get_settings().data_dir / f.path
    if not path.is_file():
        raise fail(500, "file_content_missing", f"The content of {f.public_id} is missing on the server.")
    return FileResponse(path, media_type="application/jsonl", filename=f"{row.public_id}_{which}.jsonl")


@router.get("/{public_id}/output")
def download_output(public_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    return _download(db, caller, public_id, "output")


@router.get("/{public_id}/errors")
def download_errors(public_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    return _download(db, caller, public_id, "errors")
