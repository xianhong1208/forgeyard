"""Shared pieces for the workload tests: specs, machines in the database, a fake docker CLI,
and a way to drive the agent's supervisor round by round."""

from __future__ import annotations

import asyncio
import json
import stat
import sys
import time
from pathlib import Path
from typing import Optional

from forgeyard.db import new_session, utcnow
from forgeyard.machines import store
from forgeyard.machines.messages import InventoryIn
from tests.leaks import cleanup as cleanup_world, world_dir  # noqa: F401 (the tests import them from here)
from tests.machines_helpers import SIM

PROCESS_OK = {"process": {"ok": True, "user": "nobody", "uid": 65534, "limits": "rlimit"},
              "container": {"ok": True, "engine": "docker", "nvidia": True, "gpu_mode": "gpus"}}


def fixture(name: str) -> dict:
    return json.loads((SIM / f"{name}.json").read_text())


def gpus_of(name: str) -> list[dict]:
    return [a for a in fixture(name)["accelerators"] if a["vendor"] != "cpu"]


def make_node(name: str = "box", inv: str = "nvidia-a100x8", *, status: str = "online", allowlist=None,
              runtime_info: Optional[dict] = None, features=("workloads",)) -> int:
    """A machine straight in the database, as if its agent had said hello (just now: the app's liveness
    sweep, every 2 s, takes an online machine never heard from offline, which made tests that took a few
    seconds on a busy CI machine fail with 409 "does not fit")."""
    db = new_session()
    try:
        _, node = store.create_node(db, name=name, hostname=name, agent_version="0.1.0", protocol=1, ip="10.0.0.9")
        data = fixture(inv)
        store.apply_inventory(db, node, InventoryIn.model_validate({"accelerators": data["accelerators"],
                                                                    "collectors": data["collectors"]}))
        node.status = status
        node.last_heartbeat_at = utcnow()
        node.features = list(features)
        node.runtime_info = PROCESS_OK if runtime_info is None else runtime_info
        node.runtimes = [k for k, v in node.runtime_info.items() if v.get("ok")]
        if allowlist is not None:
            keys = {a.index: a.key for a in node.accelerators if a.vendor != "cpu"}
            node.gpu_allowlist = [keys[i] for i in allowlist]
        db.commit()
        return node.id
    finally:
        db.close()


def service(name: str = "web", **over) -> dict:
    spec = {"name": name, "kind": "service",
            "runtime": {"type": "process", "command": "python3", "args": ["-m", "http.server", "${PORT}"]},
            "ports": [{"name": "http"}]}
    spec.update(over)
    return spec


def task(name: str = "job", script: str = "echo hi", **over) -> dict:
    spec = {"name": name, "kind": "task", "runtime": {"type": "process", "command": "sh", "args": ["-c", script]}}
    spec.update(over)
    return spec


def container(name: str = "box", image: str = "python:3.13-slim", **over) -> dict:
    spec = {"name": name, "kind": "service", "runtime": {"type": "container", "image": image,
                                                         "args": ["python", "-m", "http.server", "8000"]},
            "ports": [{"name": "http", "port": 8000}]}
    spec.update(over)
    return spec


# ------------------------------------------------------------------ the agent side
def replica(rid: str, spec: dict, *, generation: int = 1, gpus: Optional[list] = None, ordinal: int = 0) -> dict:
    """One entry of a desired message, normalised the way the server stores specs."""
    from forgeyard.workloads.spec import WorkloadSpec

    data = WorkloadSpec.model_validate(spec).model_dump(mode="json")
    return {"id": rid, "workload_id": 1, "workload": data["name"], "ordinal": ordinal, "generation": generation,
            "kind": data["kind"], "spec": data, "gpus": gpus or []}


def desired(*replicas: dict, revision: int = 0) -> dict:
    return {"v": 1, "type": "desired", "revision": revision, "replicas": list(replicas)}


async def converge(sup, until=None, timeout: float = 10.0, step: float = 0.05):
    """Run reconcile rounds (and wait for their operations) until `until(sup)` holds."""
    deadline = time.monotonic() + timeout
    while True:
        await sup.reconcile_once()
        await sup.settle()
        if until is None or until(sup):
            return
        if time.monotonic() > deadline:
            states = {r.id: (r.state, r.reason) for r in sup.records.values()}
            raise AssertionError(f"did not converge within {timeout} s: {states}")
        await asyncio.sleep(step)


def alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    try:
        st = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[-1].split()
    except OSError:
        return False
    return st[0] != "Z"


# ------------------------------------------------------------------ a fake docker CLI
FAKE_DOCKER = r'''#!PYTHON
"""A stand-in for the docker CLI: records every argv, keeps containers in state.json.
Calls can run at the same time (the agent starts replicas concurrently): one lock around it all,
as the real daemon serialises them."""
import fcntl, json, sys, uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "state.json"
CALLS = HERE / "calls.jsonl"
INFO = HERE / "info.json"
_lock = open(HERE / ".lock", "w")
fcntl.flock(_lock, fcntl.LOCK_EX)
args = sys.argv[1:]
with CALLS.open("a") as fh:
    fh.write(json.dumps(args) + "\n")
state = json.loads(STATE.read_text()) if STATE.exists() else {"containers": {}}
cs = state["containers"]

def save():
    STATE.write_text(json.dumps(state, indent=1))

def find(ref):
    for cid, c in cs.items():
        if ref in (cid, c["name"]) or (len(ref) >= 6 and cid.startswith(ref)):
            return cid, c
    return None, None

def find_image(ref):
    """A local image (state["images"]) by Id (with or without sha256:), repo:tag or repo@digest."""
    bare = ref.removeprefix("sha256:")
    for img in state.get("images", []):
        if bare == img["Id"].removeprefix("sha256:") or ref in img.get("RepoTags", []) \
                or ref in img.get("RepoDigests", []):
            return img
    return None

cmd = args[0] if args else ""
PODMAN = Path(sys.argv[0]).name == "podman"
DEFAULT_NETWORK = "podman" if PODMAN else "bridge"
nets = state.setdefault("networks", {})

def net_of(c):
    return (c["opts"].get("--network") or [DEFAULT_NETWORK])[0]

if cmd == "network":
    # 1.7 (#461): what the agent uses of `network`: create (with --opt and --label), inspect, rm, ls --filter label.
    # Docker's inspect says Driver/Options/Labels, Podman's driver/options/labels. state["podman_no_strict"]: a
    # netavark older than 1.7, which refuses isolate=strict.
    sub, rest = args[1], args[2:]
    if sub == "create":
        opts, labels, i = {}, {}, 0
        while rest[i].startswith("-"):
            k, v = rest[i], rest[i + 1]
            i += 2
            if k == "--opt":
                ok, ov = v.split("=", 1)
                if PODMAN and ok == "isolate" and (ov not in ("true", "strict", "false")
                                                   or (ov == "strict" and state.get("podman_no_strict"))):
                    print(f"Error: unsupported bridge network option isolate={ov}", file=sys.stderr)
                    sys.exit(125)
                opts[ok] = ov
            elif k == "--label":
                lk, lv = v.split("=", 1)
                labels[lk] = lv
        name = rest[i]
        if name in nets:
            print(f"Error response from daemon: network with name {name} already exists", file=sys.stderr)
            sys.exit(1)
        nets[name] = {"driver": "bridge", "options": opts, "labels": labels}
        save()
        print(uuid.uuid4().hex)
    elif sub == "inspect":
        n = nets.get(rest[0])
        if n is None:
            print(f"Error: network {rest[0]} not found", file=sys.stderr)
            sys.exit(1)
        if PODMAN:
            print(json.dumps([{"name": rest[0], **n}]))
        else:
            print(json.dumps([{"Name": rest[0], "Driver": n["driver"], "Options": n["options"], "Labels": n["labels"]}]))
    elif sub == "rm":
        name = rest[-1]
        if name not in nets:
            print(f"Error: unable to find network with name or ID {name}: network not found", file=sys.stderr)
            sys.exit(1)
        users = [c["name"] for c in cs.values() if net_of(c) == name]
        if users:
            print(f"Error: \"{name}\" has associated containers with it", file=sys.stderr)
            sys.exit(2)
        del nets[name]
        save()
        print(name)
    elif sub == "ls":
        k, v = rest[rest.index("--filter") + 1].removeprefix("label=").split("=", 1)
        print("\n".join(n for n, d in nets.items() if d["labels"].get(k) == v))
    else:
        print("fake docker: unsupported " + " ".join(args), file=sys.stderr)
        sys.exit(2)
elif cmd == "image" and args[1:2] == ["ls"]:
    # 1.4.1: `image ls -q --no-trunc`, the ids of the local images
    print("\n".join(img["Id"] for img in state.get("images", [])))
elif cmd == "save":
    # 1.4.1: `docker save NAME...`: the archive the image was loaded from (kept by `load`), written out in pieces;
    # state["save_fail_after"] (bytes): it fails part way, as an engine whose store broke does.
    import os, time
    names = [a for a in args[1:] if not a.startswith("-")]
    img = find_image(names[0]) if names else None
    if img is None or not (HERE / "saved" / (img["Id"].removeprefix("sha256:") + ".tar")).exists():
        print("Error response from daemon: reference does not exist", file=sys.stderr)
        sys.exit(1)
    data = (HERE / "saved" / (img["Id"].removeprefix("sha256:") + ".tar")).read_bytes()
    fail_after = state.get("save_fail_after")
    fcntl.flock(_lock, fcntl.LOCK_UN)  # a long save must not hold up the other calls
    out = sys.stdout.buffer
    for off in range(0, len(data), 65536):
        if fail_after is not None and off >= fail_after:
            out.flush()
            time.sleep(0.2)
            print("Error response from daemon: unexpected EOF", file=sys.stderr)
            sys.exit(1)
        out.write(data[off:off + 65536])
        if state.get("save_delay"):
            out.flush()
            time.sleep(state["save_delay"])
    out.flush()
elif cmd == "image" and args[1:2] == ["inspect"]:
    img = find_image(args[2])
    if img is None:
        print("Error response from daemon: No such image: " + args[2], file=sys.stderr)
        sys.exit(1)
    print(json.dumps([img]))
elif cmd == "info":
    print(INFO.read_text() if INFO.exists() else json.dumps({"ServerVersion": "27.0.0-fake",
          "Runtimes": {"runc": {}, "nvidia": {}}, "DefaultRuntime": "runc"}))
elif cmd == "run":
    NOVALUE = {"-d", "--rm", "--init", "-i", "-t"}
    i, opts, labels = 1, {}, {}
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        if a in NOVALUE:
            i += 1
            continue
        if "=" in a and a.startswith("--"):
            k, v = a.split("=", 1)
            i += 1
        else:
            k, v = a, args[i + 1]
            i += 2
        opts.setdefault(k, []).append(v)
        if k == "--label":
            lk, lv = v.split("=", 1)
            labels[lk] = lv
    image, rest = args[i], args[i + 1:]
    if "--rm" in args[1:i] and opts.get("--entrypoint") == ["python3"]:
        # 1.7 (#427): the agent's HIP free-memory probe. state["hip_probe"]: what it prints, its exit code and how
        # long it takes; without one, an image that has no python3.
        import time
        hp = state.get("hip_probe")
        (HERE / "hip_probes.jsonl").open("a").write(json.dumps(args) + "\n")
        if hp is None:
            print('exec: "python3": executable file not found in $PATH', file=sys.stderr)
            sys.exit(127)
        fcntl.flock(_lock, fcntl.LOCK_UN)
        time.sleep(hp.get("sleep", 0))
        print(hp.get("stdout", ""), end="")
        sys.exit(hp.get("code", 0))
    if state.get("offline") and find_image(image) is None:
        # an image that is not local, on a machine that cannot resolve the registry
        print(f"Unable to find image '{image}' locally", file=sys.stderr)
        print('docker: Error response from daemon: Get "https://ghcr.io/v2/": dial tcp: lookup ghcr.io: '
              "no such host.", file=sys.stderr)
        sys.exit(125)
    if image.startswith("fail/"):
        print("Error: pull access denied for " + image, file=sys.stderr)
        sys.exit(125)
    if image.startswith("credfail/") and image not in state.get("pulled", []):
        # not local, and the configured credential helper is broken (as under the agent)
        print(f"Unable to find image '{image}' locally", file=sys.stderr)
        print("docker: error getting credentials - err: exit status 255, out: ``", file=sys.stderr)
        sys.exit(125)
    env = {}
    for f in opts.get("--env-file", []):
        for line in Path(f).read_text().splitlines():
            k, _, v = line.partition("=")
            env[k] = v
    name = opts["--name"][0]
    net = (opts.get("--network") or [DEFAULT_NETWORK])[0]
    if net not in nets and net not in ("none", "host", DEFAULT_NETWORK):
        print(f"docker: Error response from daemon: network {net} not found.", file=sys.stderr)
        sys.exit(125)
    if find(name)[0]:
        print(f"Error: the container name {name} is already in use", file=sys.stderr)
        sys.exit(125)
    cid = uuid.uuid4().hex
    cs[cid] = {"name": name, "labels": labels, "status": "running", "exit": 0, "pid": 4242, "image": image,
               "args": rest, "opts": opts, "env": env, "logs": [f"{name} line {n}" for n in range(1, 6)]}
    save()
    print(cid)
elif cmd == "pull":
    # As `docker pull` without a terminal prints it: one line per layer step, no byte counts.
    import os, time
    image = args[-1]
    conf = os.environ.get("DOCKER_CONFIG")
    cfg = json.loads((Path(conf) / "config.json").read_text()) if conf else {"credsStore": "broken"}
    if image.startswith("credfail/") and ("credsStore" in cfg or "credHelpers" in cfg):
        print("Error response from daemon: error getting credentials - err: exit status 255, out: ``",
              file=sys.stderr)
        sys.exit(1)
    if state.get("offline"):
        print('Error response from daemon: Get "https://ghcr.io/v2/": dial tcp: lookup ghcr.io: no such host',
              file=sys.stderr)
        sys.exit(1)
    if image.startswith("fail/"):
        print("Error response from daemon: pull access denied for " + image + ", repository does not exist or "
              "may require 'docker login'", file=sys.stderr)
        sys.exit(1)
    script = state.get("pull_script") or [["a1b2c3d4e5f6: Pulling fs layer", 0], ["a1b2c3d4e5f6: Pull complete", 0]]
    state.setdefault("pulled", []).append(image)
    ref, at, digest = image.partition("@")
    name = ref.rsplit(":", 1)[0] if ":" in ref.rsplit("/", 1)[-1] else ref
    state.setdefault("images", []).append({"Id": "sha256:" + uuid.uuid4().hex * 2, "RepoTags": [] if at else [image],
                                           "RepoDigests": [name + "@" + digest] if at else []})
    save()
    fcntl.flock(_lock, fcntl.LOCK_UN)  # a slow pull must not hold up the other calls
    print(ref.rsplit(":", 1)[-1] + ": Pulling from " + name, flush=True)
    for line, delay in script:
        time.sleep(delay)
        print(line, flush=True)
    print("Status: Downloaded newer image for " + image, flush=True)
elif cmd == "load":
    # As Docker's classic store loads an archive (1.4, the image relay and uploads): the whole stream (gzip or
    # not) is read first, manifest.json is followed, each layer (compressed or not) is unpacked and checked
    # against the config's diff id, and the image Id is the config's digest.
    import gzip, hashlib, io, tarfile
    fcntl.flock(_lock, fcntl.LOCK_UN)  # reading the stream may take long
    data = sys.stdin.buffer.read()
    fcntl.flock(_lock, fcntl.LOCK_EX)
    state = json.loads(STATE.read_text()) if STATE.exists() else {"containers": {}}
    loads = HERE / "loads"
    loads.mkdir(exist_ok=True)
    (loads / f"{len(list(loads.iterdir()))}.tar").write_bytes(data)
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    def fail(msg):
        print(msg, file=sys.stderr)
        sys.exit(1)
    try:
        tar = tarfile.open(fileobj=io.BytesIO(data))
        members = {m.name.lstrip("./"): m for m in tar.getmembers()}
    except (tarfile.TarError, EOFError) as e:
        fail(f"Error processing tar file: {e}")
    def read(name):
        m = members.get(name)
        if m is None:
            fail(f"Error processing tar file: open /var/lib/docker/tmp/{name}: no such file or directory")
        return tar.extractfile(m).read()
    if "manifest.json" not in members:
        fail("Error processing tar file: open /var/lib/docker/tmp/manifest.json: no such file or directory")
    for entry in json.loads(read("manifest.json")):
        cbytes = read(entry["Config"])
        config = json.loads(cbytes)
        diff_ids = config["rootfs"]["diff_ids"]
        if len(diff_ids) != len(entry["Layers"]):
            fail("Error processing tar file: invalid manifest, layers length mismatch")
        for i, name in enumerate(entry["Layers"]):
            raw = read(name)
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            tarfile.open(fileobj=io.BytesIO(raw)).getmembers()  # a layer must be a tar
            got = "sha256:" + hashlib.sha256(raw).hexdigest()
            if got != diff_ids[i]:
                fail(f"Error processing tar file: invalid diffID for layer {i}: calculated {got}, expected {diff_ids[i]}")
        image_id = "sha256:" + hashlib.sha256(cbytes).hexdigest()
        (HERE / "saved").mkdir(exist_ok=True)  # 1.4.1: what `save` writes back
        (HERE / "saved" / (image_id.removeprefix("sha256:") + ".tar")).write_bytes(data)
        run_config = dict(config.get("config") or {})
        if state.get("load_alter"):  # an engine that is not what it says: other settings, another id
            run_config["Env"] = list(run_config.get("Env") or []) + ["ALTERED=1"]
            image_id = "sha256:" + hashlib.sha256(cbytes + b"altered").hexdigest()
        tags = [] if state.get("load_untagged") else list(entry.get("RepoTags") or [])
        for img in state.get("images", []):
            img["RepoTags"] = [t for t in img.get("RepoTags", []) if t not in tags]
        state["images"] = [img for img in state.get("images", []) if img["Id"] != image_id]
        state.setdefault("images", []).append({"Id": image_id, "RepoTags": tags, "RepoDigests": [],
                                               "Os": config.get("os"), "Architecture": config.get("architecture"),
                                               "RootFS": {"Type": "layers", "Layers": diff_ids}, "Config": run_config,
                                               "Size": len(data), "Created": config.get("created")})
        for t in tags:
            print("Loaded image: " + t)
        if not tags:
            print("Loaded image ID: " + image_id)
    save()
elif cmd == "tag":
    img = find_image(args[1])
    if img is None:
        print("Error response from daemon: No such image: " + args[1], file=sys.stderr)
        sys.exit(1)
    for other in state.get("images", []):
        other["RepoTags"] = [t for t in other.get("RepoTags", []) if t != args[2]]
    img.setdefault("RepoTags", []).append(args[2])
    save()
elif cmd == "inspect":
    if args[1] == "--format":
        cid, c = find(args[3])
        if not c:
            print("Error: No such object: " + args[3], file=sys.stderr)
            sys.exit(1)
        print(json.dumps({"Status": c["status"], "ExitCode": c["exit"], "Pid": c["pid"] if c["status"] == "running" else 0}))
    else:
        out = []
        for ref in args[1:]:
            cid, c = find(ref)
            if c:
                img = find_image(c["image"])
                out.append({"Id": cid, "Name": "/" + c["name"], "Config": {"Labels": c["labels"]},
                            "Image": img["Id"] if img else c["image"],
                            "NetworkSettings": {"Networks": {net_of(c): {}}}})
        print(json.dumps(out))
elif cmd == "ps":
    flt = args[args.index("--filter") + 1]
    if flt.startswith("ancestor="):
        # 1.4.2: every container (any state) made from that image
        img = find_image(flt.removeprefix("ancestor="))
        hits = [(cid, c) for cid, c in cs.items() if img is not None and (find_image(c["image"]) or {}).get("Id") == img["Id"]]
    else:
        k, v = flt.removeprefix("label=").split("=", 1)
        hits = [(cid, c) for cid, c in cs.items() if c["labels"].get(k) == v]
    if "--format" in args and args[args.index("--format") + 1] == "{{.Names}}":
        print("\n".join(c["name"] for _, c in hits))
    else:
        print("\n".join(cid if "--no-trunc" in args else cid[:12] for cid, _ in hits))
elif cmd == "rmi":
    # 1.4.2: as Docker removes images without -f: an id several tags share is refused; a tag is untagged, and the
    # image deleted with its last name, unless a container (any state) uses it; state["rmi_fail"] fails every call.
    if "-f" in args or "--force" in args:
        print("fake docker: rmi -f is never expected", file=sys.stderr)
        sys.exit(2)
    if state.get("rmi_fail"):
        print("Error response from daemon: " + state["rmi_fail"], file=sys.stderr)
        sys.exit(1)
    failed = False
    for name in args[1:]:
        img = find_image(name)
        if img is None:
            print("Error response from daemon: No such image: " + name, file=sys.stderr)
            failed = True
            continue
        by_id = name.removeprefix("sha256:") == img["Id"].removeprefix("sha256:")
        tags = img.get("RepoTags") or []
        users = [cid for cid, c in cs.items() if (find_image(c["image"]) or {}).get("Id") == img["Id"]]
        if by_id and len(tags) > 1:
            print(f"Error response from daemon: conflict: unable to delete {img['Id'][7:19]} (must be forced) - image "
                  "is referenced in multiple repositories", file=sys.stderr)
            failed = True
            continue
        if not by_id and len(tags) > 1:
            img["RepoTags"] = [t for t in tags if t != name]
            print("Untagged: " + name)
            continue
        if users:
            what = f'remove repository reference "{name}"' if not by_id else f"delete {img['Id'][7:19]}"
            print(f"Error response from daemon: conflict: unable to {what} (must force) - container {users[0][:12]} "
                  f"is using its referenced image {img['Id'][7:19]}", file=sys.stderr)
            failed = True
            continue
        for t in tags:
            print("Untagged: " + t)
        state["images"] = [i for i in state.get("images", []) if i["Id"] != img["Id"]]
        print("Deleted: " + img["Id"])
    save()
    sys.exit(1 if failed else 0)
elif cmd in ("stop", "kill"):
    cid, c = find(args[-1])
    if c:
        c["status"], c["exit"] = "exited", 143 if cmd == "stop" else 137
        save()
elif cmd == "rm":
    cid, c = find(args[-1])
    if c:
        del cs[cid]
        save()
elif cmd == "logs":
    cid, c = find(args[-1])
    n = int(args[args.index("--tail") + 1])
    print("\n".join(c["logs"][-n:]) if c else "")
else:
    print("fake docker: unsupported " + " ".join(args), file=sys.stderr)
    sys.exit(2)
'''


class FakeDocker:
    def __init__(self, root: Path, name: str = "docker"):
        """`name` "podman": the same CLI, with Podman's network behaviour (1.7, #461)."""
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / name
        self.path.write_text(FAKE_DOCKER.replace("#!PYTHON", "#!" + sys.executable))
        self.path.chmod(self.path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    def calls(self) -> list[list[str]]:
        f = self.root / "calls.jsonl"
        return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []

    def runs(self) -> list[list[str]]:
        return [c for c in self.calls() if c and c[0] == "run"]

    def state(self) -> dict:
        f = self.root / "state.json"
        return json.loads(f.read_text())["containers"] if f.exists() else {}

    def set(self, name: str, **fields) -> None:
        import fcntl

        f = self.root / "state.json"
        with open(self.root / ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = json.loads(f.read_text())
            for c in data["containers"].values():
                if c["name"] == name:
                    c.update(fields)
            f.write_text(json.dumps(data))

    def _update(self, change) -> None:
        import fcntl

        f = self.root / "state.json"
        with open(self.root / ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = json.loads(f.read_text()) if f.exists() else {"containers": {}}
            change(data)
            f.write_text(json.dumps(data))

    def load_image(self, item: dict) -> None:
        """An image in the local store, as `image inspect` shows it (Id, RepoTags, RepoDigests, ...)."""
        self._update(lambda data: data.setdefault("images", []).append(item))

    def pull_script(self, lines: list) -> None:
        """What the next pulls print, as [line, seconds to wait before it]: slow, or stalled, pulls."""
        self._update(lambda data: data.update(pull_script=lines))

    def pulls(self) -> list[list[str]]:
        return [c for c in self.calls() if c and c[0] == "pull"]

    def loads(self) -> list[bytes]:
        """Every archive `load` was given, in order (1.4)."""
        d = self.root / "loads"
        return [(d / f"{i}.tar").read_bytes() for i in range(len(list(d.iterdir())))] if d.exists() else []

    def images(self) -> list[dict]:
        f = self.root / "state.json"
        return json.loads(f.read_text()).get("images", []) if f.exists() else []

    def untagged_loads(self) -> None:
        """`load` keeps no tag (prints only the image id), as an engine that reads an archive's layout without
        its names does."""
        self._update(lambda data: data.update(load_untagged=True))

    def alter_loads(self) -> None:
        """`load` records a different run configuration than the archive's (an engine that is not what it says)."""
        self._update(lambda data: data.update(load_alter=True))

    def save_fails_after(self, n: int) -> None:
        """`save` writes `n` bytes, then fails (1.4.1)."""
        self._update(lambda data: data.update(save_fail_after=n))

    def slow_saves(self, seconds: float) -> None:
        """`save` waits this long after each 64 KiB (1.4.1)."""
        self._update(lambda data: data.update(save_delay=seconds))

    def rmi_fails(self, why: str) -> None:
        """`rmi` fails with this daemon error (1.4.2)."""
        self._update(lambda data: data.update(rmi_fail=why))

    def offline(self) -> None:
        """No registry: `run` of an image that is not local fails as a failed DNS lookup does."""
        self._update(lambda data: data.update(offline=True))

    def info(self, data: dict) -> None:
        (self.root / "info.json").write_text(json.dumps(data))

    def hip_probe(self, stdout: str = "", code: int = 0, sleep: float = 0) -> None:
        """What the agent's HIP free-memory probe (`run --rm --entrypoint=python3`) prints, its exit code, and how long
        it takes (1.7, #427)."""
        self._update(lambda data: data.update(hip_probe={"stdout": stdout, "code": code, "sleep": sleep}))

    def networks(self) -> dict:
        """{name: {driver, options, labels}} (1.7, #461)."""
        f = self.root / "state.json"
        return json.loads(f.read_text()).get("networks", {}) if f.exists() else {}

    def add_network(self, name: str, options: Optional[dict] = None, labels: Optional[dict] = None) -> None:
        """A network someone else made."""
        self._update(lambda data: data.setdefault("networks", {}).update(
            {name: {"driver": "bridge", "options": options or {}, "labels": labels or {}}}))

    def old_netavark(self) -> None:
        """Podman whose netavark predates isolate=strict (1.7)."""
        self._update(lambda data: data.update(podman_no_strict=True))

    def hip_probes(self) -> list[list[str]]:
        f = self.root / "hip_probes.jsonl"
        return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []


# ------------------------------------------------------------------ plain workloads (tests only)
def create_workload(client, spec: dict, *, by: Optional[str] = None) -> dict:
    """A plain workload (not a model deployment's), placed: what POST /api/workloads did on its success path until
    apps were removed in 1.5.3 (#89). Since then only tests make plain workloads, to exercise the workload engine
    model deployments run on. `by`: the username recorded as its creator (default: the first account).
    Returns {"workload": …} as GET /api/workloads/{id} shows it (with `client`, signed in)."""
    from sqlalchemy import select

    from forgeyard.db import User, Workload, Replica
    from forgeyard.workloads import placement, state as wstate
    from forgeyard.workloads.spec import WorkloadSpec

    s = WorkloadSpec.model_validate(spec)
    db = new_session()
    try:
        user = (db.scalar(select(User).where(User.username == by)) if by
                else db.scalar(select(User).order_by(User.id)))
        w = Workload(name=s.name, kind=s.kind, runtime=s.runtime_type, spec=s.model_dump(mode="json"),
                     desired_state="running", generation=1, owner_id=user.id if user else None,
                     created_by=user.username if user else by)
        db.add(w)
        db.flush()
        for i in range(s.replicas):
            w.replicas.append(Replica(ordinal=i, generation=1, state="pending", gpus=[], ports=[]))
        wstate.event(db, w, "created", f"Created by {w.created_by}.")
        db.commit()
        wid = w.id
        placement.place_and_poke(db)
    finally:
        db.close()
    if client is None:
        return {"workload": {"id": wid}}
    r = client.get(f"/api/workloads/{wid}")
    assert r.status_code == 200, r.text
    return {"workload": r.json()["workload"]}


def _caller(by: Optional[str]):
    from sqlalchemy import select

    from forgeyard.api.deps import Caller
    from forgeyard.db import User

    db = new_session()
    try:
        user = db.scalar(select(User).where(User.username == by)) if by else db.scalar(select(User).order_by(User.id))
        db.expunge(user)
    finally:
        db.close()
    return Caller(user=user, session=None, ip="127.0.0.1")


def stop_workload(workload_id: int, *, by: Optional[str] = None) -> dict:
    """Stop a plain workload the way its deployment's Stop does (forgeyard.api.workloads.stop_workload)."""
    from forgeyard.api import workloads as api

    db = new_session()
    try:
        return api.stop_workload(workload_id, _caller(by), db)
    finally:
        db.close()


def start_workload(workload_id: int, *, by: Optional[str] = None) -> dict:
    """Start a stopped plain workload again (forgeyard.api.workloads.start_workload)."""
    from forgeyard.api import workloads as api

    db = new_session()
    try:
        return api.start_workload(workload_id, _caller(by), db)
    finally:
        db.close()


def delete_workload(workload_id: int) -> None:
    """Delete a plain workload as DELETE /api/workloads/{id} did before 1.5.3: its machines' agents stop and forget its
    replicas (no longer desired), and whatever waited gets a try."""
    from forgeyard.db import Workload
    from forgeyard.machines.hub import hub
    from forgeyard.workloads import placement

    db = new_session()
    try:
        w = db.get(Workload, workload_id)
        nodes = {r.node_id for r in w.replicas if r.node_id is not None and not r.final}
        db.delete(w)
        db.commit()
        for node_id in nodes:
            hub.poke(node_id)
        placement.place_and_poke(db)
    finally:
        db.close()
