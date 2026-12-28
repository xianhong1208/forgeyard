"""Live agent connections, so the server can close one at once (revoke, timeout, restart),
tell an agent its desired state changed, and ask it for a replica's log tail.

One process serves everything (as in M0), so the registry is in memory. `close()`, `poke()`
and `request()` may be called from any thread: sync API routes run in FastAPI's thread pool,
while each connection's handler waits on its own event loop.

The desired state itself is never queued: `poke()` only marks it stale, and the connection's
handler reads it from the database and sends it. Pokes from many threads therefore collapse
into one message, and the agent always gets the latest state in order.

Several servers on one database (1.8.0, #196): a machine's agent is connected to one of them, and a change made on
another must still reach it. `Hub.poke` therefore also runs the extensions' `agent_poke` hooks (forgeyard/extensions.py),
which tell the other servers; a server that hears of a change pokes its own connection with `poke_here`. A request
to an agent (`get(...).request`) still reaches only an agent connected to this server: a console action that needs
one answers 409 OTHER_SERVER on another server (`held_elsewhere`), unless an extension forwards it there (1.8.1, #571:
`reach` gives a `Remote`, asked through the `agent_request` hooks); what the pages say about the machine counts an
agent connected to any server (`connected_anywhere`, #546). Without a hook nothing changes. `elsewhere()` says when an agent's other connections (tunnel, upload, image and file sends) reached a server
that does not hold its stream: they are answered 409 ELSEWHERE, so the agent reconnects its stream (the load
balancer sends it to one server again).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import itertools
import logging
import threading
import time
from typing import Optional

from forgeyard.machines.protocol import ELSEWHERE

log = logging.getLogger("forgeyard.machines")
_request_ids = itertools.count(1)

ELSEWHERE_TEXT = ("This server does not hold this machine's stream (several servers behind a load balancer): "
                  "reconnect the stream. The load balancer must send every /agent/v1 request of one machine to one "
                  "server (source-IP affinity).")
# 1.8.0 (#196): a console action that asks an agent something (a log tail, a removal, an image list, copy or upload),
# on a server that does not hold the agent's stream while another one does.
OTHER_SERVER = "agent_on_other_server"
ELSEWHERE_LOG_EVERY = 60.0      # seconds between two log lines about one machine's agent_elsewhere answers


class Connection:
    def __init__(self, node_id: int, loop: Optional[asyncio.AbstractEventLoop] = None, features=()):
        self.node_id = node_id
        self.loop = loop or asyncio.get_running_loop()
        self.kick = asyncio.Event()
        self.code: Optional[int] = None
        self.reason = ""
        self.features = set(features)
        # The desired state changed: the handler re-reads and sends it.
        self.dirty = asyncio.Event()
        # Other messages to send (log requests), in order.
        self.outbox: asyncio.Queue = asyncio.Queue()
        self.pending: dict[str, concurrent.futures.Future] = {}
        self._lock = threading.Lock()

    def _call(self, fn) -> None:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            fn()
        elif not self.loop.is_closed():
            self.loop.call_soon_threadsafe(fn)

    def poke(self) -> None:
        """The desired state of this machine changed. Thread-safe."""
        self._call(self.dirty.set)

    def request(self, message: dict, timeout: Optional[float] = None) -> concurrent.futures.Future:
        """Send a message that the agent answers with the same request_id. Thread-safe; the
        caller waits on the future (with a timeout) and calls forget() when done. `timeout` is for `Remote` (the
        caller's own wait); a connection here does not use it."""
        rid = f"r{next(_request_ids)}"
        fut: concurrent.futures.Future = concurrent.futures.Future()
        with self._lock:
            self.pending[rid] = fut
        self._call(lambda: self.outbox.put_nowait({**message, "request_id": rid}))
        fut.request_id = rid  # type: ignore[attr-defined]
        return fut

    def answer(self, request_id: str, message: dict) -> bool:
        with self._lock:
            fut = self.pending.pop(request_id, None)
        if fut is None or fut.done():
            return False
        fut.set_result(message)
        return True

    def forget(self, fut: concurrent.futures.Future) -> None:
        with self._lock:
            self.pending.pop(getattr(fut, "request_id", ""), None)

    def fail_pending(self) -> None:
        with self._lock:
            pending, self.pending = self.pending, {}
        for fut in pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("the agent disconnected"))

    def close(self, code: int, reason: str) -> None:
        """Ask the handler to close the socket with this code. Thread-safe; the first code wins."""

        def _set() -> None:
            if self.code is None:
                self.code, self.reason = code, reason
            self.kick.set()

        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            _set()
        elif not self.loop.is_closed():
            self.loop.call_soon_threadsafe(_set)


class Remote:
    """1.8.1 (#571): an agent whose stream another server holds, asked through the extensions' `agent_request` hooks
    (forgeyard/extensions.py): what `Hub.reach` gives a console action instead of a Connection. `features` are the
    ones the agent declared (the machine's row). Only the message-and-answer actions use it
    (extensions.AGENT_REQUESTS); an upload or an image copy needs the stream here."""

    def __init__(self, node) -> None:
        self.node_id, self.name, self.features = node.id, node.name, set(node.features or [])

    def request(self, message: dict, timeout: Optional[float] = None) -> concurrent.futures.Future:
        """The agent's answer as a future, like Connection.request: the hooks run in a worker thread. No hook
        answering is a ConnectionError (the console's "went away")."""
        from forgeyard import extensions

        def ask() -> dict:
            answer = extensions.registry.agent_requested(self.node_id, message, timeout or REMOTE_TIMEOUT)
            if answer is None:
                raise ConnectionError(Hub.other_server_text(self.name))
            return answer

        return _remote_pool.submit(ask)

    def forget(self, fut: concurrent.futures.Future) -> None:
        pass


REMOTE_TIMEOUT = 60.0   # a Remote request whose caller names no wait of its own
_remote_pool = concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="forgeyard-agent-request")


class Hub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._conns: dict[int, Connection] = {}
        self._elsewhere_logged: dict[int, float] = {}

    def attach(self, conn: Connection) -> Optional[Connection]:
        """Register a connection; returns the one it replaced (the caller closes it)."""
        with self._lock:
            old = self._conns.get(conn.node_id)
            self._conns[conn.node_id] = conn
        return old if old is not conn else None

    def detach(self, conn: Connection) -> bool:
        """Forget a connection. False if a newer one for the same machine took its place."""
        with self._lock:
            if self._conns.get(conn.node_id) is conn:
                del self._conns[conn.node_id]
                return True
            return False

    def is_current(self, conn: Connection) -> bool:
        with self._lock:
            return self._conns.get(conn.node_id) is conn

    def connected(self, node_id: int) -> bool:
        with self._lock:
            return node_id in self._conns

    def get(self, node_id: int) -> Optional[Connection]:
        with self._lock:
            return self._conns.get(node_id)

    def node_ids(self) -> list[int]:
        """The machines whose agents are connected to this server."""
        with self._lock:
            return list(self._conns)

    def poke(self, node_id: int) -> bool:
        """Tell this machine's agent that its desired state changed: here if it is connected to this server (True),
        and through the extensions' agent_poke hooks wherever it is connected (several servers on one database)."""
        from forgeyard import extensions

        here = self.poke_here(node_id)
        extensions.registry.agent_poked(node_id)
        return here

    def poke_here(self, node_id: int) -> bool:
        """Poke the agent only if it is connected to this server: what a hook calls when another server changed the
        machine's desired state."""
        conn = self.get(node_id)
        if conn is None:
            return False
        conn.poke()
        return True

    def elsewhere(self, node_id: int, what: str) -> bool:
        """1.8.0 (#196): True when this server shares its database with other servers and does not hold this
        machine's stream, so its agent's `what` (its tunnel, an upload ...), which needs the server that holds the
        stream, cannot be served here. Logged once a minute per machine: a load balancer without source-IP affinity
        for /agent/v1 shows up here. Never on a server that runs alone on its database."""
        from forgeyard import serverlock

        if serverlock.lock.shared is not True or self.connected(node_id):
            return False
        now = time.monotonic()
        with self._lock:
            last = self._elsewhere_logged.get(node_id)
            if last is None or now - last >= ELSEWHERE_LOG_EVERY:
                self._elsewhere_logged[node_id] = now
            else:
                return True
        log.warning("Machine %s's agent sent its %s to this server, but its stream is connected to another server: "
                    "the load balancer in front of the servers must send every /agent/v1 request of one machine to "
                    "one server (source-IP affinity). Answered %s, so the agent reconnects its stream.",
                    node_id, what, ELSEWHERE)
        return True

    def held_elsewhere(self, node) -> bool:
        """1.8.0 (#196): True when this server shares its database with other servers, does not hold this machine's
        stream, and the machine is online (its agent's heartbeats reach the database through another server). Never
        on a server that runs alone on its database."""
        from forgeyard import serverlock

        return serverlock.lock.shared is True and node.status == "online" and not self.connected(node.id)

    def reach(self, node):
        """1.8.1 (#571): what a console action asks the agent through: its Connection here; a Remote when another
        server holds the stream (`held_elsewhere`) and an extension forwards agent requests (`agent_request`); None
        otherwise (offline, or held elsewhere with no such extension: the action answers 409 OTHER_SERVER)."""
        from forgeyard import extensions

        conn = self.get(node.id)
        if conn is not None:
            return conn
        if extensions.registry.agent_request_hooks and self.held_elsewhere(node):
            return Remote(node)
        return None

    def connected_anywhere(self, node) -> bool:
        """1.8.0 (#546): the agent is connected to this server, or (several servers on one database) to another one
        (`held_elsewhere`): what a page says about the machine (`connected`, a stop's or a download's reason, a replica
        not picked up), since the machine's desired state reaches its agent on any server (`poke`). A console action
        that asks the agent something still needs this server (`get`). On a server that runs alone on its database,
        the same as `connected`."""
        return self.connected(node.id) or self.held_elsewhere(node)

    @staticmethod
    def other_server_text(name: str) -> str:
        """What a console action that needs the agent says when `held_elsewhere`."""
        return (f"{name}'s agent is connected to another Forgeyard server behind the load balancer, and this action "
                "reaches only an agent connected to the server that answers it.")

    def close(self, node_id: int, code: int, reason: str) -> bool:
        with self._lock:
            conn = self._conns.get(node_id)
        if conn is None:
            return False
        conn.close(code, reason)
        return True

    def close_all(self, code: int, reason: str) -> int:
        with self._lock:
            conns = list(self._conns.values())
        for conn in conns:
            conn.close(code, reason)
        return len(conns)

    def reset(self) -> None:
        with self._lock:
            self._conns.clear()
            self._elsewhere_logged.clear()


hub = Hub()
