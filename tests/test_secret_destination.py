"""A stored secret belongs to the address it was entered for (1.4.6; FY-DEST-*): a provider's key is dropped when a
change moves its base URL to another origin, unless the same change sends it again; the answer lists what was
dropped, and the next request to the new address carries none of it. A new path on the same origin keeps it."""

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
