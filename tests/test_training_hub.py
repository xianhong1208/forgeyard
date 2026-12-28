"""Training datasets imported from the Hugging Face Hub (1.8.2, #611; FY-TRNHUB-*).

Expected values come from the decision on issue #611 (Tony, 2026-12-27): the server downloads the chosen split at a
pinned commit, maps its columns to chat messages with a preview before saving, runs the same checks as an upload and
stores the result as an ordinary training dataset that records its source (repo, commit, split, column mapping,
licence); the column formats are the ones of the research (chat `messages`, ShareGPT from/value, alpaca-style
prompt/response). No test reaches the network: a stand-in Hub on 127.0.0.1 answers as huggingface.co does (the
revision API, `resolve` with a redirect to its CDN, gated repositories).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import unquote

import pytest
from sqlalchemy import select, text

from forgeyard.config import get_settings
from forgeyard.db import Dataset, get_engine, new_session
from forgeyard.training import datasets as ds, hubdata
from tests.test_training import TEN, _migrate, audit, body, leftovers, new_job, stored_lines, upload
from tests.test_training import people  # noqa: F401  (the fixture)

COMMIT_A = "a" * 40
COMMIT_B = "b" * 40
TOKEN = "hf_test_dataset_token"


def chat(i: int) -> dict:
    return {"messages": [{"role": "user", "content": f"question {i}"}, {"role": "assistant", "content": f"answer {i}"}],
            "id": i}


def sharegpt(i: int) -> dict:
    return {"conversations": [{"from": "system", "value": "Be brief."}, {"from": "human", "value": f"hi {i}"},
                              {"from": "gpt", "value": f"hello {i}"}]}


def alpaca(i: int) -> dict:
    return {"instruction": f"Add {i} and 1", "context": "" if i % 2 else f"numbers: {i}, 1", "response": str(i + 1),
            "category": "math"}


def jsonl(rows) -> bytes:
    return b"".join(json.dumps(r).encode() + b"\n" for r in rows)


class Commit:
    def __init__(self, sha: str, files: dict[str, bytes], card: Optional[dict] = None):
        self.sha, self.files, self.card = sha, files, card or {}


class FakeHub:
    """http://127.0.0.1:<port>: /api/datasets/<repo>/revision/<ref> and /datasets/<repo>/resolve/<commit>/<path>
    (redirected to /cdn/… as the real one does). `refs` maps a branch or tag to a commit; a commit's sha resolves to
    itself. Gated repositories answer 401 without the token. Every request is remembered with its Authorization."""

    def __init__(self):
        self.repos: dict[str, dict] = {}
        self.requests: list[dict] = []
        self.sizes: dict[str, int] = {}   # path -> size to list instead of the real one
        self.gone: set[str] = set()   # listed, but answered 404 (a file removed between the listing and the read)
        self.ranges: list[Optional[str]] = []   # the Range header of each file request that reached the CDN
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, data=b"", headers=None):
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                hub.requests.append({"path": self.path, "auth": self.headers.get("Authorization")})
                parts = [unquote(p) for p in self.path.split("?")[0].strip("/").split("/")]
                if parts[:2] == ["api", "datasets"] and "revision" in parts:
                    i = parts.index("revision")
                    repo = hub.repos.get("/".join(parts[2:i]))
                    if repo is None:
                        return self._send(404, b'{"error": "Repository not found"}')
                    if repo["gated"] and self.headers.get("Authorization") != f"Bearer {TOKEN}":
                        return self._send(401, b'{"error": "gated"}')
                    commit = repo["commits"].get(repo["refs"].get(parts[i + 1], parts[i + 1]))
                    if commit is None:
                        return self._send(404, b'{"error": "Revision not found"}')
                    siblings = [{"rfilename": p, "size": hub.sizes.get(p, len(d))} for p, d in commit.files.items()]
                    info = {"id": "/".join(parts[2:i]), "sha": commit.sha, "siblings": siblings,
                            "cardData": commit.card, "tags": []}
                    return self._send(200, json.dumps(info).encode(), {"Content-Type": "application/json"})
                cdn = parts[0] == "cdn"
                if cdn:
                    parts = parts[1:]
                if parts[0] != "datasets" or "resolve" not in parts:
                    return self._send(404)
                i = parts.index("resolve")
                repo = hub.repos.get("/".join(parts[1:i]))
                if repo is None:
                    return self._send(404)
                if repo["gated"] and not cdn and self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._send(401, b"gated")
                commit = repo["commits"].get(parts[i + 1])
                data = commit.files.get("/".join(parts[i + 2:])) if commit else None
                if data is None or "/".join(parts[i + 2:]) in hub.gone:
                    return self._send(404)
                if not cdn:
                    return self._send(302, b"", {"Location": "/cdn" + self.path})
                rng = self.headers.get("Range")
                hub.ranges.append(rng)
                if rng:
                    a, _, b = rng.removeprefix("bytes=").partition("-")
                    start, end = int(a), min(int(b) if b else len(data) - 1, len(data) - 1)
                    part = data[start:end + 1]
                    return self._send(206, part, {"Content-Range": f"bytes {start}-{start + len(part) - 1}/{len(data)}"})
                self._send(200, data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add(self, repo: str, *commits: Commit, refs: Optional[dict] = None, gated: bool = False) -> None:
        self.repos[repo] = {"commits": {c.sha: c for c in commits}, "refs": refs or {"main": commits[-1].sha},
                            "gated": gated}

    def downloads(self) -> list[str]:
        return [r["path"] for r in self.requests if r["path"].startswith("/cdn/")]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def hf(monkeypatch):
    server = FakeHub()
    monkeypatch.setenv("HF_ENDPOINT", server.url)
    monkeypatch.setenv("MODEL_ALLOW_PRIVATE_HOSTS", "true")
    get_settings.cache_clear()
    yield server
    server.close()


CHAT_CARD = {"license": "apache-2.0", "configs": [{"config_name": "default", "data_files": [
    {"split": "train", "path": "data/train-*"}, {"split": "test", "path": "data/test-*"}]}]}


def preview(c, repo, **extra):
    return c.post("/api/training/datasets/hub/preview", json={"repo": repo, **extra})


def hub_import(c, repo, mapping, **extra):
    return c.post("/api/training/datasets/hub", json={"repo": repo, "mapping": mapping, **extra})


MESSAGES = {"format": "messages", "column": "messages", "role_key": "role", "content_key": "content"}
SHAREGPT = {"format": "messages", "column": "conversations", "role_key": "from", "content_key": "value"}
DOLLY = {"format": "prompt_response", "prompt": "instruction", "input": "context", "response": "response",
         "system": None}


# ------------------------------------------------------------------ preview
def test_fy_trnhub_001_the_preview_shows_commit_licence_splits_and_first_rows_as_chat(people, hf):  # noqa: F811
    """FY-TRNHUB-001: the preview of a chat dataset (two train files, one test file) answers the commit `main` is,
    the card's licence, the splits with their file counts and sizes, the train split's files and columns, the mapping
    it suggests (the `messages` column) and the first five rows as chat messages (other keys dropped). It reads the
    first file only. Users who may not train get 403."""
    a, b, t = jsonl(chat(i) for i in range(8)), jsonl(chat(i) for i in range(8, 16)), jsonl(chat(i) for i in range(3))
    hf.add("acme/chat", Commit(COMMIT_B, {"README.md": b"# card", "data/train-00000-of-00002.jsonl": a,
                                          "data/train-00001-of-00002.jsonl": b, "data/test-00000.jsonl": t},
                               CHAT_CARD))
    r = preview(people.opa, "acme/chat")
    assert r.status_code == 200, r.text
    p = r.json()
    assert (p["repo"], p["revision"], p["commit"], p["license"], p["split"]) == (
        "acme/chat", "main", COMMIT_B, "apache-2.0", "train")
    assert p["splits"] == [{"name": "train", "files": 2, "bytes": len(a) + len(b)},
                           {"name": "test", "files": 1, "bytes": len(t)}]
    assert p["files"] == ["data/train-00000-of-00002.jsonl", "data/train-00001-of-00002.jsonl"]
    assert p["columns"] == ["messages", "id"] and p["mapping"] == MESSAGES and p["suggested"] is True
    assert p["rows"] == [{"messages": chat(i)["messages"]} for i in range(5)]
    assert all("00001-of-00002" not in path for path in hf.downloads())
    assert preview(people.uwe, "acme/chat").status_code == 403
    assert count_datasets() == 0


def test_fy_trnhub_002_the_preview_suggests_sharegpt_and_prompt_response_and_flags_bad_rows(people, hf):  # noqa: F811
    """FY-TRNHUB-002: ShareGPT rows (from/value, human/gpt) get a messages mapping on `conversations`; alpaca-style
    rows (instruction/context/response) a prompt/response mapping; a mapping the caller sends is used as sent, and a
    row it cannot read shows its error instead of messages. Columns that fit no format get no mapping, and each row
    says to choose the columns."""
    hf.add("acme/share", Commit(COMMIT_A, {"train.jsonl": jsonl(sharegpt(i) for i in range(10))}))
    hf.add("acme/dolly", Commit(COMMIT_A, {"dolly.jsonl": jsonl(alpaca(i) for i in range(10))}))
    p = preview(people.opa, "acme/share").json()
    assert p["mapping"] == SHAREGPT and p["license"] is None
    assert p["rows"][0] == {"messages": [{"role": "system", "content": "Be brief."},
                                         {"role": "user", "content": "hi 0"},
                                         {"role": "assistant", "content": "hello 0"}]}
    p = preview(people.opa, "acme/dolly").json()
    assert p["mapping"] == {"format": "prompt_response", "prompt": "instruction", "input": "context",
                            "response": "response", "system": None}
    assert p["rows"][0]["messages"] == [{"role": "user", "content": "Add 0 and 1\nnumbers: 0, 1"},
                                        {"role": "assistant", "content": "1"}]
    assert p["rows"][1]["messages"] == [{"role": "user", "content": "Add 1 and 1"}, {"role": "assistant", "content": "2"}]
    wrong = {"format": "prompt_response", "prompt": "instruction", "response": "answer"}
    p = preview(people.opa, "acme/dolly", mapping=wrong).json()
    assert p["suggested"] is False and p["mapping"]["response"] == "answer"
    assert {r["error"]["code"] for r in p["rows"]} == {"missing_column"}
    hf.add("acme/plain", Commit(COMMIT_A, {"train.jsonl": jsonl({"text": f"line {i}"} for i in range(10))}))
    p = preview(people.opa, "acme/plain").json()
    assert p["mapping"] is None and p["columns"] == ["text"]
    assert {r["error"]["code"] for r in p["rows"]} == {"invalid_mapping"}


# ------------------------------------------------------------------ import
def test_fy_trnhub_003_an_import_is_stored_as_an_ordinary_dataset_with_its_source(people, hf, monkeypatch):  # noqa: F811
    """FY-TRNHUB-003: importing a gzipped ShareGPT split answers 201 with the dataset (format chat, 12 rows, roles
    counted) and its source (repo, the commit, split, mapping, licence); the stored file holds the rows as chat
    messages, and its size and SHA-256 are the answer's; the files were downloaded at the commit, not the branch;
    the list shows the source; the audit log records the import; a job can train on it. Read a few bytes at a time,
    so rows cross every read."""
    monkeypatch.setattr(hubdata, "CHUNK", 7)
    data = gzip.compress(jsonl(sharegpt(i) for i in range(12)))
    hf.add("acme/share", Commit(COMMIT_A, {"data/train.jsonl.gz": data}, {"license": "MIT"}))
    r = hub_import(people.opa, "acme/share", SHAREGPT, name="Greetings")
    assert r.status_code == 201, r.text
    d = r.json()
    assert (d["name"], d["format"], d["rows"], d["created_by"]) == ("Greetings", "chat", 12, "opa")
    assert d["report"]["roles"] == {"system": 12, "user": 12, "assistant": 12}
    assert d["source"] == {"repo": "acme/share", "commit": COMMIT_A, "split": "train", "mapping": SHAREGPT,
                           "license": "mit"}
    lines = stored_lines(d["id"])
    assert lines[11] == {"messages": [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "hi 11"},
                                      {"role": "assistant", "content": "hello 11"}]}
    raw = (get_settings().data_dir / "datasets" / f"{d['id']}.jsonl").read_bytes()
    assert d["bytes"] == len(raw) and d["sha256"] == hashlib.sha256(raw).hexdigest()
    assert hf.downloads() == [f"/cdn/datasets/acme/share/resolve/{COMMIT_A}/data/train.jsonl.gz"]
    listed = people.opa.get("/api/training/datasets").json()["datasets"]
    assert [x["source"] for x in listed] == [d["source"]]
    (ev,) = audit("training.dataset_imported")
    assert ev.actor_name == "opa" and ev.detail["repo"] == "acme/share" and ev.detail["commit"] == COMMIT_A
    assert new_job(people.opa, d["id"]).status_code == 201
    # an upload has no source
    assert upload(people.opa, body(TEN)).json()["source"] is None


def test_fy_trnhub_004_prompt_response_columns_from_a_json_array_become_chat(people, hf, monkeypatch):  # noqa: F811
    """FY-TRNHUB-004: a JSON file holding one array of alpaca-style rows (as yahma/alpaca-cleaned) imports with a
    prompt/response mapping: the system message when its column has text, the user's turn (the prompt, and the input on
    the next line when not empty), the assistant's turn. Read a few bytes at a time."""
    monkeypatch.setattr(hubdata, "CHUNK", 5)
    rows = [dict(alpaca(i), sys="Be exact." if i == 0 else "") for i in range(10)]
    hf.add("acme/alpaca", Commit(COMMIT_A, {"alpaca_data.json": json.dumps(rows, indent=2).encode()}))
    mapping = dict(DOLLY, system="sys")
    r = hub_import(people.opa, "acme/alpaca", mapping)
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "alpaca (train)"
    lines = stored_lines(r.json()["id"])
    assert lines[0]["messages"] == [{"role": "system", "content": "Be exact."},
                                    {"role": "user", "content": "Add 0 and 1\nnumbers: 0, 1"},
                                    {"role": "assistant", "content": "1"}]
    assert lines[1]["messages"] == [{"role": "user", "content": "Add 1 and 1"}, {"role": "assistant", "content": "2"}]
    assert len(lines) == 10


def test_fy_trnhub_005_the_revision_is_pinned_to_the_commit_it_names(people, hf):  # noqa: F811
    """FY-TRNHUB-005: with a tag (v1 -> commit A) and main at commit B, importing `v1` reads A's rows and records A;
    importing by commit id records that commit; the default is main (B)."""
    hf.add("acme/chat", Commit(COMMIT_A, {"train.jsonl": jsonl(chat(i) for i in range(10))}),
           Commit(COMMIT_B, {"train.jsonl": jsonl(chat(i) for i in range(100, 111))}), refs={"main": COMMIT_B,
                                                                                          "v1": COMMIT_A})
    r = hub_import(people.opa, "acme/chat", MESSAGES, revision="v1")
    assert r.status_code == 201, r.text
    assert (r.json()["source"]["commit"], r.json()["rows"]) == (COMMIT_A, 10)
    assert stored_lines(r.json()["id"])[0]["messages"][0]["content"] == "question 0"
    r = hub_import(people.opa, "acme/chat", MESSAGES, revision=COMMIT_A)
    assert r.json()["source"]["commit"] == COMMIT_A
    r = hub_import(people.opa, "acme/chat", MESSAGES)
    assert (r.json()["source"]["commit"], r.json()["rows"]) == (COMMIT_B, 11)
    assert preview(people.opa, "acme/chat", revision="v1").json()["commit"] == COMMIT_A
    assert hub_import(people.opa, "acme/chat", MESSAGES, revision="v9").json()["detail"]["code"] == "hub_not_found"


def test_fy_trnhub_006_splits_come_from_the_card_or_the_file_names(people, hf):  # noqa: F811
    """FY-TRNHUB-006: with the card's configs, the split asked for is its files (`test`), and another config's split
    is `<config>/<split>`; without configs, file names name the splits (validation from `dev`); an unknown split is
    400 unknown_split and names the splits there are."""
    card = {"configs": [{"config_name": "default", "data_files": [{"split": "train", "path": "main/train.jsonl"},
                                                                  {"split": "test", "path": "main/test.jsonl"}]},
                        {"config_name": "extra", "data_files": "extra/*.jsonl"}]}
    hf.add("acme/cfg", Commit(COMMIT_A, {"main/train.jsonl": jsonl(chat(i) for i in range(10)),
                                         "main/test.jsonl": jsonl(chat(i) for i in range(20, 30)),
                                         "extra/x.jsonl": jsonl(chat(i) for i in range(40, 52))}, card))
    p = preview(people.opa, "acme/cfg").json()
    assert [s["name"] for s in p["splits"]] == ["train", "test", "extra/train"]
    r = hub_import(people.opa, "acme/cfg", MESSAGES, split="test")
    assert r.status_code == 201 and r.json()["source"]["split"] == "test"
    assert stored_lines(r.json()["id"])[0]["messages"][0]["content"] == "question 20"
    r = hub_import(people.opa, "acme/cfg", MESSAGES, split="extra/train")
    assert (r.json()["rows"], r.json()["source"]["split"]) == (12, "extra/train")
    r = hub_import(people.opa, "acme/cfg", MESSAGES, split="validation")
    assert r.status_code == 400 and r.json()["detail"]["code"] == "unknown_split"
    assert "train, test, extra/train" in r.json()["detail"]["message"]

    hf.add("acme/names", Commit(COMMIT_A, {"train.jsonl": jsonl(chat(i) for i in range(10)),
                                           "dev.jsonl": jsonl(chat(i) for i in range(60, 70))}))
    assert [s["name"] for s in preview(people.opa, "acme/names").json()["splits"]] == ["validation", "train"]
    r = hub_import(people.opa, "acme/names", MESSAGES, split="validation")
    assert stored_lines(r.json()["id"])[0]["messages"][0]["content"] == "question 60"


# ------------------------------------------------------------------ refusals
@pytest.mark.parametrize("repo,status,code", [
    ("acme/csv", 400, "unsupported_files"),
    ("acme/gated", 403, "hub_gated"),
    ("acme/missing", 404, "hub_not_found"),
    ("not a repo", 400, "invalid_repo"),
])
def test_fy_trnhub_007_datasets_that_cannot_be_read_are_refused_with_a_code(people, hf, repo, status, code):  # noqa: F811
    """FY-TRNHUB-007: a dataset stored as CSV only, a gated one without a token, one that does not exist and a
    malformed id are refused, by the preview and the import alike, and nothing is stored."""
    hf.add("acme/csv", Commit(COMMIT_A, {"data/train.csv": b"prompt,response\nhi,hello\n"}))
    hf.add("acme/gated", Commit(COMMIT_A, {"train.jsonl": jsonl(chat(i) for i in range(10))}), gated=True)
    for r in (preview(people.opa, repo), hub_import(people.opa, repo, MESSAGES)):
        assert (r.status_code, r.json()["detail"]["code"]) == (status, code), r.text
    assert count_datasets() == 0 and leftovers() == []


def test_fy_trnhub_008_a_gated_dataset_uses_the_servers_token_on_the_hub_only(people, hf):  # noqa: F811
    """FY-TRNHUB-008: once an admin sets the server's Hugging Face token, a gated dataset imports, and the token went
    with the revision request and the file request (the gated ones); the import records nothing of it."""
    hf.add("acme/gated", Commit(COMMIT_A, {"train.jsonl": jsonl(chat(i) for i in range(10))}), gated=True)
    assert people.owner.put("/api/hf-token", json={"token": TOKEN}).status_code == 200
    r = hub_import(people.opa, "acme/gated", MESSAGES)
    assert r.status_code == 201, r.text
    assert {q["auth"] for q in hf.requests if not q["path"].startswith("/cdn/")} == {f"Bearer {TOKEN}"}
    assert [q["path"] for q in hf.requests if not q["path"].startswith("/cdn/")] == [
        "/api/datasets/acme/gated/revision/main?blobs=true", f"/datasets/acme/gated/resolve/{COMMIT_A}/train.jsonl"]
    assert TOKEN not in json.dumps(r.json())


def test_fy_trnhub_009_an_import_has_an_uploads_limits_and_checks(people, hf, monkeypatch):  # noqa: F811
    """FY-TRNHUB-009: a split listed larger than an upload's limit is refused (413) before any download; one that turns
    out larger while downloading is refused (413) with nothing left on disk; fewer than ten rows is 400
    too_few_examples; a row the upload's check refuses (an assistant turn first) or the mapping cannot read (no such
    column) is 400 with its row number; a malformed mapping is 400 invalid_mapping. Nothing is stored."""
    monkeypatch.setattr(ds, "MAX_BYTES", 2000)
    big = jsonl(chat(i) for i in range(40))
    hf.add("acme/big", Commit(COMMIT_A, {"train.jsonl": big}))
    # Large to download, small once converted (a column the import drops): only the download's own count refuses it.
    padded = jsonl(dict(chat(i), id="x" * 400) for i in range(10))
    assert len(padded) > 2000 > len(jsonl({"messages": chat(i)["messages"]} for i in range(10)))
    hf.add("acme/liar", Commit(COMMIT_A, {"train.jsonl": padded}))
    hf.sizes["train.jsonl"] = len(big)
    r = hub_import(people.opa, "acme/big", MESSAGES)
    assert (r.status_code, r.json()["detail"]["code"]) == (413, "file_too_large")
    assert hf.downloads() == []
    hf.sizes["train.jsonl"] = 100   # listed small, served large
    r = hub_import(people.opa, "acme/liar", MESSAGES)
    assert (r.status_code, r.json()["detail"]["code"]) == (413, "file_too_large")
    hf.sizes.clear()
    monkeypatch.setattr(ds, "MAX_BYTES", 200 * 1024**2)

    hf.add("acme/few", Commit(COMMIT_A, {"train.jsonl": jsonl(chat(i) for i in range(9))}))
    r = hub_import(people.opa, "acme/few", MESSAGES)
    assert (r.status_code, r.json()["detail"]["code"]) == (400, "too_few_examples")
    rows = [chat(i) for i in range(12)]
    rows[6] = {"messages": [{"role": "assistant", "content": "first"}, {"role": "user", "content": "then"}]}
    hf.add("acme/order", Commit(COMMIT_A, {"train.jsonl": jsonl(rows)}))
    d = hub_import(people.opa, "acme/order", MESSAGES).json()["detail"]
    assert (d["code"], d["line"]) == ("bad_role_order", 7) and d["message"].startswith("Row 7:")
    rows = [alpaca(i) for i in range(12)]
    del rows[3]["response"]
    hf.add("acme/hole", Commit(COMMIT_A, {"train.jsonl": jsonl(rows)}))
    d = hub_import(people.opa, "acme/hole", DOLLY).json()["detail"]
    assert (d["code"], d["line"]) == ("missing_column", 4) and d["message"].startswith("Row 4:")
    for bad in ({"format": "csv"}, {"format": "csv", "prompt": "instruction", "response": "response"}, {"format": "messages"}, {"format": "prompt_response", "prompt": "q", "response": 3}):
        r = hub_import(people.opa, "acme/hole", bad)
        assert (r.status_code, r.json()["detail"]["code"]) == (400, "invalid_mapping"), bad
    assert count_datasets() == 0 and leftovers() == []


def test_fy_trnhub_010_the_migration_adds_empty_source_columns_and_keeps_datasets(client):
    """FY-TRNHUB-010 (rule 1): a database at 0036 with an uploaded dataset comes out of 0037 with the same row and its
    five source columns empty; going down drops them and keeps the row; going up again works."""
    from alembic import command

    _migrate(command.downgrade, "0036_training")
    with get_engine().begin() as conn:
        conn.execute(text("INSERT INTO datasets (public_id, name, filename, created_by, format, rows, bytes, sha256, "
                          "path, report, created_at) VALUES ('ds-x', 'old', 'old.jsonl', 'opa', 'chat', 10, 99, "
                          "'00', 'datasets/ds-x.jsonl', '{}', '2026-12-27 10:00:00')"))
    _migrate(command.upgrade, "0037_dataset_source")
    with get_engine().connect() as conn:
        row = conn.execute(text("SELECT name, rows, source_repo, source_commit, source_split, source_mapping, "
                                "source_license FROM datasets")).one()
    assert tuple(row) == ("old", 10, None, None, None, None, None)
    _migrate(command.downgrade, "0036_training")
    with get_engine().connect() as conn:
        cols = [r[1] for r in conn.exec_driver_sql("PRAGMA table_info(datasets)")] if conn.dialect.name == "sqlite" \
            else [r[0] for r in conn.execute(text("SELECT column_name FROM information_schema.columns "
                                                  "WHERE table_name = 'datasets'"))]
        assert conn.execute(text("SELECT name FROM datasets")).scalar() == "old"
    assert not [c for c in cols if c.startswith("source_")]
    _migrate(command.upgrade, "0037_dataset_source")


# ------------------------------------------------------------------ Parquet (Tony, 2026-12-28 on #611: pyarrow)
def parquet(rows: list[dict], row_group: int = 4) -> bytes:
    import io

    import pyarrow as pa
    import pyarrow.parquet as pq

    buf = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(rows), buf, row_group_size=row_group)
    return buf.getvalue()


def test_fy_trnhub_011_a_parquet_split_imports_like_jsonl(people, hf):  # noqa: F811
    """FY-TRNHUB-011: a split stored as two Parquet files (chat messages as a list of structs, several row groups each,
    as the Hub's converted datasets are) previews its first rows, imports every row of both files in order with its
    source, and is read with range requests at the commit that stay within each file's listed size."""
    a = parquet([dict(chat(i), category="qa") for i in range(7)])
    b = parquet([dict(chat(i), category="qa") for i in range(7, 12)])
    hf.add("acme/pq", Commit(COMMIT_A, {"data/train-00000-of-00002.parquet": a, "data/train-00001-of-00002.parquet": b},
                             CHAT_CARD))
    p = preview(people.opa, "acme/pq").json()
    assert p["mapping"] == MESSAGES and p["columns"] == ["messages", "id", "category"]
    assert p["rows"] == [{"messages": chat(i)["messages"]} for i in range(5)]
    hf.ranges.clear()
    r = hub_import(people.opa, "acme/pq", MESSAGES)
    assert r.status_code == 201, r.text
    assert (r.json()["rows"], r.json()["source"]["commit"]) == (12, COMMIT_A)
    assert [x["messages"][0]["content"] for x in stored_lines(r.json()["id"])] == [f"question {i}" for i in range(12)]
    assert hf.ranges == [f"bytes=0-{len(a) - 1}", f"bytes=0-{len(b) - 1}"]   # each file within its listed size
    assert all(f"/resolve/{COMMIT_A}/data/train-0000" in path for path in hf.downloads())


def test_fy_trnhub_012_parquet_with_prompt_response_columns_and_broken_files(people, hf):  # noqa: F811
    """FY-TRNHUB-012: Parquet prompt/response columns (an empty input left out) import as chat; a file that is not
    Parquet, and one listed smaller than it is (read only as far as listed, never past it), are 400 invalid_parquet;
    a listed file the Hub then answers 404 for is 404 hub_not_found; nothing is stored."""
    hf.add("acme/pqa", Commit(COMMIT_A, {"train.parquet": parquet([alpaca(i) for i in range(10)])}))
    r = hub_import(people.opa, "acme/pqa", DOLLY)
    assert r.status_code == 201, r.text
    assert stored_lines(r.json()["id"])[1]["messages"] == [{"role": "user", "content": "Add 1 and 1"},
                                                           {"role": "assistant", "content": "2"}]
    real = parquet([chat(i) for i in range(10)])
    hf.add("acme/junk", Commit(COMMIT_A, {"train.parquet": b"PAR1 not really parquet PAR1"}))
    hf.add("acme/short", Commit(COMMIT_A, {"data/train.parquet": real}))
    hf.sizes["data/train.parquet"] = len(real) - 100
    hf.ranges.clear()
    for repo in ("acme/junk", "acme/short"):
        for r in (preview(people.opa, repo), hub_import(people.opa, repo, MESSAGES)):
            assert (r.status_code, r.json()["detail"]["code"]) == (400, "invalid_parquet"), (repo, r.text)
    assert all(int(q.rsplit("-", 1)[1]) < len(real) - 100 for q in hf.ranges if q)
    hf.add("acme/gone", Commit(COMMIT_A, {"train.parquet": real}))
    hf.gone.add("train.parquet")
    r = hub_import(people.opa, "acme/gone", MESSAGES)
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "hub_not_found")
    assert count_datasets() == 1 and leftovers() == [f"{r_id}.jsonl" for r_id in [ds_id(people.opa)]]


def test_fy_trnhub_013_a_larger_parquet_file_is_read_in_a_few_range_requests(people, hf, monkeypatch):  # noqa: F811
    """FY-TRNHUB-013: a 3,000-row Parquet file of six row groups imports whole, read in a few range requests (the
    footer, then the row groups out of the block already read), never past its listed size."""
    monkeypatch.setattr(hubdata, "PARQUET_BLOCK", 4096)
    rows = [{"messages": [{"role": "user", "content": f"question {i} " * 8},
                          {"role": "assistant", "content": f"answer {i} " * 8}]} for i in range(3000)]
    data = parquet(rows, row_group=500)
    hf.add("acme/big-pq", Commit(COMMIT_A, {"train.parquet": data}))
    r = hub_import(people.opa, "acme/big-pq", MESSAGES)
    assert r.status_code == 201, r.text
    assert r.json()["rows"] == 3000 and stored_lines(r.json()["id"])[2999]["messages"] == rows[2999]["messages"]
    assert 1 <= len(hf.ranges) <= 4, hf.ranges
    assert all(int(q.rsplit("-", 1)[1]) <= len(data) - 1 for q in hf.ranges)


# ------------------------------------------------------------------ skipping invalid rows (Tony, 2026-12-28)
def bad_rows(n: int, bad: dict[int, dict]) -> list[dict]:
    """n chat rows, row k (from 1) replaced by bad[k]."""
    return [bad.get(i + 1, chat(i)) for i in range(n)]


TWO_ASSISTANTS = {"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"},
                               {"role": "assistant", "content": "again"}]}
EMPTY_MESSAGE = {"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": ""}]}
NO_COLUMN = {"text": "no messages here"}


def test_fy_trnhub_014_skipping_invalid_rows_is_opt_in_and_reported(people, hf):  # noqa: F811
    """FY-TRNHUB-014: a split of 60 rows in two files with 3 invalid rows (two assistant turns in a row, an empty
    message, a row without the messages column: 5 %, the most allowed) is refused without the option, at the first
    bad row's number; with `skip_invalid` it imports the 57 good rows in order, and the report says 3 skipped, one per
    code, with each one's file and row in that file. A clean split imported with the option reports 0 skipped; an
    import without it has no `skipped` in its report."""
    a = jsonl(bad_rows(30, {3: TWO_ASSISTANTS, 7: EMPTY_MESSAGE}))
    b = jsonl(bad_rows(30, {2: NO_COLUMN}))
    hf.add("acme/messy", Commit(COMMIT_A, {"data/train-00000-of-00002.jsonl": a, "data/train-00001-of-00002.jsonl": b},
                                CHAT_CARD))
    r = hub_import(people.opa, "acme/messy", MESSAGES)
    assert (r.status_code, r.json()["detail"]["code"], r.json()["detail"]["line"]) == (400, "bad_role_order", 3)
    assert count_datasets() == 0
    r = hub_import(people.opa, "acme/messy", MESSAGES, skip_invalid=True)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["rows"] == 57
    assert d["report"]["skipped"] == {
        "rows": 3, "codes": {"bad_role_order": 1, "invalid_content": 1, "missing_column": 1},
        "first": [{"file": "data/train-00000-of-00002.jsonl", "row": 3, "code": "bad_role_order"},
                  {"file": "data/train-00000-of-00002.jsonl", "row": 7, "code": "invalid_content"},
                  {"file": "data/train-00001-of-00002.jsonl", "row": 2, "code": "missing_column"}]}
    kept = [x["messages"][0]["content"] for x in stored_lines(d["id"])]
    assert kept == [f"question {i}" for i in range(30) if i not in (2, 6)] + [
        f"question {i}" for i in range(30) if i != 1]
    assert people.opa.get(f"/api/training/datasets/{d['id']}").json()["dataset"]["report"]["skipped"]["rows"] == 3
    assert audit("training.dataset_imported")[-1].detail["skipped"] == 3
    hf.add("acme/clean", Commit(COMMIT_A, {"train.jsonl": jsonl(chat(i) for i in range(10))}))
    r = hub_import(people.opa, "acme/clean", MESSAGES, skip_invalid=True)
    assert r.json()["report"]["skipped"] == {"rows": 0, "codes": {}, "first": []}
    assert "skipped" not in hub_import(people.opa, "acme/clean", MESSAGES).json()["report"]


def test_fy_trnhub_015_more_than_five_percent_invalid_is_refused_and_the_report_is_bounded(people, hf):  # noqa: F811
    """FY-TRNHUB-015: 4 invalid rows of 60 (more than 5 %) refuse the import with 400 too_many_invalid_rows, the
    counts in the answer, nothing stored and no file left; 25 invalid rows of 600 (4.2 %) import, the report counting
    all 25 and placing the first 20; too few good rows left is still too_few_examples."""
    hf.add("acme/bad", Commit(COMMIT_A, {"train.jsonl": jsonl(bad_rows(60, {k: EMPTY_MESSAGE for k in (1, 2, 3, 60)}))}))
    r = hub_import(people.opa, "acme/bad", MESSAGES, skip_invalid=True)
    detail = r.json()["detail"]
    assert (r.status_code, detail["code"]) == (400, "too_many_invalid_rows")
    assert (detail["skipped"], detail["total"], detail["codes"]) == (4, 60, {"invalid_content": 4})
    assert count_datasets() == 0 and leftovers() == []
    many = {k: TWO_ASSISTANTS for k in range(10, 260, 10)}   # rows 10, 20, ..., 250
    hf.add("acme/many", Commit(COMMIT_A, {"train.jsonl": jsonl(bad_rows(600, many))}))
    r = hub_import(people.opa, "acme/many", MESSAGES, skip_invalid=True)
    assert r.status_code == 201, r.text
    sk = r.json()["report"]["skipped"]
    assert (r.json()["rows"], sk["rows"], sk["codes"]) == (575, 25, {"bad_role_order": 25})
    assert [x["row"] for x in sk["first"]] == list(range(10, 210, 10))
    hf.add("acme/few", Commit(COMMIT_A, {"train.jsonl": jsonl(chat(i) for i in range(9))}))
    r = hub_import(people.opa, "acme/few", MESSAGES, skip_invalid=True)
    assert (r.status_code, r.json()["detail"]["code"]) == (400, "too_few_examples")


def ds_id(c) -> str:
    return c.get("/api/training/datasets").json()["datasets"][0]["id"]


def count_datasets() -> int:
    db = new_session()
    try:
        return len(db.scalars(select(Dataset)).all())
    finally:
        db.close()
