"""KV cache by layer kind (1.4.5, #167): sliding-window, MLA, hybrid and KV-shared layers, from real config.json
files and real GGUF headers (FY-KVL-*).

Fixtures in tests/fixtures/models/kv/: config.json of google/gemma-3-{4b,12b,27b}-it (the unsloth copies, same
files, not gated), google/gemma-4-{E2B,E4B,12B,26B-A4B,31B}-it, mistralai/Mistral-7B-v0.1,
mistralai/Ministral-8B-Instruct-2410, deepseek-ai/DeepSeek-V2-Lite-Chat, deepseek-ai/DeepSeek-V3,
moonshotai/Kimi-K2-Instruct, Qwen/Qwen3-Next-80B-A3B-Instruct, ibm-granite/granite-4.0-h-{small,tiny},
openai/gpt-oss-20b, tiiuae/Falcon-H1-7B-Instruct, Qwen/Qwen3.5-27B, Qwen/Qwen3.5-35B-A3B; GGUF headers (each file's
own `source`; GLM-4.5-Air and Ling mini 2.0 since #635), read by range requests, with only the architecture's metadata
kept, and the tensor list for six of them.
"""

import json

import pytest

from forgeyard.models import gguf, inspect, kvlayout, recipes
from forgeyard.models.estimate import (LLAMA_UBATCH, VLLM_BATCH_TOKENS, VLLM_STATE_COPIES, estimate,
                                       gguf_swa_cells)
from tests.model_helpers import FIX

GIB = 1024**3
MIB = 1024**2
KV = FIX / "kv"
R = {n: r for n, (r, _) in recipes.builtin_recipes().items()}
W = {"params": {"BF16": 1000}, "bytes": 2000, "linear_params": 900, "other_params": 100}


def cfg(name: str) -> dict:
    return json.loads((KV / f"{name}.config.json").read_text())


def summary(name: str) -> dict:
    return inspect.config_summary(cfg(name))


def header(name: str) -> gguf.GGUFHeader:
    d = json.loads((KV / f"{name}.gguf-header.json").read_text())
    return gguf.GGUFHeader(d["version"], d["metadata"], [gguf.Tensor(*t) for t in d["tensors"]], d["header_size"],
                           d["data_offset"], d["array_lengths"])


def layout_of(name: str) -> dict:
    h = header(name)
    return kvlayout.from_gguf(h.metadata, h.architecture, int(h.arch_value("block_count")), h.array_lengths)


def kv(meta: dict, recipe: str, **params) -> dict:
    base = {"dtype": "auto", "quantization": "none", "gpus": 1, "images": 0, "videos": 0, "gpu_layers": 999,
            "kv_cache": "f16"}
    e = estimate(meta, R[recipe], {**base, **params}, device="cpu" if params.get("gpus") == 0 else "gpu",
                 gpu_context=0)
    return {p.label: p.bytes for p in e.parts}


def swa(window: int, context: int, batch: int = VLLM_BATCH_TOKENS) -> int:
    """What vLLM keeps per sequence of a sliding-window layer: the window and two batches in flight (the vllm recipe
    passes --max-num-batched-tokens: 2,048 for a text-only deployment, 1.4.5 #201) and one 64-token block (vLLM
    0.35's default --block-size; 16 up to 0.33)."""
    return min(window - 1 + 2 * batch + 64, context)


# ------------------------------------------------------------------ config.json
def test_fy_kvl_001_plain_models_keep_their_summary_and_estimate():
    """FY-KVL-001: a model whose every layer is plain full attention (Qwen3, its embedding and reranker models, the
    Qwen3-TTS talker) gets no layout: its summary and its estimate stay what they were."""
    for name in ("qwen3-4b", "qwen3-embedding-0.6b", "qwen3-reranker-0.6b", "qwen3-tts-0.6b-customvoice"):
        s = inspect.config_summary(json.loads((FIX / f"{name}.config.json").read_text()))
        assert "kv_layout" not in s, name
    s = inspect.config_summary(json.loads((FIX / "qwen3-4b.config.json").read_text()))
    assert kv({"config": s, "weights": W}, "vllm", context=8192, concurrency=4)["KV cache"] == 2 * 36 * 8 * 128 * 8192 * 4 * 2
    # Ministral 8B slides on 27 of its 36 layers, but its window (32,768) is its whole context: nothing changes.
    m = summary("ministral-8b-instruct-2410")
    assert m["kv_layout"]["kinds"].count("S") == 27 and m["kv_layout"]["sliding"]["window"] == 32768
    assert kv({"config": m, "weights": W}, "vllm", context=32768, concurrency=2)["KV cache"] == \
        2 * 36 * 8 * 128 * 32768 * 2 * 2


def test_fy_kvl_002_sliding_window_layers_from_config():
    """FY-KVL-002: which layers slide, as transformers and vLLM 0.32 read them: Gemma 3 from its pattern (all but
    every sixth), Gemma 4, gpt-oss and Ministral from layer_types, Mistral 7B v0.1 everywhere (a model-wide window);
    Qwen3's window is off (use_sliding_window false)."""
    g3 = summary("gemma-3-27b-it")["kv_layout"]
    assert g3["kinds"] == ("SSSSSF" * 11)[:62] and g3["kinds"].count("F") == 10
    assert g3["sliding"] == {"heads": 16, "values": 256, "window": 1024} and g3["full"] == {"heads": 16, "values": 256}
    assert summary("gemma-3-4b-it")["kv_layout"]["kinds"] == ("SSSSSF" * 6)[:34]
    mistral = summary("mistral-7b-v0.1")["kv_layout"]
    assert mistral["kinds"] == "S" * 32 and mistral["sliding"]["window"] == 4096
    assert summary("gpt-oss-20b")["kv_layout"]["kinds"] == "SF" * 12
    # Gemma 4: full layers with their own head size and KV heads; E2B's last 20 layers reuse earlier KV.
    g4 = summary("gemma-4-31b-it")["kv_layout"]
    assert g4["full"] == {"heads": 4, "values": 1024} and g4["sliding"] == {"heads": 16, "values": 512, "window": 1024}
    e2b = summary("gemma-4-e2b-it")["kv_layout"]
    assert e2b["kinds"] == "SSSSF" * 3 + "-" * 20 and e2b["full"] == {"heads": 1, "values": 1024}
    q = json.loads((FIX / "qwen3-4b.config.json").read_text())
    # Qwen2.5's config.json names a window that is off: use_sliding_window false.
    assert kvlayout.from_config({**q, "sliding_window": 32768, "use_sliding_window": False, "max_window_layers": 21}) is None
    assert kvlayout.from_config({**q, "use_sliding_window": True, "sliding_window": 4096, "max_window_layers": 30}
                                )["kinds"] == "F" * 30 + "S" * 6


def test_fy_kvl_003_mla_and_hybrid_layers_from_config():
    """FY-KVL-003: MLA keeps one latent of kv_lora_rank + qk_rope_head_dim values, replicated on every GPU; Qwen3-Next
    keeps a gated-delta-net state on three layers of four; Granite 4 hybrids a Mamba 2 state where layer_types says
    mamba; Falcon-H1 attention and Mamba 2 side by side in every layer."""
    for name, n in (("deepseek-v2-lite-chat", 27), ("deepseek-v3", 61), ("kimi-k2-instruct", 61)):
        lay = summary(name)["kv_layout"]
        assert lay["kinds"] == "F" * n and lay["mla"] is True
        assert lay["full"] == {"heads": 1, "values": 512 + 64}, name
    nxt = summary("qwen3-next-80b-a3b-instruct")["kv_layout"]
    assert nxt["kinds"] == "RRRF" * 12 and nxt["full"] == {"heads": 2, "values": 512}
    assert nxt["state"] == {"conv": (128 * 16 * 2 + 128 * 32) * 3, "ssm": 32 * 128 * 128}
    tiny = summary("granite-4.0-h-tiny")["kv_layout"]
    assert tiny["kinds"].count("F") == 4 and tiny["kinds"].count("R") == 36
    assert tiny["state"] == {"conv": (3072 + 2 * 128) * 3, "ssm": 48 * 64 * 128}
    falcon = summary("falcon-h1-7b-instruct")["kv_layout"]
    assert falcon["kinds"] == "B" * 44 and falcon["state"] == {"conv": (3072 + 2 * 256) * 3, "ssm": 24 * 128 * 256}
    # A layer type nobody taught it: no layout, the plain formula (which can only count too much).
    odd = {**cfg("gpt-oss-20b")}
    odd["layer_types"] = ["sliding_attention"] * 23 + ["something_new"]
    assert kvlayout.from_config(odd) is None


def test_fy_kvl_004_vllm_kv_by_layer_kind():
    """FY-KVL-004: the vLLM estimate counts full layers for the context, sliding ones for at most their window plus
    what vLLM has in flight, MLA's latent without V, a recurrent state per sequence (two with prefix caching) that
    does not grow with the context."""
    g3 = {"config": summary("gemma-3-27b-it"), "weights": W}
    # At the default context the window plus two batches of 2,048 and a block (5,183 tokens) is less than the context
    # (1.4.5, #201; with vLLM's 8,192 of an H100 it covered it all).
    assert kv(g3, "vllm", context=8192, concurrency=4)["KV cache"] == \
        (10 * 16 * 256 * 8192 + 52 * 16 * 256 * 5183) * 4 * 2 and swa(1024, 8192) == 5183
    long = kv(g3, "vllm", context=131072, concurrency=1)["KV cache"]
    assert long == (10 * 16 * 256 * 131072 + 52 * 16 * 256 * swa(1024, 131072)) * 2
    assert long < 2 * 62 * 16 * 128 * 131072 * 2 * 0.3
    ds = {"config": summary("deepseek-v3"), "weights": W}
    assert kv(ds, "vllm", context=65536, concurrency=2)["KV cache"] == 61 * 576 * 65536 * 2 * 2
    # Tensor parallel splits KV heads but not the latent: 8 GPUs each hold all of it.
    assert kv(ds, "vllm", context=65536, concurrency=2, gpus=8)["KV cache"] == 61 * 576 * 65536 * 2 * 2
    nxt = {"config": summary("qwen3-next-80b-a3b-instruct"), "weights": W}
    p = kv(nxt, "vllm", context=32768, concurrency=4)
    assert p["KV cache"] == 12 * 2 * 512 * 32768 * 4 * 2
    per_seq = ((128 * 16 * 2 + 128 * 32) * 3 + 32 * 128 * 128) * 2
    assert p["Recurrent state"] == 36 * per_seq * 2 * 4 and VLLM_STATE_COPIES == 2
    assert kv(nxt, "vllm", context=65536, concurrency=4)["Recurrent state"] == p["Recurrent state"]
    e2b = {"config": summary("gemma-4-e2b-it"), "weights": W}
    assert kv(e2b, "vllm", context=32768, concurrency=1)["KV cache"] == \
        (3 * 1 * 1024 * 32768 + 12 * 1 * 512 * swa(512, 32768)) * 2


def test_fy_kvl_005_kv_heads_are_never_split():
    """FY-KVL-005: with fewer KV heads than GPUs each GPU holds a whole head (vLLM replicates it): Qwen3-Next's 2 KV
    heads on 4 GPUs are 1 per GPU, half the cache, not a quarter; with as many heads as GPUs the split is even."""
    nxt = {"config": summary("qwen3-next-80b-a3b-instruct"), "weights": W}
    one = kv(nxt, "vllm", context=8192, concurrency=1)["KV cache"]
    assert kv(nxt, "vllm", context=8192, concurrency=1, gpus=4)["KV cache"] == one // 2
    assert kv(nxt, "vllm", context=8192, concurrency=1, gpus=2)["KV cache"] == one // 2
    plain = inspect.config_summary({**json.loads((FIX / "qwen3-4b.config.json").read_text()), "num_key_value_heads": 2})
    full = kv({"config": plain, "weights": W}, "vllm", context=8192, concurrency=1)["KV cache"]
    assert kv({"config": plain, "weights": W}, "vllm", context=8192, concurrency=1, gpus=4)["KV cache"] == full // 2
    assert kv({"config": plain, "weights": W}, "vllm", context=8192, concurrency=1, gpus=2)["KV cache"] == full // 2


# ------------------------------------------------------------------ GGUF
def test_fy_kvl_006_layouts_from_real_gguf_headers():
    """FY-KVL-006: llama.cpp's own rules: Gemma 3 slides on all but every sixth layer (no list in the file), gpt-oss on
    every other one, Gemma 4 as its file lists, with its shared-KV layers and its own head sizes for sliding layers;
    an MLA file (key_length_mla) keeps K only; recurrent layers are those without KV heads (Granite 4), three of
    four (Qwen3-Next) or every layer beside attention (Falcon-H1)."""
    g3 = layout_of("gemma-3-4b-it-q4_k_m")
    assert g3["kinds"] == ("SSSSSF" * 6)[:34] and g3["sliding"] == {"heads": 4, "values": 512, "window": 1024}
    assert layout_of("gpt-oss-20b-mxfp4")["kinds"] == "SF" * 12
    e2b = layout_of("gemma-4-e2b-it-q8_0")
    assert e2b["kinds"] == "SSSSF" * 3 + "-" * 20
    assert e2b["full"] == {"heads": 1, "values": 1024} and e2b["sliding"] == {"heads": 1, "values": 512, "window": 512}
    g4 = layout_of("gemma-4-31b-it-q4_0")
    assert g4["full"] == {"heads": 4, "values": 1024} and g4["sliding"]["heads"] == 16
    mla = layout_of("deepseek-v3.1-ud-q2_k_xl-00001")
    assert mla["mla"] is True and mla["full"] == {"heads": 1, "values": 576} and mla["kinds"] == "F" * 61
    # An older DeepSeek-V2-Lite conversion without key_length_mla: llama.cpp keeps K and V of every head, as the
    # plain formula says.
    assert layout_of("deepseek-v2-lite-chat-q4_k_m") is None
    tiny = layout_of("granite-4.0-h-tiny-q4_k_m")
    assert tiny["kinds"] == ("RRRRRF" + "R" * 9 + "F" + "R" * 9 + "F" + "R" * 9 + "F" + "R" * 4)
    assert tiny["state"] == {"conv": 3 * (3072 + 2 * 128), "ssm": 128 * 3072}
    nxt = layout_of("qwen3-next-80b-a3b-q8_0-00001")
    assert nxt["kinds"] == "RRRF" * 12 and nxt["state"] == {"conv": 3 * (4096 + 2 * 16 * 128), "ssm": 128 * 4096}
    assert layout_of("falcon-h1-7b-instruct-bf16")["kinds"] == "B" * 44
    # Gemma 4 always lists its sliding layers: a file whose list was too long to keep gets no layout.
    h = header("gemma-4-e2b-it-q8_0")
    md = {k: v for k, v in h.metadata.items() if k != "gemma4.attention.sliding_window_pattern"}
    assert kvlayout.from_gguf(md, "gemma4", 35, {"gemma4.attention.sliding_window_pattern": 35}) is None
    assert kvlayout.from_gguf(md, "gemma4", 35, {}) is None


def test_fy_kvl_007_llama_cpp_kv_by_layer_kind():
    """FY-KVL-007: llama.cpp keeps context x sequences cells for full layers, window x sequences + 512 (padded to 256)
    for sliding ones, and a 32-bit state per sequence for recurrent ones; on the CPU the same."""
    g = header("gemma-3-4b-it-q4_k_m").summary()
    g["vocab"] = 262144
    tokens = 32768 * 2
    cells = gguf_swa_cells(1024, tokens, 2)
    assert cells == 2560 == (1024 * 2 + LLAMA_UBATCH + 255) // 256 * 256
    assert gguf_swa_cells(1000, 100000, 2) == 2560 and gguf_swa_cells(1000, 2000, 2) == 2048  # padded to 256
    want = (5 * 4 * 512 * tokens + 29 * 4 * 512 * cells) * 2
    assert kv({"gguf": g}, "llama-cpp", context=32768, concurrency=2)["KV cache"] == want
    assert kv({"gguf": g}, "llama-cpp", context=32768, concurrency=2, gpus=0)["KV cache"] == want
    # Short contexts: the window covers everything, so nothing changes.
    plain = 34 * 4 * 512 * 1024 * 2
    assert kv({"gguf": g}, "llama-cpp", context=512, concurrency=2)["KV cache"] == plain
    t = header("granite-4.0-h-tiny-q4_k_m").summary()
    p = kv({"gguf": t}, "llama-cpp", context=65536, concurrency=2)
    assert p["KV cache"] == 4 * 4 * 256 * 65536 * 2 * 2
    assert p["Recurrent state"] == 36 * (3 * (3072 + 256) + 128 * 3072) * 4 * 2


def test_fy_kvl_008_partial_offload_counts_the_layers_on_the_gpu():
    """FY-KVL-008: llama.cpp offloads the last layers: with 10 of Gemma 4 E2B's 35 on the GPU, all ten share KV with
    earlier layers, so the GPU holds no KV cache; with 25, the GPU has layers 10 to 34."""
    g = header("gemma-4-e2b-it-q8_0").summary()
    assert kv({"gguf": g}, "llama-cpp", context=8192, concurrency=1, gpu_layers=10)["KV cache"] == 0
    p = kv({"gguf": g}, "llama-cpp", context=8192, concurrency=1, gpu_layers=25)["KV cache"]
    # layers 10..14 = SSSSF: 4 sliding, 1 full
    assert p == (1 * 1 * 1024 * 8192 + 4 * 1 * 512 * gguf_swa_cells(512, 8192, 1)) * 2


@pytest.mark.parametrize("name", ["gemma-3-4b-it-q4_k_m", "gemma-4-e2b-it-q8_0", "granite-4.0-h-tiny-q4_k_m"])
def test_fy_kvl_009_summary_stores_the_layout(name):
    """FY-KVL-009: the GGUF summary stored with a catalog entry carries the layout (and a plain file none)."""
    h = header(name)
    assert h.summary()["kv_layout"] == kvlayout.from_gguf(h.metadata, h.architecture, h.summary()["layers"],
                                                         h.array_lengths)
    plain = gguf.parse((FIX / "qwen3-1.7b-q4_k_m.gguf-header").read_bytes()).summary()
    assert "kv_layout" not in plain


# ------------------------------------------------------------------ vLLM's tokens per step (1.4.5, #201)
def test_fy_kvl_010_batch_tokens_are_vllms_a100_choice():
    """FY-KVL-010: the vllm recipe's --max-num-batched-tokens is what vLLM 0.32 picks on an A100 for the API server:
    2,048, at most concurrency x context; for a Gemma 4 that takes images bidirectionally (12B, 26B-A4B, 31B) at
    least its largest item, a 32-frame video of 2,496 tokens, while the deployment takes media (vLLM raises its own
    default to it and refuses to start below it), never for E2B, E4B, Gemma 3 or gpt-oss; a Gemma 4 inspected before
    this counts as one that does."""
    from forgeyard.models.estimate import GEMMA4_VIDEO_ITEM, vllm_batch_tokens
    assert GEMMA4_VIDEO_ITEM == 2496 and VLLM_BATCH_TOKENS == 2048
    text = {"context": 8192, "concurrency": 4, "images": 4, "videos": 0}
    for name in ("gemma-4-12b-it", "gemma-4-26b-a4b-it", "gemma-4-31b-it"):
        s = summary(name)
        assert s["mm_item_tokens"] == 2496, name
        assert vllm_batch_tokens({"config": s}, text) == 2496
        assert vllm_batch_tokens({"config": s}, {**text, "images": 0}) == 2048          # text only: chunked
        assert vllm_batch_tokens({"config": s}, {**text, "images": 0, "videos": 1}) == 2496
        assert vllm_batch_tokens({"config": s}, {**text, "context": 256, "concurrency": 1}) == 2496  # never below
    for name in ("gemma-4-e2b-it", "gemma-4-e4b-it"):
        assert summary(name)["mm_item_tokens"] == 0
        assert vllm_batch_tokens({"config": summary(name)}, text) == 2048
    for name in ("gemma-3-12b-it", "gpt-oss-20b"):
        assert "mm_item_tokens" not in summary(name)
        assert vllm_batch_tokens({"config": summary(name)}, text) == 2048
    assert vllm_batch_tokens({"config": summary("gpt-oss-20b")}, {"context": 256, "concurrency": 2}) == 512
    old = {k: v for k, v in summary("gemma-4-e2b-it").items() if k != "mm_item_tokens"}
    assert vllm_batch_tokens({"config": old}, text) == 2496                       # inspected before 1.4.5: safe side
    assert vllm_batch_tokens({}, {}) == 2048


def test_fy_kvl_011_estimate_matches_vllm_on_an_a100():
    """FY-KVL-011: the measured case of #201 (A100 80GB, Gemma 4 12B, context 16,384 x 1, the recipe's defaults:
    images on), measured again on vLLM 0.35.0 (#386): vLLM logged max_num_batched_tokens=2496, 4.31 GiB of KV cache
    and a maximum concurrency of 2.05x, i.e. 2.102 GiB a request (0.32.0 with 16-token blocks: 7.25 GiB / 3.47x =
    2.089 GiB); the estimate counts the same 2 x 2,496 in flight and one 64-token block (it said 5.25 GiB with
    8,192). gpt-oss and Gemma 3 count 2 x 2,048; extra engine arguments that set the flag are counted (they come
    last); a recipe that leaves it to vLLM is counted with vLLM's H100 default, 8,192."""
    g4 = {"config": summary("gemma-4-12b-it"), "weights": W}
    p = kv(g4, "vllm", context=16384, concurrency=1, images=4)["KV cache"]
    assert p == (8 * 1 * 1024 * 16384 + 40 * 8 * 512 * (1024 - 1 + 2 * 2496 + 64)) * 2
    measured = 4.31 * GIB / 2.05
    assert abs(p - measured) / measured < 0.005 and p >= measured * 0.999
    e = estimate(g4, R["vllm"], {"dtype": "auto", "quantization": "none", "gpus": 1, "context": 16384,
                                 "concurrency": 1, "images": 4, "videos": 0}, device="gpu", gpu_context=0)
    assert "2 x 2,496 in flight" in next(x.detail for x in e.parts if x.label == "KV cache")
    oss = {"config": summary("gpt-oss-20b"), "weights": W}
    assert kv(oss, "vllm", context=32768, concurrency=2)["KV cache"] == \
        (12 * 8 * 128 * 32768 + 12 * 8 * 128 * swa(128, 32768)) * 2 * 2
    g3 = {"config": summary("gemma-3-12b-it"), "weights": W}
    assert kv(g3, "vllm", context=32768, concurrency=1, images=4)["KV cache"] == \
        (8 * 8 * 512 * 32768 + 40 * 8 * 512 * swa(1024, 32768)) * 2
    over = kv(oss, "vllm", context=32768, concurrency=2, extra_args=["--max-num-batched-tokens=8192"])["KV cache"]
    assert over == (12 * 8 * 128 * 32768 + 12 * 8 * 128 * swa(128, 32768, 8192)) * 2 * 2
    custom = R["vllm"].model_copy(update={"args": [a for a in R["vllm"].args
                                                   if a not in ("--max-num-batched-tokens", "{batch_tokens}")]})
    assert kv(oss, "vllm", context=32768, concurrency=2)["KV cache"] < \
        {p.label: p.bytes for p in estimate(oss, custom, {"dtype": "auto", "quantization": "none", "gpus": 1,
                                                          "context": 32768, "concurrency": 2}, device="gpu",
                                            gpu_context=0).parts}["KV cache"] == \
        (12 * 8 * 128 * 32768 + 12 * 8 * 128 * swa(128, 32768, 8192)) * 2 * 2


def test_fy_kvl_012_the_engine_gets_what_the_estimate_counted():
    """FY-KVL-012: the vllm recipe passes --max-num-batched-tokens {batch_tokens}, rendered from the same rule the
    estimate counts (2,496 for Gemma 4 12B with images, 2,048 without, min(2,048, concurrency x context) for a text
    model), so the engine and the estimate agree on every card; the flag is one Forgeyard sets (the advisor's
    extra-arguments check names it)."""
    from types import SimpleNamespace

    from forgeyard.advisor import managed_flags
    from forgeyard.models import render

    rec = R["vllm"]
    assert rec.args[rec.args.index("--max-num-batched-tokens") + 1] == "{batch_tokens}"
    assert "--max-num-batched-tokens" in managed_flags(rec)

    def args(meta, **params):
        params = {"dtype": "auto", "quantization": "none", "gpus": 1, **params}
        est = estimate(meta, rec, {**{k: q.default for k, q in rec.params.items()}, **params}, device="gpu",
                       gpu_context=0)
        model = SimpleNamespace(meta=meta, format="safetensors", engine_args={}, task="chat")
        ctx = SimpleNamespace(params=params, recipe=rec, model=model, deployment=None, estimate=est,
                              adapters=())
        a = render.args_for(ctx, rec.variants[0], render.values(ctx, rec.variants[0], [], 0))
        return int(a[a.index("--max-num-batched-tokens") + 1]), est

    g4 = {"config": summary("gemma-4-12b-it"), "weights": W, "modalities": ["image", "audio", "video"]}
    n, est = args(g4, context=16384, concurrency=1)
    assert n == 2496 and "2 x 2,496 in flight" in next(x.detail for x in est.parts if x.label == "KV cache")
    assert args(g4, context=16384, concurrency=1, images=0)[0] == 2048
    q = inspect.config_summary(json.loads((FIX / "qwen3-4b.config.json").read_text()))
    assert args({"config": q, "weights": W}, context=8192, concurrency=4)[0] == 2048
    assert args({"config": q, "weights": W}, context=512, concurrency=2)[0] == 1024


# ------------------------------------------------------------------ Qwen3.5 (1.8.1, #634)
# Qwen3.5 is a gated-delta-net hybrid like Qwen3-Next: layer i keeps a KV cache only when (i + 1) % 4 == 0
# (transformers' Qwen3_5TextConfig derives layer_types from full_attention_interval 4; llama.cpp's
# src/models/qwen35.cpp marks the rest recurrent), the others a fixed state per sequence:
#   vLLM (gated_delta_net_state_shape): conv (key_dim x key_heads x 2 + value_dim x value_heads) x (kernel - 1),
#     ssm value_heads x value_dim x key_dim;
#   llama.cpp (n_embd_r, n_embd_s): (conv_kernel - 1) x (inner_size + 2 x group_count x state_size) and
#     state_size x inner_size, the same numbers from the GGUF's ssm.* keys.
Q35_DENSE_STATE = {"conv": (128 * 16 * 2 + 128 * 48) * 3, "ssm": 48 * 128 * 128}      # 27B: 48 value heads
Q35_MOE_STATE = {"conv": (128 * 16 * 2 + 128 * 32) * 3, "ssm": 32 * 128 * 128}        # 35B-A3B: 32 value heads


def test_fy_kvl_013_qwen35_layers_from_config():
    """FY-KVL-013: Qwen3.5 27B (dense) and 35B-A3B (MoE), whose text_config gives layer_types: KV on every fourth
    layer only (16 of 64, 10 of 40), a gated-delta-net state on the others; a config without layer_types gets the
    same layers from full_attention_interval, as transformers derives them. vLLM's estimate counts the attention
    layers for the context and the recurrent ones as a fixed state."""
    dense = summary("qwen3.5-27b")["kv_layout"]
    assert dense["kinds"] == "RRRF" * 16 and dense["full"] == {"heads": 4, "values": 2 * 256}
    assert dense["state"] == Q35_DENSE_STATE
    moe = summary("qwen3.5-35b-a3b")["kv_layout"]
    assert moe["kinds"] == "RRRF" * 10 and moe["full"] == {"heads": 2, "values": 2 * 256}
    assert moe["state"] == Q35_MOE_STATE
    for name in ("qwen3.5-27b", "qwen3.5-35b-a3b"):
        text = {k: v for k, v in cfg(name)["text_config"].items() if k != "layer_types"}
        assert kvlayout.from_config(text) == summary(name)["kv_layout"], name
    p = kv({"config": summary("qwen3.5-27b"), "weights": W}, "vllm", context=32768, concurrency=4)
    assert p["KV cache"] == 16 * 4 * 512 * 32768 * 4 * 2
    per_seq = (Q35_DENSE_STATE["conv"] + Q35_DENSE_STATE["ssm"]) * 2
    assert p["Recurrent state"] == 48 * per_seq * VLLM_STATE_COPIES * 4


def test_fy_kvl_014_qwen35_layers_from_gguf():
    """FY-KVL-014: a qwen35 GGUF with an MTP block (Qwen3.8 27B: block_count 65, nextn_predict_layers 1) keeps KV on
    16 trunk layers, a state on 48, and nothing for the MTP layer in the main context (llama.cpp's
    get_memory_layers_trunk); the same when the file lists its recurrent layers (the converter writes the MTP layer
    as not recurrent); a qwen35moe file without MTP (Qwen3.5 35B-A3B) keeps KV on 10 of 40."""
    dense = layout_of("qwen3.8-27b-q4_0")
    assert dense["kinds"] == "RRRF" * 16 + "-"
    assert dense["full"] == {"heads": 4, "values": 256 + 256}
    assert dense["state"] == {"conv": 3 * (6144 + 2 * 16 * 128), "ssm": 128 * 6144} == Q35_DENSE_STATE
    h = header("qwen3.8-27b-q4_0")
    listed = {**h.metadata, "qwen35.attention.recurrent_layers": [(i + 1) % 4 != 0 for i in range(64)] + [False]}
    assert kvlayout.from_gguf(listed, "qwen35", 65, h.array_lengths)["kinds"] == "RRRF" * 16 + "-"
    moe = layout_of("qwen3.5-35b-a3b-q4_k_m")
    assert moe["kinds"] == "RRRF" * 10 and moe["full"] == {"heads": 2, "values": 512}
    assert moe["state"] == {"conv": 3 * (4096 + 2 * 16 * 128), "ssm": 128 * 4096} == Q35_MOE_STATE


def test_fy_kvl_015_qwen35_llama_cpp_estimate_of_the_reported_case():
    """FY-KVL-015: the reported deployment (#634: Qwen3.8 27B Q4_0, llama.cpp, context 80,000 x 2 requests, f16):
    KV for 16 layers, 9.77 GiB, not the 65 layers' 39.67 GiB, plus a 32-bit state of 48 layers per sequence."""
    g = header("qwen3.8-27b-q4_0").summary()
    p = kv({"gguf": g}, "llama-cpp", context=80000, concurrency=2)
    assert p["KV cache"] == 16 * 4 * (256 + 256) * 160000 * 2
    assert round(p["KV cache"] / GIB, 2) == 9.77 and round(65 * 4 * 512 * 160000 * 2 / GIB, 2) == 39.67
    assert p["Recurrent state"] == 48 * (30720 + 786432) * 4 * 2


# ------------------------------------------------------------------ MTP blocks in GGUF files (1.8.1, #635)
# A GGUF's MTP blocks come after the trunk and are counted in block_count (`nextn_predict_layers` of them). llama.cpp
# b12359 keeps no KV cache for them in the main context (create_memory: a KV cache of `il < n_layer()`,
# n_layer() = block_count - nextn) and does not load their tensors unless MTP speculation is asked for (TENSOR_SKIP:
# llama_model_base::nextn_flags; glm4, bailingmoe2 and exaone skip them always). The llama-cpp recipe never asks.
def mtp_bytes(name: str, block: int) -> int:
    return sum(t.nbytes for t in header(name).tensors if t.name.startswith(f"blk.{block}."))


def test_fy_kvl_016_mtp_blocks_keep_no_kv_cache():
    """FY-KVL-016: GLM-4.5-Air (glm4moe, 47 blocks, 1 MTP) keeps KV on its 46 trunk layers only; a file whose
    nextn_predict_layers is 0 (Ling mini 2.0) stays plain; a hybrid llama.cpp lets pick its own layers (Granite 4)
    is left as it was."""
    air = header("glm-4.5-air-q2_k")
    lay = layout_of("glm-4.5-air-q2_k")
    assert lay["kinds"] == "F" * 46 + "-" and lay["full"] == {"heads": 8, "values": 128 + 128}
    assert air.summary()["nextn_layers"] == 1
    ling = header("ling-mini-2.0-q4_k_m").summary()
    assert "kv_layout" not in ling and "nextn_layers" not in ling
    g = header("granite-4.0-h-tiny-q4_k_m")
    with_mtp = {**g.metadata, "granitehybrid.nextn_predict_layers": 1}
    assert kvlayout.from_gguf(with_mtp, "granitehybrid", 40, g.array_lengths) == layout_of("granite-4.0-h-tiny-q4_k_m")


def test_fy_kvl_017_mtp_blocks_hold_no_weights_or_kv_in_the_estimate():
    """FY-KVL-017: the llama.cpp estimate of GLM-4.5-Air Q2_K (32,768 x 2, f16) leaves out the MTP block's weights
    (1.37 GiB) and its KV cache, on a GPU and on the CPU; with one layer offloaded the GPU holds only the MTP block,
    so nothing; Qwen3.8 27B's MTP block (#634) is left out of its weights as well."""
    g = header("glm-4.5-air-q2_k").summary()
    blk = mtp_bytes("glm-4.5-air-q2_k", 46)
    assert round(blk / GIB, 2) == 1.37
    gpu = kv({"gguf": g}, "llama-cpp", context=32768, concurrency=2)
    assert gpu["KV cache"] == 46 * 8 * 256 * 65536 * 2
    assert gpu["Weights"] == sum(g["layer_bytes"][:46]) + g["output_bytes"]
    cpu = kv({"gguf": g}, "llama-cpp", context=32768, concurrency=2, gpus=0)
    assert cpu["Weights"] == g["tensor_bytes"] - blk and cpu["KV cache"] == gpu["KV cache"]
    one = kv({"gguf": g}, "llama-cpp", context=32768, concurrency=2, gpu_layers=1)
    assert one["Weights"] == 0 and one["KV cache"] == 0
    q = header("qwen3.8-27b-q4_0").summary()
    assert kv({"gguf": q}, "llama-cpp", context=8192, concurrency=1)["Weights"] == \
        q["tensor_bytes"] - q["layer_bytes"][64] - sum(t.nbytes for t in header("qwen3.8-27b-q4_0").tensors
                                                         if t.name == "token_embd.weight")
