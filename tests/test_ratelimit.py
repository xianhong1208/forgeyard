"""Sign-in backoff, IP limits, the global budget, X-Forwarded-For (FY-RL-*)."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from forgeyard.config import get_settings
from forgeyard.db import AuditEvent, new_session
from forgeyard.security.client import client_ip
from forgeyard.security.ratelimit import RateLimiter, limiter
from tests.conftest import OWNER, SETUP_TOKEN, add_user, make_client
from tests.machines_helpers import new_token
from tests.parallel import burst


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(limiter, "_clock", c)
    return c


def _bad(c, user=OWNER[0]):
    return c.post("/api/auth/login", json={"username": user, "password": "wrong-wrong-wrong-1"})


def test_fy_rl_001_backoff_after_free_failures(owner, clock):
    """FY-RL-001"""
    c = make_client()
    assert [_bad(c).status_code for _ in range(5)] == [401] * 5
    r = _bad(c)
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1


def test_fy_rl_002_no_permanent_lockout(owner, clock):
    """FY-RL-002: after the wait, the right password works again."""
    c = make_client()
    for _ in range(5):
        _bad(c)
    r = c.post("/api/auth/login", json={"username": OWNER[0], "password": OWNER[1]})
    assert r.status_code == 429  # even the right password waits during the backoff
    clock.t += 3
    assert c.post("/api/auth/login", json={"username": OWNER[0], "password": OWNER[1]}).status_code == 200


def test_fy_rl_003_backoff_doubles_and_caps(clock):
    """FY-RL-003"""
    rl = RateLimiter(clock=clock)
    waits = []
    for _ in range(14):  # wrong tries, each sent as soon as the last wait is over
        t = rl.begin_login("a", "1.1.1.1", free=5, ip_limit=1000)
        waits.append(t.wait)
        if t.wait:
            clock.t += t.wait
            assert rl.begin_login("a", "1.1.1.1", free=5, ip_limit=1000).wait == 0
    assert waits[:5] == [0, 0, 0, 0, 0]
    assert waits[5:9] == [2, 4, 8, 16]
    assert max(waits) == 300


def test_fy_rl_004_rate_limit_does_not_sign_you_out(owner, clock):
    """FY-RL-004: someone hammering your account does not end your session."""
    attacker = make_client()
    for _ in range(8):
        _bad(attacker)
    assert _bad(attacker).status_code == 429
    assert owner.get("/api/auth/me").status_code == 200


def test_fy_rl_005_ip_limit_across_accounts(owner, clock, monkeypatch):
    """FY-RL-005"""
    monkeypatch.setenv("LOGIN_IP_FAILURES", "4")
    get_settings.cache_clear()
    c = make_client()
    assert [_bad(c, f"u{i}").status_code for i in range(4)] == [401] * 4
    assert _bad(c, "u9").status_code == 429
    clock.t += 15 * 60
    assert _bad(c, "u9").status_code == 401


def test_fy_rl_006_global_budget_is_429_not_401(owner, monkeypatch):
    """FY-RL-006"""
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "5")
    get_settings.cache_clear()
    limiter.reset()
    codes = [owner.get("/api/auth/me").status_code for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[5:] == [429, 429]
    r = owner.get("/api/auth/me")
    assert r.json()["detail"]["code"] == "rate_limited" and "retry-after" in r.headers


def _req(peer, xff=None):
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers={"x-forwarded-for": xff} if xff else {})


def test_fy_rl_007_forwarded_for_only_from_trusted_proxies(monkeypatch):
    """FY-RL-007"""
    assert client_ip(_req("10.0.0.5", "6.6.6.6")) == "10.0.0.5"
    monkeypatch.setenv("TRUSTED_PROXIES", "10.0.0.5")
    get_settings.cache_clear()
    assert client_ip(_req("10.0.0.5", "6.6.6.6")) == "6.6.6.6"
    # A client-supplied first hop cannot pick the address: the right-most untrusted hop wins.
    assert client_ip(_req("10.0.0.5", "1.2.3.4, 6.6.6.6")) == "6.6.6.6"
    assert client_ip(_req("10.0.0.9", "6.6.6.6")) == "10.0.0.9"


def test_fy_rl_008_setup_token_guessing_is_limited(client, clock):
    """FY-RL-008"""
    codes = [client.post("/api/auth/setup", json={"setup_token": f"guess{i}", "username": "m",
                                                  "password": OWNER[1]}).status_code for i in range(7)]
    assert codes[:5] == [403] * 5 and 429 in codes[5:]


def _from(app, ip=None) -> TestClient:
    headers = {"X-Forgeyard": "1", **({"X-Forwarded-For": ip} if ip else {})}
    return TestClient(app, base_url="http://localhost", headers=headers, raise_server_exceptions=False)


def _audit(action):
    db = new_session()
    try:
        return db.scalars(select(AuditEvent).where(AuditEvent.action == action)).all()
    finally:
        db.close()


def test_fy_rl_010_parallel_wrong_passwords_get_only_the_free_tries(owner, clock):
    """FY-RL-010: 40 wrong passwords for one account sent at the same moment: 5 are checked (401), the other 35 wait
    (429), and 5 failures are recorded. The right password then waits too."""
    c = _from(owner.app)
    got = burst(lambda i: (c, "/api/auth/login", {"username": OWNER[0], "password": f"wrong-guess-{i:04d}xx"}), 40)
    assert got == {(401, "invalid_credentials"): 5, (429, "rate_limited"): 35}, got
    assert len(_audit("auth.login_failed")) == 5
    assert c.post("/api/auth/login", json={"username": OWNER[0], "password": OWNER[1]}).status_code == 429


def test_fy_rl_011_parallel_tries_from_one_address_stop_at_its_cap(owner, clock, monkeypatch):
    """FY-RL-011: one address, 40 different account names at the same moment, a cap of 4 failures per address: 4 are
    checked, 36 wait."""
    monkeypatch.setenv("LOGIN_IP_FAILURES", "4")
    get_settings.cache_clear()
    c = _from(owner.app)
    got = burst(lambda i: (c, "/api/auth/login", {"username": f"u{i}", "password": "wrong-wrong-wrong-1"}), 40)
    assert got == {(401, "invalid_credentials"): 4, (429, "rate_limited"): 36}, got


# A wrong try at each door without an account: (path, body).
WRONG = {
    "setup": ("/api/auth/setup", {"setup_token": "guess", "username": "mona", "password": OWNER[1]}),
    "join": ("/agent/v1/join", {"join_token": "fyj_guess", "protocol": 1, "name": "x"}),
    "link": ("/api/auth/password-link", {"token": "guess", "password": "maple-signal-9034"}),
    "register": ("/api/auth/register", {"username": OWNER[0], "password": "violet-harbor-3317"}),
}


@pytest.mark.parametrize("door", sorted(WRONG))
def test_fy_rl_012_parallel_tries_at_a_door_without_an_account_get_only_the_free_tries(door, client, clock,
                                                                                         monkeypatch):
    """FY-RL-012: 20 wrong tries at the same moment from one address at the setup token, an agent's join token, a
    set-password link or self-registration: 5 are checked, 15 wait (429)."""
    monkeypatch.setenv("REGISTRATION", "approval")
    get_settings.cache_clear()
    if door != "setup":
        assert client.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "username": OWNER[0],
                                                    "password": OWNER[1]}).status_code == 200
    c = _from(client.app)
    path, body = WRONG[door]
    got = burst(lambda i: (c, path, body), 20)
    (refused,) = [k for k in got if k[0] != 429]
    assert refused[0] in (400, 403, 404, 409) and got == {refused: 5, (429, "rate_limited"): 15}, got


def test_fy_rl_013_tries_that_go_through_are_not_counted(owner, clock, monkeypatch):
    """FY-RL-013: a try is counted from the moment it starts, and handed back when it was not a failure: 7 sign-ups
    and 7 machines joining from one address, and 7 sign-ins of different people from one address with a cap of 4
    failures, all go through."""
    monkeypatch.setenv("REGISTRATION", "approval")
    monkeypatch.setenv("LOGIN_IP_FAILURES", "4")
    get_settings.cache_clear()
    c = _from(owner.app)
    for i in range(7):
        r = c.post("/api/auth/register", json={"username": f"dana{i}", "password": "violet-harbor-3317"})
        assert r.status_code == 200, (i, r.text)
    for i in range(7):
        r = c.post("/agent/v1/join", json={"join_token": new_token(owner)["token"], "protocol": 1, "name": f"box{i}"})
        assert r.status_code == 200, (i, r.text)
    for i in range(7):
        add_user(owner, f"erin{i}")
        r = c.post("/api/auth/login", json={"username": f"erin{i}", "password": "quiet-meadow-4821"})
        assert r.status_code == 200, (i, r.text)

def test_fy_rl_014_tries_handed_back_leave_the_free_tries_whole(owner, clock, monkeypatch):
    """FY-RL-014 (1.4.6): tries handed back leave no count behind. After 7 sign-ups that went through from one
    address, 5 wrong tries there (a name that is taken) are still checked (409), and only the 6th waits (429)."""
    monkeypatch.setenv("REGISTRATION", "approval")
    get_settings.cache_clear()
    c = _from(owner.app)
    for i in range(7):
        assert c.post("/api/auth/register", json={"username": f"dana{i}", "password": "violet-harbor-3317"}
                      ).status_code == 200, i
    codes = [c.post("/api/auth/register", json={"username": "dana0", "password": "violet-harbor-3317"}).status_code
             for _ in range(6)]
    assert codes == [409] * 5 + [429], codes
