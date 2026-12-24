"""The outbox (1.6.4, #191): messages waiting to go, sent every few seconds, retried, capped, and kept 30 days.

**Claiming.** A due row (pending or failed, `next_at` passed) is claimed by a conditional UPDATE that moves its
`next_at` LEASE seconds on and counts the attempt, only if `next_at` is still what was read: of two servers (or two
loops) only one wins, and a server that stops mid-send leaves a row that is due again when the lease ends (it is sent
again: chat services get a message twice then; PagerDuty, LINE and the webhook get the same id and can drop it).

**Retries.** After a failure that may pass (timeouts, connection errors, 5xx, 429): 10 s, then doubling up to 15
minutes, with jitter; a 429's Retry-After is used when the service sends one. A row still failing 24 hours after it
was made is dropped. A failure that will not pass (a 4xx such as a deleted webhook, a refused sign-in) drops the row
at once. A test message is never retried: its result is shown to the admin who asked.

**Caps.** Each channel sends at most its kind's `cap` per minute (a token bucket in memory, per server): a row that
finds the bucket empty waits until a token is free, without counting an attempt.

**The log** is the same table: rows older than 30 days are deleted every hour.

**FORGEYARD_NOTIFY=off** (forgeyard/notify/__init__.py): a due row is dropped with "Sending is off on this server"
instead of being sent (a copy of a server's data has the rows its server had not sent yet).

Nothing here runs while no row is due, and nothing waits on it: the gateway never touches this table.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session as DbSession

from forgeyard import exports, extensions, notify
from forgeyard.agent.backoff import Backoff
from forgeyard.db import NotifyAlert, NotifyChannel, NotifyDelivery, as_utc, new_session, utcnow
from forgeyard.notify import channels, heartbeat, messages, senders

log = logging.getLogger("forgeyard")

TICK_SECONDS = 2.0
LEASE_SECONDS = 120.0       # a claimed row is due again after this, if its sender never reported back
BATCH = 50                  # rows looked at per tick
RETRY_BASE = 10.0
RETRY_CAP = 900.0
GIVE_UP = timedelta(hours=24)
KEEP = timedelta(days=30)
PRUNE_SECONDS = 3600.0
PRUNE_FIRST = 90.0
TEST_WAIT = 10.0            # a test send waits this long for its answer
DUE = ("pending", "failed")


# ------------------------------------------------------------------ caps
class Buckets:
    """A token bucket per channel: `cap` tokens, refilled at cap per minute."""

    def __init__(self) -> None:
        self._state: dict[int, tuple[float, float]] = {}   # channel id -> (tokens, at monotonic seconds)

    def reset(self) -> None:
        self._state.clear()

    def take(self, channel_id: int, cap: int, now: Optional[float] = None) -> float:
        """0 when a token was taken; else the seconds until one is free (nothing taken)."""
        now = time.monotonic() if now is None else now
        tokens, at = self._state.get(channel_id, (float(cap), now))
        tokens = min(float(cap), tokens + (now - at) * cap / 60.0)
        if tokens >= 1.0:
            self._state[channel_id] = (tokens - 1.0, now)
            return 0.0
        self._state[channel_id] = (tokens, now)
        return (1.0 - tokens) * 60.0 / cap


buckets = Buckets()


def reset() -> None:
    buckets.reset()


# ------------------------------------------------------------------ rows
def enqueue(db: DbSession, channel_id: int, event: str, *, alert_id: Optional[int] = None,
            now: Optional[datetime] = None) -> NotifyDelivery:
    """A message for a channel, due now (the caller commits). Part of the interface extensions use (1.6.4)."""
    now = now or utcnow()
    row = NotifyDelivery(channel_id=channel_id, alert_id=alert_id, event=event, status="pending", attempts=0,
                         next_at=now, created_at=now)
    db.add(row)
    db.flush()
    return row


def _claim(db: DbSession, row: NotifyDelivery, now: datetime, lease: float = LEASE_SECONDS) -> bool:
    done = db.execute(update(NotifyDelivery)
                      .where(NotifyDelivery.id == row.id, NotifyDelivery.next_at == row.next_at,
                             NotifyDelivery.status.in_(DUE))
                      .values(next_at=now + timedelta(seconds=lease), attempts=NotifyDelivery.attempts + 1)
                      .execution_options(synchronize_session=False))
    db.commit()
    return done.rowcount == 1


def _postpone(db: DbSession, row: NotifyDelivery, until: datetime) -> None:
    db.execute(update(NotifyDelivery)
               .where(NotifyDelivery.id == row.id, NotifyDelivery.next_at == row.next_at, NotifyDelivery.status.in_(DUE))
               .values(next_at=until).execution_options(synchronize_session=False))
    db.commit()


def _drop(db: DbSession, row_id: int, error: str) -> None:
    db.execute(update(NotifyDelivery).where(NotifyDelivery.id == row_id)
               .values(status="dropped", error=error[:300]).execution_options(synchronize_session=False))
    db.commit()


def retry_delay(attempts: int, rng=None) -> float:
    b = Backoff(base=RETRY_BASE, cap=RETRY_CAP, **({"rng": rng} if rng else {}))
    b.attempt = max(0, attempts - 1)
    return b.next()


@dataclass
class Job:
    """What one attempt needs, read in a session that is then closed."""
    delivery_id: int
    channel_id: int
    channel_name: str
    kind: str
    config: dict
    secret: dict
    inside: bool
    language: str
    event: str
    alert_id: Optional[int]
    created_at: datetime
    attempts: int
    install: str
    # 1.6.4 PR 2: the rows this one message stands for (grouped alerts, a quiet-hours digest) and their alerts, read
    # when the rows were claimed.
    delivery_ids: list = field(default_factory=list)
    alerts: list = field(default_factory=list)


def _snapshot(a: NotifyAlert) -> SimpleNamespace:
    """What a message needs of an alert, read before the session closes."""
    return SimpleNamespace(id=a.id, kind=a.kind, scope=a.scope, severity=a.severity, state=a.state,
                           facts=dict(a.facts or {}), since_at=a.since_at, fired_at=a.fired_at,
                           resolved_at=a.resolved_at)


def _job(db: DbSession, row: NotifyDelivery, channel: NotifyChannel, members: Optional[list] = None) -> Job:
    try:
        secret = json.loads(channel.secret) if channel.secret else {}
    except ValueError:
        secret = {}
    rows = [row, *(members or [])]
    alert_ids = list(dict.fromkeys(r.alert_id for r in rows if r.alert_id is not None))
    found = {a.id: a for a in db.scalars(select(NotifyAlert).where(NotifyAlert.id.in_(alert_ids)))} if alert_ids else {}
    return Job(row.id, channel.id, channel.name, channel.kind, dict(channel.config or {}), secret,
               channel.inside_network, channel.language, row.event, row.alert_id, as_utc(row.created_at),
               row.attempts, exports.install_id(db), [r.id for r in rows],
               [_snapshot(found[i]) for i in alert_ids if i in found])


def message_for(job: Job, now: datetime, by: str = "an admin") -> messages.Message:
    from forgeyard.notify import kinds, templates

    message_id = f"{job.install}:notify:{job.delivery_id}"
    if job.event == "test":
        return messages.test(message_id=message_id, language=job.language, by=by, channel=job.channel_name, at=now)
    if not job.alerts:
        raise LookupError("the alert of this message no longer exists")
    catalog = kinds.catalog()
    if job.event == "digest":
        if job.kind in SINGLE:      # one item per alert: where it stands now
            a = job.alerts[0]
            return templates.one(a, "resolve" if a.state == "resolved" else "fire", job.language,
                                 message_id=message_id, install=job.install, now=now, kinds=catalog)
        return templates.digest(job.alerts, job.language, message_id=message_id, now=now, kinds=catalog)
    if len(job.alerts) > 1:
        return templates.group(job.alerts, job.event, job.language, message_id=message_id, now=now, kinds=catalog)
    return templates.one(job.alerts[0], job.event, job.language, message_id=message_id, install=job.install, now=now,
                         kinds=catalog)


def _record(job: Job, now: datetime, error: Optional[senders.SendError], *, retry_allowed: bool = True) -> str:
    """Write an attempt's result on the row and the channel; the row's new status."""
    db = new_session()
    try:
        channel = db.get(NotifyChannel, job.channel_id)
        ids = job.delivery_ids or [job.delivery_id]
        if error is None:
            db.execute(update(NotifyDelivery).where(NotifyDelivery.id.in_(ids))
                       .values(status="sent", sent_at=now, error=None).execution_options(synchronize_session=False))
            if channel is not None:
                channel.last_ok_at = now
            db.commit()
            return "sent"
        status = "dropped"
        next_at = now
        if error.retry and retry_allowed:
            wait = error.retry_after if error.retry_after is not None else retry_delay(job.attempts)
            next_at = now + timedelta(seconds=wait)
            if next_at - job.created_at <= GIVE_UP:
                status = "failed"
        message = error.message if status != "dropped" or not error.retry or not retry_allowed else \
            f"Gave up after 24 hours. {error.message}"
        db.execute(update(NotifyDelivery).where(NotifyDelivery.id.in_(ids))
                   .values(status=status, next_at=next_at, error=message[:300])
                   .execution_options(synchronize_session=False))
        if channel is not None:
            channel.last_error_at, channel.last_error = now, error.message[:300]
        db.commit()
        log.warning("Notification channel %s (%s): delivery %s %s: %s", job.channel_name, job.kind, job.delivery_id,
                    "will be tried again" if status == "failed" else "dropped", error.message)
        return status
    finally:
        db.close()


async def attempt(job: Job, *, by: str = "an admin", retry_allowed: bool = True,
                  now: Optional[datetime] = None) -> tuple[str, Optional[senders.SendError]]:
    """Send one claimed row; (its new status, the error if it failed). `now`: the clock (a test's), else the time."""
    clock = now
    now = now or utcnow()
    try:
        msg = message_for(job, now, by)
        await senders.send(job.kind, job.config, job.secret, job.inside, msg)
        error = None
    except senders.SendError as e:
        error = e
    except LookupError as e:
        error = senders.SendError("no_message", str(e), retry=False)
    status = await asyncio.to_thread(_record, job, clock or utcnow(), error, retry_allowed=retry_allowed)
    return status, error


# ------------------------------------------------------------------ grouping
# Channels that keep one item per alert (an incident, a JSON event): never grouped.
SINGLE = ("pagerduty", "webhook")
GROUPED = ("fire", "resolve", "repeat")


def _siblings(db: DbSession, row: NotifyDelivery, channel: NotifyChannel, now: datetime,
              taken: set[int]) -> list[NotifyDelivery]:
    """The other due rows that go in the same message as `row` (claimed here): for a chat, e-mail or ntfy channel,
    the same event about alerts of the same kind (they were queued within 30 seconds of each other), or, for a
    quiet-hours digest, every digest row of the channel that is due."""
    if channel.kind in SINGLE or row.alert_id is None or (row.event not in GROUPED and row.event != "digest"):
        return []
    q = select(NotifyDelivery).where(NotifyDelivery.channel_id == channel.id, NotifyDelivery.event == row.event,
                                     NotifyDelivery.status.in_(DUE), NotifyDelivery.next_at <= now,
                                     NotifyDelivery.id != row.id, NotifyDelivery.alert_id.is_not(None))
    if row.event != "digest":
        kind = db.scalar(select(NotifyAlert.kind).where(NotifyAlert.id == row.alert_id))
        q = q.join(NotifyAlert, NotifyAlert.id == NotifyDelivery.alert_id).where(NotifyAlert.kind == kind)
    out = []
    for other in db.scalars(q.order_by(NotifyDelivery.id).limit(BATCH)).all():
        if other.id in taken:
            continue
        if _claim(db, other, now):
            db.refresh(other)
            out.append(other)
    return out


# ------------------------------------------------------------------ the loop
def _due(now: datetime, mono: Optional[float] = None) -> list[Job]:
    """Claim what is due now and may go (cap); drop what may not go any more."""
    db = new_session()
    try:
        rows = db.scalars(select(NotifyDelivery).where(NotifyDelivery.status.in_(DUE), NotifyDelivery.next_at <= now)
                          .order_by(NotifyDelivery.next_at, NotifyDelivery.id).limit(BATCH)).all()
        jobs = []
        taken: set[int] = set()
        for row in rows:
            if row.id in taken:
                continue
            channel = db.get(NotifyChannel, row.channel_id)
            if channel is None:
                continue
            if not notify.sending():
                _drop(db, row.id, notify.OFF_REASON)
                continue
            if not channel.enabled:
                _drop(db, row.id, "The channel is turned off.")
                continue
            if now - as_utc(row.created_at) > GIVE_UP:
                _drop(db, row.id, f"Gave up after 24 hours. {row.error or ''}".strip())
                continue
            kind = channels.KINDS.get(channel.kind)
            wait = buckets.take(channel.id, kind.cap if kind else 10, mono)
            if wait:
                _postpone(db, row, now + timedelta(seconds=wait))
                continue
            if _claim(db, row, now):
                db.refresh(row)
                members = _siblings(db, row, channel, now, taken)
                taken.update(m.id for m in members)
                jobs.append(_job(db, row, channel, members))
        return jobs
    finally:
        db.close()


async def tick(now: Optional[datetime] = None) -> int:
    """Send what is due; how many attempts were made. One channel's messages go in order; channels in parallel."""
    clock = now
    jobs = await asyncio.to_thread(_due, now or utcnow())
    by_channel: dict[int, list[Job]] = {}
    for job in jobs:
        by_channel.setdefault(job.channel_id, []).append(job)

    async def one_channel(items: list[Job]) -> None:
        for job in items:
            await attempt(job, now=clock)

    await asyncio.gather(*(one_channel(items) for items in by_channel.values()))
    return len(jobs)


async def run_forever() -> None:
    while True:
        try:
            await tick()
        except Exception:
            log.exception("Sending notifications failed; trying again shortly")
        else:
            heartbeat.passed("sender")      # the heartbeat ping follows this loop's rounds (1.6.4 PR 3)
        await asyncio.sleep(TICK_SECONDS)


# ------------------------------------------------------------------ a test message
def _new_test(channel_id: int, now: datetime) -> Optional[Job]:
    db = new_session()
    try:
        channel = db.get(NotifyChannel, channel_id)
        if channel is None:
            return None
        row = enqueue(db, channel_id, "test", now=now)
        row.attempts, row.next_at = 1, now + timedelta(seconds=LEASE_SECONDS)   # claimed here: the loop leaves it
        db.commit()
        db.refresh(row)
        return _job(db, row, channel)
    finally:
        db.close()


async def send_test(channel_id: int, by: str) -> Optional[dict]:
    """Send a test message to a channel now and wait for the answer (TEST_WAIT s at most); None: no such channel.
    Counted against the channel's cap like any message; never retried."""
    now = utcnow()
    job = await asyncio.to_thread(_new_test, channel_id, now)
    if job is None:
        return None
    kind = channels.KINDS[job.kind]
    wait = buckets.take(job.channel_id, kind.cap)
    if wait:
        error = senders.SendError("rate_limited", f"This channel sent its {kind.cap} messages of the last minute; "
                                  f"try again in {max(1, round(wait))} s.", retry=False)
        status = await asyncio.to_thread(_record, job, utcnow(), error, retry_allowed=False)
        return {"delivery_id": job.delivery_id, "ok": False, "status": status, "code": error.code, "error": error.message}
    started = time.monotonic()
    try:
        status, error = await asyncio.wait_for(attempt(job, by=by, retry_allowed=False), TEST_WAIT + 5)
    except asyncio.TimeoutError:
        error = senders.SendError("timeout", f"No answer within {TEST_WAIT:g} s.", retry=False)
        status = await asyncio.to_thread(_record, job, utcnow(), error, retry_allowed=False)
    return {"delivery_id": job.delivery_id, "ok": error is None, "status": status,
            "code": error.code if error else None, "error": error.message if error else None,
            "ms": round((time.monotonic() - started) * 1000)}


# ------------------------------------------------------------------ the log
def prune(now: Optional[datetime] = None) -> int:
    """Delete log rows older than 30 days (sent, dropped, or still failing past the 24 hours)."""
    cutoff = (now or utcnow()) - KEEP
    db = new_session()
    try:
        done = db.execute(delete(NotifyDelivery).where(NotifyDelivery.created_at < cutoff)
                          .execution_options(synchronize_session=False))
        db.commit()
        return done.rowcount or 0
    finally:
        db.close()


async def prune_forever() -> None:
    await asyncio.sleep(PRUNE_FIRST)
    while True:
        try:
            # 1.8.0 (#196): one server of several prunes
            deleted = await asyncio.to_thread(prune) if extensions.registry.is_leader("notifications prune") else 0
            if deleted:
                log.info("Notifications: %s sent-log rows older than 30 days deleted.", deleted)
        except Exception:
            log.exception("Pruning the notifications' log failed; trying again in an hour")
        await asyncio.sleep(PRUNE_SECONDS)
