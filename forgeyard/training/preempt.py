"""Preemption by serving (1.8.1, #41, #579).

A training job is preemptible unless an admin made it otherwise (`training_jobs.preemptible`). When a replica of a
model deployment fits on no machine, the scheduler asks `room`: it evaluates the machines again as if the training
replicas of preemptible running jobs held nothing (placement's `release`: their reservations ignored, the memory they
use now counted back), and on the machine it would choose, takes the fewest of them that make the replica fit, newest
first (they lost the least work). The scheduler places the replica there and `stop`s those jobs: their workloads are
stopped like a person's Stop, so the agent sends the trainer SIGTERM and gives it the recipe's stop_grace to save a
checkpoint, and the agent starts the serving replica only once the trainer is gone (its supervisor runs every stop
before any start, agent/workloads/supervisor.py reconcile_once).
The dispatcher sees the stopped replica and puts the job back in the queue (training/dispatch.py follow); it resumes
from its checkpoint, on that machine when there is room again, else elsewhere (the dataset is fetched again; the
checkpoint stays on the first machine).
"""

from __future__ import annotations

from typing import Callable, Collection, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import Replica, TrainingJob, Workload
from forgeyard.training import jobs as tj

RUNTIME = "training"


def releasable(db: DbSession) -> dict[int, Replica]:
    """The placed replicas of running preemptible jobs, by replica id."""
    rows = db.execute(select(Replica, TrainingJob).join(Workload, Workload.id == Replica.workload_id)
                      .join(TrainingJob, TrainingJob.workload_id == Workload.id)
                      .where(Workload.runtime == RUNTIME, Workload.desired_state == "running",
                             Replica.final.is_(False), Replica.node_id.is_not(None),
                             TrainingJob.status == tj.RUNNING, TrainingJob.preemptible.is_(True))).all()
    return {r.id: r for r, _ in rows}


def room(db: DbSession, ctx, pick: Callable, *, exclude: Optional[int] = None, extra: Optional[dict] = None,
         release: Collection[int] = (), credit=None, ports: Optional[dict] = None):
    """When nothing fits: (option, replicas to stop) once preemptible training jobs stop, or (None, [])."""
    from forgeyard.models import scheduler

    spare = releasable(db)
    if not spare:
        return None, []
    verdicts = scheduler.evaluate(db, ctx, exclude=exclude, extra=extra, release=set(release) | set(spare),
                                  credit=credit, ports=ports)
    opt = pick(verdicts)
    if opt is None:
        return None, []
    node = opt.node
    here = sorted((r for r in spare.values() if r.node_id == node.id and r.id not in release),
                  key=lambda r: r.started_at.timestamp() if r.started_at else float("inf"), reverse=True)
    chosen: list[Replica] = []
    for r in here:
        chosen.append(r)
        v = scheduler.evaluate_node(db, node, ctx, exclude=exclude, extra=(extra or {}).get(node.id),
                                    release=set(release) | {c.id for c in chosen},
                                    credit=credit[1] if credit is not None and credit[0] == node.id else None,
                                    ports=(ports or {}).get(node.id, 0))
        if v.fits:
            return v.option, chosen
    return opt, chosen


def resume(job: TrainingJob, r: Replica) -> tuple[str, dict]:
    """What a job stopped now resumes from, in a "Stopping: ..." event (#656): words and event data. Once this attempt's
    training began (the replica's first metrics line, workloads/state.py), from the checkpoint the trainer saves on
    SIGTERM (the trainer contract, images/train/forgeyard_train.py), even when it has an older one: its step is not
    known yet (#663: "resumes from step 931", then it saved 993). Else (still loading), from its newest checkpoint's
    step; else nothing is saved and it starts again from step 0."""
    if r.ready_at is not None:
        return "resumes from the checkpoint it saves as it stops", {"resume_step": None, "resume_from": "stop"}
    if job.checkpoint_step:
        return f"resumes from step {job.checkpoint_step}", {"resume_step": job.checkpoint_step}
    return "starts again from step 0", {"resume_step": None, "resume_from": "start"}


def stop(db: DbSession, replicas: list[Replica], deployment: str, machine: str) -> set[int]:
    """Stop the jobs of these training replicas to make room for `deployment`; the machines to poke."""
    from forgeyard.machines.hub import hub
    from forgeyard.training import dispatch
    from forgeyard.workloads import state

    nodes: set[int] = set()
    for r in replicas:
        job = dispatch.job_of(db, r.workload_id)
        nodes |= state.stop(db, r.workload, hub.connected_anywhere)
        if job is not None:
            words, data = resume(job, r)
            tj.add_event(db, job, f"Stopping: deployment {deployment} needs {machine}; the job goes back to the "
                                  f"queue and {words}.", level="warn",
                         data={"code": "stopping", "deployment": deployment, "machine": machine, **data})
    return nodes
