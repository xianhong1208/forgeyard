"""Agents with several servers on one database (1.8.0, #196 PR d; FY-HA-025 on): a change reaches an agent wherever
it is connected (the `agent_poke` hook), agent session tokens and challenges are good on any server with the same
secret key, an agent's other connections that reach a server without its stream are answered 409 agent_elsewhere and
the agent reconnects its stream, and a single sign-on started on one server finishes on another.

"Another server" is another process where it matters (a token or a challenge made by one process and checked by
another, with the same secret key file), or this process with its in-memory state dropped. The expected values come
from the decisions on #196 and the existing rules of each piece (FY-MKP-*, FY-SSO-*): lifetimes of 10 minutes for a
session token and a sign-in, 60 seconds for a challenge, one use each."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from starlette.testclient import WebSocketDenialResponse

from forgeyard import extensions, serverlock
from forgeyard.agent import identity
from forgeyard.machines import agentkey
from forgeyard.machines.hub import hub
from forgeyard.machines.protocol import ELSEWHERE, IMAGE_SEND_PATH, IMAGE_UPLOAD_PATH, RELAY_SEND_PATH, TUNNEL_PATH
from forgeyard.security import sso
from tests.machines_helpers import agent_client, hello, joined
from tests.test_agent_keypair import challenge, key_joined, online, open_signed, refused, relay_status, signed
from tests.test_scheduler import deploy, fleet  # noqa: F401 (the fixture)
from tests.test_sso import FakeIdP, browser, code_of, configure, finish, idp, start  # noqa: F401 (idp: the fixture)
from tests.waits import wait_until

REPO = Path(__file__).resolve().parents[1]
TICKET = "t" * 24


def other_server(*args: str, env: dict | None = None) -> str:
    """Run agentkey in another process (another server with this test's data folder, so the same secret key file):
    `issue <node>` prints a session token, `node <token>` the machine it is good for, `challenge` a challenge, `take
    <nonce> <issued_at>` whether that process takes it."""
    code = """
import json, sys
from forgeyard.machines import agentkey
op = sys.argv[1]
if op == "issue":
    print(agentkey.sessions.issue(int(sys.argv[2]))[0])
elif op == "node":
    print(agentkey.sessions.node_of(sys.argv[2]))
elif op == "challenge":
    nonce, at = agentkey.challenges.issue()
    print(json.dumps({"nonce": nonce, "issued_at": at}))
elif op == "take":
    print(agentkey.challenges.take(sys.argv[2], int(sys.argv[3])))
"""
    out = subprocess.run([sys.executable, "-c", code, *args], cwd=REPO, env={**os.environ, **(env or {})},
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def another_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


# ---------------------------------------------------------------- pokes reach the server that holds the agent
def test_fy_ha_025_every_poke_runs_the_agent_poke_hooks(fleet, caplog):  # noqa: F811
    """FY-HA-025: a change to a machine's desired state (here a deploy that places a replica, then its delete) runs
    every agent_poke hook with that machine's id after it was committed, whether its agent is connected to this
    server or not; the local poke still happens. A hook that raises is logged and the next one still runs. Without
    a hook a poke tells only an agent connected here (False otherwise), as before."""
    c, a100, rtx = fleet
    assert hub.poke(a100) is False
    seen: list = []
    committed: list = []

    def remember(node_id):
        from forgeyard.db import Replica, new_session

        seen.append(node_id)
        db = new_session()
        try:   # another server reads the change as soon as it hears of it: it must be committed
            committed.append(db.query(Replica).filter(Replica.node_id == node_id).count())
        finally:
            db.close()

    def broken(node_id):
        raise RuntimeError("the database is gone")

    extensions.registry.agent_poke(broken)
    extensions.registry.agent_poke(remember)
    with caplog.at_level(logging.ERROR, logger="forgeyard"):
        dep = deploy(c, "chat", "qwen3-4b", "vllm")
    placed = replica_nodes()
    assert len(placed) == 1 and placed <= {a100, rtx}
    assert placed <= set(seen), (placed, seen)
    assert committed[seen.index(next(iter(placed)))] == 1   # the replica was committed when the hook ran
    assert any("agent_poke hook" in m and "broken" in m for m in caplog.messages)
    seen.clear()
    assert c.delete(f"/api/deployments/{dep['deployment']['id']}").status_code in (200, 204)
    assert set(seen) == placed
    seen.clear()
    assert hub.poke(rtx) is False and seen == [rtx]


def replica_nodes() -> set:
    from forgeyard.db import Replica, new_session

    db = new_session()
    try:
        return {r.node_id for r in db.query(Replica).all() if r.node_id is not None}
    finally:
        db.close()


def test_fy_ha_026_poke_here_pokes_only_a_connection_of_this_server(owner):
    """FY-HA-026: `poke_here` (what a hook calls when another server changed a machine) marks the desired state of an
    agent connected here as changed, so it gets the new desired list, and does nothing (False) for one that is not;
    it never runs the hooks again (no echo between servers). `node_ids` lists the agents connected here."""
    j = joined(owner)
    calls: list = []
    extensions.registry.agent_poke(calls.append)
    assert hub.poke_here(j["node_id"]) is False and hub.node_ids() == []
    with agent_client(owner).websocket_connect("ws://localhost/agent/v1/stream",
                                               headers={"Authorization": f"Bearer {j['credential']}"}) as ws:
        online(ws, hello(features=["workloads"]))
        first = ws.receive_json()
        assert first["type"] == "desired"
        assert hub.node_ids() == [j["node_id"]]
        assert hub.poke_here(j["node_id"]) is True
        again = ws.receive_json()
        assert again["type"] == "desired" and again["revision"] > first["revision"]
    assert calls == []


# ---------------------------------------------------------------- session tokens and challenges on any server
def test_fy_ha_027_a_session_token_is_good_on_any_server_with_the_same_secret_key(owner):
    """FY-HA-027: a session token issued by another process with the same secret key opens this server's relay (it
    answers about the path, not 401), and one this server issued is good in another process; a process with another
    secret key takes neither. A token survives this server forgetting everything in memory (a restart, or another
    server); a revoked machine's token is refused on use."""
    j, key = key_joined(owner)
    nid = j["node_id"]
    with open_signed(owner, signed(key, nid, challenge(owner))) as ws:
        mine = online(ws, hello(agent_key={"public_key": identity.public_key_of(key)}))["session_token"]["token"]
    theirs = other_server("issue", str(nid))
    assert theirs.startswith("fys_2.") and relay_status(owner, theirs) != 401
    assert other_server("node", mine) == str(nid)
    assert other_server("node", mine, env={"FORGEYARD_SECRET_KEY": another_key()}) == "None"
    foreign = other_server("issue", str(nid), env={"FORGEYARD_SECRET_KEY": another_key()})
    assert relay_status(owner, foreign) == 401
    agentkey.reset()
    hub.reset()
    assert relay_status(owner, mine) != 401
    assert owner.post(f"/api/machines/{nid}/revoke").status_code == 200
    assert relay_status(owner, mine) == 401 and relay_status(owner, theirs) == 401


def test_fy_ha_028_a_changed_old_or_expired_token_is_refused(owner, monkeypatch):
    """FY-HA-028: a token is refused when any part of it changed (the machine id, the expiry, the signature), when it
    is in the format before 1.8.0 (kept in one server's memory, so unknown to every server after the upgrade), when
    its expiry lies further ahead than a token's lifetime, and once it expired."""
    j, key = key_joined(owner)
    other, _ = key_joined(owner, "other")
    nid = j["node_id"]
    token, ttl = agentkey.sessions.issue(nid)
    assert ttl == 600 and relay_status(owner, token) != 401
    prefix, node, expires, rand, mac = token.split(".")
    for changed in (f"{prefix}.{other['node_id']}.{expires}.{rand}.{mac}",
                    f"{prefix}.{node}.{int(expires) + 3600}.{rand}.{mac}",
                    f"{prefix}.{node}.{expires}.{rand}.{mac[:-2]}AA",
                    f"{prefix}.{node}.{expires}.{rand}x.{mac}",
                    "fys_" + "A" * 43):
        assert relay_status(owner, changed) == 401, changed
    far, _ = agentkey.sessions.issue(nid, now=time.time() + 3600)   # signed, but ahead of any lifetime from now
    assert relay_status(owner, far) == 401
    later = time.time() + agentkey.SESSION_TTL + 1
    monkeypatch.setattr(agentkey.time, "time", lambda: later)
    assert relay_status(owner, token) == 401


def test_fy_ha_029_a_challenge_from_one_server_opens_the_stream_on_another_once(owner, monkeypatch):
    """FY-HA-029: a challenge another process issued (same secret key) opens this server's stream once; the same
    signed header again is refused here. A challenge this server issued is taken by another process. One whose
    issue time was changed, one issued by a process with another key, and one dated further ahead than the clock
    skew are refused. While MAX_CHALLENGES unexpired nonces were used here, a new one is refused rather than letting
    the oldest used one through again."""
    j, key = key_joined(owner)
    nid = j["node_id"]
    theirs = json.loads(other_server("challenge"))
    headers = signed(key, nid, theirs)
    with open_signed(owner, headers) as ws:
        online(ws)
    assert refused(owner, headers) == 401
    mine = challenge(owner)
    assert other_server("take", mine["nonce"], str(mine["issued_at"])) == "True"
    bent = {"nonce": mine["nonce"], "issued_at": mine["issued_at"] + 1}
    assert refused(owner, signed(key, nid, bent)) == 401
    foreign = json.loads(other_server("challenge", env={"FORGEYARD_SECRET_KEY": another_key()}))
    assert refused(owner, signed(key, nid, foreign)) == 401
    ahead = agentkey.challenges.issue(now=time.time() + agentkey.CLOCK_SKEW + 30)
    assert refused(owner, signed(key, nid, {"nonce": ahead[0], "issued_at": ahead[1]})) == 401
    assert agentkey.challenges.take(*agentkey.challenges.issue(now=time.time() + 2)) is True   # within the skew
    monkeypatch.setattr(agentkey, "MAX_CHALLENGES", 3)
    agentkey.reset()
    used = [agentkey.challenges.issue() for _ in range(3)]
    assert all(agentkey.challenges.take(n, at) for n, at in used)
    assert agentkey.challenges.take(*agentkey.challenges.issue()) is False
    assert not any(agentkey.challenges.take(n, at) for n, at in used)


# ---------------------------------------------------------------- an agent's other connections need its stream's server
@pytest.fixture()
def shared(monkeypatch):
    """This server shares its database with others (the server lock in shared mode)."""
    monkeypatch.setattr(serverlock.lock, "shared", True)


def _upload(owner, token):
    return agent_client(owner).get(f"{IMAGE_UPLOAD_PATH}/{TICKET}", headers={"Authorization": f"Bearer {token}"})


def _image_send(owner, token):
    return agent_client(owner).post(f"{IMAGE_SEND_PATH}/{TICKET}", content=b"x",
                                    headers={"Authorization": f"Bearer {token}"})


def _file_send(owner, token):
    return agent_client(owner).post(f"{RELAY_SEND_PATH}/{TICKET}", content=b"x",
                                    headers={"Authorization": f"Bearer {token}", "Content-Length": "1"})


def _tunnel(owner, token):
    try:
        with agent_client(owner).websocket_connect(f"ws://localhost{TUNNEL_PATH}/{TICKET}",
                                                   headers={"Authorization": f"Bearer {token}"}):
            return 101, None
    except WebSocketDenialResponse as e:
        return e.status_code, e.json()["detail"]["code"]


def _answers(owner, token) -> list:
    out = [_tunnel(owner, token)]
    for fn in (_upload, _image_send, _file_send):
        r = fn(owner, token)
        out.append((r.status_code, r.json()["detail"]["code"]))
    return out


def test_fy_ha_030_another_servers_agent_gets_agent_elsewhere_on_its_other_connections(owner, shared, caplog):
    """FY-HA-030: on a server that shares its database, the tunnel, an image upload, an image send and a file send of
    a machine whose stream is not connected here are answered 409 agent_elsewhere (its stream's server asked for
    them, so this one cannot serve them), with one log line per machine and minute that names the load balancer's
    affinity. An agent connected here still gets the old answers (404: no such ticket), and so does a wrong
    credential (401)."""
    j = joined(owner)
    cred = j["credential"]
    with caplog.at_level(logging.WARNING, logger="forgeyard.machines"):
        assert _answers(owner, cred) == [(409, ELSEWHERE)] * 4
    lines = [m for m in caplog.messages if "source-IP affinity" in m]
    assert len(lines) == 1 and str(j["node_id"]) in lines[0]
    assert _tunnel(owner, "fym_wrong")[0] == 401 and _upload(owner, "fym_wrong").status_code == 401
    with agent_client(owner).websocket_connect("ws://localhost/agent/v1/stream",
                                               headers={"Authorization": f"Bearer {cred}"}) as ws:
        online(ws)
        assert [s for s, _ in _answers(owner, cred)] == [404] * 4


def test_fy_ha_031_a_server_alone_on_its_database_never_answers_agent_elsewhere(owner, caplog):
    """FY-HA-031: one server (SQLite, or PostgreSQL without sharing): a machine whose stream is not connected gets
    the answers it got before 1.8.0 (404 for an unknown ticket), and nothing is logged about affinity."""
    j = joined(owner)
    assert serverlock.lock.shared is not True
    with caplog.at_level(logging.WARNING, logger="forgeyard.machines"):
        assert [s for s, _ in _answers(owner, j["credential"])] == [404] * 4
    assert not [m for m in caplog.messages if "affinity" in m]


def test_fy_ha_032_the_agent_reconnects_its_stream_on_agent_elsewhere(monkeypatch, tmp_path):
    """FY-HA-032: a real agent connected to a real server that shares its database: when the server answers one of
    its requests agent_elsewhere (here an image upload, as if the stream were on another server), the agent closes its
    stream and connects again (a second welcome), at most once per ELSEWHERE_EVERY; its tunnel client reports the same
    answer to a tunnel. An answer that is not agent_elsewhere (404) reconnects nothing."""
    from forgeyard.agent import client as agent_client_module
    from forgeyard.agent.backoff import Backoff
    from forgeyard.agent.client import Agent, join
    from forgeyard.agent.inventory import SIMULATION_ENV, SimulatedInventory
    from forgeyard.agent.relay import RelayRefused
    from forgeyard.agent.tunnel import TunnelClient
    from forgeyard.config import get_settings
    from forgeyard.models import fetch
    from tests.conftest import OWNER, SETUP_TOKEN
    from tests.ports import held_port
    from tests.test_agent import LiveServer, _http

    monkeypatch.setenv(SIMULATION_ENV, "1")
    get_settings.cache_clear()
    port = held_port()
    server = f"http://127.0.0.1:{port}"
    with LiveServer(port):
        monkeypatch.setattr(serverlock.lock, "shared", True)
        _, cookie = _http(port, "POST", "/api/auth/setup",
                          {"setup_token": SETUP_TOKEN, "username": OWNER[0], "password": OWNER[1]})
        token = _http(port, "POST", "/api/machines/join-tokens", {}, cookie)[0]["token"]
        j = join(server, token, name="sim")
        agent = Agent(server, j["credential"], SimulatedInventory("nvidia-rtx4090x2"),
                      backoff=Backoff(base=0.05, cap=0.2))
        stream_here = {"on": True}
        real_connected = hub.connected
        monkeypatch.setattr(hub, "connected", lambda nid: stream_here["on"] and real_connected(nid))

        def fetch_upload():
            try:
                agent.relay_client.open(f"{IMAGE_UPLOAD_PATH}/{TICKET}")
            except (RelayRefused, fetch.FetchError) as e:
                return str(e)

        async def scenario():
            run = asyncio.create_task(agent.run())
            try:
                assert await asyncio.to_thread(wait_until, lambda: agent.sessions == 1, "the first welcome")
                await asyncio.to_thread(fetch_upload)            # 404: the stream is here, the ticket unknown
                await asyncio.sleep(0.3)   # timing: a reconnect would take one backoff step (0.05 s); none may come
                assert agent.sessions == 1
                stream_here["on"] = False
                await asyncio.to_thread(fetch_upload)            # 409 agent_elsewhere
                # timing: the reconnect is one close and one backoff step (0.05 s here) away; 10 s is slack
                assert await asyncio.to_thread(wait_until, lambda: agent.sessions == 2, "the agent to reconnect")
                await asyncio.to_thread(fetch_upload)            # again within ELSEWHERE_EVERY: no second reconnect
                await asyncio.sleep(0.5)   # timing: a second reconnect would take 0.05 s; none may come
                assert agent.sessions == 2
                told: list = []
                tunnels = TunnelClient(server, None, j["credential"], None, on_elsewhere=lambda: told.append(1))
                await tunnels.open(TICKET)
                assert told == [1]
            finally:
                agent.stop()
                await asyncio.wait_for(run, 10)

        assert agent_client_module.ELSEWHERE_EVERY >= 10
        asyncio.run(scenario())


# ---------------------------------------------------------------- single sign-on across servers
def put_cookie(client, value: str) -> None:
    """The browser's sso cookie is `value` (and no other one)."""
    for c in list(client.cookies.jar):
        if c.name == sso.BROWSER_COOKIE:
            client.cookies.jar.clear(c.domain, c.path, c.name)
    client.cookies.set(sso.BROWSER_COOKIE, value, path=sso.COOKIE_PATH)


def test_fy_ha_033_a_sign_in_started_on_one_server_finishes_on_another(owner, idp):  # noqa: F811
    """FY-HA-033: the half-done sign-in is not kept on the server: started on one app, finished on a second app on the
    same database and data folder after the first one's memory was dropped, it signs the person in. The browser's
    cookie is encrypted: it holds neither the verifier nor the nonce in a readable form."""
    from tests.conftest import make_client

    configure(owner, new_accounts="automatic", allowed_domains=["example.com"])
    b = browser(owner)
    url = start(b)
    cookie = b.cookies.get(sso.BROWSER_COOKIE)
    state, code = idp.authorize(url, "sub-moved")
    nonce = [p.split("=", 1)[1] for p in url.split("?", 1)[1].split("&") if p.startswith("nonce=")][0]
    assert cookie.startswith("fy1:") and nonce not in cookie and "verifier" not in cookie
    sso.reset()
    with make_client() as second:
        moved = browser(second)
        put_cookie(moved, cookie)
        r = finish(moved, state, code)
        assert r.status_code == 200, r.text
        assert moved.get("/api/auth/state").json()["user"]["username"] == "sub-moved"


def test_fy_ha_034_a_changed_foreign_or_replayed_sign_in_is_refused(owner, idp, monkeypatch):  # noqa: F811
    """FY-HA-034: a finish is refused (400 sso_state_invalid, no session) when the state was changed or made by a
    server with another secret key ("took too long or was already used"), when the browser's cookie was changed or
    belongs to another sign-in ("started in another browser"), and when the same state comes a second time to the
    same server. Replayed on another server (this one's memory dropped) with the cookie and the code, the provider
    refuses the code it already exchanged, so it signs nobody in either."""
    from forgeyard.security import crypto
    from tests.test_sso import audit

    def reason():
        return audit("auth.sso_login_failed")[-1][2]["reason"]

    configure(owner, new_accounts="automatic", allowed_domains=["example.com"])
    b = browser(owner)
    state, code = idp.authorize(start(b), "sub-a")
    body, _, mac = state.rpartition(".")
    head, _, issued = body.rpartition(".")
    assert code_of(finish(b, f"{head}.{int(issued) + 1}.{mac}", code)) == "sso_state_invalid"
    assert reason() == "state_invalid"
    with monkeypatch.context() as m:   # a server with another secret key
        m.setattr(crypto, "derive", lambda purpose: b"\x00" * 32)
        forged = sso.new_state()
    assert code_of(finish(b, forged, code)) == "sso_state_invalid" and reason() == "state_invalid"
    # Too old: the state's own time, whatever the browser does with its cookie (sent here as it was).
    late = browser(owner)
    state0, code0 = idp.authorize(start(late), "sub-late")
    sealed = late.cookies.get(sso.BROWSER_COOKIE)
    with monkeypatch.context() as m:
        real = time.time
        m.setattr(sso.time, "time", lambda: real() + sso.PENDING_SECONDS + 1)
        r = browser(owner).post("/api/auth/sso/finish", json={"state": state0, "code": code0},
                                headers={"Cookie": f"{sso.BROWSER_COOKIE}={sealed}"})
    assert code_of(r) == "sso_state_invalid" and reason() == "state_invalid"
    # The cookie changed: one character in the middle of its sealed value.
    cookie = b.cookies.get(sso.BROWSER_COOKIE)
    mid = len(cookie) // 2
    put_cookie(b, cookie[:mid] + ("A" if cookie[mid] != "A" else "B") + cookie[mid + 1:])
    assert code_of(finish(b, state, code)) == "sso_state_invalid" and reason() == "browser_mismatch"
    # Another sign-in's cookie, sent with this sign-in's state.
    other = browser(owner)
    idp.authorize(start(other), "sub-b")
    state3, code3 = idp.authorize(start(b), "sub-c")
    put_cookie(b, other.cookies.get(sso.BROWSER_COOKIE))
    assert code_of(finish(b, state3, code3)) == "sso_state_invalid" and reason() == "browser_mismatch"
    # A good finish, then the same state and cookie again: on this server, and on another one.
    from forgeyard.security.ratelimit import limiter

    limiter.reset()   # the six failures above are this address's back-off (FY-SSO-028), not what is tested here
    d = browser(owner)
    state4, code4 = idp.authorize(start(d), "sub-d")
    kept = d.cookies.get(sso.BROWSER_COOKIE)
    assert finish(d, state4, code4).status_code == 200
    replay = browser(owner)
    put_cookie(replay, kept)
    assert code_of(finish(replay, state4, code4)) == "sso_state_invalid" and reason() == "state_invalid"
    sso.reset()
    r = finish(replay, state4, code4)
    assert r.status_code == 502 and code_of(r) == "sso_token_failed" and reason() == "token_refused"
    assert replay.get("/api/auth/state").json()["user"] is None
    assert idp.token_calls[-1]["form"]["code"] == code4 and code4 not in idp.codes   # the provider was asked, said no


def test_fy_ha_035_a_refused_challenge_says_so_and_a_wrong_key_says_credential_refused(owner):
    """FY-HA-035: a signed challenge the server does not take (here one issued by a server with another secret key;
    also an expired or used one) is answered 401 challenge_refused, not credential_refused: the machine is fine, the
    nonce is not. A wrong key still gets credential_refused (an agent stops on that, as before)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    j, key = key_joined(owner)
    foreign = json.loads(other_server("challenge", env={"FORGEYARD_SECRET_KEY": another_key()}))
    used = challenge(owner)
    with open_signed(owner, signed(key, j["node_id"], used)) as ws:
        online(ws)
    for c, k, code in ((foreign, key, "challenge_refused"), (used, key, "challenge_refused"),
                       (challenge(owner), Ed25519PrivateKey.generate(), "credential_refused")):
        with pytest.raises(WebSocketDenialResponse) as e:
            with open_signed(owner, signed(k, j["node_id"], c)):
                pass
        assert e.value.status_code == 401 and e.value.json()["detail"]["code"] == code


def test_fy_ha_036_an_agent_retries_a_refused_challenge_instead_of_stopping(monkeypatch, tmp_path):
    """FY-HA-036: a real agent from 1.8.0 whose first challenge came from a server with another secret key gets 401
    challenge_refused, fetches a new challenge and connects; it does not stop as for a revoked machine."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from forgeyard.agent import identity as agent_identity
    from forgeyard.agent.backoff import Backoff
    from forgeyard.agent.client import Agent
    from forgeyard.agent.identity import Identity
    from forgeyard.agent.inventory import SIMULATION_ENV, SimulatedInventory
    from tests.test_agent_keypair import Live

    monkeypatch.setenv(SIMULATION_ENV, "1")
    with Live() as live:
        foreign = json.loads(other_server("challenge", env={"FORGEYARD_SECRET_KEY": another_key()}))
        new_key = Ed25519PrivateKey.generate()
        joined_live = live.http("POST", "/agent/v1/join", {"join_token": live.token(), "protocol": 1, "name": "keyed",
                                                           "public_key": agent_identity.public_key_of(new_key)})[0]
        me = Identity(tmp_path, {"node_id": joined_live["node_id"], "identity": "key"}, new_key)
        real = agent_identity.challenge
        fetched = []

        def first_from_elsewhere(server, ssl_context, timeout=10.0):
            fetched.append(server)
            return foreign if len(fetched) == 1 else real(server, ssl_context, timeout)

        monkeypatch.setattr(agent_identity, "challenge", first_from_elsewhere)

        async def scenario():
            agent = Agent(live.url, None, SimulatedInventory("nvidia-a100x8"), backoff=Backoff(base=0.05, cap=0.2),
                          identity=me)
            run = asyncio.create_task(agent.run())
            try:
                # timing: one refusal, one backoff step (0.05 s) and a connection to a local server; 10 s is slack
                assert await asyncio.to_thread(wait_until, lambda: agent.sessions >= 1, "the agent to connect")
                assert not run.done() and len(fetched) >= 2
            finally:
                agent.stop()
                assert await asyncio.wait_for(run, 10) == 0

        asyncio.run(scenario())
