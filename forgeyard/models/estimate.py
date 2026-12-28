"""How much memory a replica needs, before anything is downloaded (design section 5).

- safetensors (vLLM): weights = parameters x bytes per parameter (from the safetensors headers;
  FP8 quantisation keeps embeddings and norms in 16 bits); KV cache = 2 x layers x KV heads x
  head size x tokens x bytes, where tokens = context x concurrent sequences; plus the recipe's
  engine overhead and the CUDA context of the process.
- GGUF (llama.cpp): the exact tensor sizes from the header, the KV cache of the offloaded layers
  (f16, 2 bytes a value, or what the kv_cache parameter names: f8_e4m3, llama.cpp 1.0, 1 byte), the
  logits buffer (vocabulary x 512-token micro-batch x 4 bytes) and the recipe overhead.
- files (faster-whisper, speaches TTS): the model files plus the recipe overhead.
- two-stage speech engines (vLLM-Omni, 1.3): the talker as above (its config is the talker's), plus
  the recipe's `codec_overhead` for the audio decoder stage on the same card.
- diffusers (image generation, 1.3): the weights of every component (vLLM-Omni holds a diffusers
  pipeline in 16 bits whatever its files store; stable-diffusion.cpp the files as they are), plus what
  making the largest image the deployment allows takes: the recipe's activations per megapixel, for
  as many images at once as a request may ask (the engine makes them together), and the VAE's decode
  per megapixel, plus the engine overhead and the CUDA context. With the text encoders offloaded
  (vLLM-Omni's model offload), only the largest component is on the card at a time.
  Video models (1.3) are sized for the longest video at the largest size the deployment allows:
  the denoiser's activations per thousand tokens (tokens = latent frames x patches per frame), and the
  VAE's decode of one frame at that size (it decodes a few frames at a time), instead of per image.
- fixed: the recipe's number.
- A declared `vram` parameter replaces all of it (and is required for local:// models, whose
  files the server cannot read).

Every number is per replica and per GPU: with N GPUs (tensor parallel) weights and KV cache split
across them, the overhead and the context do not.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Optional

from forgeyard.models import kvlayout, modalities, vision
from forgeyard.models.recipes import Recipe

GIB = 1024**3
MIB = 1024**2
LLAMA_UBATCH = 512
_DTYPE_BYTES = {"bfloat16": 2, "float16": 2, "half": 2, "float32": 4, "float": 4, "fp8": 1}
# llama.cpp's KV cache types (-ctk/-ctv, the values llama-server 1.0.0 accepts) as (bytes, values) per
# block of ggml: f16 is 2 bytes a value, f8_e4m3 (1.0.0) 1, q8_0 34 bytes for 32 values. The built-in
# recipe's kv_cache parameter offers f16 and f8_e4m3; a custom recipe may name any of them.
GGUF_KV_BYTES = {"f32": (4, 1), "f16": (2, 1), "bf16": (2, 1), "f8_e4m3": (1, 1), "q8_0": (34, 32),
                 "q4_0": (18, 32), "q4_1": (20, 32), "iq4_nl": (18, 32), "q5_0": (22, 32), "q5_1": (24, 32)}


CODEC_LABEL = "Audio decoder"
STATE_LABEL = "Recurrent state"


class EstimateError(ValueError):
    pass


def gib(n: float) -> str:
    return f"{n / GIB:.2f} GiB"


@dataclass
class Part:
    label: str
    bytes: int
    detail: str = ""


@dataclass
class Estimate:
    method: str
    device: str                    # gpu | cpu
    gpus: int
    per_gpu: int = 0               # bytes reserved on each GPU
    ram: int = 0                   # bytes of host memory (CPU replicas; a GPU replica's host_parts)
    parts: list[Part] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    kv_tokens: int = 0
    # 1.4.5 (#166): what a GPU replica also keeps in the machine's RAM (llama.cpp's layers left on the CPU), which
    # `ram` then adds up and placement reserves on the machine as well.
    host_parts: list[Part] = field(default_factory=list)

    @property
    def amount(self) -> int:
        """What is reserved per device: VRAM per GPU, or RAM for a CPU replica."""
        return self.per_gpu if self.device == "gpu" else self.ram

    def as_dict(self) -> dict:
        d = asdict(self)
        d["amount"] = self.amount
        return d


def kv_tokens(recipe: Recipe, params: dict) -> int:
    context = int(params.get("context") or 0)
    if recipe.estimate.kv_sequences == "one":
        return context
    return context * int(params.get("concurrency") or 1)


def _dtype_bytes(name: str) -> float:
    return _DTYPE_BYTES.get(str(name).lower().replace("torch.", ""), 2)


# ------------------------------------------------------------------ KV by layer kind (1.4.5, #167)
# vLLM 0.32 keeps, per sequence, the last `window - 1` tokens of a sliding-window layer plus the tokens it has in
# flight: two batches (async scheduling) of up to max_num_batched_tokens (VllmConfig.max_in_flight_tokens). Left
# unset, vLLM picks that by card (engine/arg_utils.py: get_batch_defaults, for the API server): 2,048 on an A100
# and on cards under 70 GB, 8,192 on other cards of 70 GB or more (H100, H200), 16,384 from 160 GB (B200); then
# raises it for a multimodal prefix-LM model to its largest item (_get_min_mm_batched_tokens) and caps it at
# max_num_seqs x max_model_len. The estimate is made before a card is chosen, so since 1.4.5 (#201) the vllm recipe
# passes --max-num-batched-tokens {batch_tokens} itself: vLLM's own A100 choice (vllm_batch_tokens), on every card,
# which the estimate then counts exactly. A recipe that leaves it to vLLM is counted with 8,192: right or high below
# 160 GB. Plus one 16-token block, as the window may not start at a block's start. Never more than the context.
VLLM_CONCURRENT_BATCHES = 2
VLLM_BATCH_TOKENS = 2048
VLLM_UNSET_BATCH_TOKENS = 8192
BATCH_FLAG = "--max-num-batched-tokens"
# Gemma 4 with bidirectional attention over images (`use_bidirectional_attention: vision`, the 12B, 26B-A4B and
# 31B): vLLM never splits an image, audio clip or video over two steps (disable_chunked_mm_input), so a step must
# hold its largest item. That is a video: 32 frames x (70 soft tokens + 2 + 6 time-stamp tokens) = 2,496
# (models/gemma4_mm.py: get_mm_max_tokens_per_item; an image is at most 1,120, the configs say 280), whether or not
# the deployment takes video. Measured on an A100 with Gemma 4 12B: "max_num_batched_tokens=2496".
GEMMA4_TYPES = ("gemma4", "gemma4_unified")
GEMMA4_VIDEO_ITEM = 32 * (70 + 2 + 6)


def vllm_mm_item_tokens(config: dict) -> Optional[int]:
    """The largest multimodal item vLLM 0.32 must take in one step for this config.json (a multimodal prefix-LM
    model), 0 for another Gemma 4 (E2B, E4B: chunked like text), None for a model Forgeyard does not size this way."""
    if config.get("model_type") not in GEMMA4_TYPES:
        return None
    text = config.get("text_config") if isinstance(config.get("text_config"), dict) else config
    vision_cfg = config.get("vision_config") if isinstance(config.get("vision_config"), dict) else None
    if vision_cfg is None or text.get("use_bidirectional_attention") != "vision":
        return 0
    image = _int(vision_cfg.get("num_soft_tokens") or vision_cfg.get("default_output_length"))
    return max(GEMMA4_VIDEO_ITEM, image)


def _int(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def vllm_batch_tokens(meta: dict, params: dict) -> int:
    """The --max-num-batched-tokens the vllm recipe passes ({batch_tokens}): what vLLM 0.32 picks on an A100 for
    the API server (2,048), at most concurrency x context, and never less than the largest multimodal item of a
    prefix-LM model while the deployment takes media (vLLM raises its own default to it; it would refuse to start
    below it)."""
    cfg = (meta or {}).get("config") or {}
    item = cfg.get("mm_item_tokens")
    if item is None and cfg.get("model_type") in GEMMA4_TYPES:
        item = GEMMA4_VIDEO_ITEM  # added before 1.4.5 (#201): as for a Gemma 4 that takes images bidirectionally
    images = int(params.get("images", modalities.DEFAULT_IMAGES) or 0)
    videos = int(params.get("videos", modalities.DEFAULT_VIDEOS) or 0)
    item = _int(item) if images > 0 or videos > 0 else 0
    n = VLLM_BATCH_TOKENS
    context, seqs = int(params.get("context") or 0), max(1, int(params.get("concurrency") or 1))
    if context:
        n = min(n, seqs * context)
    return max(n, item)


def _flag_value(args: list, flag: str) -> Optional[str]:
    """The last value given to `flag` in an argument list (argparse keeps the last), or None."""
    value = None
    for i, a in enumerate(args):
        a = str(a)
        if a == flag and i + 1 < len(args):
            value = str(args[i + 1])
        elif a.startswith(flag + "="):
            value = a[len(flag) + 1:]
    return value


def vllm_batch_size(meta: dict, recipe: Recipe, params: dict) -> int:
    """The max_num_batched_tokens a vLLM replica runs with: what the recipe passes (or the deployment's extra engine
    arguments, which come last), else vLLM's unset default as counted above."""
    args = list(recipe.args) + list(params.get("extra_args") or [])
    value = _flag_value(args, BATCH_FLAG)
    if value == "{batch_tokens}":
        n = vllm_batch_tokens(meta, params)
    elif value is not None and value.isdigit() and int(value) > 0:
        n = int(value)
    else:
        n = VLLM_UNSET_BATCH_TOKENS
    return n


VLLM_BLOCK = 64   # vLLM's default --block-size since 0.34 (#63231; was 16)
# vLLM keeps two states per sequence of a recurrent layer with prefix caching on (mamba_cache_mode "align":
# MambaSpec.max_memory_usage_bytes); llama.cpp one, in 32-bit floats (llama_memory_recurrent, GGML_TYPE_F32).
VLLM_STATE_COPIES = 2
LLAMA_STATE_BYTES = 4
LLAMA_SWA_PAD = 256

_KIND_TEXT = {kvlayout.FULL: "full-attention", kvlayout.SLIDING: "sliding-window", kvlayout.BOTH: "full-attention"}


def _n(x: int) -> str:
    return f"{x:,}"


def vllm_kv(layout: dict, context: int, seqs: int, kv_bytes: int, gpus: int,
            batch_tokens: int = VLLM_UNSET_BATCH_TOKENS) -> tuple[int, int, str, str]:
    """(KV bytes per GPU, recurrent-state bytes per GPU, their details) of one vLLM replica, from a model's
    layout: full-attention layers hold the context, sliding-window ones at most their window plus the tokens in
    flight (two batches of `batch_tokens`), recurrent ones a fixed state; for `seqs` sequences. Tensor parallel splits the KV heads (a head is
    replicated when there are fewer heads than GPUs, so an MLA latent, one "head", always is) and the recurrent
    state."""
    kinds = layout.get("kinds") or ""
    kv, texts = 0, []
    for kind, spec_key in ((kvlayout.FULL, "full"), (kvlayout.SLIDING, "sliding")):
        layers = kinds.count(kind) + (kinds.count(kvlayout.BOTH) if kind == kvlayout.FULL else 0)
        spec = layout.get(spec_key) or {}
        if not layers or not spec:
            continue
        heads, values = int(spec.get("heads") or 0), int(spec.get("values") or 0)
        per_gpu_heads = max(1, heads // gpus)
        if kind == kvlayout.SLIDING:
            window = int(spec.get("window") or 0)
            tokens = min(window - 1 + VLLM_CONCURRENT_BATCHES * batch_tokens + VLLM_BLOCK, context)
            held = (f"{_n(tokens)} tokens (window {_n(window)} + {VLLM_CONCURRENT_BATCHES} x {_n(batch_tokens)} in "
                    "flight, at most the context)")
        else:
            tokens = context
            held = f"{_n(tokens)} tokens"
        kv += layers * per_gpu_heads * values * tokens * seqs * kv_bytes
        what = "latent" if layout.get("mla") else f"KV head{'s' if heads > 1 else ''}"
        texts.append(f"{layers} {_KIND_TEXT[kind]} layers x {heads} {what} x {values} values x {held}")
    detail = "; ".join(texts) + f"; x {seqs} sequence{'s' if seqs > 1 else ''} x {kv_bytes} B"
    if gpus > 1:
        detail += ", per GPU"
    state, state_text = 0, ""
    st = layout.get("state")
    recurrent = kinds.count(kvlayout.STATE) + kinds.count(kvlayout.BOTH)
    if st and recurrent:
        per_seq = int(st.get("conv") or 0) * kv_bytes + int(st.get("ssm") or 0) * int(st.get("ssm_bytes") or kv_bytes)
        state = recurrent * per_seq * VLLM_STATE_COPIES * seqs // gpus
        state_text = (f"{recurrent} recurrent layers x {gib(per_seq)} per sequence x {VLLM_STATE_COPIES} copies "
                      f"(prefix caching) x {seqs} sequence{'s' if seqs > 1 else ''}, the same for any context")
    return kv, state, detail, state_text


def gguf_kv(layout: dict, kinds: str, tokens: int, seqs: int, kv_num: int, kv_den: int) -> tuple[int, int]:
    """(KV bytes, recurrent-state bytes) of these llama.cpp layers (`kinds`, a slice of the layout's: the ones
    on one device) for `tokens` cells in all (context x sequences, one unified cache): a sliding-window layer
    keeps window x sequences + 512 of them, padded to 256 (llama_kv_cache_iswa), a recurrent one a 32-bit
    state per sequence."""
    kv = 0
    for kind, spec_key in ((kvlayout.FULL, "full"), (kvlayout.SLIDING, "sliding")):
        layers = kinds.count(kind) + (kinds.count(kvlayout.BOTH) if kind == kvlayout.FULL else 0)
        spec = layout.get(spec_key) or {}
        if not layers or not spec:
            continue
        cells = tokens
        if kind == kvlayout.SLIDING:
            cells = gguf_swa_cells(int(spec.get("window") or 0), tokens, seqs)
        kv += layers * int(spec.get("heads") or 0) * int(spec.get("values") or 0) * cells * kv_num // kv_den
    st = layout.get("state")
    recurrent = kinds.count(kvlayout.STATE) + kinds.count(kvlayout.BOTH)
    state = recurrent * (int(st.get("conv") or 0) + int(st.get("ssm") or 0)) * LLAMA_STATE_BYTES * max(1, seqs) \
        if st else 0
    return kv, state


def gguf_swa_cells(window: int, tokens: int, seqs: int) -> int:
    cells = min(tokens, window * max(1, seqs) + LLAMA_UBATCH)
    return (cells + LLAMA_SWA_PAD - 1) // LLAMA_SWA_PAD * LLAMA_SWA_PAD


def gguf_kv_detail(layout: dict, kinds: str, tokens: int, seqs: int, kv_label: str) -> str:
    texts = []
    for kind, spec_key in ((kvlayout.FULL, "full"), (kvlayout.SLIDING, "sliding")):
        layers = kinds.count(kind) + (kinds.count(kvlayout.BOTH) if kind == kvlayout.FULL else 0)
        spec = layout.get(spec_key) or {}
        if not layers or not spec:
            continue
        if kind == kvlayout.SLIDING:
            cells = gguf_swa_cells(int(spec.get("window") or 0), tokens, seqs)
            held = f"{_n(cells)} cells (window {_n(int(spec.get('window') or 0))} x {seqs} + 512, at most {_n(tokens)})"
        else:
            held = f"{_n(tokens)} cells"
        what = "x K only (MLA)" if layout.get("mla") else "KV heads x (K + V)"
        texts.append(f"{layers} {_KIND_TEXT[kind]} layers x {spec.get('heads')} {what} {spec.get('values')} values x "
                     f"{held}")
    return "; ".join(texts) + f" x {kv_label}"


def _safetensors(meta: dict, recipe: Recipe, params: dict, gpus: int, ctx: int, adapter_ranks=()) -> Estimate:
    cfg = meta.get("config") or {}
    weights = meta.get("weights") or {}
    if not cfg.get("layers") or not cfg.get("kv_heads") or not cfg.get("head_dim"):
        raise EstimateError("the model's config.json lacks the layer, head or head-size counts the estimate needs")
    total_params = sum((weights.get("params") or {}).values())
    dtype = params.get("dtype") or "auto"
    quant = params.get("quantization") or "none"
    if quant == "fp8":
        w = int(weights.get("linear_params", 0) * 1 + weights.get("other_params", 0) * 2)
        wdetail = f"{total_params / 1e9:.2f} B parameters, linear layers in FP8, the rest in 16 bits"
    elif dtype == "auto":
        w = int(weights.get("bytes") or 0)
        wdetail = f"{total_params / 1e9:.2f} B parameters as stored ({cfg.get('dtype')})"
    else:
        w = int(total_params * _dtype_bytes(dtype))
        wdetail = f"{total_params / 1e9:.2f} B parameters x {int(_dtype_bytes(dtype))} B ({dtype})"
    if w <= 0:
        raise EstimateError("the model's weights have no known size")
    max_ctx = int(cfg.get("max_context") or 0)
    if max_ctx and int(params.get("context") or 0) > max_ctx:
        raise EstimateError(f"context: this model supports at most {max_ctx} tokens")
    kv_dtype = 2 if cfg.get("dtype") in (None, "float32") or dtype == "auto" else int(_dtype_bytes(dtype))
    tokens = kv_tokens(recipe, params)
    layout = cfg.get("kv_layout") if isinstance(cfg.get("kv_layout"), dict) else None
    state, state_text = 0, ""
    if layout is not None:
        # 1.4.5 (#167): sliding-window, MLA, hybrid and KV-shared layers, as vLLM keeps them.
        n_seqs = 1 if recipe.estimate.kv_sequences == "one" else max(1, int(params.get("concurrency") or 1))
        kv_gpu, state, kv_text, state_text = vllm_kv(layout, int(params.get("context") or 0), n_seqs, kv_dtype, gpus,
                                                     vllm_batch_size(meta, recipe, params))
    else:
        per_token = 2 * cfg["layers"] * cfg["kv_heads"] * cfg["head_dim"] * kv_dtype
        seqs = "1 sequence" if recipe.estimate.kv_sequences == "one" else f"{params.get('concurrency')} sequences"
        kv = per_token * tokens
        # A KV head is never split: with fewer KV heads than GPUs, each GPU holds one (vLLM replicates it).
        kv_gpu = kv // gpus if cfg["kv_heads"] >= gpus else kv // cfg["kv_heads"]
        kv_text = (f"2 x {cfg['layers']} layers x {cfg['kv_heads']} KV heads x {cfg['head_dim']} x "
                   f"{tokens} tokens ({params.get('context')} x {seqs}) x {kv_dtype} B")
    est = Estimate("safetensors-kv", "gpu", gpus, kv_tokens=tokens)
    est.parts = [
        Part("Weights", w // gpus, wdetail + (f", split over {gpus} GPUs" if gpus > 1 else "")),
        Part("KV cache", kv_gpu, kv_text),
    ]
    if state:
        est.parts.append(Part(STATE_LABEL, state, state_text))
    if adapter_ranks:
        est.parts.append(_adapter_slots(meta, list(adapter_ranks), kv_dtype, gpus))
    est.parts += [
        Part("Engine overhead", recipe.estimate.overhead, "activations, CUDA graphs, workspaces (recipe)"),
        Part("CUDA context", ctx, "per process (measured on an A100)"),
    ]
    est.parts += _vision(meta, recipe, params, "safetensors")
    if recipe.estimate.codec_overhead:
        est.parts.append(Part(CODEC_LABEL, recipe.estimate.codec_overhead,
                              "the second stage (code2wav), with its own CUDA context (recipe)"))
    est.per_gpu = sum(p.bytes for p in est.parts)
    _media_note(est, meta, "safetensors", params)
    return est


def _adapter_slots(meta: dict, ranks: list[int], dtype_bytes: int, gpus: int) -> Part:
    """1.7.2 (#471): the LoRA slots vLLM reserves for the deployment's adapters (forgeyard/models/adapters.py): one per
    adapter at the rank that holds the largest. Not split over GPUs: a slot's A or B matrix is whole on every GPU for
    half of the layers, so the whole is an upper bound."""
    from forgeyard.models import adapters

    rank = adapters.vllm_rank(ranks)
    n = len(ranks)
    total = n * adapters.slot_bytes(meta, rank, dtype_bytes)
    return Part(adapters.LABEL, total, f"{n} slot{'s' if n > 1 else ''} at rank {rank} (vLLM's --max-loras "
                                       f"{n} --max-lora-rank {rank}) in every layer, {dtype_bytes} B a value"
                + (", not split over the GPUs" if gpus > 1 else ""))


def _media(meta: dict, fmt: str, params: dict) -> tuple[bool, bool]:
    """(images on, video on) for this model and these parameters."""
    kinds = modalities.of_model(meta, fmt) or []
    images = int(params.get("images", modalities.DEFAULT_IMAGES) or 0)
    videos = int(params.get("videos", modalities.DEFAULT_VIDEOS) or 0)
    return "image" in kinds and images > 0, "video" in kinds and videos > 0


def _vision(meta: dict, recipe: Recipe, params: dict, fmt: str) -> list[Part]:
    """The vision encoder's share beyond the weights (1.3): vLLM profiles it at startup on the
    largest image (and video) before it sizes the KV cache; llama.cpp keeps compute buffers for
    the projector."""
    image, video = _media(meta, fmt, params)
    parts = []
    if image and recipe.estimate.vision_overhead:
        what = "the projector's compute buffers (recipe)" if fmt == "gguf" else \
            "profiling of the largest image and its encoder cache (recipe)"
        parts.append(Part("Vision encoder", recipe.estimate.vision_overhead, what))
    if video and recipe.estimate.video_overhead:
        what = "buffers for a video's frames (recipe)" if fmt == "gguf" else "profiling of the largest video (recipe)"
        parts.append(Part("Video", recipe.estimate.video_overhead, what))
    return parts


def _media_note(est: "Estimate", meta: dict, fmt: str, params: dict) -> None:
    image, video = _media(meta, fmt, params)
    if image or video:
        est.notes.append("Images and video take context tokens too (often 256 to 1,600 per image, depending on the "
                         "model and the image's size); leave room for them in the context length.")


def _speech(recipe: Recipe, params: dict, task: Optional[str]) -> list[Part]:
    """A speech model's audio pipeline per concurrent request (llama.cpp keeps one per slot)."""
    if task != "tts" or not recipe.estimate.speech_overhead:
        return []
    n = max(1, int(params.get("concurrency") or 1))
    return [Part("Speech pipeline", recipe.estimate.speech_overhead * n,
                 f"audio code predictor and decoder buffers, {n} concurrent request{'s' if n > 1 else ''} (recipe)")]


def _gguf(meta: dict, recipe: Recipe, params: dict, gpus: int, ctx: int, device: str,
          task: Optional[str] = None) -> Estimate:
    g = meta.get("gguf") or {}
    layers = int(g.get("layers") or 0)
    if not layers or not g.get("tensor_bytes"):
        raise EstimateError("the GGUF metadata lacks the layer count or tensor sizes")
    max_ctx = int(g.get("context_length") or 0)
    if max_ctx and int(params.get("context") or 0) > max_ctx:
        raise EstimateError(f"context: this model supports at most {max_ctx} tokens")
    tokens = kv_tokens(recipe, params)
    kv_type = str(params.get("kv_cache") or "f16")
    if kv_type not in GGUF_KV_BYTES:
        raise EstimateError(f"kv_cache: {kv_type} is not a KV cache type the estimate knows")
    kv_num, kv_den = GGUF_KV_BYTES[kv_type]
    # Values in the cache per layer and token (K and V of every KV head).
    per_layer_token = int(g.get("kv_heads") or 0) * (int(g.get("key_length") or 0) + int(g.get("value_length") or 0))
    logits = int(g.get("vocab") or 0) * LLAMA_UBATCH * 4
    est = Estimate("gguf", device, gpus if device == "gpu" else 0, kv_tokens=tokens)
    kv_label = (f"{kv_num} B" if kv_den == 1 else f"{kv_num}/{kv_den} B") + f" ({kv_type})"
    kv_detail = (f"{layers} layers x {g.get('kv_heads')} KV heads x ({g.get('key_length')} + {g.get('value_length')}) x "
                 f"{tokens} tokens ({params.get('context')} x {params.get('concurrency')}) x " + kv_label)
    layout = g.get("kv_layout") if isinstance(g.get("kv_layout"), dict) else None
    if layout is not None and len(layout.get("kinds") or "") != layers:
        layout = None
    seqs = max(1, int(params.get("concurrency") or 1))
    # 1.8.1 (#635): llama.cpp does not load the MTP blocks at the end (nextn_predict_layers) unless MTP speculation is
    # asked for, which the recipe never does: they hold no weights.
    layer_bytes = list(g.get("layer_bytes") or [])
    mtp = int(g.get("nextn_layers") or 0)
    skipped = sum(layer_bytes[layers - mtp:]) if mtp else 0
    layer_bytes[layers - mtp:] = [0] * mtp
    not_loaded = f", the MTP layer{'s' if mtp > 1 else ''} not loaded" if mtp else ""

    def kv_of(start: int, end: int) -> tuple[int, int, str]:
        """KV and recurrent-state bytes of layers start..end-1 (llama.cpp offloads the last ones: their KV cache is
        on the GPU, the others' in host memory)."""
        if layout is None:
            return per_layer_token * (end - start) * tokens * kv_num // kv_den, 0, kv_detail
        kinds = layout["kinds"][start:end]
        kv, state = gguf_kv(layout, kinds, tokens, seqs, kv_num, kv_den)
        return kv, state, gguf_kv_detail(layout, kinds, tokens, seqs, kv_label)

    def state_part(state: int, start: int, end: int) -> list[Part]:
        if not state:
            return []
        kinds = layout["kinds"][start:end] if layout else ""
        n = kinds.count(kvlayout.STATE) + kinds.count(kvlayout.BOTH)
        return [Part(STATE_LABEL, state, f"{n} recurrent layers x {seqs} sequence{'s' if seqs > 1 else ''}, 32-bit, "
                                         "the same for any context")]

    if device == "cpu":
        kv, state, detail = kv_of(0, layers)
        est.parts = [
            Part("Weights", int(g["tensor_bytes"]) - skipped, f"{len(g.get('layer_bytes') or [])} blocks + embeddings, "
                                                               "memory-mapped from the cache" + not_loaded),
            Part("KV cache", kv, detail),
            *state_part(state, 0, layers),
            Part("Logits buffer", logits, f"{g.get('vocab')} tokens x {LLAMA_UBATCH} x 4 B"),
            Part("Engine overhead", recipe.estimate.cpu_overhead, "compute buffers (recipe)"),
        ]
        est.parts += _projector(meta, recipe, params) + _speech(recipe, params, task)
        est.ram = sum(p.bytes for p in est.parts)
        _media_note(est, meta, "gguf", params)
        return est
    offload = min(int(params.get("gpu_layers", 999)), layers)
    output_on_gpu = int(params.get("gpu_layers", 999)) > layers
    on_gpu = sum(layer_bytes[layers - offload:]) if offload else 0
    if output_on_gpu:
        on_gpu += int(g.get("output_bytes") or 0)
    kv, state, detail = kv_of(layers - offload, layers)
    est.parts = [
        Part("Weights", on_gpu // gpus, f"{offload} of {layers} layers on the GPU"
                                        + (" and the output layer" if output_on_gpu else "") + not_loaded),
        Part("KV cache", kv // gpus, detail),
        *[Part(p.label, p.bytes // gpus, p.detail) for p in state_part(state, layers - offload, layers)],
        Part("Logits buffer", logits, f"{g.get('vocab')} tokens x {LLAMA_UBATCH} x 4 B"),
        Part("Engine overhead", recipe.estimate.overhead, "compute buffers (recipe)"),
        Part("CUDA context", ctx, "per process"),
    ]
    est.parts += _projector(meta, recipe, params) + _speech(recipe, params, task)
    est.per_gpu = sum(p.bytes for p in est.parts)
    _media_note(est, meta, "gguf", params)
    # 1.4.5 (#166): what stays on the CPU is in the machine's RAM, and is reserved there too: the layers llama.cpp
    # does not offload (and the output layer, unless every layer is offloaded), with their KV cache. The token
    # embeddings stay memory-mapped from the cache, as on a GPU that holds every layer.
    on_cpu = layers - offload
    if on_cpu or not output_on_gpu:
        cpu_kv, cpu_state, cpu_detail = kv_of(0, on_cpu)
        weights_cpu = sum(layer_bytes[:on_cpu]) + (0 if output_on_gpu else int(g.get("output_bytes") or 0))
        what = (f"{on_cpu} of {layers} layers" if on_cpu else "") + \
            (" and " if on_cpu and not output_on_gpu else "") + ("the output layer" if not output_on_gpu else "")
        est.host_parts = [Part("Weights on the CPU", weights_cpu, what)]
        if on_cpu:
            est.host_parts.append(Part("KV cache on the CPU", cpu_kv, cpu_detail))
            est.host_parts += state_part(cpu_state, 0, on_cpu)
        est.ram = sum(p.bytes for p in est.host_parts)
        est.notes.append((f"{on_cpu} layers stay" if on_cpu else "The output layer stays") +
                         f" on the CPU: {gib(est.ram)} of the machine's RAM is reserved for "
                         f"{'them' if on_cpu else 'it'} as well.")
    return est


def _projector(meta: dict, recipe: Recipe, params: dict) -> list[Part]:
    """A GGUF vision model's projector (mmproj): its file, loaded whole (llama.cpp offloads it to the
    GPU by default), plus its compute buffers."""
    m = meta.get("mmproj") if isinstance(meta.get("mmproj"), dict) else None
    if not m:
        return []
    parts = [Part("Projector (mmproj)", int(m.get("size") or 0), f"{m.get('path')}, loaded whole")]
    return parts + _vision(meta, recipe, params, "gguf")


def _float32_bytes(meta: dict) -> Optional[int]:
    """The model's weights held in float32 (4 bytes a parameter, from the safetensors headers the catalog read), or None
    when the catalog has no parameter count (a local model, an entry without its headers)."""
    params = (meta.get("weights") or {}).get("params") if isinstance(meta.get("weights"), dict) else None
    if not isinstance(params, dict) or not params:
        return None
    n = sum(v for v in params.values() if isinstance(v, int) and not isinstance(v, bool))
    return 4 * n if n > 0 else None


def _files(meta: dict, recipe: Recipe, gpus: int, ctx: int, device: str) -> Estimate:
    w = int(meta.get("weights_bytes") or meta.get("size_bytes") or 0)
    if w <= 0:
        raise EstimateError("the model's files have no known size")
    est = Estimate("files", device, gpus if device == "gpu" else 0)
    if device == "cpu":
        widened = _float32_bytes(meta) if recipe.estimate.cpu_float32 else None
        first = Part("Model weights in float32", widened, "16-bit weights are widened on a CPU") \
            if widened is not None and widened > w else Part("Model files", w)
        est.parts = [first, Part("Engine overhead", recipe.estimate.cpu_overhead, "recipe")]
        est.ram = sum(p.bytes for p in est.parts)
    else:
        est.parts = [Part("Model files", w // gpus), Part("Engine overhead", recipe.estimate.overhead, "recipe"),
                     Part("CUDA context", ctx, "per process")]
        est.per_gpu = sum(p.bytes for p in est.parts)
    return est


DEFAULT_IMAGE_SIDE = 1024
MAX_IMAGE_SIDE = 4096


def image_side(meta: dict) -> int:
    """The model's native image side in pixels (catalog metadata; 1024 when it is not known)."""
    side = (meta.get("image") or {}).get("size") if isinstance(meta.get("image"), dict) else None
    return side if isinstance(side, int) and 64 <= side <= MAX_IMAGE_SIDE else DEFAULT_IMAGE_SIDE


def image_caps(meta: dict, params: dict) -> tuple[int, int]:
    """(the largest side in pixels, the most images per request) a deployment allows: its max_side
    (0: the model's native side) and max_images."""
    side = params.get("max_side")
    side = side if isinstance(side, int) and not isinstance(side, bool) and side > 0 else image_side(meta)
    n = params.get("max_images")
    n = n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 1
    return side, n


DEFAULT_INPUT_SIDE = 2048


def edit_caps(meta: dict, params: dict, recipe: Recipe) -> tuple[int, int]:
    """(the most input images an edit may give, the largest side of each in pixels) a deployment allows (1.5.5):
    its max_input_images, at most what its model edits (0 when the model or its engine edits nothing), and its
    max_input_side (the recipe's default when the deployment has none)."""
    from forgeyard.models import editing

    model, _ = editing.of(meta)
    if recipe.imagegen.edit is None or model == 0:
        return 0, 0
    n = params.get("max_input_images")
    n = n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 1
    side = params.get("max_input_side")
    if not (isinstance(side, int) and not isinstance(side, bool) and side > 0):
        p = recipe.params.get("max_input_side")
        side = int(p.default) if p is not None and isinstance(p.default, int) else DEFAULT_INPUT_SIDE
    return min(n, model), side


_16BIT = ("BF16", "F16", "FP16")

# Video models (1.3): what a diffusers video pipeline makes natively, when the catalog does not say.
DEFAULT_VIDEO = {"size": [832, 480], "multiple": 16, "fps": 16}
MAX_VIDEO_SIDE = 2048


@dataclass(frozen=True)
class VideoShape:
    """A video deployment's sizes (1.3), from its model and parameters: the default size and length, the
    largest frame (its long side `max_side`, at most `max_pixels`) and the longest video, the frames
    per second, and what the longest, largest video is in frames, latent frames and tokens."""

    width: int
    height: int
    multiple: int
    max_side: int
    max_pixels: int
    max_w: int
    max_h: int
    fps: int
    seconds: int
    max_seconds: int
    step: int
    frames: int
    latent_frames: int
    tokens: int


def _pos(v, default: int, low: int = 1) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= low else default


def frames_for(seconds: int, fps: int, step: int) -> int:
    """The frames an engine that makes k x step + 1 of them makes for `seconds` at `fps` (Wan: 5 s at
    16 fps is 81 frames)."""
    n = max(1, seconds * fps)
    return n // step * step + 1 if step > 1 else n


def video_native(meta: dict) -> dict:
    v = meta.get("video") if isinstance(meta.get("video"), dict) else {}
    size = v.get("size")
    ok = isinstance(size, list) and len(size) == 2 and all(isinstance(x, int) and 64 <= x <= MAX_VIDEO_SIDE for x in size)
    return {"size": list(size) if ok else list(DEFAULT_VIDEO["size"]),
            "multiple": _pos(v.get("multiple"), DEFAULT_VIDEO["multiple"]),
            "fps": _pos(v.get("fps"), DEFAULT_VIDEO["fps"])}


def video_shape(meta: dict, params: dict, step: int = 4) -> VideoShape:
    nat = video_native(meta)
    m = nat["multiple"]
    nw, nh = nat["size"]
    side = _pos(params.get("max_side"), 0, 0) or max(nw, nh)
    side = max(m, side // m * m)
    # The default size: the parameter's, else the model's own, within the largest side.
    text = str(params.get("default_size") or "auto")
    w, h = nw, nh
    if "x" in text:
        a, _, b = text.partition("x")
        if a.isdigit() and b.isdigit() and int(a) > 0 and int(b) > 0:
            w, h = int(a), int(b)
    if max(w, h) > side:
        scale = side / max(w, h)
        w, h = int(w * scale), int(h * scale)
    w, h = max(m, w // m * m), max(m, h // m * m)
    # The largest frame: the default's shape scaled so its long side is the largest side.
    scale = side / max(w, h)
    mw, mh = max(m, int(w * scale) // m * m), max(m, int(h * scale) // m * m)
    fps = _pos(params.get("fps"), 0, 0) or nat["fps"]
    most = _pos(params.get("max_seconds"), 5)
    secs = min(_pos(params.get("seconds"), most), most)
    frames = frames_for(most, fps, step)
    latent = (frames - 1) // step + 1 if step > 1 else frames
    tokens = latent * (mw // m) * (mh // m)
    return VideoShape(width=w, height=h, multiple=m, max_side=side, max_pixels=mw * mh, max_w=mw, max_h=mh, fps=fps,
                      seconds=secs, max_seconds=most, step=step, frames=frames, latent_frames=latent, tokens=tokens)


def _diffusion(meta: dict, recipe: Recipe, params: dict, gpus: int, ctx: int, device: str) -> Estimate:
    side, most = image_caps(meta, params)
    mp = side * side / 1e6
    at_once = most if recipe.estimate.parallel else 1
    est = Estimate("diffusers", device, gpus if device == "gpu" else 0)
    weights: list[Part] = []
    d = meta.get("diffusers") if isinstance(meta.get("diffusers"), dict) else None
    if d and d.get("components"):
        for name, c in d["components"].items():
            stored, n = int(c.get("bytes") or 0), int(c.get("params") or 0)
            dtype = str(c.get("dtype") or "")
            held = n * 2 if recipe.estimate.cast_16bit and dtype not in _16BIT and n and dtype.startswith("F") \
                and not dtype.startswith("F8") else stored
            what = f"{n / 1e9:.2f} B parameters" + (" in 16 bits" if held != stored else f" as stored ({dtype})")
            weights.append(Part(f"{name} ({c.get('class') or 'component'})", held, what))
    else:
        img = meta.get("image") if isinstance(meta.get("image"), dict) else {}
        sizes = img.get("bytes") if isinstance(img.get("bytes"), dict) else None
        if sizes:
            labels = {"model": "Diffusion model" if not img.get("single", True) else "Checkpoint", "vae": "VAE",
                      "llm": "Text encoder (LLM)", "t5xxl": "Text encoder (T5-XXL)", "clip_l": "CLIP-L",
                      "clip_g": "CLIP-G"}
            comps = img.get("components") or {}
            for role, n in sizes.items():
                path = meta.get("file") if role == "model" else comps.get(role)
                weights.append(Part(labels.get(role, role), int(n or 0), f"{path}, as stored"))
        else:
            w = int(meta.get("size_bytes") or 0)
            weights.append(Part("Model files", w, "as stored"))
    if not any(p.bytes for p in weights):
        raise EstimateError("the model's files have no known size")
    offload = params.get("offload") == "model" and device == "gpu" and len(weights) > 1
    if offload:
        biggest = max(weights, key=lambda p: p.bytes)
        rest = sum(p.bytes for p in weights) - biggest.bytes
        weights = [Part(biggest.label, biggest.bytes, biggest.detail + "; the other components wait in host memory "
                                                                      "(model offload)")]
        est.notes.append(f"Model offload: {gib(rest)} of weights stay in host memory and move to the card when used.")
    est.parts = weights
    if "video" in recipe.tasks:
        return _video_rest(est, meta, recipe, params, gpus, ctx, device)
    act = int(recipe.estimate.activation_per_mp * mp * at_once)
    if act:
        est.parts.append(Part("Image activations", act, f"{at_once} image{'s' if at_once > 1 else ''} at once at up to "
                                                        f"{side}x{side} ({mp:.2f} MP each, recipe)"))
    if recipe.estimate.vae_per_mp:
        est.parts.append(Part("VAE decode", int(recipe.estimate.vae_per_mp * mp), f"one {side}x{side} image at a "
                                                                                  "time (recipe)"))
    inputs, input_side = edit_caps(meta, params, recipe)
    if inputs:
        # 1.5.5 (#143): an edit model works on its input images beside the ones it makes (FLUX.2 [klein], Qwen-Image-Edit
        # put their latents in the same sequence), each at its own size or what the engine resizes it to.
        in_mp = input_side * input_side / 1e6
        cap = recipe.imagegen.edit.input_mp
        if cap is not None:
            in_mp = min(in_mp, cap)
        what = (f"{inputs} input image{'s' if inputs > 1 else ''} per request, "
                + (f"resized by the engine to about {in_mp:.2f} MP" if cap is not None and in_mp == cap
                   else f"up to {input_side}x{input_side} ({in_mp:.2f} MP)"))
        # 1.7.2 (#283): once per request, not per image made. Measured on an A100 (vLLM-Omni, FLUX.2 [klein] 4B, the
        # replica's own processes, 3 runs, no spread): two inputs and two 1024x1024 images made together peaked at
        # 19.76 GiB, 4.89 GiB over the weights, less than Z-Image-Turbo's two images without inputs (5.07 GiB).
        est.parts.append(Part("Input images", int(recipe.estimate.activation_per_mp * in_mp * inputs),
                              what + " (recipe)"))
        if recipe.estimate.vae_per_mp and not recipe.estimate.encode_in_decode:
            est.parts.append(Part("VAE encode", int(recipe.estimate.vae_per_mp * in_mp),
                                  "one input image at a time (recipe)"))
    if device == "cpu":
        est.parts.append(Part("Engine overhead", recipe.estimate.cpu_overhead, "recipe"))
        est.ram = sum(p.bytes for p in est.parts)
    else:
        est.parts.append(Part("Engine overhead", recipe.estimate.overhead, "allocator, workspaces (recipe)"))
        est.parts.append(Part("CUDA context", ctx, "per process"))
        est.per_gpu = sum(p.bytes for p in est.parts)
        if gpus > 1:
            est.notes.append("The pipeline runs on one GPU; the others are reserved but idle.")
    est.notes.append(f"Sized for the deployment's caps: {most} image{'s' if most > 1 else ''} per request, up to "
                     f"{side}x{side}" + (f"; edits with up to {inputs} input image{'s' if inputs > 1 else ''} of up to "
                                         f"{input_side}x{input_side}" if inputs else "") + ". Raising them raises this.")
    return est


def _video_rest(est: Estimate, meta: dict, recipe: Recipe, params: dict, gpus: int, ctx: int, device: str) -> Estimate:
    """A video pipeline (1.3): its weights are in `est`; adds what the longest video at the largest size
    takes while it is made and decoded."""
    vs = video_shape(meta, params, recipe.videogen.frames_step)
    act = int(recipe.estimate.activation_per_ktoken * vs.tokens / 1000)
    if act:
        est.parts.append(Part("Video activations", act, f"{vs.max_seconds} s at {vs.fps} fps ({vs.frames} frames, "
                                                        f"{vs.latent_frames} latent) at up to {vs.max_w}x{vs.max_h}: "
                                                        f"{vs.tokens:,} tokens (recipe)"))
    mp = vs.max_pixels / 1e6
    if recipe.estimate.vae_per_mp:
        est.parts.append(Part("VAE decode", int(recipe.estimate.vae_per_mp * mp), f"frames of {vs.max_w}x{vs.max_h}, a "
                                                                                  "few at a time (recipe)"))
    if device == "cpu":
        est.parts.append(Part("Engine overhead", recipe.estimate.cpu_overhead, "recipe"))
        est.ram = sum(p.bytes for p in est.parts)
    else:
        est.parts.append(Part("Engine overhead", recipe.estimate.overhead, "allocator, workspaces (recipe)"))
        est.parts.append(Part("CUDA context", ctx, "per process"))
        est.per_gpu = sum(p.bytes for p in est.parts)
        if gpus > 1:
            est.notes.append("The pipeline runs on one GPU; the others are reserved but idle.")
    est.notes.append(f"Sized for the deployment's caps: videos of up to {vs.max_seconds} s at up to "
                     f"{vs.max_w}x{vs.max_h}. Raising them raises this.")
    from forgeyard.models import videoinput

    if videoinput.takes_image(meta):
        # 1.5.5 (#143): Wan2.2-TI2V-5B puts the start image's latent in place of the first latent frame (no more tokens);
        # its VAE encode runs before the denoiser and is smaller than the decode above.
        est.notes.append("Image to video: the start image adds no tokens, and its encode runs before the denoiser, "
                         "within the VAE decode counted here. Not yet measured with a start image.")
    return est


def estimate(meta: dict, recipe: Recipe, params: dict, *, device: str, gpu_context: int,
             task: Optional[str] = None, adapter_ranks=()) -> Estimate:
    """The memory one replica needs on each device. `params` are validated already; `task` is the
    model's (a tts model on llama.cpp adds its speech pipeline); `adapter_ranks` (1.7.2): the rank of each LoRA
    adapter the deployment serves (vLLM)."""
    gpus = int(params.get("gpus") or 0) if device == "gpu" else 0
    if device == "gpu" and gpus < 1:
        raise EstimateError("a GPU replica needs at least one GPU")
    declared = params.get("vram")
    if declared:
        est = Estimate("declared", device, gpus)
        est.parts = [Part("Declared", int(declared), "set on the deployment")]
        if device == "gpu":
            est.per_gpu = int(declared)
        else:
            est.ram = int(declared)
        return est
    if meta.get("declared_only"):
        raise EstimateError("the server cannot read a local model: declare its memory (vram) on the deployment")
    method = recipe.estimate.method
    if method == "safetensors-kv":
        if device != "gpu":
            raise EstimateError(f"{recipe.name} runs on GPUs only")
        return _safetensors(meta, recipe, params, gpus, gpu_context, adapter_ranks)
    if method == "gguf":
        return _gguf(meta, recipe, params, gpus, gpu_context, device, task)
    if method == "files":
        est = _files(meta, recipe, gpus, gpu_context, device)
        extra = vision.estimate_extra(meta)
        if extra:
            # 1.4.4 (#142): Grounding DINO's text encoder and its 800-pixel image features, beyond the recipe's 1 GiB.
            est.parts.append(Part("Zero-shot detector", extra, "text encoder and image features (measured)"))
            if device == "gpu":
                est.per_gpu += extra
            else:
                est.ram += extra
        return est
    if method == "diffusers":
        return _diffusion(meta, recipe, params, gpus, gpu_context, device)
    est = Estimate("fixed", device, gpus)
    est.parts = [Part("Recipe constant", int(recipe.estimate.vram or 0))]
    if device == "gpu":
        est.parts.append(Part("CUDA context", gpu_context, "per process"))
        est.per_gpu = sum(p.bytes for p in est.parts)
    else:
        est.ram = int(recipe.estimate.vram or 0)
    return est


def gpu_memory_utilization(reserved: int, card_total: int, gpu_context: int) -> float:
    """vLLM's --gpu-memory-utilization for a replica that may use `reserved` bytes of a card.

    vLLM sizes itself to `utilization x the card's TOTAL memory` and refuses to start unless that
    much is free (measured after its own CUDA context exists). So the fraction is the reservation
    minus the context, over the total, rounded DOWN to 1/1000 (at most ~80 MiB on an 80 GB card):
    the process then stays inside what the scheduler reserved, whatever else runs on the card."""
    if card_total <= 0:
        raise EstimateError("the card's total memory is unknown")
    frac = max(0, reserved - gpu_context) / card_total
    util = int(frac * 1000) / 1000
    if util < 0.01:
        raise EstimateError("the reservation is too small for vLLM")
    return min(util, 0.99)


def headroom_note(per_gpu: int, available: Optional[int]) -> Optional[str]:
    if available is None:
        return None
    return f"{gib(available - per_gpu)} left on the card afterwards" if available >= per_gpu else None
