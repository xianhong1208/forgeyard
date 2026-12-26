"""A migrated database made once per test session and copied for each server start on an empty database.

Every test that starts the app gets a new data directory, and the app's start ran all migrations on an empty
database: 0.3 s per start, about a fifth of the suite (2026-12 engineering review, 2.1), and more with every new
migration. Instead the session migrates one template (SQLite: a file; PostgreSQL: a database used as
`CREATE DATABASE … TEMPLATE`), and a start on an empty database gets a copy of it, then the real `upgrade()`
(which finds nothing left to do).

What the copy must match is what migration 0008 does on a new server: it makes the secret key and records its id
in server_settings. So each copy gets its own new key (made by the same function, with the same log line) and
the row is rewritten with that key's id: two servers in one test still have different keys.

The real migrations still run wherever a test is about them: tests that call `forgeyard.migrate.upgrade` or
alembic themselves, a start on a database that already has tables (an older revision a test prepared), and a start
whose key comes from FORGEYARD_SECRET_KEY or an existing key file. An extension's migrations run on top of the copy,
as on a server that adds an extension.
Only `forgeyard.app`'s start goes through `upgrade()` here (tests/conftest.py)."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from forgeyard import migrate
from forgeyard.config import get_settings
from forgeyard.db import ServerSetting, get_engine, new_session, reset_engine, utcnow
from forgeyard.security import crypto
from forgeyard.serverlock import lock as server_lock

# How the app starts of this session got their schema (printed at the end of the run).
stats = {"template": 0, "migrations": 0}
# The template: a Path (SQLite), a database name (PostgreSQL), or None when there is none.
_template: Path | str | None = None


def make(tmp_dir: Path, pg_url: str, cleared_env: list[str]) -> None:
    """Migrate the template once, the way the app's start migrates a new server's database."""
    global _template
    with pytest.MonkeyPatch.context() as mp:
        for key in cleared_env:
            mp.delenv(key, raising=False)
        mp.setenv("DATA_DIR", str(tmp_dir))
        if pg_url:
            name = f"{make_url(pg_url).database}_template"
            with _admin(pg_url) as conn:
                _drop_database(conn, name)
                conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
            mp.setenv("DATABASE_URL", make_url(pg_url).set(database=name).render_as_string(hide_password=False))
        _fresh()
        try:
            migrate.upgrade()
        finally:
            _fresh()
    _template = name if pg_url else tmp_dir / "forgeyard.db"


def drop(pg_url: str) -> None:
    global _template
    if pg_url and _template:
        with _admin(pg_url) as conn:
            _drop_database(conn, _template)
    _template = None


def upgrade() -> None:
    """Stands in for forgeyard.app.upgrade during tests."""
    if _template is not None and _empty_new_server():
        _copy_template()
        box = crypto.box()  # a new key in this test's data directory, as migration 0008 makes on a new server
        db = new_session()
        try:
            row = db.get(ServerSetting, crypto.SETTING_KEY)
            row.value, row.updated_by, row.updated_at = {"kid": box.kid}, "migration", utcnow()
            db.commit()
        finally:
            db.close()
        stats["template"] += 1
    else:
        stats["migrations"] += 1
    migrate.upgrade()


def _empty_new_server() -> bool:
    if crypto.key_from_env() or crypto.key_path().exists():
        return False
    with get_engine().connect() as conn:
        return not inspect(conn).get_table_names()


def _copy_template() -> None:
    url = make_url(get_settings().db_url)
    reset_engine()
    if url.get_backend_name() == "sqlite":
        path = Path(url.database)
        for suffix in ("", "-wal", "-shm", "-journal"):
            Path(f"{path}{suffix}").unlink(missing_ok=True)
        shutil.copyfile(_template, path)
        path.chmod(0o600)  # as a new server makes its database (forgeyard/security/datadir.py); copyfile follows umask
    else:
        # The server's start took the database's server lock (forgeyard/serverlock.py) on a connection that dropping
        # the database ends: give it back first and take it again on the copy, as the start would have.
        held, watching = server_lock.held, server_lock._thread is not None
        server_lock.release()
        with _admin(url.render_as_string(hide_password=False)) as conn:
            _drop_database(conn, url.database)
            conn.exec_driver_sql(f'CREATE DATABASE "{url.database}" TEMPLATE "{_template}"')
        if held:
            server_lock.claim()
            if watching:
                server_lock.watch()   # #542: and checks it again, as the start had


class _admin:
    """An autocommit connection to the server's `postgres` database (CREATE/DROP DATABASE cannot run in a
    transaction, nor while connected to the database they change)."""

    def __init__(self, url: str):
        self.engine = create_engine(make_url(url).set(database="postgres"), isolation_level="AUTOCOMMIT")

    def __enter__(self):
        self.conn = self.engine.connect()
        return self.conn

    def __exit__(self, *exc):
        self.conn.close()
        self.engine.dispose()


def _drop_database(conn, name: str) -> None:
    """Drop a test database, ending this role's own sessions on it first.

    Not `WITH (FORCE)`: FORCE also has to terminate an autovacuum worker that is in the database, and a role that
    is not a superuser may not ("permission denied to terminate process"; a shared PostgreSQL where the tests get an
    ordinary role, 2026-12-25). A plain DROP stops autovacuum workers itself and waits up to 5 s for the ended
    sessions to go."""
    conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :d "
                      "AND backend_type = 'client backend' AND pid <> pg_backend_pid()"), {"d": name})
    conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}"')


def _fresh() -> None:
    get_settings.cache_clear()
    reset_engine()
    crypto.reset()
