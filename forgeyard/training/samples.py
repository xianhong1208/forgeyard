"""Sample answers of a training job (1.8.2, #605): the trainer answers a few prompts with the base model and again at
evenly spaced steps, so the job page shows the base model's answer next to each step's (as W&B tables, TRL's
LogCompletionsCallback and Axolotl's prediction tables do).

**Settings** (decisions on #605, Tony 2026-12-28). `samples` on `POST /api/training/jobs` (a Forgeyard field):
`enabled` (true, false, or left out: on for a job that runs on a GPU, off on a CPU, decided when it starts), `count`
prompts (1-20, default 5), `max_tokens` new tokens an answer (16-1024, default 256), `points` rounds after the base
(1-10, default 4: 25/50/75/100 % of the steps) and up to MAX_OWN `prompts` of the person's own (each up to
MAX_OWN_CHARS characters; they replace the dataset's rows). Without own prompts the trainer takes the first `count`
rows of the validation file, else of the training file (marked as seen in training).

**What is stored.** `training_events` rows of type TYPE (no migration: `type` is String(8), `data` JSON), with
`data.kind`: `settings` (written when the job is made with `samples`; without, the defaults apply), `prompts` (once, from the trainer) and `round` (one per round,
by step: a round the agent sends again is not stored twice). The OpenAI-shaped events list never holds them; only
`GET /api/training/jobs/{id}/samples` reads them, for whoever sees the job. They go with the job's row (the foreign
key cascades) and are in backups with the rest of the database.

**How they travel.** The dispatcher puts the settings in job.json (`job_json`); the trainer writes samples.jsonl; the
agent forwards new lines in the training status (machines/protocol.py, MAX_SAMPLE_*); the server checks each line
(machines/messages.py `_sample_line`) and `store` keeps it while the job runs.
"""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import TrainingEvent, TrainingJob, as_utc
from forgeyard.training import jobs as tj

TYPE = "samples"
DEFAULTS = {"count": 5, "max_tokens": 256, "points": 4}
LIMITS = {"count": (1, 20), "max_tokens": (16, 1024), "points": (1, 10)}
MAX_OWN = 5
MAX_OWN_CHARS = 1000   # 5 of them escaped as JSON stay well inside the 64 KiB job.json an agent takes


def settings(given: Any) -> dict:
    """The job's sample settings from the request's `samples` (None: the defaults); JobError for anything else."""
    given = {} if given is None else given
    if not isinstance(given, dict):
        raise tj.JobError(422, "invalid_samples", "samples must be an object.", "samples")
    unknown = sorted(set(given) - {"enabled", *DEFAULTS, "prompts"})
    if unknown:
        raise tj.JobError(422, "invalid_samples", f"Unknown field samples.{unknown[0]}; known: enabled, count, "
                                                  "max_tokens, points, prompts.", f"samples.{unknown[0]}")
    enabled = given.get("enabled")
    if enabled is not None and not isinstance(enabled, bool):
        raise tj.JobError(422, "invalid_samples", "samples.enabled must be true or false (left out: on for a GPU "
                                                  "job, off for a CPU job).", "samples.enabled")
    out: dict = {"enabled": enabled}
    for key, (lo, hi) in LIMITS.items():
        value = given.get(key, DEFAULTS[key])
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            raise tj.JobError(422, "invalid_samples", f"samples.{key} must be a whole number from {lo} to {hi}.",
                              f"samples.{key}")
        out[key] = value
    prompts = given.get("prompts") or []
    if not isinstance(prompts, list) or len(prompts) > MAX_OWN or not all(
            isinstance(p, str) and p.strip() and len(p) <= MAX_OWN_CHARS for p in prompts):
        raise tj.JobError(422, "invalid_samples", f"samples.prompts: at most {MAX_OWN} prompts, each 1 to "
                                                  f"{MAX_OWN_CHARS} characters.", "samples.prompts")
    out["prompts"] = [p.strip() for p in prompts]
    return out


def record_settings(db: DbSession, job: TrainingJob, cfg: dict) -> None:
    tj.add_event(db, job, "Sample answers: settings.", type=TYPE, data={"kind": "settings", **cfg})


def _events(db: DbSession, job: TrainingJob) -> list[TrainingEvent]:
    return list(db.scalars(select(TrainingEvent).where(TrainingEvent.job_id == job.id, TrainingEvent.type == TYPE)
                           .order_by(TrainingEvent.seq)).all())


def settings_of(db: DbSession, job: TrainingJob) -> dict:
    """The job's settings; a job made before 1.8.2 has none stored: the defaults."""
    for e in reversed(_events(db, job)):
        if (e.data or {}).get("kind") == "settings":
            return {k: v for k, v in e.data.items() if k != "kind"}
    return {"enabled": None, **DEFAULTS, "prompts": []}


def is_on(cfg: dict, device: Optional[str]) -> Optional[bool]:
    """Whether the trainer answers sample prompts: as asked, else on for a GPU job and off for a CPU one (None while
    the job has not started and the device is not known yet)."""
    if cfg.get("enabled") is not None:
        return cfg["enabled"]
    return None if device is None else device == "gpu"


def job_json(db: DbSession, job: TrainingJob) -> Optional[dict]:
    """job.json's `samples` (images/train/forgeyard_train.py) for the attempt being started, or None (off)."""
    cfg = settings_of(db, job)
    if not is_on(cfg, (job.estimate or {}).get("device")):
        return None
    out = {k: cfg[k] for k in DEFAULTS}
    if cfg.get("prompts"):
        out["prompts"] = list(cfg["prompts"])
    return out


def store(db: DbSession, job: TrainingJob, lines: list[dict]) -> int:
    """Store the checked lines from the agent (machines/messages.py `_sample_line`): the prompts once, each round
    once per step. Returns how many were stored (the caller commits)."""
    if not lines:
        return 0
    had = [(e.data or {}) for e in _events(db, job)]
    have_prompts = any(d.get("kind") == "prompts" for d in had)
    steps = {d.get("step") for d in had if d.get("kind") == "round"}
    stored = 0
    for line in lines:
        if line["kind"] == "prompts":
            if have_prompts:
                continue
            have_prompts = True
            tj.add_event(db, job, f"Sample answers: {len(line['prompts'])} prompts.", type=TYPE, data=line)
        else:
            if line["step"] in steps:
                continue
            steps.add(line["step"])
            tj.add_event(db, job, f"Sample answers at step {line['step']}.", type=TYPE, data=line)
        stored += 1
    return stored


def answer(db: DbSession, job: TrainingJob) -> dict:
    """GET /api/training/jobs/{id}/samples: the settings, whether they apply (`on`; null until the job starts when
    left to the device), the prompts (null until the trainer sent them) and the rounds by step, each with `at` (Unix
    seconds)."""
    cfg, prompts, rounds = None, None, []
    for e in _events(db, job):
        d = e.data or {}
        if d.get("kind") == "settings":
            cfg = {k: v for k, v in d.items() if k != "kind"}
        elif d.get("kind") == "prompts":
            prompts = {k: v for k, v in d.items() if k != "kind"}
        elif d.get("kind") == "round":
            rounds.append({"at": round(as_utc(e.at).timestamp(), 3), **{k: v for k, v in d.items() if k != "kind"}})
    cfg = cfg or {"enabled": None, **DEFAULTS, "prompts": []}
    rounds.sort(key=lambda r: r["step"])
    return {"object": "fine_tuning.job.samples", "settings": cfg,
            "on": is_on(cfg, (job.estimate or {}).get("device")), "method": job.method,
            "prompts": prompts["prompts"] if prompts else None,
            "max_tokens": prompts.get("max_tokens") if prompts else None,
            "total_steps": prompts.get("total_steps") if prompts else None,
            "points": prompts.get("points") if prompts else None,
            "quantized": prompts.get("quantized") if prompts else None,
            "rounds": rounds}
