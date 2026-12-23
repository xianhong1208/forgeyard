"""Model deployments: a catalog model + a recipe + parameters, expanded into a service workload
(placed by the model scheduler) and a gateway route (served at /v1 by the gateway, M4).

Admins and operators estimate, create, change (1.3.1), stop, start and delete deployments; everyone
signed in sees them and can send a short test request ("try it") to a ready replica, and use them
through the gateway with an API key or the playground.

Changing a deployment (PATCH, 1.3.1) checks the new estimate and placement like a deploy, saves, and
restarts the replicas on the new settings: one at a time when there are several (the next one once the
restarted one is ready), so the model keeps answering; a single replica is stopped and started again.
Each replica goes back to the machine it ran on when that machine still takes it.

1.5.2 (#95): a change may also move the deployment to another version of its engine: the built-in engine and its
copies ("Try this version"). The name, served name, keys and routes stay; the replicas restart as for any other
change. A change that restarts the only replica of a running deployment says first about how long the model will
not answer, and how to avoid it (`outage`).
"""

from __future__ import annotations

import base64
import json
import re
import uuid
from collections.abc import Collection
from pathlib import Path
from typing import Annotated, Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession, selectinload

from forgeyard import audit, extensions, teams as tm
from forgeyard.api.deps import Caller, can_run_workloads, current, fail, require_operator
from forgeyard.api.workloads import _get as get_workload, events_out, workload_out
from forgeyard.db import (Accelerator, CatalogModel, Deployment, GatewayRoute, Node, Replica, RouteTarget, Workload, get_db,
                          utcnow)
from forgeyard.gateway import imageedit, imagegen, proxy, waking
from forgeyard.gateway.speech import wav_ms
from forgeyard.machines import sight
from forgeyard.machines.hub import hub
from forgeyard.models import adapters, catalog, encoders, modalities, routes, scheduler, textcls, trials, vision
from forgeyard.models.catalog import Context
from forgeyard.models.estimate import EstimateError, estimate as compute_estimate
from forgeyard.models.recipes import Recipe
from forgeyard.security import replica_tls
from forgeyard.workloads import autoscale, placement, sleep, starts, state as wstate
from forgeyard.workloads.spec import NAME_RE, WorkloadSpec, parse_bytes

router = APIRouter(prefix="/api", tags=["deployments"])

SERVED_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
CLIP = Path(__file__).resolve().parent.parent / "models" / "assets" / "jfk-ask-not.mp3"
TRY_TIMEOUT = 120.0
TRY_IMAGE_TIMEOUT = 300.0     # an image on a CPU takes a while


class AdapterIn(BaseModel):
    """1.7.2 (#471): a LoRA adapter the deployment serves: a catalog adapter of its model (name or id), and the model
    name it answers to (default: the adapter's catalog name)."""
    model_config = ConfigDict(extra="forbid")

    model: str = Field(max_length=64)
    served_name: Optional[str] = Field(default=None, max_length=128)


class DeploymentIn(BaseModel):
    name: str = Field(max_length=48)
    model: str = Field(max_length=64)               # catalog name (or id)
    recipe: str = Field(max_length=40)
    served_name: Optional[str] = Field(default=None, max_length=128)
    params: dict[str, Any] = Field(default_factory=dict)
    replicas: int = Field(default=1, ge=1, le=16)
    machine_id: Optional[int] = Field(default=None, ge=1)
    # 1.7.0 (#433): with a machine, the cards of it the replicas may use (accelerator keys, "<vendor>:<uuid>"). Empty:
    # Automatic, any allowed card.
    gpu_keys: list[Annotated[str, Field(max_length=160)]] = Field(default_factory=list, max_length=64)
    # For gated repositories: sent only to the agents that download the model.
    hf_token: Optional[str] = Field(default=None, max_length=512)
    # Create it even though nothing fits right now; it waits as pending.
    wait: bool = False
    # 1.6.1 (#190): the team it belongs to (its name): that team's managers may stop, start and change it. None: none.
    team: Optional[str] = Field(default=None, max_length=64)
    # 1.7.2 (#471): the LoRA adapters of the model it serves, each under its own model name.
    adapters: list[AdapterIn] = Field(default_factory=list, max_length=adapters.MAX_PER_DEPLOYMENT)


def _team(db: DbSession, name: Optional[str]):
    """1.6.1 (#190): the team a deploy or a change names (None: no team)."""
    if name is None or not name.strip():
        return None
    team = tm.by_name(db, name)
    if team is None:
        raise fail(404, "team_not_found", f"No team named {name.strip()}.")
    return team


def _may_manage(db: DbSession, caller: Caller, d: Deployment) -> None:
    """1.7.1 (#465): admins every deployment; a team's operators and managers the team's; every operator the ones
    without a team (forgeyard/teams.py)."""
    if not tm.can_manage_deployment(db, caller.user, d):
        raise fail(403, "forbidden", "Only admins and the operators of its team can do this.")


def _may_deploy(db: DbSession, caller: Caller, team_name: Optional[str], machine_id: Optional[int]) -> None:
    """1.7.1 (#465): a deploy (or its estimate) for this team (None: without one, on the shared pool), pinned to this
    machine: the caller operates the team, and sees the machine (another answers as a missing one)."""
    team = _team(db, team_name)
    if team and caller.user.role != "admin" and tm.role_in(db, caller.user, team.id) is None:
        raise fail(404, "team_not_found", f"No team named {team_name.strip()}.")  # outside it: as if it did not exist
    if not tm.operates(db, caller.user, team.id if team else None):
        raise fail(403, "not_team_operator", "Only admins and the team's operators deploy for it."
                   if team else "Only admins and operators deploy without a team.")
    if machine_id is not None and not sight.for_caller(db, caller).sees(machine_id):
        raise fail(404, "machine_not_found", "No such machine.")


def _model(db: DbSession, ref: str) -> CatalogModel:
    m = db.scalar(select(CatalogModel).where(CatalogModel.name == ref))
    if m is None and ref.isdigit():
        m = db.get(CatalogModel, int(ref))
    if m is None:
        raise fail(404, "model_not_found", f"No model {ref!r} in the catalog.")
    return m


# 1.4.5: how long a replica has to start answering a request it was sent (the gateway's, not the engine's:
# changing it restarts nothing). Unset: the gateway's default, 120 s (forgeyard/gateway/proxy.py).
FIRST_ANSWER_MIN, FIRST_ANSWER_MAX = 5, 3600
# 1.5.0 (#37): sleep when idle and the idle time are the server's too (forgeyard/workloads/sleep.py), and so are
# automatic replicas (forgeyard/workloads/autoscale.py).
# 1.6.6 (#192): batch_max_inflight, the most batch lines in flight on the deployment (forgeyard/gateway/batches.py).
BATCH_MAX_INFLIGHT = 1024
GATEWAY_PARAMS = ("first_answer_timeout", "batch_max_inflight") + sleep.PARAMS + autoscale.PARAMS


def normalise_params(recipe: Recipe, raw: dict) -> dict:
    """The deployment's parameters, checked against the recipe: its own (context, concurrency…)
    and the common ones (gpus, share, vram, extra_args, first_answer_timeout, and 1.5.0's sleep_when_idle,
    idle_minutes and automatic replicas). Unknown names are refused."""
    out: dict = {}
    has_gpu = any(v.gpu for v in recipe.variants)
    has_cpu = any(not v.gpu for v in recipe.variants)
    for name, p in recipe.params.items():
        try:
            out[name] = p.coerce(name, raw.get(name, p.default))
        except ValueError as e:
            raise fail(422, "invalid_params", str(e)) from None
    gpus = raw.get("gpus", 1 if has_gpu else 0)
    try:
        gpus = int(gpus)
    except (TypeError, ValueError):
        raise fail(422, "invalid_params", "gpus must be a whole number") from None
    if not 0 <= gpus <= 16:
        raise fail(422, "invalid_params", "gpus: 0 (CPU) to 16")
    if gpus == 0 and not has_cpu:
        raise fail(422, "invalid_params", f"{recipe.name} runs on GPUs only: gpus must be at least 1")
    if gpus > 0 and not has_gpu:
        raise fail(422, "invalid_params", f"{recipe.name} runs on the CPU only: gpus must be 0")
    out["gpus"] = gpus
    share = raw.get("share") or recipe.share
    if share not in ("exclusive", "vram"):
        raise fail(422, "invalid_params", "share: exclusive or vram")
    out["share"] = share
    if raw.get("vram") not in (None, "", 0):
        try:
            out["vram"] = parse_bytes(raw["vram"])
        except ValueError as e:
            raise fail(422, "invalid_params", f"vram: {e}") from None
    extra = raw.get("extra_args") or []
    if not isinstance(extra, list) or len(extra) > 32 or not all(isinstance(a, str) for a in extra):
        raise fail(422, "invalid_params", "extra_args: a list of at most 32 strings")
    if any(len(a) > 1024 or any(c in a for c in "\x00\r\n") for a in extra):
        raise fail(422, "invalid_params", "extra_args: one line each, at most 1024 characters")
    if extra:
        out["extra_args"] = list(extra)
    wait = raw.get("first_answer_timeout")
    if wait not in (None, ""):
        if all(t in ("image", "video") for t in recipe.tasks):
            raise fail(422, "invalid_params", "first_answer_timeout: image and video deployments use their own "
                                              "timeout")
        try:
            wait = int(str(wait).strip())   # True, 1.5 and "soon" are not whole numbers of seconds
        except ValueError:
            raise fail(422, "invalid_params", "first_answer_timeout must be a whole number of seconds") from None
        if not FIRST_ANSWER_MIN <= wait <= FIRST_ANSWER_MAX:
            raise fail(422, "invalid_params", f"first_answer_timeout: {FIRST_ANSWER_MIN} to {FIRST_ANSWER_MAX} seconds")
        out["first_answer_timeout"] = wait
    most = raw.get("batch_max_inflight")
    if most not in (None, ""):
        try:
            most = int(str(most).strip())
        except ValueError:
            raise fail(422, "invalid_params", "batch_max_inflight must be a whole number of requests") from None
        if not 0 <= most <= BATCH_MAX_INFLIGHT:
            raise fail(422, "invalid_params", f"batch_max_inflight: 0 (no batch lines) to {BATCH_MAX_INFLIGHT:,}")
        out["batch_max_inflight"] = most
    if why := sleep.normalise(raw, out):
        raise fail(422, "invalid_params", why)
    if why := autoscale.normalise(raw, out, video=autoscale.is_video(recipe)):
        raise fail(422, "invalid_params", why)
    unknown = sorted(set(raw) - set(out) - {"vram", "extra_args", "first_answer_timeout", "batch_max_inflight",
                                            *sleep.PARAMS,
                                            *autoscale.PARAMS})
    if unknown:
        raise fail(422, "invalid_params", f"{recipe.name} has no parameter {unknown[0]!r}")
    return out


def check_gpu_keys(db: DbSession, machine_id: Optional[int], keys: list[str], gpus: int,
                   kept: Collection[str] = ()) -> tuple[str, ...]:
    """1.7.0 (#433): the GPU choice a deploy or a change names, checked: cards of the chosen machine that Forgeyard may
    use (its allowlist), at least as many as one replica needs. `kept`: cards the deployment chose before; they may
    have left the machine or its allowlist since (the deployment page says so) and are not refused for it."""
    keys = list(dict.fromkeys(keys))
    if not keys:
        return ()
    if machine_id is None:
        raise fail(422, "gpu_choice_needs_machine", "Choose a machine first: the GPU choice names cards of one machine.")
    if gpus == 0:
        raise fail(422, "gpu_choice_cpu", "It runs on the CPU: there is no GPU to choose. Choose Automatic.")
    node = db.scalar(select(Node).where(Node.id == machine_id).options(selectinload(Node.accelerators)))
    cards = {a.key: a for a in node.accelerators if placement.is_gpu(a)} if node is not None else {}
    for key in keys:
        if key in kept:
            continue
        if key not in cards:
            raise fail(422, "unknown_gpu", f"{node.name if node else 'The machine'} has no GPU {key!r}.")
        if not placement.is_allowed(node, cards[key]):
            raise fail(422, "gpu_not_allowed", f"GPU #{cards[key].index} of {node.name} is not allowed for Forgeyard "
                                               "(its GPU allowlist).")
    if len(keys) < gpus:
        raise fail(422, "too_few_gpus", f"Each replica needs {gpus} GPUs: choose at least {gpus} cards, or Automatic.")
    return tuple(keys)


def build_context(db: DbSession, body: DeploymentIn, kept: Collection[str] = ()) -> tuple[Context, Recipe, CatalogModel]:
    m = _model(db, body.model)
    recipe = catalog.get_recipe(db, body.recipe)
    if recipe is None:
        raise fail(404, "recipe_not_found", f"No recipe {body.recipe!r}.")
    if m.format not in recipe.formats:
        raise fail(422, "incompatible", f"{recipe.name} reads {', '.join(recipe.formats)} models; {m.name} is {m.format}.")
    if m.task not in recipe.tasks:
        raise fail(422, "incompatible", f"{recipe.name} serves {', '.join(recipe.tasks)}; {m.name} is a {m.task} model.")
    if why := vision.deploy_refusal(m.task, m.meta or {}, recipe):
        # 1.4.4 (#142): a zero-shot detector the vision server cannot load: one that needs timm (OmDet-Turbo, added
        # before 1.4.3), or one on a vision image from before 1.4.4; an image classifier (#141) on such an image too.
        raise fail(422, *why)
    if why := encoders.deploy_refusal(m.task, m.meta or {}, recipe):
        # 1.5.4 (#141, #144): the transformers server runs image embedders and text classifiers only, and on a vision
        # image from 1.5.4 on; vLLM's pooling runner no NLI or other non-vLLM classifier, and no image embedder
        # (an entry added before these rules).
        raise fail(422, *why)
    if why := catalog.context_refusal(recipe, m.meta or {}):
        # #342: a model whose own context is below the recipe's smallest (a 128-token GGUF on llama-cpp, 256). After
        # the refusals above, which name the engine to use instead (a CLIP model's 77 tokens on vllm-pooling).
        raise fail(422, "incompatible", f"{m.name}: {why}")
    params = normalise_params(recipe, body.params)
    fit_default_context(recipe, body.params, params, m.meta or {})
    device = "gpu" if params["gpus"] > 0 else "cpu"
    served = adapters_for(db, body.adapters, m, recipe)
    try:
        est = compute_estimate(m.meta or {}, recipe, params, device=device, gpu_context=scheduler.gpu_context(),
                               task=m.task, adapter_ranks=[adapters.rank_of(a.model) for a in served])
    except EstimateError as e:
        raise fail(422, "cannot_estimate", str(e)) from None
    if body.machine_id is not None and db.get(Node, body.machine_id) is None:
        raise fail(404, "machine_not_found", "No such machine.")
    gpu_keys = check_gpu_keys(db, body.machine_id, body.gpu_keys, params["gpus"], kept)
    # 1.6.2 (#190): the team it names, for an extension's placement check (an unknown name: create answers 404 itself).
    team = tm.by_name(db, body.team) if body.team and body.team.strip() else None
    ctx = Context(None, m, recipe, params, est, device, params["share"], params["gpus"], body.machine_id, body.replicas,
                  team.id if team else None, gpu_keys, tuple(served))
    return ctx, recipe, m


def adapters_for(db: DbSession, wanted: list[AdapterIn], m: CatalogModel, recipe: Recipe) -> list[adapters.Served]:
    """1.7.2 (#471): the LoRA adapters a deploy or a change names, checked: catalog adapters of this model, each once,
    on an engine that serves adapters, each under a valid model name (default: its catalog name)."""
    if not wanted:
        return []
    if not recipe.lora_args:
        raise fail(422, "adapters_not_supported",
                   f"{recipe.name} does not serve LoRA adapters: deploy {m.name} with vLLM to serve them.")
    out: list[adapters.Served] = []
    for a in wanted:
        found = db.scalar(select(CatalogModel).where(CatalogModel.name == a.model.strip()))
        if found is None and a.model.strip().isdigit():
            found = db.get(CatalogModel, int(a.model.strip()))
        if found is None:
            raise fail(404, "model_not_found", f"No model {a.model.strip()!r} in the catalog.")
        if found.task != adapters.TASK:
            raise fail(422, "not_an_adapter", f"{found.name} is a {found.task} model, not a LoRA adapter.")
        if found.base_model_id != m.id:
            base = found.base.name if found.base is not None else "another model"
            raise fail(422, "adapter_base_mismatch", f"{found.name} is an adapter of {base}, not of {m.name}.")
        if any(o.model.id == found.id for o in out):
            raise fail(422, "duplicate_adapter", f"{found.name} is listed twice.")
        name = (a.served_name or found.name).strip()
        if not SERVED_NAME_RE.match(name):
            raise fail(422, "bad_served_name", "served_name: letters, digits and . _ : / - (at most 128)")
        out.append(adapters.Served(name, found))
    return out


def adapter_names_taken(db: DbSession, served: list[adapters.Served], own: str, deployment_id: Optional[int]) -> None:
    """1.7.2 (#471): every adapter answers to a model name of its own: not the deployment's, not another adapter's, and
    no other route's (its own routes aside, on a change)."""
    seen = {own}
    for a in served:
        if a.name in seen:
            raise fail(409, "served_name_taken", f"The model name {a.name} is used twice in this deployment.")
        seen.add(a.name)
        row = db.scalar(select(GatewayRoute).where(GatewayRoute.served_name == a.name))
        if row is not None and (deployment_id is None or row.adapter_deployment_id != deployment_id):
            raise fail(409, "served_name_taken", f"Another deployment or route already serves the model name {a.name}.")


def add_adapter_routes(db: DbSession, d: Deployment, api: str, served: list[adapters.Served], by: str) -> None:
    """1.7.2 (#471): a route per adapter: the deployment's replicas, asked for the adapter by its name in the engine."""
    for a in served:
        route = GatewayRoute(served_name=a.name, api=api, adapter_deployment_id=d.id, adapter_id=a.model.id,
                             created_by=by)
        route.targets.append(RouteTarget(tier=0, kind="local", deployment_id=d.id, upstream_model=a.name, weight=1,
                                         enabled=True))
        db.add(route)


def _served_name(body: DeploymentIn) -> str:
    name = (body.served_name or body.name).strip()
    if not SERVED_NAME_RE.match(name):
        raise fail(422, "bad_served_name", "served_name: letters, digits and . _ : / - (at most 128)")
    return name


def _previewing(ctx: Context, body: DeploymentIn, m: CatalogModel) -> None:
    """A context for a deployment that does not exist yet: rendering it needs a served name only."""
    served = (body.served_name or body.name or m.name).strip() or m.name

    class _Dep:
        served_name = served

    ctx.deployment = _Dep()  # type: ignore[assignment]


# The deploy form's context hint (D9) rounds the largest context that fits down to this many tokens.
CONTEXT_STEP = 1024


def model_max_context(m: CatalogModel) -> Optional[int]:
    """The longest context the model itself supports (config.json or the GGUF metadata), if known."""
    return catalog.max_context_of(m.meta or {})


def fit_default_context(recipe: Recipe, raw: Optional[dict], params: dict, meta: dict) -> None:
    """1.4.4: a context the request does not name is the recipe's default, or the model's own maximum when that is
    smaller (a 512-token BERT classifier on a recipe whose default is 8192), so the default is one the model takes.
    A context the request names is checked by the estimate as before (D9)."""
    p = recipe.params.get("context")
    if p is None or "context" in (raw or {}) or not isinstance(params.get("context"), int):
        return
    top = catalog.max_context_of(meta)
    if top and params["context"] > top:
        params["context"] = max(int(p.min or 1), top)


def context_hint(db: DbSession, body: DeploymentIn, recipe: Recipe, m: CatalogModel) -> Optional[dict]:
    """For a recipe with a `context` parameter: the model's maximum, and the largest context (a multiple
    of CONTEXT_STEP, at most the model's maximum) with which every replica still fits right now, on
    the chosen machine or anywhere. The default context stays as it is (D9); the form offers these as
    one click. `fits_max` is None when nothing fits at the smallest step, or the memory is overridden
    (then the context does not change what is reserved)."""
    p = recipe.params.get("context")
    if p is None or p.type != "int":
        return None
    top = model_max_context(m)
    out = {"param": "context", "model_max": top, "fits_max": None}
    if p.max is not None:
        top = min(top, int(p.max)) if top else None
    if not top or (body.params or {}).get("vram") not in (None, "", 0):
        return out
    low = max(int(p.min or 1), 1)

    def fits(n: int) -> bool:
        trial = body.model_copy(update={"params": {**(body.params or {}), "context": n}})
        try:
            c, _, _ = build_context(db, trial)
        except HTTPException:  # the estimate refuses this size: it does not fit
            return False
        _previewing(c, body, m)
        return bool(scheduler.preview(db, c)["fits"])

    if fits(top):
        out["fits_max"] = top
        return out
    lo, hi = 0, top // CONTEXT_STEP          # in steps: lo fits (0 = nothing yet), hi does not
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if mid * CONTEXT_STEP >= low and fits(mid * CONTEXT_STEP):
            lo = mid
        else:
            hi = mid
    out["fits_max"] = lo * CONTEXT_STEP if lo else None
    return out


@router.post("/deployments/estimate")
def estimate(body: DeploymentIn, caller: Caller = Depends(require_operator), db: DbSession = Depends(get_db)):
    """The estimate and where the replicas would go right now, before anything is created; for a model
    with a context length, also the model's maximum and the largest context that fits now. Each placed replica also
    says whether its machine has the engine's image or program (1.5.6)."""
    _may_deploy(db, caller, body.team, body.machine_id)
    ctx, recipe, m = build_context(db, body)
    if autoscale.setting(ctx.params).on:
        ctx.replicas = autoscale.setting(ctx.params).floor   # 1.5.0: it starts with its minimum
    _previewing(ctx, body, m)
    from forgeyard.models import pages  # pages imports this module's neighbours

    # 1.5.6 (#282): each placed replica says whether its machine has the engine image now, and how it comes.
    plan = scheduler.plan_for(sight.for_caller(db, caller), pages.placed_engines(db, recipe, scheduler.preview(db, ctx)))
    return {"estimate": ctx.estimate.as_dict(), "placement": plan, "params": ctx.params,
            "recipe": recipe.name, "model": m.name, "context_hint": context_hint(db, body, recipe, m)}


def _endpoints(w: Workload) -> list[dict]:
    """Each replica's own address, with what the gateway sent it since the server started. Whether
    it requires the internal key (protected), and whether on every path (guarded: its agent's key
    guard) or only on the engine's own /v1 routes, is shown; the key never is."""
    from forgeyard.gateway.balancer import balancer
    from forgeyard.machines.protocol import FEATURE_REPLICA_GUARD, FEATURE_REPLICA_KEYS

    by_ordinal = {r.ordinal: r for r in w.replicas}
    out = []
    for e in routes.endpoints(w, tls=True):
        r = by_ordinal.get(e["replica"])
        features = (r.node.features or []) if r and r.node else []
        protected = bool(r and r.secret and FEATURE_REPLICA_KEYS in features)
        guarded = protected and FEATURE_REPLICA_GUARD in features
        # 1.4.5 (#163): whether the gateway reaches it over TLS (the binding name itself stays on the server).
        shown = {k: v for k, v in e.items() if k != "tls_name"}
        out.append({**shown, "protected": protected, "guarded": guarded, "encrypted": e.get("tls_name") is not None,
                    **(balancer.snapshot(r.uid) if r else {})})
    return out


def _pinned(db: DbSession, w: Workload) -> Optional[dict]:
    """The machine a person chose for the deployment (pinned), or None (Forgeyard chooses)."""
    machine_id = (w.spec or {}).get("machine_id")
    if machine_id is None:
        return None
    node = db.get(Node, machine_id)
    return {"id": machine_id, "name": node.name if node is not None else None}


def _gpu_choice(db: DbSession, d: Deployment) -> list[dict]:
    """1.7.0 (#433): the cards of its machine the deployment chose, and where each stands (scheduler.gpu_choice);
    [] for Automatic."""
    machine_id = (d.workload.spec or {}).get("machine_id")
    if not d.gpu_keys:
        return []
    node = db.scalar(select(Node).where(Node.id == machine_id).options(selectinload(Node.accelerators))) \
        if machine_id is not None else None
    return scheduler.gpu_choice(node, d.gpu_keys)


def _rollout(w: Workload) -> Optional[dict]:
    """While an edit restarts the replicas: how many run the new settings."""
    live = [r for r in w.replicas if not r.final]
    old = [r for r in live if r.generation < w.generation]
    if not old or w.desired_state != "running":
        return None
    return {"generation": w.generation, "updated": len(live) - len(old), "total": len(live),
            "next": min(r.ordinal for r in old)}


def _languages(meta: dict) -> Optional[list[str]]:
    """The languages a model's card names (as the catalog's `languages`), or None: unknown (1.5.4)."""
    langs = meta.get("languages")
    return [str(x) for x in langs] if isinstance(langs, list) and langs else None


def deployment_out(db: DbSession, d: Deployment, caller: Caller, *, detail: bool = False) -> dict:
    out = _deployment_out(db, d, caller, detail=detail)
    view = sight.for_caller(db, caller)
    if view.all:
        return out
    # 1.7.1 (#465): the same shape, without machines the caller does not see, and no addresses.
    by_ordinal = {r.ordinal: r.node_id for r in d.workload.replicas}
    out["endpoints"] = endpoints_for(view, out["endpoints"], by_ordinal)
    if out.get("routing"):
        out["routing"] = {**out["routing"], "endpoints": endpoints_for(view, out["routing"].get("endpoints") or [],
                                                                        by_ordinal)}
    out["readiness"] = {**out["readiness"], "unused": [
        {**u, "machine": u["machine"] if view.sees(by_ordinal.get(u["replica"])) else None}
        for u in out["readiness"]["unused"]]}
    pinned = out.get("pinned")
    if pinned is not None and not view.sees(pinned["id"]):
        out["pinned"] = {"id": None, "name": None}
        out["gpu_keys"], out["gpu_choice"] = [], []
    if "cards" in out:
        out["cards"] = [c for c in out["cards"] if view.sees(by_ordinal.get(c["replica"]))]
    # The rest (a trial's machine, start phases, texts): machine fields of hidden machines null, their names out.
    return view.redact(out)


def endpoints_for(view: sight.Sight, eps: list[dict], by_ordinal: dict) -> list[dict]:
    """1.7.1 (#465): a deployment's replica endpoints without their addresses (admins only), and without the machine
    when the caller does not see it."""
    if view.all:
        return eps
    return [{k: v for k, v in e.items() if k not in ("url", "unreachable")}
            | {"url": None, "machine": e.get("machine") if view.sees(by_ordinal.get(e.get("replica"))) else None}
            for e in eps]


def _deployment_out(db: DbSession, d: Deployment, caller: Caller, *, detail: bool = False) -> dict:
    w = d.workload
    route = routes.own_route(db, d.id)
    own = next((t for t in route.targets if t.kind == "local" and t.deployment_id == d.id), None) if route else None
    out = {
        "id": d.id, "name": d.name, "recipe": d.recipe, "served_name": d.served_name, "params": d.params,
        "model": {"id": d.model.id, "name": d.model.name, "source": d.model.source, "task": d.model.task,
                  "format": d.model.format, "revision": d.model.revision, "file": d.model.file,
                  "size_bytes": d.model.size_bytes,
                  # 1.4: what it takes besides text, so the pages list a chat model as multimodal chat.
                  "modalities": modalities.of_model(d.model.meta or {}, d.model.format),
                  # 1.4.4: a text classifier's labels, so the Playground names every probability.
                  **({"classify": textcls.out(d.model.meta or {})} if d.model.task == textcls.TASK else {}),
                  # 1.5.4: what an embedding model takes (text, image or both), for Try it and the Playground.
                  **({"embed": encoders.embed_of(d.model.meta or {})} if d.model.task == "embed" else {}),
                  # 1.5.4: the languages its card names, so the Playground warns before Chinese texts go to an
                  # English-only classifier or CLIP.
                  **({"languages": _languages(d.model.meta or {})} if d.model.task in ("embed", textcls.TASK) else {})},
        "estimate": d.estimate, "has_token": bool(d.hf_token), "created_by": d.created_by, "created_at": d.created_at,
        # 1.6.1 (#190): its team (null: none), and whether the caller may stop, start and change it.
        "team": tm.brief(d.team) if d.team_id is not None else None,
        "can_manage": tm.can_manage_deployment(db, caller.user, d),
        "route": {"served_name": route.served_name, "api": route.api,
                  "upstream_model": own.upstream_model if own else d.served_name}
        if route else None,
        "endpoints": _endpoints(w),
        # 1.7.0 (#442): healthy replicas, the ones the gateway uses, and why not the others (header, Try it).
        "readiness": routes.readiness(w),
        "workload": workload_out(w, caller),
        "pinned": _pinned(db, w),
        # 1.7.0 (#433): the cards of its machine it may use (accelerator keys; empty: Automatic), and where each stands.
        "gpu_keys": list(d.gpu_keys or []),
        "gpu_choice": _gpu_choice(db, d),
        "rollout": _rollout(w),
        # 1.5.0 (#37): sleep when idle, the last request this server saw, and when it would go to sleep.
        "sleep": sleep.status(db, d),
        # 1.5.0 (#37): how long its latest start took, from its events ({seconds, phases, source, at, replica}).
        "last_start": starts.last_start(db, w.id),
        # 1.5.0 (#37): automatic replicas, the load and the last decision.
        "autoscale": autoscale.autoscaler.status(d),
        # 1.7.2 (#471): the LoRA adapters it serves, each under its own model name.
        "adapters": [{"served_name": a.name, "model": {"id": a.model.id, "name": a.model.name, "title": a.model.title,
                                                       "source": a.model.source},
                      "rank": adapters.rank_of(a.model)} for a in adapters.served_by(db, d.id)],
    }
    if detail:
        from forgeyard.api.keys import deployment_usage

        out["routing"] = routes.route_out(route) if route else None
        # Other routes this deployment is a target of (an admin added it to them).
        out["also_in"] = [r.served_name for r in db.scalars(
            select(GatewayRoute).join(RouteTarget, RouteTarget.route_id == GatewayRoute.id)
            .where(RouteTarget.deployment_id == d.id, GatewayRoute.id != (route.id if route else 0),
                   # 1.7.2 (#471): its adapters' routes are its own, listed under `adapters`
                   GatewayRoute.adapter_deployment_id.is_distinct_from(d.id))).all()]

        out["cards"] = live_cards(db, w)
        out["usage"] = deployment_usage(db, d)
        # 1.5.2 (#95): the engine it runs (a copy says which built-in it is based on), and the versions Edit offers.
        recipe = catalog.get_recipe(db, d.recipe)
        out["engine"] = engine_out(recipe) if recipe is not None else None
        out["engines"] = engine_choices(db, d)
    return out


def live_cards(db: DbSession, w: Workload) -> list[dict]:
    """The cards (or machine RAM) the replicas hold, as their agents last reported them."""
    out = []
    for r in w.replicas:
        if r.node_id is None:
            continue
        keys = [g["key"] for g in r.gpus or []]
        rows = db.scalars(select(Accelerator).where(Accelerator.node_id == r.node_id)).all()
        for a in rows:
            if (keys and a.key in keys) or (not keys and a.vendor == "cpu"):
                out.append({"replica": r.ordinal, "machine": r.node.name if r.node else None, "key": a.key,
                            "index": a.index if a.vendor != "cpu" else None, "vendor": a.vendor, "model": a.model,
                            "total": a.vram_total, "free": a.vram_free, "used": a.vram_used, "reserved": r.vram,
                            "updated_at": a.updated_at})
    return out


def _get(db: DbSession, dep_id: int) -> Deployment:
    d = db.scalar(select(Deployment).where(Deployment.id == dep_id)
                  .options(selectinload(Deployment.workload).selectinload(Workload.replicas).selectinload(Replica.node)))
    if d is None or trials.is_trial(db, d.id):
        # 1.5.2 (#95): a trial's temporary deployment is managed by its trial only (the engine page), never here.
        raise fail(404, "not_found", "No such deployment.")
    return d


@router.post("/deployments", status_code=201)
def create_deployment(body: DeploymentIn, caller: Caller = Depends(require_operator), db: DbSession = Depends(get_db)):
    name = body.name.strip()
    if not NAME_RE.match(name):
        raise fail(422, "bad_name", "name: 1-48 characters, a-z, 0-9 and '-', not starting or ending with '-'")
    body.name = name
    if db.scalar(select(Workload.id).where(Workload.name == name)) is not None:
        raise fail(409, "name_taken", f"A workload or deployment named {name} already exists.")
    served = _served_name(body)
    if db.scalar(select(GatewayRoute.id).where(GatewayRoute.served_name == served)) is not None:
        raise fail(409, "served_name_taken", f"Another deployment or route already serves the model name {served}.")
    team = _team(db, body.team)
    _may_deploy(db, caller, body.team, body.machine_id)
    ctx, recipe, m = build_context(db, body)
    adapter_names_taken(db, list(ctx.adapters), served, None)
    if autoscale.setting(ctx.params).on:
        # 1.5.0 (#37): automatic replicas start with their minimum (at least 1); the autoscaler adds the rest.
        body.replicas = ctx.replicas = autoscale.setting(ctx.params).floor

    class _Dep:
        served_name = served

    ctx.deployment = _Dep()  # type: ignore[assignment]
    with placement._lock:
        plan = scheduler.plan_for(sight.for_caller(db, caller), scheduler.preview(db, ctx))
    if not plan["fits"] and not body.wait:
        raise fail(409, scheduler.refusal_code(plan), plan["summary"], machines=plan["machines"], estimate=ctx.estimate.as_dict())
    spec = WorkloadSpec.model_validate({
        "name": name, "kind": "service", "runtime": {"type": "model", "recipe": recipe.name, "model": m.name},
        "ports": [{"name": "http"}],
        "health": {"type": "http", "path": recipe.health.path, "interval": recipe.health.interval,
                   "timeout": recipe.health.timeout, "failure_threshold": recipe.health.failure_threshold,
                   "start_period": recipe.health.start_period},
        "replicas": body.replicas, "machine_id": body.machine_id,
    }).model_dump(mode="json")
    w = Workload(name=name, kind="service", runtime="model", spec=spec, desired_state="running", generation=1,
                 owner_id=caller.user.id, created_by=caller.user.username)
    db.add(w)
    db.flush()
    for i in range(body.replicas):
        w.replicas.append(Replica(ordinal=i, generation=1, state="pending", gpus=[], ports=[]))
    d = Deployment(name=name, model_id=m.id, recipe=recipe.name, params=ctx.params, served_name=served,
                   workload_id=w.id, estimate=ctx.estimate.as_dict(), hf_token=(body.hf_token or "").strip() or None,
                   created_by=caller.user.username, team_id=team.id if team else None, gpu_keys=list(ctx.gpu_keys))
    db.add(d)
    db.flush()
    upstream = (m.meta or {}).get("repo") or served if recipe.upstream_model == "repo" else served
    route = GatewayRoute(served_name=served, api=recipe.api_for(m.task), deployment_id=d.id,
                         created_by=caller.user.username)
    route.targets.append(RouteTarget(tier=0, kind="local", deployment_id=d.id, upstream_model=upstream, weight=1,
                                     enabled=True))
    db.add(route)
    add_adapter_routes(db, d, route.api, list(ctx.adapters), caller.user.username)
    what = f"{ctx.estimate.amount / 1024**3:.2f} GiB {'per GPU' if ctx.device == 'gpu' else 'of RAM'}"
    wstate.event(db, w, "created", f"Deployment of {m.name} with {recipe.name} by {caller.user.username}; "
                                   f"estimated {what}.")
    audit.record(db, "deployment.created", actor=caller.user, target=name, ip=caller.ip, deployment_id=d.id,
                 workload_id=w.id, model=m.name, recipe=recipe.name, served_name=served, replicas=body.replicas,
                 machine_id=body.machine_id, gpus=ctx.gpus, share=ctx.share, estimate=ctx.estimate.amount,
                 gpu_keys=list(ctx.gpu_keys) or None,
                 token=bool(d.hf_token) or None, team=team.name if team else None,
                 adapters=[f"{a.model.name}={a.name}" for a in ctx.adapters] or None)
    db.commit()
    sleep.idle.forget(d.id)   # 1.5.0: a removed deployment's id may come back (SQLite): start from nothing
    waking.forget(d.id)
    proxy.forget_ceiling()  # its max_body_mb may raise how much the gateway reads
    placement.place_and_poke(db)
    db.expire_all()
    d = _get(db, d.id)
    return {"deployment": deployment_out(db, d, caller), "placement": plan}


@router.get("/deployments")
def list_deployments(caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    rows = db.scalars(select(Deployment).where(trials.not_trial())
                      .options(selectinload(Deployment.workload).selectinload(Workload.replicas)
                               .selectinload(Replica.node))
                      .order_by(Deployment.created_at.desc(), Deployment.id.desc())).all()
    # 1.5.2 (#95): trials of engines that run now are not deployments; Serving and the machine pages name them.
    return {"deployments": [deployment_out(db, d, caller) for d in rows], "server_time": utcnow(),
            "can_manage": can_run_workloads(caller.user),
            "trials": [trials.brief_out(t) for t in trials.running(db)]}


@router.get("/deployments/{dep_id}")
def get_deployment(dep_id: int, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    d = _get(db, dep_id)
    events, withheld = events_out(db, caller, d.workload)
    return {"deployment": deployment_out(db, d, caller, detail=True), "events": events, "events_hidden": withheld,
            "server_time": utcnow(), "can_manage": can_run_workloads(caller.user)}


@router.post("/deployments/{dep_id}/stop")
def stop_deployment(dep_id: int, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    from forgeyard.api.workloads import stop_workload

    d = _get(db, dep_id)
    _may_manage(db, caller, d)
    stop_workload(d.workload_id, caller, db)
    audit.record(db, "deployment.stopped", actor=caller.user, target=d.name, ip=caller.ip, deployment_id=d.id)
    db.commit()
    db.expire_all()
    return {"deployment": deployment_out(db, _get(db, dep_id), caller)}


@router.post("/deployments/{dep_id}/start")
def start_deployment(dep_id: int, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    from forgeyard.api.workloads import start_workload

    d = _get(db, dep_id)
    _may_manage(db, caller, d)
    start_workload(d.workload_id, caller, db)
    audit.record(db, "deployment.started", actor=caller.user, target=d.name, ip=caller.ip, deployment_id=d.id)
    db.commit()
    db.expire_all()
    return {"deployment": deployment_out(db, _get(db, dep_id), caller)}


# ------------------------------------------------------------------ change (1.3.1)
COMMON_PARAMS = ("gpus", "share", "vram", "extra_args") + GATEWAY_PARAMS


class DeploymentEdit(BaseModel):
    """What a change may set. A field left out keeps its value; in `params`, only the names sent
    change, and a name sent as null goes back to the recipe's default (`vram`: back to the estimate).
    The model, the name and the served name stay: deploy a new one to change them. The engine (`recipe`) may move
    between a built-in engine and its copies (1.5.2, #95)."""
    model_config = ConfigDict(extra="forbid")

    params: dict[str, Any] = Field(default_factory=dict)
    # 1.5.2 (#95): another version of the same engine: the built-in one or a copy of it ("Try this version").
    recipe: Optional[str] = Field(default=None, max_length=40)
    replicas: Optional[int] = Field(default=None, ge=1, le=16)
    # Sent as null: Forgeyard chooses (automatic). Sent as an id: pinned to that machine.
    machine_id: Optional[int] = Field(default=None, ge=1)
    # 1.7.0 (#433): the cards of the machine it may use; null or []: Automatic. Left out: kept, unless the machine
    # changes (the choice names cards of one machine, so it goes back to Automatic then).
    gpu_keys: Optional[list[Annotated[str, Field(max_length=160)]]] = Field(default=None, max_length=64)
    # Save even though it does not fit now: the restarted replicas wait for room.
    wait: bool = False
    # Only check: the estimate, where it would go and what would restart. Nothing is saved.
    dry_run: bool = False
    # 1.6.1 (#190): move it to this team (its name), or to none with null. Admins and operators only.
    team: Optional[str] = Field(default=None, max_length=64)
    # 1.7.2 (#471): the LoRA adapters it serves from now on (all of them; [] for none). Left out: kept. Adding or
    # removing one restarts the replicas (the engine loads adapters when it starts).
    adapters: Optional[list[AdapterIn]] = Field(default=None, max_length=adapters.MAX_PER_DEPLOYMENT)


# ------------------------------------------------------------------ another version of the engine (1.5.2, #95)
def engine_family(r: Recipe) -> str:
    """The built-in engine a recipe is (its own name) or was copied from (`based_on`)."""
    return r.based_on or r.name


def switch_problem(current: Recipe, new: Recipe, m: CatalogModel) -> Optional[tuple[str, str]]:
    """Why a deployment on `current` cannot move to `new` (code, text), or None. Only between a built-in engine and its
    copies, and only to one that serves this model the same way (the route, the keys and the served name stay)."""
    family = engine_family(current)
    if engine_family(new) != family:
        return ("engine_not_related", f"{new.name} is not {family} or a copy of it: a deployment moves only between a "
                                      f"built-in engine and its copies. Deploy {m.name} again to use another engine.")
    if m.format not in new.formats or m.task not in new.tasks:
        return ("incompatible", f"{new.name} does not serve {m.name} ({m.task}, {m.format}).")
    if new.api_for(m.task) != current.api_for(m.task) or new.upstream_model != current.upstream_model:
        return ("engine_not_compatible", f"{new.name} answers {m.task} requests another way than {current.name}, so the "
                                         "deployment's route would change. Deploy the model again with it.")
    return None


def engine_out(r: Recipe) -> dict:
    return {"name": r.name, "title": r.title, "version": r.version, "builtin": r.builtin, "based_on": r.based_on}


def engine_choices(db: DbSession, d: Deployment) -> list[dict]:
    """The engines the deployment can move to in Edit (its own first): its built-in engine and the copies of it that
    serve its model the same way."""
    recipe = catalog.get_recipe(db, d.recipe)
    if recipe is None or d.model is None:
        return []
    out = []
    for r, _ in catalog.all_recipes(db).values():
        if r.name == recipe.name or switch_problem(recipe, r, d.model) is None:
            # 1.5.2 (#95, PR 4): its latest trial (with this model first), so Edit can say how it went. Never a gate.
            out.append({**engine_out(r), "current": r.name == recipe.name,
                        "last_trial": trials.last_for(db, r.name, d.model_id)})
    out.sort(key=lambda e: (not e["builtin"], _version_key(e["version"]), e["name"]))
    return out


def _version_key(text: str) -> tuple:
    from forgeyard.models.engineversions import version_key

    return version_key(text or "")


# What a start is expected to take when this deployment has none measured and no other deployment of the engine
# has either: rough figures from the real runs (vLLM on an A100: 116-126 s for a 4B model, 1.5.0 acceptance;
# llama.cpp a few seconds once its image is there). Anything else: the gateway's START_DEFAULT.
TYPICAL_START = {"vllm": 120, "vllm-omni": 150, "llama.cpp": 15, "stable-diffusion.cpp": 30, "speaches": 20,
                 "forgeyard-vision": 20}
TYPICAL_SAMPLES = 20


def engine_start(db: DbSession, engine: str, but: int) -> Optional[float]:
    """The median of the latest starts of the other deployments of this engine on this server, if any."""
    names = {n for n, (r, _) in catalog.all_recipes(db).items() if r.engine == engine}
    ids = [w for w in db.scalars(select(Deployment.workload_id).where(Deployment.recipe.in_(names))).all() if w != but]
    if not ids:
        return None
    from forgeyard.db import WorkloadEvent

    found = []
    for e in db.scalars(select(WorkloadEvent).where(WorkloadEvent.workload_id.in_(ids),
                                                    WorkloadEvent.kind == starts.READY_KIND)
                        .order_by(WorkloadEvent.id.desc()).limit(TYPICAL_SAMPLES)).all():
        got = starts.parse(e.message)
        if got is not None:
            found.append(float(got["seconds"]))
    if not found:
        return None
    found.sort()
    return found[len(found) // 2]


def outage(db: DbSession, d: Deployment, w: Workload, recipe: Recipe, *, switched: bool, auto_on: bool) -> dict:
    """1.5.2 (#95): the one running replica restarts, so the model does not answer for about `seconds`: from its last
    start, else the other deployments of the engine, else a typical figure. Another engine version may take longer
    on its first start (it may compile; its image may have to come first), and the ways to avoid the gap: a second
    replica first, automatic replicas, and, when its route has a cloud tier, keys that may use the cloud are answered
    there meanwhile. Only says so: nothing else changes."""
    from forgeyard.gateway import waking
    from forgeyard.models.pages import engine_on

    last = starts.last_start(db, w.id)
    if last is not None:
        seconds, source = float(last["seconds"]), "last_start"
    elif (seen := engine_start(db, recipe.engine, w.id)) is not None:
        seconds, source = seen, "engine"
    else:
        seconds, source = float(TYPICAL_START.get(recipe.engine, waking.START_DEFAULT)), "typical"
    missing = []
    if switched:
        for r in w.replicas:
            if r.node is not None and not r.final and engine_on(r.node, recipe)["present"] is False:
                missing.append(r.node.name)
    route = routes.own_route(db, d.id)
    cloud = route is not None and any(t.enabled and routes.is_cloud(t) for t in route.targets)
    avoid = ["add_replica", "min_replicas" if auto_on else "autoscale"]
    if autoscale.is_video(recipe):
        avoid = ["add_replica"]
    if cloud:
        avoid.append("cloud")
    secs = max(1, round(seconds))
    text = f"It has one replica: the model does not answer for about {secs} s while it restarts"
    text += (" (its last start)" if source == "last_start" else " (other deployments of this engine)"
             if source == "engine" else " (a typical start of this engine)")
    if switched:
        text += "; a new engine version can take longer on its first start (it may compile first)"
    if missing:
        text += f", and its image is not on {', '.join(sorted(set(missing)))} yet: Download to… fetches it ahead"
    text += ". To avoid it, raise the replicas to 2 in this change when there is room for two (the new one starts first)"
    if "autoscale" in avoid:
        text += " or turn on automatic replicas"
    if "min_replicas" in avoid:
        text += " (a minimum of 2 automatic replicas)"
    if cloud:
        text += "; keys that may use the cloud are answered by its cloud tier meanwhile"
    return {"seconds": secs, "source": source, "first_start": switched, "image_missing": sorted(set(missing)),
            "avoid": avoid, "cloud": cloud, "text": text + "."}


def _restart_mode(running: bool, restart: bool, replicas: int, asleep: bool = False) -> str:
    if not running:
        return "on_wake" if asleep else "on_start"
    if not restart:
        return "none"
    return "rolling" if replicas > 1 else "all"


RESTART_TEXT = {
    "none": "Nothing restarts.",
    "on_start": "It is stopped: the new settings apply when it is started.",
    "on_wake": "It is asleep: the new settings apply when it wakes.",
    "rolling": "The replicas restart one at a time; each waits until the one before it is ready.",
    "all": "Its replica restarts: the model does not answer until the new one is ready.",
}


@router.patch("/deployments/{dep_id}")
def edit_deployment(dep_id: int, body: DeploymentEdit, caller: Caller = Depends(current),
                    db: DbSession = Depends(get_db)):
    """Change GPU sharing, context, concurrency and the other recipe parameters, the number of
    replicas and the machine (pinned or automatic). Checked like a deploy before anything is saved.
    1.6.1 (#190): a team's managers change the team's deployments too, except the engine, its extra arguments and
    the team."""
    d = _get(db, dep_id)
    _may_manage(db, caller, d)
    if "team" in body.model_fields_set:
        # 1.7.1 (#465): moved only to a team the caller operates (or to none, by an operator).
        _may_deploy(db, caller, body.team, None)
    if "machine_id" in body.model_fields_set and body.machine_id is not None and \
            body.machine_id != (d.workload.spec or {}).get("machine_id"):
        _may_deploy(db, caller, d.team.name if d.team else None, body.machine_id)
    team_changed = "team" in body.model_fields_set and (_team(db, body.team).id if body.team else None) != d.team_id
    new_team = _team(db, body.team) if team_changed else None
    w = d.workload
    current = catalog.get_recipe(db, d.recipe)
    if current is None:
        raise fail(409, "recipe_gone", f"Its recipe {d.recipe} no longer exists, so it cannot be changed. "
                                       "Deploy the model again with another recipe.")
    recipe = current
    if body.recipe is not None and body.recipe != d.recipe:
        # 1.5.2 (#95): another version of its engine (the built-in one, or a copy of it).
        recipe = catalog.get_recipe(db, body.recipe)
        if recipe is None:
            raise fail(404, "recipe_not_found", f"No engine {body.recipe!r}.")
        if why := switch_problem(current, recipe, d.model):
            raise fail(422, *why)
        if why := extensions.registry.switch_refused(db, d, recipe):
            # 1.5.2 (#95, PR 4): the seam for a policy on trials; 1.6.1 (#190): an extension's (none: every switch).
            raise fail(409, *why)
    switched = recipe.name != d.recipe
    known = set(recipe.params) | set(COMMON_PARAMS)
    params = {k: v for k, v in (d.params or {}).items() if k in known}  # names an updated recipe dropped
    # 1.5.2: what the deployment set that this engine does not know (another version may have dropped a parameter).
    dropped = sorted(k for k in (d.params or {}) if k not in known and k not in body.params)
    for k, v in body.params.items():
        if v is None:
            params.pop(k, None)
        else:
            params[k] = v
    spec = dict(w.spec or {})
    machine_id = body.machine_id if "machine_id" in body.model_fields_set else spec.get("machine_id")
    replicas = body.replicas if body.replicas is not None else len(w.replicas)
    before_keys = list(d.gpu_keys or [])
    if "gpu_keys" in body.model_fields_set:
        gpu_keys = list(body.gpu_keys or [])
    else:
        gpu_keys = before_keys if machine_id == spec.get("machine_id") else []
    before_adapters = adapters.served_by(db, d.id)
    wanted = body.adapters if body.adapters is not None else [AdapterIn(model=a.model.name, served_name=a.name)
                                                              for a in before_adapters]
    ctx, _, m = build_context(db, DeploymentIn(name=d.name, model=d.model.name, recipe=recipe.name, params=params,
                                               replicas=replicas, machine_id=machine_id, gpu_keys=gpu_keys,
                                               adapters=wanted),
                              kept=before_keys if machine_id == spec.get("machine_id") else ())
    # 1.7.2 (#471): adapters added, removed or renamed restart the engine (it loads them when it starts).
    adapters_changed = [(a.model.id, a.name) for a in ctx.adapters] != [(a.model.id, a.name) for a in before_adapters]
    if adapters_changed:
        adapter_names_taken(db, list(ctx.adapters), d.served_name, d.id)
    ctx.deployment = d
    # 1.6.2 (#190): the preview asks for the team it would belong to: the new one when the edit moves it.
    ctx.team_id = (new_team.id if new_team else None) if team_changed else d.team_id
    auto = autoscale.setting(ctx.params)
    if auto.on:
        # 1.5.0 (#37): the autoscaler sets the number; a change keeps the current one within the new bounds.
        if body.replicas is not None and body.replicas != len(w.replicas):
            raise fail(422, "replicas_automatic", "The number of replicas is automatic: change min_replicas and "
                                                  "max_replicas, or turn autoscale off to set a number.")
        replicas = ctx.replicas = autoscale.clamp(len(w.replicas), auto)
    running = w.desired_state == "running"
    live = [r for r in w.replicas if not r.final]
    params_changed = ctx.params != (d.params or {})

    def for_engine(p: dict) -> dict:
        return {k: v for k, v in p.items() if k not in GATEWAY_PARAMS}

    # Only the server reads first_answer_timeout (1.4.5) and the sleep settings (1.5.0): changing them alone
    # restarts nothing.
    engine_changed = for_engine(ctx.params) != for_engine(d.params or {})
    moved = machine_id is not None and any(r.node_id is not None and r.node_id != machine_id for r in live)
    # 1.7.0 (#433): a replica on a card the new GPU choice leaves out moves to one of the chosen cards.
    repinned = bool(ctx.gpu_keys) and any(r.node_id is not None and any(g.get("key") not in ctx.gpu_keys
                                                                        for g in r.gpus or []) for r in live)
    restart = running and (engine_changed or moved or switched or repinned or adapters_changed)
    mode = _restart_mode(running, restart, replicas, asleep=w.desired_state == sleep.ASLEEP)
    changes: dict[str, dict] = {}
    if switched:
        changes["recipe"] = {"before": d.recipe, "after": recipe.name}
    for k in sorted(set(ctx.params) | set(d.params or {})):
        if (d.params or {}).get(k) != ctx.params.get(k):
            changes[k] = {"before": (d.params or {}).get(k), "after": ctx.params.get(k)}
    if replicas != len(w.replicas):
        changes["replicas"] = {"before": len(w.replicas), "after": replicas}
    if machine_id != spec.get("machine_id"):
        changes["machine_id"] = {"before": spec.get("machine_id"), "after": machine_id}
    if list(ctx.gpu_keys) != before_keys:
        changes["gpu_keys"] = {"before": before_keys, "after": list(ctx.gpu_keys)}
    if team_changed:
        changes["team"] = {"before": d.team.name if d.team else None, "after": new_team.name if new_team else None}
    if adapters_changed:
        changes["adapters"] = {"before": [a.name for a in before_adapters], "after": [a.name for a in ctx.adapters]}
    with placement._lock:
        plan = scheduler.plan_for(sight.for_caller(db, caller), scheduler.preview(
            db, ctx, release={r.id for r in w.replicas},
            prefer={r.ordinal: r.node_id for r in w.replicas if r.node_id is not None}))
    out = {"estimate": ctx.estimate.as_dict(), "placement": plan, "params": ctx.params, "changes": changes,
           "restart": mode, "restart_text": RESTART_TEXT[mode], "recipe": recipe.name, "dropped": dropped,
           # 1.5.2 (#95): its only replica restarts: about how long the model does not answer, and how to avoid it.
           "outage": outage(db, d, w, recipe, switched=switched, auto_on=auto.on) if mode == "all" else None}
    if out["outage"] is not None:   # 1.7.1 (#465): no machine the caller does not see
        view = sight.for_caller(db, caller)
        out["outage"] = {**out["outage"], "text": view.scrub(out["outage"]["text"]),
                         "image_missing": [n for n in out["outage"]["image_missing"] if view.scrub(n) == n]}
    if body.dry_run:
        return out
    # A move to another team is placement for that team even when nothing restarts: an extension that refuses it (a
    # team quota) is honoured (#190). Without an extension a plan is never refused, so nothing changes then.
    moved_refused = team_changed and bool(plan.get("refused"))
    if running and (restart or replicas > len(w.replicas) or moved_refused) and not plan["fits"] and not body.wait:
        raise fail(409, scheduler.refusal_code(plan), plan["summary"], machines=plan["machines"], estimate=ctx.estimate.as_dict())
    if not changes:
        return {**out, "deployment": deployment_out(db, d, caller)}
    nodes: set[int] = set()
    if params_changed or switched or ctx.estimate.as_dict() != d.estimate:
        # 1.4.5 (#166): the estimate from the recipe as it is now, even when no parameter changed (no restart for it).
        d.params = ctx.params
        d.estimate = ctx.estimate.as_dict()
    if switched:
        # 1.5.2 (#95): the replicas render the new engine (models/catalog.py reads deployments.recipe); its health
        # check comes with it. The route, its keys and the served name stay.
        d.recipe = recipe.name
        spec["runtime"] = {**(spec.get("runtime") or {}), "recipe": recipe.name}
        spec["health"] = {**(spec.get("health") or {}), "path": recipe.health.path, "interval": recipe.health.interval,
                          "timeout": recipe.health.timeout, "failure_threshold": recipe.health.failure_threshold,
                          "start_period": recipe.health.start_period}
    if team_changed:
        d.team_id = new_team.id if new_team else None   # nothing restarts for it
    if adapters_changed:
        keep = {(a.model.id, a.name) for a in ctx.adapters}
        for row in adapters.routes_of(db, d.id):
            if (row.adapter_id, next((t.upstream_model for t in row.targets if t.deployment_id == d.id), None)) \
                    not in keep:
                db.delete(row)   # its targets go with it (delete-orphan); keys that name it no longer reach it
        db.flush()
        had = {(a.model.id, a.name) for a in before_adapters}
        own = routes.own_route(db, d.id)
        add_adapter_routes(db, d, own.api if own else recipe.api_for(d.model.task),
                           [a for a in ctx.adapters if (a.model.id, a.name) not in had], caller.user.username)
    spec["replicas"], spec["machine_id"] = replicas, machine_id
    w.spec = spec
    d.gpu_keys = list(ctx.gpu_keys)
    w.updated_at = utcnow()
    if restart:
        w.generation += 1
        for r in w.replicas:
            if r.final:  # ended for good: nothing to wait for, it starts again on the new settings now
                placement.remember(r)
                wstate.reset_replica(r, w.generation, replacing=True)   # (a replica it has: 1.6.2's placement ask)
    ordered = sorted(w.replicas, key=lambda r: r.ordinal)
    for r in ordered[replicas:]:
        if r.node_id is not None and not r.final:
            nodes.add(r.node_id)  # its agent stops it: it is no longer desired
        placement.forget(r.id)
        w.replicas.remove(r)  # delete-orphan: the row goes
    for i in range(len(ordered), replicas):
        w.replicas.append(Replica(ordinal=i, generation=w.generation, state="pending" if running else "stopped",
                                  gpus=[], ports=[]))
    def shown(k: str, value, side: str) -> str:
        if k == "machine_id":
            node = db.get(Node, value) if value is not None else None
            return "automatic" if value is None else (node.name if node is not None else f"machine {value}")
        if k == "team":
            return value or "no team"
        if k == "adapters":
            return ", ".join(value) or "none"
        if k == "gpu_keys":
            on = changes.get("machine_id", {}).get(side, machine_id)
            node = db.get(Node, on) if on is not None else None
            return gpu_choice_text(scheduler.gpu_choice(node, value)) if value else "automatic"
        return str(value)

    words = {"machine_id": "machine", "recipe": "engine", "gpu_keys": "GPU", "adapters": "LoRA adapters"}
    said = ", ".join(f"{words.get(k, k)} "
                     f"{shown(k, v['before'], 'before')} → {shown(k, v['after'], 'after')}"
                     for k, v in changes.items() if k != "extra_args")
    if "extra_args" in changes:
        said = ", ".join(x for x in (said, "extra engine arguments") if x)
    wstate.event(db, w, "changed", f"Changed by {caller.user.username}: {said}. {RESTART_TEXT[mode]}")
    audit.record(db, "deployment.changed", actor=caller.user, target=d.name, ip=caller.ip, deployment_id=d.id,
                 workload_id=w.id, changes=changes, restart=mode, estimate=ctx.estimate.amount, model=m.name,
                 **({"recipe": {"from": changes["recipe"]["before"], "to": recipe.name},
                     "engine_versions": {"from": current.version, "to": recipe.version}} if switched else {}),
                 **({"dropped": dropped} if dropped else {}))
    db.commit()
    proxy.forget_ceiling()  # max_body_mb may have changed
    for node_id in nodes:
        hub.poke(node_id)
    placement.place_and_poke(db)  # the first restart (placement.roll), and new replicas
    db.expire_all()
    return {**out, "deployment": deployment_out(db, _get(db, dep_id), caller)}


def gpu_choice_text(choice: list[dict]) -> str:
    """1.7.0 (#433): "#4, #5" for a GPU choice (a card no longer there by its key)."""
    return ", ".join(f"#{c['index']}" if c["index"] is not None else c["key"] for c in choice)


@router.delete("/deployments/{dep_id}")
def delete_deployment(dep_id: int, caller: Caller = Depends(require_operator), db: DbSession = Depends(get_db)):
    d = _get(db, dep_id)
    _may_manage(db, caller, d)
    w = get_workload(db, d.workload_id)
    nodes = {r.node_id for r in w.replicas if r.node_id is not None and not r.final}
    name = d.name
    for row in adapters.routes_of(db, d.id):
        db.delete(row)   # 1.7.2 (#471): its adapters' routes (and their targets) first
    db.flush()
    db.delete(d)
    db.delete(w)
    audit.record(db, "deployment.deleted", actor=caller.user, target=name, ip=caller.ip, deployment_id=dep_id)
    db.commit()
    sleep.idle.forget(dep_id)   # 1.5.0: its last request and any wake go with it (a new one may get its id)
    waking.forget(dep_id)
    for node_id in nodes:
        hub.poke(node_id)
    placement.place_and_poke(db)
    return {"ok": True}


# ------------------------------------------------------------------ try it
class TryIn(BaseModel):
    input: Optional[str] = Field(default=None, max_length=500)
    stream: bool = False
    # 1.5.4: the labels a zero-shot text classifier chooses from (default: TRY_ZERO_SHOT_LABELS).
    labels: Optional[list[Annotated[str, Field(max_length=64)]]] = Field(default=None, max_length=32)


# What Try it asks a zero-shot text classifier (1.5.4) when no labels are given: the default text is about technology.
TRY_ZERO_SHOT_LABELS = ["technology", "sports", "cooking"]
TRY_EMBED_TEXT = "Forgeyard runs models on your own machines."


def _post(url: str, body: bytes, content_type: str, secret: Optional[str] = None,
          tls_name: Optional[str] = None) -> tuple[int, dict | str]:
    speech = content_type == SPEECH_CTYPE
    plain = speech or content_type == IMAGE_CTYPE
    headers = {"Content-Type": "application/json" if plain else content_type, "Accept": "*/*" if speech else "application/json",
               "Accept-Encoding": "identity", "User-Agent": "forgeyard-console"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"  # the replica's internal key (M4)
    try:
        # 1.4.5 (#163): the way the gateway reaches it: TLS with the machine's binding, or an older agent's plain HTTP.
        status, raw = replica_tls.request_sync("POST", url, tls_name, headers=headers, content=body,
                                               timeout=TRY_IMAGE_TIMEOUT if content_type == IMAGE_CTYPE else TRY_TIMEOUT)
    except httpx.HTTPError as e:
        raise fail(502, "replica_unreachable", f"The replica did not answer: {e or type(e).__name__}") from None
    if (content_type == IMAGE_CTYPE or url.endswith("/" + imageedit.ENDPOINT)) and 200 <= status < 300:
        # Image generation (1.3): what came back, not the image itself.
        try:
            obj = json.loads(raw)
            items = [i for i in obj.get("data") or [] if isinstance(i, dict) and isinstance(i.get("b64_json"), str)]
        except (ValueError, AttributeError):
            return status, raw[:4000].decode("utf-8", "replace")
        dims = imagegen.b64_dims(items[0]["b64_json"]) if items else None
        return status, {"images": len(items), "width": dims[0] if dims else None, "height": dims[1] if dims else None,
                        "format": dims[2] if dims else None,
                        "bytes": sum(len(i["b64_json"]) * 3 // 4 for i in items)}
    if speech and 200 <= status < 300:
        # Text to speech (1.3): a WAV file, summarised by its length (the audio itself is not returned).
        ms = wav_ms(raw[:8192], len(raw))
        return status, {"audio_bytes": len(raw), "audio_ms": ms, "riff": raw[:4] == b"RIFF"}
    text = raw.decode("utf-8", "replace")
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text[:4000]


VISION_TRY = {api: task for task, api in vision.API.items()}
SPEECH_CTYPE = "application/json; tts"   # marks the speech test request (sent as plain application/json)
IMAGE_CTYPE = "application/json; image"  # and the image one (1.3)
TRY_IMAGE_SIZE = 256                       # small, so a CPU answers within the time a test waits


def try_request(api: str, upstream: str, text: Optional[str], voice: Optional[str] = None,
                draws: Optional[imagegen.Draws] = None, zero_shot: bool = False, *,
                labels: Optional[list[str]] = None, embeds: Optional[list[str]] = None) -> tuple[str, bytes, str]:
    """(path, body, content type) of a small request in the route's protocol. `zero_shot`: the model is a
    zero-shot detector, which is told what to find (1.4.4), or (1.5.4) a zero-shot text classifier, which is told the
    `labels` to choose from. `embeds` (1.5.4): what an embedding model takes (text, image): the test image goes with
    the text to a model that embeds images, alone to an image-only one."""
    if api in VISION_TRY:
        # 1.4: the test image (two squares); for SAM 2, the box around the red one; for a zero-shot detector, the
        # names of the two squares (or the words typed in Try it, comma-separated).
        task = VISION_TRY[api]
        body: dict = {"model": upstream, "image": base64.b64encode(vision.test_png()).decode("ascii")}
        if task == "segment":
            body["box"] = vision.TEST_BOX
        if task == "detect" and zero_shot:
            body["labels"] = vision.try_labels(text)
        if task == "image-classify" and zero_shot:
            body["labels"] = vision.try_labels(text, vision.TEST_CLASSES)   # 1.4.4 (#141)
        return f"/v1/{vision.ENDPOINT[task]}", json.dumps(body).encode(), "application/json"
    if api == "openai-images":
        # One small image, in the request shape this engine takes.
        side = TRY_IMAGE_SIZE if draws is None else max(draws.multiple, TRY_IMAGE_SIZE // draws.multiple * draws.multiple)
        if draws is not None and not draws.generate and draws.edit:
            # 1.5.5: a model that only edits gets the test image (two squares) to edit, as the gateway sends edits.
            ask = imagegen.Ask(prompt=text or "Make the red square green.", n=1, size=(side, side))
            w, h = vision.TEST_SIZE
            test = imageedit.Inputs([imageedit.Input(data=vision.test_png(), width=w, height=h, fmt="png")])
            payload, ctype = imageedit.body_for(ask, test, draws, upstream)
            return "/v1/" + imageedit.ENDPOINT, payload, ctype
        ask = imagegen.Ask(prompt=text or "A lighthouse on a rocky coast at sunset, oil painting.", n=1, size=(side, side))
        return "/v1/images/generations", json.dumps(imagegen.body_for(ask, draws, upstream)).encode(), IMAGE_CTYPE
    if api == "openai-chat":
        # enable_thinking=False: reasoning models (Qwen3) answer straight away; other templates ignore it.
        body = {"model": upstream, "max_tokens": 128, "temperature": 0,
                "chat_template_kwargs": {"enable_thinking": False},
                "messages": [{"role": "user", "content": text or "In one short sentence: what is a GPU?"}]}
        return "/v1/chat/completions", json.dumps(body).encode(), "application/json"
    if api == "openai-embeddings":
        mods = embeds or ["text"]
        items: list = [text or TRY_EMBED_TEXT] if "text" in mods else []
        if "image" in mods:   # 1.5.4: the test image (two squares), as a typed item
            items.append({"image": "data:image/png;base64," + base64.b64encode(vision.test_png()).decode("ascii")})
        body = {"model": upstream, "input": items}
        return "/v1/embeddings", json.dumps(body).encode(), "application/json"
    if api == "rerank":
        body = {"model": upstream, "query": text or "What is the capital of France?",
                "documents": ["Paris is the capital and largest city of France.",
                              "The Eiffel Tower was completed in 1889.", "Berlin is the capital of Germany."]}
        return "/v1/rerank", json.dumps(body).encode(), "application/json"
    if api == "classify":
        # 1.4.4: vLLM serves /classify without /v1.
        body = {"model": upstream, "input": [text or "Forgeyard runs models on your own machines, and that is great."]}
        if zero_shot:   # 1.5.4: a zero-shot (NLI) model chooses among the labels sent
            body["labels"] = [x.strip() for x in labels or [] if x.strip()][:32] or list(TRY_ZERO_SHOT_LABELS)
        return "/classify", json.dumps(body).encode(), "application/json"
    if api == "openai-audio":
        boundary = uuid.uuid4().hex
        parts = [f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{upstream}\r\n".encode(),
                 f"--{boundary}\r\nContent-Disposition: form-data; name=\"response_format\"\r\n\r\njson\r\n".encode(),
                 (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{CLIP.name}\"\r\n"
                  "Content-Type: audio/mpeg\r\n\r\n").encode() + CLIP.read_bytes() + b"\r\n",
                 f"--{boundary}--\r\n".encode()]
        return "/v1/audio/transcriptions", b"".join(parts), f"multipart/form-data; boundary={boundary}"
    if api == "openai-speech":
        # WAV: every speech engine makes it, and its header gives the length.
        body = {"model": upstream, "input": text or "Hello from Forgeyard. This is a short test.", "response_format": "wav"}
        if voice:
            body["voice"] = voice
        return "/v1/audio/speech", json.dumps(body).encode(), SPEECH_CTYPE
    raise fail(422, "unsupported", f"No test request for {api}.")


def _try_videos(target: dict, replica) -> dict:
    """Video models (1.3): a video takes minutes, so the check asks the replica's video API for its job list
    (with its internal key) instead of making one; the Playground's Video panel makes one."""
    import time

    url = target["url"].rstrip("/") + "/v1/videos"
    headers = {"Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": "forgeyard-console"}
    if replica is not None and replica.secret:
        headers["Authorization"] = f"Bearer {replica.secret}"
    started = time.monotonic()
    try:
        status, raw = replica_tls.request_sync("GET", url, target.get("tls_name"), headers=headers, timeout=TRY_TIMEOUT,
                                               limit=256 * 1024)
    except httpx.HTTPError as e:
        raise fail(502, "replica_unreachable", f"The replica did not answer: {e or type(e).__name__}") from None
    ms = int((time.monotonic() - started) * 1000)
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = raw[:4000].decode("utf-8", "replace")
    ok = 200 <= status < 300
    n = len(answer.get("data") or []) if ok and isinstance(answer, dict) else 0
    summary = (f"The replica's video API answers ({n} job{'s' if n != 1 else ''} on it). A video takes minutes: make "
               "one in the Playground.") if ok else str(answer)[:500]
    return {"status": status, "ok": ok, "api": "openai-videos", "endpoint": url, "request": {"method": "GET"},
            "summary": summary, "answer": {"jobs": n} if ok else None, "ms": ms}


def summarise(api: str, answer) -> str:
    if not isinstance(answer, dict):
        return str(answer)[:500]
    try:
        if api == "openai-chat":
            msg = answer["choices"][0]["message"]
            text = (msg.get("content") or "").strip()
            # 1.6.7 (#378): vLLM's reasoning parser answers `reasoning`, llama.cpp `reasoning_content`.
            thought = msg.get("reasoning") or msg.get("reasoning_content") or ""
            return text[:1000] if text else "(reasoning) " + str(thought).strip()[:600]
        if api == "openai-embeddings":
            data = answer["data"]
            vec = data[0]["embedding"]
            out = f"{len(vec)} dimensions: [{', '.join(f'{x:.4f}' for x in vec[:4])}, …]"
            if len(data) == 2 and all(isinstance(d.get("embedding"), list) for d in data):
                # 1.5.4: the text and the test image, in one space: how close they are.
                cos = sum(a * b for a, b in zip(data[0]["embedding"], data[1]["embedding"]))
                out = f"2 vectors (the text and the test image), {out}; text-image cosine {cos:.3f}"
            return out
        if api == "rerank":
            res = sorted(answer.get("results") or [], key=lambda r: -r.get("relevance_score", 0))
            return "; ".join(f"#{r['index']} {r['relevance_score']:.3f}" for r in res)
        if api == "classify":
            d = answer["data"][0]
            return f"{d['label']} {max(d['probs']):.3f} ({d['num_classes']} labels)"
        if api == "openai-audio":
            return str(answer.get("text", "")).strip()[:1000]
        if api == "openai-images":
            fmt = (answer.get("format") or "image").upper()
            return (f"{answer.get('images', 0)} image ({answer.get('width')}x{answer.get('height')} {fmt}, "
                    f"{answer.get('bytes', 0) / 1024:.0f} KiB)")
        if api in VISION_TRY:
            return vision.summarise(VISION_TRY[api], answer)
        if api == "openai-speech":
            ms = answer.get("audio_ms")
            return (f"{ms / 1000:.1f} s of audio" if ms else "audio of unknown length") + \
                f" (WAV, {answer.get('audio_bytes', 0) / 1024:.0f} KiB)"
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    return json.dumps(answer)[:500]


# 1.7.0 (#442): routes.readiness reasons, in Try it's 409 (the console has its own words for each).
UNUSED_TEXT = {
    routes.ADDRESS_REFUSED: "the server does not dial the address its machine reported (see Setup health)",
    routes.UNREACHABLE: "the server cannot reach it (see Setup health)",
    routes.NO_ADDRESS: "its machine reported no address for it",
}


@router.post("/deployments/{dep_id}/try")
def try_it(dep_id: int, body: TryIn, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """One small request straight to a ready replica's own endpoint (with its internal key), to check
    that replica; the playground and /v1 go through the gateway instead."""
    import time

    d = _get(db, dep_id)
    sleep.idle.used([d.id])   # 1.5.0: a test request is use, like any other
    route = routes.own_route(db, d.id)
    own = next((t for t in route.targets if t.kind == "local" and t.deployment_id == d.id), None) if route else None
    upstream = own.upstream_model if own and own.upstream_model else d.served_name
    target = next(iter(routes.endpoints(d.workload, ready_only=True, tls=True)), None)
    if route is None or target is None:
        if d.workload.desired_state == sleep.ASLEEP:
            raise fail(409, "model_asleep", f"{d.name} is asleep: nobody used it for a while. Start it to wake it.")
        unused = routes.readiness(d.workload)["unused"]
        if unused:   # 1.7.0 (#442): healthy, but the gateway does not use it: say why, as the page does
            u = unused[0]
            node_id = next((r.node_id for r in d.workload.replicas if r.ordinal == u["replica"]), None)
            on = u["machine"] if sight.for_caller(db, caller).sees(node_id) else None
            raise fail(409, "not_ready", f"No replica of this deployment is ready: replica {u['replica']}"
                                         f"{' on ' + on if on else ''} is healthy, but "
                                         f"{UNUSED_TEXT[u['reason']]}.", reason=u["reason"])
        raise fail(409, "not_ready", "No replica of this deployment is ready yet.")
    recipe = catalog.get_recipe(db, d.recipe)
    voice = recipe.speech.default_voice if recipe is not None and recipe.tts is not None else None
    draws = imagegen.draws(recipe, d.params or {}, d.model.meta if d.model is not None else None) \
        if recipe is not None and "image" in recipe.tasks else None
    replica = next((r for r in d.workload.replicas if r.ordinal == target["replica"]), None)
    if route.api == "openai-videos":
        return _try_videos(target, replica)
    meta = d.model.meta or {} if d.model is not None else {}
    zero_shot = d.model is not None and (vision.is_zero_shot(meta) if route.api in VISION_TRY else
                                         route.api == "classify" and textcls.is_zero_shot(meta))
    embeds = encoders.embed_of(meta).get("modalities") if route.api == "openai-embeddings" and \
        encoders.is_server(recipe, "embed") else None
    path, payload, ctype = try_request(route.api, upstream, body.input, voice, draws, zero_shot, labels=body.labels,
                                       embeds=embeds)
    started = time.monotonic()
    status, answer = _post(target["url"].rstrip("/") + path, payload, ctype, replica.secret if replica else None,
                           target.get("tls_name"))
    ms = int((time.monotonic() - started) * 1000)
    if path.endswith("/" + imageedit.ENDPOINT):
        request = {"model": upstream, "prompt": body.input or "Make the red square green.",
                   "image[]": "<the test image: 256x192 PNG>"}
    else:
        request = json.loads(payload) if ctype in ("application/json", SPEECH_CTYPE, IMAGE_CTYPE) \
            else {"model": upstream, "file": CLIP.name}
    if route.api == "openai-embeddings" and isinstance(request.get("input"), list):
        request["input"] = [{"image": "<the test image: 256x192 PNG, base64>"} if isinstance(x, dict) else x
                            for x in request["input"]]
    if route.api in VISION_TRY:
        request["image"] = "<the test image: 256x192 PNG, base64>"
        if isinstance(answer, dict):   # masks and depth maps are PNGs in base64: not shown
            answer = {k: v for k, v in answer.items() if k != "depth_png"}
            if isinstance(answer.get("masks"), list):
                answer["masks"] = [{k: v for k, v in m.items() if k != "png"} for m in answer["masks"] if isinstance(m, dict)]
    # 1.7.1 (#465): the replica's address only for admins; others see the path it was sent to.
    endpoint = target["url"] + path.lstrip("/") if sight.for_caller(db, caller).details else "/" + path.lstrip("/")
    return {"status": status, "ok": 200 <= status < 300, "api": route.api, "endpoint": endpoint,
            "request": request,
            "summary": summarise(route.api, answer) if 200 <= status < 300 else str(answer)[:500],
            "answer": answer if isinstance(answer, dict) else None, "ms": ms}
