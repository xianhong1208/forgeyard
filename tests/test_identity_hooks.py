"""The identity hooks of the extension interface (1.6.8, #336; forgeyard/extensions.py): `sso_resolve` links a first
single sign-on to an existing account, `sso_signed_in` runs after each single sign-on in a savepoint of its own,
`login_check` refuses password sign-in, the two-factor step and self-registration, `user_lock` keeps a managed
account's e-mail and the account itself out of the users API, and `forgeyard.accounts.set_status` disables an account
as the users API does. Without an extension every path answers as before, with `managed_by: null` (FY-IDH-*).

The hooks are registered on the real app's registry, after the app is made (making an app loads the installed
extensions and empties the registry first)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from forgeyard import accounts, extensions
from forgeyard.config import get_settings
from forgeyard.db import Session, User, UserIdentity, new_session
from tests.conftest import OWNER, add_user, sign_in
from tests.test_extensions import no_extension  # noqa: F401  (the fixture)
from tests.test_mfa import clock, code, enrol  # noqa: F401  (the fixture)
from tests.test_sso import audit, code_of, configure, idp, one, sso_sign_in  # noqa: F401  (the fixture)

PASSWORD = "quiet-meadow-4821"
TRIES = get_settings().login_free_failures + 2  # past the free failures: a counted try would get 429


@pytest.fixture()
def hooks(owner):
    """The registry of the running app, emptied, for the test to register its hooks on."""
    extensions.registry.reset()
    yield extensions.registry
    extensions.registry.reset()


def browser(app_client) -> TestClient:
    c = TestClient(app_client.app, base_url="http://localhost")
    c.headers["X-Forgeyard"] = "1"
    return c


def login(app_client, username, password=PASSWORD):
    return browser(app_client).post("/api/auth/login", json={"username": username, "password": password})


def user_id(name: str) -> int:
    return one(User, username=name).id


def set_status_in_db(name: str, status: str) -> None:
    db = new_session()
    try:
        db.scalars(select(User).where(User.username == name)).one().status = status
        db.commit()
    finally:
        db.close()


def live_sessions(name: str) -> int:
    db = new_session()
    try:
        uid = db.scalars(select(User.id).where(User.username == name)).one()
        return len(db.scalars(select(Session).where(Session.user_id == uid, Session.revoked_at.is_(None))).all())
    finally:
        db.close()


def registration_on(monkeypatch):
    monkeypatch.setenv("REGISTRATION", "approval")
    get_settings.cache_clear()


# ------------------------------------------------------------------ without an extension
def test_fy_idh_001_without_an_extension_sign_in_answers_as_before(no_extension, owner, idp, clock,  # noqa: F811
                                                                    monkeypatch):
    """FY-IDH-001: with no extension, a first single sign-on makes a new account (`-2` beside an existing name), a
    password sign-in, the two-factor step and a registration answer as before, and nothing is audited as refused or
    linked by an extension."""
    add_user(owner, "dora")
    configure(owner, new_accounts="automatic", allowed_domains=["example.com"])
    _, r = sso_sign_in(owner, idp, "sub-dora", email="dora@example.com", preferred_username="dora")
    assert r.status_code == 200 and r.json()["user"]["username"] == "dora-2"
    assert r.json()["user"]["managed_by"] is None
    r = login(owner, "dora")
    assert r.status_code == 200 and r.json()["user"]["managed_by"] is None
    assert login(owner, "dora", "wrong-password-1").status_code == 401
    b = sign_in(owner, "dora", PASSWORD)
    key, r = enrol(b, clock, password=PASSWORD)
    assert r.status_code == 200, r.text
    clock[0] += 30  # the next code (one is taken once)
    r = login(owner, "dora")
    assert r.json()["mfa_required"] is True
    r = browser(owner).post("/api/auth/mfa", json={"challenge": r.json()["challenge"], "code": code(key, clock[0])})
    assert r.status_code == 200 and r.json()["user"]["username"] == "dora"
    registration_on(monkeypatch)
    r = browser(owner).post("/api/auth/register", json={"username": "erin", "password": PASSWORD})
    assert r.status_code == 200 and r.json() == {"status": "pending"}
    assert audit("auth.login_refused") == [] and audit("user.sso_linked") == []


def test_fy_idh_002_without_an_extension_the_users_api_answers_as_before(no_extension, owner):  # noqa: F811
    """FY-IDH-002: with no extension, an admin changes an e-mail, role and status and deletes an account; disabling
    ends the account's sessions; the owner cannot be disabled (409 owner_protected, by another admin or itself) and
    an admin cannot disable itself (409 self_protected); every user's managed_by is None."""
    add_user(owner, "dora")
    add_user(owner, "ada", role="admin")
    sign_in(owner, "dora", PASSWORD)
    ada = sign_in(owner, "ada", PASSWORD)
    dora = user_id("dora")
    r = owner.patch(f"/api/users/{dora}", json={"email": "d@example.com", "pool_operator": True})
    assert r.status_code == 200 and r.json()["user"]["email"] == "d@example.com"
    assert r.json()["user"]["pool_operator"] is True and r.json()["user"]["managed_by"] is None
    assert live_sessions("dora") == 1
    r = owner.patch(f"/api/users/{dora}", json={"status": "disabled"})
    assert r.status_code == 200 and r.json()["user"]["status"] == "disabled" and live_sessions("dora") == 0
    assert audit("user.updated")[-1][2] == {"status": ["active", "disabled"], "sessions_ended": 1}
    owner_id = user_id(OWNER[0])
    for c in (ada, owner):
        r = c.patch(f"/api/users/{owner_id}", json={"status": "disabled"})
        assert r.status_code == 409 and code_of(r) == "owner_protected"
    r = ada.patch(f"/api/users/{user_id('ada')}", json={"status": "disabled"})
    assert r.status_code == 409 and code_of(r) == "self_protected"
    assert {u["username"]: u["managed_by"] for u in owner.get("/api/users").json()["users"]} == {
        OWNER[0]: None, "ada": None, "dora": None}
    assert owner.get("/api/auth/me").json()["user"]["managed_by"] is None
    assert owner.delete(f"/api/users/{dora}").status_code == 200 and one(User, username="dora") is None


# ------------------------------------------------------------------ sso_resolve
def test_fy_idh_003_sso_resolve_links_a_first_sign_in_to_the_existing_account(owner, idp, hooks):  # noqa: F811
    """FY-IDH-003: an account a resolver names gets the provider account linked (a UserIdentity row, audited
    user.sso_linked via extension) and is signed in, with no `-2` account, even where a new account would wait for
    approval; the provider's role mapping applies; the next sign-in finds the link and asks no resolver."""
    add_user(owner, "dora")
    configure(owner, role_claim="groups", role_mapping={"ops": "operator"})  # new accounts: approve
    asked = []

    def by_email(db, provider, claims):
        asked.append((provider.name, claims["sub"]))
        return db.scalars(select(User).where(User.username == claims["email"].split("@")[0])).first()

    hooks.sso_resolve(by_email)
    b, r = sso_sign_in(owner, idp, "sub-dora", email="dora@example.com", preferred_username="dora", groups=["ops"])
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == "dora" and r.json()["user"]["pool_operator"] is True
    assert b.get("/api/auth/state").json()["session"]["auth_method"] == "sso"
    assert one(User, username="dora-2") is None
    ident = one(UserIdentity, subject="sub-dora")
    assert ident.user_id == user_id("dora") and ident.email == "dora@example.com" and ident.last_login_at is not None
    assert audit("user.sso_linked") == [("dora", "dora", {"provider": "Keycloak", "via": "extension"})]
    assert asked == [("Keycloak", "sub-dora")]
    _, r = sso_sign_in(owner, idp, "sub-dora", email="dora@example.com")
    assert r.status_code == 200 and r.json()["user"]["username"] == "dora" and len(asked) == 1


def test_fy_idh_004_a_resolved_account_that_is_disabled_or_pending_is_refused(owner, idp, hooks):  # noqa: F811
    """FY-IDH-004: a resolved account that is disabled gets 403 account_disabled, a pending one 403 pending_approval,
    as a linked account would; no session starts and the link is not kept."""
    add_user(owner, "dora")
    add_user(owner, "pat")
    set_status_in_db("dora", "disabled")
    set_status_in_db("pat", "pending")
    configure(owner, new_accounts="automatic", allowed_domains=["example.com"])
    hooks.sso_resolve(lambda db, p, claims: db.scalars(select(User).where(
        User.username == claims["email"].split("@")[0])).first())
    b, r = sso_sign_in(owner, idp, "sub-dora", email="dora@example.com")
    assert r.status_code == 403 and code_of(r) == "account_disabled"
    assert b.get("/api/auth/state").json()["user"] is None
    b, r = sso_sign_in(owner, idp, "sub-pat", email="pat@example.com")
    assert r.status_code == 403 and code_of(r) == "pending_approval"
    assert b.get("/api/auth/state").json()["user"] is None
    assert one(UserIdentity, subject="sub-dora") is None and one(UserIdentity, subject="sub-pat") is None
    assert [d["reason"] for _, _, d in audit("auth.sso_login_failed")] == ["account_disabled", "pending_approval"]


def test_fy_idh_005_a_resolver_that_raises_or_answers_no_user_row_makes_a_new_account(owner, idp, hooks):  # noqa: F811
    """FY-IDH-005: a resolver that raises, or answers anything but a user row of the sign-in's own session (a row
    from another session, an unsaved User), is ignored: a new account is made, as without an extension."""
    add_user(owner, "dora")
    configure(owner, new_accounts="automatic", allowed_domains=["example.com"])

    def boom(db, provider, claims):
        raise RuntimeError("directory down")

    hooks.sso_resolve(boom)
    _, r = sso_sign_in(owner, idp, "sub-1", email="dora@example.com", preferred_username="dora")
    assert r.status_code == 200 and r.json()["user"]["username"] == "dora-2"

    other = new_session()
    detached = other.scalars(select(User).where(User.username == "dora")).one()
    other.close()
    for answer, sub, made in ((detached, "sub-2", "dora-3"), (User(username="dora"), "sub-3", "dora-4"),
                              ("dora", "sub-4", "dora-5")):
        hooks.reset()
        hooks.sso_resolve(lambda db, p, claims, answer=answer: answer)
        _, r = sso_sign_in(owner, idp, sub, email="dora@example.com", preferred_username="dora")
        assert r.status_code == 200 and r.json()["user"]["username"] == made
    assert audit("user.sso_linked") == []
    assert one(UserIdentity, user_id=user_id("dora")) is None


def test_fy_idh_013_a_resolver_may_answer_an_account_it_made_in_the_session(owner, idp, hooks):  # noqa: F811
    """FY-IDH-013: a resolver that adds a new User to the sign-in's session (a directory's account made on first
    use) gets the provider account linked to it and signed in, with no account of the community's own."""
    configure(owner)  # new accounts: approve

    def make(db, provider, claims):
        user = User(username="from-directory", email=claims["email"], role="user", status="active")
        db.add(user)
        return user

    hooks.sso_resolve(make)
    _, r = sso_sign_in(owner, idp, "sub-new", email="new@example.com", preferred_username="newbie")
    assert r.status_code == 200 and r.json()["user"]["username"] == "from-directory"
    assert one(UserIdentity, subject="sub-new").user_id == user_id("from-directory")
    assert one(User, username="newbie") is None


# ------------------------------------------------------------------ sso_signed_in
def test_fy_idh_006_sso_signed_in_hooks_run_and_one_that_raises_loses_its_writes(owner, idp, hooks):  # noqa: F811
    """FY-IDH-006: each sso_signed_in hook gets the user, the provider and the claims after the session is made, and
    its writes are kept; a hook that raises has its writes rolled back while the sign-in (and the other hooks'
    writes) succeed."""
    configure(owner, new_accounts="automatic", allowed_domains=["example.com"])
    seen = []

    def sync(db, user, provider, claims):
        seen.append((user.username, provider.name, claims["groups"], live_sessions_in(db, user)))
        user.email = "synced@example.com"

    def broken(db, user, provider, claims):
        user.role = "admin"
        db.flush()
        raise RuntimeError("group sync failed")

    hooks.sso_signed_in(broken)
    hooks.sso_signed_in(sync)
    b, r = sso_sign_in(owner, idp, "sub-gil", email="gil@example.com", groups=["ops"])
    assert r.status_code == 200, r.text
    assert seen == [("gil", "Keycloak", ["ops"], 1)]
    gil = one(User, username="gil")
    assert gil.email == "synced@example.com" and gil.role == "user"
    assert b.get("/api/auth/state").json()["user"]["username"] == "gil"


def live_sessions_in(db, user) -> int:
    return len(db.scalars(select(Session).where(Session.user_id == user.id)).all())


# ------------------------------------------------------------------ login_check
def refuse(method: str, username: str | None = None):
    asked = []

    def check(db, user, m):
        asked.append((m, user.username if user else None))
        if m == method and (username is None or (user is not None and user.username == username)):
            return "sso_only", "Sign in with Okta."
        return None

    return check, asked


def test_fy_idh_007_login_check_refuses_a_password_sign_in_without_counting_a_failure(owner, hooks):
    """FY-IDH-007: a refused password sign-in answers 403 with the check's code, past the free failures too (it is
    not counted: never 429), starts no session and is audited auth.login_refused; a wrong password is 401 before
    the check is asked; other accounts sign in."""
    add_user(owner, "dora")
    check, asked = refuse("password", "dora")
    hooks.login_check(check)
    assert login(owner, "dora", "wrong-password-1").status_code == 401 and asked == []
    for _ in range(TRIES):
        r = login(owner, "dora")
        assert r.status_code == 403 and code_of(r) == "sso_only"
        assert r.json()["detail"]["message"] == "Sign in with Okta."
    assert live_sessions("dora") == 0
    assert asked == [("password", "dora")] * TRIES
    assert audit("auth.login_refused")[0] == ("dora", None, {"method": "password", "code": "sso_only"})
    assert login(owner, OWNER[0], OWNER[1]).status_code == 200


def test_fy_idh_008_login_check_refuses_the_two_factor_step(owner, hooks, clock):  # noqa: F811
    """FY-IDH-008: a check refusing method "code" answers the right code with 403 and its code, past the free
    failures too, ends the challenge and starts no session."""
    add_user(owner, "dora")
    key, r = enrol(sign_in(owner, "dora", PASSWORD), clock, password=PASSWORD)
    assert r.status_code == 200, r.text
    clock[0] += 30
    check, asked = refuse("code")
    hooks.login_check(check)
    before = live_sessions("dora")
    for _ in range(TRIES):
        challenge = login(owner, "dora").json()["challenge"]
        r = browser(owner).post("/api/auth/mfa", json={"challenge": challenge, "code": code(key, clock[0])})
        assert r.status_code == 403 and code_of(r) == "sso_only"
    r = browser(owner).post("/api/auth/mfa", json={"challenge": challenge, "code": code(key, clock[0])})
    assert r.status_code == 400 and code_of(r) == "mfa_challenge_expired"
    assert live_sessions("dora") == before
    assert asked[:2] == [("password", "dora"), ("code", "dora")]
    assert audit("auth.login_refused")[0] == ("dora", None, {"method": "code", "code": "sso_only"})


def test_fy_idh_009_login_check_refuses_registration(owner, hooks, monkeypatch):
    """FY-IDH-009: a check refusing method "register" (asked with no user) answers 403 with its code, past the free
    failures too, and makes no account."""
    registration_on(monkeypatch)
    check, asked = refuse("register")
    hooks.login_check(check)
    for _ in range(TRIES):
        r = browser(owner).post("/api/auth/register", json={"username": "erin", "password": PASSWORD})
        assert r.status_code == 403 and code_of(r) == "sso_only"
    assert one(User, username="erin") is None
    assert asked == [("register", None)] * TRIES
    assert audit("auth.login_refused")[0] == ("erin", None, {"method": "register", "code": "sso_only"})


def test_fy_idh_014_auth_state_says_registration_is_off_when_a_check_refuses_it(owner, hooks, monkeypatch):
    """FY-IDH-014: with self-registration on, the sign-in page's state says "off" while a login check refuses
    method "register" (so the page offers no form that is always refused), and "approval" again without one;
    a check refusing only password sign-in leaves it "approval"."""
    registration_on(monkeypatch)
    state = lambda: browser(owner).get("/api/auth/state").json()["registration"]  # noqa: E731
    assert state() == "approval"
    password_only, _ = refuse("password")
    hooks.login_check(password_only)
    assert state() == "approval"
    check, asked = refuse("register")
    hooks.login_check(check)
    assert state() == "off"
    assert ("register", None) in asked


def test_fy_idh_010_a_login_check_that_raises_allows(owner, hooks, clock, monkeypatch):  # noqa: F811
    """FY-IDH-010: a check that raises allows the password sign-in, the two-factor step and the registration."""
    add_user(owner, "dora")
    key, _ = enrol(sign_in(owner, "dora", PASSWORD), clock, password=PASSWORD)
    clock[0] += 30

    def boom(db, user, method):
        raise RuntimeError("licence server down")

    hooks.login_check(boom)
    challenge = login(owner, "dora").json()["challenge"]
    r = browser(owner).post("/api/auth/mfa", json={"challenge": challenge, "code": code(key, clock[0])})
    assert r.status_code == 200 and r.json()["user"]["username"] == "dora"
    assert login(owner, OWNER[0], OWNER[1]).status_code == 200
    registration_on(monkeypatch)
    r = browser(owner).post("/api/auth/register", json={"username": "erin", "password": PASSWORD})
    assert r.status_code == 200 and one(User, username="erin").status == "pending"


# ------------------------------------------------------------------ user_lock
def test_fy_idh_011_a_managed_account_keeps_its_email_and_cannot_be_deleted_here(owner, hooks):
    """FY-IDH-011: for an account a user_lock names a source for, changing the e-mail and deleting answer 409
    managed_by_directory naming the source; the same e-mail, a role and a status change are allowed; every user
    shows managed_by. A lock that raises counts as not managed."""
    add_user(owner, "dora")
    add_user(owner, "free")
    hooks.user_lock(lambda db, user: "Okta directory" if user.username == "dora" else None)
    dora = user_id("dora")
    r = owner.patch(f"/api/users/{dora}", json={"email": "new@example.com"})
    assert r.status_code == 409 and code_of(r) == "managed_by_directory"
    assert r.json()["detail"]["managed_by"] == "Okta directory" and "Okta directory" in r.json()["detail"]["message"]
    r = owner.delete(f"/api/users/{dora}")
    assert r.status_code == 409 and code_of(r) == "managed_by_directory" and one(User, username="dora") is not None
    r = owner.patch(f"/api/users/{dora}", json={"email": "", "pool_operator": True, "status": "disabled"})
    assert r.status_code == 200 and r.json()["user"]["managed_by"] == "Okta directory"
    assert r.json()["user"]["pool_operator"] is True and r.json()["user"]["status"] == "disabled"
    assert {u["username"]: u["managed_by"] for u in owner.get("/api/users").json()["users"]} == {
        OWNER[0]: None, "dora": "Okta directory", "free": None}
    free = user_id("free")
    assert owner.patch(f"/api/users/{free}", json={"email": "f@example.com"}).status_code == 200

    def boom(db, user):
        raise RuntimeError("directory down")

    hooks.reset()
    hooks.user_lock(boom)
    assert owner.get("/api/auth/me").json()["user"]["managed_by"] is None
    assert owner.patch(f"/api/users/{dora}", json={"email": "d@example.com"}).status_code == 200
    assert owner.delete(f"/api/users/{dora}").status_code == 200


# ------------------------------------------------------------------ accounts.set_status
def test_fy_idh_012_set_status_disables_ends_sessions_and_refuses_the_owner(owner):
    """FY-IDH-012: accounts.set_status (what a directory sync calls) disables an account and ends its sessions,
    answers {} when nothing changes, and raises OwnerProtected for the owner, whose status stays."""
    add_user(owner, "dora")
    b = sign_in(owner, "dora", PASSWORD)
    db = new_session()
    try:
        dora = db.scalars(select(User).where(User.username == "dora")).one()
        assert accounts.set_status(db, dora, "disabled") == {"status": ["active", "disabled"], "sessions_ended": 1}
        assert accounts.set_status(db, dora, "disabled") == {}
        me = db.scalars(select(User).where(User.username == OWNER[0])).one()
        with pytest.raises(accounts.OwnerProtected):
            accounts.set_status(db, me, "disabled")
        db.commit()
    finally:
        db.close()
    assert b.get("/api/auth/me").status_code == 401
    assert one(User, username=OWNER[0]).status == "active" and one(User, username="dora").status == "disabled"
    assert login(owner, "dora").status_code == 403
