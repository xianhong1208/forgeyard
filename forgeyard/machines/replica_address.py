"""Where the gateway may send a replica's traffic (1.6.5, security).

An agent reports, for each replica, the address and host port its key guard listens on (`ReplicaStatusIn.ports`),
and the gateway, the deployments' Try it and video downloads dial exactly that. Until 1.6.5 the server stored the
report as it came, so a machine decided where the server's requests went. Now the server decides. A reported port
is kept for dialling only when:

- its address is an IP address (no host name, path, user info or port in it), and
- that address is the one the machine connects from (the peer of its connection, through `TRUSTED_PROXIES` as for
  any client), or lies in one of `REPLICA_NETWORKS` (an agent publishing on another address than it connects from:
  `FORGEYARD_BIND_ADDRESS`, a NAT), and
- its host port is inside the port range the agent announced in its hello (agents from 1.4.2; older ones do not
  announce one, and their ports are not compared).

What an honest agent reports passes: it publishes on its own end of the connection (since 1.4.0) unless
`FORGEYARD_BIND_ADDRESS` names another address, and on ports from its own range. That includes a machine whose
connection reaches the server through an SSH tunnel ending on the server's host (the guide's offline machine): it
connects to the tunnel's end on its own host, so it publishes on 127.0.0.1, and its connection arrives from the
server's host's 127.0.0.1 too, where the tunnel also forwards its port range. A loopback address is therefore
accepted only from a machine whose connection comes from the server's own host; a machine elsewhere can no longer
send the gateway to the server's own ports.

A refused port keeps no `address`, so nothing dials it; `refused` says why and `reported` what the agent said. The
server logs each refusal once, and the setup advisor shows it (`replica-address-refused`). The decision depends on
the connection, so the stored ports of a machine are decided again at each of its hellos (the agent then sends
every replica again anyway, after the first desired list).
"""

from __future__ import annotations

import ipaddress
import logging
from functools import lru_cache
from typing import Optional

from forgeyard.config import get_settings

log = logging.getLogger("forgeyard")

REPORTED_MAX = 64   # what PortOut.address accepts


def _ip(value) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """An IP address as text, nothing else (an IPv4-mapped IPv6 address compares as IPv4)."""
    if not isinstance(value, str) or not value or len(value) > REPORTED_MAX:
        return None
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


@lru_cache(maxsize=8)
def networks(text: str) -> tuple:
    """REPLICA_NETWORKS as networks (a bare address is a network of one). The setting is checked at start."""
    return tuple(ipaddress.ip_network(part.strip(), strict=False) for part in text.split(",") if part.strip())


def problem(node, port: dict) -> Optional[str]:
    """Why the gateway must not dial this reported port of a replica on `node`, or None. A port without an
    address is not dialled anyway (nothing to decide)."""
    from forgeyard.workloads import placement

    reported = port.get("address")
    if reported is None or reported == "":
        return None
    ip = _ip(reported)
    if ip is None:
        return "the address is not an IP address"
    host_port = port.get("host_port")
    if type(host_port) is not int or not 1 <= host_port <= 65535:
        return "no valid host port"
    span = placement.port_range(node)
    if span is not None and not span[0] <= host_port <= span[1]:
        return f"port {host_port} is outside the machine's port range {span[0]}-{span[1]}"
    peer = _ip((getattr(node, "ip", None) or "").split("%", 1)[0])
    if peer is not None and ip == peer:
        return None
    if any(ip.version == n.version and ip in n for n in networks(get_settings().replica_networks)):
        return None
    return (f"the machine connects from {getattr(node, 'ip', None) or 'an unknown address'}, and {ip} is neither "
            "that address nor in REPLICA_NETWORKS")


def decide(node, ports: list[dict], before: Optional[list] = None) -> list[dict]:
    """The ports to store for a replica: those refused lose their address (`refused`, `reported` say why and what).
    `before`: what was stored, so a refusal is logged once, when it starts or changes."""
    out = []
    earlier = {str(p.get("name")): p for p in (before or []) if isinstance(p, dict)}
    for p in ports:
        p = dict(p)
        reported = p.get("address") if p.get("address") is not None else p.get("reported")
        p.pop("refused", None)
        p.pop("reported", None)
        p["address"] = reported
        why = problem(node, p)
        if why is not None:
            text = str(reported)[:REPORTED_MAX]
            p.update(address=None, refused=why, reported=text)
            seen = earlier.get(str(p.get("name"))) or {}
            if seen.get("refused") != why or seen.get("reported") != text:
                log.warning("Machine %r reported a replica address the gateway will not dial (%r, port %r): %s.",
                            getattr(node, "name", "?"), text, p.get("host_port"), why)
        out.append(p)
    return out


def refused(ports) -> Optional[dict]:
    """The first refused port of a replica, or None."""
    return next((p for p in ports or [] if isinstance(p, dict) and p.get("refused")), None)


def recheck(db, node) -> None:
    """At a hello: the peer (and the port range) may have changed, so decide every stored port of the machine's
    replicas again."""
    from sqlalchemy import select

    from forgeyard.db import Replica

    for r in db.scalars(select(Replica).where(Replica.node_id == node.id)).all():
        if r.ports:
            ports = decide(node, list(r.ports), list(r.ports))
            if ports != r.ports:
                r.ports = ports
