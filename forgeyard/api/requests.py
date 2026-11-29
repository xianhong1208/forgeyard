"""The request log through the API (1.6.3, #40; forgeyard/gateway/requestlog.py).

`GET /api/requests`: rows, newest first, paged by id (`before`). Who sees which rows is the Usage page's rule: your
own (your keys and your Playground), everyone's for admins with ?everyone=true, a team's (its keys' requests) for
admins and the team's managers with ?team=<name>. Filters narrow that: time, key, person, model, deployment, machine,
status and error code. The client address is shown to admins only.

`GET /api/requests/settings` (admins): whether the log is on, how many days it keeps, whether it stores the client's
address. `PUT` changes them; each change is in the audit log (`request_log.settings_changed`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard import audit, teams as tm
from forgeyard.api.deps import Caller, current, fail, require_admin
from forgeyard.api.keys import _usage_team
from forgeyard.db import ApiKey, Deployment, Node, RequestLog, Team, User, as_utc, get_db
from forgeyard.gateway import requestlog

router = APIRouter(prefix="/api/requests", tags=["requests"])

DEFAULT_LIMIT = 100
MAX_LIMIT = 1000


def _names(db: DbSession, model, ids: set) -> dict:
    ids = {i for i in ids if i}
    return {r.id: r for r in db.scalars(select(model).where(model.id.in_(ids))).all()} if ids else {}


def _out(rows: list[RequestLog], db: DbSession, admin: bool) -> list[dict]:
    keys = _names(db, ApiKey, {r.key_id for r in rows})
    teams = _names(db, Team, {r.team_id for r in rows})
    users = _names(db, User, {r.user_id for r in rows})
    deps = _names(db, Deployment, {r.deployment_id for r in rows})
    nodes = _names(db, Node, {r.node_id for r in rows})
    out = []
    for r in rows:
        k, t, u, d, n = (keys.get(r.key_id), teams.get(r.team_id), users.get(r.user_id), deps.get(r.deployment_id),
                         nodes.get(r.node_id))
        out.append({
            "id": r.id, "at": as_utc(r.at), "request_id": r.request_id, "source": r.source,
            # Rows outlive keys, teams, people, deployments and machines: a name is null once its row is gone.
            "key": {"id": k.public_id if k else None, "name": k.name if k else None, "prefix": k.prefix if k else None}
            if r.key_id else None,
            "team": {"id": r.team_id, "name": t.name if t else None, "title": t.title if t else None}
            if r.team_id else None,
            "user": {"id": r.user_id, "username": u.username if u else None},
            "endpoint": r.endpoint, "model": r.model,
            "deployment": {"id": r.deployment_id, "name": d.name if d else None} if r.deployment_id else None,
            "machine": {"id": r.node_id, "name": n.name if n else None} if r.node_id else None,
            "replica_id": r.replica_id, "target": r.target, "tier": r.tier, "spilled": r.spilled, "stream": r.stream,
            "status": r.status, "error_code": r.error_code,
            "prompt_tokens": r.prompt_tokens, "completion_tokens": r.completion_tokens,
            "cached_tokens": r.cached_tokens, "reasoning_tokens": r.reasoning_tokens,
            "latency_ms": r.latency_ms, "first_byte_ms": r.first_byte_ms, "wait_ms": r.wait_ms,
            "bytes_in": r.bytes_in, "bytes_out": r.bytes_out, "cost_micros": r.cost_micros,
            **({"ip": r.ip} if admin else {}),
        })
    return out


@router.get("")
def list_requests(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    before: Optional[int] = Query(None, ge=1, description="Rows with an id below this (paging)."),
    since: Optional[datetime] = Query(None, description="Rows that ended at or after this time."),
    until: Optional[datetime] = Query(None, description="Rows that ended before this time."),
    everyone: bool = Query(False, description="Admins: everyone's rows."),
    team: Optional[str] = Query(None, max_length=64, description="A team's rows (admins and its managers)."),
    key: Optional[str] = Query(None, max_length=64, description="An API key's id."),
    user: Optional[str] = Query(None, max_length=64, description="A person's username."),
    model: Optional[str] = Query(None, max_length=128),
    deployment: Optional[int] = Query(None, ge=1),
    machine: Optional[int] = Query(None, ge=1),
    status: Optional[int] = Query(None, ge=100, le=599),
    error_code: Optional[str] = Query(None, max_length=48),
    caller: Caller = Depends(current),
    db: DbSession = Depends(get_db),
):
    the_team = _usage_team(db, team, caller)
    admin = caller.user.role == "admin"
    stmt = select(RequestLog).order_by(RequestLog.id.desc()).limit(limit + 1)
    if the_team is not None:
        stmt = stmt.where(RequestLog.team_id == the_team.id)
    elif not (everyone and admin):
        stmt = stmt.where(RequestLog.user_id == caller.user.id)   # your keys and your Playground, as on Usage
    nothing = False
    if key is not None:
        k = db.scalar(select(ApiKey).where(ApiKey.public_id == key))
        nothing = k is None
        stmt = stmt.where(RequestLog.key_id == (k.id if k else -1))
    if user is not None:
        u = db.scalar(select(User).where(User.username == user.strip().lower()))
        nothing = nothing or u is None
        stmt = stmt.where(RequestLog.user_id == (u.id if u else -1))
    for column, value in ((RequestLog.model, model), (RequestLog.deployment_id, deployment),
                          (RequestLog.node_id, machine), (RequestLog.status, status),
                          (RequestLog.error_code, error_code)):
        if value is not None:
            stmt = stmt.where(column == value)
    if before:
        stmt = stmt.where(RequestLog.id < before)
    if since is not None:
        stmt = stmt.where(RequestLog.at >= as_utc(since).astimezone(timezone.utc))
    if until is not None:
        stmt = stmt.where(RequestLog.at < as_utc(until).astimezone(timezone.utc))
    rows = [] if nothing else db.scalars(stmt).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "requests": _out(rows, db, admin),
        "next_before": rows[-1].id if more else None,
        "everyone": the_team is None and everyone and admin,
        "team": tm.brief(the_team),
        "is_admin": admin,
        "settings": requestlog.current.value.out(),
        # Since this server started: rows the full memory queue dropped (the requests were answered and are in Usage).
        "not_logged": requestlog.queue.drops(),
    }


class SettingsIn(BaseModel):
    enabled: Optional[bool] = None
    retention_days: Optional[int] = Field(default=None, ge=1, le=requestlog.MAX_RETENTION_DAYS)
    ip: Optional[bool] = None


@router.get("/settings")
def get_settings_(_: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    return {"settings": requestlog.load_settings(db).out(), "max_retention_days": requestlog.MAX_RETENTION_DAYS}


@router.put("/settings")
def set_settings(body: SettingsIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    """A field left out keeps its value. Turning the client address on takes effect for requests that end after it."""
    before = requestlog.load_settings(db)
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise fail(422, "nothing_to_change", "Send enabled, retention_days or ip.")
    after = requestlog.LogSettings(**{**before.out(), **changes})
    if after != before:
        requestlog.save_settings(db, after, caller.user.username)
        audit.record(db, "request_log.settings_changed", actor=caller.user, ip=caller.ip, before=before.out(),
                     after=after.out())
        db.commit()
    requestlog.current.refresh(db)
    return {"settings": requestlog.current.value.out(), "max_retention_days": requestlog.MAX_RETENTION_DAYS}
