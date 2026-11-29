"""The audit log: who did what, when, from where. Kept forever.

**Reading** (1.6.3, #40; part of the extension interface, forgeyard/extensions.py): `rows_after()` answers the events
after a cursor for an exporter or a checkpoint writer, and `export_row()` is the one serialiser of an event.

Rows are added in their callers' transactions, so on PostgreSQL two transactions can commit with ids 101 and 100 in
that order: a reader at 101 would never see 100. `rows_after` handles it in two ways. It answers only rows older than
a horizon (30 s by default; audited transactions take milliseconds), so a lower id has nearly always committed by
then. And the ids it skipped below its cursor come back in `Page.missing`: passed back as `recheck`, the ones that
committed since are answered first. An id is given up for never committed (a rolled-back transaction leaves a gap in
the sequence, which is normal) once the next row after it is older than RECHECK_SECONDS. SQLite writes one
transaction at a time and has neither problem; the same code runs on it.
"""

from __future__ import annotations

import bisect
from datetime import timedelta
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard import exports
from forgeyard.db import AuditEvent, User, as_utc, utcnow

HORIZON_SECONDS = 30.0
RECHECK_SECONDS = 600.0
MAX_MISSING = 1000          # ids waited for at most (the newest are kept)


def record(
    db: DbSession,
    action: str,
    *,
    actor: Optional[User] = None,
    actor_name: Optional[str] = None,
    target: Optional[str] = None,
    ip: Optional[str] = None,
    **detail,
) -> None:
    db.add(
        AuditEvent(
            action=action,
            actor_id=actor.id if actor else None,
            actor_name=actor.username if actor else actor_name,
            target=target,
            ip=ip,
            detail={k: v for k, v in detail.items() if v is not None},
        )
    )


def export_row(event: AuditEvent) -> dict:
    """An event's fields as a download and an export carry them."""
    return {"row_id": event.id, "at": exports.stamp(event.at), "action": event.action, "actor_id": event.actor_id,
            "actor_name": event.actor_name, "target": event.target, "ip": event.ip, "detail": event.detail or {}}


def _next(db: DbSession, after: int):
    """(id, at) of the first event after `after`, or None."""
    return db.execute(select(AuditEvent.id, AuditEvent.at).where(AuditEvent.id > after).order_by(AuditEvent.id)
                      .limit(1)).first()


def rows_after(db: DbSession, after_id: int, limit: int = 500, horizon_s: float = HORIZON_SECONDS,
               recheck: Iterable[int] = ()) -> exports.Page:
    """The events after `after_id`, in id order up to the first one younger than `horizon_s` seconds, at most `limit`;
    before them, the ids of `recheck` (the last page's `missing`) that committed since. `Page.missing`: the ids below
    the new cursor not seen yet and not given up (module docstring)."""
    now = utcnow()
    waited = sorted({int(i) for i in recheck if int(i) <= after_id})
    late = list(db.scalars(select(AuditEvent).where(AuditEvent.id.in_(waited)).order_by(AuditEvent.id)).all()) \
        if waited else []
    horizon = now - timedelta(seconds=horizon_s)
    new = []
    for r in db.scalars(select(AuditEvent).where(AuditEvent.id > after_id).order_by(AuditEvent.id).limit(limit)):
        if as_utc(r.at) >= horizon:
            break
        new.append(r)
    cursor = new[-1].id if new else after_id
    seen = {r.id for r in late}
    new_ids = [r.id for r in new]
    skipped = [i for prev, nxt in zip([after_id, *new_ids], new_ids)
               for i in range(max(prev + 1, nxt - MAX_MISSING), nxt)]
    give_up = now - timedelta(seconds=RECHECK_SECONDS)
    missing = []
    after = None   # the event after the last waited id looked up (consecutive missing ids share it)
    for i in (i for i in waited if i not in seen):
        if after is None or after[0] <= i:
            after = _next(db, i)
        if after is not None and as_utc(after[1]) >= give_up:
            missing.append(i)
    for i in skipped:   # the next event after a gap in this page is in it
        if as_utc(new[bisect.bisect_right(new_ids, i)].at) >= give_up:
            missing.append(i)
    rows = [*late, *new]
    install = exports.install_id(db) if rows else ""
    return exports.Page([exports.event(install, exports.AUDIT, export_row(r)) for r in rows], cursor,
                        tuple(sorted(missing)[-MAX_MISSING:]))
