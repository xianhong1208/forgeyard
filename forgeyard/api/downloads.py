""""Download to…" (1.4, issue #35): download a catalog model, and by default its engine, to chosen machines
before deploying it (forgeyard/models/prefetch.py).

Everyone signed in sees the downloads; operators and admins start and cancel them (D9, the same people who
deploy). Each request and cancel is audited.

1.5.2 (#95): an engine alone, from an engine's page: `recipe` and no `model_id` (the targets, the request and the
list), for a built-in engine or a copy made by "Try this version".
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession, selectinload

from forgeyard.api.deps import Caller, can_run_workloads, current, fail, require_operator
from forgeyard.db import CatalogModel, ModelDownload, Node, get_db
from forgeyard.machines import sight
from forgeyard.machines.hub import hub
from forgeyard.machines.protocol import TRAINED_KIND
from forgeyard.models import prefetch
from forgeyard.models.catalog import all_recipes

router = APIRouter(prefix="/api/downloads", tags=["downloads"])

LIST_LIMIT = 100


def _model(db: DbSession, model_id: int) -> CatalogModel:
    model = db.get(CatalogModel, model_id)
    if model is None:
        raise fail(404, "not_found", "No such model in the catalog.")
    if model.kind == "local":
        raise fail(422, "local_model", f"{model.name} is a directory on the machines themselves: there is nothing "
                                       "to download.")
    if model.kind == TRAINED_KIND:
        raise fail(422, "trained_adapter", f"{model.name} is an adapter made by a training job: a machine fetches it "
                                           "from the server when a deployment serves it.")
    return model


def _recipes(db: DbSession, model: CatalogModel) -> list[str]:
    from forgeyard.api.models import compatible

    return compatible(model, all_recipes(db))


def _recipe(db: DbSession, model: CatalogModel, name: Optional[str]):
    """The recipe whose engine comes too: the one named (it must serve this model), else the first that
    serves it (as the deploy page picks), else None."""
    names = _recipes(db, model)
    if name:
        if name not in names:
            raise fail(422, "recipe_not_compatible", f"The recipe {name} does not serve {model.name}.")
        return all_recipes(db)[name][0]
    return all_recipes(db)[names[0]][0] if names else None


def _engine(db: DbSession, name: Optional[str]):
    """1.5.2: the engine to download alone (a built-in recipe or a custom one, a copy included)."""
    if not name:
        raise fail(422, "model_or_engine", "Name a model (model_id), or an engine (recipe) to download alone.")
    found = all_recipes(db).get(name)
    if found is None:
        raise fail(404, "recipe_not_found", f"No engine {name!r}.")
    return found[0]


@router.get("")
def list_downloads(model_id: Optional[int] = Query(default=None), machine_id: Optional[int] = Query(default=None),
                   engine: Optional[str] = Query(default=None, max_length=40),
                   caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """The downloads under way first, then the finished ones, newest first. `engine`: the downloads of that engine
    alone (1.5.2)."""
    q = (select(ModelDownload).options(selectinload(ModelDownload.model), selectinload(ModelDownload.node))
         .order_by(ModelDownload.id.desc()).limit(LIST_LIMIT))
    if engine is not None:
        q = q.where(ModelDownload.model_id.is_(None), ModelDownload.recipe == engine)
    if model_id is not None:
        q = q.where(ModelDownload.model_id == model_id)
    if machine_id is not None:
        q = q.where(ModelDownload.node_id == machine_id)
    view = sight.for_caller(db, caller)   # 1.7.1 (#465): the downloads to machines the caller sees
    rows = [r for r in db.scalars(q).all() if view.sees(r.node_id)]
    rows.sort(key=lambda r: (r.state not in prefetch.ACTIVE, -r.id))
    return {"downloads": view.redact([prefetch.row_out(r) for r in rows]), "can_download": can_run_workloads(caller.user)}


@router.get("/targets")
def download_targets(model_id: Optional[int] = Query(default=None), recipe: Optional[str] = Query(default=None, max_length=40),
                     engine: bool = Query(default=True), caller: Caller = Depends(current),
                     db: DbSession = Depends(get_db)):
    """For the dialog: each machine, and whether it can take this model (and the recipe's engine): it fits,
    it is already there, it is offline, its agent is too old, its disk is too small. Without a model (1.5.2): the
    recipe's engine alone, and whether a variant of it runs on each machine."""
    view = sight.for_caller(db, caller)   # 1.7.1 (#465): the machines the caller sees

    def seen(machines: list[dict]) -> list[dict]:
        return view.redact([m for m in machines if view.sees(m.get("id", m.get("machine_id")))])

    if model_id is None:
        r = _engine(db, recipe)
        return {"model": None, "engine": {"name": r.name, "title": r.title, "version": r.version,
                                          "based_on": r.based_on, "builtin": r.builtin},
                "recipes": [r.name], "recipe": r.name, "machines": seen(prefetch.engine_targets(db, r)),
                "can_download": can_run_workloads(caller.user)}
    model = _model(db, model_id)
    chosen = _recipe(db, model, recipe)
    return {"model": {"id": model.id, "name": model.name, "title": model.title, "size_bytes": model.size_bytes,
                      "kind": model.kind, "file": model.file},
            "recipes": _recipes(db, model), "recipe": chosen.name if chosen is not None else None,
            "machines": seen(prefetch.targets(db, model, chosen if engine else None)),
            "can_download": can_run_workloads(caller.user)}


class DownloadIn(BaseModel):
    # None (1.5.2, #95): the engine of `recipe` alone.
    model_id: Optional[int] = None
    machine_ids: list[int] = Field(min_length=1, max_length=64)
    # D7: also the engine of this recipe (default: the first recipe that serves the model), on by default.
    engine: bool = True
    recipe: Optional[str] = Field(default=None, max_length=40)


@router.post("", status_code=201)
def start_downloads(body: DownloadIn, caller: Caller = Depends(require_operator), db: DbSession = Depends(get_db)):
    if body.model_id is None:
        if not body.engine:
            raise fail(422, "model_or_engine", "Without a model there is only the engine to download.")
        model, recipe = None, _engine(db, body.recipe)
    else:
        model = _model(db, body.model_id)
        recipe = _recipe(db, model, body.recipe) if body.engine else None
    ids = list(dict.fromkeys(body.machine_ids))
    nodes = list(db.scalars(select(Node).options(selectinload(Node.accelerators)).where(Node.id.in_(ids))).all())
    view = sight.for_caller(db, caller)   # 1.7.1 (#465): a machine the caller does not see is a missing one
    nodes = [n for n in nodes if view.sees(n.id)]
    missing = sorted(set(ids) - {n.id for n in nodes})
    if missing:
        raise fail(404, "not_found", f"No machine with id {missing[0]}.")
    if model is None:
        created, skipped = prefetch.start_engine(db, recipe, sorted(nodes, key=lambda n: n.name), caller.user.username,
                                                 actor=caller.user, ip=caller.ip)
    else:
        created, skipped = prefetch.start(db, model, sorted(nodes, key=lambda n: n.name), recipe, caller.user.username,
                                          actor=caller.user, ip=caller.ip)
    if not created:
        db.rollback()
        first = skipped[0] if skipped else {"name": "", "reason": "nothing to do"}
        text = "; ".join(f"{s['name']}: {s['reason']}" for s in skipped) or first["reason"]
        raise fail(409, "nothing_to_download", f"Nothing was started. {text}"[:600], skipped=skipped)
    db.commit()
    for row in created:
        hub.poke(row.node_id)
    return {"downloads": [prefetch.row_out(r) for r in created], "skipped": skipped}


@router.post("/{download_id}/cancel")
def cancel_download(download_id: int, caller: Caller = Depends(require_operator), db: DbSession = Depends(get_db)):
    row = db.get(ModelDownload, download_id)
    if row is None or not sight.for_caller(db, caller).sees(row.node_id):
        raise fail(404, "not_found", "No such download.")
    if row.state not in prefetch.ACTIVE:
        raise fail(409, "download_finished", f"This download is already {row.state}.")
    prefetch.cancel(db, row, caller.user.username, actor=caller.user, ip=caller.ip)
    db.commit()
    hub.poke(row.node_id)  # its agent stops it at once (the desired list no longer has it)
    return {"download": prefetch.row_out(row)}
