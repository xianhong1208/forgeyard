"""One join token's state, for Add a machine's live step (#685): GET /api/machines/join-tokens/{id} (FY-MCH-067..070)."""

from datetime import datetime, timedelta, timezone

import pytest

from forgeyard.db import JoinToken, get_db, utcnow
from forgeyard.security.sessions import token_hash
from tests.conftest import add_user, make_client, sign_in
from tests.machines_helpers import join, new_token


def _instant(value: str) -> datetime:
    """SQLite gives the time back without its zone: both are UTC."""
    v = datetime.fromisoformat(value)
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def _status(client, token_id: str):
    return client.get(f"/api/machines/join-tokens/{token_id}")


def test_fy_mch_067_unused_token_says_unused_without_a_machine(owner):
    """FY-MCH-067: a fresh token is unused; the answer never carries the token or its hash."""
    t = new_token(owner)
    r = _status(owner, t["id"])
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == t["id"] and body["state"] == "unused"
    assert body["used_at"] is None and body["machine"] is None
    assert body["created_by"] == "owner" and _instant(body["expires_at"]) == _instant(t["expires_at"])
    assert t["token"] not in r.text and token_hash(t["token"]) not in r.text


def test_fy_mch_068_used_token_names_the_machine_it_admitted(owner):
    """FY-MCH-068: once a machine joins with it, the token says so and names that machine; a second token used by
    another machine names that one."""
    first, second = new_token(owner), new_token(owner)
    a = join(owner, first["token"], "box-a").json()
    assert _status(owner, second["id"]).json()["state"] == "unused"
    b = join(owner, second["token"], "box-b").json()
    one, two = _status(owner, first["id"]).json(), _status(owner, second["id"]).json()
    assert one["state"] == "used" and one["machine"] == {"id": a["node_id"], "name": "box-a"} and one["used_at"]
    assert two["state"] == "used" and two["machine"] == {"id": b["node_id"], "name": "box-b"}


def test_fy_mch_069_expired_and_cancelled_tokens(owner):
    """FY-MCH-069: past its 15 minutes an unused token is expired; a cancelled one is cancelled, without a machine;
    an unknown id is 404."""
    old, gone = new_token(owner), new_token(owner)
    db = next(get_db())
    row = db.get(JoinToken, token_hash(old["token"]))
    row.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert _status(owner, old["id"]).json()["state"] == "expired"
    assert owner.delete(f"/api/machines/join-tokens/{gone['id']}").status_code == 200
    body = _status(owner, gone["id"]).json()
    assert body["state"] == "cancelled" and body["machine"] is None
    r = _status(owner, "no-such-token")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"


@pytest.mark.parametrize("role", ["operator", "user"])
def test_fy_mch_070_only_admins_read_a_token_like_the_other_join_token_routes(owner, role):
    """FY-MCH-070: as with listing and cancelling join tokens, an operator or user is refused (403) another person's
    token, and so is a visitor who is not signed in (401). Another admin reads it, as they may cancel it."""
    t = new_token(owner)
    add_user(owner, "bob", role=role)
    bob = sign_in(owner, "bob", "quiet-meadow-4821")
    r = _status(bob, t["id"])
    assert r.status_code == 403
    assert t["id"] not in r.text
    assert _status(make_client(), t["id"]).status_code == 401
    add_user(owner, "ann", role="admin")
    ann = sign_in(owner, "ann", "quiet-meadow-4821")
    assert _status(ann, t["id"]).json()["state"] == "unused"
