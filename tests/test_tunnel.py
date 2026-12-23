"""The reverse tunnel (1.7.0, #194; FY-TUN-*): a replica the server cannot connect to (its port refused by the address
guard, or unreachable) is reached through connections its agent opens to the server. Real server over real HTTP and
WebSocket, a real agent tunnel client, a real key guard in front of a fake engine."""

import asyncio
import json
import threading

import httpx
import pytest
from websockets.asyncio.client import connect

from forgeyard.agent.tunnel import TunnelClient
from forgeyard.agent.workloads.guard import Guard
from forgeyard.db import Node, Replica, new_session
from forgeyard.machines import reachability, tunnel
from forgeyard.machines.hub import hub
from tests.gateway_helpers import FakeEngine, make_ready, new_key
from tests.conftest import add_user, sign_in
from tests.machines_helpers import hello, joined
from tests.ports import held_port
from tests.test_agent import LiveServer
from tests.test_scheduler import deploy, seed_catalog
from tests.waits import wait_until
from tests.workload_helpers import make_node

SECRET = "secret-far"
FEATURES = ["workloads", "replica_keys", "replica_guard", "tunnel"]


class FarAgent:
    """An agent behind NAT: its stream (hello, then only `tunnel_open` is acted on) and its tunnel client, which
    hands requests to a real key guard for replica `uid` in front of `engine`. Its own event loop in a thread."""

    def __init__(self, port: int, credential: str, uid: str, engine: FakeEngine, features=FEATURES, ssl_context=None):
        self.port, self.credential, self.uid, self.engine, self.features = port, credential, uid, engine, features
        self.ssl_context = ssl_context   # the guard's TLS (an agent from 1.4.5 serves its guards with it)
        self.opened = 0
        self.loop = asyncio.new_event_loop()
        self.stop = None
        self.ready = threading.Event()
        self.thread = threading.Thread(target=lambda: self.loop.run_until_complete(self.main()), daemon=True)

    async def main(self):
        self.stop = asyncio.Event()
        guard = Guard(listen=("127.0.0.1", 0), upstream=("127.0.0.1", self.engine.port), key=SECRET,
                      name="far #0", ssl_context=self.ssl_context)
        await guard.start()
        guard.listen = guard._server.sockets[0].getsockname()[:2]   # bound to port 0: the port it got, which the client dials
        sup = type("Sup", (), {"guards": {self.uid: [guard]}})()
        self.client = TunnelClient(f"http://127.0.0.1:{self.port}", None, self.credential, sup)
        tasks = set()
        async with connect(f"ws://127.0.0.1:{self.port}/agent/v1/stream",
                           additional_headers={"Authorization": f"Bearer {self.credential}"}) as ws:
            tunnel_on = "tunnel" in self.features   # declared as an agent does it (runtime_info, not features)
            await ws.send(json.dumps(hello(features=[f for f in self.features if f != "tunnel"],
                                           runtime_info={"tunnel": True} if tunnel_on else {})))
            assert json.loads(await ws.recv())["type"] == "welcome"
            self.ready.set()
            while not self.stop.is_set():
                try:
                    data = json.loads(await asyncio.wait_for(ws.recv(), 0.2))
                except asyncio.TimeoutError:
                    continue
                if data.get("type") == "tunnel_open":
                    self.opened += 1
                    t = asyncio.create_task(self.client.open(data["tunnel"]))
                    tasks.add(t)
                    t.add_done_callback(tasks.discard)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.client.aclose()
        await guard.close()

    def __enter__(self):
        self.thread.start()
        assert self.ready.wait(10), "the agent did not connect"
        return self

    def __exit__(self, *exc):
        self.loop.call_soon_threadsafe(self.stop.set)
        self.thread.join(10)


def set_port(uid: str, **port) -> None:
    db = new_session()
    try:
        r = db.query(Replica).filter(Replica.uid == uid).one()
        r.ports = [{"name": "http", "port": 8080, **port}]
        db.commit()
    finally:
        db.close()


def set_reach_via(node_id: int, mode: str) -> None:
    db = new_session()
    try:
        db.get(Node, node_id).reach_via = mode
        db.commit()
    finally:
        db.close()


@pytest.fixture()
def far(owner):
    """A live server; a machine joined from far away with a ready chat replica whose port the server refused (the
    agent seemed to connect from a proxy's address); a key to call it with."""
    seed_catalog()
    port = held_port()
    make_node("gpu-02", allowlist=[4], features=("workloads", "models", "replica_keys"))
    deploy(owner, "chat", "qwen3-4b", "vllm", params={"share": "vram", "context": 4096})
    m = joined(owner, "far-box")
    engine = FakeEngine("chat", secret=SECRET)
    [uid] = make_ready("chat", [(m["node_id"], 1, SECRET)])
    set_port(uid, host_port=31000, address=None, refused="not the machine's address", reported="10.9.9.9")
    key = new_key(owner, "caller")["key"]
    tunnel.tunnels.reset()
    with LiveServer(port):
        w = type("Far", (), {})()
        w.port, w.node_id, w.credential, w.uid, w.engine, w.key = port, m["node_id"], m["credential"], uid, engine, key
        yield w
    tunnel.tunnels.reset()
    engine.close()


def ask(w, stream=False, timeout=20):
    return httpx.post(f"http://127.0.0.1:{w.port}/v1/chat/completions", timeout=timeout,
                      headers={"Authorization": f"Bearer {w.key}"},
                      json={"model": "chat", "stream": stream, "messages": [{"role": "user", "content": "hello"}]})


def test_fy_tun_001_a_refused_replica_answers_through_its_agents_tunnel(far):
    """FY-TUN-001: the replica's port was refused, so before 1.7 the gateway had no replica (503). With an agent that
    declares the tunnel, /v1 answers 200, plain and streamed; the engine gets the replica's key (the guard checked it);
    the second request reuses the first tunnel (one `tunnel_open`)."""
    with FarAgent(far.port, far.credential, far.uid, far.engine) as agent:
        wait_until(lambda: hub.get(far.node_id) is not None, "the agent is connected", 10)
        r = ask(far)
        assert r.status_code == 200, r.text
        assert r.json()["choices"][0]["message"]["content"]
        r = ask(far, stream=True)
        assert r.status_code == 200 and "data: [DONE]" in r.text
        assert agent.opened == 1
        assert agent.client.served == 2
        assert [s["body"]["stream"] for s in far.engine.seen] == [False, True]   # the bodies came through whole
        assert all(s["auth"] == f"Bearer {SECRET}" for s in far.engine.seen)


def test_fy_tun_002_an_agent_without_the_tunnel_is_not_asked(far):
    """FY-TUN-002 (rule 1): an agent before 1.7 never gets `tunnel_open`; the refused replica stays unreachable as
    before (503, no ready replica)."""
    with FarAgent(far.port, far.credential, far.uid, far.engine, features=FEATURES[:-1]) as agent:
        wait_until(lambda: hub.get(far.node_id) is not None, "the agent is connected", 10)
        r = ask(far)
        assert r.status_code == 503, r.text
        assert agent.opened == 0 and far.engine.seen == []


def test_fy_tun_003_reach_via_forces_or_forbids_the_tunnel(far):
    """FY-TUN-003: `direct` never tunnels (the refused replica: 503); `tunnel` always does, even for an address the
    server accepted but cannot connect to."""
    with FarAgent(far.port, far.credential, far.uid, far.engine) as agent:
        wait_until(lambda: hub.get(far.node_id) is not None, "the agent is connected", 10)
        set_reach_via(far.node_id, "direct")
        assert ask(far).status_code == 503
        assert agent.opened == 0
        set_reach_via(far.node_id, "tunnel")
        set_port(far.uid, host_port=held_port(), address="127.0.0.1")   # nothing listens there
        assert ask(far).status_code == 200
        assert agent.opened == 1
        assert far.uid not in reachability.targets()   # the server's reachability checks leave it alone


def test_fy_tun_004_a_replica_the_agent_does_not_run_is_an_error_not_a_hang(far):
    """FY-TUN-004: the agent answers `error` for a replica it does not run; the gateway reports the replica
    unreachable (502) at once and the tunnel stays usable."""
    with FarAgent(far.port, far.credential, "someone-else", far.engine) as agent:
        wait_until(lambda: hub.get(far.node_id) is not None, "the agent is connected", 10)
        r = ask(far)
        assert r.status_code == 502, r.text
        assert ask(far).status_code == 502
        assert agent.opened == 1 and far.engine.seen == []


def test_fy_tun_005_who_may_open_a_tunnel(far, owner):
    """FY-TUN-005: a tunnel connection needs the machine's credential and an id the server asked that machine for;
    a browser (Origin header) is refused."""
    other = joined(owner, "other-box")
    url = f"ws://127.0.0.1:{far.port}{tunnel.TUNNEL_PATH}/"

    async def attempt(tid, credential, origin=None):
        headers = {"Authorization": f"Bearer {credential}", **({"Origin": "http://x"} if origin else {})}
        try:
            async with connect(url + tid, additional_headers=headers, open_timeout=5):
                return 101
        except Exception as e:  # InvalidStatus
            return getattr(getattr(e, "response", None), "status_code", None)

    async def scenario():
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        tunnel.tunnels.waiting["wanted"] = (far.node_id, fut)
        try:
            return [await attempt("nope", far.credential), await attempt("wanted", "bad-credential"),
                    await attempt("wanted", other["credential"]), await attempt("wanted", far.credential, origin=True)]
        finally:
            tunnel.tunnels.waiting.pop("wanted", None)

    assert asyncio.run(scenario()) == [404, 401, 404, 403]


def set_features(node_id: int, features) -> None:
    db = new_session()
    try:
        db.get(Node, node_id).features = list(features)
        db.commit()
    finally:
        db.close()


def advice(owner, node_id: int) -> dict:
    return {f["id"]: f for f in owner.get("/api/advisor").json()["findings"] if f.get("scope") == f"machine:{node_id}"}


def test_fy_tun_006_setup_health_says_how_the_replicas_are_reached(owner):
    """FY-TUN-006: a refused replica on a machine whose agent tunnels is an info ("through its agent"), not an
    error; on an older agent it stays an error that says to update the agent; with `direct` it is an error that
    names the Auto setting."""
    seed_catalog()
    make_node("gpu-02", allowlist=[4], features=("workloads", "models", "replica_keys"))
    deploy(owner, "chat", "qwen3-4b", "vllm", params={"share": "vram", "context": 4096})
    m = joined(owner, "far-box")
    [uid] = make_ready("chat", [(m["node_id"], 1, SECRET)])
    set_port(uid, host_port=31000, address=None, refused="not the machine's address", reported="10.9.9.9")
    set_features(m["node_id"], FEATURES)
    found = advice(owner, m["node_id"])
    assert "replica-address-refused" not in found
    assert found["replica-via-tunnel"]["severity"] == "info"
    set_features(m["node_id"], FEATURES[:-1])
    found = advice(owner, m["node_id"])
    assert "replica-via-tunnel" not in found
    assert "update its agent" in found["replica-address-refused"]["detail"]
    set_features(m["node_id"], FEATURES)
    set_reach_via(m["node_id"], "direct")
    found = advice(owner, m["node_id"])
    assert "replica-via-tunnel" not in found and "Auto" in found["replica-address-refused"]["detail"]


def test_fy_tun_007_only_admins_set_how_the_gateway_reaches_a_machine(owner):
    """FY-TUN-007: PUT /api/machines/{id}/reach-via takes auto, tunnel or direct (422 otherwise), from admins only
    (403 for anyone else); the machine shows it with whether its agent tunnels, and the change is audited."""
    m = joined(owner, "far-box")
    url = f"/api/machines/{m['node_id']}/reach-via"
    [mine] = [x for x in owner.get("/api/machines").json()["machines"] if x["id"] == m["node_id"]]
    assert mine["reach_via"] == "auto" and mine["tunnel"] is False
    r = owner.put(url, json={"reach_via": "sideways"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_reach_via"
    r = owner.put(url, json={"reach_via": "tunnel"})
    assert r.status_code == 200 and r.json()["machine"]["reach_via"] == "tunnel"
    add_user(owner, "mia")
    member = sign_in(owner, "mia", "quiet-meadow-4821")
    assert member.put(url, json={"reach_via": "direct"}).status_code == 403
    events = owner.get("/api/audit?action=node.reach_via_changed").json()
    assert [e["detail"]["after"] for e in events["events"]] == ["tunnel"]


def test_fy_tun_008_try_it_and_the_deployment_page_use_the_tunnel(far, owner):
    """FY-TUN-008: the console's Try it (a worker thread) asks the replica through the tunnel too; the deployment's
    page marks the replica `tunnel` and shows no address and no "unreachable"."""
    [d] = [d for d in owner.get("/api/deployments").json()["deployments"] if d["name"] == "chat"]
    with FarAgent(far.port, far.credential, far.uid, far.engine):
        wait_until(lambda: hub.get(far.node_id) is not None, "the agent is connected", 10)
        cookies = "; ".join(f"{k}={v}" for k, v in owner.cookies.items())
        r = httpx.post(f"http://127.0.0.1:{far.port}/api/deployments/{d['id']}/try", json={"input": "Hi"}, timeout=30,
                       headers={"Cookie": cookies, "X-Forgeyard": "1"})
        assert r.status_code == 200 and r.json()["ok"], r.text
        assert far.engine.seen and far.engine.seen[-1]["auth"] == f"Bearer {SECRET}"
        [d] = [d for d in owner.get("/api/deployments").json()["deployments"] if d["name"] == "chat"]
        [e] = d["endpoints"]
        assert e["tunnel"] is True and e["ready"] is True and "unreachable" not in e


def test_fy_tun_009_the_agent_lists_the_tunnel_and_opens_one_only_for_a_server_that_has_it(tmp_path, monkeypatch):
    """FY-TUN-009: an agent that runs workloads lists "tunnel" (an inventory-only one does not); it opens a tunnel
    on `tunnel_open` only when its server lists the feature, to /agent/v1/tunnel/<id>."""
    from forgeyard.agent.client import Agent
    from forgeyard.agent.inventory import SIMULATION_ENV, SimulatedInventory
    from forgeyard.agent.models import ModelCache
    from tests.test_prefetch_agent import supervisor

    monkeypatch.setenv(SIMULATION_ENV, "1")
    agent = Agent("http://127.0.0.1:1", "cred-0123456789abcdef", SimulatedInventory("nvidia-rtx4090x2"),
                  supervisor=supervisor(tmp_path, ModelCache(tmp_path / "c")))
    msg = agent.hello({"accelerators": [], "collectors": {}})
    # In runtime_info, not features: those stay at the 16 servers up to 1.4.0 accept.
    assert msg["runtime_info"]["tunnel"] is True and "tunnel" not in msg["features"] and len(msg["features"]) <= 16
    bare = Agent("http://127.0.0.1:1", "cred-0123456789abcdef", SimulatedInventory("nvidia-rtx4090x2"))
    assert "tunnel" not in (bare.hello({"accelerators": [], "collectors": {}}).get("runtime_info") or {})
    opened = []

    async def fake_open(tid):
        opened.append(tid)

    agent.tunnels.open = fake_open

    class WS:
        def __aiter__(self):
            async def gen():
                yield json.dumps({"v": 1, "type": "tunnel_open", "tunnel": "t1"})
            return gen()

    async def run(features):
        agent.server_features = set(features)
        await agent._receive_loop(WS())
        await asyncio.gather(*list(agent._answers))

    asyncio.run(run({"workloads"}))
    assert opened == []
    asyncio.run(run({"workloads", "tunnel"}))
    assert opened == ["t1"]
    from forgeyard.agent.tunnel import tunnel_url
    assert tunnel_url("https://fy.example/base", "a/b") == "wss://fy.example/base/agent/v1/tunnel/a%2Fb"


def test_fy_tun_010_a_guard_that_serves_tls_is_reached_through_the_tunnel(far, tmp_path):
    """FY-TUN-010: agents from 1.4.5 serve their key guards over TLS only; the agent's end of the tunnel speaks TLS
    to its own guard, so a request reaches the engine (plain HTTP to that guard would fail its handshake)."""
    from tests.test_replica_tls import certified, fake_node

    t = certified(fake_node(), tmp_path)
    with FarAgent(far.port, far.credential, far.uid, far.engine, ssl_context=t.context) as agent:
        wait_until(lambda: hub.get(far.node_id) is not None, "the agent is connected", 10)
        assert agent.client.target(far.uid)[2] is True   # TLS to its own guard
        r = ask(far)
        assert r.status_code == 200, r.text
        assert far.engine.seen[-1]["auth"] == f"Bearer {SECRET}"


def test_fy_tun_011_a_body_larger_than_one_frame_arrives_whole(far, monkeypatch):
    """FY-TUN-011: a request body larger than one tunnel frame (1 MiB) reaches the engine byte for byte, in frames
    the agent takes (its limit lowered to 2 MiB here, so one frame of the whole body would be refused)."""
    from forgeyard.agent import tunnel as agent_tunnel

    monkeypatch.setattr(agent_tunnel, "MAX_FRAME", 2 * tunnel.FRAME)
    big = "x" * (3 * tunnel.FRAME + 123)
    with FarAgent(far.port, far.credential, far.uid, far.engine):
        wait_until(lambda: hub.get(far.node_id) is not None, "the agent is connected", 10)
        r = httpx.post(f"http://127.0.0.1:{far.port}/v1/chat/completions", timeout=30,
                       headers={"Authorization": f"Bearer {far.key}"},
                       json={"model": "chat", "messages": [{"role": "user", "content": big}]})
        assert r.status_code == 200, r.text
        assert far.engine.seen[-1]["body"]["messages"][0]["content"] == big
