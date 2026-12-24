"""NVIDIA cards through NVML (the `nvidia-ml-py` package, imported as `pynvml`).

NVML is the read-only management library behind nvidia-smi: nvmlInit() does not create a
CUDA context and nothing here allocates GPU memory, so it is safe on cards busy with other
work. API reference: https://docs.nvidia.com/deploy/nvml-api/

Fields used (all from nvidia-ml-py, confirmed against a real 8 x A100 80GB PCIe host with
driver 580.178.04):
  nvmlSystemGetDriverVersion()              -> "580.178.04" (str; bytes in old pynvml)
  nvmlSystemGetCudaDriverVersion_v2()       -> 13000  (major*1000 + minor*10 = CUDA 13.0)
  nvmlDeviceGetName(h)                      -> "NVIDIA A100 80GB PCIe"
  nvmlDeviceGetUUID(h)                      -> "GPU-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
  nvmlDeviceGetCudaComputeCapability(h)     -> (8, 0), reported as arch "8.0"
  nvmlDeviceGetMemoryInfo(h[, nvmlMemory_v2]) -> .total / .free / .used (bytes); v2 adds .reserved
  nvmlDeviceGetUtilizationRates(h).gpu      -> percent
  nvmlDeviceGetTemperature(h, NVML_TEMPERATURE_GPU) -> degrees C
  nvmlDeviceGetPciInfo(h).busId             -> "00000000:17:00.0"

Health (1.6.9, #191), read with each heartbeat:
  nvmlDeviceGetTotalEccErrors(h, NVML_MEMORY_ERROR_TYPE_UNCORRECTED, NVML_VOLATILE_ECC)
                                            -> uncorrectable ECC errors since the driver loaded (NOT_SUPPORTED
                                               on cards without ECC or with ECC off: left out)
  nvmlDeviceGetRemappedRows(h)              -> (corrected rows, uncorrected rows, isPending, failureOccurred):
                                               A100 and later; a pending remap needs a GPU reset, a failure a
                                               replacement card
  nvmlEventSetCreate(), nvmlDeviceRegisterEvents(h, nvmlEventTypeXidCriticalError, set),
  nvmlEventSetWait_v2(set, 0)               -> the Xid errors the driver raised since the last read, without
                                               waiting (NVML_ERROR_TIMEOUT when there is none). The agent sends
                                               the numbers; the server decides which need a person.

Each replica's own memory (1.7.2, #283), read with each heartbeat by agent/gpu_memory.py:
  nvmlDeviceGetComputeRunningProcesses_v3(h) (else _v2, else the unversioned call)
                                            -> [{pid, usedGpuMemory, ...}]: the processes with a CUDA context on
                                               the card, by their pid; only those in the caller's process namespace
                                               (an agent in a container without --pid=host gets none); usedGpuMemory
                                               None when the driver does not say (no permission, MIG, vGPU)
"""

from __future__ import annotations

import importlib
from typing import Any, Optional

from forgeyard.agent.inventory.base import Result, error_text, integer, text

INSTALL_HINT = "nvidia-ml-py is not installed (uv sync --extra nvidia)"


class NvidiaCollector:
    name = "nvidia"

    def __init__(self, nvml: Any = None):
        self._nvml = nvml  # tests pass a fake module
        self._started = False
        self._handles: dict[str, Any] = {}
        self._events: Any = None             # the NVML event set for Xid errors, when the driver offers one
        self._by_uuid: dict[str, str] = {}   # card UUID -> key, to name the card an event came from

    def _start(self) -> tuple[Any, Optional[str]]:
        try:
            nv = self._nvml or importlib.import_module("pynvml")
        except ImportError:
            return None, INSTALL_HINT
        if not self._started:
            try:
                nv.nvmlInit()
            except Exception as e:  # NVMLError_LibraryNotFound, _DriverNotLoaded, ...
                return None, f"NVML did not start (no NVIDIA driver?): {error_text(e)}"
            self._started = True
        return nv, None

    @staticmethod
    def _call(fn, *args, default=None):
        try:
            return fn(*args)
        except Exception:
            return default

    def _memory(self, nv, handle) -> dict:
        info = None
        v2 = getattr(nv, "nvmlMemory_v2", None)
        if v2 is not None:
            try:
                info = nv.nvmlDeviceGetMemoryInfo(handle, version=v2)
            except Exception:
                info = None
        if info is None:
            info = self._call(nv.nvmlDeviceGetMemoryInfo, handle)
        if info is None:  # e.g. NOT_SUPPORTED on some unified-memory systems
            return {"vram_total": None, "vram_free": None, "vram_used": None, "reserved": None}
        total, free = integer(getattr(info, "total", None)), integer(getattr(info, "free", None))
        used = integer(getattr(info, "used", None))
        if used is None and total is not None and free is not None:
            used = total - free
        return {"vram_total": total, "vram_free": free, "vram_used": used,
                "reserved": integer(getattr(info, "reserved", None))}

    def _live(self, nv, handle) -> dict:
        util = self._call(nv.nvmlDeviceGetUtilizationRates, handle)
        temp_sensor = getattr(nv, "NVML_TEMPERATURE_GPU", 0)
        return {
            "utilization": integer(getattr(util, "gpu", None)) if util is not None else None,
            "temperature": integer(self._call(nv.nvmlDeviceGetTemperature, handle, temp_sensor)),
        }

    def inventory(self, raw: bool = False) -> Result:
        nv, problem = self._start()
        if nv is None:
            return Result(ok=False, source="nvml", reason=problem)
        try:
            count = nv.nvmlDeviceGetCount()
        except Exception as e:
            return Result(ok=False, source="nvml", reason=f"NVML could not count GPUs: {error_text(e)}")
        driver = text(self._call(nv.nvmlSystemGetDriverVersion))
        get_cuda = getattr(nv, "nvmlSystemGetCudaDriverVersion_v2", None) or getattr(nv, "nvmlSystemGetCudaDriverVersion", None)
        cuda_raw = self._call(get_cuda) if get_cuda else None
        cuda = f"{cuda_raw // 1000}.{(cuda_raw % 1000) // 10}" if isinstance(cuda_raw, int) and cuda_raw > 0 else None
        cards, skipped, raw_cards = [], [], []
        self._handles = {}
        self._by_uuid = {}
        for i in range(count):
            try:
                h = nv.nvmlDeviceGetHandleByIndex(i)
            except Exception as e:
                skipped.append(f"GPU {i}: {error_text(e)}")
                continue
            uuid = text(self._call(nv.nvmlDeviceGetUUID, h))
            cc = self._call(nv.nvmlDeviceGetCudaComputeCapability, h)
            arch = f"{cc[0]}.{cc[1]}" if cc and len(cc) == 2 else None
            mem = self._memory(nv, h)
            key = f"nvidia:{uuid or i}"
            self._handles[key] = h
            if uuid:
                self._by_uuid[uuid] = key
            detail = {"sm": f"sm_{cc[0]}{cc[1]}" if arch else None, "cuda": cuda,
                      "pci_bus_id": text(getattr(self._call(nv.nvmlDeviceGetPciInfo, h), "busId", None)),
                      "vram_reserved": mem["reserved"]}
            card = {
                "key": key, "vendor": "nvidia", "index": i,
                "model": text(self._call(nv.nvmlDeviceGetName, h)) or "NVIDIA GPU", "arch": arch, "uuid": uuid,
                "vram_total": mem["vram_total"], "vram_free": mem["vram_free"], "vram_used": mem["vram_used"],
                "unified_memory": False, "driver": driver, **self._live(nv, h),
                "detail": {k: v for k, v in detail.items() if v is not None},
            }
            cards.append(card)
            if raw:
                raw_cards.append({"index": i, "uuid": uuid, "compute_capability": list(cc) if cc else None, **mem})
        self._watch_xid(nv)
        reason = "; ".join(skipped) if skipped else (None if cards else "NVML found no GPUs")
        return Result(accelerators=cards, ok=bool(cards), source="nvml", reason=reason,
                      raw={"driver": driver, "cuda_driver": cuda_raw, "count": count, "devices": raw_cards} if raw else None)

    def _watch_xid(self, nv) -> None:
        """(Re)register every card for Xid events. Without the event API (an old driver, a vGPU) there is no Xid
        report; ECC counts still come."""
        if self._events is not None:
            self._call(nv.nvmlEventSetFree, self._events)
            self._events = None
        kind = getattr(nv, "nvmlEventTypeXidCriticalError", None)
        if kind is None or not self._handles:
            return
        events = self._call(nv.nvmlEventSetCreate)
        if events is None:
            return
        watched = 0
        for h in self._handles.values():
            try:
                nv.nvmlDeviceRegisterEvents(h, kind, events)
                watched += 1
            except Exception:
                pass   # NOT_SUPPORTED on this card: no Xid report for it
        if watched:
            self._events = events
        else:
            self._call(nv.nvmlEventSetFree, events)

    def _xids(self, nv) -> dict[str, list[int]]:
        """The Xid errors raised since the last call, by card key (a few per heartbeat at most)."""
        out: dict[str, list[int]] = {}
        if self._events is None:
            return out
        for _ in range(64):
            try:
                ev = nv.nvmlEventSetWait_v2(self._events, 0)
            except Exception:
                break   # NVML_ERROR_TIMEOUT: nothing more
            xid = integer(getattr(ev, "eventData", None))
            uuid = text(self._call(nv.nvmlDeviceGetUUID, getattr(ev, "device", None)))
            key = self._by_uuid.get(uuid or "")
            if key and xid is not None and xid > 0:
                out.setdefault(key, []).append(xid)
        return out

    def _health(self, nv, handle) -> dict:
        out: dict = {}
        unc = getattr(nv, "NVML_MEMORY_ERROR_TYPE_UNCORRECTED", 1)
        vol = getattr(nv, "NVML_VOLATILE_ECC", 0)
        ecc = integer(self._call(nv.nvmlDeviceGetTotalEccErrors, handle, unc, vol))
        if ecc is not None and ecc >= 0:
            out["ecc_uncorrected"] = ecc
        rows = self._call(getattr(nv, "nvmlDeviceGetRemappedRows", lambda h: None), handle)
        if isinstance(rows, (tuple, list)) and len(rows) >= 4:
            out["rows_pending"] = bool(rows[2])
            out["rows_failed"] = bool(rows[3])
        return out

    def metrics(self) -> list[dict]:
        if not self._handles:
            return []
        nv = self._nvml or importlib.import_module("pynvml")
        xids = self._xids(nv)
        out = []
        for key, h in self._handles.items():
            mem = self._memory(nv, h)
            m = {"key": key, "vram_free": mem["vram_free"], "vram_used": mem["vram_used"], **self._live(nv, h),
                 **self._health(nv, h)}
            if xids.get(key):
                m["xid"] = xids[key][:32]
            out.append(m)
        return out

    def processes(self) -> tuple[dict[str, list[tuple[int, Optional[int]]]], dict[str, str]]:
        """1.7.2 (#283): the compute processes on each card, by card key: (pid, bytes it holds there, None when the
        driver does not say); and, by card key, why a card's list could not be read."""
        if not self._handles:
            return {}, {}
        nv = self._nvml or importlib.import_module("pynvml")
        calls = [getattr(nv, n) for n in ("nvmlDeviceGetComputeRunningProcesses_v3",
                                          "nvmlDeviceGetComputeRunningProcesses_v2",
                                          "nvmlDeviceGetComputeRunningProcesses") if hasattr(nv, n)]
        out: dict[str, list[tuple[int, Optional[int]]]] = {}
        errors: dict[str, str] = {}
        for key, h in self._handles.items():
            listed, problem = None, "NVML does not list processes"
            for call in calls:   # an older driver lacks the newer versions: FunctionNotFound
                try:
                    listed = call(h)
                    break
                except Exception as e:
                    problem = error_text(e)
            if listed is None:
                errors[key] = problem
                continue
            procs = []
            for p in listed:
                pid = integer(getattr(p, "pid", None))
                used = integer(getattr(p, "usedGpuMemory", None))
                if pid is None or pid <= 0:
                    continue
                procs.append((pid, used if used is not None and 0 <= used < 2**62 else None))
            out[key] = procs
        return out, errors

    def close(self) -> None:
        if self._started:
            nv = self._nvml or importlib.import_module("pynvml")
            if self._events is not None:
                self._call(nv.nvmlEventSetFree, self._events)
                self._events = None
            self._call(nv.nvmlShutdown)
            self._started = False
