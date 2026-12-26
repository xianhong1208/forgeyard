"""Fine-tuning, the trainer (1.8.1, #41, #576): the trainer recipe kind, the built-in trl-lora recipe, what a job's
"auto" hyperparameters become, the memory estimate, custom trainer recipes, and the trainer program's own checks that
need no torch (the training itself runs for real in images/train/selftest.py: CI's trainer job and the push script).

Expected values come from the requirement (issue #41's decisions: TRL + PEFT + bitsandbytes chosen by a recipe of a new
`trainer` kind; LoRA and QLoRA; an adapter vLLM serves with 1.7.2's checks; NVIDIA and AMD), not from the code's output.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from forgeyard import __version__
from forgeyard.install import images
from forgeyard.models import catalog
from forgeyard.models.estimate import EstimateError
from forgeyard.models.recipes import variant_matches
from forgeyard.training import estimate as test_estimate, recipes as trainers
from forgeyard.db import new_session
from tests.test_training import TEN, body, new_job, people, upload  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
GIB = 1024**3

CUSTOM = """
name: my-trainer
kind: trainer
title: My trainer
version: "0.1"
methods: [lora]
args: [--in, "{job_in}", --out, "{job_out}", --model, "{model_path}", --epochs, "{n_epochs}"]
variants:
  - name: cpu
    when: {vendor: cpu}
    runtime: process
    command: /opt/trainer/bin/python
"""


def runner():
    spec = importlib.util.spec_from_file_location("forgeyard_train", ROOT / "images" / "train" / "forgeyard_train.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# A Llama 3 8B as the catalog reads it (config.json and the safetensors headers).
LLAMA_8B = {"config": {"layers": 32, "heads": 32, "kv_heads": 8, "head_dim": 128, "hidden_size": 4096,
                       "intermediate_size": 14336, "vocab": 128256, "dtype": "bfloat16"},
            "weights": {"params": {"BF16": 8_030_261_248}, "bytes": 16_060_522_496,
                        "linear_params": 6_979_321_856, "other_params": 1_050_939_392}}


# ------------------------------------------------------------------ the recipe kind
def test_fy_trn_020_the_builtin_trainer_runs_forgeyards_image_per_hardware(owner):
    """FY-TRN-020: the built-in trainer recipe trl-lora is a `trainer`, trains LoRA and QLoRA, and runs Forgeyard's
    trainer image at the server's version: -cuda on an NVIDIA card (compute capability 7.0 and newer), -rocm on an AMD
    card, the CPU build on a CPU; QLoRA only on NVIDIA. It is never an engine: not among the engine recipes."""
    t = trainers.builtin_trainers()["trl-lora"]
    assert t.kind == "trainer" and t.builtin and t.methods == ["lora", "qlora"]
    ns = images.published_repository(images.TRAIN_REPOSITORY)
    want = {"cuda": f"{ns}:{__version__}-cuda", "rocm": f"{ns}:{__version__}-rocm", "cpu": f"{ns}:{__version__}"}
    assert {v.name: v.image_ref(__version__) for v in t.variants} == want
    assert variant_matches(t.variant("cuda"), {"vendor": "nvidia", "arch": "8.0", "driver": "580.95"}) is None
    assert variant_matches(t.variant("cuda"), {"vendor": "nvidia", "arch": "6.1", "driver": "580.95"}) is not None
    assert variant_matches(t.variant("rocm"), {"vendor": "amd", "arch": "gfx942"}) is None
    assert {v.name: v.unsupported for v in t.variants} == {"cuda": [], "rocm": ["qlora"], "cpu": ["qlora"]}
    db = new_session()
    try:
        assert "trl-lora" not in catalog.all_recipes(db)
    finally:
        db.close()


@pytest.mark.parametrize("change, error", [
    ("    runtime: process\n    command: /opt/trainer/bin/python\n", None),
    ("    runtime: process\n    command: bin/python\n", "absolute path"),
    ("    runtime: container\n", "needs an image"),
    ("    runtime: container\n    image: x/y:1\n    forgeyard_image: train\n", "needs an image"),
    ("    runtime: container\n    image: '-bad'\n", "not an image reference"),
    ("    runtime: process\n    command: /x\n    env: {CUDA_VISIBLE_DEVICES: '0'}\n", "cannot be set"),
    ("    runtime: container\n    image: x/y:1\n    command: /x\n", "for process variants"),
    ("    runtime: process\n    command: /x\n    image: x/y:1\n", "for container"),
])
def test_fy_trn_021_a_trainer_recipe_is_checked(change, error):
    """FY-TRN-021: a trainer recipe's variant runs a container image (its own or Forgeyard's) or an installed program
    by its absolute path, never both; it cannot set GPU visibility; a placeholder must be one the server fills; its
    default rank must be one vLLM serves."""
    text = CUSTOM.replace("    runtime: process\n    command: /opt/trainer/bin/python\n", change)
    if error is None:
        assert trainers.parse_trainer(text).name == "my-trainer"
        return
    with pytest.raises(trainers.TrainerRecipeError, match=error):
        trainers.parse_trainer(text)


def test_fy_trn_021b_placeholders_and_rank():
    """FY-TRN-021 (cont.): an unknown placeholder and a default rank vLLM does not serve are refused."""
    with pytest.raises(trainers.TrainerRecipeError, match="unknown placeholder"):
        trainers.parse_trainer(CUSTOM.replace("{n_epochs}", "{gpu_util}"))
    with pytest.raises(trainers.TrainerRecipeError, match="rank vLLM"):
        trainers.parse_trainer(CUSTOM.replace("methods: [lora]", "methods: [lora]\ndefaults: {lora_rank: 12}"))


@pytest.mark.parametrize("text, error", [
    (CUSTOM.replace("name: my-trainer", "name: My_Trainer"), "name"),
    (CUSTOM + "  - name: cpu\n    when: {vendor: cpu}\n    runtime: process\n    command: /x\n", "unique"),
    (CUSTOM + "#" + "x" * 33 * 1024 + "\n", "32 KB"),
    ("- kind: trainer\n", "mapping"),
])
def test_fy_trn_021c_name_variants_size_and_shape(text, error):
    """FY-TRN-021 (cont.): a name outside a-z, 0-9 and '-', two variants of one name, a recipe over 32 KB and YAML that
    is not a mapping are refused."""
    with pytest.raises(trainers.TrainerRecipeError, match=error):
        trainers.parse_trainer(text)


def test_fy_trn_022_auto_hyperparameters_become_the_recipes_defaults():
    """FY-TRN-022: "auto" takes the recipe's default (3 epochs, a batch of 16, rank 16, dropout 0.05); the learning
    rate is the default (2e-4) times learning_rate_multiplier; lora_alpha "auto" is twice the rank."""
    t = trainers.builtin_trainers()["trl-lora"]
    auto = {k: "auto" for k in ("n_epochs", "batch_size", "learning_rate_multiplier", "lora_rank", "lora_alpha",
                                "lora_dropout")}
    assert trainers.resolve(t, auto) == {"n_epochs": 3, "batch_size": 16, "learning_rate": 2e-4, "lora_rank": 16,
                                         "lora_alpha": 32, "lora_dropout": 0.05}
    got = trainers.resolve(t, {**auto, "learning_rate_multiplier": 0.5, "lora_rank": 64, "n_epochs": 1})
    assert (got["learning_rate"], got["lora_rank"], got["lora_alpha"], got["n_epochs"]) == (1e-4, 64, 128, 1)
    assert trainers.resolve(t, {**auto, "lora_rank": 8, "lora_alpha": 8})["lora_alpha"] == 8


def test_fy_trn_023_the_arguments_name_what_the_agent_fills_in():
    """FY-TRN-023: the trainer's arguments carry ${MODEL_PATH}, ${TRAIN_IN} and ${TRAIN_OUT} (filled on the machine) and
    the job's numbers."""
    t = trainers.parse_trainer(CUSTOM)
    assert trainers.render_args(t, trainers.resolve(t, {"n_epochs": 2})) == [
        "--in", "${TRAIN_IN}", "--out", "${TRAIN_OUT}", "--model", "${MODEL_PATH}", "--epochs", "2"]


def test_fy_trn_024_the_training_estimate():
    """FY-TRN-024: a Llama 3 8B: a rank-16 LoRA on every linear layer has 42 M trainable parameters; QLoRA's base takes
    about a third of LoRA's (4-bit linear layers, 16-bit embeddings) and the whole QLoRA job fits a 16 GiB card while
    the LoRA job does not; on a CPU the base is held in float32. A model without its sizes is refused."""
    t = trainers.builtin_trainers()["trl-lora"]
    hp = trainers.resolve(t, {})
    assert test_estimate.lora_params(LLAMA_8B["config"], 16) == 41_943_040
    lora = test_estimate.training(LLAMA_8B, t, "lora", hp, device="gpu")
    qlora = test_estimate.training(LLAMA_8B, t, "qlora", hp, device="gpu")
    base = {e: next(p.bytes for p in x.parts if p.label == "Base weights") for e, x in (("l", lora), ("q", qlora))}
    assert 0.3 < base["q"] / base["l"] < 0.4
    assert qlora.amount < 16 * GIB < lora.amount
    assert lora.amount == sum(p.bytes for p in lora.parts)
    cpu = test_estimate.training(LLAMA_8B, t, "lora", hp, device="cpu")
    assert next(p.bytes for p in cpu.parts if p.label == "Base weights") == 8_030_261_248 * 4
    with pytest.raises(EstimateError):
        test_estimate.training({"config": {"layers": 2}, "weights": {}}, t, "lora", hp, device="gpu")
    no_width = {**LLAMA_8B, "config": {k: v for k, v in LLAMA_8B["config"].items() if k != "intermediate_size"}}
    with pytest.raises(EstimateError):
        test_estimate.training(no_width, t, "lora", hp, device="gpu")


def test_fy_trn_025_a_job_names_its_trainer(people):  # noqa: F811
    """FY-TRN-025: a job without `trainer` uses trl-lora and says so; an unknown trainer answers 404
    trainer_not_found; a trainer that does not train the method answers 422 method_not_supported; the trainers are
    listed for everyone signed in."""
    c = people.opa
    d = upload(c, body(TEN)).json()["id"]
    r = new_job(c, d)
    assert r.status_code == 201, r.text
    assert r.json()["trainer"] == "trl-lora"
    assert new_job(c, d, trainer="nope").json()["detail"]["code"] == "trainer_not_found"
    assert people.owner.post("/api/recipes", json={"yaml": CUSTOM}).status_code == 201
    r = new_job(c, d, trainer="my-trainer", method={"type": "supervised", "supervised": {"adapter": "qlora"}})
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "method_not_supported")
    assert new_job(c, d, trainer="my-trainer").json()["trainer"] == "my-trainer"
    names = [t["name"] for t in people.uwe.get("/api/training/trainers").json()["data"]]
    assert names == ["trl-lora", "my-trainer"]


def test_fy_trn_026_custom_trainer_recipes(people):  # noqa: F811
    """FY-TRN-026: an admin adds a trainer recipe through the recipes API (kind trainer): it is not an engine (not in
    GET /api/recipes); a taken name, a built-in trainer's or engine's name (for an engine recipe too) and a renaming
    edit are refused; it cannot become an engine recipe by an edit; it cannot be deleted
    while a job that is not finished uses it, and can once that job is cancelled."""
    o = people.owner
    r = o.post("/api/recipes", json={"yaml": CUSTOM})
    assert r.status_code == 201 and r.json()["recipe"]["kind"] == "trainer"
    assert "my-trainer" not in [x["name"] for x in o.get("/api/recipes").json()["recipes"]]
    assert o.post("/api/recipes", json={"yaml": CUSTOM}).json()["detail"]["code"] == "name_taken"
    clash = CUSTOM.replace("name: my-trainer", "name: trl-lora")
    assert o.post("/api/recipes", json={"yaml": clash}).json()["detail"]["code"] == "builtin_name"
    llama = (ROOT / "forgeyard" / "recipes" / "llama-cpp.yaml").read_text()
    as_trl = o.post("/api/recipes", json={"yaml": llama.replace("name: llama-cpp", "name: trl-lora")})
    assert as_trl.json()["detail"]["code"] == "builtin_name"
    renamed = CUSTOM.replace("name: my-trainer", "name: other-trainer")
    assert o.put("/api/recipes/my-trainer", json={"yaml": renamed}).json()["detail"]["code"] == "name_changed"
    engine = llama.replace("name: llama-cpp", "name: my-trainer")
    assert o.put("/api/recipes/my-trainer", json={"yaml": engine}).json()["detail"]["code"] == "kind_changed"
    assert o.put("/api/recipes/my-trainer", json={"yaml": CUSTOM.replace("My trainer", "Mine")}).status_code == 200
    job = new_job(people.opa, upload(people.opa, body(TEN)).json()["id"], trainer="my-trainer").json()["id"]
    r = o.delete("/api/recipes/my-trainer")
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "recipe_in_use")
    assert people.opa.post(f"/api/training/jobs/{job}/cancel").status_code == 200
    assert o.delete("/api/recipes/my-trainer").status_code == 200


# ------------------------------------------------------------------ the trainer program, without torch
def test_fy_trn_027_the_trainer_checks_its_job_and_fixes_the_adapter(tmp_path):
    """FY-TRN-027: forgeyard_train.py refuses a job.json without a method it trains, a number or the base's repository;
    resumes from the newest checkpoint that has its state; and writes the adapter config 1.7.2's checks accept: the
    base's repository, no modules_to_save, the short names of the linear layers."""
    mod = runner()
    good = {"method": "lora", "base_repo": "Qwen/Qwen3-4B",
            "hyperparameters": {"n_epochs": 1, "batch_size": 2, "learning_rate": 1e-4, "lora_rank": 8,
                                "lora_alpha": 16, "lora_dropout": 0.0}}
    for bad in ({**good, "method": "dora"}, {**good, "base_repo": ""},
                {**good, "hyperparameters": {**good["hyperparameters"], "lora_rank": "8"}}):
        (tmp_path / "job.json").write_text(json.dumps(bad))
        with pytest.raises(SystemExit):
            mod.load_job(tmp_path / "job.json")
    (tmp_path / "job.json").write_text(json.dumps(good))
    assert mod.load_job(tmp_path / "job.json")["base_repo"] == "Qwen/Qwen3-4B"
    ck = tmp_path / "ck"
    for step, state in ((5, True), (12, True), (20, False)):
        (ck / f"checkpoint-{step}").mkdir(parents=True)
        if state:
            (ck / f"checkpoint-{step}" / "trainer_state.json").write_text("{}")
    assert mod.last_checkpoint(ck).name == "checkpoint-12"
    assert mod.last_checkpoint(tmp_path / "none") is None
    ad = tmp_path / "adapter"
    ad.mkdir()
    (ad / "adapter_config.json").write_text(json.dumps({
        "peft_type": "LORA", "r": 8, "base_model_name_or_path": "/models/base", "modules_to_save": ["lm_head"],
        "target_modules": ["model.layers.0.self_attn.q_proj", "model.layers.1.self_attn.q_proj",
                           "model.layers.0.mlp.down_proj"]}))
    mod.fix_adapter_config(ad, "Qwen/Qwen3-4B")
    cfg = json.loads((ad / "adapter_config.json").read_text())
    assert (cfg["base_model_name_or_path"], cfg["modules_to_save"], cfg["target_modules"]) == (
        "Qwen/Qwen3-4B", None, ["down_proj", "q_proj"])
    from forgeyard.models import adapters

    assert adapters.summary(cfg)["base_model"] == "Qwen/Qwen3-4B"


def test_fy_trn_028_the_trainer_image_names():
    """FY-TRN-028: the trainer's image is <namespace>/forgeyard-train:<version>, with -cuda and -rocm; a local build's
    name without a namespace; another variant is refused."""
    assert images.train_image("1.8.1", "cuda", "ns") == "docker.io/ns/forgeyard-train:1.8.1-cuda"
    assert images.train_image("1.8.1", "rocm", "ns") == "docker.io/ns/forgeyard-train:1.8.1-rocm"
    assert images.train_image("1.8.1", "cpu", "") == "forgeyard-train:1.8.1"
    with pytest.raises(ValueError):
        images.train_image("1.8.1", "xpu")
