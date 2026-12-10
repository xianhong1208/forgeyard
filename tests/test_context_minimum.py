"""A model whose own context is below a recipe's smallest context (#342): no engine offers it, and a deploy says why."""
from __future__ import annotations

import copy

from forgeyard.db import CatalogModel, new_session
from tests.model_helpers import add_catalog
from tests.test_scheduler import MODELS, seed_catalog
from tests.workload_helpers import make_node


def _tiny_gguf(context_length: int) -> None:
    """A copy of the seeded Qwen3 GGUF whose metadata gives `context_length` tokens (stories15M has 128)."""
    db = new_session()
    try:
        meta = copy.deepcopy(db.query(CatalogModel).filter_by(name="qwen3-1.7b-gguf").one().meta)
    finally:
        db.close()
    meta["gguf"]["context_length"] = context_length
    add_catalog(f"tiny-{context_length}", meta, task="chat", fmt="gguf", source=f"hf://example/tiny-{context_length}")


def _recipes_in_list(owner, name):
    return next(m for m in owner.get("/api/models").json()["models"] if m["name"] == name)["recipes"]


def test_fy_ctx_001_a_model_below_the_recipes_smallest_context_is_offered_no_engine(owner):
    """FY-CTX-001: a GGUF of 128 tokens of context (llama-cpp needs at least 256) lists no engine in the catalog, on
    its page, or in the add preview's engines; one of exactly 256 still lists llama-cpp, as the seeded model does."""
    seed_catalog()
    _tiny_gguf(128)
    _tiny_gguf(256)
    assert _recipes_in_list(owner, "tiny-128") == []
    page = owner.get("/api/models/tiny-128").json()
    assert page["model"]["recipes"] == [] and page["recipes"] == []
    assert "llama-cpp" in _recipes_in_list(owner, "tiny-256")
    assert "llama-cpp" in _recipes_in_list(owner, "qwen3-1.7b-gguf")


def test_fy_ctx_002_a_deploy_of_such_a_model_is_refused_with_the_reason(owner):
    """FY-CTX-002: the estimate and the deploy of that model on llama-cpp answer 422 incompatible, naming the
    model's context and the engine's smallest, with or without a context in the request; 256 tokens deploys."""
    seed_catalog()
    _tiny_gguf(128)
    _tiny_gguf(256)
    cpu = make_node("cpu", features=MODELS)
    body = {"name": "tiny", "model": "tiny-128", "recipe": "llama-cpp", "machine_id": cpu}
    for params in ({}, {"context": 256}, {"context": 128}):
        for path in ("/api/deployments/estimate", "/api/deployments"):
            r = owner.post(path, json={**body, "params": params})
            assert r.status_code == 422, (path, params, r.text)
            err = r.json()["detail"]
            assert err["code"] == "incompatible" and "128" in err["message"] and "256" in err["message"], err
    ok = owner.post("/api/deployments/estimate", json={**body, "model": "tiny-256"})
    assert ok.status_code == 200, ok.text
