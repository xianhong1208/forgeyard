"""The adapter a training job made (1.8.1, #41, #578).

After the trainer exits 0, the agent uploads `adapter_config.json` and `adapter_model.safetensors` from the job's
out/adapter (training/agentapi.py) into `data_dir/adapters/<job id>/` (0600 files, 0700 folders), each through a
`.part` file renamed once its body is complete. When the replica's success reaches the dispatcher, `land` checks the
two files as 1.7.2 checks an adapter on Hugging Face (models/adapters.py: the PEFT config vLLM loads, the base
model's repository) plus the weights' safetensors header, and makes a catalog entry of model kind "trained" and task
"adapter" for the job's base: `meta.files` lists the two files with their sizes and SHA-256, `meta.training_job` the
job. A deployment of the base serves it like any adapter; its agent fetches the files from the server
(machines/protocol.py TRAINED_KIND). Removing the catalog entry removes the files.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard.config import get_settings
from forgeyard.db import CatalogModel, TrainingJob, utcnow
from forgeyard.machines.protocol import ADAPTER_FILES, TRAINED_KIND, TRAINING_PATH
from forgeyard.models import adapters as served
from forgeyard.models import safetensors

FOLDER = "adapters"
CHUNK = 1024 * 1024
MAX_CONFIG = 1024 * 1024
FREE_MARGIN = 1024**3     # what an upload leaves free on the server's disk
NAME_MAX = 64
STEM_MAX = 32      # of the suffix in the name


class LandError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def folder(job_id: int) -> Path:
    return get_settings().data_dir / FOLDER / str(int(job_id))


def ensure_folder(job_id: int) -> Path:
    root = get_settings().data_dir / FOLDER
    d = folder(job_id)
    for p in (root, d):
        p.mkdir(exist_ok=True)
        os.chmod(p, 0o700)
    return d


def remove(job_id: int) -> None:
    shutil.rmtree(folder(job_id), ignore_errors=True)


def room_for(length: int) -> bool:
    root = get_settings().data_dir
    return shutil.disk_usage(root).free >= length + FREE_MARGIN


class Upload:
    """One adapter file arriving: written to `<name>.part`, hashed, renamed by `finish`."""

    def __init__(self, job_id: int, name: str, length: int):
        self.dest = ensure_folder(job_id) / name
        self.part = self.dest.with_name(name + ".part")
        self.length = length
        self.size = 0
        self.hash = hashlib.sha256()
        fd = os.open(self.part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        self.fh = os.fdopen(fd, "wb")

    def feed(self, chunk: bytes) -> None:
        self.size += len(chunk)
        self.hash.update(chunk)
        self.fh.write(chunk)

    def finish(self) -> Optional[dict]:
        """{size, sha256} when the body was Content-Length bytes (the file renamed into place), else None."""
        self.fh.close()
        if self.size != self.length:
            self.part.unlink(missing_ok=True)
            return None
        os.replace(self.part, self.dest)
        return {"size": self.size, "sha256": self.hash.hexdigest()}

    def discard(self) -> None:
        if not self.fh.closed:
            self.fh.close()
        self.part.unlink(missing_ok=True)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _weights_ok(path: Path) -> bool:
    """The file starts with a safetensors header (a truncated or other file does not)."""
    try:
        with open(path, "rb") as fh:
            safetensors.parse_header(fh.read(safetensors.header_length(fh.read(8))))
    except (OSError, safetensors.SafetensorsError):
        return False
    return True


def model_name(db: DbSession, job: TrainingJob, base: CatalogModel) -> str:
    """The catalog name: `<base>-<suffix or ft>-<6 characters of the job id>` (the suffix cut to 32 characters, the
    base so that the whole fits in 64), unique."""
    stem = re.sub(r"[^a-z0-9._-]+", "-", (job.suffix or "ft").lower())[:STEM_MAX].strip("._-") or "ft"
    tail = f"-{stem}-{job.public_id[6:12].lower()}"
    head = base.name[:NAME_MAX - len(tail)].rstrip("._-")
    name = f"{head}{tail}"
    n = 2
    while db.scalar(select(CatalogModel.id).where(CatalogModel.name == name)) is not None:
        extra = f"-{n}"
        name = f"{head[:NAME_MAX - len(tail) - len(extra)].rstrip('._-')}{tail}{extra}"
        n += 1
    return name


def land(db: DbSession, job: TrainingJob) -> CatalogModel:
    """The job's adapter as a catalog entry (the caller commits), or LandError."""
    base = db.get(CatalogModel, job.base_model_id)
    if base is None:
        raise LandError("base_not_found", f"The base model {job.base_model} is no longer in the catalog.")
    d = folder(job.id)
    config_path, weights_path = (d / f for f in ADAPTER_FILES)
    if not config_path.is_file() or not weights_path.is_file():
        raise LandError("adapter_missing", "The agent reported success but the adapter did not reach the server.")
    try:
        if config_path.stat().st_size > MAX_CONFIG:
            raise ValueError("too large")
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise LandError("adapter_invalid", "adapter_config.json is not a JSON file.") from None
    try:
        summary = served.summary(config)
    except served.AdapterError as e:
        raise LandError("adapter_invalid", str(e)) from None
    if not _weights_ok(weights_path):
        raise LandError("adapter_invalid", "adapter_model.safetensors is not a safetensors file with tensors.")
    meta = {"adapter": summary, "format": "safetensors", "training_job": job.public_id, "training_job_id": job.id,
            "files": [{"path": p.name, "size": p.stat().st_size, "sha256": _sha256(p)}
                      for p in (config_path, weights_path)]}
    if why := served.base_problem(meta, base):
        raise LandError("adapter_invalid", f"The adapter is not one of {base.name}: {why}.")
    size = sum(f["size"] for f in meta["files"])
    m = CatalogModel(name=model_name(db, job, base), title=None, source=f"{TRAINED_KIND}://{job.public_id}",
                     kind=TRAINED_KIND, ref=None, revision=None, file=None, format="safetensors", task=served.TASK,
                     meta={**meta, "size_bytes": size}, engine_args={}, size_bytes=size, created_by=job.created_by,
                     created_at=utcnow(), base_model_id=base.id)
    db.add(m)
    db.flush()
    job.adapter_model_id = m.id
    return m


def block(m: CatalogModel) -> dict:
    """The model block of a trained adapter (catalog.model_block)."""
    return {"path": f"{TRAINING_PATH}/adapter/{m.id}",
            "files": [{k: f[k] for k in ("path", "size", "sha256")} for f in (m.meta or {}).get("files") or []]}


def file_of(m: CatalogModel, name: str) -> Optional[Path]:
    """Where one of a trained adapter's files is on the server, or None."""
    job_id = job_of_model(m)
    return folder(job_id) / name if job_id is not None and name in ADAPTER_FILES else None


def job_of_model(m: CatalogModel) -> Optional[int]:
    """The training job whose folder holds a trained adapter's files (None for any other catalog model)."""
    return (m.meta or {}).get("training_job_id")
