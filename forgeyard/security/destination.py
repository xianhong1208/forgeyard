"""A stored secret belongs to the address it was entered for (1.6.5).

Provider keys, notification secrets (tokens, the SMTP password, a webhook's signing secret and header values) and the
identity provider's client secret are write-only: the API never shows them again, so a change of settings keeps them
unless new ones are sent. Kept across a change of *destination*, though, one edit of an address would send the
stored secret to a server the person who entered it never chose. So a change of origin (scheme, host or port) drops
every stored secret the same request does not send again, and the answer names what was dropped. A new path on the
same origin keeps them.
"""

from __future__ import annotations

from typing import Optional
from urllib.parse import urlsplit

DEFAULT_PORTS = {"https": 443, "http": 80}


def origin(url: Optional[str]) -> Optional[tuple[str, str, int]]:
    """(scheme, host, port) of a URL, the host in lower case without a trailing dot; None for no URL or a port
    that is not a number (then any change counts as a move)."""
    if not url:
        return None
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    try:
        port = parts.port or DEFAULT_PORTS.get(scheme, 0)
    except ValueError:
        return None
    return scheme, host, port


def moved(before: Optional[str], after: Optional[str]) -> bool:
    """Whether a secret stored for `before` would now go to another origin."""
    if before == after:
        return False
    a, b = origin(before), origin(after)
    return a is None or b is None or a != b
