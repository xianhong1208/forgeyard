"""The agent's end of the reverse tunnel (1.7.0, #194; the server's end and the protocol: machines/tunnel.py).

When the server cannot connect to a replica's published port (a machine behind NAT, a server behind a proxy), it
sends `tunnel_open {tunnel: <id>}` on the agent's stream. The agent then opens a WebSocket to TUNNEL_PATH/<id> with
its machine credential and the same TLS trust as the stream, and serves HTTP exchanges on it, one at a time:

    server -> agent   {"type": "request", "replica": <uid>, "method", "path", "headers": [[k, v], ...]}
                      the body as binary frames, then {"type": "end"}
    agent -> server   {"type": "response", "status", "headers"} or {"type": "error", "message"}
                      the answer's bytes as binary frames, then {"type": "end"}

The agent passes each request to that replica's own key guard, as the gateway would over the network: the guard still
checks the replica's internal key, so the tunnel opens nothing a direct connection does not. Only replicas this agent
runs are reachable: a request names a replica id, never an address or a port. A tunnel with no request for
TUNNEL_IDLE_SECONDS is closed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
from typing import Callable, Optional
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from forgeyard import __version__
from forgeyard.machines.protocol import TUNNEL_IDLE_SECONDS, TUNNEL_PATH

log = logging.getLogger("forgeyard.agent")

# As machines/tunnel.py: Content-Length goes through (an engine may read a body only by its length).
HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer", "upgrade", "host"}
MAX_FRAME = 16 * 1024 * 1024


def tunnel_url(server: str, tid: str) -> str:
    parts = urlsplit(server)
    scheme = "wss" if parts.scheme == "https" else "ws"
    return urlunsplit((scheme, parts.netloc, parts.path + TUNNEL_PATH + "/" + quote(tid, safe=""), "", ""))


def _local(host: str) -> str:
    return "127.0.0.1" if host in ("", "0.0.0.0") else "::1" if host == "::" else host


class TunnelClient:
    def __init__(self, server: str, ssl_context: Optional[ssl.SSLContext], credential: str, supervisor,
                 connector: Callable = connect):
        self.server = server
        self.ssl_context = ssl_context
        self.credential = credential
        self.supervisor = supervisor
        self._connect = connector
        self._client: Optional[httpx.AsyncClient] = None
        self.served = 0   # exchanges answered (tests, logs)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            # The agent's own key guards: their certificates name the machine, not the address dialled here, and the
            # connection never leaves this host's addresses.
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            self._client = httpx.AsyncClient(verify=ctx, trust_env=False, follow_redirects=False,
                                             timeout=httpx.Timeout(connect=5.0, read=None, write=60.0, pool=10.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def target(self, uid) -> Optional[str]:
        """The base URL of this replica's key guard (its first published port), or None when this agent does not run
        it."""
        guards = (getattr(self.supervisor, "guards", None) or {}).get(uid) if isinstance(uid, str) else None
        if not guards:
            return None
        g = guards[0]
        host, port = g.listen
        url = httpx.URL(scheme="https" if g.ssl_context is not None else "http", host=_local(host), port=int(port))
        return str(url).rstrip("/")

    async def open(self, tid: str) -> None:
        """Open the tunnel the server asked for and serve it until it closes or idles."""
        extra = {"ssl": self.ssl_context} if self.ssl_context is not None else {}
        try:
            async with self._connect(tunnel_url(self.server, tid),
                                     additional_headers={"Authorization": f"Bearer {self.credential}"}, **extra,
                                     user_agent_header=f"forgeyard-agent/{__version__}", open_timeout=10,
                                     ping_interval=20, ping_timeout=20, close_timeout=5, max_size=MAX_FRAME) as ws:
                while True:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), TUNNEL_IDLE_SECONDS)
                    except asyncio.TimeoutError:
                        return
                    head = json.loads(raw) if isinstance(raw, str) else None
                    if not isinstance(head, dict) or head.get("type") != "request":
                        log.warning("The server sent no request on a tunnel; closing it.")
                        return
                    if not await self._exchange(ws, head):
                        return
        except ConnectionClosed:
            pass
        except Exception as e:  # never take the agent down
            log.warning("A tunnel to the server failed: %s", str(e) or type(e).__name__)

    async def _exchange(self, ws, head: dict) -> bool:
        """One request and its answer; False when the tunnel cannot carry another one."""
        ended = False

        async def body():
            nonlocal ended
            while True:
                frame = await ws.recv()
                if isinstance(frame, bytes):
                    yield frame
                    continue
                if json.loads(frame).get("type") != "end":
                    raise ValueError("a tunnel request's body ended without its end frame")
                ended = True
                return

        async def drain():
            async for _ in body():
                pass

        base = self.target(head.get("replica"))
        path = head.get("path")
        method = head.get("method")
        if base is None or not isinstance(path, str) or not path.startswith("/") or not isinstance(method, str):
            await drain()
            await ws.send(json.dumps({"type": "error", "message": "this agent runs no such replica"}))
            return True
        headers = [(str(k), str(v)) for k, v in head.get("headers") or [] if str(k).lower() not in HOP]
        try:
            req = self._http().build_request(method, base + path, headers=headers, content=body())
            r = await self._http().send(req, stream=True)
        except httpx.HTTPError as e:
            if not ended:
                await drain()
            await ws.send(json.dumps({"type": "error",
                                      "message": f"the replica's key guard did not answer ({type(e).__name__})"}))
            return True
        try:
            await ws.send(json.dumps({"type": "response", "status": r.status_code,
                                      "headers": [[k, v] for k, v in r.headers.multi_items()]}))
            async for chunk in r.aiter_raw():
                if chunk:
                    await ws.send(chunk)
            await ws.send(json.dumps({"type": "end"}))
        except httpx.HTTPError as e:
            # The answer broke off: the server sees a frame that is neither bytes nor end, and closes the tunnel.
            await ws.send(json.dumps({"type": "error", "message": f"the replica broke off ({type(e).__name__})"}))
            return False
        finally:
            await r.aclose()
        self.served += 1
        return True
