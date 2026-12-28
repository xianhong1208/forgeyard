"""Restoring an archive, and checking one without restoring it (1.7.0, #195).

`forgeyard restore FILE` (the server stopped):

1. reads the header (no key needed) and refuses an archive made by a newer Forgeyard: install that version or a newer
   one first. Nothing is written before every check passes;
2. opens the archive with the passphrase, the emergency kit or (an extension's) identity file, unpacks it into a
   folder of its own inside the data folder, and checks every member's SHA-256 against the manifest, and that the
   archive is whole (a cut-off or changed one is refused);
3. refuses a database whose Alembic revisions this code does not know (a newer version's, or the enterprise edition's
   without its package): the message names the version and the extensions it was made with. An older database is
   fine: the next start migrates it (and copies it first);
4. refuses a data folder that already holds a database, a key, a CA, batch, dataset or adapter files, unless --force, which
   moves them into data/replaced-<time>/ first;
5. puts every piece in place (database, secret.key, tls/, batches/, datasets/, adapters/, an extension's files; modes 0600,
   folders 0700), writes data/restored.json for the next start (forgeyard/backup/state.py: every session ends, an audit event, Setup
   health asks to review API keys and machine credentials) and, with --copy, keeps notifications and exports off until
   an admin clears it;
6. says which settings the archive's server had set that this environment lacks, and how many batch and dataset
   files the database names that the archive does not hold. An archive made before 1.8.1 (#575) holds no dataset
   files and restores as before.

`forgeyard restore --check FILE` does 1–3 into a temporary folder, then checks the database (`PRAGMA quick_check`),
that the secret key in the archive is the one the database names, that the CA's key and certificate belong together
and are the CA the database names, which migrations a start would run, and how many batch and dataset files are
missing. It
starts nothing and writes nothing to the data folder. Exit 0: restorable; 1: restorable with something to know; 2: not.

PostgreSQL: an archive with `pg.dump` writes it to data/restored-pg.dump and prints the `pg_restore` command; the
database itself is the operator's to load (forgeyard/backup/make.py).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Iterable, Optional

from forgeyard import __version__, extensions
from forgeyard.backup import archive, make
from forgeyard.config import Settings, get_settings

MAX_MEMBERS = 1_000_000


class RestoreRefused(Exception):
    """Nothing was written: the reason says why and what to do."""


@dataclass
class Opened:
    """An archive unpacked into `folder` and checked against its manifest."""
    folder: Path
    header: dict
    manifest: dict

    def member(self, name: str) -> Optional[Path]:
        path = self.folder / name
        return path if path.is_file() else None


@dataclass
class Report:
    lines: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def code(self) -> int:
        return 2 if self.errors else 1 if self.warnings else 0


# ------------------------------------------------------------------ versions
def version_key(v: str) -> tuple:
    """Order release versions: 1.7.0rc3 < 1.7.0 < 1.7.1. An unreadable one sorts first."""
    import re

    m = re.match(r"^v?(\d+(?:\.\d+)*)(?:(a|b|rc)(\d+))?", (v or "").strip())
    if not m:
        return ((), 0, 0)
    nums = tuple(int(x) for x in m.group(1).split("."))
    nums = nums + (0,) * (3 - len(nums))
    pre = {"a": 0, "b": 1, "rc": 2}.get(m.group(2) or "", 3)
    return (nums, pre, int(m.group(3) or 0))


def check_version(header: dict) -> None:
    theirs = str(header.get("server_version") or "")
    if version_key(theirs) > version_key(__version__):
        raise RestoreRefused(f"This archive was made by Forgeyard {theirs}; this is Forgeyard {__version__}. Install "
                             f"Forgeyard {theirs} (or newer) and restore with it: an older version cannot read a newer "
                             "version's data.")


def unknown_revisions(revisions: Iterable[str]) -> list[str]:
    """The database revisions this code (with the extensions loaded) does not know."""
    from alembic.script import ScriptDirectory
    from alembic.util import CommandError

    from forgeyard import migrate

    script = ScriptDirectory.from_config(migrate.alembic_config())
    out = []
    for rev in revisions:
        try:
            if script.get_revision(rev) is None:
                out.append(rev)
        except CommandError:
            out.append(rev)
    return out


def _refuse_unknown(manifest: dict) -> None:
    unknown = unknown_revisions(manifest.get("db", {}).get("revisions") or [])
    if not unknown:
        return
    exts = ", ".join(f"{e.get('name')} {e.get('version')}" for e in manifest.get("extensions") or [])
    raise RestoreRefused(
        f"The database in this archive is at revision {', '.join(unknown)}, which this Forgeyard {__version__} does "
        f"not know. It was made by Forgeyard {manifest.get('server_version')} ({manifest.get('edition')} edition"
        f"{'; with ' + exts if exts else ''}). Install that version{' and its extension package' if exts else ''} "
        "and restore with it.")


# ------------------------------------------------------------------ opening
def _member_ok(name: str) -> bool:
    if name in (make.MANIFEST, make.DB_MEMBER, make.PG_MEMBER, make.KEY_MEMBER):
        return True
    p = PurePosixPath(name)
    return (name.startswith(make.FILES) and not p.is_absolute() and ".." not in p.parts and len(p.parts) >= 2
            and p.parts[1] not in ("backups", make.DB_MEMBER, make.KEY_MEMBER) and "\\" not in name)


def unpack(fh, header: dict, prefix: bytes, dek: bytes, dest: Path) -> Opened:
    """Unpack the body into `dest` (made 0700), checking every member against the manifest."""
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    reader = archive.OpeningReader(fh, header, prefix, dek)
    seen: dict[str, tuple[str, int]] = {}
    manifest = None
    try:
        with tarfile.open(fileobj=reader, mode="r|gz") as tar:
            for m in tar:
                if len(seen) >= MAX_MEMBERS:
                    raise archive.ArchiveError("The archive has far too many members.")
                if not m.isfile() or not _member_ok(m.name) or m.name in seen:
                    raise archive.ArchiveError(f"The archive holds a member it should not ({m.name!r}).")
                src = tar.extractfile(m)
                if m.name == make.MANIFEST:
                    if m.size > 16 * 1024**2:
                        raise archive.ArchiveError("The archive's manifest is impossibly large.")
                    manifest = json.loads(src.read().decode("utf-8"))
                    seen[m.name] = ("", m.size)
                    continue
                target = dest / m.name
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                sha = hashlib.sha256()
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as out:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        sha.update(chunk)
                        out.write(chunk)
                seen[m.name] = (sha.hexdigest(), m.size)
        while reader.read(1024 * 1024):   # to the end: the last chunk must be there and open
            pass
    except (tarfile.TarError, EOFError, OSError, UnicodeDecodeError, ValueError) as e:
        raise archive.ArchiveError(f"The archive's contents cannot be read ({type(e).__name__}): it is damaged.") from None
    if not isinstance(manifest, dict) or manifest.get("format") != archive.FORMAT:
        raise archive.ArchiveError("The archive has no manifest: it is damaged or was not made by Forgeyard.")
    listed = {f["member"]: (f["sha256"], f["bytes"]) for f in manifest.get("files") or []}
    seen.pop(make.MANIFEST, None)
    if listed != seen:
        bad = sorted(set(listed) ^ set(seen) | {k for k in listed if k in seen and listed[k] != seen[k]})
        raise archive.ArchiveError(f"The archive does not match its manifest ({', '.join(bad[:5])}): it was changed.")
    return Opened(dest, header, manifest)


def open_file(path: Path, *, passphrase: Optional[str] = None, kit: Optional[archive.PassphraseKey] = None,
              identities: Iterable[bytes] = (), dek: Optional[bytes] = None, dest: Path) -> Opened:
    with path.open("rb") as fh:
        header, prefix = archive.read_header(fh)
        check_version(header)
        if dek is None:
            dek = archive.open_key(header, passphrase=passphrase, kit=kit, identities=list(identities),
                                   unwrappers=extensions.registry.backup_unwrappers)
        return unpack(fh, header, prefix, dek, dest)


def header_of(path: Path) -> dict:
    with path.open("rb") as fh:
        return archive.read_header(fh)[0]


# ------------------------------------------------------------------ checking (restore --check)
def check_opened(o: Opened) -> Report:
    from forgeyard.security import crypto, keybackup, tls

    r = Report()
    m = o.manifest
    r.lines.append(f"Archive made {m.get('created_at')} by Forgeyard {m.get('server_version')} "
                   f"({m.get('edition')} edition), {len(m.get('files') or [])} members, every SHA-256 as listed.")
    _refuse_unknown(m)
    key_file = o.member(make.KEY_MEMBER)
    key = None
    if key_file is None:
        r.errors.append("The archive holds no secret key.")
    else:
        try:
            key = crypto._decode_key(key_file.read_text(encoding="ascii"), make.KEY_MEMBER)
        except crypto.SecretKeyError as e:
            r.errors.append(f"The archive's secret key cannot be read: {e}.")
    db = o.member(make.DB_MEMBER)
    if db is not None:
        conn = sqlite3.connect(db)
        try:
            result = conn.execute("PRAGMA quick_check").fetchone()
        except sqlite3.Error as e:
            result = (str(e),)
        finally:
            conn.close()
        if not result or result[0] != "ok":
            r.errors.append(f"The database does not pass SQLite's quick_check ({result!r}).")
        else:
            r.lines.append("The database passes SQLite's quick_check.")
        facts = make._read_copy(db)
        if facts["kid"] and key is not None and crypto.key_id(key) != facts["kid"]:
            r.errors.append(f"The archive's secret key ({crypto.key_id(key)}) is not the one the database names "
                            f"({facts['kid']}).")
        elif key is not None:
            r.lines.append(f"The secret key {crypto.key_id(key)} is the one the database names.")
        pending = pending_after(facts["revisions"])
        r.lines.append(f"A start would run {len(pending)} migration(s)" + (f": {', '.join(pending)}." if pending else "."))
        missing = [p for p in facts["batches"] if o.member(make.FILES + p) is None]
        if missing:
            r.warnings.append(f"{len(missing)} batch file(s) the database names are not in the archive; asking for "
                              "their content would fail.")
        missing = [p for p in facts["datasets"] if o.member(make.FILES + p) is None]
        if missing:
            r.warnings.append(f"{len(missing)} training dataset file(s) the database names are not in the archive; "
                              "training jobs that use them cannot start.")
        missing = [p for p in facts["adapters"] if o.member(make.FILES + p) is None]
        if missing:   # #590; an archive made before it holds none
            r.warnings.append(f"{len(missing)} trained adapter file(s) the catalog names are not in the archive; "
                              "deployments that serve those adapters cannot load them.")
    elif o.member(make.PG_MEMBER) is not None:
        r.lines.append("The archive holds a PostgreSQL dump (pg.dump); load it with pg_restore.")
    else:
        r.warnings.append("The archive holds no database (a PostgreSQL server: back the database up with pg_dump).")
    ca_key, ca_crt = o.member(make.FILES + "tls/ca.key"), o.member(make.FILES + "tls/ca.crt")
    if ca_key and ca_crt:
        try:
            keybackup._check_ca(ca_key.read_bytes(), ca_crt.read_bytes())
            fp = tls.fingerprint(ca_crt.read_bytes())
            if m.get("db_ca_fingerprint") and m["db_ca_fingerprint"] != fp:
                r.errors.append(f"The CA in the archive ({fp}) is not the one the database names "
                                f"({m['db_ca_fingerprint']}).")
            else:
                r.lines.append(f"The CA's key and certificate belong together ({fp}).")
        except keybackup.BackupError as e:
            r.errors.append(str(e))
    elif m.get("db_ca_fingerprint"):
        r.errors.append("The database names a CA, but the archive holds none.")
    return r


def pending_after(revisions: list[str]) -> list[str]:
    """The migrations a start would run on a database at `revisions`."""
    from alembic.script import ScriptDirectory

    from forgeyard import migrate

    script = ScriptDirectory.from_config(migrate.alembic_config())
    done = set()
    if revisions:
        done = {rev.revision for rev in script.iterate_revisions(tuple(revisions), "base")}
    every = [rev.revision for rev in script.walk_revisions("base", "heads")]
    return [rev for rev in reversed(every) if rev not in done]


def rehearse(path: Path, *, passphrase=None, kit=None, identities=(), dek=None,
             workdir: Optional[Path] = None) -> Report:
    """`restore --check`: open, unpack into a temporary folder, check, remove the folder."""
    with tempfile.TemporaryDirectory(prefix="forgeyard-check-", dir=workdir) as tmp:
        try:
            opened = open_file(path, passphrase=passphrase, kit=kit, identities=identities, dek=dek,
                               dest=Path(tmp) / "x")
            return check_opened(opened)
        except (archive.ArchiveError, RestoreRefused, OSError) as e:
            return Report(errors=[str(e)])


# ------------------------------------------------------------------ restoring
def _targets(o: Opened, settings: Settings, data_dir: Path, key_path: Path, db_file: Optional[Path]) -> dict:
    out: dict[str, Path] = {}
    for f in o.manifest.get("files") or []:
        name = f["member"]
        if name == make.DB_MEMBER:
            if db_file is None:
                raise RestoreRefused("This archive holds a SQLite database, but this server uses PostgreSQL "
                                     "(DATABASE_URL). Restore it into a server that uses SQLite, or move the data to "
                                     "PostgreSQL yourself.")
            out[name] = db_file
        elif name == make.PG_MEMBER:
            out[name] = data_dir / "restored-pg.dump"
        elif name == make.KEY_MEMBER:
            out[name] = key_path
        else:
            out[name] = data_dir / name[len(make.FILES):]
    if db_file is not None and make.PG_MEMBER in out:
        raise RestoreRefused("This archive holds a PostgreSQL dump, but this server uses SQLite. Set DATABASE_URL to "
                             "the PostgreSQL database, load the dump with pg_restore, then restore again.")
    return out


def _in_the_way(targets: dict, data_dir: Path, db_file: Optional[Path]) -> list[Path]:
    found = {p for p in targets.values() if p.exists()}
    if db_file is not None:
        found |= {p for p in (db_file, *(db_file.with_name(db_file.name + s) for s in ("-wal", "-shm", "-journal")))
                  if p.exists()}
    for name in ("tls", "batches", "datasets", "adapters", "restored.json"):
        if (data_dir / name).exists():
            found.add(data_dir / name)
    tops = set()
    for p in found:   # what to move aside: the top-level entry of the data folder (tls/, not tls/ca.key)
        try:
            tops.add(data_dir / p.relative_to(data_dir).parts[0])
        except ValueError:
            tops.add(p)
    return sorted(tops)


def restore(path: Path, *, data_dir: Optional[Path] = None, passphrase: Optional[str] = None,
            kit: Optional[archive.PassphraseKey] = None, identities: Iterable[bytes] = (), copy: bool = False,
            force: bool = False, settings: Optional[Settings] = None,
            now: Optional[datetime] = None) -> Report:
    from sqlalchemy.engine import make_url

    from forgeyard.backup import state
    from forgeyard.security import crypto

    s = settings or get_settings()
    now = now or datetime.now(timezone.utc)
    if data_dir is not None:
        data_dir = Path(data_dir)
        key_path, db_file = data_dir / "secret.key", data_dir / "forgeyard.db"
    else:
        data_dir, key_path = s.data_dir, s.secret_key_path
        url = make_url(s.db_url)
        db_file = Path(url.database) if url.get_backend_name() == "sqlite" else None
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    staging = data_dir / f".restoring-{stamp}"
    if staging.exists():
        shutil.rmtree(staging)
    try:
        opened = open_file(path, passphrase=passphrase, kit=kit, identities=identities, dest=staging)
        check = check_opened(opened)
        if check.errors:
            raise RestoreRefused("The archive does not restore: " + " ".join(check.errors))
        targets = _targets(opened, s, data_dir, key_path, db_file)
        in_the_way = _in_the_way(targets, data_dir, db_file)
        report = Report(lines=list(check.lines), warnings=list(check.warnings))
        if in_the_way:
            if not force:
                raise RestoreRefused(
                    f"{data_dir} already holds data ({', '.join(p.name for p in in_the_way[:6])}). Restore into an "
                    "empty data folder, or run again with --force: what is there is moved into "
                    f"{data_dir}/replaced-<time>/ first.")
            aside = data_dir / f"replaced-{stamp}"
            aside.mkdir(mode=0o700)
            for p in in_the_way:
                p.rename(aside / p.name)
            report.lines.append(f"Moved what was there into {aside}.")
        for name, target in targets.items():
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.replace(opened.folder / name, target)
            os.chmod(target, 0o644 if target.name == "ca.crt" else 0o600)
        # every folder between the data folder and a file (mkdir's mode reaches only the last one it makes: adapters/
        # in adapters/<job id>/ was left 0755, #590)
        for folder in {f for t in targets.values() for f in (t.parent, *t.parent.parents) if data_dir in f.parents}:
            os.chmod(folder, 0o700)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    m = opened.manifest
    state.write_marker(data_dir, {"archive": path.name, "created_at": m.get("created_at"),
                                  "server_version": m.get("server_version"), "copy": copy,
                                  "restored_at": now.isoformat(timespec="seconds")})
    report.lines.append(f"Restored {len(targets)} file(s) into {data_dir}. The next start "
                        + ("migrates the database, " if pending_after(m["db"]["revisions"]) and db_file else "")
                        + "ends every session and asks an admin to review API keys and machine credentials: those "
                        "revoked after the backup was made are valid again.")
    if make.PG_MEMBER in targets:
        report.warnings.append(f"Load the PostgreSQL dump before starting: pg_restore --clean --if-exists -d "
                               f"\"$DATABASE_URL\" {targets[make.PG_MEMBER]}")
    if copy:
        report.lines.append("A copy: notifications, the heartbeat and exports stay off until an admin clears it on "
                            "Backups.")
    else:
        report.warnings.append("If the server this data came from still runs, this one sends its alerts to the same "
                               "channels and pings its heartbeat URL: restore again with --copy, or start with "
                               "FORGEYARD_NOTIFY=off.")
    lacking = [n for n in m.get("settings_set") or [] if n not in make.settings_set(s)]
    if lacking:
        report.warnings.append("The archive's server had these settings set, and this environment does not: "
                               + ", ".join(lacking) + ".")
    if crypto.key_from_env():
        report.warnings.append(f"{crypto.KEY_ENV} is set: the server uses it instead of {key_path}. Remove it.")
    return report
