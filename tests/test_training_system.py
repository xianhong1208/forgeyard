"""A training job's system samples (1.8.1, #603; FY-TRN-086 on).

Expected values come from the decisions on issue #603: the server records, from the heartbeats it already gets, one
`system` sample per running training job every 15 seconds at most: the cards the job's replica holds (used, total,
utilisation) and the replica's own GPU memory, or null with why (an agent before 1.7.2 sends none, its cards are
still sampled); a CPU job, the machine's CPU utilisation. The samples are never part of the OpenAI-shaped events
list; `GET /api/training/jobs/{id}/system` answers them with the job's visibility (404 otherwise), at most 2000,
evenly thinned. No agent change: every sample here comes through the server's real heartbeat handler.
"""

from __future__ import annotations

from sqlalchemy import select

from forgeyard.db import Node, TrainingEvent, TrainingJob, new_session, utcnow
from forgeyard.machines import agent_api
from forgeyard.machines.messages import HeartbeatIn
from forgeyard.training import system
from tests.test_training import people  # noqa: F401  (fixture)
from tests.test_training_dispatch import a_job, events, report, the_replica, tick, training_node

GiB = 1024**3


def heartbeat(node_id: int, metrics: list[dict], replicas: list[dict] | None = None) -> None:
    """A heartbeat through the server's own handler (machines/agent_api.py), committed as the agent's stream does."""
    msg = {"v": 1, "type": "heartbeat", "metrics": metrics}
    if replicas is not None:
        msg["replicas"] = replicas
    assert agent_api._db_call(agent_api._heartbeat, node_id, HeartbeatIn.model_validate(msg), "10.0.0.9")


def at(monkeypatch, seconds: float) -> None:
    monkeypatch.setattr(system, "_clock", lambda: seconds)


def running_gpu_job(people) -> tuple[int, str, str, str]:  # noqa: F811
    """A job running on one card of a GPU machine: (machine id, job id, replica uid, card key)."""
    node, _ = training_node("gpu", gpus=True)
    job = a_job(people)
    tick()
    r = the_replica(job)
    report(node, r.uid, state="running")
    return node, job, r.uid, r.gpus[0]["key"]


def test_fy_trn_086_a_heartbeat_records_the_jobs_cards_and_its_own_memory(people, monkeypatch):  # noqa: F811
    """FY-TRN-086: a heartbeat from the machine of a running GPU job writes one `system` event: the job's card as the
    heartbeat reported it (used, total, utilisation) and the bytes the replica's own processes hold. A heartbeat from
    another machine writes nothing for it."""
    node, job, uid, key = running_gpu_job(people)
    other, _ = training_node("other", gpus=True)
    at(monkeypatch, 1000.0)
    heartbeat(other, [])
    assert events(job, "system") == []
    heartbeat(node, [{"key": key, "vram_used": 30 * GiB, "vram_free": 50 * GiB, "utilization": 87}],
              [{"id": uid, "used": 21 * GiB, "peak": 22 * GiB, "gpus": [{"key": key, "used": 21 * GiB}]}])
    got = events(job, "system")
    assert len(got) == 1
    assert got[0].data == {"device": "gpu", "replica_memory": 21 * GiB,
                           "gpus": [{"key": key, "index": got[0].data["gpus"][0]["index"], "used": 30 * GiB,
                                     "total": 85899345920, "utilization": 87}]}


def test_fy_trn_087_at_most_one_sample_per_15_seconds(people, monkeypatch):  # noqa: F811
    """FY-TRN-087: heartbeats every 5 s write a sample at 0, 15 and 30 s: never two within 15 s of one job."""
    node, job, uid, key = running_gpu_job(people)
    for t in (1000, 1005, 1010, 1014.9, 1015, 1020, 1029, 1030):
        at(monkeypatch, t)
        heartbeat(node, [{"key": key, "vram_used": int(t) * 1000, "utilization": 50}])
    assert [e.data["gpus"][0]["used"] for e in events(job, "system")] == [1_000_000, 1_015_000, 1_030_000]


def test_fy_trn_088_an_older_agent_still_gets_card_samples(people, monkeypatch):  # noqa: F811
    """FY-TRN-088: an agent before 1.7.2 sends no per-replica memory: the sample still has the card, and the job's
    own memory is null with the code `not_reported` (never the card's used memory, never 0). A 1.7.2 agent that cannot
    measure it says why (its own code)."""
    node, job, uid, key = running_gpu_job(people)
    at(monkeypatch, 1000.0)
    heartbeat(node, [{"key": key, "vram_used": 12 * GiB, "utilization": 40}])
    first = events(job, "system")[0].data
    assert first["gpus"][0]["used"] == 12 * GiB and first["gpus"][0]["utilization"] == 40
    assert first["replica_memory"] is None and first["replica_memory_code"] == "not_reported"
    at(monkeypatch, 1015.0)
    heartbeat(node, [{"key": key, "vram_used": 12 * GiB}], [{"id": uid, "code": "pid_namespace", "reason": "x"}])
    second = events(job, "system")[1].data
    assert second["replica_memory"] is None and second["replica_memory_code"] == "pid_namespace"


def test_fy_trn_089_a_cpu_job_records_the_machines_cpu_utilisation(people, monkeypatch):  # noqa: F811
    """FY-TRN-089: a job on the CPU variant: the sample is the machine's CPU utilisation from its heartbeat, no GPU
    and no memory (agents report no per-process RAM)."""
    node, _ = training_node("cpu-only")
    job = a_job(people)
    tick()
    r = the_replica(job)
    assert r.gpus == []
    report(node, r.uid, state="running")
    at(monkeypatch, 1000.0)
    heartbeat(node, [{"key": "cpu:0", "utilization": 63}])
    assert [e.data for e in events(job, "system")] == [{"device": "cpu", "cpu_utilization": 63}]


def test_fy_trn_090_the_events_list_never_holds_samples_and_the_system_endpoint_does(people, monkeypatch):  # noqa: F811
    """FY-TRN-090: the OpenAI-shaped events list answers only `message` and `metrics` events, its pages counted
    without the samples; GET …/system answers the samples, oldest first, each with its time (Unix seconds)."""
    node, job, uid, key = running_gpu_job(people)
    for i, t in enumerate((1000, 1015, 1030)):
        at(monkeypatch, t)
        heartbeat(node, [{"key": key, "vram_used": (i + 1) * GiB, "utilization": 10 * i}])
    c = people.opa
    listed = c.get(f"/api/training/jobs/{job}/events", params={"limit": 100}).json()
    assert listed["data"] and {e["type"] for e in listed["data"]} <= {"message", "metrics"}
    message_events = [e for e in events(job) if e.type != "system"]
    assert len(listed["data"]) == len(message_events)
    page = c.get(f"/api/training/jobs/{job}/events", params={"limit": len(message_events)}).json()
    assert page["has_more"] is False   # the samples are not "more"
    got = c.get(f"/api/training/jobs/{job}/system").json()
    assert got["object"] == "list" and got["total"] == 3 and got["thinned"] is False
    assert [s["gpus"][0]["used"] for s in got["data"]] == [GiB, 2 * GiB, 3 * GiB]
    now = utcnow().timestamp()
    assert all(now - 60 < s["at"] <= now + 1 for s in got["data"])   # timing: written moments ago, 60 s of slack
    assert [s["at"] for s in got["data"]] == sorted(s["at"] for s in got["data"])


def test_fy_trn_091_samples_are_seen_only_by_who_sees_the_job(people, monkeypatch):  # noqa: F811
    """FY-TRN-091: the samples of a team's job are read by its operators and admins; anyone else gets 404
    job_not_found, as for the job itself."""
    p = people
    node, job, uid, key = running_gpu_job(p)   # opa's own job
    at(monkeypatch, 1000.0)
    heartbeat(node, [{"key": key, "vram_used": GiB}])
    for who in (p.opa, p.owner):
        assert who.get(f"/api/training/jobs/{job}/system").json()["total"] == 1
    for who in (p.opb, p.ola, p.max, p.uwe):
        r = who.get(f"/api/training/jobs/{job}/system")
        assert r.status_code == 404 and r.json()["detail"]["code"] == "job_not_found"
    assert p.opa.get("/api/training/jobs/ftjob-nope/system").status_code == 404


def test_fy_trn_092_a_long_job_answers_at_most_2000_evenly_thinned_samples(people):  # noqa: F811
    """FY-TRN-092: every sample is kept in the table; a job with 4,999 of them answers 2,000, the first and the last
    among them, spread evenly (consecutive answers 2 or 3 samples apart), `total` 4,999 and `thinned` true."""
    job = a_job(people)
    db = new_session()
    try:
        j = db.scalar(select(TrainingJob).where(TrainingJob.public_id == job))
        start = utcnow()
        db.add_all([TrainingEvent(job_id=j.id, seq=100 + i, at=start, level="info", type="system", message="s",
                                  data={"device": "cpu", "cpu_utilization": i}) for i in range(4999)])
        db.commit()
    finally:
        db.close()
    got = people.opa.get(f"/api/training/jobs/{job}/system").json()
    assert got["total"] == 4999 and got["thinned"] is True and len(got["data"]) == 2000
    n = [s["cpu_utilization"] for s in got["data"]]
    assert n[0] == 0 and n[-1] == 4998
    assert {b - a for a, b in zip(n, n[1:])} <= {2, 3}
    db = new_session()
    try:
        assert db.query(TrainingEvent).filter(TrainingEvent.type == "system").count() == 4999
    finally:
        db.close()


def test_fy_trn_093_a_job_whose_trainer_ended_gets_no_more_samples(people, monkeypatch):  # noqa: F811
    """FY-TRN-093: once the job's replica has ended (the trainer exited; the dispatcher has not finished the job yet),
    heartbeats from its machine write no sample, though the heartbeat itself is applied."""
    node, job, uid, key = running_gpu_job(people)
    report(node, uid, state="exited", exit_code=1, final=True)
    db = new_session()
    try:
        assert db.scalar(select(TrainingJob.status).where(TrainingJob.public_id == job)) == "running"
    finally:
        db.close()
    at(monkeypatch, 1000.0)
    heartbeat(node, [{"key": key, "vram_used": GiB}])
    assert events(job, "system") == []
    db = new_session()
    try:
        assert db.get(Node, node).last_heartbeat_at is not None and db.get(Node, node).status == "online"
    finally:
        db.close()
