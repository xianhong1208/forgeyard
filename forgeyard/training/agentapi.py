"""What an agent fetches for a training replica (1.8.1, #41, #577): the job's dataset files, at
`TRAINING_PATH/<replica id>/<train.jsonl | valid.jsonl>`, with its machine credential (a bearer token, as on the relay).
Only a replica placed on that machine, still wanted, of a training workload; only the job's own files. The agent
checks each file against the SHA-256 its desired state names (training/dispatch.py desired_block).

1.8.1 (#578), the trained adapter (training/adapters.py):

    POST TRAINING_PATH/<replica id>/adapter/<adapter_config.json | adapter_model.safetensors>
        the agent's upload once the trainer exited 0, before it reports the replica ended: only for a training
        replica on that machine, not ended, of a running job; Content-Length required, room left on the disk.
        Answers {size, sha256} of what was stored.
    GET TRAINING_PATH/adapter/<catalog model id>/<file>
        a trained adapter's file, for a machine running a replica (wanted, not ended) whose model block serves it."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from forgeyard.config import get_settings
from forgeyard.db import CatalogModel, Dataset, Replica, Workload, new_session
from forgeyard.machines import store
from forgeyard.machines.protocol import ADAPTER_FILES, TRAIN_FILES, TRAINED_KIND, TRAINING_PATH

router = APIRouter(tags=["agent"])


def _refuse(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"detail": {"code": code, "message": message}}, status_code=status)


def _file(credential: Optional[str], uid: str, name: str):
    """In a thread: the dataset's path on disk, or a refusal."""
    from forgeyard.training import dispatch

    db = new_session()
    try:
        node = store.authenticate(db, credential)
        if node is None:
            return _refuse(401, "credential_refused", "This machine credential is unknown or was revoked.")
        r = db.scalar(select(Replica).join(Workload).where(
            Replica.uid == uid, Replica.node_id == node.id, Replica.final.is_(False),
            Workload.desired_state == "running", Workload.runtime == dispatch.RUNTIME))
        job = dispatch.job_of(db, r.workload_id) if r is not None else None
        if job is None:
            return _refuse(404, "not_wanted", "No training job this machine runs has that replica id (any more).")
        dataset_id = job.dataset_id if name == TRAIN_FILES[0] else job.valid_dataset_id
        ds = db.get(Dataset, dataset_id) if dataset_id is not None else None
        if ds is None:
            return _refuse(404, "dataset_not_found", f"The job has no {name}.")
        path = get_settings().data_dir / ds.path
        if not path.is_file():
            return _refuse(404, "dataset_not_found", f"The dataset {ds.public_id} is missing on the server.")
        return path
    finally:
        db.close()


@router.get(TRAINING_PATH + "/{uid}/{name}")
async def training_file(uid: str, name: str, request: Request):
    if request.headers.get("origin"):
        return _refuse(403, "browser_refused", "This endpoint is for Forgeyard agents, not browsers.")
    if name not in TRAIN_FILES or len(uid) > 32:
        return _refuse(404, "not_found", "No such file.")
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    found = await run_in_threadpool(_file, value.strip() if scheme.lower() == "bearer" else None, uid, name)
    if isinstance(found, JSONResponse):
        return found
    return FileResponse(found, media_type="application/jsonl", headers={"Cache-Control": "no-store"})


def _credential(request: Request) -> Optional[str]:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    return value.strip() if scheme.lower() == "bearer" else None


def _upload_target(credential: Optional[str], uid: str, length: int):
    """In a thread: the job id an adapter upload goes to, or a refusal."""
    from forgeyard.training import adapters, dispatch
    from forgeyard.training import jobs as tj

    db = new_session()
    try:
        node = store.authenticate(db, credential)
        if node is None:
            return _refuse(401, "credential_refused", "This machine credential is unknown or was revoked.")
        r = db.scalar(select(Replica).join(Workload).where(
            Replica.uid == uid, Replica.node_id == node.id, Replica.final.is_(False),
            Workload.runtime == dispatch.RUNTIME))
        job = dispatch.job_of(db, r.workload_id) if r is not None else None
        if job is None or job.status != tj.RUNNING:
            return _refuse(404, "not_wanted", "No running training job of this machine has that replica id.")
        if not adapters.room_for(length):
            return _refuse(507, "server_disk_full", "The server's disk has no room for the adapter.")
        return job.id
    finally:
        db.close()


@router.post(TRAINING_PATH + "/{uid}/adapter/{name}")
async def adapter_upload(uid: str, name: str, request: Request):
    from forgeyard.training import adapters

    if request.headers.get("origin"):
        return _refuse(403, "browser_refused", "This endpoint is for Forgeyard agents, not browsers.")
    if name not in ADAPTER_FILES or len(uid) > 32:
        return _refuse(404, "not_found", "No such file.")
    try:
        length = int(request.headers.get("content-length") or "")
    except ValueError:
        return _refuse(411, "length_required", "Send the file with its Content-Length.")
    if length < 0:
        return _refuse(411, "length_required", "Send the file with its Content-Length.")
    found = await run_in_threadpool(_upload_target, _credential(request), uid, length)
    if isinstance(found, JSONResponse):
        return found
    up = await run_in_threadpool(adapters.Upload, found, name, length)
    try:
        buf = bytearray()
        async for chunk in request.stream():
            buf += chunk
            if len(buf) >= adapters.CHUNK:
                await run_in_threadpool(up.feed, bytes(buf))
                buf.clear()
        await run_in_threadpool(up.feed, bytes(buf))
        done = await run_in_threadpool(up.finish)
        if done is None:
            return _refuse(400, "wrong_length", "The body was not Content-Length bytes long.")
        return done
    finally:
        await run_in_threadpool(up.discard)


def _adapter_file(credential: Optional[str], model_id: int, name: str):
    """In a thread: a trained adapter's file on disk, or a refusal."""
    from forgeyard.training import adapters, dispatch

    db = new_session()
    try:
        node = store.authenticate(db, credential)
        if node is None:
            return _refuse(401, "credential_refused", "This machine credential is unknown or was revoked.")
        m = db.get(CatalogModel, model_id)
        path = f"{TRAINING_PATH}/adapter/{model_id}"
        wanted = m is not None and any(
            a.get("kind") == TRAINED_KIND and a.get("path") == path
            for (block,) in db.execute(select(Replica.model).join(Workload).where(
                Replica.node_id == node.id, Replica.final.is_(False), Workload.desired_state == "running",
                Workload.runtime != dispatch.RUNTIME))
            for a in ((block or {}).get("adapters") or []) if isinstance(a, dict))
        if not wanted:
            return _refuse(404, "not_wanted", "No replica this machine runs serves that adapter.")
        found = adapters.file_of(m, name)
        if found is None or not found.is_file():
            return _refuse(404, "adapter_missing", f"The adapter {m.name} is missing on the server.")
        return found
    finally:
        db.close()


@router.get(TRAINING_PATH + "/adapter/{model_id}/{name}")
async def adapter_file(model_id: int, name: str, request: Request):
    if request.headers.get("origin"):
        return _refuse(403, "browser_refused", "This endpoint is for Forgeyard agents, not browsers.")
    found = await run_in_threadpool(_adapter_file, _credential(request), model_id, name)
    if isinstance(found, JSONResponse):
        return found
    return FileResponse(found, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})
