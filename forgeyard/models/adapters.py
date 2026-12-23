"""LoRA adapters (1.7.2, #471): a catalog entry of its own (task "adapter", `base_model_id` naming the catalog model it
was trained on), served by a deployment of that model under its own name and gateway route.

- Adding one reads its adapter_config.json (PEFT) on Hugging Face: the rank, the layers it adapts and the model it was
  trained on, which must be the catalog base's repository. What vLLM refuses to load is refused here first
  (vllm/lora/peft_helper.py at v0.35.0: `_validate_features`, `validate_legal`).
- A deployment of the base names the adapters it serves. Each gets a route (`gateway_routes.adapter_deployment_id`,
  `adapter_id`) with the deployment's replicas as its local target and the adapter's name inside the engine as the
  target's `upstream_model`, so keys, /v1/models, usage and the wait queue work per adapter as for any route.
- The engine starts with the recipe's `lora_args` and one `<name>=${ADAPTER_PATH_<i>}` argument per adapter; the agent
  fetches each adapter beside the model and fills in its path (machines/protocol.py: FEATURE_ADAPTERS). Adding or
  removing an adapter restarts the replicas: vLLM loads them at startup only (no runtime loading).
- vLLM reserves `max_loras` slots of `max_lora_rank` in every layer it can adapt, whichever layers the adapters touch
  (vllm/lora/layers/base_linear.py: create_lora_weights): `slot_bytes` counts that for the estimate.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import CatalogModel, GatewayRoute, RouteTarget
from forgeyard.machines.protocol import ADAPTER_PATH_VAR, MAX_ADAPTERS

TASK = "adapter"
CONFIG_FILE = "adapter_config.json"
WEIGHTS_FILE = "adapter_model.safetensors"
# vLLM's accepted --max-lora-rank values (vllm/config/lora.py: MaxLoRARanks, the same at v0.32.0 and v0.35.0).
VLLM_RANKS = (1, 8, 16, 32, 64, 128, 256, 320, 512)
# The most adapters one deployment serves: each is a slot vLLM reserves memory for.
MAX_PER_DEPLOYMENT = MAX_ADAPTERS
# The estimate's part for the adapter slots.
LABEL = "LoRA adapters"
# What the agent fills in for the i-th adapter (forgeyard/agent/workloads/plan.py).
PATH_VAR = ADAPTER_PATH_VAR


class AdapterError(ValueError):
    """An adapter Forgeyard (or vLLM) cannot serve: `code` for the API, the text for people."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def summary(config: dict) -> dict:
    """What the catalog keeps of an adapter_config.json, or AdapterError for one vLLM would refuse to load."""
    if not isinstance(config, dict):
        raise AdapterError("not_an_adapter", "adapter_config.json is not a JSON object")
    peft = str(config.get("peft_type") or "").upper()
    if peft != "LORA":
        raise AdapterError("adapter_not_lora", f"this is a {peft or 'an unknown'} adapter: only LoRA adapters are served")
    ranks = [config.get("r"), *((config.get("rank_pattern") or {}).values()
                                if isinstance(config.get("rank_pattern"), dict) else [])]
    if not all(isinstance(r, int) and not isinstance(r, bool) and r > 0 for r in ranks):
        raise AdapterError("not_an_adapter", "adapter_config.json has no valid rank (r)")
    why = []
    if config.get("use_dora"):
        why.append("it is a DoRA adapter")
    if config.get("bias") not in (None, "none") or config.get("lora_bias"):
        why.append("it trains biases")
    if config.get("modules_to_save"):
        why.append(f"it saves whole modules ({', '.join(map(str, config['modules_to_save']))})")
    init = config.get("init_lora_weights", True)
    if isinstance(init, str) and init.lower() not in ("gaussian", "eva", "orthogonal", "mica", "lora_ga"):
        why.append(f"its initialisation ({init}) changes the base model's weights")
    if config.get("layer_replication") or config.get("alora_invocation_tokens") or config.get("use_qalora"):
        why.append("it uses a PEFT feature vLLM does not run")
    if why:
        raise AdapterError("adapter_not_supported", "vLLM cannot serve this adapter: " + "; ".join(why))
    rank = max(ranks)
    if rank > VLLM_RANKS[-1]:
        raise AdapterError("adapter_rank", f"its rank is {rank}; vLLM serves adapters of rank {VLLM_RANKS[-1]} at most")
    targets = config.get("target_modules")
    base = config.get("base_model_name_or_path")
    return {"peft_type": "LORA", "rank": rank, "alpha": config.get("lora_alpha"),
            "target_modules": sorted(map(str, targets)) if isinstance(targets, list) else targets,
            "base_model": base.strip() if isinstance(base, str) and base.strip() else None}


def rank_of(m: CatalogModel) -> int:
    return int(((m.meta or {}).get("adapter") or {}).get("rank") or 0)


def base_problem(adapter_meta: dict, base: CatalogModel) -> Optional[str]:
    """Why an adapter is not one of `base` (None: it is): the model its adapter_config.json names must be the
    catalog model's Hugging Face repository (the case of the name aside)."""
    named = ((adapter_meta.get("adapter") or {}).get("base_model") or "").strip()
    repo = str((base.meta or {}).get("repo") or "").strip()
    if base.task != "chat" or base.format != "safetensors":
        return f"{base.name} is a {base.format} {base.task} model: adapters are served for safetensors chat models"
    if not named:
        return "its adapter_config.json names no base model (base_model_name_or_path), so it cannot be checked"
    if not repo or named.lower() != repo.lower():
        return (f"it was trained on {named}, and {base.name} is {repo or 'not a Hugging Face model'}: add it for a "
                "catalog model of that repository")
    return None


def vllm_rank(ranks) -> int:
    """The smallest --max-lora-rank vLLM accepts that holds every one of these ranks."""
    top = max([1, *ranks])
    return next(r for r in VLLM_RANKS if r >= top)


def intermediate_size(cfg: dict, weights: dict) -> int:
    """The MLP's width: config.json's intermediate_size (catalog entries from 1.7.2 on), else what the parameter count
    leaves for three MLP matrices per layer after the embeddings and attention (an entry added before; tied
    embeddings assumed, so an untied model gets a wider, larger figure)."""
    if int(cfg.get("intermediate_size") or 0) > 0:
        return int(cfg["intermediate_size"])
    h, layers = int(cfg.get("hidden_size") or 0), int(cfg.get("layers") or 0)
    q = int(cfg.get("heads") or 0) * int(cfg.get("head_dim") or 0)
    kv = int(cfg.get("kv_heads") or 0) * int(cfg.get("head_dim") or 0)
    total = sum((weights.get("params") or {}).values())
    if not h or not layers or not total:
        return 4 * h
    rest = total - int(cfg.get("vocab") or 0) * h - layers * (2 * h * q + 2 * h * kv)
    return max(h, rest // (3 * h * layers))


def slot_bytes(meta: dict, rank: int, dtype_bytes: int) -> int:
    """One adapter slot of `rank` as vLLM reserves it in a dense decoder: in each layer A (rank x in) and B (out x rank)
    for q, k and v (qkv_proj, three slices), o_proj, gate and up (gate_up_proj, two slices) and down_proj, whichever of
    them the adapters adapt: rank x (7 hidden + 2 q + 2 kv + 3 intermediate) values a layer."""
    cfg = meta.get("config") or {}
    h, layers = int(cfg.get("hidden_size") or 0), int(cfg.get("layers") or 0)
    q = int(cfg.get("heads") or 0) * int(cfg.get("head_dim") or 0)
    kv = int(cfg.get("kv_heads") or 0) * int(cfg.get("head_dim") or 0)
    inter = intermediate_size(cfg, meta.get("weights") or {})
    return rank * layers * (7 * h + 2 * q + 2 * kv + 3 * inter) * dtype_bytes


@dataclass
class Served:
    """One adapter a deployment serves: the name the engine knows it by, and its catalog entry."""
    name: str
    model: CatalogModel

    @property
    def meta(self) -> dict:
        return self.model.meta or {}


def served_by(db: DbSession, deployment_id: int) -> list[Served]:
    """The adapters a deployment serves, in the order they were added: each route's own local target names the adapter
    inside the engine (its upstream model)."""
    rows = db.execute(select(GatewayRoute, CatalogModel)
                      .join(CatalogModel, CatalogModel.id == GatewayRoute.adapter_id)
                      .where(GatewayRoute.adapter_deployment_id == deployment_id)
                      .order_by(GatewayRoute.id)).all()
    out = []
    for route, model in rows:
        own = db.scalar(select(RouteTarget.upstream_model).where(RouteTarget.route_id == route.id,
                                                                 RouteTarget.deployment_id == deployment_id))
        out.append(Served(own or route.served_name, model))
    return out


def routes_of(db: DbSession, deployment_id: int) -> list[GatewayRoute]:
    return list(db.scalars(select(GatewayRoute).where(GatewayRoute.adapter_deployment_id == deployment_id)
                           .order_by(GatewayRoute.id)).all())


def lora_values(adapters) -> dict:
    """{max_loras} and {max_lora_rank} for the recipe's lora_args."""
    return {"max_loras": str(len(adapters)), "max_lora_rank": str(vllm_rank(rank_of(a.model) for a in adapters))}


def module_args(adapters) -> list[str]:
    """One `<name>=${ADAPTER_PATH_<i>}` per adapter, for vLLM's --lora-modules; the agent fills in each path."""
    return [f"{a.name}=${{{PATH_VAR.format(i)}}}" for i, a in enumerate(adapters)]
