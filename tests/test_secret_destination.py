"""A stored secret belongs to the address it was entered for (1.6.5; FY-DEST-*): a provider's key, a notification
channel's secrets and the identity provider's client secret are dropped when a change moves their destination to
another origin, unless the same change sends them again; the answer lists what was dropped, and the next request
to the new address carries none of it. A new path on the same origin keeps them."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select, text

from forgeyard.config import get_settings
from forgeyard.db import AuditEvent, get_engine, new_session
from forgeyard.gateway import egress
from forgeyard.security import destination
from tests.cloud_helpers import CLOUD_KEY, FakeCloud, add_provider, cloud_key, model_id
from tests.gateway_helpers import api_client
from tests.notify_helpers import NTFY_TOKEN, FakeService, add_channel

SIGNING_SECRET = "hook-signing-SECRET-0123456789"
NEW_SIGNING_SECRET = "another-signing-SECRET-98765"


@pytest.fixture(autouse=True)
def private_ok(monkeypatch):
    """The stand-ins listen on 127.0.0.1 over http."""
    monkeypatch.setenv("PROVIDER_ALLOW_PRIVATE_HOSTS", "true")
    get_settings.cache_clear()
    egress.reset()
    yield
    egress.reset()


@pytest.fixture()
def clouds():
    a, b = FakeCloud("a"), FakeCloud("b", key=None)   # b answers anyone: what reaches it is what counts
    yield a, b
    a.close()
    b.close()


def audit_details(action: str) -> list[dict]:
    db = new_session()
    try:
        return [e.detail for e in db.scalars(select(AuditEvent).where(AuditEvent.action == action)
                                             .order_by(AuditEvent.id))]
    finally:
        db.close()


def code_of(r) -> str:
    return r.json()["detail"]["code"]


# ------------------------------------------------------------------ the rule
@pytest.mark.parametrize("before,after,moved", [
    ("https://api.example.com/v1", "https://api.example.com/v2", False),        # another path: same origin
    ("https://api.example.com/v1", "https://API.example.com./v1", False),       # same host, other spelling
    ("https://api.example.com/v1", "https://api.example.com:443/v1", False),    # the default port written out
    ("https://api.example.com/v1", "https://collector.example.net/v1", True),   # another host
    ("https://api.example.com/v1", "http://api.example.com/v1", True),          # another scheme
    ("https://api.example.com:8443/v1", "http://api.example.com:8443/v1", True),  # another scheme, the same port
    ("https://api.example.com/v1", "https://api.example.com:8443/v1", True),    # another port
    ("https://api.example.com/v1", "https://api.example.com:99999/v1", True),   # a port that is not one
])
def test_fy_dest_001_what_counts_as_another_destination(before, after, moved):
    """FY-DEST-001: another scheme, host or port is another destination; another path, the host's case or a trailing
    dot, or the default port written out is not."""
    assert destination.moved(before, after) is moved


# ------------------------------------------------------------------ providers
def test_fy_dest_002_a_provider_key_does_not_follow_a_new_base_url(owner, clouds):
    """FY-DEST-002: PATCH of a provider's base_url to another origin, without a key, drops the stored key: the answer
    says dropped_secrets ["api_key"], has_key is false, the database holds no key, provider.changed records the
    removal (never the key), and the next /v1 request reaches the new address without it."""
    a, b = clouds
    p = add_provider(owner, a)
    assert owner.post("/api/routes", json={"served_name": "cm", "api": "openai-chat", "targets": [
        {"kind": "provider", "provider_model_id": model_id(p, "gpt-mini")}]}).status_code == 201
    r = owner.patch(f"/api/providers/{p['id']}", json={"base_url": b.base_url})
    assert r.status_code == 200, r.text
    assert r.json()["dropped_secrets"] == ["api_key"]
    assert r.json()["provider"]["has_key"] is False and r.json()["provider"]["key_hint"] is None
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT api_key FROM providers")).scalar() is None
    last = audit_details("provider.changed")[-1]
    assert last["changes"]["api_key"] == "removed: new address" and CLOUD_KEY not in json.dumps(last)
    on = api_client(owner, cloud_key(owner, "on", "on"))
    assert on.post("/v1/chat/completions", json={"model": "cm", "messages": [{"role": "user", "content": "hi"}]}
                   ).status_code == 200
    sent = b.posts("/chat/completions")
    assert len(sent) == 1 and not a.posts("/chat/completions")
    assert CLOUD_KEY not in json.dumps(sent[0]["headers"])
    assert "authorization" not in {k.lower() for k in sent[0]["headers"]}


def test_fy_dest_003_a_provider_key_stays_when_sent_again_or_on_the_same_origin(owner, clouds):
    """FY-DEST-003: a new path on the same origin keeps the key (dropped_secrets []); a new origin with a key in the
    same PATCH stores that key; other changes (name, timeout) keep the key."""
    a, b = clouds
    p = add_provider(owner, a)
    r = owner.patch(f"/api/providers/{p['id']}", json={"base_url": a.base_url + "/"})
    assert r.json()["dropped_secrets"] == [] and r.json()["provider"]["has_key"] is True
    r = owner.patch(f"/api/providers/{p['id']}", json={"base_url": a.base_url.replace("/v1", "/v2")})
    assert r.json()["dropped_secrets"] == [] and r.json()["provider"]["has_key"] is True
    r = owner.patch(f"/api/providers/{p['id']}", json={"timeout_s": 30, "name": "renamed"})
    assert r.json()["dropped_secrets"] == [] and r.json()["provider"]["has_key"] is True
    r = owner.patch(f"/api/providers/{p['id']}", json={"base_url": b.base_url, "api_key": "sk-for-b-0000000099"})
    assert r.json()["dropped_secrets"] == [] and r.json()["provider"]["key_hint"] == "…0099"
    assert audit_details("provider.changed")[-1]["changes"]["api_key"] == "replaced"


# ------------------------------------------------------------------ notification channels
@pytest.fixture()
def services():
    a, b = FakeService("webhook"), FakeService("webhook")
    yield a, b
    a.close()
    b.close()


def hook(owner, s) -> dict:
    return add_channel(owner, "webhook", name="hook", config={"url": f"{s.base}/hooks/forgeyard"},
                       secret={"signing_secret": SIGNING_SECRET, "headers": {"X-Token": "header-SECRET-value"}})


def test_fy_dest_004_a_webhook_moved_needs_its_signing_secret_again(owner, services):
    """FY-DEST-004: a webhook's URL moved to another origin without the signing secret is refused (422
    secret_needed_for_new_address, field signing_secret) and nothing changes; with a new signing secret it is saved,
    the stored header values are dropped (dropped_secrets ["headers"]), and the test message reaches the new address
    signed with the new secret and without the old headers."""
    a, b = services
    ch = hook(owner, a)
    r = owner.patch(f"/api/notify/channels/{ch['id']}", json={"config": {"url": f"{b.base}/hooks/forgeyard"}})
    assert r.status_code == 422 and code_of(r) == "secret_needed_for_new_address"
    assert r.json()["detail"]["field"] == "signing_secret" and SIGNING_SECRET not in r.text
    got = owner.get("/api/notify/channels").json()["channels"][0]
    assert got["config"]["url"].startswith(a.base) and got["secret_hints"] == {"signing_secret": "set", "headers": "set"}
    r = owner.patch(f"/api/notify/channels/{ch['id']}", json={"config": {"url": f"{b.base}/hooks/forgeyard"},
                                                              "secret": {"signing_secret": NEW_SIGNING_SECRET}})
    assert r.status_code == 200, r.text
    assert r.json()["dropped_secrets"] == ["headers"]
    assert r.json()["channel"]["secret_hints"] == {"signing_secret": "set"}
    assert audit_details("notify.channel_changed")[-1]["changes"]["secrets_dropped_for_new_address"] == ["headers"]
    t = owner.post(f"/api/notify/channels/{ch['id']}/test")
    assert t.status_code == 200 and t.json()["ok"] is True, t.text
    assert not a.seen and len(b.seen) == 1
    seen = json.dumps(b.seen[0]["headers"])
    assert "header-SECRET-value" not in seen and "X-Token" not in seen


def test_fy_dest_005_a_token_does_not_follow_a_new_ntfy_server(owner):
    """FY-DEST-005: an ntfy channel whose server moves to another origin without its token is saved with the token
    dropped (dropped_secrets ["token"]); the test message reaches the new server without it. A new path on the same
    server keeps it."""
    a, b = FakeService("ntfy"), FakeService("ntfy")
    try:
        ch = add_channel(owner, "ntfy", name="phone", config={"server": a.base, "topic": "fy-alerts"},
                         secret={"token": NTFY_TOKEN})
        r = owner.patch(f"/api/notify/channels/{ch['id']}", json={"config": {"server": a.base + "/ntfy",
                                                                             "topic": "fy-alerts"}})
        assert r.json()["dropped_secrets"] == [] and set(r.json()["channel"]["secret_hints"]) == {"token"}
        r = owner.patch(f"/api/notify/channels/{ch['id']}", json={"config": {"server": b.base, "topic": "fy-alerts"}})
        assert r.status_code == 200, r.text
        assert r.json()["dropped_secrets"] == ["token"] and r.json()["channel"]["secret_hints"] == {}
        assert owner.post(f"/api/notify/channels/{ch['id']}/test").json()["ok"] is True
        assert not a.seen and len(b.seen) == 1 and NTFY_TOKEN not in json.dumps(b.seen[0]["headers"])
    finally:
        a.close()
        b.close()


def test_fy_dest_006_an_smtp_password_does_not_follow_a_new_mail_server(owner):
    """FY-DEST-006: an e-mail channel with a username: another host, port or encryption without the password is
    refused (422 secret_needed_for_new_address, field password); other changes (recipients) keep it; with the
    password sent again the move is saved."""
    body = {"config": {"host": "mail.example.com", "port": 587, "security": "starttls", "username": "alerts",
                       "sender": "alerts@example.com", "to": ["ops@example.com"]},
            "secret": {"password": "mail-password-SECRET-42"}}
    ch = add_channel(owner, "email", name="mail", **body)
    cfg = dict(body["config"])
    for change in ({"host": "relay.example.net"}, {"port": 2525}, {"security": "tls"}):
        r = owner.patch(f"/api/notify/channels/{ch['id']}", json={"config": {**cfg, **change}})
        assert r.status_code == 422 and code_of(r) == "secret_needed_for_new_address", (change, r.text)
        assert r.json()["detail"]["field"] == "password"
    r = owner.patch(f"/api/notify/channels/{ch['id']}", json={"config": {**cfg, "to": ["oncall@example.com"]}})
    assert r.status_code == 200 and r.json()["dropped_secrets"] == [] and r.json()["channel"]["secret_hints"] == {
        "password": "set"}
    r = owner.patch(f"/api/notify/channels/{ch['id']}", json={"config": {**cfg, "host": "relay.example.net"},
                                                              "secret": {"password": "the-new-relay-password"}})
    assert r.status_code == 200 and r.json()["dropped_secrets"] == [], r.text
    assert r.json()["channel"]["config"]["host"] == "relay.example.net"


# ------------------------------------------------------------------ the identity provider
def test_fy_dest_007_the_client_secret_does_not_follow_a_new_issuer(owner):
    """FY-DEST-007: PUT of the identity provider with an issuer on another origin and no client_secret drops the
    stored one (dropped_secrets ["client_secret"], has_client_secret false, idp.changed says so); another realm on the
    same origin keeps it; a new issuer with the secret sent again keeps the new one."""
    base = {"name": "Keycloak", "client_id": "forgeyard-console", "enabled": False}

    def put(**kw):
        r = owner.put("/api/identity-provider", json={**base, **kw})
        assert r.status_code == 200, r.text
        return r.json()

    put(issuer="https://idp.example.test/realms/forge", client_secret="idp-client-secret-0123")
    out = put(issuer="https://idp.example.test/realms/other")
    assert out["dropped_secrets"] == [] and out["provider"]["has_client_secret"] is True
    out = put(issuer="https://login.example.net/realms/other")
    assert out["dropped_secrets"] == ["client_secret"] and out["provider"]["has_client_secret"] is False
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT client_secret FROM identity_providers")).scalar() is None
    assert audit_details("idp.changed")[-1]["client_secret"] == "removed: new address"
    out = put(issuer="https://idp.example.test/realms/forge", client_secret="idp-client-secret-4567")
    assert out["dropped_secrets"] == [] and out["provider"]["has_client_secret"] is True
