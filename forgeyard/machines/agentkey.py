"""The server's side of the machine key pair (1.7.1, issue #466; design.md "Machine identity").

- Challenges: `POST CHALLENGE_PATH` hands out a random nonce, valid CHALLENGE_TTL seconds and good for one use. The
  agent signs protocol.auth_message (its machine id, the server's host, the nonce and when it was issued) with its
  Ed25519 key and opens the stream with `Authorization: Forgeyard-Key node=…, nonce=…, ts=…, sig=…`.
- Session tokens: a key-holding agent gets a short-lived token over its authenticated stream, which it sends as a
  bearer token on the relay, upload and tunnel requests. Never accepted on the stream itself, so a token taken from
  one of those requests cannot open a connection that would be given the next token.

Both live in this process's memory only (the hub that holds the agents' connections is in memory too): a server
restart drops them, and every agent reconnects and gets new ones.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import secrets
import threading
import time
from collections import OrderedDict
from typing import Optional

from forgeyard.machines.protocol import KEY_SCHEME, SESSION_PREFIX, auth_host, auth_message

CHALLENGE_TTL = 60.0        # seconds a nonce may be used in
MAX_CHALLENGES = 10_000     # outstanding nonces kept; the oldest go first
SESSION_TTL = 600.0         # seconds a session token is valid
SESSION_RENEW = SESSION_TTL / 2   # a connected agent gets a new one this often
MAX_SESSIONS = 20_000
PUBLIC_KEY_CHARS = 43       # 32 bytes, base64url without padding


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def valid_public_key(text) -> Optional[str]:
    """The public key as stored (base64url of the 32 raw bytes), or None when it is not an Ed25519 public key."""
    if not isinstance(text, str) or len(text) != PUBLIC_KEY_CHARS:
        return None
    try:
        raw = _b64decode(text)
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        Ed25519PublicKey.from_public_bytes(raw)
    except (ValueError, binascii.Error):
        return None
    return b64encode(raw)


def verify(public_key: str, message: bytes, signature: str) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        Ed25519PublicKey.from_public_bytes(_b64decode(public_key)).verify(_b64decode(signature), message)
        return True
    except (InvalidSignature, ValueError, binascii.Error):
        return False


class _Challenges:
    def __init__(self):
        self._lock = threading.Lock()
        self._items: "OrderedDict[str, int]" = OrderedDict()   # nonce -> issued_at (unix seconds)

    def issue(self, now: Optional[float] = None) -> tuple[str, int]:
        now = time.time() if now is None else now
        nonce = secrets.token_urlsafe(32)
        with self._lock:
            self._prune(now)
            while len(self._items) >= MAX_CHALLENGES:
                self._items.popitem(last=False)
            self._items[nonce] = int(now)
        return nonce, int(now)

    def take(self, nonce: str, issued_at: int, now: Optional[float] = None) -> bool:
        """True once for a nonce this server issued at `issued_at` and that has not expired; it is gone after."""
        now = time.time() if now is None else now
        with self._lock:
            at = self._items.pop(nonce, None)
        return at is not None and at == issued_at and now - at <= CHALLENGE_TTL

    def _prune(self, now: float) -> None:
        while self._items:
            nonce, at = next(iter(self._items.items()))
            if now - at <= CHALLENGE_TTL:
                break
            self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class _Sessions:
    def __init__(self):
        self._lock = threading.Lock()
        self._items: "OrderedDict[str, tuple[int, float]]" = OrderedDict()   # sha256(token) -> (node id, expires)

    def issue(self, node_id: int, now: Optional[float] = None) -> tuple[str, int]:
        now = time.monotonic() if now is None else now
        token = SESSION_PREFIX + secrets.token_urlsafe(32)
        with self._lock:
            for key in [k for k, (_, exp) in self._items.items() if exp <= now]:
                del self._items[key]
            while len(self._items) >= MAX_SESSIONS:
                self._items.popitem(last=False)
            self._items[hashlib.sha256(token.encode()).hexdigest()] = (int(node_id), now + SESSION_TTL)
        return token, int(SESSION_TTL)

    def node_of(self, token: Optional[str], now: Optional[float] = None) -> Optional[int]:
        if not token or not token.startswith(SESSION_PREFIX):
            return None
        now = time.monotonic() if now is None else now
        with self._lock:
            item = self._items.get(hashlib.sha256(token.strip().encode()).hexdigest())
        if item is None or item[1] <= now:
            return None
        return item[0]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


challenges = _Challenges()
sessions = _Sessions()


def parse_authorization(header: str) -> Optional[dict]:
    """`Forgeyard-Key node=12, nonce=…, ts=…, sig=…[, host=…]` -> {node, nonce, ts, sig, host}; None for anything else.
    `host`, the host the agent dialled, only explains a refusal (host_mismatch): what is checked is the Host header."""
    scheme, _, rest = (header or "").strip().partition(" ")
    if scheme.lower() != KEY_SCHEME:
        return None
    fields = {}
    for part in rest.split(","):
        name, eq, value = part.strip().partition("=")
        if eq and name in ("node", "nonce", "ts", "sig", "host") and len(value) <= 200:
            fields[name] = value.strip()
    try:
        return {"node": int(fields["node"]), "nonce": fields["nonce"], "ts": int(fields["ts"]), "sig": fields["sig"],
                "host": fields.get("host")}
    except (KeyError, ValueError):
        return None


# Why a signed challenge was refused (check_proof), as the server says it to the agent and Setup health.
CHALLENGE_REFUSED = "challenge_refused"   # a nonce this server did not issue, used, or expired
HOST_MISMATCH = "host_mismatch"           # signed for the host the agent dialled, which is not the Host received
BAD_SIGNATURE = "bad_signature"
NO_PROOF = "no_proof"                     # a key offered without a signed challenge


def check_proof(public_key: Optional[str], fields: dict, host: str) -> Optional[str]:
    """None when `fields` (parse_authorization, or the proof in a hello's agent_key) prove the holder of `public_key`
    asked to connect to `host` now: the nonce is one this server issued, unused and not expired (it is used up here
    either way), and the signature covers this machine, this host, that nonce and its time. Otherwise why not."""
    if not challenges.take(fields["nonce"], fields["ts"]):
        return CHALLENGE_REFUSED
    if not public_key:
        return BAD_SIGNATURE
    if verify(public_key, auth_message(fields["node"], auth_host(host), fields["nonce"], fields["ts"]), fields["sig"]):
        return None
    dialled = fields.get("host")
    if (dialled and auth_host(dialled) != auth_host(host)
            and verify(public_key, auth_message(fields["node"], auth_host(dialled), fields["nonce"], fields["ts"]),
                       fields["sig"])):
        return HOST_MISMATCH
    return BAD_SIGNATURE


def host_mismatch_text(received: str, dialled: Optional[str]) -> str:
    return (f"The server received the Host header {auth_host(received)!r}, but the agent dialled "
            f"{auth_host(dialled or '')!r}: a proxy between them rewrites the Host header. Set it to keep the "
            "Host header (nginx: proxy_set_header Host $http_host; Traefik: passHostHeader), or point the agent at "
            "the host name the server receives.")


def reset() -> None:
    """Tests."""
    challenges.clear()
    sessions.clear()
