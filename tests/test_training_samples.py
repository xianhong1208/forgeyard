"""Sample answers of a training job (1.8.2, #605; FY-SAMP-001 on).

Expected values come from the decisions on issue #605 (Tony, 2026-12-28): community; a `samples` type in
training_events read from `GET /api/training/jobs/{id}/samples` and never in the events list; defaults on for GPU jobs
and off for CPU jobs, 5 prompts, 256 new tokens, the base plus 4 points; `samples.prompts` (at most 5) on
`POST /api/training/jobs`; limits 1-20 prompts, 16-1024 tokens, 1-10 points; whoever sees the job sees them; deleted
with the job; in backups. The transport limits are machines/protocol.py's (MAX_SAMPLE_*): the server cuts what is
too long and drops a line that is too big. Older agents send no `samples` and keep working.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest
from sqlalchemy import delete, select

from forgeyard.config import get_settings
from forgeyard.db import TrainingEvent, TrainingJob, new_session
from forgeyard.machines.messages import ReplicaStatusIn
from forgeyard.machines.protocol import MAX_SAMPLE_LINES, MAX_SAMPLE_PROMPTS, MAX_SAMPLE_TEXT, MAX_SAMPLES_LINE, TRAINING_PATH
from tests.test_training import TEN, body, new_job, people, upload  # noqa: F401  (fixture)
from tests.test_training_dispatch import (FakeRelay, _run, a_job, agent, desired, events, metrics, report, the_replica,
                                          tick, training_node, training_replica)
from tests.test_training_dispatch import _fresh_throttle  # noqa: F401  (autouse: a fresh metrics throttle per test)


def prompts_line(n: int = 2) -> dict:
    return {"kind": "prompts", "max_tokens": 256, "total_steps": 12, "points": [3, 6, 9, 12], "quantized": None,
            "prompts": [{"i": i, "messages": [{"role": "user", "content": f"question {i}"}], "reference": f"answer {i}",
                         "source": "valid", "cut": False} for i in range(n)]}


def round_line(step: int, label: str = "step", n: int = 2, text: str = "hello") -> dict:
    return {"kind": "round", "label": label, "step": step, "total_steps": 12, "seconds": 1.5,
            "answers": [{"i": i, "text": f"{text} {i}", "tokens": 3, "stop": "eos", "cut": False} for i in range(n)]}


def job_json_of(node: int, public_id: str) -> dict:
    uid = the_replica(public_id).uid
    return next(r for r in desired(node)["replicas"] if r["id"] == uid)["training"]["job_json"]


def parsed(training: dict) -> dict:
    return ReplicaStatusIn.model_validate({"id": "r", "generation": 1, "state": "running", "training": training}).training


# ------------------------------------------------------------------ settings
def test_fy_samp_001_a_new_job_has_the_default_settings_until_it_starts(people):  # noqa: F811
    """FY-SAMP-001: a job made without `samples` has the defaults: 5 prompts, 256 new tokens, 4 points, own prompts
    none, `enabled` left to the device, so `on` is null until the job starts; no prompts and no rounds yet."""
    job = a_job(people)
    got = people.opa.get(f"/api/training/jobs/{job}/samples").json()
    assert got["settings"] == {"enabled": None, "count": 5, "max_tokens": 256, "points": 4, "prompts": []}
    assert got["on"] is None and got["prompts"] is None and got["rounds"] == []
    assert got["method"] == "lora"


@pytest.mark.parametrize("given, param", [
    ({"count": 0}, "samples.count"), ({"count": 21}, "samples.count"), ({"count": 2.5}, "samples.count"),
    ({"max_tokens": 15}, "samples.max_tokens"), ({"max_tokens": 1025}, "samples.max_tokens"),
    ({"points": 0}, "samples.points"), ({"points": 11}, "samples.points"), ({"points": True}, "samples.points"),
    ({"prompts": ["a"] * 6}, "samples.prompts"), ({"prompts": ["x" * 1001]}, "samples.prompts"),
    ({"prompts": ["  "]}, "samples.prompts"), ({"prompts": [3]}, "samples.prompts"),
    ({"enabled": "yes"}, "samples.enabled"), ({"temperature": 0.7}, "samples.temperature"),
])
def test_fy_samp_002_settings_outside_the_limits_are_refused(people, given, param):  # noqa: F811
    """FY-SAMP-002: prompts 1-20, new tokens 16-1024, points 1-10 (whole numbers), at most 5 own prompts of 1-1000
    characters, enabled true or false, no other field: anything else is 422 invalid_samples naming the field, and no
    job is made."""
    d = upload(people.opa, body(TEN)).json()["id"]
    r = new_job(people.opa, d, samples=given)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_samples", r.text
    assert r.json()["detail"]["param"] == param
    assert people.opa.get("/api/training/jobs").json()["data"] == []


def test_fy_samp_003_the_limits_themselves_are_taken(people):  # noqa: F811
    """FY-SAMP-003: the edges of each range and 5 own prompts are taken, stored as given (own prompts trimmed)."""
    d = upload(people.opa, body(TEN)).json()["id"]
    for cfg in ({"count": 1, "max_tokens": 16, "points": 1}, {"count": 20, "max_tokens": 1024, "points": 10}):
        r = new_job(people.opa, d, samples=cfg)
        assert r.status_code == 201, r.text
        got = people.opa.get(f"/api/training/jobs/{r.json()['id']}/samples").json()["settings"]
        assert got == {"enabled": None, **cfg, "prompts": []}
    own = [" What is LoRA? ", "x" * 1000, "三", "4", "5"]
    r = new_job(people.opa, d, samples={"enabled": False, "prompts": own})
    assert r.status_code == 201, r.text
    got = people.opa.get(f"/api/training/jobs/{r.json()['id']}/samples").json()
    assert got["settings"]["prompts"] == ["What is LoRA?", "x" * 1000, "三", "4", "5"]
    assert got["settings"]["enabled"] is False and got["on"] is False


# ------------------------------------------------------------------ what the trainer is told
def test_fy_samp_004_on_for_a_gpu_job_off_for_a_cpu_job_unless_asked(people):  # noqa: F811
    """FY-SAMP-004: job.json's `samples`: a GPU job gets the defaults, a CPU job none (null); a CPU job that asks for
    them gets them, a GPU job that turns them off gets none; own prompts go with them. Once started, `on` says it."""
    gpu, _ = training_node("gpu", gpus=True)
    job = a_job(people, samples={"prompts": ["What is LoRA?"]})
    tick()
    assert job_json_of(gpu, job)["samples"] == {"count": 5, "max_tokens": 256, "points": 4,
                                                "prompts": ["What is LoRA?"]}
    assert people.opa.get(f"/api/training/jobs/{job}/samples").json()["on"] is True
    off = a_job(people, samples={"enabled": False})
    tick()
    assert job_json_of(gpu, off)["samples"] is None

    cpu, _ = training_node("cpu")
    db = new_session()
    try:   # the GPU machine is full from here: the next jobs go to the CPU machine
        from forgeyard.db import Node
        db.get(Node, gpu).status = "offline"
        db.commit()
    finally:
        db.close()
    plain = a_job(people)
    tick()
    assert job_json_of(cpu, plain)["samples"] is None
    assert people.opa.get(f"/api/training/jobs/{plain}/samples").json()["on"] is False
    asked = a_job(people, samples={"enabled": True, "count": 2, "max_tokens": 64, "points": 2})
    tick()
    assert job_json_of(cpu, asked)["samples"] == {"count": 2, "max_tokens": 64, "points": 2}


# ------------------------------------------------------------------ from the agent
def test_fy_samp_005_lines_from_the_agent_are_stored_once_and_served_by_step(people):  # noqa: F811
    """FY-SAMP-005: the prompts line and the rounds in the agent's status are stored; a round sent again (an agent
    that restarted reads the file from the start) and a second prompts line are not stored twice; the endpoint
    answers the prompts and the rounds by step, each with its time."""
    node, _ = training_node("gpu", gpus=True)
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    report(node, uid, state="running", training={"metrics": [metrics(1)], "samples": [prompts_line(), round_line(0, "base")]})
    report(node, uid, state="running", training={"metrics": [], "samples": [round_line(6), round_line(3)]})
    report(node, uid, state="running", training={"metrics": [], "samples": [prompts_line(3), round_line(0, "base", text="again"),
                                                                            round_line(3, text="again")]})
    got = people.opa.get(f"/api/training/jobs/{job}/samples").json()
    assert [p["reference"] for p in got["prompts"]] == ["answer 0", "answer 1"]
    assert got["points"] == [3, 6, 9, 12] and got["total_steps"] == 12 and got["max_tokens"] == 256
    assert [(r["label"], r["step"]) for r in got["rounds"]] == [("base", 0), ("step", 3), ("step", 6)]
    assert [a["text"] for a in got["rounds"][0]["answers"]] == ["hello 0", "hello 1"]
    assert all(isinstance(r["at"], float) for r in got["rounds"])
    assert len(events(job, "samples")) == 1 + 3   # prompts, three rounds (no settings: the job was made without)


def test_fy_samp_006_the_events_list_never_holds_them(people):  # noqa: F811
    """FY-SAMP-006: the OpenAI-shaped events list answers only `message` and `metrics` events, its pages counted
    without the sample answers (nor their settings)."""
    node, _ = training_node("gpu", gpus=True)
    job = a_job(people)
    tick()
    report(node, the_replica(job).uid, state="running",
           training={"metrics": [metrics(1)], "samples": [prompts_line(), round_line(0, "base")]})
    listed = people.opa.get(f"/api/training/jobs/{job}/events", params={"limit": 100}).json()
    assert {e["type"] for e in listed["data"]} <= {"message", "metrics"}
    others = [e for e in events(job) if e.type in ("message", "metrics")]
    assert len(listed["data"]) == len(others)
    page = people.opa.get(f"/api/training/jobs/{job}/events", params={"limit": len(others)}).json()
    assert page["has_more"] is False


def test_fy_samp_007_seen_only_by_who_sees_the_job(people):  # noqa: F811
    """FY-SAMP-007: the sample answers of opa's job are read by opa and the admin; another operator, a team member,
    the shared pool's operator and a user get 404 job_not_found, as for the job."""
    p = people
    job = a_job(p)
    for who in (p.opa, p.owner):
        assert who.get(f"/api/training/jobs/{job}/samples").status_code == 200
    for who in (p.opb, p.ola, p.max, p.uwe):
        r = who.get(f"/api/training/jobs/{job}/samples")
        assert r.status_code == 404 and r.json()["detail"]["code"] == "job_not_found"
    assert p.opa.get("/api/training/jobs/ftjob-nope/samples").status_code == 404


def test_fy_samp_008_a_finished_job_takes_no_more(people):  # noqa: F811
    """FY-SAMP-008: lines that arrive for a job that is no longer running are not stored."""
    node, _ = training_node("gpu", gpus=True)
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    people.opa.post(f"/api/training/jobs/{job}/cancel")
    report(node, uid, state="running", training={"metrics": [], "samples": [prompts_line(), round_line(0, "base")]})
    assert events(job, "samples") == []


# ------------------------------------------------------------------ what the server takes
def test_fy_samp_009_too_long_is_cut_and_marked(people):  # noqa: F811
    """FY-SAMP-009: a status's samples: more than MAX_SAMPLE_PROMPTS answers or prompts are cut to that many, a text
    over MAX_SAMPLE_TEXT characters is cut and marked `cut`, more than MAX_SAMPLE_LINES lines are cut to that many;
    an unknown stop reason, label or source becomes null or "step"."""
    long = "y" * (MAX_SAMPLE_TEXT + 10)
    rnd = round_line(5, n=MAX_SAMPLE_PROMPTS + 5)
    rnd["answers"][0]["text"] = long
    rnd["answers"][1]["stop"] = "tired"
    rnd["label"] = "weird"
    pl = prompts_line(MAX_SAMPLE_PROMPTS + 3)
    pl["prompts"][0]["messages"][0]["content"] = long
    pl["prompts"][1]["reference"] = long
    pl["prompts"][2]["source"] = "elsewhere"
    got = parsed({"metrics": [], "samples": [pl, rnd]})["samples"]
    p, r = got
    assert len(p["prompts"]) == MAX_SAMPLE_PROMPTS and len(r["answers"]) == MAX_SAMPLE_PROMPTS
    assert p["prompts"][0]["messages"][0]["content"] == "y" * MAX_SAMPLE_TEXT and p["prompts"][0]["cut"] is True
    assert p["prompts"][1]["reference"] == "y" * MAX_SAMPLE_TEXT and p["prompts"][1]["cut"] is True
    assert p["prompts"][2]["cut"] is False and p["prompts"][2]["source"] is None
    assert r["answers"][0]["text"] == "y" * MAX_SAMPLE_TEXT and r["answers"][0]["cut"] is True
    assert r["answers"][2]["cut"] is False and r["answers"][1]["stop"] is None and r["label"] == "step"
    many = parsed({"metrics": [], "samples": [round_line(s) for s in range(MAX_SAMPLE_LINES + 3)]})["samples"]
    assert [x["step"] for x in many] == list(range(MAX_SAMPLE_LINES))


def test_fy_samp_010_a_line_too_big_or_not_a_line_is_dropped(people):  # noqa: F811
    """FY-SAMP-010: a round still over MAX_SAMPLES_LINE bytes once cut (20 answers of 4000 characters that JSON
    writes as 6 bytes each) is dropped whole, the other lines of the status kept; so are a line of another kind,
    one without a step, one whose answers are not a list and a message without text; the metrics are kept."""
    big = round_line(9, n=MAX_SAMPLE_PROMPTS, text="é" * MAX_SAMPLE_TEXT)
    assert len(json.dumps(big).encode()) > MAX_SAMPLES_LINE
    no_step = round_line(1)
    del no_step["step"]
    bad_msg = prompts_line()
    bad_msg["prompts"][0]["messages"][0] = {"role": "user", "content": 7}
    got = parsed({"metrics": [metrics(1)], "samples": [
        big, round_line(3), {"kind": "secret", "answers": []}, no_step, {"kind": "round", "step": 2, "answers": "x"},
        bad_msg, "text"]})
    assert [x["step"] for x in got["samples"]] == [3] and got["metrics"][0]["step"] == 1


def test_fy_samp_011_an_older_agent_sends_none_and_keeps_working(people):  # noqa: F811
    """FY-SAMP-011: a 1.8.1 agent's status has no `samples`: the metrics are stored as before, the job's sample
    answers stay empty (prompts null, no rounds) and its status says nothing of samples."""
    node, _ = training_node("gpu", gpus=True)
    job = a_job(people)
    tick()
    report(node, the_replica(job).uid, state="running", training={"metrics": [metrics(1), metrics(2)], "checkpoint_step": None})
    assert "samples" not in parsed({"metrics": [metrics(1)]})
    assert [e.data["step"] for e in events(job, "metrics")] == [2]
    got = people.opa.get(f"/api/training/jobs/{job}/samples").json()
    assert got["prompts"] is None and got["rounds"] == [] and got["on"] is True


# ------------------------------------------------------------------ the job's lifetime
def test_fy_samp_012_deleted_with_the_job(people):  # noqa: F811
    """FY-SAMP-012: removing a job's row removes its sample answers (the events' foreign key cascades)."""
    node, _ = training_node("gpu", gpus=True)
    job = a_job(people)
    tick()
    report(node, the_replica(job).uid, state="running", training={"metrics": [], "samples": [prompts_line(), round_line(0, "base")]})
    assert len(events(job, "samples")) == 2
    db = new_session()
    try:
        job_id = db.scalar(select(TrainingJob.id).where(TrainingJob.public_id == job))
        db.execute(delete(TrainingJob).where(TrainingJob.id == job_id))
        db.commit()
        assert db.scalars(select(TrainingEvent).where(TrainingEvent.job_id == job_id)).all() == []
    finally:
        db.close()


@pytest.mark.sqlite
def test_fy_samp_013_a_backup_holds_them(people, tmp_path):  # noqa: F811
    """FY-SAMP-013: the database copy a backup archive is made from (backup/make.py: `VACUUM INTO`) holds the job's
    sample answers: its settings, prompts and rounds."""
    from forgeyard.backup.make import sqlite_copy

    node, _ = training_node("gpu", gpus=True)
    job = a_job(people, samples={"count": 3})
    tick()
    report(node, the_replica(job).uid, state="running", training={"metrics": [], "samples": [prompts_line(), round_line(0, "base")]})
    db_file = get_settings().data_dir / "forgeyard.db"
    sqlite_copy(db_file, tmp_path / "copy.db")
    con = sqlite3.connect(tmp_path / "copy.db")
    try:
        rows = con.execute("SELECT e.data FROM training_events e JOIN training_jobs j ON j.id = e.job_id "
                           "WHERE j.public_id = ? AND e.type = 'samples' ORDER BY e.seq", (job,)).fetchall()
    finally:
        con.close()
    assert [json.loads(r[0])["kind"] for r in rows] == ["settings", "prompts", "round"]


# ------------------------------------------------------------------ the agent
SAMPLE_TRAINER = r'''
import json, os, sys
args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
out = args["--out"]
os.makedirs(os.path.join(out, "checkpoints"), exist_ok=True)
lines = json.load(open(json.load(open(args["--job"]))["lines_file"]))
with open(os.path.join(out, "samples.jsonl"), "a") as fh:
    for line in lines:
        fh.write(line + "\n")
os.makedirs(os.path.join(out, "adapter"), exist_ok=True)
json.dump({"steps": 3, "train_loss": 1.8, "trained_tokens": 7}, open(os.path.join(out, "result.json"), "w"))
'''


def test_fy_samp_014_the_agent_forwards_samples_within_the_limits(tmp_path):
    """FY-SAMP-014: the agent sends the trainer's samples.jsonl lines as the status's `samples`: at most
    MAX_SAMPLE_LINES and 256 KiB a status (the rest with the next status, in order), a line over MAX_SAMPLES_LINE
    bytes left out, and the lines a server then takes are the trainer's own."""
    data = body(TEN)
    relay = FakeRelay({f"{TRAINING_PATH}/{'t1' * 8}/train.jsonl": data})
    sup, models = agent(tmp_path, relay)
    rep = training_replica(tmp_path, data, adapter=False)
    (tmp_path / "trainer.py").write_text(SAMPLE_TRAINER)
    pad = "z" * (100 * 1024)
    lines = [json.dumps(prompts_line())] + [json.dumps(round_line(s)) for s in range(14)]
    lines.insert(2, json.dumps(round_line(99, text="w" * (MAX_SAMPLES_LINE + 10))))   # over the line limit: left out
    lines += [json.dumps(round_line(100 + k, n=1, text=pad)) for k in range(3)]        # 100 KiB each
    (tmp_path / "lines.json").write_text(json.dumps(lines))
    rep["training"]["job_json"]["lines_file"] = str(tmp_path / "lines.json")
    out = asyncio.run(_run(sup, rep))
    assert out["exit_code"] == 0, out
    sent = [out["training"].get("samples", [])]
    while True:
        more = sup._public(sup.records["t1" * 8])["training"].get("samples")
        if not more:
            break
        sent.append(more)
    assert [len(b) for b in sent] == [MAX_SAMPLE_LINES, 5, 1]   # 12 lines; then 3 small and two of 100 KiB; then one
    assert all(sum(len(json.dumps(x)) for x in batch) <= 256 * 1024 for batch in sent)
    flat = [x for batch in sent for x in batch]
    assert [x.get("step") for x in flat] == [None] + list(range(14)) + [100, 101, 102], [x.get("step") for x in flat]
    assert flat[1] == round_line(0)


# ------------------------------------------------------------------ the trainer's own rules (no torch needed)
def test_fy_samp_015_the_trainers_sample_points_and_prompts():
    """FY-SAMP-015: the rounds after the base fall at 25/50/75/100 % of the steps for 4 points (12 steps: 3, 6, 9, 12),
    the last on the last step, never two on one step; prompts are the person's own when given, else the first `count`
    validation rows, else the first training rows marked "train", each the messages before the last assistant turn
    with that turn as the reference."""
    from tests.test_training_trainer import runner

    t = runner()
    assert t.sample_points(12, 4) == [3, 6, 9, 12]
    assert t.sample_points(1000, 4) == [250, 500, 750, 1000]
    assert t.sample_points(10, 3) == [4, 7, 10]
    assert t.sample_points(2, 4) == [1, 2]
    assert t.sample_points(7, 1) == [7]
    row = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "q"},
                        {"role": "assistant", "content": "a"}]}
    train = [row] * 9
    valid = [{"messages": [{"role": "user", "content": "v"}, {"role": "assistant", "content": "r"}]}] * 2
    got = t.sample_prompts({"count": 5}, None, train)
    assert len(got) == 5 and got[0] == {"messages": row["messages"][:2], "reference": "a", "source": "train"}
    got = t.sample_prompts({"count": 5}, valid, train)
    assert [(p["source"], p["reference"]) for p in got] == [("valid", "r")] * 2
    got = t.sample_prompts({"count": 5, "prompts": ["Why?", "How?"]}, valid, train)
    assert got == [{"messages": [{"role": "user", "content": "Why?"}], "reference": None, "source": "user"},
                   {"messages": [{"role": "user", "content": "How?"}], "reference": None, "source": "user"}]


def test_fy_samp_016_the_trainer_cuts_long_answers_and_keeps_a_line_small():
    """FY-SAMP-016: an answer over MAX_TEXT characters is cut there and marked `cut`; a round whose answers would make
    the line larger than LINE_BYTES has them cut shorter until it fits, still marked; the text is kept raw, a
    `<think>` part included; the rounds already in samples.jsonl are known by step (0 for the base)."""
    from tests.test_training_trainer import runner

    t = runner()
    think = "<think>step by step</think> forty two"
    line = json.loads(t.round_line("final", 12, 12, 1.23456, [
        {"text": think, "tokens": 9, "stop": "eos"}, {"text": "x" * (t.MAX_TEXT + 1), "tokens": 1024, "stop": "length"}]))
    assert line["answers"][0] == {"i": 0, "text": think, "tokens": 9, "stop": "eos", "cut": False}
    assert line["answers"][1]["text"] == "x" * t.MAX_TEXT and line["answers"][1]["cut"] is True
    assert (line["label"], line["step"], line["seconds"]) == ("final", 12, 1.235)
    wide = [{"text": "中" * t.MAX_TEXT, "tokens": 1024, "stop": "length"}] * 20
    raw = t.round_line("step", 3, 12, 1.0, wide)
    assert len(raw.encode()) <= t.LINE_BYTES
    got = json.loads(raw)
    assert all(a["cut"] and 0 < len(a["text"]) < t.MAX_TEXT for a in got["answers"])


def test_fy_samp_017_the_trainer_knows_the_rounds_it_wrote(tmp_path):
    """FY-SAMP-017: a resumed trainer reads samples.jsonl: whether the prompts line is there and the steps of the
    rounds written (a torn last line is ignored); no file: nothing written yet."""
    from tests.test_training_trainer import runner

    t = runner()
    path = tmp_path / "samples.jsonl"
    assert t.rounds_done(path) == (False, set())
    path.write_text(json.dumps(prompts_line()) + "\n" + json.dumps(round_line(0, "base")) + "\n"
                    + json.dumps(round_line(3)) + "\n" + '{"kind": "round", "st')
    assert t.rounds_done(path) == (True, {0, 3})


def test_fy_samp_018_sample_point_checkpoints_stay_and_resume_takes_the_newest(tmp_path):
    """FY-SAMP-018: after a save the trainer removes all but the newest two checkpoints, never one at a sample point
    (#606 deploys from any of them); without sample points only the newest two stay (as save_total_limit=2 did); a
    restart resumes from the newest checkpoint, sample point or not."""
    from tests.test_training_trainer import runner

    t = runner()

    def make(*steps):
        for s in steps:
            (tmp_path / f"checkpoint-{s}").mkdir()
            (tmp_path / f"checkpoint-{s}" / "trainer_state.json").write_text("{}")

    def left():
        return sorted(int(p.name.removeprefix("checkpoint-")) for p in tmp_path.glob("checkpoint-*"))

    make(1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)
    t.prune_checkpoints(tmp_path, [3, 6, 9, 12])
    assert left() == [3, 6, 9, 10, 11]
    assert t.last_checkpoint(tmp_path).name == "checkpoint-11"
    make(12)
    t.prune_checkpoints(tmp_path, [3, 6, 9, 12])
    assert left() == [3, 6, 9, 10, 11, 12] and t.last_checkpoint(tmp_path).name == "checkpoint-12"
    t.prune_checkpoints(tmp_path, [])
    assert left() == [11, 12]
