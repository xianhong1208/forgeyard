"""The agent's end of the reverse tunnel (1.7.0, #194; the server's end and the protocol: machines/tunnel.py).

When the server cannot connect to a replica's published port (a machine behind NAT, a server behind a proxy), it
sends `tunnel_open {tunnel: <id>}` on the agent's stream. The agent then opens a WebSocket to TUNNEL_PATH/<id> with
its session token (1.7.1; else its machine credential) and the same TLS trust as the stream, and serves HTTP exchanges on it, one at a time:

    server -> agent   {"type": "request", "replica": <uid>, "method", "path", "headers": [[k, v], ...]}
                      the body as binary frames, then {"type": "end"}
    agent -> server   {"type": "response", "status", "headers"} or {"type": "error", "message"}
                      the answer's bytes as binary frames, then {"type": "end"}

The agent passes each request to that replica's own key guard, as the gateway would over the network: the guard still
checks the replica's internal key, so the tunnel opens nothing a direct connection does not. Only replicas this agent
runs are reachable: a request names a replica id, never an address or a port. A tunnel with no request for
TUNNEL_IDLE_SECONDS is closed.

The agent's wheel carries only websockets, h11, pydantic and cryptography (forgeyard/install/wheel.py): the request
to the guard is HTTP/1.1 written with h11, one connection per exchange.
"""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
from typing import Callable, Optional
from urllib.parse import quote, urlsplit, urlunsplit

import h11
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from forgeyard import __version__
from forgeyard.machines.protocol import ELSEWHERE, TUNNEL_IDLE_SECONDS, TUNNEL_PATH

log = logging.getLogger("forgeyard.agent")

# As machines/tunnel.py: Content-Length goes through (an engine may read a body only by its length).
HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer", "upgrade", "host"}
MAX_FRAME = 16 * 1024 * 1024
CONNECT_TIMEOUT = 5.0
READ = 64 * 1024


def tunnel_url(server: str, tid: str) -> str:
    parts = urlsplit(server)
    scheme = "wss" if parts.scheme == "https" else "ws"
    return urlunsplit((scheme, parts.netloc, parts.path + TUNNEL_PATH + "/" + quote(tid, safe=""), "", ""))


def _local(host: str) -> str:
    return "127.0.0.1" if host in ("", "0.0.0.0") else "::1" if host == "::" else host


class GuardError(Exception):
    """The replica's key guard could not be reached, or broke off."""


class TunnelClient:
    def __init__(self, server: str, ssl_context: Optional[ssl.SSLContext], credential, supervisor,
                 connector: Callable = connect, on_elsewhere: Optional[Callable] = None):
        self.server = server
        self.ssl_context = ssl_context
        # The bearer token, or (1.7.1) a function that returns the one to send now (agent/identity.py).
        self._token = credential if callable(credential) else (lambda: credential)
        self.supervisor = supervisor
        self._connect = connector
        # The agent's own key guards: their certificates name the machine, not the address dialled here, and the
        # connection never leaves this host's addresses.
        self._guard_tls = ssl.create_default_context()
        self._guard_tls.check_hostname = False
        self._guard_tls.verify_mode = ssl.CERT_NONE
        self.served = 0   # exchanges answered (tests, logs)
        # 1.8.0 (#196): called when the server answers 409 agent_elsewhere (it does not hold this agent's stream).
        self.on_elsewhere = on_elsewhere

    async def aclose(self) -> None:
        pass

    def target(self, uid) -> Optional[tuple[str, int, bool]]:
        """(address, port, TLS) of this replica's key guard (its first published port), or None when this agent does
        not run it."""
        guards = (getattr(self.supervisor, "guards", None) or {}).get(uid) if isinstance(uid, str) else None
        if not guards:
            return None
        g = guards[0]
        host, port = g.listen
        return _local(host), int(port), g.ssl_context is not None

    async def open(self, tid: str) -> None:
        """Open the tunnel the server asked for and serve it until it closes or idles."""
        extra = {"ssl": self.ssl_context} if self.ssl_context is not None else {}
        try:
            async with self._connect(tunnel_url(self.server, tid),
                                     additional_headers={"Authorization": f"Bearer {self._token()}"}, **extra,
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
        except InvalidStatus as e:
            log.warning("A tunnel to the server failed: %s", str(e) or type(e).__name__)
            if (e.response.status_code == 409 and ELSEWHERE.encode() in (e.response.body or b"")
                    and self.on_elsewhere is not None):
                self.on_elsewhere()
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

        target = self.target(head.get("replica"))
        path = head.get("path")
        method = head.get("method")
        if target is None or not isinstance(path, str) or not path.startswith("/") or not isinstance(method, str):
            await drain()
            await ws.send(json.dumps({"type": "error", "message": "this agent runs no such replica"}))
            return True
        headers = [(str(k), str(v)) for k, v in head.get("headers") or [] if str(k).lower() not in HOP]
        host, port, tls = target
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, ssl=self._guard_tls if tls else None), CONNECT_TIMEOUT)
        except (OSError, asyncio.TimeoutError) as e:
            await drain()
            await ws.send(json.dumps({"type": "error",
                                      "message": f"the replica's key guard did not answer ({type(e).__name__})"}))
            return True
        conn = h11.Connection(h11.CLIENT)
        try:
            try:
                hdrs = [("host", f"{host}:{port}"), *headers, ("connection", "close")]
                if not any(k.lower() == "content-length" for k, _ in headers):
                    hdrs.append(("transfer-encoding", "chunked"))
                writer.write(conn.send(h11.Request(method=method, target=path, headers=hdrs)))
                async for chunk in body():
                    if chunk:
                        writer.write(conn.send(h11.Data(data=chunk)))
                        await writer.drain()
                writer.write(conn.send(h11.EndOfMessage()))
                await writer.drain()
            except (OSError, h11.LocalProtocolError) as e:
                if not ended:
                    await drain()
                await ws.send(json.dumps({"type": "error",
                                          "message": f"the replica's key guard did not take it ({type(e).__name__})"}))
                return True
            started = False
            while True:
                event = await self._next(conn, reader)
                if isinstance(event, h11.InformationalResponse):
                    continue
                if isinstance(event, h11.Response):
                    started = True
                    await ws.send(json.dumps({"type": "response", "status": event.status_code, "headers": [
                        [k.decode("latin-1"), v.decode("latin-1")] for k, v in event.headers]}))
                elif isinstance(event, h11.Data):
                    await ws.send(bytes(event.data))
                elif isinstance(event, h11.EndOfMessage):
                    self.served += 1   # before the end frame: once the caller has the whole answer, it is counted
                    await ws.send(json.dumps({"type": "end"}))
                    break
                else:   # h11.ConnectionClosed before the answer ended
                    raise GuardError("it closed the connection")
        except GuardError as e:
            # No head yet: nothing reached the caller, the next replica may take it. After the head: the answer
            # broke off; the server sees a frame that is neither bytes nor end, and closes the tunnel.
            await ws.send(json.dumps({"type": "error", "message": f"the replica's key guard broke off ({e})"}))
            return not started
        finally:
            writer.close()
        return True

    @staticmethod
    async def _next(conn: h11.Connection, reader: asyncio.StreamReader):
        while True:
            try:
                event = conn.next_event()
            except h11.RemoteProtocolError as e:
                raise GuardError(f"not HTTP/1.1: {e}") from None
            if event is not h11.NEED_DATA:
                return event
            try:
                data = await reader.read(READ)
            except OSError as e:
                raise GuardError(type(e).__name__) from None
            conn.receive_data(data)   # b"" at the end of the connection: h11 says whether the answer was whole
