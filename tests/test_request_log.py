"""The request log (1.6.3, #40; FY-REQ-*): one row per gateway request with what its answer showed, X-Request-Id on
every /v1 answer, content never stored, who sees which rows, the memory queue that drops its oldest rows (never a
request), a database that cannot be written to, the hourly prune in slices, the client address only when an admin
turns it on, the metrics and the Setup health findings."""

from __future__ import annotations

import json
import logging
import re
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, insert, select, text

from forgeyard import advisor, extensions
from forgeyard.config import get_settings
from forgeyard.db import AuditEvent, RequestLog, get_engine, new_session, utcnow
from forgeyard.gateway import requestlog
from forgeyard.gateway.usage import recorder
from tests.conftest import PG_URL, add_user, sign_in
from tests.gateway_helpers import api_client, new_key, set_state
from tests.test_gateway import chat, gw  # noqa: F401  (the fixture)
from tests.test_metrics import scrape, value
from tests.test_routing import mixed  # noqa: F401  (a fixture)
from tests.test_teams import team  # noqa: F401  (a fixture)

PW = "quiet-meadow-4821"
ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def rows(c, **params) -> list[dict]:
    """What GET /api/requests shows `c` after the queue was written."""
    requestlog.write()
    r = c.get("/api/requests", params=params)
    assert r.status_code == 200, r.text
    return r.json()["requests"]


def stored() -> list[RequestLog]:
    requestlog.write()
    db = new_session()
    try:
        return list(db.scalars(select(RequestLog).order_by(RequestLog.id)).all())
    finally:
        db.close()


def ms_of(rid: str) -> int:
    n = 0
    for ch in rid[:10]:
        n = n * 32 + _CROCKFORD.index(ch)
    return n


# ------------------------------------------------------------------ the row
def test_fy_req_001_a_row_holds_what_the_answer_showed(gw):  # noqa: F811
    """FY-REQ-001: a chat through an API key leaves one row: the answer's X-Request-Id, the key and its owner, the
    endpoint and model, the deployment and the machine and replica that answered (X-Forgeyard-Replica), the first tier,
    status 200, the engine's tokens, the body sizes in and out, a latency and a first byte; nothing it did not have."""
    body = {"model": "chat", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 16}
    raw = json.dumps(body).encode()
    r = gw.api.post("/v1/chat/completions", content=raw, headers={"Content-Type": "application/json"})
    assert r.status_code == 200, r.text
    [row] = rows(gw.owner)
    replica = int(r.headers["x-forgeyard-replica"].split("#")[1])
    machine = (gw.a, gw.b)[replica]
    keys = gw.owner.get("/api/keys").json()["keys"]
    dep = next(d for d in gw.owner.get("/api/deployments").json()["deployments"] if d["name"] == "chat")
    assert row["request_id"] == r.headers["x-request-id"] and ULID.match(row["request_id"])
    assert row["source"] == "api" and row["key"]["id"] == keys[0]["id"] and row["key"]["name"] == "laptop"
    assert row["user"]["username"] == "owner" and row["team"] is None
    assert (row["endpoint"], row["model"], row["target"], row["tier"]) == ("chat/completions", "chat", "local", 0)
    assert row["deployment"] == {"id": dep["id"], "name": "chat"} and row["machine"]["id"] == machine
    assert row["replica_id"] is not None and row["spilled"] is None and row["stream"] is False
    assert (row["status"], row["error_code"]) == (200, None)
    assert (row["prompt_tokens"], row["completion_tokens"]) == (10, 20) and row["cost_micros"] == 0
    assert row["bytes_in"] == len(raw) and row["bytes_out"] == len(r.content)
    assert row["latency_ms"] >= 0 and row["first_byte_ms"] is not None and row["first_byte_ms"] <= row["latency_ms"] + 1
    assert row["wait_ms"] == 0 and row["ip"] is None


def test_fy_req_002_a_stream_and_a_spill_to_the_cloud(mixed):  # noqa: F811
    """FY-REQ-002: a stream's row says stream, its bytes out are the whole stream and its tokens come from the final
    usage chunk; with the local replica not ready the request spills to the provider (tier 1): the row names the
    provider model as target, the spill reason and no machine, as X-Forgeyard-Target and X-Forgeyard-Spilled said."""
    r = mixed.api.post("/v1/chat/completions", json={"model": "chat", "stream": True,
                                                      "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200
    set_state("chat", 0, "starting")
    s = mixed.api.post("/v1/chat/completions", json={"model": "chat", "messages": [{"role": "user", "content": "hi"}]})
    assert s.status_code == 200 and s.headers["x-forgeyard-spilled"] == "unavailable"
    by_id = {x["request_id"]: x for x in rows(mixed.owner)}
    streamed, spilled = by_id[r.headers["x-request-id"]], by_id[s.headers["x-request-id"]]
    assert streamed["stream"] is True and streamed["bytes_out"] == len(r.content) and streamed["completion_tokens"] == 20
    assert streamed["machine"]["id"] == mixed.node and streamed["target"] == "local"
    assert spilled["target"] == f"pm:{mixed.pm}" and spilled["spilled"] == "unavailable" and spilled["tier"] == 1
    assert spilled["machine"] is None and spilled["replica_id"] is None and spilled["status"] == 200


def test_fy_req_003_errors_carry_the_id_and_their_own_code(gw, monkeypatch):  # noqa: F811
    """FY-REQ-003: every /v1 answer has an X-Request-Id, a different one each time and in time order: 200, 401 (no or
    a wrong key), 404, 421 (the host check), 429 (the key's limit), 402 and 503 and 502, and an unexpected 500. Rows
    for the requests the gateway counted carry Forgeyard's error code; a client's own X-Request-Id is not taken."""
    seen = []

    def got(r, status):
        assert r.status_code == status, (status, r.text)
        rid = r.headers["x-request-id"]
        assert ULID.match(rid) and rid not in seen
        seen.append(rid)
        return rid

    ok = got(gw.api.post("/v1/chat/completions", headers={"X-Request-Id": "client-chosen"},
                         json={"model": "chat", "messages": [{"role": "user", "content": "hi"}]}), 200)
    got(api_client(gw.owner).post("/v1/chat/completions", json={"model": "chat"}), 401)
    got(api_client(gw.owner, "fyk_wrong").get("/v1/models"), 401)
    got(gw.api.get("/v1/nope"), 404)
    got(TestClient(gw.owner.app, base_url="http://evil.example").get("/v1/models"), 421)
    limited = new_key(gw.owner, "slow", rpm=1)["key"]
    lc = api_client(gw.owner, limited)
    got(chat(lc), 200)
    r429 = got(chat(lc), 429)
    set_state("chat", 0, "starting")
    set_state("chat", 1, "starting")
    r503 = got(chat(gw.api), 503)
    set_state("chat", 0, "healthy")
    gw.e1.secret = gw.e2.secret = "changed"          # the replicas refuse the gateway's internal key
    r502 = got(chat(gw.api), 502)
    monkeypatch.setattr(extensions.registry, "gateway_refused", lambda caller, route: (402, "quota_exhausted", "No.", {}))
    r402 = got(chat(gw.api), 402)
    monkeypatch.undo()

    def boom(*a, **k):
        raise RuntimeError("unexpected")

    monkeypatch.setattr("forgeyard.gateway.proxy.forward", boom)
    got(TestClient(gw.owner.app, base_url="http://localhost", raise_server_exceptions=False,
                   headers={"Authorization": f"Bearer {gw.key}"}).post("/v1/chat/completions", json={"model": "chat"}), 500)
    assert seen[0] != "client-chosen" and [ms_of(x) for x in seen] == sorted(ms_of(x) for x in seen)
    by_id = {x["request_id"]: x for x in rows(gw.owner, everyone=True)}
    assert by_id[ok]["error_code"] is None
    assert (by_id[r429]["status"], by_id[r429]["error_code"]) == (429, "rate_limit_exceeded")
    assert (by_id[r503]["status"], by_id[r503]["error_code"]) == (503, "no_ready_replica")
    assert (by_id[r502]["status"], by_id[r502]["error_code"]) == (502, "replica_refused_key")
    assert (by_id[r402]["status"], by_id[r402]["error_code"]) == (402, "quota_exhausted")


def test_fy_req_004_ids_sort_by_time():
    """FY-REQ-004: an id is 26 Crockford base32 characters whose first ten are the milliseconds: later ids sort after."""
    a, b, c = requestlog.new_id(1_800_000_000.000), requestlog.new_id(1_800_000_000.001), requestlog.new_id(1_900_000_000)
    assert all(ULID.match(x) for x in (a, b, c)) and a < b < c and ms_of(a) == 1_800_000_000_000
    assert len({requestlog.new_id(1_800_000_000) for _ in range(1000)}) == 1000


def test_fy_req_005_content_is_never_stored(gw, caplog, tmp_path):  # noqa: F811
    """FY-REQ-005: a canary in the prompt, the OpenAI `user` field, `metadata`, a tool's name, a query string, a header
    and the engine's error text appears nowhere in the database files (WAL included) and nowhere in the server's own
    log (the `forgeyard` loggers), though the requests are logged."""
    canary = "CANARY-7f3a9c1e"
    body = {"model": "chat", "messages": [{"role": "user", "content": f"say {canary}"}], "user": f"{canary}-user",
            "metadata": {"note": canary}, "tools": [{"type": "function", "function": {"name": f"f_{canary}".replace("-", "_")}}]}
    with caplog.at_level(logging.DEBUG):
        assert gw.api.post(f"/v1/chat/completions?x={canary}", json=body, headers={"X-Note": canary}).status_code == 200
        for e in (gw.e1, gw.e2):            # the engine answers an error that repeats the prompt: passed on, not stored
            e.status, e.error_message = 400, f"{canary} cannot be said"
        assert gw.api.post("/v1/chat/completions", json=body).status_code == 400
        found = stored()
        recorder.flush()
    assert len(found) == 2 and {r.status for r in found} == {200, 400}
    data = Path(get_settings().data_dir)
    files = [p for p in data.rglob("*") if p.is_file()] if not PG_URL else []
    for p in files:
        assert canary.encode() not in p.read_bytes(), p
        assert canary.replace("-", "_").encode() not in p.read_bytes(), p
    if PG_URL:
        with get_engine().connect() as conn:
            dump = conn.execute(text("SELECT row_to_json(r)::text FROM request_log r")).scalars().all()
        assert dump and not any(canary in d or canary.replace("-", "_") in d for d in dump)
    server_log = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("forgeyard"))
    assert canary not in server_log and canary.replace("-", "_") not in server_log


# ------------------------------------------------------------------ who sees which rows
def test_fy_req_006_who_sees_which_rows(team):  # noqa: F811
    """FY-REQ-006: as on Usage: a person sees their own keys' and Playground rows, also when asking for everyone's;
    admins everyone's with ?everyone=true; a team's manager the team keys' rows with ?team=, a member 403, someone in
    no team 404. Only admins see the client address field."""
    mine = api_client(team.owner, new_key(team.uwe, "uwe-key")["key"])
    ml = api_client(team.owner, new_key(team.mia, "ml-service", team="ml")["key"])
    own = api_client(team.owner, new_key(team.owner, "owner-key")["key"])
    for c in (mine, ml, own):
        assert chat(c).status_code == 200
    assert team.uwe.post("/api/playground/chat/completions",
                         json={"model": "chat", "messages": [{"role": "user", "content": "hi"}]}).status_code == 200
    uwe = rows(team.uwe, everyone=True)
    assert sorted(r["source"] for r in uwe) == ["api", "console"] and {r["user"]["username"] for r in uwe} == {"uwe"}
    assert all("ip" not in r for r in uwe)
    assert len(rows(team.owner)) == 1 and len(rows(team.owner, everyone=True)) == 4
    assert all("ip" in r for r in rows(team.owner, everyone=True))
    [t] = rows(team.mia, team="ml")
    assert t["team"]["name"] == "ml" and t["key"]["name"] == "ml-service"
    assert rows(team.mia) == []                         # a team key's requests count to the team, not to its maker
    assert team.max.get("/api/requests", params={"team": "ml"}).json()["detail"]["code"] == "not_team_manager"
    assert team.uwe.get("/api/requests", params={"team": "ml"}).json()["detail"]["code"] == "team_not_found"
    assert len(rows(team.owner, team="ml")) == 1
    assert rows(team.uwe, user="owner") == []           # a filter never widens what someone sees


def test_fy_req_007_filters_and_paging(gw):  # noqa: F811
    """FY-REQ-007: filters by model, status, error code, deployment, machine, key, person and time narrow the rows;
    pages come newest first by id, `next_before` until the last page."""
    for _ in range(3):
        assert chat(gw.api).status_code == 200
    assert gw.api.post("/v1/embeddings", json={"model": "embed", "input": "x"}).status_code == 200
    assert chat(gw.api, model="nope").status_code == 404
    everything = rows(gw.owner)
    assert len(everything) == 5 and [r["id"] for r in everything] == sorted((r["id"] for r in everything), reverse=True)
    assert {r["model"] for r in rows(gw.owner, model="chat")} == {"chat"} and len(rows(gw.owner, model="chat")) == 3
    assert [r["error_code"] for r in rows(gw.owner, status=404)] == ["model_not_found"]
    assert len(rows(gw.owner, error_code="model_not_found")) == 1
    emb = rows(gw.owner, model="embed")[0]
    assert len(rows(gw.owner, deployment=emb["deployment"]["id"])) == 1
    assert {r["machine"]["id"] for r in rows(gw.owner, machine=gw.gpu)} == {gw.gpu}
    assert len(rows(gw.owner, key=everything[0]["key"]["id"])) == 5 and rows(gw.owner, key="no-such-key") == []
    assert len(rows(gw.owner, user="owner", everyone=True)) == 5 and rows(gw.owner, user="nobody", everyone=True) == []
    later = (utcnow() + timedelta(minutes=1)).isoformat()
    assert rows(gw.owner, since=later) == [] and len(rows(gw.owner, until=later)) == 5
    first = gw.owner.get("/api/requests", params={"limit": 2}).json()
    second = gw.owner.get("/api/requests", params={"limit": 2, "before": first["next_before"]}).json()
    last = gw.owner.get("/api/requests", params={"limit": 2, "before": second["next_before"]}).json()
    ids = [r["id"] for p in (first, second, last) for r in p["requests"]]
    assert ids == [r["id"] for r in everything] and last["next_before"] is None


# ------------------------------------------------------------------ the queue and the database
def test_fy_req_008_a_full_queue_drops_its_oldest_rows_and_counts_them(gw, monkeypatch):  # noqa: F811
    """FY-REQ-008: with room for 3 rows and 5 requests answered before a write, the 3 newest are written, 2 are counted
    as dropped (/metrics, GET /api/requests, a Setup health warning); every request was answered and is in Usage."""
    monkeypatch.setattr(requestlog.queue, "size", 3)
    before = value(scrape(gw.owner), "forgeyard_request_log_dropped_total")
    ids = []
    for _ in range(5):
        r = chat(gw.api)
        assert r.status_code == 200
        ids.append(r.headers["x-request-id"])
    assert [r.request_id for r in stored()] == ids[2:]
    out = gw.owner.get("/api/requests").json()["not_logged"]
    assert out["dropped"] == 2 and out["first_dropped_at"] and out["last_dropped_at"]
    assert value(scrape(gw.owner), "forgeyard_request_log_dropped_total") - before == 2
    recorder.flush()
    assert gw.owner.get("/api/usage").json()["total"]["requests"] == 5
    found = {f["id"]: f for f in gw.owner.get("/api/advisor").json()["findings"]}
    assert found["request-log-dropped"]["severity"] == "warning"


def _read_only(on: bool) -> None:
    """The whole database refuses writes (SQLite: query_only on every new connection; PostgreSQL: read-only
    transactions by default)."""
    engine = get_engine()
    if engine.dialect.name == "sqlite":
        if on:
            event.listen(engine, "connect", _query_only)
        else:
            event.remove(engine, "connect", _query_only)
    else:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("SET default_transaction_read_only = off"))   # this session may change it back
            conn.execute(text(f"ALTER DATABASE {conn.engine.url.database} SET default_transaction_read_only = "
                              f"{'on' if on else 'off'}"))
    engine.dispose()


def _query_only(dbapi_conn, _record):
    dbapi_conn.execute("PRAGMA query_only = ON")


def test_fy_req_009_a_database_that_cannot_be_written_never_refuses_a_request(gw, monkeypatch):  # noqa: F811
    """FY-REQ-009: the database made read-only while requests come in: every request is answered 200; each write of
    the log fails and keeps its rows in memory until the queue is full, then the oldest are dropped and counted; once
    the database takes writes again, the rows still in memory are written and nothing was lost silently."""
    monkeypatch.setattr(requestlog.queue, "size", 4)
    assert chat(gw.api).status_code == 200                 # the key's last use is written now (once a minute)
    assert len(stored()) == 1
    _read_only(True)
    try:
        for i in range(6):
            assert chat(gw.api).status_code == 200
            if i % 2:
                with pytest.raises(Exception):
                    requestlog.write()
        assert len(requestlog.queue) == 4 and requestlog.queue.dropped == 2
    finally:
        _read_only(False)
    assert len(stored()) == 1 + 4 and requestlog.queue.dropped == 2


def test_fy_req_010_a_failed_log_write_never_loses_usage(gw, monkeypatch):  # noqa: F811
    """FY-REQ-010: the usage writer's step writes usage first and the log in its own transaction: with only the log's
    insert failing, usage is written, the log's rows wait, and the next step writes them."""
    calls = []
    real = requestlog.write

    def failing():
        calls.append(1)
        raise RuntimeError("the request log table is broken")

    assert chat(gw.api).status_code == 200
    monkeypatch.setattr(requestlog, "write", failing)
    import asyncio

    async def one_step():
        task = asyncio.create_task(recorder.run_forever(0.01))
        while not calls:
            await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(one_step())
    db = new_session()
    try:
        from forgeyard.db import UsageDaily

        assert db.scalar(select(func.sum(UsageDaily.requests))) == 1
        assert db.scalar(select(func.count()).select_from(RequestLog)) == 0
    finally:
        db.close()
    monkeypatch.setattr(requestlog, "write", real)
    assert len(stored()) == 1


# ------------------------------------------------------------------ retention
def _old_rows(n: int, at) -> None:
    db = new_session()
    try:
        db.execute(insert(RequestLog), [dict(zip(requestlog.COLUMNS, (
            at, requestlog.new_id(), "api", 1, None, 1, "chat/completions", "chat", None, None, None, "local", 0, None,
            False, 200, None, 0, 0, 0, 0, 5, None, 0, 0, 0, 0, None))) for _ in range(n)])
        db.commit()
    finally:
        db.close()


def test_fy_req_011_the_prune_deletes_past_the_retention_in_slices(client):
    """FY-REQ-011: rows older than the retention days go, in DELETEs of at most `slice_rows` rows (oldest first); rows
    newer stay, the one just inside too; a shorter retention deletes more; ids are never given out again after it."""
    now = utcnow()
    _old_rows(7, now - timedelta(days=8))
    _old_rows(2, now - timedelta(days=3))
    _old_rows(1, now - timedelta(days=7) + timedelta(seconds=5))
    deletes = []

    def seen(conn, cursor, statement, params, context, executemany):
        if statement.lstrip().upper().startswith("DELETE FROM REQUEST_LOG"):
            deletes.append(cursor.rowcount)

    event.listen(get_engine(), "after_cursor_execute", seen)
    try:
        assert requestlog.prune(now, slice_rows=3, pause=0) == 7
    finally:
        event.remove(get_engine(), "after_cursor_execute", seen)
    assert deletes == [3, 3, 1]
    left = stored()
    assert len(left) == 3 and min(r.id for r in left) == 8
    requestlog.current.value = requestlog.LogSettings(retention_days=1)
    assert requestlog.prune(now, slice_rows=3, pause=0) == 3 and stored() == []
    _old_rows(1, now)
    assert stored()[0].id == 11


# ------------------------------------------------------------------ settings
def test_fy_req_012_settings_the_address_only_when_on_and_off_entirely(gw):  # noqa: F811
    """FY-REQ-012: by default on, 7 days, no address. An admin turning the address on (audited, before and after) makes
    the next rows carry it; off again, no more. Turning the log off writes no rows (the header stays). Only admins
    read or change the settings; a bad retention is 422."""
    assert gw.owner.get("/api/requests/settings").json()["settings"] == {"enabled": True, "retention_days": 7,
                                                                         "ip": False}
    assert chat(gw.api).status_code == 200
    r = gw.owner.put("/api/requests/settings", json={"ip": True})
    assert r.status_code == 200 and r.json()["settings"]["ip"] is True
    assert chat(gw.api).status_code == 200
    gw.owner.put("/api/requests/settings", json={"ip": False, "retention_days": 30})
    assert chat(gw.api).status_code == 200
    assert [x.ip for x in stored()] == [None, "testclient", None]
    db = new_session()
    try:
        events = db.scalars(select(AuditEvent).where(AuditEvent.action == "request_log.settings_changed")
                            .order_by(AuditEvent.id)).all()
        assert [(e.detail["before"]["ip"], e.detail["after"]["ip"]) for e in events] == [(False, True), (True, False)]
        assert events[1].detail["after"]["retention_days"] == 30 and events[0].actor_name == "owner"
    finally:
        db.close()
    gw.owner.put("/api/requests/settings", json={"enabled": False})
    r = chat(gw.api)
    assert r.status_code == 200 and ULID.match(r.headers["x-request-id"]) and len(stored()) == 3
    assert gw.owner.put("/api/requests/settings", json={"retention_days": 0}).status_code == 422
    add_user(gw.owner, "ursula")
    u = sign_in(gw.owner, "ursula", PW)
    assert u.get("/api/requests/settings").status_code == 403
    assert u.put("/api/requests/settings", json={"ip": True}).status_code == 403


def test_fy_req_013_rows_written_are_counted_and_a_large_sqlite_log_is_pointed_out(gw, monkeypatch):  # noqa: F811
    """FY-REQ-013: forgeyard_request_log_rows_total counts the rows written; on SQLite a log past the size threshold
    (estimated from its id range) is a Setup health finding, not before."""
    before = value(scrape(gw.owner), "forgeyard_request_log_rows_total")
    for _ in range(3):
        assert chat(gw.api).status_code == 200
    assert len(stored()) == 3
    assert value(scrape(gw.owner), "forgeyard_request_log_rows_total") - before == 3
    ids = {f["id"] for f in gw.owner.get("/api/advisor").json()["findings"]}
    assert "request-log-large" not in ids and "request-log-dropped" not in ids
    monkeypatch.setattr(advisor, "REQUEST_LOG_LARGE", 3 * advisor.REQUEST_LOG_ROW_BYTES)
    ids = {f["id"] for f in gw.owner.get("/api/advisor").json()["findings"]}
    assert ("request-log-large" in ids) == (not PG_URL)


def test_fy_req_014_a_finished_video_job_has_a_row_of_its_own(owner):
    """FY-REQ-014: the video job (asked, then made in the background) leaves a row when it finishes, with an id of its
    own (no answer carries it): endpoint videos, the job's status, its replica's machine."""
    from tests.test_video_generation import make, vid as vid_fixture, wait_status  # noqa: F401

    gen = vid_fixture.__wrapped__(owner)
    v = next(gen)
    try:
        r = make(v.api)
        assert r.status_code == 200, r.text
        wait_status(v.owner, v.api, r.json()["id"], "completed")
        [row] = [x for x in rows(v.owner) if x["endpoint"] == "videos"]
        assert row["status"] == 200 and row["machine"]["id"] == v.gpu and ULID.match(row["request_id"])
        assert row["request_id"] != r.headers["x-request-id"] and row["key"]["name"] == "laptop"
    finally:
        next(gen, None)


# ------------------------------------------------------------------ requests refused before a key was checked
def _change_key(public_id: str, **values) -> None:
    from forgeyard.db import ApiKey, User

    db = new_session()
    try:
        k = db.scalar(select(ApiKey).where(ApiKey.public_id == public_id))
        if "user_status" in values:
            db.get(User, k.user_id).status = values.pop("user_status")
        for name, v in values.items():
            setattr(k, name, v)
        db.commit()
    finally:
        db.close()


def found_by(c, rid: str):
    """GET /api/requests/<id> as `c`, after the queue was written."""
    requestlog.write()
    return c.get(f"/api/requests/{rid}")


def test_fy_req_015_every_refusal_before_the_key_check_has_a_row_admins_find(gw, monkeypatch):  # noqa: F811
    """FY-REQ-015: each way /v1 refuses a request before a key is accepted leaves a row for its X-Request-Id: no key,
    a key that is not one, an unknown key, a revoked one, an expired one, a key whose account is disabled, the host
    check's 421, an unknown endpoint, and the GET endpoints (models, videos) with a bad key. Each row has key 0, person
    0, no team, no model, the status, Forgeyard's error code and the endpoint when it is one the gateway serves (never
    the path a client made up). An admin finds each by its id and with key=none in everyone's rows; a plain user and a
    team's manager never see them, not in the list, not by id, not in a download."""
    revoked = new_key(gw.owner, "revoked")
    gw.owner.delete(f"/api/keys/{revoked['api_key']['id']}")
    expired = new_key(gw.owner, "expired")
    _change_key(expired["api_key"]["id"], expires_at=utcnow() - timedelta(minutes=1))
    add_user(gw.owner, "ursula")
    u = sign_in(gw.owner, "ursula", PW)
    add_user(gw.owner, "dora")
    disabled = new_key(sign_in(gw.owner, "dora", PW), "dora-key")
    _change_key(disabled["api_key"]["id"], user_status="disabled")
    body = {"model": "chat", "messages": [{"role": "user", "content": "hi"}]}
    cases = {   # what was sent -> (status, error code, endpoint)
        "no key": (api_client(gw.owner).post("/v1/chat/completions", json=body), 401, "missing_api_key",
                   "chat/completions"),
        "not a key": (api_client(gw.owner, "sk-something").post("/v1/embeddings", json=body), 401, "invalid_api_key",
                      "embeddings"),
        "unknown key": (api_client(gw.owner, "fyk_wrong").post("/v1/chat/completions", json=body), 401,
                        "invalid_api_key", "chat/completions"),
        "revoked": (api_client(gw.owner, revoked["key"]).post("/v1/chat/completions", json=body), 401,
                    "revoked_api_key", "chat/completions"),
        "expired": (api_client(gw.owner, expired["key"]).post("/v1/audio/speech", json=body), 401, "expired_api_key",
                    "audio/speech"),
        "disabled": (api_client(gw.owner, disabled["key"]).post("/v1/chat/completions", json=body), 401,
                     "account_disabled", "chat/completions"),
        "host": (TestClient(gw.owner.app, base_url="http://evil.example").post("/v1/chat/completions", json=body), 421,
                 "host_not_allowed", "chat/completions"),
        "unknown endpoint": (gw.api.post("/v1/made-up-CANARY", json=body), 404, "unknown_endpoint", ""),
        "models": (api_client(gw.owner, "fyk_wrong").get("/v1/models/chat"), 401, "invalid_api_key", "models"),
        "videos": (api_client(gw.owner).get("/v1/videos/video_123"), 401, "missing_api_key", "videos"),
    }
    ids = {}
    for name, (r, status, error_code, endpoint) in cases.items():
        assert r.status_code == status, (name, r.text)
        ids[name] = r.headers["x-request-id"]
        found = found_by(gw.owner, ids[name])
        assert found.status_code == 200, (name, found.text)
        row = found.json()["request"]
        assert (row["status"], row["error_code"], row["endpoint"]) == (status, error_code, endpoint), name
        assert (row["source"], row["key"], row["team"], row["user"]["id"], row["model"]) == ("api", None, None, 0, ""), name
        assert row["deployment"] is None and row["machine"] is None and row["ip"] is None and row["latency_ms"] >= 0
    everyone = {x["request_id"] for x in rows(gw.owner, everyone=True, key="none")}
    assert everyone == set(ids.values())
    assert not {x["request_id"] for x in rows(gw.owner)} & set(ids.values())      # an admin's own rows: not these
    assert not {x["request_id"] for x in rows(u, everyone=True)} & set(ids.values())
    assert rows(u, key="none", everyone=True) == []
    assert all(found_by(u, rid).json()["detail"]["code"] == "request_not_found" for rid in ids.values())
    plain = u.get("/api/requests/download", params={"format": "jsonl", "everyone": "true"})
    assert not {json.loads(x)["request_id"] for x in plain.text.splitlines() if x} & set(ids.values())
    admin = gw.owner.get("/api/requests/download", params={"format": "jsonl", "everyone": "true", "key": "none"})
    assert {json.loads(x)["request_id"] for x in admin.text.splitlines() if x} == set(ids.values())
    assert u.get("/api/requests").json()["unkeyed_not_logged"] is None              # admins only


def test_fy_req_016_a_teams_manager_never_sees_key_less_rows(team):  # noqa: F811
    """FY-REQ-016: a team's manager asking for the team's rows, or looking one up by id, never gets a request refused
    before a key was checked; admins do."""
    r = api_client(team.owner, "fyk_wrong").post("/v1/chat/completions", json={"model": "chat"})
    assert r.status_code == 401
    rid = r.headers["x-request-id"]
    assert found_by(team.mia, rid).status_code == 404
    assert rid not in {x["request_id"] for x in rows(team.mia, team="ml")}
    assert found_by(team.owner, rid).status_code == 200


def test_fy_req_017_errors_after_the_key_was_accepted_are_that_keys_rows(gw, monkeypatch):  # noqa: F811
    """FY-REQ-017: a request whose key was accepted and that ended in an error before the gateway knew its model (a
    body too large, not JSON, without a model, `GET /v1/models/<unknown>`) gets a row with that key and its owner,
    found by the owner; so does such an error in the Playground, with the person signed in. A /v1 answer below 400
    without a row of its own (the model list) adds none; the Playground's own 401 (not signed in) adds none; an error
    answer whose code is not one of Forgeyard's keeps no code."""
    from fastapi.responses import JSONResponse

    key_id = gw.owner.get("/api/keys").json()["keys"][0]["id"]
    not_json = gw.api.post("/v1/chat/completions", content=b"{nope", headers={"Content-Type": "application/json"})
    no_model = gw.api.post("/v1/chat/completions", json={"messages": []})
    unknown = gw.api.get("/v1/models/nope")
    listed = gw.api.get("/v1/models")
    monkeypatch.setattr("forgeyard.gateway.proxy.body_ceiling", lambda: 8)
    large = gw.api.post("/v1/chat/completions", json={"model": "chat", "messages": []})
    in_playground = gw.owner.post("/api/playground/chat/completions", json={"model": "chat", "messages": []})
    signed_out = TestClient(gw.owner.app, base_url="http://localhost", headers={"X-Forgeyard": "1"}).post(
        "/api/playground/chat/completions", json={"model": "chat"})
    monkeypatch.undo()

    async def engine_text(*_, **__):        # an error answer that names no row and whose code is not Forgeyard's
        return JSONResponse({"error": {"message": "x", "code": "Say CANARY please"}}, status_code=400)

    monkeypatch.setattr("forgeyard.gateway.proxy.forward", engine_text)
    foreign = chat(gw.api)
    assert [x.status_code for x in (not_json, no_model, unknown, listed, large, in_playground, signed_out, foreign)] == \
        [400, 400, 404, 200, 413, 413, 401, 400]
    for r, code_, endpoint in ((not_json, "invalid_json", "chat/completions"),
                               (no_model, "invalid_request", "chat/completions"),
                               (unknown, "model_not_found", "models"), (large, "request_too_large", "chat/completions"),
                               (foreign, None, "chat/completions")):
        row = found_by(gw.owner, r.headers["x-request-id"]).json()["request"]
        assert (row["status"], row["error_code"], row["endpoint"]) == (r.status_code, code_, endpoint)
        assert row["key"]["id"] == key_id and row["user"]["username"] == "owner" and row["model"] == ""
    row = found_by(gw.owner, in_playground.headers["x-request-id"]).json()["request"]
    assert (row["source"], row["key"], row["user"]["username"], row["status"]) == ("console", None, "owner", 413)
    assert found_by(gw.owner, listed.headers["x-request-id"]).status_code == 404
    assert found_by(gw.owner, signed_out.headers["x-request-id"]).status_code == 404
    assert rows(gw.owner, everyone=True, key="none") == []


def test_fy_req_018_at_most_60_key_less_rows_a_minute_the_rest_counted(gw):  # noqa: F811
    """FY-REQ-018: in one minute (the server's clock, driven here) the first 60 requests refused before a key was
    checked get rows, the 61st and later do not and are counted for that minute (GET /api/requests for admins, the
    metric); requests with a key keep getting rows meanwhile; the next minute stores key-less rows again. With the log
    off they get none and nothing is counted; the client's address only while an admin turned it on."""
    now = [1_800_000_000.0]     # the start of a minute
    requestlog.unkeyed.clock = lambda: now[0]
    bad = api_client(gw.owner, "fyk_wrong")
    before = value(scrape(gw.owner), "forgeyard_request_log_unkeyed_not_logged_total")
    sent = [bad.get("/v1/models").headers["x-request-id"] for _ in range(63)]
    good = chat(gw.api)
    assert good.status_code == 200
    stored_ids = {x["request_id"] for x in rows(gw.owner, everyone=True, key="none")}
    assert stored_ids == set(sent[:60])
    assert found_by(gw.owner, good.headers["x-request-id"]).status_code == 200
    out = gw.owner.get("/api/requests").json()["unkeyed_not_logged"]
    assert (out["not_logged"], out["per_minute"]) == (3, 60)
    assert out["minutes"] == [{"minute": "2027-01-15T08:00:00+00:00", "not_logged": 3}]
    assert value(scrape(gw.owner), "forgeyard_request_log_unkeyed_not_logged_total") - before == 3
    now[0] += 59.9               # still the same minute
    late = bad.get("/v1/models").headers["x-request-id"]
    now[0] += 0.2                # the next one
    nxt = bad.get("/v1/models").headers["x-request-id"]
    assert found_by(gw.owner, late).status_code == 404 and found_by(gw.owner, nxt).status_code == 200
    out = gw.owner.get("/api/requests").json()["unkeyed_not_logged"]
    assert out["not_logged"] == 4 and [m["not_logged"] for m in out["minutes"]] == [4]
    gw.owner.put("/api/requests/settings", json={"ip": True})
    with_ip = bad.get("/v1/models").headers["x-request-id"]
    gw.owner.put("/api/requests/settings", json={"ip": False, "enabled": False})
    now[0] += 60
    off = [bad.get("/v1/models").headers["x-request-id"] for _ in range(70)]
    gw.owner.put("/api/requests/settings", json={"enabled": True})
    assert found_by(gw.owner, with_ip).json()["request"]["ip"] == "testclient"
    assert found_by(gw.owner, nxt).json()["request"]["ip"] is None
    assert all(found_by(gw.owner, rid).status_code == 404 for rid in off)
    assert gw.owner.get("/api/requests").json()["unkeyed_not_logged"]["not_logged"] == 4
