"""Times read back from the database are UTC whatever the database's time zone (#551). PostgreSQL returns
timestamp-with-time-zone values in its session's time zone, which a customer's database need not run in UTC."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import make_url, text

from forgeyard.config import get_settings
from forgeyard.db import BackupRun, as_utc, get_engine, new_session, reset_engine
from tests.conftest import PG_URL, make_client
from tests.gateway_helpers import new_key
from tests.test_backups import set_passphrase, setup_owner

TAIPEI = timezone(timedelta(hours=8))


def test_fy_tz_001_as_utc_gives_utc_for_naive_and_aware_values():
    """FY-TZ-001: as_utc (also used by extensions) gives the same instant in UTC: a naive value (SQLite) is taken as
    UTC, an aware one in another zone (PostgreSQL in +08:00) is converted; None stays None."""
    want = datetime(2027, 4, 1, 23, 30, tzinfo=timezone.utc)
    assert as_utc(datetime(2027, 4, 1, 23, 30)) == want
    for value in (want, datetime(2027, 4, 2, 7, 30, tzinfo=TAIPEI)):
        got = as_utc(value)
        assert (got, got.utcoffset(), got.date(), got.isoformat()) == (
            want, timedelta(0), want.date(), "2027-04-01T23:30:00+00:00")
    assert as_utc(None) is None


@pytest.mark.skipif(not PG_URL, reason="PostgreSQL only (TEST_DATABASE_URL): SQLite has no session time zone")
def test_fy_tz_002_setup_health_names_a_failed_backup_in_utc_on_a_database_in_another_zone(monkeypatch):
    """FY-TZ-002: on a database whose sessions default to Asia/Taipei (+08:00), Setup health's "The last backup
    failed" still names the run's start in UTC."""
    with make_client() as c:
        setup_owner(c)
        set_passphrase(c)
        with new_session() as db:
            db.add(BackupRun(kind="scheduled", started_at=datetime(2027, 4, 1, 23, 30, tzinfo=timezone.utc), ok=False,
                             detail={"error": "disk full"}))
            db.commit()
        url = make_url(PG_URL).update_query_dict({"options": "-c TimeZone=Asia/Taipei"})
        monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
        monkeypatch.delenv("PGTZ", raising=False)   # libpq sends PGTZ after the URL's options: it would win
        get_settings.cache_clear()
        reset_engine()
        assert _server_zone(url) == "Asia/Taipei"
        [f] = [f for f in c.get("/api/advisor").json()["findings"] if f["id"] == "backup-failed"]
        assert f["detail"] == "The scheduled backup of 2027-04-01 23:30 UTC failed: disk full", f


def _server_zone(url) -> str:
    """The zone a client that sets none gets from this database URL (not through the app's engine)."""
    import psycopg

    with psycopg.connect(host=url.host, port=url.port, user=url.username, password=url.password, dbname=url.database,
                         **dict(url.query)) as raw:
        return raw.execute("SHOW TimeZone").fetchone()[0]


@pytest.mark.skipif(not PG_URL, reason="PostgreSQL only (TEST_DATABASE_URL): SQLite has no session time zone")
def test_fy_tz_003_the_app_s_sessions_are_utc_on_a_database_in_another_zone(monkeypatch):
    """FY-TZ-003 (#554): on a database whose sessions default to Asia/Taipei, every connection the app opens is in
    UTC: API answers carry +00:00, not +08:00, and a day worked out in SQL is the UTC day, also on a connection the
    pool hands out again."""
    with make_client() as c:
        setup_owner(c)
        url = make_url(PG_URL).update_query_dict({"options": "-c TimeZone=Asia/Taipei"})
        monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
        monkeypatch.delenv("PGTZ", raising=False)
        get_settings.cache_clear()
        reset_engine()
        assert _server_zone(url) == "Asia/Taipei"
        new_key(c, "tz", expires_in_days=30)
        [key] = [k for k in c.get("/api/keys").json()["keys"] if k["name"] == "tz"]
        assert key["created_at"].endswith("+00:00") and key["expires_at"].endswith("+00:00"), key
        get_engine().dispose()
        seen = []
        for _ in range(3):   # a new connection, then the same one back from the pool (its rollback must keep UTC)
            with get_engine().connect() as conn:
                seen.append(conn.execute(text("SELECT pg_backend_pid(), current_setting('TimeZone'), "
                                              "(TIMESTAMPTZ '2027-04-01 23:30:00+00')::date::text")).one())
        assert len({pid for pid, _, _ in seen}) == 1, seen
        assert [(tz, day) for _, tz, day in seen] == [("UTC", "2027-04-01")] * 3
