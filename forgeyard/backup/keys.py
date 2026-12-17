"""The backup passphrase's key, kept by the server so scheduled backups run unattended (1.7.2, #195).

An admin sets the backup passphrase once (console: Backups, with their password again). The server derives the key
with Argon2id and a fresh salt (forgeyard/backup/archive.py), stores **that key, sealed with the secret key**, in the
`server_settings` row `backup_key`, and never keeps the passphrase. Anyone who holds the server's data folder can then
open its archives: no worse than today, since they hold secret.key too. An archive copied off the host needs the
passphrase or the emergency kit.

    server_settings "backup_key": {"sealed": "fy1:…" (the key, base64), "kdf": {argon2id parameters, "salt"},
                                   "set_by": "<username>", "set_at": "<ISO time>"}

A new passphrase replaces the key: archives made before stay readable with the old passphrase (or kit) only.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session as DbSession

from forgeyard.backup import archive
from forgeyard.db import ServerSetting, utcnow
from forgeyard.security import crypto

SETTING = "backup_key"
PURPOSE = "server_settings.backup_key"


def stored(db: DbSession) -> Optional[dict]:
    row = db.get(ServerSetting, SETTING)
    return dict(row.value) if row is not None and isinstance(row.value, dict) and row.value.get("sealed") else None


def server_key(db: DbSession) -> Optional[archive.PassphraseKey]:
    """The passphrase's key, or None when no passphrase is set. crypto.SecretError when it cannot be read (the
    secret key changed since it was set: set the passphrase again)."""
    value = stored(db)
    if value is None:
        return None
    raw = archive.unb64(crypto.unseal(value["sealed"], PURPOSE), "stored key", 32)
    kdf = value["kdf"]
    return archive.PassphraseKey(raw, archive.unb64(kdf["salt"], "salt"), kdf["memory_kib"], kdf["iterations"],
                                 kdf["lanes"])


def set_passphrase(db: DbSession, passphrase: str, by: str) -> archive.PassphraseKey:
    """Derive and store the key (the caller commits). The passphrase must have passed keybackup.passphrase_problem."""
    pk = archive.derive(passphrase)
    row = db.get(ServerSetting, SETTING)
    if row is None:
        row = ServerSetting(key=SETTING)
        db.add(row)
    now = utcnow()
    row.value = {"sealed": crypto.seal(archive.b64(pk.key), PURPOSE), "kdf": pk.kdf(), "set_by": by,
                 "set_at": now.isoformat()}
    row.updated_by, row.updated_at = by, now
    return pk
