"""The Batches page's API (1.6.6 PR 4, #192): who sees which batches, cancel, the result files for their owner only, the
request log's batch filter and Usage split by source (FY-BATCH-029 to FY-BATCH-032), and a batch waiting for the run
window (FY-BATCH-034).

Who sees what (decided on #192): your own batches (your personal keys'); admins everyone's; a team's managers the
team's (its keys' batches). The output and error files hold prompts and answers: only the person whose key made the
batch downloads them, not an admin, not a team manager."""

from __future__ import annotations

import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update

from forgeyard.db import AuditEvent, BatchFile, new_session, utcnow
from forgeyard.gateway.usage import recorder
from tests.gateway_helpers import api_client, new_key
from tests.test_batches import fast, get, line, results, start, until_status, upload, create  # noqa: F401
from tests.test_teams import team  # noqa: F401  (a fixture)
from tests.waits import wait_until


@pytest.fixture()
def ml(fast, team):  # noqa: F811
    """`team` (mia manages ml, max is a member, ola an operator, uwe a user), with keys: uwe's own, mia's own, the team
    key ml-service (made by mia) and the admin's own."""
    keys = {"uwe": new_key(team.uwe, "uwe-key"), "mia": new_key(team.mia, "mia-key"),
            "ml": new_key(team.mia, "ml-service", team="ml"), "owner": new_key(team.owner, "owner-key")}
    ns = SimpleNamespace(t=team, **{f"{k}_api": api_client(team.owner, v["key"]) for k, v in keys.items()})
    yield ns
    if team.engine.gate is not None:
        team.engine.gate.set()


def ids(c, **params) -> list[str]:
    r = c.get("/api/batches", params=params)
    assert r.status_code == 200, r.text
    return [b["id"] for b in r.json()["batches"]]


def detail_code(r) -> str:
    return r.json()["detail"]["code"]


def test_fy_batch_029_who_sees_which_batches(ml):
    """FY-BATCH-029: the list shows your own batches; an admin sees everyone's with ?everyone=true; a team's managers
    see the team key's batches with ?team=, a member gets 403 not_team_manager and someone outside the team 404. One
    batch by id: among those the caller may see, else 404 batch_not_found (as an id that never existed). Each row
    names its key, person and team, says `mine`, and has progress while it runs."""
    t = ml.t
    uwe_b = start(ml.uwe_api, 1, "u")["id"]
    mia_b = start(ml.mia_api, 1, "m")["id"]
    team_b = start(ml.ml_api, 1, "t")["id"]
    for b in (uwe_b, mia_b, team_b):
        until_status(ml.uwe_api if b == uwe_b else ml.mia_api if b == mia_b else ml.ml_api, b, "completed")
    assert ids(t.uwe) == [uwe_b]
    assert ids(t.mia) == [mia_b]                                     # a team key's batch is no person's
    assert ids(t.mia, team="ml") == [team_b]
    assert ids(t.owner) == [] and ids(t.owner, everyone="true") == [team_b, mia_b, uwe_b]
    assert ids(t.owner, team="ml") == [team_b]
    assert ids(t.uwe, everyone="true") == [uwe_b]                    # not an admin: own rows only
    assert detail_code(t.max.get("/api/batches", params={"team": "ml"})) == "not_team_manager"
    assert detail_code(t.uwe.get("/api/batches", params={"team": "ml"})) == "team_not_found"
    assert ids(t.ola) == [] and ids(t.max) == []
    seen = {(who, b): t_.get(f"/api/batches/{b}").status_code
            for who, t_ in (("uwe", t.uwe), ("mia", t.mia), ("max", t.max), ("ola", t.ola), ("owner", t.owner))
            for b in (uwe_b, mia_b, team_b)}
    assert seen == {("uwe", uwe_b): 200, ("uwe", mia_b): 404, ("uwe", team_b): 404,
                    ("mia", uwe_b): 404, ("mia", mia_b): 200, ("mia", team_b): 200,
                    ("max", uwe_b): 404, ("max", mia_b): 404, ("max", team_b): 404,
                    ("ola", uwe_b): 404, ("ola", mia_b): 404, ("ola", team_b): 404,
                    ("owner", uwe_b): 200, ("owner", mia_b): 200, ("owner", team_b): 200}
    assert detail_code(t.uwe.get("/api/batches/batch_nope")) == "batch_not_found"
    one = t.mia.get(f"/api/batches/{team_b}").json()["batch"]
    assert (one["key"]["name"], one["team"]["name"], one["user"], one["mine"]) == ("ml-service", "ml", None, False)
    assert one["request_counts"] == {"total": 1, "completed": 1, "failed": 0} and one["progress"] is None
    own = t.uwe.get(f"/api/batches/{uwe_b}").json()["batch"]
    assert own["mine"] is True and own["user"]["username"] == "uwe" and own["output_file"]["kept"] is True
    assert t.owner.get(f"/api/batches/{uwe_b}").json()["batch"]["mine"] is False


def test_fy_batch_030_cancel_from_the_console(ml):
    """FY-BATCH-030: whoever may see a batch may cancel it (its owner, an admin, the team's managers for a team key's
    batch); others get 404. A cancel is audited (batch.cancelled); a batch that is over answers 409
    batch_not_cancellable."""
    t = ml.t
    t.engine.gate = threading.Event()
    b = start(ml.uwe_api, 3, "c")["id"]
    wait_until(lambda: len(t.engine.held) >= 1, "a line held at the engine")
    assert detail_code(t.max.post(f"/api/batches/{b}/cancel")) == "batch_not_found"
    assert detail_code(t.mia.post(f"/api/batches/{b}/cancel")) == "batch_not_found"
    r = t.owner.post(f"/api/batches/{b}/cancel")
    assert r.status_code == 200 and r.json()["batch"]["status"] == "cancelling", r.text
    t.engine.gate.set()
    until_status(ml.uwe_api, b, "cancelled")
    r = t.uwe.post(f"/api/batches/{b}/cancel")
    assert r.status_code == 409 and detail_code(r) == "batch_not_cancellable"
    db = new_session()
    try:
        ev = db.scalars(select(AuditEvent).where(AuditEvent.action == "batch.cancelled")).all()
        assert [(e.detail["batch"], e.actor_name) for e in ev] == [(b, "owner")]
    finally:
        db.close()
    t.engine.gate = threading.Event()
    tb = start(ml.ml_api, 2, "d")["id"]
    wait_until(lambda: len(t.engine.held) >= 2, "a team line held at the engine")
    assert t.mia.post(f"/api/batches/{tb}/cancel").json()["batch"]["status"] == "cancelling"
    t.engine.gate.set()
    until_status(ml.ml_api, tb, "cancelled")


def test_fy_batch_031_only_the_owner_downloads_the_results(ml):
    """FY-BATCH-031: the output and error files (prompts and answers) download for the person whose key made the batch,
    the same bytes as /v1/files gives the key; an admin or the team's manager who may see the batch gets 403
    not_batch_owner, nobody else even learns it exists (404); a file no longer kept is 404 batch_file_not_found."""
    t = ml.t
    b = until_status(ml.uwe_api, start(ml.uwe_api, 2, "o")["id"], "completed")
    r = t.uwe.get(f"/api/batches/{b['id']}/output")
    assert r.status_code == 200 and r.content == ml.uwe_api.get(f"/v1/files/{b['output_file_id']}/content").content
    assert sorted(x["custom_id"] for x in results(ml.uwe_api, b["output_file_id"])) == ["o0", "o1"]
    assert detail_code(t.owner.get(f"/api/batches/{b['id']}/output")) == "not_batch_owner"
    assert detail_code(t.owner.get(f"/api/batches/{b['id']}/errors")) == "not_batch_owner"
    for who in (t.max, t.mia, t.ola):
        assert detail_code(who.get(f"/api/batches/{b['id']}/output")) == "batch_not_found"
    assert detail_code(t.uwe.get(f"/api/batches/{b['id']}/errors")) == "batch_file_not_found"   # none made
    tb = until_status(ml.ml_api, start(ml.ml_api, 1, "p")["id"], "completed")
    assert detail_code(t.mia.get(f"/api/batches/{tb['id']}/output")) == "not_batch_owner"   # a team key's: no person's
    assert detail_code(t.owner.get(f"/api/batches/{tb['id']}/output")) == "not_batch_owner"
    db = new_session()
    try:
        db.execute(update(BatchFile).where(BatchFile.public_id == b["output_file_id"])
                   .values(expires_at=utcnow() - timedelta(seconds=1)))
        db.commit()
    finally:
        db.close()
    assert detail_code(t.uwe.get(f"/api/batches/{b['id']}/output")) == "batch_file_not_found"
    assert t.uwe.get(f"/api/batches/{b['id']}").json()["batch"]["output_file"]["kept"] is False


def test_fy_batch_032_requests_by_batch_and_usage_by_source(ml):
    """FY-BATCH-032: the request log filters by batch (?batch=<id>: its lines' rows, each naming its batch; an unknown
    id: none; the caller's scope still applies), and Usage's chart splits by source (live API, batch)."""
    t = ml.t
    b = until_status(ml.uwe_api, start(ml.uwe_api, 2, "q")["id"], "completed")
    r = ml.uwe_api.post("/v1/chat/completions", json={"model": "chat", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200, r.text

    def rows(c, **params):
        wait_until(lambda: len(c.get("/api/requests").json()["requests"]) >= 3 or c is not t.uwe, "3 rows logged")
        return c.get("/api/requests", params=params).json()["requests"]

    by_batch = rows(t.uwe, batch=b["id"])
    assert len(by_batch) == 2 and {(x["source"], x["batch_id"]) for x in by_batch} == {("batch", b["id"])}
    assert {x["batch_id"] for x in rows(t.uwe)} == {b["id"], None}
    assert rows(t.uwe, batch="batch_nope") == []
    assert rows(t.mia, batch=b["id"]) == []                          # not her rows
    assert len(rows(t.owner, batch=b["id"], everyone="true")) == 2
    recorder.flush()
    s = t.uwe.get("/api/usage/series", params={"split": "source", "periods": 1}).json()
    assert {g["id"]: g["total"] for g in s["series"]} == {"api": 1, "batch": 2}


def test_fy_batch_034_a_batch_waiting_for_the_run_window_says_so(ml):
    """FY-BATCH-034: while the admin's run window is closed, a batch that may still start lines (validating or
    in_progress) answers on the console's list and detail `waiting_for_window: true`, when the window next opens
    (`window_opens_at`, Unix seconds: the window's next start on its own clock) and the window's time zone; for its
    owner who is not an admin and for the team's manager too. Without a window, inside it, and once a batch is over:
    false and nulls. The OpenAI-shaped /v1/batches answer has none of these fields."""
    from datetime import datetime, timezone

    from forgeyard.gateway import batchfiles
    from tests.test_batches import set_window

    at = lambda d, h, m: datetime(2026, 12, d, h, m, tzinfo=timezone.utc)   # noqa: E731
    opens = batchfiles.window_opens_at
    night = {"start": "20:00", "end": "08:00", "tz": "UTC"}
    assert [opens(night, at(2, h, m)) for h, m in ((8, 0), (19, 59), (20, 0), (23, 0), (7, 59))] \
        == [at(2, 20, 0), at(2, 20, 0), None, None, None]
    day = {"start": "09:00", "end": "17:00", "tz": "UTC"}
    assert [opens(day, at(2, h, 0)) for h in (3, 9, 17, 23)] == [at(2, 9, 0), None, at(3, 9, 0), at(3, 9, 0)]
    taipei = {"start": "09:00", "end": "17:00", "tz": "Asia/Taipei"}             # 01:00 to 09:00 UTC
    assert opens(taipei, at(2, 10, 0)) == at(3, 1, 0) and opens(taipei, at(2, 0, 30)) == at(2, 1, 0)
    assert opens(None, at(2, 3, 0)) is None

    t = ml.t
    soon = (utcnow() + timedelta(hours=2)).replace(second=0, microsecond=0)
    later = soon + timedelta(hours=1)
    set_window(t.owner, {"start": f"{soon:%H:%M}", "end": f"{later:%H:%M}", "tz": "UTC"})   # closed now
    mine = start(ml.uwe_api, 2, "w")["id"]
    theirs = start(ml.ml_api, 1, "x")["id"]
    until_status(ml.uwe_api, mine, "in_progress")
    expect = (True, int(soon.timestamp()), "UTC")
    fields = lambda b: (b["waiting_for_window"], b["window_opens_at"], b["window_tz"])   # noqa: E731
    assert fields(t.uwe.get(f"/api/batches/{mine}").json()["batch"]) == expect          # not an admin
    assert [fields(b) for b in t.uwe.get("/api/batches").json()["batches"]] == [expect]
    assert fields(t.mia.get(f"/api/batches/{theirs}").json()["batch"]) == expect        # the team's manager
    assert [fields(b) for b in t.mia.get("/api/batches", params={"team": "ml"}).json()["batches"]] == [expect]
    assert t.uwe.get(f"/api/batches/{mine}").json()["batch"]["request_counts"]["completed"] == 0
    assert not {"waiting_for_window", "window_opens_at", "window_tz"} & set(get(ml.uwe_api, mine))
    assert not {"waiting_for_window", "window_opens_at", "window_tz"} & set(ml.uwe_api.get("/v1/batches").json()["data"][0])

    set_window(t.owner, None)                                                           # no window: they run
    done = until_status(ml.uwe_api, mine, "completed")
    assert done["request_counts"]["completed"] == 2
    assert fields(t.uwe.get(f"/api/batches/{mine}").json()["batch"]) == (False, None, None)
    set_window(t.owner, {"start": f"{soon:%H:%M}", "end": f"{later:%H:%M}", "tz": "UTC"})   # closed again
    assert fields(t.uwe.get(f"/api/batches/{mine}").json()["batch"]) == (False, None, None)  # over: not waiting
    now = utcnow()
    set_window(t.owner, {"start": f"{now - timedelta(hours=1):%H:%M}", "end": f"{now + timedelta(hours=1):%H:%M}",
                         "tz": "UTC"})                                                  # open now
    b = until_status(ml.ml_api, start(ml.ml_api, 1, "y")["id"], "in_progress", "finalizing", "completed")
    assert fields(t.mia.get(f"/api/batches/{b['id']}").json()["batch"]) == (False, None, None)
    set_window(t.owner, None)
