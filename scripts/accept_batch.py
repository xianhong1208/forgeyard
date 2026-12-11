"""The batch group of scripts/accept_all.py (1.6.6, #192): the Batch API end to end on a real server with real replicas.

It deploys Qwen3-0.6B on vLLM on a share of a card of --gpu-machine (the teams and scale groups' model, so the catalog
entry and the machine's cache are shared; without a GPU machine, the models group's CPU model on --cpu-machine), makes
a plain user (the batches' owner, whose key has rpm 1), a second person and a team with a team key, and checks, in this
order:

1. files: an input file uploaded with the official SDK (purpose `batch`) is retrieved, listed and downloaded as sent,
   and deleted (then 404 `file_not_found`); a line that is not JSON (400 `invalid_json_line` with its `line`), a line
   with an endpoint a batch may not call (400 `invalid_url`) and another purpose (400 `unsupported_purpose`) are refused;
2. a chat batch of 20 lines made with the SDK (`completion_window` 24h) runs to `completed` on the real replica: the
   output file has one line per `custom_id` with the engine's answer (19 small sums answered with the right number; one
   line asking for more tokens than the context gets the engine's 400 in its line), and `request_counts` match the
   files; a batch whose lines name a model nobody serves, or whose third line names another model, ends `failed` with
   the problem (and the line) in `errors`;
3. an embeddings batch for a small embedding model on --cpu-machine (CLIP ViT-B/32, the transformers recipe, when it
   can be placed there; otherwise its deploy is a SKIP with the server's reason) ends `failed` with `no_batch_slots`:
   the transformers server answers one request at a time and the reserve keeps that slot for live requests (#418); the
   deployment is removed at once, so the CPU machine's ports are free for the next groups;
4. live traffic first: while a batch of long lines runs, live requests to the same deployment are answered, and the
   batch lines in flight (the server's `forgeyard_batch_slots_in_flight`, and the replica's own in-flight count when
   no live request is out) never exceed `concurrency` minus the reserve (25 %, at least 1); the live latency with and
   without the batch goes into the report's notes (run count, median, spread), never into a check;
5. cancel: that batch, while it runs, goes `cancelling` → `cancelled`, keeps what it finished, starts no new line (its
   request log rows stop at what had finished or was in flight) and lists every line that never ran in its error file
   as `batch_cancelled`;
6. the run window: with a window that is closed now a new batch runs no line; once the window is open it completes;
   the setting is put back by the cleanup;
7. every line of the chat batch has a request-log row with source `batch` and the batch's id (the row ids are the
   output lines' `response.request_id`); the owner's usage shows the batch source; the key's rpm of 1 did not stop its
   20 lines, and its next live requests are limited (200, then 429);
8. ownership: another person's key gets 404 for the batch, its cancel, its input and output files; in the console the
   owner downloads the results, an admin sees the batch but gets 403 `not_batch_owner` for them; a team key's batch is
   seen by the team's manager and by an admin, whose downloads are 403 `not_batch_owner` (the decision on #192),
   and its results are read with the team key through /v1/files;
9. `output_expires_after` within the retention: 1 hour is kept as 1 hour (the output file's `expires_at`), 30 days
   becomes the server's retention days;
10. the console's Batches pages (the list and the chat batch's page) as an admin and as the owner, with the console
    group's walker: the tab title, no errors, no sideways scroll at 1440, 1100, 900 and 390 px; screenshots in --shots.

Restart recovery is not checked here (it would restart the server); tests/test_batches.py covers it.
Everything it makes is removed at the end with the run's cleanup: each key's batches still running are cancelled and
its files deleted before the key is revoked; the deployment, the people, the team and the catalog entries it added go;
the run window goes back to what it was. Batch rows stay, like the request log rows and usage of their lines.
"""

from __future__ import annotations

import json
import math
import re
import statistics
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import accept_all as A  # noqa: E402
import accept_teams  # noqa: E402

# The GPU model: the teams group's (Qwen3-0.6B on vLLM on a share of a card), so the catalog entry and the cache are
# shared. Without a GPU machine, the models group's CPU model.
GPU_SPEC = {**accept_teams.GPU_SPEC, "key": "batch-gpu"}
CPU_SPEC = {**A.MODELS[0], "key": "batch-cpu"}
# The embeddings batch's model: accept_transformers.py's CLIP (same source and revision: one copy in a cache).
EMBED_SPEC = {"key": "batch-embed", "device": "cpu", "model": "accept-clip-vit-b-32-embed",
              "source": "hf://laion/CLIP-ViT-B-32-laion2B-s34B-b79K",
              "revision": "1a25a446712ba5ee05982a381eed697ef9b435cf", "task": "embed", "recipe": "transformers",
              "params": {"gpus": 0}}
CHAT_LINES = 20
# The long lines of the live-traffic and cancel batch, per device: enough work to outlast the live samples.
# On the GPU 400 tokens took about 1 s a line (2026-12-02): 3000 keep 3 lines in flight for the live samples.
LOAD = {"gpu": {"lines": 60, "max_tokens": 3000}, "cpu": {"lines": 12, "max_tokens": 96}}
LIVE_SAMPLES = 20
RESERVE_SHARE = 0.25          # #192: a quarter of concurrency (at least 1) stays free for live requests
VALIDATE_WAIT = 60.0          # timing: validation reads a 3-line file; the dispatcher looks every few seconds
BATCH_WAIT = 900.0            # timing: 20 short lines take under a minute on the GPU; the CPU model answers 1 at a time
CANCEL_WAIT = 300.0           # timing: the lines in flight finish first (3000 tokens on the GPU, 96 on the CPU model)
WINDOW_WATCH = 15.0           # timing: the dispatcher reads the settings every 2 s and looks for slots every 1 s
ROW_SETTLE = 12.0             # timing: two of the request log's 5 s writes, in which no new row may appear
SAMPLE_EVERY = 0.25           # how often the in-flight counts are read while the load batch runs
METRIC = "forgeyard_batch_slots_in_flight"
OVER_CONTEXT = 100_000        # max_tokens of the line that asks for more than the context (4096)


# ------------------------------------------------------------------ pure helpers (tests/test_accept_all.py)
def batch_cap(concurrency: Optional[int]) -> int:
    """The most batch lines a replica of `concurrency` may have in flight (#192): its concurrency less a reserve of a
    quarter of it, rounded up, at least 1. A deployment without a concurrency counts as 1."""
    c = concurrency or 1
    return max(0, c - math.ceil(c * RESERVE_SHARE))   # (at least 1 for any c >= 1)


def run_window(now: datetime, is_open: bool) -> dict:
    """A server-wide run window (UTC) that is open at `now` (from an hour before to an hour after), or closed at it
    (from two to three hours after)."""
    t = now.astimezone(timezone.utc)
    start, end = (t - timedelta(hours=1), t + timedelta(hours=1)) if is_open else \
        (t + timedelta(hours=2), t + timedelta(hours=3))
    return {"start": start.strftime("%H:%M"), "end": end.strftime("%H:%M"), "tz": "UTC"}


def gauge(text: str, name: str, labels: dict) -> Optional[float]:
    """The value of `name` with exactly these labels in a Prometheus text page, or None when it is not there."""
    want = {k: str(v) for k, v in labels.items()}
    for line in text.splitlines():
        if not line.startswith(name):
            continue
        m = re.fullmatch(re.escape(name) + r"(?:\{(.*)\})?\s+(\S+)", line.strip())
        if not m:
            continue
        got = dict(re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', m.group(1) or ""))
        if got == want:
            return float(m.group(2))
    return None


def spread(seconds: list[float]) -> str:
    """Latencies as the report gives them: the run count, the median, the lowest and highest, in milliseconds."""
    if not seconds:
        return "no samples"
    ms = sorted(s * 1000 for s in seconds)
    return f"n={len(ms)}, median {statistics.median(ms):.0f} ms, min {ms[0]:.0f}, max {ms[-1]:.0f}"


def chat_line(custom_id: str, model: str, text: str, max_tokens: int, **extra) -> dict:
    return {"custom_id": custom_id, "method": "POST", "url": "/v1/chat/completions",
            "body": A.chat_body(model, text, max_tokens=max_tokens, **extra)}


def sums(n: int) -> list[tuple[str, int, int]]:
    """n small additions (custom_id, a, b), every custom_id different."""
    return [(f"sum-{i}", 2 + i % 7, 3 + (i * 5) % 6) for i in range(n)]


def jsonl(lines: list[dict]) -> bytes:
    return b"".join(json.dumps(x, ensure_ascii=False).encode() + b"\n" for x in lines)


def read_jsonl(data: bytes) -> list[dict]:
    return [json.loads(x) for x in data.decode("utf-8").splitlines() if x.strip()]


def file_form(data: bytes, purpose: str = "batch", name: str = "batch.jsonl") -> tuple[bytes, str]:
    """A /v1/files upload (multipart: purpose, then the file)."""
    b = uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"purpose\"\r\n\r\n{purpose}\r\n"
            f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
            "Content-Type: application/jsonl\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
    return body, f"multipart/form-data; boundary={b}"


def answered_sum(line: dict, a: int, b: int) -> bool:
    """An output line whose answer (200) holds a + b."""
    resp = line.get("response") or {}
    if resp.get("status_code") != 200:
        return False
    content = (((resp.get("body") or {}).get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return str(a + b) in re.findall(r"\d+", content)


# ------------------------------------------------------------------ the group
class Batches:
    def __init__(self, run):
        self.run = run
        self.c = run.admin
        self.a = run.args
        self.dep: Optional[dict] = None
        self.model = ""
        self.device = "gpu"
        self.concurrency = 1
        self.owner: dict = {}
        self.other: dict = {}
        self.key: dict = {}            # the owner's key (rpm 1)
        self.other_key: dict = {}
        self.live_key: dict = {}
        self.chat: Optional[dict] = None       # the chat batch, as GET /v1/batches/{id} gave it at its end
        self.chat_out: list[dict] = []

    # ---------------------------------------------------------------- helpers
    def v1(self, key: str, method: str, path: str, body: Optional[dict] = None, raw_body: Optional[bytes] = None,
           ctype: Optional[str] = None) -> A.Resp:
        h = {"Authorization": f"Bearer {key}"}
        data = raw_body
        if body is not None:
            data, ctype = json.dumps(body).encode(), "application/json"
        if ctype:
            h["Content-Type"] = ctype
        return A.raw(self.a.server + "/v1/" + path, method, data, h, self.run.tls, 120)

    def upload(self, key: str, data: bytes, purpose: str = "batch") -> A.Resp:
        body, ctype = file_form(data, purpose)
        return self.v1(key, "POST", "files", raw_body=body, ctype=ctype)

    def create(self, key: str, file_id: str, **extra) -> A.Resp:
        return self.v1(key, "POST", "batches", {"input_file_id": file_id, "endpoint": "/v1/chat/completions",
                                                "completion_window": "24h", **extra})

    def get(self, key: str, batch_id: str) -> dict:
        r = self.v1(key, "GET", f"batches/{batch_id}")
        if r.status != 200:
            raise A.Fail(f"GET /v1/batches/{batch_id}: {r.status} {r.code()}")
        return r.data

    def wait_status(self, key: str, batch_id: str, want: tuple, timeout: float) -> dict:
        got: dict = {}

        def poll():
            nonlocal got
            got = self.get(key, batch_id)
            rc = got.get("request_counts") or {}
            return got["status"] in want, f"{got['status']}, {rc.get('completed')}+{rc.get('failed')} of {rc.get('total')}"
        self.run.wait(f"batch {batch_id[:14]}…", poll, timeout, every=2)
        return got

    def done_at_least(self, key: str, batch_id: str, n: int) -> tuple[bool, str]:
        g = self.get(key, batch_id)
        rc = g["request_counts"]
        return rc["completed"] + rc["failed"] >= n, f"{g['status']}, {rc['completed']}+{rc['failed']} done"

    def content(self, key: str, file_id: Optional[str]) -> list[dict]:
        if not file_id:
            return []
        r = self.v1(key, "GET", f"files/{file_id}/content")
        if r.status != 200:
            raise A.Fail(f"GET /v1/files/{file_id}/content: {r.status} {r.code()}")
        return read_jsonl(r.body)

    def track_key(self, who: str, key: dict) -> None:
        """At the end, before the key is revoked: its batches that are not over are cancelled and its files deleted."""
        self.run.cleanup.add(f"batches and files of {key['api_key']['name']}", self._drop_key_work, key["key"], who)

    def _drop_key_work(self, key: str, who: str) -> None:
        r = self.v1(key, "GET", "batches?limit=100")
        live = [b["id"] for b in (r.data or {}).get("data") or [] if b["status"] in
                ("validating", "in_progress", "finalizing", "cancelling")] if r.status == 200 else []
        for bid in live:
            self.v1(key, "POST", f"batches/{bid}/cancel")
        deadline = time.monotonic() + CANCEL_WAIT
        while live and time.monotonic() < deadline:
            live = [b for b in live if self.get(key, b)["status"] not in A_FINAL]
            time.sleep(2)
        r = self.v1(key, "GET", "files?limit=10000")
        for f in (r.data or {}).get("data") or [] if r.status == 200 else []:
            self.v1(key, "DELETE", f"files/{f['id']}")
        if live:
            raise A.Fail(f"{who}'s batches still not over: {live}")

    def rows_of(self, client: A.Client, batch_id: str, want: int) -> list[dict]:
        """The request log rows of a batch (written every 5 s), once `want` are there or ROW_WAIT passed."""
        deadline = time.monotonic() + A.ROW_WAIT
        while True:
            _, rows = A.listed(client, f"batch={batch_id}")
            if len(rows) >= want or time.monotonic() > deadline:
                return rows
            time.sleep(2)

    # ---------------------------------------------------------------- setup
    def deploy(self) -> bool:
        run = self.run
        role, spec = ("gpu", GPU_SPEC) if run.machine("gpu") else ("cpu", CPU_SPEC)
        m = run.fresh_machine(role)
        if m is None:
            run.skip("the batch group's deployment", "no --gpu-machine or --cpu-machine given")
            return False
        if m["status"] != "online":
            run.skip("the batch group's deployment", f"{m['name']} is {m['status']}")
            return False
        A.ensure_model(run, spec)
        got = A.deploy(run, spec["key"], spec, m)
        if got is None:
            return False
        d0 = got["deployment"]
        try:
            run.wait(d0["name"], lambda: A.dep_poll(run, d0["id"]), self.a.timeout, every=5)
        except A.Fail as e:
            run.not_ready(f"{d0['name']}: ready on {got['where']}", e)
            return False
        run.check(f"{d0['name']}: ready on {got['where']}", True, f"after {A.fmt_seconds(time.monotonic() - got['t0'])}")
        self.dep = self.c.ok("GET", f"/api/deployments/{d0['id']}")["deployment"]
        self.model, self.device = self.dep["served_name"], role
        self.concurrency = int((self.dep.get("params") or {}).get("concurrency") or 1)
        return True

    def people(self) -> None:
        run = self.run
        self.owner = run.user()
        self.other = run.new_user("batch-other")
        self.key = run.new_key("batch-owner", client=self.owner["client"], rpm=1)
        self.track_key("the owner", self.key)
        self.other_key = run.new_key("batch-other", client=self.other["client"])
        self.track_key("the other person", self.other_key)
        self.live_key = run.new_key("batch-live")

    # ---------------------------------------------------------------- 1. files
    def files(self) -> Optional[str]:
        """The checks of /v1/files; returns the chat batch's input file id (uploaded with the SDK)."""
        run, key = self.run, self.key["key"]
        sdk = run.sdk(key)
        lines = [chat_line(cid, self.model, f"What is {a} + {b}? Reply with the number only.", 16)
                 for cid, a, b in sums(CHAT_LINES - 1)]
        lines.append(chat_line("too-long", self.model, "Hi", OVER_CONTEXT))
        data = jsonl(lines)
        try:
            f = sdk.files.create(file=("sums.jsonl", data, "application/jsonl"), purpose="batch")
        except Exception as e:  # noqa: BLE001 - the SDK's error says what the server answered
            run.check("the official SDK uploads a batch input file (purpose batch)", False, f"{type(e).__name__}: {e}")
            return None
        got = sdk.files.retrieve(f.id)
        run.check("the official SDK uploads a batch input file and retrieves it (purpose batch, processed, its size)",
                  got.purpose == "batch" and got.status == "processed" and got.bytes == len(data),
                  f"{got.id}: {got.purpose}, {got.status}, {got.bytes} of {len(data)} bytes")
        listed = [x.id for x in sdk.files.list(purpose="batch")]
        run.check("…the listing has it", f.id in listed, f"{len(listed)} files listed")
        body = sdk.files.content(f.id).read()
        run.check("…and its content is what was sent", body == data, f"{len(body)} bytes back")
        bad = data.split(b"\n", 1)[0] + b"\n{not json\n"
        r = self.upload(key, bad)
        err = (r.data or {}).get("error") or {}
        run.check("a line that is not JSON: 400 invalid_json_line, naming line 2",
                  r.status == 400 and r.code() == "invalid_json_line" and err.get("line") == 2,
                  f"{r.status} {r.code()}, line {err.get('line')}")
        wrong = dict(lines[0], url="/v1/images/generations")
        r = self.upload(key, jsonl([wrong]))
        run.check("a line for an endpoint a batch may not call: 400 invalid_url",
                  r.status == 400 and r.code() == "invalid_url", f"{r.status} {r.code()}")
        r = self.upload(key, data, purpose="fine-tune")
        run.check("another purpose: 400 unsupported_purpose", r.status == 400 and r.code() == "unsupported_purpose",
                  f"{r.status} {r.code()}")
        r = self.upload(key, jsonl(lines[:1]))
        if r.status == 200:
            fid = r.data["id"]
            d = self.v1(key, "DELETE", f"files/{fid}")
            g = self.v1(key, "GET", f"files/{fid}")
            run.check("a file deleted by its key: then 404 file_not_found", d.status == 200 and g.status == 404
                      and g.code() == "file_not_found", f"delete {d.status}, then {g.status} {g.code()}")
        else:
            run.check("a one-line file is uploaded", False, f"{r.status} {r.code()}")
        return f.id

    # ---------------------------------------------------------------- 2. the chat batch, 7. its rows, 9. its expiry
    def chat_batch(self, file_id: str) -> None:
        run, key = self.run, self.key["key"]
        sdk = run.sdk(key)
        t0 = time.monotonic()
        try:
            b = sdk.batches.create(input_file_id=file_id, endpoint="/v1/chat/completions", completion_window="24h",
                                   metadata={"run": run.tag},
                                   extra_body={"output_expires_after": {"anchor": "created_at", "seconds": 3600}})
        except Exception as e:  # noqa: BLE001
            run.check("the official SDK makes a chat batch", False, f"{type(e).__name__}: {e}")
            return
        run.check("the official SDK makes a chat batch (validating, 24h, its metadata)",
                  b.status == "validating" and b.completion_window == "24h" and (b.metadata or {}).get("run") == run.tag,
                  f"{b.id}: {b.status}")
        listed = [x.id for x in sdk.batches.list(limit=20)]
        run.check("…GET /v1/batches lists it", b.id in listed, f"{len(listed)} listed")
        try:
            got = self.wait_status(key, b.id, A_FINAL, BATCH_WAIT)
        except A.Fail as e:
            run.check(f"the chat batch of {CHAT_LINES} lines completes", False, str(e))
            return
        took = time.monotonic() - t0
        self.chat = got
        rc = got.get("request_counts") or {}
        run.check(f"the chat batch of {CHAT_LINES} lines completes on the real replica",
                  got["status"] == "completed" and rc.get("total") == CHAT_LINES,
                  f"{got['status']} after {took:.0f} s, {rc}")
        if got["status"] != "completed":
            return
        out, errs = self.content(key, got.get("output_file_id")), self.content(key, got.get("error_file_id"))
        self.chat_out = out
        ids = [x["custom_id"] for x in out + errs]
        run.check("one result line per custom_id (output and error files together)",
                  sorted(ids) == sorted([c for c, _, _ in sums(CHAT_LINES - 1)] + ["too-long"]),
                  f"{len(out)} output lines, {len(errs)} error lines, {len(set(ids))} different custom_ids")
        by = {x["custom_id"]: x for x in out}
        right = [cid for cid, a, b2 in sums(CHAT_LINES - 1) if cid in by and answered_sum(by[cid], a, b2)]
        run.check("the sums are answered by the model with the right number (at least 90 %)",
                  len(right) >= math.ceil(0.9 * (CHAT_LINES - 1)), f"{len(right)} of {CHAT_LINES - 1} right")
        long_line = by.get("too-long") or {}
        status = (long_line.get("response") or {}).get("status_code")
        if self.device == "gpu":
            run.check("the line asking for more tokens than the context has the engine's 400 in the output file",
                      status == 400, f"status {status}, error {long_line.get('error')}")
        else:
            run.skip("the line asking for more tokens than the context has the engine's 400",
                     f"information: the CPU engine answered it with {status}")
        ok2xx = sum(1 for x in out if 200 <= ((x.get("response") or {}).get("status_code") or 0) < 300)
        want = {"total": CHAT_LINES, "completed": ok2xx, "failed": len(out) - ok2xx + len(errs)}
        run.check("request_counts match the files (completed: 2xx answers; failed: the others)",
                  {k: rc.get(k) for k in want} == want, f"{rc} vs the files {want}")
        # 9. output_expires_after of 1 hour, within the retention.
        f = self.v1(key, "GET", f"files/{got['output_file_id']}")
        fd = f.data or {}
        kept = (fd.get("expires_at") or 0) - (fd.get("created_at") or 0)
        run.check("output_expires_after 3600 s: the output file is kept 3600 s (expires_at)",
                  f.status == 200 and kept == 3600 and fd.get("purpose") == "batch_output",
                  f"{f.status}, {fd.get('purpose')}, kept {kept} s")
        self.rows_and_usage(got, out, took)

    def rows_and_usage(self, got: dict, out: list[dict], took: float) -> None:
        run, owner = self.run, self.owner["client"]
        rc = got["request_counts"]
        ran = rc["completed"] + rc["failed"]
        rows = self.rows_of(owner, got["id"], ran)
        rids = {(x.get("response") or {}).get("request_id") for x in out}
        run.check("every line that ran has a request log row: source batch, the batch's id, the output's request_id",
                  len(rows) == ran and all(r.get("source") == "batch" and r.get("batch_id") == got["id"] for r in rows)
                  and {r.get("request_id") for r in rows} == rids,
                  f"{len(rows)} rows for {ran} lines; sources {sorted({r.get('source') for r in rows})}")
        deadline = time.monotonic() + A.ROW_WAIT
        while True:
            u = owner.request("GET", "/api/usage?days=1&group=source")
            rows_u = (u.data or {}).get("rows") or [] if u.status == 200 else []
            mine = next((x for x in rows_u if x.get("name") == "Batches"), {})
            if (mine.get("requests") or 0) >= ran or time.monotonic() > deadline:
                break
            time.sleep(2)
        run.check("the owner's usage has the batch source (Batches) with its lines",
                  (mine.get("requests") or 0) >= ran, f"{[(x.get('name'), x.get('requests')) for x in rows_u]}")
        key = self.key["key"]
        codes = [A.post_v1(run, key, "chat/completions", A.chat_body(self.model, "Hi", max_tokens=4)).status
                 for _ in range(2)]
        run.check("batch lines do not count against the key's rpm: its 20 lines ran with rpm 1, and its next live "
                  "requests are 200 then 429", codes == [200, 429],
                  f"live {codes}; the batch took {took:.0f} s")

    def failed_batches(self) -> None:
        run, key = self.run, self.key["key"]
        nobody = run.name("no-such-model")
        for what, lines, want_line in (
                ("a batch whose lines name a model nobody serves", [chat_line(f"n{i}", nobody, "Hi", 4)
                                                                     for i in range(2)], None),
                ("a batch whose third line names another model", [chat_line(f"m{i}", self.model if i != 2 else nobody,
                                                                             "Hi", 4) for i in range(3)], 3)):
            r = self.upload(key, jsonl(lines))
            if r.status != 200:
                run.check(f"{what}: uploaded", False, f"{r.status} {r.code()}")
                continue
            c = self.create(key, r.data["id"])
            if c.status != 200:
                run.check(f"{what}: made", False, f"{c.status} {c.code()}")
                continue
            got = self.wait_status(key, c.data["id"], A_FINAL, 120)
            errs = ((got.get("errors") or {}).get("data")) or []
            ok = got["status"] == "failed" and errs and (want_line is None or any(e.get("line") == want_line
                                                                                  for e in errs))
            run.check(f"{what} ends failed with the problem in errors", ok,
                      f"{got['status']}; errors {[(e.get('code'), e.get('line')) for e in errs][:3]}")

    # ---------------------------------------------------------------- 3. embeddings
    def embeddings(self) -> None:
        run = self.run
        m = run.fresh_machine("cpu")
        if m is None:
            run.skip("an embeddings batch", "no --cpu-machine given")
            return
        A.ensure_model(run, EMBED_SPEC)
        got = A.deploy(run, EMBED_SPEC["key"], EMBED_SPEC, m)
        if got is None:
            return     # the estimate's SKIP (or FAIL) says why
        d0 = got["deployment"]
        try:
            run.wait(d0["name"], lambda: A.dep_poll(run, d0["id"]), self.a.timeout, every=5)
        except A.Fail as e:
            run.not_ready(f"{d0['name']}: ready on {got['where']}", e)
            return
        key = self.key["key"]
        texts = ["a red square", "a blue circle", "two cats on a blanket"]
        lines = [{"custom_id": f"e{i}", "method": "POST", "url": "/v1/embeddings",
                  "body": {"model": d0["served_name"], "input": t}} for i, t in enumerate(texts)]
        r = self.upload(key, jsonl(lines))
        c = self.v1(key, "POST", "batches", {"input_file_id": (r.data or {}).get("id"), "endpoint": "/v1/embeddings",
                                             "completion_window": "24h"}) if r.status == 200 else r
        if c.status != 200:
            run.check("an embeddings batch is made", False, f"{c.status} {c.code()}")
            return
        try:
            b = self.wait_status(key, c.data["id"], A_FINAL, VALIDATE_WAIT)
            codes = [e.get("code") for e in ((b.get("errors") or {}).get("data") or [])]
            run.check("an embeddings batch for a model served one request at a time fails with no_batch_slots",
                      b["status"] == "failed" and codes == ["no_batch_slots"], f"{b['status']}, errors {codes}")
        finally:
            A._delete_deployment(self.c, d0["id"])

    # ---------------------------------------------------------------- 4. live traffic first, 5. cancel
    def live_latency(self, n: int) -> tuple[list[float], list[int]]:
        took, codes = [], []
        for _ in range(n):
            t = time.monotonic()
            r = A.post_v1(self.run, self.live_key["key"], "chat/completions",
                          A.chat_body(self.model, "Reply with one word: ok.", max_tokens=8))
            took.append(time.monotonic() - t)
            codes.append(r.status)
        return took, codes

    def load_and_cancel(self) -> None:
        run, key = self.run, self.key["key"]
        cap = batch_cap(self.concurrency)
        load = LOAD[self.device]
        base, base_codes = self.live_latency(LIVE_SAMPLES)
        lines = [chat_line(f"long-{i}", self.model, f"Write a long story about the number {i}.", load["max_tokens"],
                           ignore_eos=True) for i in range(load["lines"])]
        r = self.upload(key, jsonl(lines))
        c = self.create(key, r.data["id"], output_expires_after={"anchor": "created_at", "seconds": 30 * 86400}) \
            if r.status == 200 else r
        if c.status != 200:
            run.check("the load batch is made", False, f"{c.status} {c.code()}")
            return
        bid = c.data["id"]
        samples: list[tuple[float, Optional[float], int, bool]] = []   # (t, batch slots, replica in flight, live out)
        live_out = threading.Event()
        stop = threading.Event()
        metrics_ok = [True]

        def sample() -> None:
            while not stop.is_set():
                m = A.raw(self.a.server + "/metrics", tls=run.tls, timeout=10)
                slots = gauge(m.text, METRIC, {"deployment": self.dep["name"]}) if m.status == 200 else None
                if m.status != 200:
                    metrics_ok[0] = False
                d = self.c.request("GET", f"/api/deployments/{self.dep['id']}")
                eps = ((d.data or {}).get("deployment") or {}).get("endpoints") or [] if d.status == 200 else []
                samples.append((time.monotonic(), slots, max([e.get("in_flight") or 0 for e in eps] or [0]),
                                live_out.is_set()))
                stop.wait(SAMPLE_EVERY)

        th = threading.Thread(target=sample, daemon=True)
        th.start()
        try:
            run.wait("the load batch's first lines in flight", lambda: (
                any((s[1] or 0) >= 1 or s[2] >= 1 for s in samples[-3:]), f"{len(samples)} readings"), 300, every=1)
            live_out.set()
            t_live = time.monotonic()
            during, codes = self.live_latency(LIVE_SAMPLES)
            live_out.clear()
            busy = [s[1] for s in samples if s[0] >= t_live and s[3] and s[1] is not None]
            mid = self.get(key, bid)
            run.check("live requests to the same deployment are answered while the batch runs",
                      codes == [200] * LIVE_SAMPLES and base_codes == [200] * LIVE_SAMPLES
                      and mid["status"] == "in_progress",
                      f"live {codes}; the batch {mid['status']}, {mid['request_counts']}")
            inflight = (f"batch lines in flight {min(busy):.0f} to {max(busy):.0f} over {len(busy)} readings"
                        if busy else "batch lines in flight not read")
            note_during = (f"while a batch of {load['max_tokens']}-token lines ran ({inflight}) {spread(during)}")
            # 5. cancel, once some lines are done.
            run.wait("a few lines of the load batch done", lambda: self.done_at_least(key, bid, 2), 300, every=2)
            before = self.get(key, bid)
            done0 = before["request_counts"]["completed"] + before["request_counts"]["failed"]
            cr = self.v1(key, "POST", f"batches/{bid}/cancel")
            run.check("cancel a running batch: cancelling", cr.status == 200 and (cr.data or {}).get("status")
                      in ("cancelling", "cancelled"), f"{cr.status} {(cr.data or {}).get('status') or cr.code()}")
            end = self.wait_status(key, bid, A_FINAL, CANCEL_WAIT)
        except A.Fail as e:
            run.check("the load batch: live traffic and cancel", False, str(e))
            return
        finally:
            stop.set()
            th.join(timeout=15)
        after, _ = self.live_latency(LIVE_SAMPLES)
        note = (f"batch group: live chat latency (8 tokens, one request at a time, {self.dep['name']}): before the "
                f"batch {spread(base)}; {note_during}; after it {spread(after)}")
        run.report.notes.append(note)
        A.log(note)
        rc = end["request_counts"]
        ran = rc["completed"] + rc["failed"]
        run.check("…then cancelled, keeping what it finished: no more lines than were done or in flight at the cancel",
                  end["status"] == "cancelled" and done0 <= ran <= done0 + cap and ran < rc["total"],
                  f"{end['status']}; {done0} done at the cancel, {ran} at the end (at most {cap} were in flight), "
                  f"of {rc['total']}")
        out, errs = self.content(key, end.get("output_file_id")), self.content(key, end.get("error_file_id"))
        never = [x for x in errs if (x.get("error") or {}).get("code") == "batch_cancelled"]
        run.check("its output file has the lines it finished; the error file lists every line that never ran "
                  "(batch_cancelled)", len(out) == rc["completed"] and len(never) == rc["total"] - ran,
                  f"{len(out)} output lines, {len(never)} batch_cancelled of {len(errs)} error lines")
        rows = self.rows_of(self.owner["client"], bid, ran)
        time.sleep(ROW_SETTLE)
        _, rows2 = A.listed(self.owner["client"], f"batch={bid}")
        run.check("after the cancel no new line starts (its request log rows stay at the lines that ran)",
                  len(rows) == len(rows2) == ran, f"{len(rows)} rows, {len(rows2)} {ROW_SETTLE:.0f} s later, {ran} ran")
        # 4. the batch's slots, read while it ran.
        slots = [s[1] for s in samples if s[1] is not None]
        quiet = [s[2] for s in samples if not s[3]]
        total = [s[2] for s in samples]
        source = f"{len(slots)} readings of {METRIC}" if slots else f"{len(quiet)} readings of the replica's in-flight count"
        most = max(slots or quiet or [0])
        run.check(f"batch lines in flight never exceed concurrency less the reserve ({self.concurrency} - "
                  f"{self.concurrency - cap} = {cap}), and lines did run", 1 <= most <= cap,
                  f"at most {most:.0f} ({source}, every {SAMPLE_EVERY} s)"
                  + ("" if metrics_ok[0] else "; /metrics was not readable here"))
        run.check("the replica never had more than its concurrency in flight (live and batch together)",
                  max(total or [0]) <= self.concurrency, f"at most {max(total or [0])} of {self.concurrency}")
        # 9. output_expires_after of 30 days: capped by the retention.
        days = self.c.ok("GET", "/api/batches/settings")["settings"]["retention_days"]
        fid = end.get("output_file_id") or end.get("error_file_id")
        fd = self.v1(key, "GET", f"files/{fid}").data or {}
        kept = (fd.get("expires_at") or 0) - (fd.get("created_at") or 0)
        run.check(f"output_expires_after 30 days: the files are kept the server's {days} days", kept == days * 86400,
                  f"kept {kept} s")

    # ---------------------------------------------------------------- 6. the run window
    def window(self) -> None:
        run, c, key = self.run, self.c, self.key["key"]
        before = c.ok("GET", "/api/batches/settings")["settings"]["run_window"]
        run.cleanup.add("the batches' run window", c.ok, "PUT", "/api/batches/settings", {"run_window": before})
        closed = run_window(datetime.now(timezone.utc), is_open=False)
        c.ok("PUT", "/api/batches/settings", {"run_window": closed})
        lines = [chat_line(cid, self.model, f"What is {a} + {b}? Reply with the number only.", 16)
                 for cid, a, b in sums(4)]
        r = self.upload(key, jsonl(lines))
        cr = self.create(key, r.data["id"]) if r.status == 200 else r
        if cr.status != 200:
            run.check("a batch is made while the run window is closed", False, f"{cr.status} {cr.code()}")
            return
        bid = cr.data["id"]
        time.sleep(WINDOW_WATCH)
        g = self.get(key, bid)
        ran = g["request_counts"]["completed"] + g["request_counts"]["failed"]
        run.check(f"with the run window closed ({closed['start']}-{closed['end']} UTC) a new batch runs no line "
                  f"({WINDOW_WATCH:.0f} s watched)", ran == 0 and g["status"] in ("validating", "in_progress"),
                  f"{g['status']}, {ran} lines ran")
        c.ok("PUT", "/api/batches/settings", {"run_window": run_window(datetime.now(timezone.utc), is_open=True)})
        try:
            g = self.wait_status(key, bid, A_FINAL, BATCH_WAIT)
        except A.Fail as e:
            run.check("once the window is open the batch completes", False, str(e))
            return
        run.check("once the window is open the batch completes", g["status"] == "completed"
                  and g["request_counts"]["completed"] == len(lines), f"{g['status']}, {g['request_counts']}")

    # ---------------------------------------------------------------- 8. ownership
    def ownership(self) -> None:
        run, other = self.run, self.other_key["key"]
        if not self.chat:
            run.skip("ownership of a batch and its files", "the chat batch did not complete (see above)")
            return
        b = self.chat
        got = {
            "batch": self.v1(other, "GET", f"batches/{b['id']}"),
            "cancel": self.v1(other, "POST", f"batches/{b['id']}/cancel"),
            "input": self.v1(other, "GET", f"files/{b['input_file_id']}"),
            "output": self.v1(other, "GET", f"files/{b['output_file_id']}/content"),
        }
        want = {"batch": "batch_not_found", "cancel": "batch_not_found", "input": "file_not_found",
                "output": "file_not_found"}
        run.check("another person's key gets 404 for the batch, its cancel, its input file and its results",
                  all(r.status == 404 and r.code() == want[k] for k, r in got.items()),
                  ", ".join(f"{k} {r.status} {r.code()}" for k, r in got.items()))
        lst = self.v1(other, "GET", "batches")
        run.check("…and its GET /v1/batches does not list it", lst.status == 200
                  and b["id"] not in [x["id"] for x in (lst.data or {}).get("data") or []], f"{lst.status}")
        r = self.other["client"].request("GET", f"/api/batches/{b['id']}")
        run.check("in the console another person gets 404 batch_not_found", r.status == 404
                  and r.code() == "batch_not_found", f"{r.status} {r.code()}")
        o = self.owner["client"].request("GET", f"/api/batches/{b['id']}/output")
        run.check("the owner downloads the results in the console (the output file as /v1/files gives it)",
                  o.status == 200 and read_jsonl(o.body) == self.chat_out, f"{o.status} {o.code()}")
        s = self.c.request("GET", f"/api/batches/{b['id']}")
        d = self.c.request("GET", f"/api/batches/{b['id']}/output")
        run.check("an admin sees the batch but may not download its results: 403 not_batch_owner",
                  s.status == 200 and d.status == 403 and d.code() == "not_batch_owner",
                  f"{s.status}; download {d.status} {d.code()}")
        self.team_batch()

    def team_batch(self) -> None:
        run, c = self.run, self.c
        name = run.name("batch-team")
        c.ok("POST", "/api/teams", {"name": name, "title": "Accept batch team"})
        run.cleanup.add(f"team {name}", A.delete, c, f"/api/teams/{name}")
        c.ok("PUT", f"/api/teams/{name}/members/{self.other['name']}", {"role": "manager"})
        tk = c.ok("POST", "/api/keys", {"name": run.name("batch-team-key"), "team": name})
        run.cleanup.add(f"API key {tk['api_key']['name']}", run._revoke_key, c, tk["api_key"]["id"])
        self.track_key("the team", tk)
        lines = [chat_line(cid, self.model, f"What is {a} + {b}? Reply with the number only.", 16)
                 for cid, a, b in sums(3)]
        r = self.upload(tk["key"], jsonl(lines))
        cr = self.create(tk["key"], r.data["id"]) if r.status == 200 else r
        if cr.status != 200:
            run.check("a team key makes a batch", False, f"{cr.status} {cr.code()}")
            return
        g = self.wait_status(tk["key"], cr.data["id"], A_FINAL, BATCH_WAIT)
        if g["status"] != "completed":
            run.check("the team key's batch completes", False, f"{g['status']}, {g['request_counts']}")
            return
        bid = g["id"]
        mgr = self.other["client"]
        seen = mgr.request("GET", f"/api/batches?team={name}")
        listed = [x["id"] for x in (seen.data or {}).get("batches") or []]
        m_out = mgr.request("GET", f"/api/batches/{bid}/output")
        a_out = c.request("GET", f"/api/batches/{bid}/output")
        run.check("a team key's batch: its manager sees it, but neither the manager nor an admin downloads its results "
                  "in the console (403 not_batch_owner)",
                  bid in listed and (m_out.status, m_out.code(), a_out.status, a_out.code())
                  == (403, "not_batch_owner", 403, "not_batch_owner"),
                  f"listed {bid in listed}; manager {m_out.status} {m_out.code()}, admin {a_out.status} {a_out.code()}")
        v = self.v1(tk["key"], "GET", f"files/{g['output_file_id']}/content")
        run.check("…the team key reads them through /v1/files", v.status == 200 and len(read_jsonl(v.body)) == len(lines),
                  f"{v.status}, {len(read_jsonl(v.body)) if v.status == 200 else 0} lines")

    # ---------------------------------------------------------------- 10. the console
    def pages(self) -> None:
        run, a = self.run, self.a
        if not self.chat:
            run.skip("the console's Batches pages", "the chat batch did not complete (see above)")
            return
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            run.skip("the console's Batches pages", "Playwright for Python is not installed (run with "
                     "--install-playwright to put it in --venv)")
            return
        shots = Path(a.shots) if a.shots else None
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
        pages = [("/batches", "Batches"), (f"/batches/{self.chat['id']}", self.chat["id"])]
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(executable_path=a.chrome if a.chrome and Path(a.chrome).exists() else None,
                                             args=["--no-sandbox"])
            except Exception as e:  # noqa: BLE001 - no browser here: skip, say why
                run.skip("the console's Batches pages", f"no browser could be started ({str(e).splitlines()[0][:120]});"
                         " give one with --chrome")
                return
            try:
                for who, username, password in (("admin", a.user, run.password),
                                                ("batch-owner", self.owner["name"], self.owner["password"])):
                    ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1440, "height": 900})
                    try:
                        resp = ctx.request.post(a.server + "/api/auth/login",
                                                data={"username": username, "password": password},
                                                headers={"X-Forgeyard": "1"})
                        if resp.status != 200:
                            run.check(f"console: sign in as {who}", False, f"{resp.status}")
                            continue
                        for path, title in pages:
                            A.console_page(run, ctx, who, path, title, shots)
                    finally:
                        ctx.close()
            finally:
                browser.close()


A_FINAL = ("completed", "failed", "expired", "cancelled")


def exercise(run) -> None:
    b = Batches(run)
    if not b.deploy():
        run.skip("the batch group's checks", "its deployment did not start (see above): nothing to run batch lines")
        return
    b.people()
    fid = b.files()
    if fid:
        b.chat_batch(fid)
    b.failed_batches()
    b.load_and_cancel()
    b.window()
    b.ownership()
    b.embeddings()
    b.pages()
