"""Notifications (1.6.4, #191): alerts sent to the places admins chose.

- channels.py: the nine kinds of channel, what each needs, and how its settings are checked;
- senders.py: one sender per kind, through the egress rules (forgeyard/gateway/egress.py), with secrets kept out of
  every error;
- outbox.py: the outbox (notify_deliveries): due messages are claimed, sent, retried with backoff and capped per
  channel; the log is kept 30 days;
- messages.py: what a message says, in the channel's language.

Nothing is sent while no channel exists, and nothing here runs on a request's path: the gateway never waits for it.
"""
