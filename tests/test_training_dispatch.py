"""Fine-tuning, the dispatcher and the agent's training feature (1.8.1, #41, #577; FY-TRN-030 on).

Expected values come from the requirement (issue #41's decisions and #577): a queued job runs on a machine whose agent
trains, never on an older agent; its trainer's metrics become job events, throttled; exit 0 is success, exit 75 puts
the job back in the queue with its checkpoint step, anything else fails it with the log's end; a cancelled job's
trainer is stopped; GPU time is counted in rows of the job (deployment 0). The agent fetches the dataset with its
credential, checks its SHA-256, gives the trainer ${TRAIN_IN} and ${TRAIN_OUT} and reports its progress. Every test
here runs without a GPU, torch or Docker: the trainer is a small Python program that writes what the real one does.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path

import pytest
from sqlalchemy import select

from forgeyard.config import get_settings
from forgeyard.db import GpuUsageDaily, Node, Replica, TrainingEvent, TrainingJob, Workload, new_session, utcnow
from forgeyard.machines import store
from forgeyard.machines.messages import HelloIn, InventoryIn, ReplicaStatusIn, StatusIn
from forgeyard.machines.protocol import EXIT_PREEMPTED, FEATURE_TRAINING, TRAINING_PATH
from forgeyard.training import dispatch
from forgeyard.workloads import gpu_hours, placement, state
from tests.test_training import TEN, body, new_job, people, upload  # noqa: F401  (fixture)
from tests.model_helpers import safetensors_bytes
from tests.waits import wait_until
from tests.workload_helpers import PROCESS_OK, fixture

MODELS = ("workloads", "models", "replica_keys")


@pytest.fixture(autouse=True)
def _fresh_throttle():
    dispatch._last_metrics.clear()
    yield
    dispatch._last_metrics.clear()


def training_node(name: str, *, features=MODELS + (FEATURE_TRAINING,), gpus: bool = False) -> tuple[int, str]:
    """A machine straight in the database (an A100 x8 host; `gpus` False: none of its cards allowed for Forgeyard, so
    only its CPU), as if its agent had said hello. Returns (id, credential)."""
    db = new_session()
    try:
        credential, node = store.create_node(db, name=name, hostname=name, agent_version="1.8.1", protocol=1,
                                             ip="10.0.0.9")
        data = fixture("nvidia-a100x8")
        store.apply_inventory(db, node, InventoryIn.model_validate({"accelerators": data["accelerators"],
                                                                    "collectors": data["collectors"]}))
        node.status, node.last_heartbeat_at = "online", utcnow()
        node.features = list(features)
        node.runtime_info = PROCESS_OK
        node.runtimes = ["process", "container"]
        if not gpus:
            node.gpu_allowlist = []
        db.commit()
        return node.id, credential
    finally:
        db.close()


def job_row(public_id: str) -> TrainingJob:
    db = new_session()
    try:
        return db.scalar(select(TrainingJob).where(TrainingJob.public_id == public_id))
    finally:
        db.close()


def events(public_id: str, type: str | None = None) -> list[TrainingEvent]:
    db = new_session()
    try:
        job = db.scalar(select(TrainingJob).where(TrainingJob.public_id == public_id))
        q = select(TrainingEvent).where(TrainingEvent.job_id == job.id).order_by(TrainingEvent.seq)
        rows = db.scalars(q).all()
        return [e for e in rows if type is None or e.type == type]
    finally:
        db.close()


def tick() -> set[int]:
    db = new_session()
    try:
        return dispatch.tick(db)
    finally:
        db.close()


def the_replica(public_id: str) -> Replica | None:
    db = new_session()
    try:
        job = db.scalar(select(TrainingJob).where(TrainingJob.public_id == public_id))
        if job.workload_id is None:
            return None
        r = db.scalar(select(Replica).where(Replica.workload_id == job.workload_id))
        if r is not None:
            r.workload  # noqa: B018 - loaded while the session is open
        return r
    finally:
        db.close()


def report(node_id: int, uid: str, **st) -> None:
    """The agent's status for one replica."""
    db = new_session()
    try:
        node = db.get(Node, node_id)
        state.apply_status(db, node, StatusIn.model_validate(
            {"v": 1, "type": "status", "replicas": [{"id": uid, "generation": 1, **st}]}))
        db.commit()
    finally:
        db.close()


def desired(node_id: int) -> dict:
    db = new_session()
    try:
        return state.desired_message(db, node_id, 1)
    finally:
        db.close()


def a_job(people, **extra) -> str:  # noqa: F811
    d = upload(people.opa, body(TEN)).json()["id"]
    r = new_job(people.opa, d, **extra)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def weights(rank: int = 16) -> bytes:
    """adapter_model.safetensors with one LoRA tensor of Qwen3-4B's width."""
    header = {"base_model.model.model.layers.0.self_attn.q_proj.lora_A.weight":
              {"dtype": "BF16", "shape": [rank, 2560], "data_offsets": [0, 64]}}
    return safetensors_bytes(header, bytes(64))


def send(client, cred: str, uid: str, name: str, data: bytes, **headers):
    return client.post(f"{TRAINING_PATH}/{uid}/adapter/{name}", content=data,
                       headers={"Authorization": f"Bearer {cred}", **headers})


def sent_adapter(client, cred: str, uid: str, config: dict | None = None, data: bytes | None = None) -> None:
    """What the agent sends after an exit 0 (#578): both files, each answered with its size and SHA-256."""
    from tests.test_lora_adapters import adapter_config

    for name, raw in (("adapter_config.json", json.dumps(config or adapter_config()).encode()),
                      ("adapter_model.safetensors", weights() if data is None else data)):
        r = send(client, cred, uid, name, raw)
        assert r.status_code == 200, r.text
        assert r.json() == {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


# ------------------------------------------------------------------ the server
def test_fy_trn_030_a_job_runs_only_where_the_agent_trains(people):  # noqa: F811
    """FY-TRN-030: a queued job waits, saying why, while the only machine's agent does not train (before 1.8.1); once a
    machine with a training agent is online, the job runs there: a task workload of runtime "training" placed by the
    dispatcher, with the built-in trainer's CPU image, its arguments, the base model, and the memory estimate reserved;
    the job is running with started_at, its resolved hyperparameters and an event naming the machine. The workloads'
    own placement never moves it."""
    old, _ = training_node("old", features=MODELS)
    job = a_job(people)
    assert tick() == set()
    j = job_row(job)
    assert j.status == "queued" and j.workload_id is None
    assert "no online machine has an agent that trains" in events(job)[-1].message
    assert "training_jobs" not in desired(old) and desired(old)["replicas"] == []
    new, _ = training_node("new")
    assert tick() == {new}
    j = job_row(job)
    assert (j.status, j.node_id) == ("running", new) and j.started_at is not None
    assert j.hyperparameters == {"n_epochs": 3, "batch_size": 16, "learning_rate_multiplier": 1.0, "lora_rank": 16,
                                 "lora_alpha": 32, "lora_dropout": 0.05}
    r = the_replica(job)
    assert r.workload.runtime == "training" and r.workload.kind == "task" and r.node_id == new and r.gpus == []
    rt = r.spec["runtime"]
    assert rt["type"] == "container" and rt["image"].endswith(f"forgeyard-train:{__import__('forgeyard').__version__}")
    assert rt["args"][:2] == ["--job", "${TRAIN_IN}/job.json"] and "${MODEL_PATH}" in rt["args"]
    assert r.spec["restart"] == "never" and r.spec["retries"] == 0
    assert r.vram == j.estimate["amount"] > 0 and j.estimate["variant"] == "cpu" and not r.spec["resources"]
    assert r.model["repo"] == "Qwen/Qwen3-4B"
    assert events(job)[-1].message.startswith("Started on new (trl-lora cpu")
    db = new_session()
    try:
        db.get(Replica, r.id).node_id = None   # its machine taken away
        db.commit()
        placement.place_pending(db)
        assert db.get(Replica, r.id).node_id is None   # the workloads' placement leaves it alone
    finally:
        db.close()
    tick()
    j = job_row(job)
    assert j.status == "running" and j.node_id == new and "taken away" in events(job)[-2].message


def test_fy_trn_031_the_agent_is_sent_the_job_and_fetches_its_dataset(people, client):  # noqa: F811
    """FY-TRN-031: the training agent's desired state carries, beside the replica's spec, the job, job.json (the
    resolved numbers, the base's repository, the recipe's micro-batch, length and checkpoint interval, the seed) and
    the dataset file with its SHA-256 and the path to fetch it; and the jobs whose directories the machine keeps. The
    file is served to that machine's credential only: 401 without one, 404 to another machine, 403 to a browser."""
    node, cred = training_node("trainer")
    _, other = training_node("other", features=MODELS)
    job = a_job(people)
    tick()
    r = the_replica(job)
    d = desired(node)
    sent = next(x for x in d["replicas"] if x["id"] == r.uid)
    t = sent["training"]
    j = job_row(job)
    assert t["job"] == job and t["stop_grace"] == 120
    assert t["job_json"] == {"method": "lora", "hyperparameters": {"n_epochs": 3, "batch_size": 16,
                                                                    "learning_rate": 2e-4, "lora_rank": 16,
                                                                    "lora_alpha": 32, "lora_dropout": 0.05},
                             "base_repo": "Qwen/Qwen3-4B", "micro_batch": 2, "max_length": 2048, "seed": j.seed,
                             "save_minutes": 15, "validation": False}
    stored = (get_settings().data_dir / "datasets").glob("*.jsonl")
    data = next(stored).read_bytes()
    assert t["files"] == [{"name": "train.jsonl", "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
                           "path": f"{TRAINING_PATH}/{r.uid}/train.jsonl"}]
    assert d["training_jobs"] == [job]
    path = t["files"][0]["path"]
    got = client.get(path, headers={"Authorization": f"Bearer {cred}"})
    assert got.status_code == 200 and got.content == data
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"Authorization": f"Bearer {other}"}).status_code == 404
    assert client.get(path, headers={"Authorization": f"Bearer {cred}", "Origin": "https://x"}).status_code == 403
    assert client.get(path.replace("train.jsonl", "valid.jsonl"),
                      headers={"Authorization": f"Bearer {cred}"}).status_code == 404
    d = upload(people.opa, body(TEN)).json()["id"]
    with_valid = new_job(people.opa, d, validation_file=d).json()["id"]
    tick()
    uid = the_replica(with_valid).uid
    auth = {"Authorization": f"Bearer {cred}"}
    assert client.get(f"{TRAINING_PATH}/{uid}/valid.jsonl", headers=auth).status_code == 200
    assert client.get(f"{TRAINING_PATH}/{uid}/other.jsonl", headers=auth).status_code == 404


def metrics(step: int, total: int = 30, **extra) -> dict:
    return {"step": step, "total_steps": total, "epoch": step / 10, "loss": 2.0 - step / 100, "learning_rate": 1e-4,
            "grad_norm": 0.5, "eval_loss": None, "at": 1.0, **extra}


def test_fy_trn_032_progress_becomes_throttled_events_and_exit_0_succeeds(people, client):  # noqa: F811
    """FY-TRN-032: metrics lines from the agent become `metrics` events with OpenAI's names (step, train_loss,
    valid_loss): one per 10 seconds of a job at most, plus every line with an evaluation loss, plus the last one when
    the trainer ends; the checkpoint step and the trained tokens are kept. Exit 0: the job succeeded, finished_at set,
    its workload removed and the machine told."""
    node, cred = training_node("trainer")
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    report(node, uid, state="running", training={"metrics": [metrics(1), metrics(2)], "checkpoint_step": None})
    report(node, uid, state="running", training={"metrics": [metrics(3), metrics(4, eval_loss=1.5)]})
    report(node, uid, state="running", training={"metrics": [metrics(5)]})
    got = [e.data for e in events(job, "metrics")]
    assert [m["step"] for m in got] == [2, 4]   # the newest of the first report; the evaluation, though early; not 5
    tick()
    assert job_row(job).status == "running"   # a trainer still running is left alone
    assert got[1]["valid_loss"] == 1.5 and got[0]["train_loss"] == pytest.approx(1.98)
    assert events(job, "metrics")[0].message == "Step 2/30, loss 1.9800"
    sent_adapter(client, cred, uid)
    report(node, uid, state="exited", exit_code=0, final=True,
           training={"metrics": [metrics(30)], "checkpoint_step": 30,
                     "result": {"steps": 30, "train_loss": 1.7, "trained_tokens": 1234}})
    assert [e.data["step"] for e in events(job, "metrics")] == [2, 4, 30]   # the last one, though within 10 s
    j = job_row(job)
    assert (j.checkpoint_step, j.trained_tokens) == (30, 1234)
    assert tick() == {node}
    j = job_row(job)
    assert j.status == "succeeded" and j.finished_at is not None and j.workload_id is None and j.error is None
    done = events(job)[-1]
    assert done.data["code"] == "finished" and done.data["model"] in done.message
    db = new_session()
    try:
        assert db.scalars(select(Workload).where(Workload.runtime == "training")).all() == []
    finally:
        db.close()
    assert desired(node)["training_jobs"] == []


def test_fy_trn_083_an_evaluation_line_at_the_end_of_a_report_does_not_starve_the_training_loss(people, monkeypatch):  # noqa: F811
    """FY-TRN-083 (#597): with a validation dataset the trainer writes an evaluation line (eval_loss, no loss) after the
    last training line of each epoch, so a report often ends with one. Every evaluation line is stored, the newest
    training line of each report 10 s apart is stored too, and an evaluation line does not restart the 10 s; the
    final step, both a training and an evaluation line, is stored once each."""
    clock = [1000.0]
    monkeypatch.setattr(dispatch.time, "monotonic", lambda: clock[0])
    node, _ = training_node("trainer")
    job = a_job(people)
    tick()
    uid = the_replica(job).uid

    def ev(step: int) -> dict:
        return {"step": step, "total_steps": 30, "epoch": step / 10, "eval_loss": 3.0 - step / 20, "at": 1.0}

    # A report every 6 s with five steps; ten steps an epoch, each epoch's report ending with its evaluation line. The
    # last report is the trainer's end (final), one second later.
    parts = [range(1, 6), range(6, 11), range(11, 16), range(16, 21), range(21, 26), range(26, 31)]
    for part in parts:
        clock[0] += 6 if part != parts[-1] else 1
        lines = [metrics(s) for s in part] + ([ev(part[-1])] if part[-1] % 10 == 0 else [])
        if part == parts[-1]:
            report(node, uid, state="exited", exit_code=0, final=True, training={"metrics": lines})
        else:
            report(node, uid, state="running", training={"metrics": lines})
    got = [(e.data["step"], e.data["train_loss"] is not None, e.data["valid_loss"] is not None) for e in events(job, "metrics")]
    train = [step for step, t, _ in got if t]
    valid = [step for step, _, v in got if v]
    assert valid == [10, 20, 30]      # every evaluation line, once
    assert train == [5, 15, 25, 30]   # the newest training line once 10 s passed (6 s reports: every other one), and the end


def test_fy_trn_084_events_and_estimate_parts_carry_stable_codes_for_the_console(people, client):  # noqa: F811
    """FY-TRN-084 (#581): every message event of a job carries data.code and the values in its text, and every part
    of the memory estimate a key and its numbers, so the console words them in the reader's language; the English
    message and label stay as before."""
    training_node("old", features=MODELS)
    job = a_job(people)
    tick()
    data = [e.data for e in events(job) if e.type == "message"]
    assert data[0] == {"code": "created", "method": "lora", "base": "qwen3-4b", "rows": 10}
    assert data[-1]["code"] == "no_trainer" and data[-1]["reason"].startswith("no online machine has an agent")
    node, _ = training_node("new")
    tick()
    started = events(job)[-1]
    assert started.message.startswith("Started on new (trl-lora cpu")
    assert started.data == {"code": "started", "machine": "new", "trainer": "trl-lora", "variant": "cpu", "gpus": [],
                            "resume_step": None}
    est = job_row(job).estimate
    assert [p["key"] for p in est["parts"]] == ["weights_cpu", "lora", "activations_cpu", "logits", "overhead"]
    weights = est["parts"][0]
    assert weights["label"] == "Base weights" and weights["detail"] == f"{weights['vars']['params'] / 1e9:.2f} B parameters in float32"
    act = est["parts"][2]
    assert act["detail"] == f"{act['vars']['layers']} layers x {act['vars']['rows']} rows x {act['vars']['tokens']} tokens, without checkpointing"
    assert set(est["parts"][3]["vars"]) == {"rows", "tokens", "vocab"} and est["parts"][4]["vars"] == {}
    uid = the_replica(job).uid
    report(node, uid, state="failed", exit_code=EXIT_PREEMPTED, final=True, reason="exited with code 75",
           training={"metrics": [], "checkpoint_step": 12})
    tick()
    back = [e for e in events(job) if e.data and e.data.get("code") == "requeued"][-1]
    assert back.data == {"code": "requeued", "why": "trainer_stopped", "resume_step": 12}
    assert back.message == "Back in the queue: the trainer was stopped; it resumes from step 12."
    again = the_replica(job).uid
    assert events(job)[-1].data["resume_step"] == 12
    report(node, again, state="failed", exit_code=1, final=True, reason="exited with code 1")
    tick()
    assert events(job)[-1].data == {"code": "failed", "reason": "exited with code 1"}
    other = a_job(people)
    assert client is not None
    r = people.opa.post(f"/api/training/jobs/{other}/cancel")
    assert r.status_code == 200, r.text
    assert events(other)[-1].data == {"code": "cancelled"}


def test_fy_trn_033_exit_75_requeues_with_its_checkpoint_and_a_failure_keeps_the_log(people):  # noqa: F811
    """FY-TRN-033: exit 75 (the trainer saved and stopped on SIGTERM): the job is queued again with its checkpoint step
    and runs again on the same machine, its event saying it resumes from that step; the machine keeps its directory
    meanwhile. Any other exit fails the job: error code training_failed with the agent's reason and the end of the
    log."""
    node, _ = training_node("two")
    job = a_job(people)
    tick()
    first = the_replica(job)
    training_node("one")   # first by name, but the checkpoint is on "two"
    report(node, first.uid, state="failed", exit_code=EXIT_PREEMPTED, final=True, reason="exited with code 75",
           training={"metrics": [], "checkpoint_step": 12})
    db = new_session()
    try:
        dispatch.follow(db, db.scalar(select(TrainingJob).where(TrainingJob.public_id == job)))
        db.commit()
    finally:
        db.close()
    j = job_row(job)
    assert (j.status, j.checkpoint_step, j.workload_id) == ("queued", 12, None)
    assert "it resumes from step 12" in events(job)[-1].message
    assert desired(node)["training_jobs"] == [job]
    tick()
    again = the_replica(job)
    assert again.uid != first.uid and again.node_id == node   # where its checkpoint is, of two that fit
    assert "resuming from step 12" in events(job)[-1].message
    report(node, again.uid, state="failed", exit_code=1, final=True, reason="exited with code 1",
           log_tail="loading\nTraceback (most recent call last)\nRuntimeError: CUDA out of memory\n")
    tick()
    j = job_row(job)
    assert j.status == "failed" and j.error["code"] == "training_failed"
    assert j.error["message"].startswith("exited with code 1\n") and "CUDA out of memory" in j.error["message"]
    assert events(job)[-1].level == "error"
    other = a_job(people)
    tick()
    r = the_replica(other)
    report(r.node_id, r.uid, state="failed", final=True,
           reason="could not prepare the training job: train.jsonl from the server does not match its SHA-256")
    tick()
    j = job_row(other)
    assert j.status == "failed" and "does not match its SHA-256" in j.error["message"]   # no exit code: failed


def test_fy_trn_034_cancelling_stops_the_trainer(people):  # noqa: F811
    """FY-TRN-034: a running job cancelled through the API: the next round removes its workload, so its machine's
    desired state no longer has the replica (the agent stops the trainer) and no longer keeps its directory."""
    node, _ = training_node("trainer")
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    assert [x["id"] for x in desired(node)["replicas"]] == [uid]
    assert people.opa.post(f"/api/training/jobs/{job}/cancel").status_code == 200
    before = len(events(job))
    report(node, uid, state="running", training={"metrics": [metrics(9)]})   # the trainer, still busy
    assert len(events(job)) == before and job_row(job).status == "cancelled"
    assert tick() == {node}
    assert desired(node)["replicas"] == [] and desired(node)["training_jobs"] == []
    assert job_row(job).workload_id is None
    again = a_job(people)
    tick()
    db = new_session()
    try:   # its workload removed behind the dispatcher's back
        db.delete(db.get(Workload, job_row(again).workload_id))
        db.commit()
    finally:
        db.close()
    tick()
    assert "its workload was removed" in [e.message for e in events(again)][-2]


def test_fy_trn_035_gpu_time_is_counted_per_training_job(people):  # noqa: F811
    """FY-TRN-035: a training replica on a GPU holds its card like a deployment's: the meter counts it in a row with
    deployment_id 0 and the job's id in training_job_id, and the usage summary groups it as that training job."""
    node, _ = training_node("gpu", gpus=True)
    job = a_job(people)
    tick()
    r = the_replica(job)
    assert len(r.gpus) == 1 and r.spec["resources"]["gpus"]["vram"] == job_row(job).estimate["amount"]
    assert r.spec["runtime"]["image"].endswith("-cuda")
    report(node, r.uid, state="running")
    meter = gpu_hours.Meter(clock=lambda: 1000.0)
    db = new_session()
    try:
        meter.sample(db, now=1000.0)
        meter.sample(db, now=1030.0)
        meter.write(db)
        db.commit()
        meter.committed()
        rows = db.scalars(select(GpuUsageDaily)).all()
        assert [(x.deployment_id, x.training_job_id, x.gpu_ms) for x in rows] == [(0, job_row(job).id, 30_000)]
        s = gpu_hours.summary(db, days=1, today=rows[0].day)
        assert [(g["name"], g["gpu_ms"]) for g in s["rows"]] == [(f"training job {job}", 30_000)]
    finally:
        db.close()


def test_fy_trn_036_what_the_server_reads_from_the_agent():
    """FY-TRN-036: hello's `runtime_info.training` is the feature "training"; a replica status's `training` keeps
    numbers only (a text loss, a negative step and a step that is not a number are dropped) and the newest 50
    lines."""
    hello = {"v": 1, "type": "hello", "agent_version": "1.8.1", "inventory": {"accelerators": [], "collectors": {}},
             "features": ["workloads", "models"], "runtime_info": {"training": True}}
    assert FEATURE_TRAINING in HelloIn.model_validate(hello).features
    assert FEATURE_TRAINING not in HelloIn.model_validate({**hello, "runtime_info": {}}).features
    lines = [metrics(i) for i in range(60)] + [{"step": -1}, {"step": "7"}, {"step": 61, "loss": "low"}]
    st = ReplicaStatusIn.model_validate({"id": "r", "generation": 1, "state": "running",
                                         "training": {"metrics": lines, "checkpoint_step": True,
                                                      "result": {"trained_tokens": 5, "train_loss": float("nan")}}})
    got = st.training
    assert [m["step"] for m in got["metrics"]] == list(range(13, 60)) + [61]
    assert got["metrics"][-1]["loss"] is None and got["checkpoint_step"] is None
    assert got["result"] == {"steps": None, "train_loss": None, "trained_tokens": 5}
    assert ReplicaStatusIn.model_validate({"id": "r", "generation": 1, "state": "running",
                                           "training": "x"}).training is None


# ------------------------------------------------------------------ the agent
FAKE_TRAINER = r'''
import json, os, signal, sys, time
args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
job = json.load(open(args["--job"]))
rows = open(os.path.join(args["--data"], "train.jsonl")).read().splitlines()
out = args["--out"]
os.makedirs(os.path.join(out, "checkpoints"), exist_ok=True)
mode = job["hyperparameters"]["n_epochs"]
with open(os.path.join(out, "metrics.jsonl"), "a") as fh:
    for step in (1, 2, 3):
        fh.write(json.dumps({"step": step, "total_steps": 3, "loss": 2.0 - step / 10}) + "\n")
        fh.flush()
os.makedirs(os.path.join(out, "checkpoints", "checkpoint-3"), exist_ok=True)
open(os.path.join(out, "checkpoints", "checkpoint-3", "trainer_state.json"), "w").write("{}")
if mode == 2:
    sys.exit(75)
if mode == 3:   # trains until SIGTERM, then logs the step it stopped on, saves it and exits 75 (#656)
    def stop(*_):
        with open(os.path.join(out, "metrics.jsonl"), "a") as fh:
            fh.write(json.dumps({"step": 4, "total_steps": 9, "loss": 1.5}) + "\n")
        os.makedirs(os.path.join(out, "checkpoints", "checkpoint-4"), exist_ok=True)
        open(os.path.join(out, "checkpoints", "checkpoint-4", "trainer_state.json"), "w").write("{}")
        os._exit(75)
    signal.signal(signal.SIGTERM, stop)
    open(os.path.join(out, "training"), "w").write("")
    while True:
        time.sleep(0.05)
os.makedirs(os.path.join(out, "adapter"), exist_ok=True)
if job.get("write_adapter"):
    json.dump({"peft_type": "LORA", "r": 8, "base_model_name_or_path": job["base_repo"]},
              open(os.path.join(out, "adapter", "adapter_config.json"), "w"))
    open(os.path.join(out, "adapter", "adapter_model.safetensors"), "wb").write(b"\x10" + bytes(7) + b"{}" * 8)
json.dump({"steps": 3, "train_loss": 1.8, "trained_tokens": len(rows) * 7, "model": args["--model"]},
          open(os.path.join(out, "result.json"), "w"))
'''


class FakeRelay:
    """The server's side: what `open` serves per path; what `post` stored (answering its size and SHA-256, or
    `answer`)."""

    def __init__(self, files: dict[str, bytes], answer: dict | None = None):
        self.files = files
        self.asked: list[str] = []
        self.posted: dict[str, bytes] = {}
        self.answer = answer
        self.tries = 0

    def post(self, path: str, chunks, length: int) -> dict:
        raw = b"".join(chunks)
        assert len(raw) == length
        self.tries += 1
        self.posted[path] = raw
        return self.answer or {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}

    def open(self, path: str):
        import io

        self.asked.append(path)
        buf = io.BytesIO(self.files[path])

        class Resp:
            read1 = buf.read

            def close(self):
                pass

        return Resp()


def agent(tmp_path: Path, relay: FakeRelay):
    from forgeyard.agent.models import ModelCache
    from forgeyard.agent.workloads.process import ProcessRuntime
    from forgeyard.agent.workloads.records import RecordStore
    from forgeyard.agent.workloads.supervisor import Supervisor

    models = ModelCache(tmp_path / "cache", local_dirs=[str(tmp_path.parent)])
    models.relay_client = relay
    # As the current user (no account switch: the real CPU run checks the trainer as `nobody`, FY-TRN-037's modes).
    rt = ProcessRuntime(RecordStore(tmp_path / "state"), tmp_path / "work", euid=lambda: 4242)
    return Supervisor(tmp_path / "state", {"process": rt}, models=models, tick=0.05), models


def training_replica(tmp_path: Path, data: bytes, *, epochs: int = 1, sha: str | None = None,
                     adapter: bool = True) -> dict:
    trainer = tmp_path / "trainer.py"
    trainer.write_text(FAKE_TRAINER)
    base = tmp_path / "base"
    base.mkdir(exist_ok=True)
    (base / "config.json").write_text("{}")
    return {"id": "t1" * 8, "generation": 1, "workload": "train-1-abc", "ordinal": 0, "kind": "task",
            "spec": {"name": "train-1-abc", "kind": "task", "restart": "never",
                     "runtime": {"type": "process", "command": sys.executable,
                                 "args": [str(trainer), "--job", "${TRAIN_IN}/job.json", "--model", "${MODEL_PATH}",
                                          "--data", "${TRAIN_IN}", "--out", "${TRAIN_OUT}"]}},
            "gpus": [], "model": {"kind": "local", "format": "safetensors", "file": None, "path": str(base)},
            "training": {"job": "ftjob-abc123", "stop_grace": 30,
                         "files": [{"name": "train.jsonl", "sha256": sha or hashlib.sha256(data).hexdigest(),
                                    "size": len(data), "path": f"{TRAINING_PATH}/{'t1' * 8}/train.jsonl"}],
                         "job_json": {"method": "lora", "hyperparameters": {"n_epochs": epochs}, "base_repo": "x/y",
                                      "write_adapter": adapter}}}


async def _run(sup, rep: dict, keep: list[str] | None = None) -> dict:
    msg = {"revision": 1, "replicas": [rep]}
    if keep is not None:
        msg["training_jobs"] = keep
    sup.set_desired(msg)
    task = asyncio.create_task(sup.run())
    try:
        await asyncio.to_thread(wait_until, lambda: sup.records.get(rep["id"]) is not None
                                and sup.records[rep["id"]].final, "the trainer to end", 30.0)  # timing: a CI host
        return sup._public(sup.records[rep["id"]])
    finally:
        task.cancel()
        await sup.close()


def test_fy_trn_037_the_agent_runs_a_training_replica(tmp_path):
    """FY-TRN-037: the agent fetches the dataset from the server's path, writes job.json, runs the trainer with
    ${TRAIN_IN}, ${TRAIN_OUT} and ${MODEL_PATH} filled in, and reports what it wrote: the metrics lines, the newest
    checkpoint's step and the result (each later status repeats the last line, so the server can store it). The input
    directory is the trainer's to read, its output directory to write."""
    data = body(TEN)
    relay = FakeRelay({f"{TRAINING_PATH}/{'t1' * 8}/train.jsonl": data})
    sup, models = agent(tmp_path, relay)
    out = asyncio.run(_run(sup, training_replica(tmp_path, data)))
    assert out["state"] == "exited" and out["exit_code"] == 0, out
    t = out["training"]
    assert [m["step"] for m in t["metrics"]] == [1, 2, 3] and t["checkpoint_step"] == 3
    again = sup._public(sup.records["t1" * 8])["training"]   # a later status of the ended trainer
    assert [m["step"] for m in again["metrics"]] == [3]      # still carries its last line
    assert t["result"]["trained_tokens"] == 70 and t["result"]["model"] == str(tmp_path / "base")
    jobdir = models.root / "training" / "ftjob-abc123"
    assert (jobdir / "in" / "train.jsonl").read_bytes() == data
    assert json.loads((jobdir / "in" / "job.json").read_text())["base_repo"] == "x/y"
    assert oct((jobdir / "out").stat().st_mode & 0o777) == "0o777"
    assert oct(jobdir.stat().st_mode & 0o777) == "0o711"
    assert relay.asked == [f"{TRAINING_PATH}/{'t1' * 8}/train.jsonl"]


def test_fy_trn_038_a_bad_dataset_is_refused_and_a_stopped_job_keeps_its_directory(tmp_path):
    """FY-TRN-038: a dataset whose SHA-256 is not the one named ends the replica without starting the trainer; a
    trainer that exits 75 reports its checkpoint and keeps its directory while the server keeps the job here, and a
    second attempt reuses the dataset already there (no new fetch) and reports only its own metrics lines; once the
    server no longer keeps the job, its directory goes."""
    data = body(TEN)
    relay = FakeRelay({f"{TRAINING_PATH}/{'t1' * 8}/train.jsonl": data})
    sup, models = agent(tmp_path / "a", relay)
    out = asyncio.run(_run(sup, training_replica(tmp_path, data, sha="0" * 64)))
    assert out["state"] == "failed" and "does not match its SHA-256" in out["reason"]
    assert not (models.root / "training" / "ftjob-abc123" / "in" / "train.jsonl").exists()

    relay = FakeRelay({f"{TRAINING_PATH}/{'t1' * 8}/train.jsonl": data})
    sup, models = agent(tmp_path / "b", relay)
    out = asyncio.run(_run(sup, training_replica(tmp_path, data, epochs=2), keep=["ftjob-abc123"]))
    assert out["exit_code"] == EXIT_PREEMPTED and out["training"]["checkpoint_step"] == 3
    jobdir = models.root / "training" / "ftjob-abc123"
    assert (jobdir / "out" / "checkpoints" / "checkpoint-3").is_dir()
    sup2, _ = agent(tmp_path / "b", relay)
    rep = dict(training_replica(tmp_path, data), id="t2" * 8)
    out = asyncio.run(_run(sup2, rep, keep=["ftjob-abc123"]))
    assert out["exit_code"] == 0 and [m["step"] for m in out["training"]["metrics"]] == [1, 2, 3]
    assert len(relay.asked) == 1
    sup3, _ = agent(tmp_path / "b", relay)

    async def forget() -> None:
        sup3.set_desired({"revision": 2, "replicas": [], "training_jobs": []})
        task = asyncio.create_task(sup3.run())
        try:
            await asyncio.to_thread(wait_until, lambda: not jobdir.exists(), "the job's directory to go",
                                    10.0)  # timing: a CI host
        finally:
            task.cancel()
            await sup3.close()
    asyncio.run(forget())


def test_fy_trn_039_a_container_trainer_mounts_its_directories():
    """FY-TRN-039: in a container the trainer's input is mounted read-only at /job/in and its output writable at
    /job/out, and its arguments name those paths."""
    from forgeyard.agent.workloads import plan

    values = plan.training_values("/c/training/j/in", "/c/training/j/out", container=True)
    assert plan.substitute(["--data", "${TRAIN_IN}", "--out", "${TRAIN_OUT}"], {}, values) == [
        "--data", "/job/in", "--out", "/job/out"]
    argv = plan.container_run_argv("docker", name="n", image="i:1", command=None, args=[], env_file="/e", labels={},
                                   ports=[], bind="127.0.0.1", cpu=None, memory=None, gpus=[], gpu_mode=None,
                                   render_devices=[], render_gids=[], log_max_bytes=10 * 1024**2, network="net",
                                   mounts=[("/c/training/j/in", "/job/in")], out_mount=("/c/training/j/out", "/job/out"))
    assert "type=bind,source=/c/training/j/in,target=/job/in,ro=true" in argv
    assert "type=bind,source=/c/training/j/out,target=/job/out" in argv
    assert plan.substitute(["${TRAIN_IN}"], {}, plan.training_values("/a", "/b", container=False)) == ["/a"]


def test_fy_trn_043_the_container_runtime_mounts_a_trainers_directories(tmp_path):
    """FY-TRN-043: the container runtime gives a training replica its input read-only at /job/in and its output
    directory writable at /job/out, and refuses to start it while the directories are missing."""
    from forgeyard.agent.workloads.container import StartError, training_mounts
    from forgeyard.agent.workloads.records import Record

    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    rec = Record(id="r", generation=1, workload="w", ordinal=0, kind="task", runtime="container", spec={},
                 training={"job": "ftjob-a", "in_dir": str(tmp_path / "in"), "out_dir": str(tmp_path / "out")})
    values, ro, rw = training_mounts(rec)
    assert values == {"TRAIN_IN": "/job/in", "TRAIN_OUT": "/job/out"}
    assert (ro, rw) == ((str(tmp_path / "in"), "/job/in"), (str(tmp_path / "out"), "/job/out"))
    rec.training["out_dir"] = str(tmp_path / "missing")
    with pytest.raises(StartError):
        training_mounts(rec)


def test_fy_trn_044_an_agent_fails_a_replica_whose_training_block_it_refuses(tmp_path):
    """FY-TRN-044: a desired training replica whose `training` block the agent cannot use fails at once, saying so,
    and its trainer never starts."""
    data = body(TEN)
    relay = FakeRelay({})
    sup, _ = agent(tmp_path, relay)
    rep = training_replica(tmp_path, data)
    rep["training"] = {**rep["training"], "job": "../../etc"}
    out = asyncio.run(_run(sup, rep))
    assert out["state"] == "failed" and out["reason"] == "this agent refuses the training job's description"
    assert relay.asked == [] and sup.started == 0


def test_fy_trn_041_where_a_job_cannot_run_it_waits_or_fails(people):  # noqa: F811
    """FY-TRN-041: a team's job runs only on the team's machines when the team has some; a QLoRA job finds no variant
    on a machine with only its CPU (the trainer's CPU variant does not train QLoRA) and waits, saying so, once (not
    an event per round); a CPU job waits while the machine's RAM cannot hold its estimate. A job whose base model is
    gone, or whose base lacks the sizes the estimate needs, fails instead of waiting."""
    from forgeyard.db import CatalogModel, NodeTeam, Team

    outside, _ = training_node("a-outside")
    inside, _ = training_node("b-inside")
    db = new_session()
    try:
        team = db.scalar(select(Team).where(Team.name == "ml"))
        db.add(NodeTeam(node_id=inside, team_id=team.id))
        db.commit()
    finally:
        db.close()
    d = upload(people.opa, body(TEN), team="ml").json()["id"]
    team_job = new_job(people.opa, d, team="ml").json()["id"]
    tick()
    assert job_row(team_job).node_id == inside
    q = a_job(people, method={"type": "supervised", "supervised": {"adapter": "qlora"}})
    tick()
    tick()
    waiting = [e.message for e in events(q) if e.message.startswith("Waiting")]
    assert len(waiting) == 1 and "no variant of trl-lora runs QLoRA on its hardware" in waiting[0]
    db = new_session()
    try:
        for n in db.scalars(select(Node)).all():
            next(a for a in n.accelerators if a.vendor == "cpu").vram_free = 1024**3
        db.commit()
    finally:
        db.close()
    small = a_job(people)
    tick()
    assert job_row(small).status == "queued" and "GiB of RAM" in events(small)[-1].message
    db = new_session()
    try:
        m = db.scalar(select(CatalogModel).where(CatalogModel.name == "qwen3-4b"))
        meta = m.meta
        m.meta = {**m.meta, "config": {}}   # after the job was made (#655: refused when the job is made)
        db.commit()
        for n in db.scalars(select(Node)).all():
            next(a for a in n.accelerators if a.vendor == "cpu").vram_free = 10**12
        db.commit()
    finally:
        db.close()
    tick()
    j = job_row(small)
    assert j.status == "failed" and j.error["code"] == "estimate_failed"
    db = new_session()
    try:
        db.scalar(select(CatalogModel).where(CatalogModel.name == "qwen3-4b")).meta = meta
        db.commit()
    finally:
        db.close()
    gone = a_job(people)
    db = new_session()
    try:
        db.get(TrainingJob, job_row(gone).id).base_model_id = 999_999
        db.commit()
    finally:
        db.close()
    tick()
    assert (job_row(gone).status, job_row(gone).error["code"]) == ("failed", "not_found")


def test_fy_trn_042_the_agent_refuses_a_bad_training_block_and_stops_a_trainer_with_its_grace():
    """FY-TRN-042: the agent accepts a training block only with a job id, job.json, and the training file first, each
    file with a SHA-256, a size and a path on the server's training endpoint; and it stops a trainer with the recipe's
    stop_grace (the time to save a checkpoint), other replicas with its own."""
    from forgeyard.agent.workloads import training as agent_training
    from forgeyard.agent.workloads.records import Record
    from forgeyard.agent.workloads.supervisor import Supervisor

    good = {"job": "ftjob-abc", "job_json": {"method": "lora"}, "stop_grace": 120,
            "files": [{"name": "train.jsonl", "sha256": "a" * 64, "size": 3, "path": f"{TRAINING_PATH}/r/train.jsonl"}]}
    assert agent_training.parse(good)["stop_grace"] == 120
    f = good["files"][0]
    for bad in ({**good, "job": "../x"}, {**good, "job_json": "x"}, {**good, "files": []},
                {**good, "files": [{**f, "name": "valid.jsonl"}]}, {**good, "files": [{**f, "sha256": "x"}]},
                {**good, "files": [{**f, "path": "/etc/passwd"}]}, {**good, "files": [{**f, "size": -1}]}):
        assert agent_training.parse(bad) is None, bad

    class Rt:
        stops: list = []

        def stop(self, rec, grace):
            self.stops.append(grace)

        def cleanup(self, rec):
            pass

        def tail(self, rec, n):
            return "", 0

        def remove(self, rec):
            pass

    rt = Rt()
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        sup = Supervisor(Path(d), {"process": rt}, stop_grace=10.0)
        for rid, block in (("a", {**good, "stop_grace": 120}), ("b", None)):
            rec = Record(id=rid, generation=1, workload="w", ordinal=0, kind="task", runtime="process", spec={},
                         state="running", training=block)
            sup.records[rid] = rec
            asyncio.run(sup._remove(rec))
    assert rt.stops == [120, 10.0]


# ------------------------------------------------------------------ extension hooks at placement (#582)
def team_job(people) -> str:  # noqa: F811
    d = upload(people.opa, body(TEN), team="ml").json()["id"]
    r = new_job(people.opa, d, team="ml")
    assert r.status_code == 201, r.text
    return r.json()["id"]


def team_id(name: str = "ml") -> int:
    from forgeyard.db import Team

    db = new_session()
    try:
        return db.scalar(select(Team.id).where(Team.name == name))
    finally:
        db.close()


def test_fy_trn_069_without_an_extension_a_job_is_placed_as_before(people):  # noqa: F811
    """FY-TRN-069 (rule 1: no extension, nothing changes): no placement or hold hook registered, a team's queued job
    runs on the first machine that trains, on a whole GPU, and its events say only that it was created and started."""
    from forgeyard import extensions

    reg = extensions.registry
    assert reg.placement_checks == reg.placement_filters == reg.gpu_filters == reg.training_holds == []
    a, _ = training_node("a", gpus=True)
    training_node("b", gpus=True)
    job = team_job(people)
    assert tick() == {a}
    j, r = job_row(job), the_replica(job)
    assert (j.status, j.node_id) == ("running", a) and len(r.gpus) == 1
    assert [e.message.split(":")[0].split(" (")[0] for e in events(job)] == ["Job created", "Started on a"]


def test_fy_trn_070_a_placement_check_keeps_a_job_queued_with_its_text(people):  # noqa: F811
    """FY-TRN-070: the training dispatcher asks every placement check about a queued job with a training context
    (kind "training", the job, its team, the device of the variant tried, one whole card or none, the estimate, one
    replica, no deployment) and Ask(adding=1); a refusal keeps the job queued, with the check's text as its event once
    (not again each round, nor once per machine); a check that raises allows; once no check refuses, the job runs."""
    from forgeyard import extensions

    training_node("cpu-one")
    training_node("cpu-two")
    job = team_job(people)
    asked = []
    verdict = {"now": ("gpu_hours_exhausted", "Team ml has used its 10 GPU hours for 2026-12.")}

    def check(db, ctx, ask):
        asked.append((ctx.kind, ctx.job.public_id, ctx.team_id, ctx.device, ctx.gpus, ctx.share, ctx.amount,
                      ctx.replicas, ctx.machine_id, ctx.deployment, ask.adding, ask.replacing))
        return verdict["now"]

    extensions.registry.placement_check(lambda db, ctx, ask: 1 / 0)
    extensions.registry.placement_check(check)
    assert tick() == set() and tick() == set()
    j = job_row(job)
    assert j.status == "queued" and j.workload_id is None
    said = [e.message for e in events(job)]
    assert said[-1] == "Waiting for a machine: Team ml has used its 10 GPU hours for 2026-12."
    assert said.count(said[-1]) == 1
    kind, pid, team, device, gpus, share, amount, replicas, machine, dep, adding, replacing = asked[0]
    assert (kind, pid, team, device, gpus, share, replicas, machine, dep, adding, replacing) == \
        ("training", job, team_id(), "cpu", 0, "exclusive", 1, None, None, 1, False)
    assert amount > 0
    verdict["now"] = None
    assert tick() != set()
    assert job_row(job).status == "running" and the_replica(job).vram == amount


def test_fy_trn_071_a_placement_filter_keeps_a_job_off_machines(people):  # noqa: F811
    """FY-TRN-071: a machine filter gets the job's training context and its candidate machines; the job runs only on a
    machine it keeps, and waits saying "not one of the machines this job may use" for each one left out when none is
    kept. A filter that raises keeps every machine."""
    from forgeyard import extensions

    a, _ = training_node("a")
    b, _ = training_node("b")
    job = team_job(people)
    seen = []
    keep = {"ids": set()}

    def only(db, ctx, nodes):
        seen.append((ctx.kind, ctx.team_id, sorted(n.name for n in nodes)))
        return [n for n in nodes if n.id in keep["ids"]]

    extensions.registry.placement_filter(lambda db, ctx, nodes: 1 / 0)
    extensions.registry.placement_filter(only)
    tick()
    assert job_row(job).status == "queued"
    assert events(job)[-1].message == ("Waiting for a machine: a: not one of the machines this job may use; "
                                       "b: not one of the machines this job may use")
    assert seen[0] == ("training", team_id(), ["a", "b"])
    keep["ids"] = {b}
    assert tick() == {b} and job_row(job).node_id == b


def test_fy_trn_072_a_gpu_filter_gives_a_job_only_the_cards_left(people):  # noqa: F811
    """FY-TRN-072: on a GPU variant the job's machine's cards go through every GPU filter with the training context:
    the job gets only a card the filters kept, and waits on their room rather than take another; a machine left with
    none says the filter's reason, or "none of the GPUs it may use here"."""
    from forgeyard import extensions

    node, _ = training_node("gpu", gpus=True)
    job = team_job(people)
    db = new_session()
    try:   # it ran on a GPU before (#592): it never falls back to the CPU variant, so the filter alone decides
        db.scalar(select(TrainingJob).where(TrainingJob.public_id == job)).estimate = {"device": "gpu"}
        db.commit()
    finally:
        db.close()
    answer = {"now": lambda cards: ([], "its GPUs here are reserved for another team")}
    devices = []

    def gf(db, ctx, n, cards):
        devices.append((ctx.kind, ctx.device, ctx.gpus))
        return answer["now"](cards)

    extensions.registry.gpu_filter(gf)
    tick()
    assert job_row(job).status == "queued"
    assert "gpu (cuda): its GPUs here are reserved for another team" in events(job)[-1].message
    answer["now"] = lambda cards: []
    tick()
    assert "gpu (cuda): none of the GPUs it may use here" in events(job)[-1].message
    # Only #4 has room for the job (the A100 machine's other cards are mostly in use): kept #5 alone, it waits on #5's
    # room rather than taking #4; kept #4 and #5, it gets #4.
    answer["now"] = lambda cards: [c for c in cards if c.index == 5]
    assert tick() == set()
    assert "gpu (cuda): GPU #5 has " in events(job)[-1].message and job_row(job).status == "queued"
    answer["now"] = lambda cards: [c for c in cards if c.index in (4, 5)]
    assert tick() == {node}
    assert [g["index"] for g in the_replica(job).gpus] == [4] and ("training", "gpu", 1) in devices


def test_fy_trn_073_a_held_job_says_why_and_runs_once_released(people):  # noqa: F811
    """FY-TRN-073: a queued job a training_hold hook holds is not placed, and its event says "Held: " and the hook's
    reason once while the hold lasts; the next round after the hook stops holding it, it runs."""
    from forgeyard import extensions

    node, _ = training_node("a")
    job = team_job(people)
    hold = {"why": "team ml trains 22:00-06:00 UTC"}
    extensions.registry.training_hold(lambda db, j, now: hold["why"])
    assert tick() == set() and tick() == set()
    j = job_row(job)
    assert j.status == "queued" and j.workload_id is None
    said = [e.message for e in events(job)]
    assert said[-1] == "Held: team ml trains 22:00-06:00 UTC" and said.count(said[-1]) == 1
    assert events(job)[-1].data == {"code": "held", "reason": "team ml trains 22:00-06:00 UTC"}   # worded by the console
    hold["why"] = None
    assert tick() == {node} and job_row(job).status == "running"


def test_fy_trn_085_token_accuracy_and_tokens_are_stored_with_each_metrics_line(people):  # noqa: F811
    """FY-TRN-085 (#604): the trainer's token accuracy (training and evaluation) and its token count reach the stored
    metrics event as token_accuracy, valid_token_accuracy and tokens; a value that is not a finite number is dropped
    (None); an older agent's line without them stores None, so the console shows no line rather than zero."""
    node, _ = training_node("trainer")
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    report(node, uid, state="running", training={"metrics": [
        metrics(4, eval_loss=1.5, mean_token_accuracy=0.61, eval_mean_token_accuracy=0.55, num_tokens=4096)]})
    report(node, uid, state="running", training={"metrics": [metrics(9, eval_loss=1.4, mean_token_accuracy="0.7", num_tokens=float("nan"))]})
    report(node, uid, state="exited", exit_code=1, final=True, training={"metrics": [metrics(12)]})
    got = {e.data["step"]: e.data for e in events(job, "metrics")}
    assert (got[4]["token_accuracy"], got[4]["valid_token_accuracy"], got[4]["tokens"]) == (0.61, 0.55, 4096)
    assert (got[9]["token_accuracy"], got[9]["tokens"]) == (None, None)
    assert (got[12]["token_accuracy"], got[12]["valid_token_accuracy"], got[12]["tokens"]) == (None, None, None)


# ------------------------------------------------------------------ #655, #656
def test_fy_trn_112_the_stop_step_is_stored_and_the_last_step_once(people, monkeypatch):  # noqa: F811
    """FY-TRN-112 (#656): a trainer stopped and removed (the window's end, a deployment) reports the line of the step it
    stopped on with the removed replica (state stopped); that line is stored, though within 10 s of the one before.
    An ended trainer's last line, which the agent repeats in each later status, is stored once, as is an evaluation
    line repeated that way; a resumed attempt's own lines (the same step numbers again, other values) are stored."""
    clock = [1000.0]
    monkeypatch.setattr(dispatch.time, "monotonic", lambda: clock[0])
    node, _ = training_node("trainer")
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    report(node, uid, state="running", training={"metrics": [metrics(11, 39)], "checkpoint_step": 10})
    clock[0] += 3
    report(node, uid, state="stopped", training={"metrics": [metrics(12, 39)], "checkpoint_step": 12})
    assert [e.data["step"] for e in events(job, "metrics")] == [11, 12]
    assert job_row(job).checkpoint_step == 12
    db = new_session()
    try:   # back in the queue; the next attempt resumes from step 12 and runs to its end
        dispatch.follow(db, db.scalar(select(TrainingJob).where(TrainingJob.public_id == job)))
        db.commit()
    finally:
        db.close()
    tick()
    again = the_replica(job).uid
    clock[0] += 20
    report(node, again, state="running", training={"metrics": [metrics(12, 39, loss=1.5), metrics(13, 39)]})
    clock[0] += 20
    end = {"step": 39, "total_steps": 39, "epoch": 3.0, "eval_loss": 1.2, "at": 2.0}
    report(node, again, state="running", training={"metrics": [metrics(39, 39), end]})
    clock[0] += 1
    report(node, again, state="exited", exit_code=0, final=True,
           training={"metrics": [end], "checkpoint_step": 39, "result": {"steps": 39}})
    report(node, again, state="exited", exit_code=0, final=True,
           training={"metrics": [end], "checkpoint_step": 39, "result": {"steps": 39}})
    got = [(e.data["step"], e.data["train_loss"], e.data["valid_loss"]) for e in events(job, "metrics")]
    assert got == [(11, pytest.approx(1.89), None), (12, pytest.approx(1.88), None), (13, pytest.approx(1.87), None),
                   (39, pytest.approx(1.61), None), (39, None, 1.2)]
    report_two = {"metrics": [metrics(39, 39)], "checkpoint_step": 39}   # a training line repeated: also once
    other = a_job(people)
    tick()
    o = the_replica(other).uid
    report(node, o, state="running", training=report_two)
    report(node, o, state="exited", exit_code=0, final=True, training=report_two)
    assert [e.data["step"] for e in events(other, "metrics")] == [39]


def test_fy_trn_113_a_job_on_an_entry_added_before_172_runs(people):  # noqa: F811
    """FY-TRN-113 (#655): a job on a chat model whose catalog entry was made before 1.7.2 (no intermediate_size) is
    accepted and placed with its estimate, not failed with estimate_failed; a base whose metadata lost a size after
    the job was made still fails at placement, its error naming the field."""
    from forgeyard.db import CatalogModel
    from tests.test_training_trainer import QWEN06_BEFORE_172

    db = new_session()
    try:
        db.scalar(select(CatalogModel).where(CatalogModel.name == "qwen3-4b")).meta = QWEN06_BEFORE_172
        db.commit()
    finally:
        db.close()
    training_node("trainer")
    job = a_job(people)
    tick()
    j = job_row(job)
    assert j.status == "running" and j.error is None
    assert next(p for p in j.estimate["parts"] if p["key"] == "lora")["vars"]["params"] == 12_523_840
    later = a_job(people)
    db = new_session()
    try:
        m = db.scalar(select(CatalogModel).where(CatalogModel.name == "qwen3-4b"))
        m.meta = {**QWEN06_BEFORE_172, "config": {k: v for k, v in QWEN06_BEFORE_172["config"].items() if k != "vocab"}}
        db.commit()
    finally:
        db.close()
    tick()
    j = job_row(later)
    assert j.status == "failed" and j.error["code"] == "estimate_failed"
    assert j.error["message"] == "the model's config.json has no vocab_size, which the training estimate needs"


def test_fy_trn_114_the_first_start_wait_is_a_job_event(people):  # noqa: F811
    """FY-TRN-114 (#656): while its replica fetches the base model and pulls the trainer image before the first step,
    the job's events say so (machine, size when known), one event a phase however often the progress moves; the image's
    size, known only part way through the pull, makes no second event."""
    node, _ = training_node("trainer")
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    size = 4 * 1024**3
    for done in (0, 1024**3, 3 * 1024**3):
        report(node, uid, state="pending", reason="downloading the model",
               download={"phase": "model", "done": done, "total": size})
        tick()
    report(node, uid, state="pending", reason="pulling the image", download={"phase": "image", "done": 5, "total": 0})
    tick()
    report(node, uid, state="pending", reason="pulling the image",
           download={"phase": "image", "done": 10, "total": 3 * 1024**3})
    tick()
    report(node, uid, state="running", training={"metrics": [metrics(1)]})
    tick()
    said = [e for e in events(job) if e.type == "message" and (e.data or {}).get("code") == "preparing"]
    assert [e.message for e in said] == ["Downloading the base model on trainer (4.0 GiB) before the first step.",
                                         "Pulling the trainer image on trainer before the first step."]
    assert said[0].data == {"code": "preparing", "phase": "model", "machine": "trainer", "bytes": size}
    assert said[1].data["bytes"] is None


def test_fy_trn_115_a_trainer_stopped_by_the_server_reports_the_step_it_stopped_on(tmp_path):
    """FY-TRN-115 (#656): a trainer whose replica the server stops (the training window's end, a deployment) logs the
    step it stops on and saves it while stopping; the removed replica's status carries that line with the checkpoint's
    step, so the server can store it."""
    data = body(TEN)
    relay = FakeRelay({f"{TRAINING_PATH}/{'t1' * 8}/train.jsonl": data})
    sup, models = agent(tmp_path, relay)
    rep = training_replica(tmp_path, data, epochs=3)
    out = models.root / "training" / "ftjob-abc123" / "out"

    async def go() -> list[dict]:
        sup.set_desired({"revision": 1, "replicas": [rep], "training_jobs": ["ftjob-abc123"]})
        task = asyncio.create_task(sup.run())
        try:
            await asyncio.to_thread(wait_until, lambda: (out / "training").exists()
                                    and (sup.train_last.get(rep["id"]) or {}).get("step") == 3,
                                    "the trainer to log step 3", 30.0)  # timing: a CI host
            sup.take_report()   # the lines so far went to the server
            sup.set_desired({"revision": 2, "replicas": [], "training_jobs": ["ftjob-abc123"]})
            await asyncio.to_thread(wait_until, lambda: rep["id"] not in sup.records, "the replica to go",
                                    30.0)  # timing: a CI host
            return sup.take_report()["replicas"]
        finally:
            task.cancel()
            await sup.close()

    entries = asyncio.run(go())
    gone = next(e for e in entries if e["id"] == rep["id"])
    assert gone["state"] == "stopped"
    assert [m["step"] for m in gone["training"]["metrics"]] == [4] and gone["training"]["checkpoint_step"] == 4


def _add_between(public_id: str, message: str, **kw) -> None:
    """An event of another kind stored for the job, as a system sample or a "Stopping: ..." message is."""
    from forgeyard.training import jobs as tj

    db = new_session()
    try:
        tj.add_event(db, db.scalar(select(TrainingJob).where(TrainingJob.public_id == public_id)), message, **kw)
        db.commit()
    finally:
        db.close()


def test_fy_trn_118_a_download_is_one_event_per_attempt_whatever_comes_between(people):  # noqa: F811
    """FY-TRN-118 (#663): the job's system samples (every 15-20 s) and its other messages come between two progress
    reports of the same download; the job still says once per attempt that it downloads the base model. A second
    attempt (the trainer stopped and the job placed again) says it again, once; the first attempt, stopped before a
    step, adds no training time."""
    node, _ = training_node("trainer")
    job = a_job(people)
    tick()

    def downloading(uid: str, done: int) -> None:
        report(node, uid, state="pending", reason="downloading the model",
               download={"phase": "model", "done": done, "total": 2 * 1024**3})
        tick()

    uid = the_replica(job).uid
    for done in (0, 1024, 2048):
        downloading(uid, done)
        _add_between(job, "sample", type="system", data={"device": "cpu", "cpu_utilization": 3.0})
    _add_between(job, "Stopping: the training window closed …", level="warn", data={"code": "stopping"})
    downloading(uid, 4096)
    report(node, uid, state="failed", exit_code=EXIT_PREEMPTED, final=True, reason="exited with code 75",
           training={"metrics": [], "checkpoint_step": None})
    tick()   # back in the queue, then placed again
    assert job_row(job).status == "running"
    uid = the_replica(job).uid
    for done in (0, 1024):
        downloading(uid, done)
        _add_between(job, "sample", type="system", data={"device": "cpu", "cpu_utilization": 3.0})
    codes = [(e.data or {}).get("code") for e in events(job, "message")]
    said = [c for c in codes if c in ("started", "preparing")]
    assert said == ["started", "preparing", "started", "preparing"], codes
    # the first attempt never reached a step: it adds nothing to the training time, the second one's first step starts it
    report(node, uid, state="running", training={"metrics": [metrics(1)]})
    tick()
    from datetime import timedelta

    db = new_session()
    try:   # the first attempt: 6 minutes ago, back in the queue 5 minutes ago
        row = db.scalar(select(TrainingJob).where(TrainingJob.public_id == job))
        first = db.scalars(select(TrainingEvent).where(TrainingEvent.job_id == row.id, TrainingEvent.type == "message")
                           .order_by(TrainingEvent.seq)).all()
        next(e for e in first if (e.data or {}).get("code") == "started").at = utcnow() - timedelta(minutes=6)
        next(e for e in first if (e.data or {}).get("code") == "requeued").at = utcnow() - timedelta(minutes=5)
        db.commit()
    finally:
        db.close()
    ran = people.opa.get(f"/api/training/jobs/{job}").json()["run_seconds"]
    # timing: the request runs within seconds of the step; 10 s covers a slow runner
    assert 0 <= ran <= 10


def test_fy_trn_119_training_time_starts_at_the_first_step(people):  # noqa: F811
    """FY-TRN-119 (#663): `run_seconds` counts from an attempt's first step, not from its start: the minutes spent
    downloading the base model are not training. Started but no step yet: 0. An attempt that started 10 minutes before
    its first step and failed 90 s after it answers 90, on its page and in the list."""
    from datetime import timedelta

    node, _ = training_node("trainer")
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    report(node, uid, state="pending", reason="downloading the model",
           download={"phase": "model", "done": 1, "total": 1024**3})
    tick()

    def at(code_or_type: str, when) -> None:
        db = new_session()
        try:
            row = db.scalar(select(TrainingJob).where(TrainingJob.public_id == job))
            evs = db.scalars(select(TrainingEvent).where(TrainingEvent.job_id == row.id)
                             .order_by(TrainingEvent.seq)).all()
            ev = next(e for e in evs if e.type == code_or_type or (e.data or {}).get("code") == code_or_type)
            ev.at = when
            db.commit()
        finally:
            db.close()

    begin = utcnow() - timedelta(minutes=20)
    at("started", begin)
    assert people.opa.get(f"/api/training/jobs/{job}").json()["run_seconds"] == 0
    report(node, uid, state="running", training={"metrics": [metrics(1)]})
    tick()
    report(node, uid, state="failed", exit_code=1, final=True, reason="exited with code 1",
           training={"metrics": [], "checkpoint_step": None})
    tick()
    assert job_row(job).status == "failed"
    at("metrics", begin + timedelta(minutes=10))
    at("failed", begin + timedelta(minutes=10, seconds=90))
    assert people.opa.get(f"/api/training/jobs/{job}").json()["run_seconds"] == 90
    listed = next(x for x in people.opa.get("/api/training/jobs").json()["data"] if x["id"] == job)
    assert listed["run_seconds"] == 90
