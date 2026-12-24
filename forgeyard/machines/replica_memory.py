"""What a replica's own processes hold on its GPUs (1.7.2, #283), as the deployment page and the API show it.

The agent reads it per process with every heartbeat (agent/gpu_memory.py: NVML, or nvidia-smi inside a container
replica when the agent does not see the host's pids); the server keeps the last
heartbeat's readings in `nodes.runtime_info["replica_memory"]` ({at, replicas: {replica uid: reading}}; no migration:
it is replaced every 10 s and a reconnect drops it until the next heartbeat). A replica is never shown the card's
used memory instead, nor 0: what cannot be measured says why.

Codes when not measured: `not_reported` (the machine's agent sends no readings: before 1.7.2), `no_reading` (none for
this replica in the last heartbeat yet), and the agent's own: `not_nvidia`, `nvml`, `pid_namespace`, `pids`,
`nvidia_smi` (1.7.2rc2), `no_process_memory`, `not_found`.
"""

from __future__ import annotations

from typing import Optional

from forgeyard.db import Replica
from forgeyard.machines.store import REPLICA_MEMORY_KEY

LIVE = ("starting", "running", "healthy", "unhealthy")


def of(r: Replica) -> Optional[dict]:
    """None for a replica that holds no GPU now (none assigned, not placed, not running)."""
    if not r.gpus or r.node is None or r.final or r.state not in LIVE:
        return None
    report = (r.node.runtime_info or {}).get(REPLICA_MEMORY_KEY)
    if not isinstance(report, dict):
        return {"measured": False, "code": "not_reported",
                "reason": "the machine's agent does not report it (agents before 1.7.2 do not)"}
    got = (report.get("replicas") or {}).get(r.uid)
    at = report.get("at")
    if not isinstance(got, dict):
        return {"measured": False, "code": "no_reading", "reason": "no reading from the agent yet", "at": at}
    if got.get("used") is None:
        return {"measured": False, "code": got.get("code") or "unknown", "reason": got.get("reason"), "at": at}
    index = {g.get("key"): g.get("index") for g in r.gpus}
    return {"measured": True, "used": got["used"], "peak": got.get("peak"), "at": at,
            "gpus": [{"key": g["key"], "index": index.get(g["key"]), "used": g["used"]} for g in got.get("gpus") or []]}
