"""The Batch API (1.6.6, #192): /v1/batches in OpenAI's shapes, run by the gateway on spare local slots (FY-BATCH-*).

A batch belongs to the key that made it; its lines run only on slots a replica has to spare (25 % of its concurrency,
at least 1, kept for live requests; never while a live request waits; never on a cloud tier); its results go to output
and error files of purpose batch_output; each line counts in usage and the request log as source `batch`, not against
the key's rpm or tpm; a quota refusal pauses it; lines in flight when the server stops run again. Scheduling (1.6.6
PR 3): a live wait halves a deployment's batch share until live requests stop waiting; keys take turns; a batch wakes
an asleep deployment once; the admin's run window; a deployment's batch_max_inflight; the rate and estimated end."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from openai import OpenAI
from sqlalchemy import select, update

from forgeyard.config import get_settings
from forgeyard.db import Batch, BatchFile, RequestLog, UsageDaily, new_session, utcnow
from forgeyard.gateway import batches, requestlog, waiting
from forgeyard.gateway.balancer import balancer
from forgeyard.gateway.usage import recorder
from tests.cloud_helpers import FakeCloud, add_provider, cloud_key, deployment_id, model_id, set_tiers
from tests.conftest import add_user, make_client, sign_in
from tests.gateway_helpers import FakeEngine, api_client, make_ready, new_key
from tests.test_extensions import SAMPLE
from tests.test_metrics import scrape, value
from tests.test_routing import KEYS
from tests.test_scheduler import deploy, seed_catalog
from tests.waits import wait_until
from tests.workload_helpers import make_node

PW = "quiet-meadow-4821"
# What a request-log row exported in 1.6.5 (forgeyard/gateway/requestlog.py export_row): rows that are not batch lines
# must keep exactly these fields, since an extension's checkpoints hash the export events.
V165_EXPORT = ("row_id", "at", "request_id", "source", "key_id", "team_id", "user_id", "endpoint", "model",
               "deployment_id", "node_id", "replica_id", "target", "tier", "spilled", "stream", "status", "error_code",
               "prompt_tokens", "completion_tokens", "cached_tokens", "reasoning_tokens", "latency_ms", "first_byte_ms",
               "wait_ms", "bytes_in", "bytes_out", "cost_micros", "ip")
CHAT = "/v1/chat/completions"
# OpenAI's batch object, field by field.
OPENAI_BATCH = {"id", "object", "endpoint", "model", "errors", "input_file_id", "completion_window", "status",
                "output_file_id", "error_file_id", "created_at", "in_progress_at", "expires_at", "finalizing_at",
                "completed_at", "failed_at", "expired_at", "cancelling_at", "cancelled_at", "request_counts", "usage",
                "metadata"}


def line(cid: str, url: str = CHAT, model: str = "chat", **body) -> dict:
    b = {"model": model, "messages": [{"role": "user", "content": f"hello {cid}"}], **body}
    return {"custom_id": cid, "method": "POST", "url": url, "body": b}


def jsonl(objs) -> bytes:
    return b"".join(json.dumps(o).encode() + b"\n" for o in objs)


def upload(c, objs) -> str:
    r = c.post("/v1/files", data={"purpose": "batch"}, files={"file": ("in.jsonl", jsonl(objs), "application/jsonl")})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def create(c, fid: str, **over):
    return c.post("/v1/batches", json={"input_file_id": fid, "endpoint": CHAT, "completion_window": "24h", **over})


def start(c, n: int, prefix: str = "r") -> dict:
    r = create(c, upload(c, [line(f"{prefix}{i}") for i in range(n)]))
    assert r.status_code == 200, r.text
    return r.json()


def get(c, bid: str) -> dict:
    r = c.get(f"/v1/batches/{bid}")
    assert r.status_code == 200, r.text
    return r.json()


def until_status(c, bid: str, *statuses, timeout: float = 30.0) -> dict:
    return wait_until(lambda: (b := get(c, bid))["status"] in statuses and b, f"batch {bid} {statuses}",
                      timeout=timeout)


def results(c, fid: str) -> list[dict]:
    r = c.get(f"/v1/files/{fid}/content")
    assert r.status_code == 200, r.text
    return [json.loads(x) for x in r.content.splitlines() if x.strip()]


def code(r) -> str:
    return r.json()["error"]["code"]


def rounds_pass(n: int = 3) -> None:
    """At least `n` more dispatcher rounds, each reading the batches again (SYNC_SECONDS is 0 here)."""
    seen = batches.dispatcher.rounds
    wait_until(lambda: batches.dispatcher.rounds >= seen + n, f"{n} dispatcher rounds")


def held(engine, n: int) -> None:
    wait_until(lambda: len(engine.held) >= n, f"{n} requests held at the engine")


@pytest.fixture()
def fast(monkeypatch):
    monkeypatch.setenv("PROVIDER_ALLOW_PRIVATE_HOSTS", "true")   # the cloud stand-ins listen on 127.0.0.1
    get_settings.cache_clear()
    monkeypatch.setattr(batches, "SYNC_SECONDS", 0.0)
    monkeypatch.setattr(batches, "TICK_SECONDS", 0.02)
    monkeypatch.setattr(batches, "FLUSH_SECONDS", 0.0)
    monkeypatch.setattr(batches, "PAUSE_SECONDS", 0.05)


def _farm(owner, concurrency: int = 4, key_name: str = "laptop", **key_body):
    seed_catalog()
    node = make_node("cpu-a", features=KEYS)
    engine = FakeEngine("a", "secret-a")
    deploy(owner, "chat", "qwen3-1.7b-gguf", "llama-cpp",
           params={"gpus": 0, "threads": 2, "concurrency": concurrency}, wait=True)
    uid = make_ready("chat", [(node, engine.port, engine.secret)])[0]
    made = new_key(owner, key_name, **key_body)
    return SimpleNamespace(owner=owner, node=node, engine=engine, uid=uid, key=made["key"], key_id=made["api_key"]["id"],
                           api=api_client(owner, made["key"]))


@pytest.fixture()
def farm(fast, owner):
    ns = _farm(owner)
    yield ns
    if ns.engine.gate is not None:
        ns.engine.gate.set()
    ns.engine.close()


# ------------------------------------------------------------------ the API
def test_fy_batch_001_the_openai_sdk_runs_a_batch_end_to_end(farm):
    """FY-BATCH-001: the official OpenAI Python SDK uploads a file, creates a batch, polls it to `completed`, lists it
    and reads the output file: one line per request with its custom_id, the engine's answer and status 200, and the
    request id of its request-log row; the counts and the usage add up; the output file is a batch_output file of the
    same key, set before the batch says completed; no error file."""
    sdk = OpenAI(api_key=farm.key, base_url="http://localhost/v1", http_client=farm.api, max_retries=0)
    f = sdk.files.create(file=("in.jsonl", jsonl([line(f"q{i}") for i in range(4)])), purpose="batch")
    b = sdk.batches.create(input_file_id=f.id, endpoint=CHAT, completion_window="24h", metadata={"run": "nightly"})
    assert b.status == "validating" and b.id.startswith("batch_") and b.metadata == {"run": "nightly"}
    assert b.expires_at - b.created_at == 86400 and b.request_counts.total == 4 and b.model == "chat"
    done = wait_until(lambda: (x := sdk.batches.retrieve(b.id)).status == "completed" and x, "the batch completed")
    assert done.output_file_id and done.error_file_id is None and done.errors is None
    assert (done.request_counts.completed, done.request_counts.failed, done.request_counts.total) == (4, 0, 4)
    assert (done.usage.input_tokens, done.usage.output_tokens, done.usage.total_tokens) == (40, 80, 120)
    assert done.in_progress_at <= done.finalizing_at <= done.completed_at
    out = [json.loads(x) for x in sdk.files.content(done.output_file_id).read().splitlines()]
    assert sorted(o["custom_id"] for o in out) == [f"q{i}" for i in range(4)]
    assert all(o["response"]["status_code"] == 200 and o["error"] is None and o["id"].startswith("batch_req_")
               and o["response"]["body"]["choices"][0]["message"]["content"] == "hello from a" for o in out)
    assert sdk.files.retrieve(done.output_file_id).purpose == "batch_output"
    assert [x.id for x in sdk.batches.list()] == [b.id]
    # The engine got each request with the deployment's model name, the replica's key, never a stream.
    posts = farm.engine.posts(CHAT)
    assert len(posts) == 4 and all(p["auth"] == "Bearer secret-a" and not p["body"].get("stream") for p in posts)
    requestlog.write()
    db = new_session()
    try:
        rids = {r.request_id for r in db.scalars(select(RequestLog).where(RequestLog.batch_id.is_not(None)))}
    finally:
        db.close()
    assert rids == {o["response"]["request_id"] for o in out}


def test_fy_batch_002_create_checks_what_it_is_asked(farm):
    """FY-BATCH-002: an endpoint outside the three, a completion_window that is not 24h to the admin's longest (7 days,
    then 10 once an admin says so), metadata over 16 pairs or with long keys or values, a bad output_expires_after
    answer 400 with the field; an input file of another key answers 404 file_not_found, a batch's own output file 400
    invalid_input_file; a window of 48h or 7d is taken and sets expires_at."""
    api = farm.api
    fid = upload(api, [line("a")])
    for over, param in (({"endpoint": "/v1/images/generations"}, "endpoint"),
                        ({"completion_window": "12h"}, "completion_window"),
                        ({"completion_window": "8d"}, "completion_window"),
                        ({"completion_window": "24 hours"}, "completion_window"),
                        ({"completion_window": 24}, "completion_window"),
                        ({"metadata": {f"k{i}": "v" for i in range(17)}}, "metadata"),
                        ({"metadata": {"k" * 65: "v"}}, "metadata"),
                        ({"metadata": {"k": "v" * 513}}, "metadata"),
                        ({"metadata": {"k": 1}}, "metadata"),
                        ({"output_expires_after": {"anchor": "created_at", "seconds": 60}}, "output_expires_after")):
        r = create(api, fid, **over)
        assert r.status_code == 400 and r.json()["error"]["param"] == param, (over, r.text)
    for window, hours in (("48h", 48), ("7d", 168)):
        b = create(api, fid, completion_window=window, metadata={f"k{i}": "v" for i in range(16)}).json()
        assert b["expires_at"] - b["created_at"] == hours * 3600 and len(b["metadata"]) == 16
    assert farm.owner.put("/api/batches/settings", json={"max_window_days": 10}).json()["settings"]["max_window_days"] \
        == 10
    assert create(api, fid, completion_window="10d").status_code == 200
    other = api_client(farm.owner, new_key(farm.owner, "other")["key"])
    r = create(other, fid)
    assert r.status_code == 404 and code(r) == "file_not_found"
    done = until_status(api, start(api, 1)["id"], "completed")
    r = create(api, done["output_file_id"])
    assert r.status_code == 400 and code(r) == "invalid_input_file"


def test_fy_batch_003_ten_active_batches_per_key(farm):
    """FY-BATCH-003: a key may have 10 batches that are not over; the 11th answers 429 too_many_active_batches, another
    key is not held back, and once one of the ten is cancelled (over) the key may make one again."""
    farm.engine.gate = threading.Event()
    fid = upload(farm.api, [line("a")])
    ids = [create(farm.api, fid).json()["id"] for _ in range(10)]
    r = create(farm.api, fid)
    assert r.status_code == 429 and code(r) == "too_many_active_batches"
    other = api_client(farm.owner, new_key(farm.owner, "other")["key"])
    assert create(other, upload(other, [line("a")])).status_code == 200
    assert farm.api.post(f"/v1/batches/{ids[-1]}/cancel").status_code == 200
    farm.engine.gate.set()
    until_status(farm.api, ids[-1], "cancelled")
    assert create(farm.api, fid).status_code == 200


def test_fy_batch_004_validation_fails_a_batch_with_its_lines(farm):
    """FY-BATCH-004: a file whose lines call another endpoint, name a second model, ask for a stream or carry an image
    ends `failed` with each problem and its line number in `errors`, and nothing reaches the engine; a model the key
    may not use and one that does not exist (both model_not_found, the same error: 1.7.1, #467) and one only a provider
    serves (no_local_target) fail it too."""
    api = farm.api
    bad = [line("a"), line("b", url="/v1/completions"), line("c", model="other"), line("d", stream=True),
           {**line("e"), "body": {"model": "chat", "messages": [{"role": "user", "content": [
               {"type": "image_url", "image_url": {"url": "http://example.com/x.png"}}]}]}}]
    b = until_status(api, create(api, upload(api, bad)).json()["id"], "failed")
    got = {(e["code"], e["line"]) for e in b["errors"]["data"]}
    assert got == {("invalid_url", 2), ("mismatched_model", 3), ("stream_not_supported", 4),
                   ("media_not_supported", 5)}
    assert b["failed_at"] and b["output_file_id"] is None
    deploy(farm.owner, "chat2", "qwen3-1.7b-gguf", "llama-cpp", params={"gpus": 0, "threads": 2}, wait=True)
    seen = []
    for name, body, model in (("only-other", {"models": ["chat2"]}, "chat"), ("plain", {}, "zzzz")):
        c = api_client(farm.owner, new_key(farm.owner, name, **body)["key"])
        b = until_status(c, create(c, upload(c, [line("a", model=model)])).json()["id"], "failed")
        seen.append(json.dumps(b["errors"]).replace(model, "MODEL"))
        assert [e["code"] for e in b["errors"]["data"]] == ["model_not_found"]
    assert seen[0] == seen[1]   # nothing tells a model the key may not use from one that does not exist
    cloud = FakeCloud("stub")
    try:
        p = add_provider(farm.owner, cloud)
        r = farm.owner.post("/api/routes", json={"served_name": "cloud-m", "api": "openai-chat", "targets": [
            {"kind": "provider", "provider_model_id": model_id(p, "gpt-mini")}]})
        assert r.status_code == 201, r.text
        c = api_client(farm.owner, cloud_key(farm.owner, "cloudy-key", "on"))
        b = until_status(c, create(c, upload(c, [line("a", model="cloud-m")])).json()["id"], "failed")
        assert [e["code"] for e in b["errors"]["data"]] == ["no_local_target"]
        assert cloud.posts() == []
    finally:
        cloud.close()
    assert farm.engine.posts() == []


def test_fy_batch_035_a_model_no_deployment_can_batch_on_fails_validation(farm):
    """FY-BATCH-035 (#418): a model whose every deployment answers one request at a time (a concurrency of 1, as the
    transformers server has) fails validation with `no_batch_slots` on body.model instead of waiting in_progress until
    its window ends; nothing reaches the engine. batch_max_inflight 0 is a pause, not this: that batch waits in
    progress (FY-BATCH-024). A model with a deployment that can take batch lines still runs."""
    api = farm.api
    deploy(farm.owner, "one-at-a-time", "qwen3-1.7b-gguf", "llama-cpp",
           params={"gpus": 0, "threads": 2, "concurrency": 1}, wait=True)
    deploy(farm.owner, "paused", "qwen3-1.7b-gguf", "llama-cpp",
           params={"gpus": 0, "threads": 2, "batch_max_inflight": 0}, wait=True)
    b = until_status(api, create(api, upload(api, [line("a", model="one-at-a-time")])).json()["id"], "failed")
    assert [(e["code"], e["param"]) for e in b["errors"]["data"]] == [("no_batch_slots", "body.model")]
    assert b["failed_at"] and b["output_file_id"] is None
    until_status(api, create(api, upload(api, [line("a", model="paused")])).json()["id"], "in_progress")
    assert farm.engine.posts() == []
    b = until_status(api, create(api, upload(api, [line("a")])).json()["id"], "completed")
    assert b["request_counts"]["completed"] == 1


def test_fy_batch_005_only_the_key_that_made_a_batch_sees_it(farm):
    """FY-BATCH-005: another key of the same person and another person's key get 404 batch_not_found for a batch's id,
    as for an id that never existed, cannot cancel it, list none of it and cannot page after it."""
    bid = start(farm.api, 1)["id"]
    add_user(farm.owner, "uma", password=PW)
    uma = sign_in(farm.owner, "uma", PW)
    for c in (api_client(farm.owner, new_key(farm.owner, "two")["key"]), api_client(uma, new_key(uma, "hers")["key"])):
        for r in (c.get(f"/v1/batches/{bid}"), c.post(f"/v1/batches/{bid}/cancel"), c.get("/v1/batches/batch_nope")):
            assert r.status_code == 404 and code(r) == "batch_not_found"
        assert c.get("/v1/batches").json()["data"] == []
        assert c.get("/v1/batches", params={"after": bid}).status_code == 400
    assert get(farm.api, bid)["id"] == bid


def test_fy_batch_006_listing_pages_newest_first(farm):
    """FY-BATCH-006: GET /v1/batches is newest first, 20 by default, pages with limit and after (has_more, first_id,
    last_id); a limit outside 1 to 100 answers 400."""
    fid = upload(farm.api, [line("a")])
    ids = [create(farm.api, fid).json()["id"] for _ in range(3)]
    page = farm.api.get("/v1/batches", params={"limit": 2}).json()
    assert [b["id"] for b in page["data"]] == ids[:0:-1] and page["has_more"] is True
    assert (page["object"], page["first_id"], page["last_id"]) == ("list", ids[2], ids[1])
    rest = farm.api.get("/v1/batches", params={"limit": 2, "after": page["last_id"]}).json()
    assert [b["id"] for b in rest["data"]] == [ids[0]] and rest["has_more"] is False
    for limit in (0, 101, "x"):
        assert farm.api.get("/v1/batches", params={"limit": limit}).status_code == 400


# ------------------------------------------------------------------ the states
def test_fy_batch_007_cancel_keeps_what_finished(farm):
    """FY-BATCH-007: cancelling a batch with lines in flight answers `cancelling`; no new line starts; the lines in
    flight finish and are written; then `cancelled`, with the error file listing the lines that never ran
    (batch_cancelled, counted as neither completed nor failed). A second cancel of a cancelled batch, and a cancel of a
    completed one, answer 409 batch_not_cancellable; the state never moves back."""
    farm.engine.gate = threading.Event()
    b = start(farm.api, 6)
    held(farm.engine, 3)
    r = farm.api.post(f"/v1/batches/{b['id']}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelling" and r.json()["cancelling_at"]
    rounds_pass()
    assert len(farm.engine.posts()) == 3            # nothing new started
    farm.engine.gate.set()
    b = until_status(farm.api, b["id"], "cancelled")
    assert b["request_counts"] == {"total": 6, "completed": 3, "failed": 0} and b["cancelled_at"]
    assert len(results(farm.api, b["output_file_id"])) == 3
    errs = results(farm.api, b["error_file_id"])
    assert len(errs) == 3 and {e["error"]["code"] for e in errs} == {"batch_cancelled"}
    assert {e["custom_id"] for e in errs} | {o["custom_id"] for o in results(farm.api, b["output_file_id"])} == \
        {f"r{i}" for i in range(6)}
    for bid in (b["id"], until_status(farm.api, start(farm.api, 1, "z")["id"], "completed")["id"]):
        r = farm.api.post(f"/v1/batches/{bid}/cancel")
        assert r.status_code == 409 and code(r) == "batch_not_cancellable"
    assert get(farm.api, b["id"])["status"] == "cancelled"


def test_fy_batch_008_the_state_machine_has_only_its_moves(farm, monkeypatch):
    """FY-BATCH-008: validating → in_progress → finalizing → completed; validating → failed; validating or
    in_progress → expired; validating or in_progress → cancelling → cancelled. Any other move raises, a move stamps
    the time it was made, and a move from a state the row no longer has (another writer moved it) is refused."""
    async def idle():
        return None
    monkeypatch.setattr(batches.dispatcher, "round", idle)   # the rows below are this test's alone
    db = new_session()
    try:
        f = db.scalar(select(BatchFile).where(BatchFile.public_id == upload(farm.api, [line("a")])))
    finally:
        db.close()
    allowed = {("validating", "in_progress"), ("validating", "failed"), ("validating", "cancelling"),
               ("validating", "expired"), ("in_progress", "finalizing"), ("in_progress", "cancelling"),
               ("in_progress", "expired"), ("finalizing", "completed"), ("cancelling", "cancelled")}
    now = utcnow()
    for a in batches.STATUSES:
        for b in batches.STATUSES:
            row = Batch(id=1, public_id="batch_x", status=a)
            if (a, b) in allowed:
                continue   # moved for real below
            with pytest.raises(ValueError):
                batches.move(None, row, b, now)
            assert row.status == a
    db = new_session()
    try:
        made = []
        for path in (["in_progress", "finalizing", "completed"], ["failed"], ["expired"], ["cancelling", "cancelled"],
                     ["in_progress", "expired"], ["in_progress", "cancelling", "cancelled"]):
            row = Batch(public_id=batches.new_public_id(), key_id=1, endpoint=CHAT, model="m", input_file_id=f.id,
                        completion_window="24h", status="validating", expires_at=now, total=0, completed=0, failed=0,
                        prompt_tokens=0, completion_tokens=0, cached_tokens=0, reasoning_tokens=0, woken=False)
            db.add(row)
            db.commit()
            for to in path:
                batches.move(db, row, to, now)
                db.commit()
            made.append((row.id, path[-1]))
        for bid, last in made:
            row = db.get(Batch, bid, populate_existing=True)
            assert row.status == last and getattr(row, batches.STAMP[last]) is not None
        # A move from a state the row no longer has in the database is refused: the other writer's move stays.
        row = db.get(Batch, made[3][0])
        stale = Batch(id=row.id, public_id=row.public_id, status="validating")
        with pytest.raises(batches.Moved):
            batches.move(db, stale, "in_progress", now)
        db.rollback()
        assert db.get(Batch, row.id, populate_existing=True).status == "cancelled"
    finally:
        db.close()


def test_fy_batch_009_a_batch_past_its_window_expires_with_what_it_finished(farm):
    """FY-BATCH-009: when the window ends, no new line starts; lines in flight finish and are kept; the batch is
    `expired`, the output file holds the finished lines and the error file the rest with batch_expired."""
    farm.engine.gate = threading.Event()
    b = start(farm.api, 5)
    held(farm.engine, 3)
    db = new_session()
    try:
        db.execute(update(Batch).where(Batch.public_id == b["id"]).values(expires_at=utcnow() - timedelta(seconds=1)))
        db.commit()
    finally:
        db.close()
    rounds_pass()
    farm.engine.gate.set()
    b = until_status(farm.api, b["id"], "expired")
    assert b["expired_at"] and b["request_counts"]["completed"] == 3 and len(farm.engine.posts()) == 3
    assert len(results(farm.api, b["output_file_id"])) == 3
    assert [e["error"]["code"] for e in results(farm.api, b["error_file_id"])] == ["batch_expired"] * 2


def test_fy_batch_010_a_revoked_key_stops_its_batch(farm):
    """FY-BATCH-010: revoking the key of a running batch cancels it within a dispatcher round: the lines in flight
    finish, the rest go to the error file with revoked_api_key, and `errors` says why."""
    farm.engine.gate = threading.Event()
    b = start(farm.api, 6)
    held(farm.engine, 3)
    assert farm.owner.delete(f"/api/keys/{farm.key_id}").status_code in (200, 204)
    db = new_session()
    try:
        wait_until(lambda: db.scalar(select(Batch.status).where(Batch.public_id == b["id"]).execution_options(
            populate_existing=True)) == "cancelling", "the batch cancelling")
    finally:
        db.close()
    farm.engine.gate.set()
    db = new_session()
    try:
        row = wait_until(lambda: (x := db.scalar(select(Batch).where(Batch.public_id == b["id"]).execution_options(
            populate_existing=True))).status == "cancelled" and x, "the batch cancelled")
        assert [e["code"] for e in row.errors] == ["revoked_api_key"] and row.completed == 3
        err = db.get(BatchFile, row.error_file_id)
        lines = (get_settings().data_dir / err.path).read_bytes().splitlines()
        assert [json.loads(x)["error"]["code"] for x in lines] == ["revoked_api_key"] * 3
    finally:
        db.close()
    assert len(farm.engine.posts()) == 3


# ------------------------------------------------------------------ spare slots
def test_fy_batch_011_the_reserve(farm):
    """FY-BATCH-011: concurrency 4 keeps 1 slot for live requests: a batch of 6 has at most 3 lines in flight however
    long they take, and a live request sent meanwhile is served at once on the 4th slot; batch slots are marked as
    such (not autoscaling load). The share: 1 → none, 2 → 1, 4 → 3, 32 → 24, no concurrency → none."""
    assert [batches.batch_cap(c) for c in (1, 2, 3, 4, 8, 32, None)] == [0, 1, 2, 3, 6, 24, 0]
    farm.engine.gate = threading.Event()
    b = start(farm.api, 6)
    held(farm.engine, 3)
    rounds_pass()
    assert len(farm.engine.posts()) == 3 and balancer.inflight[farm.uid] == 3
    assert balancer.batch[farm.uid] == 3 and balancer.live_in_flight(farm.uid) == 0
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("r", farm.api.post(CHAT, json={
        "model": "chat", "messages": [{"role": "user", "content": "live"}]})))
    t.start()
    held(farm.engine, 4)
    assert balancer.live_in_flight(farm.uid) == 1
    rounds_pass()
    assert len(farm.engine.posts()) == 4             # the batch did not take the slot the live request freed
    farm.engine.gate.set()
    t.join()
    assert out["r"].status_code == 200 and out["r"].headers["x-forgeyard-target"] == "local:chat#0"
    assert until_status(farm.api, b["id"], "completed")["request_counts"]["completed"] == 6


def test_fy_batch_012_a_deployment_of_one_slot_runs_no_batch_line(fast, owner):
    """FY-BATCH-012: concurrency 1: the reserve takes the only slot, so no batch line could ever start; validation
    fails the batch with no_batch_slots (#418, 1.6.8; it waited in progress before) and no line reaches the engine."""
    farm = _farm(owner, concurrency=1)
    try:
        b = until_status(farm.api, start(farm.api, 2)["id"], "failed")
        assert [(e["code"], e["param"]) for e in b["errors"]["data"]] == [("no_batch_slots", "body.model")]
        rounds_pass(5)
        assert farm.engine.posts() == []
    finally:
        farm.engine.close()


def test_fy_batch_013_no_line_starts_while_a_live_request_waits(farm):
    """FY-BATCH-013: while a live request waits in the deployment's fair line, a batch starts nothing, though every
    slot is free; once the line is empty its lines run."""
    async def join():
        return waiting.line("chat#0").join()
    ln = waiting.line("chat#0")
    w = asyncio.run(join())
    try:
        b = start(farm.api, 2)
        until_status(farm.api, b["id"], "in_progress")
        rounds_pass(5)
        assert farm.engine.posts() == []
    finally:
        ln.leave(w)
    assert until_status(farm.api, b["id"], "completed")["request_counts"]["completed"] == 2


def test_fy_batch_014_batch_lines_never_spill_to_the_cloud(farm):
    """FY-BATCH-014: a route with a cloud tier after the local one, a key that may spill: while the local spare slots
    are taken the other lines wait for them; the provider never hears of the batch."""
    cloud = FakeCloud("stub")
    try:
        p = add_provider(farm.owner, cloud)
        set_tiers(farm.owner, "chat", [[("local", deployment_id(farm.owner, "chat"))],
                                       [("provider", model_id(p, "gpt-mini"))]])
        c = api_client(farm.owner, cloud_key(farm.owner, "spill-key", "fallback"))
        farm.engine.gate = threading.Event()
        b = start(c, 6)
        held(farm.engine, 3)
        rounds_pass()
        assert cloud.posts() == [] and len(farm.engine.posts()) == 3
        farm.engine.gate.set()
        assert until_status(c, b["id"], "completed")["request_counts"]["completed"] == 6
        assert cloud.posts() == [] and len(farm.engine.posts()) == 6
    finally:
        cloud.close()


# ------------------------------------------------------------------ usage and limits
def test_fy_batch_015_usage_and_the_request_log_say_batch_and_skip_the_rate_limits(fast, owner):
    """FY-BATCH-015: with a team key limited to 1 request a minute, a batch of 3 completes (batch lines are not counted
    against rpm/tpm); each line is a request-log row with source batch, its batch id and team, and usage counts them
    under source batch and the key's team; the key's one live request a minute is still there, and the next is 429. A
    batch row exports its batch id; a live row exports exactly the fields of 1.6.5 (extension checkpoints hash them)."""
    assert owner.post("/api/teams", json={"name": "ml", "title": "ML"}).status_code in (200, 201)
    farm = _farm(owner, key_name="team-key", team="ml", rpm=1)
    try:
        b = until_status(farm.api, start(farm.api, 3)["id"], "completed")
        assert b["request_counts"]["completed"] == 3
        live = {"model": "chat", "messages": [{"role": "user", "content": "hi"}]}
        assert farm.api.post(CHAT, json=live).status_code == 200
        r = farm.api.post(CHAT, json=live)
        assert r.status_code == 429 and code(r) == "rate_limit_exceeded"
        recorder.flush()
        requestlog.write()
        db = new_session()
        try:
            bid = db.scalar(select(Batch.id).where(Batch.public_id == b["id"]))
            rows = db.scalars(select(RequestLog).where(RequestLog.source == "batch")).all()
            assert len(rows) == 3 and {r.batch_id for r in rows} == {bid} and all(r.team_id for r in rows)
            assert {(r.status, r.endpoint, r.deployment_id is not None) for r in rows} == \
                {(200, "chat/completions", True)}
            # A batch line's row exports its batch; a live row exports exactly the fields it did before 1.6.6.
            assert requestlog.export_row(rows[0])["batch_id"] == bid
            [live_row] = db.scalars(select(RequestLog).where(RequestLog.source == "api", RequestLog.status == 200)).all()
            assert set(requestlog.export_row(live_row)) == set(V165_EXPORT)
            u = db.scalars(select(UsageDaily).where(UsageDaily.source == "batch")).all()
            assert sum(x.requests for x in u) == 3 and sum(x.prompt_tokens for x in u) == 30
            assert {x.team_id for x in u} == {rows[0].team_id}
        finally:
            db.close()
    finally:
        farm.engine.close()


def test_fy_batch_016_metrics(farm):
    """FY-BATCH-016: /metrics shows batch lines by what became of them, batches by status, and the batch lines in
    flight per deployment; batch lines count as requests of source batch."""
    farm.engine.gate = threading.Event()
    b = start(farm.api, 4)
    held(farm.engine, 3)
    text = scrape(farm.owner)
    assert value(text, "forgeyard_batch_slots_in_flight", deployment="chat") == 3
    assert value(text, "forgeyard_batches", status="in_progress") == 1
    before = value(text, "forgeyard_batch_lines_total", status="completed")
    farm.engine.gate.set()
    until_status(farm.api, b["id"], "completed")
    text = scrape(farm.owner)
    assert value(text, "forgeyard_batch_lines_total", status="completed") - before == 4
    assert value(text, "forgeyard_batches", status="completed") == 1
    assert value(text, "forgeyard_batch_slots_in_flight", deployment="chat") == 0
    assert value(text, "forgeyard_gateway_requests_total", endpoint="chat/completions", model="chat", status="200",
                 source="batch", target="local") >= 4


# ------------------------------------------------------------------ extensions
@pytest.fixture()
def sample(monkeypatch):
    from forgeyard import extensions
    from tests.fixtures import ext_sample

    monkeypatch.setattr(extensions, "discover", lambda: [SAMPLE])
    ext_sample.reset()
    yield ext_sample
    ext_sample.reset()


def test_fy_batch_017_a_quota_refusal_pauses_the_batch(sample, fast, owner):
    """FY-BATCH-017: while the extension's gateway check refuses the key (a token quota), the batch stays in progress,
    nothing reaches the engine and no line fails; once the quota allows it again the lines run."""
    farm = _farm(owner)
    try:
        sample.REFUSE_KEYS.add("laptop")
        b = start(farm.api, 2)
        until_status(farm.api, b["id"], "in_progress")
        rounds_pass(5)
        now = get(farm.api, b["id"])
        assert farm.engine.posts() == [] and now["status"] == "in_progress" and now["request_counts"]["failed"] == 0
        sample.REFUSE_KEYS.clear()
        b = until_status(farm.api, b["id"], "completed")
        assert b["request_counts"] == {"total": 2, "completed": 2, "failed": 0}
    finally:
        farm.engine.close()


def test_fy_batch_018_the_three_hooks(sample, fast, owner):
    """FY-BATCH-018: batch_admit refuses a new batch with its status and code (no batch is made) and sees its model and
    lines; batch_hold keeps a batch's lines off a held deployment; batch_order decides which batch takes the spare
    slots first (the newest, here)."""
    farm = _farm(owner)
    try:
        fid = upload(farm.api, [line("a")])
        sample.BATCH_REFUSE.add("laptop")
        r = create(farm.api, fid)
        assert r.status_code == 402 and code(r) == "sample_batch_quota"
        assert {"hook": "admit", "key": "laptop", "model": "chat", "total": 1} in sample.BATCH_SEEN
        assert farm.api.get("/v1/batches").json()["data"] == []
        sample.BATCH_REFUSE.clear()
        sample.BATCH_HOLD.add("chat")
        sample.BATCH_ORDER.add("newest")
        farm.engine.gate = threading.Event()
        old = start(farm.api, 3, "old")
        new = start(farm.api, 3, "new")
        until_status(farm.api, new["id"], "in_progress")
        rounds_pass(5)
        assert farm.engine.posts() == []
        assert {"hook": "hold", "batch": old["id"], "deployment": "chat"} in sample.BATCH_SEEN
        sample.BATCH_HOLD.clear()
        held(farm.engine, 3)
        assert sorted(p["body"]["messages"][0]["content"] for p in farm.engine.posts()) == \
            ["hello new0", "hello new1", "hello new2"]
        farm.engine.gate.set()
        until_status(farm.api, old["id"], "completed")
    finally:
        if farm.engine.gate is not None:
            farm.engine.gate.set()
        farm.engine.close()


# ------------------------------------------------------------------ restarts
def test_fy_batch_019_lines_in_flight_at_a_stop_run_again(fast, owner):
    """FY-BATCH-019: the server stops with 3 lines finished and 2 in flight; after the start the batch goes on: the 2
    run again (at least once), the 3 that finished are not sent again, and the output file holds each line once."""
    farm = _farm(owner)
    first, second = threading.Event(), threading.Event()
    farm.engine.gate = first
    b = start(farm.api, 5)
    held(farm.engine, 3)
    farm.engine.gate = second               # the next lines wait at the second gate
    first.set()
    held(farm.engine, 5)                    # 3 answered, 2 more in flight
    wait_until(lambda: get(farm.api, b["id"])["request_counts"]["completed"] == 3, "3 lines written")
    owner.__exit__(None, None, None)        # the server stops
    farm.engine.gate = None
    second.set()                            # the engine finishes them; nobody is there to write them
    again = make_client()
    again.__enter__()
    try:
        api = api_client(again, farm.key)
        b = until_status(api, b["id"], "completed")
        assert b["request_counts"] == {"total": 5, "completed": 5, "failed": 0}
        out = results(api, b["output_file_id"])
        assert sorted(o["custom_id"] for o in out) == [f"r{i}" for i in range(5)]
        sent = [p["body"]["messages"][0]["content"] for p in farm.engine.posts()]
        assert len(sent) == 7 and len(set(sent)) == 5   # the two in flight ran twice, nothing else
    finally:
        again.__exit__(None, None, None)
        farm.engine.close()


def test_fy_batch_020_a_torn_last_line_is_cut_and_run_again(fast, owner):
    """FY-BATCH-020: an output file whose last line was cut off mid-write (the server died) loses that line at the
    start; its request runs again and the file is valid JSON lines."""
    farm = _farm(owner)
    b = until_status(farm.api, start(farm.api, 2)["id"], "completed")
    owner.__exit__(None, None, None)
    out_path, _ = batches._paths(b["id"])
    lines = out_path.read_bytes().splitlines(keepends=True)
    out_path.write_bytes(lines[0] + lines[1][:20])          # a torn second line
    db = new_session()
    try:
        row = db.scalar(select(Batch).where(Batch.public_id == b["id"]))
        db.execute(update(BatchFile).where(BatchFile.id == row.output_file_id).values(deleted_at=utcnow()))
        row.status, row.output_file_id, row.completed_at, row.finalizing_at = "in_progress", None, None, None
        db.commit()
    finally:
        db.close()
    again = make_client()
    again.__enter__()
    try:
        api = api_client(again, farm.key)
        b = until_status(api, b["id"], "completed")
        out = results(api, b["output_file_id"])
        assert sorted(o["custom_id"] for o in out) == ["r0", "r1"] and b["request_counts"]["completed"] == 2
        assert len(farm.engine.posts()) == 3
    finally:
        again.__exit__(None, None, None)
        farm.engine.close()


def test_fy_batch_021_output_expires_after_sets_how_long_results_are_kept(farm):
    """FY-BATCH-021: a batch made with output_expires_after keeps its output file that many seconds after the file was
    made; without it, the server's retention (7 days); a value longer than the retention is cut to the retention, as
    for an uploaded file's expires_after."""
    def kept(**over) -> int:
        r = create(farm.api, upload(farm.api, [line("a"), line("b")]), **over)
        assert r.status_code == 200, r.text
        done = until_status(farm.api, r.json()["id"], "completed")
        f = farm.api.get(f"/v1/files/{done['output_file_id']}").json()
        return f["expires_at"] - f["created_at"]

    assert kept(output_expires_after={"anchor": "created_at", "seconds": 7200}) == 7200
    assert kept() == 7 * 86400
    assert kept(output_expires_after={"anchor": "created_at", "seconds": 30 * 86400}) == 7 * 86400


# ------------------------------------------------------------------ scheduling (1.6.6 PR 3)
def live(api, text: str):
    return api.post(CHAT, json={"model": "chat", "messages": [{"role": "user", "content": text}]})


def in_background(fn) -> tuple[threading.Thread, dict]:
    out: dict = {}
    t = threading.Thread(target=lambda: out.setdefault("r", fn()), daemon=True)
    t.start()
    return t, out


def sent(engine, prefix: str = "hello ") -> list[str]:
    """What each request held at the engine asked, in the order they reached it."""
    return [b["messages"][0]["content"][len(prefix):] for b in engine.held]


def hhmm(hours: float) -> str:
    """The UTC time `hours` from now, as HH:MM."""
    t = utcnow() + timedelta(hours=hours)
    return f"{t.hour:02d}:{t.minute:02d}"


def set_window(owner, window):
    """Set the run window and wait until the dispatcher reads it (it does at its next sync): a line released before
    that could start under the old window."""
    r = owner.put("/api/batches/settings", json={"run_window": window})
    assert r.status_code == 200, r.text
    got = r.json()["settings"]["run_window"]
    wait_until(lambda: batches.dispatcher.run_window == got, "the dispatcher reads the run window")
    return got


def dep_params(c, **params):
    did = deployment_id(c, "chat")
    return c.patch(f"/api/deployments/{did}", json={"params": params})


def test_fy_batch_022_a_live_wait_halves_the_batch_share_until_live_requests_stop_waiting(farm, monkeypatch):
    """FY-BATCH-022: concurrency 4 (3 batch slots): with 3 batch lines in flight, one live request takes the reserve
    slot at once; a second finds no free slot and waits in the engine's queue. The batch share of the deployment halves
    (3 → 1): once those requests finish, only 1 batch line runs, though rule 3 would allow 2 next to the live one;
    without further live waits the share comes back a slot at a time, to 3. Both live requests are answered."""
    # timing: the share stays halved for RECOVER_SECONDS; 60 s here, far longer than the checks below take.
    monkeypatch.setattr(batches, "RECOVER_SECONDS", 60.0)
    first, second = threading.Event(), threading.Event()
    farm.engine.gate = first
    b = start(farm.api, 12)
    held(farm.engine, 3)
    t1, out1 = in_background(lambda: live(farm.api, "live a"))
    held(farm.engine, 4)
    assert balancer.live_in_flight(farm.uid) == 1          # the reserve slot, at once
    t2, out2 = in_background(lambda: live(farm.api, "live b"))
    held(farm.engine, 5)                                   # 5 > 4 slots: it waits in the engine's own queue
    rounds_pass()
    farm.engine.gate = second
    first.set()
    t1.join(10)
    t2.join(10)
    assert out1["r"].status_code == 200 and out2["r"].status_code == 200
    held(farm.engine, 6)
    rounds_pass(5)
    assert len(farm.engine.held) == 6 and balancer.batch.get(farm.uid) == 1    # halved: 1, not 3
    # timing: one slot back per RECOVER_SECONDS without a live wait; 0.05 s now, so it is whole again at once.
    monkeypatch.setattr(batches, "RECOVER_SECONDS", 0.05)
    wait_until(lambda: balancer.batch.get(farm.uid) == 3, "the batch share back to 3")
    second.set()
    farm.engine.gate = None
    assert until_status(farm.api, b["id"], "completed")["request_counts"]["completed"] == 12


def test_fy_batch_023_keys_take_turns_and_live_keeps_its_reserve(farm):
    """FY-BATCH-023: two keys with a batch each, the second made after the first: when the spare slots free up, they
    go to the keys in turn (2 and 1 of 3), not all to the older batch; a live request is still served at once on the
    reserve slot; both batches complete."""
    other = api_client(farm.owner, new_key(farm.owner, "desk")["key"])
    set_window(farm.owner, {"start": hhmm(2), "end": hhmm(3)})       # nothing starts while both are made
    farm.engine.gate = threading.Event()
    a = start(farm.api, 6, "a")
    b = start(other, 6, "b")
    until_status(other, b["id"], "in_progress")
    until_status(farm.api, a["id"], "in_progress")
    rounds_pass()
    assert farm.engine.posts() == []
    set_window(farm.owner, None)
    held(farm.engine, 3)
    rounds_pass()
    assert sorted(sent(farm.engine)) == ["a0", "a1", "b0"]           # a, b, a: the older batch's key first
    t, out = in_background(lambda: live(farm.api, "live"))
    held(farm.engine, 4)
    assert balancer.live_in_flight(farm.uid) == 1 and balancer.batch[farm.uid] == 3
    farm.engine.gate.set()
    t.join(10)
    assert out["r"].status_code == 200
    for c, x in ((farm.api, a), (other, b)):
        assert until_status(c, x["id"], "completed")["request_counts"]["completed"] == 6


def test_fy_batch_024_a_batch_wakes_an_asleep_deployment_once(farm):
    """FY-BATCH-024: a batch for an asleep deployment wakes it at its first line (the event names the batch, the row
    says `woken`), unless the deployment takes no batch lines (`batch_max_inflight` 0); its lines run once a replica is
    ready. The deployment then sleeps by the normal rules once nothing used it; the same batch does not wake it a
    second time (it waits, in progress), also after a server restart."""
    from tests.test_deploy_edit import set_replica, workload
    from tests.test_wake import later, nap, wake_up, woken_events
    from forgeyard.workloads import sleep

    nap(farm.owner, "chat", replicas=1)
    assert dep_params(farm.owner, batch_max_inflight=0).status_code == 200
    gen = workload("chat").generation
    farm.engine.gate = threading.Event()
    b = start(farm.api, 6)
    until_status(farm.api, b["id"], "in_progress")
    rounds_pass(5)
    assert workload("chat").desired_state == "asleep"               # no batch line may run there: not woken
    assert dep_params(farm.owner, batch_max_inflight=None).status_code == 200
    wait_until(lambda: workload("chat").desired_state == "running", "the batch woke chat")
    assert woken_events("chat") == [f"Woken by batch {b['id']} (generation {gen + 1})."]
    db = new_session()
    try:
        assert db.scalar(select(Batch.woken).where(Batch.public_id == b["id"])) is True
    finally:
        db.close()
    wake_up("chat", [(farm.node, farm.engine.port, farm.engine.secret)])
    held(farm.engine, 3)
    set_window(farm.owner, {"start": hhmm(2), "end": hhmm(3)})       # the rest waits for the window
    farm.engine.gate.set()
    wait_until(lambda: get(farm.api, b["id"])["request_counts"]["completed"] == 3, "3 lines answered")
    rounds_pass()
    assert "chat" in sleep.sweep_once(later(31))                     # nothing uses it: it sleeps as usual
    set_replica("chat", 0, state="stopped")
    assert workload("chat").desired_state == "asleep"
    set_window(farm.owner, None)
    rounds_pass(5)
    assert workload("chat").desired_state == "asleep" and len(woken_events("chat")) == 1
    now = get(farm.api, b["id"])
    assert now["status"] == "in_progress" and now["request_counts"]["completed"] == 3
    farm.owner.__exit__(None, None, None)                            # nor after a restart: `woken` is in its row
    again = make_client()
    again.__enter__()
    try:
        api = api_client(again, farm.key)
        until_status(api, b["id"], "in_progress")
        rounds_pass(5)
        assert workload("chat").desired_state == "asleep" and len(woken_events("chat")) == 1
        assert api.post(f"/v1/batches/{b['id']}/cancel").status_code == 200
        until_status(api, b["id"], "cancelled")
    finally:
        again.__exit__(None, None, None)


def test_fy_batch_025_the_run_window(farm):
    """FY-BATCH-025: an admin sets one server-wide run window (`run_window`, HH:MM on its own time zone, UTC when left
    out; audited as batch.settings_changed; null removes it; a bad one answers 422 bad_run_window). Its start is in
    the window and its end is not, over midnight too. Outside it a batch starts no line and still expires at its own
    expires_at; inside it the lines run."""
    for bad in ({"start": "24:00", "end": "08:00"}, {"start": "8:00", "end": "09:00"}, {"start": "20:00", "end": "20:00"},
                {"start": "20:00", "end": "08:00", "tz": "Mars/Olympus"}, {"start": "20:00"}, "20:00-08:00",
                {"start": "20:00", "end": "08:00", "days": "mon"}):
        r = farm.owner.put("/api/batches/settings", json={"run_window": bad})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_run_window", (bad, r.text)
    assert set_window(farm.owner, {"start": "20:00", "end": "08:00"}) == {"start": "20:00", "end": "08:00", "tz": "UTC"}
    assert farm.owner.get("/api/batches/settings").json()["settings"]["run_window"]["tz"] == "UTC"
    db = new_session()
    try:
        from forgeyard.db import AuditEvent
        ev = db.scalars(select(AuditEvent).where(AuditEvent.action == "batch.settings_changed")).all()[-1]
        assert ev.detail["before"]["run_window"] is None and ev.detail["after"]["run_window"]["start"] == "20:00"
    finally:
        db.close()
    from datetime import datetime, timezone
    night = {"start": "20:00", "end": "08:00", "tz": "UTC"}
    day_taipei = {"start": "09:00", "end": "17:00", "tz": "Asia/Taipei"}
    at = lambda h, m: datetime(2026, 12, 2, h, m, tzinfo=timezone.utc)   # noqa: E731
    assert [batches.batchfiles.window_open(night, at(h, m)) for h, m in ((19, 59), (20, 0), (0, 0), (7, 59), (8, 0))] \
        == [False, True, True, True, False]
    assert [batches.batchfiles.window_open(day_taipei, at(h, m)) for h, m in ((0, 59), (1, 0), (8, 59), (9, 0))] \
        == [False, True, True, False]                                 # Taipei is UTC+8
    assert batches.batchfiles.window_open(None, at(3, 0)) is True
    set_window(farm.owner, {"start": hhmm(2), "end": hhmm(3)})       # now is outside
    b = start(farm.api, 3)
    until_status(farm.api, b["id"], "in_progress")
    rounds_pass(5)
    assert farm.engine.posts() == []
    db = new_session()
    try:
        db.execute(update(Batch).where(Batch.public_id == b["id"]).values(expires_at=utcnow() - timedelta(seconds=1)))
        db.commit()
    finally:
        db.close()
    b = until_status(farm.api, b["id"], "expired")
    assert [e["error"]["code"] for e in results(farm.api, b["error_file_id"])] == ["batch_expired"] * 3
    set_window(farm.owner, {"start": hhmm(-1), "end": hhmm(1)})      # now is inside
    assert until_status(farm.api, start(farm.api, 3, "z")["id"], "completed")["request_counts"]["completed"] == 3
    assert farm.owner.put("/api/batches/settings", json={"run_window": None}).json()["settings"]["run_window"] is None


def test_fy_batch_026_batch_max_inflight_caps_a_deployment(fast, owner):
    """FY-BATCH-026: a deployment's `batch_max_inflight` (0 to 1,024; changing it restarts nothing) caps its batch
    lines in flight below what the reserve leaves: concurrency 8 (6 spare) with 2 runs 2 at a time; 0 runs none;
    removing it (null) gives the reserve's 6 back. Live requests are not capped by it."""
    farm = _farm(owner, concurrency=8)
    try:
        for bad in (-1, 1025, "many", 2.5):
            r = dep_params(owner, batch_max_inflight=bad)
            assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_params", (bad, r.text)
        r = dep_params(owner, batch_max_inflight=2)
        assert r.status_code == 200 and r.json()["restart"] == "none", r.text
        first, second = threading.Event(), threading.Event()
        farm.engine.gate = first
        b = start(farm.api, 12)
        held(farm.engine, 2)
        rounds_pass(5)
        assert len(farm.engine.held) == 2 and balancer.batch[farm.uid] == 2
        ts = [in_background(lambda i=i: live(farm.api, f"live {i}")) for i in range(3)]
        held(farm.engine, 5)                                         # live requests: not held back by the cap
        assert dep_params(owner, batch_max_inflight=0).status_code == 200
        farm.engine.gate = second
        first.set()
        for t, out in ts:
            t.join(10)
            assert out["r"].status_code == 200
        wait_until(lambda: get(farm.api, b["id"])["request_counts"]["completed"] == 2, "2 lines answered")
        rounds_pass(5)
        assert len(farm.engine.held) == 5 and get(farm.api, b["id"])["status"] == "in_progress"
        assert dep_params(owner, batch_max_inflight=None).status_code == 200
        held(farm.engine, 11)
        rounds_pass()
        assert balancer.batch[farm.uid] == 6
        second.set()
        farm.engine.gate = None
        assert until_status(farm.api, b["id"], "completed")["request_counts"]["completed"] == 12
    finally:
        if farm.engine.gate is not None:
            farm.engine.gate.set()
        farm.engine.close()


def test_fy_batch_027_the_rate_and_the_estimated_end(farm):
    """FY-BATCH-027: a running batch's progress (for the console; OpenAI's batch object has no such field) is the lines
    it finished per minute over the last 5 minutes, or since its first line when that is shorter, and the end that
    rate gives for the lines left; none while nothing finished lately; the batch object stays OpenAI's."""
    est = batches.estimate
    assert est([30.0] * 30, 0.0, 60.0, 90, 1000.0) == {"lines_per_minute": 30.0, "estimated_end_at": 1180}
    old_and_new = [10.0] * 50 + [590.0] * 10                          # 50 lines 10 minutes ago, 10 in the last 5
    assert est(old_and_new, 0.0, 600.0, 4, 1000.0) == {"lines_per_minute": 2.0, "estimated_end_at": 1120}
    assert est([10.0], 0.0, 600.0, 4, 1000.0) == {"lines_per_minute": 0.0, "estimated_end_at": None}
    assert est([], None, 600.0, 4, 1000.0) == {"lines_per_minute": 0.0, "estimated_end_at": None}
    first, second = threading.Event(), threading.Event()
    farm.engine.gate = first
    b = start(farm.api, 6)
    held(farm.engine, 3)
    db = new_session()
    try:
        bid = db.scalar(select(Batch.id).where(Batch.public_id == b["id"]))
    finally:
        db.close()
    assert batches.dispatcher.progress(bid) == {"lines_per_minute": 0.0, "estimated_end_at": None}
    farm.engine.gate = second
    first.set()
    held(farm.engine, 6)
    wait_until(lambda: get(farm.api, b["id"])["request_counts"]["completed"] == 3, "3 lines answered")
    p = batches.dispatcher.progress(bid)
    assert p["lines_per_minute"] > 0 and p["estimated_end_at"] >= int(time.time())
    assert set(get(farm.api, b["id"])) == OPENAI_BATCH                # nothing added to OpenAI's object
    second.set()
    until_status(farm.api, b["id"], "completed")
    assert batches.dispatcher.progress(bid) is None


def test_fy_batch_028_a_batch_wakes_its_deployment_again_at_each_opening_of_the_run_window(farm, monkeypatch):
    """FY-BATCH-028 (decided on #192, 2026-12-02): with a run window, a batch wakes its asleep deployment at its first
    line and once more at each opening of the window, so a window closed longer than `idle_minutes` does not leave it
    waiting until it expires; within one opening it wakes it once. The start of the current opening is worked out on
    the window's own clock, over midnight too."""
    from datetime import datetime, timezone
    from tests.test_deploy_edit import set_replica, workload
    from tests.test_wake import later, nap, wake_up, woken_events
    from forgeyard.workloads import sleep

    at = lambda d, h, m: datetime(2026, 12, d, h, m, tzinfo=timezone.utc)   # noqa: E731
    night = {"start": "20:00", "end": "08:00", "tz": "UTC"}
    opened = batches.batchfiles.window_opened
    assert [opened(night, at(2, h, 0)) for h in (19, 20, 23)] == [None, at(2, 20, 0), at(2, 20, 0)]
    assert opened(night, at(3, 7, 59)) == at(2, 20, 0) and opened(night, at(3, 8, 0)) is None
    taipei = opened({"start": "09:00", "end": "17:00", "tz": "Asia/Taipei"}, at(2, 2, 30))
    assert taipei == at(2, 1, 0) and opened(None, at(2, 3, 0)) is None

    shift = [timedelta(0)]                                            # the dispatcher's clock, moved by the test
    real = batches.utcnow
    monkeypatch.setattr(batches, "utcnow", lambda: real() + shift[0])
    targets = [(farm.node, farm.engine.port, farm.engine.secret)]

    def asleep_again() -> None:
        wait_until(lambda: batches.dispatcher.slots.get(deployment_id(farm.owner, "chat"), 0) == 0, "no line in flight")
        assert "chat" in sleep.sweep_once(later(31))
        set_replica("chat", 0, state="stopped")
        assert workload("chat").desired_state == "asleep"
        # #381: the dispatcher works from the route it read at its last sync. Until it reads the stopped replica, a
        # clock moved into an open window let it start lines on the replica (this test's engine still answers).
        rounds_pass(2)

    nap(farm.owner, "chat", replicas=1)
    set_window(farm.owner, {"start": hhmm(-1), "end": hhmm(1)})       # open now, for 2 hours
    farm.engine.gate = threading.Event()
    b = create(farm.api, upload(farm.api, [line(f"w{i}") for i in range(9)]), completion_window="72h").json()
    wait_until(lambda: len(woken_events("chat")) == 1, "the batch woke chat at its first line")
    wake_up("chat", targets)
    held(farm.engine, 3)
    shift[0] = timedelta(hours=2)                                     # the window closes
    farm.engine.gate.set()
    wait_until(lambda: get(farm.api, b["id"])["request_counts"]["completed"] == 3, "3 lines answered")
    asleep_again()
    rounds_pass(5)
    assert len(woken_events("chat")) == 1                             # closed: nothing starts, nothing wakes
    farm.engine.gate = threading.Event()
    shift[0] = timedelta(hours=24)                                    # the next day's opening
    wait_until(lambda: len(woken_events("chat")) == 2, "the batch woke chat again when the window opened")
    wake_up("chat", targets)
    held(farm.engine, 6)
    shift[0] = timedelta(hours=26)
    farm.engine.gate.set()
    wait_until(lambda: get(farm.api, b["id"])["request_counts"]["completed"] == 6, "6 lines answered")
    asleep_again()
    shift[0] = timedelta(hours=24, minutes=30)                        # the same opening as the last wake
    rounds_pass(5)
    assert len(woken_events("chat")) == 2 and workload("chat").desired_state == "asleep"
    assert get(farm.api, b["id"])["status"] == "in_progress"
    shift[0] = timedelta(0)
    set_window(farm.owner, None)
    assert farm.api.post(f"/v1/batches/{b['id']}/cancel").status_code == 200
    until_status(farm.api, b["id"], "cancelled")
