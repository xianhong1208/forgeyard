"""What an agent fetches for a training replica (1.8.1, #41, #577): the job's dataset files, at
`TRAINING_PATH/<replica id>/<train.jsonl | valid.jsonl>`, with its machine credential (a bearer token, as on the relay).
Only a replica placed on that machine, still wanted, of a training workload; only the job's own files. The agent
checks each file against the SHA-256 its desired state names (training/dispatch.py desired_block)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from forgeyard.config import get_settings
from forgeyard.db import Dataset, Replica, Workload, new_session
from forgeyard.machines import store
from forgeyard.machines.protocol import TRAIN_FILES, TRAINING_PATH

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
