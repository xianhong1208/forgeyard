"""Notification channels and what was sent (1.6.4, #191). Admins only, except the alerts and their stream (1.8.2,
#479): operators get the alerts about the machines they see and the deployments they manage.

A channel's secrets (webhook URLs with their token, bot and access tokens, the SMTP password, a webhook's signing
secret and header values, the PagerDuty routing key) are write-only: stored encrypted, never answered (only their last
four characters, or only that they are set), never logged or audited. Changing a channel keeps a secret that is not
sent again; an empty value removes an optional one. A change of address to another origin (or another mail server,
port or encryption) drops the stored secrets the same change does not send again (1.6.5): the answer lists them
under `dropped_secrets`, and a required one not sent again is refused with 422 secret_needed_for_new_address.

    GET    /api/notify/channels               the channels and the kinds a channel can be
    POST   /api/notify/channels               add one
    PATCH  /api/notify/channels/{id}          change one
    DELETE /api/notify/channels/{id}          delete one (and its sent log)
    POST   /api/notify/channels/{id}/test     send a test message now and wait for the answer (10 s at most); 409
                                              notify_off with FORGEYARD_NOTIFY=off
    GET    /api/notify/deliveries             what was sent, newest first (30 days)
    GET    /api/notify/kinds                  the event kinds: on or off, threshold, the channels that take each
    PATCH  /api/notify/kinds/{kind}           turn a kind on or off, change its threshold or its channels
    GET    /api/notify/alerts                 the alerts now (pending and firing; `state=all` adds those resolved in
                                              the last 30 days); admins and operators (1.8.2)
    GET    /api/notify/alerts/stream          the same, live: Server-Sent Events (forgeyard/notify/live.py); admins
                                              and operators
    POST   /api/notify/alerts/{id}/mute       mute one alert for 1, 8 or 24 hours (0: unmute)
    POST   /api/notify/alerts/{id}/ack        mark a firing alert as handled (1.8.2): who and when show to everyone
                                              watching; 409 not_firing for one that is not firing
    GET    /api/notify/heartbeat              the heartbeat ping URL (its hint only) and this server's last results
    PUT    /api/notify/heartbeat              set it ({"url", "inside_network"}; no url: keep it, change the rest)
    DELETE /api/notify/heartbeat              remove it: no ping goes out any more

A channel also has `kinds` (the event kinds it takes; null: every kind that is on) and `quiet` (one daily window,
{"start": "22:00", "end": "07:00", "tz": "Asia/Taipei"}, that holds warnings and info for a summary at its end).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession, selectinload

from forgeyard import audit, notify
from forgeyard.api.deps import Caller, current, fail, require_admin
from forgeyard.db import NotifyAlert, NotifyChannel, NotifyDelivery, get_db, new_session, utcnow
from forgeyard.notify import channels, events, heartbeat, kinds as kinds_mod, live, outbox

router = APIRouter(prefix="/api/notify", tags=["notifications"])

# Any printable name of 1 to 64 characters (any language), without spaces at either end.
NAME_RE = r"^\S(?:[^\x00-\x1f\x7f]{0,62}\S)?$"
STATUSES = ("pending", "failed", "sent", "dropped")


class ChannelIn(BaseModel):
    name: str = Field(pattern=NAME_RE)
    kind: str = Field(max_length=16)
    language: str = "en"
    inside_network: bool = False
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    secret: dict[str, Any] = Field(default_factory=dict)
    # 1.6.4 PR 2: the event kinds it takes (null: every kind that is on) and a daily quiet window.
    kinds: Optional[list[str]] = None
    quiet: Optional[dict[str, Any]] = None


class ChannelPatch(BaseModel):
    name: Optional[str] = Field(default=None, pattern=NAME_RE)
    language: Optional[str] = None
    inside_network: Optional[bool] = None
    enabled: Optional[bool] = None
    # Replaces the settings that are not secret, when given.
    config: Optional[dict[str, Any]] = None
    # Merged into the stored secrets: a value replaces, "" (or {} for headers) removes an optional one, absent keeps.
    secret: Optional[dict[str, Any]] = None
    # Given (null included): replaces what is stored.
    kinds: Optional[list[str]] = None
    quiet: Optional[dict[str, Any]] = None


TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _quiet(value: Optional[dict]) -> Optional[dict]:
    """A quiet window checked: start and end as HH:MM (different), a time zone name (UTC when left out)."""
    if value is None:
        return None
    start, end, tz = value.get("start"), value.get("end"), value.get("tz") or "UTC"
    if not isinstance(start, str) or not TIME_RE.match(start) or not isinstance(end, str) or not TIME_RE.match(end):
        raise fail(422, "bad_quiet", "quiet: start and end as HH:MM, e.g. 22:00 and 07:00.", field="quiet")
    if start == end:
        raise fail(422, "bad_quiet", "quiet: the start and the end must differ.", field="quiet")
    try:
        if not isinstance(tz, str) or len(tz) > 64:
            raise ValueError
        ZoneInfo(tz)
    except (ValueError, ZoneInfoNotFoundError):
        raise fail(422, "bad_quiet", "quiet: tz must be a time zone name, e.g. Asia/Taipei or UTC.", field="quiet") \
            from None
    return {"start": start, "end": end, "tz": tz}


def _kinds(value: Optional[list]) -> Optional[list]:
    if value is None:
        return None
    known = kinds_mod.catalog()
    out = []
    for k in value:
        if k not in known:
            raise fail(422, "bad_kind", f"kinds: there is no event kind {str(k)[:60]}.", field="kinds")
        if k not in out:
            out.append(k)
    return out


def _secret(c: NotifyChannel) -> dict:
    try:
        return json.loads(c.secret) if c.secret else {}
    except ValueError:
        return {}


def channel_out(c: NotifyChannel) -> dict:
    kind = channels.KINDS.get(c.kind)
    return {"id": c.id, "name": c.name, "kind": c.kind, "kind_label": kind.label if kind else c.kind,
            "language": c.language, "inside_network": c.inside_network, "enabled": c.enabled,
            "config": dict(c.config or {}), "secret_hints": channels.hints(c.kind, _secret(c)),
            "cap_per_minute": kind.cap if kind else None, "created_by": c.created_by, "created_at": c.created_at,
            "updated_at": c.updated_at, "last_ok_at": c.last_ok_at, "last_error_at": c.last_error_at,
            "last_error": c.last_error, "kinds": c.kinds, "quiet": c.quiet}


def kinds_out() -> list[dict]:
    return [{"kind": k.name, "label": k.label, "cap_per_minute": k.cap, "secrets": list(k.secrets),
             "required_secrets": list(k.required_secrets), "defaults": dict(k.defaults)} for k in channels.KINDS.values()]


def _get(db: DbSession, channel_id: int) -> NotifyChannel:
    c = db.get(NotifyChannel, channel_id)
    if c is None:
        raise fail(404, "not_found", "No such channel.")
    return c


def _taken(db: DbSession, name: str, but: Optional[int] = None) -> None:
    q = select(NotifyChannel.id).where(NotifyChannel.name == name)
    if but is not None:
        q = q.where(NotifyChannel.id != but)
    if db.scalar(q) is not None:
        raise fail(409, "name_taken", f"A channel named {name} already exists.")


def _language(value: str) -> str:
    if value not in channels.LANGUAGES:
        raise fail(422, "bad_language", f"language: one of {', '.join(channels.LANGUAGES)}.")
    return value


def _clean(kind: str, config: dict, secret: dict, inside: bool) -> tuple[dict, dict]:
    try:
        return channels.clean(kind, config, secret, inside=inside)
    except channels.ChannelError as e:
        code = "bad_kind" if e.field == "kind" else "bad_setting"
        raise fail(422, code, e.message, field=e.field) from None


@router.get("/channels")
def list_channels(_: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    rows = db.scalars(select(NotifyChannel).order_by(NotifyChannel.name)).all()
    return {"channels": [channel_out(c) for c in rows], "kinds": kinds_out(), "languages": list(channels.LANGUAGES)}


@router.post("/channels", status_code=201)
def create_channel(body: ChannelIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    name = body.name.strip()
    _taken(db, name)
    language = _language(body.language)
    config, secret = _clean(body.kind, body.config, body.secret, body.inside_network)
    takes, quiet = _kinds(body.kinds), _quiet(body.quiet)
    now = utcnow()
    c = NotifyChannel(name=name, kind=body.kind, config=config, secret=json.dumps(secret) if secret else None,
                      language=language, inside_network=body.inside_network, enabled=body.enabled,
                      created_by=caller.user.username, created_at=now, updated_at=now, kinds=takes, quiet=quiet)
    db.add(c)
    db.flush()
    audit.record(db, "notify.channel_created", actor=caller.user, target=name, ip=caller.ip, channel_id=c.id,
                 kind=c.kind, language=language, inside_network=body.inside_network or None,
                 enabled=None if body.enabled else False, secrets=sorted(secret) or None, kinds=takes, quiet=quiet)
    db.commit()
    return {"channel": channel_out(c)}


@router.patch("/channels/{channel_id}")
def change_channel(channel_id: int, body: ChannelPatch, caller: Caller = Depends(require_admin),
                   db: DbSession = Depends(get_db)):
    c = _get(db, channel_id)
    fields = body.model_fields_set
    changes: dict[str, Any] = {}
    if "name" in fields and body.name and body.name.strip() != c.name:
        _taken(db, body.name.strip(), c.id)
        changes["name"] = {"before": c.name, "after": body.name.strip()}
        c.name = body.name.strip()
    if "language" in fields and body.language is not None and body.language != c.language:
        changes["language"] = {"before": c.language, "after": _language(body.language)}
        c.language = body.language
    if "enabled" in fields and body.enabled is not None and body.enabled != c.enabled:
        changes["enabled"] = {"before": c.enabled, "after": body.enabled}
        c.enabled = body.enabled
    if "kinds" in fields and _kinds(body.kinds) != c.kinds:
        changes["kinds"] = {"before": c.kinds, "after": _kinds(body.kinds)}
        c.kinds = _kinds(body.kinds)
    if "quiet" in fields and _quiet(body.quiet) != c.quiet:
        changes["quiet"] = {"before": c.quiet, "after": _quiet(body.quiet)}
        c.quiet = _quiet(body.quiet)
    inside = body.inside_network if "inside_network" in fields and body.inside_network is not None else c.inside_network
    stored = _secret(c)
    sent = dict(body.secret or {})
    config = body.config if "config" in fields and body.config is not None else dict(c.config or {})
    new_config, new_secret = _clean(c.kind, config, {**stored, **sent}, inside)
    dropped: list[str] = []
    if channels.moved(c.kind, c.config or {}, new_config):
        # 1.6.5: the stored secrets belong to the old address; only those sent with this change go to the new one.
        dropped = sorted(k for k in stored if k not in sent)
        try:
            new_config, new_secret = channels.clean(c.kind, config, sent, inside=inside)
        except channels.ChannelError as e:
            if e.field in dropped:
                raise fail(422, "secret_needed_for_new_address",
                           f"{e.field}: the address changed, so give {e.field} again. A stored secret is never sent "
                           "to a new address.", field=e.field) from None
            raise fail(422, "bad_setting", e.message, field=e.field) from None
    if inside != c.inside_network:
        changes["inside_network"] = {"before": c.inside_network, "after": inside}
        c.inside_network = inside
    if new_config != (c.config or {}):
        changes["config"] = sorted(k for k in set(new_config) | set(c.config or {})
                                   if new_config.get(k) != (c.config or {}).get(k))
        c.config = new_config
    if new_secret != stored:
        # Which secrets changed, never their values.
        changes["secrets"] = {k: "removed" if k not in new_secret else "set" if k not in stored else "replaced"
                              for k in sorted(set(new_secret) | set(stored)) if new_secret.get(k) != stored.get(k)}
        c.secret = json.dumps(new_secret) if new_secret else None
    if dropped:
        changes["secrets_dropped_for_new_address"] = dropped
    if changes:
        c.updated_at = utcnow()
        audit.record(db, "notify.channel_changed", actor=caller.user, target=c.name, ip=caller.ip, channel_id=c.id,
                     changes=changes)
    db.commit()
    return {"channel": channel_out(c), "dropped_secrets": dropped}


@router.delete("/channels/{channel_id}")
def delete_channel(channel_id: int, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    c = _get(db, channel_id)
    name, kind = c.name, c.kind
    db.delete(c)
    audit.record(db, "notify.channel_deleted", actor=caller.user, target=name, ip=caller.ip, channel_id=channel_id,
                 kind=kind)
    db.commit()
    return {"ok": True}


def _audit_test(caller: Caller, channel_id: int, result: dict) -> None:
    db = new_session()
    try:
        c = db.get(NotifyChannel, channel_id)
        audit.record(db, "notify.channel_tested", actor=caller.user, target=c.name if c else None, ip=caller.ip,
                     channel_id=channel_id, ok=result["ok"], code=result.get("code"))
        db.commit()
    finally:
        db.close()


@router.post("/channels/{channel_id}/test")
async def test_channel(channel_id: int, caller: Caller = Depends(require_admin)):
    """Send a test message now (even to a channel that is turned off, to check it first) and answer how it went.
    409 notify_off on a server started with FORGEYARD_NOTIFY=off: nothing is sent or recorded."""
    if not notify.sending():
        raise fail(409, notify.OFF_CODE, notify.OFF_REASON + " Start it without FORGEYARD_NOTIFY=off to send.")
    result = await outbox.send_test(channel_id, caller.user.username)
    if result is None:
        raise fail(404, "not_found", "No such channel.")
    await asyncio.to_thread(_audit_test, caller, channel_id, result)
    return result


@router.get("/deliveries")
def list_deliveries(channel_id: Optional[int] = None, status: Optional[str] = None,
                    before: Optional[int] = Query(default=None, ge=1), limit: int = Query(default=50, ge=1, le=200),
                    _: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    """The sent log, newest first; `before`: the `next_before` of the last page."""
    if status is not None and status not in STATUSES:
        raise fail(422, "bad_status", f"status: one of {', '.join(STATUSES)}.")
    q = select(NotifyDelivery, NotifyChannel.name, NotifyChannel.kind).join(
        NotifyChannel, NotifyChannel.id == NotifyDelivery.channel_id)
    if channel_id is not None:
        q = q.where(NotifyDelivery.channel_id == channel_id)
    if status is not None:
        q = q.where(NotifyDelivery.status == status)
    if before is not None:
        q = q.where(NotifyDelivery.id < before)
    rows = db.execute(q.order_by(NotifyDelivery.id.desc()).limit(limit + 1)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    counts = dict(db.execute(select(NotifyDelivery.status, func.count()).group_by(NotifyDelivery.status)).all())
    ids = {d.alert_id for d, _, _ in rows if d.alert_id is not None}
    alerts = {a.id: a for a in db.scalars(select(NotifyAlert).where(NotifyAlert.id.in_(ids)))} if ids else {}
    return {"deliveries": [_delivery_out(d, name, kind, alerts.get(d.alert_id)) for d, name, kind in rows],
            "next_before": rows[-1][0].id if more else None,
            "counts": {s: counts.get(s, 0) for s in STATUSES}, "kept_days": outbox.KEEP.days}


def _delivery_out(d: NotifyDelivery, name: str, kind: str, alert: Optional[NotifyAlert] = None) -> dict:
    waiting = d.status in ("pending", "failed")
    return {"id": d.id, "channel_id": d.channel_id, "channel": name, "kind": kind, "alert_id": d.alert_id,
            "alert_kind": alert.kind if alert is not None else None,
            "alert_scope": alert.scope if alert is not None else None,
            "event": d.event, "status": d.status, "attempts": d.attempts, "created_at": d.created_at,
            "sent_at": d.sent_at, "next_at": d.next_at if waiting else None, "error": d.error}



# ------------------------------------------------------------------ event kinds
class KindPatch(BaseModel):
    on: Optional[bool] = None
    threshold: Optional[float] = None
    # The channels that take this kind (ids): replaces the list.
    channels: Optional[list[int]] = None


def kinds_report(db: DbSession) -> dict:
    on = kinds_mod.load(db)
    rows = db.scalars(select(NotifyChannel).order_by(NotifyChannel.name)).all()
    out = []
    for k in on.kinds.values():
        item = k.out(on)
        item["channels"] = [c.id for c in rows if events.takes(c, k.name)]
        out.append(item)
    return {"kinds": out, "channels": [{"id": c.id, "name": c.name, "kind": c.kind, "enabled": c.enabled}
                                       for c in rows]}


@router.get("/kinds")
def list_kinds(_: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    return kinds_report(db)


@router.patch("/kinds/{kind}")
def change_kind(kind: str, body: KindPatch, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    try:
        changes = kinds_mod.change(db, kind, on=body.on, threshold=body.threshold, by=caller.user.username)
    except kinds_mod.SettingError as e:
        raise fail(404 if e.field == "kind" else 422, "not_found" if e.field == "kind" else "bad_threshold",
                   e.message, field=e.field) from None
    if body.channels is not None:
        rows = db.scalars(select(NotifyChannel)).all()
        known = {c.id for c in rows}
        unknown = sorted(set(body.channels) - known)
        if unknown:
            raise fail(422, "bad_channel", f"channels: no channel {unknown[0]}.", field="channels")
        every = list(kinds_mod.catalog())
        added, removed = [], []
        for c in rows:
            has, wants = events.takes(c, kind), c.id in body.channels
            if has == wants:
                continue
            current = list(c.kinds) if c.kinds is not None else every
            c.kinds = [k for k in current if k != kind] + ([kind] if wants else [])
            c.updated_at = utcnow()
            (added if wants else removed).append(c.name)
        if added or removed:
            changes["channels"] = {"added": sorted(added), "removed": sorted(removed)}
    if changes:
        audit.record(db, "notify.kinds_changed", actor=caller.user, target=kind, ip=caller.ip, changes=changes)
    db.commit()
    return kinds_report(db)


# ------------------------------------------------------------------ alerts
ALERT_STATES = ("open", "all")


def _seen(db: DbSession, caller: Caller) -> live.AlertSight:
    seen = live.viewer(db, caller.user)
    if seen is None:
        raise fail(403, "forbidden", "Only admins and operators see alerts.")
    return seen


@router.get("/alerts")
def list_alerts(state: str = "open", caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    if state not in ALERT_STATES:
        raise fail(422, "bad_state", "state: open or all.")
    seen = _seen(db, caller)
    now = utcnow()
    q = select(NotifyAlert).options(selectinload(NotifyAlert.acker))
    if state == "open":
        q = q.where(NotifyAlert.state.in_(("pending", "firing")))
    rows = live.ordered(list(db.scalars(q.order_by(NotifyAlert.id.desc()).limit(500)).all()))
    channels = db.scalar(select(func.count()).select_from(NotifyChannel).where(NotifyChannel.enabled.is_(True)))
    alerts = [seen.shown(a) for a in (events.alert_out(a, now) for a in rows) if seen.sees(a)]
    return {"alerts": alerts, "evaluated_at": events.status.evaluated_at,
            "every_seconds": events.TICK_SECONDS, "advisor_ms": events.findings.ms,
            "advisor_every_seconds": events.ADVISOR_SECONDS, "channels_on": channels or 0,
            "mute_hours": list(events.MUTE_HOURS)}


class MuteIn(BaseModel):
    hours: int


@router.post("/alerts/{alert_id}/mute")
def mute_alert(alert_id: int, body: MuteIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    if body.hours not in (0, *events.MUTE_HOURS):
        raise fail(422, "bad_hours", "hours: 1, 8 or 24 (0 unmutes).", field="hours")
    a = db.get(NotifyAlert, alert_id)
    if a is None:
        raise fail(404, "not_found", "No such alert.")
    now = utcnow()
    until = events.mute(db, a, body.hours, now)
    audit.record(db, "notify.alert_muted", actor=caller.user, target=a.key, ip=caller.ip, alert_id=a.id,
                 hours=body.hours, until=until.isoformat() if until else None)
    db.commit()
    return {"alert": events.alert_out(a, now)}


@router.post("/alerts/{alert_id}/ack")
def ack_alert(alert_id: int, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    """1.8.2 (#479): an admin marks a firing alert as handled. Marked already: the first mark stays (200, not audited
    again)."""
    a = db.get(NotifyAlert, alert_id)
    if a is None:
        raise fail(404, "not_found", "No such alert.")
    if a.state != "firing":
        raise fail(409, "not_firing", "Only a firing alert can be acknowledged.")
    now = utcnow()
    if events.ack(a, caller.user, now):
        audit.record(db, "notify.alert_acked", actor=caller.user, target=a.key, ip=caller.ip, alert_id=a.id)
        db.commit()
    return {"alert": events.alert_out(a, now)}


@router.get("/alerts/stream")
async def stream_alerts(request: Request):
    """1.8.2 (#479): the alerts live, as Server-Sent Events (forgeyard/notify/live.py). The session is checked here
    and every 30 s while the stream is open; no database session is held in between."""
    def who():
        db = new_session()
        try:
            caller = current(request, db)
            return caller.session.id, caller.user.id, _seen(db, caller)
        finally:
            db.close()

    session_id, user_id, seen = await asyncio.to_thread(who)
    return StreamingResponse(_stream(session_id, user_id, seen), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def _stream(session_id: str, user_id: int, seen: live.AlertSight):
    listener = live.Listener(seen)
    await live.hub.join(listener)
    try:
        yield f"retry: {live.RETRY_MS}\n\n"
        yield live.frame("snapshot", {"v": live.VERSION, "alerts": await asyncio.to_thread(live.snapshot, seen)})
        loop = asyncio.get_running_loop()
        check_at = loop.time() + live.CHECK_SECONDS
        while True:
            try:
                event, data = await asyncio.wait_for(listener.queue.get(),
                                                     max(0.0, min(live.PING_SECONDS, check_at - loop.time())))
            except TimeoutError:
                event, data = None, None
            if event is not None:
                yield live.frame(event, data)
                if event == "bye":
                    return
            if loop.time() >= check_at:
                reason, now_seen = await asyncio.to_thread(live.recheck, session_id, user_id)
                if reason:
                    yield live.frame("bye", {"reason": reason})
                    return
                if now_seen != listener.seen:   # a team or role changed: the list starts again
                    listener.seen = now_seen
                    yield live.frame("snapshot", {"v": live.VERSION,
                                                  "alerts": await asyncio.to_thread(live.snapshot, now_seen)})
                check_at = loop.time() + live.CHECK_SECONDS
            if event is None:
                yield live.frame("ping", {})
    finally:
        live.hub.leave(listener)


# ------------------------------------------------------------------ the heartbeat ping (1.6.4 PR 3)
class HeartbeatIn(BaseModel):
    # None: keep the stored URL (it is never sent back to the console).
    url: Optional[str] = Field(default=None, max_length=channels.MAX_URL)
    inside_network: bool = False


@router.get("/heartbeat")
def get_heartbeat(_: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    return {"heartbeat": heartbeat.info(db)}


@router.put("/heartbeat")
def set_heartbeat(body: HeartbeatIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    """Set the URL an outside service expects a ping on every minute. Stored encrypted; never returned."""
    before = heartbeat.info(db)
    url = body.url.strip() if body.url is not None and body.url.strip() else None
    try:
        heartbeat.put(db, url, body.inside_network, caller.user.username)
    except channels.ChannelError as e:
        raise fail(422, "bad_setting", e.message, field=e.field) from None
    after = heartbeat.info(db)
    # The host only (the hint's path ends are the URL's key): never the URL.
    audit.record(db, "notify.heartbeat_set", actor=caller.user, ip=caller.ip,
                 host=after["hint"].split("/…")[0] if after["hint"] else None, url_changed=url is not None or None,
                 inside_network=body.inside_network or None, before_set=before["set"] or None)
    db.commit()
    return {"heartbeat": heartbeat.info(db)}


@router.delete("/heartbeat")
def clear_heartbeat(caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    if heartbeat.clear(db):
        audit.record(db, "notify.heartbeat_cleared", actor=caller.user, ip=caller.ip)
        db.commit()
    return {"heartbeat": heartbeat.info(db)}
