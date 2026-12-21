"""Whether the server reaches each ready replica (1.6.10, #437).

An agent checks its replicas on its own machine, and its connection to the server goes out from there. The gateway
connects the other way: to the address and host port the replica's agent published (machines/replica_address.py
decides which). A firewall or NAT in between, or a server on another network, lets the first through and stops the
second, so a replica could be healthy where it runs while every request to it timed out, with nothing saying why.

So the server opens a TCP connection to each ready replica's first port, the one the gateway dials, every
PROBE_SECONDS. The gateway's client connects directly (gateway/upstream.py: no proxy), so this is the same path.
A replica that fails FAILS_TO_REPORT rounds in a row is unreachable: Setup health shows it
(`replica-unreachable`), the deployment's page marks it, and the gateway's 502 names it. Nothing changes where
requests go. The state lives in this process only; after a restart the rounds start again.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy import select

from forgeyard.db import Replica, new_session, utcnow

log = logging.getLogger("forgeyard")

PROBE_SECONDS = 15.0
CONNECT_TIMEOUT = 3.0
FAILS_TO_REPORT = 2   # one lost connection attempt is not a finding


@dataclass
class Check:
    address: str
    port: int
    fails: int = 0
    error: Optional[str] = None
    since: Optional[datetime] = None   # the first failure of the current run of failures


_checks: dict[str, Check] = {}


def unreachable(uid: str) -> Optional[Check]:
    """The failed check of a replica the server does not reach, or None (reached, or not checked enough yet)."""
    c = _checks.get(uid)
    return c if c is not None and c.fails >= FAILS_TO_REPORT else None


def reset() -> None:
    _checks.clear()


def targets() -> dict[str, tuple[str, int, str]]:
    """Each ready replica's dialled address: uid -> (address, host port, machine name)."""
    from forgeyard.models.routes import _ready

    db = new_session()
    try:
        out = {}
        for r in db.scalars(select(Replica).where(Replica.node_id.is_not(None))).all():
            port = next(iter(r.ports or []), None)
            if not port or not port.get("address") or not port.get("host_port") or not _ready(r, r.workload):
                continue
            if r.node is not None and r.node.reach_via == "tunnel":   # 1.7.0 (#194): never dialled
                continue
            out[r.uid] = (str(port["address"]), int(port["host_port"]), r.node.name if r.node else "?")
        return out
    finally:
        db.close()


async def connect(address: str, port: int, timeout: float = CONNECT_TIMEOUT) -> Optional[str]:
    """None when a TCP connection to address:port opens within `timeout`, else why not."""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(address, port), timeout)
    except asyncio.TimeoutError:
        return f"no answer within {timeout:g} s"
    except ConnectionRefusedError:
        return "connection refused"
    except OSError as e:
        return e.strerror or type(e).__name__
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return None


async def probe_once() -> None:
    found = await asyncio.to_thread(targets)
    for uid in list(_checks):
        if uid not in found:
            del _checks[uid]
    uids = list(found)
    results = await asyncio.gather(*(connect(found[u][0], found[u][1]) for u in uids))
    for uid, error in zip(uids, results):
        address, port, machine = found[uid]
        c = _checks.get(uid)
        if c is None or (c.address, c.port) != (address, port):
            c = _checks[uid] = Check(address, port)
        was = c.fails >= FAILS_TO_REPORT
        if error is None:
            if was:
                log.info("The server reaches %s's replica at %s:%s again.", machine, address, port)
            c.fails, c.error, c.since = 0, None, None
            continue
        c.fails += 1
        c.error = error
        c.since = c.since or utcnow()
        if c.fails == FAILS_TO_REPORT:
            log.warning("The server cannot reach %s's replica at %s:%s (%s): the gateway's requests to it fail. "
                        "Open the machine's port range to the server, or connect them with a VPN.",
                        machine, address, port, error)


async def run_forever(interval: float = PROBE_SECONDS) -> None:
    while True:
        await asyncio.sleep(interval)   # first round after one interval: replicas report in after a start
        try:
            await probe_once()
        except Exception:  # keep checking whatever one round hit (a locked database, say)
            log.exception("Replica reachability check failed")
