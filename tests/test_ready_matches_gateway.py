"""A deployment's ready count is what the gateway uses (1.7.0, #442; FY-RDY-*). A replica healthy on its machine that
the gateway does not use (its address refused, or the server cannot reach it, with no tunnel) is not ready: the
deployment's `readiness`, its routing and Try it give the same count, and the reason. Real API over HTTP; real TCP
checks; a real agent tunnel client for the tunnelled case."""

import asyncio
import socket

import pytest

from forgeyard.machines import reachability
from forgeyard.machines.hub import hub
from tests.gateway_helpers import make_ready
from tests.test_multimodal import KEYS
from tests.test_scheduler import deploy, seed_catalog
from tests.test_tunnel import FarAgent, far, set_port, set_reach_via  # noqa: F401 (far: the fixture)
from tests.waits import wait_until
from tests.workload_helpers import PROCESS_OK, make_node


@pytest.fixture(autouse=True)
def fresh():
    reachability.reset()
    yield
    reachability.reset()


def deployment(owner) -> dict:
    [d] = [d for d in owner.get("/api/deployments").json()["deployments"] if d["name"] == "chat"]
    return owner.get(f"/api/deployments/{d['id']}").json()["deployment"]


def routing_ready(d: dict) -> tuple[int, int]:
    """What Routing and fallback shows for the deployment's own target: ready / replicas."""
    [own] = [t for t in d["routing"]["targets"] if t["kind"] == "local" and t["deployment"]["id"] == d["id"]]
    return own["deployment"]["ready"], own["deployment"]["replicas"]


def try_it(owner, d: dict):
    return owner.post(f"/api/deployments/{d['id']}/try", json={"input": "hello"})


def test_fy_rdy_001_a_refused_replica_without_the_tunnel_is_not_ready_anywhere(owner, far):  # noqa: F811
    """FY-RDY-001: the only replica is healthy, its address refused, its machine set to `direct`: 1 healthy, 0 ready
    with the reason address_refused; routing 0/1; Try it 409 not_ready with the same reason (it was 1/1, 0/1 and
    a 409 without a reason)."""
    set_reach_via(far.node_id, "direct")
    d = deployment(owner)
    assert d["readiness"] == {"healthy": 1, "ready": 0,
                              "unused": [{"replica": 0, "machine": "far-box", "reason": "address_refused"}]}
    assert routing_ready(d) == (0, 1)
    r = try_it(owner, d)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "not_ready" and r.json()["detail"]["reason"] == "address_refused"


def test_fy_rdy_002_through_the_tunnel_the_same_replica_is_ready_everywhere(owner, far):  # noqa: F811
    """FY-RDY-002: the same refused replica, its agent with the tunnel and its machine on `auto`: 1 healthy, 1 ready,
    no reason; routing 1/1; Try it answers 200 through the tunnel. Set to `direct`: back to 0 ready, with the reason.
    An accepted address the server cannot reach, on `auto`: through the tunnel, ready again."""
    with FarAgent(far.port, far.credential, far.uid, far.engine) as agent:
        wait_until(lambda: hub.get(far.node_id) is not None, "the agent is connected", 10)
        set_reach_via(far.node_id, "auto")
        d = deployment(owner)
        assert d["readiness"] == {"healthy": 1, "ready": 1, "unused": []}
        assert routing_ready(d) == (1, 1)
        [e] = d["endpoints"]
        assert e["ready"] is True and e["tunnel"] is True
        r = try_it(owner, d)
        assert r.status_code == 200, r.text
        assert agent.opened >= 1

        set_reach_via(far.node_id, "direct")
        d = deployment(owner)
        assert d["readiness"]["ready"] == 0 and [u["reason"] for u in d["readiness"]["unused"]] == ["address_refused"]
        assert routing_ready(d) == (0, 1)
        assert try_it(owner, d).json()["detail"]["code"] == "not_ready"

        # An accepted address the server cannot reach: on `auto` through the tunnel again, so ready.
        set_port(far.uid, host_port=free_port(), address="127.0.0.1")   # nothing listens there
        set_reach_via(far.node_id, "auto")
        asyncio.run(reachability.probe_once())
        asyncio.run(reachability.probe_once())
        assert reachability.unreachable(far.uid) is not None
        d = deployment(owner)
        assert d["readiness"] == {"healthy": 1, "ready": 1, "unused": []}
        assert routing_ready(d) == (1, 1)
        assert try_it(owner, d).status_code == 200


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_fy_rdy_003_a_replica_the_server_cannot_reach_is_not_ready_anywhere(owner):
    """FY-RDY-003: the only replica is healthy and its address accepted, but the server's checks fail twice: 1 healthy,
    0 ready with the reason unreachable; its row says unreachable and not ready; routing 0/1; Try it 409 not_ready
    with the reason (before: 1/1 everywhere, and Try it a 502). Once the server reaches it: 1 ready again."""
    seed_catalog()
    port = free_port()
    node_id = make_node("gpu-02", allowlist=[4], features=KEYS,
                        runtime_info={**PROCESS_OK, "ports": {"low": 1, "high": 65535}})
    deploy(owner, "chat", "qwen3-4b", "vllm", params={"share": "vram", "context": 4096})
    make_ready("chat", [(node_id, port, "secret-chat")])
    asyncio.run(reachability.probe_once())
    assert deployment(owner)["readiness"]["ready"] == 1   # one failed check is not a finding
    asyncio.run(reachability.probe_once())

    d = deployment(owner)
    assert d["readiness"] == {"healthy": 1, "ready": 0,
                              "unused": [{"replica": 0, "machine": "gpu-02", "reason": "unreachable"}]}
    [e] = d["endpoints"]
    assert e["ready"] is False and e["unreachable"]["error"]
    assert routing_ready(d) == (0, 1)
    r = try_it(owner, d)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "not_ready" and r.json()["detail"]["reason"] == "unreachable"

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))
        listener.listen()
        asyncio.run(reachability.probe_once())
    d = deployment(owner)
    assert d["readiness"] == {"healthy": 1, "ready": 1, "unused": []}
    assert routing_ready(d) == (1, 1)
