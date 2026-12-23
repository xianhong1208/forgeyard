"""The machine's identity held in a key pair (1.7.1, issue #466; FY-MKP-*): joining with a public key, the signed
one-time challenge that opens the stream (no replay, no other server, no other key, not after it expires), the
upgrade of a bearer machine, the session tokens of the relay and tunnel requests, AGENT_KEY_REQUIRED and the Setup
health finding."""

from __future__ import annotations

import asyncio
import base64
import json
import stat
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.testclient import WebSocketDenialResponse

from forgeyard.agent import identity, state
from forgeyard.agent.backoff import Backoff
from forgeyard.agent.client import Agent
from forgeyard.agent.identity import Identity
from forgeyard.agent.inventory import SIMULATION_ENV, SimulatedInventory
from forgeyard.config import get_settings
from forgeyard.machines import agentkey
from forgeyard.machines.protocol import auth_message
from tests.machines_helpers import agent_client, connect, hello, join, joined, machine, new_token

RELAY_PROBE = "/agent/v1/relay/download/nothing-here/model"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def new_pair() -> tuple[Ed25519PrivateKey, str]:
    key = Ed25519PrivateKey.generate()
    return key, identity.public_key_of(key)


def key_joined(owner, name: str = "keyed") -> tuple[dict, Ed25519PrivateKey]:
    key, public = new_pair()
    r = join(owner, new_token(owner)["token"], name, public_key=public)
    assert r.status_code == 200, r.text
    return r.json(), key


def challenge(owner) -> dict:
    r = agent_client(owner).post("/agent/v1/challenge")
    assert r.status_code == 200, r.text
    return r.json()


def signed(key, node_id: int, c: dict, host: str = "localhost") -> dict:
    sig = key.sign(auth_message(node_id, host, c["nonce"], c["issued_at"]))
    return {"Authorization": f"Forgeyard-Key node={node_id}, nonce={c['nonce']}, ts={c['issued_at']}, sig={_b64(sig)}"}


def offer(owner, key, node_id: int, host: str = "localhost") -> dict:
    """The hello's agent_key on a bearer connection: the public key with a challenge signed for `host`, the host the
    agent dialled."""
    c = challenge(owner)
    sig = key.sign(auth_message(node_id, host, c["nonce"], c["issued_at"]))
    return {"public_key": identity.public_key_of(key), "nonce": c["nonce"], "issued_at": c["issued_at"],
            "signature": _b64(sig), "host": host}


def open_signed(owner, headers: dict, host: str = "localhost"):
    return agent_client(owner, host).websocket_connect(f"ws://{host}/agent/v1/stream", headers=headers)


def refused(owner, headers: dict) -> int:
    with pytest.raises(WebSocketDenialResponse) as e:
        with open_signed(owner, headers):
            pass
    return e.value.status_code


def bearer_refused(owner, credential: str) -> int:
    with pytest.raises(WebSocketDenialResponse) as e:
        with connect(owner, credential):
            pass
    return e.value.status_code


def online(ws, msg=None) -> dict:
    ws.send_json(msg or hello())
    welcome = ws.receive_json()
    assert welcome["type"] == "welcome", welcome
    return welcome


def relay_status(owner, token: str) -> int:
    return agent_client(owner).get(RELAY_PROBE, headers={"Authorization": f"Bearer {token}"}).status_code


def node_row(node_id: int):
    from forgeyard.db import Node, new_session

    db = new_session()
    try:
        return db.get(Node, node_id)
    finally:
        db.close()


# ------------------------------------------------------------------ joining
def test_fy_mkp_001_a_machine_that_joins_with_a_public_key_gets_no_credential(owner):
    """FY-MKP-001: the server keeps the public key, answers `credential: null`, and the signed challenge opens the
    stream; the welcome carries a session token. A malformed key and a key another machine holds are refused before
    the join token is spent."""
    j, key = key_joined(owner)
    assert j["credential"] is None
    row = node_row(j["node_id"])
    assert row.credential_hash is None and row.public_key == identity.public_key_of(key)
    with open_signed(owner, signed(key, j["node_id"], challenge(owner))) as ws:
        welcome = online(ws, hello(agent_key={"public_key": identity.public_key_of(key)}))
        assert welcome["node_id"] == j["node_id"] and welcome["agent_key"] == "registered"
        assert welcome["session_token"]["token"].startswith("fys_") and welcome["session_token"]["expires_in"] == 600
        assert machine(owner, j["node_id"])["status"] == "online"

    token = new_token(owner)["token"]
    bad = join(owner, token, "bad", public_key="not-a-key")
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "public_key_invalid"
    taken = join(owner, token, "copy", public_key=identity.public_key_of(key))
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "public_key_in_use"
    assert join(owner, token, "fine", public_key=new_pair()[1]).status_code == 200   # the token was still unused


def test_fy_mkp_002_a_bearer_join_still_works(owner):
    """FY-MKP-002: an agent before 1.7.1 sends no key and gets a bearer credential, which opens its stream; its welcome
    has no session token and says nothing about keys (exactly what a 1.7.0 agent got)."""
    j = joined(owner)
    assert j["credential"].startswith("fym_")
    with connect(owner, j["credential"]) as ws:
        welcome = online(ws)
        assert "session_token" not in welcome and "agent_key" not in welcome
    assert node_row(j["node_id"]).public_key is None


# ------------------------------------------------------------------ the challenge
def test_fy_mkp_003_a_replayed_signature_is_refused(owner):
    """FY-MKP-003: a nonce is good for one connection: the same signed header a second time gets 401."""
    j, key = key_joined(owner)
    headers = signed(key, j["node_id"], challenge(owner))
    with open_signed(owner, headers) as ws:
        online(ws)
    assert refused(owner, headers) == 401


def test_fy_mkp_004_a_signature_for_another_server_is_refused(owner):
    """FY-MKP-004: the agent signs the host it dials. A signature made for another server (a server that passed this
    one's challenge on) is refused, and so is one sent with another host than the one signed."""
    j, key = key_joined(owner)
    assert refused(owner, signed(key, j["node_id"], challenge(owner), host="other.example:7860")) == 401
    # The same host, written with its default port, is the same server.
    with open_signed(owner, signed(key, j["node_id"], challenge(owner), host="localhost:80")) as ws:
        online(ws)


def test_fy_mkp_005_another_key_or_another_machine_is_refused(owner):
    """FY-MKP-005: a signature by another key, a signature naming another machine, a nonce the server never issued
    and a challenge used after it expired are all refused."""
    j, key = key_joined(owner)
    other, _ = key_joined(owner, "other")
    assert refused(owner, signed(Ed25519PrivateKey.generate(), j["node_id"], challenge(owner))) == 401
    assert refused(owner, signed(key, other["node_id"], challenge(owner))) == 401
    assert refused(owner, signed(key, j["node_id"], {"nonce": "made-up", "issued_at": int(time.time())})) == 401
    c = challenge(owner)
    stale = {"nonce": c["nonce"], "issued_at": c["issued_at"] - 1}   # not the time the server issued it at
    assert refused(owner, signed(key, j["node_id"], stale)) == 401


def test_fy_mkp_006_an_expired_challenge_is_refused(owner, monkeypatch):
    """FY-MKP-006: a nonce used after CHALLENGE_TTL is refused."""
    j, key = key_joined(owner)
    c = challenge(owner)
    later = time.time() + agentkey.CHALLENGE_TTL + 1
    monkeypatch.setattr(agentkey.time, "time", lambda: later)
    assert refused(owner, signed(key, j["node_id"], c)) == 401
    monkeypatch.undo()
    with open_signed(owner, signed(key, j["node_id"], challenge(owner))) as ws:
        online(ws)


# ------------------------------------------------------------------ the upgrade
def test_fy_mkp_007_a_bearer_machine_registers_its_key_and_its_credential_stops(owner):
    """FY-MKP-007: an updated agent connects with its bearer credential once and sends its public key: the welcome
    says it is registered, the credential no longer opens the stream (a copied credential.json is refused) nor a
    relay request, and the key does. The audit log records it."""
    j = joined(owner)
    key, public = new_pair()
    with connect(owner, j["credential"]) as ws:
        welcome = online(ws, hello(agent_key=offer(owner, key, j["node_id"])))
        assert welcome["agent_key"] == "registered" and welcome["session_token"]["token"].startswith("fys_")
    row = node_row(j["node_id"])
    assert row.credential_hash is None and row.public_key == public
    assert bearer_refused(owner, j["credential"]) == 401
    assert relay_status(owner, j["credential"]) == 401
    with open_signed(owner, signed(key, j["node_id"], challenge(owner))) as ws:
        online(ws, hello(agent_key={"public_key": public}))
    events = owner.get("/api/audit?action=machine.key_registered").json()["events"]
    assert [e["target"] for e in events] == ["gpu-box"]


def test_fy_mkp_008_a_key_connection_never_registers_another_key(owner):
    """FY-MKP-008: a stream opened with the key cannot swap the key (only a bearer connection registers one), and a key
    another machine holds is not taken: that machine keeps its credential."""
    j, key = key_joined(owner)
    with open_signed(owner, signed(key, j["node_id"], challenge(owner))) as ws:
        welcome = online(ws, hello(agent_key={"public_key": new_pair()[1]}))
        assert "agent_key" not in welcome
    assert node_row(j["node_id"]).public_key == identity.public_key_of(key)
    b = joined(owner, "bearer-box")
    with connect(owner, b["credential"]) as ws:
        welcome = online(ws, hello(agent_key=offer(owner, key, b["node_id"])))
        assert welcome["agent_key"] == "public_key_in_use"
    assert node_row(b["node_id"]).credential_hash is not None and node_row(b["node_id"]).public_key is None


# ------------------------------------------------------------------ session tokens
def test_fy_mkp_009_session_tokens_serve_the_relay_and_never_the_stream(owner, monkeypatch):
    """FY-MKP-009: the session token from the welcome authenticates a relay request (the relay then answers about
    the path, not 401) and the tunnel; it never opens a stream. An expired one, and one of a revoked machine, are
    refused."""
    j, key = key_joined(owner)
    with open_signed(owner, signed(key, j["node_id"], challenge(owner))) as ws:
        token = online(ws, hello(agent_key={"public_key": identity.public_key_of(key)}))["session_token"]["token"]
    assert relay_status(owner, token) != 401
    assert relay_status(owner, "fys_made-up") == 401
    assert bearer_refused(owner, token) == 401
    with pytest.raises(WebSocketDenialResponse) as e:   # the tunnel: past authentication, no such tunnel
        with agent_client(owner).websocket_connect("ws://localhost/agent/v1/tunnel/t1",
                                                   headers={"Authorization": f"Bearer {token}"}):
            pass
    assert e.value.status_code == 404
    later = time.monotonic() + agentkey.SESSION_TTL + 1
    monkeypatch.setattr(agentkey.time, "monotonic", lambda: later)
    assert relay_status(owner, token) == 401
    monkeypatch.undo()
    assert relay_status(owner, token) != 401
    assert owner.post(f"/api/machines/{j['node_id']}/revoke").status_code == 200
    assert relay_status(owner, token) == 401


def test_fy_mkp_010_a_connected_agent_gets_a_new_session_token_before_the_last_expires(owner, monkeypatch):
    """FY-MKP-010: every SESSION_RENEW seconds the stream carries `session_token` with a new token, which works."""
    monkeypatch.setattr(agentkey, "SESSION_RENEW", 0.2)
    j, key = key_joined(owner)
    with open_signed(owner, signed(key, j["node_id"], challenge(owner))) as ws:
        first = online(ws, hello(agent_key={"public_key": identity.public_key_of(key)}))["session_token"]["token"]
        msg = ws.receive_json()
        while msg["type"] != "session_token":
            msg = ws.receive_json()
        assert msg["token"] != first and msg["expires_in"] == 600
        assert relay_status(owner, msg["token"]) != 401


def test_fy_mkp_016_the_replica_binding_name_follows_the_key(owner):
    """FY-MKP-016: a TLS agent's binding name (the name in its replica certificate) comes from its public key once it
    holds one: the welcome that registers the key already names the new binding, which the gateway checks from then
    on, and a machine that joined with a key has one too."""
    from forgeyard.security import replica_tls

    tls = ["workloads", "replica_keys", "replica_guard", "guard_tls"]
    j = joined(owner)
    with connect(owner, j["credential"]) as ws:
        before = online(ws, hello(features=tls))["replica_tls"]["name"]
    key = new_pair()[0]
    with connect(owner, j["credential"]) as ws:
        after = online(ws, hello(features=tls, agent_key=offer(owner, key, j["node_id"])))["replica_tls"]["name"]
    assert before and after and after != before and after.startswith(f"m{j['node_id']}-")
    assert replica_tls.binding_name(node_row(j["node_id"])) == after
    k, key = key_joined(owner)
    with open_signed(owner, signed(key, k["node_id"], challenge(owner))) as ws:
        name = online(ws, hello(features=tls))["replica_tls"]["name"]
    assert name and name == replica_tls.binding_name(node_row(k["node_id"]))


# ------------------------------------------------------------------ AGENT_KEY_REQUIRED
def test_fy_mkp_011_agent_key_required_refuses_every_bearer_credential(owner, monkeypatch):
    """FY-MKP-011: with AGENT_KEY_REQUIRED a bearer credential opens neither the stream (401 bearer_refused) nor a
    relay request, a join without a key is refused before the token is spent, and key machines work as before."""
    b = joined(owner, "bearer-box")
    j, key = key_joined(owner)
    monkeypatch.setenv("AGENT_KEY_REQUIRED", "true")
    get_settings.cache_clear()
    with pytest.raises(WebSocketDenialResponse) as e:
        with connect(owner, b["credential"]):
            pass
    assert e.value.status_code == 401 and e.value.json()["detail"]["code"] == "bearer_refused"
    assert relay_status(owner, b["credential"]) == 401
    token = new_token(owner)["token"]
    r = join(owner, token)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "agent_key_required"
    assert join(owner, token, "keyed-2", public_key=new_pair()[1]).status_code == 200
    with open_signed(owner, signed(key, j["node_id"], challenge(owner))) as ws:
        online(ws)


def test_fy_mkp_012_setup_health_names_the_machines_with_a_bearer_credential(owner, monkeypatch):
    """FY-MKP-012: each machine that still has a bearer credential is a finding `agent-bearer` (a warning, an error
    with AGENT_KEY_REQUIRED), shown on the Machines page; a key machine and a revoked one are not."""
    b = joined(owner, "bearer-box")
    key_joined(owner)
    gone = joined(owner, "gone-box")
    assert owner.post(f"/api/machines/{gone['node_id']}/revoke").status_code == 200

    def findings():
        out = owner.get("/api/advisor").json()["findings"]
        return {f["scope"]: f for f in out if f["id"] == "agent-bearer"}

    found = findings()
    assert set(found) == {f"machine:{b['node_id']}"}
    assert found[f"machine:{b['node_id']}"]["severity"] == "warning"
    assert "machines" in found[f"machine:{b['node_id']}"]["pages"]
    monkeypatch.setenv("AGENT_KEY_REQUIRED", "true")
    get_settings.cache_clear()
    assert findings()[f"machine:{b['node_id']}"]["severity"] == "error"


# ------------------------------------------------------------------ the agent
class Live:
    """A real server on a free port, its owner signed in."""

    def __enter__(self):
        from tests.conftest import OWNER, SETUP_TOKEN
        from tests.ports import held_port
        from tests.test_agent import LiveServer

        self.port = held_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.server = LiveServer(self.port).__enter__()
        _, self.cookie = self.http("POST", "/api/auth/setup",
                                   {"setup_token": SETUP_TOKEN, "username": OWNER[0], "password": OWNER[1]})
        return self

    def __exit__(self, *exc):
        self.server.__exit__(*exc)

    def http(self, method, path, body=None):
        from tests.test_agent import _http

        return _http(self.port, method, path, body, getattr(self, "cookie", None))

    def token(self) -> str:
        return self.http("POST", "/api/machines/join-tokens", {})[0]["token"]

    def join_bearer(self) -> dict:
        return self.http("POST", "/agent/v1/join", {"join_token": self.token(), "protocol": 1, "name": "gpu-box",
                                                    "agent_version": "1.7.0"})[0]

    def status(self, node_id: int) -> str:
        return next(m for m in self.http("GET", "/api/machines")[0]["machines"] if m["id"] == node_id)["status"]

    async def bearer_status(self, credential: str):
        """The HTTP status a stream opened with this bearer credential gets (101: it opened)."""
        import websockets
        from websockets.exceptions import InvalidStatus

        try:
            async with websockets.connect(self.url.replace("http", "ws") + "/agent/v1/stream",
                                          additional_headers={"Authorization": f"Bearer {credential}"}):
                return 101
        except InvalidStatus as e:
            return e.response.status_code


async def _until(cond, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout   # timing: a local server answers within milliseconds; 10 s is slack
    while time.monotonic() < deadline:
        if await asyncio.to_thread(cond):
            return True
        await asyncio.sleep(0.05)
    return False


def test_fy_mkp_013_the_agent_upgrades_from_its_bearer_credential(tmp_path, monkeypatch):
    """FY-MKP-013: a real agent with a 1.7.0 state directory (a bearer credential, no key) makes a key pair (0600),
    registers it on its first connection, removes the credential from credential.json, and connects with the key from
    then on; its relay requests carry the session token. The old credential.json no longer connects."""
    monkeypatch.setenv(SIMULATION_ENV, "1")
    with Live() as live:
        j = live.join_bearer()
        state_dir = tmp_path / "agent"
        state.save(state_dir, {"server": live.url, "node_id": j["node_id"], "name": j["name"],
                               "credential": j["credential"], "ca_fingerprint": None})
        me = Identity.load(state_dir, state.load(state_dir))
        assert stat.S_IMODE((state_dir / identity.KEY_FILE).stat().st_mode) == 0o600

        async def scenario():
            agent = Agent(live.url, me.credential, SimulatedInventory("nvidia-a100x8"),
                          backoff=Backoff(base=0.05, cap=0.2), identity=me)
            run = asyncio.create_task(agent.run())
            try:
                assert await _until(lambda: "credential" not in json.loads(
                    (state_dir / state.CREDENTIAL_FILE).read_text()))
                assert await _until(lambda: live.status(j["node_id"]) == "online")
                assert agent.relay_client._token().startswith("fys_")
                sessions = agent.sessions
                from forgeyard.machines.hub import hub

                hub.get(j["node_id"]).close(4008, "test: reconnect")   # the next connection opens with the key
                assert await _until(lambda: agent.sessions > sessions)
                assert agent._try_key is True and agent.credential is None
                assert await _until(lambda: live.status(j["node_id"]) == "online")
                assert await live.bearer_status(j["credential"]) == 401   # the old credential.json
            finally:
                agent.stop()
                assert await asyncio.wait_for(run, 10) == 0

        asyncio.run(scenario())
        assert node_row(j["node_id"]).public_key == me.public_key


def test_fy_mkp_014_an_agent_whose_registration_answer_was_lost_connects_with_its_key(tmp_path, monkeypatch):
    """FY-MKP-014: the server registered the key but the agent never saw the welcome (its credential.json still has
    the credential): the bearer gets 401, the agent tries its key once, connects and forgets the credential."""
    monkeypatch.setenv(SIMULATION_ENV, "1")
    with Live() as live:
        j = live.join_bearer()
        state_dir = tmp_path / "agent"
        state.save(state_dir, {"server": live.url, "node_id": j["node_id"], "name": j["name"],
                               "credential": j["credential"]})
        me = Identity.load(state_dir, state.load(state_dir))
        from forgeyard.db import Node, new_session

        db = new_session()   # what the lost welcome's hello did on the server
        node = db.get(Node, j["node_id"])
        node.public_key, node.credential_hash = me.public_key, None
        db.commit()
        db.close()

        async def scenario():
            agent = Agent(live.url, me.credential, SimulatedInventory("nvidia-a100x8"),
                          backoff=Backoff(base=0.05, cap=0.2), identity=me)
            run = asyncio.create_task(agent.run())
            try:
                assert await _until(lambda: live.status(j["node_id"]) == "online")
                assert await _until(lambda: "credential" not in json.loads(
                    (state_dir / state.CREDENTIAL_FILE).read_text()))
            finally:
                agent.stop()
                assert await asyncio.wait_for(run, 10) == 0

        asyncio.run(scenario())


def test_fy_mkp_015_a_joined_state_directory_holds_a_key_and_no_credential(tmp_path):
    """FY-MKP-015: `forgeyard agent join` stores the key pair (identity.key, 0600) and credential.json without a
    credential, and the server holds that public key; `--rejoin` makes a new key."""
    from forgeyard.cli import main as cli_main

    with Live() as live:
        state_dir = tmp_path / "agent"
        assert cli_main(["agent", "join", "--server", live.url, "--join-token", live.token(),
                         "--state-dir", str(state_dir)]) == 0
        saved = state.load(state_dir)
        assert "credential" not in saved and saved["identity"] == "key"
        assert stat.S_IMODE((state_dir / identity.KEY_FILE).stat().st_mode) == 0o600
        first = identity.public_key_of(identity.load_key(state_dir))
        assert node_row(saved["node_id"]).public_key == first
        assert cli_main(["agent", "join", "--rejoin", "--server", live.url, "--join-token", live.token(),
                         "--state-dir", str(state_dir)]) == 0
        assert identity.public_key_of(identity.load_key(state_dir)) != first



def _another_ca() -> str:
    """A throwaway CA certificate: another server's."""
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "another CA")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
            .serial_number(1).not_valid_before(now).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(k, hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def test_fy_mkp_017_a_key_agent_says_plainly_that_the_server_is_not_the_one_it_trusts(tmp_path, monkeypatch, caplog):
    """FY-MKP-017: the challenge is a key agent's first request, so a server whose CA is not the pinned one (its data
    lost, or a machine in the middle) is refused there, with the same plain message as on the stream."""
    import logging

    from tests.ports import held_port
    from tests.tls_helpers import LiveTLS
    from tests.waits import until

    monkeypatch.setenv(SIMULATION_ENV, "1")
    port = held_port()
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", str(port))
    get_settings.cache_clear()
    me = Identity(tmp_path, {"node_id": 1, "identity": "key"}, Ed25519PrivateKey.generate())
    caplog.set_level(logging.ERROR, logger="forgeyard.agent")
    with LiveTLS(port) as srv:
        async def connect_once():
            agent = Agent(srv.url, None, SimulatedInventory("nvidia-a100x8"), backoff=Backoff(base=0.05, cap=0.1),
                          ca_pem=_another_ca(), identity=me)
            run = asyncio.create_task(agent.run())
            await until(lambda: "is not the server this agent trusts" in caplog.text, "the refusal in the log")
            agent.stop()
            await asyncio.wait_for(run, 5)
            return agent.sessions

        assert asyncio.run(connect_once()) == 0


# ------------------------------------------------------------------ a proxy that rewrites the Host header
def test_fy_mkp_018_a_key_signed_for_another_host_is_not_registered(owner):
    """FY-MKP-018: behind a proxy that rewrites the Host header, the agent signs the host it dialled and the server
    receives another one: the key is not registered (every key sign-in would fail and the machine would be locked
    out), the machine keeps its credential and stays online, the welcome and Setup health say why with both hosts,
    and the next bearer connection still works. Without the rewrite, the same agent's key is registered."""
    j = joined(owner)
    key = new_pair()[0]
    with connect(owner, j["credential"]) as ws:
        welcome = online(ws, hello(agent_key=offer(owner, key, j["node_id"], host="forgeyard.example.com")))
        assert welcome["agent_key"] == "host_mismatch" and "forgeyard.example.com" in welcome["agent_key_detail"]
        assert machine(owner, j["node_id"])["status"] == "online"
    row = node_row(j["node_id"])
    assert row.credential_hash is not None and row.public_key is None
    found = [f for f in owner.get("/api/advisor").json()["findings"] if f["id"] == "agent-bearer"]
    assert len(found) == 1 and found[0]["scope"] == f"machine:{j['node_id']}" and found[0]["severity"] == "warning"
    assert "'forgeyard.example.com'" in found[0]["detail"] and "'localhost'" in found[0]["detail"]
    with connect(owner, j["credential"]) as ws:
        assert online(ws, hello(agent_key=offer(owner, key, j["node_id"])))["agent_key"] == "registered"
    assert node_row(j["node_id"]).public_key == identity.public_key_of(key)


def test_fy_mkp_019_a_key_offered_without_a_valid_proof_is_not_registered(owner):
    """FY-MKP-019: a public key alone, a proof signed by another key, and a proof whose challenge was already used
    leave the machine on its credential, each with its reason."""
    j = joined(owner)
    key = new_pair()[0]

    def answer(agent_key) -> str:
        with connect(owner, j["credential"]) as ws:
            return online(ws, hello(agent_key=agent_key))["agent_key"]

    assert answer({"public_key": identity.public_key_of(key)}) == "no_proof"
    forged = {**offer(owner, Ed25519PrivateKey.generate(), j["node_id"]), "public_key": identity.public_key_of(key)}
    assert answer(forged) == "bad_signature"
    used = offer(owner, key, j["node_id"])
    with connect(owner, j["credential"]) as ws:
        online(ws, hello(agent_key=used))
    row = node_row(j["node_id"])
    assert row.public_key == identity.public_key_of(key)   # the first use registered it
    k = joined(owner, "second")
    assert bearer_refused(owner, j["credential"]) == 401
    with connect(owner, k["credential"]) as ws:   # the same proof again, for another machine: the nonce is spent
        assert online(ws, hello(agent_key={**used, "public_key": new_pair()[1]}))["agent_key"] == "challenge_refused"
    assert node_row(k["node_id"]).credential_hash is not None


def test_fy_mkp_020_a_key_sign_in_through_a_host_rewrite_is_refused_with_the_reason(owner):
    """FY-MKP-020: a key machine whose stream reaches the server with another Host header than the one it signed gets
    401 host_mismatch, whose message names both hosts."""
    j, key = key_joined(owner)
    c = challenge(owner)
    sig = _b64(key.sign(auth_message(j["node_id"], "forgeyard.example.com", c["nonce"], c["issued_at"])))
    header = (f"Forgeyard-Key node={j['node_id']}, nonce={c['nonce']}, ts={c['issued_at']}, sig={sig}, "
              "host=forgeyard.example.com")
    with pytest.raises(WebSocketDenialResponse) as e:
        with open_signed(owner, {"Authorization": header}):
            pass
    detail = e.value.json()["detail"]
    assert e.value.status_code == 401 and detail["code"] == "host_mismatch"
    assert "'forgeyard.example.com'" in detail["message"] and "'localhost'" in detail["message"]


class HostRewritingProxy:
    """A TCP proxy that sets the Host header of each connection's first request to the server's own address, as a
    proxy without passHostHeader does."""

    def __init__(self, target_port: int):
        import socket
        import threading

        self.target_port = target_port
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        import socket
        import threading

        while True:
            try:
                client, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client, socket), daemon=True).start()

    def _serve(self, client, socket):
        import re
        import threading

        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = client.recv(65536)
            if not chunk:
                client.close()
                return
            buf += chunk
        buf = re.sub(rb"(?im)^host:[^\r\n]*", f"Host: 127.0.0.1:{self.target_port}".encode(), buf, count=1)
        upstream = socket.create_connection(("127.0.0.1", self.target_port))
        upstream.sendall(buf)

        def pump(a, b):
            try:
                while data := a.recv(65536):
                    b.sendall(data)
            except OSError:
                pass
            finally:
                for s in (a, b):
                    try:
                        s.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

        threading.Thread(target=pump, args=(upstream, client), daemon=True).start()
        pump(client, upstream)

    def close(self):
        self.sock.close()


def test_fy_mkp_021_an_agent_behind_a_host_rewriting_proxy_keeps_its_credential(tmp_path, monkeypatch, caplog):
    """FY-MKP-021: a real agent with a bearer credential reaches the server through a proxy that rewrites the Host
    header: it stays online on its credential (credential.json keeps it, the server has no key for it), logs why, and
    reconnects with the credential. With AGENT_KEY_REQUIRED the same agent stops with a plain error instead of
    retrying forever."""
    import logging

    monkeypatch.setenv(SIMULATION_ENV, "1")
    caplog.set_level(logging.WARNING, logger="forgeyard.agent")
    with Live() as live:
        proxy = HostRewritingProxy(live.port)
        j = live.join_bearer()
        via = f"http://127.0.0.1:{proxy.port}"
        state_dir = tmp_path / "agent"
        state.save(state_dir, {"server": via, "node_id": j["node_id"], "name": j["name"],
                               "credential": j["credential"]})
        me = Identity.load(state_dir, state.load(state_dir))

        async def scenario():
            agent = Agent(via, me.credential, SimulatedInventory("nvidia-a100x8"),
                          backoff=Backoff(base=0.05, cap=0.2), identity=me)
            run = asyncio.create_task(agent.run())
            try:
                assert await _until(lambda: live.status(j["node_id"]) == "online")
                assert await _until(lambda: "host_mismatch" in caplog.text)
                sessions = agent.sessions
                from forgeyard.machines.hub import hub

                hub.get(j["node_id"]).close(4008, "test: reconnect")
                assert await _until(lambda: agent.sessions > sessions)
                assert await _until(lambda: live.status(j["node_id"]) == "online")
                assert agent._try_key is False
            finally:
                agent.stop()
                assert await asyncio.wait_for(run, 10) == 0

        try:
            asyncio.run(scenario())
            assert json.loads((state_dir / state.CREDENTIAL_FILE).read_text())["credential"] == j["credential"]
            row = node_row(j["node_id"])
            assert row.public_key is None and row.credential_hash is not None

            monkeypatch.setenv("AGENT_KEY_REQUIRED", "true")
            get_settings.cache_clear()
            caplog.clear()

            async def refused_run():
                agent = Agent(via, me.credential, SimulatedInventory("nvidia-a100x8"),
                              backoff=Backoff(base=0.05, cap=0.2), identity=me)
                return await asyncio.wait_for(agent.run(), 10)

            assert asyncio.run(refused_run()) == 3
            assert "AGENT_KEY_REQUIRED" in caplog.text
        finally:
            proxy.close()
