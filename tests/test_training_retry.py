"""Fine-tuning: retrying a failed job and where a job with a checkpoint runs (1.8.1, #623, #624; FY-TRN-094 on).

Expected values come from the requirement (Tony's decisions on #623 and #624, 2026-12-28): a failed job keeps its
checkpoints 7 days (an admin changes the number, 0 to 90, in the training settings); a retry (by hand, same job)
resumes from the checkpoint on the machine that holds it, or says honestly that it starts from step 0 when the
checkpoint is gone (the machine removed, the days passed); a job with a checkpoint waits for its machine while that is
online or comes back within those days, never claiming to resume on another one (#624); "start over" drops the
checkpoint and runs from step 0 on any machine. Who may retry or start over: as cancel. No GPU, torch or Docker.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

from forgeyard.db import Node, TrainingEvent, TrainingJob, new_session, utcnow
from forgeyard.machines.protocol import EXIT_PREEMPTED
from tests.test_training import TEN, audit, body, new_job, people, upload  # noqa: F401  (fixture)
from tests.test_training_dispatch import a_job, desired, events, job_row, report, the_replica, tick, training_node


def fail_with_checkpoint(job: str, step: int = 12, code: int = 1) -> int:
    """The job's trainer ends with `code` after saving a checkpoint at `step`; the next round sees it. Its machine."""
    r = the_replica(job)
    report(r.node_id, r.uid, state="failed", exit_code=code, final=True, reason=f"exited with code {code}",
           training={"metrics": [], "checkpoint_step": step})
    tick()
    return r.node_id


def first_step(job: str, step: int = 1) -> None:
    """The job's trainer logs its first step of this attempt (a metrics event; the 10 s throttle, kept per job id
    across tests, is cleared first)."""
    from forgeyard.training import dispatch

    dispatch._last_metrics.clear()
    r = the_replica(job)
    report(r.node_id, r.uid, state="running", training={"metrics": [{"step": step, "total_steps": 30, "loss": 1.5}]})


def stop_with_checkpoint(job: str, step: int = 12) -> int:
    """The job's trainer stops with exit 75 after a checkpoint at `step`; only that is followed (no placing). Its
    machine."""
    from forgeyard.training import dispatch

    r = the_replica(job)
    report(r.node_id, r.uid, state="failed", exit_code=EXIT_PREEMPTED, final=True, reason="exited with code 75",
           training={"metrics": [], "checkpoint_step": step})
    db = new_session()
    try:
        dispatch.follow(db, db.scalar(select(TrainingJob).where(TrainingJob.public_id == job)))
        db.commit()
    finally:
        db.close()
    return r.node_id


def set_node(node_id: int, **fields) -> None:
    db = new_session()
    try:
        node = db.get(Node, node_id)
        for k, v in fields.items():
            setattr(node, k, v)
        db.commit()
    finally:
        db.close()


def set_job(job: str, **fields) -> None:
    db = new_session()
    try:
        row = db.scalar(select(TrainingJob).where(TrainingJob.public_id == job))
        for k, v in fields.items():
            setattr(row, k, v)
        db.commit()
    finally:
        db.close()


def age_events(job: str, prefix: str, days: float) -> None:
    """Move the job's events whose message starts with `prefix` `days` into the past."""
    db = new_session()
    try:
        row = db.scalar(select(TrainingJob).where(TrainingJob.public_id == job))
        for ev in db.scalars(select(TrainingEvent).where(TrainingEvent.job_id == row.id,
                                                         TrainingEvent.message.like(f"{prefix}%"))).all():
            ev.at = ev.at - timedelta(days=days)
        db.commit()
    finally:
        db.close()


def message_events(job: str) -> list[TrainingEvent]:
    return events(job, "message")


def started(job: str) -> TrainingEvent:
    return [e for e in message_events(job) if (e.data or {}).get("code") == "started"][-1]


def test_fy_trn_094_a_retry_resumes_from_the_checkpoint_on_its_machine(people):  # noqa: F811
    """FY-TRN-094: a job that failed on "two" after a checkpoint at step 12 keeps its directory there; its answer says
    where it would resume (step 12 on two, kept until 7 days after it failed). A retry by its owner puts it back in the
    queue (same id, error and finished_at cleared) with a `retried` event (resume_step 12, machine two) and an audit
    record; the next round runs it on two, not on "one" (first by name), saying it resumes from step 12. A job that
    is not failed cannot be retried (409 job_not_failed)."""
    two, _ = training_node("two")
    job = a_job(people)
    tick()
    training_node("one")
    assert fail_with_checkpoint(job) == two
    j = job_row(job)
    assert (j.status, j.checkpoint_step, j.node_id) == ("failed", 12, two)
    assert desired(two)["training_jobs"] == [job]
    got = people.opa.get(f"/api/training/jobs/{job}").json()
    assert got["checkpoint"] == {"step": 12, "machine": "two", "online": True,
                                 "kept_until": got["finished_at"] + 7 * 86400}
    assert got["retry_refused"] is None
    r = people.opa.post(f"/api/training/jobs/{job}/retry")
    assert r.status_code == 200, r.text
    assert (r.json()["id"], r.json()["status"], r.json()["error"], r.json()["finished_at"]) == (job, "queued", None, None)
    ev = message_events(job)[-1]
    assert ev.data == {"code": "retried", "by": "opa", "resume_step": 12, "machine": "two", "reason": None}
    assert audit("training.job_retried")[0].detail == {"job": job, "resume_step": 12}
    tick()
    assert job_row(job).status == "running" and the_replica(job).node_id == two
    assert started(job).data["resume_step"] == 12 and "resuming from step 12" in started(job).message
    assert people.opa.get(f"/api/training/jobs/{job}").json()["checkpoint"] is None   # running: nothing to resume
    again = people.opa.post(f"/api/training/jobs/{job}/retry")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "job_not_failed"


def test_fy_trn_095_a_retry_without_a_checkpoint_left_starts_from_step_0(people, monkeypatch):  # noqa: F811
    """FY-TRN-095: when the 7 days passed since the job failed, its machine no longer keeps the directory and the
    answer has no checkpoint; a retry says there is none left (reason expired, resume_step null), forgets the
    checkpoint and the machine, and the job starts from step 0 without claiming a resume. The same when the machine
    was removed (reason machine_removed) or revoked."""
    two, _ = training_node("two")
    job = a_job(people)
    tick()
    fail_with_checkpoint(job)
    set_job(job, finished_at=utcnow() - timedelta(days=7, minutes=1))
    assert desired(two)["training_jobs"] == []
    assert people.opa.get(f"/api/training/jobs/{job}").json()["checkpoint"] is None
    from forgeyard.machines.hub import hub

    poked: list[int] = []
    monkeypatch.setattr(hub, "poke", lambda node_id: poked.append(node_id) or False)
    assert people.opa.post(f"/api/training/jobs/{job}/retry").status_code == 200
    assert poked == [two]   # its agent removes the directory now, not at some later change
    monkeypatch.undo()
    ev = message_events(job)[-1]
    assert ev.data == {"code": "retried", "by": "opa", "resume_step": None, "machine": None, "reason": "expired"}
    assert "no checkpoint left, it starts from step 0" in ev.message
    j = job_row(job)
    assert (j.status, j.checkpoint_step, j.node_id) == ("queued", None, None)
    tick()
    assert job_row(job).status == "running"
    assert started(job).data["resume_step"] is None and "resuming" not in started(job).message

    other = a_job(people)
    tick()
    fail_with_checkpoint(other, step=40)
    one, _ = training_node("one")
    assert people.owner.delete(f"/api/machines/{two}").status_code == 200
    assert people.opa.get(f"/api/training/jobs/{other}").json()["checkpoint"] is None
    assert people.opa.post(f"/api/training/jobs/{other}/retry").status_code == 200
    assert message_events(other)[-1].data["reason"] == "machine_removed"
    tick()
    assert the_replica(other).node_id == one and started(other).data["resume_step"] is None

    third = a_job(people)   # a revoked machine never comes back as itself: the same as removed
    tick()
    assert fail_with_checkpoint(third, step=7) == one
    training_node("three")
    assert people.owner.post(f"/api/machines/{one}/revoke").status_code == 200
    assert people.opa.get(f"/api/training/jobs/{third}").json()["checkpoint"] is None
    assert people.opa.post(f"/api/training/jobs/{third}/retry").status_code == 200
    assert message_events(third)[-1].data["reason"] == "machine_removed"


def test_fy_trn_096_a_stopped_job_waits_for_the_machine_with_its_checkpoint(people):  # noqa: F811
    """FY-TRN-096 (#624's reproduction): a job on "a" stops with exit 75 after a checkpoint at step 12; "a" goes
    offline while "b" is online. Two rounds later the job is still queued for "a" — one event saying it waits for a,
    which holds its checkpoint at step 12 (offline, until 7 days after it stopped) — and never "Started on b …
    resuming from step 12"; "a" keeps its directory. When "a" is back, the job runs there from step 12."""
    a, _ = training_node("a")
    job = a_job(people)
    tick()
    stop_with_checkpoint(job)
    j = job_row(job)
    assert (j.status, j.checkpoint_step, j.node_id) == ("queued", 12, a)
    set_node(a, status="offline")
    b, _ = training_node("b")
    tick()
    tick()
    j = job_row(job)
    assert (j.status, j.node_id, j.checkpoint_step) == ("queued", a, 12)
    waits = [e for e in message_events(job) if (e.data or {}).get("code") == "checkpoint_waiting"]
    assert len(waits) == 1
    assert {k: waits[0].data[k] for k in ("machine", "step", "online")} == {"machine": "a", "step": 12, "online": False}
    assert waits[0].message.startswith("Waiting for a, which holds its checkpoint at step 12: it is offline.")
    assert not any(e.message.startswith("Started on b") for e in message_events(job))
    assert desired(a)["training_jobs"] == [job] and desired(b)["replicas"] == []
    got = people.opa.get(f"/api/training/jobs/{job}").json()["checkpoint"]
    assert (got["step"], got["machine"], got["online"]) == (12, "a", False) and got["kept_until"] is not None
    set_node(a, status="online", last_heartbeat_at=utcnow())
    tick()
    assert the_replica(job).node_id == a and started(job).data["resume_step"] == 12


def test_fy_trn_097_the_checkpoint_counts_as_lost_after_the_days_or_when_its_machine_goes(people):  # noqa: F811
    """FY-TRN-097: a queued job whose machine is online but cannot take it (here: no longer trains) waits for it,
    saying so (online), however long ago it stopped. When that machine is offline and the job stopped longer ago
    than the days a checkpoint is kept, the job starts from step 0 on another machine with a `checkpoint_lost` event
    (expired) and the round pokes the old machine, which no longer keeps the directory. A removed machine: the same
    at once (machine_removed)."""
    a, _ = training_node("a")
    job = a_job(people)
    tick()
    stop_with_checkpoint(job)
    b, _ = training_node("b")
    set_node(a, features=["workloads", "models", "replica_keys"])
    tick()
    ev = message_events(job)[-1]
    assert ev.data["code"] == "checkpoint_waiting" and ev.data["online"] is True and ev.data["machine"] == "a"
    assert job_row(job).status == "queued" and desired(b)["replicas"] == []
    age_events(job, "Back in the queue:", 8)
    tick()
    assert job_row(job).status == "queued" and job_row(job).checkpoint_step == 12   # online: it still waits
    assert message_events(job)[-1].data["code"] == "checkpoint_waiting"
    set_node(a, status="offline")
    changed = tick()
    lost = [e for e in message_events(job) if (e.data or {}).get("code") == "checkpoint_lost"]
    assert len(lost) == 1 and lost[0].data == {"code": "checkpoint_lost", "reason": "expired", "machine": "a",
                                               "step": 12, "days": 7}
    assert lost[0].message == "a was away longer than the 7 days a checkpoint is kept (step 12); the job starts from " \
                              "step 0 on any machine."
    assert a in changed and b in changed
    assert the_replica(job).node_id == b and started(job).data["resume_step"] is None
    assert job_row(job).checkpoint_step is None

    other = a_job(people)
    tick()
    holder = stop_with_checkpoint(other, step=5)
    training_node("c")   # the machine that holds it is removed before the next round
    assert people.owner.delete(f"/api/machines/{holder}").status_code == 200
    tick()
    ev = [e for e in message_events(other) if (e.data or {}).get("code") == "checkpoint_lost"][0]
    assert ev.data["reason"] == "machine_removed" and ev.data["step"] == 5
    assert ev.message.startswith("The machine that held its checkpoint at step 5 was removed")
    assert job_row(other).status == "running" and started(other).data["resume_step"] is None


def test_fy_trn_098_start_over_drops_the_checkpoint_and_runs_anywhere(people, monkeypatch):  # noqa: F811
    """FY-TRN-098: "start over" on a failed job with a checkpoint: queued, checkpoint and machine forgotten (the
    machine is told and no longer keeps the directory), a `restarted` event with the steps dropped and an audit record; it then
    runs from step 0. On a queued job that waits for its offline machine: the same, and it runs on another machine.
    A running job, or a queued one with no checkpoint to wait for, answers 409 cannot_restart."""
    a, _ = training_node("a")
    job = a_job(people)
    tick()
    fail_with_checkpoint(job)
    from forgeyard.machines.hub import hub

    poked: list[int] = []
    monkeypatch.setattr(hub, "poke", lambda node_id: poked.append(node_id) or False)
    r = people.opa.post(f"/api/training/jobs/{job}/restart")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "queued" and r.json()["checkpoint"] is None
    j = job_row(job)
    assert (j.checkpoint_step, j.node_id) == (None, None)
    assert desired(a)["training_jobs"] == [] and poked == [a]
    ev = message_events(job)[-1]
    assert ev.data == {"code": "restarted", "by": "opa", "dropped_step": 12}
    assert ev.message == "Started over by opa; 12 steps of training are dropped; it runs from step 0 on any machine."
    assert audit("training.job_restarted")[0].detail == {"job": job, "was": "failed", "dropped_step": 12}
    tick()
    assert job_row(job).status == "running" and started(job).data["resume_step"] is None
    bad = people.opa.post(f"/api/training/jobs/{job}/restart")
    assert bad.status_code == 409 and bad.json()["detail"]["code"] == "cannot_restart"

    stop_with_checkpoint(job)
    set_node(a, status="offline")
    b, _ = training_node("b")
    tick()
    assert job_row(job).node_id == a
    assert people.opa.post(f"/api/training/jobs/{job}/restart").status_code == 200
    tick()
    assert the_replica(job).node_id == b and started(job).data["resume_step"] is None

    fresh = a_job(people)   # queued, never ran: nothing to start over from
    bad = people.opa.post(f"/api/training/jobs/{fresh}/restart")
    assert bad.status_code == 409 and bad.json()["detail"]["code"] == "cannot_restart"


def test_fy_trn_099_a_failed_jobs_directory_is_kept_for_the_set_days(people):  # noqa: F811
    """FY-TRN-099: a machine keeps the directory of a job that failed there with a checkpoint for
    `failed_checkpoint_days` (7 by default) after it failed, and not after: 6 days kept, 3 days set and 4 days ago
    not kept; 0 days removes it at once (as before 1.8.1). A failed job without a checkpoint, or a cancelled one, is
    not kept."""
    a, _ = training_node("a")
    job = a_job(people)
    tick()
    fail_with_checkpoint(job)
    assert desired(a)["training_jobs"] == [job]
    set_job(job, finished_at=utcnow() - timedelta(days=6))
    assert desired(a)["training_jobs"] == [job]
    assert people.owner.put("/api/training/settings", json={"failed_checkpoint_days": 3}).status_code == 200
    assert desired(a)["training_jobs"] == []
    set_job(job, finished_at=utcnow() - timedelta(days=2))
    assert desired(a)["training_jobs"] == [job]
    assert people.owner.put("/api/training/settings", json={"failed_checkpoint_days": 0}).status_code == 200
    set_job(job, finished_at=utcnow())
    assert desired(a)["training_jobs"] == []
    assert people.opa.get(f"/api/training/jobs/{job}").json()["checkpoint"] is None

    assert people.owner.put("/api/training/settings", json={"failed_checkpoint_days": 7}).status_code == 200
    plain = a_job(people)
    tick()
    r = the_replica(plain)
    report(r.node_id, r.uid, state="failed", exit_code=1, final=True, reason="exited with code 1")
    tick()
    assert job_row(plain).status == "failed" and job_row(plain).checkpoint_step is None
    assert desired(a)["training_jobs"] == [job]
    gone = a_job(people)
    tick()
    report(a, the_replica(gone).uid, state="running", training={"metrics": [], "checkpoint_step": 3})
    assert people.opa.post(f"/api/training/jobs/{gone}/cancel").status_code == 200
    tick()
    assert desired(a)["training_jobs"] == [job]


def test_fy_trn_100_who_may_retry_and_start_over(people):  # noqa: F811
    """FY-TRN-100: as cancel: a personal job by its maker and admins, a team job by the team's operators and admins;
    anyone else gets 404 job_not_found (as if it did not exist) and nothing changes."""
    training_node("a")
    training_node("b")
    p = people
    own = a_job(p)
    team_ds = upload(p.opa, body(TEN), team="ml").json()["id"]
    team = new_job(p.opa, team_ds, team="ml").json()["id"]
    tick()
    tick()
    fail_with_checkpoint(own)
    fail_with_checkpoint(team)
    for who, ref in ((p.opb, own), (p.ola, own), (p.uwe, own), (p.max, team), (p.ola, team), (p.uwe, team)):
        for action in ("retry", "restart"):
            r = who.post(f"/api/training/jobs/{ref}/{action}")
            assert r.status_code == 404 and r.json()["detail"]["code"] == "job_not_found", (ref, action)
    assert job_row(own).status == "failed" and job_row(team).status == "failed"
    assert p.opb.post(f"/api/training/jobs/{team}/retry").json()["status"] == "queued"
    assert p.owner.post(f"/api/training/jobs/{own}/restart").json()["status"] == "queued"


def test_fy_trn_101_a_retry_is_refused_when_what_the_job_needs_is_gone(people):  # noqa: F811
    """FY-TRN-101: a failed job whose dataset was deleted, whose base model left the catalog or whose trainer recipe
    no longer exists is not retried or started over: 409 with dataset_gone, base_gone or recipe_gone, said in its
    answer's `retry_refused` too, and it stays failed."""
    a, _ = training_node("a")
    d = upload(people.opa, body(TEN)).json()["id"]
    job = new_job(people.opa, d).json()["id"]
    tick()
    fail_with_checkpoint(job)
    assert people.opa.delete(f"/api/training/datasets/{d}").status_code == 200
    for action in ("retry", "restart"):
        r = people.opa.post(f"/api/training/jobs/{job}/{action}")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "dataset_gone", action
    assert people.opa.get(f"/api/training/jobs/{job}").json()["retry_refused"]["code"] == "dataset_gone"
    assert job_row(job).status == "failed"
    other = a_job(people)
    tick()
    fail_with_checkpoint(other)
    set_job(other, base_model_id=987654)
    assert people.opa.post(f"/api/training/jobs/{other}/retry").json()["detail"]["code"] == "base_gone"
    set_job(other, base_model_id=job_row(job).base_model_id, recipe="no-such-trainer")
    assert people.opa.post(f"/api/training/jobs/{other}/retry").json()["detail"]["code"] == "recipe_gone"
    assert people.opa.get(f"/api/training/jobs/{other}").json()["retry_refused"]["code"] == "recipe_gone"
    assert job_row(other).status == "failed"
    assert people.opa.get(f"/api/training/jobs/{job}").json()["status"] == "failed"


def test_fy_trn_102_the_days_a_failed_jobs_checkpoints_are_kept(people):  # noqa: F811
    """FY-TRN-102: `failed_checkpoint_days` is 7 without a setting, read by anyone signed in; an admin sets a whole
    number from 0 to 90 (stored as the server setting training.failed_checkpoint_days, audited with before and after
    of that field only); another value is 422 bad_failed_checkpoint_days and changes nothing; a non-admin gets 403;
    a PUT that names nothing is 422; a PUT of the window alone leaves the days as they are."""
    assert people.uwe.get("/api/training/settings").json()["failed_checkpoint_days"] == 7
    assert people.opa.put("/api/training/settings", json={"failed_checkpoint_days": 3}).status_code == 403
    for bad in (-1, 91, 1.5, True, "7", None):
        r = people.owner.put("/api/training/settings", json={"failed_checkpoint_days": bad})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_failed_checkpoint_days", bad
    assert people.owner.put("/api/training/settings", json={}).status_code == 422
    assert audit("training.settings_changed") == []
    for ok in (0, 90, 30):
        r = people.owner.put("/api/training/settings", json={"failed_checkpoint_days": ok})
        assert r.status_code == 200 and r.json()["failed_checkpoint_days"] == ok
    assert audit("training.settings_changed")[-1].detail["before"] == {"failed_checkpoint_days": 90}
    assert audit("training.settings_changed")[-1].detail["after"] == {"failed_checkpoint_days": 30}
    r = people.owner.put("/api/training/settings", json={"run_window": None})   # no change: no audit
    assert r.json()["failed_checkpoint_days"] == 30 and len(audit("training.settings_changed")) == 3
    r = people.owner.put("/api/training/settings", json={"run_window": {"start": "20:00", "end": "08:00"}})
    assert r.json()["failed_checkpoint_days"] == 30 and r.json()["run_window"]["tz"] == "UTC"
    assert audit("training.settings_changed")[-1].detail["after"] == {"run_window": {"start": "20:00", "end": "08:00",
                                                                                     "tz": "UTC"}}
    assert people.uwe.get("/api/training/settings").json()["failed_checkpoint_days"] == 30


def test_fy_trn_103_an_agent_of_today_keeps_a_failed_jobs_checkpoint_from_the_servers_list(people, tmp_path):  # noqa: F811
    """FY-TRN-103 (no agent change): the agent's own code, given the server's desired state for the machine, keeps the
    directory of a job that failed there within the days (its checkpoints stay for a retry) while it removes the one of
    a cancelled job; once the days have passed, the server's next desired state no longer lists the failed job and the
    agent removes its directory."""
    import asyncio

    from tests.test_training_dispatch import FakeRelay, agent
    from tests.waits import wait_until

    a, _ = training_node("a")
    failed = a_job(people)
    tick()
    fail_with_checkpoint(failed)
    cancelled = a_job(people)
    tick()
    assert people.opa.post(f"/api/training/jobs/{cancelled}/cancel").status_code == 200
    tick()
    sup, models = agent(tmp_path, FakeRelay({}))
    root = models.root / "training"
    for job in (failed, cancelled):
        (root / job / "out" / "checkpoints" / "checkpoint-12").mkdir(parents=True)

    async def apply(msg: dict, gone: Path) -> None:
        sup.set_desired(msg)
        task = asyncio.create_task(sup.run())
        try:
            await asyncio.to_thread(wait_until, lambda: not gone.exists(), "a directory to go", 10.0)  # timing: a CI host
        finally:
            task.cancel()

    async def both() -> None:
        first = desired(a)
        assert first["training_jobs"] == [failed]
        await apply({**first, "revision": 1}, root / cancelled)
        assert (root / failed / "out" / "checkpoints" / "checkpoint-12").is_dir()
        set_job(failed, finished_at=utcnow() - timedelta(days=8))
        later = desired(a)
        assert later["training_jobs"] == []
        await apply({**later, "revision": 2}, root / failed)
        await sup.close()

    asyncio.run(both())


def test_fy_trn_104_a_fresh_start_on_the_same_machine_gets_a_new_directory(people, tmp_path):  # noqa: F811
    """FY-TRN-104 (#623 review): the trainer resumes from the newest checkpoint in its directory. A job started over
    and placed on its old machine in the next round, before that agent dropped the old directory, gets a directory of
    a new name (`<id>R1`; the old name is no longer kept), so it really starts from step 0: the agent's own code,
    given the server's desired state, removes the old directory and the trainer reports its own checkpoint, not the
    old step 12. A retry without a checkpoint left and a lost checkpoint each give the next name; a retry that resumes
    keeps it."""
    import asyncio

    from tests.test_training_dispatch import FakeRelay, _run, agent, training_replica

    a, _ = training_node("a")
    job = a_job(people)
    tick()
    assert desired(a)["replicas"][0]["training"]["job"] == job
    fail_with_checkpoint(job)
    assert people.opa.post(f"/api/training/jobs/{job}/restart").status_code == 200
    tick()   # the only machine: placed on "a" again at once
    assert the_replica(job).node_id == a
    d = desired(a)
    assert d["replicas"][0]["training"]["job"] == f"{job}R1" and d["training_jobs"] == [f"{job}R1"]

    data = body(TEN)
    relay = FakeRelay({f"/agent/v1/training/{'t1' * 8}/train.jsonl": data})
    sup, models = agent(tmp_path, relay)
    old = models.root / "training" / job / "out" / "checkpoints" / "checkpoint-12"
    old.mkdir(parents=True)
    (old / "trainer_state.json").write_text("{}")
    rep = training_replica(tmp_path, data, epochs=2)
    rep["training"]["job"] = d["replicas"][0]["training"]["job"]
    out = asyncio.run(_run(sup, rep, keep=d["training_jobs"]))
    assert out["exit_code"] == EXIT_PREEMPTED and out["training"]["checkpoint_step"] == 3   # its own, not step 12
    assert not (models.root / "training" / job).exists()
    assert (models.root / "training" / f"{job}R1" / "out" / "checkpoints" / "checkpoint-3").is_dir()

    fail_with_checkpoint(job, step=20)   # fails on "a" again, with a checkpoint in the R1 directory
    assert desired(a)["training_jobs"] == [f"{job}R1"]
    assert people.opa.post(f"/api/training/jobs/{job}/retry").status_code == 200   # resumes: same directory
    tick()
    assert desired(a)["replicas"][0]["training"]["job"] == f"{job}R1"
    fail_with_checkpoint(job, step=30)
    set_job(job, finished_at=utcnow() - timedelta(days=8))
    assert people.opa.post(f"/api/training/jobs/{job}/retry").status_code == 200   # no checkpoint left
    tick()
    assert desired(a)["replicas"][0]["training"]["job"] == f"{job}R2"

    other = a_job(people)   # a lost checkpoint (its machine away past the days) is a fresh start too
    b, _ = training_node("b")
    tick()
    holder = stop_with_checkpoint(other, step=4)
    set_node(holder, status="offline")
    age_events(other, "Back in the queue:", 8)
    tick()
    assert any((e.data or {}).get("code") == "checkpoint_lost" for e in message_events(other))
    r = the_replica(other)
    assert [x["training"]["job"] for x in desired(r.node_id)["replicas"] if x["id"] == r.uid] == [f"{other}R1"]


def set_free_ram(node_id: int, free: int) -> None:
    """The machine's agent reports `free` bytes of RAM free, plus the headroom Forgeyard keeps back."""
    from forgeyard.workloads import placement

    db = new_session()
    try:
        node = db.get(Node, node_id)
        next(a for a in node.accelerators if a.vendor == "cpu").vram_free = free + placement.headroom()
        db.commit()
    finally:
        db.close()


def test_fy_trn_105_a_wait_stores_one_event_per_reason_not_per_free_memory_figure(people):  # noqa: F811
    """FY-TRN-105 (#646): a job waiting for the machine that holds its checkpoint, whose RAM cannot hold the job,
    stores one event saying so (with the figures of that moment); the free RAM changing round after round, still too
    little, adds none. A new reason (the machine no longer trains) adds one event. A job with no checkpoint waiting
    for RAM anywhere behaves the same: one "Waiting for a machine" event while only the free figure moves."""
    a, _ = training_node("a")
    job = a_job(people)
    tick()
    stop_with_checkpoint(job)
    set_free_ram(a, 2 * 1024**3)
    tick()
    waits = [e for e in message_events(job) if (e.data or {}).get("code") == "checkpoint_waiting"]
    assert len(waits) == 1
    assert waits[0].message.startswith("Waiting for a, which holds its checkpoint at step 12: a (cpu): needs ")
    assert waits[0].message.endswith("GiB of RAM, 2.0 GiB free")
    for free in (2.1, 2.2, 3.0, 2.0):
        set_free_ram(a, int(free * 1024**3))
        tick()
    waits = [e for e in message_events(job) if (e.data or {}).get("code") == "checkpoint_waiting"]
    assert len(waits) == 1 and job_row(job).status == "queued"
    set_node(a, features=["workloads", "models", "replica_keys"])
    tick()
    tick()
    waits = [e for e in message_events(job) if (e.data or {}).get("code") == "checkpoint_waiting"]
    assert [e.message for e in waits[1:]] == ["Waiting for a, which holds its checkpoint at step 12."]

    b, _ = training_node("b")
    set_free_ram(b, 1024**3)
    fresh = a_job(people)
    for free in (1.0, 1.5, 1.2):
        set_free_ram(b, int(free * 1024**3))
        tick()
    waiting = [e for e in message_events(fresh) if e.message.startswith("Waiting for a machine")]
    assert len(waiting) == 1 and waiting[0].message.endswith("GiB of RAM, 1.0 GiB free")


def test_fy_trn_106_a_job_answers_the_time_it_ran_not_the_time_it_sat(people):  # noqa: F811
    """FY-TRN-106 (#647, #663): `run_seconds` is the sum of the job's spans of training (from each attempt's first
    step). Null before it first starts. A job that trained 6 minutes, failed and sat a day before a retry answers 360
    while it is queued again (not the day it sat); once it trains again the new span counts too; in the list as on its
    own page."""
    two, _ = training_node("two")
    job = a_job(people)
    assert people.opa.get(f"/api/training/jobs/{job}").json()["run_seconds"] is None
    tick()
    first_step(job)
    fail_with_checkpoint(job)
    db = new_session()
    try:
        row = db.scalar(select(TrainingJob).where(TrainingJob.public_id == job))
        evs = {(e.data or {}).get("code") or e.type: e for e in db.scalars(select(TrainingEvent).where(
            TrainingEvent.job_id == row.id)).all()}
        end = utcnow() - timedelta(days=1)
        evs["started"].at, evs["failed"].at = end - timedelta(minutes=8), end
        evs["metrics"].at = end - timedelta(minutes=6)
        row.finished_at = end
        db.commit()
    finally:
        db.close()
    assert people.opa.get(f"/api/training/jobs/{job}").json()["run_seconds"] == 360
    assert people.opa.post(f"/api/training/jobs/{job}/retry").status_code == 200
    got = people.opa.get(f"/api/training/jobs/{job}").json()
    assert (got["status"], got["run_seconds"]) == ("queued", 360)
    tick()
    assert job_row(job).status == "running"
    first_step(job, 13)
    db = new_session()
    try:   # the second start, three minutes ago; its first step, one minute ago
        db.get(TrainingEvent, started(job).id).at = utcnow() - timedelta(minutes=3)
        last = db.scalar(select(TrainingEvent).where(TrainingEvent.job_id == job_row(job).id,
                                                     TrainingEvent.type == "metrics").order_by(TrainingEvent.seq.desc()))
        last.at = utcnow() - timedelta(minutes=1)
        db.commit()
    finally:
        db.close()
    got = people.opa.get(f"/api/training/jobs/{job}").json()
    listed = next(x for x in people.opa.get("/api/training/jobs").json()["data"] if x["id"] == job)
    # timing: the request runs a fraction of a second after the second start's minute; 10 s covers a slow runner
    assert 360 + 60 <= got["run_seconds"] <= 360 + 70 and 360 + 60 <= listed["run_seconds"] <= 360 + 70


def test_fy_trn_122_start_over_drops_the_time_of_the_attempts_before_it(people):  # noqa: F811
    """FY-TRN-122 (#674, Tony 2026-12-30): after Start over `run_seconds` counts only the attempts after it, as the
    loss does. A job that trained 6 minutes, failed and was started over answers 0 while it is queued (it has started,
    so not null); once its new attempt trains, only that attempt's span from its first step counts, in the list as on
    its own page. A retry keeps the time of the attempts before it (FY-TRN-106)."""
    training_node("two")
    job = a_job(people)
    tick()
    first_step(job)
    fail_with_checkpoint(job)
    db = new_session()
    try:
        row = db.scalar(select(TrainingJob).where(TrainingJob.public_id == job))
        evs = {(e.data or {}).get("code") or e.type: e for e in db.scalars(select(TrainingEvent).where(
            TrainingEvent.job_id == row.id)).all()}
        end = utcnow() - timedelta(hours=1)
        evs["started"].at, evs["failed"].at = end - timedelta(minutes=8), end
        evs["metrics"].at = end - timedelta(minutes=6)
        row.finished_at = end
        db.commit()
    finally:
        db.close()
    assert people.opa.get(f"/api/training/jobs/{job}").json()["run_seconds"] == 360
    assert people.opa.post(f"/api/training/jobs/{job}/restart").status_code == 200
    got = people.opa.get(f"/api/training/jobs/{job}").json()
    assert (got["status"], got["run_seconds"]) == ("queued", 0)
    tick()
    assert job_row(job).status == "running"
    assert people.opa.get(f"/api/training/jobs/{job}").json()["run_seconds"] == 0   # preparing: no step yet
    first_step(job, 2)   # not step 1 with loss 1.5: the line the dropped attempt stored last is not stored twice (#656)
    db = new_session()
    try:   # the new attempt's start, three minutes ago; its first step, one minute ago
        db.get(TrainingEvent, started(job).id).at = utcnow() - timedelta(minutes=3)
        last = db.scalar(select(TrainingEvent).where(TrainingEvent.job_id == job_row(job).id,
                                                     TrainingEvent.type == "metrics").order_by(TrainingEvent.seq.desc()))
        last.at = utcnow() - timedelta(minutes=1)
        db.commit()
    finally:
        db.close()
    got = people.opa.get(f"/api/training/jobs/{job}").json()
    listed = next(x for x in people.opa.get("/api/training/jobs").json()["data"] if x["id"] == job)
    # timing: the request runs a fraction of a second after the new attempt's minute; 10 s covers a slow runner
    assert 60 <= got["run_seconds"] <= 70 and 60 <= listed["run_seconds"] <= 70

