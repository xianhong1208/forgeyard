"""Alerts streamed to the console and the apps as they happen (1.8.2, #479).

`GET /api/notify/alerts/stream` is a Server-Sent Events stream. On connect: `retry: 5000`, then `event: snapshot`
({"v": 1, "alerts": [...]}, the open alerts and those resolved in the last RECENT); then `event: alert` with
{"v": 1, "op": "upsert", "alert": {...}} or {"v": 1, "op": "gone", "id": n}, `event: ping` every PING_SECONDS when
nothing else was sent, and `event: bye` ({"reason"}) before the server closes it: the session ended or the person
may no longer see alerts (checked every CHECK_SECONDS, without counting as activity: an open tab still idles out),
or the server is stopping. An alert is what GET /api/notify/alerts answers for it (events.alert_out).

**Who sees what** (`viewer`): admins every alert; operators the alerts about the machines they see and the deployments
they manage (scopes `machine:<id>`, `gpu:<id>:<n>`, `deployment:<id>`), with the names and addresses of machines
they do not see taken out of the facts; everyone else nothing (403). An extension narrows or widens this per person
(`alert_sight`, forgeyard/extensions.py).

**Across servers.** Alerts are state in `notify_alerts`, and every write to a row sets its `changed_at`. Each server
runs one poll (`Hub`) while at least one stream is open on it: every POLL_SECONDS it reads the rows changed since the
newest it has seen (less SKEW, for writers whose clocks differ or whose transaction committed late), and the ids it
knows that are gone. One query pair per server per POLL_SECONDS whoever watches; none while nobody does. No LISTEN:
it works the same through PgBouncer in transaction mode, on several servers sharing one PostgreSQL and on SQLite.

No event log: a stream that reconnects gets a fresh snapshot (alerts are state, not events).
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DbSession, selectinload

from forgeyard import extensions
from forgeyard.db import Deployment, NotifyAlert, Session, User, as_utc, new_session, utcnow
from forgeyard.machines import sight as sight_mod
from forgeyard.notify import events

log = logging.getLogger("forgeyard")

POLL_SECONDS = 2.0
PING_SECONDS = 15.0
CHECK_SECONDS = 30.0
RETRY_MS = 5000
RECENT = timedelta(minutes=10)
SKEW = timedelta(seconds=60)
VERSION = 1
ORDER = {"firing": 0, "pending": 1, "resolved": 2}
SEVERITIES = ("error", "warning", "info")


# ------------------------------------------------------------------ who sees which alert
@dataclass(frozen=True)
class AlertSight:
    """The alerts one person sees. `all`: every alert, facts as they are (admins)."""

    all: bool
    machines: frozenset[int] = frozenset()
    deployments: frozenset[int] = frozenset()
    view: sight_mod.Sight = sight_mod.EVERYTHING

    def sees(self, alert: dict) -> bool:
        if self.all:
            return True
        what, _, rest = str(alert.get("scope") or "").partition(":")
        head = rest.split(":")[0]
        if not head.isdigit():
            return False
        if what in ("machine", "gpu"):
            return int(head) in self.machines
        if what == "deployment":
            return int(head) in self.deployments
        return False

    def shown(self, alert: dict) -> dict:
        """The alert as this person gets it: without machines they do not see."""
        return alert if self.all else self.view.redact(alert)


EVERY = AlertSight(all=True)


def viewer(db: DbSession, user: User) -> Optional[AlertSight]:
    """What this person sees of the alerts, or None: nothing (and no stream)."""
    from forgeyard import teams as tm

    if user.status != "active":
        return None
    if user.role == "admin":
        found: Optional[AlertSight] = EVERY
    elif tm.is_operator(db, user):
        view = sight_mod.of(db, user)
        teams = tm.operated_ids(db, user)
        deps = db.scalars(select(Deployment.id).where(or_(Deployment.team_id.is_(None), Deployment.team_id.in_(teams))
                                                      if teams else Deployment.team_id.is_(None))).all()
        found = AlertSight(all=False, machines=frozenset(view.ids), deployments=frozenset(deps), view=view)
    else:
        found = None
    return extensions.registry.alerts_seen(db, user, found)


# ------------------------------------------------------------------ what an alert list holds
def ordered(rows: list[NotifyAlert]) -> list[NotifyAlert]:
    """Firing, then pending, then resolved; errors first; newest first (the Alerts list's order)."""
    return sorted(rows, key=lambda a: (ORDER.get(a.state, 3),
                                       SEVERITIES.index(a.severity) if a.severity in SEVERITIES else 3, -a.id))


def _recent(a: NotifyAlert, now: datetime) -> bool:
    return a.state != "resolved" or (a.resolved_at is not None and as_utc(a.resolved_at) >= now - RECENT)


def snapshot(seen: AlertSight) -> list[dict]:
    """The open alerts and those resolved in the last RECENT, as this person sees them."""
    now = utcnow()
    db = new_session()
    try:
        rows = db.scalars(select(NotifyAlert).options(selectinload(NotifyAlert.acker)).where(
            or_(NotifyAlert.state.in_(("pending", "firing")), NotifyAlert.resolved_at >= now - RECENT))
            .order_by(NotifyAlert.id.desc()).limit(500)).all()
        out = [events.alert_out(a, now) for a in ordered(list(rows))]
    finally:
        db.close()
    return [seen.shown(a) for a in out if seen.sees(a)]


def recheck(session_id: str, user_id: int) -> tuple[Optional[str], Optional[AlertSight]]:
    """(why the stream must end, or None; what the person sees now). Reads the session without touching it."""
    from forgeyard.security import sessions

    db = new_session()
    try:
        row = db.get(Session, session_id)
        if row is None or row.user_id != user_id:
            return "no_session", None
        reason = sessions.end_reason(row)
        if reason:
            return reason, None
        if row.user.status != "active":
            return "account_disabled", None
        seen = viewer(db, row.user)
        return (None, seen) if seen is not None else ("forbidden", None)
    finally:
        db.close()


def frame(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(jsonable_encoder(data), separators=(',', ':'))}\n\n"


# ------------------------------------------------------------------ one poll per server, while someone watches
class Listener:
    def __init__(self, seen: AlertSight) -> None:
        self.seen = seen
        self.queue: asyncio.Queue = asyncio.Queue()


class Hub:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.listeners: set[Listener] = set()
        self.known: dict[int, tuple[Optional[datetime], str, Optional[datetime]]] = {}
        self.high: Optional[datetime] = None
        self.task: Optional[asyncio.Task] = None
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.polls = 0
        self._lock: Optional[asyncio.Lock] = None

    async def join(self, listener: Listener) -> None:
        """Add a stream; the first one starts the poll (after reading where the table stands)."""
        if self._lock is None or self.loop is not asyncio.get_running_loop():
            self._lock, self.loop = asyncio.Lock(), asyncio.get_running_loop()
        async with self._lock:
            if self.task is None or self.task.done():
                await asyncio.to_thread(self._baseline)
                self.task = asyncio.create_task(self._run())
            self.listeners.add(listener)

    def leave(self, listener: Listener) -> None:
        self.listeners.discard(listener)

    def stopping(self) -> None:
        """The server is stopping: every stream says bye and ends (uvicorn waits for open answers). Any thread."""
        loop = self.loop
        if loop is None or loop.is_closed():
            return
        for listener in list(self.listeners):
            loop.call_soon_threadsafe(listener.queue.put_nowait, ("bye", {"reason": "server_stopping"}))

    def _baseline(self) -> None:
        now = utcnow()
        db = new_session()
        try:
            self.known = {}
            for a in db.scalars(select(NotifyAlert).where(
                    or_(NotifyAlert.state.in_(("pending", "firing")), NotifyAlert.resolved_at >= now - RECENT))):
                self.known[a.id] = (_utc(a.changed_at), a.state, a.resolved_at)
            self.high = _utc(db.scalar(select(func.max(NotifyAlert.changed_at))))
        finally:
            db.close()

    async def _run(self) -> None:
        while self.listeners:
            await asyncio.sleep(POLL_SECONDS)
            try:
                found = await asyncio.to_thread(self._poll)
            except Exception:
                log.exception("Live alerts: reading the alerts failed; trying again in %s s", POLL_SECONDS)
                continue
            for op, body in found:
                for listener in list(self.listeners):
                    if op == "gone":
                        listener.queue.put_nowait(("alert", {"v": VERSION, "op": "gone", "id": body}))
                    elif listener.seen.sees(body):
                        listener.queue.put_nowait(("alert", {"v": VERSION, "op": "upsert",
                                                             "alert": listener.seen.shown(body)}))

    def _poll(self) -> list[tuple[str, object]]:
        """What changed since the last poll: ("upsert", alert) and ("gone", id), oldest change first."""
        now = utcnow()
        out: list[tuple[str, object]] = []
        db = new_session()
        try:
            q = select(NotifyAlert).options(selectinload(NotifyAlert.acker)).where(NotifyAlert.changed_at.is_not(None))
            if self.high is not None:
                q = q.where(NotifyAlert.changed_at > self.high - SKEW)
            for a in db.scalars(q.order_by(NotifyAlert.changed_at, NotifyAlert.id)).all():
                changed = _utc(a.changed_at)
                before = self.known.get(a.id)
                if before is not None and before[0] == changed:
                    continue
                if before is None and not _recent(a, now):
                    continue   # resolved long ago, and changed again (pruned facts): not on anyone's list
                self.known[a.id] = (changed, a.state, a.resolved_at)
                self.high = changed if self.high is None else max(self.high, changed)
                out.append(("upsert", events.alert_out(a, now)))
            if self.known:
                present = set(db.scalars(select(NotifyAlert.id).where(NotifyAlert.id.in_(list(self.known)))).all())
                for gone in sorted(set(self.known) - present):
                    del self.known[gone]
                    out.append(("gone", gone))
            for i, (_c, state, resolved_at) in list(self.known.items()):
                if state == "resolved" and resolved_at is not None and as_utc(resolved_at) < now - RECENT:
                    del self.known[i]
            self.polls += 1
        finally:
            db.close()
        return out


def _utc(value: Optional[datetime]) -> Optional[datetime]:
    return as_utc(value) if value is not None else None


hub = Hub()


def reset() -> None:
    hub.reset()
