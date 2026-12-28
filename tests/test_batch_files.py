"""Batch files (1.6.6, #192): OpenAI's Files API at /v1/files for the Batch API's input files (FY-BFILE-*).

Uploads are checked line by line as they arrive, kept under data_dir/batches with mode 0600, seen only by the key that
made them, counted against the server's storage for batch files, and deleted when they expire."""

from __future__ import annotations

import json
import os
import stat
from datetime import timedelta

import pytest
from openai import NotFoundError, OpenAI
from sqlalchemy import select

from forgeyard.config import get_settings
from forgeyard.db import AuditEvent, Batch, BatchFile, as_utc, new_session, utcnow
from forgeyard.gateway import batchfiles, multipart, requestlog
from tests.conftest import add_user, server_stopped, sign_in
from tests.gateway_helpers import api_client, new_key

PW = "quiet-meadow-4821"


def line(cid: str, url: str = "/v1/chat/completions", **over) -> dict:
    obj = {"custom_id": cid, "method": "POST", "url": url,
           "body": {"model": "chat", "messages": [{"role": "user", "content": f"hello {cid}"}]}}
    obj.update(over)
    return obj


def jsonl(*objs) -> bytes:
    return b"".join(json.dumps(o).encode() + b"\n" for o in objs)


GOOD = jsonl(line("a"), line("b", "/v1/completions", body={"model": "chat", "prompt": "hi"}),
             line("c", "/v1/embeddings", body={"model": "embed", "input": "hi"}))


def upload(c, content: bytes = GOOD, purpose="batch", filename="in.jsonl", **fields):
    data = {} if purpose is None else {"purpose": purpose}
    data.update(fields)
    return c.post("/v1/files", data=data, files={"file": (filename, content, "application/jsonl")})


def code(r) -> str:
    return r.json()["error"]["code"]


def rows() -> list[BatchFile]:
    db = new_session()
    try:
        return list(db.scalars(select(BatchFile).order_by(BatchFile.id)).all())
    finally:
        db.close()


def on_disk() -> list[str]:
    where = get_settings().data_dir / batchfiles.DIR
    return sorted(p.name for p in where.iterdir()) if where.is_dir() else []


@pytest.fixture()
def api(owner):
    return api_client(owner, new_key(owner)["key"])


# ------------------------------------------------------------------ upload, read, list, delete
def test_fy_bfile_001_an_upload_is_kept_as_sent_with_mode_0600(api):
    """FY-BFILE-001: a valid file answers OpenAI's file object (purpose batch, status processed, its size and name,
    expiring 7 days after it was made); the bytes are on disk unchanged, readable by the server's account only, in a
    folder only it can enter; the record holds its request lines and SHA-256."""
    r = upload(api)
    assert r.status_code == 200, r.text
    f = r.json()
    assert f["id"].startswith("file-") and len(f["id"]) == 29
    assert f["object"] == "file" and f["purpose"] == "batch" and f["status"] == "processed"
    assert f["bytes"] == len(GOOD) and f["filename"] == "in.jsonl"
    assert f["expires_at"] - f["created_at"] == 7 * 86400
    path = get_settings().data_dir / batchfiles.DIR / f"{f['id']}.jsonl"
    assert path.read_bytes() == GOOD
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert on_disk() == [path.name]                                   # no upload leftover
    [row] = rows()
    import hashlib
    assert (row.lines, row.sha256, row.purpose) == (3, hashlib.sha256(GOOD).hexdigest(), "batch")


def test_fy_bfile_002_retrieve_list_content_and_delete(api):
    """FY-BFILE-002: a file is read back as sent; the list is newest first and pages with limit/after (has_more,
    first_id, last_id), or oldest first with order=asc; a purpose filter keeps only that purpose; DELETE answers
    deleted true and removes the content at once, after which the id answers 404 file_not_found everywhere."""
    ids = [upload(api, GOOD.replace(b'"a"', f'"a{i}"'.encode())).json()["id"] for i in range(3)]
    assert api.get(f"/v1/files/{ids[0]}").json()["id"] == ids[0]
    r = api.get(f"/v1/files/{ids[1]}/content")
    assert r.status_code == 200 and r.content == GOOD.replace(b'"a"', b'"a1"')
    page = api.get("/v1/files", params={"limit": 2}).json()
    assert [f["id"] for f in page["data"]] == ids[:0:-1] and page["has_more"] is True
    assert (page["object"], page["first_id"], page["last_id"]) == ("list", ids[2], ids[1])
    rest = api.get("/v1/files", params={"limit": 2, "after": page["last_id"]}).json()
    assert [f["id"] for f in rest["data"]] == [ids[0]] and rest["has_more"] is False
    assert [f["id"] for f in api.get("/v1/files", params={"order": "asc"}).json()["data"]] == ids
    assert api.get("/v1/files", params={"purpose": "batch_output"}).json()["data"] == []
    assert len(api.get("/v1/files", params={"purpose": "batch"}).json()["data"]) == 3
    r = api.delete(f"/v1/files/{ids[0]}")
    assert r.status_code == 200 and r.json() == {"id": ids[0], "object": "file", "deleted": True}
    assert f"{ids[0]}.jsonl" not in on_disk()
    for r in (api.get(f"/v1/files/{ids[0]}"), api.get(f"/v1/files/{ids[0]}/content"), api.delete(f"/v1/files/{ids[0]}")):
        assert r.status_code == 404 and code(r) == "file_not_found"
    # A cursor stays good after its file was deleted.
    assert [f["id"] for f in api.get("/v1/files", params={"after": ids[0], "order": "asc"}).json()["data"]] == ids[1:]
    for params, param in (({"limit": 0}, "limit"), ({"limit": 10_001}, "limit"), ({"order": "up"}, "order"),
                          ({"after": "file-nope"}, "after")):
        r = api.get("/v1/files", params=params)
        assert r.status_code == 400 and r.json()["error"]["param"] == param


def test_fy_bfile_003_only_the_key_that_made_a_file_sees_it(owner):
    """FY-BFILE-003: another key of the same person, another person's key and a request without a key cannot read,
    list, fetch or delete a file: 404 file_not_found, the same answer as for an id that never existed; a team key's
    file belongs to that key and records its team and no person."""
    mine = api_client(owner, new_key(owner, "one")["key"])
    fid = upload(mine).json()["id"]
    add_user(owner, "uma", password=PW)
    uma = sign_in(owner, "uma", PW)
    others = [api_client(owner, new_key(owner, "two")["key"]), api_client(uma, new_key(uma, "hers")["key"])]
    for c in others:
        for r in (c.get(f"/v1/files/{fid}"), c.get(f"/v1/files/{fid}/content"), c.delete(f"/v1/files/{fid}")):
            assert r.status_code == 404 and code(r) == "file_not_found"
        assert c.get("/v1/files").json()["data"] == []
        assert c.get("/v1/files", params={"after": fid}).status_code == 400
    assert code(api_client(owner).get(f"/v1/files/{fid}")) == "missing_api_key"
    assert mine.get(f"/v1/files/{fid}").status_code == 200        # still there
    assert owner.post("/api/teams", json={"name": "ml", "title": "ML"}).status_code in (200, 201)
    team = api_client(owner, new_key(owner, "team", team="ml")["key"])
    assert upload(team).status_code == 200
    row = rows()[-1]
    assert row.user_id is None and row.team_id is not None


# ------------------------------------------------------------------ what is refused
@pytest.mark.parametrize("bad, want, at", [
    (b"not json\n", "invalid_json_line", 2),
    (b"[1, 2]\n", "invalid_json_line", 2),
    (jsonl({**line("x"), "custom_id": ""}), "invalid_custom_id", 2),
    (jsonl({k: v for k, v in line("x").items() if k != "custom_id"}), "invalid_custom_id", 2),
    (jsonl(line("x" * 513)), "invalid_custom_id", 2),
    (jsonl(line("a")), "duplicate_custom_id", 2),
    (jsonl(line("x", method="GET")), "invalid_method", 2),
    (jsonl(line("x", "/v1/rerank")), "invalid_url", 2),
    (jsonl(line("x", body="hello")), "invalid_body", 2),
    (b"\n\n" + jsonl(line("z")) + json.dumps(line("b", method="PUT")).encode(), "invalid_method", 5),  # no last \\n
])
def test_fy_bfile_004_each_line_is_checked_and_the_first_problem_named(api, bad, want, at):
    """FY-BFILE-004: a line that is not a JSON object, has no (or an empty, or a too long) custom_id, repeats one, asks
    another method, calls an endpoint a batch may not call, or has a body that is not an object: 400 with its code and
    line number (blank lines count as lines); nothing is kept: no record, no file, no leftover."""
    r = upload(api, jsonl(line("a")) + bad)
    assert r.status_code == 400 and code(r) == want, r.text
    assert r.json()["error"]["line"] == at and r.json()["error"]["param"] == "file"
    assert rows() == [] and on_disk() == []
    assert batchfiles.reservations.held() == 0


def test_fy_bfile_005_the_request_itself(api):
    """FY-BFILE-005: purposes other than batch (also when sent after the file), no purpose, no file, a file with no
    request (blank lines only), and a body that is not multipart are refused with their codes and params; a 512-character
    custom_id and a file saved by Windows Notepad (a byte order mark, \\r\\n line breaks) are fine."""
    for purpose in ("fine-tune", "assistants", ""):
        r = upload(api, purpose=purpose)
        assert r.status_code == 400 and code(r) == "unsupported_purpose" and r.json()["error"]["param"] == "purpose"
    r = api.post("/v1/files", files=[("file", ("in.jsonl", GOOD)), ("purpose", (None, "vision"))])
    assert code(r) == "unsupported_purpose"
    r = upload(api, purpose=None)
    assert r.status_code == 400 and code(r) == "invalid_request" and r.json()["error"]["param"] == "purpose"
    r = api.post("/v1/files", data={"purpose": "batch"}, files={"other": ("x.txt", b"x")})
    assert r.status_code == 400 and code(r) == "invalid_request" and r.json()["error"]["param"] == "file"
    r = upload(api, b"\n  \n\n")
    assert r.status_code == 400 and code(r) == "empty_file"
    r = upload(api, b"not json\n", purpose="fine-tune")      # the purpose, sent first, is checked before the lines
    assert code(r) == "unsupported_purpose"
    r = api.post("/v1/files", data={"purpose": "batch"}, files=[("file", ("a.jsonl", GOOD)), ("file", ("b.jsonl", GOOD))])
    assert r.status_code == 400 and code(r) == "invalid_request" and r.json()["error"]["param"] == "file"
    r = upload(api, purpose="batch" + " " * 2000)
    assert r.status_code == 400 and code(r) == "invalid_request" and r.json()["error"]["param"] == "purpose"
    r = api.post("/v1/files", json={"purpose": "batch"})
    assert r.status_code == 400 and code(r) == "invalid_request"
    assert rows() == [] and on_disk() == []
    ok = b"\xef\xbb\xbf" + jsonl(line("y" * 512)).replace(b"\n", b"\r\n")   # as Windows Notepad saves it
    r = upload(api, ok, filename="../../etc/évaluation.jsonl")
    assert r.status_code == 200, r.text
    assert r.json()["filename"] == "évaluation.jsonl" and rows()[0].lines == 1


def test_fy_bfile_006_size_lines_and_line_length(api, monkeypatch):
    """FY-BFILE-006: a file over the size limit is refused 413 file_too_large: by its declared length before a byte is
    read, and while it arrives (no length declared, or a declared length that passes); more request lines than the
    limit 413 too_many_lines; a line longer than one request may be 400 line_too_large. Nothing is kept."""
    monkeypatch.setattr(batchfiles, "MAX_BYTES", 2000)
    big = jsonl(*(line(f"n{i}") for i in range(40)))
    assert len(big) > 2000 + 1000
    monkeypatch.setattr(batchfiles, "OVERHEAD", 1000)
    monkeypatch.setattr(batchfiles, "GIB", 1)                    # the server's storage is full too: the size comes first
    r = upload(api, big)
    assert r.status_code == 413 and code(r) == "file_too_large"
    monkeypatch.setattr(batchfiles, "GIB", 1024**3)
    monkeypatch.setattr(batchfiles, "OVERHEAD", 10**6)           # the declared length passes: the file part is counted
    r = upload(api, big)
    assert r.status_code == 413 and code(r) == "file_too_large"
    monkeypatch.setattr(batchfiles, "OVERHEAD", 1000)            # no length declared: the body is counted as it comes
    boundary = "fyboundary"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"purpose\"\r\n\r\nbatch\r\n--{boundary}\r\n"
            "Content-Disposition: form-data; name=\"file\"; filename=\"a.jsonl\"\r\n\r\n").encode() + big + \
        f"\r\n--{boundary}--\r\n".encode()
    r = api.post("/v1/files", content=iter([body[i:i + 500] for i in range(0, len(body), 500)]),
                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    assert r.status_code == 413 and code(r) == "file_too_large"
    # Parts that are not the file count too: the whole body may be at most the file's limit and the framing.
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"other\"; filename=\"x.bin\"\r\n\r\n").encode() + \
        b"x" * 5000 + f"\r\n--{boundary}--\r\n".encode()
    r = api.post("/v1/files", content=iter([body[i:i + 500] for i in range(0, len(body), 500)]),
                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    assert r.status_code == 413 and code(r) == "file_too_large"
    monkeypatch.setattr(batchfiles, "MAX_BYTES", 10**6)
    monkeypatch.setattr(batchfiles, "MAX_LINES", 3)
    r = upload(api, jsonl(*(line(f"n{i}") for i in range(4))))
    assert r.status_code == 413 and code(r) == "too_many_lines" and r.json()["error"]["line"] == 4
    assert upload(api, jsonl(*(line(f"n{i}") for i in range(3)))).status_code == 200
    monkeypatch.setattr(batchfiles, "line_limit", lambda: 300)
    long = jsonl(line("long", body={"model": "chat", "prompt": "x" * 400}))
    r = upload(api, jsonl(line("a")) + long)
    assert r.status_code == 400 and code(r) == "line_too_large" and r.json()["error"]["line"] == 2
    assert len(rows()) == 1 and on_disk() == [f"{rows()[0].public_id}.jsonl"]
    assert batchfiles.reservations.held() == 0
    # A line with no end in sight is refused while it still arrives (the reader never holds more than one request).
    up = batchfiles.Upload(batchfiles.ensure_folder(), 300)
    parser = multipart.Stream("multipart/form-data; boundary=b", up)
    up.feed(parser, b'--b\r\nContent-Disposition: form-data; name="file"; filename="f"\r\n\r\n' + b"{" + b"x" * 400)
    assert up.error is not None and up.error.code == "line_too_large"
    assert len(on_disk()) == 1                                   # its .part file is gone at once


def test_fy_bfile_007_multipart_read_as_it_arrives():
    """FY-BFILE-007: the multipart reader gives the same parts whatever the chunks it is fed (one byte at a time, a
    delimiter split across two chunks, all at once); a body that is not closed, or whose delimiter is malformed, is an
    error, and so are more than 16 parts, a part's headers over 8 KiB and no delimiter in the first 8 KiB."""
    boundary = "b0und"
    body = (f"preamble\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"purpose\"\r\n\r\nbatch\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"f.jsonl\"\r\n"
            "Content-Type: application/jsonl\r\n\r\nline one\r\n--not the boundary\r\nline two\r\n"
            f"--{boundary}--\r\n").encode()

    class Seen:
        def __init__(self):
            self.parts = []

        def begin(self, name, filename):
            self.parts.append([name, filename, b""])

        def data(self, b):
            self.parts[-1][2] += b

        def end(self):
            self.parts[-1].append("end")

    want = [["purpose", None, b"batch", "end"],
            ["file", "f.jsonl", b"line one\r\n--not the boundary\r\nline two", "end"]]
    ctype = f"multipart/form-data; boundary={boundary}"
    for size in (1, 7, 13, len(body)):
        seen = Seen()
        s = multipart.Stream(ctype, seen)
        for i in range(0, len(body), size):
            s.feed(body[i:i + size])
        s.close()
        assert seen.parts == want, size
    many = b"".join(f"--{boundary}\r\nContent-Disposition: form-data; name=\"f{i}\"\r\n\r\nx\r\n".encode()
                    for i in range(multipart.PARTS_MAX + 1)) + f"--{boundary}--\r\n".encode()
    long_head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"f\"\r\nX-Pad: {'p' * multipart.HEAD_MAX}"
                 f"\r\n\r\nx\r\n--{boundary}--\r\n").encode()
    no_start = b"p" * (multipart.HEAD_MAX + 100)
    endless_head = f"--{boundary}\r\nX-Pad: {'p' * (multipart.HEAD_MAX + 100)}".encode()
    for broken in (body.replace(f"--{boundary}--".encode(), f"--{boundary}xx".encode()), many, long_head, no_start,
                   endless_head):
        for size in (100, len(broken)):                            # found as it arrives, not only at the end
            s = multipart.Stream(ctype, Seen())
            with pytest.raises(multipart.MultipartError):
                for i in range(0, len(broken), size):
                    s.feed(broken[i:i + size])
    s = multipart.Stream(ctype, Seen())
    s.feed(body[:-12])
    with pytest.raises(multipart.MultipartError):
        s.close()


# ------------------------------------------------------------------ storage and retention
def test_fy_bfile_008_the_storage_cap(owner, api, monkeypatch):
    """FY-BFILE-008: uploads past the server's storage for batch files answer 413 storage_full (counted from the files
    not deleted, and from the declared size of every upload still arriving); deleting a file makes room again. Setup
    health warns at 80 % and reports an error at 100 %."""
    def content(i: int) -> bytes:
        return jsonl(*(line(f"{i}-{n}", body={"model": "chat", "prompt": "p" * 600}) for n in range(3)))

    size = len(content(0))
    assert all(len(content(i)) == size for i in range(5))
    monkeypatch.setattr(batchfiles, "GIB", 3 * size + 600)   # storage_gb 1 = room for three files and an upload's framing
    ids = [upload(api, content(i)).json()["id"] for i in range(2)]

    def findings():
        return {f["id"]: f for f in owner.get("/api/advisor").json()["findings"]}

    assert owner.put("/api/batches/settings", json={"storage_gb": 1}).status_code == 200
    assert "batch-storage-high" not in findings() and "batch-storage-full" not in findings()
    r = upload(api, content(2))
    assert r.status_code == 200, r.text
    ids.append(r.json()["id"])
    f = findings()
    assert f["batch-storage-high"]["severity"] == "warning" and "batch-storage-full" not in f
    r = upload(api, content(3))
    assert r.status_code == 413 and code(r) == "storage_full"
    monkeypatch.setattr(batchfiles, "GIB", 3 * size)
    f = findings()
    assert f["batch-storage-full"]["severity"] == "error" and "batch-storage-high" not in f
    assert owner.get("/api/batches/settings").json()["used_bytes"] == 3 * size
    monkeypatch.setattr(batchfiles, "GIB", 3 * size + 600)
    assert api.delete(f"/v1/files/{ids[0]}").status_code == 200
    held = batchfiles.reservations.take(size, 3 * size + 600)    # another upload still arriving holds the free room
    r = upload(api, content(3))
    assert r.status_code == 413 and code(r) == "storage_full"
    batchfiles.reservations.release(held)
    assert upload(api, content(3)).status_code == 200
    assert batchfiles.reservations.held() == 0


def test_fy_bfile_009_retention_and_expires_after(owner, api):
    """FY-BFILE-009: a file expires after the retention days an admin set (1 to 30), or after the client's
    expires_after when that is shorter; a longer expires_after is cut to the retention; a bad anchor or seconds outside
    1 hour to 30 days is 400 invalid_expires_after. Only admins read and change the settings; each change is audited
    with the values before and after; a change applies to files made after it."""
    def keep(**fields):
        r = upload(api, GOOD, **fields)
        assert r.status_code == 200, r.text
        return r.json()["expires_at"] - r.json()["created_at"]

    first = upload(api).json()
    s = owner.get("/api/batches/settings").json()
    assert s["settings"] == {"retention_days": 7, "storage_gb": 20, "max_window_days": 7,
                             "run_window": None} and s["max_retention_days"] == 30
    for bad in ({"retention_days": 0}, {"retention_days": 31}, {"storage_gb": 0}, {}):
        assert owner.put("/api/batches/settings", json=bad).status_code == 422
    r = owner.put("/api/batches/settings", json={"retention_days": 3})
    assert r.json()["settings"] == {"retention_days": 3, "storage_gb": 20, "max_window_days": 7, "run_window": None}
    assert keep() == 3 * 86400
    assert keep(**{"expires_after[anchor]": "created_at", "expires_after[seconds]": "3600"}) == 3600
    assert keep(**{"expires_after[anchor]": "created_at", "expires_after[seconds]": "2592000"}) == 3 * 86400
    for fields in ({"expires_after[anchor]": "last_active_at", "expires_after[seconds]": "3600"},
                   {"expires_after[anchor]": "created_at", "expires_after[seconds]": "3599"},
                   {"expires_after[anchor]": "created_at", "expires_after[seconds]": "2592001"},
                   {"expires_after[seconds]": "3600"}):
        r = upload(api, **fields)
        assert r.status_code == 400 and code(r) == "invalid_expires_after", fields
    assert api.get(f"/v1/files/{first['id']}").json()["expires_at"] == first["expires_at"]   # made before the change
    add_user(owner, "uma", password=PW)
    uma = sign_in(owner, "uma", PW)
    assert uma.get("/api/batches/settings").status_code == 403
    assert uma.put("/api/batches/settings", json={"retention_days": 30}).status_code == 403
    db = new_session()
    try:
        [ev] = db.scalars(select(AuditEvent).where(AuditEvent.action == "batch.settings_changed")).all()
        assert ev.detail["before"]["retention_days"] == 7 and ev.detail["after"]["retention_days"] == 3
    finally:
        db.close()


def test_fy_bfile_010_the_hourly_prune(api):
    """FY-BFILE-010: once a file expires it answers 404 and the prune deletes its content (its record keeps
    deleted_at); a record deleted more than 7 days ago is dropped unless a batch names it; an upload leftover older
    than 6 hours and a file no record names older than 31 days are removed, newer ones are kept."""
    ids = [upload(api, GOOD.replace(b'"a"', f'"a{i}"'.encode())).json()["id"] for i in range(4)]
    now = utcnow()
    db = new_session()
    try:
        rows_ = {r.public_id: r for r in db.scalars(select(BatchFile))}
        rows_[ids[0]].expires_at = now - timedelta(seconds=1)
        rows_[ids[1]].deleted_at = now - timedelta(days=8)
        rows_[ids[2]].deleted_at = now - timedelta(days=8)
        db.add(Batch(public_id="batch_" + "0" * 32, key_id=rows_[ids[2]].owner_key_id, endpoint="/v1/chat/completions",
                     model="chat", input_file_id=rows_[ids[2]].id, completion_window="24h", status="completed",
                     expires_at=now))
        db.commit()
    finally:
        db.close()
    assert code(api.get(f"/v1/files/{ids[0]}")) == "file_not_found"
    where = get_settings().data_dir / batchfiles.DIR
    old = now.timestamp() - 7 * 3600
    for name, age in ((".file-old.part", old), (".file-new.part", None), ("file-orphan.jsonl", now.timestamp() - 32 * 86400),
                      ("file-young.jsonl", now.timestamp() - 86400)):
        (where / name).write_bytes(b"x")
        if age:
            os.utime(where / name, (age, age))
    kept = now.timestamp() - 40 * 86400                          # a file in use is kept however old its mtime
    os.utime(where / f"{ids[3]}.jsonl", (kept, kept))
    out = batchfiles.prune(now)
    assert (out.expired, out.rows, out.leftovers) == (1, 1, 2)
    left = {r.public_id: r for r in rows()}
    assert set(left) == {ids[0], ids[2], ids[3]} and as_utc(left[ids[0]].deleted_at) is not None
    assert api.get(f"/v1/files/{ids[3]}/content").content == GOOD.replace(b'"a"', b'"a3"')
    assert f"{ids[0]}.jsonl" not in on_disk()
    assert {".file-new.part", "file-young.jsonl"} <= set(on_disk())
    assert ".file-old.part" not in on_disk() and "file-orphan.jsonl" not in on_disk()


def test_fy_bfile_013_the_migration_adds_two_tables_and_a_column_and_goes_down(owner, api):
    """FY-BFILE-013: 0027 adds batch_files, batches and request_log.batch_id with an index over the rows that have a
    batch only; going down to 0026 drops them and nothing else (request-log rows stay, and on SQLite the request log
    still never gives an id twice); up again brings them back empty."""
    from alembic import command
    from sqlalchemy import inspect, text

    from forgeyard.db import get_engine
    from forgeyard.migrate import alembic_config, upgrade

    def shape():
        insp = inspect(get_engine())
        idx = {i["name"]: i for i in insp.get_indexes("request_log")}
        with get_engine().connect() as conn:
            auto = (conn.dialect.name != "sqlite" or "AUTOINCREMENT" in conn.execute(text(
                "SELECT sql FROM sqlite_master WHERE name = 'request_log'")).scalar())
            where = (conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'ix_request_log_batch'")).scalar()
                     if conn.dialect.name == "sqlite" else conn.execute(text(
                         "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_request_log_batch'")).scalar())
            logged = conn.execute(text("SELECT count(*) FROM request_log")).scalar()
        return (set(insp.get_table_names()), {c["name"] for c in insp.get_columns("request_log")}, idx, where, auto,
                logged)

    upload(api, jsonl(line("x", method="GET")))                   # one request-log row
    requestlog.write()
    tables, cols, idx, where, auto, logged = shape()
    assert {"batch_files", "batches"} <= tables and "batch_id" in cols and "ix_request_log_batch" in idx
    assert "batch_id IS NOT NULL" in where and auto and logged == 1
    with server_stopped(owner):
        cfg = alembic_config()
        with get_engine().begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "0026_notifications")
        t2, c2, i2, w2, a2, l2 = shape()
        # backup_runs (0031, 1.7.0) and node_teams (0032, 1.7.1) come with later migrations.
        assert t2 == tables - {"batch_files", "batches", "backup_runs", "node_teams", "datasets",
                                                    "training_jobs", "training_events"} and c2 == cols - {"batch_id"}
        assert "ix_request_log_batch" not in i2
        assert w2 is None and a2 and l2 == 1
        upgrade()
    assert shape()[:2] == (tables, cols) and rows() == []


# ------------------------------------------------------------------ the official SDK
def test_fy_bfile_011_the_openai_sdk(api):
    """FY-BFILE-011: the official OpenAI Python SDK uploads (with expires_after), waits for processing, lists, retrieves,
    reads the content and deletes; an unknown id raises its NotFoundError with code file_not_found."""
    key = api.headers["Authorization"].split()[1]
    sdk = OpenAI(api_key=key, base_url="http://localhost/v1", http_client=api, max_retries=0)
    f = sdk.files.create(file=("sdk.jsonl", GOOD), purpose="batch",
                         expires_after={"anchor": "created_at", "seconds": 7200})
    assert f.purpose == "batch" and f.bytes == len(GOOD) and f.expires_at - f.created_at == 7200
    assert sdk.files.wait_for_processing(f.id).status == "processed"
    assert [x.id for x in sdk.files.list(purpose="batch")] == [f.id]
    assert sdk.files.retrieve(f.id).filename == "sdk.jsonl"
    assert sdk.files.content(f.id).read() == GOOD
    assert sdk.files.delete(f.id).deleted is True
    with pytest.raises(NotFoundError) as e:
        sdk.files.retrieve(f.id)
    assert e.value.code == "file_not_found"


def test_fy_bfile_012_the_request_log_names_refused_uploads_only(owner, api):
    """FY-BFILE-012: a refused upload leaves a request-log row for the endpoint files with its code (never the file's
    content); an upload, a list, a read and a delete that succeed leave none (they are not model requests)."""
    fid = upload(api).json()["id"]
    api.get("/v1/files")
    api.get(f"/v1/files/{fid}/content")
    api.delete(f"/v1/files/{fid}")
    upload(api, jsonl(line("secret-prompt-id", method="GET")))
    requestlog.write()
    r = owner.get("/api/requests").json()["requests"]
    assert [(x["endpoint"], x["status"], x["error_code"]) for x in r] == [("files", 400, "invalid_method")]
    assert "secret-prompt-id" not in json.dumps(r)
