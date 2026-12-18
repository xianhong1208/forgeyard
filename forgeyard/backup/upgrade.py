"""`forgeyard check-upgrade`: what starting this version on the server's data would do, read only (1.7.2, #195).

Run it with the **new** version's code against the current data, before the first start of the new version (the old
server may keep running):

    python -m forgeyard check-upgrade [--json]
    docker run --rm -v forgeyard-data:/data <the new server image> check-upgrade

It opens the database read only (SQLite with `mode=ro`; it never makes the data folder private, migrates or writes)
and reports:

- the migrations a start would run, each with its declared effect (`forgeyard_effect` in every migration: `additive`,
  `rewrites` or `removes`, and `forgeyard_note`; tests/test_backups.py fails a migration without them), or that the
  database is newer than this code (a downgrade: restore the copy made before the last migration instead);
- the machines whose agent must be updated before it can work (an older protocol), and those that should be;
- the extension package: one built for another version stops the start;
- removed settings still set;
- the newest archive that holds the database, and whether UPGRADE_REQUIRE_BACKUP_HOURS would refuse the start;
- free room for the copy a migrating SQLite start makes first.

Exit 0: nothing needs a step; 1: something needs attention before the upgrade (a migration that rewrites or removes
data, an agent on an older protocol, the extension, a removed setting, the backup gate, disk room); 2: it cannot run
(no database, or a database newer than this code). The same report of the migrations is logged when a start migrates
(forgeyard/migrate.py), and the console's Backups page shows what a running server knows (forgeyard/api/backups.py).
"""

from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import sqlalchemy as sa

from forgeyard import __version__, extensions
from forgeyard.config import Settings, get_settings, removed_in_use

EFFECTS = ("additive", "rewrites", "removes")


def migration_effects(revisions: list[str]) -> list[dict]:
    from alembic.script import ScriptDirectory

    from forgeyard import migrate

    script = ScriptDirectory.from_config(migrate.alembic_config())
    out = []
    for rev in revisions:
        module = script.get_revision(rev).module
        out.append({"revision": rev, "effect": getattr(module, "forgeyard_effect", None),
                    "note": getattr(module, "forgeyard_note", None)})
    return out


def _engine(s: Settings) -> sa.Engine:
    url = sa.engine.make_url(s.db_url)
    if url.get_backend_name() == "sqlite":
        path = Path(url.database or "")
        # Read only, and nothing made next to it: with a -wal (a server running on it) SQLite reads through it;
        # without one (stopped) the file is opened as immutable, so no -wal or -shm is created either.
        how = "mode=ro" if Path(f"{path}-wal").exists() else "immutable=1"
        return sa.create_engine(f"sqlite:///file:{path.as_posix()}?{how}&uri=true")
    return sa.create_engine(url)


def backup_status(s: Settings, now: datetime) -> dict:
    from forgeyard.backup import make

    newest = make.newest_with_database(s)
    hours = None if newest is None else round((now - newest[1]).total_seconds() / 3600, 1)
    need = s.upgrade_require_backup_hours
    return {"newest": newest[0].name if newest else None, "created_at": newest[1].isoformat() if newest else None,
            "hours_ago": hours, "require_hours": need,
            "refused": bool(need) and (hours is None or hours > need)}


def report(settings: Optional[Settings] = None, *, now: Optional[datetime] = None) -> tuple[int, dict]:
    """(exit code, report)."""
    from alembic.runtime.migration import MigrationContext

    from forgeyard.backup.restore import pending_after, unknown_revisions
    from forgeyard.install import update

    s = settings or get_settings()
    now = now or datetime.now(timezone.utc)
    out: dict = {"version": __version__, "attention": [], "problems": []}
    try:
        extensions.load()
        out["extensions"] = [{"name": e.name, "version": e.version} for e in extensions.registry.loaded]
    except extensions.ExtensionError as e:
        out["extensions"] = []
        out["attention"].append(f"Extension: {e}")
    url = sa.engine.make_url(s.db_url)
    out["database"] = url.get_backend_name()
    if url.get_backend_name() == "sqlite" and not Path(url.database or "").is_file():
        out["problems"].append(f"There is no Forgeyard database at {url.database}: run this with the server's "
                               "DATA_DIR (or DATABASE_URL).")
        return 2, out
    engine = _engine(s)
    try:
        with engine.connect() as conn:
            current = sorted(MigrationContext.configure(conn).get_current_heads())
            nodes = []
            if sa.inspect(conn).has_table("nodes"):
                cols = {c["name"] for c in sa.inspect(conn).get_columns("nodes")}
                want = [c for c in ("name", "status", "agent_version", "protocol", "features", "runtime_info")
                        if c in cols]
                nodes = [dict(r._mapping) for r in conn.execute(sa.text(f"SELECT {', '.join(want)} FROM nodes"))]
    except sa.exc.SQLAlchemyError as e:
        out["problems"].append(f"The database cannot be read: {e.__class__.__name__}: {str(e).splitlines()[0]}")
        return 2, out
    finally:
        engine.dispose()
    out["revisions"] = current
    unknown = unknown_revisions(current)
    if unknown:
        if out["attention"]:   # the extension did not load: its branch is what is unknown
            out["problems"].append(f"The database is at {', '.join(unknown)}, which needs the extension above.")
        else:
            out["problems"].append(f"The database is at {', '.join(unknown)}, newer than Forgeyard {__version__}: "
                                   "this is a downgrade. Restore the copy made before the last migration (data/"
                                   "backups/) or a backup archive instead.")
        return 2, out
    pending = migration_effects(pending_after(current)) if current else []
    out["migrations"] = pending
    for m in pending:
        if m["effect"] in ("rewrites", "removes"):
            out["attention"].append(f"Migration {m['revision']} {m['effect']} data: {m['note']}.")
    agents = []
    for n in nodes:
        row = SimpleNamespace(**{"status": None, "agent_version": None, "protocol": None, "features": [],
                                 "runtime_info": {}, **{k: _json(v) for k, v in n.items()}})
        why = update.behind(row, __version__)
        if why:
            agents.append({"machine": n["name"], **why})
            if why["old_protocol"]:
                out["attention"].append(f"Machine {n['name']}: its agent speaks an older protocol; update it before "
                                        "it can work with this version.")
    out["agents"] = agents
    removed = sorted(removed_in_use())
    out["removed_settings"] = removed
    for name in removed:
        out["attention"].append(f"Setting {name} was removed: see the reference's Removed settings.")
    out["backup"] = backup_status(s, now)
    if out["backup"]["refused"]:
        out["attention"].append(f"No backup with the database in the last {s.upgrade_require_backup_hours} hours: "
                                "UPGRADE_REQUIRE_BACKUP_HOURS refuses a migrating start. Run `forgeyard backup`.")
    if pending and url.get_backend_name() == "sqlite":
        db_size = Path(url.database).stat().st_size
        free = shutil.disk_usage(s.data_dir).free
        out["disk"] = {"database_bytes": db_size, "free_bytes": free}
        if free < db_size * 1.2:
            out["attention"].append("Too little free disk for the copy a migrating start makes first (about the "
                                    "database's size).")
    return (1 if out["attention"] else 0), out


def _json(value):
    if isinstance(value, str) and value[:1] in "[{":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def text(code: int, r: dict) -> str:
    lines = [f"Forgeyard {r['version']} against this server's data ({r.get('database')})"]
    for p in r["problems"]:
        lines.append(f"Cannot check: {p}")
    if code == 2:
        lines.append("Exit 2: it cannot run.")
        return "\n".join(lines)
    pending = r.get("migrations") or []
    if not pending:
        lines.append("Database: nothing to migrate.")
    else:
        lines.append(f"Database: {len(pending)} migration(s) to run; the server copies a SQLite database first "
                     "(data/backups/):")
        lines += [f"  {m['revision']}: {m['effect']}, {m['note']}" for m in pending]
    agents = r.get("agents") or []
    lines.append("Agents: " + ("all up to date." if not agents else
                               "; ".join(f"{a['machine']} ({a['agent'] or '?'}"
                                         f"{', older protocol: update first' if a['old_protocol'] else ', update soon'})"
                                         for a in agents)))
    lines.append("Extensions: " + (", ".join(f"{e['name']} {e['version']}" for e in r.get("extensions") or [])
                                   or "none"))
    b = r.get("backup") or {}
    lines.append("Backup: " + (f"newest with the database {b['created_at']} ({b['hours_ago']} h ago)" if b.get("newest")
                               else "none with the database in the backup folder: run `forgeyard backup` first."))
    for a in r["attention"]:
        lines.append(f"Needs you: {a}")
    lines.append(f"Exit {code}: " + ("nothing has to be done before the upgrade." if code == 0 else
                                     f"{len(r['attention'])} thing(s) need you before the upgrade."))
    return "\n".join(lines)


def run(as_json: bool = False) -> int:
    import logging

    logging.getLogger("alembic").setLevel(logging.WARNING)
    code, r = report()
    if as_json:
        json.dump({"exit": code, **r}, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
    else:
        print(text(code, r))
    return code
