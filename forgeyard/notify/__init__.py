"""Notifications (1.6.4, #191): alerts sent to the places admins chose.

- channels.py: the nine kinds of channel, what each needs, and how its settings are checked;
- senders.py: one sender per kind, through the egress rules (forgeyard/gateway/egress.py), with secrets kept out of
  every error;
- outbox.py: the outbox (notify_deliveries): due messages are claimed, sent, retried with backoff and capped per
  channel; the log is kept 30 days;
- messages.py: a message, and the test message;
- kinds.py: the event kinds, their defaults and what admins changed;
- events.py: the evaluator: conditions every 15 seconds, alert states, grouping, quiet hours, flapping, mute;
- templates.py: what an alert's message says, in English or Traditional Chinese;
- the gateway's request outcomes of the last 5 minutes, for the error-rate kinds, are counted beside the gateway
  (forgeyard/gateway/outcomes.py), so the gateway never imports this package.

Nothing is sent while no channel exists (alerts are still worked out and shown in the console, 1.8.2), and nothing
here runs on a request's path: the gateway never waits for a notification (it only counts outcomes, a dict update).

**FORGEYARD_NOTIFY=off** (a copy of a server's data: a restored backup, a test or staging server, which keeps the
real server's channels and heartbeat URL), and a copy restored with `forgeyard restore --copy` until an admin clears it
on Backups (1.7.0): alerts are still worked out and shown in the console, but nothing is
queued for sending (events.py), messages already waiting in the outbox (left from the server the data came from) are
dropped with OFF_CODE instead of being sent (outbox.py), a test message is refused (409 notify_off) and the heartbeat
sends no ping (heartbeat.py). Turned on again, the alerts still firing then go out, as after a mute: nothing queued
while it was off goes out late.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from sqlalchemy.orm import Session as DbSession

    from forgeyard.db import NotifyDelivery

EVENTS = ("fire", "resolve", "repeat", "flapping")
OFF_CODE = "notify_off"
OFF_REASON = "Sending is off on this server (FORGEYARD_NOTIFY=off, or a restored copy not cleared yet)."


def sending() -> bool:
    """Whether this server sends notifications and heartbeat pings: False with FORGEYARD_NOTIFY=off (read at start),
    and on a restored copy until an admin clears it (1.7.0, #195: `forgeyard restore --copy`)."""
    from forgeyard.backup import state
    from forgeyard.config import get_settings

    return get_settings().notify_sending and not state.outbound_held()


def enqueue(db: "DbSession", alert_id: int, channel_id: int, event: str) -> Optional["NotifyDelivery"]:
    """Queue one message about an alert for a channel, with its quiet hours and grouping (part of the extension
    interface, 1.6.4: an enterprise escalation queues more messages with it). The caller commits. None when the alert
    or the channel does not exist, the channel is turned off, or sending is off on this server (FORGEYARD_NOTIFY)."""
    from forgeyard.db import NotifyAlert, NotifyChannel, utcnow
    from forgeyard.notify import events

    if event not in EVENTS:
        raise ValueError(f"event: one of {', '.join(EVENTS)}")
    if not sending():
        return None
    alert = db.get(NotifyAlert, alert_id)
    channel = db.get(NotifyChannel, channel_id)
    if alert is None or channel is None or not channel.enabled:
        return None
    return events.queue(db, alert, channel, event, utcnow())
