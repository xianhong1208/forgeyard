"""Training datasets imported from the Hugging Face Hub (1.8.2, #611): the server downloads one split of a dataset
repository at a pinned commit, maps its columns to chat messages, checks the rows as an upload is checked and stores
the result as an ordinary training dataset (forgeyard/training/datasets.py). The dataset row keeps where it came from:
repo, commit, split, column mapping and licence.

**Reaching the Hub.** The requests go to the server's Hugging Face endpoint (`HF_ENDPOINT`, a mirror when one is set)
over the guarded fetcher the model inspection uses (forgeyard/models/fetch.py: public addresses only, every redirect
checked), with the server's Hugging Face token (Models -> Sources) for gated and private datasets.

**Which files.** The revision API lists the repository's files. A split's files are the ones the dataset card's
`configs` name for it (`data_files`, glob patterns); without `configs`, the file names say the split as the `datasets`
library reads them (`train`, `test`/`eval`, `validation`/`valid`/`dev`/`val` as a word of the path); with no split word
anywhere every data file is `train`. A config other than the default one is named `<config>/<split>`. The files must be
JSON Lines or JSON (an array of objects, or one object per line), optionally gzipped, or Parquet (most curated
datasets; read with pyarrow from the server's extras, a row group at a time, over range requests: the file is never
held whole); CSV, Arrow and archives are refused with `unsupported_files`.

**Column mapping** (as LLaMA-Factory's `columns` and Axolotl's `field_messages`):

- `{"format": "messages", "column": "messages", "role_key": "role", "content_key": "content"}`: a column that holds a
  list of messages; ShareGPT is `{"column": "conversations", "role_key": "from", "content_key": "value"}`. Role names
  are read through ROLE_NAMES (human -> user, gpt -> assistant).
- `{"format": "prompt_response", "prompt": "instruction", "input": "input", "response": "output", "system": null}`:
  the user's turn is the prompt (and the input on the next line when it is not empty), the assistant's the response;
  `input` and `system` are optional.

**Limits.** The download is at most datasets.MAX_BYTES (an upload's limit; the listed sizes are checked before
anything is downloaded), and the converted rows go through datasets.Upload, so every check, limit and error code of
an upload applies, with the row number in place of the line number.

**Skipping invalid rows** (opt-in, `skip_invalid`; uploads stay strict): a row the mapping cannot read or the upload's
checks refuse is left out instead of failing the import. The dataset's report keeps `skipped`: the count, the count
per error code and the file and row of the first SKIP_SHOWN. More than SKIP_MAX_SHARE (5 %) of the rows invalid
refuses the import (400 `too_many_invalid_rows`, with `skipped`, `total` and `codes`).
"""

from __future__ import annotations

import codecs
import fnmatch
import io
import json
import re
import zlib
from collections import Counter
from dataclasses import dataclass
from typing import Iterator, Optional
from urllib.parse import quote

from forgeyard.models import fetch, sources
from forgeyard.models.inspect import license_of
from forgeyard.training import datasets as ds
from forgeyard.training.datasets import DatasetError

REPO_MAX = 200
SPLIT_MAX = 200
COLUMN_MAX = 128
PREVIEW_ROWS = 5
CHUNK = 256 * 1024
PARQUET_BLOCK = 8 * 1024**2      # bytes a range request reads at least
PARQUET_BATCH = 256              # rows pyarrow hands over at a time
SKIP_MAX_SHARE = 0.05            # skipping invalid rows: refused when more than this share of all rows is invalid
SKIP_SHOWN = 20                  # skipped rows whose place the report keeps
INFO_LIMIT = 32 * 1024**2
FORMATS = ("messages", "prompt_response")
DATA_EXTS = (".jsonl", ".json", ".ndjson", ".jsonl.gz", ".json.gz", ".ndjson.gz", ".parquet")
OTHER_DATA_EXTS = (".csv", ".tsv", ".arrow", ".zip", ".tar", ".tar.gz", ".jsonl.zst", ".json.zst")
ROLE_NAMES = {"user": "user", "human": "user", "assistant": "assistant", "gpt": "assistant", "system": "system"}
# The split words of the `datasets` library's file-name patterns (datasets/data_files.py).
SPLIT_WORDS = {"train": ("train", "training"), "test": ("test", "testing", "eval", "evaluation"),
               "validation": ("validation", "valid", "dev", "val")}
_WORD = re.compile(r"[-._ 0-9/]+")


def _err(status: int, code: str, message: str) -> DatasetError:
    return DatasetError(status, code, message)


def check_repo(repo: str) -> str:
    repo = (repo or "").strip().strip("/")
    if "huggingface.co/datasets/" in repo:   # the dataset's page, pasted
        repo = repo.split("huggingface.co/datasets/", 1)[1].split("?", 1)[0].strip("/")
        repo = "/".join(repo.split("/")[:2])
    if repo.startswith("datasets/"):
        repo = repo[len("datasets/"):]
    if not sources.HF_REPO_RE.match(repo) or ".." in repo:
        raise _err(400, "invalid_repo", "The dataset is <owner>/<name>, as on its Hugging Face page "
                                        "(e.g. databricks/databricks-dolly-15k).")
    return repo


def check_revision(revision: Optional[str]) -> str:
    ref = (revision or "main").strip()
    if not (sources.REVISION_RE.match(ref) or sources.REF_RE.match(ref)) or ".." in ref:
        raise _err(400, "invalid_revision", "The revision is a branch, a tag or a commit.")
    return ref


# ------------------------------------------------------------------ the repository at one commit
@dataclass
class Snapshot:
    repo: str
    commit: str
    license: Optional[str]
    splits: dict[str, list[dict]]     # split -> [{"path", "size"}], in path order
    other: list[str]                  # data files of a format the import cannot read


def _auth(token: Optional[str]) -> dict:
    return {"Authorization": f"Bearer {token}"} if token else {}


def _hub_error(e: fetch.FetchError, repo: str) -> DatasetError:
    if e.status in (401, 403):
        return _err(403, "hub_gated", f"{repo} is gated or private: an admin sets a Hugging Face token that may read "
                                      "it under Models -> Sources (and accepts the dataset's terms on its page).")
    if e.status == 404:
        return _err(404, "hub_not_found", f"{repo} (or that revision) is not a dataset on Hugging Face.")
    return _err(502, "hub_unreachable", f"Hugging Face could not be reached: {e}")


def snapshot(repo: str, revision: Optional[str], *, endpoint: str, policy: fetch.Policy,
             token: Optional[str]) -> Snapshot:
    """The repository at the revision's commit: the commit, the licence and the data files of each split."""
    repo, ref = check_repo(repo), check_revision(revision)
    url = f"{endpoint.rstrip('/')}/api/datasets/{repo}/revision/{quote(ref, safe='')}?blobs=true"
    try:
        info = json.loads(fetch.get_bytes(url, policy, headers=_auth(token), limit=INFO_LIMIT))
    except fetch.FetchError as e:
        raise _hub_error(e, repo) from None
    except ValueError:
        raise _err(502, "hub_unreachable", "Hugging Face answered with something that is not JSON.") from None
    if not isinstance(info, dict) or not isinstance(info.get("sha"), str) or not sources.REVISION_RE.match(info["sha"]):
        raise _err(502, "hub_unreachable", "Hugging Face did not say which commit that revision is.")
    files = []
    for s in info.get("siblings") or []:
        try:
            path = sources.safe_relpath(s.get("rfilename"))
        except sources.SourceError:
            continue
        size = int(((s.get("lfs") or {}).get("size")) or s.get("size") or 0)
        files.append({"path": path, "size": size})
    files.sort(key=lambda f: f["path"])
    card = info.get("cardData") if isinstance(info.get("cardData"), dict) else {}
    splits, other = split_files(files, card.get("configs"))
    return Snapshot(repo=repo, commit=info["sha"], license=license_of(info), splits=splits, other=other)


def _is_data(path: str) -> bool:
    return path.lower().endswith(DATA_EXTS)


def _is_other_data(path: str) -> bool:
    return path.lower().endswith(OTHER_DATA_EXTS)


def _glob(files: list[dict], patterns) -> list[dict]:
    patterns = [patterns] if isinstance(patterns, str) else [p for p in patterns or [] if isinstance(p, str)]
    return [f for f in files if any(fnmatch.fnmatchcase(f["path"], p) or fnmatch.fnmatchcase(f["path"], p + "/*")
                                    for p in patterns)]


def _by_name(files: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for f in files:
        words = set(_WORD.split(f["path"].lower()))
        for split, names in SPLIT_WORDS.items():
            if words & set(names):
                out.setdefault(split, []).append(f)
                break
    return out or ({"train": files} if files else {})


def split_files(files: list[dict], configs) -> tuple[dict[str, list[dict]], list[str]]:
    """({split: files the import can read}, [other data files]) from the file list and the card's `configs`. A split
    whose files are all of another format is left out of the first and its files are in the second."""
    candidates = [f for f in files if (_is_data(f["path"]) or _is_other_data(f["path"]))
                  and not f["path"].startswith(".") and "/." not in f["path"]]
    found: dict[str, list[dict]] = {}
    if isinstance(configs, list) and any(isinstance(c, dict) for c in configs):
        configs = [c for c in configs if isinstance(c, dict)]
        default = next((c for c in configs if c.get("default")), None) or \
            next((c for c in configs if c.get("config_name") == "default"), configs[0])
        for c in configs:
            prefix = "" if c is default else f"{str(c.get('config_name') or '')[:96]}/"
            data_files = c.get("data_files")
            if isinstance(data_files, str) or (isinstance(data_files, list)
                                               and all(isinstance(p, str) for p in data_files)):
                found[prefix + "train"] = _glob(candidates, data_files)   # patterns without splits: all train
                continue
            for entry in data_files if isinstance(data_files, list) else []:
                if isinstance(entry, dict) and isinstance(entry.get("split"), str):
                    found[prefix + entry["split"]] = _glob(candidates, entry.get("path"))
    if not any(found.values()):
        found = _by_name(candidates)
    readable, other = {}, []
    for split, fs in found.items():
        good = [f for f in fs if _is_data(f["path"])]
        if good:
            readable[split[:SPLIT_MAX]] = good
        other += [f["path"] for f in fs if not _is_data(f["path"])]
    return readable, sorted(set(other))


def split_of(snap: Snapshot, split: Optional[str]) -> tuple[str, list[dict]]:
    """The split asked for (default: train, else the first), and its files; 400 when there is no such split."""
    if not snap.splits:
        if snap.other:
            raise _err(400, "unsupported_files", "This dataset's files are not JSON Lines, JSON or Parquet (it has "
                                                 f"{', '.join(snap.other[:3])}). CSV and Arrow files cannot be "
                                                 "imported yet: download them, convert them to JSONL and upload that.")
        raise _err(400, "no_data_files", "This dataset has no JSON Lines, JSON or Parquet data files.")
    name = (split or "").strip() or ("train" if "train" in snap.splits else next(iter(snap.splits)))
    if name not in snap.splits:
        raise _err(400, "unknown_split", f"There is no split {name!r}; the splits are {', '.join(snap.splits)}.")
    files = snap.splits[name]
    total = sum(f["size"] for f in files)
    if total > ds.MAX_BYTES:
        raise _err(413, "file_too_large", f"The split {name!r} is {total / 1024**2:.0f} MiB; a dataset is at most "
                                          f"{ds.MAX_BYTES // 1024**2} MiB.")
    return name, files


# ------------------------------------------------------------------ reading rows
class _Budget:
    """Bytes downloaded so far against the limit of one import (an upload's)."""

    def __init__(self, limit: int):
        self.limit, self.used = limit, 0

    def take(self, n: int) -> None:
        self.used += n
        if self.used > self.limit:
            raise ds.too_large()


def _chunks(resp: fetch.Response, gz: bool, budget: _Budget) -> Iterator[str]:
    """The body as text, a piece at a time (gunzipped when the file is .gz)."""
    unzip = zlib.decompressobj(wbits=47) if gz else None   # 32 + 15: gzip or zlib header
    text = codecs.getincrementaldecoder("utf-8-sig")(errors="strict")
    while True:
        try:
            raw = resp.read1(CHUNK)
        except OSError as e:
            raise _err(502, "hub_unreachable", f"The download from Hugging Face broke off: {e}") from None
        if raw:
            budget.take(len(raw))
        try:
            data = (unzip.decompress(raw) if raw else unzip.flush()) if unzip else raw
            yield text.decode(data, final=not raw)
        except (zlib.error, UnicodeDecodeError):
            raise _err(400, "invalid_json", "A data file is not valid UTF-8 JSON (or not valid gzip).") from None
        if not raw:
            return


def _objects(pieces: Iterator[str]) -> Iterator[object]:
    """The JSON values of a file: the items of a top-level array, else one value per line (JSON Lines)."""
    decoder = json.JSONDecoder()
    buf, pos, array, started, ended = "", 0, False, False, False
    pieces = iter(pieces)

    def more() -> bool:
        nonlocal buf, pos
        try:
            piece = next(pieces)
        except StopIteration:
            return False
        buf = buf[pos:] + piece
        pos = 0
        return True

    while True:
        while True:
            while pos < len(buf) and buf[pos] in " \t\r\n":
                pos += 1
            if pos < len(buf) or not more():
                break
        if pos >= len(buf):
            if array and not ended:
                raise _err(400, "invalid_json", "A JSON data file ends inside its array.")
            return
        if not started:
            started = True
            if buf[pos] == "[":
                array = True
                pos += 1
                continue
        if array:
            if ended:
                raise _err(400, "invalid_json", "A JSON data file has text after its array.")
            if buf[pos] == "]":
                ended = True
                pos += 1
                continue
            if buf[pos] == ",":
                pos += 1
                continue
        else:
            # JSON Lines: one whole line at a time (a value never spans lines).
            while buf.find("\n", pos) < 0 and more():
                pass
            end = buf.find("\n", pos)
            line = buf[pos:] if end < 0 else buf[pos:end]
            pos = len(buf) if end < 0 else end + 1
            try:
                yield json.loads(line)
            except ValueError:
                raise _err(400, "invalid_json", "not valid JSON (one example per line).") from None
            continue
        while True:
            try:
                value, end = decoder.raw_decode(buf, pos)
                break
            except ValueError:
                if not more():
                    raise _err(400, "invalid_json", "A JSON data file is not valid JSON.") from None
        pos = end
        yield value


class _RangeFile(io.RawIOBase):
    """A Parquet file on the Hub as a seekable file for pyarrow: reads are range requests of at least PARQUET_BLOCK
    bytes (the last block kept). Its size is the one the Hub lists, which split_of checked against the limit, and no
    request reaches past it: a file larger than listed is read only as far as listed (and then is not valid Parquet).
    Bytes read again are not counted: the limit is on the data, not on how pyarrow seeks through it."""

    def __init__(self, url: str, size: int, policy: fetch.Policy, token: Optional[str]):
        super().__init__()
        self.url, self.size, self.policy, self.token = url, size, policy, token
        self.pos, self.block_at, self.block = 0, 0, b""

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self.pos = max(0, offset + (0, self.pos, self.size)[whence])
        return self.pos

    def readinto(self, buf) -> int:
        want = min(len(buf), self.size - self.pos)
        done = 0
        while done < want:
            if not self.block_at <= self.pos < self.block_at + len(self.block):
                end = min(self.size, self.pos + max(PARQUET_BLOCK, want - done)) - 1
                try:
                    data = fetch.get_range(self.url, self.policy, self.pos, end, headers=_auth(self.token))
                except fetch.FetchError as e:
                    raise HubReadError(e) from None
                if not data:
                    break
                self.block_at, self.block = self.pos, data
            start = self.pos - self.block_at
            piece = self.block[start:start + want - done]
            buf[done:done + len(piece)] = piece
            done += len(piece)
            self.pos += len(piece)
        return done


class HubReadError(Exception):
    """A range request failed inside pyarrow (raised again, as itself, by the reader)."""

    def __init__(self, error: fetch.FetchError):
        super().__init__(str(error))
        self.error = error


def _parquet_rows(url: str, size: int, policy: fetch.Policy, token: Optional[str], repo: str) -> Iterator[object]:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise _err(400, "unsupported_files", "This server cannot read Parquet files: install its server extras "
                                             "(pyarrow).") from None
    try:
        with pa.PythonFile(_RangeFile(url, size, policy, token), mode="r") as f:
            for batch in pq.ParquetFile(f).iter_batches(batch_size=PARQUET_BATCH):
                yield from batch.to_pylist()
    except HubReadError as e:
        raise _hub_error(e.error, repo) from None
    except (pa.ArrowException, OSError, ValueError):
        raise _err(400, "invalid_parquet", "A Parquet data file cannot be read.") from None


def rows(snap: Snapshot, files: list[dict], *, endpoint: str, policy: fetch.Policy,
         token: Optional[str]) -> Iterator[tuple[str, object]]:
    """(file path, row) for every row of the files, in order, downloaded at the snapshot's commit; at most an
    upload's bytes in all."""
    budget = _Budget(ds.MAX_BYTES)
    for f in files:
        url = f"{endpoint.rstrip('/')}/datasets/{snap.repo}/resolve/{snap.commit}/{quote(f['path'])}"
        if f["path"].lower().endswith(".parquet"):
            for row in _parquet_rows(url, f["size"], policy, token, snap.repo):
                yield f["path"], row
            continue
        try:
            resp = fetch.open_url(url, policy, headers=_auth(token))
        except fetch.FetchError as e:
            raise _hub_error(e, snap.repo) from None
        with resp:
            if resp.status >= 400:
                raise _hub_error(fetch.FetchError(f"HTTP {resp.status}", resp.status), snap.repo)
            for row in _objects(_chunks(resp, f["path"].lower().endswith(".gz"), budget)):
                yield f["path"], row


# ------------------------------------------------------------------ the column mapping
def columns_of(sample: list[object]) -> list[str]:
    seen: dict[str, None] = {}
    for row in sample:
        if isinstance(row, dict):
            seen.update((str(k), None) for k in row)
    return list(seen)


def suggest(sample: list[object]) -> Optional[dict]:
    """A mapping for the first rows: a list of messages (OpenAI's role/content or ShareGPT's from/value), else
    prompt/response columns by their usual names; None when nothing fits."""
    first = next((r for r in sample if isinstance(r, dict)), None)
    if first is None:
        return None
    for name, value in first.items():
        if isinstance(value, list) and value and all(isinstance(m, dict) for m in value):
            keys = set().union(*(m.keys() for m in value))
            for role_key, content_key in (("role", "content"), ("from", "value")):
                if role_key in keys and content_key in keys:
                    return {"format": "messages", "column": name, "role_key": role_key, "content_key": content_key}

    def pick(*names: str) -> Optional[str]:
        return next((n for n in names if n in first), None)

    prompt = pick("instruction", "prompt", "question", "query", "input", "problem", "human")
    response = pick("output", "response", "answer", "completion", "chosen", "solution", "gpt")
    if prompt is None or response is None:
        return None
    extra = pick(*(n for n in ("input", "context") if n != prompt))
    return {"format": "prompt_response", "prompt": prompt, "input": extra, "response": response,
            "system": pick("system", "system_prompt")}


def check_mapping(mapping) -> dict:
    """The mapping as stored, or 400 invalid_mapping."""
    if not isinstance(mapping, dict) or mapping.get("format") not in FORMATS:
        raise _err(400, "invalid_mapping", "The column mapping's format is messages or prompt_response.")

    def column(key: str, required: bool, default: Optional[str] = None) -> Optional[str]:
        value = mapping.get(key, default)
        if value is None or (isinstance(value, str) and not value.strip() and not required):
            if required:
                raise _err(400, "invalid_mapping", f"The column mapping needs {key}.")
            return None
        if not isinstance(value, str) or not value.strip() or len(value) > COLUMN_MAX:
            raise _err(400, "invalid_mapping", f"{key} is a column name of at most {COLUMN_MAX} characters.")
        return value

    if mapping["format"] == "messages":
        return {"format": "messages", "column": column("column", True),
                "role_key": column("role_key", True, "role"), "content_key": column("content_key", True, "content")}
    return {"format": "prompt_response", "prompt": column("prompt", True), "input": column("input", False),
            "response": column("response", True), "system": column("system", False)}


def _text(row: dict, key: Optional[str], *, required: bool) -> str:
    if key is None:
        return ""
    if key not in row:
        if required:
            raise _err(400, "missing_column", f"there is no column {key!r}.")
        return ""
    value = row[key]
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise _err(400, "invalid_content", f"the column {key!r} is not text.")
    return value


def to_messages(row: object, mapping: dict) -> list[dict]:
    """One row as chat messages, before the upload's checks (roles, their order, empty text)."""
    if not isinstance(row, dict):
        raise _err(400, "not_object", "not a JSON object.")
    if mapping["format"] == "messages":
        value = row.get(mapping["column"])
        if mapping["column"] not in row:
            raise _err(400, "missing_column", f"there is no column {mapping['column']!r}.")
        if not isinstance(value, list):
            raise _err(400, "invalid_messages", f"the column {mapping['column']!r} is not a list of messages.")
        out = []
        for i, m in enumerate(value):
            if not isinstance(m, dict):
                raise _err(400, "invalid_messages", f"message {i + 1} is not a JSON object.")
            role = m.get(mapping["role_key"])
            out.append({"role": ROLE_NAMES.get(role.strip().lower(), role) if isinstance(role, str) else role,
                        "content": m.get(mapping["content_key"])})
        return out
    prompt = _text(row, mapping["prompt"], required=True)
    extra = _text(row, mapping["input"], required=False)
    system = _text(row, mapping["system"], required=False)
    user = prompt + ("\n" + extra if extra.strip() else "")
    out = [{"role": "system", "content": system}] if system.strip() else []
    return out + [{"role": "user", "content": user}, {"role": "assistant", "content": _text(row, mapping["response"],
                                                                                             required=True)}]


def chat_line(row: object, mapping: dict) -> bytes:
    """One row as the JSON line an upload of chat rows would carry (datasets.Upload checks it)."""
    return json.dumps({"messages": to_messages(row, mapping)}, ensure_ascii=False).encode() + b"\n"


def preview_row(row: object, mapping: Optional[dict]) -> dict:
    """{"messages": [...]} as stored, or {"error": {"code", "message"}} for a row the import would refuse."""
    if mapping is None:
        return {"error": {"code": "invalid_mapping", "message": "Choose the columns that hold the conversation."}}
    try:
        _fmt, messages = ds.read_row(chat_line(row, mapping))
        return {"messages": messages}
    except DatasetError as e:
        return {"error": {"code": e.code, "message": e.message}}


class Skipped:
    """The rows an import left out when asked to skip invalid rows: how many, how many per reason code, and where the
    first SKIP_SHOWN are (file, row number in that file). Kept in the dataset's report."""

    def __init__(self):
        self.rows = 0
        self.codes: Counter = Counter()
        self.first: list[dict] = []

    def add(self, code: str, path: str, row: int) -> None:
        self.rows += 1
        self.codes[code] += 1
        if len(self.first) < SKIP_SHOWN:
            self.first.append({"file": path, "row": row, "code": code})

    def report(self) -> dict:
        return {"rows": self.rows, "codes": dict(self.codes.most_common()), "first": self.first}


def fill(up: ds.Upload, items: Iterator[tuple[str, object]], mapping: dict,
         skipped: Optional[Skipped] = None) -> None:
    """Feed every row to the upload. Strict (skipped None): a row the mapping cannot read or the upload's checks
    refuse fails the import with its number, as a bad line fails an upload. Skipping: such a row is counted in
    `skipped` and left out; more than SKIP_MAX_SHARE of all rows refuses the import (400 too_many_invalid_rows)."""
    n = 0
    per_file: Counter = Counter()
    for path, row in items:
        n += 1
        per_file[path] += 1
        if up.error is not None:
            return
        try:
            line = chat_line(row, mapping)
            if skipped is not None:
                ds.read_row(line)   # the upload's own checks, so a bad row is skipped rather than fatal
        except DatasetError as e:
            if skipped is None:
                up.fail(DatasetError(e.status, e.code, f"Row {n}: {e.message}", n))
                return
            skipped.add(e.code, path, per_file[path])
            continue
        up.feed(line)
    up.feed(b"", True)
    if skipped is not None and up.error is None and skipped.rows > SKIP_MAX_SHARE * n:
        up.fail(DatasetError(400, "too_many_invalid_rows",
                             f"{skipped.rows} of {n} rows are invalid; at most {SKIP_MAX_SHARE:.0%} may be skipped.",
                             extra={"skipped": skipped.rows, "total": n, "codes": dict(skipped.codes.most_common())}))
