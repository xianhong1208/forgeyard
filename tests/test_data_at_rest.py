"""The server's data on disk (1.6.5): the data directory and the SQLite database are private to the server's account,
made so and tightened on start (FY-PERM-*); a start that migrates an existing database backs it up first
(FY-MIGBK-*)."""

from __future__ import annotations

import logging
import os
import sqlite3
import stat

import pytest
from alembic import command
from sqlalchemy import text

from forgeyard import __version__, migrate
from forgeyard.config import get_settings
from forgeyard.db import get_engine, reset_engine
from tests.conftest import OWNER, PG_URL, make_client

sqlite_only = pytest.mark.skipif(bool(PG_URL), reason="the SQLite database file (PostgreSQL: FY-MIGBK-005)")
PREVIOUS = "0025_request_log"   # one migration before the head


def mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def readable_by_others(root) -> list[str]:
    out = []
    for dirpath, dirs, files in os.walk(root):
        for name in [*dirs, *files]:
            p = os.path.join(dirpath, name)
            if mode(p) & 0o077 and not name.endswith(".crt") and not name.endswith(".pem"):
                out.append(f"{os.path.relpath(p, root)} {mode(p):o}")
    if mode(root) & 0o077:
        out.append(f". {mode(root):o}")
    return out


def start_server(monkeypatch):
    """A server start with the owner made from the environment, and one write (a provider: a stored secret)."""
    monkeypatch.setenv("ADMIN_USERNAME", OWNER[0])
    monkeypatch.setenv("ADMIN_PASSWORD", OWNER[1])
    get_settings.cache_clear()
    reset_engine()
    with make_client() as c:
        assert c.post("/api/auth/login", json={"username": OWNER[0], "password": OWNER[1]}).status_code == 200
        if not c.get("/api/providers").json()["providers"]:
            r = c.post("/api/providers", json={"name": "p1", "kind": "openai", "base_url": "https://api.example.com/v1",
                                               "api_key": "sk-test-123456"})
            assert r.status_code == 201, r.text


# ------------------------------------------------------------------ permissions
@sqlite_only
def test_fy_perm_001_a_new_data_directory_is_private(tmp_path, monkeypatch, caplog):
    """FY-PERM-001: a first start in a data directory that does not exist yet, under the usual umask 022, makes the
    directory 0700 and forgeyard.db (and its -wal) 0600, without a warning (nothing had to be tightened); nothing in
    it is readable by another account (the CA certificate, which is public, aside)."""
    data = tmp_path / "fresh" / "data"
    monkeypatch.setenv("DATA_DIR", str(data))
    caplog.set_level(logging.WARNING, logger="forgeyard")
    old = os.umask(0o022)
    try:
        start_server(monkeypatch)
    finally:
        os.umask(old)
    assert mode(data) == 0o700
    assert mode(data / "forgeyard.db") == 0o600
    assert mode(data / "forgeyard.db-wal") == 0o600
    assert mode(data / "secret.key") == 0o600
    assert readable_by_others(data) == []
    assert not [r for r in caplog.records if "made it private" in r.getMessage()]


@sqlite_only
def test_fy_perm_002_an_older_data_directory_is_tightened_once(tmp_path, monkeypatch, caplog):
    """FY-PERM-002: a data directory left 0755 with forgeyard.db 0644 (as older versions made them) is made 0700 /
    0600 on the next start (and the -wal SQLite makes then is 0600 too), and one warning names what changed; the
    start after that changes nothing and says nothing."""
    data = tmp_path / "data"
    start_server(monkeypatch)
    reset_engine()
    assert not (data / "forgeyard.db-wal").exists()
    os.chmod(data, 0o755)
    os.chmod(data / "forgeyard.db", 0o644)
    caplog.set_level(logging.WARNING, logger="forgeyard")
    start_server(monkeypatch)
    tightened = [r.getMessage() for r in caplog.records if "made it private" in r.getMessage()]
    assert len(tightened) == 1 and str(data / "forgeyard.db") in tightened[0], tightened
    assert mode(data) == 0o700 and mode(data / "forgeyard.db") == 0o600 and mode(data / "forgeyard.db-wal") == 0o600
    caplog.clear()
    reset_engine()
    start_server(monkeypatch)
    assert not [r for r in caplog.records if "made it private" in r.getMessage()]


# ------------------------------------------------------------------ a backup before migrations
def at_previous_revision(monkeypatch) -> None:
    """A server that ran once, its database then taken back one migration (as an older version left it)."""
    start_server(monkeypatch)
    cfg = migrate.alembic_config()
    with get_engine().begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, PREVIOUS)
    reset_engine()


def revision(path) -> str:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    finally:
        conn.close()


def backups() -> list:
    folder = get_settings().data_dir / "backups"
    return sorted(folder.glob("forgeyard-before-*.db")) if folder.exists() else []


@sqlite_only
def test_fy_migbk_001_a_start_that_migrates_backs_up_first(tmp_path, monkeypatch, caplog):
    """FY-MIGBK-001: a start on a database one migration behind copies it first to
    data/backups/forgeyard-before-<version>-<time>.db (folder 0700, file 0600), logs where; the copy is the database
    as it was (the old revision, the owner and the provider in it), and the live database is then at the head."""
    at_previous_revision(monkeypatch)
    caplog.set_level(logging.WARNING, logger="forgeyard")
    start_server(monkeypatch)
    [copy] = backups()
    assert copy.name.startswith(f"forgeyard-before-{__version__}-")
    assert mode(copy.parent) == 0o700 and mode(copy) == 0o600
    assert revision(copy) == PREVIOUS
    conn = sqlite3.connect(copy)
    try:
        assert conn.execute("SELECT username FROM users").fetchall() == [(OWNER[0],)]
        assert conn.execute("SELECT name FROM providers").fetchall() == [("p1",)]
    finally:
        conn.close()
    assert revision(get_settings().data_dir / "forgeyard.db") != PREVIOUS
    said = [r.getMessage() for r in caplog.records if "Backed up the database" in r.getMessage()]
    assert len(said) == 1 and str(copy) in said[0] and PREVIOUS in said[0]


@sqlite_only
def test_fy_migbk_002_no_backup_when_nothing_is_migrated(tmp_path, monkeypatch):
    """FY-MIGBK-002: a new database (nothing to back up) and a start with nothing to migrate make no backup."""
    start_server(monkeypatch)
    reset_engine()
    start_server(monkeypatch)
    assert backups() == []
    assert not (get_settings().data_dir / "backups").exists()


@sqlite_only
def test_fy_migbk_003_the_last_three_backups_are_kept(tmp_path, monkeypatch):
    """FY-MIGBK-003: after five starts that migrate, the three newest backups are left, and nothing half-written."""
    made = []
    for _ in range(5):
        at_previous_revision(monkeypatch)
        start_server(monkeypatch)
        made.append(max(backups(), key=lambda p: (p.stat().st_mtime, p.name)))
    left = backups()
    assert len(left) == 3 and set(left) == set(made[-3:])
    assert not list((get_settings().data_dir / "backups").glob("*.part"))


@sqlite_only
def test_fy_migbk_004_a_backup_that_fails_stops_the_start_before_any_change(tmp_path, monkeypatch):
    """FY-MIGBK-004: when the copy cannot be made (here: data/backups is a file), the start stops with BackupError
    and the database stays at its old revision."""
    at_previous_revision(monkeypatch)
    (get_settings().data_dir / "backups").write_text("not a folder")
    with pytest.raises(migrate.BackupError):
        migrate.upgrade()
    reset_engine()
    assert revision(get_settings().data_dir / "forgeyard.db") == PREVIOUS


@pytest.mark.skipif(not PG_URL, reason="PostgreSQL only (TEST_DATABASE_URL)")
def test_fy_migbk_005_postgresql_is_migrated_with_a_pointer_to_pg_dump(tmp_path, monkeypatch, caplog):
    """FY-MIGBK-005: on PostgreSQL a start that migrates says so and names pg_dump, makes no file and refuses
    nothing: the database ends at the head."""
    at_previous_revision(monkeypatch)
    caplog.set_level(logging.WARNING, logger="forgeyard")
    migrate.upgrade()
    assert any("pg_dump" in r.getMessage() and PREVIOUS in r.getMessage() for r in caplog.records)
    assert backups() == []
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() != PREVIOUS
