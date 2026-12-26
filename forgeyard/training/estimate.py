"""How much memory a training job needs on each GPU (or in RAM on a CPU), before anything runs (1.8.1, #41).

From the base model's safetensors headers and config.json (what the catalog already read, forgeyard/models/inspect.py)
and the job's numbers, in parts like the serving estimate (forgeyard/models/estimate.py):

- base weights: as stored for LoRA (16-bit), about 0.52 bytes a linear parameter for QLoRA (NF4 with double
  quantisation, 4.127 bits; QLoRA paper) plus the other parameters (embeddings, norms) at 2 bytes; float32 on a CPU
  (the trainer holds a CPU model in float32: 4 bytes a parameter);
- LoRA parameters φ = rank x (d_in + d_out) per adapted linear layer: the attention projections (q, k, v, o) and the
  MLP's three (gate, up, down) of each layer. Their weight, gradient and AdamW's two moments in float32: 16 x φ
  (QLoRA's paged 8-bit AdamW: 10 x φ);
- activations with gradient checkpointing: each layer's input kept (layers x micro_batch x max_length x hidden x 2
  bytes) and one layer recomputed (micro_batch x max_length x hidden x 18 bytes); a CPU trains without checkpointing:
  each layer's activations (layers x micro_batch x max_length x hidden x 34 bytes);
- logits and their gradient in float32: micro_batch x max_length x vocabulary x 8 bytes (TRL does not chunk the
  loss), the largest part for small models with large vocabularies;
- the recipe's overhead (allocator, CUDA context, kernels workspace), or its cpu_overhead on a CPU.

The terms are the standard accounting; the numbers are not yet calibrated on hardware (#583 measures the peak on the
lab GPUs, and each job's events will show the difference).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from forgeyard.models.estimate import EstimateError, Part
from forgeyard.training.recipes import TrainerRecipe

NF4_BYTES = 4.127 / 8
ADAPTED_PER_LAYER = 7      # q, k, v, o, gate, up, down


@dataclass
class TrainingEstimate:
    device: str                   # gpu | cpu
    amount: int                   # bytes per GPU, or of RAM
    parts: list[Part] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"device": self.device, "amount": self.amount,
                "parts": [{"label": p.label, "bytes": p.bytes, "detail": p.detail} for p in self.parts]}


def lora_params(cfg: dict, rank: int) -> int:
    """Trainable parameters of a LoRA of this rank on every linear layer of the decoder."""
    hidden = int(cfg.get("hidden_size") or 0)
    heads, kv_heads, head_dim = int(cfg.get("heads") or 0), int(cfg.get("kv_heads") or 0), int(cfg.get("head_dim") or 0)
    inter = int(cfg.get("intermediate_size") or 0)
    q_out = heads * head_dim or hidden
    kv_out = kv_heads * head_dim or hidden
    per_layer = (hidden + q_out) + 2 * (hidden + kv_out) + (q_out + hidden) + 2 * (hidden + inter) + (inter + hidden)
    return rank * per_layer * int(cfg.get("layers") or 0)


def training(meta: dict, recipe: TrainerRecipe, method: str, resolved: dict, *, device: str) -> TrainingEstimate:
    cfg = meta.get("config") or {}
    weights = meta.get("weights") or {}
    layers, hidden, vocab = int(cfg.get("layers") or 0), int(cfg.get("hidden_size") or 0), int(cfg.get("vocab") or 0)
    if not layers or not hidden or not vocab or not cfg.get("intermediate_size"):
        raise EstimateError("the model's config.json lacks the layer, width or vocabulary sizes the training estimate "
                            "needs")
    total = sum((weights.get("params") or {}).values())
    if total <= 0:
        raise EstimateError("the model's weights have no known size")
    micro = min(recipe.micro_batch, int(resolved["batch_size"]))
    seq = recipe.max_length
    parts = []
    if device == "cpu":
        parts.append(Part("Base weights", total * 4, f"{total / 1e9:.2f} B parameters in float32"))
    elif method == "qlora":
        linear, other = int(weights.get("linear_params") or total), int(weights.get("other_params") or 0)
        parts.append(Part("Base weights", int(linear * NF4_BYTES + other * 2),
                          f"{linear / 1e9:.2f} B linear parameters in 4 bits (NF4), the rest in 16 bits"))
    else:
        stored = int(weights.get("bytes") or 0) or total * 2
        parts.append(Part("Base weights", stored, f"{total / 1e9:.2f} B parameters as stored"))
    phi = lora_params(cfg, int(resolved["lora_rank"]))
    per = 10 if method == "qlora" and device == "gpu" else 16
    parts.append(Part("LoRA parameters and optimizer", phi * per,
                      f"{phi / 1e6:.1f} M trainable parameters x {per} B (weights, gradients, AdamW)"))
    if device == "cpu":
        act = layers * micro * seq * hidden * 34
        detail = f"{layers} layers x {micro} rows x {seq} tokens, without checkpointing"
    else:
        act = layers * micro * seq * hidden * 2 + micro * seq * hidden * 18
        detail = f"{layers} layers x {micro} rows x {seq} tokens, with gradient checkpointing"
    parts.append(Part("Activations", act, detail))
    parts.append(Part("Logits", micro * seq * vocab * 8, f"{micro} rows x {seq} tokens x {vocab:,} tokens of "
                                                         "vocabulary, float32 with gradients"))
    over = recipe.estimate.cpu_overhead if device == "cpu" else recipe.estimate.overhead
    parts.append(Part("Overhead", over, "the trainer's runtime and allocator"))
    return TrainingEstimate(device, sum(p.bytes for p in parts), parts)
