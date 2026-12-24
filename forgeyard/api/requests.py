"""The request log through the API (1.6.3, #40; forgeyard/gateway/requestlog.py).

`GET /api/requests`: rows, newest first, paged by id (`before`). Who sees which rows is the Usage page's rule: your
own (your keys and your Playground), everyone's for admins with ?everyone=true, a team's (its keys' requests) for
admins and the team's managers with ?team=<name>. Filters narrow that: time, key, person, model, deployment, machine,
status (or every error), error code and batch (1.6.6: `batch=<batch id>`, its lines), or `key=none`: the requests refused before a key was checked (key 0, person 0,
no team: admins see them with ?everyone=true, nobody else ever does). The client address is shown to admins only.

`GET /api/requests/{request_id}`: the row of one X-Request-Id, among every row the caller may see (their own, the
teams they manage, everyone's for admins); 404 `request_not_found` otherwise, whether it never existed, was pruned or
is someone else's.

`GET /api/requests/download?format=csv|jsonl`: the current filter as a file, at most MAX_DOWNLOAD rows (the newest),
each row through `requestlog.export_row` (the serialiser an extension's export uses too), so the two formats agree
field for field; the client address is left out for anyone but admins. Every download is in the audit log
(`request_log.downloaded`, with the filter and how many rows, never the rows).

`GET /api/requests/settings` (admins): whether the log is on, how many days it keeps, whether it stores the client's
address. `PUT` changes them; each change is in the audit log (`request_log.settings_changed`).
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DbSession

from forgeyard import audit, extensions, teams as tm
from forgeyard.api.deps import Caller, current, fail, require_admin
from forgeyard.api.keys import _usage_team, _usage_teams
from forgeyard.machines import sight
from forgeyard.db import ApiKey, Batch, Deployment, Node, RequestLog, Team, User, as_utc, get_db, new_session
from forgeyard.gateway import requestlog
from forgeyard.gateway.usage import target_info

router = APIRouter(prefix="/api/requests", tags=["requests"])

DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
MAX_DOWNLOAD = 100_000      # rows in one download (the newest of the filter)
DOWNLOAD_PAGE = 2_000       # rows read at a time while a download is sent
# A request id names the time its request started; its row is written when the answer ended. The lookup reads only
# rows that ended in this window around that time (the index on `at`), never the whole table.
LOOKUP_BEFORE = timedelta(minutes=1)
LOOKUP_AFTER = timedelta(days=1)
NO_KEY = "none"             # ?key=none: requests refused before a key was checked (key 0, person 0)
# CSV cells a spreadsheet would read as a formula start with one of these (only text cells are guarded).
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


@dataclass
class Names:
    """What the ids of some rows name, by id: keys, teams, people, deployments, machines (rows of forgeyard.db), and
    a provider model's "<provider>/<model>" by target ("pm:<id>"; only provider models that still exist)."""

    keys: dict
    teams: dict
    users: dict
    deployments: dict
    machines: dict
    targets: dict
    batches: dict = None     # 1.6.6 (#192): a batch line's batch id, by its row id


def names_for(db: DbSession, rows) -> Names:
    """The names of what `rows` point at, in six queries."""
    def by_id(model, ids) -> dict:
        ids = {i for i in ids if i}
        return {r.id: r for r in db.scalars(select(model).where(model.id.in_(ids))).all()} if ids else {}

    rows = list(rows)
    return Names(keys=by_id(ApiKey, (r.key_id for r in rows)), teams=by_id(Team, (r.team_id for r in rows)),
                 users=by_id(User, (r.user_id for r in rows)),
                 deployments=by_id(Deployment, (r.deployment_id for r in rows)),
                 machines=by_id(Node, (r.node_id for r in rows)),
                 batches=dict(db.execute(select(Batch.id, Batch.public_id).where(Batch.id.in_(
                     {r.batch_id for r in rows if r.batch_id}))).all()) if any(r.batch_id for r in rows) else {},
                 targets={t: i.name for t, i in target_info(db, {r.target for r in rows}).items()
                          if t.startswith("pm:") and i.provider_id.startswith("p:")})


_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def id_time(request_id: str) -> Optional[datetime]:
    """When an X-Request-Id was made (its first ten characters), or None when it is not one of ours (requestlog.new_id:
    26 Crockford base32 characters, the first one 0-7)."""
    if len(request_id) != 26 or any(c not in _CROCKFORD for c in request_id) or request_id[0] not in "01234567":
        return None
    ms = 0
    for ch in request_id[:10]:
        ms = ms * 32 + _CROCKFORD.index(ch)
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def _out(rows: list[RequestLog], db: DbSession, admin: bool, view: sight.Sight = sight.EVERYTHING) -> list[dict]:
    n = names_for(db, rows)
    out = []
    for r in rows:
        k, t, u = n.keys.get(r.key_id), n.teams.get(r.team_id), n.users.get(r.user_id)
        d, m = n.deployments.get(r.deployment_id), n.machines.get(r.node_id)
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
            # 1.7.1 (#465): null for a machine the caller does not see.
            "machine": {"id": r.node_id, "name": m.name if m else None} if r.node_id and view.sees(r.node_id) else None,
            "replica_id": r.replica_id, "target": r.target, "target_name": n.targets.get(r.target),
            "tier": r.tier, "spilled": r.spilled, "stream": r.stream,
            "status": r.status, "error_code": r.error_code,
            "prompt_tokens": r.prompt_tokens, "completion_tokens": r.completion_tokens,
            "cached_tokens": r.cached_tokens, "reasoning_tokens": r.reasoning_tokens,
            "latency_ms": r.latency_ms, "first_byte_ms": r.first_byte_ms, "wait_ms": r.wait_ms,
            "bytes_in": r.bytes_in, "bytes_out": r.bytes_out, "cost_micros": r.cost_micros,
            "batch_id": n.batches.get(r.batch_id) if r.batch_id else None,
            **({"ip": r.ip} if admin else {}),
        })
    return out


@dataclass
class Filter:
    """The query of the page, the download and the API: whose rows, then what narrows them."""

    since: Optional[datetime]
    until: Optional[datetime]
    everyone: bool
    team: Optional[str]
    key: Optional[str]
    user: Optional[str]
    model: Optional[str]
    deployment: Optional[int]
    machine: Optional[int]
    status: Optional[int]
    errors: bool
    error_code: Optional[str]
    batch: Optional[str] = None

    def given(self) -> dict:
        """The filter as it was asked for (for the audit log)."""
        out = {k: v for k, v in self.__dict__.items() if v not in (None, False)}
        for k in ("since", "until"):
            if k in out:
                out[k] = as_utc(out[k]).astimezone(timezone.utc).isoformat()
        return out


def the_filter(
    since: Optional[datetime] = Query(None, description="Rows that ended at or after this time."),
    until: Optional[datetime] = Query(None, description="Rows that ended before this time."),
    everyone: bool = Query(False, description="Admins: everyone's rows."),
    team: Optional[str] = Query(None, max_length=64, description="A team's rows (admins and its managers)."),
    key: Optional[str] = Query(None, max_length=64, description="An API key's id, or `none`: requests refused before "
                                                                 "a key was checked (admins, with everyone=true)."),
    user: Optional[str] = Query(None, max_length=64, description="A person's username."),
    model: Optional[str] = Query(None, max_length=128),
    deployment: Optional[int] = Query(None, ge=1),
    machine: Optional[int] = Query(None, ge=1),
    status: Optional[int] = Query(None, ge=100, le=599),
    errors: bool = Query(False, description="Only answers with a status of 400 or above."),
    error_code: Optional[str] = Query(None, max_length=48),
    batch: Optional[str] = Query(None, max_length=40, description="A batch's id: its lines (1.6.6)."),
) -> Filter:
    return Filter(since, until, everyone, team, key, user, model, deployment, machine, status, errors, error_code,
                  batch)


@dataclass
class Scoped:
    stmt: object              # select(RequestLog) with every condition, unordered
    nothing: bool             # a key or person that does not exist: no rows, without asking the database
    team: Optional[Team]
    everyone: bool
    admin: bool


def _scoped(db: DbSession, f: Filter, caller: Caller) -> Scoped:
    the_team = _usage_team(db, f.team, caller)
    admin = caller.user.role == "admin"
    stmt = select(RequestLog)
    if the_team is not None:
        stmt = stmt.where(RequestLog.team_id == the_team.id)
    elif not (f.everyone and admin):
        stmt = stmt.where(RequestLog.user_id == caller.user.id)   # your keys and your Playground, as on Usage
    nothing = False
    if f.key == NO_KEY:   # 1.6.3: requests refused before a key was checked (only admins' everyone has them)
        stmt = stmt.where(RequestLog.key_id == 0, RequestLog.user_id == 0, RequestLog.source == "api")
    elif f.key is not None:
        k = db.scalar(select(ApiKey).where(ApiKey.public_id == f.key))
        nothing = k is None
        stmt = stmt.where(RequestLog.key_id == (k.id if k else -1))
    if f.user is not None:
        u = db.scalar(select(User).where(User.username == f.user.strip().lower()))
        nothing = nothing or u is None
        stmt = stmt.where(RequestLog.user_id == (u.id if u else -1))
    if f.batch is not None:
        b = db.scalar(select(Batch.id).where(Batch.public_id == f.batch.strip()))
        nothing = nothing or b is None
        stmt = stmt.where(RequestLog.batch_id == (b if b is not None else -1))
    for column, value in ((RequestLog.model, f.model), (RequestLog.deployment_id, f.deployment),
                          (RequestLog.node_id, f.machine), (RequestLog.status, f.status),
                          (RequestLog.error_code, f.error_code)):
        if value is not None:
            stmt = stmt.where(column == value)
    if f.machine is not None and not sight.for_caller(db, caller).sees(f.machine):
        nothing = True   # 1.7.1 (#465): a machine the caller does not see answers nothing, as a missing one
    if f.errors:
        stmt = stmt.where(RequestLog.status >= 400)
    if f.since is not None:
        stmt = stmt.where(RequestLog.at >= as_utc(f.since).astimezone(timezone.utc))
    if f.until is not None:
        stmt = stmt.where(RequestLog.at < as_utc(f.until).astimezone(timezone.utc))
    return Scoped(stmt, nothing, the_team, the_team is None and f.everyone and admin, admin)


@router.get("")
def list_requests(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    before: Optional[int] = Query(None, ge=1, description="Rows with an id below this (paging)."),
    f: Filter = Depends(the_filter),
    caller: Caller = Depends(current),
    db: DbSession = Depends(get_db),
):
    s = _scoped(db, f, caller)
    stmt = s.stmt.order_by(RequestLog.id.desc()).limit(limit + 1)
    if before:
        stmt = stmt.where(RequestLog.id < before)
    rows = [] if s.nothing else db.scalars(stmt).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "requests": _out(rows, db, s.admin, sight.for_caller(db, caller)),
        "next_before": rows[-1].id if more else None,
        "everyone": s.everyone,
        "team": tm.brief(s.team),
        # The teams whose rows the caller may ask for (admins: every team), as on Usage.
        "teams": _usage_teams(db, caller),
        "is_admin": s.admin,
        "settings": requestlog.current.value.out(),
        # Since this server started: rows the full memory queue dropped (the requests were answered and are in Usage).
        "not_logged": requestlog.queue.drops(),
        # Admins: requests refused before a key was checked that got no row (over UNKEYED_PER_MINUTE in a minute).
        "unkeyed_not_logged": requestlog.unkeyed.out() if s.admin else None,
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
        extensions.registry.setting_changed("request log")   # 1.8.0 (#196): the other servers read it again
    requestlog.current.refresh(db)
    return {"settings": requestlog.current.value.out(), "max_retention_days": requestlog.MAX_RETENTION_DAYS}


# ------------------------------------------------------------------ the download
def _csv_cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str) and v.startswith(_FORMULA):
        return "'" + v
    return str(v)


def fields(admin: bool) -> list[str]:
    """The download's columns: export_row's, in its order, without the client address for anyone but admins."""
    return ["row_id", *(c for c in requestlog.COLUMNS if admin or c != "ip")]


def _csv(rows: list[dict], header: Optional[list[str]], columns: list[str]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    if header:
        w.writerow(header)
    for r in rows:
        w.writerow([_csv_cell(r[k]) for k in columns])
    return buf.getvalue()


def _jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)


@router.get("/download")
def download(
    fmt: str = Query("csv", alias="format", pattern="^(csv|jsonl)$"),
    f: Filter = Depends(the_filter),
    caller: Caller = Depends(current),
    db: DbSession = Depends(get_db),
):
    """The newest MAX_DOWNLOAD rows of the filter, newest first. X-Forgeyard-Rows says how many; X-Forgeyard-More is
    true when the filter has older rows that the file leaves out."""
    s = _scoped(db, f, caller)
    top = None if s.nothing else db.scalar(s.stmt.with_only_columns(func.max(RequestLog.id)))
    if top is None:
        n = more = 0
    else:
        bounded = s.stmt.where(RequestLog.id <= top)
        counted = db.scalar(select(func.count()).select_from(
            bounded.with_only_columns(RequestLog.id).order_by(RequestLog.id.desc()).limit(MAX_DOWNLOAD + 1).subquery()))
        n, more = min(counted, MAX_DOWNLOAD), counted > MAX_DOWNLOAD
    audit.record(db, "request_log.downloaded", actor=caller.user, ip=caller.ip, format=fmt, rows=n, more=bool(more),
                 filter=f.given())
    db.commit()
    admin = s.admin
    stmt = None if top is None else s.stmt.where(RequestLog.id <= top)

    columns = fields(admin)
    view = sight.for_caller(db, caller)

    def chunks():
        if fmt == "csv":
            yield _csv([], columns, columns)
        if stmt is None:
            return
        left, last = n, None
        own = new_session()
        try:
            while left > 0:
                page = stmt.order_by(RequestLog.id.desc()).limit(min(DOWNLOAD_PAGE, left))
                if last is not None:
                    page = page.where(RequestLog.id < last)
                rows = own.scalars(page).all()
                if not rows:
                    break
                out = []
                for r in rows:
                    d = requestlog.export_row(r)
                    if not admin:
                        d.pop("ip", None)   # the client address is for admins only, as on the page
                    if not view.sees(d.get("node_id")):
                        d["node_id"] = None   # 1.7.1 (#465): a machine the caller does not see
                    out.append(d)
                yield _csv(out, None, columns) if fmt == "csv" else _jsonl(out)
                left -= len(rows)
                last = rows[-1].id
                own.expunge_all()
        finally:
            own.close()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    name = f"forgeyard-requests-{stamp}.{'csv' if fmt == 'csv' else 'jsonl'}"
    media = "text/csv; charset=utf-8" if fmt == "csv" else "application/x-ndjson"
    return StreamingResponse(chunks(), media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{name}"', "X-Forgeyard-Rows": str(n),
        "X-Forgeyard-More": "true" if more else "false", "Cache-Control": "no-store"})


# ------------------------------------------------------------------ one request by its id
@router.get("/{request_id}")
def find_request(request_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """The row of an X-Request-Id, if the caller may see it: their own, a team they manage, or (admins) anyone's."""
    rid = request_id.strip().upper()
    started = id_time(rid)
    if started is None:
        raise fail(422, "bad_request_id", "A request id is 26 letters and digits, as in the X-Request-Id header.")
    stmt = select(RequestLog).where(RequestLog.at >= started - LOOKUP_BEFORE, RequestLog.at < started + LOOKUP_AFTER,
                                    RequestLog.request_id == rid)
    admin = caller.user.role == "admin"
    if not admin:
        managed = tm.managed_ids(db, caller.user)
        stmt = stmt.where(or_(RequestLog.user_id == caller.user.id, RequestLog.team_id.in_(managed))
                          if managed else RequestLog.user_id == caller.user.id)
    row = db.scalars(stmt.limit(1)).first()
    if row is None:
        raise fail(404, "request_not_found", "No request with this id that you may see. Rows are kept "
                   f"{requestlog.current.value.retention_days} days.")
    return {"request": _out([row], db, admin, sight.for_caller(db, caller))[0], "settings": requestlog.current.value.out()}
