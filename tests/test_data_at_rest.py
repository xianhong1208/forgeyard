"""The server's data on disk (1.4.6): the data directory and the SQLite database are private to the server's account,
made so and tightened on start (FY-PERM-*)."""

from __future__ import annotations

import logging
import os
import stat

import pytest

from forgeyard.config import get_settings
from forgeyard.db import reset_engine
from tests.conftest import OWNER, PG_URL, make_client

sqlite_only = pytest.mark.skipif(bool(PG_URL), reason="the SQLite database file")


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
