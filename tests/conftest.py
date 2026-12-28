import contextlib
import json
import os
import re
import time

import pytest
from sqlalchemy import create_engine, select, text, update
from sqlalchemy.exc import IllegalStateChangeError
from sqlalchemy.orm import close_all_sessions
from fastapi.testclient import TestClient

from forgeyard.agent import config as agent_config
from forgeyard.extensions import registry as extension_registry
from forgeyard import serverlock as serverlock_module
from forgeyard.serverlock import lock as server_lock
from forgeyard.config import REMOVED, Settings, get_settings
from forgeyard.db import reset_engine
from forgeyard.gateway.balancer import balancer
from forgeyard.gateway.budgets import ledger
from forgeyard.gateway.limits import key_limiter
from forgeyard.gateway.proxy import forget_ceiling
from forgeyard.gateway import batchfiles, requestlog
from forgeyard.notify import events as notify_events, heartbeat as notify_heartbeat, outbox as notify_outbox
from forgeyard import webbuild
from forgeyard.backup import state as backup_state
from forgeyard.gateway.usage import recorder
from forgeyard.machines import agentkey, default_network, imagecopy, relay, upload
from forgeyard.models import reach, signatures, trials
from forgeyard.models.hub import hub
from forgeyard.training import system as training_system
from forgeyard.security import crypto, front, oidc, sso, tls
from forgeyard.security.ratelimit import limiter
from forgeyard.workloads import pins
from forgeyard.workloads.autoscale import autoscaler
from forgeyard.workloads.sleep import idle
from forgeyard.gateway import waking
from tests import dbtemplate, leaks, ports
from tests.shard_report import pytest_runtest_logreport, pytest_sessionfinish  # noqa: F401

# Tasks instead of skips (#584): markers, task selection, a skip at run time fails.
pytest_plugins = ["tests.tasks"]

OWNER = ("owner", "harbour-lantern-71")
SETUP_TOKEN = "test-setup-token-0123456789"


# TEST_DATABASE_URL=postgresql+psycopg://… runs the suite on PostgreSQL. It WIPES that database.
PG_URL = os.environ.get("TEST_DATABASE_URL", "")


# This machine's settings, never seen by a test. The settings removed in 1.4 too: set on this machine, they would be
# reported (and SECRET_KEY_FILE could stop the start).
CLEARED_ENV = ["ADMIN_USERNAME", "ADMIN_PASSWORD", "FORGEYARD_SETUP_TOKEN", "DATABASE_URL", "PUBLIC_URL",
               "ALLOWED_HOSTS", "TRUSTED_PROXIES", "REGISTRATION", "RATE_LIMIT_PER_MINUTE", "TLS", "TLS_CERT_FILE",
               "TLS_KEY_FILE", "TLS_CA_FILE", "TLS_EXTRA_NAMES", "FORGEYARD_SECRET_KEY_FILE", "AGENT_OFFLINE_SECONDS", "AGENT_KEY_REQUIRED",
               "FORGEYARD_NOTIFY", crypto.KEY_ENV, *REMOVED]


@pytest.fixture(scope="session", autouse=True)
def database_template(tmp_path_factory):
    """The migrated database each app start on an empty database copies (tests/dbtemplate.py)."""
    dbtemplate.make(tmp_path_factory.mktemp("db-template"), PG_URL, CLEARED_ENV)
    yield
    dbtemplate.drop(PG_URL)


def pytest_terminal_summary(terminalreporter):
    s = dbtemplate.stats
    if s["template"] or s["migrations"]:
        terminalreporter.write_line(f"database template: {s['template']} app starts copied it, {s['migrations']} ran "
                                    "the migrations (a database the test prepared, or a given key)")


def _wipe(url: str) -> None:
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()


@pytest.fixture(autouse=True)
def no_real_engine_socket(monkeypatch):
    """No test ever pulls through a real Docker or Podman socket on the machine running the tests:
    the container runtime finds none (it pulls with the fake CLI), unless a test hands it one."""
    from forgeyard.agent.workloads import container

    monkeypatch.setattr(container, "engine_socket", lambda *a, **k: None)


@pytest.fixture(scope="session", autouse=True)
def no_processes_left_behind():
    """Safety net for the whole run: before it, leftovers of runs that are gone are killed and
    removed (with a warning); after it, anything still running from this run's directories is
    killed and the run fails, naming it."""
    stale = leaks.stale_dirs()
    if stale:
        found = [p for d in stale for p in leaks.cleanup(d)]
        if found:
            import warnings

            warnings.warn(f"Killed processes left by an earlier test run: {leaks.describe(found)}", stacklevel=1)
    yield
    found = [p for d in leaks.made for p in leaks.cleanup(d)]
    if found:
        pytest.fail(f"Processes were still running after the tests (killed): {leaks.describe(found)}", pytrace=False)


@pytest.fixture(autouse=True)
def no_process_left_by_the_test(tmp_path):
    """Every test: nothing it started may outlive it (process workloads run in their own session,
    so a test that fails half-way would leave them running). Killed and reported as an error of
    that test."""
    made_before = len(leaks.made)
    yield
    found = leaks.check([tmp_path, *leaks.made[made_before:]])
    if found:
        pytest.fail(f"The test left processes running (killed now): {leaks.describe(found)}", pytrace=False)


@pytest.fixture(autouse=True)
def held_ports_released():
    """Every port a test held with tests.ports.held_port() is freed when the test ends."""
    yield
    ports.release_all()


@pytest.fixture(autouse=True)
def idle_training_loop(request, monkeypatch):
    """#652: the training tests (every test that uses `people`, here and in the enterprise package) place jobs with
    their own `dispatch.tick(...)`. The app's own round every 5 s on the real clock would place a job first now and
    then on a slow host, and the test's tick would find nothing left to do (EE-TRN-007, 2026-12-28). Its loop stays
    idle in those tests; autouse, so it is in place before the app starts, whatever order a test names its fixtures."""
    if "people" not in request.fixturenames:
        return
    from forgeyard.training import dispatch

    async def idle_loop(interval: float = 0.0):
        import asyncio

        while True:
            await asyncio.sleep(3600)

    monkeypatch.setattr(dispatch, "run_forever", idle_loop)


def fast_heartbeat(monkeypatch) -> None:
    """Agents in this test beat every second (the shortest real heartbeat is 2 s, a third of
    AGENT_OFFLINE_SECONDS), while machines still go offline after the usual 30 s."""
    monkeypatch.setattr(Settings, "heartbeat_seconds", property(lambda _self: 1))


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Each test gets its own data dir (SQLite + secrets file) and fresh settings."""
    for key in CLEARED_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    # The setup token, where the server keeps the one it generates.
    (tmp_path / "data").mkdir(exist_ok=True, mode=0o700)   # as the server makes it (1.6.5)
    secrets_file = tmp_path / "data" / "secrets.json"
    secrets_file.write_text(json.dumps({"SETUP_TOKEN": SETUP_TOKEN}))
    secrets_file.chmod(0o600)
    # The agent's settings: never this machine's /etc/forgeyard/agent.toml or FORGEYARD_* variables.
    for setting in agent_config.SETTINGS:
        monkeypatch.delenv(setting.env, raising=False)
    monkeypatch.delenv(agent_config.CONFIG_ENV, raising=False)
    monkeypatch.delenv(agent_config.JOIN_TOKEN_ENV, raising=False)
    monkeypatch.setattr(agent_config, "DEFAULT_PATH", tmp_path / "etc" / "forgeyard" / "agent.toml")
    # Nor this machine's defaults (/srv/forgeyard-models, a forgeyard-run account): tests that are
    # about them put them back (test_agent_defaults.py).
    monkeypatch.setattr(agent_config, "MACHINE_DEFAULTS", {})
    # The app's start copies the session's migrated template onto an empty database instead of migrating it.
    from forgeyard import app as app_module

    monkeypatch.setattr(app_module, "upgrade", dbtemplate.upgrade)
    if PG_URL:
        _wipe(PG_URL)
        monkeypatch.setenv("DATABASE_URL", PG_URL)
    get_settings.cache_clear()
    reset_engine()
    # 1.6.4 (#191): the server's alert evaluator waits a tick before its first run; tests run it with evaluate().
    monkeypatch.setattr(notify_events, "TICK_SECONDS", 3600.0)
    monkeypatch.setattr(notify_heartbeat, "EVERY_SECONDS", 3600.0)   # 1.6.4 PR 3: tests call heartbeat.ping()
    for state in (limiter, balancer, key_limiter, recorder, ledger, hub, crypto, tls.live, front, reach, relay, upload, imagecopy, idle, waking, autoscaler, pins, signatures, trials.runner, sso.used, oidc.cache, extension_registry, requestlog, batchfiles, notify_outbox, notify_events, notify_heartbeat, webbuild, backup_state, default_network, agentkey, server_lock, training_system):  # in-memory state of one server
        state.reset()
    # The console's limiter counts in fixed one-minute windows of its clock. On the real clock a test's requests
    # cross into the next minute now and then, and a count that should reach the limit starts again (FY-HUB-007 on
    # 2026-11-30, FY-RL-006 in #483). Its clock stands still in every test; a test that needs time to pass moves it.
    monkeypatch.setattr(limiter, "_clock", lambda: 1000.0)
    # #542: a server whose lock was taken by another stops its process; in a test that process is pytest.
    monkeypatch.setattr(serverlock_module, "stop_server", _no_sigterm)
    forget_ceiling()
    yield
    _close_sessions()  # tests open sessions with next(get_db()); PostgreSQL would keep their locks
    reset_engine()
    get_settings.cache_clear()
    for state in (limiter, balancer, key_limiter, recorder, ledger, hub, crypto, tls.live, front, reach, relay, upload, imagecopy, idle, waking, autoscaler, pins, signatures, trials.runner, sso.used, oidc.cache, extension_registry, requestlog, batchfiles, notify_outbox, notify_events, notify_heartbeat, webbuild, backup_state, default_network, agentkey, server_lock, training_system):
        state.reset()


def _no_sigterm() -> None:
    raise AssertionError("a server in a test asked to stop the process (forgeyard.serverlock.stop_server): patch it")


def _close_sessions() -> None:
    """close_all_sessions, waiting for a session that another thread is using right now: work the server
    handed to a thread (asyncio.to_thread) can still be connecting when a test ends, and closing it then
    raises IllegalStateChangeError (seen once on PostgreSQL in CI)."""
    deadline = time.monotonic() + 5
    while True:
        try:
            close_all_sessions()
            return
        except IllegalStateChangeError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def make_client(**kwargs) -> TestClient:
    from forgeyard.app import create_app

    kwargs.setdefault("base_url", "http://localhost")
    client = TestClient(create_app(), **kwargs)
    client.headers["X-Forgeyard"] = "1"
    return client


@contextlib.contextmanager
def server_stopped(app_client: TestClient):
    """#643: the server of `app_client` (the `client`/`owner` fixture) stops for an offline step, a downgrade and the
    migrations back up, and starts again after it, as an admin does it (docs/guide/how-to.md, "Go back to the previous
    version"). Its background loops read tables in their own transactions; on PostgreSQL a migration's DDL beside them
    deadlocks (the autoscaler read deployments, then waited on workloads while the upgrade held it). Requests inside the
    block still reach the app, without its start or background loops: the older version on the older database. The
    start after the block runs the upgrade too; the machines online before are online again, as their agents reconnect."""
    from forgeyard.db import Node, new_session, utcnow

    def online() -> list[int]:
        db = new_session()
        try:
            return list(db.scalars(select(Node.id).where(Node.status == "online")))
        finally:
            db.close()

    was_online = online()
    app_client.__exit__(None, None, None)
    yield
    app_client.__enter__()
    db = new_session()
    try:
        db.execute(update(Node).where(Node.id.in_(was_online)).values(status="online", last_heartbeat_at=utcnow()))
        db.commit()
    finally:
        db.close()


@pytest.fixture()
def client():
    with make_client() as c:
        yield c


@pytest.fixture()
def owner(client):
    """`client` signed in as the owner."""
    r = client.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "username": OWNER[0], "password": OWNER[1]})
    assert r.status_code == 200, r.text
    return client


def link_token(url: str) -> str:
    return re.search(r"#token=(.+)$", url).group(1)


def add_user(admin_client, username, role="user", password="quiet-meadow-4821"):
    """Create a user as admin and set their password through the one-time link. role="operator" (an install-wide
    role before 1.7.1, #465): a user who is an operator of the shared pool, as the upgrade makes every operator."""
    pool = role == "operator"
    r = admin_client.post("/api/users", json={"username": username, "role": "user" if pool else role})
    assert r.status_code == 201, r.text
    if pool:
        assert admin_client.patch(f"/api/users/{r.json()['user']['id']}", json={"pool_operator": True}).status_code == 200
    token = link_token(r.json()["set_password_url"])
    r = admin_client.post("/api/auth/password-link", json={"token": token, "password": password})
    assert r.status_code == 200, r.text
    return r


def sign_in(app_client: TestClient, username, password) -> TestClient:
    """A second browser for the same app."""
    c = TestClient(app_client.app, base_url="http://localhost")
    c.headers["X-Forgeyard"] = "1"
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return c
