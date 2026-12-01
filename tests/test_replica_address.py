"""Where the gateway may send a replica's traffic (1.6.5, security; FY-RAD-*): the server dials a replica only on
an IP address that is its machine's own connection address (or inside REPLICA_NETWORKS), on a port inside the
range the agent announced, and builds the URL from those parts. A refused report keeps no address, is logged and
shown in Setup health, and is decided again at the machine's next hello. Honest agents (any version since 1.4.0)
report their own end of the connection, which passes: on the LAN, on the server's own host and behind an SSH
tunnel that ends on the server's host."""

import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from forgeyard.config import Settings, get_settings
from forgeyard.db import Node, Replica, Workload, new_session
from forgeyard.gateway import replicas as greplicas
from forgeyard.machines import agent_api
from forgeyard.machines.messages import StatusIn
from forgeyard.security import replica_tls
from tests.gateway_helpers import api_client, make_ready, new_key
from tests.machines_helpers import bearer, hello, joined
from tests.test_multimodal import KEYS
from tests.test_scheduler import deploy, seed_catalog
from tests.workload_helpers import PROCESS_OK, make_node

PEER = "10.0.0.9"          # the address make_node's machine connects from
RANGE = {"low": 31000, "high": 31009}


@pytest.fixture()
def chat(owner):
    """A chat deployment with one ready replica on a machine elsewhere on the LAN (it connects from 10.0.0.9 and
    announced ports 31000-31009), and a /v1 client whose replica requests are caught, never sent."""
    seed_catalog()
    node_id = make_node("gpu-02", allowlist=[4], features=KEYS, runtime_info={**PROCESS_OK, "ports": RANGE})
    deploy(owner, "chat", "qwen3-4b", "vllm", params={"share": "vram", "context": 4096})
    [uid] = make_ready("chat", [(node_id, 31000, "secret-chat")])
    return node_id, uid


def report(node_id: int, uid: str, address: str, host_port: int = 31000) -> None:
    """What the machine's agent says of its replica, through the handler of its WebSocket."""
    msg = StatusIn.model_validate({"v": 1, "type": "status", "replicas": [{
        "id": uid, "generation": 1, "state": "healthy",
        "ports": [{"name": "http", "port": 8000, "host_port": host_port, "address": address}]}]})
    db = new_session()
    try:
        assert agent_api._status(db, node_id, msg) is not None
    finally:
        db.close()


def stored(uid: str) -> dict:
    db = new_session()
    try:
        return db.scalar(select(Replica).where(Replica.uid == uid)).ports[0]
    finally:
        db.close()


def caught(monkeypatch) -> list:
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "hi"}}],
                                         "usage": {}})

    mock = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(greplicas, "client", lambda: mock)
    return seen


def ask(owner, key):
    return api_client(owner, key).post("/v1/chat/completions",
                                       json={"model": "chat", "messages": [{"role": "user", "content": "hello"}]})


def refused_findings(owner) -> list:
    return [f for f in owner.get("/api/advisor").json()["findings"] if f["id"] == "replica-address-refused"]


def test_fy_rad_001_a_machine_cannot_send_the_gateway_elsewhere(owner, chat, monkeypatch, caplog):
    """FY-RAD-001: a machine's agent reports, for its ready replica, an address with a path and a query in it,
    a loopback address, a link-local address, user info, another host on the LAN and a port outside
    its range: the server keeps none of them as an address, so /v1 sends nothing anywhere (503, no request), and
    each refusal is logged once and shown as one error per machine in Setup health. Its own connection address
    on a port of its range is dialled, at exactly that host and port, with the request's own path."""
    node_id, uid = chat
    seen = caught(monkeypatch)
    key = new_key(owner, "caller")["key"]
    bad = [("10.0.0.7/v2/other?x=#", 31000), ("127.0.0.1", 31000), ("169.254.169.254", 31000),
           ("user@10.0.0.9", 31000), ("10.0.0.8", 31000), (PEER, 6379)]
    for address, port in bad:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="forgeyard"):
            report(node_id, uid, address, port)
            report(node_id, uid, address, port)   # the same report again: logged once
        p = stored(uid)
        assert p["address"] is None and p["reported"] == address and p["refused"], (address, p)
        assert len([r for r in caplog.records if "will not dial" in r.getMessage()]) == 1, address
        r = ask(owner, key)
        assert r.status_code == 503, (address, r.status_code, r.text)
        assert "does not dial the address" in r.json()["error"]["message"]
        assert seen == [], (address, [str(x.url) for x in seen])
        [f] = refused_findings(owner)
        assert f["severity"] == "error" and f["scope"] == f"machine:{node_id}" and not f["snoozable"]
    report(node_id, uid, PEER, 31009)
    assert stored(uid) == {"name": "http", "port": 8000, "host_port": 31009, "address": PEER}
    assert ask(owner, key).status_code == 200
    [sent] = seen
    assert (sent.url.scheme, sent.url.host, sent.url.port, sent.url.raw_path) == \
        ("http", PEER, 31009, b"/v1/chat/completions")
    assert refused_findings(owner) == []


def test_fy_rad_002_replica_networks_admit_another_address(owner, chat, monkeypatch):
    """FY-RAD-002: an agent publishing on another address than it connects from (FORGEYARD_BIND_ADDRESS, NAT) is
    dialled once that address is inside REPLICA_NETWORKS (a network or a bare address); an address outside it
    stays refused. A value that is not an address or a network stops the start."""
    node_id, uid = chat
    report(node_id, uid, "10.8.0.5")
    assert stored(uid)["address"] is None
    monkeypatch.setenv("REPLICA_NETWORKS", "10.8.0.0/24, 192.0.2.7")
    get_settings.cache_clear()
    for address in ("10.8.0.5", "192.0.2.7"):
        report(node_id, uid, address)
        assert stored(uid)["address"] == address and "refused" not in stored(uid)
    for outside in ("10.8.1.5", "10.8.0.5/admin", "10.8.0.5:22"):
        report(node_id, uid, outside)
        assert stored(uid)["address"] is None and stored(uid)["reported"] == outside, outside
    for bad in ("10.8.0.0/33", "intranet", "10.8.0.0/24,example.org"):
        with pytest.raises(ValidationError, match="REPLICA_NETWORKS"):
            Settings(replica_networks=bad)


def test_fy_rad_003_loopback_only_from_the_servers_own_host(owner, monkeypatch):
    """FY-RAD-003: 127.0.0.1 is accepted from a machine whose connection comes from the server's host (an agent on
    that host, or one behind an SSH tunnel ending there: both connect from 127.0.0.1) and refused from a machine
    elsewhere. An agent before 1.4.2 announces no port range: its ports are not compared with one."""
    seed_catalog()
    here = make_node("here", allowlist=[4], features=KEYS)       # no "ports" in runtime_info: an older agent
    db = new_session()
    try:
        db.get(Node, here).ip = "127.0.0.1"
        db.commit()
    finally:
        db.close()
    deploy(owner, "chat", "qwen3-4b", "vllm", params={"share": "vram", "context": 4096})
    [uid] = make_ready("chat", [(here, 31000, "s")])
    report(here, uid, "127.0.0.1", 47000)
    assert stored(uid)["address"] == "127.0.0.1"
    db = new_session()
    try:
        db.get(Node, here).ip = "10.0.0.9"
        db.commit()
    finally:
        db.close()
    report(here, uid, "127.0.0.1", 47000)
    assert stored(uid)["address"] is None and "10.0.0.9" in stored(uid)["refused"]
    db = new_session()
    try:
        db.get(Node, here).ip = "unknown"     # no address known for the connection: nothing matches it
        db.commit()
    finally:
        db.close()
    for address in ("unknown", "127.0.0.1"):
        report(here, uid, address, 47000)
        assert stored(uid)["address"] is None, address


def test_fy_rad_004_decided_from_the_real_connection_and_again_at_each_hello(owner, monkeypatch):
    """FY-RAD-004: over the agent WebSocket, the peer is the address the machine connects from, through
    TRUSTED_PROXIES (an agent behind the documented reverse proxy is known by its own address, not the proxy's).
    A stored port is decided again at the next hello: refused when the machine now connects from elsewhere, and
    accepted again when it is back."""
    monkeypatch.setenv("TRUSTED_PROXIES", "127.0.0.1")
    get_settings.cache_clear()
    j = joined(owner)

    def hello_from(ip: str) -> None:
        c = TestClient(owner.app, base_url="http://localhost", client=("127.0.0.1", 50001))
        with c.websocket_connect("ws://localhost/agent/v1/stream",
                                 headers={**bearer(j["credential"]), "X-Forwarded-For": ip}) as ws:
            ws.send_json(hello(features=["workloads"], runtimes=["process"],
                               runtime_info={"process": {"ok": True}, "ports": RANGE}))
            assert ws.receive_json()["type"] == "welcome"

    hello_from("192.0.2.10")
    db = new_session()
    try:
        node = db.get(Node, j["node_id"])
        assert node.ip == "192.0.2.10"
        w = Workload(name="svc", kind="service", runtime="process", spec={"name": "svc"}, desired_state="running")
        db.add(w)
        db.flush()
        r = Replica(workload_id=w.id, ordinal=0, generation=1, state="running", gpus=[], node_id=node.id,
                    ports=[{"name": "http", "port": None, "host_port": 31001, "address": "192.0.2.10"}])
        db.add(r)
        db.commit()
        uid = r.uid
    finally:
        db.close()
    hello_from("192.0.2.11")
    assert stored(uid)["address"] is None and stored(uid)["reported"] == "192.0.2.10"
    hello_from("192.0.2.10")
    assert stored(uid) == {"name": "http", "port": None, "host_port": 31001, "address": "192.0.2.10"}


def test_fy_rad_005_the_url_is_built_from_an_ip_address_and_a_port():
    """FY-RAD-005: the gateway's URL for a replica is made from its parts: an IP address (IPv6 in brackets) and a
    port, never from text that could carry a path, a query or user info; anything else is not dialled."""
    from types import SimpleNamespace

    old = SimpleNamespace(node=SimpleNamespace(features=["workloads"], id=3, credential_hash="x"))
    assert replica_tls.dial(old, {"address": "10.0.0.5", "host_port": 30001}) == ("http://10.0.0.5:30001", None)
    assert replica_tls.dial(old, {"address": "fd00::5", "host_port": 9})[0] == "http://[fd00::5]:9"
    for text in ("10.0.0.7/v2/other?x=#", "user@10.0.0.5", "10.0.0.5:22", "intranet.example", "", None):
        assert replica_tls.dial(old, {"address": text, "host_port": 30001}) is None, text
