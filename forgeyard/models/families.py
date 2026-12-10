"""Model families a recipe can tell apart (1.6.7, #378): what `optional_args` `if_family` tests.

A family is read from the model_type (and, for Llama, the vocabulary) of the config.json the catalog kept when the
model was added, so a model added from Hugging Face gets the same engine arguments as the recommended one of its family.
The vLLM recipe uses it for tool calling and reasoning (forgeyard/recipes/vllm.yaml): a tool-call parser and, for the
models that think, a reasoning parser, chosen per family.

Arguments of the deployment's own (extra_args) or of the catalog entry (engine_args) win: an `if_family` entry that
names a flag one of them names is left out, so the flag is never passed twice.
"""

from __future__ import annotations

from typing import Callable, Optional

from forgeyard.models.estimate import GEMMA4_TYPES
from forgeyard.models.recipes import FAMILIES, engine_args_for  # noqa: F401  (FAMILIES: named here, kept with the schema)

# Llama 3, 3.1, 3.2 and 3.3 share one tokenizer of 128,256 tokens; Llama 2 and other `llama` models have others.
LLAMA3_VOCAB = 128256
# What the chat template of a model that thinks has: Qwen3's </think> (Qwen3, Qwen3-*-Thinking-2507), Gemma 4's
# <|think|>. Qwen3-Coder and Qwen3-*-Instruct-2507 are qwen3 models too, but their templates have neither: they never
# think, and vLLM's qwen3 reasoning parser would put their whole answer in `reasoning` (content null).
THINK_MARKERS = ("</think>", "<|think|>")


def template_thinks(template: str) -> bool:
    """Whether a chat template is a thinking model's."""
    return any(m in template for m in THINK_MARKERS)


def thinks(meta: Optional[dict]) -> bool:
    """For `if_model: thinks`: the catalog read the model's chat template and it thinks. A model added before 1.6.7
    (or whose template could not be read) is not known to think, and gets no reasoning parser, as before 1.6.7."""
    return (meta or {}).get("thinks") is True


def family_of(meta: Optional[dict]) -> Optional[str]:
    """The family of a catalog model (its meta), or None for any other model (a GGUF has no config.json)."""
    cfg = (meta or {}).get("config")
    if not isinstance(cfg, dict):
        return None
    kind = str(cfg.get("model_type") or "").strip().lower()
    if kind in ("qwen3", "qwen3_moe"):
        return "qwen3"
    if kind in ("qwen3_vl", "qwen3_vl_moe"):
        return "qwen3-vl"
    if kind == "gpt_oss":
        return "gpt-oss"
    if kind in GEMMA4_TYPES:
        return "gemma4"
    if kind in ("gemma3", "gemma3_text"):
        return "gemma3"
    if kind == "llama" and cfg.get("vocab") == LLAMA3_VOCAB:
        return "llama3"
    return None


def names_flag(flag: str, args: list[str]) -> bool:
    """`flag` is among `args`, alone or as --flag=value."""
    return any(a == flag or a.startswith(flag + "=") for a in args)


def family_args(recipe, meta: Optional[dict], own: list[str], has: Optional[Callable[[str], bool]] = None) -> list[str]:
    """The arguments of the recipe's `if_family` entries for this model, without an entry whose `if_model` the model
    does not have (`has`; without it only `thinks` is known) or that names a flag the deployment's or the catalog
    entry's own arguments (`own`) name."""
    family = family_of(meta)
    out: list[str] = []
    if family is None:
        return out
    has = has or (lambda feature: feature == "thinks" and thinks(meta))
    for oa in recipe.optional_args:
        if not oa.if_family or family not in oa.if_family:
            continue
        if oa.if_model is not None and not has(oa.if_model):
            continue
        if any(names_flag(a, own) for a in oa.args if a.startswith("--")):
            continue
        out += oa.args
    return out


def calls_tools(recipe, model, params: dict) -> bool:
    """Whether a deployment of this recipe and model takes chat requests with `tools`: always, unless the recipe names
    a `tools_arg` (vLLM: --tool-call-parser); then only when its arguments, its family's or its own name that flag."""
    if not recipe.tools_arg:
        return True
    own = engine_args_for(getattr(model, "engine_args", None), recipe) + [str(a) for a in params.get("extra_args") or []]
    meta = getattr(model, "meta", None)
    return names_flag(recipe.tools_arg, [*recipe.args, *family_args(recipe, meta, own), *own])
