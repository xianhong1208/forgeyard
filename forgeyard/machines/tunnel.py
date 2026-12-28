"""The reverse tunnel to replicas the server cannot dial (1.7.0, #194; protocol: machines/protocol.py, FEATURE_TUNNEL).

An agent connects out to the server, so a machine behind NAT or a firewall joins and takes orders. The gateway
connects the other way, to the replica's published port, which such a machine (or a server behind a proxy such as
Cloudflare, whose agents seem to connect from the proxy) does not allow. For those replicas the gateway's requests
go back over connections the agent opens:

- `Tunnels.acquire(node_id)` takes an idle tunnel of that machine, or asks the agent for a new one: a
  `tunnel_open {tunnel: <id>}` message on its stream, and the agent's WebSocket to TUNNEL_PATH/<id> with its machine
  credential (`stream`, below). An id is good for one connection of that machine, for OPEN_TIMEOUT seconds.
- `TunnelTransport` sends one HTTP request over it and returns the answer as it streams. A tunnel whose exchange
  finished goes back to the machine's idle pool (at most POOL_PER_MACHINE, each for IDLE_SECONDS, below the
  agent's own TUNNEL_IDLE_SECONDS); one whose answer was not read to the end is closed.
- Several servers on one database (1.8.1, #547): when the machine's agent stream is connected to another server, the
  transport asks the extensions' `forward_tunnel` hooks (forgeyard/extensions.py), which hand the request to the server
  that holds it; without a hook nothing changes. A stream that closes while the transport waits for a tunnel asked
  for on it ends that wait at once (StreamClosed, #572), and the hooks are asked then.
- `use_tunnel(replica, port)` says when the gateway uses it: the machine's agent declared the feature, and the
  machine's `reach_via` is "tunnel", or "auto" while the server does not dial the replica's address (refused,
  machines/replica_address.py) or cannot reach it (machines/reachability.py).

Errors before the request was sent are httpx.ConnectError (the gateway tries the next replica); after it, they are
httpx.RemoteProtocolError or a read timeout, as for a direct connection that broke.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from typing import AsyncIterator, Optional

import httpx
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from forgeyard.machines.hub import ELSEWHERE, ELSEWHERE_TEXT, hub
from forgeyard.machines.protocol import FEATURE_TUNNEL, PROTOCOL_VERSION, TUNNEL_PATH

log = logging.getLogger("forgeyard.machines")

OPEN_TIMEOUT = 10.0
IDLE_SECONDS = 60.0
POOL_PER_MACHINE = 4
FRAME = 1024 * 1024   # the body in binary frames of at most this many bytes (the agent takes up to 16 MiB)
TUNNEL_HOST = "tunnel.forgeyard.invalid"   # n<machine id>-<replica uid>.TUNNEL_HOST: never resolved, never dialled
# Hop-by-hop headers, and Host (the far side's request goes to another address). Content-Length goes through: the
# body crosses the tunnel in pieces, and some engines read a request body only by its length.
HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer", "upgrade", "host"}

router = APIRouter()


class TunnelError(Exception):
    pass


class StreamClosed(TunnelError):
    """1.8.1 (#572): the agent's stream closed while the server waited for the tunnel it asked for on it (the agent
    moved to another server): the tunnel will never come."""


class Tunnel:
    """One agent connection on TUNNEL_PATH: one exchange at a time."""

    def __init__(self, ws: WebSocket, node_id: int):
        self.ws = ws
        self.node_id = node_id
        self.closed = asyncio.Event()
        self.idle_since = time.monotonic()

    async def send_json(self, obj: dict) -> None:
        await self.ws.send_text(json.dumps(obj))

    async def receive(self, timeout: Optional[float]) -> dict:
        """The next frame as {"bytes": …} or the parsed text frame; raises on a closed connection."""
        message = await asyncio.wait_for(self.ws.receive(), timeout)
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code", 1000))
        if message.get("bytes") is not None:
            return {"bytes": message["bytes"]}
        frame = json.loads(message.get("text") or "{}")
        if not isinstance(frame, dict):
            raise ValueError("a tunnel frame must be an object")
        return frame

    async def close(self) -> None:
        if not self.closed.is_set():
            self.closed.set()
            try:
                await self.ws.close()
            except Exception:  # already gone
                pass


class Tunnels:
    def __init__(self) -> None:
        self.idle: dict[int, list[Tunnel]] = {}
        self.waiting: dict[str, tuple[int, asyncio.Future, object]] = {}   # tid -> (machine, its future, the stream)

    def reset(self) -> None:
        for pool in self.idle.values():
            for t in pool:
                t.closed.set()
        self.idle.clear()
        self.waiting.clear()

    async def acquire(self, node_id: int, pooled: bool = True) -> tuple[Tunnel, bool]:
        """(a tunnel to the machine, whether it came from the idle pool)."""
        pool = self.idle.get(node_id) or []
        now = time.monotonic()
        while pooled and pool:
            t = pool.pop()
            if not t.closed.is_set() and now - t.idle_since < IDLE_SECONDS:
                return t, True
            await t.close()
        conn = hub.get(node_id)
        if conn is None:
            raise TunnelError("the machine's agent is not connected")
        if FEATURE_TUNNEL not in conn.features:
            raise TunnelError("the machine's agent has no tunnel (update it)")
        tid = secrets.token_urlsafe(18)
        fut = asyncio.get_running_loop().create_future()
        self.waiting[tid] = (node_id, fut, conn)
        conn._call(lambda: conn.outbox.put_nowait({"v": PROTOCOL_VERSION, "type": "tunnel_open", "tunnel": tid}))
        try:
            return await asyncio.wait_for(fut, OPEN_TIMEOUT), False
        except asyncio.TimeoutError:
            raise TunnelError(f"the agent opened no tunnel within {OPEN_TIMEOUT:g} s") from None
        finally:
            self.waiting.pop(tid, None)

    def claim(self, tid: str, node_id: int) -> Optional[asyncio.Future]:
        entry = self.waiting.get(tid)
        if entry is None or entry[0] != node_id or entry[1].done():
            return None
        return entry[1]

    def stream_closed(self, conn) -> None:
        """1.8.1 (#572): the agent stream `conn` closed: the tunnels asked for on it fail now (StreamClosed) instead of
        waiting OPEN_TIMEOUT. Called from the stream's handler, on any loop."""
        for _node, fut, asked_on in list(self.waiting.values()):
            if asked_on is conn:
                fut.get_loop().call_soon_threadsafe(_fail_open, fut)

    async def release(self, t: Tunnel) -> None:
        pool = self.idle.setdefault(t.node_id, [])
        if t.closed.is_set() or len(pool) >= POOL_PER_MACHINE:
            await t.close()
            return
        t.idle_since = time.monotonic()
        pool.append(t)


def _fail_open(fut: asyncio.Future) -> None:
    if not fut.done():
        fut.set_exception(StreamClosed("the agent's stream closed before it opened the tunnel (it moved to another "
                                       "server or went away)"))


tunnels = Tunnels()


@router.websocket(TUNNEL_PATH + "/{tid}")
async def stream(ws: WebSocket, tid: str):
    """An agent's tunnel connection, asked for with `tunnel_open`: held open while the server uses it."""
    from forgeyard.machines.agent_api import _auth, _bearer, _db_call, deny

    if ws.headers.get("origin"):
        await deny(ws, 403, "browser_refused", "This endpoint is for Forgeyard agents, not browsers.")
        return
    node_id = await run_in_threadpool(_db_call, _auth, _bearer(ws))
    if node_id is None:
        await deny(ws, 401, "credential_refused", "This machine credential is unknown or was revoked.")
        return
    fut = tunnels.claim(tid, node_id)
    if fut is None:
        if hub.elsewhere(node_id, "tunnel"):   # 1.8.0 (#196): another server asked for it
            await deny(ws, 409, ELSEWHERE, ELSEWHERE_TEXT)
            return
        await deny(ws, 404, "no_such_tunnel", "No tunnel with this id is wanted from this machine.")
        return
    await ws.accept()
    t = Tunnel(ws, node_id)
    if fut.done():   # the wait timed out between the claim and the accept
        await t.close()
        return
    fut.set_result(t)
    while not t.closed.is_set():
        try:
            await asyncio.wait_for(t.closed.wait(), IDLE_SECONDS)
        except asyncio.TimeoutError:
            pool = tunnels.idle.get(node_id) or []
            if t in pool and time.monotonic() - t.idle_since >= IDLE_SECONDS:
                pool.remove(t)
                await t.close()


def host_for(node_id: int, uid: str) -> str:
    return f"n{node_id}-{uid}.{TUNNEL_HOST}"


def parse_host(host: str) -> tuple[int, str]:
    label = host[: -len(TUNNEL_HOST) - 1] if host.endswith("." + TUNNEL_HOST) else ""
    node, _, uid = label.partition("-")
    if not node.startswith("n") or not node[1:].isdigit() or not uid:
        raise ValueError(f"not a tunnel host: {host!r}")
    return int(node[1:]), uid


def use_tunnel(replica, port: Optional[dict]) -> bool:
    """Whether the gateway reaches this replica (its first published port) through its agent's tunnel."""
    from forgeyard.machines import reachability

    node = getattr(replica, "node", None)
    if node is None or not port or FEATURE_TUNNEL not in (node.features or []):
        return False
    mode = getattr(node, "reach_via", None) or "auto"
    if mode == "tunnel":
        return True
    if mode != "auto":
        return False
    return bool(port.get("refused")) or reachability.unreachable(replica.uid) is not None


class TunnelStream(httpx.AsyncByteStream):
    """An answer's body as the agent sends it; the tunnel goes back to the pool once it was read to the end."""

    def __init__(self, t: Tunnel, read_timeout: Optional[float]):
        self.t = t
        self.read_timeout = read_timeout
        self.done = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while not self.done:
            frame = await _frame(self.t, self.read_timeout)
            if "bytes" in frame:
                yield frame["bytes"]
            elif frame.get("type") == "end":
                self.done = True
                await tunnels.release(self.t)
            else:
                await self.t.close()
                raise httpx.RemoteProtocolError(f"the agent broke off the answer: {frame.get('message') or frame}")

    async def aclose(self) -> None:
        if not self.done:
            await self.t.close()   # not read to the end: the connection cannot carry another exchange


async def _frame(t: Tunnel, timeout: Optional[float]) -> dict:
    try:
        return await t.receive(timeout)
    except asyncio.TimeoutError:
        await t.close()
        raise httpx.ReadTimeout("no answer through the tunnel in time") from None
    except (WebSocketDisconnect, RuntimeError, ValueError, OSError) as e:
        await t.close()
        raise httpx.RemoteProtocolError(f"the tunnel closed ({type(e).__name__})") from None


class TunnelTransport(httpx.AsyncBaseTransport):
    """`forward` (1.8.1, #547): when the machine's agent stream is not connected to this server, ask the extensions'
    forward_tunnel hooks first (several servers on one database: the server that holds the stream serves it). A
    transport made with `forward=False` (the receiving end of a forwarded request) never asks them."""

    def __init__(self, forward: bool = True):
        self.forward = forward

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        from forgeyard import extensions

        node_id, uid = parse_host(request.url.host)
        reg = extensions.registry
        if self.forward and reg.forward_tunnel_hooks and hub.get(node_id) is None:
            answer = await reg.tunnel_forwarded(request, node_id, uid)
            if answer is not None:
                return answer
        timeouts = request.extensions.get("timeout") or {}
        headers = [(k, v) for k, v in request.headers.multi_items() if k.lower() not in HOP]
        head = {"type": "request", "replica": uid, "method": request.method,
                "path": request.url.raw_path.decode("ascii"), "headers": headers}
        pooled = True
        while True:
            try:
                t, pooled = await tunnels.acquire(node_id, pooled)
            except StreamClosed as e:
                # 1.8.1 (#572): the stream moved away while the tunnel was being opened: nothing was sent, so the
                # server that holds it now may serve the request.
                if self.forward and reg.forward_tunnel_hooks and hub.get(node_id) is None:
                    answer = await reg.tunnel_forwarded(request, node_id, uid)
                    if answer is not None:
                        return answer
                raise httpx.ConnectError(str(e), request=request) from None
            except TunnelError as e:
                raise httpx.ConnectError(str(e), request=request) from None
            try:
                await t.send_json(head)
                break
            except Exception as e:  # the agent closed it while it was idle: a new one, once
                await t.close()
                if not pooled:
                    raise httpx.ConnectError(f"the tunnel closed before the request ({type(e).__name__})",
                                             request=request) from None
                pooled = False
        try:
            async for chunk in request.stream:
                for i in range(0, len(chunk), FRAME):
                    await t.ws.send_bytes(chunk[i:i + FRAME])
            await t.send_json({"type": "end"})
        except Exception as e:
            await t.close()
            raise httpx.WriteError(f"the tunnel closed while sending ({type(e).__name__})", request=request) from None
        head = await _frame(t, timeouts.get("read"))
        if head.get("type") == "error":
            # The agent could not hand it to the replica (no such replica there, its guard did not answer): nothing
            # reached an engine, so the next replica may take it. The tunnel itself is fine.
            await tunnels.release(t)
            raise httpx.ConnectError(f"the agent could not reach the replica: {head.get('message')}", request=request)
        if head.get("type") != "response" or not isinstance(head.get("status"), int):
            await t.close()
            raise httpx.RemoteProtocolError("the agent sent no answer head", request=request)
        out_headers = [(k, v) for k, v in head.get("headers") or [] if str(k).lower() not in HOP]
        return httpx.Response(head["status"], headers=out_headers, stream=TunnelStream(t, timeouts.get("read")),
                              request=request)


def request_sync(method: str, url: str, *, headers: dict, content: Optional[bytes], timeout: float, limit: int,
                 error_limit: int) -> tuple[int, bytes]:
    """security/replica_tls.request_sync through the tunnel, from a worker thread: the exchange runs on the event
    loop that holds the machine's agent connection (where its tunnels live)."""
    import concurrent.futures

    node_id, _ = parse_host(httpx.URL(url).host)
    conn = hub.get(node_id)
    if conn is None:
        raise httpx.ConnectError("the machine's agent is not connected")

    async def run() -> tuple[int, bytes]:
        async with httpx.AsyncClient(transport=TunnelTransport(), timeout=timeout, trust_env=False,
                                     follow_redirects=False) as c:
            async with c.stream(method, url, headers=headers, content=content) as r:
                most = error_limit if r.status_code >= 400 else limit
                buf = bytearray()
                async for chunk in r.aiter_raw():
                    buf += chunk
                    if len(buf) >= most:
                        break
                return r.status_code, bytes(buf[:most])

    fut = asyncio.run_coroutine_threadsafe(run(), conn.loop)
    try:
        return fut.result(timeout + OPEN_TIMEOUT + 5)
    except concurrent.futures.TimeoutError:
        fut.cancel()
        raise httpx.ReadTimeout("no answer through the tunnel in time") from None
