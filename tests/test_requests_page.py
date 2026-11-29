"""The Requests page's API (1.6.3, #40, PR 2; FY-REQP-*): finding one request by its X-Request-Id among the rows the
caller may see, the download of the current filter as CSV and JSON lines (one serialiser, at most MAX_DOWNLOAD rows,
audited without the rows), the errors-only filter and the teams a person may pick."""

from __future__ import annotations

import csv
import io
import json
from datetime import timedelta

from sqlalchemy import insert, select

from forgeyard.api import requests as requests_api
from forgeyard.db import AuditEvent, RequestLog, new_session, utcnow
from forgeyard.gateway import requestlog
from tests.cloud_helpers import set_tiers
from tests.conftest import add_user, sign_in
from tests.gateway_helpers import api_client, new_key, set_state
from tests.test_gateway import chat, gw  # noqa: F401  (the fixture)
from tests.test_request_log import PW, rows
from tests.test_routing import mixed  # noqa: F401  (a fixture)
from tests.test_teams import team  # noqa: F401  (a fixture)


def code(r) -> str:
    return r.json()["detail"]["code"]


def downloaded(c, fmt: str, **params):
    requestlog.write()
    r = c.get("/api/requests/download", params={"format": fmt, **params})
    assert r.status_code == 200, r.text
    return r


def as_csv(r) -> list[dict]:
    return list(csv.DictReader(io.StringIO(r.text)))


def as_jsonl(r) -> list[dict]:
    return [json.loads(line) for line in r.text.splitlines() if line]


def audits(action: str) -> list[AuditEvent]:
    db = new_session()
    try:
        return list(db.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id)).all())
    finally:
        db.close()


# ------------------------------------------------------------------ one request by its id
def test_fy_reqp_001_find_a_request_by_its_id_among_the_rows_you_may_see(team):  # noqa: F811
    """FY-REQP-001: GET /api/requests/<X-Request-Id> answers the row to the person whose key sent it (lower case too),
    to the team's manager for a team key, and to admins; to anyone else, and for an id with no row, 404
    request_not_found (the same answer: no hint that someone else's request exists); a malformed id 422."""
    uwe = api_client(team.owner, new_key(team.uwe, "uwe-key")["key"])
    ml = api_client(team.owner, new_key(team.mia, "ml-service", team="ml")["key"])
    a, b = chat(uwe), chat(ml)
    assert a.status_code == b.status_code == 200
    requestlog.write()
    rid_a, rid_b = a.headers["x-request-id"], b.headers["x-request-id"]
    r = team.uwe.get(f"/api/requests/{rid_a.lower()}")
    assert r.status_code == 200 and r.json()["request"]["request_id"] == rid_a
    assert r.json()["request"]["key"]["name"] == "uwe-key" and "ip" not in r.json()["request"]
    assert team.mia.get(f"/api/requests/{rid_b}").json()["request"]["team"]["name"] == "ml"
    assert team.owner.get(f"/api/requests/{rid_a}").status_code == 200
    assert "ip" in team.owner.get(f"/api/requests/{rid_b}").json()["request"]
    for who, rid in ((team.uwe, rid_b), (team.max, rid_b), (team.mia, rid_a), (team.ola, rid_a)):
        r = who.get(f"/api/requests/{rid}")
        assert r.status_code == 404 and code(r) == "request_not_found"
    never = requestlog.new_id()
    assert code(team.owner.get(f"/api/requests/{never}")) == "request_not_found"
    for bad in ("not-an-id", "U" * 26, rid_a[:-1], "8" + rid_a[1:]):
        r = team.owner.get(f"/api/requests/{bad}")
        assert r.status_code == 422 and code(r) == "bad_request_id"


def test_fy_reqp_002_the_list_names_the_teams_a_person_may_pick_and_errors_only(team):  # noqa: F811
    """FY-REQP-002: GET /api/requests lists the teams whose rows the caller may ask for (admins every team, a manager
    theirs, a member or someone in no team none); errors=true keeps only answers of 400 and above."""
    own = api_client(team.owner, new_key(team.owner, "owner-key")["key"])
    assert chat(own).status_code == 200
    assert chat(own, model="nope").status_code == 404
    requestlog.write()
    assert [t["name"] for t in team.owner.get("/api/requests").json()["teams"]] == ["ml"]
    assert [t["name"] for t in team.mia.get("/api/requests").json()["teams"]] == ["ml"]
    assert team.max.get("/api/requests").json()["teams"] == []
    assert team.uwe.get("/api/requests").json()["teams"] == []
    assert [r["status"] for r in rows(team.owner, errors=True)] == [404]
    assert sorted(r["status"] for r in rows(team.owner)) == [200, 404]


# ------------------------------------------------------------------ the download
def test_fy_reqp_003_csv_and_json_lines_hold_the_same_rows_field_for_field(gw):  # noqa: F811
    """FY-REQP-003: the download of a filter is the rows the page shows, newest first, every export field in both
    formats with the same values (CSV: empty for null, true/false), as an attachment; X-Forgeyard-Rows says how many."""
    for _ in range(2):
        assert chat(gw.api).status_code == 200
    assert gw.api.post("/v1/embeddings", json={"model": "embed", "input": "x"}).status_code == 200
    shown = rows(gw.owner, model="chat")
    c = downloaded(gw.owner, "csv", model="chat")
    j = downloaded(gw.owner, "jsonl", model="chat")
    assert c.headers["content-disposition"].startswith('attachment; filename="forgeyard-requests-')
    assert c.headers["content-disposition"].endswith('.csv"') and j.headers["content-disposition"].endswith('.jsonl"')
    assert c.headers["x-forgeyard-rows"] == j.headers["x-forgeyard-rows"] == "2"
    assert c.headers["x-forgeyard-more"] == "false"
    assert c.text.splitlines()[0] == ",".join(requestlog.EXPORT_FIELDS)
    lines, cells = as_jsonl(j), as_csv(c)
    assert [x["request_id"] for x in lines] == [x["request_id"] for x in cells] == [s["request_id"] for s in shown]
    for line, cell, s in zip(lines, cells, shown):
        assert list(line) == list(cell) == list(requestlog.EXPORT_FIELDS)
        for k in requestlog.EXPORT_FIELDS:
            v = line[k]
            assert cell[k] == ("" if v is None else ("true" if v else "false") if isinstance(v, bool) else str(v)), k
        assert (line["key"], line["key_name"], line["user"]) == (s["key"]["id"], s["key"]["name"], "owner")
        assert (line["deployment"], line["machine_id"], line["model"]) == ("chat", s["machine"]["id"], "chat")
        assert line["at"].endswith("Z") and line["status"] == 200 and line["prompt_tokens"] == 10


def test_fy_reqp_004_a_download_is_audited_with_its_filter_and_count_never_its_rows(gw):  # noqa: F811
    """FY-REQP-004: each download leaves request_log.downloaded: who, the format, the filter as asked, how many rows;
    no request id, model answer or token count of any row."""
    r = chat(gw.api)
    assert r.status_code == 200
    downloaded(gw.owner, "jsonl", model="chat", errors=False, status=200)
    downloaded(gw.owner, "csv", model="none-such")
    first, second = audits("request_log.downloaded")
    assert first.actor_name == "owner" and first.detail == {
        "format": "jsonl", "rows": 1, "more": False, "filter": {"model": "chat", "status": 200}}
    assert second.detail["rows"] == 0 and second.detail["filter"] == {"model": "none-such"}
    assert r.headers["x-request-id"] not in json.dumps([first.detail, second.detail])


def test_fy_reqp_005_at_most_max_download_rows_the_newest(gw, monkeypatch):  # noqa: F811
    """FY-REQP-005: a filter with more rows than MAX_DOWNLOAD gives the newest MAX_DOWNLOAD (read a page at a time),
    X-Forgeyard-More true, and the audit says so."""
    monkeypatch.setattr(requests_api, "MAX_DOWNLOAD", 3)
    monkeypatch.setattr(requests_api, "DOWNLOAD_PAGE", 2)
    for _ in range(5):
        assert chat(gw.api).status_code == 200
    newest = [r["request_id"] for r in rows(gw.owner)][:3]
    for fmt in ("csv", "jsonl"):
        r = downloaded(gw.owner, fmt)
        got = as_csv(r) if fmt == "csv" else as_jsonl(r)
        assert [x["request_id"] for x in got] == newest
        assert (r.headers["x-forgeyard-rows"], r.headers["x-forgeyard-more"]) == ("3", "true")
    assert [(e.detail["rows"], e.detail["more"]) for e in audits("request_log.downloaded")] == [(3, True), (3, True)]
    monkeypatch.setattr(requests_api, "MAX_DOWNLOAD", 5)
    r = downloaded(gw.owner, "jsonl")
    assert len(as_jsonl(r)) == 5 and r.headers["x-forgeyard-more"] == "false"


def test_fy_reqp_006_the_download_shows_what_the_page_may_show(gw):  # noqa: F811
    """FY-REQP-006: a person's download holds only their own rows, also when asking for everyone's, and never the
    client address (an admin's has it); a bad format is 422."""
    assert gw.owner.put("/api/requests/settings", json={"ip": True}).status_code == 200
    assert chat(gw.api).status_code == 200
    add_user(gw.owner, "ursula")
    u = sign_in(gw.owner, "ursula", PW)
    mine = api_client(gw.owner, new_key(u, "ursula-key")["key"])
    assert chat(mine).status_code == 200
    got = as_jsonl(downloaded(u, "jsonl", everyone=True))
    assert [x["user"] for x in got] == ["ursula"] and got[0]["ip"] is None
    assert as_csv(downloaded(u, "csv"))[0]["ip"] == ""
    admin = as_jsonl(downloaded(gw.owner, "jsonl", everyone=True))
    assert len(admin) == 2 and {x["ip"] for x in admin} == {"testclient"}
    assert gw.owner.get("/api/requests/download", params={"format": "xlsx"}).status_code == 422


def test_fy_reqp_007_a_cell_a_spreadsheet_would_run_is_quoted_in_csv_only(gw):  # noqa: F811
    """FY-REQP-007: a model name a client chose that starts like a formula (=, +, -, @) opens as text in a
    spreadsheet: its CSV cell starts with a quote; the JSON line keeps it as sent."""
    name = "=HYPERLINK(\"http://example.invalid\")"
    assert chat(gw.api, model=name).status_code == 404
    [cell] = as_csv(downloaded(gw.owner, "csv"))
    [line] = as_jsonl(downloaded(gw.owner, "jsonl"))
    assert cell["model"] == "'" + name and line["model"] == name
    assert cell["status"] == "404" and cell["error_code"] == "model_not_found"


def test_fy_reqp_008_export_row_without_names_keeps_ids_and_every_field(gw):  # noqa: F811
    """FY-REQP-008: export_row on a stored row with no names given has every export field: the ids and values as
    stored, the names (and the key's public id) null."""
    assert chat(gw.api).status_code == 200
    requestlog.write()
    db = new_session()
    try:
        row = db.scalars(select(RequestLog)).one()
        out = requestlog.export_row(row)
        named = requestlog.export_row(row, requestlog.names_for(db, [row]))
    finally:
        db.close()
    assert tuple(out) == requestlog.EXPORT_FIELDS
    assert (out["key"], out["key_name"], out["user"], out["deployment"], out["machine"]) == (None,) * 5
    assert out["user_id"] == row.user_id and out["deployment_id"] == row.deployment_id and out["machine_id"] == row.node_id
    assert named["user"] == "owner" and named["deployment"] == "chat"
    assert {k: v for k, v in out.items() if v is not None} == {k: v for k, v in named.items()
                                                               if v is not None and out[k] is not None}


def test_fy_reqp_009_a_cloud_answer_names_its_provider_model_until_it_is_deleted(mixed):  # noqa: F811
    """FY-REQP-009: a request a cloud model answered names it as "<provider>/<model>" on the page, in the lookup and in
    both downloads; a local answer has no such name; once the provider is deleted the name is null and the target
    (pm:<id>) stays."""
    assert chat(mixed.api).status_code == 200
    set_state("chat", 0, "starting")
    s = chat(mixed.api)
    assert s.status_code == 200 and s.headers["x-forgeyard-spilled"] == "unavailable"
    local, cloud = sorted(rows(mixed.owner), key=lambda r: r["id"])
    assert (local["target"], local["target_name"]) == ("local", None)
    assert (cloud["target"], cloud["target_name"]) == (f"pm:{mixed.pm}", "cloudy/gpt-mini")
    found = mixed.owner.get(f"/api/requests/{s.headers['x-request-id']}").json()["request"]
    assert found["target_name"] == "cloudy/gpt-mini"
    assert [x["target_name"] for x in as_jsonl(downloaded(mixed.owner, "jsonl"))] == ["cloudy/gpt-mini", None]
    assert [x["target_name"] for x in as_csv(downloaded(mixed.owner, "csv"))] == ["cloudy/gpt-mini", ""]
    set_tiers(mixed.owner, "chat", [[("local", mixed.dep)]])
    assert mixed.owner.delete(f"/api/providers/{mixed.provider['id']}").status_code in (200, 204)
    gone = rows(mixed.owner)[0]
    assert (gone["target"], gone["target_name"]) == (f"pm:{mixed.pm}", None)


def test_fy_reqp_010_the_lookup_reads_rows_that_ended_within_a_day_of_the_ids_time(gw):  # noqa: F811
    """FY-REQP-010: as the reference says, the lookup finds a row that ended up to a day after the time its id names
    (a long stream), not one stored two days after it or before it (such a row is not that request's)."""
    now = utcnow()
    made = {}
    db = new_session()
    try:
        for name, id_at, ended in (("hour", now - timedelta(hours=1), now), ("days", now - timedelta(days=2), now),
                                   ("before", now, now - timedelta(minutes=5))):
            made[name] = requestlog.new_id(id_at.timestamp())
            db.execute(insert(RequestLog), [{"at": ended, "request_id": made[name], "source": "api", "key_id": 0,
                                             "user_id": 1, "endpoint": "chat/completions", "model": "chat",
                                             "target": "local", "stream": False, "status": 200, "prompt_tokens": 0,
                                             "completion_tokens": 0, "cached_tokens": 0, "reasoning_tokens": 0,
                                             "latency_ms": 0, "wait_ms": 0, "bytes_in": 0, "bytes_out": 0,
                                             "cost_micros": 0}])
        db.commit()
    finally:
        db.close()
    assert gw.owner.get(f"/api/requests/{made['hour']}").status_code == 200
    assert code(gw.owner.get(f"/api/requests/{made['days']}")) == "request_not_found"
    assert code(gw.owner.get(f"/api/requests/{made['before']}")) == "request_not_found"
