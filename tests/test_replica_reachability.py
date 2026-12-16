"""Whether the server reaches each ready replica (1.6.10, #437; FY-RCH-*): a replica healthy on its machine whose
port the server cannot connect to (a firewall or NAT in between) is shown in Setup health, on the deployment's page
and in the gateway's 502, after two failed checks in a row; it clears when the server reaches it again. Checks
are real TCP connections to the port the gateway dials."""

import asyncio
import logging
import socket

import pytest

from forgeyard.machines import reachability
from tests.gateway_helpers import api_client, make_ready, new_key, set_state
from tests.test_multimodal import KEYS
from tests.test_scheduler import deploy, seed_catalog
from tests.workload_helpers import PROCESS_OK, make_node


@pytest.fixture(autouse=True)
def fresh():
    reachability.reset()
    yield
    reachability.reset()


def free_port() -> int:
    """A loopback port nothing listens on (connections to it are refused)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def chat(owner):
    """A chat deployment with one ready replica on gpu-02, published on a loopback port nothing listens on."""
    seed_catalog()
    port = free_port()
    node_id = make_node("gpu-02", allowlist=[4], features=KEYS,
                        runtime_info={**PROCESS_OK, "ports": {"low": 1, "high": 65535}})
    deploy(owner, "chat", "qwen3-4b", "vllm", params={"share": "vram", "context": 4096})
    [uid] = make_ready("chat", [(node_id, port, "secret-chat")])
    return node_id, uid, port


def check() -> None:
    asyncio.run(reachability.probe_once())


def findings(owner) -> list:
    return [f for f in owner.get("/api/advisor").json()["findings"] if f["id"] == "replica-unreachable"]


def endpoint(owner) -> dict:
    [d] = [d for d in owner.get("/api/deployments").json()["deployments"] if d["name"] == "chat"]
    [e] = d["endpoints"]
    return e


def ask(owner, key):
    return api_client(owner, key).post("/v1/chat/completions",
                                       json={"model": "chat", "messages": [{"role": "user", "content": "hello"}]})


def test_fy_rch_001_a_replica_the_server_cannot_reach_is_shown_and_clears(owner, chat, caplog):
    """FY-RCH-001: the replica is healthy, and connections to its port are refused. One failed check shows nothing
    (a lost attempt is not a finding). After the second: one Setup health error scoped to its machine that names
    the address and port, the deployment's endpoint marked `unreachable` and (1.7.0, #442) not ready, a 502 from /v1
    that names the address, and one warning in the log. When something listens on the port, the next check clears
    all of it."""
    node_id, uid, port = chat
    key = new_key(owner, "caller")["key"]
    check()
    assert findings(owner) == [] and "unreachable" not in endpoint(owner)
    with caplog.at_level(logging.WARNING, logger="forgeyard"):
        check()
        check()   # still failing: not logged again
    [f] = findings(owner)
    assert f["severity"] == "error" and f["scope"] == f"machine:{node_id}"
    assert f"127.0.0.1 port {port}" in f["detail"]
    e = endpoint(owner)
    # 1.7.0 (#442): not ready either: the deployment's page, its routing and Try it do not count it
    assert e["ready"] is False and e["unreachable"]["error"] and e["unreachable"]["since"]
    assert len([r for r in caplog.records if "cannot reach" in r.getMessage()]) == 1
    r = ask(owner, key)
    assert r.status_code == 502, r.text
    assert r.json()["error"]["code"] == "upstream_unreachable"
    assert f"127.0.0.1:{port}" in r.json()["error"]["message"]

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))
        listener.listen()
        check()
    assert findings(owner) == [] and "unreachable" not in endpoint(owner)
    assert reachability.unreachable(uid) is None


def test_fy_rch_002_only_ready_replicas_are_checked(owner, chat):
    """FY-RCH-002: once the replica is no longer ready (it restarts), it is not checked and its failed checks are
    dropped: no finding stays behind for a replica the gateway does not use."""
    _, uid, _ = chat
    check()
    check()
    assert reachability.unreachable(uid) is not None and len(findings(owner)) == 1
    set_state("chat", 0, "starting")
    check()
    assert reachability.unreachable(uid) is None and findings(owner) == []


def test_fy_rch_003_a_reached_replica_shows_nothing(owner, chat):
    """FY-RCH-003: the server reaches the replica's port: no finding, no mark, however many checks."""
    _, uid, port = chat
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))
        listener.listen(8)
        for _ in range(3):
            check()
    assert findings(owner) == [] and "unreachable" not in endpoint(owner)
    assert reachability.unreachable(uid) is None
