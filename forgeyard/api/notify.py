"""Notification channels and what was sent (1.6.4, #191). Admins only.

A channel's secrets (webhook URLs with their token, bot and access tokens, the SMTP password, a webhook's signing
secret and header values, the PagerDuty routing key) are write-only: stored encrypted, never answered (only their last
four characters, or only that they are set), never logged or audited. Changing a channel keeps a secret that is not
sent again; an empty value removes an optional one.

    GET    /api/notify/channels               the channels and the kinds a channel can be
    POST   /api/notify/channels               add one
    PATCH  /api/notify/channels/{id}          change one
    DELETE /api/notify/channels/{id}          delete one (and its sent log)
    POST   /api/notify/channels/{id}/test     send a test message now and wait for the answer (10 s at most)
    GET    /api/notify/deliveries             what was sent, newest first (30 days)
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from forgeyard import audit
from forgeyard.api.deps import Caller, fail, require_admin
from forgeyard.db import NotifyChannel, NotifyDelivery, get_db, new_session, utcnow
from forgeyard.notify import channels, outbox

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


class ChannelPatch(BaseModel):
    name: Optional[str] = Field(default=None, pattern=NAME_RE)
    language: Optional[str] = None
    inside_network: Optional[bool] = None
    enabled: Optional[bool] = None
    # Replaces the settings that are not secret, when given.
    config: Optional[dict[str, Any]] = None
    # Merged into the stored secrets: a value replaces, "" (or {} for headers) removes an optional one, absent keeps.
    secret: Optional[dict[str, Any]] = None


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
            "last_error": c.last_error}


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
    now = utcnow()
    c = NotifyChannel(name=name, kind=body.kind, config=config, secret=json.dumps(secret) if secret else None,
                      language=language, inside_network=body.inside_network, enabled=body.enabled,
                      created_by=caller.user.username, created_at=now, updated_at=now)
    db.add(c)
    db.flush()
    audit.record(db, "notify.channel_created", actor=caller.user, target=name, ip=caller.ip, channel_id=c.id,
                 kind=c.kind, language=language, inside_network=body.inside_network or None,
                 enabled=None if body.enabled else False, secrets=sorted(secret) or None)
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
    inside = body.inside_network if "inside_network" in fields and body.inside_network is not None else c.inside_network
    stored = _secret(c)
    merged = dict(stored)
    for key, value in (body.secret or {}).items():
        merged[key] = value
    config = body.config if "config" in fields and body.config is not None else dict(c.config or {})
    new_config, new_secret = _clean(c.kind, config, merged, inside)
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
    if changes:
        c.updated_at = utcnow()
        audit.record(db, "notify.channel_changed", actor=caller.user, target=c.name, ip=caller.ip, channel_id=c.id,
                     changes=changes)
    db.commit()
    return {"channel": channel_out(c)}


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
    """Send a test message now (even to a channel that is turned off, to check it first) and answer how it went."""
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
    return {"deliveries": [_delivery_out(d, name, kind) for d, name, kind in rows],
            "next_before": rows[-1][0].id if more else None,
            "counts": {s: counts.get(s, 0) for s in STATUSES}, "kept_days": outbox.KEEP.days}


def _delivery_out(d: NotifyDelivery, name: str, kind: str) -> dict:
    waiting = d.status in ("pending", "failed")
    return {"id": d.id, "channel_id": d.channel_id, "channel": name, "kind": kind, "alert_id": d.alert_id,
            "event": d.event, "status": d.status, "attempts": d.attempts, "created_at": d.created_at,
            "sent_at": d.sent_at, "next_at": d.next_at if waiting else None, "error": d.error}

