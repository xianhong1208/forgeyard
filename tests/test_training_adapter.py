"""Fine-tuning, the trained adapter (1.8.1, #41, #578; FY-TRN-045 on).

Expected values come from the requirement (issue #41's decisions and #578): after the trainer exits 0 the agent sends
the adapter to the server; the job succeeds only once the adapter is a catalog entry for the job's base, and fails
with a code when the adapter never arrived or is not one vLLM serves for that base; a deployment of the base serves
it like an adapter from Hugging Face, fetched by the machine from the server; only an agent that trains (1.8.1) gets
such a deployment. No GPU, torch or Docker: the trainer is the small Python program of test_training_dispatch.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import stat

import pytest
from sqlalchemy import select

from forgeyard.config import get_settings
from forgeyard.db import CatalogModel, new_session
from forgeyard.machines.protocol import FEATURE_TRAINING, TRAINING_PATH
from tests.test_lora_adapters import adapter_config, replica
from tests.test_scheduler import deploy
from tests.test_training import TEN, body, people  # noqa: F401  (fixture)
from tests.test_training_dispatch import (MODELS, FakeRelay, _run, a_job, agent, events, job_row, report, send,
                                          sent_adapter, the_replica, tick, training_node, training_replica, weights)
from tests.workload_helpers import make_node

ADAPTERS = MODELS + ("adapters", FEATURE_TRAINING)


def ended(node: int, uid: str) -> None:
    report(node, uid, state="exited", exit_code=0, final=True,
           training={"metrics": [], "checkpoint_step": 3, "result": {"steps": 3, "trained_tokens": 70}})


def catalog(name: str) -> CatalogModel | None:
    db = new_session()
    try:
        return db.scalar(select(CatalogModel).where(CatalogModel.name == name))
    finally:
        db.close()


def folder(public_id: str):
    return get_settings().data_dir / "adapters" / str(job_row(public_id).id)


def code(r) -> str:
    return r.json()["detail"]["code"]


# ------------------------------------------------------------------ the server
def test_fy_trn_045_the_adapter_lands_in_the_catalog_and_the_job_names_it(people, client):  # noqa: F811
    """FY-TRN-045: the machine running a job sends adapter_config.json and adapter_model.safetensors (the answer
    names the size and SHA-256 stored; the files 0600 in a 0700 folder); another machine, a browser, no credential
    and another file name are refused. When the replica ends with exit 0 the job succeeds, its adapter is a catalog
    entry (task adapter, model kind "trained", for the job's base, `<base>-<suffix>-<6 characters of the job>`), the
    job's fine_tuned_model names it and the last event says so."""
    node, cred = training_node("trainer")
    _, other = training_node("z-other")
    job = a_job(people, suffix="SQL_v1")
    tick()
    uid = the_replica(job).uid
    raw = json.dumps(adapter_config()).encode()
    assert send(client, other, uid, "adapter_config.json", raw).status_code == 404
    assert send(client, "nope", uid, "adapter_config.json", raw).status_code == 401
    assert send(client, cred, uid, "adapter_config.json", raw, Origin="https://x").status_code == 403
    assert send(client, cred, uid, "train.jsonl", raw).status_code == 404
    sent_adapter(client, cred, uid)
    d = folder(job)
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE((d / "adapter_model.safetensors").stat().st_mode) == 0o600
    ended(node, uid)
    tick()
    j = job_row(job)
    name = f"qwen3-4b-sql_v1-{job[6:12].lower()}"
    assert j.status == "succeeded" and j.error is None
    m = catalog(name)
    base = catalog("qwen3-4b")
    assert (m.task, m.kind, m.format, m.base_model_id) == ("adapter", "trained", "safetensors", base.id)
    assert m.meta["adapter"]["rank"] == 16 and m.meta["adapter"]["base_model"] == "Qwen/Qwen3-4B"
    assert [(f["path"], f["size"]) for f in m.meta["files"]] == [("adapter_config.json", len(raw)),
                                                                 ("adapter_model.safetensors", len(weights()))]
    got = people.opa.get(f"/api/training/jobs/{job}").json()
    assert got["fine_tuned_model"] == name and got["status"] == "succeeded"
    assert people.opa.get("/api/training/jobs").json()["data"][0]["fine_tuned_model"] == name
    assert name in events(job)[-1].message
    page = people.owner.get(f"/api/models/{name}")
    assert page.status_code == 200 and page.json()["model"]["kind"] == "trained"
    # The job ended: its replica is gone, so nothing more is taken from it.
    assert send(client, cred, uid, "adapter_config.json", raw).status_code == 404


@pytest.mark.parametrize("what,code_", [
    ("nothing", "adapter_missing"),
    ("config only", "adapter_missing"),
    ("upload failed", "training_failed"),
    ("trainer failed", "training_failed"),
    ("dora", "adapter_invalid"),
    ("other base", "adapter_invalid"),
    ("not safetensors", "adapter_invalid"),
    ("config not json", "adapter_invalid"),
])
def test_fy_trn_046_a_job_whose_adapter_cannot_be_served_fails(people, client, what, code_):  # noqa: F811
    """FY-TRN-046: exit 0 without the whole adapter on the server, or with one vLLM would not serve for the job's base
    (a DoRA adapter, one trained on another model, weights that are not safetensors, a config that is not JSON), fails
    the job with its code; so does a replica the agent failed after exit 0 (the adapter could not be sent: its reason
    is the job's), and a trainer that failed after sending files. No catalog entry is made, and the files sent are
    removed."""
    node, cred = training_node("trainer")
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    if what == "config only":
        assert send(client, cred, uid, "adapter_config.json", json.dumps(adapter_config()).encode()).status_code == 200
    elif what in ("upload failed", "trainer failed"):
        sent_adapter(client, cred, uid)
    elif what == "dora":
        sent_adapter(client, cred, uid, adapter_config(use_dora=True))
    elif what == "other base":
        sent_adapter(client, cred, uid, adapter_config(base_model_name_or_path="Qwen/Qwen3-0.6B"))
    elif what == "not safetensors":
        sent_adapter(client, cred, uid, data=b"\x00" * 64)
    elif what == "config not json":
        sent_adapter(client, cred, uid)
        (folder(job) / "adapter_config.json").write_text("{not json")
    if what == "upload failed":
        report(node, uid, state="failed", exit_code=0, final=True, reason="could not send the adapter's x: refused")
    elif what == "trainer failed":
        report(node, uid, state="failed", exit_code=1, final=True)
    else:
        ended(node, uid)
    tick()
    j = job_row(job)
    assert j.status == "failed" and j.error["code"] == code_ and j.adapter_model_id is None
    db = new_session()
    try:
        assert db.scalars(select(CatalogModel).where(CatalogModel.kind == "trained")).all() == []
    finally:
        db.close()
    assert not folder(job).exists()
    assert events(job)[-1].level == "error"
    if what == "upload failed":
        assert j.error["message"].startswith("could not send the adapter's x")


def test_fy_trn_047_an_upload_is_refused_when_it_is_not_the_whole_file_or_the_disk_is_full(people, client,  # noqa: F811
                                                                                          monkeypatch):
    """FY-TRN-047: a body longer or shorter than its Content-Length is refused and leaves no file; a disk without
    room for the file (and a margin) answers 507; a cancelled job takes no adapter, even while its replica is still
    there."""
    from forgeyard.training import adapters as trained

    node, cred = training_node("trainer")
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    path = f"{TRAINING_PATH}/{uid}/adapter/adapter_model.safetensors"
    auth = {"Authorization": f"Bearer {cred}"}

    def chunks(n):
        yield b"x" * n

    short = client.post(path, content=chunks(10), headers={**auth, "Content-Length": "20"})
    assert short.status_code == 400 and code(short) == "wrong_length"
    long_ = client.post(path, content=chunks(30), headers={**auth, "Content-Length": "20"})
    assert long_.status_code == 400 and code(long_) == "wrong_length"
    assert not (folder(job) / "adapter_model.safetensors").exists()
    assert list(folder(job).iterdir()) == []
    monkeypatch.setattr(trained, "room_for", lambda length: False)
    full = send(client, cred, uid, "adapter_model.safetensors", weights())
    assert full.status_code == 507 and code(full) == "server_disk_full"
    monkeypatch.undo()
    assert people.opa.post(f"/api/training/jobs/{job}/cancel").status_code == 200
    late = send(client, cred, uid, "adapter_model.safetensors", weights())   # before the round removes the replica
    assert late.status_code == 404 and code(late) == "not_wanted"


def test_fy_trn_048_a_deployment_serves_the_trained_adapter_from_the_server(people, client):  # noqa: F811
    """FY-TRN-048: a vLLM deployment of the base with the trained adapter: the replica's model block names it as
    trained, with the server path and both files' sizes and SHA-256, and vLLM gets it by name; the machine running
    that replica fetches each file (another machine gets 404); a machine whose agent does not train (before 1.8.1)
    is not a place for it, and says why. The adapter cannot be downloaded ahead; once the deployment is gone,
    removing the catalog entry removes its files from the server."""
    node, cred = training_node("trainer", features=ADAPTERS, gpus=True)
    _, other = training_node("z-bystander", features=ADAPTERS)
    job = a_job(people)
    tick()
    uid = the_replica(job).uid
    sent_adapter(client, cred, uid)
    ended(node, uid)
    tick()
    name = people.opa.get(f"/api/training/jobs/{job}").json()["fine_tuned_model"]
    m = catalog(name)
    old = make_node("old", allowlist=[4], features=MODELS + ("adapters",))
    r = people.owner.post("/api/deployments", json={"name": "chat4b", "model": "qwen3-4b", "recipe": "vllm",
                                                    "params": {"context": 4096}, "adapters": [{"model": name}],
                                                    "machine_id": old})
    assert r.status_code == 409, r.text
    said = next(x for x in r.json()["detail"]["machines"] if x["name"] == "old")
    assert said["fits"] is False and "adapters made by training jobs" in said["reason"]
    deploy(people.owner, "chat4b", "qwen3-4b", "vllm", params={"context": 4096},
           adapters=[{"model": name, "served_name": "sql"}])
    rep = replica("chat4b")
    assert rep.node_id == node
    path = f"{TRAINING_PATH}/adapter/{m.id}"
    assert rep.model["adapters"] == [{"name": "sql", "kind": "trained", "format": "safetensors", "file": None,
                                      "path": path, "files": [{k: f[k] for k in ("path", "size", "sha256")}
                                                              for f in m.meta["files"]]}]
    assert "sql=${ADAPTER_PATH_0}" in rep.spec["runtime"]["args"]
    got = client.get(f"{path}/adapter_model.safetensors", headers={"Authorization": f"Bearer {cred}"})
    assert got.status_code == 200 and got.content == weights()
    assert client.get(f"{path}/adapter_model.safetensors",
                      headers={"Authorization": f"Bearer {other}"}).status_code == 404
    assert client.get(f"{path}/adapter_model.safetensors").status_code == 401
    (folder(job) / "notes.txt").write_text("not the adapter")   # only the adapter's two files are served
    assert client.get(f"{path}/notes.txt", headers={"Authorization": f"Bearer {cred}"}).status_code == 404
    db = new_session()
    try:   # another trained adapter (its files where the first one's are): not served to this machine
        other_m = CatalogModel(name="unserved", source="trained://x", kind="trained", format="safetensors",
                               task="adapter", meta=dict(m.meta), engine_args={}, size_bytes=1, base_model_id=m.base_model_id)
        db.add(other_m)
        db.commit()
        other_id = other_m.id
    finally:
        db.close()
    assert client.get(f"{TRAINING_PATH}/adapter/{other_id}/adapter_model.safetensors",
                      headers={"Authorization": f"Bearer {cred}"}).status_code == 404
    db = new_session()
    try:
        db.delete(db.get(CatalogModel, other_id))
        db.commit()
    finally:
        db.close()
    ahead = people.owner.post("/api/downloads", json={"model_id": m.id, "machine_ids": [node]})
    assert ahead.status_code == 422 and code(ahead) == "trained_adapter"
    dep_id = people.owner.get("/api/deployments").json()["deployments"][0]["id"]
    assert people.owner.delete(f"/api/deployments/{dep_id}").status_code == 200
    assert folder(job).is_dir()
    assert people.owner.delete(f"/api/models/{m.id}").status_code == 200
    assert not folder(job).exists()
    assert people.opa.get(f"/api/training/jobs/{job}").json()["fine_tuned_model"] is None


# ------------------------------------------------------------------ the agent
def test_fy_trn_049_the_agent_sends_the_adapter_before_it_reports_the_end(tmp_path, monkeypatch):
    """FY-TRN-049: after the trainer exits 0 the agent sends out/adapter's two files to the replica's upload path,
    then reports the replica exited; a server that stores other bytes (after the retries), or a trainer that exits 0
    without an adapter, fails the replica with the reason."""
    from forgeyard.agent.workloads import training as agent_training

    monkeypatch.setattr(agent_training, "UPLOAD_WAIT", 0.0)
    data = body(TEN)
    files = {f"{TRAINING_PATH}/{'t1' * 8}/train.jsonl": data}
    relay = FakeRelay(files)
    sup, _ = agent(tmp_path / "a", relay)
    out = asyncio.run(_run(sup, training_replica(tmp_path / "a", data)))
    assert out["state"] == "exited" and out["exit_code"] == 0, out
    up = f"{TRAINING_PATH}/{'t1' * 8}/adapter"
    assert sorted(relay.posted) == [f"{up}/adapter_config.json", f"{up}/adapter_model.safetensors"]
    assert json.loads(relay.posted[f"{up}/adapter_config.json"])["peft_type"] == "LORA"

    liar = FakeRelay(files, answer={"size": 1, "sha256": "0" * 64})
    sup, _ = agent(tmp_path / "b", liar)
    out = asyncio.run(_run(sup, training_replica(tmp_path / "b", data)))
    assert out["state"] == "failed" and "stored another adapter_config.json" in out["reason"], out
    assert liar.tries == 3

    none = FakeRelay(files)
    sup, _ = agent(tmp_path / "c", none)
    out = asyncio.run(_run(sup, training_replica(tmp_path / "c", data, adapter=False)))
    assert out["state"] == "failed" and "without adapter/adapter_config.json" in out["reason"], out
    assert none.posted == {}


def trained_block(cfg: bytes, w: bytes, model_id: int = 7) -> dict:
    return {"kind": "trained", "name": "sql", "format": "safetensors", "file": None,
            "path": f"{TRAINING_PATH}/adapter/{model_id}",
            "files": [{"path": "adapter_config.json", "size": len(cfg), "sha256": hashlib.sha256(cfg).hexdigest()},
                      {"path": "adapter_model.safetensors", "size": len(w), "sha256": hashlib.sha256(w).hexdigest()}]}


def test_fy_trn_050_the_agent_fetches_a_trained_adapter_from_the_server(tmp_path):
    """FY-TRN-050: the agent takes a trained adapter only with a path on the server's adapter endpoint and both files,
    each with a size and SHA-256; it fetches them from the server into its cache (readable by the engine's account),
    once, and refuses files that do not match their SHA-256."""
    from forgeyard.agent.models import CacheError, ModelCache, validate_model

    cfg, w = json.dumps(adapter_config()).encode(), weights()
    block = trained_block(cfg, w)
    base = {"kind": "local", "format": "safetensors", "file": None, "path": str(tmp_path / "base")}
    (tmp_path / "base").mkdir()
    checked = validate_model({**base, "adapters": [block]}, [str(tmp_path)])["adapters"][0]
    assert checked["kind"] == "trained" and checked["name"] == "sql"
    f0 = block["files"][0]
    for bad in ({**block, "kind": "local", "path": str(tmp_path / "base")}, {**block, "path": "/etc"}, {**block, "path": f"{TRAINING_PATH}/adapter/7/../../x"},
                {**block, "files": block["files"][:1]}, {**block, "files": [{**f0, "sha256": "x"}, block["files"][1]]},
                {**block, "files": [{**f0, "path": "../a"}, block["files"][1]]},
                {**block, "files": [{**f0, "size": -1}, block["files"][1]]}):
        with pytest.raises(CacheError):
            validate_model({**base, "adapters": [bad]}, [str(tmp_path)])
    relay = FakeRelay({f"{block['path']}/adapter_config.json": cfg, f"{block['path']}/adapter_model.safetensors": w})
    cache = ModelCache(tmp_path / "cache")
    cache.relay_client = relay
    old = os.umask(0o077)   # an agent started with a strict umask: the engine's account must still read the files
    try:
        paths = cache.ensure_model(checked)
    finally:
        os.umask(old)
    d = tmp_path / "cache" / paths["path"].split("/cache/", 1)[1]
    assert (d / "adapter_model.safetensors").read_bytes() == w and (d / "adapter_config.json").read_bytes() == cfg
    assert stat.S_IMODE((d / "adapter_model.safetensors").stat().st_mode) == 0o644
    assert paths["mount"] == paths["path"]
    cache.ensure_model(checked)
    assert len(relay.asked) == 2   # the second time from the cache
    bad = validate_model({**base, "adapters": [trained_block(cfg, w + b"!", 8)]}, [str(tmp_path)])["adapters"][0]
    relay.files[f"{TRAINING_PATH}/adapter/8/adapter_config.json"] = cfg
    relay.files[f"{TRAINING_PATH}/adapter/8/adapter_model.safetensors"] = w
    with pytest.raises(CacheError, match="SHA-256"):
        cache.ensure_model(bad)
    assert not cache.is_cached(bad)


def test_fy_trn_051_the_adapters_name_is_unique_and_fits(people):  # noqa: F811
    """FY-TRN-051: the catalog name is `<base>-<suffix or ft>-<6 characters of the job>`, lower case, with characters a
    model name cannot hold replaced, the suffix cut to 32; a name already taken gets `-2`; a long base name is cut so the
    whole fits in 64 characters."""
    from forgeyard.db import TrainingJob
    from forgeyard.training import adapters as trained
    from tests.model_helpers import add_catalog

    db = new_session()
    try:
        base = db.scalar(select(CatalogModel).where(CatalogModel.name == "qwen3-4b"))
        job = TrainingJob(public_id="ftjob-AbCdEf123", suffix="My Run!")
        assert trained.model_name(db, job, base) == "qwen3-4b-my-run-abcdef"
        assert trained.model_name(db, TrainingJob(public_id="ftjob-ZZZZZZ9", suffix=None), base) == "qwen3-4b-ft-zzzzzz"
    finally:
        db.close()
    add_catalog("qwen3-4b-my-run-abcdef", {"kind": "hf", "repo": "x/y", "format": "safetensors"}, task="chat",
                fmt="safetensors", source="hf://x/y")
    db = new_session()
    try:
        base = db.scalar(select(CatalogModel).where(CatalogModel.name == "qwen3-4b"))
        assert trained.model_name(db, TrainingJob(public_id="ftjob-AbCdEf123", suffix="My Run!"), base) == \
            "qwen3-4b-my-run-abcdef-2"
        long_base = CatalogModel(name="b" * 64)
        name = trained.model_name(db, TrainingJob(public_id="ftjob-AbCdEf123", suffix="s" * 64), long_base)
        tail = "-" + "s" * 32 + "-abcdef"
        assert name == "b" * (64 - len(tail)) + tail
        from forgeyard.api.models import MODEL_NAME_RE

        assert MODEL_NAME_RE.match(name), name
    finally:
        db.close()
