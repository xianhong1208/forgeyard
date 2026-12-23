"""Tool calling and reasoning on vLLM (1.6.7, #378): the model family read from config.json, the parsers the vllm
recipe adds for it, a deployment's own flags winning, and the readers of reasoning (FY-TOOL-*).

Fixtures: config.json files of real repositories. tests/fixtures/models/families/: meta-llama's Llama-3.2-3B-Instruct
and Llama-3.1-8B-Instruct (unsloth's copies: the originals are gated), Llama-2-7b-chat (NousResearch's copy),
Qwen/Qwen3-VL-8B-Instruct, Qwen/Qwen3-30B-A3B and Qwen/Qwen3-Coder-30B-A3B-Instruct; the others are the KV-layout fixtures (tests/test_kv_layout.py).
The chat templates (*.chat_template.jinja) are those repositories' own: Qwen/Qwen3-4B, Qwen3-4B-Thinking-2507,
Qwen3-4B-Instruct-2507, Qwen3-Coder-30B-A3B-Instruct (its chat_template.jinja) and google/gemma-4-12B-it.
"""

import json
from types import SimpleNamespace

import pytest

from forgeyard.models import families, inspect, recipes, render
from tests.model_helpers import FIX

R = recipes.builtin_recipes()["vllm"][0]
CONFIGS = sorted([*FIX.glob("*.config.json"), *(FIX / "kv").glob("*.config.json"), *(FIX / "kinds").glob("*.config.json"),
                  *(FIX / "families").glob("*.config.json")])

# The requirement (#378, D1): the parsers per family, for a model that thinks; a family that is not here gets no flag.
TOOLS = ["--enable-auto-tool-choice"]
EXPECTED = {
    "qwen3": TOOLS + ["--tool-call-parser", "hermes", "--reasoning-parser", "qwen3"],
    "qwen3-vl": TOOLS + ["--tool-call-parser", "hermes"],
    "gpt-oss": TOOLS + ["--tool-call-parser", "openai"],
    "gemma4": TOOLS + ["--tool-call-parser", "gemma4", "--reasoning-parser", "gemma4"],
    "llama3": TOOLS + ["--tool-call-parser", "llama3_json"],
}
# A model that does not think, or is not known to (added before 1.6.7): no reasoning parser (it would put the whole
# answer of Qwen3-Coder or Qwen3-*-Instruct-2507 in `reasoning`, content null).
NOT_THINKING = {
    "qwen3": TOOLS + ["--tool-call-parser", "hermes"],
    "qwen3-vl": TOOLS + ["--tool-call-parser", "hermes"],
    "gpt-oss": TOOLS + ["--tool-call-parser", "openai"],
    "gemma4": TOOLS + ["--tool-call-parser", "gemma4"],
    "llama3": TOOLS + ["--tool-call-parser", "llama3_json"],
}


def meta_of(path_or_name, thinks=None) -> dict:
    """A catalog meta from a config.json fixture; `thinks` as inspection records it (None: not recorded, as for a
    model added before 1.6.7)."""
    path = path_or_name if not isinstance(path_or_name, str) else next(p for p in CONFIGS if p.name == f"{path_or_name}.config.json")
    meta = {"config": inspect.config_summary(json.loads(path.read_text()))}
    if thinks is not None:
        meta["thinks"] = thinks
    return meta


def args(meta: dict, recipe=R, extra_args=None, engine_args=None) -> list[str]:
    params = {**{k: q.default for k, q in recipe.params.items()}, "gpus": 1}
    if extra_args is not None:
        params["extra_args"] = extra_args
    est = SimpleNamespace(kv_tokens=0, per_gpu=0, parts=[])   # what rendering reads of an estimate, with no card
    model = SimpleNamespace(meta=meta, format="safetensors", engine_args=engine_args or {}, task="chat")
    ctx = SimpleNamespace(params=params, recipe=recipe, model=model, deployment=SimpleNamespace(served_name="m"),
                          estimate=est, adapters=())
    v = recipe.variants[0]
    return render.args_for(ctx, v, render.values(ctx, v, [], 0))


def test_fy_tool_001_family_from_config():
    """FY-TOOL-001: the family is read from each real config.json: Qwen3 dense and MoE, Qwen3-VL, gpt-oss, every
    Gemma 4 (gemma4 and gemma4_unified), Gemma 3, Llama 3.1 and 3.2; Llama 2, Mistral, Qwen3-Next, DeepSeek, encoders
    and a GGUF (no config.json) have none."""
    want = {"qwen3-4b": "qwen3", "qwen3-30b-a3b": "qwen3", "qwen3-vl-8b-instruct": "qwen3-vl", "gpt-oss-20b": "gpt-oss",
            "gemma-4-e2b-it": "gemma4", "gemma-4-e4b-it": "gemma4", "gemma-4-12b-it": "gemma4",
            "gemma-4-26b-a4b-it": "gemma4", "gemma-4-31b-it": "gemma4", "gemma-3-4b-it": "gemma3",
            "gemma-3-12b-it": "gemma3", "gemma-3-27b-it": "gemma3", "llama-3.1-8b-instruct": "llama3",
            "llama-3.2-3b-instruct": "llama3", "llama-2-7b-chat": None, "mistral-7b-v0.1": None,
            "qwen3-next-80b-a3b-instruct": None, "deepseek-v3": None, "bge-m3": None, "qwen3-embedding-0.6b": "qwen3"}
    assert {n: families.family_of(meta_of(n)) for n in want} == want
    assert families.family_of({"gguf": {"architecture": "qwen3"}}) is None
    assert families.family_of(None) is None and families.family_of({}) is None


@pytest.mark.parametrize("name,family", [("qwen3-4b", "qwen3"), ("qwen3-vl-8b-instruct", "qwen3-vl"), ("gpt-oss-20b", "gpt-oss"), ("gemma-4-12b-it", "gemma4"),
                                         ("gemma-4-e2b-it", "gemma4"), ("llama-3.2-3b-instruct", "llama3")])
def test_fy_tool_002_parsers_per_family(name, family):
    """FY-TOOL-002: the vllm recipe's command for a model of a listed family that thinks ends with that family's flags
    (D1): Qwen3 hermes + qwen3, Qwen3-VL Instruct hermes (no reasoning parser for its family), gpt-oss openai, Gemma 4
    gemma4 + gemma4, Llama 3.x llama3_json; each flag once. Not thinking, or not known to: the same without
    --reasoning-parser."""
    a = args(meta_of(name, thinks=True))
    assert a[-len(EXPECTED[family]):] == EXPECTED[family]
    flags = [x for x in a if x.startswith("--")]
    assert len(flags) == len(set(flags))
    for meta in (meta_of(name, thinks=False), meta_of(name)):
        a = args(meta)
        assert a[-len(NOT_THINKING[family]):] == NOT_THINKING[family] and "--reasoning-parser" not in a


def test_fy_tool_003_no_family_renders_todays_arguments():
    """FY-TOOL-003 (rule 1): for every config.json fixture (chat models, encoders, rerankers, vision), the command is
    the one the recipe without the family entries renders (1.6.6's vllm recipe added nothing else), plus exactly the
    family's flags: none for Gemma 3, Llama 2, Mistral and every other model."""
    before = R.model_copy(update={"optional_args": [o for o in R.optional_args if not o.if_family]})
    assert len(before.optional_args) == 2       # fp8 and the image-pixel cap, as before 1.6.7
    seen = set()
    for path in CONFIGS:
        fam = families.family_of(meta_of(path))
        seen.add(fam)
        assert args(meta_of(path, thinks=True)) == args(meta_of(path), before) + EXPECTED.get(fam, []), path.name
        for meta in (meta_of(path), meta_of(path, thinks=False)):
            assert args(meta) == args(meta, before) + NOT_THINKING.get(fam, []), path.name
    assert {"qwen3", "gpt-oss", "gemma4", "llama3", "gemma3", "qwen3-vl", None} <= seen


def test_fy_tool_004_own_flags_win():
    """FY-TOOL-004: a flag in the deployment's extra_args or the model's engine_args replaces the family's entry that
    names it (--flag value or --flag=value), never passed twice; the family's other entries stay."""
    q = meta_of("qwen3-30b-a3b", thinks=True)
    a = args(q, extra_args=["--tool-call-parser", "qwen3_coder"])
    assert a.count("--tool-call-parser") == 1 and a[-2:] == ["--tool-call-parser", "qwen3_coder"]
    assert "--enable-auto-tool-choice" in a and a[a.index("--reasoning-parser") + 1] == "qwen3"
    a = args(q, extra_args=["--reasoning-parser=deepseek_r1"])
    assert "--reasoning-parser" not in a and a[-1] == "--reasoning-parser=deepseek_r1"
    assert a[a.index("--tool-call-parser") + 1] == "hermes"
    a = args(q, engine_args={"vllm": ["--enable-auto-tool-choice", "--tool-call-parser", "qwen3_xml"]})
    assert a.count("--enable-auto-tool-choice") == 1 and a.count("--tool-call-parser") == 1
    assert a[-3:] == ["--enable-auto-tool-choice", "--tool-call-parser", "qwen3_xml"]
    # Not a flag the family sets: everything stays.
    assert args(q, extra_args=["--enforce-eager"])[-1] == "--enforce-eager"
    assert args(q, extra_args=["--enforce-eager"])[:-1] == args(q)


def test_fy_tool_005_family_flags_are_not_forgeyards_own():
    """FY-TOOL-005: the advisor's "extra arguments override Forgeyard's" warning (V31) counts the flags Forgeyard needs
    (context, memory, key), not a family's parsers, which a deployment may replace."""
    from forgeyard.advisor import managed_flags

    managed = managed_flags(R)
    assert {"--max-model-len", "--gpu-memory-utilization", "--quantization", "--api-key"} <= managed
    assert not {"--tool-call-parser", "--reasoning-parser", "--enable-auto-tool-choice"} & managed


def test_fy_tool_006_recipe_schema():
    """FY-TOOL-006: an optional_args entry may have only `if_family`; a family Forgeyard does not know is refused."""
    base = (recipes.BUILTIN_DIR / "vllm.yaml").read_text(encoding="utf-8")
    assert recipes.parse_recipe(base, builtin=True).optional_args[-1].if_family == ["gemma4"]
    with pytest.raises(recipes.RecipeError):
        recipes.parse_recipe(base.replace("if_family: [llama3]", "if_family: [llama4]"), builtin=True)


def test_fy_tool_007_readers_of_reasoning():
    """FY-TOOL-007 (D2): a trial and Try it read vLLM's `reasoning` as well as llama.cpp's `reasoning_content` when the
    answer is all thinking (cut by max_tokens); the answer itself still comes first."""
    from forgeyard.api.deployments import summarise
    from forgeyard.models import trials

    for field in ("reasoning", "reasoning_content"):
        thinking = {"choices": [{"message": {"content": None, field: "Let me think"}}]}
        assert trials.judge("openai-chat", 200, thinking) == (True, "Let me think")
        assert summarise("openai-chat", thinking) == "(reasoning) Let me think"
    both = {"choices": [{"message": {"content": "391", "reasoning": "17 x 23"}}]}
    assert trials.judge("openai-chat", 200, both) == (True, "391") and summarise("openai-chat", both) == "391"
    assert trials.judge("openai-chat", 200, {"choices": [{"message": {"content": ""}}]})[0] is False


def test_fy_tool_011_qwen3_coder_entries_name_its_own_parser():
    """FY-TOOL-011 (#378, D6): Qwen3-Coder is a qwen3_moe model, so its family alone would give it hermes; its vLLM
    catalog entries (bf16 and FP8) carry Qwen's own parser for its XML tool calls, qwen3_coder, and the command they
    render names it once, with --enable-auto-tool-choice once and no hermes. The GGUF entry runs on llama.cpp, which
    takes tools without a parser flag."""
    from forgeyard.models.recommended import recommended

    meta = meta_of("qwen3-coder-30b-a3b-instruct")
    assert families.family_of(meta) == "qwen3"
    assert args(meta)[args(meta).index("--tool-call-parser") + 1] == "hermes"     # without the entry's arguments
    coder = [e for e in recommended().models if e.source.startswith("hf://") and "/Qwen3-Coder-" in e.source]
    vllm = [e for e in coder if e.recipe == "vllm"]
    assert sorted(e.source for e in vllm) == ["hf://Qwen/Qwen3-Coder-30B-A3B-Instruct",
                                              "hf://Qwen/Qwen3-Coder-30B-A3B-Instruct-FP8"]
    for e in vllm:
        a = args(meta, engine_args=dict(e.engine_args))
        assert a.count("--tool-call-parser") == 1 and a[a.index("--tool-call-parser") + 1] == "qwen3_coder", e.name
        assert "hermes" not in a and a.count("--enable-auto-tool-choice") == 1, e.name
        assert families.calls_tools(R, SimpleNamespace(meta=meta, engine_args=dict(e.engine_args)), {}), e.name
    assert [(e.format, e.recipe) for e in coder if e not in vllm] == [("gguf", "llama-cpp")]
    assert all(e.task == "chat" and e.license == "apache-2.0" for e in coder)


# ------------------------------------------------------------------ the gateway (1.6.7, #378: tools_not_supported)
TOOL = [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object", "properties": {
    "city": {"type": "string"}}, "required": ["city"]}}}]


@pytest.fixture()
def tl(owner):
    """On fake engines: Qwen3 4B on vLLM (`q`, a parser), Gemma 3 4B on vLLM (`g3`, none), Gemma 3 4B on vLLM with its
    own parser in extra_args (`g3own`) and Qwen3 1.7B GGUF on llama.cpp (`cpu`, no tools_arg); an API key."""
    from tests.gateway_helpers import FakeEngine, api_client, make_ready, new_key
    from tests.model_helpers import add_catalog
    from tests.test_scheduler import MODELS, _st_meta, deploy, seed_catalog
    from tests.workload_helpers import make_node

    seed_catalog()
    add_catalog("gemma-3-4b", _st_meta("google/gemma-3-4b-it", "c" * 40, "kv/gemma-3-4b-it.config.json", 4300079472,
                                       8600158944, 3880263168), task="chat", fmt="safetensors",
                source="hf://google/gemma-3-4b-it")
    keys = MODELS + ("replica_keys",)
    gpu = make_node("a100", allowlist=[4], features=keys)
    cpu = make_node("cpu-a", features=keys)
    engines = {n: FakeEngine(n, f"secret-{n}") for n in ("q", "g3", "g3own", "cpu")}
    deploy(owner, "q", "qwen3-4b", "vllm", params={"share": "vram", "context": 4096}, wait=True)
    deploy(owner, "g3", "gemma-3-4b", "vllm", params={"share": "vram", "context": 4096}, wait=True)
    deploy(owner, "g3own", "gemma-3-4b", "vllm", wait=True, params={
        "share": "vram", "context": 4096, "extra_args": ["--enable-auto-tool-choice", "--tool-call-parser", "pythonic"]})
    deploy(owner, "cpu", "qwen3-1.7b-gguf", "llama-cpp", params={"gpus": 0, "threads": 2}, wait=True)
    for n in ("q", "g3", "g3own"):
        make_ready(n, [(gpu, engines[n].port, engines[n].secret)])
    make_ready("cpu", [(cpu, engines["cpu"].port, engines["cpu"].secret)])
    ns = SimpleNamespace(owner=owner, engines=engines, api=api_client(owner, new_key(owner, "laptop")["key"]))
    yield ns
    for e in engines.values():
        e.close()


def chat(api, model: str, **extra):
    return api.post("/v1/chat/completions", json={"model": model, "messages": [{"role": "user", "content": "Weather?"}],
                                                  **extra})


def test_fy_tool_008_tools_to_a_model_without_a_parser(tl):
    """FY-TOOL-008: a chat request with `tools` reaches Qwen3 on vLLM, llama.cpp, and Gemma 3 with its own parser; to
    Gemma 3 with none it is 400 tools_not_supported naming the model and its deployment, and never reaches the engine;
    the same request without tools, or with tool_choice "none", is served."""
    for name in ("q", "cpu", "g3own"):
        r = chat(tl.api, name, tools=TOOL)
        assert r.status_code == 200, (name, r.text)
        assert tl.engines[name].posts("/v1/chat/completions")[-1]["body"]["tools"] == TOOL
    r = chat(tl.api, "g3", tools=TOOL, tool_choice="auto")
    body = r.json()
    assert r.status_code == 400 and body["error"]["code"] == "tools_not_supported", r.text
    assert body["error"]["param"] == "tools" and "'g3'" in body["error"]["message"]
    assert "(g3)" in body["error"]["message"] and tl.engines["g3"].posts() == []
    assert chat(tl.api, "g3").status_code == 200
    assert chat(tl.api, "g3", tools=TOOL, tool_choice="none").status_code == 200
    assert chat(tl.api, "g3", tools=[]).status_code == 200
    assert len(tl.engines["g3"].posts("/v1/chat/completions")) == 3


def test_fy_tool_009_tools_go_to_a_target_that_calls_them(tl):
    """FY-TOOL-009: on a route whose first tier is Gemma 3 (no parser) and second Qwen3, a request with tools is served
    by Qwen3 and one without by Gemma 3; the Playground goes the same way."""
    from tests.cloud_helpers import deployment_id, set_tiers

    set_tiers(tl.owner, "g3", [[("local", deployment_id(tl.owner, "g3"))], [("local", deployment_id(tl.owner, "q"))]])
    r = chat(tl.api, "g3", tools=TOOL)
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:q#"), r.headers
    r = chat(tl.api, "g3")
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:g3#")
    r = tl.owner.post("/api/playground/chat/completions", json={"model": "g3", "tools": TOOL,
                                                                "messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:q#")
    assert len(tl.engines["g3"].posts("/v1/chat/completions")) == 1


def test_fy_tool_010_the_replica_runs_the_family_flags(tl):
    """FY-TOOL-010: the spec a replica runs (rendered by the server for its machine) carries the family's tool parser for
    Qwen3 (a catalog entry with no `thinks`, as one added before 1.6.7: no reasoning parser), the deployment's own for
    Gemma 3 with extra_args, and none for Gemma 3 or llama.cpp."""
    from tests.test_scheduler import replica_row

    q, g3, own, cpu = (replica_row(n).spec["runtime"]["args"] for n in ("q", "g3", "g3own", "cpu"))
    assert q[-len(NOT_THINKING["qwen3"]):] == NOT_THINKING["qwen3"] and "--reasoning-parser" not in q
    assert not {"--tool-call-parser", "--reasoning-parser", "--enable-auto-tool-choice"} & set(g3 + cpu)
    assert own[-3:] == ["--enable-auto-tool-choice", "--tool-call-parser", "pythonic"] and own.count("--tool-call-parser") == 1


TEMPLATES = FIX / "families"


def test_fy_tool_012_reasoning_parser_only_for_a_model_that_thinks():
    """FY-TOOL-012 (#378): on the real chat templates, Qwen3-4B, Qwen3-4B-Thinking-2507 and Gemma 4 12B think;
    Qwen3-Coder and Qwen3-4B-Instruct-2507 (qwen3 models too) do not. So Qwen3-Coder's catalog entries render Qwen's
    tool parser and no --reasoning-parser (with it vLLM put the whole answer in `reasoning`, content null, on the A100
    host), while Qwen3-4B renders qwen3's."""
    from forgeyard.models.recommended import recommended

    def thinks(name: str) -> bool:
        return families.template_thinks((TEMPLATES / f"{name}.chat_template.jinja").read_text())

    assert {n: thinks(n) for n in ("qwen3-4b", "qwen3-4b-thinking-2507", "gemma-4-12b-it", "qwen3-coder-30b-a3b-instruct",
                                   "qwen3-4b-instruct-2507")} == {
        "qwen3-4b": True, "qwen3-4b-thinking-2507": True, "gemma-4-12b-it": True,
        "qwen3-coder-30b-a3b-instruct": False, "qwen3-4b-instruct-2507": False}
    coder = meta_of("qwen3-coder-30b-a3b-instruct", thinks=thinks("qwen3-coder-30b-a3b-instruct"))
    for e in recommended().models:
        if e.recipe == "vllm" and "/Qwen3-Coder-" in e.source:
            a = args(coder, engine_args=dict(e.engine_args))
            assert "--reasoning-parser" not in a and a[a.index("--tool-call-parser") + 1] == "qwen3_coder", e.name
    a = args(meta_of("qwen3-4b", thinks=thinks("qwen3-4b")))
    assert a[a.index("--reasoning-parser") + 1] == "qwen3"


def test_fy_tool_013_inspection_records_whether_it_thinks():
    """FY-TOOL-013: adding a model from Hugging Face records `thinks` from its chat_template.jinja (preferred, as vLLM
    reads it) or else tokenizer_config.json's chat_template (a string or named templates); a repository with neither,
    or whose template cannot be read, records nothing (not known to think) and is still inspected."""
    from forgeyard.models import fetch
    from tests.model_helpers import FakeHF, Repo, qwen4b_repo

    cfg = (FIX / "families" / "qwen3-coder-30b-a3b-instruct.config.json").read_bytes()
    coder_t = (TEMPLATES / "qwen3-coder-30b-a3b-instruct.chat_template.jinja").read_bytes()
    q4_t = (TEMPLATES / "qwen3-4b.chat_template.jinja").read_text()
    base = qwen4b_repo()
    weights = {k: v for k, v in base.files.items() if k.endswith(".safetensors")}

    def repo(name, extra):
        return Repo(f"acme/{name}", "d" * 40, {"config.json": cfg, **weights, **extra})

    hf = FakeHF(
        # Qwen3-Coder: both files; the .jinja (no thinking) wins over a tokenizer_config that would say it thinks.
        repo("coder", {"chat_template.jinja": coder_t,
                       "tokenizer_config.json": json.dumps({"chat_template": q4_t}).encode()}),
        repo("str", {"tokenizer_config.json": json.dumps({"chat_template": q4_t}).encode()}),
        repo("named", {"tokenizer_config.json": json.dumps({"chat_template": [
            {"name": "default", "template": coder_t.decode()}, {"name": "think", "template": q4_t}]}).encode()}),
        repo("none", {"tokenizer_config.json": b'{"eos_token": "x"}'}),
        repo("broken", {"tokenizer_config.json": b"{not json"}),
        repo("bare", {}))
    try:
        got = {n: inspect.inspect_hf(f"acme/{n}", None, None, endpoint=hf.url, policy=fetch.Policy(allow_private=True))
               for n in ("coder", "str", "named", "none", "broken", "bare")}
    finally:
        hf.close()
    assert {n: m.get("thinks") for n, m in got.items()} == {
        "coder": False, "str": True, "named": True, "none": None, "broken": None, "bare": None}
    assert all(m["format"] == "safetensors" and m["config"]["model_type"] == "qwen3_moe" for m in got.values())
