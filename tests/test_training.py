"""Fine-tuning, phase 1 (1.8.1, #41): training datasets and training jobs through the console API, the extension hooks
for training, and the migration that adds them (FY-TRN-*).

Expected values come from the requirement (issue #41's decisions: chat JSONL and alpaca converted to chat, checked on
upload; OpenAI's fine-tuning field names; datasets and jobs owned by a team or a person; GPU-hour rows for training
with deployment_id 0), not from the code's output.
"""

from __future__ import annotations

import hashlib
import json
import stat
from datetime import datetime, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from forgeyard import extensions
from forgeyard.config import get_settings
from forgeyard.db import (AuditEvent, Dataset, GpuUsageDaily, TrainingJob, add_to_row, get_engine, new_session,
                          utcnow)
from forgeyard.training import datasets as ds, jobs as tj
from forgeyard.workloads import gpu_hours
from tests.conftest import add_user, server_stopped, sign_in
from tests.model_helpers import add_catalog
from tests.test_scheduler import seed_catalog

PW = "quiet-meadow-4821"


def chat_row(i: int, system: bool = False) -> dict:
    msgs = [{"role": "system", "content": "Answer in SQL."}] if system else []
    return {"messages": msgs + [{"role": "user", "content": f"question {i}"},
                                {"role": "assistant", "content": f"answer {i}"}]}


def body(rows) -> bytes:
    """JSONL: dicts as JSON lines; bytes and str as they are (one line each)."""
    out = b""
    for r in rows:
        if isinstance(r, dict):
            out += json.dumps(r).encode() + b"\n"
        elif isinstance(r, str):
            out += r.encode() + b"\n"
        else:
            out += r + b"\n"
    return out


def upload(c, data: bytes, **params):
    return c.post("/api/training/datasets", content=data, params=params, headers={"X-Filename": "sql.jsonl"})


def stored_lines(public_id: str) -> list[dict]:
    path = get_settings().data_dir / "datasets" / f"{public_id}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def leftovers() -> list[str]:
    folder = get_settings().data_dir / "datasets"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def audit(action: str) -> list[AuditEvent]:
    db = new_session()
    try:
        return list(db.scalars(select(AuditEvent).where(AuditEvent.action == action)).all())
    finally:
        db.close()


def count(model) -> int:
    db = new_session()
    try:
        return len(db.scalars(select(model)).all())
    finally:
        db.close()


TEN = [chat_row(i) for i in range(10)]


@pytest.fixture()
def people(owner):
    """Team `ml` with opa and opb (operators) and max (member); ola (operator of the shared pool, in no team); uwe
    (user). The catalog's acceptance models (qwen3-4b: a safetensors chat model from Hugging Face)."""
    from types import SimpleNamespace

    seed_catalog()
    for name, role in (("opa", "user"), ("opb", "user"), ("max", "user"), ("ola", "operator"), ("uwe", "user")):
        add_user(owner, name, role=role)
    assert owner.post("/api/teams", json={"name": "ml", "title": "Machine learning"}).status_code == 201
    for name, role in (("opa", "operator"), ("opb", "operator"), ("max", "member")):
        assert owner.put(f"/api/teams/ml/members/{name}", json={"role": role}).status_code == 200
    return SimpleNamespace(owner=owner, **{n: sign_in(owner, n, PW) for n in ("opa", "opb", "max", "ola", "uwe")})


def new_job(c, training_file: str, **extra):
    return c.post("/api/training/jobs", json={"model": "qwen3-4b", "training_file": training_file, **extra})


# ------------------------------------------------------------------ datasets
def test_fy_trn_001_a_chat_dataset_is_stored_as_checked_and_listed(people):
    """FY-TRN-001: an operator uploads ten chat examples (one with a system message, a blank line between two): 201
    with format chat, 10 rows, the roles counted; the file under the data directory (folder 0700, file 0600) holds the
    ten rows with role and content only, and its size and SHA-256 are the answer's; the list shows it; the audit log
    records it."""
    c = people.opa
    rows = [chat_row(0, system=True)] + [dict(chat_row(i), extra="dropped") for i in range(1, 10)]
    r = upload(c, body(rows[:5] + [""] + rows[5:]), name="SQL answers")
    assert r.status_code == 201, r.text
    d = r.json()
    assert (d["object"], d["name"], d["filename"], d["format"], d["rows"]) == (
        "training.dataset", "SQL answers", "sql.jsonl", "chat", 10)
    assert d["report"]["roles"] == {"system": 1, "user": 10, "assistant": 10}
    assert d["team"] is None and d["created_by"] == "opa" and isinstance(d["created_at"], int)
    folder = get_settings().data_dir / "datasets"
    path = folder / f"{d['id']}.jsonl"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700 and stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stored_lines(d["id"]) == [{"messages": r["messages"]} for r in rows]
    raw = path.read_bytes()
    assert d["bytes"] == len(raw) and d["sha256"] == hashlib.sha256(raw).hexdigest()
    assert [x["id"] for x in c.get("/api/training/datasets").json()["datasets"]] == [d["id"]]
    assert c.get(f"/api/training/datasets/{d['id']}").json()["dataset"] == d
    (ev,) = audit("training.dataset_uploaded")
    assert ev.actor_name == "opa" and ev.detail["dataset"] == d["id"] and ev.detail["rows"] == 10


def test_fy_trn_002_alpaca_rows_are_converted_to_chat_on_upload(people):
    """FY-TRN-002: alpaca rows become chat rows: the system message when given, the user's turn (the instruction, and
    the input on the next line when it is not empty), the assistant's turn (the output); format alpaca."""
    rows = [{"instruction": "Translate", "input": "hello", "output": "hola", "system": "You translate."},
            {"instruction": "Count to three", "input": "", "output": "1 2 3"}] + \
           [{"instruction": f"Say {i}", "output": f"{i}"} for i in range(8)]
    r = upload(people.opa, body(rows))
    assert r.status_code == 201, r.text
    assert r.json()["format"] == "alpaca" and r.json()["rows"] == 10
    got = stored_lines(r.json()["id"])
    assert got[0] == {"messages": [{"role": "system", "content": "You translate."},
                                   {"role": "user", "content": "Translate\nhello"},
                                   {"role": "assistant", "content": "hola"}]}
    assert got[1] == {"messages": [{"role": "user", "content": "Count to three"},
                                   {"role": "assistant", "content": "1 2 3"}]}
    assert got[9] == {"messages": [{"role": "user", "content": "Say 7"}, {"role": "assistant", "content": "7"}]}


BAD_CHAT = {
    "invalid_json": "{not json",
    "not_object": "[1, 2]",
    "unknown_format": {"prompt": "a", "completion": "b"},
    "invalid_messages": {"messages": []},
    "bad_role": {"messages": [{"role": "tool", "content": "x"}, {"role": "assistant", "content": "y"}]},
    "invalid_content": {"messages": [{"role": "user", "content": ""}, {"role": "assistant", "content": "y"}]},
    "bad_role_order": {"messages": [{"role": "assistant", "content": "y"}, {"role": "user", "content": "x"}]},
    "no_assistant_turn": {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "x"}]},
    "mixed_formats": {"instruction": "a", "output": "b"},
}


@pytest.mark.parametrize("code", sorted(BAD_CHAT))
def test_fy_trn_003_a_bad_line_answers_its_code_and_line_and_keeps_nothing(people, code):
    """FY-TRN-003: one bad line (line 3, after two good ones, ten good ones after it) answers 400 with its code and
    `line` 3; no dataset is stored, no file is left in the folder."""
    r = upload(people.opa, body(TEN[:2] + [BAD_CHAT[code]] + TEN))
    assert r.status_code == 400, r.text
    assert (r.json()["detail"]["code"], r.json()["detail"]["line"]) == (code, 3)
    assert count(Dataset) == 0 and leftovers() == []


@pytest.mark.parametrize("bad,code", [
    ({"messages": [{"role": "user", "content": "x"}, {"role": "system", "content": "late"},
                   {"role": "assistant", "content": "y"}]}, "bad_role_order"),
    ({"messages": [{"role": "user", "content": "x"}, {"role": "user", "content": "x"},
                   {"role": "assistant", "content": "y"}]}, "bad_role_order"),
    ({"messages": "hello"}, "invalid_messages"),
    ({"messages": ["hello", {"role": "assistant", "content": "y"}]}, "invalid_messages"),
    ({"messages": [{"role": "user", "content": ["x"]}, {"role": "assistant", "content": "y"}]}, "invalid_content"),
    ({"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": "   "}]}, "invalid_content"),
    ({"messages": [{"content": "x"}, {"role": "assistant", "content": "y"}]}, "bad_role"),
], ids=["system-later", "two-users", "messages-text", "message-text", "content-list", "content-blank", "no-role"])
def test_fy_trn_004_each_message_and_the_order_of_turns_are_checked(people, bad, code):
    """FY-TRN-004: a system message after the first one or two user turns in a row (`bad_role_order`), messages that
    are not a list of objects (`invalid_messages`), content that is not text or only blanks (`invalid_content`), a
    message without a role (`bad_role`): each answers its code on line 1."""
    r = upload(people.opa, body([bad] + TEN))
    assert r.status_code == 400 and (r.json()["detail"]["code"], r.json()["detail"]["line"]) == (code, 1)


@pytest.mark.parametrize("bad", [{"instruction": "", "output": "b"}, {"instruction": "a", "output": ""},
                                 {"instruction": "a", "output": "b", "input": 3},
                                 {"instruction": "a", "output": "b", "system": ["x"]}, {"output": "b"}],
                         ids=["no-instruction", "no-output", "input-number", "system-list", "only-output"])
def test_fy_trn_005_alpaca_rows_need_text_instruction_and_output(people, bad):
    """FY-TRN-005: an alpaca row with an empty or missing instruction or output, or an input or system that is not
    text, answers `invalid_alpaca` with its line."""
    good = [{"instruction": f"q{i}", "output": f"a{i}"} for i in range(10)]
    r = upload(people.opa, body(good[:1] + [bad] + good))
    assert r.status_code == 400, r.text
    assert (r.json()["detail"]["code"], r.json()["detail"]["line"]) == ("invalid_alpaca", 2)


def test_fy_trn_006_at_least_ten_examples_and_at_most_the_size_limit(people, monkeypatch):
    """FY-TRN-006: nine examples (blank lines do not count) answer 400 `too_few_examples`; ten pass. A body over the
    size limit answers 413 `file_too_large`, with a Content-Length or sent in pieces without one; nothing is left
    behind."""
    c = people.opa
    r = upload(c, body(TEN[:9] + ["", "  "]))
    assert r.status_code == 400 and r.json()["detail"]["code"] == "too_few_examples"
    assert upload(c, body(TEN)).status_code == 201
    monkeypatch.setattr(ds, "MAX_BYTES", len(body(TEN)) - 1)
    r = upload(c, body(TEN))
    assert r.status_code == 413 and r.json()["detail"]["code"] == "file_too_large"
    data = body(TEN)
    r = c.post("/api/training/datasets", content=iter([data[:100], data[100:]]))
    assert r.status_code == 413 and r.json()["detail"]["code"] == "file_too_large"
    assert count(Dataset) == 1 and len(leftovers()) == 1


def test_fy_trn_007_who_uploads_and_who_sees_a_dataset(people):
    """FY-TRN-007: a plain user cannot upload (403 forbidden); a team member who is not an operator cannot upload for
    the team (403 not_team_operator); an operator outside the team gets 404 team_not_found. A team dataset is seen by
    the team's operators and admins; a personal one by its uploader and admins; anyone else gets 404
    dataset_not_found for it, also on delete."""
    p = people
    assert upload(p.uwe, body(TEN)).json()["detail"]["code"] == "forbidden"
    assert upload(p.max, body(TEN), team="ml").json()["detail"]["code"] == "not_team_operator"
    assert upload(p.ola, body(TEN), team="ml").json()["detail"]["code"] == "team_not_found"
    team_ds = upload(p.opa, body(TEN), team="ml").json()
    assert team_ds["team"]["name"] == "ml"
    mine = upload(p.opa, body(TEN)).json()
    olas = upload(p.ola, body(TEN)).json()

    def seen(c):
        return {d["id"] for d in c.get("/api/training/datasets").json()["datasets"]}

    assert seen(p.opa) == {team_ds["id"], mine["id"]}
    assert seen(p.opb) == {team_ds["id"]}
    assert seen(p.ola) == {olas["id"]}
    assert seen(p.owner) == {team_ds["id"], mine["id"], olas["id"]}
    assert seen(p.max) == set() and seen(p.uwe) == set()
    for who, ref in ((p.opb, mine["id"]), (p.ola, team_ds["id"]), (p.max, team_ds["id"]), (p.uwe, olas["id"])):
        assert who.get(f"/api/training/datasets/{ref}").json()["detail"]["code"] == "dataset_not_found"
        assert who.delete(f"/api/training/datasets/{ref}").json()["detail"]["code"] == "dataset_not_found"
    assert p.owner.get(f"/api/training/datasets/{mine['id']}").status_code == 200


def test_fy_trn_008_deleting_a_dataset_removes_its_file_unless_a_job_uses_it(people):
    """FY-TRN-008: a dataset a queued job uses answers 409 dataset_in_use naming the job; once the job is cancelled
    the delete removes the file, the list no longer shows it, the job still names it, and the audit log records it."""
    c = people.opa
    d = upload(c, body(TEN)).json()
    job = new_job(c, d["id"]).json()
    r = c.delete(f"/api/training/datasets/{d['id']}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "dataset_in_use"
    assert r.json()["detail"]["jobs"] == [job["id"]]
    assert c.post(f"/api/training/jobs/{job['id']}/cancel").status_code == 200
    assert c.delete(f"/api/training/datasets/{d['id']}").json() == {"ok": True}
    assert leftovers() == [] and c.get("/api/training/datasets").json()["datasets"] == []
    assert c.get(f"/api/training/datasets/{d['id']}").status_code == 404
    assert c.get(f"/api/training/jobs/{job['id']}").json()["training_file"] == d["id"]
    assert audit("training.dataset_deleted")[0].detail["dataset"] == d["id"]


# ------------------------------------------------------------------ jobs
def test_fy_trn_009_a_job_is_stored_queued_in_openais_shape(people):
    """FY-TRN-009: a job answers 201 as OpenAI's fine_tuning.job: status queued, the base model's name, the dataset
    ids, every hyperparameter ("auto" where not given), the method with its adapter, the seed, suffix and metadata as
    sent, Unix times; GET and the list answer the same; its first event says it was created; the audit log records
    it."""
    c = people.opa
    train = upload(c, body(TEN)).json()["id"]
    valid = upload(c, body(TEN)).json()["id"]
    r = new_job(c, train, validation_file=valid, suffix="sql-v1", seed=42, metadata={"ticket": "T-1"},
                method={"type": "supervised", "supervised": {"adapter": "qlora",
                                                             "hyperparameters": {"n_epochs": 2, "lora_rank": 16}}})
    assert r.status_code == 201, r.text
    j = r.json()
    hp = {"n_epochs": 2, "batch_size": "auto", "learning_rate_multiplier": "auto", "lora_rank": 16,
          "lora_alpha": "auto", "lora_dropout": "auto"}
    assert j["id"].startswith("ftjob-") and j["object"] == "fine_tuning.job"
    assert (j["status"], j["model"], j["training_file"], j["validation_file"]) == ("queued", "qwen3-4b", train, valid)
    assert j["hyperparameters"] == hp
    assert j["method"] == {"type": "supervised", "supervised": {"adapter": "qlora", "hyperparameters": hp}}
    assert (j["seed"], j["suffix"], j["metadata"]) == (42, "sql-v1", {"ticket": "T-1"})
    assert (j["fine_tuned_model"], j["finished_at"], j["error"], j["result_files"]) == (None, None, None, [])
    assert isinstance(j["created_at"], int) and j["created_by"] == "opa" and j["team"] is None
    assert c.get(f"/api/training/jobs/{j['id']}").json() == j
    assert c.get("/api/training/jobs").json() == {"object": "list", "data": [j], "has_more": False}
    events = c.get(f"/api/training/jobs/{j['id']}/events").json()["data"]
    assert len(events) == 1 and events[0]["object"] == "fine_tuning.job.event" and "created" in events[0]["message"]
    assert audit("training.job_created")[0].detail["job"] == j["id"]
    plain = new_job(c, train).json()
    assert plain["method"]["supervised"]["adapter"] == "lora" and isinstance(plain["seed"], int)


@pytest.mark.parametrize("extra,status,code", [
    ({"model": "nope"}, 404, "model_not_found"),
    ({"model": "qwen3-1.7b-gguf"}, 422, "model_not_trainable"),
    ({"model": "qwen3-embedding-0.6b"}, 422, "model_not_trainable"),
    ({"model": "local-chat"}, 422, "model_not_trainable"),
    ({"training_file": "ds-doesnotexist"}, 404, "dataset_not_found"),
    ({"validation_file": "ds-doesnotexist"}, 404, "dataset_not_found"),
    ({"method": {"type": "dpo"}}, 422, "unsupported_method"),
    ({"method": {"type": "supervised", "supervised": {"adapter": "dora"}}}, 422, "unsupported_method"),
    ({"method": {"type": "supervised", "supervised": {"hyperparameters": {"n_epochs": 0}}}}, 422,
     "invalid_hyperparameter"),
    ({"method": {"type": "supervised", "supervised": {"hyperparameters": {"n_epochs": 51}}}}, 422,
     "invalid_hyperparameter"),
    ({"method": {"type": "supervised", "supervised": {"hyperparameters": {"n_epochs": 2.5}}}}, 422,
     "invalid_hyperparameter"),
    ({"method": {"type": "supervised", "supervised": {"hyperparameters": {"lora_rank": 12}}}}, 422,
     "invalid_hyperparameter"),
    ({"method": {"type": "supervised", "supervised": {"hyperparameters": {"learning_rate_multiplier": 0}}}}, 422,
     "invalid_hyperparameter"),
    ({"method": {"type": "supervised", "supervised": {"hyperparameters": {"lora_dropout": 0.6}}}}, 422,
     "invalid_hyperparameter"),
    ({"method": {"type": "supervised", "supervised": {"hyperparameters": {"warmup": 1}}}}, 422,
     "invalid_hyperparameter"),
    ({"suffix": "-bad"}, 422, "invalid_suffix"),
    ({"seed": -1}, 422, "invalid_seed"),
    ({"metadata": {f"k{i}": "v" for i in range(17)}}, 422, "invalid_metadata"),
], ids=lambda v: v if isinstance(v, str) else None)
def test_fy_trn_010_a_job_that_cannot_run_is_refused_and_not_stored(people, extra, status, code):
    """FY-TRN-010: an unknown base, a base that is not a Hugging Face safetensors chat model (GGUF, an embedding
    model, a local folder), an unknown dataset, a method other than supervised LoRA/QLoRA, a hyperparameter out of its
    range (or unknown; a rank vLLM does not serve), a bad suffix, seed or metadata: the status and code, no job."""
    add_catalog("local-chat", {"format": "safetensors", "config": {}}, task="chat", fmt="safetensors",
                source="local:///srv/models/chat", kind="local")
    train = upload(people.opa, body(TEN)).json()["id"]
    r = new_job(people.opa, train, **extra) if "training_file" not in extra else \
        people.opa.post("/api/training/jobs", json={"model": "qwen3-4b", **extra})
    assert r.status_code == status, r.text
    assert r.json()["detail"]["code"] == code
    assert count(TrainingJob) == 0


def test_fy_trn_011_who_makes_and_sees_a_job(people):
    """FY-TRN-011: the same rules as datasets: a team job is seen and cancelled by the team's operators and admins, a
    personal one by its maker and admins; others get 404 job_not_found (get, cancel, events) and do not list it. A
    job cannot use a dataset its maker does not see (404 dataset_not_found). A plain user makes none (403)."""
    p = people
    team_ds = upload(p.opa, body(TEN), team="ml").json()["id"]
    own_ds = upload(p.opa, body(TEN)).json()["id"]
    assert new_job(p.uwe, team_ds).json()["detail"]["code"] == "forbidden"
    assert new_job(p.ola, own_ds).json()["detail"]["code"] == "dataset_not_found"
    team_job = new_job(p.opa, team_ds, team="ml").json()
    own_job = new_job(p.opa, own_ds).json()
    assert team_job["team"]["name"] == "ml"

    def listed(c):
        return {j["id"] for j in c.get("/api/training/jobs").json()["data"]}

    assert listed(p.opb) == {team_job["id"]} and listed(p.owner) == {team_job["id"], own_job["id"]}
    assert listed(p.ola) == set() and listed(p.max) == set()
    for who, ref in ((p.opb, own_job["id"]), (p.ola, team_job["id"]), (p.max, team_job["id"])):
        for r in (who.get(f"/api/training/jobs/{ref}"), who.post(f"/api/training/jobs/{ref}/cancel"),
                  who.get(f"/api/training/jobs/{ref}/events")):
            assert r.status_code == 404 and r.json()["detail"]["code"] == "job_not_found"
    assert p.opb.post(f"/api/training/jobs/{team_job['id']}/cancel").json()["status"] == "cancelled"


def test_fy_trn_012_cancelling_a_job(people):
    """FY-TRN-012: a queued job becomes cancelled with its finished_at, an event and an audit record (with the status
    it had); a running one too (the dispatcher stops its workload in a later phase); cancelling a finished job
    answers 409 job_finished and changes nothing."""
    c = people.opa
    train = upload(c, body(TEN)).json()["id"]
    j = new_job(c, train).json()
    r = c.post(f"/api/training/jobs/{j['id']}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and isinstance(r.json()["finished_at"], int)
    assert c.get(f"/api/training/jobs/{j['id']}/events").json()["data"][0]["message"] == "Job cancelled."
    assert audit("training.job_cancelled")[0].detail == {"job": j["id"], "was": "queued"}
    again = c.post(f"/api/training/jobs/{j['id']}/cancel")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "job_finished"
    running, done = new_job(c, train).json(), new_job(c, train).json()
    db = new_session()
    try:
        db.scalar(select(TrainingJob).where(TrainingJob.public_id == running["id"])).status = "running"
        db.scalar(select(TrainingJob).where(TrainingJob.public_id == done["id"])).status = "succeeded"
        db.commit()
    finally:
        db.close()
    assert c.post(f"/api/training/jobs/{running['id']}/cancel").json()["status"] == "cancelled"
    assert c.post(f"/api/training/jobs/{done['id']}/cancel").json()["detail"]["code"] == "job_finished"
    assert c.get(f"/api/training/jobs/{done['id']}").json()["status"] == "succeeded"


def test_fy_trn_013_jobs_and_events_page_newest_first(people):
    """FY-TRN-013: the job list and a job's events come newest first, `limit` at a time, `has_more` while there are
    more, and `after` (an id) answers the ones before it."""
    c = people.opa
    train = upload(c, body(TEN)).json()["id"]
    ids = [new_job(c, train).json()["id"] for _ in range(3)]
    first = c.get("/api/training/jobs", params={"limit": 2}).json()
    assert [j["id"] for j in first["data"]] == ids[:0:-1] and first["has_more"] is True
    rest = c.get("/api/training/jobs", params={"limit": 2, "after": ids[1]}).json()
    assert [j["id"] for j in rest["data"]] == [ids[0]] and rest["has_more"] is False
    db = new_session()
    try:
        job = db.scalar(select(TrainingJob).where(TrainingJob.public_id == ids[0]))
        for step in (1, 2, 3):
            tj.add_event(db, job, f"step {step}", type="metrics", data={"step": step, "loss": 2.0 / step})
            db.flush()
        db.commit()
    finally:
        db.close()
    page = c.get(f"/api/training/jobs/{ids[0]}/events", params={"limit": 2}).json()
    assert [e["message"] for e in page["data"]] == ["step 3", "step 2"] and page["has_more"] is True
    assert page["data"][0]["type"] == "metrics" and page["data"][0]["data"] == {"step": 3, "loss": 2.0 / 3}
    more = c.get(f"/api/training/jobs/{ids[0]}/events", params={"after": page["data"][-1]["id"]}).json()
    assert [e["message"] for e in more["data"]][0] == "step 1" and more["has_more"] is False
    bad = c.get(f"/api/training/jobs/{ids[0]}/events", params={"after": "x"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_after"


# ------------------------------------------------------------------ extension hooks
def test_fy_trn_014_without_an_extension_jobs_queue_and_every_queued_job_is_startable(people):
    """FY-TRN-014 (rule 1: no extension, nothing changes): no hook registered, a new job is queued, and the dispatcher's
    seam answers the queued jobs oldest first, never a cancelled one."""
    assert extensions.registry.training_admits == [] and extensions.registry.training_holds == []
    c = people.opa
    train = upload(c, body(TEN)).json()["id"]
    a, b, x = (new_job(c, train).json() for _ in range(3))
    assert {a["status"], b["status"], x["status"]} == {"queued"}
    c.post(f"/api/training/jobs/{x['id']}/cancel")
    db = new_session()
    try:
        assert [j.public_id for j in tj.startable(db)] == [a["id"], b["id"]]
    finally:
        db.close()


def test_fy_trn_015_training_admit_refuses_or_holds_a_new_job(people):
    """FY-TRN-015: an admission hook's refusal answers its status and code and stores nothing; "hold" stores the job
    as pending_approval (an event says so) and the dispatcher's seam does not offer it; a refusal wins over another
    hook's hold; a hook that raises admits."""
    c = people.opa
    train = upload(c, body(TEN)).json()["id"]
    seen = []
    extensions.registry.training_admit(lambda db, caller, job: seen.append((caller.user.username, job.base_model,
                                                                            job.team_id)) or None)
    extensions.registry.training_admit(lambda db, caller, job: 1 / 0)
    assert new_job(c, train).json()["status"] == "queued" and seen == [("opa", "qwen3-4b", None)]
    extensions.registry.training_admit(lambda db, caller, job: "hold")
    held = new_job(c, train).json()
    assert held["status"] == "pending_approval"
    first = c.get(f"/api/training/jobs/{held['id']}/events").json()["data"][0]
    assert (first["message"], first["data"]) == ("Waiting for approval.", {"code": "pending_approval"})
    extensions.registry.training_admit(lambda db, caller, job: (429, "gpu_hours_quota", "The team's GPU hours are used up."))
    r = new_job(c, train)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "gpu_hours_quota"
    assert count(TrainingJob) == 2
    db = new_session()
    try:
        assert held["id"] not in [j.public_id for j in tj.startable(db)]
    finally:
        db.close()


def test_fy_trn_016_training_hold_keeps_a_queued_job_off_the_dispatcher(people):
    """FY-TRN-016: a hold hook's reason keeps that job out of `startable` (it stays queued); the hook gets the job and
    the time asked about; a hook that raises holds nothing."""
    c = people.opa
    train = upload(c, body(TEN)).json()["id"]
    a, b = new_job(c, train).json(), new_job(c, train).json()
    asked = []
    when = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)
    extensions.registry.training_hold(lambda db, job, now: asked.append(now) or ("night only" if job.public_id == a["id"]
                                                                                 else None))
    extensions.registry.training_hold(lambda db, job, now: 1 / 0)
    db = new_session()
    try:
        assert [j.public_id for j in tj.startable(db, when)] == [b["id"]]
    finally:
        db.close()
    assert asked == [when, when] and c.get(f"/api/training/jobs/{a['id']}").json()["status"] == "queued"


# ------------------------------------------------------------------ the migration and GPU hours
def _migrate(how, target: str) -> None:
    from forgeyard.migrate import alembic_config

    cfg = alembic_config()
    with get_engine().begin() as conn:
        cfg.attributes["connection"] = conn
        how(cfg, target)


def _gpu_rows() -> list[tuple]:
    with get_engine().connect() as conn:
        return [tuple(r) for r in conn.execute(text(
            "SELECT day, deployment_id, team_id, node_id, gpu_model, gpu_ms, busy_ms FROM gpu_usage_daily "
            "ORDER BY id")).all()]


def test_fy_trn_017_the_migration_keeps_gpu_hours_and_counts_training_rows_for_the_team(client):
    """FY-TRN-017 (rule 1): a database at 0035 with deployment GPU-hour rows comes out of 0036 with the same rows and
    the same month totals per team and per deployment, each row with training_job_id 0. Then a training row
    (deployment_id 0, its job id) counts in its team's month total and in no deployment's; a second job in the same
    slot gets its own row; a second row for the same deployment slot is still refused, and adding to it the way the
    GPU-hour meter does adds to the one row. Going down removes the training rows only; going up again works."""
    from alembic import command

    month = utcnow().date().isoformat()[:7]
    day = f"{month}-01"
    with server_stopped(client):
        _migrate(command.downgrade, "0035_unpin_removed_machines")
        with get_engine().begin() as conn:
            for dep, team, ms in ((3, 1, 3_600_000), (4, 1, 1_800_000), (5, 0, 900_000)):
                conn.execute(text("INSERT INTO gpu_usage_daily (day, deployment_id, team_id, node_id, vendor, gpu_model, "
                                  "gpu_ms, ram_mib_ms, busy_ms) VALUES (:d, :dep, :t, 1, 'nvidia', 'A100', :ms, 0, 7)"),
                             {"d": day, "dep": dep, "t": team, "ms": ms})
        before = _gpu_rows()
        totals = (5_400_000, 3_600_000, 6_300_000)   # team 1, deployment 3, everything: the rows' sums
        from forgeyard.migrate import upgrade

        upgrade()
    assert _gpu_rows() == before
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT DISTINCT training_job_id FROM gpu_usage_daily")).scalars().all() == [0]
    db = new_session()
    try:
        assert (gpu_hours.month_total(db, team_id=1)["gpu_ms"], gpu_hours.month_total(db, deployment_id=3)["gpu_ms"],
                gpu_hours.month_total(db)["gpu_ms"]) == totals
        for job in (7, 8):
            db.add(GpuUsageDaily(day=day, deployment_id=0, team_id=1, node_id=1, vendor="nvidia", gpu_model="A100",
                                 gpu_ms=600_000, ram_mib_ms=0, busy_ms=0, training_job_id=job))
        db.commit()
        assert gpu_hours.month_total(db, team_id=1)["gpu_ms"] == 5_400_000 + 1_200_000
        assert gpu_hours.month_total(db, deployment_id=3)["gpu_ms"] == 3_600_000
        db.add(GpuUsageDaily(day=day, deployment_id=3, team_id=1, node_id=1, vendor="nvidia", gpu_model="A100",
                             gpu_ms=1, ram_mib_ms=0, busy_ms=0))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        where = [GpuUsageDaily.day == day, GpuUsageDaily.deployment_id == 3, GpuUsageDaily.team_id == 1,
                 GpuUsageDaily.node_id == 1, GpuUsageDaily.gpu_model == "A100"]
        inserted = add_to_row(db, GpuUsageDaily, where, {"gpu_ms": 1000, "ram_mib_ms": 0, "busy_ms": 0},
                              GpuUsageDaily(day=day, deployment_id=3, team_id=1, node_id=1, vendor="nvidia",
                                            gpu_model="A100", gpu_ms=1000, ram_mib_ms=0, busy_ms=0))
        db.commit()
        assert inserted is False and gpu_hours.month_total(db, deployment_id=3)["gpu_ms"] == 3_601_000
    finally:
        db.close()
    with server_stopped(client):
        _migrate(command.downgrade, "0035_unpin_removed_machines")
        after = _gpu_rows()
        assert [r[1] for r in after] == [3, 4, 5] and after[0][5] == 3_601_000
        upgrade()
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0036_training"


def test_fy_trn_018_the_gpu_hour_meter_still_writes_deployment_rows_with_no_job(client):
    """FY-TRN-018: rows the GPU-hour meter writes for a deployment carry training_job_id 0, and a second write for the
    same slot adds to that row (no second row)."""
    meter = gpu_hours.Meter(clock=lambda: 0.0, busy=lambda uid: 0.0)
    meter._pending[("2026-12-01", 9, 2, 1, "A100", 0)] = gpu_hours._Add("nvidia", gpu_ms=1500.0)
    db = new_session()
    try:
        assert meter.write(db) == 1
        db.commit()
        meter.committed()
        meter._pending[("2026-12-01", 9, 2, 1, "A100", 0)] = gpu_hours._Add("nvidia", gpu_ms=500.0)
        meter.write(db)
        db.commit()
        rows = db.scalars(select(GpuUsageDaily)).all()
        assert [(r.deployment_id, r.training_job_id, r.gpu_ms) for r in rows] == [(9, 0, 2000)]
    finally:
        db.close()


def test_fy_trn_019_a_dataset_check_runs_on_the_bytes_alone():
    """FY-TRN-019: the row check on its own (what the upload calls per line): a chat row keeps role and content only;
    an alpaca row without input is two turns; a UTF-8 byte order mark is read."""
    fmt, msgs = ds.read_row(json.dumps({"messages": [{"role": "user", "content": "x", "name": "n"},
                                                     {"role": "assistant", "content": "y"}]}).encode())
    assert fmt == "chat" and msgs == [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}]
    assert ds.read_row(b'\xef\xbb\xbf{"instruction": "a", "output": "b"}') == (
        "alpaca", [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}])
