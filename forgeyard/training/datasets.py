"""Training datasets (1.8.1, #41): uploaded through the console API, checked line by line, stored as chat JSONL.

**Formats.** One JSON object per line (blank lines are skipped), all lines in one format:

- chat (OpenAI's fine-tuning format): `{"messages": [{"role": "system" | "user" | "assistant", "content": "…"}, …]}`.
  A system message may come first only; then user and assistant take turns, starting with the user; at least one
  assistant turn. Other keys of a line and of a message are not kept.
- alpaca (LLaMA-Factory's): `{"instruction": "…", "input": "…", "output": "…", "system": "…"}`, `input` and `system`
  optional. Converted to chat on upload: the system message (when given), the user's turn (the instruction, and the
  input on the next line when there is one) and the assistant's turn (the output).

**The check.** The first problem answers 400 with its `code` and `line` (from 1): `invalid_json`, `not_object`,
`unknown_format`, `mixed_formats`, `invalid_messages`, `bad_role`, `invalid_content`, `bad_role_order`,
`no_assistant_turn`, `invalid_alpaca`. A whole file needs at least MIN_ROWS rows (400 `too_few_examples`, OpenAI's
floor) and at most MAX_BYTES (413 `file_too_large`). The rest of a refused body is read and thrown away, so the
client gets the answer, not a broken connection.

**Storage.** The converted rows go to `data_dir/datasets/.<id>.part` (0600, the folder 0700) as they are checked,
never held in memory whole; a checked file is synced and renamed to `<id>.jsonl`. Its row count, size and SHA-256 (of
the stored chat file) are in its row. The work runs in a worker thread, a MiB at a time.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import string
from collections import Counter
from pathlib import Path
from typing import Optional

from forgeyard.config import get_settings

DIR = "datasets"
MAX_BYTES = 200 * 1024**2         # one upload (as a batch file)
MIN_ROWS = 10                     # OpenAI's floor for a fine-tuning file
FEED = 1024**2                    # bytes handed to the worker thread at a time
NAME_MAX = 120
PREVIEW_ROWS, PREVIEW_MAX = 5, 20  # rows the console's preview reads from the start of a stored file
FILENAME_MAX = 255
ROLES = ("system", "user", "assistant")
FORMATS = ("chat", "alpaca")
_ID_CHARS = string.ascii_letters + string.digits


class DatasetError(Exception):
    """A dataset refused: the status, `code` and text for the API, and the line it is about (None: the file)."""

    def __init__(self, status: int, code: str, message: str, line: Optional[int] = None,
                 extra: Optional[dict] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.line = status, code, message, line
        self.extra = extra or {}   # more fields for the API's answer


def new_public_id() -> str:
    return "ds-" + "".join(secrets.choice(_ID_CHARS) for _ in range(24))


def folder() -> Path:
    return get_settings().data_dir / DIR


def ensure_folder() -> Path:
    path = folder()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def too_large() -> DatasetError:
    return DatasetError(413, "file_too_large", f"A dataset is at most {MAX_BYTES // 1024**2} MiB.")


# ------------------------------------------------------------------ one row
def _chat(obj: dict) -> list[dict]:
    messages = obj.get("messages")
    if not isinstance(messages, list) or not messages:
        raise DatasetError(400, "invalid_messages", "messages must be a list of messages, not empty.")
    out = []
    for i, m in enumerate(messages):
        if not isinstance(m, dict):
            raise DatasetError(400, "invalid_messages", f"message {i + 1} is not a JSON object.")
        role = m.get("role")
        if role not in ROLES:
            raise DatasetError(400, "bad_role", f"message {i + 1}: role must be system, user or assistant.")
        content = m.get("content")
        if not isinstance(content, str) or not content.strip():
            raise DatasetError(400, "invalid_content", f"message {i + 1}: content must be text, not empty.")
        out.append({"role": role, "content": content})
    turns = out[1:] if out[0]["role"] == "system" else out
    for i, m in enumerate(turns):
        if m["role"] != ("user" if i % 2 == 0 else "assistant"):
            raise DatasetError(400, "bad_role_order", "after an optional first system message, user and assistant "
                                                      "take turns, starting with the user.")
    if not any(m["role"] == "assistant" for m in turns):
        raise DatasetError(400, "no_assistant_turn", "there is no assistant message to learn from.")
    return out


def _alpaca(obj: dict) -> list[dict]:
    instruction, output = obj.get("instruction"), obj.get("output")
    if not isinstance(instruction, str) or not instruction.strip():
        raise DatasetError(400, "invalid_alpaca", "instruction must be text, not empty.")
    if not isinstance(output, str) or not output.strip():
        raise DatasetError(400, "invalid_alpaca", "output must be text, not empty.")
    extra, system = obj.get("input"), obj.get("system")
    if extra is not None and not isinstance(extra, str):
        raise DatasetError(400, "invalid_alpaca", "input must be text.")
    if system is not None and not isinstance(system, str):
        raise DatasetError(400, "invalid_alpaca", "system must be text.")
    user = instruction + ("\n" + extra if extra and extra.strip() else "")
    out = [{"role": "system", "content": system}] if system and system.strip() else []
    return out + [{"role": "user", "content": user}, {"role": "assistant", "content": output}]


def read_row(raw: bytes) -> tuple[str, list[dict]]:
    """(format, chat messages) of one non-blank line, or DatasetError (without its line number)."""
    try:
        obj = json.loads(raw)   # bytes: UTF-8, also with the byte order mark Windows Notepad writes
    except (ValueError, UnicodeDecodeError):
        raise DatasetError(400, "invalid_json", "not valid JSON (one example per line).") from None
    if not isinstance(obj, dict):
        raise DatasetError(400, "not_object", "not a JSON object.")
    if "messages" in obj:
        return "chat", _chat(obj)
    if "instruction" in obj or "output" in obj:
        return "alpaca", _alpaca(obj)
    raise DatasetError(400, "unknown_format", "neither a chat example (messages) nor an alpaca one (instruction, "
                                              "output).")


# ------------------------------------------------------------------ one upload
class Upload:
    """One upload: checks the body line by line and writes the chat rows to its .part file. Runs in a worker thread
    (feed); the first problem is kept in `error`, the .part file removed, and everything after it ignored."""

    def __init__(self, where: Path, unit: str = "Line"):
        self.unit = unit   # what a refusal numbers: an upload's lines, an import's rows (hubdata.py)
        self.public_id = new_public_id()
        self.part = where / f".{self.public_id}.part"
        self.final = where / f"{self.public_id}.jsonl"
        self.fd: Optional[int] = os.open(self.part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        self.sha = hashlib.sha256()
        self.received = 0
        self.bytes = 0
        self.rows = 0
        self.line_no = 0
        self.format: Optional[str] = None
        self.roles: Counter = Counter()
        self.longest = 0
        self.pending = bytearray()
        self.error: Optional[DatasetError] = None
        self.done = False
        self.skipped: Optional[dict] = None   # an import that skipped invalid rows: hubdata.Skipped.report()

    def feed(self, chunk: bytes, last: bool = False) -> None:
        if self.error is not None:
            return
        try:
            self.received += len(chunk)
            if self.received > MAX_BYTES:
                raise too_large()
            self.pending += chunk
            start = 0
            while True:
                i = self.pending.find(b"\n", start)
                if i < 0:
                    break
                self._line(bytes(self.pending[start:i]))
                start = i + 1
            del self.pending[:start]
            if last and self.pending:
                self._line(bytes(self.pending))
                self.pending.clear()
        except DatasetError as e:
            self.fail(e)

    def _line(self, raw: bytes) -> None:
        self.line_no += 1
        if not raw.strip():
            return
        try:
            fmt, messages = read_row(raw)
        except DatasetError as e:
            e.line = self.line_no
            e.message = f"{self.unit} {self.line_no}: {e.message}"
            raise
        if self.format is None:
            self.format = fmt
        elif fmt != self.format:
            raise DatasetError(400, "mixed_formats", f"Line {self.line_no}: a {fmt} example in a {self.format} "
                                                     "dataset (use one format per file).", self.line_no)
        self.rows += 1
        self.roles.update(m["role"] for m in messages)
        self.longest = max(self.longest, sum(len(m["content"]) for m in messages))
        out = (json.dumps({"messages": messages}, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        view = memoryview(out)
        while view:
            n = os.write(self.fd, view)
            view = view[n:]
        self.sha.update(out)
        self.bytes += len(out)

    def fail(self, error: DatasetError) -> None:
        if self.error is None:
            self.error = error
        self.discard()   # its disk space back at once; the rest of the body is only read

    def discard(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if not self.done:
            self.part.unlink(missing_ok=True)

    def finish(self) -> None:
        """The whole body was read and checked: refuse a file with too few rows, else sync and rename it."""
        if self.rows < MIN_ROWS:
            raise DatasetError(400, "too_few_examples", f"The dataset has {self.rows} examples; at least {MIN_ROWS} "
                                                        "are needed.")
        os.fsync(self.fd)
        os.close(self.fd)
        self.fd = None
        os.replace(self.part, self.final)
        self.done = True

    def report(self) -> dict:
        out = {"roles": {r: self.roles.get(r, 0) for r in ROLES}, "longest_row_chars": self.longest}
        return out if self.skipped is None else {**out, "skipped": self.skipped}


def clean_name(name: Optional[str], limit: int) -> str:
    """A name as the client sent it, without folders or control characters, at most `limit` characters."""
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(c for c in base if c.isprintable()).strip()[:limit]


def first_rows(rel: str, limit: int) -> list[dict]:
    """The first `limit` rows of a stored dataset (each line was checked and written by Upload: one JSON object)."""
    out: list[dict] = []
    with open(get_settings().data_dir / rel, encoding="utf-8") as f:
        for line in f:
            if len(out) >= limit:
                break
            out.append(json.loads(line))
    return out


def remove_file(rel: str) -> None:
    (get_settings().data_dir / rel).unlink(missing_ok=True)
