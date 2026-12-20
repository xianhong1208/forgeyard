"""What a start checks and does about the pieces of the data, and the first start after a restore (1.7.0, #195).

**Pieces that must not be made again.** The database names the secret key (forgeyard/security/crypto.py refuses a
start without it) and, from 1.7.0, Forgeyard's CA: `server_settings` "ca_fingerprint" = {"fingerprint": "sha256:…"},
written the first time the server sees its CA (an existing one on the first start of 1.7.0, or the one it makes).
A start with a fingerprint recorded and data/tls/ without that CA (missing, or another one) is refused, instead of
making a new CA that no agent or browser trusts. The running server never makes a CA while one is recorded either
(forgeyard/security/tls.py, replica_tls.py ask `expected_ca`). An extension adds its own refusals (`start_check`).

**After a restore.** `forgeyard restore` writes data/restored.json. The first start that finds it, after the
migrations: ends every session (people sign in again), records the audit event `server.restored`, stores the
`server_settings` row "restored" (archive, its time and version, when, whether it was a copy), runs the extensions'
`restored` hooks, then removes the file. Setup health then asks an admin to review API keys and machine credentials,
since a restore brings back the ones revoked after the backup was made, until an admin marks it reviewed.

**A copy** (`forgeyard restore --copy`): until an admin clears it on the Backups page, nothing goes out that the
server the data came from also sends: no notification, test message or heartbeat ping (forgeyard/notify), and no
enterprise export (it asks `outbound_held()`, part of the extension interface).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

from sqlalchemy import inspect as sa_inspect, text, update
from sqlalchemy.orm import Session as DbSession

from forgeyard import extensions
from forgeyard.config import Settings, get_settings

log = logging.getLogger("forgeyard")

CA_SETTING = "ca_fingerprint"
RESTORED_SETTING = "restored"
MARKER = "restored.json"
SESSION_REASON = "restored"

# In memory, set at start: the CA fingerprint the database records (None: none recorded), and whether outbound
# effects are held because the data is a restored copy.
expected_ca: Optional[str] = None
_held = False


class PieceMissing(Exception):
    """A piece of the data is missing or does not belong to the database: the server must not start."""


def outbound_held() -> bool:
    """True on a restored copy (`restore --copy`) until an admin clears it: no notification, heartbeat or export."""
    return _held


def reset() -> None:
    global expected_ca, _held
    expected_ca, _held = None, False


def _row(conn, key: str) -> Optional[dict]:
    if not sa_inspect(conn).has_table("server_settings"):
        return None
    raw = conn.execute(text("SELECT value FROM server_settings WHERE key = :k"), {"k": key}).scalar()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    return raw if isinstance(raw, dict) else None


def _ca_on_disk(settings: Settings) -> Optional[str]:
    from forgeyard.security import tls

    d = settings.tls_dir
    if not ((d / "ca.key").is_file() and (d / "ca.crt").is_file()):
        return None
    return tls.fingerprint((d / "ca.crt").read_bytes())


def check_pieces(conn, settings: Optional[Settings] = None) -> None:
    """Refuse (PieceMissing) a start whose data folder lacks a piece the database records. Sets `expected_ca`."""
    global expected_ca
    s = settings or get_settings()
    recorded = (_row(conn, CA_SETTING) or {}).get("fingerprint")
    expected_ca = recorded
    if recorded:
        on_disk = _ca_on_disk(s)
        if on_disk is None:
            raise PieceMissing(
                f"Forgeyard's certificate authority is missing from {s.tls_dir} (ca.key and ca.crt), but this database "
                f"belongs with the CA {recorded}, which its agents and browsers trust. A new CA is not made: restore "
                f"{s.tls_dir} from your backup (`python -m forgeyard restore` puts it back, or `secrets restore` from a "
                "key backup). To make a new CA on purpose (every agent and browser must then trust it again), run "
                "`python -m forgeyard tls forget-ca` and start again.")
        if on_disk != recorded:
            raise PieceMissing(
                f"{s.tls_dir} holds the CA {on_disk}, but this database belongs with the CA {recorded}, which its "
                "agents and browsers trust: the folder comes from another server or another backup. Put back the "
                "tls/ folder that belongs to this database. To use this CA on purpose, run `python -m forgeyard tls "
                "forget-ca` and start again.")
    for fn in extensions.registry.start_checks:
        why = fn(s)
        if why:
            raise PieceMissing(str(why))


def record_ca(db: DbSession, settings: Optional[Settings] = None, *, by: str = "server") -> Optional[str]:
    """Record the CA on disk as the one this database belongs with, when none is recorded yet. The caller commits."""
    global expected_ca
    from forgeyard.db import ServerSetting, utcnow

    s = settings or get_settings()
    fp = _ca_on_disk(s)
    if fp is None:
        return None
    row = db.get(ServerSetting, CA_SETTING)
    if row is not None and (row.value or {}).get("fingerprint"):
        expected_ca = row.value["fingerprint"]
        return expected_ca
    if row is None:
        row = ServerSetting(key=CA_SETTING)
        db.add(row)
    row.value, row.updated_by, row.updated_at = {"fingerprint": fp}, by, utcnow()
    expected_ca = fp
    log.info("Recorded Forgeyard's CA %s as the one this database belongs with: a start without it is refused.", fp)
    return fp


def forget_ca(db: DbSession) -> Optional[str]:
    """`forgeyard tls forget-ca`: the next start may make (or take) another CA. The caller commits."""
    from forgeyard.db import ServerSetting

    row = db.get(ServerSetting, CA_SETTING)
    if row is None:
        return None
    old = (row.value or {}).get("fingerprint")
    db.delete(row)
    return old


# ------------------------------------------------------------------ after a restore
def write_marker(data_dir: Path, info: dict) -> Path:
    path = data_dir / MARKER
    path.write_text(json.dumps(info, indent=2), encoding="utf-8")
    path.chmod(0o600)
    return path


def apply_marker(db: DbSession, settings: Optional[Settings] = None) -> Optional[dict]:
    """The first start after a restore: end every session, audit, store the "restored" row, run the extensions'
    hooks, commit, remove the marker. None when there is no marker."""
    from forgeyard import audit
    from forgeyard.db import ServerSetting, Session, utcnow

    s = settings or get_settings()
    path = s.data_dir / MARKER
    if not path.is_file():
        return None
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PieceMissing(f"{path} cannot be read ({e}): it says this data was restored. Remove it only after "
                           "checking the restore.") from None
    now = utcnow()
    ended = db.execute(update(Session).where(Session.revoked_at.is_(None))
                       .values(revoked_at=now, revoked_reason=SESSION_REASON)).rowcount or 0
    row = db.get(ServerSetting, RESTORED_SETTING)
    if row is None:
        row = ServerSetting(key=RESTORED_SETTING)
        db.add(row)
    row.value = {"archive": info.get("archive"), "created_at": info.get("created_at"),
                 "server_version": info.get("server_version"), "restored_at": now.isoformat(),
                 "copy": bool(info.get("copy")), "held": bool(info.get("copy")), "reviewed": None,
                 "sessions_ended": ended}
    row.updated_by, row.updated_at = "restore", now
    audit.record(db, "server.restored", actor_name="cli", target=info.get("archive"),
                 created_at=info.get("created_at"), server_version=info.get("server_version"),
                 copy=bool(info.get("copy")), sessions_ended=ended)
    for fn in extensions.registry.restored_hooks:
        fn(db, info)
    db.commit()
    path.unlink()
    log.warning("This data was restored from %s (made %s by Forgeyard %s): every session ended. API keys, sessions and "
                "machine credentials revoked after that time are valid again: review them (Setup health).%s",
                info.get("archive"), info.get("created_at"), info.get("server_version"),
                " A copy: notifications, the heartbeat and exports stay off until an admin clears it on Backups."
                if info.get("copy") else "")
    return row.value


def restored(db: DbSession) -> Optional[dict]:
    from forgeyard.db import ServerSetting

    row = db.get(ServerSetting, RESTORED_SETTING)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else None


def load(db: DbSession) -> None:
    """At start: whether outbound effects are held (a restored copy not cleared yet)."""
    global _held
    _held = bool((restored(db) or {}).get("held"))
    if _held:
        log.warning("This server runs on a restored copy of another server's data: notifications, the heartbeat and "
                    "exports stay off until an admin clears it on Backups.")


def set_restored(db: DbSession, by: str, **changes) -> dict:
    """Change the "restored" row (an admin clears the hold or marks the review done). The caller commits."""
    global _held
    from forgeyard.db import ServerSetting, utcnow

    row = db.get(ServerSetting, RESTORED_SETTING)
    value = dict(row.value or {}) if row is not None else {}
    value.update(changes)
    row.value, row.updated_by, row.updated_at = value, by, utcnow()
    if "held" in changes:
        _held = bool(value.get("held"))
    return value


