"""System samples of a running training job (1.8.1, #603): its GPU memory and utilisation over time, as Weights &
Biases' and MLflow's system metrics, drawn on the job page by wall-clock time (not by step).

**Where they come from.** No agent change: every heartbeat (every 10 s by default) already carries each card's
`vram_used` and `utilization` and, from 1.7.2 agents on, each replica's own GPU memory (#283,
forgeyard/machines/replica_memory.py). After the server applies a heartbeat (machines/agent_api.py), `record` writes
one sample for each running training job whose replica is on that machine, at most one per SAMPLE_EVERY seconds per
job (per server: after a restart the next heartbeat writes one).

**What is stored.** A `training_events` row of type `system` (TYPE; no migration: `data` is JSON):

- a GPU job: `{"device": "gpu", "gpus": [{"key", "index", "used", "total", "utilization"}], "replica_memory"}`: the
  cards the replica holds, as the heartbeat left them (bytes, utilisation in percent; null when the agent does not
  report one), and the bytes the replica's own processes hold on them, or null with `replica_memory_code` saying why
  (replica_memory.py's codes: `not_reported` for an agent before 1.7.2, `no_reading`, the agent's own);
- a CPU job: `{"device": "cpu", "cpu_utilization"}`: the machine's CPU utilisation in percent (agents report no
  per-process RAM, so there is none).

**Who reads them.** Only `GET /api/training/jobs/{id}/system` (api/training.py), at most MAX_POINTS of them, evenly
thinned. The OpenAI-shaped events list never contains them.
"""

from __future__ import annotations

import time
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import Node, Replica, TrainingEvent, TrainingJob, as_utc
from forgeyard.machines import replica_memory
from forgeyard.training import jobs as tj

TYPE = "system"
SAMPLE_EVERY = 15.0   # seconds between two samples of one job (W&B samples every 15 s)
MAX_POINTS = 2000     # the most samples one answer carries; a longer job's are evenly thinned

# {job id: monotonic time of its last sample}: per server, as dispatch._last_metrics.
_last: dict[int, float] = {}
_clock = time.monotonic   # tests move it


def reset() -> None:
    _last.clear()


def sample(node: Node, r: Replica) -> dict:
    """What one sample holds for this replica (the module's docstring), from the machine's rows as they are now."""
    rows = {a.key: a for a in node.accelerators}
    if not r.gpus:
        cpu = next((a for a in node.accelerators if a.vendor == "cpu"), None)
        return {"device": "cpu", "cpu_utilization": cpu.utilization if cpu is not None else None}
    gpus = [{"key": a.key, "index": a.index, "used": a.vram_used, "total": a.vram_total, "utilization": a.utilization}
            for a in (rows.get(g.get("key")) for g in r.gpus) if a is not None]
    own = replica_memory.of(r) or {}   # a live replica that holds cards always has an answer
    if own.get("measured"):
        return {"device": "gpu", "gpus": gpus, "replica_memory": own["used"]}
    return {"device": "gpu", "gpus": gpus, "replica_memory": None, "replica_memory_code": own.get("code")}


def record(db: DbSession, node: Node) -> int:
    """After a heartbeat from `node`: one `system` event for each running training job whose live replica is there,
    unless the job had one less than SAMPLE_EVERY seconds ago. Returns how many were written (the caller commits)."""
    now = _clock()
    jobs = db.scalars(select(TrainingJob).where(TrainingJob.status == tj.RUNNING, TrainingJob.node_id == node.id,
                                                TrainingJob.workload_id.is_not(None))).all()
    written = 0
    for job in jobs:
        if now - _last.get(job.id, -SAMPLE_EVERY) < SAMPLE_EVERY:
            continue
        r = db.scalar(select(Replica).where(Replica.workload_id == job.workload_id))
        if r is None or r.state not in replica_memory.LIVE:
            continue
        tj.add_event(db, job, "System sample.", type=TYPE, data=sample(node, r))
        _last[job.id] = now
        written += 1
    return written


def forget(job_id: int) -> None:
    _last.pop(job_id, None)


def thin(seqs: list[int], limit: int = MAX_POINTS) -> list[int]:
    """At most `limit` of `seqs` (oldest first), evenly spread, the first and the last always kept."""
    if len(seqs) <= limit:
        return seqs
    if limit < 2:
        return seqs[-limit:] if limit else []
    step = (len(seqs) - 1) / (limit - 1)
    return [seqs[round(i * step)] for i in range(limit)]


def samples(db: DbSession, job: TrainingJob) -> dict:
    """The answer of GET /api/training/jobs/{id}/system: `data` oldest first, each sample's data with `at` (Unix
    seconds, to the millisecond); `total` the samples stored, `thinned` whether `data` holds fewer."""
    seqs = list(db.scalars(select(TrainingEvent.seq).where(TrainingEvent.job_id == job.id, TrainingEvent.type == TYPE)
                           .order_by(TrainingEvent.seq)).all())
    keep = thin(seqs)
    rows = db.scalars(select(TrainingEvent).where(TrainingEvent.job_id == job.id, TrainingEvent.seq.in_(keep))
                      .order_by(TrainingEvent.seq)).all() if keep else []
    return {"object": "list",
            "data": [{"at": round(as_utc(e.at).timestamp(), 3), **(e.data or {})} for e in rows],
            "total": len(seqs), "thinned": len(keep) < len(seqs)}
