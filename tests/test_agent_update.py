"""Updating an agent (1.4.2, #121 / #122): how the agent says it runs (agent/how_it_runs.py), what it leaves out,
the update command its machine's page shows (install/update.py), and when an agent is behind (FY-UPD-*)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from forgeyard.agent import how_it_runs as h
from forgeyard.install import images, update
from forgeyard.machines.messages import HelloIn
from tests.conftest import add_user, sign_in
from tests.machines_helpers import connect, hello, joined, machine

FIX = Path(__file__).resolve().parent / "fixtures" / "agent_containers"
CRED = "fym_EXAMPLEcredentialEXAMPLEcredential00"
SECRET_BITS = ("fyj_", "fym_", "hf_", "ghp_", "EXAMPLE", "s3cret", CRED)


def inspect(kind: str) -> dict:
    return json.loads((FIX / f"{kind}.inspect.json").read_text())[0]


def image_inspect() -> dict:
    return json.loads((FIX / "agent.image-inspect.json").read_text())[0]


def report(kind: str, **over) -> dict:
    out = h.describe_container(inspect(kind), image_inspect(), credential=CRED)
    out["engine"] = "docker"
    out.update(over)
    return out


def node(rep=None, *, name="gpu-box", fetch_via="auto", version="1.4.0", features=(), runtime_info=None,
         status="online", protocol=1):
    info = dict(runtime_info or {})
    if rep is not None:
        info["install"] = rep
    return SimpleNamespace(id=7, name=name, hostname=name, runtime_info=info, fetch_via=fetch_via, status=status,
                           agent_version=version, protocol=protocol, features=list(features))


PUBLISHED = images.agent_image("", "1.4.2", namespace="example")
FP = "sha256:" + "3f9a" * 16


def plan(n, image=PUBLISHED, server="https://192.168.1.20:7860", fingerprint=FP):
    return update.plan(n, server=server, fingerprint=fingerprint, image=image, version="1.4.2")


# ------------------------------------------------------------------ the agent's side
def test_fy_upd_001_an_nvidia_agent_container_is_read_from_its_inspect():
    """FY-UPD-001: `docker inspect` of an NVIDIA agent container: name, network, restart, `--gpus all` from the
    DeviceRequests, the three mounts, and only the variables given with -e (the image's own, GPG_KEY among them,
    are left out); the join token and HF_TOKEN by name only."""
    r = report("nvidia")
    c = r["container"]
    assert (r["method"], r["known"]) == ("container", True)
    assert (c["name"], c["network"], c["restart"], c["gpus"], c["runtime"]) == (
        "forgeyard-agent", "host", "always", "all", None)
    assert c["mounts"] == [
        {"type": "bind", "source": "/var/run/docker.sock", "target": "/var/run/docker.sock"},
        {"type": "volume", "source": "forgeyard-agent", "target": "/var/lib/forgeyard-agent"},
        {"type": "bind", "source": "/srv/forgeyard-models", "target": "/srv/forgeyard-models"}]
    assert [e["name"] for e in c["env"]] == ["FORGEYARD_SERVER", "FORGEYARD_CA_FINGERPRINT", "FORGEYARD_JOIN_TOKEN",
                                             "FORGEYARD_MODEL_CACHE", "FORGEYARD_NAME", "HF_TOKEN"]
    hidden = {e["name"] for e in c["env"] if e.get("hidden")}
    assert hidden == {"FORGEYARD_JOIN_TOKEN", "HF_TOKEN"}
    assert c["state_kept"] is True and c["devices"] == [] and c["group_add"] == [] and c["args"] == []
    text = json.dumps(r)
    for bit in SECRET_BITS:
        assert bit not in text, bit


def test_fy_upd_002_an_amd_agent_container_keeps_its_devices_and_group_ids():
    """FY-UPD-002: an AMD agent: /dev/kfd and /dev/dri, the numeric group ids, /opt/rocm read-only, the port range."""
    c = report("amd")["container"]
    assert c["devices"] == [{"host": "/dev/kfd"}, {"host": "/dev/dri"}]
    assert c["group_add"] == ["44", "110"]
    assert {"type": "bind", "source": "/opt/rocm", "target": "/opt/rocm", "options": "ro"} in c["mounts"]
    assert {"name": "FORGEYARD_PORT_RANGE", "value": "33000-33002"} in c["env"]
    assert c["gpus"] is None


@pytest.mark.parametrize("requests,gpus,cdi", [
    ([{"Driver": "", "Count": -1, "DeviceIDs": None, "Capabilities": [["gpu"]]}], "all", []),
    ([{"Driver": "nvidia", "Count": 0, "DeviceIDs": ["0", "2"], "Capabilities": [["gpu"]]}], "device=0,2", []),
    ([{"Driver": "", "Count": 2, "DeviceIDs": None, "Capabilities": [["gpu", "utility"]]}], "2", []),
    ([{"Driver": "cdi", "DeviceIDs": ["nvidia.com/gpu=all"]}], None, ["nvidia.com/gpu=all"]),
    ([{"Driver": "", "Count": -1, "Capabilities": [["tpu"]]}], None, []),
    (None, None, []),
])
def test_fy_upd_003_gpu_requests(requests, gpus, cdi):
    """FY-UPD-003: DeviceRequests as `--gpus all`, `"device=0,2"`, a count, or CDI devices; a non-GPU request is not a GPU."""
    assert h.gpus(requests) == (gpus, cdi)


def test_fy_upd_004_secrets_never_leave_the_agent():
    """FY-UPD-004: by name, by value (a Forgeyard token, a GitHub token, a URL with a password, the machine's own
    credential under an innocent name) and as arguments (`--join-token X`, `--hf-token=X`): named, never sent."""
    env = ["API_KEY=abc", "DB_PASSWORD=s3cret", "AWS_SECRET_ACCESS_KEY=s3cret", "MY_SESSION=x", "PLAIN=ok",
           "INNOCENT=prefix-" + CRED, "UPSTREAM=https://bob:s3cret@proxy.example:3128", "GH=ghp_EXAMPLE",
           "OTHER=fyk_EXAMPLE", "NO_VALUE", "1BAD=x", "LONG=" + "x" * 2000]
    out = h.environment(env, [], credential=CRED)
    assert out == [{"name": "API_KEY", "hidden": "secret"}, {"name": "DB_PASSWORD", "hidden": "secret"},
                   {"name": "AWS_SECRET_ACCESS_KEY", "hidden": "secret"}, {"name": "MY_SESSION", "hidden": "secret"},
                   {"name": "PLAIN", "value": "ok"}, {"name": "INNOCENT", "hidden": "secret"},
                   {"name": "UPSTREAM", "hidden": "secret"}, {"name": "GH", "hidden": "secret"},
                   {"name": "OTHER", "hidden": "secret"}, {"name": "NO_VALUE", "value": None},
                   {"name": "LONG", "hidden": "too long"}]
    args, hidden = h.arguments(["--name", "box", "--join-token", "fyj_EXAMPLE", "--hf-token=hf_EXAMPLE", "-v",
                                "--note", "has " + CRED], [], credential=CRED)
    assert args == ["--name", "box", "-v", "--note"]
    assert hidden == ["--join-token", "--hf-token", "(an argument)"]
    assert h.arguments(["agent"], ["agent"]) == ([], [])  # the image's own arguments are not repeated


def test_fy_upd_005_which_container_and_whether_it_is_the_agent_image():
    """FY-UPD-005: the container id from mountinfo (Docker, Podman) or cgroup v1, none on a host; a container that
    is not the agent image (someone's own) is reported as such, without its settings."""
    cid = "a1" * 32
    assert h.own_container_id((FIX / "mountinfo.docker.txt").read_text()) == cid
    podman = f"77 1 0:5 /containers/storage/overlay-containers/{'f0' * 32}/userdata/hostname /etc/hostname rw - tmpfs"
    assert h.own_container_id(podman) == "f0" * 32
    assert h.own_container_id("", f"12:pids:/docker/{'b7' * 32}\n") == "b7" * 32
    assert h.own_container_id("25 1 8:1 / / rw - ext4 /dev/sda1 rw", "0::/user.slice/session-3.scope\n") is None
    other = inspect("nvidia")
    other["Config"].update(Labels={}, Entrypoint=["python3"], Cmd=["-m", "http.server"], Image="python:3.13")
    r = h.describe_container(other, None)
    assert (r["known"], r.get("foreign"), r["image"]) == (False, True, "python:3.13") and "container" not in r


def test_fy_upd_006_the_state_volume_is_kept_even_when_unnamed():
    """FY-UPD-006: an agent started without -v for its state has the image's anonymous volume: reported by its
    name so the new container mounts the same one; with no volume at all the report says so."""
    c = report("cpu")["container"]
    assert {"type": "volume", "source": "e5" * 32, "target": "/var/lib/forgeyard-agent"} in c["mounts"]
    assert c["state_kept"] is True and c["restart"] == "unless-stopped" and c["name"] == "fy-agent"
    bare = inspect("cpu")
    bare["Mounts"] = [m for m in bare["Mounts"] if m["Destination"] != "/var/lib/forgeyard-agent"]
    assert h.describe_container(bare, image_inspect())["container"]["state_kept"] is False
    # a state directory inside a mounted directory is kept too; one next to it is not
    nested = h.describe_container(inspect("cpu"), image_inspect(), state_dir="/srv/forgeyard-models/agent-state")
    assert nested["container"]["state_kept"] is True
    beside = h.describe_container(bare, image_inspect(), state_dir="/srv/forgeyard-models-state")
    assert beside["container"]["state_kept"] is False


def _proc(root: Path, mountinfo: str, cgroup: str = "0::/\n", dockerenv: bool = True) -> Path:
    (root / "proc" / "self").mkdir(parents=True)
    (root / "proc" / "self" / "mountinfo").write_text(mountinfo)
    (root / "proc" / "self" / "cgroup").write_text(cgroup)
    if dockerenv:
        (root / ".dockerenv").write_text("")
    return root


def test_fy_upd_007_collect_reads_its_own_container_through_the_engine(tmp_path):
    """FY-UPD-007: in a container, collect() inspects its own container and image with the engine CLI; a failing
    or missing engine, or anything raising, gives a reason instead of an exception."""
    root = _proc(tmp_path / "root", (FIX / "mountinfo.docker.txt").read_text())
    calls = []

    def run(argv):
        calls.append(argv)
        data = inspect("nvidia") if argv[1] == "inspect" else image_inspect()
        return subprocess.CompletedProcess(argv, 0, json.dumps([data]), "")

    out = h.collect(engine_info={"ok": True, "engine": "docker"}, engine="/usr/local/bin/docker", run=run,
                    credential=CRED, server="https://x", config_path=None, root=root)
    assert calls == [["/usr/local/bin/docker", "inspect", "--type", "container", "a1" * 32],
                     ["/usr/local/bin/docker", "image", "inspect", "sha256:" + "b2" * 32]]
    assert out["known"] is True and out["engine"] == "docker" and out["container"]["gpus"] == "all"
    no_engine = h.collect(engine_info={"ok": False}, engine=None, run=None, credential=CRED, server=None,
                          config_path=None, root=root)
    assert no_engine["known"] is False and "socket" in no_engine["reason"]
    failed = h.collect(engine_info={"ok": True}, engine="docker", run=lambda a: subprocess.CompletedProcess(a, 1, "", "no"),
                       credential=CRED, server=None, config_path=None, root=root)
    assert failed["known"] is False and "inspect" in failed["reason"]

    def boom(argv):
        raise RuntimeError("engine gone")

    broken = h.collect(engine_info={"ok": True}, engine="docker", run=boom, credential=CRED, server=None,
                       config_path=None, root=root)
    assert broken == {"method": "unknown", "known": False, "reason": "RuntimeError: engine gone"}


def test_fy_upd_008_outside_a_container_install_sh_or_manual(tmp_path):
    """FY-UPD-008: the systemd unit install.sh wrote (its first line says so), or its program directory, is
    "install.sh"; anything else is "manual", with its checkout when there is one."""
    units = tmp_path / "units"
    units.mkdir()
    (units / "forgeyard-agent.service").write_text("# Installed by https://srv:7860/install.sh. Running install.sh again rewrites it.\n")
    cg = "0::/system.slice/forgeyard-agent.service\n"
    out = h.describe_host(cgroup=cg, prefix="/usr/lib/fy", config_path="/etc/forgeyard/agent.toml",
                          server="https://srv:7860", unit_dir=units)
    assert out == {"method": "install.sh", "known": True, "service": "forgeyard-agent.service",
                   "unit": str(units / "forgeyard-agent.service"), "program": "/usr/lib/fy",
                   "config": "/etc/forgeyard/agent.toml", "server": "https://srv:7860"}
    venv = h.describe_host(cgroup="0::/\n", prefix="/opt/forgeyard/venv", config_path=None, server=None, unit_dir=units)
    assert venv["method"] == "install.sh" and venv["service"] is None
    checkout = tmp_path / "forgeyard"
    (checkout / ".git").mkdir(parents=True)
    manual = h.describe_host(cgroup="0::/user.slice\n", prefix=str(checkout / ".venv"), config_path=None, server=None,
                             unit_dir=units, package_dir=checkout)
    assert (manual["method"], manual["checkout"]) == ("manual", str(checkout))
    own_unit = units / "my-agent.service"
    own_unit.write_text("[Unit]\nDescription=mine\n")
    mine = h.describe_host(cgroup="0::/system.slice/my-agent.service\n", prefix="/srv/env", config_path=None,
                           server=None, unit_dir=units, package_dir=tmp_path / "nowhere")
    assert (mine["method"], mine["service"], mine["checkout"]) == ("manual", "my-agent.service", None)
    root = _proc(tmp_path / "host", "25 1 8:1 / / rw - ext4 /dev/sda1 rw", cg, dockerenv=False)
    assert h.collect(engine_info=None, engine=None, run=None, credential=CRED, server=None, config_path=None,
                     root=root)["method"] in ("install.sh", "manual")


def test_fy_upd_009_the_agent_sends_it_in_hello_and_older_servers_ignore_it(tmp_path, monkeypatch):
    """FY-UPD-009: hello carries `install` when the agent has one, and nothing otherwise; the server keeps a
    valid one, drops one with an unknown method and shortens one that is too large."""
    from forgeyard.agent.client import Agent
    from forgeyard.agent.inventory import SIMULATION_ENV, SimulatedInventory

    monkeypatch.setenv(SIMULATION_ENV, "1")
    inv = SimulatedInventory("nvidia-rtx4090x2")
    rep = report("nvidia")
    msg = Agent("http://127.0.0.1:1", CRED, inv, install=rep).hello(inv.full())
    assert msg["install"] == rep
    assert "install" not in Agent("http://127.0.0.1:1", CRED, inv).hello(inv.full())
    assert HelloIn.model_validate(msg).install == rep
    assert HelloIn.model_validate({**msg, "install": {"method": "rootkit"}}).install is None
    big = {"method": "container", "known": True, "container": {"env": [{"name": "X", "value": "y" * 40_000}]}}
    assert HelloIn.model_validate({**msg, "install": big}).install == {
        "method": "container", "known": False, "reason": "the description was too large"}


# ------------------------------------------------------------------ the command
NVIDIA_COMMAND = """sudo docker pull docker.io/example/forgeyard-agent:1.4.2 && \\
sudo docker rm -f forgeyard-agent && \\
sudo docker run -d \\
  --name forgeyard-agent \\
  --restart always \\
  --network host \\
  --gpus all \\
  """ + update.NVIDIA_DEVICES_SHELL + """ \\
  -v /var/run/docker.sock:/var/run/docker.sock \\
  -v forgeyard-agent:/var/lib/forgeyard-agent \\
  -v /srv/forgeyard-models:/srv/forgeyard-models \\
  -e FORGEYARD_SERVER=https://192.168.1.20:7860 \\
  -e FORGEYARD_CA_FINGERPRINT=sha256:""" + "3f9a" * 16 + """ \\
  -e FORGEYARD_MODEL_CACHE=/srv/forgeyard-models \\
  -e FORGEYARD_NAME=gpu-box \\
  -e HF_TOKEN="$HF_TOKEN" \\
  docker.io/example/forgeyard-agent:1.4.2"""


def test_fy_upd_010_nvidia_command_pulls_then_runs_the_same_flags():
    """FY-UPD-010: pull the server's image, remove the old container, run it again with exactly the reported
    flags and the new image; no join token; HF_TOKEN from the shell, with a note saying so. (1.4.5, #202) An agent
    that did not report its NVIDIA device nodes (before 1.4.5) gets them listed by the shell, right after --gpus."""
    out = plan(node(report("nvidia")))
    assert out["known"] is True and out["method"] == "container" and out["offline"] is False
    assert [s["command"] for s in out["steps"]] == [NVIDIA_COMMAND]
    assert "FORGEYARD_JOIN_TOKEN" not in NVIDIA_COMMAND
    assert any("HF_TOKEN" in n and "export" in n for n in out["notes"])
    carry, there = out["alternative"]["steps"]
    assert carry["command"] == ("sudo docker pull docker.io/example/forgeyard-agent:1.4.2 && \\\n"
                                "sudo docker save docker.io/example/forgeyard-agent:1.4.2 | gzip | "
                                "ssh USER@gpu-box 'gunzip -c | sudo docker load'")
    assert there["command"] == NVIDIA_COMMAND.split(" && \\\n", 1)[1]


def test_fy_upd_011_amd_machine_without_registry_access_gets_the_image_carried():
    """FY-UPD-011: a machine whose files come through the server: save | ssh | load first, then the run with the
    loaded tag; devices, group ids and /opt/rocm as reported. A digest-pinned image is tagged before the save."""
    pinned = images.agent_image("docker.io/example/forgeyard-agent@sha256:" + "c" * 64, "1.4.2")
    out = plan(node(report("amd"), name="apu-box", fetch_via="server"), image=pinned)
    assert out["offline"] is True and out["alternative"] is None
    carry, run = (s["command"] for s in out["steps"])
    assert carry == ("sudo docker pull docker.io/example/forgeyard-agent@sha256:" + "c" * 64 + " && \\\n"
                     "sudo docker tag docker.io/example/forgeyard-agent@sha256:" + "c" * 64
                     + " docker.io/example/forgeyard-agent:1.4.2 && \\\n"
                     "sudo docker save docker.io/example/forgeyard-agent:1.4.2 | gzip | "
                     "ssh USER@apu-box 'gunzip -c | sudo docker load'")
    lines = run.split(" \\\n")
    assert lines[:2] == ["sudo docker rm -f forgeyard-agent &&", "sudo docker run -d"]
    for flag in ("--device /dev/kfd", "--device /dev/dri", "--group-add 44", "--group-add 110",
                 "-v /opt/rocm:/opt/rocm:ro", "-e FORGEYARD_PORT_RANGE=33000-33002", "--network host"):
        assert f"  {flag}" in lines, flag
    assert lines[-1] == "  docker.io/example/forgeyard-agent:1.4.2" and "--gpus" not in run


def test_fy_upd_012_cpu_agent_and_an_unpublished_image():
    """FY-UPD-012: a CPU agent with its state on the image's unnamed volume keeps that volume by name; with no
    published image the first step builds it from a checkout of the server's version. Podman stays Podman."""
    local = images.agent_image("", "1.4.2", namespace="")
    out = plan(node(report("cpu", engine="podman"), name="cpu-box"), image=local)
    build, run = (s["command"] for s in out["steps"])
    assert build == "git checkout v1.4.2 && \\\nsudo podman build -f Dockerfile.agent -t forgeyard-agent:1.4.2 ."
    assert run.startswith("sudo podman rm -f fy-agent && \\\nsudo podman run -d \\\n  --name fy-agent \\\n"
                          "  --restart unless-stopped")
    assert f"  -v {'e5' * 32}:/var/lib/forgeyard-agent \\\n" in run and run.endswith("forgeyard-agent:1.4.2")
    assert any("the volume keeps the machine" in n for n in out["notes"])
    gone = report("cpu")
    gone["container"]["state_kept"] = False
    notes = plan(node(gone))["notes"]
    assert any("join again" in n for n in notes) and not any("volume keeps" in n for n in notes)


def test_fy_upd_013_reported_values_are_checked_and_quoted():
    """FY-UPD-013: whatever an agent reports, the command is safe to paste: values are shell-quoted, values with
    control characters, colons in mounts, bad names, odd --gpus / --restart values are left out (and named)."""
    rep = report("nvidia")
    c = rep["container"]
    c.update(name="x; reboot", restart="always; reboot", gpus="all; reboot", network="host$(id)", runtime="nvidia",
             group_add=["44", "7\n8"], cap_add=["SYS_ADMIN"], privileged=True, args=["--label", "a b"],
             hidden_args=["--join-token"])
    c["mounts"].append({"type": "bind", "source": "/srv/$(reboot)", "target": "/data"})
    c["mounts"].append({"type": "bind", "source": "/a:b", "target": "/c"})
    c["env"] += [{"name": "BAD NAME", "value": "x"}, {"name": "GREETING", "value": "it's a $HOME"},
                 {"name": "NL", "value": "a\nb"}]
    out = plan(node(rep))
    cmd = out["steps"][0]["command"]
    assert "--name forgeyard-agent " in cmd and "reboot \\" not in cmd and "--restart" not in cmd
    assert "--gpus" not in cmd and "--network 'host$(id)'" in cmd and "--runtime nvidia" in cmd
    assert "--group-add 44 " in cmd and "7\n8" not in cmd and "--cap-add SYS_ADMIN" in cmd and "--privileged" in cmd
    assert "-v '/srv/$(reboot):/data'" in cmd and "/a:b" not in cmd
    assert "-e 'GREETING=it'\"'\"'s a $HOME'" in cmd and "BAD NAME" not in cmd and "NL=" not in cmd
    assert cmd.endswith("docker.io/example/forgeyard-agent:1.4.2 --label 'a b'")
    notes = " ".join(out["notes"])
    assert "a mount on /c" in notes and "an environment variable" in notes and "the value of NL" in notes
    assert "--join-token" in notes


def test_fy_upd_014_install_sh_and_manual_agents():
    """FY-UPD-014: an install.sh agent gets the one-line install without a join token, for the address it uses
    (not the browser's), with the CA check; plain HTTP cannot serve install.sh; a checkout gets git and uv."""
    rep = {"method": "install.sh", "known": True, "service": "forgeyard-agent.service", "server": "https://10.0.0.5:7860"}
    out = plan(node(rep), server="https://localhost:7860")
    (step,) = out["steps"]
    assert step["command"] == ("curl -fsSk https://10.0.0.5:7860/api/tls/ca.pem -o forgeyard-ca.pem && \\\n"
                               "  sed '/-----/d' forgeyard-ca.pem | base64 -d > forgeyard-ca.der && \\\n"
                               f"  echo \"{'3f9a' * 16}  forgeyard-ca.der\" | sha256sum -c && \\\n"
                               "  curl -fsS --cacert forgeyard-ca.pem https://10.0.0.5:7860/install.sh | \\\n"
                               f"  sudo sh -s -- --ca-fingerprint {FP}")
    assert "--join" not in step["command"] and any("forgeyard-agent.service" in n for n in out["notes"])
    hostile = plan(node({**rep, "server": "https://x; reboot"}), server="https://srv:7860", fingerprint=None)
    assert hostile["steps"][0]["command"] == "curl -fsS https://srv:7860/install.sh | sudo sh"
    plain = plan(node({**rep, "server": None}), server="http://srv:7860", fingerprint=None)
    assert plain["steps"] == [] and "HTTPS" in plain["notes"][0]
    manual = plan(node({"method": "manual", "known": True, "checkout": "/home/me/forge yard"}))
    assert manual["steps"][0]["command"] == ("cd '/home/me/forge yard' && \\\ngit fetch --tags && git checkout v1.4.2 && "
                                             "\\\nuv sync")
    assert plan(node({"method": "manual", "known": True}))["steps"] == []


def test_fy_upd_015_nothing_known_says_so():
    """FY-UPD-015: an agent before 1.4.2 (no report), one that could not tell, a foreign container: no command,
    a reason and the guide."""
    old = plan(node(None))
    assert (old["known"], old["steps"], old["method"]) == (False, [], None) and "before 1.4.2" in old["reason"]
    assert old["guide"] == "/guide/en/how-to#update-an-agent"
    lost = plan(node({"method": "container", "known": False, "reason": "no engine\x00"}))
    assert lost["steps"] == [] and "could not describe" in lost["reason"]
    foreign = plan(node({"method": "container", "known": False, "foreign": True,
                         "reason": "the agent runs inside a container that is not the Forgeyard agent image"}))
    assert "not the Forgeyard agent image" in foreign["reason"]


# ------------------------------------------------------------------ behind (#122)
FULL = ("workloads", "replica_keys", "replica_guard", "image_ids", "engine_zip", "workload_guard", "models",
        "cache_admin", "prefetch", "relay", "relay_source", "relay_images", "image_load", "image_save", "image_remove",
        "guard_tls")
CONTAINER_OK = {"container": {"ok": True}}


def test_fy_upd_016_behind_by_version_protocol_or_a_missing_feature():
    """FY-UPD-016: older than the server, an older protocol, or the server's version without a feature such an
    agent declares; not when current, newer, revoked or of an unknown version."""
    current = node(version="1.4.2", features=FULL, runtime_info=CONTAINER_OK)
    assert update.behind(current, "1.4.2") is None
    older = update.behind(node(version="1.4.0", features=FULL, runtime_info=CONTAINER_OK), "1.4.2")
    assert older == {"agent": "1.4.0", "server": "1.4.2", "older": True, "old_protocol": False, "missing": []}
    assert update.behind(node(version="1.4.2", protocol=0, features=FULL, runtime_info=CONTAINER_OK), "1.4.2")["old_protocol"]
    stale = update.behind(node(version="1.4.2", features=[f for f in FULL if f != "image_save"],
                               runtime_info=CONTAINER_OK), "1.4.2")
    assert stale["older"] is False and stale["missing"] == ["image_save"]
    assert update.behind(node(version="1.5.0", features=("workloads",)), "1.4.2") is None  # lacks features, but newer
    assert update.behind(node(version="1.0.0", status="revoked"), "1.4.2") is None
    assert update.behind(node(version=None), "1.4.2") is None
    # what an agent declares depends on what it has: no container engine, no image features
    no_engine = node(version="1.4.2", features=[f for f in FULL if f not in ("image_load", "image_save", "relay_images")])
    assert update.behind(no_engine, "1.4.2") is None
    assert update.expected_features(node(features=())) == set()


def test_fy_upd_028_a_release_candidate_agent_is_older_than_the_final_release():
    """FY-UPD-028 (#618): an agent at X.Y.ZrcN is behind a server at X.Y.Z, even with every feature, and an rc
    server does not ask an agent at the final release before it, or at the same rc, to update."""
    agent = lambda v: node(version=v, features=FULL, runtime_info=CONTAINER_OK)  # noqa: E731
    rc_on_final = update.behind(agent("1.8.0rc1"), "1.8.0")
    assert rc_on_final == {"agent": "1.8.0rc1", "server": "1.8.0", "older": True, "old_protocol": False,
                           "missing": []}
    assert update.behind(agent("1.8.0rc1"), "1.8.0rc2")["older"] is True
    assert update.behind(agent("1.8.0rc2"), "1.8.0rc10")["older"] is True  # numbers, not text
    assert update.behind(agent("1.8.0rc1"), "1.8.0rc1") is None
    assert update.behind(agent("1.8.0"), "1.8.0rc1") is None  # newer than the server
    assert update.behind(agent("1.7.2"), "1.8.0rc1")["older"] is True
    assert update.behind(agent("1.8.1rc1"), "1.8.0") is None


def test_fy_upd_017_expected_features_match_what_an_agent_declares(tmp_path, monkeypatch):
    """FY-UPD-017: drift check: a fully equipped agent of this version declares exactly the features the server
    expects of it (agent/client.py and install/update.py change together)."""
    from forgeyard.agent.client import Agent
    from forgeyard.agent.inventory import SIMULATION_ENV, SimulatedInventory
    from forgeyard.agent.models import ModelCache
    from forgeyard.agent.workloads.container import ContainerRuntime
    from forgeyard.agent.workloads.records import RecordStore
    from forgeyard.agent.workloads.supervisor import Supervisor
    from tests.workload_helpers import FakeDocker

    monkeypatch.setenv(SIMULATION_ENV, "1")
    rt = ContainerRuntime(RecordStore(tmp_path / "s"), agent_id="a", engine=str(FakeDocker(tmp_path / "bin").path))
    inv = SimulatedInventory("nvidia-rtx4090x2")
    sup = Supervisor(tmp_path / "state", {"container": rt}, models=ModelCache(tmp_path / "c"), tick=0.05,
                     port_range=(32190, 32199))
    msg = Agent("http://127.0.0.1:9", CRED, inv, supervisor=sup).hello(inv.full())
    n = node(version="1.4.2", features=msg["features"], runtime_info=msg["runtime_info"])
    assert set(msg["features"]) == update.expected_features(n) == set(FULL)


# ------------------------------------------------------------------ through the API
def test_fy_upd_018_admins_get_the_command_everyone_sees_behind(owner):
    """FY-UPD-018: an agent's hello with `install`: the machine list never shows it (runtime_info has no
    "install"), says the agent is behind and names the server's version; admins get the command, others 403;
    an older agent's machine says what is not known."""
    j = joined(owner)
    rep = report("nvidia")
    with connect(owner, j["credential"]) as ws:
        ws.send_json(hello(agent_version="1.0.0", install=rep, features=["workloads"]))
        assert ws.receive_json()["type"] == "welcome"
        m = machine(owner, j["node_id"])
    assert "install" not in m["runtime_info"]
    assert m["agent_behind"]["older"] is True and m["agent_behind"]["agent"] == "1.0.0"
    assert m["server_version"] == m["agent_behind"]["server"]
    r = owner.get(f"/api/machines/{j['node_id']}/agent-update")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["known"] is True and body["method"] == "container" and body["behind"]["older"] is True
    cmd = body["steps"][0]["command"]
    assert "--gpus all" in cmd and f":{m['server_version']}" in cmd and "FORGEYARD_JOIN_TOKEN" not in cmd
    for bit in ("fyj_", "hf_", j["credential"]):
        assert bit not in r.text
    add_user(owner, "olga", role="operator")
    olga = sign_in(owner, "olga", "quiet-meadow-4821")
    assert olga.get(f"/api/machines/{j['node_id']}/agent-update").status_code == 403
    assert machine(olga, j["node_id"])["runtime_info"] is None      # 1.7.1 (#465): admins only
    old = joined(owner, "old-box")
    with connect(owner, old["credential"]) as ws:
        ws.send_json(hello())
        assert ws.receive_json()["type"] == "welcome"
    body = owner.get(f"/api/machines/{old['node_id']}/agent-update").json()
    assert body["known"] is False and body["steps"] == [] and "before 1.4.2" in body["reason"]
    assert owner.get("/api/machines/99999/agent-update").status_code == 404


# ------------------------------------------------------------------ 1.4.5 (#202): NVIDIA device nodes with --device
NODES = ["/dev/nvidiactl", "/dev/nvidia-uvm", "/dev/nvidia-uvm-tools", "/dev/nvidia0", "/dev/nvidia1"]


def _devices_given(nodes: list[str]) -> list[dict]:
    return [{"PathOnHost": d, "PathInContainer": d, "CgroupPermissions": "rwm"} for d in nodes]


def test_fy_upd_019_an_agent_with_every_gpu_gets_the_hosts_nodes_from_the_shell():
    """FY-UPD-019 (1.4.5, #202; 1.5.4): an agent with `--gpus all` that reported its NVIDIA device nodes gets the same
    shell line as Add a machine right after --gpus all, not one --device per reported node: the command is exactly the
    one an older agent gets, the plan says "host", and no English note repeats what the console says under it. AMD and
    CPU agents get nothing NVIDIA, whatever they report."""
    rep = report("nvidia")
    rep["container"]["nvidia_devices"] = list(NODES)
    out = plan(node(rep))
    cmd = out["steps"][0]["command"]
    assert cmd == NVIDIA_COMMAND and out["nvidia_devices"] == "host"
    assert f"--gpus all \\\n  {update.NVIDIA_DEVICES_SHELL} \\\n" in cmd
    assert not re.search(r"--device /dev/nvidia(ctl|-uvm|[0-9])", cmd)
    assert not any("nvidia" in n.lower() for n in out["notes"])
    assert out["alternative"]["steps"][1]["command"] == cmd.split(" && \\\n", 1)[1]
    assert plan(node(report("nvidia")))["nvidia_devices"] == "host"
    for kind in ("amd", "cpu"):
        other = report(kind)
        other["container"]["nvidia_devices"] = list(NODES)
        o = plan(node(other))
        text = o["steps"][0]["command"]
        assert "nvidia" not in text and "for d in" not in text and o["nvidia_devices"] is None, kind


def test_fy_upd_020_the_next_update_renders_the_same_command():
    """FY-UPD-020: once the agent runs with those --device flags, Docker reports them in HostConfig.Devices; the next
    update command is the same shell line, with no node named on top (one with its own container path or
    permissions stays as given). The same for nodes given by hand to an agent before 1.4.5."""
    rep = report("nvidia")
    rep["container"]["nvidia_devices"] = list(NODES)
    first = plan(node(rep))["steps"][0]["command"]
    again = inspect("nvidia")
    again["HostConfig"]["Devices"] = _devices_given(NODES)
    rep2 = h.describe_container(again, image_inspect(), credential=CRED, nvidia_nodes=list(NODES))
    rep2["engine"] = "docker"
    assert rep2["container"]["devices"] == [{"host": d} for d in NODES]
    second = plan(node(rep2))["steps"][0]["command"]
    assert second == first == NVIDIA_COMMAND
    old = inspect("nvidia")
    old["HostConfig"]["Devices"] = _devices_given(NODES[:1] + ["/dev/nvidia0"]) + [
        {"PathOnHost": "/dev/nvidia1", "PathInContainer": "/dev/gpu1", "CgroupPermissions": "rwm"}]
    rep3 = h.describe_container(old, image_inspect(), credential=CRED)
    rep3["engine"] = "docker"
    third = plan(node(rep3))["steps"][0]["command"]
    assert update.NVIDIA_DEVICES_SHELL in third and "--device /dev/nvidiactl" not in third
    assert "--device /dev/nvidia0 " not in third and "--device /dev/nvidia1:/dev/gpu1 " in third


def test_fy_upd_021_device_lists_count_cdi_runtime_and_bad_paths():
    """FY-UPD-021: `--gpus "device=0,2"` passes the nodes the agent reported (the container has only those cards': the
    shell line would give it every card), and without a report says to add them; a count likewise; CDI devices get
    nothing more; `--runtime nvidia` without --gpus gets the shell line unless NVIDIA_VISIBLE_DEVICES names some cards;
    a reported path that is not an NVIDIA node is never used."""
    rep = report("nvidia")
    rep["container"].update(gpus="device=0,2", nvidia_devices=["/dev/nvidiactl", "/dev/nvidia-uvm", "/dev/nvidia0",
                                                                "/dev/nvidia2"])
    out = plan(node(rep))
    cmd = out["steps"][0]["command"]
    assert '--gpus \'"device=0,2"\' \\\n  --device /dev/nvidiactl \\\n  --device /dev/nvidia-uvm \\\n  ' \
           '--device /dev/nvidia0 \\\n  --device /dev/nvidia2 \\\n' in cmd
    assert "for d in" not in cmd and out["nvidia_devices"] == "listed"
    rep = report("nvidia")
    rep["container"]["gpus"] = "2"
    out = plan(node(rep))
    assert "for d in" not in out["steps"][0]["command"] and "--device" not in out["steps"][0]["command"]
    assert any("Add --device for /dev/nvidiactl" in n for n in out["notes"]) and out["nvidia_devices"] is None
    rep = report("nvidia")
    rep["container"].update(gpus=None, devices=[{"host": "nvidia.com/gpu=all"}])
    out = plan(node(rep))
    cmd = out["steps"][0]["command"]
    assert "--device nvidia.com/gpu=all" in cmd and "for d in" not in cmd and "/dev/nvidia" not in cmd
    assert out["nvidia_devices"] is None
    rep = report("nvidia")
    rep["container"].update(gpus=None, runtime="nvidia")
    cmd = plan(node(rep))["steps"][0]["command"]
    assert f"--runtime nvidia \\\n  {update.NVIDIA_DEVICES_SHELL} \\\n" in cmd
    rep["container"]["env"].append({"name": "NVIDIA_VISIBLE_DEVICES", "value": "all"})
    assert update.NVIDIA_DEVICES_SHELL in plan(node(rep))["steps"][0]["command"]
    rep["container"]["env"][-1]["value"] = "1"
    rep["container"]["nvidia_devices"] = ["/dev/nvidiactl", "/dev/nvidia1"]
    cmd = plan(node(rep))["steps"][0]["command"]
    assert "for d in" not in cmd and "--device /dev/nvidiactl \\\n  --device /dev/nvidia1 \\\n" in cmd
    rep = report("nvidia")
    rep["container"].update(gpus="device=0", nvidia_devices=["/dev/nvidia0; reboot", "/dev/sda", "/dev/nvidia/../sda",
                                                             "/dev/nvidia0", "/dev/nvidia0", 7])
    cmd = plan(node(rep))["steps"][0]["command"]
    assert cmd.count("--device ") == 1 and "--device /dev/nvidia0 \\" in cmd and "reboot" not in cmd
    assert "/dev/sda" not in cmd and ".." not in cmd


def test_fy_upd_022_the_agent_lists_its_nvidia_nodes(tmp_path):
    """FY-UPD-022: the NVIDIA device nodes in the container's /dev, control nodes first then by number, then (1.5.4)
    any other /dev/nvidia… character device by name; character devices only (nvidia-caps is a directory);
    collect() reports them with its container."""
    import os
    import stat as st

    dev = tmp_path / "dev"
    dev.mkdir()
    for name in ("nvidia10", "nvidia1", "nvidia-uvm-tools", "nvidiactl", "nvidia-modeset", "nvidia0", "nvidia-uvm",
                 "nvidia-caps", "nvidiafoo", "sda", "nvidia2"):
        (dev / name).write_text("")
    assert h.nvidia_devices(dev, is_device=lambda p: p.name not in ("nvidia2", "nvidia-caps")) == [
        str(dev / n) for n in ("nvidiactl", "nvidia-uvm", "nvidia-uvm-tools", "nvidia-modeset", "nvidia0", "nvidia1",
                               "nvidia10", "nvidiafoo")]
    assert h.nvidia_devices(dev) == []  # plain files are not devices
    assert h.nvidia_devices(tmp_path / "missing") == []
    root = _proc(tmp_path / "root", (FIX / "mountinfo.docker.txt").read_text())
    (root / "dev").mkdir()
    if os.geteuid() == 0:  # a real character device (/dev/null's numbers) under the name of one
        os.mknod(root / "dev" / "nvidiactl", st.S_IFCHR | 0o666, os.makedev(1, 3))

    def run(argv):
        data = inspect("nvidia") if argv[1] == "inspect" else image_inspect()
        return subprocess.CompletedProcess(argv, 0, json.dumps([data]), "")

    out = h.collect(engine_info={"ok": True, "engine": "docker"}, engine="docker", run=run, credential=CRED,
                    server=None, config_path=None, root=root)
    assert out["container"]["nvidia_devices"] == ([str(root / "dev" / "nvidiactl")] if os.geteuid() == 0 else [])


# ------------------------------------------------------------------ 1.5.4: the host's NVIDIA nodes, found when it runs
def _nvidia_nodes(gpus: int) -> list[str]:
    return ["/dev/nvidiactl", "/dev/nvidia-uvm", "/dev/nvidia-uvm-tools", "/dev/nvidia-modeset"] + [
        f"/dev/nvidia{i}" for i in range(gpus)]


def _nvidia_plan(gpus: int, *, extra: tuple[str, ...] = (), name: str = "gpu-box") -> dict:
    """An agent with `--gpus all` that was started with the 1.4.5 command: every node given with --device as well, and
    reported."""
    nodes = _nvidia_nodes(gpus) + list(extra)
    c = inspect("nvidia")
    c["HostConfig"]["Devices"] = _devices_given(_nvidia_nodes(gpus))
    rep = h.describe_container(c, image_inspect(), credential=CRED, nvidia_nodes=nodes)
    rep["engine"] = "docker"
    return plan(node(rep, name=name))


def test_fy_upd_023_one_command_for_every_nvidia_machine_whatever_its_gpu_count():
    """FY-UPD-023: an 8-GPU agent's update command has the shell line and no per-index --device; a 1-GPU and a 4-GPU
    agent get the very same command, so one command copied across a fleet fits every machine, and a GPU installed after
    the agent started is found when it runs. Everything else is as before: mounts, environment, image."""
    eight = _nvidia_plan(8)["steps"][0]["command"]
    assert eight == NVIDIA_COMMAND
    assert eight.count(update.NVIDIA_DEVICES_SHELL) == 1 and not re.search(r"--device /dev/nvidia[0-9]", eight)
    for gpus in (1, 4):
        assert _nvidia_plan(gpus)["steps"][0]["command"] == eight, gpus
    for flag in ("--restart always", "--network host", "-v forgeyard-agent:/var/lib/forgeyard-agent",
                 "-v /srv/forgeyard-models:/srv/forgeyard-models", "-e FORGEYARD_MODEL_CACHE=/srv/forgeyard-models",
                 '-e HF_TOKEN="$HF_TOKEN"'):
        assert f"  {flag} \\\n" in eight, flag


def test_fy_upd_024_a_reported_node_the_shell_would_not_find_is_kept_by_name():
    """FY-UPD-024: a node the agent reported that the shell line does not list (another /dev/nvidia… name, say an
    NVSwitch control node) is passed by name right after it, once, even when it was also given with --device before;
    a name the line's glob matches (/dev/nvidia0foo) is not named again."""
    out = _nvidia_plan(2, extra=("/dev/nvidia-nvswitchctl", "/dev/nvidia0foo"))
    cmd = out["steps"][0]["command"]
    assert f"{update.NVIDIA_DEVICES_SHELL} \\\n  --device /dev/nvidia-nvswitchctl \\\n" in cmd
    assert cmd.count("--device /dev/nvidia-nvswitchctl") == 1 and "--device /dev/nvidia0foo" not in cmd
    c = inspect("nvidia")
    c["HostConfig"]["Devices"] = _devices_given(["/dev/nvidia-nvswitchctl"])
    rep = h.describe_container(c, image_inspect(), credential=CRED, nvidia_nodes=["/dev/nvidia-nvswitchctl"])
    again = plan(node(rep))["steps"][0]["command"]
    assert again.count("--device /dev/nvidia-nvswitchctl") == 1
    from forgeyard.install.commands import nvidia_loop_finds

    assert all(nvidia_loop_finds(d) for d in _nvidia_nodes(12) + ["/dev/nvidia0foo"])
    assert not any(nvidia_loop_finds(d) for d in ("/dev/nvidia-nvswitchctl", "/dev/nvidia-caps", "/dev/nvidia0/x",
                                                   "/dev/nvidia", "/dev/sda"))


def _run_args(command: str, dev: Path, shell: str) -> list[str]:
    """The arguments `docker run` gets when the update command runs in `shell`, with the loop pointed at a stand-in
    /dev: sudo is a function that prints them (and does nothing for pull and rm)."""
    loop = update.NVIDIA_DEVICES_SHELL
    script = ('sudo() { [ "$2" = run ] && printf "%s\\n" "$@"; return 0; }\n'
              + command.replace(loop, loop.replace("/dev/", f"{dev}/")))
    r = subprocess.run([shell, "-c", script], capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


@pytest.mark.parametrize("shell", [s for s in ("/bin/sh", "/bin/bash") if Path(s).exists()])
def test_fy_upd_025_the_command_runs_and_expands_to_one_device_per_host_node(tmp_path, shell):
    """FY-UPD-025: the update command is valid shell (`sh -n`), and run over a stand-in /dev with 1, 4 and 8 GPUs it
    gives `docker run` one --device per node there, as separate words before the image, the control nodes first;
    a node the host lacks (nvidia-modeset, nvidia-uvm-tools) is skipped, a directory such as nvidia-caps is not a
    match of the line; the rest of the run is untouched. Plain words are what Docker records (HostConfig.Devices), so
    the nodes stay after the host's `systemctl daemon-reload` (#202)."""
    command = _nvidia_plan(8)["steps"][0]["command"]
    assert subprocess.run([shell, "-n", "-c", command], capture_output=True).returncode == 0
    for gpus in (1, 4, 8):
        dev = tmp_path / f"dev{gpus}"
        dev.mkdir()
        (dev / "nvidia-caps").mkdir()
        for n in ["nvidiactl", "nvidia-uvm"] + [f"nvidia{i}" for i in range(gpus)]:
            (dev / n).touch()
        args = _run_args(command, dev, shell)
        assert args[:2] == ["docker", "run"] and args[-1] == "docker.io/example/forgeyard-agent:1.4.2"
        pairs = [args[i + 1] for i, a in enumerate(args) if a == "--device"]
        assert pairs == [f"{dev}/nvidiactl", f"{dev}/nvidia-uvm"] + [f"{dev}/nvidia{i}" for i in range(gpus)], gpus
        assert args[args.index("--gpus") + 1] == "all" and args.index("--gpus") < args.index("--device")
        assert "-e" in args and "FORGEYARD_MODEL_CACHE=/srv/forgeyard-models" in args
    empty = tmp_path / "none"
    empty.mkdir()
    assert "--device" not in _run_args(command, empty, shell)


def test_fy_upd_026_amd_and_cpu_commands_are_unchanged():
    """FY-UPD-026: the 1.5.4 change touches NVIDIA agents only: an AMD agent keeps its /dev/kfd, /dev/dri and numeric
    group ids and a CPU agent its plain run, flag for flag, with no shell line and no NVIDIA note."""
    amd = plan(node(report("amd"), name="apu-box"))
    assert amd["nvidia_devices"] is None
    lines = amd["steps"][0]["command"].split(" \\\n")
    assert lines[3:9] == ["  --name forgeyard-agent", "  --restart always", "  --network host", "  --device /dev/kfd",
                          "  --device /dev/dri", "  --group-add 44"]
    assert "  --group-add 110" in lines and "for d in" not in amd["steps"][0]["command"]
    cpu = plan(node(report("cpu"), name="cpu-box"))
    assert cpu["nvidia_devices"] is None and "--device" not in cpu["steps"][0]["command"]
    assert "for d in" not in cpu["steps"][0]["command"]


def test_fy_upd_027_every_text_of_the_update_command_has_a_code_with_copy():
    """FY-UPD-027 (#417): every step title, the alternative's title, every note and the reason come with a code and
    its parameters, and each code has en and zh-TW copy in the console (machine.update.code.<code>), so a zh-TW
    reader sees no English sentence. `notes` and `title` stay as they were for older consoles."""
    web = Path(__file__).resolve().parents[1] / "web" / "src" / "i18n"
    copy = {lang: (web / lang / "machine.ts").read_text() for lang in ("en", "zh-TW")}
    nvidia = report("nvidia")
    nvidia["container"].update(gpus="device=0", nvidia_devices=[])
    odd = report("nvidia")
    odd["container"].update(hidden_args=["--join-token"])
    odd["container"]["mounts"].append({"type": "bind", "source": "/a:b", "target": "/c"})
    gone = report("cpu")
    gone["container"]["state_kept"] = False
    install = {"method": "install.sh", "known": True, "service": "forgeyard-agent.service"}
    plans = [plan(node(report("nvidia"))), plan(node(nvidia)), plan(node(odd)), plan(node(gone)),
             plan(node(report("amd"), name="apu-box", fetch_via="server")),
             plan(node(report("cpu")), image=images.agent_image("", "1.4.2", namespace="")),
             plan(node(install)), plan(node(install), server="http://srv:7860", fingerprint=None),
             plan(node({"method": "manual", "known": True, "checkout": "/srv/fy"})),
             plan(node({"method": "manual", "known": True})), plan(node(None)),
             plan(node({"method": "container", "known": False, "reason": "no engine"})),
             plan(node({"method": "mystery", "known": True}))]
    seen = set()
    for out in plans:
        steps = list(out["steps"]) + (out["alternative"]["steps"] if out["alternative"] else [])
        coded = [(s["code"], s["params"]) for s in steps]
        if out["alternative"]:
            coded.append((out["alternative"]["code"], out["alternative"]["params"]))
        assert len(out["note_codes"]) == len(out["notes"])
        coded += [(n["code"], n["params"]) for n in out["note_codes"]]
        if out["reason"]:
            coded.append((out["reason_code"], out["reason_params"]))
        for code, params in coded:
            seen.add(code)
            for lang, text in copy.items():
                line = re.search(rf'"machine\.update\.code\.{code}": "(.*)",', text)
                assert line, (lang, code)
                assert set(re.findall(r"\{(\w+)\}", line.group(1))) <= set(params), (lang, code, params)
            if "name" in params:
                assert params["name"] == out["name"]
    assert seen == {"build", "replace", "carry", "on", "carryFromReachable", "checkout", "noRegistry",
                    "exportSecrets", "leftOut", "nvidiaDevices", "hiddenArgs", "stateNotKept", "keepsRunningVolume",
                    "keepsRunning", "httpOnly", "installKeeps", "restartsService", "restartManual", "byHand",
                    "notReported", "agentSaid", "cannotDescribe"}
    held = plan(node(report("cpu"), name="cpu-box"))
    assert held["note_codes"][-1] == {"code": "keepsRunningVolume", "params": {"name": "cpu-box"}}
