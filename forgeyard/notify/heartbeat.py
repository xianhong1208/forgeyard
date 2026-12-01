"""The outbound heartbeat (1.6.4, #191): a ping URL the server calls every 60 seconds while it works.

Notifications come from the server: a server that stopped sends nothing. An outside service that expects a ping at a
fixed period (healthchecks.io or a self-hosted Healthchecks, Uptime Kuma's push monitor, Better Stack) alerts through
its own channels when the pings stop. An admin pastes that service's ping URL; the URL is the check's key, so it is
stored encrypted (AES-GCM with the server's secret key, bound to this setting) and shown only as scheme://host/…last4.

**A ping says the server's background work goes on, not only that it answers HTTP.** Before each ping:

- every background loop the server started (machine liveness, usage writer, alerts, the notifications' sender, the
  extension jobs, …) must still be running: a loop whose task ended (an error that escaped it, a cancellation) stops
  the pings;
- the alert evaluator and the notifications' sender must each have finished a round, which reads the database, within
  the last STALE_SECONDS: a loop stuck in a hung database call or a blocked worker thread stops the pings too;
- the setting itself is read from the database for every ping (no URL, or no database: no ping);
- the ping runs on the server's event loop: a blocked event loop sends nothing either.

So a ping is never sent on HTTP alone, and every way of failing ends in silence, which the outside service reports.
A skipped ping is shown as the last error ("not sent: …") and logged once.

Without a URL nothing goes out: the loop only reads the setting row once a minute. The ping is a GET through the
egress rules (forgeyard/gateway/egress.py: TLS verified, no redirect followed, EGRESS_PROXY honoured, link-local and
metadata addresses refused; private addresses and plain http only for a URL marked inside your network), with a
10-second timeout, in its own task: it never holds up anything else. A failed ping is not retried before the next
minute: the outside service's grace period covers one miss. The last success and the last error are kept in memory
(this server's own view; empty again after a restart until the first ping).

With FORGEYARD_NOTIFY=off (a copy of a server's data, forgeyard/notify/__init__.py) no ping goes out at all: the
copy would otherwise tell the real server's monitor that all is well while the real server may be down.

Stored in one `server_settings` row, `notify.heartbeat` (reserved by migration 0026):

    {"url": "fy1:<key id>:…", "hint": "https://hc-ping.com/…abcd", "inside": false}
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
from urllib.parse import urlsplit

from sqlalchemy.orm import Session as DbSession

from forgeyard.db import ServerSetting, as_utc, new_session, utcnow
from forgeyard import notify
from forgeyard.notify import channels, senders
from forgeyard.security import crypto

log = logging.getLogger("forgeyard")

KEY = "notify.heartbeat"
PURPOSE = "server_settings.notify.heartbeat"
EVERY_SECONDS = 60.0
STALE_SECONDS = 120.0       # a watched loop's last finished round may be this old (alerts: every 15 s, sender: 2 s)
PROGRESS = {"alerts": "the alert evaluator", "sender": "the notifications' sender"}


@dataclass
class _State:
    loops: dict = field(default_factory=dict)              # name -> asyncio.Task (or anything with .done())
    started_at: Optional[datetime] = None
    passes: dict[str, datetime] = field(default_factory=dict)
    last_ok_at: Optional[datetime] = None
    last_ms: Optional[float] = None
    last_error_at: Optional[datetime] = None
    last_error: Optional[str] = None
    last_code: Optional[str] = None
    logged: Optional[str] = None                           # the last reason logged, to log each change once

    def reset(self) -> None:
        self.loops, self.started_at, self.passes = {}, None, {}
        self.last_ok_at = self.last_ms = self.last_error_at = self.last_error = self.last_code = self.logged = None


state = _State()


def reset() -> None:
    state.reset()


# ------------------------------------------------------------------ what is alive
def watch(loops: dict, at: Optional[datetime] = None) -> None:
    """The server's background loops (name -> task), registered at startup. The rounds of PROGRESS count from `at`."""
    state.loops = dict(loops)
    state.started_at = at or utcnow()
    state.passes = {}


def passed(loop: str, at: Optional[datetime] = None) -> None:
    """A watched loop (a PROGRESS name) finished a round, database included."""
    state.passes[loop] = at or utcnow()


def stopped(now: datetime) -> Optional[str]:
    """Why no ping may go now (a loop ended, or has not finished a round lately); None while all is well. Nothing
    registered (watch() never called) counts as stopped: pings follow proof of work, never its absence."""
    if state.started_at is None:
        return "the server's background loops are not running"
    for name, task in state.loops.items():
        if task.done():
            return f"the server's background loop {name!r} has stopped"
    for name, label in PROGRESS.items():
        last = state.passes.get(name) or state.started_at
        age = (now - as_utc(last)).total_seconds()
        if age > STALE_SECONDS:
            return f"{label} has not finished a round for {int(age)} s"
    return None


# ------------------------------------------------------------------ the setting
def hint(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.hostname or ''}/{'…' + url[-4:] if len(url) > 8 else '…'}"


def get(db: DbSession) -> Optional[dict]:
    """{"url", "inside"} or None (not set, or it cannot be decrypted with this server's key)."""
    row = db.get(ServerSetting, KEY)
    stored = (row.value or {}).get("url") if row is not None else None
    if not stored:
        return None
    try:
        url = crypto.unseal(stored, PURPOSE)
    except crypto.SecretError as e:
        log.warning("The heartbeat URL cannot be read (%s); set it again under Notifications.", e)
        return None
    return {"url": url, "inside": bool(row.value.get("inside"))} if url else None


def info(db: DbSession, now: Optional[datetime] = None) -> dict:
    """What the console shows: whether a URL is set (its hint, never the URL), and this server's last results."""
    row = db.get(ServerSetting, KEY)
    value = (row.value or {}) if row is not None else {}
    is_set = bool(value.get("url"))
    return {"set": is_set, "hint": value.get("hint") if is_set else None,
            "inside_network": bool(value.get("inside")) if is_set else False,
            "updated_by": row.updated_by if is_set else None, "updated_at": row.updated_at if is_set else None,
            "every_seconds": EVERY_SECONDS, "last_ok_at": state.last_ok_at, "last_ms": state.last_ms,
            "last_error_at": state.last_error_at, "last_error": state.last_error, "last_code": state.last_code,
            "not_sending": _not_sending(now or utcnow()) if is_set else None}


def _not_sending(now: datetime) -> Optional[str]:
    """Why no ping goes out now, or None."""
    if not notify.sending():
        return "sending is off on this server (FORGEYARD_NOTIFY=off)"
    return stopped(now)


def put(db: DbSession, url: Optional[str], inside: bool, by: str) -> None:
    """Set the URL (None: keep the stored one, with `inside` changed). channels.ChannelError when it is not allowed."""
    row = db.get(ServerSetting, KEY)
    if url is None:
        current = get(db)
        if current is None:
            raise channels.ChannelError("url", "url: no heartbeat URL is set.")
        url = current["url"]
    url = channels.check_url(url, "url", inside=inside)
    if row is None:
        row = ServerSetting(key=KEY)
        db.add(row)
    row.value = {"url": crypto.seal(url, PURPOSE), "hint": hint(url), "inside": bool(inside)}
    row.updated_by = by
    row.updated_at = utcnow()
    _forget_results()


def clear(db: DbSession) -> bool:
    row = db.get(ServerSetting, KEY)
    if row is None:
        return False
    db.delete(row)
    _forget_results()
    return True


def _forget_results() -> None:
    """Results of another URL are not this one's."""
    state.last_ok_at = state.last_ms = state.last_error_at = state.last_error = state.last_code = None


def _load() -> Optional[dict]:
    db = new_session()
    try:
        return get(db)
    finally:
        db.close()


# ------------------------------------------------------------------ the ping
def _failed(now: datetime, code: str, message: str) -> None:
    state.last_error_at, state.last_error, state.last_code = now, message[:300], code


async def ping(now: Optional[datetime] = None) -> Optional[str]:
    """One round: "sent", "failed", "not_sent" (a loop stopped), "off" (FORGEYARD_NOTIFY=off: nothing went out), or
    None (no URL set: nothing went out)."""
    setting = await asyncio.to_thread(_load)
    if setting is None:
        return None
    now = now or utcnow()
    if not notify.sending():
        _failed(now, notify.OFF_CODE, f"Not sent: {notify.OFF_REASON}")
        return "off"
    reason = stopped(now)
    if reason:
        if state.logged != reason:
            log.warning("Heartbeat ping not sent: %s.", reason)
            state.logged = reason
        _failed(now, "not_sent", f"Not sent: {reason}.")
        return "not_sent"
    if state.logged is not None:
        log.info("Heartbeat pings resume: the server's background loops are running again.")
        state.logged = None
    try:
        ms = await senders.ping(setting["url"], inside=setting["inside"])
    except senders.SendError as e:
        _failed(now, e.code, e.message)
        return "failed"
    state.last_ok_at, state.last_ms = now, round(ms)
    return "sent"


async def run_forever() -> None:
    """A ping every EVERY_SECONDS (counted from the last start, so a slow answer does not push the next one back)."""
    due = time.monotonic() + EVERY_SECONDS
    while True:
        await asyncio.sleep(max(0.0, due - time.monotonic()))
        due += EVERY_SECONDS
        if due < time.monotonic():      # a round that took longer than the period: start counting again
            due = time.monotonic() + EVERY_SECONDS
        try:
            await ping()
        except Exception:
            log.exception("The heartbeat ping failed; trying again in a minute")
