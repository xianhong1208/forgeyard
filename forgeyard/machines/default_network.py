"""Replicas whose container still runs on the container engine's default network (1.7.1, #469).

From 1.7 (#461) an agent starts every replica container on a network of Forgeyard's own, apart from other containers.
Containers an older agent started stay on the default network until their next start: the agent adopts them, and
each status it sends for such a replica carries `default_network: true` until that start. Setup health and the
machine's page name their deployments (`replicas-default-network`). An older agent sends nothing, and nothing is
shown. The state lives in this process only: every agent sends a full status when it connects, so it is back as soon
as the agents reconnect after a restart.
"""

from __future__ import annotations

_uids: set[str] = set()


def note(uid: str, on_default: bool) -> None:
    """What the agent's latest status says about the replica `uid`."""
    if on_default:
        _uids.add(uid)
    else:
        _uids.discard(uid)


def on_default(uid: str) -> bool:
    return uid in _uids


def reset() -> None:
    _uids.clear()
