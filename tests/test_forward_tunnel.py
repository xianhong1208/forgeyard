"""Forwarding a tunnel request to the server that holds the agent's stream (1.8.1, #547; FY-FWD-*): the community side
is only the `forward_tunnel` hook (forgeyard/extensions.py). The enterprise package forwards between servers; here a
hook written in the test stands in for it. Real server over real HTTP, the gateway's real transport.

Expected values come from the decision on #547 (Tony, 2026-12-26): without a hook nothing changes; a forwarded request
is never forwarded again; the hop's headers reach no route but the forwarding route."""

import asyncio
import json
import threading

import httpx
import pytest
from starlette.testclient import TestClient

from forgeyard import extensions
from forgeyard.db import Node, new_session
from forgeyard.machines import tunnel
from forgeyard.machines.hub import hub
from forgeyard.security.middleware import GuardMiddleware
from tests.test_tunnel import FEATURES, FarAgent, ask, far  # noqa: F401  (far is a fixture)
from tests.waits import wait_until


def online_elsewhere(node_id: int) -> None:
    """The machine as another server's agent stream leaves it in the shared database: online, tunnel declared, its
    agent not connected to this server."""
    db = new_session()
    try:
        node = db.get(Node, node_id)
        node.status = "online"
        node.features = sorted(FEATURES)
        db.commit()
    finally:
        db.close()


def chunks(n: int) -> list[bytes]:
    out = []
    for i in range(n):
        piece = {"id": "c1", "object": "chat.completion.chunk", "model": "chat",
                 "choices": [{"index": 0, "delta": {"content": f"f{i} "}, "finish_reason": None}]}
        out.append(b"data: " + json.dumps(piece).encode() + b"\n\n")
    return out


def test_fy_fwd_001_without_a_hook_nothing_changes(far):  # noqa: F811
    """FY-FWD-001 (rule 1): no forward_tunnel hook (community, one server). A tunnel replica whose agent is not
    connected here answers exactly as before 1.8.1: 502 `upstream_unreachable`, "No replica of 'chat' could be reached
    (ConnectError)". The same assertions pass on dev before this change."""
    online_elsewhere(far.node_id)
    assert extensions.registry.forward_tunnel_hooks == []
    r = ask(far)
    assert r.status_code == 502, r.text
    err = r.json()["error"]
    assert err["code"] == "upstream_unreachable"
    assert err["message"].startswith("No replica of 'chat' could be reached (ConnectError)")


def test_fy_fwd_002_a_hook_that_answers_none_changes_nothing(far):  # noqa: F811
    """FY-FWD-002: a hook that does not handle the request (None, an enterprise package without the licence) is asked
    once with the machine and the replica, and the answer is the community's own."""
    online_elsewhere(far.node_id)
    asked = []

    async def none(request, node_id, uid):
        asked.append((node_id, uid, request.url.host, request.method, request.url.path))
        return None

    extensions.registry.forward_tunnel(none)
    r = ask(far)
    assert r.status_code == 502 and r.json()["error"]["code"] == "upstream_unreachable"
    assert asked == [(far.node_id, far.uid, tunnel.host_for(far.node_id, far.uid), "POST", "/v1/chat/completions")]


def test_fy_fwd_003_a_hooks_answer_streams_to_the_client_as_it_comes(far):  # noqa: F811
    """FY-FWD-003: a hook that answers (the server that holds the stream did): the client gets its status and its SSE
    pieces as the hook's stream yields them, not buffered: the first piece reaches the client while the hook's
    stream still waits for the client to have it. The hook gets the request the gateway built for the replica: its
    body and the replica's key."""
    online_elsewhere(far.node_id)
    got_first = threading.Event()
    seen = {}
    pieces = chunks(3)

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield pieces[0]
            # Held until the client read the first piece: a buffered answer never gets there.
            seen["waited"] = await asyncio.to_thread(got_first.wait, 30)
            for p in pieces[1:]:
                yield p
            yield b"data: [DONE]\n\n"

    async def answer(request, node_id, uid):
        seen["body"] = b"".join([part async for part in request.stream])
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Body(), request=request)

    extensions.registry.forward_tunnel(answer)
    with httpx.stream("POST", f"http://127.0.0.1:{far.port}/v1/chat/completions", timeout=40,
                      headers={"Authorization": f"Bearer {far.key}"},
                      json={"model": "chat", "stream": True, "messages": [{"role": "user", "content": "hi"}]}) as r:
        assert r.status_code == 200
        lines = r.iter_lines()
        first = next(line for line in lines if line.startswith("data: "))
        assert "f0" in first and not got_first.is_set()
        got_first.set()
        rest = [line for line in lines if line.startswith("data: ")]
    assert seen["waited"] is True
    assert "f1" in rest[0] and "f2" in rest[1] and rest[-1] == "data: [DONE]"
    assert json.loads(seen["body"])["messages"] == [{"role": "user", "content": "hi"}]
    assert seen["auth"] == "Bearer secret-far"


def test_fy_fwd_004_an_agent_connected_here_is_never_forwarded(far):  # noqa: F811
    """FY-FWD-004: the machine's agent stream is connected to this server: its own tunnel serves the request and the
    hook is not asked."""
    asked = []

    async def record(request, node_id, uid):
        asked.append(node_id)
        return None

    extensions.registry.forward_tunnel(record)
    with FarAgent(far.port, far.credential, far.uid, far.engine) as agent:
        wait_until(lambda: hub.get(far.node_id) is not None, "the agent is connected", 10)
        r = ask(far)
        assert r.status_code == 200, r.text
        assert agent.client.served == 1
    assert asked == []


def test_fy_fwd_005_a_transport_made_not_to_forward_never_asks_the_hook():
    """FY-FWD-005: the receiving end of a forwarded request uses TunnelTransport(forward=False): the hook is never
    asked, and a machine whose agent is not connected here is a connect error (nothing is sent anywhere)."""
    asked = []

    async def record(request, node_id, uid):
        asked.append(node_id)
        return httpx.Response(200, request=request)

    extensions.registry.forward_tunnel(record)
    url = f"http://{tunnel.host_for(4242, 'r-x')}/v1/chat/completions"

    async def send(forward: bool):
        async with httpx.AsyncClient(transport=tunnel.TunnelTransport(forward=forward)) as c:
            return (await c.post(url, content=b"{}")).status_code

    with pytest.raises(httpx.ConnectError, match="not connected"):
        asyncio.run(send(False))
    assert asked == []
    assert asyncio.run(send(True)) == 200
    assert asked == [4242]


def test_fy_fwd_006_a_refused_forward_says_why_and_a_failing_hook_is_logged(far, caplog):  # noqa: F811
    """FY-FWD-006: a hook that raises TunnelForwardError gives the client its status, code and text (when no other
    replica answers); a hook that raises anything else is logged and the client gets 502 `upstream_unreachable`."""
    online_elsewhere(far.node_id)

    async def refuse(request, node_id, uid):
        raise extensions.TunnelForwardError(502, "tunnel_on_other_server", "Set FORGEYARD_INTERNAL_URL on server b.")

    extensions.registry.forward_tunnel(refuse)
    r = ask(far)
    assert r.status_code == 502, r.text
    assert r.json()["error"]["code"] == "tunnel_on_other_server"
    assert r.json()["error"]["message"] == "Set FORGEYARD_INTERNAL_URL on server b."

    async def broken(request, node_id, uid):
        raise RuntimeError("a bug")

    extensions.registry.forward_tunnel_hooks[:] = [broken]
    r = ask(far)
    assert r.status_code == 502 and r.json()["error"]["code"] == "upstream_unreachable", r.text
    assert any("forward_tunnel hook" in rec.getMessage() and rec.exc_info for rec in caplog.records)


def test_fy_fwd_007_the_hop_headers_reach_only_the_forwarding_route():
    """FY-FWD-007: a client's `X-Forgeyard-Forwarded*` headers (any case) are removed from a request to any route but
    the forwarding route (extensions.FORWARD_PATH), where they arrive as sent; other headers are kept."""
    seen = []

    async def echo(scope, receive, send):
        if scope["type"] != "http":
            return
        seen.append({k.decode().lower(): v.decode() for k, v in scope["headers"]})
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    hop = {"X-Forgeyard-Forwarded": "1", "x-forgeyard-forwarded-signature": "forged", "X-Other": "kept"}
    c = TestClient(GuardMiddleware(echo), base_url="http://localhost")
    for path in ("/v1/chat/completions", "/api/health", "/internal/forwardx", "/agent/v1/stream"):
        c.post(path, headers={**hop, "X-Forgeyard": "1"})
        assert "x-forgeyard-forwarded" not in seen[-1] and "x-forgeyard-forwarded-signature" not in seen[-1], path
        assert seen[-1]["x-other"] == "kept"
    c.post(extensions.FORWARD_PATH + "7/r-1/v1/chat/completions", headers=hop)
    assert seen[-1]["x-forgeyard-forwarded"] == "1" and seen[-1]["x-forgeyard-forwarded-signature"] == "forged"
