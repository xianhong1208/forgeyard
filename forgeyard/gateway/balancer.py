"""Which replica gets the next request: the one with the fewest requests in flight through this
server (least load, as SkyPilot's SkyServe does). Ties go round in turn, so with one request at a
time the replicas simply alternate.

A replica the gateway could not connect to is tried last for a few seconds (`PENALTY`): the agent
reports a dead engine within seconds, and until it does, requests should not keep knocking on it.
The penalty ends early when the replica has become ready again since (it was restarted).

1.6.1 (#190): how long each replica had at least one request in flight (`take_busy`): the busy part of its GPU hours
(forgeyard/workloads/gpu_hours.py).

A replica the autoscaler removes is **drained** first (1.5.0, #37; forgeyard/workloads/autoscale.py): it takes no new
request (try_acquire refuses it, order puts it last), the ones it has finish, and `drained` says when none is left.

Batch lines (1.6.6, #192; forgeyard/gateway/batches.py) take slots here too, marked as batch slots
(`try_acquire(..., batch=True)`, `release(..., batch=True)`): they count in `inflight` like any request (a live
request sees the replica as busy as it is), and `live_in_flight` leaves them out, for the autoscaler's load.

Several servers on one database (1.8.0, #196, enterprise): an extension's `peers` view adds the requests the other
servers have in flight on each replica (their last report, about every second) to the least-load order, and says which
replicas another server drains (its autoscaler): those take nothing new here either (`try_acquire` refuses them, `order`
puts them last). This server's own drain counts as `drained` only once every other server has seen it and has nothing
in flight on the replica. A deployment's concurrency cap stays per server. `report()` is what a server reports.
Without such an extension nothing here changes.

Provider targets (1.2) are counted the same way, keyed "pm:<provider model id>", and one that
failed (429, 5xx, no connection) cools down for longer (`PROVIDER_COOLDOWN`, or the provider's
Retry-After when that is longer, up to `PROVIDER_COOLDOWN_MAX`).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from forgeyard import extensions

PENALTY = 15.0
PROVIDER_COOLDOWN = 30.0        # seconds a failed provider target is tried last
PROVIDER_COOLDOWN_MAX = 300.0   # the longest a provider's Retry-After can make it


@dataclass
class Target:
    """One ready replica of a route."""

    uid: str
    ordinal: int
    url: str                         # http://address:port, or (1.4.5) https://address:port
    machine: Optional[str]
    secret: Optional[str]            # its internal key (never logged or returned)
    protected: bool                  # its agent gave the engine that key
    ready_since: float = 0.0         # when it last became ready (epoch seconds)
    # 1.4.5 (#163): the machine's binding name its guard's certificate must carry (https:// only; None: plain HTTP).
    tls_name: Optional[str] = None
    # 1.6.3 (#40): which replica row and machine it is (the request log names them).
    node_id: Optional[int] = None
    replica_id: Optional[int] = None

    @property
    def ext(self) -> dict:
        """The request extensions that make the gateway check this replica's machine (security/replica_tls.py)."""
        return {"sni_hostname": self.tls_name} if self.tls_name else {}


class Balancer:
    def __init__(self, clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time):
        self._clock = clock
        self._wall = wall
        self._lock = threading.Lock()
        self.inflight: dict[str, int] = {}
        self.served: dict[str, int] = {}           # requests sent per replica since the server started
        self._turn: dict[str, int] = {}
        self._failed: dict[str, tuple[float, float]] = {}   # uid -> (penalty until, wall time of the failure)
        self._cool: dict[str, float] = {}                    # provider target -> cooled down until
        self._listeners: list[Callable[[str], None]] = []    # told when a slot is released (1.4.5)
        self._draining: set[str] = set()                     # replicas being drained: no new requests (1.5.0)
        # 1.6.1 (#190): since when a replica has had a request in flight, and its busy seconds not yet taken.
        self._busy_since: dict[str, float] = {}
        self._busy: dict[str, float] = {}
        self.batch: dict[str, int] = {}                     # of `inflight`, the batch lines (1.6.6)

    def reset(self) -> None:
        with self._lock:
            self.inflight.clear()
            self.served.clear()
            self._turn.clear()
            self._failed.clear()
            self._cool.clear()
            self._draining.clear()
            self._busy_since.clear()
            self._busy.clear()
            self.batch.clear()

    def order(self, route: str, targets: list[Target]) -> list[Target]:
        """Every target, best first: not being drained, not recently failed, fewest in flight, then in turn."""
        if not targets:
            return []
        peers = extensions.registry.peer_view()   # 1.8.0 (#196): the other servers' counts and drains
        elsewhere = {t.uid: (peers.draining(t.uid), peers.in_flight(t.uid)) for t in targets}
        now = self._clock()
        with self._lock:
            turn = self._turn.get(route, 0)
            self._turn[route] = turn + 1
            n = len(targets)

            def key(item):
                i, t = item
                until, at = self._failed.get(t.uid, (0.0, 0.0))
                failed = until > now and at >= t.ready_since  # not if it became ready again after failing
                drained_there, there = elsewhere[t.uid]
                return (t.uid in self._draining or drained_there, failed, self.inflight.get(t.uid, 0) + there,
                        (i - turn) % n)

            return [t for _, t in sorted(enumerate(targets), key=key)]

    def _take_slot(self, uid: str) -> None:
        """One more request in flight (the lock is held)."""
        if not self.inflight.get(uid) and not uid.startswith("pm:"):   # replicas only: provider targets hold no GPU
            self._busy_since[uid] = self._clock()
        self.inflight[uid] = self.inflight.get(uid, 0) + 1
        self.served[uid] = self.served.get(uid, 0) + 1

    def acquire(self, uid: str) -> None:
        with self._lock:
            self._take_slot(uid)

    def try_acquire(self, uid: str, cap: Optional[int], batch: bool = False) -> bool:
        """Take a slot only while the replica has fewer than `cap` requests in flight (its deployment's
        concurrency): the check and the count happen together, so two requests cannot both take the
        last slot. No cap: always. Never on a replica being drained (1.5.0), here or by another server (1.8.0).
        `batch` (1.6.6): a batch line's slot."""
        if extensions.registry.peer_view().draining(uid):
            return False
        with self._lock:
            if uid in self._draining:
                return False
            if cap and self.inflight.get(uid, 0) >= cap:
                return False
            self._take_slot(uid)
            if batch:
                self.batch[uid] = self.batch.get(uid, 0) + 1
            return True

    def drain(self, uid: str) -> None:
        """Send this replica nothing new (the autoscaler removes it once `drained`)."""
        with self._lock:
            self._draining.add(uid)

    def undrain(self, uid: str) -> None:
        with self._lock:
            self._draining.discard(uid)

    def draining(self, uid: str) -> bool:
        with self._lock:
            return uid in self._draining

    def drained(self, uid: str) -> bool:
        """Being drained, and nothing in flight on it any more: checked under the same lock as try_acquire, so no
        request can take a slot on it in between. With other servers (1.8.0), also nothing in flight there, and each of
        them has seen the drain."""
        with self._lock:
            if not (uid in self._draining and not self.inflight.get(uid, 0)):
                return False
        return extensions.registry.peer_view().drained(uid)

    def listen(self, fn: Callable[[str], None]) -> None:
        """Call fn(uid) whenever a slot is released (the gateway's waiting line, forgeyard/gateway/waiting.py)."""
        with self._lock:
            if fn not in self._listeners:
                self._listeners.append(fn)

    def unlisten(self, fn: Callable[[str], None]) -> None:
        with self._lock:
            if fn in self._listeners:
                self._listeners.remove(fn)

    def release(self, uid: str, batch: bool = False) -> None:
        with self._lock:
            if batch:
                n = self.batch.get(uid, 0) - 1
                if n > 0:
                    self.batch[uid] = n
                else:
                    self.batch.pop(uid, None)
            left = self.inflight.get(uid, 0) - 1
            if left > 0:
                self.inflight[uid] = left
            else:
                self.inflight.pop(uid, None)
                since = self._busy_since.pop(uid, None)
                if since is not None:
                    self._busy[uid] = self._busy.get(uid, 0.0) + max(0.0, self._clock() - since)
            listeners = list(self._listeners)
        for fn in listeners:
            fn(uid)

    def failed(self, uid: str, reached: bool = False) -> None:
        """Try the replica last for a while. `reached`: it got the request (and then broke off or went
        silent), so it still counts as served."""
        with self._lock:
            self._failed[uid] = (self._clock() + PENALTY, self._wall())
            if not reached:
                self.served[uid] = max(0, self.served.get(uid, 0) - 1)  # it never got the request

    def cool_down(self, key: str, seconds: float) -> None:
        with self._lock:
            self._cool[key] = max(self._cool.get(key, 0.0), self._clock() + max(0.0, seconds))

    def cooldown_left(self, key: str) -> float:
        with self._lock:
            return max(0.0, self._cool.get(key, 0.0) - self._clock())

    def take_busy(self, uid: str) -> float:
        """Seconds this replica had at least one request in flight since the last call (or since the server started),
        the request still in flight counted up to now."""
        with self._lock:
            busy = self._busy.pop(uid, 0.0)
            since = self._busy_since.get(uid)
            if since is not None:
                now = self._clock()
                busy += max(0.0, now - since)
                self._busy_since[uid] = now
            return busy

    def snapshot(self, uid: str) -> dict:
        with self._lock:
            return {"in_flight": self.inflight.get(uid, 0), "served": self.served.get(uid, 0)}

    def report(self) -> tuple[dict[str, tuple[int, int]], list[str]]:
        """1.8.0 (#196): what this server reports to the others: {replica uid: (requests in flight, of those not batch
        lines)} (replicas only, not provider targets) and the replicas this server drains."""
        with self._lock:
            flight = {uid: (n, n - self.batch.get(uid, 0)) for uid, n in self.inflight.items()
                      if n and not uid.startswith("pm:")}
            return flight, sorted(self._draining)

    def live_in_flight(self, uid: str) -> int:
        """Requests in flight on the replica that are not batch lines (1.6.6): what the autoscaler counts."""
        with self._lock:
            return self.inflight.get(uid, 0) - self.batch.get(uid, 0)


balancer = Balancer()
