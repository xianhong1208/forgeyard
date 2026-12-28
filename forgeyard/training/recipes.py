"""Trainer recipes (1.8.1, #41): how to run a fine-tuning program, per hardware variant. A recipe of `kind: trainer`.

Trainer recipes live apart from the engine recipes (forgeyard/models/recipes.py): nothing that deploys a model ever
sees one, and a trainer is never offered as an engine. The built-in one is `trl-lora`
(forgeyard/recipes/trainers/trl-lora.yaml), which runs Forgeyard's trainer image (images/train). A custom trainer
recipe may run another program that keeps the same contract (images/train/forgeyard_train.py: job.json and the
dataset in, metrics.jsonl, checkpoints and the adapter out; exit 0 done, 75 stopped to be resumed).

    name: trl-lora                    a-z, 0-9, '-'
    kind: trainer
    title, description, version
    methods: [lora, qlora]            what it trains: LoRA on a 16-bit base, QLoRA on a 4-bit base
    defaults: {n_epochs, batch_size, learning_rate, lora_rank, lora_alpha, lora_dropout}
                                      what "auto" means for each hyperparameter (lora_alpha 0: twice the rank)
    micro_batch: 2                    rows per forward pass; batch_size is reached by gradient accumulation
    max_length: 2048                  tokens per row; longer rows are cut there
    save_minutes: 15                  a checkpoint is at most this old
    stop_grace: 120                   seconds the program has to save a checkpoint when it is stopped
    estimate: {overhead, cpu_overhead}
                                      memory on top of the formula (forgeyard/training/estimate.py)
    args: [...]                       with {model_path} {job_in} {job_out} and any default as {n_epochs} ...
    env: {NAME: value}
    variants:                         tried in order; the first that fits a machine is used
      - name: cuda
        when: {vendor: nvidia, compute_capability: ">=7.0", driver: ">=580"}
        runtime: container
        forgeyard_image: train-cuda   Forgeyard's trainer image at the server's version (train, train-cuda,
                                      train-rocm), or `image:` any image reference
        unsupported: [qlora]          methods this variant cannot run
      - name: cpu-process
        when: {vendor: cpu}
        runtime: process
        command: /opt/trainer/bin/python   an installed program (process variants)

The server fills {model_path}, {job_in} and {job_out} with ${MODEL_PATH}, ${TRAIN_IN} and ${TRAIN_OUT}, which the
agent fills in on the machine (the read-only mounts /models/..., /job/in and the writable /job/out in a container;
the directories themselves for a process).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from forgeyard.models.recipes import NAME_RE, PLACEHOLDER_RE, When
from forgeyard.workloads.spec import ENV_KEY_RE, IMAGE_RE, RESERVED_ENV, RESERVED_ENV_PREFIXES, parse_bytes

BUILTIN_DIR = Path(__file__).resolve().parent.parent / "recipes" / "trainers"
DEFAULT = "trl-lora"
METHODS = ("lora", "qlora")
METHOD_NAMES = {"lora": "LoRA", "qlora": "QLoRA"}   # as the papers write them, in messages
FORGEYARD_TRAIN_IMAGES = ("train", "train-cuda", "train-rocm")
# What the server renders the placeholders as; the agent fills these (forgeyard/agent/workloads/plan.py).
PLACEHOLDERS = {"model_path": "${MODEL_PATH}", "job_in": "${TRAIN_IN}", "job_out": "${TRAIN_OUT}"}
MAX_RECIPE_BYTES = 32 * 1024


class TrainerRecipeError(ValueError):
    pass


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TrainerVariant(_M):
    name: str = Field(max_length=40)
    when: When
    runtime: Literal["container", "process"]
    image: Optional[str] = Field(default=None, max_length=255)
    forgeyard_image: Optional[Literal[FORGEYARD_TRAIN_IMAGES]] = None  # type: ignore[valid-type]
    entrypoint: Optional[list[Annotated[str, Field(max_length=256)]]] = Field(default=None, max_length=8)
    command: Optional[str] = Field(default=None, max_length=1024)
    env: dict[str, Annotated[str, Field(max_length=1024)]] = Field(default_factory=dict, max_length=32)
    unsupported: list[Literal[METHODS]] = Field(default_factory=list)  # type: ignore[valid-type]

    @model_validator(mode="after")
    def _runtime(self) -> "TrainerVariant":
        if self.runtime == "container":
            if self.command:
                raise ValueError(f"variant {self.name}: command is for process variants")
            if (self.image is None) == (self.forgeyard_image is None):
                raise ValueError(f"variant {self.name}: a container variant needs an image or a forgeyard_image")
            if self.image is not None and not IMAGE_RE.match(self.image):
                raise ValueError(f"variant {self.name}: image is not an image reference")
        else:
            if not self.command or not self.command.startswith("/") or "\x00" in self.command:
                raise ValueError(f"variant {self.name}: a process variant needs the absolute path of an installed "
                                 "command")
            if self.image or self.forgeyard_image or self.entrypoint:
                raise ValueError(f"variant {self.name}: image and entrypoint are for container variants")
        return self

    @property
    def gpu(self) -> bool:
        return self.when.vendor != "cpu"

    def image_ref(self, version: str) -> Optional[str]:
        """The image this variant runs: its own, or Forgeyard's trainer image at the server's version."""
        if self.forgeyard_image is None:
            return self.image
        from forgeyard.install.images import train_image

        return train_image(version, self.forgeyard_image.removeprefix("train").lstrip("-") or "cpu")


class Defaults(_M):
    n_epochs: int = Field(default=3, ge=1, le=50)
    batch_size: int = Field(default=16, ge=1, le=256)
    learning_rate: float = Field(default=2e-4, gt=0, le=1)
    lora_rank: int = Field(default=16, ge=1, le=512)
    lora_alpha: int = Field(default=0, ge=0, le=1024)      # 0: twice the rank
    lora_dropout: float = Field(default=0.05, ge=0, le=0.5)


class TrainerEstimate(_M):
    overhead: int = 1536 * 1024**2
    cpu_overhead: int = 1024**3

    @field_validator("overhead", "cpu_overhead", mode="before")
    @classmethod
    def _size(cls, v):
        return 0 if v in (0, "0") else parse_bytes(v)


class TrainerRecipe(_M):
    name: str
    kind: Literal["trainer"]
    title: str = Field(max_length=80)
    description: str = Field(default="", max_length=600)
    version: str = Field(max_length=40)
    methods: list[Literal[METHODS]] = Field(min_length=1)  # type: ignore[valid-type]
    defaults: Defaults = Field(default_factory=Defaults)
    micro_batch: int = Field(default=2, ge=1, le=256)
    max_length: int = Field(default=2048, ge=64, le=131072)
    save_minutes: int = Field(default=15, ge=1, le=1440)
    stop_grace: int = Field(default=120, ge=10, le=3600)
    estimate: TrainerEstimate = Field(default_factory=TrainerEstimate)
    args: list[Annotated[str, Field(max_length=4096)]] = Field(default_factory=list, max_length=64)
    env: dict[str, Annotated[str, Field(max_length=1024)]] = Field(default_factory=dict, max_length=32)
    variants: list[TrainerVariant] = Field(min_length=1, max_length=16)
    builtin: bool = False

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError("name: 1-40 characters, a-z, 0-9 and '-'")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> "TrainerRecipe":
        names = [v.name for v in self.variants]
        if len(set(names)) != len(names):
            raise ValueError("variants: names must be unique")
        known = set(PLACEHOLDERS) | set(Defaults.model_fields) | {"micro_batch", "max_length"}
        envs = dict(self.env)
        for v in self.variants:
            envs.update(v.env)
        for text in list(self.args) + list(envs.values()):
            for ph in PLACEHOLDER_RE.findall(text):
                if ph not in known:
                    raise ValueError(f"unknown placeholder {{{ph}}}")
        for key in envs:
            if not ENV_KEY_RE.match(key) or key in RESERVED_ENV or key.startswith(RESERVED_ENV_PREFIXES):
                raise ValueError(f"env: {key} cannot be set by a recipe")
        if self.defaults.lora_rank not in _vllm_ranks():
            raise ValueError("defaults.lora_rank must be a rank vLLM serves")
        return self

    def variant(self, name: str) -> Optional[TrainerVariant]:
        return next((v for v in self.variants if v.name == name), None)


def _vllm_ranks() -> tuple[int, ...]:
    from forgeyard.models.adapters import VLLM_RANKS

    return VLLM_RANKS


def parse_trainer(text: str, *, builtin: bool = False) -> TrainerRecipe:
    if len(text.encode("utf-8")) > MAX_RECIPE_BYTES:
        raise TrainerRecipeError("a trainer recipe is at most 32 KB")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise TrainerRecipeError(f"not valid YAML: {str(e).splitlines()[0]}") from None
    if not isinstance(data, dict):
        raise TrainerRecipeError("a recipe is a YAML mapping")
    data["builtin"] = builtin
    try:
        return TrainerRecipe.model_validate(data)
    except ValidationError as e:
        err = e.errors()[0]
        loc = ".".join(str(p) for p in err.get("loc", ()))
        raise TrainerRecipeError(f"{loc}: {str(err.get('msg', 'invalid')).removeprefix('Value error, ')}") from None


def is_trainer_yaml(text: str) -> bool:
    """A custom recipe's YAML says `kind: trainer` (the engine recipes have no kind)."""
    return re.search(r"^kind:\s*[\"']?trainer[\"']?\s*(#.*)?$", text or "", re.M) is not None


_builtin: Optional[dict[str, TrainerRecipe]] = None


def builtin_trainers() -> dict[str, TrainerRecipe]:
    global _builtin
    if _builtin is None:
        out = {}
        for path in sorted(BUILTIN_DIR.glob("*.yaml")):
            r = parse_trainer(path.read_text(encoding="utf-8"), builtin=True)
            out[r.name] = r
        _builtin = out
    return _builtin


def all_trainers(db) -> dict[str, TrainerRecipe]:
    """The built-in trainer recipes, then the custom ones (a custom recipe whose YAML says `kind: trainer`; one that
    no longer validates is skipped). The recipes API refuses a custom recipe with a built-in name."""
    from sqlalchemy import select

    from forgeyard.db import CustomRecipe

    out = dict(builtin_trainers())
    for row in db.scalars(select(CustomRecipe).order_by(CustomRecipe.name)).all():
        if not is_trainer_yaml(row.yaml):
            continue
        try:
            out[row.name] = parse_trainer(row.yaml)
        except TrainerRecipeError:
            continue
    return out


def get_trainer(db, name: Optional[str]) -> Optional[TrainerRecipe]:
    return all_trainers(db).get(name or DEFAULT)


def trainer_out(r: TrainerRecipe, text: Optional[str] = None) -> dict:
    from forgeyard import __version__

    out = {"name": r.name, "kind": "trainer", "title": r.title, "description": r.description, "version": r.version,
           "methods": list(r.methods), "builtin": r.builtin, "defaults": r.defaults.model_dump(),
           "micro_batch": r.micro_batch, "max_length": r.max_length, "save_minutes": r.save_minutes,
           "stop_grace": r.stop_grace,
           "variants": [{"name": v.name, "when": v.when.model_dump(exclude_none=True), "runtime": v.runtime,
                         "image": v.image_ref(__version__), "command": v.command, "unsupported": list(v.unsupported)}
                        for v in r.variants]}
    if text is not None:
        out["yaml"] = text
    return out


# ------------------------------------------------------------------ a job's numbers
def resolve(recipe: TrainerRecipe, hyperparameters: dict) -> dict:
    """The job's hyperparameters as numbers: "auto" becomes the recipe's default; the learning rate is the default
    times `learning_rate_multiplier` (OpenAI's name); lora_alpha "auto" is twice the rank (or the recipe's)."""
    d = recipe.defaults
    hp = hyperparameters or {}

    def pick(name, default):
        v = hp.get(name, "auto")
        return default if v == "auto" or v is None else v

    rank = int(pick("lora_rank", d.lora_rank))
    alpha = pick("lora_alpha", d.lora_alpha or 2 * rank)
    return {"n_epochs": int(pick("n_epochs", d.n_epochs)), "batch_size": int(pick("batch_size", d.batch_size)),
            "learning_rate": float(d.learning_rate) * float(pick("learning_rate_multiplier", 1.0)),
            "lora_rank": rank, "lora_alpha": int(alpha), "lora_dropout": float(pick("lora_dropout", d.lora_dropout))}


def render_args(recipe: TrainerRecipe, resolved: dict) -> list[str]:
    from forgeyard.models.recipes import render_text

    values = {**{k: str(v) for k, v in resolved.items()}, "micro_batch": str(recipe.micro_batch),
              "max_length": str(recipe.max_length), **PLACEHOLDERS}
    return [render_text(a, values) for a in recipe.args]
