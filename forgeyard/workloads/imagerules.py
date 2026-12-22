"""1.7.1 (#468): the images a machine is willing to run, set on the machine itself.

The agent's settings `[workloads] allowed_images` (FORGEYARD_ALLOWED_IMAGES, --allowed-image) and
`[workloads] allow_processes` (FORGEYARD_ALLOW_PROCESSES, --allow-processes) live in its own config; the server
never sends or changes them. No list: every image and process workload is allowed, as before.

An entry is either

- an image-name pattern, matched against the fully qualified reference (`docker.io/vllm/*`), or
- a digest (`sha256:<64 hex>`), matched against the digest a reference is pinned by (`repo:tag@sha256:…`) and,
  for an uploaded image file, against the digests the archive itself proves (its image config, and the
  manifests and indexes it carries, each hashed by the agent).

References are normalised the way Docker and Podman read them before matching: a name without a registry is on
`docker.io`, a single name there is under `library/` (`ubuntu` is `docker.io/library/ubuntu`), `index.docker.io`
is `docker.io`, the registry host is lower case, and a reference with neither a tag nor a digest gets `:latest`.
Patterns are not normalised: they must name the registry (`docker.io/vllm/*`, `ghcr.io/ggml-org/*`,
`localhost:5000/*`), so a pattern never means something other than what it says.

The glob follows GitLab Runner's `allowed_images` (doublestar): `*` and `?` match within one path component (never
a `/`), `**` matches across them. The whole reference must match (`docker.io/vllm/*` matches
`docker.io/vllm/vllm-openai:v0.9.1` and `…@sha256:…`, not `docker.io/vllm/a/b`). GitLab Runner matches the
name as written, so `ruby:*` there does not match `docker.io/library/ruby:3`; here the reference is normalised
first, and the pattern must be written in full. Buildkite's `--allowed-repositories` uses regular expressions
over the repository URL; a glob was chosen instead because a regular expression that forgets an anchor or
escapes no dot (`docker.io/vllm/.*` also matches `dockerXio/vllm/…`) silently allows more.

With a list set, process workloads (a program on the host, no image to check) are refused unless
`allow_processes` is true.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Optional

DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
# What a machine may report: entries, and the length of one.
MAX_ENTRIES = 64
MAX_ENTRY = 255
_BAD = re.compile(r"[\s\x00-\x1f\x7f]")

# The per-replica codes the agent reports with a refused start (status `code`), and the start of its reason.
CODE_IMAGE = "image_not_allowed"
CODE_PROCESS = "process_not_allowed"


def normalise(ref: str) -> str:
    """A reference as Docker reads it: `ubuntu` -> `docker.io/library/ubuntu:latest`."""
    ref = ref.strip()
    name, at, digest = ref.partition("@")
    first, slash, rest = name.partition("/")
    if slash and ("." in first or ":" in first or first == "localhost"):
        host = first.lower()
        host = "docker.io" if host in ("index.docker.io", "registry-1.docker.io") else host
        path = rest
    else:
        host, path = "docker.io", name
    if host == "docker.io" and "/" not in path:
        path = f"library/{path}"
    last = path.rsplit("/", 1)[-1]
    if ":" not in last and not at:
        path += ":latest"
    return f"{host}/{path}" + (f"@{digest.lower()}" if at else "")


def pinned_digest(ref: str) -> Optional[str]:
    """`repo:tag@sha256:…` -> `sha256:…`; None when the reference is not pinned by digest."""
    _, at, digest = ref.partition("@")
    digest = digest.strip().lower()
    return digest if at and DIGEST_RE.match(digest) else None


def check_entry(entry: str) -> str:
    """One allowed_images entry, as kept; ValueError says what is wrong with it."""
    if not isinstance(entry, str) or not entry.strip():
        raise ValueError("has an empty entry")
    e = entry.strip()
    if len(e) > MAX_ENTRY or _BAD.search(e):
        raise ValueError(f"has an entry that is not an image name or digest: {entry!r}")
    if e.lower().startswith("sha256:"):
        if not DIGEST_RE.match(e.lower()):
            raise ValueError(f"has a digest that is not sha256: and 64 hex characters: {entry!r}")
        return e.lower()
    first, slash, _ = e.partition("/")
    if not slash or not ("." in first or ":" in first or first == "localhost" or "*" in first):
        raise ValueError(f"wants a full image name with its registry, e.g. docker.io/{e if slash else 'library/' + e}, "
                         f"got {entry!r}")
    return e


def _glob(pattern: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        out.append("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c))
        i += 1
    return re.compile("".join(out))


@dataclass(frozen=True)
class Rules:
    """A machine's limits. `entries`: the allowed_images list as set (None: no list, everything allowed)."""

    entries: Optional[tuple[str, ...]] = None
    processes: bool = False

    @classmethod
    def of(cls, entries: Optional[Iterable[str]], allow_processes: bool = False) -> "Rules":
        if entries is None:
            return cls(None, True)
        return cls(tuple(check_entry(e) for e in entries), bool(allow_processes))

    @property
    def limited(self) -> bool:
        return self.entries is not None

    @property
    def digests(self) -> set[str]:
        return {e for e in self.entries or () if DIGEST_RE.match(e)}

    @property
    def patterns(self) -> list[str]:
        return [e for e in self.entries or () if not DIGEST_RE.match(e)]

    def allows_image(self, ref: str) -> bool:
        if self.entries is None:
            return True
        if not isinstance(ref, str) or not ref.strip():
            return False
        digest = pinned_digest(ref)
        if digest is not None and digest in self.digests:
            return True
        full = normalise(ref)
        return any(_glob(p).fullmatch(full) for p in self.patterns)

    def allows_digests(self, proven: Iterable[str]) -> bool:
        """An uploaded image: one of the digests the agent proved for it is listed (patterns never apply)."""
        return self.entries is None or bool(set(proven) & self.digests)

    def image_problem(self, ref: str) -> Optional[str]:
        if self.allows_image(ref):
            return None
        return f"this machine runs only the images its own settings allow (allowed_images); {ref} is not one of them"

    def process_problem(self) -> Optional[str]:
        if self.entries is None or self.processes:
            return None
        return ("this machine runs no process workloads: its own settings limit the images it runs (allowed_images) "
                "and do not allow processes (allow_processes)")

    def problem(self, runtime: str, image: Optional[str]) -> Optional[str]:
        """Why this machine refuses a replica of this runtime and image, or None."""
        if runtime == "process":
            return self.process_problem()
        if runtime == "container":
            return self.image_problem(image or "")
        return None

    def report(self, workloads: bool = True) -> dict:
        """What the agent tells the server (hello `runtime_info.limits`)."""
        out: dict = {"workloads": workloads}
        if workloads and self.entries is not None:
            out["images"] = list(self.entries)
            out["processes"] = self.processes
        return out


def parse_report(value: Any) -> Optional[dict]:
    """The server's reading of `runtime_info.limits`: {"workloads": bool, "images"?: [...], "processes"?: bool}.
    An entry the server cannot read is left out, but the list stays (an empty list still means "limited"): a
    report never reads as fewer limits than the agent has. Anything else: None."""
    if not isinstance(value, dict) or not isinstance(value.get("workloads"), bool):
        return None
    out: dict = {"workloads": value["workloads"]}
    images = value.get("images")
    if isinstance(images, list):
        kept = []
        for e in images[:MAX_ENTRIES]:
            try:
                kept.append(check_entry(e))
            except ValueError:
                continue
        out["images"] = kept
        out["processes"] = value.get("processes") is True
    return out


HARDWARE_ONLY = "its agent only reports hardware (started with --no-workloads, or [workloads] enabled = false)"


def hardware_only(report: Optional[dict]) -> Optional[str]:
    """The reason a machine whose agent runs no workloads is left out, or None (a 1.7.1 agent says so; an older one
    sends no report)."""
    return HARDWARE_ONLY if isinstance(report, dict) and report.get("workloads") is False else None


def of_report(report: Optional[dict]) -> Rules:
    """The rules a machine reported (no report, or no list: none)."""
    if not report or not isinstance(report.get("images"), list):
        return Rules()
    return Rules(tuple(report["images"]), bool(report.get("processes")))
