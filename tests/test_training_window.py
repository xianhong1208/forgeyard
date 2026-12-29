"""Fine-tuning, the training window (1.8.1, #41, #580; FY-TRN-064 on).

Expected values come from the requirement (#41 decisions 3 and 8, #580): `training.run_window` is
`{"start": "HH:MM", "end": "HH:MM", "tz": "<zone>"}` or null (always), set by an admin and read by anyone signed in;
jobs start only inside it; at its end the running preemptible jobs are stopped as a deployment stops them (the trainer
saves a checkpoint, the job goes back to `queued`) and resume from that checkpoint when it opens again; a job an admin
made not preemptible runs to its end; a queued job outside the window says why it waits. Time is passed to the
dispatcher's round, never waited for. No GPU, torch or Docker.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select

from forgeyard.db import ServerSetting, TrainingJob, new_session
from forgeyard.machines.protocol import EXIT_PREEMPTED
from forgeyard.training import dispatch
from tests.test_training import TEN, audit, body, new_job, people, upload  # noqa: F401  (fixture)
from tests.test_training_dispatch import a_job, events, job_row, report, the_replica, training_node

TPE = ZoneInfo("Asia/Taipei")
NIGHTS = {"start": "20:00", "end": "08:00", "tz": "Asia/Taipei"}
DAY = datetime(2026, 12, 28, 12, 0, tzinfo=TPE)          # closed
NIGHT = datetime(2026, 12, 28, 21, 0, tzinfo=TPE)        # open
NEXT_DAY = datetime(2026, 12, 29, 8, 0, tzinfo=TPE)      # closed again (the end is left out)


def tick_at(now: datetime) -> set[int]:
    db = new_session()
    try:
        return dispatch.tick(db, now=now)
    finally:
        db.close()


def set_window(people, window) -> None:  # noqa: F811
    r = people.owner.put("/api/training/settings", json={"run_window": window})
    assert r.status_code == 200, r.text


def messages(job: str) -> list[str]:
    return [e.message for e in events(job)]


def test_fy_trn_064_an_admin_sets_the_window_and_everyone_reads_it(people):  # noqa: F811
    """FY-TRN-064: without a setting the window is always open (`run_window` null, `open` true, `opens_at` null), for
    anyone signed in. Only an admin may change it (403 otherwise); a value that is not a window is 422
    bad_run_window and changes nothing; tz is UTC when left out; a change (only a change) is stored as the server setting
    `training.run_window` and audited with before and after; a closed window answers when it opens; null removes it."""
    assert people.uwe.get("/api/training/settings").json() == {"run_window": None, "open": True, "opens_at": None,
                                                               "failed_checkpoint_days": 7}   # 1.8.1 (#623)
    r = people.opa.put("/api/training/settings", json={"run_window": NIGHTS})
    assert r.status_code == 403
    for bad in ({"start": "20:00", "end": "20:00", "tz": "UTC"}, {"start": "8:00", "end": "20:00"},
                {"start": "20:00", "end": "08:00", "tz": "Mars/Base"}, "nights", {"start": "20:00"}):
        r = people.owner.put("/api/training/settings", json={"run_window": bad})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_run_window", bad
    assert people.owner.put("/api/training/settings", json={}).status_code == 422   # run_window is required
    assert people.uwe.get("/api/training/settings").json()["run_window"] is None
    assert audit("training.settings_changed") == []

    r = people.owner.put("/api/training/settings", json={"run_window": {"start": "20:00", "end": "08:00"}})
    assert r.status_code == 200
    utc_nights = {"start": "20:00", "end": "08:00", "tz": "UTC"}
    assert r.json()["run_window"] == utc_nights
    db = new_session()
    try:
        assert db.get(ServerSetting, "training.run_window").value == {"value": utc_nights}
    finally:
        db.close()
    (ev,) = audit("training.settings_changed")
    assert ev.detail["before"] == {"run_window": None} and ev.detail["after"] == {"run_window": utc_nights}
    set_window(people, utc_nights)   # the same window again: no change, no audit event
    assert len(audit("training.settings_changed")) == 1

    # A window closed at any hour of the test run: one minute long, just after the current minute ends.
    now = datetime.now(ZoneInfo("UTC"))
    later = (now.hour * 60 + now.minute + 2) % 1440
    start, end = f"{later // 60:02d}:{later % 60:02d}", f"{(later + 1) % 1440 // 60:02d}:{(later + 1) % 60:02d}"
    set_window(people, {"start": start, "end": end, "tz": "UTC"})
    seen = people.uwe.get("/api/training/settings").json()
    assert seen["open"] is False and seen["run_window"]["start"] == start
    opens = datetime.fromtimestamp(seen["opens_at"], ZoneInfo("UTC"))
    assert f"{opens:%H:%M}" == start and 0 < seen["opens_at"] - now.timestamp() <= 180

    set_window(people, None)
    assert people.uwe.get("/api/training/settings").json() == {"run_window": None, "open": True, "opens_at": None,
                                                               "failed_checkpoint_days": 7}   # 1.8.1 (#623)
    assert len(audit("training.settings_changed")) == 3


def test_fy_trn_065_a_queued_job_waits_for_the_window_and_starts_when_it_opens(people):  # noqa: F811
    """FY-TRN-065: outside the window a queued job is not placed although a machine has room; its event says it waits
    for the training window and when it opens (once, not every round). Inside the window it starts."""
    training_node("cpu")
    set_window(people, NIGHTS)
    job = a_job(people)
    assert tick_at(DAY) == set()
    tick_at(DAY)
    assert job_row(job).status == "queued" and the_replica(job) is None
    waits = [m for m in messages(job) if m.startswith("Waiting for the training window")]
    assert waits == ["Waiting for the training window: it opens at 20:00 (Asia/Taipei)."]
    tick_at(NIGHT)
    assert job_row(job).status == "running" and the_replica(job) is not None
    assert messages(job)[-1].startswith("Started on cpu")


def test_fy_trn_066_at_the_window_end_a_preemptible_job_stops_and_resumes_later(people):  # noqa: F811
    """FY-TRN-066: a job running inside the window is told to stop when it closes (its workload leaves `running`, the
    replica stops; a warning event says the window closed and it resumes from its checkpoint step). Once the
    trainer has saved and exited (75), the job is queued with that checkpoint, the event says the window closed (not a
    deployment), and it waits for the window; when the window opens it runs again from that step."""
    node, _ = training_node("cpu")
    set_window(people, NIGHTS)
    job = a_job(people)
    tick_at(NIGHT)
    r = the_replica(job)
    report(node, r.uid, state="running", training={"metrics": [], "checkpoint_step": 4})
    tick_at(NIGHT)
    assert job_row(job).status == "running"
    assert tick_at(NEXT_DAY) == {node}
    tr = the_replica(job)
    assert (tr.state, tr.workload.desired_state) == ("stopping", "stopped")
    last = events(job)[-1]
    assert last.level == "warn" and last.message.startswith(
        "Stopping: the training window (20:00 to 08:00, Asia/Taipei) is closed now; the job goes back to the queue")
    assert "resumes from step 4" in last.message
    assert {k: last.data[k] for k in ("code", "end", "start", "tz", "resume_step")} == \
        {"code": "window_stopping", "end": "08:00", "start": "20:00", "tz": "Asia/Taipei", "resume_step": 4}   # #581
    tick_at(NEXT_DAY)
    assert job_row(job).status == "running"   # until the trainer has ended
    assert sum(m.startswith("Stopping:") for m in messages(job)) == 1
    report(node, r.uid, state="failed", exit_code=EXIT_PREEMPTED, final=True,
           training={"metrics": [], "checkpoint_step": 6})
    tick_at(NEXT_DAY)
    j = job_row(job)
    assert (j.status, j.checkpoint_step, j.workload_id) == ("queued", 6, None)
    assert messages(job)[-2] == "Back in the queue: the training window closed; it resumes from step 6."
    assert messages(job)[-1] == "Waiting for the training window: it opens at 20:00 (Asia/Taipei)."
    assert events(job)[-2].data == {"code": "requeued", "why": "window_closed", "resume_step": 6}   # #581
    wait = events(job)[-1].data
    assert (wait["code"], wait["opens"], wait["tz"]) == ("window_waiting", "20:00", "Asia/Taipei") and wait["opens_at"]
    tick_at(NIGHT)
    again = the_replica(job)
    assert again is not None and again.uid != r.uid and job_row(job).status == "running"
    assert "resuming from step 6" in messages(job)[-1]


def test_fy_trn_067_a_job_an_admin_made_not_preemptible_runs_past_the_window(people):  # noqa: F811
    """FY-TRN-067: a non-preemptible job (an admin's) keeps running when the window closes, and finishes; a
    preemptible one beside it is stopped."""
    node, _ = training_node("cpu")
    set_window(people, NIGHTS)
    kept = new_job(people.owner, upload(people.owner, body(TEN)).json()["id"], preemptible=False).json()["id"]
    tick_at(NIGHT)
    other = a_job(people)
    tick_at(NIGHT)
    assert job_row(kept).status == job_row(other).status == "running"
    for job in (kept, other):
        report(node, the_replica(job).uid, state="running", training={"metrics": [], "checkpoint_step": 2})
    tick_at(NEXT_DAY)
    assert the_replica(kept).workload.desired_state == "running" and job_row(kept).status == "running"
    assert not any(m.startswith("Stopping:") for m in messages(kept))
    assert the_replica(other).workload.desired_state == "stopped"
    assert job_row(kept).status == "running"


def test_fy_trn_068_no_window_means_always_as_before(people):  # noqa: F811
    """FY-TRN-068: without a window (never set, removed, or a stored value that is not a window) jobs start at any
    hour and a running job is never stopped by the clock."""
    node, _ = training_node("cpu")
    job = a_job(people)
    tick_at(DAY)
    assert job_row(job).status == "running"
    report(node, the_replica(job).uid, state="running", training={"metrics": [], "checkpoint_step": 1})
    db = new_session()
    try:   # a broken stored value (a hand edit) counts as no window
        db.add(ServerSetting(key="training.run_window", value={"value": {"start": "nonsense"}}))
        db.commit()
    finally:
        db.close()
    for at in (NEXT_DAY, DAY, NIGHT):
        tick_at(at)
    assert the_replica(job).workload.desired_state == "running" and job_row(job).status == "running"
    assert not any(m.startswith(("Stopping:", "Waiting for the training window")) for m in messages(job))
    second = a_job(people)
    tick_at(NEXT_DAY)
    db = new_session()
    try:
        assert db.scalar(select(TrainingJob.status).where(TrainingJob.public_id == second)) == "running"
    finally:
        db.close()


def test_fy_trn_074_a_running_job_a_hold_hook_holds_is_stopped_and_waits(people):  # noqa: F811
    """FY-TRN-074 (#582): each round a training_hold hook is asked about the running preemptible jobs too (with the
    round's time). One it holds is told to stop as at the training window's end (a warning event with the hook's reason
    and the checkpoint step it resumes from), once; after the trainer saved and exited (75) the job is queued, the
    event says it was held (not a deployment), and while the hook holds it, it says "Held: ..."; once released it runs
    again from its checkpoint. A job an admin made not preemptible keeps running."""
    from forgeyard import extensions

    node, _ = training_node("cpu")
    kept = new_job(people.owner, upload(people.owner, body(TEN)).json()["id"], preemptible=False).json()["id"]
    job = a_job(people)
    tick_at(DAY)
    assert job_row(kept).status == job_row(job).status == "running"
    r = the_replica(job)
    for j in (kept, job):
        report(node, the_replica(j).uid, state="running", training={"metrics": [], "checkpoint_step": 4})
    asked = []
    hold = {"on": True}

    def team_window(db, j, now):
        asked.append((j.public_id, now))
        return "team ml trains 20:00-08:00 (Asia/Taipei)" if hold["on"] else None

    extensions.registry.training_hold(team_window)
    assert tick_at(DAY) == {node}
    assert (job, DAY) in asked
    assert the_replica(job).workload.desired_state == "stopped"
    last = events(job)[-1]
    assert last.level == "warn" and last.message == ("Stopping: team ml trains 20:00-08:00 (Asia/Taipei); the job goes "
                                                     "back to the queue and resumes from step 4 when it is no longer "
                                                     "held.")
    assert last.data == {"stopped_for": "hold", "code": "hold_stopping", "reason": "team ml trains 20:00-08:00 "
                         "(Asia/Taipei)", "resume_step": 4}   # the console words it from these
    assert the_replica(kept).workload.desired_state == "running" and not any(
        m.startswith("Stopping:") for m in messages(kept))
    tick_at(DAY)
    assert sum(m.startswith("Stopping:") for m in messages(job)) == 1
    report(node, r.uid, state="failed", exit_code=EXIT_PREEMPTED, final=True,
           training={"metrics": [], "checkpoint_step": 6})
    tick_at(DAY)
    j = job_row(job)
    assert (j.status, j.checkpoint_step, j.workload_id) == ("queued", 6, None)
    assert messages(job)[-2] == "Back in the queue: it is held; it resumes from step 6."
    assert events(job)[-2].data == {"code": "requeued", "why": "held", "resume_step": 6}
    assert events(job)[-1].data == {"code": "held", "reason": "team ml trains 20:00-08:00 (Asia/Taipei)"}
    assert messages(job)[-1] == "Held: team ml trains 20:00-08:00 (Asia/Taipei)"
    hold["on"] = False
    tick_at(NIGHT)
    assert job_row(job).status == "running" and "resuming from step 6" in messages(job)[-1]
    tick_at(NIGHT)
    assert the_replica(job).workload.desired_state == "running"   # not held: left running


def test_fy_trn_117_the_window_stop_of_a_job_without_a_checkpoint(people):  # noqa: F811
    """FY-TRN-117 (#656): at the window's end a job still loading (no step, no checkpoint) is said to start again from
    step 0 when the window opens, not to resume from a checkpoint."""
    node, _ = training_node("cpu")
    set_window(people, NIGHTS)
    job = a_job(people)
    tick_at(NIGHT)
    report(node, the_replica(job).uid, state="running", training={"metrics": [], "checkpoint_step": None})
    tick_at(NEXT_DAY)
    last = events(job)[-1]
    assert last.message == ("Stopping: the training window (20:00 to 08:00, Asia/Taipei) is closed now; the job goes "
                            "back to the queue and starts again from step 0 when it opens at 20:00.")
    assert (last.data["resume_step"], last.data["resume_from"]) == (None, "start")


def test_fy_trn_121_a_window_changed_while_a_job_runs_does_not_say_it_closed_at_its_end(people):  # noqa: F811
    """FY-TRN-121 (#676): an admin changes the window while a job runs so that it is no longer open (22:57 UTC, the
    window moved from 20:00-01:00 to 23:30-01:00 UTC). The stop event names the window and says it is
    closed now; it does not quote the window's end (01:00) as the time it closed. Its code and data stay as they were."""
    utc = ZoneInfo("UTC")
    node, _ = training_node("cpu")
    set_window(people, {"start": "20:00", "end": "01:00", "tz": "UTC"})
    job = a_job(people)
    tick_at(datetime(2026, 12, 28, 22, 50, tzinfo=utc))
    report(node, the_replica(job).uid, state="running", training={"metrics": [], "checkpoint_step": 3})
    set_window(people, {"start": "23:30", "end": "01:00", "tz": "UTC"})
    tick_at(datetime(2026, 12, 28, 22, 57, tzinfo=utc))
    last = events(job)[-1]
    assert last.message == ("Stopping: the training window (23:30 to 01:00, UTC) is closed now; the job goes back to "
                            "the queue and resumes from step 3 when it opens at 23:30.")
    assert "closed at" not in last.message
    assert {k: last.data[k] for k in ("code", "end", "start", "tz", "resume_step")} == \
        {"code": "window_stopping", "end": "01:00", "start": "23:30", "tz": "UTC", "resume_step": 3}
