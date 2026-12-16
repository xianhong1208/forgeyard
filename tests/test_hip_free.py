"""1.7 (#427): before a ROCm container replica that reserves memory starts, the agent asks HIP, in a short-lived
container from the replica's image with only the replica's cards, how much is free, and does not start it on a card
that has less than it reserves."""

import asyncio
import logging
import os
import shutil
import subprocess
import sys

import pytest

import forgeyard.agent.workloads.container as ctr_mod
from forgeyard.agent.workloads import hipfree
from forgeyard.agent.workloads.container import ContainerRuntime
from forgeyard.agent.workloads.records import RecordStore
from forgeyard.agent.workloads.supervisor import Supervisor
from tests.workload_helpers import FakeDocker, container, converge, desired, gpus_of, replica

GIB = 1024**3
A100 = gpus_of("nvidia-a100x8")
GIDS = {"/dev/kfd": 991, "/dev/dri/renderD129": 992, "/dev/dri/renderD130": 993}


def card(index, minor, bus):
    return {"key": f"amd:{index}", "vendor": "amd", "index": index, "uuid": None, "rocr_uuid": f"GPU-{index:016x}",
            "render_minor": minor, "pci_bus_id": bus}


CARD1 = card(1, 129, "0000:83:00.0")
CARD2 = card(2, 130, "0000:c3:00.0")


def hip_lines(*cards):
    """What the probe prints: (PCI bus id, free bytes) per device HIP sees."""
    return "".join(f"card {bus} {free} {64 * GIB}\n" for bus, free in cards)


@pytest.fixture
def devs(monkeypatch):
    """The device nodes exist, owned by these groups (as on a ROCm host)."""
    real_exists, real_stat = os.path.exists, os.stat

    class St:
        def __init__(self, gid):
            self.st_gid = gid

    monkeypatch.setattr(ctr_mod.os.path, "exists", lambda p: p in GIDS or real_exists(p))
    monkeypatch.setattr(ctr_mod.os, "stat", lambda p, *a, **k: St(GIDS[p]) if p in GIDS else real_stat(p, *a, **k))


def start(tmp_path, fake, gpus, *, vram="12Gi", until=lambda r: r.state != "starting", rid="r-amd-00000001"):
    rt = ContainerRuntime(RecordStore(tmp_path / "state"), agent_id="agent-1", engine=str(fake.path))
    gpu_res = {"count": len(gpus)} if vram is None else {"count": len(gpus), "vram": vram, "share": "vram"}
    spec = container(image="vllm/vllm-openai-rocm:v1", resources={"gpus": gpu_res})

    async def scenario():
        sup = Supervisor(tmp_path / rid, {"container": rt}, tick=0.05, bind_address="127.0.0.1")
        sup.set_desired(desired(replica(rid, spec, gpus=gpus)))
        await converge(sup, lambda s: until(s.records[rid]))
        return sup.records[rid]
    return asyncio.run(scenario())


def opts(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


def replica_runs(fake):
    return [r for r in fake.runs() if "--rm" not in r]


def test_fy_art_031_short_card_is_not_started(tmp_path, devs):
    """FY-ART-031: HIP reports less free memory than the replica reserves on its card: the engine is not started,
    and the reason names the card and the numbers. The probe got exactly the replica's devices and groups, from the
    replica's image, never pulling and without network. The replica's env file is not left behind."""
    fake = FakeDocker(tmp_path / "bin")
    fake.hip_probe(hip_lines(("0000:83:00.0", int(6.6 * GIB))))
    rec = start(tmp_path, fake, [CARD1], until=lambda r: r.state == "backoff")
    assert replica_runs(fake) == []
    assert not (tmp_path / "state" / "logs" / rec.id / "env").exists()  # the env file (it can hold a key) is not left
    assert rec.reason.startswith("GPU #1 has 6.6 GiB free as HIP counts it, the replica needs 12.0 GiB (5.4 GiB short)")
    [probe] = fake.hip_probes()
    assert opts(probe, "--device") == ["/dev/kfd", "/dev/dri/renderD129"]
    assert opts(probe, "--group-add") == ["991", "992"]
    assert "--pull=never" in probe and opts(probe, "--network") == ["none"]
    assert probe[probe.index("--entrypoint=python3") + 1] == "vllm/vllm-openai-rocm:v1"


def test_fy_art_032_enough_free_starts_with_the_same_devices(tmp_path, devs):
    """FY-ART-032: enough free memory on every card as HIP counts it: the replica starts, with the devices and groups
    the probe had. Cards are matched by PCI address, whatever order HIP lists them in."""
    fake = FakeDocker(tmp_path / "bin")
    fake.hip_probe(hip_lines(("0000:c3:00.0", 30 * GIB), ("0000:83:00.0", 20 * GIB)))
    rec = start(tmp_path, fake, [CARD1, CARD2], until=lambda r: r.state == "running")
    [run] = replica_runs(fake)
    [probe] = fake.hip_probes()
    assert rec.state == "running"
    assert opts(run, "--device") == opts(probe, "--device") == ["/dev/kfd", "/dev/dri/renderD129", "/dev/dri/renderD130"]
    assert opts(run, "--group-add") == opts(probe, "--group-add") == ["991", "992", "993"]


def test_fy_art_033_one_short_card_of_two_is_named(tmp_path, devs):
    """FY-ART-033: with two cards, the one that is short is the one named (matched by PCI address, not by order)."""
    fake = FakeDocker(tmp_path / "bin")
    fake.hip_probe(hip_lines(("0000:c3:00.0", 4 * GIB), ("0000:83:00.0", 40 * GIB)))
    rec = start(tmp_path, fake, [CARD1, CARD2], until=lambda r: r.state == "backoff")
    assert replica_runs(fake) == [] and rec.reason.startswith("GPU #2 has 4.0 GiB free")


@pytest.mark.parametrize("answer", [
    {},                                                                      # no python3 in the image (exit 127)
    {"stdout": "error no libamdhip64 in the image\n", "code": 3},            # python3 but no HIP
    {"stdout": hip_lines(("0000:c3:00.0", 40 * GIB))},                        # HIP did not see the replica's card
    {"stdout": "error hipGetDeviceCount returned 100\n", "code": 4},
])
def test_fy_art_034_no_answer_starts_on_the_servers_check_and_says_why(tmp_path, devs, caplog, answer):
    """FY-ART-034: the probe gives no usable answer: the replica starts as before (the server's check alone), and
    the agent logs why at WARNING."""
    fake = FakeDocker(tmp_path / "bin")
    if answer:
        fake.hip_probe(**answer)
    with caplog.at_level(logging.WARNING, logger="forgeyard.agent"):
        rec = start(tmp_path, fake, [CARD1], until=lambda r: r.state == "running")
    assert len(replica_runs(fake)) == 1 and rec.state == "running"
    assert any("could not ask HIP" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)


def test_fy_art_035_a_probe_that_hangs_is_removed_and_the_start_goes_on(tmp_path, devs, caplog, monkeypatch):
    """FY-ART-035: a probe that does not answer in time is removed (by name) and the replica starts, with a
    WARNING."""
    # timing: a probe that would take 60 s against a 1 s limit; the fake answers instantly otherwise.
    monkeypatch.setattr(hipfree, "PROBE_TIMEOUT", 1.0)
    fake = FakeDocker(tmp_path / "bin")
    fake.hip_probe(hip_lines(("0000:83:00.0", 40 * GIB)), sleep=60)
    with caplog.at_level(logging.WARNING, logger="forgeyard.agent"):
        rec = start(tmp_path, fake, [CARD1], until=lambda r: r.state == "running")
    [probe] = fake.hip_probes()
    name = probe[probe.index("--name") + 1]
    assert ["rm", "-f", name] in fake.calls() and rec.state == "running"
    assert any("no answer within 1 s" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("gpus,vram", [
    ([dict(CARD1, kfd=False)], "12Gi"),   # a Vulkan engine: HIP cannot see the card without /dev/kfd
    ([CARD1], None),                      # reserves no memory: nothing to check
    ([A100[0]], "12Gi"),                  # NVIDIA: unchanged
])
def test_fy_art_036_not_probed(tmp_path, devs, gpus, vram):
    """FY-ART-036: Vulkan engines, replicas that reserve no memory and NVIDIA cards start without a probe."""
    fake = FakeDocker(tmp_path / "bin")
    fake.hip_probe(hip_lines(("0000:83:00.0", 1 * GIB)))  # would refuse, if asked
    rec = start(tmp_path, fake, gpus, vram=vram, until=lambda r: r.state == "running")
    assert fake.hip_probes() == [] and len(replica_runs(fake)) == 1 and rec.state == "running"


def test_fy_art_037_cards_without_a_pci_address_match_by_order():
    """FY-ART-037: from a server that sent no PCI addresses, cards match HIP's devices by order when the counts
    agree, and the probe counts as no answer when they do not."""
    a, b = dict(CARD1, pci_bus_id=None), dict(CARD2, pci_bus_id=None)
    out = hip_lines(("0000:83:00.0", 5 * GIB), ("0000:c3:00.0", 7 * GIB))
    assert hipfree.parse(out, [a, b]) == {"amd:1": 5 * GIB, "amd:2": 7 * GIB}
    with pytest.raises(hipfree.ProbeFailed):
        hipfree.parse(hip_lines(("0000:83:00.0", 5 * GIB)), [a, b])


# A stand-in for libamdhip64 with HIP's signatures: two devices, listed in the order a host may give them.
FAKE_HIP = r"""
#include <stddef.h>
#include <stdio.h>
static int cur = 0;
static const size_t FREE[2] = {6000000000UL, 17000000000UL};
int hipGetDeviceCount(int *n) { *n = 2; return 0; }
int hipSetDevice(int d) { if (d < 0 || d > 1) return 101; cur = d; return 0; }
int hipMemGetInfo(size_t *f, size_t *t) { *f = FREE[cur]; *t = 68702699520UL; return 0; }
int hipDeviceGetPCIBusId(char *buf, int len, int d) { snprintf(buf, len, "0000:%02x:00.0", d ? 0x83 : 0xc3); return 0; }
"""


@pytest.mark.skipif(shutil.which("cc") is None, reason="needs a C compiler to build a stand-in libamdhip64")
def test_fy_art_038_the_probe_script_reads_hip_through_ctypes(tmp_path):
    """FY-ART-038: the probe's own script, run by a real Python against a library with HIP's C interface found
    through LD_LIBRARY_PATH (as in vLLM's ROCm image) under a versioned name, prints what `parse` reads: each card's
    free memory, matched by PCI address."""
    lib = tmp_path / "lib"
    lib.mkdir()
    (tmp_path / "hip.c").write_text(FAKE_HIP)
    subprocess.run(["cc", "-shared", "-fPIC", "-o", str(lib / "libamdhip64.so.7"), str(tmp_path / "hip.c")], check=True)
    env = {"PATH": os.environ.get("PATH", ""), "LD_LIBRARY_PATH": str(lib), "ROCM_PATH": str(tmp_path / "none")}
    done = subprocess.run([sys.executable, "-I", "-c", hipfree.PROBE_SCRIPT], capture_output=True, text=True,
                          env=env, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    cards = [card(1, 129, "0000:83:00.0"), card(2, 130, "0000:C3:00.0")]
    assert hipfree.parse(done.stdout, cards) == {"amd:1": 17000000000, "amd:2": 6000000000}
    no_lib = subprocess.run([sys.executable, "-I", "-c", hipfree.PROBE_SCRIPT], capture_output=True, text=True,
                            env={**env, "LD_LIBRARY_PATH": str(tmp_path / "none")}, timeout=60)
    assert no_lib.returncode == 3 and no_lib.stdout.startswith("error no libamdhip64")
