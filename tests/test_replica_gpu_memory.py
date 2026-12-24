"""Each replica's own GPU memory (1.7.2, #283; FY-GMEM-*): the agent reads what the replica's own processes hold
through NVML per process and sends it with every heartbeat; the server keeps the last reading and the API shows it
per replica, or why it was not measured. Never the card's used memory, never 0."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from forgeyard.agent.gpu_memory import INIT_PID_NS, ReplicaMemory, host_pid_namespace
from forgeyard.agent.inventory import Inventory
from forgeyard.agent.inventory.nvidia import NvidiaCollector
from forgeyard.agent.workloads import process as proclib
from forgeyard.agent.workloads.container import ContainerRuntime
from forgeyard.agent.workloads.records import Record, RecordStore
from forgeyard.machines.messages import HeartbeatIn
from tests.fakes import FakeNvml, load
from tests.machines_helpers import connect, hello, joined
from tests.waits import wait_until
from tests.workload_helpers import PROCESS_OK, create_workload, task
from tests.test_workload_stream import online, recv_type, status

GIB = 1024**3


def nvml(processes: dict[int, list], **per_card) -> Inventory:
    """An inventory whose NVIDIA cards (the 8 x A100 recording) run these processes: {card index: [[pid, bytes]]}."""
    data = load("nvml_a100x8.json")
    for i, procs in processes.items():
        data["devices"][i]["processes"] = procs
    for i, extra in per_card.items():
        data["devices"][int(i.lstrip("c"))].update(extra)
    collector = NvidiaCollector(nvml=FakeNvml(data))
    inv = Inventory([collector])
    inv.full()
    return inv


def key(inv: Inventory, index: int) -> str:
    return next(a["key"] for a in inv.full()["accelerators"] if a["index"] == index)


class Pids:
    """A runtime whose replicas have these processes."""

    def __init__(self, by_replica: dict[str, set[int]]):
        self.by_replica = by_replica

    def pids(self, rec):
        got = self.by_replica[rec.id]
        if isinstance(got, Exception):
            raise got
        return got


def rec(rid: str, gpus: list[str], *, state="healthy", runtime="container", vendor="nvidia", **over) -> Record:
    r = Record(id=rid, generation=1, workload="w", ordinal=0, kind="service", runtime=runtime, spec={},
               gpus=[{"key": k, "vendor": vendor} for k in gpus], state=state, started_at=1000.0)
    for k, v in over.items():
        setattr(r, k, v)
    return r


def sup(records: list[Record], runtime) -> SimpleNamespace:
    return SimpleNamespace(records={r.id: r for r in records}, runtimes={"container": runtime, "process": runtime})


def read(meter: ReplicaMemory, s) -> dict:
    return {x["id"]: x for x in meter.read(meter.targets(s))}


# ------------------------------------------------------------------ NVML
def test_fy_gmem_001_nvml_lists_each_cards_processes():
    """FY-GMEM-001: the compute processes of each card with what each holds; the v3 call first and the older one on a
    driver without it; a process whose memory the driver does not give is None (never 0); a card that refuses the
    list is named with why, the others still come."""
    inv = nvml({0: [[101, 5 * GIB], [202, None]], 1: [[303, GIB]]},
               c1={"old_driver": True}, c2={"procs_error": "Insufficient Permissions"})
    procs, errors, problem = inv.gpu_processes()
    assert problem is None
    assert procs[key(inv, 0)] == [(101, 5 * GIB), (202, None)]
    assert procs[key(inv, 1)] == [(303, GIB)]          # through the unversioned call
    assert procs[key(inv, 3)] == []
    assert errors == {key(inv, 2): "Insufficient Permissions"} and key(inv, 2) not in procs
    none = Inventory([])
    assert none.gpu_processes()[0] is None and "NVML is not available" in none.gpu_processes()[2]


# ------------------------------------------------------------------ the agent's reading
def test_fy_gmem_002_each_replica_counts_only_its_own_processes():
    """FY-GMEM-002: two replicas sharing a card and a stranger on it: each replica gets the sum of its own processes
    only; a replica on two cards gets the sum and each card's part."""
    inv = nvml({0: [[10, 3 * GIB], [11, 1 * GIB], [20, 2 * GIB], [99, 40 * GIB]], 1: [[30, 4 * GIB]], 2: [[31, 5 * GIB]]})
    k0, k1, k2 = key(inv, 0), key(inv, 1), key(inv, 2)
    s = sup([rec("a", [k0]), rec("b", [k0]), rec("c", [k1, k2])],
            Pids({"a": {10, 11, 12}, "b": {20}, "c": {30, 31}}))
    got = read(ReplicaMemory(inv, host_pidns=True), s)
    assert got["a"] == {"id": "a", "used": 4 * GIB, "peak": 4 * GIB, "gpus": [{"key": k0, "used": 4 * GIB}]}
    assert got["b"]["used"] == 2 * GIB
    assert got["c"]["used"] == 9 * GIB and got["c"]["gpus"] == sorted(
        [{"key": k1, "used": 4 * GIB}, {"key": k2, "used": 5 * GIB}], key=lambda g: g["key"])


def test_fy_gmem_003_peak_since_ready_and_new_with_each_start():
    """FY-GMEM-003: no peak while it loads; then the highest reading since it became ready, kept when the memory
    drops; a restart (a new start time) starts over; a replica gone is forgotten."""
    data = {0: [[10, 6 * GIB]]}
    inv = nvml(data)
    k0 = key(inv, 0)
    r = rec("a", [k0], state="running", loading=True)
    s = sup([r], Pids({"a": {10}}))
    meter = ReplicaMemory(inv, host_pidns=True)
    assert read(meter, s)["a"]["peak"] is None and read(meter, s)["a"]["used"] == 6 * GIB
    r.loading = False
    assert read(meter, s)["a"]["peak"] == 6 * GIB

    def card0(procs):
        meter.inventory = nvml({0: procs})

    card0([[10, 9 * GIB]])
    assert read(meter, s)["a"]["peak"] == 9 * GIB
    card0([[10, 7 * GIB]])
    assert read(meter, s)["a"] == {"id": "a", "used": 7 * GIB, "peak": 9 * GIB, "gpus": [{"key": k0, "used": 7 * GIB}]}
    r.started_at = 2000.0
    assert read(meter, s)["a"]["peak"] == 7 * GIB
    s.records.clear()
    assert meter.read(meter.targets(s)) == [] and meter._peaks == {}


def test_fy_gmem_004_what_cannot_be_measured_says_why():
    """FY-GMEM-004: never a smaller number or 0: an AMD card, no NVML, a card whose list NVML refuses, a process whose
    memory the driver does not give, a process replica the agent cannot match (its own pid namespace), a runtime
    that cannot list the processes, no process on a GPU yet: each a code and a reason. Replicas without GPUs, ended
    or not started are not listed."""
    inv = nvml({0: [[10, GIB], [11, None]], 1: [[20, GIB]]}, c2={"procs_error": "Unknown Error"})
    k0, k1, k2 = key(inv, 0), key(inv, 1), key(inv, 2)
    s = sup([rec("amd", ["amd:0"], vendor="amd"), rec("partial", [k0]), rec("refused", [k2]),
             rec("proc", [k1], runtime="process"), rec("cannot", [k1]), rec("idle", [k1]),
             rec("cpu", []), rec("over", [k1], state="exited"), rec("done", [k1], final=True)],
            Pids({"partial": {10, 11}, "refused": {1}, "proc": {20}, "cannot": RuntimeError("`docker top` failed: no such container"),
                  "idle": {77}}))
    got = read(ReplicaMemory(inv, host_pidns=True), s)
    assert set(got) == {"amd", "partial", "refused", "proc", "cannot", "idle"}
    assert got["proc"]["used"] == GIB
    del got["proc"]
    assert {rid: g.get("code") for rid, g in got.items()} == {
        "amd": "not_nvidia", "partial": "no_process_memory", "refused": "nvml", "cannot": "pids", "idle": "not_found"}
    assert all("used" not in g and g["reason"] for g in got.values())
    assert "Unknown Error" in got["refused"]["reason"] and "docker top" in got["cannot"]["reason"]
    # The same process replica cannot be matched by an agent in its own process namespace.
    own = read(ReplicaMemory(inv, host_pidns=False), s)["proc"]
    assert own["code"] == "pid_namespace" and own["reason"] and "used" not in own
    # No NVML at all.
    assert read(ReplicaMemory(Inventory([]), host_pidns=True), s)["idle"]["code"] == "nvml"


def test_fy_gmem_005_host_pid_namespace(tmp_path):
    """FY-GMEM-005: the host's process namespace is the kernel's first (its fixed inode); a container's is another;
    unreadable: cannot tell."""
    host, other = tmp_path / "host", tmp_path / "other"
    host.symlink_to(f"pid:[{INIT_PID_NS}]")
    other.symlink_to("pid:[4026532461]")
    assert host_pid_namespace(str(host)) is True
    assert host_pid_namespace(str(other)) is False
    assert host_pid_namespace(str(tmp_path / "missing")) is None


def test_fy_gmem_006_process_replica_pids_include_workers_in_a_new_session(tmp_path):
    """FY-GMEM-006: a process replica's processes, read from /proc: its group and a worker that left the group with a
    new session (as engines' workers can), not the agent or a stranger."""
    script = "import os,subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import os,time; os.setsid(); time.sleep(60)']); print(os.getpid(), flush=True); time.sleep(60)"
    leader = subprocess.Popen([sys.executable, "-c", script], start_new_session=True, stdout=subprocess.PIPE, text=True)
    stranger = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    worker = None
    try:
        assert int(leader.stdout.readline()) == leader.pid
        # Wait until the worker has called setsid(), not only until it exists: between fork and setsid it is still
        # in the leader's group (CI caught that window once).
        worker = wait_until(lambda: next((p for p, (pp, pg, _) in proclib._table().items()
                                          if pp == leader.pid and pg != leader.pid), None),
                            "the worker started and left the group")
        st = proclib.proc_stat(leader.pid)
        r = rec("p", ["nvidia:x"], runtime="process", pid=leader.pid, pgid=leader.pid, proc_start=st[2],
                boot_id=proclib.boot_id())
        rt = proclib.ProcessRuntime.__new__(proclib.ProcessRuntime)
        got = rt.pids(r)
        assert {leader.pid, worker} <= got and stranger.pid not in got and os.getpid() not in got
    finally:
        if worker:
            os.kill(worker, 9)   # in its own session: not reached through the leader
        for p in (leader, stranger):
            p.kill()
            p.wait()


def test_fy_gmem_007_container_replica_pids_from_the_engines_top(tmp_path):
    """FY-GMEM-007: a container's processes by their host pid, from `docker top … -eo pid` or `podman top … hpid`;
    a failing `top` raises with the engine's words."""
    calls = []

    def runner(answer, code=0):
        def run(argv, timeout=30.0):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, code, stdout=answer, stderr="Error: No such container: fy-x")
        return run

    store = RecordStore(tmp_path)
    r = rec("c", ["nvidia:x"], container="fy-c-1")
    docker = ContainerRuntime(store, agent_id="a", run=runner("PID\n4100\n4133\n"), info={"ok": True, "engine": "docker", "path": "docker"})
    assert docker.pids(r) == {4100, 4133} and calls[-1] == ["docker", "top", "fy-c-1", "-eo", "pid"]
    podman = ContainerRuntime(store, agent_id="a", run=runner("HPID\n5100\n"), info={"ok": True, "engine": "podman", "path": "podman"})
    assert podman.pids(r) == {5100} and calls[-1] == ["podman", "top", "fy-c-1", "hpid"]
    broken = ContainerRuntime(store, agent_id="a", run=runner("", 1), info={"ok": True, "engine": "docker", "path": "docker"})
    with pytest.raises(RuntimeError, match="No such container"):
        broken.pids(r)


class InContainer(Pids):
    """A container runtime whose replicas' nvidia-smi says this (str) or fails (an exception); `pids` must not be
    needed by an agent in its own process namespace."""

    def __init__(self, by_replica: dict, pids: dict | None = None):
        super().__init__(pids or {})
        self.smi = by_replica
        self.asked: list[str] = []

    def gpu_apps(self, rec):
        self.asked.append(rec.id)
        got = self.smi[rec.id]
        if isinstance(got, Exception):
            raise got
        return got


def uuid(k: str) -> str:
    return k.split(":", 1)[1]


def test_fy_gmem_013_own_namespace_agent_reads_a_container_replica_inside_it():
    """FY-GMEM-013 (#283): an agent in its own process namespace gets no process from NVML; for a container replica it
    sums what nvidia-smi inside the container lists, per card (every line is the replica's own), with the same peak
    rule; NVML not being available to the agent does not matter. An agent that sees the host's pids keeps matching
    NVML's pids and never runs anything in the container."""
    inv = nvml({0: [[10, 3 * GIB], [99, 40 * GIB]], 1: [[11, 2 * GIB]]})
    k0, k1 = key(inv, 0), key(inv, 1)
    r = rec("c", [k0, k1], state="running", loading=True)
    rt = InContainer({"c": f"{uuid(k0)}, 5430\n{uuid(k0)}, 100\n\n{uuid(k1)}, 2048\n"},
                     pids={"c": RuntimeError("`docker top` must not be needed")})
    s = sup([r], rt)
    meter = ReplicaMemory(Inventory([]), host_pidns=False)
    mib = 1024**2
    assert read(meter, s)["c"] == {"id": "c", "used": 7578 * mib, "peak": None, "gpus": sorted(
        [{"key": k0, "used": 5530 * mib}, {"key": k1, "used": 2048 * mib}], key=lambda g: g["key"])}
    r.loading = False
    assert read(meter, s)["c"]["peak"] == 7578 * mib
    rt.smi["c"] = f"{uuid(k0)}, 1000\n"
    assert read(meter, s)["c"] == {"id": "c", "used": 1000 * mib, "peak": 7578 * mib,
                                   "gpus": [{"key": k0, "used": 1000 * mib}]}
    # The host's namespace: unchanged, NVML's pids matched with `docker top`'s; nothing run in the container.
    host = InContainer({"c": RuntimeError("must not exec")}, pids={"c": {10, 11}})
    got = read(ReplicaMemory(inv, host_pidns=True), sup([rec("c", [k0, k1])], host))["c"]
    assert got["used"] == 5 * GIB and host.asked == []


def test_fy_gmem_014_inside_the_container_what_cannot_be_measured_says_why():
    """FY-GMEM-014 (#283): for an agent in its own process namespace: nvidia-smi failing in the container (missing,
    timed out, an error), a line that does not parse or names a card the replica was not given, a runtime that cannot
    run it: "nvidia_smi" with the step and the path in the reason; [N/A] memory (MIG, vGPU): "no_process_memory";
    no line: "not_found". Nothing is run for an AMD replica, one without GPUs or a process replica."""
    inv = nvml({})
    k0, k1, k2 = key(inv, 0), key(inv, 1), key(inv, 2)
    rt = InContainer({
        "missing": RuntimeError("`docker exec fy-c-1 nvidia-smi`: nvidia-smi is not in the replica's image"),
        "slow": RuntimeError("`docker exec fy-c-1 nvidia-smi` did not answer within 5 s"),
        "na": f"{uuid(k0)}, [N/A]\n", "junk": "Failed to initialize NVML: Unknown Error\n",
        "stranger": f"{uuid(k2)}, 512\n", "half": f"{uuid(k0)}, 512\n{uuid(k0)}, lots\n", "idle": "\n",
    })
    names = ["missing", "slow", "na", "junk", "stranger", "half", "idle"]
    s = sup([rec(n, [k0, k1]) for n in names] + [rec("amd", ["amd:0"], vendor="amd"), rec("cpu", []),
                                                    rec("proc", [k0], runtime="process")], rt)
    got = read(ReplicaMemory(inv, host_pidns=False), s)
    assert {rid: g.get("code") for rid, g in got.items()} == {
        "missing": "nvidia_smi", "slow": "nvidia_smi", "na": "no_process_memory", "junk": "nvidia_smi",
        "stranger": "nvidia_smi", "half": "nvidia_smi", "idle": "not_found", "amd": "not_nvidia",
        "proc": "pid_namespace"}
    assert all("used" not in g and g["reason"] for g in got.values())
    assert "not in the replica's image" in got["missing"]["reason"] and "5 s" in got["slow"]["reason"]
    assert "Failed to initialize NVML" in got["junk"]["reason"]
    for n in names:
        assert "inside the replica's container" in got[n]["reason"], n
    assert sorted(rt.asked) == sorted(names)
    # A runtime that cannot run a command in the replica.
    plain = read(ReplicaMemory(inv, host_pidns=False), sup([rec("c", [k0])], Pids({"c": {1}})))["c"]
    assert plain["code"] == "nvidia_smi" and "cannot run nvidia-smi" in plain["reason"]
    assert "inside the replica's container" in plain["reason"]


def test_fy_gmem_015_container_runtime_runs_nvidia_smi_in_the_container(tmp_path):
    """FY-GMEM-015 (#283): `docker|podman exec <container> nvidia-smi --query-compute-apps=gpu_uuid,used_memory
    --format=csv,noheader,nounits`, bounded in time; each failure raises naming the step: nvidia-smi missing from the
    image (exit 127, or the engine saying so), another exit code with the engine's words, a timeout, an engine that cannot start. End to end
    through the meter, its lines become the replica's reading."""
    calls = []

    def runner(answer="", code=0, err="", raises=None):
        def run(argv, timeout=30.0):
            calls.append((argv, timeout))
            if raises is not None:
                raise raises
            return subprocess.CompletedProcess(argv, code, stdout=answer, stderr=err)
        return run

    def runtime(engine="docker", **kw):
        return ContainerRuntime(RecordStore(tmp_path), agent_id="a", run=runner(**kw),
                                info={"ok": True, "engine": engine, "path": engine})

    r = rec("c", ["nvidia:GPU-aa"], container="fy-c-1")
    assert runtime(answer="GPU-aa, 5430\n").gpu_apps(r) == "GPU-aa, 5430\n"
    argv, timeout = calls[-1]
    assert argv == ["docker", "exec", "fy-c-1", "nvidia-smi", "--query-compute-apps=gpu_uuid,used_memory",
                    "--format=csv,noheader,nounits"]
    assert timeout <= 10   # timing: a hung exec must not hold the heartbeat's reading for long
    runtime("podman", answer="").gpu_apps(r)
    assert calls[-1][0][:3] == ["podman", "exec", "fy-c-1"]
    failures = [
        # Older engines answer 126 or 125 instead of 127, with these words.
        (dict(code=126, err='OCI runtime exec failed: exec: "nvidia-smi": executable file not found in $PATH'),
         "nvidia-smi is not in the replica's image"),
        (dict(code=127), "nvidia-smi is not in the replica's image"),
        (dict(code=125, err="Error: crun: executable file `nvidia-smi` not found in $PATH: No such file or directory"),
         "nvidia-smi is not in the replica's image"),
        (dict(code=1, err="Error response from daemon: container fy-c-1 is not running"), "exited with 1: Error response"),
        (dict(raises=subprocess.TimeoutExpired(["docker"], 5)), "did not answer within"),
        (dict(raises=FileNotFoundError(2, "No such file or directory")), "could not be started"),
    ]
    for kw, words in failures:
        with pytest.raises(RuntimeError, match=words) as e:
            runtime(**kw).gpu_apps(r)
        assert "`docker exec fy-c-1 nvidia-smi`" in str(e.value)
    with pytest.raises(RuntimeError, match="no container"):
        runtime().gpu_apps(rec("c", ["nvidia:GPU-aa"]))
    meter = ReplicaMemory(Inventory([]), host_pidns=False)
    got = read(meter, sup([r], runtime(answer="GPU-aa, 5430\n")))["c"]
    assert got == {"id": "c", "used": 5430 * 1024**2, "peak": 5430 * 1024**2,
                   "gpus": [{"key": "nvidia:GPU-aa", "used": 5430 * 1024**2}]}


def test_fy_gmem_008_the_heartbeat_carries_the_readings():
    """FY-GMEM-008: an agent that runs workloads sends `replicas` with every heartbeat (empty when nothing runs on a
    GPU); an inventory-only agent sends none."""
    from forgeyard.agent.client import Agent

    inv = nvml({0: [[10, 3 * GIB]]})
    k0 = key(inv, 0)
    s = sup([rec("a", [k0])], Pids({"a": {10}}))
    s.models = None
    sent: list[dict] = []

    class Ws:
        async def send(self, text):
            sent.append(json.loads(text))
            if len(sent) >= 1:
                raise asyncio.CancelledError

    def beat(agent):
        sent.clear()
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(agent._send_loop(Ws(), 0))
        return sent[0]

    agent = Agent("http://127.0.0.1:1", "cred-0123456789abcdef", inv, supervisor=s)
    agent.memory.host_pidns = True
    msg = beat(agent)
    assert msg["type"] == "heartbeat" and msg["replicas"] == [
        {"id": "a", "used": 3 * GIB, "peak": 3 * GIB, "gpus": [{"key": k0, "used": 3 * GIB}]}]
    s.records.clear()
    assert beat(agent)["replicas"] == []
    assert "replicas" not in beat(Agent("http://127.0.0.1:1", "cred-0123456789abcdef", inv))


# ------------------------------------------------------------------ the server
def test_fy_gmem_009_heartbeat_parsing_drops_what_does_not_fit():
    """FY-GMEM-009: a reading that does not fit is dropped, never the heartbeat (a refused heartbeat would close the
    connection); a code the server does not know is kept as it is; no `replicas` (an agent before 1.7.2) is None."""
    hb = HeartbeatIn.model_validate({"v": 1, "type": "heartbeat", "replicas": [
        {"id": "a", "used": 5, "peak": 7, "gpus": [{"key": "nvidia:x", "used": 5}, {"used": 1}, "junk"]},
        {"id": "b", "code": "from_the_future", "reason": "x" * 999},
        {"id": "c", "used": -1}, {"used": 3}, "junk", {"id": 7, "used": 1}]})
    assert hb.replicas == [
        {"id": "a", "used": 5, "peak": 7, "gpus": [{"key": "nvidia:x", "used": 5}]},
        {"id": "b", "code": "from_the_future", "reason": "x" * 300},
        {"id": "c", "code": "unknown", "reason": None}]
    assert HeartbeatIn.model_validate({"v": 1, "type": "heartbeat"}).replicas is None
    assert HeartbeatIn.model_validate({"v": 1, "type": "heartbeat", "replicas": "junk"}).replicas is None


def _replica(owner, wid) -> dict:
    return owner.get(f"/api/workloads/{wid}").json()["workload"]["replica_list"][0]


def test_fy_gmem_010_the_api_shows_each_replicas_reading_or_why_not(owner):
    """FY-GMEM-010: over the agent socket: before any reading (or from an agent before 1.7.2) the replica is "not
    reported"; a reading shows with its card's index; the agent's reason when it cannot measure; a heartbeat without
    the replica: no reading; a new connection drops the old readings. A replica without a GPU shows nothing."""
    j = joined(owner)
    with connect(owner, j["credential"]) as ws:
        online(ws)
        recv_type(ws, "desired")
        cards = {a["index"]: a["key"] for a in owner.get("/api/machines").json()["machines"][0]["accelerators"]
                 if a["vendor"] == "nvidia"}
        owner.put(f"/api/machines/{j['node_id']}/gpu-allowlist", json={"keys": [cards[3]]})
        w = create_workload(owner, task("gpu", machine_id=j["node_id"], resources={"gpus": {"count": 1}}))["workload"]
        cpu = create_workload(owner, task("cpu", machine_id=j["node_id"]))["workload"]
        wait_until(lambda: len(recv_type(ws, "desired")["replicas"]) == 2, "both desired")
        rid, cid = w["replica_list"][0]["id"], cpu["replica_list"][0]["id"]
        ws.send_json(status(rid, state="healthy", started_at=1_800_000_000))
        ws.send_json(status(cid, state="running", started_at=1_800_000_000))
        ws.send_json({"v": 1, "type": "heartbeat", "seq": 1, "metrics": []})   # an agent before 1.7.2
        got = wait_until(lambda: (r := _replica(owner, w["id"]))["state"] == "healthy" and r["gpu_memory"], "healthy")
        assert got["code"] == "not_reported" and got["measured"] is False
        assert _replica(owner, cpu["id"])["gpu_memory"] is None

        ws.send_json({"v": 1, "type": "heartbeat", "seq": 2, "metrics": [], "replicas": [
            {"id": rid, "used": 19 * GIB, "peak": 21 * GIB, "gpus": [{"key": cards[3], "used": 19 * GIB}]}]})
        m = wait_until(lambda: (g := _replica(owner, w["id"])["gpu_memory"]).get("measured") and g, "a reading")
        assert (m["used"], m["peak"], m["gpus"]) == (19 * GIB, 21 * GIB, [{"key": cards[3], "index": 3, "used": 19 * GIB}])
        assert m["at"]

        ws.send_json({"v": 1, "type": "heartbeat", "seq": 3, "metrics": [], "replicas": [
            {"id": rid, "code": "no_process_memory", "reason": "the NVIDIA driver does not give its processes' memory"}]})
        wait_until(lambda: _replica(owner, w["id"])["gpu_memory"].get("code") == "no_process_memory", "not measured")
        m = _replica(owner, w["id"])["gpu_memory"]
        assert m["measured"] is False and m["reason"].startswith("the NVIDIA driver") and "used" not in m

        ws.send_json({"v": 1, "type": "heartbeat", "seq": 4, "metrics": [], "replicas": []})
        wait_until(lambda: _replica(owner, w["id"])["gpu_memory"].get("code") == "no_reading", "no reading")
    with connect(owner, j["credential"]) as ws:
        online(ws)
        recv_type(ws, "desired")
        assert _replica(owner, w["id"])["gpu_memory"]["code"] == "not_reported"


def test_fy_gmem_011_another_machines_agent_cannot_write_a_replicas_reading(owner):
    """FY-GMEM-011: readings live with the machine that sent them: a replica id sent by another machine's agent
    does not show on the replica."""
    j = joined(owner)
    other = joined(owner, "other-box")
    with connect(owner, j["credential"]) as ws:
        online(ws)
        recv_type(ws, "desired")
        w = create_workload(owner, task("gpu", machine_id=j["node_id"], resources={"gpus": {"count": 1}}))["workload"]
        rid = recv_type(ws, "desired")["replicas"][0]["id"]
        ws.send_json(status(rid, state="healthy", started_at=1_800_000_000))
        with connect(owner, other["credential"]) as ws2:
            ws2.send_json(hello(features=["workloads"], runtimes=["process"], runtime_info=PROCESS_OK))
            recv_type(ws2, "welcome")
            card = next(a for a in owner.get("/api/machines").json()["machines"]
                        if a["id"] == other["node_id"])["accelerators"][0]["key"]
            ws2.send_json({"v": 1, "type": "heartbeat", "seq": 1, "metrics": [], "replicas": [{"id": rid, "used": 1}]})
            # The same socket keeps the order: once this shows, the reading above was handled.
            ws2.send_json({"v": 1, "type": "heartbeat", "seq": 2, "metrics": [{"key": card, "temperature": 77}]})
            wait_until(lambda: next(a for a in owner.get("/api/machines").json()["machines"]
                                    if a["id"] == other["node_id"])["accelerators"][0]["temperature"] == 77, "handled")
            wait_until(lambda: _replica(owner, w["id"])["state"] == "healthy", "healthy")
            assert _replica(owner, w["id"])["gpu_memory"]["code"] == "not_reported"


def test_fy_gmem_012_a_hidden_machines_replica_shows_no_card_and_no_reason():
    """FY-GMEM-012: for a replica on a machine the caller does not see (1.7.1, #465), the reading keeps its numbers
    but not the cards' keys and indexes; a reason is shown only to those who may read the workload's reasons, with
    hidden machines' names taken out."""
    from datetime import datetime, timezone

    from forgeyard.api.workloads import replica_out
    from forgeyard.db import Node, Replica

    node = Node(id=5, name="far-box", status="online", runtime_info={"replica_memory": {
        "at": "2026-12-23T00:00:00+00:00", "replicas": {
            "r1": {"used": 4 * GIB, "peak": 5 * GIB, "gpus": [{"key": "nvidia:GPU-1", "used": 4 * GIB}]},
            "r2": {"code": "pids", "reason": "far-box: `docker top` failed"}}}})
    gpus = [{"key": "nvidia:GPU-1", "index": 2, "vendor": "nvidia"}]
    now = datetime(2026, 12, 23, tzinfo=timezone.utc)
    one = Replica(id=1, uid="r1", ordinal=0, generation=1, gpus=gpus, state="healthy", node=node, node_id=5,
                  final=False, ports=[], updated_at=now, attempt=0, restarts=0)
    two = Replica(id=2, uid="r2", ordinal=1, generation=1, gpus=gpus, state="healthy", node=node, node_id=5,
                  final=False, ports=[], updated_at=now, attempt=0, restarts=0)
    hidden = SimpleNamespace(all=False, sees=lambda nid: False,
                             scrub=lambda text: text and text.replace("far-box", "another machine"))
    seen = SimpleNamespace(all=False, sees=lambda nid: True, scrub=lambda text: text)
    assert replica_out(one, seen)["gpu_memory"]["gpus"] == [{"key": "nvidia:GPU-1", "index": 2, "used": 4 * GIB}]
    m = replica_out(one, hidden)["gpu_memory"]
    assert (m["measured"], m["used"], m["peak"], m["gpus"]) == (True, 4 * GIB, 5 * GIB, [])
    assert replica_out(two, hidden)["gpu_memory"]["reason"] == "another machine: `docker top` failed"
    assert replica_out(two, seen, open_=False)["gpu_memory"]["reason"] is None
    assert replica_out(two, seen, open_=False)["gpu_memory"]["code"] == "pids"
