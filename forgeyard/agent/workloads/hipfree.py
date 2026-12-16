"""1.7 (#427): free memory on AMD cards as HIP counts it, asked just before a ROCm replica starts.

On a busy MI210 host, HIP inside a container (`hipMemGetInfo`, what vLLM checks before it loads) reported 5.3 to
5.5 GiB less free memory per card than amd-smi, sysfs `mem_info_vram_used` and KFD's `used_memory`, which agree with
each other and are what the agent reports to the server. The server placed replicas on cards that looked free enough,
and vLLM then refused to start. Whatever the gap comes from, HIP's number is the one the engine uses: so before a
container replica that reserves memory on AMD cards through ROCm starts, the agent runs a short-lived container from
the replica's image, with the same devices and groups the replica gets (and no network), and asks HIP. A card with
less free memory than the replica reserves ends the start with that reason, and the usual backoff follows.

The probe is a few lines of Python that load libamdhip64 with ctypes: no torch needed. The ROCm images Forgeyard ships
have both (vLLM's ROCm image: Python and HIP from the ROCm SDK wheels; llama.cpp's ROCm image: Ubuntu's python3 and
/opt/rocm). When the probe cannot answer (no python3, no HIP library, no answer in time, a card it did not see), the
replica starts as before, on the server's check alone, and the agent logs why at WARNING.

Not probed: Vulkan engines (`"kfd": false`: HIP cannot see the card without /dev/kfd), replicas that reserve no
memory, NVIDIA cards, and process replicas (no image to ask in; they keep the server's check).
"""

from __future__ import annotations

import subprocess
from typing import Callable, Optional

from forgeyard.agent.workloads import plan

# timing: starting a container from a local image and initialising HIP on a few cards takes seconds; a minute leaves
# room for a loaded host without holding a start up for long when the engine hangs.
PROBE_TIMEOUT = 60.0
GIB = 1024**3

# Prints "card <PCI bus id> <free bytes> <total bytes>" per device HIP sees, or one "error ..." line and exits non-zero.
PROBE_SCRIPT = r"""
import ctypes, glob, os
dirs = os.environ.get("LD_LIBRARY_PATH", "").split(":") + [os.environ.get("ROCM_PATH", "/opt/rocm") + "/lib", "/opt/rocm/lib"]
names = ["libamdhip64.so"] + [p for d in dirs if d for p in sorted(glob.glob(os.path.join(d, "libamdhip64.so*")))]
hip = None
for n in names:
    try:
        hip = ctypes.CDLL(n)
        break
    except OSError:
        pass
if hip is None:
    print("error no libamdhip64 in the image")
    raise SystemExit(3)
count = ctypes.c_int()
rc = hip.hipGetDeviceCount(ctypes.byref(count))
if rc:
    print(f"error hipGetDeviceCount returned {rc}")
    raise SystemExit(4)
for i in range(count.value):
    free, total, bus = ctypes.c_size_t(), ctypes.c_size_t(), ctypes.create_string_buffer(64)
    rc = hip.hipSetDevice(i) or hip.hipMemGetInfo(ctypes.byref(free), ctypes.byref(total)) \
        or hip.hipDeviceGetPCIBusId(bus, 64, i)
    if rc:
        print(f"error device {i}: HIP returned {rc}")
        raise SystemExit(5)
    print("card", bus.value.decode(), free.value, total.value)
"""


class ProbeFailed(Exception):
    """The probe gave no usable answer; the message says why (one line)."""


def wanted(gpus: list[dict], vram: Optional[int]) -> bool:
    """Whether a container replica with these cards is probed: it reserves memory on AMD cards it reaches through
    ROCm (/dev/kfd)."""
    return bool(vram) and any(g.get("vendor") == "amd" for g in gpus) and plan.needs_kfd(gpus)


def argv(engine: str, *, name: str, image: str, devices: list[str], gids: list[int]) -> list[str]:
    """`run --rm` of the replica's image with only the replica's AMD devices and groups, no network, never a pull."""
    out = [engine, "run", "--rm", "--name", name, "--pull=never", "--network", "none",
           "--security-opt", "no-new-privileges"]
    for dev in devices:
        out += ["--device", dev]
    for gid in gids:
        out += ["--group-add", str(gid)]
    return out + ["--entrypoint=python3", image, "-c", PROBE_SCRIPT]


def _bdf(value: Optional[str]) -> Optional[str]:
    return value.strip().lower() if value else None


def parse(stdout: str, cards: list[dict]) -> dict[str, int]:
    """{card key: free bytes} for the AMD cards given, from the probe's lines. A card HIP did not report raises
    ProbeFailed. Cards are matched by PCI bus id; without one (an older server), by order when the counts match."""
    seen: list[tuple[Optional[str], int]] = []
    for line in (stdout or "").splitlines():
        parts = line.split()
        if line.startswith("error"):
            raise ProbeFailed(line[:200])
        if len(parts) == 4 and parts[0] == "card" and parts[2].isdigit():
            seen.append((_bdf(parts[1]), int(parts[2])))
    amd = [g for g in cards if g.get("vendor") == "amd"]
    out: dict[str, int] = {}
    by_bus = {bus: free for bus, free in seen}
    for i, g in enumerate(amd):
        bus = _bdf(g.get("pci_bus_id"))
        if bus is not None and bus in by_bus:
            out[g["key"]] = by_bus[bus]
        elif bus is None and len(seen) == len(amd):
            out[g["key"]] = seen[i][1]
        else:
            raise ProbeFailed(f"HIP did not report GPU #{g.get('index')} ({bus or 'no PCI address'}); "
                              f"it saw {len(seen)} device(s)")
    return out


def shortfall(free: dict[str, int], cards: list[dict], vram: int) -> Optional[str]:
    """Why the replica does not fit, as HIP counts it, or None."""
    for g in cards:
        have = free.get(g.get("key"))
        if have is not None and have < vram:
            return (f"GPU #{g.get('index')} has {have / GIB:.1f} GiB free as HIP counts it, the replica needs "
                    f"{vram / GIB:.1f} GiB ({(vram - have) / GIB:.1f} GiB short): other work holds memory on it, "
                    "some of which the machine's reported numbers do not show")
    return None


def probe(run: Callable[..., subprocess.CompletedProcess], engine: str, *, name: str, image: str,
          devices: list[str], gids: list[int], cards: list[dict]) -> dict[str, int]:
    """Run the probe; {card key: free bytes}, or ProbeFailed."""
    try:
        r = run(argv(engine, name=name, image=image, devices=devices, gids=gids), timeout=PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        try:
            run([engine, "rm", "-f", name], timeout=30.0)
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise ProbeFailed(f"no answer within {PROBE_TIMEOUT:g} s") from None
    except OSError as e:
        raise ProbeFailed(f"it did not start: {e.strerror or e}") from None
    try:
        return parse(r.stdout, cards)
    except ProbeFailed:
        if r.returncode != 0 and not any(line.startswith("error") for line in (r.stdout or "").splitlines()):
            raise ProbeFailed(f"exit {r.returncode}: {(r.stderr or r.stdout or '').strip()[-200:]}") from None
        raise
