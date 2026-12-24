"""Each replica's own GPU memory (1.7.2, #283), read with every heartbeat.

On a card that other work shares, the card's used memory says nothing about one replica: it moves with every other
tenant. What a replica holds is the sum of what its own processes hold, which NVML reports per process
(`nvmlDeviceGetComputeRunningProcesses`). The driver lists only the processes of the caller's process namespace, so
how the agent finds a replica's share depends on where the agent runs:

- an agent that sees the host's pids (on the host, or a container with `--pid=host`) matches NVML's pids with the
  replica's: a process replica's process group and everything started below it (runtime `pids`, from /proc); a
  container replica's processes as the engine lists them (`docker top` / `podman top … hpid`), host pids already;
- an agent in its own process namespace (a container without `--pid=host`) gets no process at all from NVML. For a
  container replica it runs `nvidia-smi --query-compute-apps=gpu_uuid,used_memory` inside the replica's container
  (runtime `gpu_apps`): there the driver lists the replica's own processes only, so it sums every line per card, with
  no pid matching. A process replica it cannot match, and says so.

The heartbeat then carries, for each live replica with GPUs, `{id, used, peak, gpus: [{key, used}]}` in bytes, summed
over the cards its processes are on, or `{id, code, reason}` when it cannot be measured. `peak` is the highest `used`
sampled since the replica became ready (once per heartbeat, so a spike shorter than the heartbeat interval can be
missed); it starts again when the replica restarts or the agent does. Never a guess: a process whose memory the
driver does not give (no permission, MIG, vGPU) makes the whole replica "not measured", not a smaller number.
Servers before 1.7.2 ignore the field.
"""

from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass
from typing import Any, Optional

from forgeyard.agent.workloads.records import Record

LIVE = ("starting", "running", "healthy", "unhealthy")
READY = ("running", "healthy", "unhealthy")
# PROC_PID_INIT_INO: the inode of the kernel's first process namespace, the host's.
INIT_PID_NS = 0xEFFFFFFC
REASON_MAX = 300
MIB = 1024**2
IN_CONTAINER = "read inside the replica's container, as the agent does not see the host's pids"


def host_pid_namespace(path: str = "/proc/self/ns/pid") -> Optional[bool]:
    """Whether the agent sees the host's pids (None: cannot tell)."""
    try:
        m = re.search(r"\[(\d+)\]", os.readlink(path))
    except OSError:
        return None
    return None if m is None else int(m.group(1)) == INIT_PID_NS


@dataclass
class Target:
    rec: Record          # a copy taken on the event loop: the reading runs in a thread
    runtime: Any
    ready: bool


def _not_measured(rec_id: str, code: str, reason: str) -> dict:
    return {"id": rec_id, "code": code, "reason": reason[:REASON_MAX]}


class ReplicaMemory:
    def __init__(self, inventory, host_pidns: Optional[bool] = None):
        self.inventory = inventory
        self.host_pidns = host_pid_namespace() if host_pidns is None else host_pidns
        self._peaks: dict[str, tuple[tuple, int]] = {}   # replica id -> ((generation, started_at), peak bytes)

    def targets(self, supervisor) -> list[Target]:
        """The live replicas with GPUs (called on the event loop)."""
        out = []
        for rec in list(supervisor.records.values()):
            if rec.final or rec.state not in LIVE or not rec.gpus:
                continue
            out.append(Target(copy.copy(rec), supervisor.runtimes.get(rec.runtime),
                              rec.state in READY and not rec.loading))
        return out

    def read(self, targets: list[Target]) -> list[dict]:
        """One reading per target (blocking: NVML, /proc, the container engine)."""
        live = {t.rec.id for t in targets}
        for rid in [rid for rid in self._peaks if rid not in live]:
            del self._peaks[rid]
        if not targets:
            return []
        procs, errors, problem = self.inventory.gpu_processes()
        return [self._one(t, procs, errors, problem) for t in targets]

    def _one(self, t: Target, procs: Optional[dict], errors: dict, problem: Optional[str]) -> dict:
        rec = t.rec
        if any(g.get("vendor") != "nvidia" for g in rec.gpus):
            return _not_measured(rec.id, "not_nvidia", "only NVIDIA cards report each process's memory (through NVML)")
        if rec.runtime == "container" and self.host_pidns is False:
            return self._in_container(t)
        if procs is None:
            return _not_measured(rec.id, "nvml", problem or "NVML is not available here")
        bad = [errors[g.get("key")] for g in rec.gpus if g.get("key") in errors]
        if bad:
            return _not_measured(rec.id, "nvml", f"NVML could not list the processes on its GPU: {bad[0]}")
        if rec.runtime == "process" and self.host_pidns is False:
            return _not_measured(rec.id, "pid_namespace",
                                 "the agent runs in its own process namespace (a container without --pid=host), so "
                                 "the driver's process IDs cannot be matched with the replica's")
        lister = getattr(t.runtime, "pids", None)
        if lister is None:
            return _not_measured(rec.id, "pids", f"the {rec.runtime} runtime cannot list the replica's processes")
        try:
            mine = lister(rec)
        except Exception as e:
            return _not_measured(rec.id, "pids", f"its processes could not be listed: {str(e) or type(e).__name__}")
        per: dict[str, int] = {}
        for key, items in procs.items():
            for pid, used in items:
                if pid not in mine:
                    continue
                if used is None:
                    return _not_measured(rec.id, "no_process_memory",
                                         "the NVIDIA driver does not give its processes' memory here (no permission, "
                                         "or a MIG or vGPU card)")
                per[key] = per.get(key, 0) + used
        if not per:
            return _not_measured(rec.id, "not_found", "none of its processes holds memory on a GPU")
        return self._reading(t, per)

    def _in_container(self, t: Target) -> dict:
        """A container replica, for an agent in its own process namespace: nvidia-smi inside the container lists the
        replica's own processes only; each line is "GPU-<uuid>, <MiB>"."""
        rec = t.rec
        reader = getattr(t.runtime, "gpu_apps", None)
        if reader is None:
            return _not_measured(rec.id, "nvidia_smi", f"the {rec.runtime} runtime cannot run nvidia-smi in the "
                                                       f"replica ({IN_CONTAINER})")
        try:
            out = reader(rec)
        except Exception as e:
            return _not_measured(rec.id, "nvidia_smi", f"{str(e) or type(e).__name__} ({IN_CONTAINER})")
        keys = {g.get("key") for g in rec.gpus}
        per: dict[str, int] = {}
        for line in out.splitlines():
            if not line.strip():
                continue
            uuid, _, mib = (part.strip() for part in line.partition(","))
            if mib.startswith("["):   # [N/A], [Not Supported], [Insufficient Permissions]
                return _not_measured(rec.id, "no_process_memory",
                                     "the NVIDIA driver does not give its processes' memory here (no permission, or "
                                     f"a MIG or vGPU card; {IN_CONTAINER})")
            key = f"nvidia:{uuid}"
            if not mib.isdigit() or key not in keys:
                return _not_measured(rec.id, "nvidia_smi", f"nvidia-smi in the replica said {line.strip()[:80]!r}, "
                                                           f"not a memory amount on one of its GPUs ({IN_CONTAINER})")
            per[key] = per.get(key, 0) + int(mib) * MIB
        if not per:
            return _not_measured(rec.id, "not_found", f"none of its processes holds memory on a GPU ({IN_CONTAINER})")
        return self._reading(t, per)

    def _reading(self, t: Target, per: dict[str, int]) -> dict:
        rec = t.rec
        used_total = sum(per.values())
        mark = (rec.generation, rec.started_at)
        old = self._peaks.get(rec.id)
        peak = old[1] if old is not None and old[0] == mark else None
        if t.ready:
            peak = max(peak or 0, used_total)
        if peak is not None:
            self._peaks[rec.id] = (mark, peak)
        else:
            self._peaks.pop(rec.id, None)
        return {"id": rec.id, "used": used_total, "peak": peak,
                "gpus": [{"key": k, "used": v} for k, v in sorted(per.items())]}
