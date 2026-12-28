"""Fine-tuning through the console API (1.8.1, #41): training datasets and LoRA/QLoRA training jobs, with the field
names of OpenAI's fine-tuning API. No /v1 endpoint: training is an operator's action in the console.

- `POST /api/training/datasets` (the body is the file; `?name=`, `?team=`, `X-Filename`), `GET /api/training/datasets`,
  `GET` and `DELETE /api/training/datasets/{id}`, `GET /api/training/datasets/{id}/rows` (the first rows as stored,
  for the console's preview): forgeyard/training/datasets.py.
- `POST /api/training/datasets/hub/preview` and `POST /api/training/datasets/hub` (1.8.2, #611): a dataset from the
  Hugging Face Hub: the commit, licence and splits of a repository and its first rows through a column mapping, then
  the import of one split as a dataset that keeps its source: forgeyard/training/hubdata.py.
- `POST /api/training/jobs`, `GET /api/training/jobs`, `GET /api/training/jobs/{id}`, `POST …/{id}/cancel`,
  `GET …/{id}/events`: forgeyard/training/jobs.py. `GET …/{id}/system`: the job's GPU memory and utilisation
  samples (1.8.1, #603), never part of the events list: forgeyard/training/system.py.
- `GET /api/training/settings` (anyone signed in) and `PUT` (admins): the training window (1.8.1, #580),
  `run_window`: `{"start": "HH:MM", "end": "HH:MM", "tz": "<time zone>"}` (tz UTC when left out), or null for any
  time; the answer adds `open` (now) and `opens_at` (Unix seconds, while it is closed). A change is in the audit log
  (`training.settings_changed`). What the window does: forgeyard/training/window.py.

Who sees and acts on what: forgeyard/training/access.py. Times are Unix seconds, as OpenAI's.
"""

from __future__ import annotations

import secrets
from contextlib import closing
from typing import Any, Optional
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession
from starlette.concurrency import run_in_threadpool

from forgeyard import audit, extensions, teams as tm
from forgeyard.api.deps import Caller, current, fail, require_admin
from forgeyard.db import CatalogModel, Dataset, Team, TrainingEvent, TrainingJob, get_db, new_session, utcnow
from forgeyard.training import access, datasets as ds, hubdata as hub, jobs as tj, system, window as tw
from forgeyard.training.recipes import METHOD_NAMES

router = APIRouter(prefix="/api/training", tags=["training"])


def _teams(db: DbSession, ids) -> dict[int, dict]:
    ids = {i for i in ids if i is not None}
    return {t.id: tm.brief(t) for t in db.scalars(select(Team).where(Team.id.in_(ids))).all()} if ids else {}


# ------------------------------------------------------------------ datasets
def dataset_out(d: Dataset, team: Optional[dict]) -> dict:
    source = None if d.source_repo is None else {
        "repo": d.source_repo, "commit": d.source_commit, "split": d.source_split, "mapping": d.source_mapping,
        "license": d.source_license}
    return {"id": d.public_id, "object": "training.dataset", "name": d.name, "filename": d.filename,
            "format": d.format, "rows": d.rows, "bytes": d.bytes, "sha256": d.sha256, "report": d.report or {},
            "team": team, "created_by": d.created_by, "created_at": tj.ts(d.created_at), "source": source}


def _dataset(db: DbSession, caller: Caller, public_id: str) -> Dataset:
    d = db.scalar(select(Dataset).where(Dataset.public_id == public_id, Dataset.deleted_at.is_(None)))
    if d is None or not access.sees(db, caller.user, d.team_id, d.user_id):
        raise fail(404, "dataset_not_found", "No such dataset.")
    return d


def _upload_owner(request: Request, team_name: Optional[str]) -> tuple[Caller, Optional[int], Optional[str]]:
    """In a thread, with a session of its own (an upload can take minutes; no database connection is held)."""
    db = new_session()
    try:
        caller = current(request, db)
        team = access.team_for_new(db, caller, team_name)
        _ = (caller.user.id, caller.user.username, caller.user.role)   # loaded before the session closes
        return caller, team.id if team else None, team.name if team else None
    finally:
        db.close()


def _store(up: ds.Upload, caller: Caller, team_id: Optional[int], team_name: Optional[str], name: str,
           filename: str, source: Optional[dict] = None) -> dict:
    db = new_session()
    try:
        row = Dataset(public_id=up.public_id, name=name, filename=filename, team_id=team_id,
                      user_id=None if team_id else caller.user.id, created_by=caller.user.username,
                      format=up.format, rows=up.rows, bytes=up.bytes, sha256=up.sha.hexdigest(),
                      path=f"{ds.DIR}/{up.final.name}", report=up.report(), created_at=utcnow(),
                      **{f"source_{k}": v for k, v in (source or {}).items()})
        db.add(row)
        db.flush()
        if source is None:
            audit.record(db, "training.dataset_uploaded", actor=caller.user, target=name, ip=caller.ip,
                         dataset=row.public_id, team=team_name, format=row.format, rows=row.rows, bytes=row.bytes)
        else:
            audit.record(db, "training.dataset_imported", actor=caller.user, target=name, ip=caller.ip,
                         dataset=row.public_id, team=team_name, repo=source["repo"], commit=source["commit"],
                         split=source["split"], rows=row.rows, bytes=row.bytes,
                         **({"skipped": up.skipped["rows"]} if up.skipped is not None else {}))
        db.commit()
        return dataset_out(row, _teams(db, [team_id]).get(team_id))
    except Exception:
        up.final.unlink(missing_ok=True)
        raise
    finally:
        db.close()


def _refused(e: ds.DatasetError):
    return fail(e.status, e.code, e.message, **({"line": e.line} if e.line is not None else {}), **e.extra)


@router.post("/datasets", status_code=201)
async def upload_dataset(request: Request, name: Optional[str] = Query(default=None, max_length=ds.NAME_MAX),
                         team: Optional[str] = Query(default=None, max_length=64)):
    """Upload a dataset: the body is the JSONL file (chat or alpaca), checked as it arrives."""
    caller, team_id, team_name = await run_in_threadpool(_upload_owner, request, team)
    filename = ds.clean_name(unquote(request.headers.get("x-filename") or ""), ds.FILENAME_MAX) or "dataset.jsonl"
    label = ds.clean_name(name, ds.NAME_MAX) or filename.rsplit(".", 1)[0][:ds.NAME_MAX] or filename
    where = await run_in_threadpool(ds.ensure_folder)
    up = await run_in_threadpool(ds.Upload, where)
    try:
        buf = bytearray()
        async for chunk in request.stream():
            if up.error is not None:
                continue   # read and thrown away: the client gets the answer, not a broken connection
            buf += chunk
            if len(buf) >= ds.FEED:
                await run_in_threadpool(up.feed, bytes(buf))
                buf.clear()
        await run_in_threadpool(up.feed, bytes(buf), True)
        if up.error is not None:
            raise _refused(up.error)
        try:
            await run_in_threadpool(up.finish)
        except ds.DatasetError as e:
            raise _refused(e) from None
        return await run_in_threadpool(_store, up, caller, team_id, team_name, label, filename)
    finally:
        await run_in_threadpool(up.discard)


# ------------------------------------------------------------------ datasets from the Hugging Face Hub (1.8.2, #611)
class HubPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str = Field(max_length=hub.REPO_MAX)
    revision: Optional[str] = Field(default=None, max_length=128)
    split: Optional[str] = Field(default=None, max_length=hub.SPLIT_MAX)
    mapping: Optional[dict[str, Any]] = None


class HubImportIn(HubPreviewIn):
    mapping: dict[str, Any]
    name: Optional[str] = Field(default=None, max_length=ds.NAME_MAX)
    team: Optional[str] = Field(default=None, max_length=64)
    skip_invalid: bool = False


def _hub_access(db: DbSession) -> dict:
    from forgeyard.models import catalog, hf_token

    return {"endpoint": catalog.get_sources(db)["hf_endpoint"], "policy": catalog.hf_policy(), "token": hf_token.get(db)}


def _hub_preview(caller: Caller, body: HubPreviewIn) -> dict:
    db = new_session()
    try:
        how = _hub_access(db)
    finally:
        db.close()
    snap = hub.snapshot(body.repo, body.revision, **how)
    split, files = hub.split_of(snap, body.split)
    sample = []
    with closing(hub.rows(snap, files[:1], **how)) as items:   # closed: the rest of the file is never downloaded
        for _path, row in items:
            sample.append(row)
            if len(sample) >= hub.PREVIEW_ROWS:
                break
    mapping = hub.check_mapping(body.mapping) if body.mapping is not None else hub.suggest(sample)
    return {"repo": snap.repo, "revision": body.revision or "main", "commit": snap.commit, "license": snap.license,
            "splits": [{"name": k, "files": len(v), "bytes": sum(f["size"] for f in v)} for k, v in snap.splits.items()],
            "other_files": snap.other[:20], "split": split, "files": [f["path"] for f in files],
            "bytes": sum(f["size"] for f in files), "columns": hub.columns_of(sample), "mapping": mapping,
            "suggested": body.mapping is None, "rows": [hub.preview_row(r, mapping) for r in sample]}


@router.post("/datasets/hub/preview")
async def preview_hub_dataset(body: HubPreviewIn, request: Request):
    """A dataset on the Hugging Face Hub before it is imported: the commit the revision is, its licence and splits,
    and the first rows of a split as chat messages through the mapping given (or the one suggested)."""
    caller, _, _ = await run_in_threadpool(_upload_owner, request, None)
    try:
        return await run_in_threadpool(_hub_preview, caller, body)
    except ds.DatasetError as e:
        raise _refused(e) from None


def _hub_import(caller: Caller, team_id: Optional[int], team_name: Optional[str], body: HubImportIn) -> dict:
    mapping = hub.check_mapping(body.mapping)
    db = new_session()
    try:
        how = _hub_access(db)
    finally:
        db.close()
    snap = hub.snapshot(body.repo, body.revision, **how)
    split, files = hub.split_of(snap, body.split)
    up = ds.Upload(ds.ensure_folder(), unit="Row")
    try:
        skipped = hub.Skipped() if body.skip_invalid else None
        hub.fill(up, hub.rows(snap, files, **how), mapping, skipped)
        if up.error is not None:
            raise up.error
        up.finish()
        if skipped is not None:
            up.skipped = skipped.report()
        label = ds.clean_name(body.name, ds.NAME_MAX) or f"{snap.repo.split('/')[1]} ({split})"[:ds.NAME_MAX]
        source = {"repo": snap.repo, "commit": snap.commit, "split": split, "mapping": mapping,
                  "license": snap.license}
        return _store(up, caller, team_id, team_name, label, f"hf://datasets/{snap.repo}"[:ds.FILENAME_MAX], source)
    finally:
        up.discard()


@router.post("/datasets/hub", status_code=201)
async def import_hub_dataset(body: HubImportIn, request: Request):
    """Import one split of a Hugging Face dataset at the commit its revision is now: downloaded by the server, mapped
    to chat messages, checked as an upload is and stored as a dataset that keeps its source."""
    caller, team_id, team_name = await run_in_threadpool(_upload_owner, request, body.team)
    try:
        return await run_in_threadpool(_hub_import, caller, team_id, team_name, body)
    except ds.DatasetError as e:
        raise _refused(e) from None


@router.get("/datasets")
def list_datasets(caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    q = select(Dataset).where(Dataset.deleted_at.is_(None)).order_by(Dataset.created_at.desc(), Dataset.id.desc())
    where = access.visible(db, caller.user, Dataset)
    rows = db.scalars(q if where is None else q.where(where)).all()
    teams = _teams(db, [d.team_id for d in rows])
    return {"datasets": [dataset_out(d, teams.get(d.team_id)) for d in rows]}


@router.get("/datasets/{public_id}")
def get_dataset(public_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    d = _dataset(db, caller, public_id)
    return {"dataset": dataset_out(d, _teams(db, [d.team_id]).get(d.team_id))}


@router.get("/datasets/{public_id}/rows")
def dataset_rows(public_id: str, limit: int = Query(default=ds.PREVIEW_ROWS, ge=1, le=ds.PREVIEW_MAX),
                 caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """The dataset's first rows as stored (chat, after an alpaca file's conversion), for the console's preview."""
    d = _dataset(db, caller, public_id)
    rows = ds.first_rows(d.path, limit + 1)
    return {"object": "list", "data": rows[:limit], "has_more": len(rows) > limit}


@router.delete("/datasets/{public_id}")
def delete_dataset(public_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """Delete a dataset and its file. Refused while a job that is not finished uses it."""
    d = _dataset(db, caller, public_id)
    busy = db.scalars(select(TrainingJob.public_id).where(
        (TrainingJob.dataset_id == d.id) | (TrainingJob.valid_dataset_id == d.id),
        TrainingJob.status.not_in(tj.FINISHED))).all()
    if busy:
        raise fail(409, "dataset_in_use", f"{len(busy)} training jobs that are not finished use this dataset. "
                                          "Cancel them first.", jobs=list(busy))
    d.deleted_at = utcnow()
    audit.record(db, "training.dataset_deleted", actor=caller.user, target=d.name, ip=caller.ip, dataset=d.public_id)
    db.commit()
    ds.remove_file(d.path)
    return {"ok": True}


# ------------------------------------------------------------------ trainers (1.8.1, #576)
@router.get("/trainers")
def list_trainers(_: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """The trainer recipes a job may name (`trainer`): the built-in trl-lora first, then custom ones."""
    from forgeyard.training import recipes as trainers

    return {"object": "list", "data": [trainers.trainer_out(t) for t in trainers.all_trainers(db).values()]}


# ------------------------------------------------------------------ the training window (1.8.1, #580)
class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_window: Any


@router.get("/settings")
def get_training_settings(_: Caller = Depends(current), db: DbSession = Depends(get_db)):
    return tw.out(tw.load(db), utcnow())


@router.put("/settings")
def set_training_settings(body: SettingsIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    window = body.run_window
    if isinstance(window, dict) and "tz" not in window:
        window = {**window, "tz": "UTC"}
    if why := tw.check_run_window(window):
        raise fail(422, "bad_run_window", why, field="run_window")
    before = tw.load(db)
    if window != before:
        tw.save(db, window, caller.user.username)
        audit.record(db, "training.settings_changed", actor=caller.user, ip=caller.ip, before={"run_window": before},
                     after={"run_window": window})
        db.commit()
    return tw.out(window, utcnow())


# ------------------------------------------------------------------ jobs
class JobIn(BaseModel):
    """A new job, in OpenAI's fine-tuning request shape (plus `team`)."""
    model_config = ConfigDict(extra="forbid")

    model: str = Field(max_length=64)                         # the base: a catalog model's name (or id)
    training_file: str = Field(max_length=40)                 # a dataset's id
    validation_file: Optional[str] = Field(default=None, max_length=40)
    suffix: Optional[str] = Field(default=None, max_length=64)
    seed: Optional[int] = None
    metadata: Optional[dict[str, Any]] = None
    method: Optional[dict[str, Any]] = None
    team: Optional[str] = Field(default=None, max_length=64)
    # 1.8.1 (#576): the trainer recipe (forgeyard/training/recipes.py); default: the built-in trl-lora.
    trainer: Optional[str] = Field(default=None, max_length=40)
    # 1.8.1 (#579): a deployment that needs the machine stops the job (it resumes from its checkpoint); only an admin
    # may make a job that is never stopped.
    preemptible: bool = True


def _job(db: DbSession, caller: Caller, public_id: str) -> TrainingJob:
    j = db.scalar(select(TrainingJob).where(TrainingJob.public_id == public_id))
    if j is None or not access.sees(db, caller.user, j.team_id, j.user_id):
        raise fail(404, "job_not_found", "No such training job.")
    return j


def _job_answer(db: DbSession, j: TrainingJob) -> dict:
    return tj.job_out(j, tj.dataset_ids(db, [j]), _teams(db, [j.team_id]).get(j.team_id), tj.adapter_names(db, [j]))


def _refuse(e: tj.JobError):
    return fail(e.status, e.code, e.message, **({"param": e.param} if e.param else {}))


@router.post("/jobs", status_code=201)
def create_job(body: JobIn, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    team = access.team_for_new(db, caller, body.team)
    if not body.preemptible and caller.user.role != "admin":
        raise fail(403, "not_admin", "Only an admin can make a job that serving never stops (preemptible false).",
                   param="preemptible")
    try:
        adapter, how = tj.method(body.method)
        meta = tj.metadata(body.metadata)
    except tj.JobError as e:
        raise _refuse(e) from None
    if body.suffix is not None and not tj.SUFFIX_RE.match(body.suffix):
        raise fail(422, "invalid_suffix", "suffix: 1 to 64 letters, digits, '.', '_' or '-', starting with a letter "
                                          "or digit.", param="suffix")
    if body.seed is not None and not 0 <= body.seed <= tj.SEED_MAX:
        raise fail(422, "invalid_seed", f"seed must be 0 to {tj.SEED_MAX}.", param="seed")
    base = db.scalar(select(CatalogModel).where(CatalogModel.name == body.model))
    if base is None and body.model.isdigit():
        base = db.get(CatalogModel, int(body.model))
    if base is None:
        raise fail(404, "model_not_found", f"No model {body.model!r} in the catalog.", param="model")
    why = tj.base_problem(base)
    if why:
        raise fail(422, "model_not_trainable", why, param="model")
    from forgeyard.training import recipes as trainers

    trainer = trainers.get_trainer(db, body.trainer)
    if trainer is None:
        raise fail(404, "trainer_not_found", f"No trainer recipe {body.trainer!r}.", param="trainer")
    if adapter not in trainer.methods:
        raise fail(422, "method_not_supported", f"The trainer {trainer.name} does not train {METHOD_NAMES.get(adapter, adapter)} "
                                                f"(it trains {', '.join(m.upper() for m in trainer.methods)}).",
                   param="method.supervised.adapter")
    files = {}
    for field in ("training_file", "validation_file"):
        ref = getattr(body, field)
        if ref is None:
            continue
        d = db.scalar(select(Dataset).where(Dataset.public_id == ref, Dataset.deleted_at.is_(None)))
        if d is None or not access.sees(db, caller.user, d.team_id, d.user_id):
            raise fail(404, "dataset_not_found", f"No dataset {ref[:40]!r}.", param=field)
        files[field] = d
    job = TrainingJob(public_id=tj.new_public_id(), suffix=body.suffix, base_model_id=base.id, base_model=base.name,
                      dataset_id=files["training_file"].id,
                      valid_dataset_id=files["validation_file"].id if "validation_file" in files else None,
                      team_id=team.id if team else None, user_id=None if team else caller.user.id,
                      created_by=caller.user.username, method=adapter, recipe=trainer.name,
                      hyperparameters=how["supervised"]["hyperparameters"],
                      seed=body.seed if body.seed is not None else secrets.randbelow(tj.SEED_MAX + 1), meta=meta,
                      status=tj.QUEUED, preemptible=body.preemptible, created_at=utcnow())
    answer = extensions.registry.training_admitted(db, caller, job)
    if isinstance(answer, tuple):
        raise fail(answer[0], answer[1], answer[2])
    if answer == "hold":
        job.status = tj.PENDING_APPROVAL
    db.add(job)
    db.flush()
    tj.add_event(db, job, f"Job created: {METHOD_NAMES.get(adapter, adapter)} on {base.name} with {files['training_file'].rows} "
                          "examples.", data={"code": "created", "method": adapter, "base": base.name,
                                            "rows": files["training_file"].rows})
    if job.status == tj.PENDING_APPROVAL:
        tj.add_event(db, job, "Waiting for approval.", data={"code": "pending_approval"})
    audit.record(db, "training.job_created", actor=caller.user, target=job.suffix or job.public_id, ip=caller.ip,
                 job=job.public_id, team=team.name if team else None, model=base.name,
                 training_file=files["training_file"].public_id, method=adapter, status=job.status,
                 preemptible=job.preemptible)
    db.commit()
    return _job_answer(db, job)


@router.get("/jobs")
def list_jobs(after: Optional[str] = Query(default=None, max_length=40),
              limit: int = Query(default=tj.JOBS_LIMIT, ge=1, le=tj.JOBS_MAX),
              caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """The jobs this person sees, newest first, as OpenAI's list: `after` a job's id, `has_more`."""
    q = select(TrainingJob).order_by(TrainingJob.id.desc())
    where = access.visible(db, caller.user, TrainingJob)
    if where is not None:
        q = q.where(where)
    if after:
        cursor = db.scalar(select(TrainingJob.id).where(TrainingJob.public_id == after))
        if cursor is None:
            raise fail(404, "job_not_found", "No such training job.", param="after")
        q = q.where(TrainingJob.id < cursor)
    rows = db.scalars(q.limit(limit + 1)).all()
    page = rows[:limit]
    files = tj.dataset_ids(db, page)
    teams = _teams(db, [j.team_id for j in page])
    names = tj.adapter_names(db, page)
    return {"object": "list", "data": [tj.job_out(j, files, teams.get(j.team_id), names) for j in page],
            "has_more": len(rows) > limit}


@router.get("/jobs/{public_id}")
def get_job(public_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    return _job_answer(db, _job(db, caller, public_id))


@router.post("/jobs/{public_id}/cancel")
def cancel_job(public_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    j = _job(db, caller, public_id)
    before = j.status
    try:
        tj.cancel(db, j)
    except tj.JobError as e:
        raise _refuse(e) from None
    audit.record(db, "training.job_cancelled", actor=caller.user, target=j.suffix or j.public_id, ip=caller.ip,
                 job=j.public_id, was=before)
    db.commit()
    return _job_answer(db, j)


@router.get("/jobs/{public_id}/events")
def job_events(public_id: str, after: Optional[str] = Query(default=None, max_length=40),
               limit: int = Query(default=tj.EVENTS_LIMIT, ge=1, le=tj.EVENTS_MAX),
               caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """A job's events, newest first, as OpenAI's list: `after` an event's id (the ones before it), `has_more`."""
    j = _job(db, caller, public_id)
    # Only `message` and `metrics`: the system samples (#603) have their own endpoint, below.
    q = select(TrainingEvent).where(TrainingEvent.job_id == j.id, TrainingEvent.type != system.TYPE) \
        .order_by(TrainingEvent.seq.desc())
    if after:
        seq = after.removeprefix("ftevent-")
        if not seq.isdigit():
            raise fail(422, "invalid_after", "after must be an event's id (ftevent-<n>).", param="after")
        q = q.where(TrainingEvent.seq < int(seq))
    rows = db.scalars(q.limit(limit + 1)).all()
    return {"object": "list", "data": [tj.event_out(e) for e in rows[:limit]], "has_more": len(rows) > limit}


@router.get("/jobs/{public_id}/system")
def job_system(public_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """A job's system samples (1.8.1, #603), oldest first, at most system.MAX_POINTS (evenly thinned): who sees the
    job sees them; anyone else gets 404 as for the job."""
    return system.samples(db, _job(db, caller, public_id))
