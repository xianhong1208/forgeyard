"""Training replicas on the agent (1.8.1, #41, #577; machines/protocol.py FEATURE_TRAINING).

A desired replica of a training workload carries a `training` block beside its spec (training/dispatch.py
desired_block). Before the trainer starts (after its base model is in the cache), the agent makes the job's
directories under its model cache, `training/<job>/`:

- `in/` (read-only to the trainer): `job.json` as the server wrote it, and each dataset file fetched from the server
  with the machine credential, checked against its SHA-256 (a file already there with the right size and hash is kept);
- `out/` (written by the trainer, which runs as another account: mode 0777 inside a 0711 parent nobody else can list):
  checkpoints, `metrics.jsonl`, the adapter and `result.json`. It stays between attempts, so a job stopped with its
  checkpoint resumes from it when it runs here again.

The trainer gets ${TRAIN_IN} and ${TRAIN_OUT}: /job/in (read-only) and /job/out in a container, the directories
themselves for a process. While it runs, new lines of `metrics.jsonl` go to the server with the replica's status
(at most every REPORT_SECONDS, the newest MAX_TRAINING_METRICS); when it ends, the newest checkpoint's step and
`result.json` too, and after an exit 0 the adapter goes to the server before the replica is reported ended (#578).
`desired.training_jobs` names the jobs whose directories stay; the others are removed.

1.8.2 (#605): new lines of `samples.jsonl` (the sample answers) go the same way, as the status's `samples`, within
the limits of machines/protocol.py (MAX_SAMPLE_LINES, MAX_SAMPLES_STATUS a status; a line over MAX_SAMPLES_LINE is
left out with a log line). A trainer that writes no such file sends none; an older server ignores them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Optional

from forgeyard.agent.relay import RelayRefused
from forgeyard.agent.workloads.records import Record
from forgeyard.machines.protocol import (ADAPTER_FILES, MAX_SAMPLE_LINES, MAX_SAMPLES_LINE, MAX_SAMPLES_STATUS,
                                         MAX_TRAINING_METRICS, TRAIN_FILES, TRAINING_PATH)
from forgeyard.models.fetch import FetchError

log = logging.getLogger("forgeyard.agent")

JOB_RE = re.compile(r"^ftjob-[A-Za-z0-9]{1,40}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
REPORT_SECONDS = 5.0
MAX_JOB_JSON = 64 * 1024
CHUNK = 1024 * 1024
UPLOAD_TRIES = 3
UPLOAD_WAIT = 5.0   # seconds before the second try, twice that before the third


def parse(block) -> Optional[dict]:
    """The `training` block, checked; None when it is not one the agent can use."""
    if not isinstance(block, dict) or not isinstance(block.get("job"), str) or not JOB_RE.match(block["job"]):
        return None
    job_json = block.get("job_json")
    if not isinstance(job_json, dict) or len(json.dumps(job_json)) > MAX_JOB_JSON:
        return None
    files = []
    for f in block.get("files") or []:
        if not (isinstance(f, dict) and f.get("name") in TRAIN_FILES and isinstance(f.get("sha256"), str)
                and SHA_RE.match(f["sha256"]) and isinstance(f.get("size"), int) and f["size"] >= 0
                and isinstance(f.get("path"), str) and f["path"].startswith(TRAINING_PATH + "/")):
            return None
        files.append({k: f[k] for k in ("name", "sha256", "size", "path")})
    if not files or files[0]["name"] != TRAIN_FILES[0]:
        return None
    grace = block.get("stop_grace")
    grace = int(grace) if isinstance(grace, int) and 10 <= grace <= 3600 else None
    return {"job": block["job"], "files": files, "job_json": job_json, "stop_grace": grace}


def checkpoint_step(out: Path) -> Optional[int]:
    """The step of the newest complete checkpoint (one with its trainer_state.json) in out/checkpoints."""
    best = None
    try:
        for d in (out / "checkpoints").iterdir():
            m = re.fullmatch(r"checkpoint-(\d+)", d.name)
            if m and (d / "trainer_state.json").is_file():
                best = max(best or 0, int(m.group(1)))
    except OSError:
        return None
    return best


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


class Training:
    """Mixed into the Supervisor."""

    def _training_init(self) -> None:
        self.train_offsets: dict[str, int] = {}       # metrics.jsonl bytes read, per replica
        self.train_pending: dict[str, list] = {}      # metrics lines not sent yet, per replica
        self.train_final: dict[str, dict] = {}        # checkpoint step and result of an ended replica
        self.train_said: dict[str, float] = {}        # when its progress was last reported
        self.train_last: dict[str, dict] = {}         # its newest metrics line, sent again with the final status
        self.sample_offsets: dict[str, int] = {}      # samples.jsonl bytes read, per replica (#605)
        self.sample_pending: dict[str, list] = {}     # (line, its size) not sent yet, per replica
        self.training_keep: Optional[set[str]] = None

    def training_root(self) -> Optional[Path]:
        return self.models.root / "training" if self.models is not None else None

    def training_dirs(self, rec: Record) -> tuple[Path, Path]:
        base = self.training_root() / rec.training["job"]
        return base / "in", base / "out"

    # ------------------------------------------------------------------ before the start
    def _fetch_file(self, f: dict, dest: Path) -> None:
        """In a thread: the dataset file from the server, checked, then renamed into place."""
        client = getattr(self.models, "relay_client", None)
        if client is None:
            raise OSError("this agent has no connection to the server for the dataset")
        part = dest.with_name(dest.name + ".part")
        h = hashlib.sha256()
        resp = client.open(f["path"])
        try:
            with open(part, "wb") as fh:
                while chunk := resp.read1(CHUNK):
                    h.update(chunk)
                    fh.write(chunk)
        finally:
            resp.close()
        if part.stat().st_size != f["size"] or h.hexdigest() != f["sha256"]:
            part.unlink(missing_ok=True)
            raise OSError(f"{f['name']} from the server does not match its SHA-256")
        os.chmod(part, 0o644)
        os.replace(part, dest)

    def _make_training_dirs(self, rec: Record) -> None:
        """In a thread: training/<job>/in with job.json and the dataset files, and training/<job>/out."""
        root = self.training_root()
        indir, outdir = self.training_dirs(rec)
        for d, mode in ((root, 0o711), (indir.parent, 0o711), (indir, 0o755), (outdir, 0o777)):
            d.mkdir(exist_ok=True)
            os.chmod(d, mode)
        job = indir / "job.json"
        job.write_text(json.dumps(rec.training["job_json"], indent=1), encoding="utf-8")
        os.chmod(job, 0o644)
        for f in rec.training["files"]:
            dest = indir / f["name"]
            if dest.is_file() and dest.stat().st_size == f["size"] and _sha256(dest) == f["sha256"]:
                continue
            self._fetch_file(f, dest)

    async def _prepare_training(self, rec: Record) -> bool:
        """Make the job's directories; False (the replica ended, with the reason) when that fails."""
        if self.models is None:
            await self._ended(rec, None, reason="this agent has no model cache (start it with --model-cache DIR)")
            return False
        rec.reason = "fetching the dataset"
        self._notify(rec)
        try:
            await asyncio.to_thread(self._make_training_dirs, rec)
        except Exception as e:  # noqa: BLE001 - the relay's errors, OSError: shown as the reason
            await self._ended(rec, None, reason=f"could not prepare the training job: {e}"[:300])
            return False
        indir, outdir = self.training_dirs(rec)
        rec.training = {**rec.training, "in_dir": str(indir), "out_dir": str(outdir)}   # for the runtime
        for offsets, name in ((self.train_offsets, "metrics.jsonl"), (self.sample_offsets, "samples.jsonl")):
            try:
                offsets[rec.id] = (outdir / name).stat().st_size   # an earlier attempt's lines were sent then
            except OSError:
                offsets[rec.id] = 0
        self.train_pending.pop(rec.id, None)
        self.sample_pending.pop(rec.id, None)
        self.train_final.pop(rec.id, None)
        rec.reason = "checking the image" if rec.runtime == "container" else None
        return True

    # ------------------------------------------------------------------ while it runs and when it ends
    def _read_metrics(self, rec: Record) -> bool:
        """New lines of metrics.jsonl into the pending list; True when there were any."""
        _, outdir = self.training_dirs(rec)
        path = outdir / "metrics.jsonl"
        offset = self.train_offsets.get(rec.id, 0)
        try:
            with open(path, "rb") as fh:
                fh.seek(offset)
                data = fh.read(4 * 1024 * 1024)
        except OSError:
            return False
        end = data.rfind(b"\n")
        if end < 0:
            return False
        self.train_offsets[rec.id] = offset + end + 1
        lines = []
        for raw in data[:end].splitlines():
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            if isinstance(m, dict):
                lines.append(m)
        if not lines:
            return False
        self.train_last[rec.id] = lines[-1]
        pending = self.train_pending.setdefault(rec.id, [])
        pending.extend(lines)
        del pending[:-MAX_TRAINING_METRICS]
        return True

    def _read_samples(self, rec: Record) -> None:
        """1.8.2 (#605): new lines of samples.jsonl into the pending list (a line over MAX_SAMPLES_LINE is left out)."""
        _, outdir = self.training_dirs(rec)
        offset = self.sample_offsets.get(rec.id, 0)
        try:
            with open(outdir / "samples.jsonl", "rb") as fh:
                fh.seek(offset)
                data = fh.read(4 * 1024 * 1024)
        except OSError:
            return
        end = data.rfind(b"\n")
        if end < 0:
            return
        self.sample_offsets[rec.id] = offset + end + 1
        pending = self.sample_pending.setdefault(rec.id, [])
        for raw in data[:end].splitlines():
            if len(raw) > MAX_SAMPLES_LINE:
                log.warning("Training job %s: a line of samples.jsonl has %d bytes (at most %d); not sent.",
                            rec.training["job"], len(raw), MAX_SAMPLES_LINE)
                continue
            try:
                line = json.loads(raw)
            except ValueError:
                continue
            if isinstance(line, dict):
                pending.append((line, len(raw)))

    def _training_progress(self, rec: Record, now: float) -> None:
        """Each round, for a running training replica: report new metrics (and sample answers, #605) every
        REPORT_SECONDS at most."""
        self._read_samples(rec)
        new = self._read_metrics(rec) or bool(self.sample_pending.get(rec.id))
        if new and now - self.train_said.get(rec.id, 0.0) >= REPORT_SECONDS:
            self.train_said[rec.id] = now
            self._notify(rec)

    def _upload_adapter(self, rec: Record, outdir: Path) -> Optional[str]:
        """1.8.1 (#578): out/adapter's two files to the server, each checked against the SHA-256 the server stored;
        None once both are there, else why not (UPLOAD_TRIES tries a file, for a connection that drops)."""
        client = getattr(self.models, "relay_client", None)
        if client is None:
            return "this agent has no connection to the server to send the adapter to"
        for name in ADAPTER_FILES:
            path = outdir / "adapter" / name
            if not path.is_file():
                return f"the trainer exited 0 without adapter/{name}"
            want, size = _sha256(path), path.stat().st_size
            why = None
            for attempt in range(UPLOAD_TRIES):
                if attempt:
                    time.sleep(UPLOAD_WAIT * attempt)
                try:
                    with open(path, "rb") as fh:
                        got = client.post(f"{TRAINING_PATH}/{rec.id}/adapter/{name}", iter(lambda: fh.read(CHUNK), b""),
                                          size)
                except RelayRefused as e:
                    return f"the server refused the adapter's {name}: {e}"
                except (FetchError, OSError) as e:
                    why = f"could not send the adapter's {name} to the server: {e}"
                    continue
                if got.get("sha256") != want or got.get("size") != size:
                    why = f"the server stored another {name} than the trainer wrote"
                    continue
                why = None
                break
            if why:
                return why
        return None

    def _training_ended(self, rec: Record, succeeded: bool = False) -> Optional[str]:
        """The trainer ended: its last metrics, the newest checkpoint's step and its result; after an exit 0, the
        adapter sent to the server. Why the replica fails after all (the adapter did not reach the server), or None."""
        if self.training_root() is None:
            return None
        self._read_metrics(rec)
        self._read_samples(rec)
        _, outdir = self.training_dirs(rec)
        final: dict = {"checkpoint_step": checkpoint_step(outdir)}
        try:
            result = json.loads((outdir / "result.json").read_text(encoding="utf-8"))
            if isinstance(result, dict):
                final["result"] = result
        except (OSError, ValueError):
            pass
        self.train_final[rec.id] = final
        return self._upload_adapter(rec, outdir) if succeeded else None

    def training_report(self, rec: Record) -> Optional[dict]:
        """The `training` part of the replica's status (and the pending lines are sent with it)."""
        if not rec.training or self.training_root() is None:
            return None
        out = {"metrics": self.train_pending.pop(rec.id, []), **self.train_final.get(rec.id, {})}
        last = self.train_last.get(rec.id)
        if rec.id in self.train_final and last is not None and (not out["metrics"] or out["metrics"][-1] != last):
            out["metrics"].append(last)   # the server stores the last line of a trainer that ended
        if "checkpoint_step" not in out:
            _, outdir = self.training_dirs(rec)
            out["checkpoint_step"] = checkpoint_step(outdir)
        pending = self.sample_pending.get(rec.id) or []
        lines, size = [], 0
        while pending and len(lines) < MAX_SAMPLE_LINES and (not lines or size + pending[0][1] <= MAX_SAMPLES_STATUS):
            line, n = pending.pop(0)
            lines.append(line)
            size += n
        if lines:
            out["samples"] = lines   # 1.8.2 (#605); the rest goes with the next status
        return out

    def training_forget(self, rec_id: str) -> None:
        for d in (self.train_offsets, self.train_pending, self.train_final, self.train_said, self.train_last,
                  self.sample_offsets, self.sample_pending):
            d.pop(rec_id, None)

    def _prune_training(self) -> None:
        """Remove the directories of jobs the server no longer keeps here (and none a replica here still uses)."""
        root = self.training_root()
        if self.training_keep is None or root is None or not root.is_dir():
            return
        used = {r.training["job"] for r in self.records.values() if r.training}
        for d in root.iterdir():
            if d.is_dir() and d.name not in self.training_keep and d.name not in used and JOB_RE.match(d.name):
                log.info("Removing the directory of training job %s (finished, or moved to another machine).", d.name)
                shutil.rmtree(d, ignore_errors=True)
