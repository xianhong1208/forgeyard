"""The single-host install's files (1.6.7, #378): compose/compose.yaml read the way Compose reads it, and
compose/install.sh run against a stand-in `docker` (FY-ONEHOST-*). The server side of its join token is in
tests/test_single_host.py; CI runs the real thing with Docker (scripts/single_host_smoke.sh)."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

from forgeyard import __version__
from forgeyard.machines import store

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ROOT / "compose" / "compose.yaml"
INSTALL = ROOT / "compose" / "install.sh"
AGENTS = {"agent-cpu": "cpu", "agent-nvidia": "nvidia", "agent-amd": "amd"}
VAR = re.compile(r"\$\{([A-Z_]+)(:?[-?])?([^}]*)\}")


def compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text())


def test_fy_onehost_020_compose_services_profiles_and_startup_order():
    """FY-ONEHOST-020: the server and the CA copy always start; exactly one agent per profile; the agent starts only
    after the CA copy finished, which starts only once the server is healthy (its image's health check, not turned
    off here); everything that must survive a restart is a named volume."""
    doc = compose()
    services = doc["services"]
    assert set(services) == {"server", "ca", *AGENTS}
    assert "profiles" not in services["server"] and "profiles" not in services["ca"]
    for name, profile in AGENTS.items():
        assert services[name]["profiles"] == [profile], name
        assert services[name]["depends_on"] == {"ca": {"condition": "service_completed_successfully"}}, name
        assert services[name]["restart"] == "unless-stopped"
    assert services["ca"]["depends_on"] == {"server": {"condition": "service_healthy"}}
    assert "healthcheck" not in services["server"]
    assert "HEALTHCHECK" in (ROOT / "Dockerfile.server").read_text()
    assert services["server"]["restart"] == "unless-stopped" and services["ca"]["restart"] == "no"
    assert set(doc["volumes"]) == {"server-data", "agent-state", "ca"}
    assert "server-data:/data" in services["server"]["volumes"]


def test_fy_onehost_021_one_token_for_both_sides_and_no_secret_in_the_file():
    """FY-ONEHOST-021: the server's BOOTSTRAP_JOIN_TOKEN and the agent's FORGEYARD_JOIN_TOKEN are the same .env value,
    required to be set (Compose stops without .env instead of starting a server that takes no agent; an empty value,
written on purpose once the machine joined, turns it off); no token, credential,
    key or fingerprint is written in the file."""
    text = COMPOSE.read_text()
    services = compose()["services"]
    required = '${FORGEYARD_JOIN_TOKEN?'   # set (install.sh writes it); empty turns it off after the join
    assert services["server"]["environment"]["BOOTSTRAP_JOIN_TOKEN"].startswith(required)
    assert services["server"]["environment"]["PUBLIC_URL"].startswith("${PUBLIC_URL:?")
    for name in AGENTS:
        assert services[name]["environment"]["FORGEYARD_JOIN_TOKEN"].startswith(required), name
    assert not re.search(r"fy[jmk]_|sha256:|BEGIN |PASSWORD", text)
    for service in services.values():
        for key, value in (service.get("environment") or {}).items():
            if re.search(r"TOKEN|KEY|SECRET|PASSWORD", key):
                assert VAR.fullmatch(str(value)), (key, value)


def test_fy_onehost_022_the_agent_trusts_the_servers_ca_and_never_sees_its_key():
    """FY-ONEHOST-022: the agent pins the server's own CA from a file (as a fingerprint in a join command would),
    reaches the server on 127.0.0.1 (always in the server certificate), and gets only ca.crt: the CA copy mounts the
    server's data read-only and copies that one file; no agent mounts the server's data."""
    services = compose()["services"]
    ca = services["ca"]
    assert ca["command"] == ["cp", "/data/tls/ca.crt", "/ca/ca.crt"]
    assert "server-data:/data:ro" in ca["volumes"] and "ca:/ca" in ca["volumes"]
    assert ca["network_mode"] == "none"
    for name in AGENTS:
        agent = services[name]
        env = agent["environment"]
        assert env["FORGEYARD_SERVER"] == "https://127.0.0.1:${FORGEYARD_PORT:-7860}"
        assert env["FORGEYARD_CA_FILE"] == "/etc/forgeyard-ca/ca.crt"
        assert "ca:/etc/forgeyard-ca:ro" in agent["volumes"]
        assert not any(v.startswith("server-data") for v in agent["volumes"]), name
        assert agent["network_mode"] == "host"
    assert services["server"]["environment"]["PORT"] == "${FORGEYARD_PORT:-7860}"
    assert services["server"]["network_mode"] == "host"


def test_fy_onehost_023_agents_get_what_the_docker_run_on_the_machines_page_gives():
    """FY-ONEHOST-023: each agent has the Docker socket, its state volume and the model directory at the same path
    inside and outside; NVIDIA gets every GPU; AMD gets /dev/kfd, /dev/dri, the host's ROCm read-only and the video
    and render groups by number."""
    services = compose()["services"]
    model = "${FORGEYARD_MODEL_DIR:-/srv/forgeyard-models}"
    for name in AGENTS:
        agent = services[name]
        assert {"/var/run/docker.sock:/var/run/docker.sock", "agent-state:/var/lib/forgeyard-agent",
                f"{model}:{model}"} <= set(agent["volumes"]), name
        assert agent["environment"]["FORGEYARD_MODEL_CACHE"] == model
    assert services["agent-nvidia"]["deploy"]["resources"]["reservations"]["devices"] == [
        {"driver": "nvidia", "count": "all", "capabilities": ["gpu"]}]
    amd = services["agent-amd"]
    assert amd["devices"] == ["/dev/kfd", "/dev/dri"]
    assert "/opt/rocm:/opt/rocm:ro" in amd["volumes"]
    assert amd["group_add"] == ["${VIDEO_GID:-video}", "${RENDER_GID:-render}"]
    assert "devices" not in services["agent-cpu"] and "deploy" not in services["agent-cpu"]


def test_fy_onehost_024_images_are_this_version_of_both():
    """FY-ONEHOST-024: server and agent default to the same release, this one (the release PR moves them with the
    version, and the quick start downloads the files of that tag), and each can be replaced whole (a local build, a
    mirror)."""
    services = compose()["services"]
    assert services["server"]["image"] == f"${{FORGEYARD_SERVER_IMAGE:-docker.io/tonyhuang1101/forgeyard:{__version__}}}"
    assert services["ca"]["image"] == services["server"]["image"]
    for name in AGENTS:
        assert services[name]["image"] == \
            f"${{FORGEYARD_AGENT_IMAGE:-docker.io/tonyhuang1101/forgeyard-agent:{__version__}}}", name
    for guide in (ROOT / "docs" / "guide" / "quick-start.md", ROOT / "docs" / "guide" / "zh-TW" / "quick-start.md",
                  ROOT / "README.md", ROOT / "README.zh-TW.md"):
        urls = re.findall(r"https://raw\.githubusercontent\.com/xianhong1208/forgeyard/(\S+)/compose/(\S+)", guide.read_text())
        assert sorted(urls) == [(f"v{__version__}", "compose.yaml"), (f"v{__version__}", "install.sh")], (guide, urls)


# ------------------------------------------------------------------ install.sh, against a stand-in docker
FAKE_DOCKER = r"""#!/bin/sh
# Records each call; answers like a Docker with Compose, a healthy server and a connected agent.
echo "$*" >> "$FAKE_LOG"
case "$*" in
  "info --format"*) echo "${FAKE_RUNTIMES:-{\"runc\":{}}}" ;;
  "version --format"*) echo "${FAKE_DOCKER_VERSION:-27.3.1}" ;;
  info*|"compose version"*|"compose up -d") ;;
  "volume inspect "*) [ -n "${FAKE_VOLUME:-}" ] && [ "$3" = "$FAKE_VOLUME" ] || exit 1 ;;
  "compose ps -q server") echo c0ffee ;;
  inspect*) echo healthy ;;
  "compose logs server") echo "server-1 | INFO forgeyard: HTTPS with Forgeyard's own CA. CA fingerprint sha256:$(printf 'ab%.0s' $(seq 32))" ;;
  "compose logs agent-"*) echo "agent-1 | INFO forgeyard.agent: Connected to https://127.0.0.1:7860 as 'box'" ;;
  "compose exec -T server cat /data/secrets.json") echo '{"SETUP_TOKEN": "setup-abc"}' ;;
  *) echo "unexpected: $*" >&2; exit 9 ;;
esac
"""


@pytest.fixture()
def folder(tmp_path):
    """A download folder with compose.yaml and install.sh, and a PATH whose docker is the stand-in."""
    work = tmp_path / "forgeyard"
    work.mkdir()
    shutil.copy(COMPOSE, work / "compose.yaml")
    shutil.copy(INSTALL, work / "install.sh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    return work


def run(work: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    path = f"{work.parent / 'bin'}:{os.environ['PATH']}"
    return subprocess.run(["sh", str(work / "install.sh"), *args], capture_output=True, text=True, timeout=60,
                          env={"PATH": path, "HOME": str(work), "FAKE_LOG": str(work.parent / "calls"), **env})


def dotenv(work: Path) -> dict:
    return dict(line.split("=", 1) for line in (work / ".env").read_text().splitlines()
                if line and not line.startswith("#"))


def test_fy_onehost_025_install_writes_a_private_env_the_server_accepts(folder):
    """FY-ONEHOST-025: .env is mode 0600 and holds every value compose.yaml requires; its join token is one the
    server takes (the server's own check) and differs on each install; the join token is never printed, while the
    console address, the CA fingerprint and the setup token are."""
    r = run(folder, "--address", "192.0.2.10", "--gpu", "cpu", "--model-dir", "/srv/models")
    assert r.returncode == 0, r.stderr
    assert stat.S_IMODE((folder / ".env").stat().st_mode) == 0o600
    env = dotenv(folder)
    assert env["PUBLIC_URL"] == "https://192.0.2.10:7860" and env["FORGEYARD_PORT"] == "7860"
    assert env["COMPOSE_PROFILES"] == "cpu" and env["FORGEYARD_MODEL_DIR"] == "/srv/models"
    assert store._BOOTSTRAP_RE.match(env["FORGEYARD_JOIN_TOKEN"])
    required = {m.group(1) for m in VAR.finditer(COMPOSE.read_text()) if m.group(2) in (":?", "?")}
    assert required <= set(env), required - set(env)
    assert env["FORGEYARD_JOIN_TOKEN"] not in r.stdout + r.stderr
    assert "https://192.0.2.10:7860/setup" in r.stdout and "setup-abc" in r.stdout
    assert "sha256:" + "ab" * 32 in r.stdout
    calls = (folder.parent / "calls").read_text()
    assert "compose up -d" in calls and "compose logs agent-cpu" in calls
    other = folder.parent / "second"
    shutil.copytree(folder, other, ignore=shutil.ignore_patterns(".env"))
    assert run(other, "--address", "192.0.2.10", "--gpu", "cpu").returncode == 0
    assert dotenv(other)["FORGEYARD_JOIN_TOKEN"] != env["FORGEYARD_JOIN_TOKEN"]


@pytest.mark.parametrize("version, note", [("24.0.5", True), ("20.10.24", True), ("25.0.0", False), ("27.3.1", False),
                                           ("", False)])
def test_fy_onehost_031_install_says_why_docker_24_is_slower(folder, version, note):
    """FY-ONEHOST-031: Docker 24 and older run the install (measured on 24.0.5), but check the starting server every
    30 s: install.sh says so in one line and goes on; on Docker 25+ (or an unknown version) it says nothing."""
    r = run(folder, "--address", "192.0.2.10", "--gpu", "cpu", FAKE_DOCKER_VERSION=version)
    assert r.returncode == 0, r.stderr
    assert ("every 30 s" in r.stdout) is note
    assert (folder / ".env").exists()


def test_fy_onehost_026_install_never_overwrites_env(folder):
    """FY-ONEHOST-026: a second run in the same folder stops before touching .env or Docker: the token in .env is
    the one the server took, and a new one would stop the server's next start."""
    assert run(folder, "--address", "192.0.2.10", "--gpu", "cpu").returncode == 0
    before = (folder / ".env").read_bytes()
    (folder.parent / "calls").unlink()
    r = run(folder, "--address", "192.0.2.10", "--gpu", "cpu")
    assert r.returncode == 1 and ".env already exists" in r.stderr
    assert (folder / ".env").read_bytes() == before
    assert not (folder.parent / "calls").exists()


@pytest.mark.parametrize("args, message", [
    (["--gpu", "nvidia"], "NVIDIA Container Toolkit"),
    (["--gpu", "tpu"], "--gpu is auto, nvidia, amd or cpu"),
    (["--port", "78a0"], "--port must be a number"),
    (["--model-dir", "models"], "absolute path"),
    (["--model-dir", "/srv/my models"], "--model-dir may hold only"),
    (["--address", "host;rm"], "--address must be"),
])
def test_fy_onehost_027_install_refuses_bad_input_before_writing_anything(folder, args, message):
    """FY-ONEHOST-027: a value it cannot use, or NVIDIA asked for on a Docker that cannot give GPUs, stops it before
    .env exists."""
    r = run(folder, "--address", "192.0.2.10", *args)
    assert r.returncode == 1 and message in r.stderr, r.stderr
    assert not (folder / ".env").exists()


def test_fy_onehost_028_nvidia_profile_and_its_device_nodes(folder, tmp_path):
    """FY-ONEHOST-028: --gpu nvidia on a Docker with the NVIDIA runtime starts agent-nvidia; an existing
    compose.override.yaml is left alone."""
    (folder / "compose.override.yaml").write_text("# mine\n")
    r = run(folder, "--address", "192.0.2.10", "--gpu", "nvidia", FAKE_RUNTIMES='{"nvidia":{},"runc":{}}')
    assert r.returncode == 0, r.stderr
    assert dotenv(folder)["COMPOSE_PROFILES"] == "nvidia"
    assert (folder / "compose.override.yaml").read_text() == "# mine\n"
    assert "compose logs agent-nvidia" in (folder.parent / "calls").read_text()


def test_fy_onehost_030_install_refuses_a_server_volume_without_its_env(folder):
    """FY-ONEHOST-030: .env lost but the server's volume kept: a new .env would bring a new token, which that server
    refuses once its machine joined, so install.sh stops first and says how to go on (the project's own volume name,
    COMPOSE_PROJECT_NAME or forgeyard)."""
    r = run(folder, "--address", "192.0.2.10", "--gpu", "cpu", FAKE_VOLUME="forgeyard_server-data")
    assert r.returncode == 1 and "forgeyard_server-data exists, but .env does not" in r.stderr, r.stderr
    assert not (folder / ".env").exists()
    r = run(folder, "--address", "192.0.2.10", "--gpu", "cpu", FAKE_VOLUME="other_server-data",
            COMPOSE_PROJECT_NAME="other")
    assert r.returncode == 1 and "other_server-data" in r.stderr
    assert run(folder, "--address", "192.0.2.10", "--gpu", "cpu", FAKE_VOLUME="other_server-data").returncode == 0


def test_fy_onehost_029_install_sh_is_posix_and_shellcheck_clean():
    """FY-ONEHOST-029: POSIX sh like the agent's install.sh (dash, busybox); shellcheck in CI."""
    assert subprocess.run(["sh", "-n", str(INSTALL)]).returncode == 0
    text = INSTALL.read_text()
    assert text.startswith("#!/bin/sh\n") and "set -eu" in text
    for bashism in ("[[", "function ", "local ", "<(", "$'", "pipefail"):
        assert bashism not in text, bashism
    assert shutil.which("shellcheck"), "shellcheck is needed (CI runners have it; the push puts it on PATH)"
    r = subprocess.run(["shellcheck", "-s", "sh", str(INSTALL)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
