"""LoRA adapters (1.7.2, #471): a catalog entry of its own for a base model, served by a deployment of that base under
its own name and route; what the engine is started with, what the agent fetches and mounts, and what an older agent
gets (FY-LORA-*)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from forgeyard.config import get_settings
from forgeyard.db import AuditEvent, CatalogModel, GatewayRoute, Replica, Workload, new_session
from forgeyard.gateway.usage import recorder
from tests.conftest import server_stopped
from tests.gateway_helpers import FakeEngine, api_client, make_ready, new_key
from tests.model_helpers import FakeHF, Repo, add_catalog, qwen4b_repo, safetensors_bytes
from tests.test_scheduler import MODELS, deploy, seed_catalog
from tests.workload_helpers import make_node

ADAPTERS = MODELS + ("replica_keys", "adapters")
SQL_REV = "5" * 40
CHAT_REV = "6" * 40
# Qwen3-4B (tests/fixtures/models/qwen3-4b.config.json): hidden 2560, 36 layers, 32 heads and 8 KV heads of 128,
# MLP 9728. One slot of rank r holds r x 36 x (7 x 2560 + 2 x 4096 + 2 x 1024 + 3 x 9728) values of 2 bytes.
QWEN4B_SLOT_PER_RANK = 36 * (7 * 2560 + 2 * 4096 + 2 * 1024 + 3 * 9728) * 2


def adapter_config(**over) -> dict:
    return {"peft_type": "LORA", "r": 16, "lora_alpha": 32, "target_modules": ["q_proj", "v_proj"], "bias": "none",
            "base_model_name_or_path": "Qwen/Qwen3-4B", "task_type": "CAUSAL_LM", **over}


def adapter_repo(repo_id: str, sha: str, **over) -> Repo:
    header = {"base_model.model.model.layers.0.self_attn.q_proj.lora_A.weight":
              {"dtype": "BF16", "shape": [16, 2560], "data_offsets": [0, 64]}}
    return Repo(repo_id, sha, {"adapter_config.json": json.dumps(adapter_config(**over)).encode(),
                               "adapter_model.safetensors": safetensors_bytes(header, bytes(64)),
                               "README.md": b"---\nlibrary_name: peft\n---\n"})


@pytest.fixture()
def hf(monkeypatch):
    server = FakeHF(qwen4b_repo(), adapter_repo("acme/qwen3-4b-sql", SQL_REV),
                    adapter_repo("acme/qwen3-0.6b-chat", CHAT_REV, base_model_name_or_path="Qwen/Qwen3-0.6B"),
                    adapter_repo("acme/dora", "7" * 40, use_dora=True),
                    adapter_repo("acme/big", "8" * 40, r=1024))
    monkeypatch.setenv("HF_ENDPOINT", server.url)
    monkeypatch.setenv("MODEL_ALLOW_PRIVATE_HOSTS", "true")
    get_settings.cache_clear()
    yield server
    server.close()


def add_adapter(name: str, base: str, rank: int = 16, repo: str = "acme/lora") -> int:
    """A catalog adapter straight in the database, as adding it from Hugging Face makes it."""
    db = new_session()
    try:
        base_id = db.scalar(select(CatalogModel.id).where(CatalogModel.name == base))
    finally:
        db.close()
    mid = add_catalog(name, {"kind": "hf", "repo": f"{repo}-{name}", "ref": "main", "revision": "9" * 40,
                             "format": "safetensors",
                             "adapter": {"peft_type": "LORA", "rank": rank, "base_model": "Qwen/Qwen3-4B"},
                             "files": [{"path": "adapter_config.json", "size": 700, "oid": "1" * 40},
                                       {"path": "adapter_model.safetensors", "size": 66_000_000, "sha256": "2" * 64}],
                             "size_bytes": 66_000_700},
                      task="adapter", fmt="safetensors", source=f"hf://{repo}-{name}")
    db = new_session()
    try:
        db.get(CatalogModel, mid).base_model_id = base_id
        db.commit()
    finally:
        db.close()
    return mid


def replica(workload: str) -> Replica:
    db = new_session()
    try:
        return db.scalar(select(Replica).join(Workload).where(Workload.name == workload))
    finally:
        db.close()


def adapter_routes() -> dict[str, tuple]:
    db = new_session()
    try:
        return {r.served_name: (r.adapter_deployment_id, r.adapter_id, [(t.deployment_id, t.upstream_model)
                                                                       for t in r.targets])
                for r in db.scalars(select(GatewayRoute).where(GatewayRoute.adapter_id.is_not(None))).all()}
    finally:
        db.close()


def code(r) -> str:
    return r.json()["detail"]["code"]


def test_fy_lora_001_an_adapter_is_added_for_its_base_model(owner, hf):
    """FY-LORA-001: inspecting a PEFT repository says it is a LoRA adapter and which catalog models it fits; it is added
    for the catalog model of the repository its adapter_config.json names, and refused for another one, without a base,
    as another task, or when vLLM would not load it (DoRA, a rank above 512). A base with adapters stays in the catalog
    until they are removed; an adapter never changes task."""
    base = owner.post("/api/models", json={"name": "qwen3-4b", "source": "hf://Qwen/Qwen3-4B"}).json()["model"]
    r = owner.post("/api/models/inspect", json={"source": "hf://acme/qwen3-4b-sql"})
    assert r.status_code == 200, r.text
    assert r.json()["meta"]["adapter"]["rank"] == 16 and r.json()["bases"] == ["qwen3-4b"]
    assert r.json()["recipes"] == [] and r.json()["suggestion"] is None
    r = owner.post("/api/models", json={"name": "sql", "source": "hf://acme/qwen3-4b-sql", "task": "adapter"})
    assert r.status_code == 422 and code(r) == "adapter_base_required"
    r = owner.post("/api/models", json={"name": "sql", "source": "hf://acme/qwen3-4b-sql", "task": "chat",
                                        "base": "qwen3-4b"})
    assert r.status_code == 422 and code(r) == "is_an_adapter"
    r = owner.post("/api/models", json={"name": "sql", "source": "hf://acme/qwen3-4b-sql", "base": "nope"})
    assert r.status_code == 404 and code(r) == "base_not_found"
    r = owner.post("/api/models", json={"name": "other", "source": "hf://acme/qwen3-0.6b-chat", "base": "qwen3-4b"})
    assert r.status_code == 422 and code(r) == "adapter_base_mismatch"
    # A catalog entry of the same repository that is not a chat model is not a base.
    db = new_session()
    try:
        row = db.get(CatalogModel, base["id"])
        db.add(CatalogModel(name="qwen3-4b-embed", source=row.source, revision=row.revision, ref=row.ref, kind=row.kind,
                            format="safetensors", task="embed", size_bytes=row.size_bytes, meta=dict(row.meta or {})))
        db.commit()
    finally:
        db.close()
    assert owner.post("/api/models/inspect", json={"source": "hf://acme/qwen3-4b-sql"}).json()["bases"] == ["qwen3-4b"]
    r = owner.post("/api/models", json={"name": "sql", "source": "hf://acme/qwen3-4b-sql", "base": "qwen3-4b-embed"})
    assert r.status_code == 422 and code(r) == "adapter_base_mismatch"
    for repo in ("acme/dora", "acme/big"):
        r = owner.post("/api/models", json={"name": "x", "source": f"hf://{repo}", "base": "qwen3-4b"})
        assert r.status_code == 422 and code(r) == "cannot_inspect", repo
    r = owner.post("/api/models", json={"name": "sql", "source": "hf://acme/qwen3-4b-sql", "base": "qwen3-4b"})
    assert r.status_code == 201, r.text
    sql = r.json()["model"]
    assert sql["task"] == "adapter" and sql["base"] == {"id": base["id"], "name": "qwen3-4b"}
    assert sql["adapter"]["rank"] == 16 and sql["recipes"] == [] and sql["revision"] == SQL_REV
    assert [f["path"] for f in hf_files("sql")] == ["adapter_config.json", "adapter_model.safetensors"]
    r = owner.delete(f"/api/models/{base['id']}")
    assert r.status_code == 409 and code(r) == "base_has_adapters" and "sql" in r.json()["detail"]["message"]
    assert code(owner.patch(f"/api/models/{sql['id']}", json={"task": "chat"})) == "bad_task"
    assert code(owner.patch(f"/api/models/{base['id']}", json={"task": "adapter"})) == "bad_task"
    assert owner.delete(f"/api/models/{sql['id']}").status_code == 200
    assert owner.delete(f"/api/models/{base['id']}").status_code == 200


def hf_files(name: str) -> list[dict]:
    db = new_session()
    try:
        return db.scalar(select(CatalogModel).where(CatalogModel.name == name)).meta["files"]
    finally:
        db.close()


def test_fy_lora_002_a_deployment_serves_each_adapter_under_its_own_name(owner):
    """FY-LORA-002: a vLLM deployment of the base with two adapters: a route per adapter whose local target asks the
    deployment's replicas for the adapter by name; vLLM starts with --enable-lora, as many slots as adapters at the
    smallest rank it takes that holds both, and one name=path per adapter (the agent fills in the paths); the replica
    gets each adapter to fetch; the estimate reserves the slots."""
    seed_catalog()
    add_adapter("sql", "qwen3-4b", rank=16)
    add_adapter("legal", "qwen3-4b", rank=8)
    make_node("a100", allowlist=[4, 5], features=ADAPTERS)
    plain = owner.post("/api/deployments/estimate", json={"name": "c", "model": "qwen3-4b", "recipe": "vllm",
                                                         "params": {"context": 4096}}).json()["estimate"]
    d = deploy(owner, "chat4b", "qwen3-4b", "vllm", params={"context": 4096},
               adapters=[{"model": "sql"}, {"model": "legal", "served_name": "legal-v2"}])["deployment"]
    assert [(a["served_name"], a["model"]["name"], a["rank"]) for a in d["adapters"]] == [
        ("sql", "sql", 16), ("legal-v2", "legal", 8)]
    assert adapter_routes() == {"sql": (d["id"], d_model_id("sql"), [(d["id"], "sql")]),
                                "legal-v2": (d["id"], d_model_id("legal"), [(d["id"], "legal-v2")])}
    lora = next(p for p in d["estimate"]["parts"] if p["label"] == "LoRA adapters")
    assert lora["bytes"] == 2 * 16 * QWEN4B_SLOT_PER_RANK == 132_120_576
    assert d["estimate"]["per_gpu"] == plain["per_gpu"] + lora["bytes"]
    r = replica("chat4b")
    args = r.spec["runtime"]["args"]
    at = args.index("--enable-lora")
    assert args[at:] == ["--enable-lora", "--max-loras", "2", "--max-lora-rank", "16", "--lora-modules",
                         "sql=${ADAPTER_PATH_0}", "legal-v2=${ADAPTER_PATH_1}"]
    assert [(a["name"], a["repo"], a["revision"]) for a in r.model["adapters"]] == [
        ("sql", "acme/lora-sql", "9" * 40), ("legal-v2", "acme/lora-legal", "9" * 40)]
    assert r.vram == d["estimate"]["per_gpu"]
    plain_dep = deploy(owner, "plain4b", "qwen3-4b", "vllm", params={"context": 4096})
    assert "--enable-lora" not in replica("plain4b").spec["runtime"]["args"] and "adapters" not in replica("plain4b").model
    assert plain_dep["deployment"]["adapters"] == []
    added = [e for e in audit("deployment.created") if e["target"] == "chat4b"][0]
    assert added["adapters"] == ["sql=sql", "legal=legal-v2"]
    page = owner.get("/api/models/sql").json()
    assert page["model"]["deployments"] == 1 and [x["name"] for x in page["deployments"]] == ["chat4b"]


def d_model_id(name: str) -> int:
    db = new_session()
    try:
        return db.scalar(select(CatalogModel.id).where(CatalogModel.name == name))
    finally:
        db.close()


def audit(action: str) -> list[dict]:
    db = new_session()
    try:
        return [e.detail | {"target": e.target} for e in db.scalars(select(AuditEvent).where(AuditEvent.action == action))]
    finally:
        db.close()


@pytest.mark.parametrize("body,status,want", [
    ({"model": "qwen3-1.7b-gguf", "recipe": "llama-cpp", "adapters": [{"model": "sql"}]}, 422, "adapters_not_supported"),
    ({"adapters": [{"model": "small"}]}, 422, "adapter_base_mismatch"),
    ({"adapters": [{"model": "qwen3-embedding-0.6b"}]}, 422, "not_an_adapter"),
    ({"adapters": [{"model": "nope"}]}, 404, "model_not_found"),
    ({"adapters": [{"model": "sql"}, {"model": "sql", "served_name": "sql2"}]}, 422, "duplicate_adapter"),
    ({"adapters": [{"model": "sql", "served_name": "bad name"}]}, 422, "bad_served_name"),
    ({"adapters": [{"model": "sql", "served_name": "chat4b"}]}, 409, "served_name_taken"),
    ({"adapters": [{"model": "sql", "served_name": "taken"}]}, 409, "served_name_taken"),
    ({"adapters": [{"model": "sql"}, {"model": "legal", "served_name": "sql"}]}, 409, "served_name_taken"),
])
def test_fy_lora_003_what_a_deploy_with_adapters_refuses(owner, body, status, want):
    """FY-LORA-003: adapters only on an engine that serves them, only the base's own, only adapters, each once, each
    under a valid model name of its own; nothing is created when refused."""
    seed_catalog()
    add_adapter("sql", "qwen3-4b")
    add_adapter("legal", "qwen3-4b")
    add_adapter("small", "qwen3-1.7b-gguf")
    make_node("a100", allowlist=[4], features=ADAPTERS)
    deploy(owner, "taken", "qwen3-embedding-0.6b", "vllm-pooling", wait=True)
    r = owner.post("/api/deployments", json={"name": "chat4b", "model": "qwen3-4b", "recipe": "vllm", **body})
    assert r.status_code == status and code(r) == want, r.text
    assert adapter_routes() == {} and all(d["name"] != "chat4b" for d in owner.get("/api/deployments").json()["deployments"])


def test_fy_lora_004_a_change_adds_and_removes_adapters_and_restarts(owner):
    """FY-LORA-004: a change that adds an adapter says first that the replica restarts (dry run, nothing saved), then
    adds its route and restarts the replica with it; one that keeps the list restarts nothing; removing one deletes its
    route, and keys that named it no longer reach it."""
    seed_catalog()
    add_adapter("sql", "qwen3-4b")
    add_adapter("legal", "qwen3-4b", rank=32)
    make_node("a100", allowlist=[4], features=ADAPTERS)
    d = deploy(owner, "chat4b", "qwen3-4b", "vllm", params={"context": 4096}, adapters=[{"model": "sql"}])["deployment"]
    gen = replica("chat4b").generation
    want = [{"model": "sql"}, {"model": "legal"}]
    dry = owner.patch(f"/api/deployments/{d['id']}", json={"adapters": want, "dry_run": True}).json()
    assert dry["restart"] == "all" and dry["changes"]["adapters"] == {"before": ["sql"], "after": ["sql", "legal"]}
    assert set(adapter_routes()) == {"sql"} and replica("chat4b").generation == gen
    out = owner.patch(f"/api/deployments/{d['id']}", json={"adapters": want}).json()
    assert [a["served_name"] for a in out["deployment"]["adapters"]] == ["sql", "legal"]
    assert set(adapter_routes()) == {"sql", "legal"}
    r = replica("chat4b")
    assert r.generation == gen + 1 and "--max-lora-rank" in r.spec["runtime"]["args"]
    assert r.spec["runtime"]["args"][r.spec["runtime"]["args"].index("--max-lora-rank") + 1] == "32"
    same = owner.patch(f"/api/deployments/{d['id']}", json={"adapters": want, "dry_run": True}).json()
    assert same["restart"] == "none" and "adapters" not in same["changes"]
    sql_route = adapter_routes()["sql"]
    out = owner.patch(f"/api/deployments/{d['id']}", json={"adapters": [{"model": "legal"}]}).json()
    assert out["restart"] == "all" and set(adapter_routes()) == {"legal"} and sql_route[0] == d["id"]
    events = owner.get(f"/api/deployments/{d['id']}").json()["events"]
    assert any("LoRA adapters sql, legal → legal" in e["message"] for e in events)
    r = owner.patch(f"/api/deployments/{d['id']}", json={"adapters": [{"model": "small-x"}]})
    assert r.status_code == 404 and set(adapter_routes()) == {"legal"}


def test_fy_lora_005_adapter_routes_belong_to_the_deployment(owner):
    """FY-LORA-005: an adapter's route cannot be deleted on its own; changing its tiers keeps it asking the engine for
    the adapter; an adapter that a deployment serves stays in the catalog; deleting the deployment deletes its adapter
    routes, after which the adapter can be removed."""
    seed_catalog()
    sql_id = add_adapter("sql", "qwen3-4b")
    make_node("a100", allowlist=[4], features=ADAPTERS)
    d = deploy(owner, "chat4b", "qwen3-4b", "vllm", params={"context": 4096}, adapters=[{"model": "sql"}])["deployment"]
    route = next(r for r in owner.get("/api/routes").json()["routes"] if r["served_name"] == "sql")
    assert route["adapter"] == {"id": sql_id, "name": "sql", "deployment_id": d["id"]}
    r = owner.delete(f"/api/routes/{route['id']}")
    assert r.status_code == 409 and code(r) == "adapter_route"
    r = owner.put(f"/api/routes/{route['id']}", json={"targets": [{"kind": "local", "tier": 0, "deployment_id": d["id"],
                                                                   "weight": 2}], "wait_ms": 500})
    assert r.status_code == 200, r.text
    assert adapter_routes()["sql"][2] == [(d["id"], "sql")]
    detail = owner.get(f"/api/deployments/{d['id']}").json()["deployment"]
    assert detail["also_in"] == [] and detail["route"]["served_name"] == "chat4b"
    r = owner.delete(f"/api/models/{sql_id}")
    assert r.status_code == 409 and code(r) == "model_in_use" and "chat4b" in r.json()["detail"]["message"]
    assert owner.delete(f"/api/deployments/{d['id']}").status_code == 200
    assert adapter_routes() == {}
    assert owner.delete(f"/api/models/{sql_id}").status_code == 200


def test_fy_lora_006_an_agent_without_adapters_never_gets_the_replica(owner):
    """FY-LORA-006: a machine whose agent does not fetch adapters (before 1.7.2) is not a place for a deployment with
    adapters, and says why; it still takes the same model without adapters. An agent's hello that declares
    `runtime_info.adapters` is the feature "adapters"."""
    from forgeyard.machines.messages import HelloIn

    seed_catalog()
    add_adapter("sql", "qwen3-4b")
    make_node("old", allowlist=[4], features=MODELS + ("replica_keys",))
    r = owner.post("/api/deployments", json={"name": "chat4b", "model": "qwen3-4b", "recipe": "vllm",
                                             "params": {"context": 4096}, "adapters": [{"model": "sql"}]})
    assert r.status_code == 409, r.text
    old = next(m for m in r.json()["detail"]["machines"] if m["name"] == "old")
    assert old["fits"] is False and "cannot fetch LoRA adapters" in old["reason"]
    deploy(owner, "plain", "qwen3-4b", "vllm", params={"context": 4096})
    assert replica("plain").node_id is not None
    hello = {"v": 1, "type": "hello", "agent_version": "1.7.2", "inventory": {"accelerators": [], "collectors": {}},
             "features": ["workloads", "models"], "runtime_info": {"adapters": True}}
    assert "adapters" in HelloIn.model_validate(hello).features
    assert "adapters" not in HelloIn.model_validate({**hello, "runtime_info": {}}).features


def test_fy_lora_007_the_gateway_serves_each_adapter_by_its_own_name(owner):
    """FY-LORA-007: a request for an adapter's name reaches the deployment's replica asking for the adapter, the base
    name still reaches the base; /v1/models lists both; usage is counted per name and for the deployment; a key that
    may use only the adapter cannot use the base."""
    seed_catalog()
    add_adapter("sql", "qwen3-4b")
    gpu = make_node("a100", allowlist=[4], features=ADAPTERS)
    engine = FakeEngine("vllm", "secret-v")
    try:
        d = deploy(owner, "chat4b", "qwen3-4b", "vllm", params={"context": 4096},
                   adapters=[{"model": "sql"}])["deployment"]
        api = api_client(owner, new_key(owner, "all")["key"])
        # No replica ready yet: the refusal on the adapter's name is counted for the deployment too.
        early = api.post("/v1/chat/completions", json={"model": "sql", "messages": [{"role": "user", "content": "hi"}]})
        assert early.status_code == 503, early.text
        make_ready("chat4b", [(gpu, engine.port, engine.secret)])
        for name in ("sql", "chat4b", "sql"):
            r = api.post("/v1/chat/completions", json={"model": name, "messages": [{"role": "user", "content": "hi"}]})
            assert r.status_code == 200, r.text
        assert [p["body"]["model"] for p in engine.posts("/v1/chat/completions")] == ["sql", "chat4b", "sql"]
        assert {"sql", "chat4b"} <= {m["id"] for m in api.get("/v1/models").json()["data"]}
        recorder.flush()
        rows = {r["id"]: r for r in owner.get("/api/usage?group=model").json()["rows"]}
        assert rows["sql"]["requests"] == 3 and rows["chat4b"]["requests"] == 1
        detail = owner.get(f"/api/deployments/{d['id']}").json()["deployment"]
        assert (detail["usage"]["total"]["requests"], detail["usage"]["total"]["errors"]) == (4, 1)
        only = api_client(owner, new_key(owner, "sql-only", models=["sql"])["key"])
        ok = only.post("/v1/chat/completions", json={"model": "sql", "messages": [{"role": "user", "content": "x"}]})
        no = only.post("/v1/chat/completions", json={"model": "chat4b", "messages": [{"role": "user", "content": "x"}]})
        assert ok.status_code == 200 and no.status_code == 404
        assert [m["id"] for m in only.get("/v1/models").json()["data"]] == ["sql"]
    finally:
        engine.close()


# ------------------------------------------------------------------ the agent
def test_fy_lora_008_the_agent_checks_and_places_the_adapters():
    """FY-LORA-008: the agent takes Hugging Face adapters with a valid name only; a container gets each adapter's
    directory read-only at /models/adapters/<i> and its path in the arguments, a process the cache directory; without
    every adapter in the cache the engine is not started."""
    from forgeyard.agent.models import CacheError, validate_model
    from forgeyard.agent.workloads import plan
    from forgeyard.agent.workloads.container import adapter_mounts
    from forgeyard.agent.workloads.records import Record
    from forgeyard.agent.workloads.runtime import StartError

    file = {"path": "adapter_model.safetensors", "size": 10, "sha256": "a" * 64}
    base = {"kind": "hf", "repo": "Qwen/Qwen3-4B", "revision": "1" * 40, "files": [file]}
    sql = {"name": "sql", "kind": "hf", "repo": "acme/sql", "revision": "2" * 40, "files": [file]}
    model = validate_model({**base, "adapters": [sql]}, [])
    assert [(a["name"], a["repo"]) for a in model["adapters"]] == [("sql", "acme/sql")]
    for bad in ({**sql, "name": "a=b"}, {**sql, "name": "two words"}, {**sql, "kind": "local", "path": "/srv/x"},
                {**sql, "adapters": [sql]}, {**sql, "revision": "main"}):
        with pytest.raises(CacheError):
            validate_model({**base, "adapters": [bad]}, ["/srv"])
    with pytest.raises(CacheError):
        validate_model({**base, "adapters": [sql] * 17}, [])
    values = plan.model_values({}, container=True, model=model, bind="0.0.0.0")
    assert values["ADAPTER_PATH_0"] == f"/models/adapters/0/snapshots/{'2' * 40}"
    host = {"path": "/cache/hub/models--acme--sql/snapshots/" + "2" * 40, "mount": "/cache/hub/models--acme--sql"}
    proc = plan.model_values({"path": "/cache/base"}, container=False, model=model, bind="127.0.0.1",
                             adapter_paths=[host])
    assert proc["ADAPTER_PATH_0"] == host["path"]
    assert plan.substitute(["sql=${ADAPTER_PATH_0}", "${ADAPTER_PATH_X}"], {}, values) == [
        f"sql=/models/adapters/0/snapshots/{'2' * 40}", "${ADAPTER_PATH_X}"]
    rec = Record("r1", 1, "chat", 0, "service", "container", {}, model=model)
    with pytest.raises(StartError):
        adapter_mounts(rec)   # not fetched yet
    rec.adapter_paths = [{"path": str(Path("/") / "nowhere"), "mount": "/nowhere-at-all"}]
    with pytest.raises(StartError):
        adapter_mounts(rec)


def test_fy_lora_009_the_agent_fetches_each_adapter_beside_the_model(tmp_path, monkeypatch):
    """FY-LORA-009: before a model replica starts, its adapters are downloaded into the model cache with the model's
    token and checked like the model; the container mounts them read-only; a cache removal of an adapter a replica
    uses is refused."""
    import asyncio

    from forgeyard.agent.models import ModelCache, validate_model
    from forgeyard.agent.workloads.container import adapter_mounts
    from forgeyard.agent.workloads.fetching import Fetching
    from forgeyard.agent.workloads.records import Record
    from forgeyard.models.cache_keys import model_uses, parse
    from forgeyard.models.sources import cache_key

    server = FakeHF(adapter_repo("acme/qwen3-4b-sql", SQL_REV), adapter_repo("acme/base-like", "4" * 40))
    try:
        def block(repo, rev):
            r = next(x for x in server.repos.values() if x.id == repo)
            files = [{"path": s["rfilename"], "size": s["size"], **({"sha256": s["lfs"]["sha256"]} if "lfs" in s
                                                                     else {"oid": s["blobId"]})}
                     for s in r.info["siblings"] if s["rfilename"] != "README.md"]
            return {"kind": "hf", "repo": repo, "revision": rev, "endpoint": server.url, "files": files}

        monkeypatch.setenv("MODEL_ALLOW_PRIVATE_HOSTS", "true")
        cache = ModelCache(tmp_path / "cache", allow_private=True)
        model = validate_model({**block("acme/base-like", "4" * 40),
                                "adapters": [{"name": "sql", **block("acme/qwen3-4b-sql", SQL_REV)}]}, [])

        class Sup(Fetching):
            def __init__(self):
                self.models, self.cancels, self.records, self.via_server = cache, {}, {}, set()
                self.relays, self.tokens, self.cancelled, self.cache_dirty = {}, {"r1": FakeHF.TOKEN}, {}, False

            def _notify(self, rec):
                pass

        sup = Sup()
        rec = Record("r1", 1, "chat", 0, "service", "container", {}, model=model)
        sup.records["r1"] = rec
        assert asyncio.run(sup._prepare(rec)) is True
        assert [Path(p["path"]).name for p in rec.adapter_paths] == [SQL_REV]
        assert (Path(rec.adapter_paths[0]["path"]) / "adapter_config.json").is_file()
        assert cache.is_cached(model["adapters"][0])
        assert [m[1] for m in adapter_mounts(rec)] == ["/models/adapters/0"]
        assert model_uses(model, parse(cache_key(model["adapters"][0])))
        assert all(r["auth"] == f"Bearer {FakeHF.TOKEN}"
                   for r in server.requests if "acme/qwen3-4b-sql" in r["path"] and "/resolve/" in r["path"])
    finally:
        server.close()


def test_fy_lora_010_going_down_leaves_what_an_older_server_knows(owner):
    """FY-LORA-010: migrating down from 0034 with a deployment that serves adapters: the adapters' routes, their targets
    and the catalog's adapters are gone (a server before 1.7.2 has no task "adapter"); the deployment, its own route
    and the base stay; going up again works."""
    from alembic import command
    from sqlalchemy import text

    from forgeyard.db import get_engine
    from forgeyard.migrate import alembic_config, upgrade

    seed_catalog()
    add_adapter("sql", "qwen3-4b", rank=16)
    make_node("a100", allowlist=[4], features=ADAPTERS)
    d = deploy(owner, "chat4b", "qwen3-4b", "vllm", params={"context": 4096}, adapters=[{"model": "sql"}])["deployment"]
    with server_stopped(owner):
        cfg = alembic_config()
        with get_engine().begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "0033_node_public_key")
        with get_engine().connect() as conn:
            routes = conn.execute(text("SELECT served_name, deployment_id FROM gateway_routes")).all()
            assert [tuple(r) for r in routes] == [("chat4b", d["id"])]
            assert conn.execute(text("SELECT count(*) FROM route_targets WHERE upstream_model = 'sql'")).scalar() == 0
            assert conn.execute(text("SELECT count(*) FROM models WHERE task = 'adapter'")).scalar() == 0
            assert conn.execute(text("SELECT count(*) FROM models WHERE name = 'qwen3-4b'")).scalar() == 1
        upgrade()
    assert owner.get(f"/api/deployments/{d['id']}").json()["deployment"]["adapters"] == []
