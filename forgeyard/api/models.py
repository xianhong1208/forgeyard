"""The model catalog, recipes and model sources.

Everyone signed in sees the catalog and the recipes. Admins add and remove models, add, change
and remove custom recipes, and set which URL hosts and local directories models may come from.
Operators deploy (forgeyard.api.deployments).

Admins also set the server's Hugging Face token (1.3.1, forgeyard/models/hf_token.py): it is used to
inspect gated models and is sent to the agents that download them, unless an inspection or a
deployment brings its own.

Adding a model starts from the recommended list (forgeyard/models/recommended.yaml), a Hugging Face
search run by the server, or a source typed in. Inspecting one also says which recipe would serve
it, what one replica would reserve, and on which machines it would fit right now.
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession, selectinload

from forgeyard import audit
from forgeyard.api.deps import Caller, can_run_workloads, current, fail, require_admin
from forgeyard.config import get_settings
from forgeyard.machines import sight
from forgeyard.db import (CatalogModel, CustomRecipe, Deployment, EngineTrial, GatewayRoute, Node, get_db, new_session,
                          utcnow)
from forgeyard.models import (adapters, catalog, editing, encoders, hf_token, hub as hf_hub, inspect as inspector, modalities, recipes,
                              recommended as rec, scheduler, sources, textcls, videoinput, vision)
from forgeyard.models.catalog import Context
from forgeyard.models.estimate import EstimateError, estimate as compute_estimate
from forgeyard.models.recipes import Recipe, RecipeError
from forgeyard.security.ratelimit import limiter, retry_after
from forgeyard.workloads import images, pins, placement

router = APIRouter(prefix="/api", tags=["models"])

MODEL_NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9._-]{0,62}[a-z0-9])?$")
# 1.4.3 (#140): a model's page is /models/<name> in the console, and its API GET /api/models/<name>. These words are
# other pages there (/models/deploy, /models/deployments/…, /models/routes/…, /models/engines/…) or other API
# paths (/api/models/recommended, /search, /inspect), so no model is named after them.
RESERVED_NAMES = frozenset({"deploy", "deployments", "routes", "engines", "catalog", "sources", "recommended",
                            "search", "inspect"})
TASK_LABEL = {"adapter": "LoRA adapter", "chat": "Chat", "embed": "Embeddings", "rerank": "Rerank", "asr": "Speech to text", "tts": "Text to speech",
              "image": "Images", "video": "Video", "detect": "Object detection", "segment": "Segmentation",
              "depth": "Depth estimation", "classify": "Text classification", "image-classify": "Image classification"}
TASK_WORDS = "chat, embed, rerank, asr, tts, image, video, detect, segment, depth, image-classify, classify or adapter"


def _engine_args(raw) -> dict:
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict) or len(raw) > 16:
        raise fail(422, "invalid_engine_args", "engine_args: {recipe name: [arguments]}")
    out = {}
    for name, args in raw.items():
        if not isinstance(name, str) or not recipes.NAME_RE.match(name):
            raise fail(422, "invalid_engine_args", f"engine_args: {name!r} is not a recipe name")
        if not isinstance(args, list) or len(args) > 32 or not all(isinstance(a, str) for a in args):
            raise fail(422, "invalid_engine_args", f"engine_args.{name}: a list of at most 32 strings")
        for a in args:
            if len(a) > 4096 or any(c in a for c in "\x00\r\n"):
                raise fail(422, "invalid_engine_args", f"engine_args.{name}: one line each, at most 4096 characters")
        out[name] = list(args)
    return out


def serving(fmt: Optional[str], task: Optional[str], meta: Optional[dict],
            all_recipes: dict[str, tuple[Recipe, str]]) -> list[str]:
    """The recipes that serve a model of this format and task (any task when None), the transformers server's only for
    the models it runs and after the others (1.5.4, forgeyard/models/encoders.py), and none whose smallest context is
    above the model's own (#342)."""
    names = [n for n, (r, _) in all_recipes.items() if fmt in r.formats and (task is None or task in r.tasks)
             and (meta is None or task is None or encoders.offered(r, task, meta))
             and (meta is None or catalog.context_refusal(r, meta) is None)]
    return encoders.order(names, all_recipes, task)


def compatible(model: CatalogModel, all_recipes: dict[str, tuple[Recipe, str]]) -> list[str]:
    return serving(model.format, model.task, model.meta or {}, all_recipes)


def model_summary(m: CatalogModel) -> dict:
    meta = m.meta or {}
    out: dict = {}
    if meta.get("config"):
        c = meta["config"]
        out.update(layers=c.get("layers"), kv_heads=c.get("kv_heads"), head_dim=c.get("head_dim"),
                   max_context=c.get("max_context"), dtype=c.get("dtype"), architecture=(c.get("architectures") or [None])[0])
    if meta.get("weights"):
        out["params"] = sum((meta["weights"].get("params") or {}).values())
        out["weights_bytes"] = meta["weights"].get("bytes")
    if meta.get("gguf"):
        g = meta["gguf"]
        out.update(layers=g.get("layers"), kv_heads=g.get("kv_heads"), max_context=g.get("context_length"),
                   architecture=g.get("architecture"), params=g.get("elements"), weights_bytes=g.get("tensor_bytes"))
    if meta.get("weights_bytes"):
        out["weights_bytes"] = meta["weights_bytes"]
    return out


def model_out(m: CatalogModel, all_recipes: dict, deployments: int = 0) -> dict:
    return {"id": m.id, "name": m.name, "title": m.title, "source": m.source, "kind": m.kind, "ref": m.ref,
            "revision": m.revision, "file": m.file, "format": m.format, "task": m.task,
            "task_label": TASK_LABEL.get(m.task, m.task), "size_bytes": m.size_bytes, "engine_args": m.engine_args or {},
            "summary": model_summary(m), "recipes": compatible(m, all_recipes), "deployments": deployments,
            "gguf_files": (m.meta or {}).get("gguf_files") or [], "created_by": m.created_by, "created_at": m.created_at,
            "voices": list((m.meta or {}).get("voices") or []), "image": image_out(m.meta or {}),
            "video": video_out(m.meta or {}), "vision": vision_out(m.meta or {}),
            "classify": textcls.out(m.meta or {}), "embed": embed_out(m.meta or {}, m.task),
            "languages": languages_out(m.meta or {}), **media_out(m.meta or {}, m.format),
            # 1.7.2 (#471): a LoRA adapter's rank and layers, and the catalog model it belongs to.
            "adapter": (m.meta or {}).get("adapter") if m.task == adapters.TASK else None,
            "base": {"id": m.base.id, "name": m.base.name} if m.base is not None else None}


def embed_out(meta: dict, task: Optional[str]) -> Optional[dict]:
    """An embedding model's family, what it embeds (text, image or both), its vector size and its longest text (1.5.4),
    or None for another task."""
    if task != "embed":
        return None
    e = encoders.embed_of(meta)
    return {k: e.get(k) for k in ("family", "modalities", "dimensions", "text_max_tokens") if e.get(k) is not None}


def languages_out(meta: dict) -> Optional[list[str]]:
    """The languages its card names (or the recommended list gives it), or None: unknown (1.5.4)."""
    langs = meta.get("languages")
    return [str(x) for x in langs] if isinstance(langs, list) and langs else None


def vision_out(meta: dict) -> Optional[dict]:
    """A vision model's task, architecture and (detection) its classes (1.4), or None. A zero-shot detector (1.4.4)
    says so instead of classes: it finds what each request names (a row added before 1.4.3 is known by its config)."""
    v = meta.get("vision") if isinstance(meta.get("vision"), dict) else None
    if v is None:
        return None
    if vision.is_zero_shot(meta):
        return {"task": v.get("task") or "detect", "architecture": v.get("architecture"), "zero_shot": True}
    return {k: v.get(k) for k in ("task", "architecture", "labels", "label_examples", "problem") if v.get(k) is not None}


def image_out(meta: dict) -> Optional[dict]:
    """An image model's native size, the multiple its sizes take, and its parts: a diffusers pipeline's
    components, or the component files beside a stable-diffusion.cpp model (1.3)."""
    img = meta.get("image") if isinstance(meta.get("image"), dict) else None
    if img is None:
        return None
    d = meta.get("diffusers") if isinstance(meta.get("diffusers"), dict) else {}
    edit, generate = editing.of(meta)
    return {"size": img.get("size"), "multiple": img.get("multiple"), "single": img.get("single"),
            "edit": edit, "generate": generate,
            "components": dict(img.get("components") or {}), "pipeline": d.get("pipeline"),
            "parts": {k: {"class": v.get("class"), "params": v.get("params")} for k, v in (d.get("components") or {}).items()}}


def video_out(meta: dict) -> Optional[dict]:
    """A video model's own size, frame rate and the multiple its sizes take (1.3), its pipeline's parts, and whether
    a request may or must carry a start image (1.5.5: none, optional, required)."""
    v = meta.get("video") if isinstance(meta.get("video"), dict) else None
    if v is None:
        return None
    d = meta.get("diffusers") if isinstance(meta.get("diffusers"), dict) else {}
    return {"size": v.get("size"), "multiple": v.get("multiple"), "fps": v.get("fps"), "pipeline": d.get("pipeline"),
            "image_input": videoinput.of(meta),
            "parts": {k: {"class": c.get("class"), "params": c.get("params")} for k, c in (d.get("components") or {}).items()}}


def media_out(meta: dict, fmt: str) -> dict:
    """Licence, gated, the media it takes (None: unknown, a catalog entry from before 1.3) and its
    projector file, for the catalog and the inspection preview."""
    mm = meta.get("mmproj") if isinstance(meta.get("mmproj"), dict) else None
    return {"license": meta.get("license"), "license_from": meta.get("license_from"), "gated": bool(meta.get("gated")),
            "modalities": modalities.of_model(meta, fmt),
            "mmproj": {"path": mm.get("path"), "size": mm.get("size")} if mm else None,
            "mmproj_files": meta.get("mmproj_files") or []}


def recipe_out(r: Recipe, text: Optional[str] = None) -> dict:
    out = {"name": r.name, "title": r.title, "description": r.description, "engine": r.engine, "version": r.version,
           "tasks": r.tasks, "formats": r.formats, "api": r.api, "share": r.share, "builtin": r.builtin,
           # 1.5.2 (#95): a copy of a built-in engine ("Try this version"), and what the copy did.
           "based_on": r.based_on, "copy": r.copy_of.model_dump() if r.copy_of is not None else None,
           "estimate": r.estimate.method,
           # 1.7.2 (#471): it can serve LoRA adapters beside its model.
           "adapters": bool(r.lora_args),
           "media": r.media.model_dump() if r.media is not None else None,
           "tts": r.tts.model_dump() if r.tts is not None else None,
           "params": {k: p.model_dump(exclude_none=True) for k, p in r.params.items()},
           "devices": sorted({"gpu" if v.gpu else "cpu" for v in r.variants}),
           # image_check: ids are recorded for the image, so a copy loaded with `docker load` is
           # checked and run on a machine that cannot reach the registry (workloads/images.py).
           "variants": [{"name": v.name, "vendor": v.when.vendor, "runtime": v.runtime, "image": v.image,
                         "image_check": images.check_for(v.image) is not None,
                         "arch": v.when.arch, "compute_capability": v.when.compute_capability,
                         "driver": v.when.driver,
                         "engine": v.engine.url if v.engine else v.command} for v in r.variants]}
    if text is not None:
        out["yaml"] = text
    return out


def _counts(db: DbSession) -> dict[int, int]:
    from forgeyard.models import trials

    out = dict(db.execute(select(Deployment.model_id, func.count()).where(trials.not_trial())
                          .group_by(Deployment.model_id)).all())
    # 1.7.2 (#471): an adapter counts the deployments that serve it.
    out.update(db.execute(select(GatewayRoute.adapter_id, func.count()).where(GatewayRoute.adapter_id.is_not(None))
                          .group_by(GatewayRoute.adapter_id)).all())
    return out


@router.get("/models")
def list_models(caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    all_r = catalog.all_recipes(db)
    counts = _counts(db)
    rows = db.scalars(select(CatalogModel).order_by(CatalogModel.name)).all()
    from forgeyard.models import trials

    # 1.5.2 (#95, PR 4): each engine's latest finished trial and whether one runs now (its card shows them).
    last, running = trials.last_per_recipe(db), {t.recipe for t in trials.running(db)}
    view = sight.for_caller(db, caller)   # 1.7.1 (#465): a trial's machine
    out = {"models": [model_out(m, all_r, counts.get(m.id, 0)) for m in rows],
           "recipes": [{**recipe_out(r), "last_trial": view.redact(last.get(r.name)), "trial_running": r.name in running}
                       for r, _ in all_r.values()],
           "can_manage": caller.user.role == "admin", "can_deploy": can_run_workloads(caller.user),
           # Whether the server has a Hugging Face token (the deploy form says its own field is an override).
           "hf_token_set": hf_token.info(db)["set"]}
    if caller.user.role == "admin":
        out["sources"] = sources_out(db)
    return out


class InspectIn(BaseModel):
    source: str = Field(max_length=1024)
    revision: Optional[str] = Field(default=None, max_length=128)
    file: Optional[str] = Field(default=None, max_length=512)
    # GGUF vision models: the projector file (mmproj-*.gguf) to use with it. Not given: the
    # repository's F16 one (else BF16, Q8_0, the first) when it has any; "none": none.
    mmproj: Optional[str] = Field(default=None, max_length=512)
    # Gated repositories: used for these requests only, never stored with the catalog entry. Not
    # given: the server's token, when an admin set one.
    token: Optional[str] = Field(default=None, max_length=512)
    format: Optional[str] = Field(default=None, max_length=16)       # local models
    size_bytes: Optional[int] = Field(default=None, ge=0)             # local models
    # Image models for stable-diffusion.cpp (1.3): the component files beside the model file, by role
    # (vae, llm, t5xxl, clip_l, clip_g). Not given: found by their names.
    components: Optional[dict[str, Optional[str]]] = None
    # What the model does (chat, embed, rerank, asr, tts, image); for an inspection, what the suggestion
    # is for (default: what Hugging Face says). "image" reads a GGUF repository as an image model.
    task: Optional[str] = Field(default=None, max_length=16)
    # Image models for stable-diffusion.cpp (1.5.5, #143): how many input images it edits (0: none) and whether it makes
    # images from text. Not given: read from its names. A diffusers pipeline says it itself (these are not read).
    image_edit: Optional[int] = Field(default=None, ge=0, le=editing.MAX_INPUTS)
    image_generate: Optional[bool] = None


class ModelIn(InspectIn):
    name: str = Field(max_length=64)
    title: Optional[str] = Field(default=None, max_length=120)
    engine_args: Optional[dict] = None
    # 1.7.2 (#471): a LoRA adapter's base, the catalog model (name or id) it was trained on.
    base: Optional[str] = Field(default=None, max_length=64)


def _recommended_components(source: str, file: Optional[str]) -> Optional[dict]:
    """The component files the recommended list names for this source and file (an image model for
    stable-diffusion.cpp), or None."""
    try:
        e = next((e for e in rec.recommended().models if e.source == source.strip() and e.components
                  and (e.file or None) == (file or None)), None)
    except rec.RecommendedError:
        return None
    return dict(e.components) if e is not None else None


def _inspect(db: DbSession, body: InspectIn) -> dict:
    try:
        src = sources.parse_source(body.source)
    except sources.SourceError as e:
        raise fail(422, "invalid_source", str(e)) from None
    if body.components is None and body.task == "image":
        body.components = _recommended_components(body.source, body.file)
    s = catalog.get_sources(db)
    try:
        meta = inspector.inspect_source(src, ref=body.revision, file=body.file, endpoint=s["hf_endpoint"],
                                        policy=catalog.hf_policy(), url_policy=catalog.url_policy(db),
                                        local_dirs=s["local_dirs"],
                                        token=hf_token.choose(body.token, hf_token.get(db) if src.kind == "hf" else None),
                                        fmt=body.format, size_bytes=body.size_bytes, mmproj=body.mmproj,
                                        task=body.task if body.task in recipes.TASKS + (adapters.TASK,) else None,
                                        components=body.components)
    except (inspector.InspectError, sources.SourceError) as e:
        raise fail(422, "cannot_inspect", str(e)) from None
    if body.image_edit is not None or body.image_generate is not None:
        editing.describe(meta, edit=body.image_edit, generate=body.image_generate)
    return meta


class InspectPreviewIn(InspectIn):
    # What the suggestion is for: the task chosen (default: what Hugging Face says), the recipe
    # and device to estimate with (default: the first recipe that serves it, on a GPU if one is free).
    recipe: Optional[str] = Field(default=None, max_length=40)
    device: Optional[str] = Field(default=None, max_length=8)


def _gpu_available(db: DbSession) -> bool:
    """Some online machine has a GPU Forgeyard may use."""
    nodes = db.scalars(select(Node).where(Node.status == "online").options(selectinload(Node.accelerators))).all()
    return any(placement.is_gpu(a) and placement.is_allowed(n, a) for n in nodes for a in n.accelerators)


def suggest(db: DbSession, meta: dict, task: Optional[str], recipe_name: Optional[str] = None,
            device: Optional[str] = None) -> dict:
    """The recipe to serve an inspected (not yet added) model with, what one replica would reserve
    with that recipe's defaults, and where it would fit now."""
    from forgeyard.api.deployments import fit_default_context, normalise_params  # deployments imports this module's neighbours

    all_r = catalog.all_recipes(db)
    fmt = meta.get("format")
    usable = serving(fmt, task, meta, all_r)
    if not usable:
        what = f"{fmt} {TASK_LABEL.get(task, task).lower()}" if task else str(fmt)
        return {"recipe": None, "recipes": [], "error": f"No recipe serves {what} models."}
    name = recipe_name if recipe_name in usable else usable[0]
    recipe = all_r[name][0]
    has_gpu = any(v.gpu for v in recipe.variants)
    has_cpu = any(not v.gpu for v in recipe.variants)
    if device == "cpu" and has_cpu or device == "gpu" and has_gpu:
        dev = device
    else:
        dev = "gpu" if has_gpu and (not has_cpu or _gpu_available(db)) else "cpu"
    out: dict = {"recipe": name, "recipes": usable, "device": dev, "devices": (["gpu"] if has_gpu else []) + (["cpu"] if has_cpu else [])}
    try:
        params = normalise_params(recipe, {"gpus": 1 if dev == "gpu" else 0})
        fit_default_context(recipe, {}, params, meta)
        est = compute_estimate(meta, recipe, params, device=dev, gpu_context=scheduler.gpu_context(), task=task)
    except EstimateError as e:
        out["error"] = str(e)
        return out
    except HTTPException as e:  # normalise_params: a custom recipe whose defaults do not validate
        out["error"] = e.detail.get("message") if isinstance(e.detail, dict) else str(e.detail)
        return out
    model = CatalogModel(name="new-model", source=meta.get("repo") or "", kind=meta.get("kind") or "hf",
                         revision=meta.get("revision"), file=meta.get("file"), format=fmt, task=task or "chat",
                         meta=meta, engine_args={})

    class _Dep:  # what rendering needs before the deployment exists
        served_name = "new-model"

    ctx = Context(_Dep(), model, recipe, params, est, dev, params["share"], params["gpus"], None, 1)  # type: ignore[arg-type]
    pv = scheduler.preview(db, ctx)
    machines = [{"name": m["name"], "status": m["status"], "fits": m["fits"], "reason": m["reason"],
                 "gpus": m.get("gpus") or [], "short_by": m.get("short_by")} for m in pv.get("machines") or []]
    out.update(params=params, estimate=est.as_dict(), fits=pv["fits"], machines=machines,
               summary=pv.get("summary"))
    return out


def bases_for(db: DbSession, meta: dict) -> list[str]:
    """1.7.2 (#471): the catalog models an inspected adapter can be added for (its base, by repository)."""
    return [m.name for m in db.scalars(select(CatalogModel).where(CatalogModel.task == "chat")
                                       .order_by(CatalogModel.name)).all()
            if adapters.base_problem(meta, m) is None]


@router.post("/models/inspect")
def inspect_model(body: InspectPreviewIn, _: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    meta = _inspect(db, body)
    if "adapter" in meta:
        # 1.7.2 (#471): a LoRA adapter runs in a deployment of its base: no engine of its own, nothing to estimate.
        preview = {k: v for k, v in meta.items() if k != "files"} | {"file_count": len(meta.get("files") or [])}
        return {"meta": preview | media_out(meta, meta["format"]), "recipes": [], "suggestion": None,
                "bases": bases_for(db, meta)}
    all_r = catalog.all_recipes(db)
    fmt = meta.get("format")
    task = body.task if body.task in recipes.TASKS else meta.get("task_hint")
    fits = serving(fmt, task, meta, all_r)
    preview = {k: v for k, v in meta.items() if k not in ("files",)}
    preview["file_count"] = len(meta.get("files") or [])
    preview.update(media_out(meta, fmt))
    return {"meta": preview, "recipes": fits,
            "suggestion": suggest(db, meta, task, body.recipe, body.device if body.device in ("gpu", "cpu") else None)}


# ------------------------------------------------------------------ recommended models, Hugging Face search
def _catalog_names(db: DbSession) -> dict[tuple[str, Optional[str]], str]:
    """(source, GGUF file) -> catalog name, for "already in the catalog"."""
    return {(m.source, m.file): m.name for m in db.scalars(select(CatalogModel)).all()}


@router.get("/models/recommended")
def recommended_models(_: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    try:
        data = rec.recommended()
    except rec.RecommendedError as e:
        raise fail(500, "recommended_broken", f"The recommended models file is broken: {e}") from None
    have = _catalog_names(db)
    # 1.5.4 (Q5): one repository can be two entries (image classification and image embeddings): matched by task too.
    tasks = {(m.source, m.file, m.task): m.name for m in db.scalars(select(CatalogModel)).all()}
    fits = _fits_now(db, data.models)
    return {"groups": [g.model_dump() for g in data.groups],
            "models": [e.model_dump() | {"in_catalog": tasks.get((e.source, e.file, e.task))
                                         if _twice(data, e) else have.get((e.source, e.file)),
                                         "fits_on": fits.get(e.name)} for e in data.models]}


def _fits_now(db: DbSession, entries) -> dict[str, list[dict]]:
    """#684: {entry name: the machines one replica would fit on now, [{name, gpus}]}, for "Fits my machines" on the
    list. The amount is the entry's memory_gib (what Forgeyard's estimate gives with the recipe's defaults:
    scripts/check_recommended.py), checked by the same per-machine placement as the suggestion of an inspection
    (scheduler.evaluate, whose verdicts are the suggestion's `machines`). An entry whose recipe is unknown or whose
    defaults do not validate is left out (no answer, not "fits nowhere")."""
    from forgeyard.api.deployments import normalise_params  # deployments imports this module's neighbours
    from forgeyard.models.estimate import Estimate

    all_r = catalog.all_recipes(db)
    out: dict[str, list[dict]] = {}
    for e in entries:
        if e.recipe not in all_r:
            continue
        recipe = all_r[e.recipe][0]
        dev = "cpu" if e.device == "cpu" else "gpu"
        try:
            params = normalise_params(recipe, {"gpus": 1 if dev == "gpu" else 0})
        except HTTPException:
            continue
        need = int(e.memory_gib * 1024**3)
        est = Estimate(method="recommended", device=dev, gpus=params["gpus"],
                       per_gpu=need if dev == "gpu" else 0, ram=0 if dev == "gpu" else need)
        model = CatalogModel(name="new-model", source=e.source, kind="hf", revision=e.revision, file=e.file,
                             format=e.format, task=e.task, meta={"repo": e.source.removeprefix("hf://")}, engine_args={})

        class _Dep:  # what rendering needs before the deployment exists
            served_name = "new-model"

        ctx = Context(_Dep(), model, recipe, params, est, dev, params["share"], params["gpus"], None, 1)  # type: ignore[arg-type]
        out[e.name] = [{"name": v.name, "gpus": [a.index for a in v.option.cards] if v.option else []}
                       for v in scheduler.evaluate(db, ctx) if v.fits]
    return out


def _twice(data, e) -> bool:
    """The recommended list has this source (and file) under another task as well."""
    return any(o.source == e.source and o.file == e.file and o.task != e.task for o in data.models)


# A person searching sends a request per keystroke pause; Hugging Face is asked at most this often.
SEARCH_PER_MINUTE = 30


@router.get("/models/search")
def search_hub(q: str = Query(default="", max_length=200), task: Optional[str] = Query(default=None, max_length=16),
               format: Optional[str] = Query(default=None, max_length=16), limit: int = Query(default=20),
               caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    """Search Hugging Face through the server (admins: the people who add models)."""
    try:
        query = hf_hub.make_query(q, task, format, limit)
    except ValueError as e:
        raise fail(422, "bad_search", str(e)) from None
    wait = limiter.hit(f"hub-search:{caller.user.id}", SEARCH_PER_MINUTE)
    if wait:
        raise fail(429, "rate_limited", "Too many searches in a minute. Wait a moment.", retry_after=retry_after(wait))
    s = get_settings()
    try:
        results, cached = hf_hub.hub.search(s.hf_endpoint, query, hf_hub.policy(s.model_allow_private_hosts))
    except hf_hub.HubError as e:
        raise fail(503, "hub_unreachable",
                   f"Cannot reach Hugging Face from the server ({e}). The recommended models still work; "
                   "a model can also be added by its source.") from None
    have = {src: name for (src, _f), name in _catalog_names(db).items()}
    all_r = catalog.all_recipes(db)
    out = []
    for r in results:
        r = dict(r)
        r["in_catalog"] = have.get(r["source"])
        r["recipes"] = serving(r["format"], r["task"], None, all_r)
        out.append(r)
    return {"results": out, "cached": cached, "endpoint": s.hf_endpoint.rstrip("/")}


@router.post("/models", status_code=201)
def add_model(body: ModelIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    name = body.name.strip().lower()
    if not MODEL_NAME_RE.match(name):
        raise fail(422, "bad_name", "name: 1-64 characters, a-z, 0-9, '.', '_' and '-'")
    if name in RESERVED_NAMES:
        raise fail(422, "reserved_name", f"{name} names another page of the console: choose another name.")
    if db.scalar(select(CatalogModel.id).where(CatalogModel.name == name)) is not None:
        raise fail(409, "name_taken", f"The catalog already has a model named {name}.")
    engine_args = _engine_args(body.engine_args)
    meta = _inspect(db, body)
    task = (body.task or meta.get("task_hint") or "").strip()
    if task == adapters.TASK or "adapter" in meta:
        return _add_adapter(db, body, caller, name, task, meta)
    if task not in recipes.TASKS:
        raise fail(422, "task_required", f"task: say what the model does ({TASK_WORDS})")
    if task in vision.TASKS and (why := vision.refusal(task, meta)):
        # 1.4: a model the vision server cannot load, or one without a permissive licence.
        raise fail(422, "not_a_vision_model", why)
    if task == "image" and "image" not in meta and meta.get("kind") != "local":
        raise fail(422, "not_an_image_model", "This repository is not one Forgeyard can make images with: a diffusers "
                                              "pipeline (model_index.json) or GGUF / safetensors files for "
                                              "stable-diffusion.cpp.")
    if task == "video" and "video" not in meta and meta.get("kind") != "local":
        raise fail(422, "not_a_video_model", "This repository is not one Forgeyard can make videos with: a diffusers "
                                             "text-to-video pipeline (model_index.json naming WanPipeline).")
    if task == "image" and "video" in meta:
        raise fail(422, "not_an_image_model", "This repository is a video pipeline: add it as a video model.")
    if task == "image" and "image" in meta and editing.of(meta) == (0, False):
        # 1.5.5 (#143): neither makes images from text nor edits from a prompt (an inpainting pipeline needs a mask).
        raise fail(422, "not_an_image_model", "This model neither makes images from text nor edits them from a prompt "
                                              "(an inpainting model needs a mask, which Forgeyard does not take).")
    if task == textcls.TASK and "classify" not in meta and meta.get("kind") != "local":
        # 1.4.4 (#144): a text classifier's labels are read from its config.json (safetensors repositories).
        raise fail(422, "not_a_text_classifier", textcls.refusal(None))
    if why := encoders.add_refusal(task, meta, meta.get("format"), catalog.all_recipes(db)):
        # 1.5.4: no engine serves it as this task (a multimodal embedding model vLLM would need chat messages for).
        raise fail(422, "no_engine", why)
    if task in ("tts", "image", "video", textcls.TASK) + vision.TASKS:
        # A speech model's projector (llama.cpp) or audio config is its voice and decoder, not media it
        # takes in chat.
        meta["modalities"] = []
    if not meta.get("license"):
        # A conversion without a licence of its own (a GGUF or ONNX repository) from the recommended list:
        # the original model's licence, saying where it comes from.
        try:
            origin = next((e for e in rec.recommended().models if e.source == body.source.strip() and e.license_from
                           and (e.file or None) == (meta.get("file") or None)), None)
        except rec.RecommendedError:
            origin = None
        if origin is not None:
            meta["license"], meta["license_from"] = origin.license, origin.license_from
    if not meta.get("languages") and task in ("embed", textcls.TASK):
        # 1.5.4: a card that names no language (CLIP, SigLIP): the languages the recommended list gives the model.
        try:
            entry = next((e for e in rec.recommended().models if e.source == body.source.strip() and e.task == task
                          and e.languages), None)
        except rec.RecommendedError:
            entry = None
        if entry is not None:
            meta["languages"] = list(entry.languages)
    src = sources.parse_source(body.source)
    m = CatalogModel(name=name, title=(body.title or "").strip() or None, source=str(src), kind=src.kind,
                     ref=meta.get("ref"), revision=meta.get("revision"), file=meta.get("file"),
                     format=meta["format"], task=task, meta=meta, engine_args=engine_args,
                     size_bytes=int(meta.get("size_bytes") or 0), created_by=caller.user.username)
    db.add(m)
    db.flush()
    audit.record(db, "model.added", actor=caller.user, target=name, ip=caller.ip, model_id=m.id, source=m.source,
                 revision=m.revision, file=m.file, task=task)
    db.commit()
    return {"model": model_out(m, catalog.all_recipes(db))}


def _add_adapter(db: DbSession, body: ModelIn, caller: Caller, name: str, task: str, meta: dict) -> dict:
    """1.7.2 (#471): a LoRA adapter, for the catalog model it was trained on (`base`)."""
    if "adapter" not in meta:
        raise fail(422, "not_an_adapter", "This is not a LoRA adapter (no adapter_config.json on Hugging Face). "
                                          "Adapters are added from Hugging Face.")
    if task != adapters.TASK:
        raise fail(422, "is_an_adapter", "This repository is a LoRA adapter: add it as an adapter of its base model.")
    if not (body.base or "").strip():
        raise fail(422, "adapter_base_required", "base: the catalog model the adapter was trained on.")
    base = db.scalar(select(CatalogModel).where(CatalogModel.name == body.base.strip()))
    if base is None and body.base.strip().isdigit():
        base = db.get(CatalogModel, int(body.base.strip()))
    if base is None:
        raise fail(404, "base_not_found", f"No model {body.base.strip()!r} in the catalog.")
    if why := adapters.base_problem(meta, base):
        raise fail(422, "adapter_base_mismatch", f"This adapter is not for {base.name}: {why}.")
    src = sources.parse_source(body.source)
    m = CatalogModel(name=name, title=(body.title or "").strip() or None, source=str(src), kind=src.kind,
                     ref=meta.get("ref"), revision=meta.get("revision"), file=None, format=meta["format"],
                     task=adapters.TASK, meta=meta, engine_args={}, size_bytes=int(meta.get("size_bytes") or 0),
                     created_by=caller.user.username, base_model_id=base.id)
    db.add(m)
    db.flush()
    audit.record(db, "model.added", actor=caller.user, target=name, ip=caller.ip, model_id=m.id, source=m.source,
                 revision=m.revision, task=adapters.TASK, base=base.name)
    db.commit()
    return {"model": model_out(m, catalog.all_recipes(db))}


def _by_ref(db: DbSession, ref: str) -> CatalogModel:
    """A catalog model by its name, else by its id."""
    m = db.scalar(select(CatalogModel).where(CatalogModel.name == ref))
    if m is None and ref.isdigit():
        m = db.get(CatalogModel, int(ref))
    if m is None:
        raise fail(404, "not_found", f"No model {ref!r} in the catalog.")
    return m


@router.get("/models/{ref}")
def model_page(ref: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """A catalog model's page (1.4.3, #140; everyone signed in): the model, its files and sizes, each machine's cache
    entry for it and the engine there, where it fits now with each engine's defaults, and its deployments. Declared
    after /models/recommended and /models/search, so those stay theirs (and are no model's name)."""
    from forgeyard.models import pages

    m = _by_ref(db, ref)
    all_r = catalog.all_recipes(db)
    names = compatible(m, all_r)
    return {"model": model_out(m, all_r, _counts(db).get(m.id, 0)), **pages.model_page(db, m, all_r, sight.for_caller(db, caller)),
            "recipes": [recipe_out(all_r[n][0]) for n in names],
            "can_manage": caller.user.role == "admin", "can_deploy": can_run_workloads(caller.user)}


class ModelPatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=120)
    task: Optional[str] = Field(default=None, max_length=16)
    engine_args: Optional[dict] = None


@router.patch("/models/{model_id}")
def change_model(model_id: int, body: ModelPatch, caller: Caller = Depends(require_admin),
                 db: DbSession = Depends(get_db)):
    m = db.get(CatalogModel, model_id)
    if m is None:
        raise fail(404, "not_found", "No such model.")
    changed = {}
    if body.title is not None:
        m.title = body.title.strip() or None
        changed["title"] = m.title
    if body.task is not None:
        if body.task not in recipes.TASKS:
            raise fail(422, "bad_task", f"task: {TASK_WORDS}")
        if adapters.TASK in (m.task, body.task) and body.task != m.task:
            # 1.7.2 (#471): an adapter is never a model of its own, nor a model an adapter.
            raise fail(422, "bad_task", "A LoRA adapter stays an adapter, and a model never becomes one: add it again.")
        if body.task in vision.TASKS and body.task != m.task and (why := vision.refusal(body.task, m.meta or {})):
            raise fail(422, "not_a_vision_model", why)
        if body.task != m.task and (why := _classify_retask(body.task, m)):
            raise fail(422, "not_a_text_classifier", why)
        if body.task != m.task and (why := encoders.add_refusal(body.task, m.meta or {}, m.format,
                                                                catalog.all_recipes(db))):
            raise fail(422, "no_engine", why)
        m.task = body.task
        changed["task"] = m.task
    if body.engine_args is not None:
        m.engine_args = _engine_args(body.engine_args)
        changed["engine_args"] = m.engine_args
    audit.record(db, "model.changed", actor=caller.user, target=m.name, ip=caller.ip, model_id=m.id, **changed)
    db.commit()
    return {"model": model_out(m, catalog.all_recipes(db), _counts(db).get(m.id, 0))}


def _classify_retask(task: str, m: CatalogModel) -> Optional[str]:
    """Why a catalog model cannot become a text classification model, or a classifier a reranker (1.4.4, #144), or
    None. Its labels were read when it was added as a classifier; an entry added as something else has none."""
    meta = m.meta or {}
    if task == textcls.TASK and "classify" not in meta and m.kind != "local":
        return ("Forgeyard read no labels for this model when it was added. Add it again from its source as a text "
                "classification model, so its config.json is read.")
    if task == "rerank" and isinstance(meta.get("classify"), dict) and meta["classify"].get("labels", 0) > 1:
        return (f"This is a text classifier with {meta['classify']['labels']} labels, not a reranker: a reranker has "
                "one output (num_labels 1 in its config.json).")
    return None


@router.delete("/models/{model_id}")
def remove_model(model_id: int, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    m = db.get(CatalogModel, model_id)
    if m is None:
        raise fail(404, "not_found", "No such model.")
    from forgeyard.models import trials

    if db.scalar(select(EngineTrial.id).where(EngineTrial.model_id == m.id, EngineTrial.state == trials.RUNNING)):
        raise fail(409, "trial_running", f"A trial of an engine with {m.name} is running. Wait for it, or cancel it on "
                                         "the engine's page.")
    used = db.scalars(select(Deployment.name).where(Deployment.model_id == m.id)).all()
    if used:
        raise fail(409, "model_in_use", f"{m.name} is deployed as {', '.join(used)}. Delete those deployments first.")
    serving_it = db.scalars(select(Deployment.name)
                            .join(GatewayRoute, GatewayRoute.adapter_deployment_id == Deployment.id)
                            .where(GatewayRoute.adapter_id == m.id)).all()
    if serving_it:
        # 1.7.2 (#471): an adapter that deployments serve.
        raise fail(409, "model_in_use", f"Deployments serve {m.name}: {', '.join(serving_it)}. Remove it from them "
                                        "first (Edit).")
    kids = db.scalars(select(CatalogModel.name).where(CatalogModel.base_model_id == m.id)
                      .order_by(CatalogModel.name)).all()
    if kids:
        # 1.7.2 (#471): a base model whose adapters are in the catalog.
        raise fail(409, "base_has_adapters", f"The catalog has LoRA adapters of {m.name}: {', '.join(kids)}. Remove "
                                             "them first.")
    name = m.name
    from forgeyard.machines.hub import hub
    from forgeyard.models import prefetch

    # Its downloads ahead of a deployment (1.4) go with it (ON DELETE CASCADE); their agents stop them.
    downloading = {r.node_id for r in prefetch.active_rows(db, model_id=m.id)}
    from forgeyard.training import adapters as trained

    trained_job = trained.job_of_model(m)   # 1.8.1 (#578): a trained adapter's files go with it
    db.delete(m)
    audit.record(db, "model.removed", actor=caller.user, target=name, ip=caller.ip, model_id=model_id)
    db.commit()
    if trained_job is not None:
        trained.remove(trained_job)
    for node_id in downloading:
        hub.poke(node_id)
    return {"ok": True}


# ------------------------------------------------------------------ recipes
@router.get("/recipes")
def list_recipes(_: Caller = Depends(current), db: DbSession = Depends(get_db)):
    return {"recipes": [recipe_out(r, t) for r, t in catalog.all_recipes(db).values()]}


# How long an engine's page waits for each machine to list its images again (?refresh=true).
LIST_TIMEOUT = 10.0


def _recipe_page(request: Request, name: str, listing: bool) -> dict | list:
    from forgeyard.models import pages

    db = new_session()
    try:
        caller = current(request, db)
        found = catalog.all_recipes(db).get(name)
        if found is None:
            raise fail(404, "not_found", "No such recipe.")
        if listing:
            view = sight.for_caller(db, caller)
            return [SimpleNamespace(id=n.id, name=n.name) for n in pages.listable(db) if view.sees(n.id)]
        return {"recipe": recipe_out(*found), **pages.engine_page(db, found[0], sight.for_caller(db, caller)),
                # 1.5.2 (#95): per variant, what the server recorded for its pinned image (a copy's: Try this version).
                "pins": {v.name: got for v in found[0].variants
                         if (got := pins.signatures(db, [v.image or ""]).get(v.image or "")) is not None},
                "can_manage": caller.user.role == "admin",
                # 1.5.2 (#95): Download to… for the engine alone (operators and admins, as for models).
                "can_download": can_run_workloads(caller.user)}
    finally:
        db.close()


@router.get("/recipes/{name}")
async def get_recipe(name: str, request: Request, refresh: bool = Query(default=False)):
    """An engine (its recipe and YAML) and its page (1.4.3, #140; everyone signed in): each machine with the variant it
    would run and whether its image (the machine's last image listing) or program (its cache report) is there, and
    the deployments and catalog models that use it. With ?refresh=true the connected machines list their images
    again first (each answer is kept)."""
    from forgeyard.machines import imagecopy

    if refresh:
        nodes = await run_in_threadpool(_recipe_page, request, name, True)

        async def ask(node) -> None:
            try:
                await asyncio.wait_for(imagecopy.list_answer(node), LIST_TIMEOUT)
            except (imagecopy.CopyFailed, asyncio.TimeoutError):
                pass   # its last listing stands

        await asyncio.gather(*(ask(n) for n in nodes))
    return await run_in_threadpool(_recipe_page, request, name, False)


class RecipeIn(BaseModel):
    yaml: str = Field(max_length=recipes.MAX_RECIPE_BYTES)


def _parse(text: str) -> Recipe:
    try:
        return recipes.parse_recipe(text)
    except RecipeError as e:
        raise fail(422, "invalid_recipe", str(e)) from None


def _parse_trainer(text: str):
    from forgeyard.training import recipes as trainers

    try:
        return trainers.parse_trainer(text)
    except trainers.TrainerRecipeError as e:
        raise fail(422, "invalid_recipe", str(e)) from None


def _trainer_images(r) -> list:
    from forgeyard import __version__

    return [v.image_ref(__version__) or v.command for v in r.variants]


def trainers_builtin() -> dict:
    from forgeyard.training import recipes as trainers

    return trainers.builtin_trainers()


@router.post("/recipes", status_code=201)
def add_recipe(body: RecipeIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    from forgeyard.training import recipes as trainers

    if trainers.is_trainer_yaml(body.yaml):
        # 1.8.1 (#576): a custom trainer recipe (`kind: trainer`), kept with the custom engine recipes.
        t = _parse_trainer(body.yaml)
        if t.name in recipes.builtin_recipes() or t.name in trainers.builtin_trainers():
            raise fail(409, "builtin_name", f"{t.name} is a built-in recipe; give yours another name.")
        if db.scalar(select(CustomRecipe.id).where(CustomRecipe.name == t.name)) is not None:
            raise fail(409, "name_taken", f"A recipe named {t.name} already exists.")
        db.add(CustomRecipe(name=t.name, yaml=body.yaml, created_by=caller.user.username))
        audit.record(db, "recipe.created", actor=caller.user, target=t.name, ip=caller.ip, engine="trainer",
                     images=_trainer_images(t))
        db.commit()
        return {"recipe": trainers.trainer_out(t, body.yaml)}
    r = _parse(body.yaml)
    if r.name in trainers_builtin():
        raise fail(409, "builtin_name", f"{r.name} is a built-in recipe; give yours another name.")
    if r.name in recipes.builtin_recipes():
        raise fail(409, "builtin_name", f"{r.name} is a built-in recipe; give yours another name.")
    if db.scalar(select(CustomRecipe.id).where(CustomRecipe.name == r.name)) is not None:
        raise fail(409, "name_taken", f"A recipe named {r.name} already exists.")
    db.add(CustomRecipe(name=r.name, yaml=body.yaml, created_by=caller.user.username))
    audit.record(db, "recipe.created", actor=caller.user, target=r.name, ip=caller.ip, engine=r.engine,
                 images=[v.image or (v.engine.url if v.engine else v.command) for v in r.variants])
    db.commit()
    return {"recipe": recipe_out(r, body.yaml)}


@router.put("/recipes/{name}")
def change_recipe(name: str, body: RecipeIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    row = db.scalar(select(CustomRecipe).where(CustomRecipe.name == name))
    if row is None:
        if name in recipes.builtin_recipes():
            raise fail(409, "builtin", "Built-in recipes cannot be changed; add a custom one with another name.")
        raise fail(404, "not_found", "No such recipe.")
    from forgeyard.training import recipes as trainers

    if trainers.is_trainer_yaml(row.yaml) or trainers.is_trainer_yaml(body.yaml):
        if not (trainers.is_trainer_yaml(row.yaml) and trainers.is_trainer_yaml(body.yaml)):
            raise fail(422, "kind_changed", "A trainer recipe stays a trainer recipe, and an engine recipe an engine "
                                            "recipe; add a new recipe instead.")
        t = _parse_trainer(body.yaml)
        if t.name != name:
            raise fail(422, "name_changed", "The recipe's name cannot change; add a new recipe instead.")
        row.yaml = body.yaml
        row.updated_at = utcnow()
        audit.record(db, "recipe.updated", actor=caller.user, target=name, ip=caller.ip, images=_trainer_images(t))
        db.commit()
        return {"recipe": trainers.trainer_out(t, body.yaml)}
    r = _parse(body.yaml)
    if r.name != name:
        raise fail(422, "name_changed", "The recipe's name cannot change; add a new recipe instead.")
    row.yaml = body.yaml
    row.updated_at = utcnow()
    audit.record(db, "recipe.updated", actor=caller.user, target=name, ip=caller.ip,
                 images=[v.image or (v.engine.url if v.engine else v.command) for v in r.variants])
    db.flush()
    pins.prune(db)   # 1.5.2: an image the edit no longer names loses its recorded ids (when no other copy names it)
    db.commit()
    pins.changed(db)   # 1.8.0 (#196): and on the other servers
    return {"recipe": recipe_out(r, body.yaml)}


@router.delete("/recipes/{name}")
def remove_recipe(name: str, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    row = db.scalar(select(CustomRecipe).where(CustomRecipe.name == name))
    if row is None:
        if name in recipes.builtin_recipes():
            raise fail(409, "builtin", "Built-in recipes cannot be removed.")
        raise fail(404, "not_found", "No such recipe.")
    from forgeyard.models import trials

    from forgeyard.db import TrainingJob
    from forgeyard.training import jobs as tj

    jobs = db.scalars(select(TrainingJob.public_id).where(TrainingJob.recipe == name,
                                                          TrainingJob.status.not_in(tj.FINISHED))).all()
    if jobs:
        raise fail(409, "recipe_in_use", f"{name} is the trainer of {len(jobs)} training jobs that are not finished. "
                                         "Cancel them first.", jobs=list(jobs))
    if db.scalar(select(EngineTrial.id).where(EngineTrial.recipe == name, EngineTrial.state == trials.RUNNING)):
        raise fail(409, "trial_running", f"A trial of {name} is running. Cancel it on the engine's page first.")
    used = db.scalars(select(Deployment.name).where(Deployment.recipe == name, trials.not_trial())).all()
    if used:
        raise fail(409, "recipe_in_use", f"{name} is used by {', '.join(used)}. Delete those deployments first.")
    db.delete(row)
    audit.record(db, "recipe.deleted", actor=caller.user, target=name, ip=caller.ip)
    # 1.5.2: a download of this engine alone that is under way ends with it (its agent is told at once).
    from forgeyard.machines.hub import hub
    from forgeyard.models import prefetch

    told = prefetch.end_engine(db, name, f"the engine {name} was deleted")
    db.flush()
    pins.prune(db)   # 1.5.2: a copy's images lose their recorded ids once no other copy names them
    db.commit()
    pins.changed(db)   # 1.8.0 (#196): and on the other servers
    for node_id in set(told):
        hub.poke(node_id)
    return {"ok": True}


# ------------------------------------------------------------------ sources
class SourcesIn(BaseModel):
    url_hosts: list[str] = Field(default_factory=list, max_length=64)
    local_dirs: list[str] = Field(default_factory=list, max_length=64)


_HOST_RE = re.compile(r"^(\*\.)?[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?)+$")


def sources_out(db: DbSession) -> dict:
    """The source allowlists, which of them still come from .env (D1), and the server's Hugging Face
    token (whether one is set, never the token)."""
    from forgeyard import settings_check

    return {**catalog.get_sources(db), "env_seeds": settings_check.env_seeds(get_settings(), db, catalog.SOURCES_KEY),
            "hf_token": hf_token.info(db)}


@router.get("/model-sources")
def get_sources(_: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    return {"sources": sources_out(db)}


class HfTokenIn(BaseModel):
    token: str = Field(max_length=hf_token.MAX_LENGTH)


@router.put("/hf-token")
def set_hf_token(body: HfTokenIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    """Set (or replace) the server's Hugging Face token. Stored encrypted; never returned."""
    try:
        hf_token.put(db, body.token, caller.user.username)
    except hf_token.TokenError as e:
        raise fail(422, "bad_token", str(e)) from None
    audit.record(db, "hf_token.set", actor=caller.user, ip=caller.ip)
    db.commit()
    return {"hf_token": hf_token.info(db)}


@router.delete("/hf-token")
def clear_hf_token(caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    if hf_token.clear(db):
        audit.record(db, "hf_token.cleared", actor=caller.user, ip=caller.ip)
        db.commit()
    return {"hf_token": hf_token.info(db)}


@router.put("/model-sources")
def set_sources(body: SourcesIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    hosts = []
    for h in body.url_hosts:
        h = h.strip().lower().rstrip(".")
        if not h:
            continue
        if not _HOST_RE.match(h):
            raise fail(422, "bad_host", f"{h!r} is not a host name (example.org or *.example.org)")
        hosts.append(h)
    dirs = []
    for d in body.local_dirs:
        d = d.strip()
        if not d:
            continue
        norm = re.sub(r"/+", "/", d).rstrip("/")
        if not norm.startswith("/") or norm in ("", "/") or ".." in norm.split("/") or "\x00" in norm:
            raise fail(422, "bad_dir", f"{d!r}: an absolute directory other than /")
        dirs.append(norm)
    before = catalog.get_sources(db)
    catalog.set_sources(db, sorted(set(hosts)), sorted(set(dirs)), caller.user.username)
    audit.record(db, "model_sources.changed", actor=caller.user, ip=caller.ip,
                 before={"url_hosts": before["url_hosts"], "local_dirs": before["local_dirs"]},
                 after={"url_hosts": sorted(set(hosts)), "local_dirs": sorted(set(dirs))})
    db.commit()
    return {"sources": sources_out(db)}
