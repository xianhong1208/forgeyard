"""The training dispatcher (1.8.1, #41, #577): places queued training jobs on machines and follows them to the end.

**Where a job runs.** Each round (TICK_SECONDS, on the leader only: `extensions.LEADER_WORK` "training") takes
`jobs.startable(db)`, oldest first. A job goes to an online machine whose agent has the training feature
(machines/protocol.py: FEATURE_TRAINING; an older agent is never sent one), of the job's team when the team has
machines (as deployments, models/scheduler.team_scope), trying the machine of its last attempt first. A job with a
checkpoint runs only on the machine that holds it, or waits for it (1.8.1, #623, #624; training/retry.py): while it is
offline for at most the days a checkpoint is kept; after that, or when the machine was removed, the job starts from
step 0 anywhere, saying so. On that machine the trainer recipe's variants are tried in order: the first one that matches a card (or
the CPU), trains the job's method, and fits, runs it. A GPU variant takes one whole card (`share: exclusive`) that has
the training estimate free (forgeyard/training/estimate.py); a CPU variant reserves the estimate in the machine's RAM
pool, as a CPU model replica does. A job that ran before keeps the device kind of that attempt (#592): a job stopped on
a GPU waits for a GPU and never resumes on the CPU variant, whose steps are 1-2 orders of magnitude slower. The fit is
the workloads' own (placement.fit: the runtime, the machine's image rules, ports, cards, memory), under the placement
lock, so a deployment and a job never take the same room.

**What runs.** A workload of runtime "training" (kind task, never restarted, no retries) with one replica, placed
already: its spec is the variant rendered (image or command, the recipe's arguments with ${MODEL_PATH}, ${TRAIN_IN}
and ${TRAIN_OUT}), its model block the base model (fetched like a deployment's, through the server's relay when the
machine uses it). `desired_block` adds what the agent needs to make the job's directories: job.json and the dataset
files, which the agent downloads from TRAINING_PATH with its machine credential (training/agentapi.py).
`placement.place_pending` never places such a replica: when it loses its machine (the machine was removed or its
replicas moved), the job goes back to the queue.

**Following it.** The agent's status carries the trainer's progress (`training`: metrics lines, the newest
checkpoint's step, the result). `progress` stores one metrics event per job every METRICS_EVERY seconds at most (and
every line with an evaluation loss, and the last line of a trainer that ended or was stopped), so a fast trainer does
not fill the table; a line the agent sends again is not stored twice (#656). Before the first step, the replica's
download (the base model, the trainer image) becomes one event a phase per attempt (`_preparing`, #656, #663). When the replica ends, the round
decides: exit 0 succeeded; exit 75 (EXIT_PREEMPTED: the trainer saved and stopped on SIGTERM) back to `queued` with
`checkpoint_step`; anything else failed, with the agent's reason and the end of the log. A cancelled job's workload is
removed (the agent stops the trainer, waiting `stop_grace`). Each finished or stopped attempt's workload is removed.

**Extensions** (1.8.1, #582; forgeyard/extensions.py). The placement hooks a deployment is asked are asked about a
job too, with a `Training` context (below) for each device kind the job's variants try: `placement_check` once per
round and device (`Ask(adding=1)`: a job that runs adds one replica; a refusal keeps it queued with the check's text),
`placement_filter` over its candidate machines (one left out says NOT_ALLOWED), and `gpu_filter` over a machine's cards
for a GPU variant (the job gets only the cards left). So a team's machine pools, card reservations and GPU-hour quotas
apply to its jobs as to its deployments. A queued job a `training_hold` hook holds says the hook's reason (HELD); a
running preemptible one it holds is stopped as at the training window's end and goes back to the queue
(window.hold_running).

**GPU hours.** A training replica counts like a deployment's (workloads/gpu_hours.py), in rows with deployment_id 0
and the job's id in training_job_id.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session as DbSession, selectinload

from forgeyard.db import CatalogModel, Dataset, Node, Replica, TrainingEvent, TrainingJob, Workload, utcnow
from forgeyard.machines.protocol import EXIT_PREEMPTED, FEATURE_TRAINING, TRAINING_PATH
from forgeyard.training import jobs as tj
from forgeyard.workloads.state import ENDED_STATES
from forgeyard.training import adapters as trained
from forgeyard.training import retry
from forgeyard.training import system
from forgeyard.training import window as tw
from forgeyard.training.recipes import METHOD_NAMES

log = logging.getLogger("forgeyard")

RUNTIME = "training"
TICK_SECONDS = 5.0
METRICS_EVERY = 10.0      # seconds between two stored metrics events of one job
NOT_ALLOWED = "not one of the machines this job may use"
NO_CARDS = "none of the GPUs it may use here"
HELD = "Held: "
LOG_LINES = 20            # the end of the trainer's log kept in a failed job's error

# {job id: monotonic time of its last stored metrics event}: per server, so after a restart the next line is stored.
_last_metrics: dict[int, float] = {}
_cleanup: set[int] = set()   # jobs whose uploaded adapter files go once the round is committed


def workload_name(job: TrainingJob) -> str:
    return f"train-{job.id}-{job.public_id[6:14].lower()}"


def job_of(db: DbSession, workload_id: int) -> Optional[TrainingJob]:
    return db.scalar(select(TrainingJob).where(TrainingJob.workload_id == workload_id))


# ------------------------------------------------------------------ placing
def _render(job: TrainingJob, trainer, variant, resolved: dict, amount: int, node: Node) -> dict:
    from forgeyard import __version__
    from forgeyard.training import recipes

    args = recipes.render_args(trainer, resolved)
    if variant.runtime == "container":
        runtime = {"type": "container", "image": variant.image_ref(__version__), "args": args}
        if variant.entrypoint:
            runtime["command"] = list(variant.entrypoint)
    else:
        runtime = {"type": "process", "command": variant.command, "args": args}
    # A CPU trainer's memory is held in the machine's RAM pool, as a CPU model replica's (Replica.vram), not as
    # resources.memory: the process runtime makes that an address-space limit, and a trainer's threads reserve far
    # more address space than they use (the lab's first CPU run: "libgomp: Thread creation failed").
    resources = {"gpus": {"count": 1, "vendor": variant.when.vendor, "vram": amount}} if variant.gpu else {}
    return {"name": workload_name(job), "kind": "task", "runtime": runtime, "env": {**trainer.env, **variant.env},
            "resources": resources, "restart": "never", "retries": 0, "machine_id": node.id}


@dataclass(frozen=True)
class Training:
    """What a placement hook is asked about a training job (1.8.1, #582): the fields of a deployment's context
    (forgeyard.models.catalog.Context) the hooks read, as the job would run on one variant: one replica, `gpus` whole
    cards (`share` exclusive) on a GPU variant, none on a CPU one, `amount` the training estimate. `kind` tells a hook
    it is a job (a deployment's context has no `kind`); `job` is the TrainingJob row; `deployment` is None."""
    job: TrainingJob
    team_id: Optional[int]
    device: str           # gpu | cpu
    gpus: int
    amount: int
    kind: str = "training"
    share: str = "exclusive"
    replicas: int = 1
    machine_id: Optional[int] = None
    deployment: None = None


def context(job: TrainingJob, variant, amount: int) -> Training:
    return Training(job=job, team_id=job.team_id, device="gpu" if variant.gpu else "cpu",
                    gpus=1 if variant.gpu else 0, amount=amount)


def _matches(node: Node, variant) -> bool:
    from forgeyard.models.recipes import variant_matches
    from forgeyard.workloads import placement

    if variant.gpu:
        hw = [a for a in node.accelerators if placement.is_gpu(a) and placement.is_allowed(node, a)]
    else:
        hw = [a for a in node.accelerators if a.vendor == "cpu"]
    return any(variant_matches(variant, {"vendor": a.vendor, "arch": a.arch, "driver": a.driver}) is None for a in hw)


def _ram_problem(db: DbSession, node: Node, amount: int) -> Optional[str]:
    """Why the machine's RAM cannot hold a CPU trainer's estimate now, or None."""
    from forgeyard.workloads import placement

    cpu = next((a for a in node.accelerators if a.vendor == "cpu"), None)
    if cpu is None or not cpu.vram_total:
        return None
    free = placement.available(cpu, placement.usage(db, node.id, node=node).ram)
    if free < amount:
        return f"needs {amount / 1024**3:.1f} GiB of RAM, {max(0, free) / 1024**3:.1f} GiB free"
    return None


def _candidates(db: DbSession, job: TrainingJob) -> list[Node]:
    from forgeyard.machines import sight

    nodes = [n for n in db.scalars(select(Node).options(selectinload(Node.accelerators))
                                   .where(Node.status == "online").order_by(Node.name, Node.id)).all()
             if FEATURE_TRAINING in (n.features or [])]
    team = sight.team_nodes(db, job.team_id)
    if team:
        nodes = [n for n in nodes if n.id in team]
    nodes.sort(key=lambda n: n.id != job.node_id)   # where its checkpoint is
    return nodes


def _finish(job: TrainingJob, status: str, error: Optional[dict] = None) -> None:
    job.status = status
    job.error = error
    job.finished_at = utcnow()
    _last_metrics.pop(job.id, None)
    system.forget(job.id)


@dataclass(frozen=True)
class Wait:
    """Why a job waits for the machine with its checkpoint (#623, #624): the event's text and data."""
    text: str
    data: dict


def place(db: DbSession, job: TrainingJob, now: Optional[datetime] = None) -> "Optional[str | Wait]":
    """Place one queued job: None once it runs (or failed for good), else why it waits (the caller is under the
    placement lock and commits)."""
    from forgeyard import extensions
    from forgeyard.models.catalog import model_block
    from forgeyard.models.estimate import EstimateError
    from forgeyard.training import estimate, recipes
    from forgeyard.workloads import placement
    from forgeyard.workloads.spec import WorkloadSpec
    from forgeyard.workloads.state import event

    trainer = recipes.get_trainer(db, job.recipe)
    base = db.get(CatalogModel, job.base_model_id)
    if trainer is None or base is None:
        what = f"trainer recipe {job.recipe}" if trainer is None else f"base model {job.base_model}"
        _finish(job, tj.FAILED, {"code": "not_found", "message": f"The {what} no longer exists.", "param": None})
        tj.add_event(db, job, f"Failed: the {what} no longer exists.", level="error",
                     data={"code": "recipe_gone" if trainer is None else "base_gone",
                           "name": job.recipe if trainer is None else job.base_model})
        return None
    resolved = recipes.resolve(trainer, job.hyperparameters)
    reasons: list[str] = []
    kept = (job.estimate or {}).get("device")   # set by an earlier attempt: the job keeps that device kind (#592)
    keep = retry.days(db)
    step = job.checkpoint_step
    holder, lost, until = retry.holder(db, job, now, keep)
    if lost in (retry.REMOVED, retry.EXPIRED):   # #624: from step 0, anywhere, and the event says so
        old = db.get(Node, job.node_id)
        retry.lose(db, job, lost, old.name if old is not None else None, step, keep)
    elif holder is not None and holder.status != "online":
        later = (f" If it is not back by {until:%Y-%m-%d %H:%M} UTC, the job starts from step 0 on any machine."
                 if until is not None else "")
        return Wait(f"Waiting for {holder.name}, which holds its checkpoint at step {step}: it is offline.{later}",
                    {"code": "checkpoint_waiting", "machine": holder.name, "step": step, "online": False,
                     "until": until.isoformat() if until is not None else None, "reason": None})
    nodes = _candidates(db, job)
    if holder is not None:
        nodes = [n for n in nodes if n.id == holder.id]
    hooks = extensions.registry
    refused: dict[str, Optional[str]] = {}       # device kind -> a placement check's text (None: allowed)
    allowed: dict[str, set[int]] = {}            # device kind -> the machines the placement filters keep
    for node in nodes:
        tried = False
        for variant in trainer.variants:
            if job.method in variant.unsupported or not _matches(node, variant):
                continue
            if kept and kept != ("gpu" if variant.gpu else "cpu"):
                reasons.append(f"{node.name} ({variant.name}): the job ran on a {kept.upper()} before and waits for one")
                tried = True
                continue
            tried = True
            try:
                est = estimate.training(base.meta or {}, trainer, job.method, resolved,
                                        device="gpu" if variant.gpu else "cpu")
            except EstimateError as e:
                _finish(job, tj.FAILED, {"code": "estimate_failed", "message": str(e), "param": "model"})
                tj.add_event(db, job, f"Failed: {e}", level="error", data={"code": "failed", "reason": str(e)})
                return None
            ctx = context(job, variant, est.amount)
            if ctx.device not in refused:
                why = hooks.placement_refused(db, ctx, extensions.Ask(adding=1)) if hooks.placement_checks else None
                refused[ctx.device] = why[1] if why else None
                if hooks.placement_filters:
                    allowed[ctx.device] = {n.id for n in hooks.allowed_nodes(db, ctx, nodes)}
            if refused[ctx.device]:
                reasons.append(refused[ctx.device])
                continue
            if ctx.device in allowed and node.id not in allowed[ctx.device]:
                reasons.append(f"{node.name}: {NOT_ALLOWED}")
                continue
            only = None
            if variant.gpu and hooks.gpu_filters:
                left, said = hooks.allowed_gpus(db, ctx, node, [a for a in node.accelerators if placement.is_gpu(a)])
                if not left:
                    reasons.append(f"{node.name} ({variant.name}): {said or NO_CARDS}")
                    continue
                only = {a.key for a in left}
            spec = _render(job, trainer, variant, resolved, est.amount, node)
            gpus, why = placement.fit(db, node, WorkloadSpec.model_validate(spec), only=only)
            if gpus is not None and not variant.gpu:
                why = _ram_problem(db, node, est.amount)
                gpus = None if why else gpus
            if gpus is None:
                reasons.append(f"{node.name} ({variant.name}): {why}")
                continue
            w = Workload(name=spec["name"], kind="task", runtime=RUNTIME, spec=spec, desired_state="running",
                         generation=1, created_by=job.created_by)
            db.add(w)
            db.flush()
            db.add(Replica(workload_id=w.id, ordinal=0, node_id=node.id, generation=1,
                           gpus=[placement.gpu_ref(a) for a in gpus], state="pending", spec=spec,
                           model=model_block(base), vram=est.amount, updated_at=utcnow()))
            job.status, job.workload_id, job.node_id = tj.RUNNING, w.id, node.id
            job.started_at = job.started_at or utcnow()
            job.estimate = {**est.as_dict(), "variant": variant.name}
            job.hyperparameters = {"n_epochs": resolved["n_epochs"], "batch_size": resolved["batch_size"],
                                   "learning_rate_multiplier": resolved["learning_rate"] / trainer.defaults.learning_rate,
                                   "lora_rank": resolved["lora_rank"], "lora_alpha": resolved["lora_alpha"],
                                   "lora_dropout": resolved["lora_dropout"]}
            cards = f", GPU #{', #'.join(str(a.index) for a in gpus)}" if gpus else ""
            resume = f", resuming from step {job.checkpoint_step}" if job.checkpoint_step else ""
            tj.add_event(db, job, f"Started on {node.name} ({trainer.name} {variant.name}{cards}{resume}).",
                         data={"code": "started", "machine": node.name, "trainer": trainer.name, "variant": variant.name,
                               "gpus": [a.index for a in gpus] if gpus else [], "resume_step": job.checkpoint_step or None})
            event(db, w, "placed", f"Training job {job.public_id} placed on {node.name}{cards}.", 0)
            db.flush()
            return None
        if not tried:
            reasons.append(f"{node.name}: no variant of {trainer.name} runs {METHOD_NAMES.get(job.method, job.method)} on its hardware")
    if holder is not None:
        why = "; ".join(dict.fromkeys(reasons))[:300] or None
        return Wait(f"Waiting for {holder.name}, which holds its checkpoint at step {step}" + (f": {why}" if why else "."),
                    {"code": "checkpoint_waiting", "machine": holder.name, "step": step, "online": True, "until": None,
                     "reason": why})
    if not nodes:
        return NO_TRAINER
    return "; ".join(dict.fromkeys(reasons))[:400]


# ------------------------------------------------------------------ following
NO_TRAINER = "no online machine has an agent that trains (update the agents to this Forgeyard version)"


def _drop_workload(db: DbSession, job: TrainingJob) -> Optional[int]:
    """Remove the job's workload (the agent stops its replica); returns the machine to poke."""
    node = None
    if job.workload_id is not None:
        w = db.get(Workload, job.workload_id)
        if w is not None:
            node = next((r.node_id for r in w.replicas if r.node_id is not None), None)
            db.delete(w)
        job.workload_id = None
    return node


# Why a running job went back to the queue: a stable code (the console's wording) and the English text.
REQUEUED = {"workload_removed": "its workload was removed", "machine_taken": "its machine was taken away",
            "deployment": "a deployment needed its machine", "trainer_stopped": "the trainer was stopped",
            "window_closed": "the training window closed", "held": "it is held"}


def _requeue(db: DbSession, job: TrainingJob, why: str) -> Optional[int]:
    node = _drop_workload(db, job)
    job.status = tj.QUEUED
    resume = f"; it resumes from step {job.checkpoint_step}" if job.checkpoint_step else ""
    tj.add_event(db, job, f"Back in the queue: {REQUEUED[why]}{resume}.", level="warn",
                 data={"code": "requeued", "why": why, "resume_step": job.checkpoint_step or None})
    return node


def _tail(text: Optional[str]) -> str:
    return "\n".join((text or "").rstrip().splitlines()[-LOG_LINES:])


def follow(db: DbSession, job: TrainingJob) -> Optional[int]:
    """A running job: what its replica says. Returns a machine to poke when its workload was removed."""
    w = db.get(Workload, job.workload_id) if job.workload_id is not None else None
    r = w.replicas[0] if w is not None and w.replicas else None
    if r is None:
        return _requeue(db, job, "workload_removed")
    if r.node_id is None:
        return _requeue(db, job, "machine_taken")
    # 1.8.1 (#579): a job stopped to make room for a deployment (training/preempt.py) is over once its replica is.
    preempted = w.desired_state != "running"
    if not r.final and not (preempted and r.state in ENDED_STATES):
        _preparing(db, job, r)
        return None
    if r.exit_code == 0 and r.state == "exited":
        node = _drop_workload(db, job)
        try:
            m = trained.land(db, job)
        except trained.LandError as e:
            _finish(job, tj.FAILED, {"code": e.code, "message": str(e), "param": None})
            tj.add_event(db, job, f"Failed: {e}", level="error", data={"code": "failed", "reason": str(e)})
            _cleanup.add(job.id)
            return node
        _finish(job, tj.SUCCEEDED)
        tj.add_event(db, job, f"The job has finished: the adapter is in the catalog as {m.name}.",
                     data={"code": "finished", "model": m.name, "model_id": m.id})
        return node
    if preempted:   # by a deployment (#579) or the training window's end (#580)
        return _requeue(db, job, tw.stopped_for(db, job) or "deployment")
    if r.exit_code == EXIT_PREEMPTED:
        return _requeue(db, job, "trainer_stopped")
    reason = r.reason or f"exited with code {r.exit_code}"
    tail = _tail(r.log_tail)
    node = _drop_workload(db, job)
    _cleanup.add(job.id)
    _finish(job, tj.FAILED, {"code": "training_failed", "message": (reason + ("\n" + tail if tail else ""))[:4000],
                             "param": None})
    tj.add_event(db, job, f"Failed: {reason}", level="error", data={"code": "failed", "reason": reason})
    return node


# What the agent fetches before the trainer starts (the replica's `download`, machines/messages.py): its phase -> the
# event's words. A trainer's first start can spend minutes here (#656: 7 minutes for a 3.8 GiB model and a 3.1 GiB
# image), which only the workload's replica showed.
PREPARING = {"model": "Downloading the base model", "image": "Pulling the trainer image"}


def _preparing(db: DbSession, job: TrainingJob, r: Replica) -> None:
    """An event when the replica starts fetching the base model or pulling the trainer image: once a phase per attempt
    (an image's size becomes known part way through its pull), with the size when it is known then. The attempt's own
    message events are compared, newest first back to its "started": the job's metrics and system samples come in
    between, so the newest event of any type is no guide (#663: 22 events for one download)."""
    phase = (r.download or {}).get("phase")
    if phase not in PREPARING or r.node_id is None:
        return
    rows = db.scalars(select(TrainingEvent.data).where(TrainingEvent.job_id == job.id, TrainingEvent.type == "message")
                      .order_by(TrainingEvent.seq.desc()))
    for data in rows:
        data = data or {}
        if data.get("code") == "preparing" and data.get("phase") == phase:
            return
        if data.get("code") == tj.RUN_OPENS:
            break
    node = db.get(Node, r.node_id)
    total = int(r.download.get("total") or 0)
    size = f" ({total / 1024**3:.1f} GiB)" if total else ""
    tj.add_event(db, job, f"{PREPARING[phase]} on {node.name}{size} before the first step.",
                 data={"code": "preparing", "phase": phase, "machine": node.name, "bytes": total or None})


def progress(db: DbSession, r: Replica, report: dict, *, final: bool) -> None:
    """The trainer's progress from the agent's status (machines/messages.py _training)."""
    job = job_of(db, r.workload_id)
    if job is None or job.status != tj.RUNNING:
        return
    if report.get("checkpoint_step") is not None:
        job.checkpoint_step = report["checkpoint_step"]
    result = report.get("result") or {}
    if result.get("trained_tokens") is not None:
        job.trained_tokens = result["trained_tokens"]
    now = time.monotonic()
    # Every evaluation line is stored; of the training lines, the newest of the report when 10 s passed since the last
    # stored one, or when the trainer ended. Only a stored training line restarts the 10 s: an evaluation line at the
    # end of a report must not starve the training loss (1.8.1, #597). A line that is both is stored once.
    lines = report.get("metrics") or []
    trained = [m for m in lines if m.get("loss") is not None] or lines[-1:]
    newest = trained[-1] if trained else None
    due = final or now - _last_metrics.get(job.id, -METRICS_EVERY) >= METRICS_EVERY
    stored = None   # the newest stored line's (step, train loss, valid loss), read once a line is to be stored
    for m in lines:
        keep = due and m is newest
        if not (m.get("eval_loss") is not None or keep):
            continue
        if stored is None:
            last = db.scalar(select(TrainingEvent.data).where(TrainingEvent.job_id == job.id,
                                                             TrainingEvent.type == "metrics")
                             .order_by(TrainingEvent.seq.desc()).limit(1)) or {}
            stored = (last.get("step"), last.get("train_loss"), last.get("valid_loss"))
        line = (m["step"], m.get("loss"), m.get("eval_loss"))
        if line == stored:
            # #656: the agent repeats an ended trainer's last line in each later status, since this side may have
            # left it out within the 10 s; a line already stored is not stored again.
            continue
        stored = line
        data = {"step": m["step"], "total_steps": m.get("total_steps"), "train_loss": m.get("loss"),
                "valid_loss": m.get("eval_loss"), "epoch": m.get("epoch"), "learning_rate": m.get("learning_rate"),
                "grad_norm": m.get("grad_norm"), "token_accuracy": m.get("mean_token_accuracy"),   # 1.8.1 (#604)
                "valid_token_accuracy": m.get("eval_mean_token_accuracy"), "tokens": m.get("num_tokens")}
        total = f"/{m['total_steps']}" if m.get("total_steps") else ""
        loss = f", loss {m['loss']:.4f}" if m.get("loss") is not None else ""
        tj.add_event(db, job, f"Step {m['step']}{total}{loss}", type="metrics", data=data)
        if keep:
            _last_metrics[job.id] = now


def tick(db: DbSession, now: Optional[datetime] = None) -> set[int]:
    """One round: remove cancelled jobs' workloads, stop preemptible jobs while the training window is closed, follow
    running jobs, place startable ones (only inside the window). Commits; returns the machines whose desired state
    changed."""
    from forgeyard import extensions
    from forgeyard.workloads import placement

    changed: set[int] = set()
    now = now or utcnow()
    with placement.locked(db):
        window = tw.load(db)
        is_open = tw.window_open(window, now)
        for job in db.scalars(select(TrainingJob).where(TrainingJob.status == tj.CANCELLED,
                                                        TrainingJob.workload_id.is_not(None))).all():
            changed.add(_drop_workload(db, job))
            _last_metrics.pop(job.id, None)
            system.forget(job.id)
            _cleanup.add(job.id)
        if not is_open:
            changed |= tw.close(db, window, now)
        if extensions.registry.training_holds:   # #582: a running preemptible job a hook holds now is stopped
            changed |= tw.hold_running(db, now)
        for job in db.scalars(select(TrainingJob).where(TrainingJob.status == tj.RUNNING)
                              .order_by(TrainingJob.id)).all():
            changed.add(follow(db, job))
        db.flush()
        for job, held in tj.queued(db, now):
            if held is not None:
                _say(db, job, f"{HELD}{held}", {"code": "held", "reason": held})
                continue
            before = job.node_id
            why = place(db, job, now) if is_open else None
            if job.node_id != before:   # placed elsewhere, or its checkpoint lost: the old machine drops its directory
                changed.add(before)
            if job.status == tj.RUNNING:
                changed.add(job.node_id)
            elif isinstance(why, Wait):
                _say(db, job, why.text, why.data)
            elif why is not None or not is_open:
                _say(db, job, f"Waiting for a machine: {why}" if is_open else tw.waiting(window, now),
                     {"code": "no_trainer" if why == NO_TRAINER else "waiting", "reason": why} if is_open
                     else tw.waiting_data(window, now))
            db.flush()
        db.commit()
    for job_id in list(_cleanup):   # an adapter uploaded by a job that did not succeed (after the commit)
        _cleanup.discard(job_id)
        trained.remove(job_id)
    changed.discard(None)
    return changed


# The live figures in a reason (forgeyard/workloads/placement.py, _ram_problem): "463.1 GiB free", "3 free of 8",
# "2.5 GiB available", "(1.2 GiB short)". They move every round while the reason stays the same (#646).
_LIVE = re.compile(r"\d+(?:\.\d+)? (?:[KMGT]iB )?(?=free\b|available\b|short\))")


def steady(text: str) -> str:
    """A waiting reason without its live figures: which machine, and why the job does not fit there."""
    return _LIVE.sub("", text)


def _say(db: DbSession, job: TrainingJob, text: str, data: dict) -> None:
    """An event saying why the job waits (with its code for the console), unless its last event gives the same reason.
    The free memory, cores and cards in the text are left out of that comparison (#646): one event per change of
    reason, not one per change of a free-memory figure. The event keeps the figures as they were when it was stored."""
    last = db.scalar(select(TrainingEvent.message).where(TrainingEvent.job_id == job.id)
                     .order_by(TrainingEvent.seq.desc()).limit(1))
    if steady(last) != steady(text[:1000]):
        tj.add_event(db, job, text, data=data)


def tick_and_poke(db: DbSession) -> set[int]:
    from forgeyard.machines.hub import hub

    changed = tick(db)
    for node_id in changed:
        hub.poke(node_id)
    return changed


async def run_forever(interval: float = TICK_SECONDS) -> None:
    from forgeyard import extensions
    from forgeyard.db import new_session

    def once() -> None:
        db = new_session()
        try:
            tick_and_poke(db)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    while True:
        await asyncio.sleep(interval)
        if not extensions.registry.is_leader("training"):   # #196: one server places and follows jobs
            continue
        try:
            await asyncio.to_thread(once)
        except Exception:
            log.exception("The training dispatcher's round failed")


# ------------------------------------------------------------------ what the agent is sent
def desired_block(db: DbSession, r: Replica) -> Optional[dict]:
    """The `training` block beside a training replica's spec: its job, job.json and the dataset files to fetch."""
    from forgeyard.training import recipes

    job = job_of(db, r.workload_id)
    if job is None:
        return None
    trainer = recipes.get_trainer(db, job.recipe)
    base = db.get(CatalogModel, job.base_model_id)
    if trainer is None or base is None:
        return None
    files = []
    for name, dataset_id in (("train.jsonl", job.dataset_id), ("valid.jsonl", job.valid_dataset_id)):
        ds = db.get(Dataset, dataset_id) if dataset_id is not None else None
        if ds is not None:
            files.append({"name": name, "sha256": ds.sha256, "size": ds.bytes,
                          "path": f"{TRAINING_PATH}/{r.uid}/{name}"})
    job_json = {"method": job.method, "hyperparameters": recipes.resolve(trainer, job.hyperparameters),
                "base_repo": (base.meta or {}).get("repo"), "micro_batch": trainer.micro_batch,
                "max_length": trainer.max_length, "seed": job.seed, "save_minutes": trainer.save_minutes,
                "validation": job.valid_dataset_id is not None}
    return {"job": retry.folder(db, job), "files": files, "job_json": job_json, "stop_grace": trainer.stop_grace}


def kept_jobs(db: DbSession, node_id: int, now: Optional[datetime] = None) -> list[str]:
    """The directories (and checkpoints) this machine keeps, by name (retry.folder): those of jobs not finished that
    last ran there, and (1.8.1, #623) of jobs that failed there with a checkpoint less than
    `training.failed_checkpoint_days` ago, so they can be retried from it."""
    cutoff = (now or utcnow()) - timedelta(days=retry.days(db))
    return sorted(retry.folder(db, j) for j in db.scalars(select(TrainingJob).where(
        TrainingJob.node_id == node_id,
        or_(TrainingJob.status.not_in(tj.FINISHED),
            and_(TrainingJob.status == tj.FAILED, TrainingJob.checkpoint_step.is_not(None),
                 TrainingJob.finished_at > cutoff)))).all())
