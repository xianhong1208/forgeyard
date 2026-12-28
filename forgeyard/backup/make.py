"""Making a backup archive (1.7.0, #195): every piece the server needs to read its data, from one moment.

The archive (format: forgeyard/backup/archive.py) is a tar with these members:

    forgeyard.db            SQLite: `VACUUM INTO` a temporary file (a consistent, compacted copy while the server runs;
                            writers keep going), checked with `PRAGMA quick_check` before it is used
    pg.dump                 PostgreSQL: only when given (`--pg-dump-file`, or an extension that runs pg_dump);
                            otherwise the archive holds everything but the database, and its header says so
    secret.key              the key the server runs with (from its file or FORGEYARD_SECRET_KEY)
    files/tls/ca.key, ca.crt    Forgeyard's CA, when there is one (not the server certificate: it is made again)
    files/batches/…         the batch files the database copy names (read after the copy: a file deleted between
                            the two steps is listed in the manifest as missing)
    files/datasets/…        the training dataset files the database copy names (1.8.1, #575; its rows not deleted),
                            the same way: one gone from disk is listed in the manifest's `missing_dataset_files`
    files/adapters/…        the files of each trained adapter in the catalog copy (1.8.1, #590: model kind "trained",
                            `adapters/<job id>/<file>`), the same way again: `missing_adapter_files`
    files/<path>            what an extension adds (`backup_files`), relative to the data folder
    manifest.json           last: the server's version and edition, the extensions, the database's Alembic revisions,
                            the secret key's id, the CA's fingerprint, each member's SHA-256 and size, counts, and the
                            names (never the values) of the settings that were set

Not in it: `.env` and the environment (they may hold the PostgreSQL password; the manifest names the settings so a
restore can say which are missing), secrets.json (the setup token), the copies made before migrations, the Sigstore
cache, other archives.

Archives are written as `forgeyard-backup-<version>-<UTC time>.fybak` (mode 0600) into the backup folder (BACKUP_DIR,
else data/backups, mode 0700), through a `.part` file renamed when complete. After each one the oldest are removed
beyond the schedule's `keep` (or what an extension's `backup_retention` says). Each run is a `backup_runs` row.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import secrets
import shutil
import sqlite3
import tarfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Optional

from forgeyard import __version__, extensions
from forgeyard.backup import archive
from forgeyard.config import Settings, dotenv_values, get_settings
from forgeyard.machines.protocol import ADAPTER_FILES, TRAINED_KIND
from forgeyard.training.adapters import FOLDER as ADAPTER_FOLDER

log = logging.getLogger("forgeyard")

PREFIX = "forgeyard-backup-"
MANIFEST = "manifest.json"
DB_MEMBER = "forgeyard.db"
PG_MEMBER = "pg.dump"
KEY_MEMBER = "secret.key"
FILES = "files/"
CA_FILES = ("ca.key", "ca.crt")
GZIP_LEVEL = 1          # measured: the archive is ~10 % larger than at level 6, made several times faster
KINDS = ("scheduled", "manual", "cli")


class BackupFailed(Exception):
    """The backup could not be made; nothing was left behind (no half-written archive)."""


@dataclass
class Made:
    path: Path
    bytes: int
    sha256: str
    seconds: float
    manifest: dict
    dek: bytes = field(repr=False, default=b"")
    removed: list[str] = field(default_factory=list)


def folder(settings: Optional[Settings] = None) -> Path:
    return (settings or get_settings()).backup_path


def ensure_folder(settings: Optional[Settings] = None) -> Path:
    path = folder(settings)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    return path


def archives(settings: Optional[Settings] = None) -> list[Path]:
    """The server's archives in the backup folder, newest first."""
    where = folder(settings)
    if not where.is_dir():
        return []
    found = [p for p in where.glob(f"{PREFIX}*{archive.EXTENSION}") if p.is_file()]
    return sorted(found, key=lambda p: (p.stat().st_mtime, p.name), reverse=True)


def describe(path: Path) -> Optional[dict]:
    """What an archive's header says (no key needed), with its size; None when it is not a readable archive."""
    try:
        with path.open("rb") as fh:
            header, _ = archive.read_header(fh)
        st = path.stat()
    except (OSError, archive.ArchiveError):
        return None
    return {"name": path.name, "bytes": st.st_size, "created_at": header.get("created_at"),
            "server_version": header.get("server_version"), "edition": header.get("edition"),
            "database": bool(header.get("database")),
            "recipients": [r.get("type") for r in header.get("recipients") or [] if isinstance(r, dict)]}


def newest_with_database(settings: Optional[Settings] = None) -> Optional[tuple[Path, datetime]]:
    """The newest archive that holds the database, with its creation time (from its header)."""
    for path in archives(settings):
        info = describe(path)
        if info and info["database"] and info["created_at"]:
            try:
                return path, datetime.fromisoformat(info["created_at"])
            except ValueError:
                continue
    return None


# ------------------------------------------------------------------ the pieces
class _Hashing(io.RawIOBase):
    """Reads from `inner`, hashing and counting what passes."""

    def __init__(self, inner: BinaryIO):
        super().__init__()
        self.inner, self.sha, self.n = inner, hashlib.sha256(), 0

    def readable(self) -> bool:
        return True

    def readinto(self, b) -> int:
        data = self.inner.read(len(b))
        n = len(data)
        b[:n] = data
        self.sha.update(data)
        self.n += n
        return n


class _HashingOut(io.RawIOBase):
    def __init__(self, out: BinaryIO):
        super().__init__()
        self.out, self.sha, self.n = out, hashlib.sha256(), 0

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        self.out.write(data)
        self.sha.update(data)
        self.n += len(data)
        return len(data)


def sqlite_copy(db_file: Path, dest: Path) -> None:
    """A consistent copy of a live SQLite database (VACUUM INTO), checked."""
    src = sqlite3.connect(db_file, timeout=30)
    try:
        src.execute("PRAGMA busy_timeout=30000")
        src.execute("VACUUM INTO ?", (str(dest),))
    finally:
        src.close()
    os.chmod(dest, 0o600)
    copy = sqlite3.connect(dest)
    try:
        result = copy.execute("PRAGMA quick_check").fetchone()
    finally:
        copy.close()
    if not result or result[0] != "ok":
        raise BackupFailed(f"The copy of the database did not pass SQLite's quick_check ({result!r}).")


def _read_copy(path: Path) -> dict:
    """What the manifest says about the database copy: revisions, the key id and CA fingerprint it records, counts,
    and the batch, dataset and trained adapter files its live rows name."""
    conn = sqlite3.connect(path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

        def rows(table: str, sql: str) -> list:
            return conn.execute(sql).fetchall() if table in tables else []

        revisions = sorted(r[0] for r in rows("alembic_version", "SELECT version_num FROM alembic_version"))
        stored = dict(rows("server_settings", "SELECT key, value FROM server_settings"))
        counts = {name: (rows(table, f"SELECT count(*) FROM {table}") or [[0]])[0][0]
                  for name, table in (("users", "users"), ("machines", "nodes"), ("api_keys", "api_keys"),
                                      ("deployments", "deployments"))}
        batch_paths = [r[0] for r in rows("batch_files", "SELECT path FROM batch_files WHERE deleted_at IS NULL")]
        dataset_paths = [r[0] for r in rows("datasets", "SELECT path FROM datasets WHERE deleted_at IS NULL")]
        adapter_metas = [r[0] for r in rows("models", f"SELECT meta FROM models WHERE kind = '{TRAINED_KIND}'")]
    finally:
        conn.close()
    return {"revisions": revisions, "kid": _setting(stored.get("secret_key"), "kid"),
            "ca": _setting(stored.get("ca_fingerprint"), "fingerprint"), "counts": counts, "batches": batch_paths,
            "datasets": dataset_paths, "adapters": adapter_files(adapter_metas)}


def adapter_files(metas: list) -> list[str]:
    """The files of the trained adapters these catalog `meta` values name (#590), relative to the data folder: each
    job's folder holds ADAPTER_FILES (training/adapters.py)."""
    out = []
    for raw in metas:
        try:
            meta = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            continue
        job = (meta or {}).get("training_job_id") if isinstance(meta, dict) else None
        if isinstance(job, int) and not isinstance(job, bool):
            out += [f"{ADAPTER_FOLDER}/{job}/{name}" for name in ADAPTER_FILES]
    return out


def _setting(raw, key: str) -> Optional[str]:
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return None
    return (value or {}).get(key) if isinstance(value, dict) else None


def _read_live(settings: Settings) -> dict:
    """The same as _read_copy, from the live database (PostgreSQL)."""
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import func, select

    from forgeyard.db import (ApiKey, BatchFile, CatalogModel, Dataset, Deployment, Node, ServerSetting, User, get_engine,
                              new_session)

    with get_engine().connect() as conn:
        revisions = sorted(MigrationContext.configure(conn).get_current_heads())
    db = new_session()
    try:
        def row(key):
            r = db.get(ServerSetting, key)
            return r.value if r is not None else None
        counts = {name: db.scalar(select(func.count()).select_from(model))
                  for name, model in (("users", User), ("machines", Node), ("api_keys", ApiKey),
                                      ("deployments", Deployment))}
        batch_paths = list(db.scalars(select(BatchFile.path).where(BatchFile.deleted_at.is_(None))))
        dataset_paths = list(db.scalars(select(Dataset.path).where(Dataset.deleted_at.is_(None))))
        adapter_metas = list(db.scalars(select(CatalogModel.meta).where(CatalogModel.kind == TRAINED_KIND)))
        return {"revisions": revisions, "kid": _setting(row("secret_key"), "kid"),
                "ca": _setting(row("ca_fingerprint"), "fingerprint"), "counts": counts, "batches": batch_paths,
                "datasets": dataset_paths, "adapters": adapter_files(adapter_metas)}
    finally:
        db.close()


def settings_set(settings: Settings) -> list[str]:
    """The names of the server settings set in the environment or .env (never their values)."""
    names = {f.upper() for f in type(settings).model_fields}
    found = {k.upper() for k, v in os.environ.items() if k.upper() in names and v.strip()}
    found |= {k.upper() for k, v in dotenv_values().items() if (k or "").upper() in names and (v or "").strip()}
    return sorted(found)


def _safe_rel(rel: str) -> bool:
    p = Path(rel)
    return bool(rel) and not p.is_absolute() and ".." not in p.parts and p.parts[0] not in ("backups",)


# ------------------------------------------------------------------ making one
def make(pk: archive.PassphraseKey, *, kind: str, settings: Optional[Settings] = None,
         pg_dump_file: Optional[Path] = None, out_dir: Optional[Path] = None, now: Optional[datetime] = None) -> Made:
    """Make one archive sealed for the passphrase's key (and an extension's recipients). BackupFailed with the reason
    when it cannot; a half-made archive and the temporary copy are removed either way."""
    from sqlalchemy.engine import make_url

    from forgeyard.security import crypto, tls

    s = settings or get_settings()
    started = time.monotonic()
    now = now or datetime.now(timezone.utc)
    where = Path(out_dir) if out_dir else ensure_folder(s)
    where.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    dest = where / f"{PREFIX}{__version__}-{stamp}{archive.EXTENSION}"
    n = 1
    while dest.exists():
        n += 1
        dest = where / f"{PREFIX}{__version__}-{stamp}-{n}{archive.EXTENSION}"
    part = dest.with_name(dest.name + ".part")
    staging = where / f".making-{stamp}-{secrets.token_hex(4)}"
    url = make_url(s.db_url)
    dialect = url.get_backend_name()
    try:
        staging.mkdir(mode=0o700)
        members: list[tuple[str, Path | bytes]] = []
        if dialect == "sqlite":
            copy = staging / DB_MEMBER
            try:
                sqlite_copy(Path(url.database), copy)
            except sqlite3.Error as e:
                raise BackupFailed(f"Could not copy the SQLite database: {e}") from None
            facts = _read_copy(copy)
            members.append((DB_MEMBER, copy))
        else:
            facts = _read_live(s)
            dump = pg_dump_file
            if dump is None:
                for fn in extensions.registry.backup_pg_dumps:   # the enterprise edition runs pg_dump itself
                    target = staging / PG_MEMBER
                    fn(s, target)
                    dump = target
                    break
            if dump is not None:
                if not Path(dump).is_file():
                    raise BackupFailed(f"{dump} does not exist (the PostgreSQL dump to put in the archive).")
                members.append((PG_MEMBER, Path(dump)))
        key = crypto.load_key(create=False)
        if key is None:
            raise BackupFailed("The server has no secret key to put in the archive.")
        members.append((KEY_MEMBER, crypto_key_text(key)))
        tls_dir = s.tls_dir
        for name in CA_FILES:
            if (tls_dir / name).is_file():
                members.append((f"{FILES}tls/{name}", tls_dir / name))
        missing: dict[str, list[str]] = {"batches": [], "datasets": [], "adapters": []}
        for kind_of, rels in missing.items():
            for rel in facts[kind_of]:
                path = s.data_dir / rel
                if _safe_rel(rel) and path.is_file():
                    members.append((FILES + rel, path))
                else:
                    rels.append(rel)
        for fn in extensions.registry.backup_file_hooks:
            for path in fn(s) or ():
                path = Path(path)
                try:
                    rel = path.resolve().relative_to(s.data_dir.resolve()).as_posix()
                except ValueError:
                    raise BackupFailed(f"An extension asked to back up {path}, outside the data folder.") from None
                if path.is_file():
                    members.append((FILES + rel, path))
        ca_pem = (tls_dir / "ca.crt").read_bytes() if (tls_dir / "ca.crt").is_file() else None
        dek = secrets.token_bytes(archive.DEK_BYTES)
        recipients = [archive.passphrase_recipient(pk, dek)]
        for fn in extensions.registry.backup_recipient_hooks:
            extra, keep_passphrase = fn(dek)
            recipients = ([] if not keep_passphrase else recipients) + list(extra)
        has_db = any(m[0] in (DB_MEMBER, PG_MEMBER) for m in members)
        header, prefix = archive.new_header(created_at=now.isoformat(timespec="seconds"), server_version=__version__,
                                            edition=extensions.registry.edition, database=has_db,
                                            recipients=recipients)
        manifest = {"format": archive.FORMAT, "version": archive.VERSION, "created_at": header["created_at"],
                    "server_version": __version__, "edition": extensions.registry.edition, "kind": kind,
                    "extensions": [{"name": e.name, "version": e.version} for e in extensions.registry.loaded],
                    "db": {"dialect": dialect, "member": next((m[0] for m in members if m[0] in (DB_MEMBER, PG_MEMBER)),
                                                              None), "revisions": facts["revisions"]},
                    "secret_key_kid": crypto.key_id(key), "db_secret_key_kid": facts["kid"],
                    "ca_fingerprint": tls.fingerprint(ca_pem) if ca_pem else None, "db_ca_fingerprint": facts["ca"],
                    "counts": facts["counts"], "missing_batch_files": missing["batches"],
                    "missing_dataset_files": missing["datasets"], "missing_adapter_files": missing["adapters"],
                    "settings_set": settings_set(s),
                    "files": []}
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as raw:
            out = _HashingOut(raw)
            prefix_bytes = archive.header_bytes(header)
            out.write(prefix_bytes)
            writer = archive.SealingWriter(out, dek, prefix, hashlib.sha256(prefix_bytes).digest())
            with tarfile.open(fileobj=writer, mode="w|gz", compresslevel=GZIP_LEVEL) as tar:
                for name, src in members:
                    manifest["files"].append(_add(tar, name, src, now))
                body = json.dumps(manifest, indent=2).encode("utf-8")
                _add(tar, MANIFEST, body, now)
            writer.close()
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(part, dest)
    except BackupFailed:
        part.unlink(missing_ok=True)
        raise
    except (OSError, tarfile.TarError, archive.ArchiveError, crypto.SecretKeyError) as e:
        part.unlink(missing_ok=True)
        raise BackupFailed(f"{type(e).__name__}: {e}") from None
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return Made(dest, out.n, out.sha.hexdigest(), time.monotonic() - started, manifest, dek)


def crypto_key_text(key: bytes) -> bytes:
    import base64

    return base64.urlsafe_b64encode(key) + b"\n"


def _add(tar: tarfile.TarFile, name: str, src: Path | bytes, now: datetime) -> dict:
    info = tarfile.TarInfo(name)
    info.mode, info.mtime = 0o600, int(now.timestamp())
    if isinstance(src, bytes):
        info.size = len(src)
        reader = _Hashing(io.BytesIO(src))
        tar.addfile(info, reader)
    else:
        with src.open("rb") as fh:
            info.size = os.fstat(fh.fileno()).st_size
            reader = _Hashing(fh)
            tar.addfile(info, reader)
    return {"member": name, "sha256": reader.sha.hexdigest(), "bytes": reader.n}


def prune(keep: int, settings: Optional[Settings] = None) -> list[str]:
    """Remove the oldest archives beyond `keep` (or what an extension's retention says). The names removed."""
    found = archives(settings)
    hooks = extensions.registry.backup_retention_hooks
    if hooks:
        drop = set()
        for fn in hooks:
            drop |= {Path(p).name for p in (fn(list(found)) or ())}
        doomed = [p for p in found if p.name in drop]
    else:
        doomed = found[max(1, keep):]
    for p in doomed:
        p.unlink(missing_ok=True)
    return [p.name for p in doomed]
