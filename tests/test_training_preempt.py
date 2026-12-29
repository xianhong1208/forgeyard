"""Fine-tuning, preemption by serving (1.8.1, #41, #579; FY-TRN-052 on).

Expected values come from the requirement (issue #41's decisions and #579): a training job is preemptible unless an
admin made it otherwise; a deployment's replica that fits nowhere takes the room of preemptible running jobs, the
fewest of them, newest first, on one machine; those jobs stop (the trainer saves a checkpoint), go back to the queue
and resume from their checkpoint once there is room; the agent starts the serving replica only after the trainer is
gone. No GPU, torch or Docker.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select

from forgeyard.db import Node, WorkloadEvent, new_session
from forgeyard.models import scheduler
from tests.test_scheduler import deploy, replica_row
from tests.test_training import TEN, body, new_job, people, upload  # noqa: F401  (fixture)
from tests.test_training_dispatch import (FakeRelay, a_job, agent, desired, events, job_row, report, the_replica, tick,
                                          training_node, training_replica)
from tests.waits import wait_until

CHAT = {"model": "qwen3-4b", "recipe": "vllm", "params": {"context": 4096}}


def gpu_node(name: str, cards: tuple[int, ...] = (4,)) -> tuple[int, str]:
    """An A100 x8 host whose agent trains, with only `cards` allowed for Forgeyard (60 GiB free on each) and 1 GiB of
    RAM free (no trainer runs on its CPU instead)."""
    node, cred = training_node(name, gpus=True)
    db = new_session()
    try:
        n = db.get(Node, node)
        n.gpu_allowlist = [a.key for a in n.accelerators if a.vendor != "cpu" and a.index in cards]
        for a in n.accelerators:
            if a.vendor == "cpu":
                a.vram_free = 1024**3
            elif a.index in cards:
                a.vram_free = 60 * 1024**3
        db.commit()
    finally:
        db.close()
    return node, cred


def placed_events(workload: str) -> list[str]:
    db = new_session()
    try:
        w = replica_row(workload).workload_id
        return [e.message for e in db.scalars(select(WorkloadEvent).where(WorkloadEvent.workload_id == w,
                                                                          WorkloadEvent.kind == "placed")).all()]
    finally:
        db.close()


def running(node: int, job: str) -> str:
    r = the_replica(job)
    assert r is not None and r.node_id == node
    report(node, r.uid, state="running", started_at=time.time(), training={"metrics": [], "checkpoint_step": 4})
    return r.uid


# ------------------------------------------------------------------ the server
def test_fy_trn_052_a_deployment_stops_a_preemptible_job_which_resumes_later(people):  # noqa: F811
    """FY-TRN-052: the only allowed GPU runs a training job; a deployment that needs the card is placed there all the
    same (its placed event names the job it stops) and the job's replica is told to stop (it leaves the machine's
    desired state; the job's event says it resumes from its checkpoint). Once the agent says the trainer ended
    (exit 75 or no longer running), the job is back in the queue; it waits while the deployment holds the card, and
    runs again on that machine, from its checkpoint step, once the deployment is gone."""
    node, _ = gpu_node("gpu")
    job = a_job(people)
    tick()
    uid = running(node, job)
    deploy(people.owner, "chat", **CHAT)
    rep = replica_row("chat")
    assert rep.node_id == node and [g["index"] for g in rep.gpus] == [4]
    assert f"Stops training job {job} to make room" in placed_events("chat")[-1]
    tr = the_replica(job)
    assert (tr.state, tr.workload.desired_state) == ("stopping", "stopped")
    assert [r["id"] for r in desired(node)["replicas"]] == [rep.uid]
    assert desired(node)["training_jobs"] == [job]   # its directory (the checkpoint) stays
    assert "resumes from step 4" in events(job)[-1].message and events(job)[-1].level == "warn"
    stop = events(job)[-1].data   # the console's wording comes from these (#581)
    assert stop["code"] == "stopping" and stop["deployment"] == "chat" and stop["resume_step"] == 4 and stop["machine"]
    assert job_row(job).status == "running"   # until the trainer has ended
    tick()
    assert job_row(job).status == "running"
    report(node, uid, state="failed", exit_code=75, final=True, training={"metrics": [], "checkpoint_step": 5})
    tick()
    j = job_row(job)
    assert (j.status, j.checkpoint_step, j.workload_id) == ("queued", 5, None)   # the deployment holds the card
    assert "Back in the queue: a deployment needed its machine; it resumes from step 5" in events(job)[-2].message
    assert "GPU #4 is in use by chat" in events(job)[-1].message
    assert events(job)[-2].data == {"code": "requeued", "why": "deployment", "resume_step": 5}
    # 1.8.1 (#624): it waits for this machine, which holds its checkpoint, saying why it cannot run there now
    assert events(job)[-1].data["code"] == "checkpoint_waiting" and events(job)[-1].data["machine"] == "gpu"
    assert "GPU #4 is in use by chat" in events(job)[-1].data["reason"]
    dep = people.owner.get("/api/deployments").json()["deployments"][0]["id"]
    assert people.owner.delete(f"/api/deployments/{dep}").status_code == 200
    report(node, rep.uid, state="exited", exit_code=0, final=True)
    tick()
    again = the_replica(job)
    assert again is not None and again.node_id == node and again.uid != uid
    assert "resuming from step 5" in events(job)[-1].message


def test_fy_trn_053_a_trainer_that_leaves_without_an_exit_code_also_requeues(people):  # noqa: F811
    """FY-TRN-053: a job stopped for a deployment goes back to the queue, not failed, also when its agent says the
    replica was stopped and removed (no exit code; the checkpoint the trainer saved on the way out is the one it
    resumes from), or drops it from a full status."""
    a, _ = gpu_node("a")
    first = a_job(people)
    tick()
    uid = running(a, first)
    b, _ = gpu_node("b")
    second = a_job(people)
    tick()
    running(b, second)
    deploy(people.owner, "chat", **{**CHAT, "machine_id": a})
    report(a, uid, state="stopped", training={"metrics": [], "checkpoint_step": 9})   # stopped and removed
    tick()
    j = job_row(first)
    assert (j.status, j.checkpoint_step) == ("queued", 9)
    assert "a deployment needed its machine; it resumes from step 9" in events(first)[-2].message
    deploy(people.owner, "chat2", **{**CHAT, "machine_id": b})
    db = new_session()
    try:   # the agent's full status no longer has the trainer
        from forgeyard.machines.messages import StatusIn
        from forgeyard.workloads import state

        state.apply_status(db, db.get(Node, b), StatusIn.model_validate({"v": 1, "type": "status",
                                                                         "replicas": [], "full": True}))
        db.commit()
    finally:
        db.close()
    tick()
    assert job_row(second).status == "queued"
    assert "a deployment needed its machine" in events(second)[-2].message


def test_fy_trn_054_jobs_an_admin_made_not_preemptible_are_never_stopped(people):  # noqa: F811
    """FY-TRN-054: preemptible is true unless asked; only an admin may set it false (403 not_admin, param
    preemptible); the job says it. A deployment that would need such a job's card is refused (409) and the job keeps
    running."""
    r = new_job(people.opa, upload(people.opa, body(TEN)).json()["id"], preemptible=False)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_admin"
    assert r.json()["detail"]["param"] == "preemptible"
    assert people.opa.get(f"/api/training/jobs/{a_job(people)}").json()["preemptible"] is True
    r = new_job(people.owner, upload(people.owner, body(TEN)).json()["id"], preemptible=False)
    assert r.status_code == 201 and r.json()["preemptible"] is False
    kept = r.json()["id"]
    node, _ = gpu_node("gpu")
    db = new_session()
    try:   # only the admin's job runs
        from forgeyard.db import TrainingJob

        for j in db.scalars(select(TrainingJob).where(TrainingJob.public_id != kept)).all():
            j.status = "cancelled"
        db.commit()
    finally:
        db.close()
    tick()
    running(node, kept)
    deploy(people.owner, "chat", status=409, **CHAT)
    tr = the_replica(kept)
    assert tr.workload.desired_state == "running" and job_row(kept).status == "running"


def test_fy_trn_055_the_fewest_and_newest_jobs_are_stopped(people):  # noqa: F811
    """FY-TRN-055: two jobs on the two allowed cards, the second started later: a deployment needing one card stops
    only the newer job (it lost the least work); a second deployment then stops the other. The estimate's preview
    names the job each replica would stop, each job once."""
    node, _ = gpu_node("gpu", cards=(4, 5))
    old = a_job(people)
    tick()
    running(node, old)
    time.sleep(0.02)  # timing: the two start times must differ
    new = a_job(people)
    tick()
    running(node, new)
    plan = people.owner.post("/api/deployments/estimate", json={"name": "chat", **CHAT}).json()["placement"]
    assert plan["placed"][0]["stops_training"] == [new]
    plan = people.owner.post("/api/deployments/estimate",
                             json={"name": "chat", "replicas": 2, **CHAT}).json()["placement"]
    assert [p["stops_training"] for p in plan["placed"]] == [[new], [old]]   # each job counted once
    deploy(people.owner, "chat", **CHAT)
    assert the_replica(new).workload.desired_state == "stopped"
    assert the_replica(old).workload.desired_state == "running"
    deploy(people.owner, "chat2", **CHAT)
    assert the_replica(old).workload.desired_state == "stopped"
    assert {g["index"] for n in ("chat", "chat2") for g in replica_row(n).gpus} == {4, 5}


def test_fy_trn_058_a_job_already_stopping_makes_room_once(people):  # noqa: F811
    """FY-TRN-058: a deployment sharing the card (share vram) stops the job there; while the trainer is still saving,
    a second such deployment is refused (409): the job's card was promised once; once the trainer has ended, the
    second deployment fits."""
    node, _ = gpu_node("gpu")
    job = a_job(people)
    tick()
    uid = running(node, job)
    shared = {**CHAT, "params": {"context": 4096, "share": "vram"}}
    deploy(people.owner, "chat", **shared)
    deploy(people.owner, "chat2", status=409, **shared)
    assert len([e for e in events(job) if e.message.startswith("Stopping")]) == 1
    report(node, uid, state="failed", exit_code=75, final=True, training={"metrics": [], "checkpoint_step": 5})
    tick()
    deploy(people.owner, "chat2", **shared)


def test_fy_trn_059_a_job_that_ended_before_the_round_is_left_to_its_ending(people):  # noqa: F811
    """FY-TRN-059: two jobs on the two allowed cards; the newer one's trainer has just failed (the dispatcher has not
    seen it yet) when a deployment needs both cards: only the running job is stopped and requeued; the failed one
    still fails."""
    node, _ = gpu_node("gpu", cards=(4, 5))
    running_job = a_job(people)
    tick()
    running(node, running_job)
    time.sleep(0.02)  # timing: the two start times must differ
    done = a_job(people)
    tick()
    uid = running(node, done)
    report(node, uid, state="failed", exit_code=1, final=True, reason="exited with code 1")
    deploy(people.owner, "chat", **{**CHAT, "params": {"context": 4096, "gpus": 2}})
    assert not [e for e in events(done) if e.message.startswith("Stopping")]
    assert [e for e in events(running_job) if e.message.startswith("Stopping")]
    tick()
    assert job_row(done).status == "failed" and job_row(done).error["code"] == "training_failed"


def test_fy_trn_060_only_jobs_on_the_chosen_machine_are_stopped(people):  # noqa: F811
    """FY-TRN-060: two machines, one job on each, the second started later: a deployment that needs one card stops
    the job on the machine it is placed on, never the other machine's."""
    a, _ = gpu_node("a")
    first = a_job(people)
    tick()
    running(a, first)
    b, _ = gpu_node("b")
    time.sleep(0.02)  # timing: the two start times must differ
    second = a_job(people)
    tick()
    running(b, second)
    deploy(people.owner, "chat", **{**CHAT, "machine_id": a})
    assert replica_row("chat").node_id == a
    assert the_replica(first).workload.desired_state == "stopped"
    assert the_replica(second).workload.desired_state == "running"


def test_fy_trn_061_a_cpu_trainer_holds_its_estimate_until_its_first_step(people):  # noqa: F811
    """FY-TRN-061: a CPU job holds its estimate in the RAM while its trainer starts: a second job that would fit only
    in that RAM waits, even after the first trainer runs and the machine reports its RAM again; once the first trainer
    has logged a step (its memory is in use, so in what the machine reports), the second job runs."""
    from datetime import timedelta

    from forgeyard.db import utcnow

    node, _ = training_node("cpu")
    first = a_job(people)
    tick()
    amount = job_row(first).estimate["amount"]

    def ram(**over) -> None:
        db = new_session()
        try:
            cpu = next(a for a in db.get(Node, node).accelerators if a.vendor == "cpu")
            for k, v in over.items():
                setattr(cpu, k, v)
            db.commit()
        finally:
            db.close()

    ram(vram_free=int(amount * 1.5) + 4 * 1024**3)
    second = a_job(people)
    tick()
    assert job_row(second).status == "queued"
    uid = the_replica(first).uid
    report(node, uid, state="running", started_at=time.time(), training={"metrics": [], "checkpoint_step": None})
    ram(updated_at=utcnow() + timedelta(seconds=10))
    tick()
    assert job_row(second).status == "queued"
    report(node, uid, state="running", training={"metrics": [{"step": 1, "total_steps": 9, "loss": 2.0}]})
    ram(updated_at=utcnow() + timedelta(seconds=20))
    tick()
    assert job_row(second).status == "running"


def test_fy_trn_062_other_replicas_without_a_health_check_are_ready_when_running(people):  # noqa: F811
    """FY-TRN-062: the first-step rule is the trainers' only: a deployment's replica without a health check is ready
    (its memory in use) as soon as it runs."""
    node, _ = gpu_node("gpu")
    deploy(people.owner, "chat", **CHAT)
    db = new_session()
    try:
        r = db.get(type(replica_row("chat")), replica_row("chat").id)
        r.spec = {k: v for k, v in r.spec.items() if k != "health"}
        db.commit()
    finally:
        db.close()
    report(node, replica_row("chat").uid, state="running", started_at=time.time())
    assert replica_row("chat").ready_at is not None


def test_fy_trn_056_a_preview_hides_the_jobs_on_a_machine_the_caller_does_not_see():
    """FY-TRN-056: someone who does not see the machine a replica would go to is not told which job it stops."""
    view = SimpleNamespace(all=False, sees=lambda mid: mid == 1, scrub=lambda t: t)
    plan = {"machines": [], "placed": [{"machine": "a", "machine_id": 1, "stops_training": ["ftjob-a"]},
                                       {"machine": "b", "machine_id": 2, "stops_training": ["ftjob-b"]}]}
    out = scheduler.plan_for(view, plan)["placed"]
    assert out[0]["stops_training"] == ["ftjob-a"] and "stops_training" not in out[1]


# ------------------------------------------------------------------ the agent
SLOW_TRAINER = r'''
import os, signal, sys, time
out = sys.argv[1]
def saved(*_):
    time.sleep(3.0)
    os.makedirs(os.path.join(sys.argv[2], "checkpoints", "checkpoint-7"))
    open(os.path.join(sys.argv[2], "checkpoints", "checkpoint-7", "trainer_state.json"), "w").write("{}")
    open(os.path.join(out, "gone"), "w").write("1")
    sys.exit(75)
signal.signal(signal.SIGTERM, saved)
open(os.path.join(out, "started"), "w").write("1")
while True:
    time.sleep(0.1)
'''

SERVER = r'''
import os, sys, time
open(sys.argv[2], "w").write(str(os.path.exists(sys.argv[1])))
while True:
    time.sleep(0.1)
'''


def _replicas(tmp_path: Path, gpu_train: list, gpu_serve: list) -> tuple[dict, dict]:
    tmp_path.mkdir(parents=True)
    (tmp_path / "slow.py").write_text(SLOW_TRAINER)
    (tmp_path / "server.py").write_text(SERVER)
    data = body(TEN)
    train = training_replica(tmp_path, data)
    train["spec"]["runtime"]["args"] = [str(tmp_path / "slow.py"), str(tmp_path), "${TRAIN_OUT}"]
    train["gpus"] = gpu_train
    serve = {"id": "s1" * 8, "generation": 1, "workload": "chat", "ordinal": 0, "kind": "service",
             "spec": {"name": "chat", "kind": "service",
                      "runtime": {"type": "process", "command": sys.executable,
                                  "args": [str(tmp_path / "server.py"), str(tmp_path / "gone"),
                                           str(tmp_path / "saw")]}},
             "gpus": gpu_serve, "model": train["model"]}
    return train, serve


def _gpu(i: int) -> dict:
    return {"key": f"nvidia:GPU-{i}", "vendor": "nvidia", "index": i, "uuid": f"GPU-{i}"}


def _swap(tmp_path: Path, gpu_train: list, gpu_serve: list) -> tuple[str, dict]:
    """Run the trainer, then a desired state without it and with the serving replica: what the server saw when it
    started ("True": the trainer was gone), and what the agent says of the trainer it removed."""
    train, serve = _replicas(tmp_path, gpu_train, gpu_serve)
    relay = FakeRelay({train["training"]["files"][0]["path"]: body(TEN)})
    sup, _ = agent(tmp_path / "a", relay)

    async def go() -> str:
        sup.set_desired({"revision": 1, "replicas": [train], "training_jobs": ["ftjob-abc123"]})
        task = asyncio.create_task(sup.run())
        try:
            await asyncio.to_thread(wait_until, lambda: (tmp_path / "started").exists(), "the trainer to start",
                                    30.0)  # timing: a CI host
            sup.set_desired({"revision": 2, "replicas": [serve], "training_jobs": ["ftjob-abc123"]})
            await asyncio.to_thread(wait_until, lambda: (tmp_path / "saw").exists(), "the server to start",
                                    30.0)  # timing: a CI host
            saw = (tmp_path / "saw").read_text(), next(e for e in sup.removed if e["id"] == train["id"])
            sup.set_desired({"revision": 3, "replicas": [], "training_jobs": []})
            await asyncio.to_thread(wait_until, lambda: serve["id"] not in sup.records, "the server to stop",
                                    30.0)  # timing: a CI host
            return saw
        finally:
            task.cancel()
            await sup.close()

    return asyncio.run(go())


def test_fy_trn_057_the_agent_starts_serving_only_after_the_trainer_is_gone(tmp_path):
    """FY-TRN-057: the server takes a training replica away and gives the machine a serving replica in its place (one
    desired state): the agent stops the trainer (it saves for three seconds) and starts the serving replica only once
    the trainer has exited, on a shared GPU and on CPU alike (the agent's stops come before its starts); its status
    for the removed trainer says it stopped and names the checkpoint it saved on the way out."""
    saw, removed = _swap(tmp_path / "gpu", [_gpu(0)], [_gpu(0)])
    assert saw == "True" and removed["state"] == "stopped" and removed["training"]["checkpoint_step"] == 7
    saw, _ = _swap(tmp_path / "cpu", [], [])
    assert saw == "True"


def test_fy_trn_063_a_job_stopped_on_a_gpu_never_resumes_on_the_cpu(people):  # noqa: F811
    """FY-TRN-063 (#592, Tony 2026-12-27: option 1): a job keeps the device kind of its first attempt. A job stopped
    on the only allowed GPU of a machine whose RAM could hold the CPU variant waits in the queue while the deployment
    holds the card, and resumes on the GPU once it is free, never on the CPU."""
    node, _ = gpu_node("gpu")
    db = new_session()
    try:
        cpu = next(a for a in db.get(Node, node).accelerators if a.vendor == "cpu")
        cpu.vram_free = cpu.vram_total   # room for the CPU variant's estimate
        db.commit()
    finally:
        db.close()
    job = a_job(people)
    tick()
    uid = running(node, job)
    assert job_row(job).estimate["device"] == "gpu"
    deploy(people.owner, "chat", **CHAT)
    rep = replica_row("chat")
    report(node, uid, state="failed", exit_code=75, final=True, training={"metrics": [], "checkpoint_step": 5})
    tick()
    tick()
    j = job_row(job)
    assert (j.status, j.workload_id) == ("queued", None)
    assert the_replica(job) is None
    assert "ran on a GPU before and waits for one" in events(job)[-1].message
    dep = people.owner.get("/api/deployments").json()["deployments"][0]["id"]
    assert people.owner.delete(f"/api/deployments/{dep}").status_code == 200
    report(node, rep.uid, state="exited", exit_code=0, final=True)
    tick()
    again = the_replica(job)
    assert again is not None and again.node_id == node and [g["index"] for g in again.gpus] == [4]
    assert job_row(job).estimate["device"] == "gpu"
    assert "resuming from step 5" in events(job)[-1].message


def test_fy_trn_116_a_stop_says_what_a_job_without_a_checkpoint_resumes_from(people):  # noqa: F811
    """FY-TRN-116 (#656): a job a deployment stops before training began (no step logged yet, no checkpoint) is said to
    start again from step 0, not to resume from a checkpoint; one stopped after its first step but before its first
    checkpoint resumes from the checkpoint the trainer saves as it stops; one with a checkpoint, from its step. The
    events' data say the same for the console (resume_from start / stop, resume_step)."""
    node, _ = gpu_node("gpu")
    job = a_job(people)
    tick()
    r = the_replica(job)
    report(node, r.uid, state="running", started_at=time.time(), training={"metrics": [], "checkpoint_step": None})
    deploy(people.owner, "chat", **CHAT)
    stop = events(job)[-1]
    assert stop.message == "Stopping: deployment chat needs gpu; the job goes back to the queue and starts again from step 0."
    assert (stop.data["resume_step"], stop.data["resume_from"]) == (None, "start")

    second, _ = gpu_node("gpu-2", cards=(5,))
    other = a_job(people)
    tick()
    r2 = the_replica(other)
    assert r2.node_id == second
    report(second, r2.uid, state="running", started_at=time.time(),
           training={"metrics": [{"step": 1, "total_steps": 9, "loss": 2.0}], "checkpoint_step": None})
    deploy(people.owner, "chat-2", **CHAT)
    stop = events(other)[-1]
    assert stop.message == ("Stopping: deployment chat-2 needs gpu-2; the job goes back to the queue and resumes from "
                            "the checkpoint it saves as it stops.")
    assert (stop.data["resume_step"], stop.data["resume_from"]) == (None, "stop")


def test_fy_trn_120_a_stop_after_a_step_names_the_checkpoint_saved_then_not_the_older_one(people):  # noqa: F811
    """FY-TRN-120 (#663): a job that has trained in this attempt and has an older checkpoint (step 4) saves another as
    it stops, at a step not known yet; its "Stopping:" event says it resumes from the checkpoint it saves as it stops,
    not from step 4 (the trainer then saved later). One that has not trained yet in this attempt still names step 4
    (FY-TRN-052)."""
    node, _ = gpu_node("gpu")
    job = a_job(people)
    tick()
    r = the_replica(job)
    report(node, r.uid, state="running", started_at=time.time(),
           training={"metrics": [{"step": 6, "total_steps": 9, "loss": 2.0}], "checkpoint_step": 4})
    deploy(people.owner, "chat", **CHAT)
    stop = events(job)[-1]
    assert stop.message == ("Stopping: deployment chat needs gpu; the job goes back to the queue and resumes from the "
                            "checkpoint it saves as it stops.")
    assert (stop.data["resume_step"], stop.data["resume_from"]) == (None, "stop")
