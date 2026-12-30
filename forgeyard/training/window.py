"""The training window (1.8.1, #41, #580): the server-wide hours in which training jobs run, `training.run_window`
(a `server_settings` row, {"value": …}): `{"start": "HH:MM", "end": "HH:MM", "tz": "<time zone>"}`, or null (no row:
always). The same window as batches' run window (forgeyard/runwindow.py).

Outside it the dispatcher places no job: a queued job waits, with an event that says when the window opens. When it
closes, the running preemptible jobs are stopped the way a deployment stops them (training/preempt.py): the trainer
gets the recipe's stop_grace to save a checkpoint and the job goes back to the queue, to resume from that checkpoint
when the window opens again. A job an admin made not preemptible runs to its end. Per-team windows and per-job
schedules are the enterprise package's (`training_hold`, jobs.startable); a running preemptible job a hook holds is
stopped the same way (hold_running, #582).
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import ServerSetting, TrainingEvent, TrainingJob, utcnow
from forgeyard.runwindow import check_run_window, window_open, window_opens_at
from forgeyard.training import jobs as tj

KEY = "training.run_window"
STOPPED_FOR = "window"     # the `stopped_for` of the event of a job stopped at the window's end
STOPPED_FOR_HOLD = "hold"  # ... of a job stopped because a `training_hold` hook holds it (#582)


def load(db: DbSession) -> Optional[dict]:
    """The stored window, or None (always) when there is none or it is not a window."""
    row = db.get(ServerSetting, KEY)
    value = row.value.get("value") if row is not None and isinstance(row.value, dict) else None
    return value if check_run_window(value) is None else None


def save(db: DbSession, window: Optional[dict], by: str) -> None:
    """Store the window (the caller checked it, commits and audits)."""
    row = db.get(ServerSetting, KEY)
    if row is None:
        row = ServerSetting(key=KEY)
        db.add(row)
    row.value = {"value": window}
    row.updated_by = by
    row.updated_at = utcnow()
    db.flush()


def out(window: Optional[dict], now: datetime) -> dict:
    """The window as the API answers it: `open` now, and `opens_at` (Unix seconds) while it is closed."""
    opens = window_opens_at(window, now)
    return {"run_window": window, "open": window_open(window, now),
            "opens_at": int(opens.timestamp()) if opens is not None else None}


def waiting(window: dict, now: datetime) -> str:
    """Why a queued job waits while the window is closed."""
    opens = window_opens_at(window, now)
    return f"Waiting for the training window: it opens at {opens:%H:%M} ({window['tz']})."


def waiting_data(window: dict, now: datetime) -> dict:
    """The same in data, for the console's wording (#581)."""
    return {"code": "window_waiting", "opens": f"{window_opens_at(window, now):%H:%M}", "tz": window["tz"],
            "opens_at": window_opens_at(window, now).isoformat()}


def _stop(db: DbSession, r, text: str, data: dict) -> set[int]:
    """Stop one running preemptible job's replica (as preempt.stop does), with its "Stopping: ..." event; the event's
    data gets what it resumes from (preempt.resume: `resume_step`, `resume_from`)."""
    from forgeyard.machines.hub import hub
    from forgeyard.training import dispatch, preempt
    from forgeyard.workloads import state

    job = dispatch.job_of(db, r.workload_id)
    nodes = state.stop(db, r.workload, hub.connected_anywhere)
    if job is not None:
        words, more = preempt.resume(job, r)
        tj.add_event(db, job, text.format(resume=words), level="warn", data={**data, **more})
    return nodes


def close(db: DbSession, window: dict, now: datetime) -> set[int]:
    """The window is closed: stop every running preemptible job (as preempt.stop does). The machines to poke."""
    from forgeyard.training import preempt

    nodes: set[int] = set()
    for r in preempt.releasable(db).values():
        # #676: the window may close early (an admin changed it), so the event names the window, not its end as the
        # time it closed; the event's own time says when the job was stopped.
        nodes |= _stop(db, r, f"Stopping: the training window ({window['start']} to {window['end']}, {window['tz']}) is "
                              f"closed now; the job goes back to the queue and {{resume}} when it opens at "
                              f"{window['start']}.",
                       {"stopped_for": STOPPED_FOR, "code": "window_stopping", "end": window["end"],
                        "start": window["start"], "tz": window["tz"]})
    return nodes


def hold_running(db: DbSession, now: datetime) -> set[int]:
    """1.8.1 (#582): stop every running preemptible job a `training_hold` hook holds now (an enterprise team's training
    window that closed), as at the server-wide window's end; it goes back to the queue, where the hook keeps it until
    it no longer holds it. A job that is not preemptible runs to its end. The machines to poke."""
    from forgeyard import extensions
    from forgeyard.training import dispatch, preempt

    nodes: set[int] = set()
    for r in preempt.releasable(db).values():
        job = dispatch.job_of(db, r.workload_id)
        why = extensions.registry.training_held(db, job, now) if job is not None else None
        if why:
            nodes |= _stop(db, r, f"Stopping: {why}; the job goes back to the queue and {{resume}} when it is no "
                                  "longer held.", {"stopped_for": STOPPED_FOR_HOLD, "code": "hold_stopping",
                                                   "reason": why[:300]})
    return nodes


def stopped_for(db: DbSession, job: TrainingJob) -> Optional[str]:
    """Why the job's newest stop was made, as a requeue code: "window_closed", "held" (#582), or None (a deployment's,
    training/preempt.py)."""
    ev = db.scalar(select(TrainingEvent).where(TrainingEvent.job_id == job.id,
                                               TrainingEvent.message.like("Stopping:%"))
                   .order_by(TrainingEvent.seq.desc()).limit(1))
    return {STOPPED_FOR: "window_closed", STOPPED_FOR_HOLD: "held"}.get(((ev.data or {}) if ev is not None else {})
                                                                       .get("stopped_for"))
