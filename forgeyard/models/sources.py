"""Where a model comes from, and where it lives in an agent's model cache.

Sources (design section 8: nothing else is accepted):

    hf://<org>/<name>          a Hugging Face repository, pinned to a commit
    https://host/path/x.gguf   a single GGUF file, only from hosts on the admin allowlist
    local:///srv/models/x      a directory on the machine, only under admin-configured directories

The cache is keyed by source and revision, shared by every replica on a machine, and laid out
like the Hugging Face cache so engines that look for one (speaches, faster-whisper, vLLM with a
repo id) find it as is:

    <cache>/hub/models--<org>--<name>/blobs/<sha256 or git blob id>
    <cache>/hub/models--<org>--<name>/snapshots/<commit>/<path>  -> ../../blobs/<id>
    <cache>/hub/models--<org>--<name>/refs/<ref>                 (the commit)
    <cache>/url/<sha256(url)[:24]>/<file name>
    <cache>/engines/<name>-<sha256[:16]>/...                     (process engines)

The agent recomputes every path from the repository and revision itself; it never uses a path
string from the server for the file system.
"""

from __future__ import annotations

import fnmatch
import hashlib
import posixpath
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

HF_PART = r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}"
HF_REPO_RE = re.compile(rf"^{HF_PART}/{HF_PART}$")
REVISION_RE = re.compile(r"^[0-9a-f]{40}$")
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
SPLIT_GGUF_RE = re.compile(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$")
MAX_FILES = 4000
MAX_FILE_PATH = 512

# Where things are mounted inside a container (read-only).
CONTAINER_ROOT = "/models"

# Weight formats a safetensors deployment does not need (they would double the download).
_OTHER_WEIGHTS = ("*.bin", "*.pt", "*.pth", "*.h5", "*.msgpack", "*.ot", "*.onnx", "*.onnx_data", "*.tflite",
                  "*.mlmodel", "*.gguf", "*.ckpt", "*.npz", "*.pkl",
                  # OpenCLIP's own copy of a CLIP model beside the transformers one (LAION's CLIP repositories, 1.4.4)
                  "open_clip_*")
_OTHER_DIRS = ("onnx/", "openvino/", "coreml/", "original/", "tf_model/", "flax_model/")


class SourceError(ValueError):
    pass


@dataclass(frozen=True)
class Source:
    kind: str                     # hf | url | local
    repo: Optional[str] = None    # hf
    url: Optional[str] = None     # url
    path: Optional[str] = None    # local

    def __str__(self) -> str:
        if self.kind == "hf":
            return f"hf://{self.repo}"
        if self.kind == "url":
            return str(self.url)
        return f"local://{self.path}"


def parse_source(text: str) -> Source:
    text = (text or "").strip()
    if text.startswith("hf://"):
        repo = text[5:].strip("/")
        if not HF_REPO_RE.match(repo) or ".." in repo:
            raise SourceError("hf:// needs <org>/<name>, e.g. hf://Qwen/Qwen3-4B")
        return Source("hf", repo=repo)
    if text.startswith("local://"):
        path = posixpath.normpath(text[8:]) if text[8:] else ""
        if not path.startswith("/") or "\x00" in path or path == "/":
            raise SourceError("local:// needs an absolute directory, e.g. local:///srv/models/my-model")
        return Source("local", path=path)
    if text.startswith(("https://", "http://")):
        parts = urlsplit(text)
        if not parts.hostname:
            raise SourceError("the URL has no host")
        if not parts.path.lower().endswith(".gguf"):
            raise SourceError("a URL source must be a single .gguf file (use hf:// for repositories)")
        if parts.username or parts.password:
            raise SourceError("credentials in the URL are not allowed")
        return Source("url", url=text)
    if text.startswith("modelscope://"):
        raise SourceError("modelscope:// is not supported yet; use hf://")
    raise SourceError("a model source is hf://<org>/<name>, an https:// URL of a .gguf file, or local://<dir>")


def local_allowed(path: str, dirs: list[str]) -> bool:
    """A local:// path must be one of the admin-configured directories or below one."""
    path = posixpath.normpath(path)
    for d in dirs:
        d = posixpath.normpath(d.strip())
        if d.startswith("/") and d != "/" and (path == d or path.startswith(d + "/")):
            return True
    return False


def safe_relpath(path: str) -> str:
    """A path inside a repository: relative, normalised, no '..', no control characters."""
    if not path or len(path) > MAX_FILE_PATH or path.startswith("/") or "\\" in path:
        raise SourceError(f"bad file path {path!r}")
    if any(ord(c) < 32 for c in path):
        raise SourceError(f"bad file path {path!r}")
    norm = posixpath.normpath(path)
    if norm != path or norm.startswith("../") or norm == ".." or "/../" in norm or norm.startswith("./"):
        raise SourceError(f"bad file path {path!r}")
    return norm


# ------------------------------------------------------------------ the cache layout
def hf_dir(repo: str) -> str:
    if not HF_REPO_RE.match(repo) or ".." in repo:
        raise SourceError(f"bad repository {repo!r}")
    org, name = repo.split("/", 1)
    return f"hub/models--{org}--{name}"


def url_dir(url: str) -> str:
    return "url/" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]


def url_filename(url: str) -> str:
    name = posixpath.basename(urlsplit(url).path)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,200}\.gguf", name, re.IGNORECASE):
        raise SourceError("the URL must end in a plain .gguf file name")
    return name


def trained_dir(model: dict) -> str:
    """1.8.1 (#578): where an adapter a training job made goes in the cache, `trained/<24 hex>`: named by its files'
    SHA-256, so the same files are fetched once and other files never land in the same place."""
    shas = ",".join(str(f["sha256"]) for f in model["files"])
    return "trained/" + hashlib.sha256(shas.encode()).hexdigest()[:24]


def cache_key(model: dict) -> str:
    """One string per cached thing (source + revision): what agents report as cached."""
    if model["kind"] == "trained":
        return trained_dir(model)
    if model["kind"] == "hf":
        base = f"{hf_dir(model['repo'])}@{model['revision']}"
        # One file of a repository with several GGUF files is cached on its own.
        return f"{base}/{model['file']}" if model.get("file") else base
    if model["kind"] == "url":
        return url_dir(model["url"])
    return f"local:{model['path']}"


def layout(model: dict) -> dict:
    """Paths relative to the cache root (hf, url) or absolute (local):
    {"mount": dir to mount, "path": the model directory, "file": the model file or None}."""
    kind = model["kind"]
    if kind == "hf":
        rev = model["revision"]
        if not REVISION_RE.match(rev or ""):
            raise SourceError("a Hugging Face model must be pinned to a commit")
        base = hf_dir(model["repo"])
        path = f"{base}/snapshots/{rev}"
        f = model.get("file")
        return {"mount": base, "path": path, "file": f"{path}/{safe_relpath(f)}" if f else None, "hub": "hub"}
    if kind == "url":
        base = url_dir(model["url"])
        return {"mount": base, "path": base, "file": f"{base}/{url_filename(model['url'])}", "hub": "hub"}
    if kind == "trained":
        base = trained_dir(model)
        return {"mount": base, "path": base, "file": None, "hub": None}
    if kind == "local":
        p = posixpath.normpath(model["path"])
        f = model.get("file")
        return {"mount": p, "path": p, "file": f"{p}/{safe_relpath(f)}" if f else None, "hub": None}
    raise SourceError(f"unknown model kind {kind!r}")


def container_paths(model: dict) -> dict:
    """The same paths as seen inside a container, where the mount is at /models/<mount> (or
    /models/local for a local directory)."""
    lay = layout(model)
    if model["kind"] == "local":
        base = f"{CONTAINER_ROOT}/local"
        rel = lambda p: base + p[len(lay["mount"]):]  # noqa: E731
        return {"mount": base, "path": base, "file": rel(lay["file"]) if lay["file"] else None,
                "hub": f"{CONTAINER_ROOT}/hub"}
    return {"mount": f"{CONTAINER_ROOT}/{lay['mount']}", "path": f"{CONTAINER_ROOT}/{lay['path']}",
            "file": f"{CONTAINER_ROOT}/{lay['file']}" if lay["file"] else None, "hub": f"{CONTAINER_ROOT}/hub"}


def adapter_container_paths(model: dict, index: int) -> dict:
    """1.7.2 (#471): the i-th LoRA adapter's paths inside a container: its own read-only mount at /models/adapters/<i>
    (never where the model or another adapter is mounted, whatever their sources)."""
    lay = layout(model)
    mount = f"{CONTAINER_ROOT}/adapters/{index}"
    return {"mount": mount, "path": mount + lay["path"][len(lay["mount"]):]}


# ------------------------------------------------------------------ which files to fetch
def _matches(path: str, patterns) -> bool:
    name = posixpath.basename(path)
    return any(fnmatch.fnmatch(name, p) for p in patterns)


def other_weights(path: str) -> bool:
    """A weights file a safetensors model does not load (another framework's copy, OpenCLIP's, …): not downloaded."""
    return _matches(path, _OTHER_WEIGHTS) or any(path.startswith(d) for d in _OTHER_DIRS)


def detect_format(paths: list[str], library: Optional[str] = None) -> str:
    if any(p.lower().endswith(".gguf") for p in paths):
        return "gguf"
    # A diffusers pipeline (1.3, image generation): model_index.json names its components (transformer or
    # unet, text encoders, vae, scheduler), each in its own directory.
    if "model_index.json" in paths and any(p.endswith(".safetensors") and "/" in p for p in paths):
        return "diffusers"
    if any(p.endswith(".safetensors") for p in paths):
        return "safetensors"
    if (library or "").lower() == "ctranslate2" or ("model.bin" in paths and any(p.startswith("vocabulary") for p in paths)):
        return "ctranslate2"
    # ONNX speech models for speaches (Kokoro, Piper): model.onnx with its voices or config (1.3).
    if any(p.lower().endswith(".onnx") for p in paths):
        return "onnx"
    return "other"


def is_mmproj(path: str) -> bool:
    """A llama.cpp multimodal projector (mmproj-*.gguf), not a model of its own."""
    return posixpath.basename(path).lower().startswith("mmproj") and path.lower().endswith(".gguf")


def mmproj_choices(files: list[dict]) -> list[dict]:
    return sorted(({"path": f["path"], "size": int(f.get("size") or 0)} for f in files if is_mmproj(f["path"])),
                  key=lambda e: e["path"])


def default_mmproj(choices: list[dict]) -> Optional[str]:
    """F16 when there is one (llama.cpp's own default precision for projectors), else BF16, Q8_0,
    or the first."""
    for want in ("f16", "bf16", "q8_0"):
        for c in choices:
            if re.search(rf"[-_.]{want}\.gguf$", c["path"].lower()):
                return c["path"]
    return choices[0]["path"] if choices else None


def gguf_choices(files: list[dict]) -> list[dict]:
    """GGUF files a deployment can pick from; split models appear once (their first part, total size).
    Projector files (mmproj) are not models and are chosen separately."""
    out: dict[str, dict] = {}
    for f in files:
        path = f["path"]
        if not path.lower().endswith(".gguf") or is_mmproj(path):
            continue
        m = SPLIT_GGUF_RE.match(path)
        if m:
            first = f"{m.group(1)}-00001-of-{m.group(3)}.gguf"
            entry = out.setdefault(first, {"path": first, "size": 0, "parts": 0})
            entry["size"] += int(f.get("size") or 0)
            entry["parts"] += 1
        else:
            out[path] = {"path": path, "size": int(f.get("size") or 0), "parts": 1}
    return sorted(out.values(), key=lambda e: e["path"])


def default_gguf(choices: list[dict]) -> Optional[str]:
    """Q4_K_M when there is one (the usual default), else the only file."""
    for c in choices:
        if "q4_k_m" in c["path"].lower():
            return c["path"]
    return choices[0]["path"] if len(choices) == 1 else None


# ------------------------------------------------------------------ image models (1.3)
# Weight files of a diffusers component that the default from_pretrained() does not load: precision
# variants (diffusion_pytorch_model.fp16.safetensors) when the plain file is there too.
_VARIANT_RE = re.compile(r"^(.+?)\.(fp16|bf16|fp32|non_ema|ema|fp8|int8|nf4)((?:-\d{5}-of-\d{5})?\.[^/]+)$")
DIFFUSERS_WEIGHTS = (".safetensors",)


def diffusers_components(index: dict) -> list[str]:
    """The component directories a diffusers pipeline loads: model_index.json's entries that are a
    [library, class] pair with both set (scheduler and tokenizer included; feature extractors and the
    like that a text-to-image pipeline leaves out are null there)."""
    out = []
    for k, v in (index or {}).items():
        if k.startswith("_") or not isinstance(v, list) or len(v) != 2 or not all(isinstance(x, str) and x for x in v):
            continue
        if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", k):
            out.append(k)
    return out


def select_diffusers(files: list[dict], components: list[str]) -> list[dict]:
    """A diffusers pipeline's files: model_index.json and the components' directories, each with one
    set of weights (the plain files when the precision variants are there too), and nothing at the
    repository's top level besides (single-file checkpoints such as sd_xl_base_1.0.safetensors would
    double the download)."""
    comps = set(components)
    paths = {f["path"] for f in files}
    out = []
    for f in files:
        path = f["path"]
        if path == "model_index.json":
            out.append(f)
            continue
        if "/" not in path or path.split("/", 1)[0] not in comps or "/." in path:
            continue
        if _matches(path, _OTHER_WEIGHTS + ("openvino_model.*",)):
            continue
        m = _VARIANT_RE.match(path)
        if m and path.endswith(DIFFUSERS_WEIGHTS) and (m.group(1) + m.group(3)) in paths:
            continue          # a precision variant of a file that is there
        if m and path.endswith(".json") and (m.group(1) + m.group(3)) in paths:
            continue          # its index (diffusion_pytorch_model.fp16.safetensors.index.json)
        out.append(f)
    if len(out) > MAX_FILES:
        raise SourceError(f"the repository has more than {MAX_FILES} files to download")
    return out


# Separate component files of an image model for stable-diffusion.cpp, recognised by name: the VAE
# (ae.safetensors, ae-f16.gguf, sdxl_vae.safetensors), the language-model text encoder of Z-Image,
# Qwen-Image and FLUX.2 (qwen_3_4b-Q8_0.gguf, qwen_2.5_vl_7b…, mistral…), T5-XXL and the CLIP encoders.
_COMPONENT_RE = {
    "vae": re.compile(r"(^|[-_.])(vae|ae)([-_.]|$)"),
    "llm": re.compile(r"(^|[-_.])(qwen|mistral|llm|gemma|llama)"),
    "t5xxl": re.compile(r"(^|[-_.])(t5xxl|umt5|t5)([-_.]|$)"),
    "clip_l": re.compile(r"(^|[-_.])clip[-_.]?l([-_.]|$)"),
    "clip_g": re.compile(r"(^|[-_.])clip[-_.]?g([-_.]|$)"),
}
_PRECISION_ORDER = ("q8_0", "f16", "bf16", "fp16", "q6_k", "q5_k", "q5_0", "q4_k", "q4_0")


def component_role(path: str) -> Optional[str]:
    name = posixpath.basename(path).lower()
    if not name.endswith((".gguf", ".safetensors")) or name.startswith(("taesd", "taef", "tae_", "tae-")):
        return None
    for role, rx in _COMPONENT_RE.items():
        if rx.search(name.rsplit(".", 1)[0]):
            return role
    return None


def image_components(files: list[dict], chosen: Optional[str]) -> dict[str, str]:
    """{role: path} for the component files of an image model beside its main file: one per role, the
    most precise of the usual choices (Q8_0, then F16 / BF16, then smaller quantisations)."""
    found: dict[str, list[str]] = {}
    for f in files:
        path = f["path"]
        if path == chosen or path.startswith(".") or "/." in path:
            continue
        role = component_role(path)
        if role:
            found.setdefault(role, []).append(path)

    def rank(role: str, path: str) -> tuple:
        low = path.lower()
        # A VAE is small: its unquantised safetensors (what the model cards use) before a GGUF of it.
        fmt = 0 if role != "vae" or low.endswith(".safetensors") else 1
        return (fmt, next((i for i, p in enumerate(_PRECISION_ORDER) if p in low), len(_PRECISION_ORDER)), path)

    return {role: sorted(paths, key=lambda p: rank(role, p))[0] for role, paths in found.items()}


def image_size_guess(name: str) -> tuple[int, int]:
    """(native side in pixels, the multiple sizes must be of) for a single checkpoint file, from its name:
    Stable Diffusion 1.x 512, 2.x (768 checkpoints) 768, others (SDXL and the diffusion transformers) 1024."""
    low = posixpath.basename(name).lower()
    if re.search(r"(v1[-_.]?[45]|sd[-_]?1[-_.]?[45x]|sd15|stable-diffusion-v1)", low):
        return 512, 64
    if re.search(r"(v2[-_.]?[01]?_768|768-v|sd2.*768)", low):
        return 768, 64
    if re.search(r"(v2[-_.]?[01]|sd2|stable-diffusion-2)", low):
        return 512, 64
    if re.search(r"(sdxl|sd_xl|xl[-_]base|xl[-_]turbo)", low):
        return 1024, 64
    return 1024, 16


def image_file_choices(files: list[dict], fmt: str) -> list[dict]:
    """The files an image model for stable-diffusion.cpp can start from: its GGUF or safetensors files
    that are not a component of another (a VAE, a text encoder), split GGUFs once."""
    ext = ".gguf" if fmt == "gguf" else ".safetensors"
    keep = [f for f in files if f["path"].lower().endswith(ext) and component_role(f["path"]) is None
            and not posixpath.basename(f["path"]).lower().startswith(("taesd", "taef"))]
    if fmt == "gguf":
        return gguf_choices(keep)
    return sorted(({"path": f["path"], "size": int(f.get("size") or 0), "parts": 1} for f in keep), key=lambda e: e["path"])


def select_files(files: list[dict], fmt: str, chosen: Optional[str] = None, mmproj: Optional[str] = None,
                 components: Optional[dict] = None) -> list[dict]:
    """The files a deployment downloads, from the repository's file list (and, for a GGUF vision
    model, its projector file). `components` (1.3, image models for stable-diffusion.cpp): the model
    is the chosen file (GGUF or safetensors) and these component files, nothing else."""
    if components is not None:
        want = set(components.values())
        out = []
        for f in files:
            path = f["path"]
            m, c = SPLIT_GGUF_RE.match(path), SPLIT_GGUF_RE.match(chosen or "")
            if path == chosen or path in want or (m and c and m.group(1) == c.group(1) and m.group(3) == c.group(3)):
                out.append(f)
        if not any(f["path"] == chosen or SPLIT_GGUF_RE.match(f["path"]) for f in out):
            raise SourceError(f"{chosen} is not a file of this repository")
        return out
    out = []
    for f in files:
        path = f["path"]
        if path in (".gitattributes",) or path.startswith(".") or "/." in path:
            continue
        if fmt == "gguf":
            if mmproj and path == mmproj:
                out.append(f)
                continue
            if not path.lower().endswith(".gguf") or is_mmproj(path):
                continue
            if chosen is None:
                raise SourceError("choose which GGUF file to use")
            m, c = SPLIT_GGUF_RE.match(path), SPLIT_GGUF_RE.match(chosen)
            if path != chosen and not (m and c and m.group(1) == c.group(1) and m.group(3) == c.group(3)):
                continue
        elif fmt == "safetensors":
            if other_weights(path):
                continue
        out.append(f)
    if fmt == "gguf" and not out:
        raise SourceError(f"{chosen} is not a GGUF file of this repository")
    if len(out) > MAX_FILES:
        raise SourceError(f"the repository has more than {MAX_FILES} files to download")
    return out


TASK_FROM_PIPELINE = {
    "text-generation": "chat", "text2text-generation": "chat", "image-text-to-text": "chat",
    "feature-extraction": "embed", "sentence-similarity": "embed",
    "image-feature-extraction": "embed",     # 1.5.4 (#141): DINOv2, image embeddings on the transformers server
    # Text classifiers are tagged text-classification (1.4.4, #144); so are many cross-encoder rerankers
    # (BAAI/bge-reranker-v2-m3). The inspector tells them apart by their number of labels (one: a reranker).
    # Zero-shot (NLI) models are classifiers too, served by the transformers server (1.5.4, forgeyard/models/textcls.py).
    "text-ranking": "rerank", "text-classification": "classify", "zero-shot-classification": "classify",
    "automatic-speech-recognition": "asr",
    "text-to-speech": "tts",
    "text-to-image": "image",
    "text-to-video": "video",
    # 1.4, vision models (forgeyard/models/vision.py)
    "object-detection": "detect", "mask-generation": "segment", "depth-estimation": "depth",
    "zero-shot-object-detection": "detect",   # 1.4.4 (#142): Grounding DINO, OWLv2, …: they find what a request names
    "image-classification": "image-classify", "zero-shot-image-classification": "image-classify",   # 1.4.4 (#141)
}


def task_hint(pipeline_tag: Optional[str], tags: list[str]) -> Optional[str]:
    if pipeline_tag in TASK_FROM_PIPELINE:
        return TASK_FROM_PIPELINE[pipeline_tag]
    for t in tags or []:
        if t in TASK_FROM_PIPELINE:
            return TASK_FROM_PIPELINE[t]
    return None


# ------------------------------------------------------------------ rerankers and text classifiers (1.4.3, 1.4.4)
def sequence_labels(config: dict) -> Optional[int]:
    """How many outputs a sequence-classification model's head has, or None when config.json names no
    …ForSequenceClassification architecture (a causal-LM reranker such as Qwen3-Reranker). As transformers
    reads it (configuration_utils, 5.x): `id2label` when it is there, else `num_labels`, else 2 (transformers
    leaves a two-label map out of config.json, it being the default)."""
    archs = [a for a in config.get("architectures") or [] if isinstance(a, str)]
    if not any(a.endswith("ForSequenceClassification") for a in archs):
        return None
    labels = config.get("id2label")
    if isinstance(labels, dict) and labels:
        return len(labels)
    n = config.get("num_labels")
    if isinstance(n, int) and not isinstance(n, bool) and n > 0:
        return n
    return 2


def reranker_refusal(config: dict) -> Optional[str]:
    """Why a model cannot be served as a reranker (a message), or None. vLLM's rule: a sequence-classification
    model scores pairs (/rerank, /score) only when it has one output (num_labels 1); with more it is a text
    classifier (sentiment, topic, NLI…), added as one (task classify, 1.4.4) and never as a reranker."""
    n = sequence_labels(config)
    if n is None or n == 1:
        return None
    labels = config.get("id2label") if isinstance(config.get("id2label"), dict) else {}
    names = [str(v)[:40] for _, v in sorted(labels.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 0)]
    shown = f" ({', '.join(names[:6])}{', …' if len(names) > 6 else ''})" if names else ""
    return (f"This is a text classifier with {n} labels{shown}, not a reranker: a reranker has one output "
            "(num_labels 1 in its config.json). Add it as a text classification model.")
