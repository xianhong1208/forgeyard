"""The single-host install (1.6.7, #378): BOOTSTRAP_JOIN_TOKEN, the join token the server and its agent read from
the same .env, with each piece of that split state missing, replaced or reused (FY-ONEHOST-*). The compose file
and install.sh are checked in tests/test_single_host_files.py."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import timedelta

import pytest

from forgeyard.config import get_settings
from forgeyard.db import JoinToken, Node, new_session, reset_engine, utcnow
from forgeyard.machines import store
from forgeyard.security import crypto
from forgeyard.security.sessions import token_hash
from tests.conftest import OWNER, PG_URL, SETUP_TOKEN, _wipe, make_client, sign_in
from tests.machines_helpers import join, new_token

TOKEN = "fyj_" + "a1B2-c3D4_" * 4          # 44 characters after the prefix, the alphabet install.sh may use
OTHER = "fyj_" + "0123456789abcdef" * 4


@contextmanager
def server(monkeypatch, token: str | None):
    """One start of the server with BOOTSTRAP_JOIN_TOKEN set to `token` (None: unset), on the test's data dir."""
    if token is None:
        monkeypatch.delenv("BOOTSTRAP_JOIN_TOKEN", raising=False)
    else:
        monkeypatch.setenv("BOOTSTRAP_JOIN_TOKEN", token)
    get_settings.cache_clear()
    with make_client() as c:
        yield c


def admin(c):
    """The owner's session: set up on the first start, signed in on later ones."""
    r = c.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "username": OWNER[0], "password": OWNER[1]})
    return c if r.status_code == 200 else sign_in(c, *OWNER)


def machines() -> list[str]:
    db = new_session()
    try:
        return sorted(n.name for n in db.query(Node).all())
    finally:
        db.close()


def refused(r) -> bool:
    return r.status_code == 403 and r.json()["detail"]["code"] == "join_token_invalid"


def test_fy_onehost_001_a_new_install_admits_its_agent_once(monkeypatch, caplog):
    """FY-ONEHOST-001: on a new data dir the token admits one machine, once. Before use the Machines page lists it as
    any join token (created by BOOTSTRAP_JOIN_TOKEN, never the token itself); after use it is gone from the list;
    the audit names where the machine came from; the token is in no log line."""
    caplog.set_level(logging.DEBUG)
    with server(monkeypatch, TOKEN) as c:
        a = admin(c)
        listed = a.get("/api/machines/join-tokens").json()["tokens"]
        assert [t["created_by"] for t in listed] == ["BOOTSTRAP_JOIN_TOKEN"]
        assert TOKEN not in str(listed)
        first = join(c, TOKEN, "host-a")
        assert first.status_code == 200, first.text
        assert refused(join(c, TOKEN, "host-b"))
        assert machines() == ["host-a"]
        assert a.get("/api/machines/join-tokens").json()["tokens"] == []
        event = next(e for e in a.get("/api/audit?action=machine.joined").json()["events"])
        assert event["target"] == "host-a" and event["actor"] == "BOOTSTRAP_JOIN_TOKEN"
    assert TOKEN not in caplog.text and TOKEN[4:] not in caplog.text


def test_fy_onehost_002_unset_changes_nothing_and_page_tokens_work_beside_it(monkeypatch):
    """FY-ONEHOST-002 (rule 1): without the variable no join token exists until an admin makes one, and the Machines
    page's tokens work as before, with or without the variable."""
    with server(monkeypatch, None) as c:
        a = admin(c)
        assert a.get("/api/machines/join-tokens").json()["tokens"] == []
        assert refused(join(c, TOKEN))
        assert join(c, new_token(a)["token"], "page-a").status_code == 200
    assert machines() == ["page-a"]


def test_fy_onehost_011_page_tokens_work_while_it_is_set(monkeypatch):
    """FY-ONEHOST-011 (rule 1): with the variable set, the Machines page's tokens still work, and using one does not
    spend the bootstrap token."""
    with server(monkeypatch, TOKEN) as c:
        assert join(c, new_token(admin(c))["token"], "page-a").status_code == 200
        assert join(c, TOKEN, "host-a").status_code == 200
    assert machines() == ["host-a", "page-a"]


def test_fy_onehost_003_the_same_token_after_use_is_not_taken_again(monkeypatch, caplog):
    """FY-ONEHOST-003: restarts with the token still set (compose keeps it in .env) start normally, and the used
    token stays refused: an agent that lost its state cannot join again with it."""
    with server(monkeypatch, TOKEN) as c:
        assert join(c, TOKEN, "host-a").status_code == 200
    caplog.set_level(logging.INFO)
    with server(monkeypatch, TOKEN) as c:
        assert refused(join(c, TOKEN, "host-a"))
        assert machines() == ["host-a"]
    assert "was used by the machine 'host-a'" in caplog.text


def test_fy_onehost_004_another_token_after_use_stops_the_start(monkeypatch):
    """FY-ONEHOST-004: a different token once the first one was used (an edited or regenerated .env) stops the
    start with a message naming the machine; the message never holds either token. Set back, it starts."""
    with server(monkeypatch, TOKEN) as c:
        assert join(c, TOKEN, "host-a").status_code == 200
    with pytest.raises(store.BootstrapTokenError) as e:
        with server(monkeypatch, OTHER):
            pass
    assert "used by the machine 'host-a'" in str(e.value)
    assert TOKEN[4:] not in str(e.value) and OTHER[4:] not in str(e.value)
    with server(monkeypatch, TOKEN) as c:
        assert refused(join(c, OTHER))
    with server(monkeypatch, None):
        pass  # removed: starts too


def test_fy_onehost_005_cancelled_on_the_page_stays_cancelled(monkeypatch):
    """FY-ONEHOST-005: an admin who cancels the bootstrap token on the Machines page has cancelled it for good: the
    next start with the same value does not bring it back, and another value is refused like after a join."""
    with server(monkeypatch, TOKEN) as c:
        a = admin(c)
        [t] = a.get("/api/machines/join-tokens").json()["tokens"]
        assert a.delete(f"/api/machines/join-tokens/{t['id']}").status_code == 200
    with server(monkeypatch, TOKEN) as c:
        assert refused(join(c, TOKEN))
    with pytest.raises(store.BootstrapTokenError, match="cancelled"):
        with server(monkeypatch, OTHER):
            pass


def test_fy_onehost_006_another_token_before_any_use_replaces_it(monkeypatch):
    """FY-ONEHOST-006: changed before any machine used it, the new value replaces the old one."""
    with server(monkeypatch, TOKEN):
        pass
    with server(monkeypatch, OTHER) as c:
        assert refused(join(c, TOKEN))
        assert join(c, OTHER, "host-a").status_code == 200
    db = new_session()
    try:
        assert db.query(JoinToken).filter(JoinToken.created_by == store.BOOTSTRAP_BY).count() == 1
    finally:
        db.close()


def test_fy_onehost_007_only_a_server_without_machines_takes_it(monkeypatch):
    """FY-ONEHOST-007: set for the first time on a server that already has machines, it stops the start: it is for
    a new install, not a second way to add machines."""
    with server(monkeypatch, None) as c:
        assert join(c, new_token(admin(c))["token"], "page-a").status_code == 200
    with pytest.raises(store.BootstrapTokenError, match="already has 1 machine"):
        with server(monkeypatch, TOKEN):
            pass
    with server(monkeypatch, None) as c:
        assert refused(join(c, TOKEN))


@pytest.mark.parametrize("bad", ["fyj_short", "a1B2-c3D4_" * 5, "fyj_" + "a" * 31, "fyj_" + "a" * 40 + "+/=",
                                 "fyj_" + "a" * 40 + " x", "fyj_" + "a" * 181])
def test_fy_onehost_008_a_token_not_made_like_a_join_token_stops_the_start(monkeypatch, bad):
    """FY-ONEHOST-008: anything but fyj_ and 32 to 180 URL-safe characters stops the start (a guessable value would
    let anyone who reaches the server add a machine), and the message does not repeat it."""
    with pytest.raises(store.BootstrapTokenError) as e:
        with server(monkeypatch, bad):
            pass
    assert bad not in str(e.value)
    assert machines() == []


def test_fy_onehost_009_unused_it_is_valid_15_minutes_from_each_start(monkeypatch):
    """FY-ONEHOST-009: like every join token it expires 15 minutes after it was armed; a restart before any machine
    used it arms it again (the stack was restarted before its agent got in)."""
    with server(monkeypatch, TOKEN) as c:
        db = new_session()
        row = db.get(JoinToken, token_hash(TOKEN))
        left = row.expires_at.replace(tzinfo=None) - utcnow().replace(tzinfo=None)
        assert timedelta(minutes=14, seconds=50) < left <= timedelta(minutes=15)
        row.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
        db.close()
        assert refused(join(c, TOKEN))
    with server(monkeypatch, TOKEN) as c:
        assert join(c, TOKEN, "host-a").status_code == 200


def test_fy_onehost_010_a_new_data_dir_with_the_old_token_is_a_new_install(monkeypatch, tmp_path):
    """FY-ONEHOST-010: the server's data lost (or moved away) but .env kept: the new database has never seen the
    token, so it admits one machine again; the old machine's credential means nothing to the new server."""
    with server(monkeypatch, TOKEN) as c:
        old = join(c, TOKEN, "host-a").json()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "new-data"))
    if PG_URL:  # the database is not in DATA_DIR there: empty it the way the suite does between tests
        _wipe(PG_URL)
    reset_engine()
    crypto.reset()   # the key of the old data dir, loaded by the first start
    with server(monkeypatch, TOKEN) as c:
        db = new_session()
        assert store.authenticate(db, old["credential"]) is None
        db.close()
        assert join(c, TOKEN, "host-a").status_code == 200
        assert machines() == ["host-a"]
