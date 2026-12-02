"""The data directory and the SQLite database are the server's alone (1.6.5).

The data directory holds the database (password hashes, the audit log, request metadata, notification settings),
secret.key and tls/. It is made 0700 and the SQLite database 0600 when they are created, and tightened on every start
when another account could read them (a data directory made by an older version was 0755, its database 0644): one log
line says what changed. SQLite gives its -wal and -shm files the database's own mode, so they follow it.

The server image's /data is 0700 already; there this changes only the database file, inside it.
"""

from __future__ import annotations

import logging
import os
import stat
from pathlib import Path
from typing import Optional

log = logging.getLogger("forgeyard")

DIR_MODE = 0o700
FILE_MODE = 0o600
SQLITE_SIDE_FILES = ("-wal", "-shm", "-journal")


def _tighten(path: Path, mode: int, changed: list[str]) -> None:
    try:
        now = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        return
    if now & 0o077:
        os.chmod(path, mode)
        changed.append(f"{path} {now:o} -> {mode:o}")


def sqlite_file(url: str) -> Optional[Path]:
    """The database file of a SQLite URL; None for another database or one in memory."""
    from sqlalchemy.engine import make_url

    u = make_url(url)
    if u.get_backend_name() != "sqlite" or not u.database or u.database == ":memory:":
        return None
    return Path(u.database)


def secure(data_dir: Path, sqlite_file: Optional[Path] = None) -> None:
    """Make `data_dir` (0700) and the SQLite database file (0600) when missing; tighten them when other accounts may
    read them. A path this account does not own, or cannot change, is logged and left as it is."""
    changed: list[str] = []
    try:
        data_dir.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
        _tighten(data_dir, DIR_MODE, changed)
        if sqlite_file is not None:
            sqlite_file.parent.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
            if not sqlite_file.exists():
                # Made here, before SQLite opens it: SQLite would make it with the umask (0644 as a rule).
                os.close(os.open(sqlite_file, os.O_WRONLY | os.O_CREAT, FILE_MODE))
            for path in (sqlite_file, *(sqlite_file.with_name(sqlite_file.name + s) for s in SQLITE_SIDE_FILES)):
                _tighten(path, FILE_MODE, changed)
    except PermissionError as e:
        log.warning("Could not make %s private to this account (%s): other local accounts may read it. Give it "
                    "to the account the server runs as, mode 700.", data_dir, e)
    if changed:
        log.warning("Other local accounts could read the server's data; made it private to this account: %s.",
                    "; ".join(changed))
