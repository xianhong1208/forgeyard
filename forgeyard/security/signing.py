"""Signed webhooks (1.6.4, #191): how a receiver knows a request came from this server and was not changed.

Two headers on every signed request, the same for a notification webhook and for the enterprise edition's log export:

    X-Forgeyard-Timestamp: <unix seconds>
    X-Forgeyard-Signature: sha256=<hex of HMAC-SHA256(secret, "<timestamp>." + body)>

The receiver computes the same HMAC over the timestamp, a dot and the raw body with the shared secret, compares it in
constant time, and refuses a timestamp more than a few minutes old (a replayed request). The guide's "Check a
webhook's signature" has a receiver in Python and the test vector (tests/test_notify_channels.py, FY-SIGN-001).
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Optional

TIMESTAMP = "X-Forgeyard-Timestamp"
SIGNATURE = "X-Forgeyard-Signature"


def signature(secret: str, timestamp: str, body: bytes) -> str:
    """The signature header's value: `sha256=` and the hex HMAC-SHA256 with `secret` over `<timestamp>.<body>`."""
    mac = hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def headers(secret: str, body: bytes, now: Optional[float] = None) -> dict[str, str]:
    """Both headers for `body`, stamped with `now` (the current time when not given)."""
    stamp = str(int(time.time() if now is None else now))
    return {TIMESTAMP: stamp, SIGNATURE: signature(secret, stamp, body)}
