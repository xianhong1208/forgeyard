"""The machine's identity (1.7.1, issue #466; design.md "Machine identity"): an Ed25519 key pair.

The private key is `identity.key` in the state directory (PKCS #8 PEM, mode 0600) and never leaves the machine; the
server keeps only the public key. To open its stream the agent asks the server for a one-time challenge, signs it
together with its machine id and the host it dials (protocol.auth_message), and sends the signature. Its relay,
upload and tunnel requests carry a short-lived session token the server gives it over that stream.

An agent that joined before 1.7.1 holds a bearer credential (credential.json). It makes a key pair, connects with
the credential and sends its public key in the hello, with a challenge signed as for a key sign-in; when the welcome
says the server registered it, the credential is removed from credential.json (the server no longer accepts it
anyway). When the server could not check the signature over that connection (a proxy that rewrites the Host header),
it keeps the credential and says why; so does a server older than 1.7.1, which never registers a key.

Without the `cryptography` package (it is in the agent's requirements) the agent has no key and behaves as before.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from forgeyard import __version__
from forgeyard.agent import state
from forgeyard.machines.protocol import CHALLENGE_PATH, auth_host, auth_message

log = logging.getLogger("forgeyard.agent")

KEY_FILE = "identity.key"


class KeyAuthUnavailable(Exception):
    """The server hands out no challenge (older than 1.7.1)."""


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def available() -> bool:
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa: F401
    except ImportError:
        return False
    return True


def load_key(state_dir: Path):
    """The machine's private key, or None (none made yet, or no `cryptography` package)."""
    path = state_dir / KEY_FILE
    if not available() or not path.exists():
        return None
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError(f"{path} is not an Ed25519 private key")
    return key


def new_key(state_dir: Path):
    """Make a new key pair and keep its private key in the state directory (0600), replacing any earlier one.
    None without the `cryptography` package."""
    if not available():
        return None
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    state_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(state_dir, 0o700)
    path = state_dir / KEY_FILE
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return key


def public_key_of(key) -> str:
    from cryptography.hazmat.primitives import serialization

    return _b64(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def challenge(server: str, ssl_context: Optional[ssl.SSLContext], timeout: float = 10.0) -> dict:
    """A one-time nonce from the server: {nonce, issued_at}. KeyAuthUnavailable from a server before 1.7.1."""
    req = urllib.request.Request(server + CHALLENGE_PATH, data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "User-Agent": f"forgeyard-agent/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        if e.code in (404, 405):
            raise KeyAuthUnavailable(f"{server} hands out no challenge (HTTP {e.code}): a server before 1.7.1") from None
        raise ConnectionError(f"the server refused a challenge (HTTP {e.code})") from None
    if not isinstance(data, dict) or not isinstance(data.get("nonce"), str) or not isinstance(data.get("issued_at"), int):
        raise ConnectionError("the server's challenge is malformed")
    return data


class Identity:
    """What the agent proves itself with: its key pair and, until the server registers the key, its bearer
    credential; and the session token for its other requests."""

    def __init__(self, state_dir: Path, saved: dict, key=None):
        self.state_dir = state_dir
        self.saved = dict(saved)
        self.credential: Optional[str] = saved.get("credential") or None
        self.node_id = saved.get("node_id")
        self.key = key
        self._session: Optional[str] = None

    @classmethod
    def load(cls, state_dir: Path, saved: dict) -> "Identity":
        """The identity in the state directory. A machine with a bearer credential and no key gets a key pair now,
        which it registers at its next connection."""
        key = load_key(state_dir)
        if key is None and saved.get("credential"):
            key = new_key(state_dir)
            if key is not None:
                log.info("Made this machine's key pair (%s); the server registers it at the next connection.",
                         state_dir / KEY_FILE)
        return cls(state_dir, saved, key)

    @property
    def public_key(self) -> Optional[str]:
        return public_key_of(self.key) if self.key is not None else None

    def can_sign(self) -> bool:
        return self.key is not None and isinstance(self.node_id, int)

    def _signed(self, server: str, ssl_context: Optional[ssl.SSLContext]) -> dict:
        """A fresh challenge, signed for the host the agent dials: {nonce, issued_at, signature, host}."""
        c = challenge(server, ssl_context)
        host = auth_host(urlsplit(server).netloc)
        sig = self.key.sign(auth_message(self.node_id, host, c["nonce"], c["issued_at"]))
        return {"nonce": c["nonce"], "issued_at": c["issued_at"], "signature": _b64(sig), "host": host}

    def signed_authorization(self, server: str, ssl_context: Optional[ssl.SSLContext]) -> str:
        """`Forgeyard-Key …` for one stream connection."""
        s = self._signed(server, ssl_context)
        return (f"Forgeyard-Key node={self.node_id}, nonce={s['nonce']}, ts={s['issued_at']}, sig={s['signature']}, "
                f"host={s['host']}")

    def key_offer(self, server: str, ssl_context: Optional[ssl.SSLContext]) -> dict:
        """The hello's `agent_key` on a connection the bearer credential opens: the public key and a challenge signed
        exactly as for a key sign-in, which the server checks over this same connection before it registers the key
        (a proxy that rewrites the Host header would otherwise lock the machine out). KeyAuthUnavailable from a
        server before 1.7.1."""
        return {"public_key": self.public_key, **self._signed(server, ssl_context)}

    def registered(self) -> None:
        """The server holds this machine's public key: the bearer credential is dead, forget it."""
        if not self.credential:
            return
        self.credential = None
        self.saved.pop("credential", None)
        self.saved["identity"] = "key"
        state.save(self.state_dir, self.saved)
        log.info("The server registered this machine's key pair; its bearer credential was removed from %s.",
                 self.state_dir / state.CREDENTIAL_FILE)

    def set_session(self, token) -> None:
        """The server renews it every SESSION_RENEW seconds, well before it expires."""
        if isinstance(token, str) and token:
            self._session = token

    def request_token(self) -> str:
        """The bearer token for a relay, upload or tunnel request: the session token the stream got, else the bearer
        credential (a server before 1.7.1)."""
        return self._session or self.credential or ""
