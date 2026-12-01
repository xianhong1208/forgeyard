"""What the images and CI install is pinned (1.6.5; FY-SUPPLY-*). A release built from this repository takes nothing
that PyPI or a tag happens to point at on the day: the agent image installs its Python packages from the hash-pinned
files install.sh uses, uv is installed from a hash-pinned file everywhere, and every action is pinned by commit.
The agent image's CI smoke test checks the built image's packages against the same files."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
DOCKERFILES = [ROOT / "Dockerfile.agent", ROOT / "Dockerfile.server", ROOT / "images" / "vision" / "Dockerfile"]


def pip_installs(text: str) -> list[str]:
    """Each `pip install …` command, continuation lines joined."""
    joined = re.sub(r"\\\n\s*", " ", text)
    return [m.group(0) for m in re.finditer(r"pip install[^\n&|;]*", joined)]


def test_fy_supply_001_the_agent_image_installs_only_hash_pinned_packages():
    """FY-SUPPLY-001: Dockerfile.agent installs the agent's dependencies with --require-hashes from
    agent-requirements.txt and -nvidia.txt (kept equal to uv.lock by FY-INST-020), and its own wheel with --no-deps;
    no pip install there leaves dependencies to PyPI's newest."""
    text = (ROOT / "Dockerfile.agent").read_text()
    installs = pip_installs(text)
    deps = [c for c in installs if "-r " in c]
    assert len(deps) == 1 and "--require-hashes" in deps[0] and "--only-binary=:all:" in deps[0]
    assert "agent-requirements.txt" in deps[0] and "agent-requirements-nvidia.txt" in deps[0]
    wheel = [c for c in installs if ".whl" in c]
    assert len(wheel) == 1 and "--no-deps" in wheel[0]
    assert set(installs) == set(deps) | set(wheel)


def test_fy_supply_002_uv_is_installed_from_its_pinned_hashes_everywhere():
    """FY-SUPPLY-002: every workflow and Dockerfile that installs uv with pip does so with --require-hashes from
    scripts/uv-requirements.txt (the Dockerfile copies it in), which pins one version with a SHA-256 per file."""
    found = 0
    for path in [*WORKFLOWS, *DOCKERFILES]:
        for cmd in pip_installs(path.read_text()):
            if re.search(r"\buv\b", cmd) or "uv-requirements" in cmd:
                found += 1
                assert "--require-hashes" in cmd and "uv-requirements.txt" in cmd, f"{path.name}: {cmd}"
    assert found >= 6   # ci.yml ×3, dependency-audit, publish-images, Dockerfile.server
    pinned = (ROOT / "scripts" / "uv-requirements.txt").read_text()
    assert re.findall(r"(?m)^uv==(\S+)", pinned) and len(re.findall(r"(?m)^[a-z]", pinned)) == 1
    assert len(re.findall(r"--hash=sha256:[0-9a-f]{64}", pinned)) >= 2
    assert "!scripts/uv-requirements.txt" in (ROOT / ".dockerignore").read_text()


def test_fy_supply_003_actions_are_pinned_by_commit_and_ci_reads_only():
    """FY-SUPPLY-003: every `uses:` in the workflows names a full commit SHA (a tag can be moved), and ci.yml's token
    may only read the repository."""
    for path in WORKFLOWS:
        for ref in re.findall(r"uses:\s*(\S+)", path.read_text()):
            assert re.fullmatch(r"[\w.-]+/[\w.-]+(/[\w./-]+)?@[0-9a-f]{40}", ref), f"{path.name}: {ref}"
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert re.search(r"(?m)^permissions:\n  contents: read\n", ci)


def test_fy_supply_004_the_publish_jobs_log_out_after_pushing():
    """FY-SUPPLY-004: each publish job that logs in to Docker Hub logs out right after its last push, before uv and
    the smoke tests run."""
    text = (ROOT / ".github" / "workflows" / "publish-images.yml").read_text()
    for job in re.split(r"(?m)^  (?=[a-z]+:\n)", text.split("\njobs:\n", 1)[1])[1:]:
        if "docker/login-action" not in job:
            continue
        steps = re.split(r"(?m)^      - ", job)
        last_push = max(i for i, s in enumerate(steps) if "push: ${{ steps.plan.outputs.push" in s)
        logout = [i for i, s in enumerate(steps) if "run: docker logout" in s]
        assert logout and logout[0] == last_push + 1, job.splitlines()[0]
        assert all("uv-requirements" not in s and "smoke.sh" not in s for s in steps[:logout[0]])
