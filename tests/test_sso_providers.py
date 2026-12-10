"""Identity providers by id (1.6.8, #336): every read path takes a provider id, the admin API adds, changes and
removes providers by id up to a limit (1 without an extension; `identity_provider_limit` raises it), and the sign-in
page lists every enabled provider. A server with one provider behaves as before.

Hooks are registered on the running app's registry, as in tests/test_identity_hooks.py."""

from __future__ import annotations

import httpx
import pytest

from forgeyard import extensions
from forgeyard.db import IdentityProvider, UserIdentity
from forgeyard.security import oidc
from tests.test_sso import CLIENT_ID, CLIENT_SECRET, ISSUER, FakeIdP, browser, code_of, finish, one

ISSUER_B = "https://login.example.test/tenant-b/v2.0"
CLIENT_B = "forgeyard-b"
SECRET_B = "second-idp-secret-made-by-the-test-81c2"


@pytest.fixture()
def two(monkeypatch):
    """Two providers' endpoints on one transport: A (the usual fake) and B (another issuer and client)."""
    a, b = FakeIdP(), FakeIdP(ISSUER_B, CLIENT_B, SECRET_B)

    def handler(request: httpx.Request) -> httpx.Response:
        return (b if str(request.url).startswith(ISSUER_B) else a).handler(request)

    monkeypatch.setattr(oidc, "transport", httpx.MockTransport(handler))
    return a, b


@pytest.fixture()
def limit(owner):
    """Register an identity_provider_limit hook answering `n` on the running app's registry."""
    def set_to(n):
        extensions.registry.reset()
        extensions.registry.identity_provider_limit(lambda db: n)
    yield set_to
    extensions.registry.reset()


def body(name="Keycloak", issuer=ISSUER, client_id=CLIENT_ID, secret=CLIENT_SECRET, **more):
    return {"name": name, "issuer": issuer, "client_id": client_id, "client_secret": secret,
            "new_accounts": "approve", **more}


def add(owner, **kw):
    r = owner.post("/api/identity-provider", json=body(**kw))
    assert r.status_code == 200, r.text
    return r.json()["provider"]


def start_at(c, provider_id=None, purpose="login"):
    payload = {"purpose": purpose} | ({"provider_id": provider_id} if provider_id is not None else {})
    return c.post("/api/auth/sso/start", json=payload)


# ------------------------------------------------------------------ the community limit
def test_fy_sso_032_without_an_extension_admins_keep_one_provider(owner, two):
    """FY-SSO-032: the admin API lists providers and says how many may be set up (1); a second one is refused with
    409 provider_limit and nothing is stored; adding the first through POST works like the PUT."""
    r = owner.get("/api/identity-provider").json()
    assert r["provider"] is None and r["providers"] == [] and r["max_providers"] == 1
    first = add(owner)
    r = owner.post("/api/identity-provider", json=body("Entra", ISSUER_B, CLIENT_B, SECRET_B))
    assert r.status_code == 409 and code_of(r) == "provider_limit" and r.json()["detail"]["max_providers"] == 1
    listed = owner.get("/api/identity-provider").json()
    assert [p["id"] for p in listed["providers"]] == [first["id"]] and listed["provider"]["id"] == first["id"]
    # The sign-in page: the one provider, under the old field and the new list; a start without an id uses it.
    state = browser(owner).get("/api/auth/state").json()
    assert state["sso"] == {"name": "Keycloak"} and state["sso_providers"] == [{"id": first["id"], "name": "Keycloak"}]
    assert start_at(browser(owner)).status_code == 200


# ------------------------------------------------------------------ several providers
def test_fy_sso_033_with_a_higher_limit_each_provider_signs_people_in_through_its_own_id(owner, client, two, limit):
    """FY-SSO-033: with the limit raised to 2, a second provider is added; the sign-in state lists both in order; a
    start without an id is refused (422 provider_required) once two are enabled; a start with B's id goes to B and the
    finished sign-in links the account to B."""
    a_idp, b_idp = two
    limit(2)
    a = add(owner)
    b = add(owner, name="Entra", issuer=ISSUER_B, client_id=CLIENT_B, secret=SECRET_B)
    assert owner.get("/api/identity-provider").json()["max_providers"] == 2
    state = browser(owner).get("/api/auth/state").json()
    assert state["sso_providers"] == [{"id": a["id"], "name": "Keycloak"}, {"id": b["id"], "name": "Entra"}]
    assert state["sso"] == {"name": "Keycloak"}
    c = browser(client)
    r = start_at(c)
    assert r.status_code == 422 and code_of(r) == "provider_required"
    url = start_at(c, b["id"]).json()["url"]
    assert url.startswith(ISSUER_B + "/")
    st, code = b_idp.authorize(url, "sub-bea")
    r = finish(c, st, code)
    assert r.status_code == 403 and code_of(r) == "pending_approval"  # approve mode: a new pending account
    ident = one(UserIdentity, subject="sub-bea")
    assert ident.provider_id == b["id"] and ident.issuer == ISSUER_B
    assert b_idp.token_calls and not a_idp.token_calls


def test_fy_sso_034_a_sign_in_finishes_at_the_provider_it_started_at(owner, client, two, limit):
    """FY-SSO-034: a sign-in started at B and finished after B was turned off is refused (sso_not_configured), even
    though A is still on; a start naming a turned-off or unknown provider answers 404."""
    _, b_idp = two
    limit(2)
    add(owner)
    b = add(owner, name="Entra", issuer=ISSUER_B, client_id=CLIENT_B, secret=SECRET_B)
    c = browser(client)
    st, code = b_idp.authorize(start_at(c, b["id"]).json()["url"], "sub-bea")
    r = owner.put(f"/api/identity-provider/{b['id']}",
                  json=body("Entra", ISSUER_B, CLIENT_B, None, enabled=False))
    assert r.status_code == 200, r.text
    r = finish(c, st, code)
    assert r.status_code == 400 and code_of(r) == "sso_not_configured"
    assert one(UserIdentity, subject="sub-bea") is None
    for pid in (b["id"], 999):
        r = start_at(browser(client), pid)
        assert r.status_code == 404 and code_of(r) == "sso_not_configured"
    # With B off, A is the only enabled provider again: a start without an id goes to A.
    assert start_at(browser(client)).json()["url"].startswith(ISSUER + "/")


def test_fy_sso_035_change_and_remove_by_id_touch_that_provider_only(owner, client, two, limit):
    """FY-SSO-035: PUT /{id} changes that provider and keeps its stored secret when none is sent; DELETE /{id} removes it
    with its links and leaves the other provider and its links; an unknown id answers 404."""
    a_idp, _ = two
    limit(2)
    a = add(owner)
    b = add(owner, name="Entra", issuer=ISSUER_B, client_id=CLIENT_B, secret=SECRET_B)
    c = browser(client)
    st, code = a_idp.authorize(start_at(c, a["id"]).json()["url"], "sub-al")
    finish(c, st, code)
    assert one(UserIdentity, subject="sub-al").provider_id == a["id"]
    r = owner.put(f"/api/identity-provider/{b['id']}", json=body("Entra ID", ISSUER_B, CLIENT_B, None))
    assert r.status_code == 200 and r.json()["provider"]["name"] == "Entra ID"
    assert r.json()["provider"]["has_client_secret"] is True
    assert one(IdentityProvider, id=a["id"]).name == "Keycloak"
    r = owner.delete(f"/api/identity-provider/{b['id']}")
    assert r.status_code == 200 and [p["id"] for p in r.json()["providers"]] == [a["id"]]
    assert one(UserIdentity, subject="sub-al") is not None
    for method in ("put", "delete"):
        kw = {"json": body()} if method == "put" else {}
        r = getattr(owner, method)("/api/identity-provider/999", **kw)
        assert r.status_code == 404 and code_of(r) == "not_found"
    # A limit lowered later removes nothing; it only refuses new providers.
    limit(1)
    add_b = owner.post("/api/identity-provider", json=body("Entra", ISSUER_B, CLIENT_B, SECRET_B))
    assert add_b.status_code == 409


@pytest.mark.parametrize("answer", [0, -3, True, "5", None, 2.5])
def test_fy_sso_036_a_limit_hook_that_answers_nonsense_or_raises_allows_one(owner, answer):
    """FY-SSO-036: an answer that is not a whole number above 1, or a hook that raises, leaves the limit at 1."""
    extensions.registry.reset()
    try:
        extensions.registry.identity_provider_limit(lambda db: answer)
        def broken(db):
            raise RuntimeError("an extension's bug")
        extensions.registry.identity_provider_limit(broken)
        assert extensions.registry.max_identity_providers(None) == 1
        assert owner.get("/api/identity-provider").json()["max_providers"] == 1
    finally:
        extensions.registry.reset()
