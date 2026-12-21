"""The backup archive (`.fybak`, 1.7.0, #195): one file with everything a server needs to read its data, sealed.

    offset  size  what
    0       8     magic  b"FYBACKUP"
    8       4     N, the header's length in bytes (big-endian)
    12      N     header: UTF-8 JSON (below), readable without a key
    12+N    rest  the body: a gzip-compressed tar, cut into chunks of `chunk_bytes`, each sealed on its own

The header:

    {"format": "forgeyard-backup", "version": 1, "created_at": "2026-12-17T03:00:00+00:00",
     "server_version": "1.7.0", "edition": "community", "database": true,
     "cipher": {"name": "aes-256-gcm-chunks", "chunk_bytes": 1048576, "nonce_prefix": "<base64, 7 bytes>"},
     "recipients": [{"type": "passphrase", "kdf": {"name": "argon2id", "memory_kib": 65536, "iterations": 3,
                                                   "lanes": 4, "salt": "<base64, 16 bytes>"},
                     "nonce": "<base64, 12 bytes>", "wrapped": "<base64: the data key sealed, 48 bytes>"}]}

- Every archive has its own random data key (32 bytes). Chunk i is AES-256-GCM with that key, the nonce
  `nonce_prefix || i (4 bytes, big-endian) || last (1 byte: 1 on the final chunk, else 0)`, and as associated data the
  SHA-256 of everything before the body (magic, length, header). A changed header, a changed, swapped, dropped or
  added chunk and a cut-off file are all refused; nothing is written from an archive that does not open whole.
- A **recipient** holds the data key sealed for someone who may open the archive. `passphrase`: the key of the
  backup passphrase, Argon2id (the parameters of the key backup, forgeyard/security/keybackup.py) of the passphrase
  with the recipient's salt; the data key is sealed with it (AES-256-GCM, associated data b"forgeyard-backup-key").
  An extension may add recipients of other types (the enterprise edition: an offline public key) and open them
  (forgeyard/extensions.py, `backup_recipients` and `backup_unwrap`).
- The server keeps the passphrase's key (not the passphrase) sealed with its secret key, so scheduled backups run
  unattended (forgeyard/backup/keys.py). The **emergency kit** is that key as a small text file: it opens the
  archives as the passphrase does.

The tar's members are listed in forgeyard/backup/make.py (`manifest.json` last, with every other member's SHA-256).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import secrets
import struct
from dataclasses import dataclass
from typing import BinaryIO, Callable, Iterable, Optional

from forgeyard.security import keybackup

MAGIC = b"FYBACKUP"
FORMAT = "forgeyard-backup"
VERSION = 1
EXTENSION = ".fybak"
CIPHER = "aes-256-gcm-chunks"
CHUNK_BYTES = 1024 * 1024
MAX_CHUNK_BYTES = 16 * 1024 * 1024
TAG = 16
DEK_BYTES = 32
PREFIX_BYTES = 7
MAX_HEADER = 64 * 1024
WRAP_AAD = b"forgeyard-backup-key"
KIT_FORMAT = "forgeyard-backup-kit"


class ArchiveError(Exception):
    """The archive cannot be opened: not one, an unknown version, cut off, changed, or no key that opens it."""


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def unb64(text: object, what: str, size: Optional[int] = None) -> bytes:
    if not isinstance(text, str):
        raise ArchiveError(f"The archive's {what} is missing.")
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ArchiveError(f"The archive's {what} is not base64.") from None
    if size is not None and len(raw) != size:
        raise ArchiveError(f"The archive's {what} must be {size} bytes, not {len(raw)}.")
    return raw


# ------------------------------------------------------------------ the passphrase's key
@dataclass(frozen=True)
class PassphraseKey:
    """The key a passphrase gives with one salt: what seals the data key of every archive the server makes."""
    key: bytes
    salt: bytes
    memory_kib: int = keybackup.MEMORY_KIB
    iterations: int = keybackup.ITERATIONS
    lanes: int = keybackup.LANES

    def kdf(self) -> dict:
        return {"name": keybackup.KDF_NAME, "memory_kib": self.memory_kib, "iterations": self.iterations,
                "lanes": self.lanes, "salt": b64(self.salt)}


def derive(passphrase: str, salt: Optional[bytes] = None) -> PassphraseKey:
    salt = salt or secrets.token_bytes(keybackup.SALT_BYTES)
    return PassphraseKey(keybackup._derive(passphrase, salt, keybackup.MEMORY_KIB, keybackup.ITERATIONS,
                                           keybackup.LANES), salt)


def _check_kdf(kdf: object) -> dict:
    if not isinstance(kdf, dict) or kdf.get("name") != keybackup.KDF_NAME:
        raise ArchiveError(f"The archive names a key derivation this Forgeyard does not use ({kdf!r}).")
    for name, low, high in (("memory_kib", keybackup.MIN_MEMORY_KIB, keybackup.MAX_MEMORY_KIB),
                            ("iterations", keybackup.MIN_ITERATIONS, keybackup.MAX_ITERATIONS),
                            ("lanes", keybackup.MIN_LANES, keybackup.MAX_LANES)):
        value = kdf.get(name)
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise ArchiveError(f"The archive's {name} ({value!r}) is outside {low}–{high}: it is damaged.")
    unb64(kdf.get("salt"), "salt", keybackup.SALT_BYTES)
    return kdf


def passphrase_recipient(pk: PassphraseKey, dek: bytes) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = secrets.token_bytes(12)
    return {"type": "passphrase", "kdf": pk.kdf(), "nonce": b64(nonce),
            "wrapped": b64(AESGCM(pk.key).encrypt(nonce, dek, WRAP_AAD))}


def _unwrap(key: bytes, recipient: dict) -> Optional[bytes]:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        dek = AESGCM(key).decrypt(unb64(recipient.get("nonce"), "nonce", 12),
                                  unb64(recipient.get("wrapped"), "sealed key"), WRAP_AAD)
    except InvalidTag:
        return None
    return dek if len(dek) == DEK_BYTES else None


def unwrap_with_passphrase(header: dict, passphrase: str) -> Optional[bytes]:
    for r in header["recipients"]:
        if r.get("type") == "passphrase":
            kdf = _check_kdf(r.get("kdf"))
            key = keybackup._derive(passphrase, unb64(kdf["salt"], "salt"), kdf["memory_kib"], kdf["iterations"],
                                    kdf["lanes"])
            dek = _unwrap(key, r)
            if dek is not None:
                return dek
    return None


def unwrap_with_key(header: dict, pk: PassphraseKey) -> Optional[bytes]:
    """With the passphrase's key itself (the server's, or an emergency kit's): no key derivation."""
    for r in header["recipients"]:
        if r.get("type") == "passphrase" and (r.get("kdf") or {}).get("salt") == b64(pk.salt):
            dek = _unwrap(pk.key, r)
            if dek is not None:
                return dek
    return None


# ------------------------------------------------------------------ the emergency kit
def kit_text(pk: PassphraseKey, *, made_at: str, server: str) -> str:
    body = json.dumps({"format": KIT_FORMAT, "version": 1, "key": b64(pk.key), "kdf": pk.kdf(), "made_at": made_at,
                       "server": server}, indent=2)
    return ("# Forgeyard backup emergency kit. It opens this server's backup archives like the backup passphrase\n"
            "# does: keep it as safe as the passphrase, and apart from the archives.\n"
            "#   python -m forgeyard restore <archive> --kit <this file>\n" + body + "\n")


def read_kit(text: str) -> PassphraseKey:
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    try:
        data = json.loads("\n".join(lines))
    except ValueError:
        raise ArchiveError("This is not a Forgeyard backup emergency kit (it cannot be read).") from None
    if not isinstance(data, dict) or data.get("format") != KIT_FORMAT or data.get("version") != 1:
        raise ArchiveError("This is not a Forgeyard backup emergency kit.")
    kdf = _check_kdf(data.get("kdf"))
    return PassphraseKey(unb64(data.get("key"), "kit key", 32), unb64(kdf["salt"], "salt"), kdf["memory_kib"],
                         kdf["iterations"], kdf["lanes"])


# ------------------------------------------------------------------ writing
def _nonce(prefix: bytes, i: int, last: bool) -> bytes:
    return prefix + struct.pack(">I", i) + (b"\x01" if last else b"\x00")


class SealingWriter(io.RawIOBase):
    """A file-like object the tar is written into: the bytes are sealed chunk by chunk into `out`. close() seals the
    last chunk (possibly empty) with the last flag; it must be called for the archive to open."""

    def __init__(self, out: BinaryIO, dek: bytes, prefix: bytes, aad: bytes, chunk: Optional[int] = None):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        super().__init__()
        self._out, self._aes, self._prefix, self._aad = out, AESGCM(dek), prefix, aad
        self._chunk = chunk or CHUNK_BYTES
        self._buf = bytearray()
        self._i = 0
        self.plain_bytes = 0

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        self._buf += data
        self.plain_bytes += len(data)
        while len(self._buf) > self._chunk:   # keep at least one byte back: the final chunk is sealed at close()
            self._seal(bytes(self._buf[:self._chunk]), last=False)
            del self._buf[:self._chunk]
        return len(data)

    def _seal(self, data: bytes, *, last: bool) -> None:
        if self._i >= 2**32 - 1:
            raise ArchiveError("The archive is too large for one data key.")
        self._out.write(self._aes.encrypt(_nonce(self._prefix, self._i, last), data, self._aad))
        self._i += 1

    def close(self) -> None:
        if not self.closed:
            self._seal(bytes(self._buf), last=True)
            self._buf.clear()
        super().close()


def header_bytes(header: dict) -> bytes:
    raw = json.dumps(header, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_HEADER:
        raise ArchiveError("The archive's header is too large.")
    return MAGIC + struct.pack(">I", len(raw)) + raw


def new_header(*, created_at: str, server_version: str, edition: str, database: bool,
               recipients: list[dict], chunk: Optional[int] = None) -> tuple[dict, bytes]:
    prefix = secrets.token_bytes(PREFIX_BYTES)
    return ({"format": FORMAT, "version": VERSION, "created_at": created_at, "server_version": server_version,
             "edition": edition, "database": database,
             "cipher": {"name": CIPHER, "chunk_bytes": chunk or CHUNK_BYTES, "nonce_prefix": b64(prefix)},
             "recipients": recipients}, prefix)


# ------------------------------------------------------------------ reading
def read_header(fh: BinaryIO) -> tuple[dict, bytes]:
    """(header, the bytes before the body) after checking everything that needs no key. Leaves `fh` at the body."""
    start = fh.read(len(MAGIC) + 4)
    if len(start) < len(MAGIC) + 4 or start[:len(MAGIC)] != MAGIC:
        raise ArchiveError("This is not a Forgeyard backup archive (it does not start with the archive's mark).")
    (size,) = struct.unpack(">I", start[len(MAGIC):])
    if size == 0 or size > MAX_HEADER:
        raise ArchiveError("The archive's header has an impossible length: the file is damaged.")
    raw = fh.read(size)
    if len(raw) < size:
        raise ArchiveError("The archive is cut off: it ends inside its header.")
    try:
        header = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ArchiveError("The archive's header cannot be read: the file is damaged.") from None
    if not isinstance(header, dict) or header.get("format") != FORMAT:
        raise ArchiveError("This is not a Forgeyard backup archive (its header names another format).")
    if header.get("version") != VERSION:
        raise ArchiveError(f"This archive has format version {header.get('version')!r}; this Forgeyard reads version "
                           f"{VERSION}. Use the Forgeyard version that made it, or a newer one.")
    cipher = header.get("cipher")
    if not isinstance(cipher, dict) or cipher.get("name") != CIPHER:
        raise ArchiveError(f"The archive names a cipher this Forgeyard does not use ({cipher!r}).")
    chunk = cipher.get("chunk_bytes")
    if not isinstance(chunk, int) or isinstance(chunk, bool) or not 1 <= chunk <= MAX_CHUNK_BYTES:
        raise ArchiveError("The archive's chunk size is impossible: the file is damaged.")
    unb64(cipher.get("nonce_prefix"), "nonce prefix", PREFIX_BYTES)
    if not isinstance(header.get("recipients"), list) or not header["recipients"]:
        raise ArchiveError("The archive names nobody who can open it: it is damaged.")
    return header, start + raw


class OpeningReader(io.RawIOBase):
    """The body, opened chunk by chunk, as a readable stream (for tarfile). Raises ArchiveError at the first chunk
    that does not open, and at the end of the file when the last chunk never came (a cut-off archive)."""

    def __init__(self, fh: BinaryIO, header: dict, prefix_bytes: bytes, dek: bytes):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        super().__init__()
        self._fh, self._aes = fh, AESGCM(dek)
        self._chunk = header["cipher"]["chunk_bytes"]
        self._prefix = unb64(header["cipher"]["nonce_prefix"], "nonce prefix", PREFIX_BYTES)
        self._aad = hashlib.sha256(prefix_bytes).digest()
        self._buf = b""
        self._i = 0
        self._done = False
        self._pending = fh.read(self._chunk + TAG)

    def readable(self) -> bool:
        return True

    def _next(self) -> None:
        from cryptography.exceptions import InvalidTag

        sealed = self._pending
        if not sealed:
            raise ArchiveError("The archive is cut off: its last part is missing.")
        self._pending = self._fh.read(self._chunk + TAG)
        last = not self._pending
        try:
            self._buf = self._aes.decrypt(_nonce(self._prefix, self._i, last), sealed, self._aad)
        except InvalidTag:
            raise ArchiveError("The archive was changed, damaged or cut off: a part of it does not open.") from None
        self._i += 1
        self._done = last

    def readinto(self, b) -> int:
        while not self._buf:
            if self._done:
                return 0
            self._next()
        n = min(len(b), len(self._buf))
        b[:n] = self._buf[:n]
        self._buf = self._buf[n:]
        return n


def open_key(header: dict, *, passphrase: Optional[str] = None, kit: Optional[PassphraseKey] = None,
             identities: Iterable[bytes] = (), unwrappers: Iterable[Callable] = ()) -> bytes:
    """The archive's data key, from the passphrase, an emergency kit (or the server's own key), or an extension's
    unwrap hook with an identity file. ArchiveError when nothing given opens it."""
    if kit is not None:
        dek = unwrap_with_key(header, kit)
        if dek is not None:
            return dek
    if passphrase:
        dek = unwrap_with_passphrase(header, passphrase)
        if dek is not None:
            return dek
    for identity in identities:
        for fn in unwrappers:
            for r in header["recipients"]:
                try:
                    dek = fn(r, identity)
                except Exception:
                    dek = None
                if isinstance(dek, bytes) and len(dek) == DEK_BYTES:
                    return dek
    raise ArchiveError("Wrong passphrase, kit or key, or the archive was changed: it cannot be opened.")
