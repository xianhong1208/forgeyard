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

Nothing is sent while no channel exists, and nothing here runs on a request's path: the gateway never waits for a
notification (it only counts outcomes, a dict update, while a channel is on).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from sqlalchemy.orm import Session as DbSession

    from forgeyard.db import NotifyDelivery

EVENTS = ("fire", "resolve", "repeat", "flapping")


def enqueue(db: "DbSession", alert_id: int, channel_id: int, event: str) -> Optional["NotifyDelivery"]:
    """Queue one message about an alert for a channel, with its quiet hours and grouping (part of the extension
    interface, 1.6.4: an enterprise escalation queues more messages with it). The caller commits. None when the alert
    or the channel does not exist, or the channel is turned off."""
    from forgeyard.db import NotifyAlert, NotifyChannel, utcnow
    from forgeyard.notify import events

    if event not in EVENTS:
        raise ValueError(f"event: one of {', '.join(EVENTS)}")
    alert = db.get(NotifyAlert, alert_id)
    channel = db.get(NotifyChannel, channel_id)
    if alert is None or channel is None or not channel.enabled:
        return None
    return events.queue(db, alert, channel, event, utcnow())
