"""1.7.0 (#441): the certificate the server's public address serves.

A server behind a proxy that ends TLS with its own certificate (Cloudflare, ngrok, a load balancer) still has
Forgeyard's CA at the origin. A join command that pins that CA then gives an agent a pin the proxy's certificate
never matches, and the agent refuses the server over and over. So before a join command pins the CA, the server
connects to the address the command names and looks at the certificate it gets back:

- signed by the CA the command would pin: the pin stays;
- signed by another CA: the command carries no pin (the agent uses its system's trust store), and the join dialog
  and Setup health say which issuer served the address;
- no answer (no route to its own address, a firewall, a timeout): the pin stays, as before 1.7.0.

Each address is checked at most every CHECK_SECONDS (FAILED_SECONDS after no answer). Blocking: called from sync
routes and Setup health, which run in worker threads.
"""

from __future__ import annotations

import logging
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

from forgeyard.security import tls

log = logging.getLogger("forgeyard.tls")

CHECK_SECONDS = 600.0
FAILED_SECONDS = 120.0
TIMEOUT = 5.0


@dataclass(frozen=True)
class Front:
    """What `url` served. `ours`: signed by the pinned CA (None: not known, the check got no answer)."""
    url: str
    ours: Optional[bool]
    issuer: Optional[str] = None       # the served certificate's issuer, when not ours
    public: bool = False               # the system's trust store accepts it (for the agent without a pin)
    error: Optional[str] = None        # why nothing is known

    def out(self) -> Optional[dict]:
        """For the API: None unless another certificate serves the address."""
        if self.ours is not False:
            return None
        return {"url": self.url, "issuer": self.issuer, "publicly_trusted": self.public}


_lock = threading.Lock()
_cache: dict[tuple[str, str], tuple[float, Front]] = {}


def reset() -> None:
    with _lock:
        _cache.clear()


def _address(url: str) -> tuple[str, int]:
    parts = urlsplit(url)
    return parts.hostname or "", parts.port or 443


def _handshake(host: str, port: int, ctx: ssl.SSLContext) -> bytes:
    """The leaf certificate (DER) after a TLS handshake with `ctx`; raises what the handshake raises."""
    with socket.create_connection((host, port), timeout=TIMEOUT) as raw:
        with ctx.wrap_socket(raw, server_hostname=host) as s:
            return s.getpeercert(binary_form=True) or b""


def _issuer(der: bytes) -> Optional[str]:
    from cryptography import x509
    from cryptography.x509.oid import NameOID

    try:
        name = x509.load_der_x509_certificate(der).issuer
    except ValueError:
        return None
    for oid in (NameOID.ORGANIZATION_NAME, NameOID.COMMON_NAME):
        attrs = name.get_attributes_for_oid(oid)
        if attrs:
            return str(attrs[0].value)
    return name.rfc4514_string() or None


def check(url: str, anchor_pem: str) -> Front:
    """Connect to `url` and decide whether `anchor_pem` signed the certificate it serves (no cache)."""
    host, port = _address(url)
    pinned = ssl.create_default_context(cadata=anchor_pem)
    pinned.check_hostname = False          # the question is who signed it; the agent checks the name itself
    pinned.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    try:
        _handshake(host, port, pinned)
        return Front(url, True)
    except ssl.SSLCertVerificationError:
        pass
    except (OSError, ValueError) as e:      # no route, refused, timeout, a TLS error that is not about trust
        return Front(url, None, error=str(e) or type(e).__name__)
    plain = ssl.create_default_context()
    plain.check_hostname = False
    plain.verify_mode = ssl.CERT_NONE
    try:
        issuer = _issuer(_handshake(host, port, plain))
    except (OSError, ValueError) as e:
        return Front(url, None, error=str(e) or type(e).__name__)
    try:
        _handshake(host, port, ssl.create_default_context())
        public = True
    except (OSError, ValueError):
        public = False
    return Front(url, False, issuer=issuer, public=public)


def state(url: str, anchor_pem: str) -> Front:
    """check(), at most every CHECK_SECONDS per address and CA."""
    key = (url, tls.fingerprint(anchor_pem))
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
    if hit is not None and now < hit[0]:
        return hit[1]
    found = check(url, anchor_pem)
    if found.ours is False and (hit is None or hit[1].ours is not False):
        log.warning("%s is served by a certificate the server's CA did not sign (issuer: %s): join commands for it "
                    "carry no CA fingerprint, so agents use their system's trust store.", url,
                    found.issuer or "unknown")
    with _lock:
        _cache[key] = (now + (FAILED_SECONDS if found.ours is None else CHECK_SECONDS), found)
    return found


def pin(server: str) -> tuple[Optional[str], Optional[Front]]:
    """The CA fingerprint a join command for `server` carries (None: no pin), and the reason when the pin was
    left out because another certificate serves `server`."""
    anchor = tls.trust_anchor_pem()
    if not anchor or not server.startswith("https://"):
        return None, None
    front = state(server, anchor)
    if front.ours is False:
        return None, front
    return tls.fingerprint(anchor), None


def others() -> list[Front]:
    """Addresses a recent check found served by another certificate (join dialogs opened at them)."""
    now = time.monotonic()
    with _lock:
        return [f for until, f in _cache.values() if now < until and f.ours is False]
