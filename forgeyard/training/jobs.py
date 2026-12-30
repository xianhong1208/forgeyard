"""Training jobs (1.8.1, #41): what a LoRA/QLoRA fine-tuning job asks for, its status and its events, in the
vocabulary of OpenAI's fine-tuning API (`fine_tuning.job`, `fine_tuning.job.event`).

**Statuses.** `queued` (made, waiting for a machine), `running`, `succeeded`, `failed`, `cancelled`; and
`pending_approval` only when an extension holds a new job (`training_admit` answers "hold"; the enterprise edition's
approval). A job is finished in `succeeded`, `failed` and `cancelled`.

**What this phase does.** Jobs are checked, stored, listed and cancelled; nothing places or runs them yet. The
training dispatcher (a later phase, with the trainer image and the agent's training feature) takes `startable(db)`
each round: the queued jobs, oldest first, that no extension holds (`training_hold`). It sets `running`,
`workload_id`, `node_id` and `started_at`, and stops the workload of a job cancelled while running.

**Hyperparameters.** OpenAI's `n_epochs`, `batch_size` and `learning_rate_multiplier`, plus the LoRA ones,
`lora_rank` (a rank vLLM serves), `lora_alpha` and `lora_dropout`. Each is a number in its range or "auto" (the
trainer recipe's default, chosen when the job starts). `method.supervised.adapter` is `lora` (16-bit base) or `qlora`
(4-bit base).
"""

from __future__ import annotations

import re
import secrets
import string
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import CatalogModel, Dataset, TrainingEvent, TrainingJob, as_utc, utcnow
from forgeyard.models.adapters import VLLM_RANKS

QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED = "queued", "running", "succeeded", "failed", "cancelled"
PENDING_APPROVAL = "pending_approval"   # only an extension's hold makes it
FINISHED = (SUCCEEDED, FAILED, CANCELLED)
METHODS = ("supervised",)
ADAPTERS = ("lora", "qlora")
SUFFIX_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
METADATA_PAIRS, METADATA_KEY, METADATA_VALUE = 16, 64, 512   # OpenAI's metadata limits
SEED_MAX = 2**31 - 1
EVENTS_LIMIT, EVENTS_MAX = 20, 100
JOBS_LIMIT, JOBS_MAX = 20, 100
_ID_CHARS = string.ascii_letters + string.digits

# name -> (kind, low, high, low included): what each hyperparameter takes besides "auto".
HYPERPARAMETERS: dict[str, tuple[type, float, float, bool]] = {
    "n_epochs": (int, 1, 50, True),
    "batch_size": (int, 1, 256, True),
    "learning_rate_multiplier": (float, 0, 10, False),
    "lora_rank": (int, 1, VLLM_RANKS[-1], True),
    "lora_alpha": (int, 1, 1024, True),
    "lora_dropout": (float, 0, 0.5, True),
}


class JobError(Exception):
    def __init__(self, status: int, code: str, message: str, param: Optional[str] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.param = status, code, message, param


def new_public_id() -> str:
    return "ftjob-" + "".join(secrets.choice(_ID_CHARS) for _ in range(24))


def _number(value: Any, kind: type) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int) if kind is int else isinstance(value, (int, float))


def hyperparameters(given: Optional[dict]) -> dict:
    """Every hyperparameter, as given or "auto"; JobError for an unknown one or a value out of its range."""
    given = given or {}
    if not isinstance(given, dict):
        raise JobError(422, "invalid_hyperparameter", "hyperparameters must be an object.", "hyperparameters")
    unknown = sorted(set(given) - set(HYPERPARAMETERS))
    if unknown:
        raise JobError(422, "invalid_hyperparameter", f"Unknown hyperparameter {unknown[0]!r}; known: "
                                                      + ", ".join(HYPERPARAMETERS) + ".", unknown[0])
    out = {}
    for name, (kind, lo, hi, lo_in) in HYPERPARAMETERS.items():
        value = given.get(name, "auto")
        if value != "auto":
            ok = _number(value, kind) and (value >= lo if lo_in else value > lo) and value <= hi
            if ok and name == "lora_rank" and value not in VLLM_RANKS:
                ok = False
            if not ok:
                allowed = (f"one of {', '.join(map(str, VLLM_RANKS))} (the ranks vLLM serves)" if name == "lora_rank"
                           else f"{'a whole number' if kind is int else 'a number'} "
                                f"{'from' if lo_in else 'above'} {lo:g} to {hi:g}")
                raise JobError(422, "invalid_hyperparameter", f"{name} must be \"auto\" or {allowed}.", name)
        out[name] = value
    return out


def method(given: Optional[dict]) -> tuple[str, dict]:
    """(adapter, the method as stored and answered) from the request's `method`; default: supervised LoRA."""
    given = given or {"type": "supervised"}
    if not isinstance(given, dict):
        raise JobError(422, "unsupported_method", "method must be an object.", "method")
    kind = given.get("type")
    if kind not in METHODS:
        raise JobError(422, "unsupported_method", "method.type must be \"supervised\" (fine-tuning on examples); "
                                                  "dpo and reinforcement are not supported.", "method.type")
    unknown = sorted(set(given) - {"type", kind})
    if unknown:
        raise JobError(422, "unsupported_method", f"Unknown field method.{unknown[0]}.", f"method.{unknown[0]}")
    body = given.get(kind) or {}
    if not isinstance(body, dict) or set(body) - {"adapter", "hyperparameters"}:
        raise JobError(422, "unsupported_method", f"method.{kind} takes adapter and hyperparameters.",
                       f"method.{kind}")
    adapter = body.get("adapter", "lora")
    if adapter not in ADAPTERS:
        raise JobError(422, "unsupported_method", "method.supervised.adapter must be \"lora\" or \"qlora\".",
                       "method.supervised.adapter")
    params = hyperparameters(body.get("hyperparameters"))
    return adapter, {"type": kind, kind: {"adapter": adapter, "hyperparameters": params}}


def metadata(given: Optional[dict]) -> dict:
    given = given or {}
    if not isinstance(given, dict) or len(given) > METADATA_PAIRS or not all(
            isinstance(k, str) and isinstance(v, str) and len(k) <= METADATA_KEY and len(v) <= METADATA_VALUE
            for k, v in given.items()):
        raise JobError(422, "invalid_metadata", f"metadata: at most {METADATA_PAIRS} pairs of text, keys up to "
                                                f"{METADATA_KEY} characters, values up to {METADATA_VALUE}.",
                       "metadata")
    return dict(given)


def base_problem(m: CatalogModel) -> Optional[str]:
    """Why a catalog model cannot be fine-tuned here (None: it can). 1.8.1 trains text chat models that vLLM serves,
    from Hugging Face (the adapter names the base's repository, which 1.7.2's adapter check requires)."""
    if m.task != "chat" or m.format != "safetensors":
        return f"{m.name} is a {m.format} {m.task} model: fine-tuning takes a safetensors chat model"
    if not str((m.meta or {}).get("repo") or "").strip():
        return f"{m.name} does not come from Hugging Face: its adapter could not name the model it was trained on"
    return None


def add_event(db: DbSession, job: TrainingJob, message: str, *, level: str = "info", type: str = "message",
              data: Optional[dict] = None) -> TrainingEvent:
    seq = (db.scalar(select(func.max(TrainingEvent.seq)).where(TrainingEvent.job_id == job.id)) or 0) + 1
    ev = TrainingEvent(job_id=job.id, seq=seq, at=utcnow(), level=level, type=type, message=message[:1000],
                       data=data)
    db.add(ev)
    return ev


def cancel(db: DbSession, job: TrainingJob) -> None:
    """Cancel a job that is not finished (the caller audits and commits). A running job's workload is stopped by the
    training dispatcher, which sees the status (a later phase)."""
    if job.status in FINISHED:
        raise JobError(409, "job_finished", f"The job has already {job.status}.")
    job.status = CANCELLED
    job.finished_at = utcnow()
    add_event(db, job, "Job cancelled.", data={"code": "cancelled"})


def queued(db: DbSession, now: Optional[datetime] = None) -> list[tuple[TrainingJob, Optional[str]]]:
    """The queued jobs, oldest first, each with why an extension holds it now (`training_hold`: per-team schedules and
    windows), or None. The training dispatcher places the ones not held and says the others' reasons (1.8.1, #582)."""
    from forgeyard import extensions

    now = now or utcnow()
    rows = db.scalars(select(TrainingJob).where(TrainingJob.status == QUEUED)
                      .order_by(TrainingJob.created_at, TrainingJob.id)).all()
    return [(j, extensions.registry.training_held(db, j, now)) for j in rows]


def startable(db: DbSession, now: Optional[datetime] = None) -> list[TrainingJob]:
    """The queued jobs the training dispatcher may place now, oldest first: those no extension holds."""
    return [j for j, held in queued(db, now) if held is None]


# ------------------------------------------------------------------ answers
def ts(value: Optional[datetime]) -> Optional[int]:
    return int(as_utc(value).timestamp()) if value is not None else None


def job_out(job: TrainingJob, files: dict[int, str], team: Optional[dict], models: Optional[dict[int, str]] = None) -> dict:
    """A job as OpenAI's `fine_tuning.job`, with Forgeyard's own fields after them. `files`: dataset id -> public id;
    `models`: catalog model id -> name (`fine_tuned_model`: the adapter's catalog name while it is in the catalog)."""
    sup = (job.hyperparameters or {})
    return {"id": job.public_id, "object": "fine_tuning.job", "created_at": ts(job.created_at),
            "finished_at": ts(job.finished_at), "model": job.base_model,
            "fine_tuned_model": (models or {}).get(job.adapter_model_id) if job.adapter_model_id else None,
            "status": job.status, "training_file": files.get(job.dataset_id),
            "validation_file": files.get(job.valid_dataset_id) if job.valid_dataset_id else None,
            "hyperparameters": sup, "method": {"type": "supervised", "supervised": {"adapter": job.method,
                                                                                    "hyperparameters": sup}},
            "result_files": [], "trained_tokens": job.trained_tokens, "error": job.error, "seed": job.seed,
            "suffix": job.suffix, "metadata": job.meta or None, "estimated_finish": None,
            "team": team, "created_by": job.created_by, "started_at": ts(job.started_at),
            "trainer": job.recipe, "preemptible": job.preemptible,
            # 1.8.1 (#581): the memory the job was placed with (device, amount, parts), null until it first runs.
            "estimate": job.estimate or None}


# 1.8.1 (#647, #663): the events that open and close a span of training. An attempt starts with "started" (placed on a
# machine); its training begins at its first metrics event (the trainer's first step; until then the agent fetches the
# base model and the image and the trainer loads, #663: a 7-minute download counted as training) and ends at the event
# that takes it off the machine: back in the queue, finished, failed or cancelled.
RUN_OPENS = "started"
RUN_CLOSES = frozenset({"requeued", "finished", "failed", "cancelled"})
RUN_DROPS = "restarted"   # #674 (Tony, 2026-12-30): Start over drops the attempts before it, their time as their loss


def run_seconds(db: DbSession, jobs: list[TrainingJob], now: Optional[datetime] = None) -> dict[int, Optional[int]]:
    """How long each job has trained, the sum of its attempts' spans from the first step to the end (#647, #663), not
    the time from its first start to its end: neither the time a job sat failed or queued nor the time an attempt spent
    preparing counts. A span still open counts up to `now`. Start over drops the attempts before it (#674): only the
    attempts after it count, while a retry or a resume after a stop keeps counting the attempts it continues from. 0
    for a job that started but never reached a step (or started over and has not trained since); None for a job that
    never started."""
    now = as_utc(now or utcnow())
    ids = [j.id for j in jobs]
    rows = db.execute(select(TrainingEvent.job_id, TrainingEvent.seq, TrainingEvent.at, TrainingEvent.data)
                      .where(TrainingEvent.job_id.in_(ids), TrainingEvent.type == "message")
                      .order_by(TrainingEvent.job_id, TrainingEvent.seq)).all()
    attempts: dict[int, list[list]] = {i: [] for i in ids}   # job id -> [[started seq, end seq or None, end time]]
    dropped: set[int] = set()   # jobs started over: 0, not None, until their new attempt trains
    for job_id, seq, at, data in rows:
        code = (data or {}).get("code")
        mine = attempts[job_id]
        if code == RUN_DROPS:
            mine.clear()
            dropped.add(job_id)
        elif code == RUN_OPENS:
            mine.append([seq, None, None])
        elif code in RUN_CLOSES and mine and mine[-1][1] is None:
            mine[-1][1:] = [seq, as_utc(at)]
    out: dict[int, Optional[int]] = {}
    for job_id, mine in attempts.items():
        total = 0.0
        for begin, end, ended in mine:
            q = (select(TrainingEvent.at).where(TrainingEvent.job_id == job_id, TrainingEvent.seq > begin,
                                                TrainingEvent.type == "metrics")
                 .order_by(TrainingEvent.seq).limit(1))
            first = db.scalar(q.where(TrainingEvent.seq < end) if end is not None else q)
            if first is not None:
                total += ((ended or now) - as_utc(first)).total_seconds()
        out[job_id] = round(total) if mine or job_id in dropped else None
    return out


def event_out(ev: TrainingEvent) -> dict:
    return {"object": "fine_tuning.job.event", "id": f"ftevent-{ev.seq}", "created_at": ts(ev.at),
            "level": ev.level, "type": ev.type, "message": ev.message, "data": ev.data}


def adapter_names(db: DbSession, jobs: list[TrainingJob]) -> dict[int, str]:
    ids = {j.adapter_model_id for j in jobs if j.adapter_model_id}
    return dict(db.execute(select(CatalogModel.id, CatalogModel.name).where(CatalogModel.id.in_(ids))).all()) if ids else {}


def dataset_ids(db: DbSession, jobs: list[TrainingJob]) -> dict[int, str]:
    ids = {j.dataset_id for j in jobs} | {j.valid_dataset_id for j in jobs if j.valid_dataset_id}
    return dict(db.execute(select(Dataset.id, Dataset.public_id).where(Dataset.id.in_(ids))).all()) if ids else {}
