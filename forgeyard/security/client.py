"""Who is calling: the client IP, honouring X-Forwarded-For only from trusted proxies."""

from __future__ import annotations

from starlette.requests import HTTPConnection

from forgeyard.config import get_settings


def client_ip(request: HTTPConnection) -> str:
    """A request's or a WebSocket's client (1.4.6: agents' connections too, so a machine behind the documented
    reverse proxy is known by its own address, not the proxy's)."""
    peer = request.client.host if request.client else "unknown"
    if peer in get_settings().trusted_proxy_list:
        forwarded = request.headers.get("x-forwarded-for", "")
        # The right-most address not added by one of our proxies is the client.
        for hop in reversed([h.strip() for h in forwarded.split(",") if h.strip()]):
            if hop not in get_settings().trusted_proxy_list:
                return hop
    return peer
