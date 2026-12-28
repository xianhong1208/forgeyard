"""The backup commands (1.7.0, #195), called from forgeyard/cli.py:

    python -m forgeyard backup [--passphrase-file P] [--pg-dump-file F] [--out DIR]
    python -m forgeyard restore FILE [--data-dir DIR] [--passphrase-file P | --kit FILE | --identity FILE]
                                     [--copy] [--force]
    python -m forgeyard restore --check FILE [...]      # open and check it, restore nothing (exit 0/1/2)
    python -m forgeyard check-upgrade [--json]          # what starting this version would do (exit 0/1/2)
    python -m forgeyard tls forget-ca --yes             # make (or take) another CA on purpose at the next start
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

log = logging.getLogger("forgeyard")


def _passphrase(args, prompt: str) -> Optional[str]:
    from forgeyard.cli import _read_passphrase

    if getattr(args, "passphrase_file", None):
        return _read_passphrase(args)
    import getpass

    try:
        return getpass.getpass(prompt)
    except (EOFError, KeyboardInterrupt):
        return None


def _load_extensions() -> bool:
    from forgeyard import extensions

    try:
        extensions.load()
    except extensions.ExtensionError as e:
        log.error("%s", e)
        return False
    return True


def _has_database() -> bool:
    import sqlalchemy as sa

    from forgeyard.config import get_settings

    url = sa.engine.make_url(get_settings().db_url)
    if url.get_backend_name() == "sqlite" and not Path(url.database or "").is_file():
        log.error("There is no Forgeyard database at %s. Run this on the server host, with its DATA_DIR (or "
                  "DATABASE_URL).", url.database)
        return False
    return True


def backup_cmd(args) -> int:
    import sqlalchemy as sa

    from forgeyard.backup import archive, keys, make
    from forgeyard.db import BackupRun, get_engine, new_session, utcnow
    from forgeyard.security import crypto, keybackup

    logging.getLogger("alembic").setLevel(logging.WARNING)
    if not _load_extensions() or not _has_database():
        return 2
    db = new_session()
    try:
        try:
            pk = keys.server_key(db) if sa.inspect(get_engine()).has_table("server_settings") else None
        except (crypto.SecretError, crypto.SecretKeyError, archive.ArchiveError) as e:
            log.error("The stored backup passphrase cannot be read (%s): set it again on Backups.", e)
            return 2
        if pk is None:
            passphrase = _passphrase(args, "Backup passphrase (no passphrase is set on this server): ")
            problem = keybackup.passphrase_problem(passphrase or "")
            if problem:
                log.error("%s Nothing was made.", problem)
                return 2
            pk = archive.derive(passphrase)
        elif args.passphrase_file:
            log.info("Sealing with the backup passphrase set on this server (--passphrase-file is not used).")
        has_runs = sa.inspect(get_engine()).has_table("backup_runs")
        row = None
        if has_runs:
            row = BackupRun(kind="cli", by="cli", started_at=utcnow(), detail={})
            db.add(row)
            db.commit()
        try:
            made = make.make(pk, kind="cli", pg_dump_file=Path(args.pg_dump_file) if args.pg_dump_file else None,
                             out_dir=Path(args.out) if args.out else None)
        except make.BackupFailed as e:
            if row is not None:
                row.ok, row.finished_at, row.detail = False, utcnow(), {"error": str(e)}
                db.commit()
            log.error("The backup failed: %s", e)
            return 2
        if row is not None:
            row.ok, row.finished_at, row.file, row.bytes, row.sha256 = True, utcnow(), made.path.name, made.bytes, made.sha256
            row.detail = {"seconds": round(made.seconds, 3), "database": bool(made.manifest["db"]["member"])}
            db.commit()
    finally:
        db.close()
    log.info("Made %s (%.1f MB, %.2f s, SHA-256 %s).", made.path, made.bytes / 1e6, made.seconds, made.sha256)
    if not made.manifest["db"]["member"]:
        log.warning("The archive holds no database: this server uses PostgreSQL. Take a pg_dump and pass it with "
                    "--pg-dump-file, or back the database up yourself.")
    if made.manifest["missing_batch_files"]:
        log.warning("%d batch file(s) the database names were not on disk.", len(made.manifest["missing_batch_files"]))
    if made.manifest["missing_dataset_files"]:
        log.warning("%d training dataset file(s) the database names were not on disk.",
                    len(made.manifest["missing_dataset_files"]))
    if made.manifest["missing_adapter_files"]:
        log.warning("%d trained adapter file(s) the catalog names were not on disk.",
                    len(made.manifest["missing_adapter_files"]))
    return 0


def _open_args(args):
    """(passphrase, kit, identities) from the flags; None when nothing could be read."""
    from forgeyard.backup import archive

    if args.kit:
        try:
            return None, archive.read_kit(Path(args.kit).read_text(encoding="utf-8")), []
        except (OSError, UnicodeDecodeError, archive.ArchiveError) as e:
            log.error("Cannot read the kit %s: %s", args.kit, e)
            return None
    if args.identity:
        try:
            return None, None, [Path(args.identity).read_bytes()]
        except OSError as e:
            log.error("Cannot read %s: %s", args.identity, e.strerror or e)
            return None
    passphrase = _passphrase(args, "Backup passphrase: ")
    if not passphrase:
        log.error("No passphrase given. Nothing was written.")
        return None
    return passphrase, None, []


def restore_cmd(args) -> int:
    from forgeyard.backup import archive, restore

    logging.getLogger("alembic").setLevel(logging.WARNING)
    path = Path(args.file)
    if not _load_extensions():
        return 2
    try:
        header = restore.header_of(path)
        restore.check_version(header)
    except OSError as e:
        log.error("Cannot read %s: %s", path, e.strerror or e)
        return 2
    except (archive.ArchiveError, restore.RestoreRefused) as e:
        log.error("%s Nothing was written.", e)
        return 2
    opened = _open_args(args)
    if opened is None:
        return 2
    passphrase, kit, identities = opened
    if args.check:
        report = restore.rehearse(path, passphrase=passphrase, kit=kit, identities=identities)
        for line in report.lines:
            log.info("%s", line)
        for line in report.warnings:
            log.warning("%s", line)
        for line in report.errors:
            log.error("%s", line)
        log.info("Exit %d: %s", report.code, ("restorable." if report.code == 0 else
                                              "restorable, with the warnings above." if report.code == 1 else
                                              "not restorable."))
        return report.code
    try:
        report = restore.restore(path, data_dir=Path(args.data_dir) if args.data_dir else None, passphrase=passphrase,
                                 kit=kit, identities=identities, copy=args.copy, force=args.force)
    except (archive.ArchiveError, restore.RestoreRefused) as e:
        log.error("%s Nothing was written.", e)
        return 2
    for line in report.lines:
        log.info("%s", line)
    for line in report.warnings:
        log.warning("%s", line)
    return 0


def forget_ca_cmd(args) -> int:
    from forgeyard import audit
    from forgeyard.backup import state
    from forgeyard.db import new_session

    if not args.yes:
        log.error("The next start then makes a new CA when data/tls/ is empty (or takes the CA that is there): every "
                  "agent and browser must trust it again. Run it again with --yes.")
        return 2
    if not _has_database():
        return 2
    db = new_session()
    try:
        old = state.forget_ca(db)
        if old is None:
            log.info("No CA is recorded for this database. Nothing was changed.")
            return 0
        audit.record(db, "tls.ca_forgotten", actor_name="cli", fingerprint=old)
        db.commit()
    finally:
        db.close()
    log.info("Forgot the CA %s. The next start records the CA in data/tls/ (and makes one if there is none).", old)
    return 0
