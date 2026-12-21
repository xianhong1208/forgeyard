"""Run Alembic migrations from code (startup runs `upgrade heads`).

1.6.1 (#190): an extension's migrations are a branch of their own in another directory (forgeyard/extensions.py:
`reg.migrations(path)`); they join the version locations, and `heads` upgrades every branch. Without an extension
there is one branch, and `heads` is `head`.

1.6.5: a start that would change an existing database backs it up first. SQLite: an online copy (SQLite's backup
API) to data_dir/backups/forgeyard-before-<version>-<time>.db (mode 0600, folder 0700); the last KEEP_BACKUPS are
kept, and the log names the file. A copy that fails stops the start before anything is changed. PostgreSQL: the log
says the database is about to be migrated and points at `pg_dump` (docs/guide/how-to.md, "Upgrade the server and the
agents"); nothing is refused. A new, empty database is not backed up."""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from forgeyard import __version__, extensions
from forgeyard.config import get_settings
from forgeyard.db import get_engine
from forgeyard.security import crypto

KEEP_BACKUPS = 3
BACKUP_PREFIX = "forgeyard-before-"


class BackupError(RuntimeError):
    """The database could not be copied before a migration; nothing was changed."""

log = logging.getLogger("forgeyard")


def alembic_config() -> Config:
    cfg = Config()
    here = Path(__file__).with_name("migrations")
    cfg.set_main_option("script_location", str(here))
    if extensions.registry.migration_paths:
        cfg.set_main_option("path_separator", "os")
        cfg.set_main_option("version_locations", os.pathsep.join([str(here / "versions"),
                                                                  *extensions.registry.migration_paths]))
    return cfg


def pending(cfg: Config) -> tuple[set[str], set[str]]:
    """(the database's revisions, the code's heads); equal when nothing would run, the first empty for a new
    database."""
    with get_engine().connect() as conn:
        current = set(MigrationContext.configure(conn).get_current_heads())
    return current, set(ScriptDirectory.from_config(cfg).get_heads())


def backups_dir() -> Path:
    return get_settings().data_dir / "backups"


def backup_sqlite(reason: str) -> Path:
    """An online copy of the SQLite database in backups_dir(), named with this version and the time; the oldest
    beyond KEEP_BACKUPS are removed. BackupError when it cannot be made (a half-written copy is removed)."""
    folder = backups_dir()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = folder / f"{BACKUP_PREFIX}{__version__}-{stamp}.db"
    n = 1
    while dest.exists():   # two starts in the same second
        n += 1
        dest = folder / f"{BACKUP_PREFIX}{__version__}-{stamp}-{n}.db"
    tmp = dest.with_name(dest.name + ".part")
    started = time.monotonic()
    raw = get_engine().raw_connection()
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(folder, 0o700)
        os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))   # SQLite keeps an existing file's mode
        out = sqlite3.connect(tmp)
        try:
            raw.driver_connection.backup(out)
        finally:
            out.close()
        os.replace(tmp, dest)
    except (OSError, sqlite3.Error) as e:
        if tmp.is_file():
            tmp.unlink()
        raise BackupError(f"Could not back up the database to {folder} before migrating it ({reason}): {e}. Nothing "
                          "was changed. Make room there (the copy is about the size of the database) and start "
                          "again.") from None
    finally:
        raw.close()
    old = sorted(folder.glob(f"{BACKUP_PREFIX}*.db"), key=lambda p: (p.stat().st_mtime, p.name))[:-KEEP_BACKUPS]
    for path in old:
        path.unlink(missing_ok=True)
    log.warning("Backed up the database to %s before migrating it (%s), in %.1f s. The last %d of these backups are "
                "kept in %s; how to go back to the previous version: docs/guide/how-to.md, \"Go back to the previous "
                "version\".", dest, reason, time.monotonic() - started, KEEP_BACKUPS, folder)
    return dest


class UpgradeRefused(RuntimeError):
    """UPGRADE_REQUIRE_BACKUP_HOURS: no recent enough backup; nothing was changed."""


def _report(current: set[str]) -> None:
    """1.7.0 (#195): what `forgeyard check-upgrade` says about the migrations, in the log, and the backup gate."""
    from forgeyard.backup import restore, upgrade as upgrade_check

    effects = upgrade_check.migration_effects(restore.pending_after(sorted(current)))
    log.warning("Migrating the database: %s.", "; ".join(f"{m['revision']} ({m['effect']}: {m['note']})"
                                                       for m in effects))
    s = get_settings()
    status = upgrade_check.backup_status(s, datetime.now(timezone.utc))
    if status["refused"]:
        raise UpgradeRefused(f"UPGRADE_REQUIRE_BACKUP_HOURS={s.upgrade_require_backup_hours}: there is no backup with "
                             f"the database from the last {s.upgrade_require_backup_hours} hours in {s.backup_path}, "
                             "so this migrating start is refused and nothing was changed. Run `python -m forgeyard "
                             "backup` with the version that runs now, then start again.")
    if status["newest"] is None:
        log.warning("No backup archive with the database in %s: `python -m forgeyard backup` makes one "
                    "(docs/guide/how-to.md, \"Back up and restore\").", s.backup_path)


def before_migrating(cfg: Config) -> None:
    current, heads = pending(cfg)
    if not current or current == heads:
        return   # a new database, or nothing to run
    _report(current)
    reason = f"revision {', '.join(sorted(current))} to {', '.join(sorted(heads))}"
    if get_engine().dialect.name == "sqlite":
        backup_sqlite(reason)
    else:
        log.warning("Migrating the database now (%s). Forgeyard backs up SQLite databases by itself, not PostgreSQL: "
                    "take a pg_dump before every upgrade (docs/guide/how-to.md, \"Upgrade the server and the "
                    "agents\").", reason)


def upgrade() -> None:
    cfg = alembic_config()
    before_migrating(cfg)
    with get_engine().begin() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "heads")
    if crypto.scrub_after_migration:
        scrub()


def scrub() -> None:
    """Rewrite the tables that held plain-text secrets, so no old copy of them stays on disk: SQLite
    keeps old pages in its write-ahead log and free space, PostgreSQL keeps dead row versions.
    Runs once, right after migration 0008 encrypted them (outside a transaction, as VACUUM must)."""
    engine = get_engine()
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if engine.dialect.name == "sqlite":
            conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.exec_driver_sql("VACUUM")
            conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
        elif engine.dialect.name == "postgresql":
            conn.exec_driver_sql("VACUUM FULL deployments, replicas, workloads")
    crypto.scrub_after_migration = False
    log.info("Rewrote the database so the secrets stored before 1.1 leave no plain-text copy behind.")
