"""Admin-created accounts and one-time set-password links (FY-USR-*)."""

import re
from datetime import timedelta

from sqlalchemy import select

from forgeyard.db import AuditEvent, PasswordLink, get_db, utcnow
from forgeyard.security.sessions import token_hash
from tests.conftest import OWNER, add_user, link_token, make_client, sign_in


def _create(owner, name="carol", role="operator"):
    r = owner.post("/api/users", json={"username": name, "role": role, "email": f"{name}@example.com"})
    assert r.status_code == 201
    return r.json()


def test_fy_usr_001_created_user_gets_a_link_not_a_password(owner):
    """FY-USR-001"""
    body = _create(owner)
    assert body["user"]["has_password"] is False and body["user"]["role"] == "operator"
    assert body["set_password_url"].startswith("http://localhost/set-password#token=")
    r = make_client().post("/api/auth/login", json={"username": "carol", "password": "anything-at-all-1"})
    assert r.status_code == 401


def test_fy_usr_002_link_sets_the_password_once(owner):
    """FY-USR-002"""
    token = link_token(_create(owner)["set_password_url"])
    c = make_client()
    assert c.post("/api/auth/password-link/check", json={"token": token}).json()["username"] == "carol"
    assert c.post("/api/auth/password-link", json={"token": token, "password": "maple-signal-9034"}).status_code == 200
    again = c.post("/api/auth/password-link", json={"token": token, "password": "maple-signal-9035"})
    assert again.status_code == 404 and again.json()["detail"]["code"] == "link_invalid"
    sign_in(owner, "carol", "maple-signal-9034")


def test_fy_usr_003_link_password_follows_the_policy(owner):
    """FY-USR-003"""
    token = link_token(_create(owner)["set_password_url"])
    r = make_client().post("/api/auth/password-link", json={"token": token, "password": "carol-carol-carol"})
    assert r.status_code == 422
    # The link is still usable after a refused password.
    assert make_client().post("/api/auth/password-link/check", json={"token": token}).status_code == 200


def test_fy_usr_004_expired_link(owner):
    """FY-USR-004"""
    token = link_token(_create(owner)["set_password_url"])
    db = next(get_db())
    db.get(PasswordLink, token_hash(token)).expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert make_client().post("/api/auth/password-link/check", json={"token": token}).status_code == 404


def test_fy_usr_005_reset_link_replaces_the_old_one_and_ends_sessions(owner):
    """FY-USR-005"""
    first = link_token(_create(owner)["set_password_url"])
    make_client().post("/api/auth/password-link", json={"token": first, "password": "maple-signal-9034"})
    carol = sign_in(owner, "carol", "maple-signal-9034")
    uid = carol.get("/api/auth/me").json()["user"]["id"]
    r1 = link_token(owner.post(f"/api/users/{uid}/password-link").json()["set_password_url"])
    r2 = link_token(owner.post(f"/api/users/{uid}/password-link").json()["set_password_url"])
    c = make_client()
    assert c.post("/api/auth/password-link/check", json={"token": r1}).status_code == 404
    assert c.post("/api/auth/password-link", json={"token": r2, "password": "river-stone-2210"}).status_code == 200
    assert carol.get("/api/auth/me").status_code == 401
    sign_in(owner, "carol", "river-stone-2210")


def test_fy_usr_006_link_url_uses_public_url(owner, monkeypatch):
    """FY-USR-006"""
    from forgeyard.config import get_settings
    monkeypatch.setenv("PUBLIC_URL", "https://forge.lan/")
    get_settings.cache_clear()
    body = _create(owner)
    assert body["set_password_url"].startswith("https://forge.lan/set-password#token=")


def test_fy_usr_007_usernames(owner):
    """FY-USR-007"""
    assert owner.post("/api/users", json={"username": "Bad Name"}).status_code == 422
    assert owner.post("/api/users", json={"username": "OWNER"}).status_code == 409


def test_fy_usr_008_bad_token(client):
    """FY-USR-008"""
    assert client.post("/api/auth/password-link/check", json={"token": "nope"}).status_code == 404


def _audit(action):
    db = next(get_db())
    try:
        return [(e.actor_name, e.target) for e in db.scalars(select(AuditEvent).where(AuditEvent.action == action))]
    finally:
        db.close()


def test_fy_usr_009_only_the_owner_gets_a_set_password_link_for_the_owner(owner):
    """FY-USR-009 (1.6.5): another admin asking for the owner's set-password link gets 409 owner_protected; no link
    is made, the owner's session and password stay. The owner can still get one for themselves, and the other admin
    still gets one for anyone else."""
    add_user(owner, "eve", role="admin")
    eve = sign_in(owner, "eve", "quiet-meadow-4821")
    me = owner.get("/api/auth/me").json()["user"]
    r = eve.post(f"/api/users/{me['id']}/password-link")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "owner_protected"
    db = next(get_db())
    try:
        assert db.scalars(select(PasswordLink).where(PasswordLink.user_id == me["id"])).all() == []
    finally:
        db.close()
    assert ("eve", "owner") not in _audit("user.password_link_issued")
    assert owner.get("/api/auth/me").status_code == 200
    sign_in(owner, *OWNER)
    assert owner.post(f"/api/users/{me['id']}/password-link").status_code == 200
    carol = _create(owner)["user"]
    assert eve.post(f"/api/users/{carol['id']}/password-link").status_code == 200


def test_fy_usr_010_cli_password_link_is_the_owners_way_back_in(owner, capsys):
    """FY-USR-010 (1.6.5): `forgeyard users password-link NAME` on the server host prints a one-time set-password link
    (audited as user.password_link_issued with the actor `cli`); setting a password with it ends the account's
    sessions, and the owner signs in with the new password. An unknown name exits 2 and makes no link."""
    from forgeyard import cli

    assert cli.main(["users", "password-link", "nobody"]) == 2
    assert _audit("user.password_link_issued") == []
    capsys.readouterr()
    assert cli.main(["users", "password-link", "OWNER"]) == 0
    out = capsys.readouterr()
    url = re.search(r"https?://\S+/set-password#token=\S+", out.out + out.err).group(0)
    assert _audit("user.password_link_issued") == [("cli", "owner")]
    c = make_client()
    assert c.post("/api/auth/password-link", json={"token": link_token(url), "password": "copper-kettle-take-91"}
                  ).status_code == 200
    assert owner.get("/api/auth/me").status_code == 401
    sign_in(owner, OWNER[0], "copper-kettle-take-91")
    assert make_client().post("/api/auth/login", json={"username": OWNER[0], "password": OWNER[1]}).status_code == 401


def test_fy_usr_011_cli_password_link_refuses_a_missing_database(tmp_path, monkeypatch):
    """FY-USR-011 (1.6.5): pointed at a data directory without a database, it exits 2 and creates none."""
    from forgeyard import cli
    from forgeyard.config import get_settings
    from forgeyard.db import reset_engine

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.delenv("DATABASE_URL", raising=False)  # the SQLite database in DATA_DIR, also in a PostgreSQL run
    get_settings.cache_clear()
    reset_engine()
    assert cli.main(["users", "password-link", "owner"]) == 2
    assert not (tmp_path / "elsewhere" / "forgeyard.db").exists()
