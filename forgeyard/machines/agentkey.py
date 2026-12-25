"""The server's side of the machine key pair (1.7.1, issue #466; design.md "Machine identity").

- Challenges: `POST CHALLENGE_PATH` hands out a nonce, valid CHALLENGE_TTL seconds and good for one use. The agent
  signs protocol.auth_message (its machine id, the server's host, the nonce and when it was issued) with its Ed25519
  key and opens the stream with `Authorization: Forgeyard-Key node=…, nonce=…, ts=…, sig=…`.
- Session tokens: a key-holding agent gets a short-lived token over its authenticated stream, which it sends as a
  bearer token on the relay, upload and tunnel requests. Never accepted on the stream itself, so a token taken from
  one of those requests cannot open a connection that would be given the next token.

Both are signed, not stored (1.8.0, #196): with several servers on one database an agent may fetch its challenge
from one server and open its stream on another, and its stream's server is not always the one its relay requests
reach. A nonce is `c1.<random>.<mac>` and a session token `fys_2.<machine id>.<expiry>.<random>.<mac>`, each mac an
HMAC-SHA256 with a key of its own derived from the server's secret key (security/crypto.py, Box.derive), so every
server that shares the secret key accepts what another one issued, and nothing else does. Compared in constant time;
expiry by the clock (servers keep their clocks in step, as for TLS), with CLOCK_SKEW of slack for an issue time
ahead of this server's clock. What stays in memory: the nonces already used here, so a nonce opens one stream on this
server; with several servers, another server would take it once more within CHALLENGE_TTL (a replayed Authorization
header, which travels only inside the agent's TLS connection; the signature still binds the machine, the host and the
time). Nothing stays in memory for tokens. A token says nothing about revocation:
store.authenticate checks the machine on every use, as before. Changing the secret key ends every token and nonce
(the agents reconnect and get new ones, as after a restart).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
import threading
import time
from collections import OrderedDict
from typing import Optional

from forgeyard.machines.protocol import KEY_SCHEME, SESSION_PREFIX, auth_host, auth_message

CHALLENGE_TTL = 60.0        # seconds a nonce may be used in
MAX_CHALLENGES = 10_000     # unexpired nonces used on this server, at most
SESSION_TTL = 600.0         # seconds a session token is valid
SESSION_RENEW = SESSION_TTL / 2   # a connected agent gets a new one this often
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


CHALLENGE_PREFIX = "c1."
SESSION_FORMAT = "2."       # after SESSION_PREFIX: the version of the token's format
CLOCK_SKEW = 5              # seconds an issue time may be ahead of this server's clock (another server issued it)
_CHALLENGE_PURPOSE = "agent-challenge/1"
_SESSION_PURPOSE = "agent-session/1"


def _mac(purpose: str, text: str) -> str:
    from forgeyard.security import crypto

    return b64encode(hmac.new(crypto.derive(purpose), text.encode(), hashlib.sha256).digest())


class _Challenges:
    def __init__(self):
        self._lock = threading.Lock()
        self._used: "OrderedDict[str, int]" = OrderedDict()   # nonces used on this server -> issued_at

    def issue(self, now: Optional[float] = None) -> tuple[str, int]:
        now = time.time() if now is None else now
        issued = int(now)
        body = f"{CHALLENGE_PREFIX}{secrets.token_urlsafe(16)}"
        return f"{body}.{_mac(_CHALLENGE_PURPOSE, f'{body}.{issued}')}", issued

    def take(self, nonce: str, issued_at: int, now: Optional[float] = None) -> bool:
        """True once (on this server) for a nonce a server with this secret key issued at `issued_at` and that has not
        expired. Refused while MAX_CHALLENGES unexpired nonces were used here: a flood of challenges then fails sign-ins
        for at most CHALLENGE_TTL, but never lets a used nonce through again."""
        now = time.time() if now is None else now
        body, dot, mac = (nonce or "").rpartition(".")
        if not dot or not body.startswith(CHALLENGE_PREFIX) or not isinstance(issued_at, int):
            return False
        if not hmac.compare_digest(mac.encode(), _mac(_CHALLENGE_PURPOSE, f"{body}.{issued_at}").encode()):
            return False
        if not (issued_at - CLOCK_SKEW <= now and now - issued_at <= CHALLENGE_TTL):
            return False
        with self._lock:
            self._prune(now)
            if nonce in self._used or len(self._used) >= MAX_CHALLENGES:
                return False
            self._used[nonce] = issued_at
        return True

    def _prune(self, now: float) -> None:
        while self._used:
            nonce, at = next(iter(self._used.items()))
            if now - at <= CHALLENGE_TTL:
                break
            self._used.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._used.clear()


class _Sessions:
    def issue(self, node_id: int, now: Optional[float] = None) -> tuple[str, int]:
        now = time.time() if now is None else now
        body = f"{SESSION_PREFIX}{SESSION_FORMAT}{int(node_id)}.{int(now + SESSION_TTL)}.{secrets.token_urlsafe(8)}"
        return f"{body}.{_mac(_SESSION_PURPOSE, body)}", int(SESSION_TTL)

    def node_of(self, token: Optional[str], now: Optional[float] = None) -> Optional[int]:
        """The machine a token was issued to, while it has not expired; None for anything else (a token made before
        1.8.0, which was kept in one server's memory, included)."""
        token = (token or "").strip()
        if not token.startswith(SESSION_PREFIX + SESSION_FORMAT) or len(token) > 200:
            return None
        body, dot, mac = token.rpartition(".")
        if not dot or not hmac.compare_digest(mac.encode(), _mac(_SESSION_PURPOSE, body).encode()):
            return None
        node, _, rest = body[len(SESSION_PREFIX + SESSION_FORMAT):].partition(".")
        expires = rest.partition(".")[0]
        if not (node.isdigit() and expires.isdigit()):
            return None
        now = time.time() if now is None else now
        if not (now < int(expires) <= now + SESSION_TTL + CLOCK_SKEW):
            return None
        return int(node)

    def clear(self) -> None:
        pass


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
CHALLENGE_REFUSED = "challenge_refused"   # a nonce no server with this secret key issued, used, or expired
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
