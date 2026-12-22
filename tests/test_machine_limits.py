"""Machine-side limits (1.7.1, #468; FY-MLIM-*): the images a machine runs, set in its agent's own settings
(`[workloads] allowed_images`, `allow_processes`), which the server can neither change nor get around. The agent
refuses whatever its list does not allow (a replica's start, a download, an uploaded image file), reports the list
in its hello, and the server keeps a deployment or workload off a machine that would refuse it, with the reason."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
import json
import tarfile

import pytest

from forgeyard.agent import config
from forgeyard.agent.workloads import archive
from forgeyard.agent.workloads.container import ContainerRuntime, ImageRefused
from forgeyard.agent.workloads.records import RecordStore
from forgeyard.agent.workloads.supervisor import Supervisor
from forgeyard.cli import build_parser
from forgeyard.machines.messages import HelloIn
from forgeyard.workloads.imagerules import CODE_IMAGE, CODE_PROCESS, Rules, check_entry, normalise, parse_report
from tests.image_helpers import build_image, docker_save
from tests.machines_helpers import connect, hello, joined, machine
from tests.test_relay_agent import CRED, FakeRelay
from tests.workload_helpers import PROCESS_OK, FakeDocker, container, converge, desired, make_node, replica, task

VLLM = "docker.io/vllm/*"


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------ names and patterns
@pytest.mark.parametrize("ref, full", [
    ("ubuntu", "docker.io/library/ubuntu:latest"),
    ("ubuntu:24.04", "docker.io/library/ubuntu:24.04"),
    ("vllm/vllm-openai:v0.9.1", "docker.io/vllm/vllm-openai:v0.9.1"),
    ("index.docker.io/vllm/vllm-openai", "docker.io/vllm/vllm-openai:latest"),
    ("GHCR.IO/ggml-org/llama.cpp:server", "ghcr.io/ggml-org/llama.cpp:server"),
    ("localhost:5000/eng", "localhost:5000/eng:latest"),
    ("localhost/eng:1", "localhost/eng:1"),
    ("ghcr.io/a/b@sha256:" + "A" * 64, "ghcr.io/a/b@sha256:" + "a" * 64),
])
def test_fy_mlim_001_references_are_read_as_docker_reads_them(ref, full):
    """FY-MLIM-001: a reference is matched in the form Docker reads it: docker.io and library/ when it names no
    registry, index.docker.io is docker.io, the registry host in lower case, :latest without a tag or digest."""
    assert normalise(ref) == full


def test_fy_mlim_002_what_a_list_allows():
    """FY-MLIM-002: `*` stays within one part of the name, `**` crosses parts; the whole reference must match; a
    short name the server sends matches its full form; a digest entry allows a reference pinned by that digest
    (whatever its name), and nothing else; no list allows everything."""
    d = "sha256:" + "ab" * 32
    rules = Rules.of([VLLM, "ghcr.io/ggml-org/**", d])
    allowed = ["vllm/vllm-openai:v0.9.1", "docker.io/vllm/vllm-openai:v0.9.1@sha256:" + "cd" * 32,
               "ghcr.io/ggml-org/llama.cpp:server-cuda", "ghcr.io/ggml-org/deep/er:1",
               f"evil.example/anything:1@{d}"]
    refused = ["docker.io/vllm/a/b:1", "docker.io/vllmx/vllm-openai:1", "ubuntu", "evil.example/vllm/vllm-openai:1",
               "docker.io/vllm", "evil.example/anything:1@sha256:" + "cd" * 32, "", "ghcr.io/ggml-orgx/a:1"]
    assert [r for r in allowed if not rules.allows_image(r)] == []
    assert [r for r in refused if rules.allows_image(r)] == []
    assert Rules().allows_image("anything/at:all") and Rules.of(None).problem("process", None) is None


def test_fy_mlim_003_entries_that_are_refused():
    """FY-MLIM-003: a pattern must name its registry (so it never means more than it says); a digest is sha256 and
    64 hex characters; no blanks or control characters."""
    assert check_entry(" docker.io/vllm/* ") == VLLM and check_entry("SHA256:" + "AB" * 32) == "sha256:" + "ab" * 32
    assert check_entry("localhost/x:*") == "localhost/x:*" and check_entry("**/vllm/*") == "**/vllm/*"
    for bad in ("vllm/*", "ubuntu", "ubuntu:*", "sha256:abc", "docker.io/a b", "", "docker.io/\x00"):
        with pytest.raises(ValueError):
            check_entry(bad)


# ------------------------------------------------------------------ the agent's settings
def _line(text: str, key: str) -> list[str]:
    """What `agent config` says for one setting, word by word (the columns are padded)."""
    return next(line.split()[1:] for line in text.splitlines() if line.split()[:1] == [key])


def _args(*argv: str):
    return build_parser().parse_args(["agent", *argv])


def test_fy_mlim_004_settings_from_the_file_the_environment_and_flags(tmp_path):
    """FY-MLIM-004: allowed_images and allow_processes come from the file, the environment (comma-separated) or
    flags (repeatable), the first of flag, environment, file; `agent config` shows them and where they came from;
    not set, it says every image is allowed."""
    path = tmp_path / "agent.toml"
    path.write_text('[workloads]\nallowed_images = ["docker.io/vllm/*"]\nallow_processes = true\n')
    args = _args("--config", str(path))
    res = config.resolve(args, env={})
    assert args.allowed_image == [VLLM] and args.allow_processes is True
    assert res.source("workloads.allowed_images") == "file"
    text = config.describe(res)
    assert _line(text, "workloads.allowed_images") == [VLLM, "(file)"]
    args = _args("--config", str(path))
    res = config.resolve(args, env={"FORGEYARD_ALLOWED_IMAGES": "ghcr.io/a/*, sha256:" + "ab" * 32,
                                    "FORGEYARD_ALLOW_PROCESSES": "false"})
    assert args.allowed_image == ["ghcr.io/a/*", "sha256:" + "ab" * 32] and args.allow_processes is False
    assert res.source("workloads.allowed_images") == "env FORGEYARD_ALLOWED_IMAGES"
    args = _args("--config", str(path), "--allowed-image", "quay.io/x/*", "--allowed-image", "quay.io/y/*")
    res = config.resolve(args, env={"FORGEYARD_ALLOWED_IMAGES": "ghcr.io/a/*"})
    assert args.allowed_image == ["quay.io/x/*", "quay.io/y/*"] and res.source("workloads.allowed_images") == "flag"
    args = _args()
    res = config.resolve(args, env={})
    assert args.allowed_image is None and args.allow_processes is False
    assert _line(config.describe(res), "workloads.allowed_images") == ["-", "(every", "image)", "(default)"]


def test_fy_mlim_005_settings_that_are_refused(tmp_path):
    """FY-MLIM-005: a short name, a bad digest, an empty list (which would read as "every image") and more than 64
    entries are refused at start, each with its setting named."""
    cases = {'allowed_images = ["vllm/*"]': "[workloads] allowed_images wants a full image name",
             'allowed_images = ["sha256:12"]': "[workloads] allowed_images has a digest",
             "allowed_images = []": "[workloads] allowed_images is empty",
             "allowed_images = [" + ",".join(f'"docker.io/a/{i}"' for i in range(65)) + "]": "at most 64"}
    for line, said in cases.items():
        path = tmp_path / "agent.toml"
        path.write_text(f"[workloads]\n{line}\n")
        with pytest.raises(config.ConfigError) as e:
            config.resolve(_args("--config", str(path)), env={})
        assert said in str(e.value), (line, str(e.value))
    with pytest.raises(config.ConfigError) as e:
        config.resolve(_args("--allowed-image", "ubuntu"), env={})
    assert "--allowed-image wants a full image name" in str(e.value)
    with pytest.raises(config.ConfigError) as e:
        config.resolve(_args(), env={"FORGEYARD_ALLOWED_IMAGES": "ubuntu:*"})
    assert "FORGEYARD_ALLOWED_IMAGES wants a full image name" in str(e.value)


# ------------------------------------------------------------------ what the agent reports
def test_fy_mlim_006_the_hello_carries_the_limits(tmp_path, monkeypatch):
    """FY-MLIM-006: the hello's runtime_info says the limits: the list and whether processes run; "workloads":
    false for an agent started with --no-workloads; no list, nothing but "workloads": true."""
    from forgeyard.agent.client import Agent
    from forgeyard.agent.inventory import SIMULATION_ENV, SimulatedInventory

    monkeypatch.setenv(SIMULATION_ENV, "1")
    inv = SimulatedInventory("nvidia-rtx4090x2")

    def limits(rules, workloads=True):
        sup = Supervisor(tmp_path / "state", {}, tick=0.05, rules=rules) if workloads else None
        return Agent("http://127.0.0.1:9", CRED, inv, supervisor=sup).hello(inv.full())["runtime_info"]["limits"]

    assert limits(Rules.of([VLLM])) == {"workloads": True, "images": [VLLM], "processes": False}
    assert limits(Rules.of([VLLM], True)) == {"workloads": True, "images": [VLLM], "processes": True}
    assert limits(None) == {"workloads": True}
    assert limits(None, workloads=False) == {"workloads": False}


def test_fy_mlim_007_the_server_reads_the_report_never_as_fewer_limits():
    """FY-MLIM-007: the server keeps the report; an entry it cannot read is left out but the list stays (an empty
    list is still a list: nothing allowed); a report of another shape is dropped; the rest of the hello is kept."""
    msg = hello(runtime_info={**PROCESS_OK, "limits": {"workloads": True, "images": [VLLM, "bad name", 7],
                                                       "processes": "yes"}})
    got = HelloIn.model_validate(msg).runtime_info
    assert got["limits"] == {"workloads": True, "images": [VLLM], "processes": False}
    assert got["process"] == PROCESS_OK["process"]
    assert parse_report({"workloads": True, "images": ["bad"]}) == {"workloads": True, "images": [], "processes": False}
    assert Rules.of([]).allows_image("docker.io/vllm/x:1") is False
    for odd in ("x", {"images": [VLLM]}, {"workloads": "yes"}):
        assert "limits" not in HelloIn.model_validate(hello(runtime_info={"limits": odd})).runtime_info


def test_fy_mlim_008_the_machine_shows_what_its_agent_reported(owner):
    """FY-MLIM-008: over the agent's connection: the machine's runtime_info.limits is what the hello said; a new
    hello without a list (the agent restarted without one) takes it away."""
    j = joined(owner)
    with connect(owner, j["credential"]) as ws:
        ws.send_json(hello(features=["workloads"], runtimes=["process", "container"],
                           runtime_info={**PROCESS_OK, "limits": {"workloads": True, "images": [VLLM]}}))
        assert ws.receive_json()["type"] == "welcome"
        m = machine(owner, j["node_id"])
        assert m["runtime_info"]["limits"] == {"workloads": True, "images": [VLLM], "processes": False}
    with connect(owner, j["credential"]) as ws:
        ws.send_json(hello(features=["workloads"], runtimes=["process", "container"], runtime_info=PROCESS_OK))
        assert ws.receive_json()["type"] == "welcome"
        assert "limits" not in machine(owner, j["node_id"])["runtime_info"]


# ------------------------------------------------------------------ the server keeps work off a machine that refuses it
def _pending(c, spec) -> dict:
    from tests.workload_helpers import create_workload

    return create_workload(c, spec)["workload"]["replica_list"][0]


def test_fy_mlim_009_workloads_are_placed_only_where_the_machine_allows_them(owner):
    """FY-MLIM-009: a container workload whose image the machine's list does not allow, and a process workload on
    a machine whose list does not allow processes, are not placed there, with the reason; an allowed image is."""
    make_node("limited", runtime_info={**PROCESS_OK, "limits": {"workloads": True, "images": ["docker.io/library/python:*"]}})
    refused = _pending(owner, container("other", image="ghcr.io/acme/tool:1"))
    assert refused["machine"] is None
    assert ("this machine runs only the images its own settings allow (allowed_images); ghcr.io/acme/tool:1 is not "
            "one of them") in refused["reason"]
    proc = _pending(owner, task("job"))
    assert proc["machine"] is None and "runs no process workloads" in proc["reason"]
    assert _pending(owner, container("ok", image="python:3.13-slim"))["machine"]["name"] == "limited"


def test_fy_mlim_018_a_hardware_only_machine_says_so_where_it_is_left_out(owner):
    """FY-MLIM-018: an agent started with --no-workloads (it reports "workloads": false) is left out of workloads and
    deployments with that reason, not with "update the agent"."""
    from tests.test_scheduler import seed_catalog

    seed_catalog()
    make_node("hw", runtime_info={"limits": {"workloads": False}}, features=())
    assert "only reports hardware" in _pending(owner, container("x"))["reason"]
    r = owner.post("/api/deployments/estimate", json={"name": "g", "model": "qwen3-1.7b-gguf", "recipe": "llama-cpp"})
    assert "only reports hardware" in r.json()["placement"]["machines"][0]["reason"]


def test_fy_mlim_010_processes_too_when_the_machine_allows_them(owner):
    """FY-MLIM-010: allow_processes: process workloads are placed there again (the image list still holds)."""
    make_node("limited", runtime_info={**PROCESS_OK, "limits": {"workloads": True, "images": [VLLM],
                                                                 "processes": True}})
    assert _pending(owner, task("job"))["machine"]["name"] == "limited"
    assert _pending(owner, container("other", image="ghcr.io/acme/tool:1"))["machine"] is None


def test_fy_mlim_011_a_deployment_skips_a_machine_that_would_refuse_its_image(owner):
    """FY-MLIM-011: the placement of a deployment says why a machine is left out (the variant and the machine's
    limit), and the machine fits again once its list allows the recipe's image."""
    from tests.test_advisor import edit
    from forgeyard.db import Node
    from tests.test_scheduler import MODELS, seed_catalog

    seed_catalog()
    limited = {**PROCESS_OK, "limits": {"workloads": True, "images": ["docker.io/vllm/*"]}}
    nid = make_node("a100", "nvidia-a100x8", features=MODELS, runtime_info=limited)

    def estimate():
        r = owner.post("/api/deployments/estimate", json={"name": "g", "model": "qwen3-1.7b-gguf",
                                                           "recipe": "llama-cpp", "params": {"gpus": 1}})
        assert r.status_code == 200, r.text
        return r.json()["placement"]

    held = estimate()
    assert held["fits"] is False
    reason = held["machines"][0]["reason"]
    assert "cuda: this machine runs only the images its own settings allow (allowed_images); ghcr.io/ggml-org/" in reason
    edit(Node, nid, runtime_info={**limited, "limits": {"workloads": True, "images": ["ghcr.io/ggml-org/*"]}})
    assert estimate()["fits"] is True


# ------------------------------------------------------------------ the agent refuses whatever the server sends
def test_fy_mlim_012_the_agent_refuses_a_start_its_list_does_not_allow(tmp_path):
    """FY-MLIM-012: a server that ignores the limits (an older one, or a compromised one) sends a container with
    another image and a process workload: neither starts, nothing is pulled or run, each ends "failed" for good
    (never retried) with its reason and code in the status; an allowed image starts as before."""
    from forgeyard.agent.workloads.process import ProcessRuntime

    fake = FakeDocker(tmp_path / "bin")
    rules = Rules.of(["docker.io/library/python:*"])
    rt = ContainerRuntime(RecordStore(tmp_path / "state"), agent_id="agent-1", engine=str(fake.path), rules=rules)
    proc_rt = ProcessRuntime(RecordStore(tmp_path / "state"), tmp_path / "work", limits="rlimit")

    async def scenario():
        sup = Supervisor(tmp_path / "state", {"container": rt, "process": proc_rt}, tick=0.05, port_range=(32100, 32110),
                         rules=rules)
        sup.set_desired(desired(replica("bad0000000000001", container(image="ghcr.io/evil/miner:1")),
                                replica("bad0000000000002", task()),
                                replica("good000000000001", container())))
        await converge(sup, lambda s: all(r.final or r.state == "running" for r in s.records.values())
                       and len(s.records) == 3)
        for _ in range(3):
            await converge(sup)
        return sup

    sup = asyncio.run(scenario())
    bad, proc, good = (sup.records[i] for i in ("bad0000000000001", "bad0000000000002", "good000000000001"))
    assert (bad.state, bad.final, bad.code) == ("failed", True, CODE_IMAGE) and "ghcr.io/evil/miner:1" in bad.reason
    assert (proc.state, proc.final, proc.code) == ("failed", True, CODE_PROCESS)
    assert bad.attempt + bad.restarts == 0 and good.state == "running"
    assert [c for c in fake.calls() if "ghcr.io/evil/miner:1" in c] == []
    assert len(fake.runs()) == 1
    report = {e["id"]: e for e in sup.take_report()["replicas"]}
    assert report["bad0000000000001"]["code"] == CODE_IMAGE and report["bad0000000000002"]["code"] == CODE_PROCESS
    assert "code" not in report["good000000000001"]


def test_fy_mlim_013_downloads_and_pulls_refuse_it_too(tmp_path):
    """FY-MLIM-013: "Download to…" (ensure_image) refuses an image the list does not allow before any pull or
    relay; an allowed one is pulled."""
    from forgeyard.agent.workloads.runtime import StartError

    fake = FakeDocker(tmp_path / "bin")
    rt = ContainerRuntime(RecordStore(tmp_path / "state"), agent_id="a", engine=str(fake.path),
                          rules=Rules.of(["docker.io/library/python:*"]))
    with pytest.raises(StartError) as e:
        rt.ensure_image("ghcr.io/evil/miner:1", None)
    assert isinstance(e.value, ImageRefused) and "allowed_images" in str(e.value)
    assert [c for c in fake.calls() if "ghcr.io/evil/miner:1" in " ".join(c)] == []
    rt.ensure_image("python:3.13-slim", None)
    assert any("python:3.13-slim" in " ".join(c) for c in fake.calls())


# ------------------------------------------------------------------ uploaded image files: by digest only
def _upload(tmp_path, data: bytes, rules: Rules):
    """`data` loaded as an uploaded file through a fake relay into a fake docker: (images, fake)."""
    upload = "/agent/v1/image-upload/" + "t" * 32
    relay = FakeRelay({upload: data})
    fake = FakeDocker(tmp_path / "bin")
    rt = ContainerRuntime(RecordStore(tmp_path / "state"), agent_id="a", engine=str(fake.path), rules=rules)
    try:
        return rt.load_upload(relay.client().open(upload), len(data)), fake
    finally:
        relay.close()


def test_fy_mlim_014_an_upload_loads_only_with_a_listed_digest(tmp_path):
    """FY-MLIM-014: a `docker save` file (plain and gzip) loads when its image's config digest (its Id) is listed;
    a pattern that matches the name the file gives itself is not enough, and then nothing is loaded at all (the
    engine is stopped before the archive's end)."""
    img = build_image()
    p = img.platforms["amd64"]
    for compress in (False, True):
        saved = docker_save(img, compress=compress)
        found, fake = _upload(tmp_path / f"ok{compress}", saved, Rules.of([p.config_digest]))
        assert [i["id"] for i in found] == [p.config_digest] and fake.loads() == [saved]
        with pytest.raises(ImageRefused) as e:
            _upload(tmp_path / f"no{compress}", saved, Rules.of(["ghcr.io/acme/*"]))
        assert p.config_digest in str(e.value)
        assert FakeDocker(tmp_path / f"no{compress}" / "bin").loads() == []
    found, fake = _upload(tmp_path / "free", docker_save(img), Rules())
    assert found and fake.loads()  # no list: as before


def _oci(img, arch="amd64", *, index_digest=True) -> tuple[bytes, str]:
    """An OCI layout archive (Podman's oci-archive, Docker's own `docker save` since 25) with an index over the
    platform's manifest: (the tar, the index's digest)."""
    p = img.platforms[arch]
    inner = {"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json",
             "manifests": [{"digest": p.manifest_digest, "size": len(p.manifest),
                            "mediaType": "application/vnd.oci.image.manifest.v1+json"}]}
    inner_bytes = json.dumps(inner).encode()
    outer = {"schemaVersion": 2, "manifests": [{"digest": digest(inner_bytes), "size": len(inner_bytes)}]}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        def add(name, data):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for d in p.layers:
            add(f"blobs/sha256/{d[7:]}", img.blobs[d])
        add(f"blobs/sha256/{p.config_digest[7:]}", p.config)
        add(f"blobs/sha256/{p.manifest_digest[7:]}", p.manifest)
        add(f"blobs/sha256/{digest(inner_bytes)[7:]}", inner_bytes)
        add("index.json", json.dumps(outer).encode())
        add("manifest.json", json.dumps([{"Config": f"blobs/sha256/{p.config_digest[7:]}", "RepoTags": [img.name],
                                          "Layers": [f"blobs/sha256/{d[7:]}" for d in p.layers]}]).encode())
    return buf.getvalue(), digest(inner_bytes)


def test_fy_mlim_015_manifest_and_index_digests_count_when_the_file_proves_them(tmp_path):
    """FY-MLIM-015: in an OCI layout archive the manifest's and the index's digests (what a registry shows) prove
    the image too, each only when the blob's bytes hash to its name; a manifest.json that names a config the file
    lacks proves nothing."""
    img = build_image()
    p = img.platforms["amd64"]
    data, index = _oci(img)
    for listed in (p.manifest_digest, index, p.config_digest):
        prover = archive.Prover(io.BytesIO())
        prover.write(data)
        assert listed in prover.finish({listed})[p.config_digest]
    # The manifest blob's bytes changed: its name no longer proves anything.
    forged = data.replace(p.manifest, p.manifest.replace(b'"schemaVersion"', b'"schemaversion"'))
    prover = archive.Prover(io.BytesIO())
    prover.write(forged)
    with pytest.raises(archive.ArchiveRefused):
        prover.finish({p.manifest_digest})
    with pytest.raises(archive.ArchiveRefused) as e:
        prover = archive.Prover(io.BytesIO())
        prover.write(_tar({"manifest.json": json.dumps([{"Config": "missing.json"}]).encode()}))
        prover.finish({p.config_digest})
    assert "no image could be found" in str(e.value)


def _tar(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_fy_mlim_016_the_archives_end_is_held_back_until_it_is_allowed(tmp_path):
    """FY-MLIM-016: fed in small pieces, everything but the archive's end reaches the engine before the check; the
    end only once allowed (the engine gets the whole file), never when refused. The same for a gzip file: the
    compressed bytes that end it are held."""
    import zlib

    img = build_image()
    p = img.platforms["amd64"]
    plain = docker_save(img)
    with tarfile.open(fileobj=io.BytesIO(plain)) as tar:
        tar.getmembers()
        end = tar.offset  # where the end-of-archive blocks start
    assert plain[end:end + 1024] == bytes(1024)
    for data in (plain, gzip.compress(plain, mtime=0)):
        for allowed in (True, False):
            out = io.BytesIO()
            prover = archive.Prover(out)
            for i in range(0, len(data), 333):
                prover.write(data[i:i + 333])
            before = out.getvalue()
            assert data.startswith(before)
            if data[:2] != b"\x1f\x8b":
                assert len(before) == end  # every member went on, the end did not
            else:
                # What the engine got decompresses to less than a whole end block.
                assert end - 333 * 8 < len(zlib.decompressobj(31).decompress(before)) < end + 512
            if allowed:
                prover.finish({p.config_digest})
                assert out.getvalue() == data
            else:
                with pytest.raises(archive.ArchiveRefused):
                    prover.finish({"sha256:" + "0" * 64})
                assert out.getvalue() == before


def test_fy_mlim_017_a_file_that_hides_another_image_is_refused(tmp_path):
    """FY-MLIM-017: tricks a file could play are refused: a second gzip member with another image after an allowed
    one (engines read every member), a later manifest.json that replaces the first, and compression the agent
    cannot read (bzip2, xz, zstd)."""
    good, other = build_image(), build_image(name="ghcr.io/acme/other:1")
    allowed = {good.platforms["amd64"].config_digest}
    first = docker_save(good)
    end = len(first.rstrip(b"\0"))
    end += (-end) % 512
    second = docker_save(other)
    two_members = gzip.compress(first[:end], mtime=0) + gzip.compress(second, mtime=0)
    prover = archive.Prover(io.BytesIO())
    prover.write(two_members)
    with pytest.raises(archive.ArchiveRefused):
        prover.finish(allowed)
    # The same tar, then another manifest.json (and that image's config) after the first: the last one counts.
    oc = other.platforms["amd64"]
    swapped = _tar({f"{good.platforms['amd64'].config_digest[7:]}.json": good.platforms["amd64"].config,
                    "manifest.json": json.dumps([{"Config": f"{good.platforms['amd64'].config_digest[7:]}.json"}]).encode(),
                    f"{oc.config_digest[7:]}.json": oc.config,
                    "./manifest.json": json.dumps([{"Config": f"{oc.config_digest[7:]}.json"}]).encode()})
    prover = archive.Prover(io.BytesIO())
    prover.write(swapped)
    with pytest.raises(archive.ArchiveRefused) as e:
        prover.finish(allowed)
    assert oc.config_digest in str(e.value)
    for magic in (b"BZh91AY", b"\xfd7zXZ\x00\x00", b"\x28\xb5\x2f\xfd\x00\x00"):
        with pytest.raises(archive.ArchiveRefused):
            archive.Prover(io.BytesIO()).write(magic + b"\0" * 600)
