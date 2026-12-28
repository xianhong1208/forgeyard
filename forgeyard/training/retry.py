"""Retrying a failed training job and where a job with a checkpoint runs (1.8.1, #623, #624).

**Where the checkpoint is.** A job's checkpoints live only on the machine of its last attempt (`node_id`), in the
job's directory, which the machine keeps while the server lists the job in `desired.training_jobs`
(dispatch.kept_jobs): every job that is not finished, and a failed job with a checkpoint for KEEP_DAYS days after it
failed (`training.failed_checkpoint_days`, a `server_settings` row {"value": N}; DEFAULT_DAYS when there is none;
0 removes the directory when the job fails, as before 1.8.1). After that it is removed as before.

**Where it runs.** A queued job with a checkpoint (`checkpoint_step` and `node_id`) runs only on that machine
(holder): while the machine is online it waits for room there; while it is offline it waits for it to come back for
the same number of days, counted from when the job stopped (its newest "Back in the queue" or "Failed" event). When
the machine was removed (or revoked) or stayed away longer, the checkpoint is lost: `checkpoint_step` and `node_id` are cleared and
the job starts from step 0 on any machine, with an event that says so (#624: it never again says "resuming from step
N" on a machine without that checkpoint).

**Retry** (`POST /api/training/jobs/{id}/retry`): a failed job goes back to the queue, same id, with its metrics,
events and GPU hours; it resumes from its checkpoint on the holder when the checkpoint is still kept, else from step
0. **Start over** (`POST …/restart`): a failed job, or a queued one that waits for its checkpoint's machine, drops its
checkpoint and runs from step 0 on any machine. Both are refused (409) when the trainer recipe, the base model or a
dataset is gone: the dispatcher or the agent would fail the job at once. Retries are by hand only (Tony, 2026-12-28).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import CatalogModel, Dataset, Node, ServerSetting, TrainingEvent, TrainingJob, as_utc, utcnow
from forgeyard.training import jobs as tj

KEY = "training.failed_checkpoint_days"
DEFAULT_DAYS = 7
MAX_DAYS = 90
# Why a job has no checkpoint to resume from (the `reason` of its events, the console's wording).
NONE, REMOVED, EXPIRED = "none", "machine_removed", "expired"


# ------------------------------------------------------------------ the setting
def check_days(value) -> Optional[str]:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_DAYS:
        return f"failed_checkpoint_days must be a whole number of days from 0 to {MAX_DAYS}."
    return None


def days(db: DbSession) -> int:
    row = db.get(ServerSetting, KEY)
    value = row.value.get("value") if row is not None and isinstance(row.value, dict) else None
    return value if check_days(value) is None else DEFAULT_DAYS


def save_days(db: DbSession, value: int, by: str) -> None:
    """Store the number (the caller checked it, commits and audits)."""
    row = db.get(ServerSetting, KEY)
    if row is None:
        row = ServerSetting(key=KEY)
        db.add(row)
    row.value = {"value": value}
    row.updated_by = by
    row.updated_at = utcnow()
    db.flush()


# ------------------------------------------------------------------ where the checkpoint is
def stopped_at(db: DbSession, job: TrainingJob) -> Optional[datetime]:
    """When the job's newest attempt stopped: a failed job's finished_at; else its newest "Back in the queue" or
    "Failed" event (a retried job's clock is still its failure)."""
    if job.status == tj.FAILED:
        return as_utc(job.finished_at)
    return as_utc(db.scalar(select(TrainingEvent.at).where(
        TrainingEvent.job_id == job.id, TrainingEvent.type == "message",
        or_(TrainingEvent.message.like("Back in the queue:%"), TrainingEvent.message.like("Failed:%")))
        .order_by(TrainingEvent.seq.desc()).limit(1)))


def holder(db: DbSession, job: TrainingJob, now: Optional[datetime] = None,
           keep: Optional[int] = None) -> tuple[Optional[Node], Optional[str], Optional[datetime]]:
    """(the machine that holds the job's checkpoint, or None; why there is none: NONE, REMOVED or EXPIRED; until when
    the checkpoint is kept while the machine is away, or None). A failed job's checkpoint is kept `keep` days after
    it failed; a queued job's while its machine is online, or `keep` days after it stopped while it is offline."""
    if not job.checkpoint_step or job.node_id is None:
        return None, NONE, None
    node = db.get(Node, job.node_id)
    if node is None or node.revoked_at is not None:   # removed, or revoked (it never comes back as this machine)
        return None, REMOVED, None
    now = as_utc(now or utcnow())
    since = stopped_at(db, job)
    until = since + timedelta(days=days(db) if keep is None else keep) if since is not None else None
    away = job.status == tj.FAILED or node.status != "online"
    if away and until is not None and now >= until:
        return None, EXPIRED, until
    if job.status == tj.FAILED and until is None:
        return None, EXPIRED, None
    return node, None, until


# The events of a fresh start: the job runs from step 0 although an old checkpoint folder may still be on a machine.
FRESH = ("Started over by %", "Retried by %; no checkpoint left%", "%; the job starts from step 0 on any machine.")


def folder(db: DbSession, job: TrainingJob) -> str:
    """The name of the job's directory on a machine (desired `training.job` and `training_jobs`): its public id, then
    `<public id>R<n>` after its nth fresh start (start over, a retry without a checkpoint, a lost checkpoint). The
    trainer resumes from the newest checkpoint in its directory, so a fresh start needs a new one: the old directory
    is no longer listed and its agent removes it, even when the job lands on that machine again before then (#623).
    Counted from events: no migration. An agent takes `ftjob-` and 1-40 letters and digits (agent JOB_RE): a public id
    has 24, so the name never equals another job's."""
    n = db.scalar(select(func.count()).select_from(TrainingEvent).where(
        TrainingEvent.job_id == job.id, TrainingEvent.type == "message",
        or_(*(TrainingEvent.message.like(p) for p in FRESH)))) or 0
    return job.public_id if not n else f"{job.public_id}R{n}"


def checkpoint_out(db: DbSession, job: TrainingJob, now: datetime, keep: int) -> Optional[dict]:
    """The API's `checkpoint`: where the job would resume from ({step, machine, online, kept_until}), or null. Only
    for a failed or queued job (a running one is already on its machine)."""
    if job.status not in (tj.FAILED, tj.QUEUED):
        return None
    node, _, until = holder(db, job, now, keep)
    if node is None:
        return None
    return {"step": job.checkpoint_step, "machine": node.name, "online": node.status == "online",
            "kept_until": tj.ts(until)}


def refused(db: DbSession, job: TrainingJob) -> Optional[tj.JobError]:
    """Why the job cannot run again (its trainer recipe, base model or a dataset is gone), or None."""
    from forgeyard.training import recipes

    if recipes.get_trainer(db, job.recipe) is None:
        return tj.JobError(409, "recipe_gone", f"The trainer recipe {job.recipe} no longer exists.")
    if db.get(CatalogModel, job.base_model_id) is None:
        return tj.JobError(409, "base_gone", f"The base model {job.base_model} is no longer in the catalog.")
    for dataset_id in (job.dataset_id, job.valid_dataset_id):
        d = db.get(Dataset, dataset_id) if dataset_id is not None else None
        if dataset_id is not None and (d is None or d.deleted_at is not None):
            return tj.JobError(409, "dataset_gone", f"The dataset {d.name if d else dataset_id} was deleted.")
    return None


def refused_out(db: DbSession, job: TrainingJob) -> Optional[dict]:
    """The API's `retry_refused` for a failed job: {code, message}, or null."""
    e = refused(db, job) if job.status == tj.FAILED else None
    return {"code": e.code, "message": e.message} if e else None


def _clear(job: TrainingJob) -> Optional[int]:
    """Forget the job's checkpoint; the machine that held it (its directory goes at its next desired state)."""
    old = job.node_id
    job.checkpoint_step, job.node_id = None, None
    return old


def lose(db: DbSession, job: TrainingJob, why: str, name: Optional[str], step: int, keep: int) -> Optional[int]:
    """The dispatcher found the checkpoint gone (REMOVED or EXPIRED): the job starts from step 0 on any machine.
    Returns the machine that held it."""
    if why == REMOVED:
        text = f"The machine that held its checkpoint at step {step} was removed"
    else:
        text = f"{name} was away longer than the {keep} days a checkpoint is kept (step {step})"
    tj.add_event(db, job, f"{text}; the job starts from step 0 on any machine.", level="warn",
                 data={"code": "checkpoint_lost", "reason": why, "machine": name, "step": step, "days": keep})
    return _clear(job)


# ------------------------------------------------------------------ retry and start over
def retry(db: DbSession, job: TrainingJob, by: str, now: Optional[datetime] = None) -> tuple[Optional[int], Optional[int]]:
    """A failed job back to the queue (the caller audits and commits). Returns (the step it resumes from or None,
    the machine whose directory is no longer kept, or None)."""
    if job.status != tj.FAILED:
        raise tj.JobError(409, "job_not_failed", f"Only a failed job can be retried; this one is {job.status}.")
    if e := refused(db, job):
        raise e
    keep = days(db)
    node, why, _ = holder(db, job, now, keep)
    step = job.checkpoint_step if node is not None else None
    old = None if node is not None else _clear(job)
    job.status, job.error, job.finished_at = tj.QUEUED, None, None
    if node is not None:
        text = f"Retried by {by}; it resumes from step {step} on {node.name}."
    else:
        text = f"Retried by {by}; no checkpoint left, it starts from step 0."
    tj.add_event(db, job, text, data={"code": "retried", "by": by, "resume_step": step,
                                      "machine": node.name if node is not None else None,
                                      "reason": None if node is not None else why})
    return step, old


def restart(db: DbSession, job: TrainingJob, by: str) -> tuple[Optional[int], Optional[int]]:
    """Start over from step 0 on any machine: a failed job, or a queued one that waits for its checkpoint's machine
    (the caller audits and commits). Returns (the step dropped or None, the machine whose directory is no longer
    kept, or None)."""
    waits = job.status == tj.QUEUED and job.checkpoint_step and job.node_id is not None
    if job.status != tj.FAILED and not waits:
        raise tj.JobError(409, "cannot_restart", "Only a failed job, or a queued one that waits for the machine with "
                                                 f"its checkpoint, can start over; this one is {job.status}.")
    if e := refused(db, job):
        raise e
    dropped = job.checkpoint_step or None
    old = _clear(job)
    job.status, job.error, job.finished_at = tj.QUEUED, None, None
    lost = f"; {dropped} steps of training are dropped" if dropped else ""
    tj.add_event(db, job, f"Started over by {by}{lost}; it runs from step 0 on any machine.",
                 data={"code": "restarted", "by": by, "dropped_step": dropped})
    return dropped, old
