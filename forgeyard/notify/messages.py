"""What a notification says (1.6.4, #191), in the channel's language.

A message is a title (one line, e-mail's subject, PagerDuty's summary), a short text, the severity, and a link into
the console when PUBLIC_URL is set. The senders shape it for each service. 1.6.4's first part sends only the test
message; alerts' messages come with the event catalog.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
from urllib.parse import urlsplit

from forgeyard.config import get_settings

SEVERITIES = ("error", "warning", "info")


@dataclass(frozen=True)
class Message:
    id: str                    # stable per delivery: <install id>:notify:<delivery id> (retries keep it)
    group: str                 # the same for an alert's fire, repeats and resolve: PagerDuty's dedup_key
    kind: str                  # the event kind; "test" for a test message
    state: str                 # firing | resolved | test
    severity: str              # error | warning | info
    title: str
    text: str
    at: datetime
    url: Optional[str] = None
    scope: Optional[str] = None
    facts: dict = field(default_factory=dict)
    event: str = "test"        # fire | resolve | repeat | digest | test


def console_url(path: str) -> Optional[str]:
    base = get_settings().public_url.strip().rstrip("/")
    return f"{base}{path}" if base else None


def server_name() -> str:
    base = get_settings().public_url.strip()
    return (urlsplit(base).hostname if base else None) or "Forgeyard"


def test(*, message_id: str, language: str, by: str, channel: str, at: datetime) -> Message:
    when = at.strftime("%Y-%m-%d %H:%M UTC")
    server = server_name()
    if language == "zh-TW":
        title = f"[Forgeyard] 測試訊息：通知管道「{channel}」"
        text = f"這是 {server} 送出的測試訊息，收到就代表這個通知管道可以正常使用。由 {by} 於 {when} 送出。"
    else:
        title = f"[Forgeyard] Test message: channel {channel}"
        text = f"This is a test message from {server}: if you can read it, this channel works. Sent by {by} at {when}."
    return Message(id=message_id, group=message_id, kind="test", state="test", severity="info", title=title,
                   text=text, at=at, url=console_url("/notifications"), event="test")
