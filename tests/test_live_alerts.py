"""Alerts streamed to the console as they happen (1.8.2, #479): GET /api/notify/alerts/stream (FY-LIVE-*).

The streams run on a real uvicorn server (TestClient waits for an answer to end, and a stream never does), with
alerts written to `notify_alerts` the way the evaluator, a mute or an acknowledgement write them: the stream learns of
changes only from the table, so a write from any session (any server) reaches it. FY-LIVE-007 shows it with a second
server process on the same PostgreSQL database."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path
from typing import Optional

import httpx
import pytest

from forgeyard import extensions
from forgeyard.db import NotifyAlert, Session as DbSessionRow, as_utc, new_session, utcnow
from forgeyard.notify import events, live
from forgeyard.security import sessions
from tests.conftest import OWNER, PG_URL, SETUP_TOKEN, add_user, make_client, sign_in
from tests.gateway_helpers import LiveServer
from tests.ports import held_port, release
from tests.test_team_machines_sight import MARK, assert_clean, marked  # noqa: F401 (the fixture)
from tests.waits import wait_until
from tests.workload_helpers import make_node

PW = "quiet-meadow-4821"
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def fast(monkeypatch):
    """The stream's clocks, short: a poll every 0.05 s, a ping after 0.2 s of quiet."""
    monkeypatch.setattr(live, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(live, "PING_SECONDS", 0.2)


@pytest.fixture()
def server():
    s = LiveServer()
    yield s
    s.close()


class Stream:
    """One open stream, read event by event (a read that waits more than `read` seconds fails the test)."""

    def __init__(self, base: str, cookie: Optional[str], read: float = 20.0):  # timing: a stalled stream fails, not hangs
        self.client = httpx.Client(timeout=httpx.Timeout(10.0, read=read))
        self._cm = self.client.stream("GET", f"{base}/api/notify/alerts/stream",
                                      cookies={sessions.COOKIE: cookie} if cookie else None)
        self.response = self._cm.__enter__()
        self.lines = self.response.iter_lines()
        self.raw: list[str] = []

    def next(self) -> tuple[str, dict]:
        event = data = None
        for line in self.lines:
            self.raw.append(line)
            if line == "":
                if event is not None:
                    return event, json.loads(data or "null")
                continue
            if line.startswith("event: "):
                event = line[len("event: "):]
            elif line.startswith("data: "):
                data = line[len("data: "):]
        raise EOFError("the stream ended")

    def until(self, wanted, what: str, timeout: float = 20.0) -> tuple[str, dict]:  # timing: generous, see tests/waits.py
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            event, data = self.next()
            if wanted(event, data):
                return event, data
        raise AssertionError(f"no {what} within {timeout} s")

    def ended(self) -> bool:
        try:
            self.next()
        except EOFError:
            return True
        return False

    def close(self) -> None:
        self._cm.__exit__(None, None, None)
        self.client.close()


def cookie_of(c) -> str:
    return c.cookies.get(sessions.COOKIE)


def put_alert(kind: str, scope: str, facts: dict, state: str = "firing", severity: str = "error", **fields) -> int:
    db = new_session()
    try:
        now = utcnow()
        a = NotifyAlert(key=f"{kind}@{scope}", kind=kind, scope=scope, severity=severity, state=state,
                        facts={**facts, "_": {}}, since_at=now, fired_at=now if state != "pending" else None, flaps=0,
                        **fields)
        db.add(a)
        db.commit()
        return a.id
    finally:
        db.close()


def change_alert(alert_id: int, **fields) -> None:
    db = new_session()
    try:
        a = db.get(NotifyAlert, alert_id)
        for k, v in fields.items():
            setattr(a, k, v)
        db.commit()
    finally:
        db.close()


def drop_alert(alert_id: int) -> None:
    db = new_session()
    try:
        db.delete(db.get(NotifyAlert, alert_id))
        db.commit()
    finally:
        db.close()


def keys(alerts: list[dict]) -> set[str]:
    return {a["key"] for a in alerts}


# ------------------------------------------------------------------ who gets what
def everyone_alerts(m) -> dict[str, int]:
    """Alerts about every machine and deployment of the `marked` fixture, about a key and a Setup health finding. The
    deployments' reasons and the finding name all three machines."""
    every = ", ".join(v["name"] for v in MARK.values())
    out = {}
    for k in "abx":
        out[f"machine:{k}"] = put_alert("machine.offline", f"machine:{m.nodes[k]}",
                                        {"machine": MARK[k]["name"], "deployments": [f"dep-{k}"],
                                         "path": f"/machines/{m.nodes[k]}"})
        out[f"deployment:{k}"] = put_alert("deployment.failing", f"deployment:{m.deps[k]}",
                                           {"deployment": f"dep-{k}", "restarts": 3, "failed": True,
                                            "reason": f"Cannot be placed: {every}", "path": f"/serving/{m.deps[k]}"})
    out["gpu:b"] = put_alert("gpu.temperature", f"gpu:{m.nodes['b']}:0", {"machine": MARK["b"]["name"], "gpu": 0},
                             severity="warning")
    out["budget"] = put_alert("budget.80", "key:1", {"owner": "key", "name": "laptop", "percent": 81},
                              severity="warning")
    out["setup"] = put_alert("setup.error", "finding-1", {"title": f"Disk full on {every}"})
    return out


SEEN = {"opa": {"machine:a", "machine:x", "deployment:a", "deployment:x"},
        "pool": {"machine:x", "deployment:x"}}


def test_fy_live_001_admins_see_every_alert_operators_their_own(marked):  # noqa: F811
    """FY-LIVE-001: GET /api/notify/alerts: an admin gets every alert; an operator the alerts about the machines they
    see and the deployments they manage, without the names or addresses of machines they do not see in the facts; a
    plain user 403, no session 401."""
    ids = everyone_alerts(marked)
    by_id = {v: k for k, v in ids.items()}
    r = marked.owner.get("/api/notify/alerts")
    assert r.status_code == 200 and {by_id[a["id"]] for a in r.json()["alerts"]} == set(ids)
    for who, wanted in SEEN.items():
        r = marked.people[who].get("/api/notify/alerts")
        assert r.status_code == 200, (who, r.text)
        assert {by_id[a["id"]] for a in r.json()["alerts"]} == wanted, who
        assert_clean(who, marked, "GET /api/notify/alerts", r)
    facts = {by_id[a["id"]]: a["facts"] for a in marked.people["opa"].get("/api/notify/alerts").json()["alerts"]}
    assert facts["deployment:a"]["reason"] == "Cannot be placed: zz-mark-a, another machine, zz-mark-x"
    r = marked.people["pu"].get("/api/notify/alerts")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "forbidden"
    anonymous = make_client()
    with anonymous:
        assert anonymous.get("/api/notify/alerts").status_code == 401
        assert anonymous.get("/api/notify/alerts/stream").status_code == 401
        assert sign_in(marked.owner, "pu", PW).get("/api/notify/alerts/stream").status_code == 403


def test_fy_live_002_an_operators_stream_shows_their_alerts_live(marked, fast, server):  # noqa: F811
    """FY-LIVE-002: an operator's stream: headers that keep proxies from buffering, `retry`, a snapshot equal to GET
    /api/notify/alerts; a change to an alert they see arrives as an upsert, one about a machine they do not see does
    not; an admin's acknowledgement arrives with who; a pending alert that is deleted arrives as gone."""
    ids = everyone_alerts(marked)
    opa = marked.people["opa"]
    s = Stream(server.url, cookie_of(opa))
    try:
        assert s.response.status_code == 200
        assert s.response.headers["content-type"].startswith("text/event-stream")
        assert s.response.headers["cache-control"] == "no-cache" and s.response.headers["x-accel-buffering"] == "no"
        event, snap = s.next()
        assert s.raw[0] == f"retry: {live.RETRY_MS}"
        assert event == "snapshot" and snap["v"] == 1
        assert snap["alerts"] == opa.get("/api/notify/alerts").json()["alerts"]
        assert_clean("opa", marked, "the snapshot", httpx.Response(200, text=json.dumps(snap)))
        change_alert(ids["machine:b"], facts={"machine": MARK["b"]["name"], "deployments": ["dep-b", "dep-p"], "_": {}})
        change_alert(ids["machine:a"], severity="warning")
        event, data = s.until(lambda e, d: e == "alert", "an alert event")
        assert data["op"] == "upsert" and data["alert"]["id"] == ids["machine:a"]
        assert data["alert"]["severity"] == "warning"
        assert marked.owner.post(f"/api/notify/alerts/{ids['deployment:a']}/ack").status_code == 200
        event, data = s.until(lambda e, d: e == "alert", "the acknowledgement")
        assert data["alert"]["id"] == ids["deployment:a"] and data["alert"]["acked_by"] == "owner"
        assert data["alert"]["facts"]["reason"] == "Cannot be placed: zz-mark-a, another machine, zz-mark-x"
        drop_alert(ids["machine:x"])
        event, data = s.until(lambda e, d: e == "alert" and d["op"] == "gone", "a gone event")
        assert data == {"v": 1, "op": "gone", "id": ids["machine:x"]}
        assert_clean("opa", marked, "the stream", httpx.Response(200, text="\n".join(s.raw)))
    finally:
        s.close()


# ------------------------------------------------------------------ the session, the poll, stopping
def test_fy_live_003_the_stream_checks_the_session_without_keeping_it_alive(owner, fast, server, monkeypatch):
    """FY-LIVE-003: a quiet stream sends pings; it checks the session every CHECK_SECONDS without counting as
    activity (last_seen_at stays, so an open tab still idles out); signed out elsewhere, it says bye with the reason
    and ends."""
    monkeypatch.setattr(live, "CHECK_SECONDS", 0.1)
    s = Stream(server.url, cookie_of(owner))
    try:
        assert s.next()[0] == "snapshot"
        db = new_session()
        try:
            row = db.get(DbSessionRow, sessions.token_hash(cookie_of(owner)))
            before = row.last_seen_at = utcnow() - timedelta(minutes=5)
            db.commit()
        finally:
            db.close()
        for _ in range(5):
            assert s.until(lambda e, d: e == "ping", "a ping")[0] == "ping"
        db = new_session()
        try:
            seen = db.get(DbSessionRow, sessions.token_hash(cookie_of(owner))).last_seen_at
        finally:
            db.close()
        assert as_utc(seen) == as_utc(before)
        assert owner.post("/api/auth/logout").status_code == 200
        event, data = s.until(lambda e, d: e == "bye", "bye")
        assert data == {"reason": "signed_out"} and s.ended()
    finally:
        s.close()


def test_fy_live_004_one_poll_per_server_only_while_someone_watches(owner, fast, server):
    """FY-LIVE-004: nothing reads the alerts while no stream is open; two streams share one poll; when the last one
    closes the poll stops."""
    assert live.hub.task is None and live.hub.polls == 0
    a = Stream(server.url, cookie_of(owner))
    b = None
    try:
        assert a.next()[0] == "snapshot"
        first = live.hub.task
        b = Stream(server.url, cookie_of(owner))
        assert b.next()[0] == "snapshot"
        wait_until(lambda: live.hub.polls >= 3, "three polls")
        assert live.hub.task is first and not first.done() and len(live.hub.listeners) == 2
        put_alert("machine.offline", "machine:77", {"machine": "m77"})
        for s in (a, b):
            assert s.until(lambda e, d: e == "alert", "the alert")[1]["alert"]["key"] == "machine.offline@machine:77"
    finally:
        a.close()
        if b is not None:
            b.close()
    wait_until(lambda: live.hub.task.done(), "the poll to stop")
    assert not live.hub.listeners


def test_fy_live_005_a_stop_ends_every_stream(owner, fast, server):
    """FY-LIVE-005: a stop asked of `forgeyard serve` (SIGTERM, SIGINT) makes every open stream say bye and end at
    once: uvicorn waits for open answers before it stops."""
    import uvicorn

    from forgeyard import cli

    s = Stream(server.url, cookie_of(owner))
    try:
        assert s.next()[0] == "snapshot"
        cli._server_class()(uvicorn.Config(lambda *a: None)).handle_exit(signal.SIGTERM, None)
        event, data = s.until(lambda e, d: e == "bye", "bye")
        assert data == {"reason": "server_stopping"} and s.ended()
    finally:
        s.close()


def test_fy_live_006_an_extension_decides_who_sees_what(owner):
    """FY-LIVE-006: an `alert_sight` hook gets the community answer and replaces it: None refuses the list and the
    stream (403); a hook that raises is logged and changes nothing."""
    put_alert("machine.offline", "machine:5", {"machine": "m5"})
    asked = []

    def nothing(db, user, sight):
        asked.append((user.username, sight))
        return None

    extensions.registry.alert_sight(nothing)
    try:
        assert owner.get("/api/notify/alerts").status_code == 403
        assert owner.get("/api/notify/alerts/stream").status_code == 403
        assert asked[0] == ("owner", live.EVERY)
    finally:
        extensions.registry.alert_sights.clear()

    def broken(db, user, sight):
        raise RuntimeError("broken")

    extensions.registry.alert_sight(broken)
    try:
        assert keys(owner.get("/api/notify/alerts").json()["alerts"]) == {"machine.offline@machine:5"}
    finally:
        extensions.registry.alert_sights.clear()


def test_fy_live_008_a_late_write_still_arrives_and_old_resolved_alerts_stay_away(owner, fast, server):
    """FY-LIVE-008: a change whose `changed_at` is older than the newest one seen (a writer whose clock is behind, a
    transaction that committed late) still reaches the stream; an alert resolved long ago that changes again (it is
    not on anyone's list) does not."""
    old = put_alert("machine.offline", "machine:8", {"machine": "m8"}, state="resolved",
                    resolved_at=utcnow() - timedelta(hours=2))
    s = Stream(server.url, cookie_of(owner))
    try:
        assert s.next() == ("snapshot", {"v": 1, "alerts": []})
        first = put_alert("machine.offline", "machine:1", {"machine": "m1"})
        assert s.until(lambda e, d: e == "alert", "the first alert")[1]["alert"]["id"] == first
        change_alert(old, facts={"machine": "m8", "_": {"pruned": True}})
        late = put_alert("machine.offline", "machine:2", {"machine": "m2"}, changed_at=utcnow() - timedelta(seconds=20))
        event, data = s.until(lambda e, d: e == "alert", "the late alert")
        assert data["alert"]["id"] == late
        put_alert("machine.offline", "machine:3", {"machine": "m3"})
        event, data = s.until(lambda e, d: e == "alert", "the next alert")
        assert data["alert"]["key"] == "machine.offline@machine:3"   # nothing about the old one came in between
    finally:
        s.close()


def test_fy_live_009_a_change_of_rights_restarts_or_ends_the_stream(owner, fast, server, monkeypatch):
    """FY-LIVE-009: an operator's machine moves to a team they are not in: their stream starts again with a snapshot
    without its alerts; they stop being an operator: bye `forbidden`."""
    monkeypatch.setattr(live, "CHECK_SECONDS", 0.1)
    add_user(owner, "ops", role="operator")
    ops = sign_in(owner, "ops", PW)
    node = make_node("pool-01")
    aid = put_alert("machine.offline", f"machine:{node}", {"machine": "pool-01"})
    s = Stream(server.url, cookie_of(ops))
    try:
        assert [a["id"] for a in s.next()[1]["alerts"]] == [aid]
        assert owner.post("/api/teams", json={"name": "team-x"}).status_code == 201
        assert owner.put(f"/api/machines/{node}/teams", json={"teams": ["team-x"]}).status_code == 200
        event, data = s.until(lambda e, d: e == "snapshot", "a new snapshot")
        assert data == {"v": 1, "alerts": []}
        uid = next(u["id"] for u in owner.get("/api/users").json()["users"] if u["username"] == "ops")
        assert owner.patch(f"/api/users/{uid}", json={"pool_operator": False}).status_code == 200
        event, data = s.until(lambda e, d: e == "bye", "bye")
        assert data == {"reason": "forbidden"} and s.ended()
    finally:
        s.close()


# ------------------------------------------------------------------ several servers on one PostgreSQL database
SHARE_EXT = "tests.fixtures.ext_share:extension"
BOOT = (
    "import sys\n"
    "from importlib.metadata import EntryPoint\n"
    "from forgeyard import extensions\n"
    f"extensions.discover = lambda: [EntryPoint('share', {SHARE_EXT!r}, extensions.GROUP)]\n"
    "from forgeyard import cli\n"
    "sys.exit(cli.main(['serve']))\n"
)


@pytest.mark.postgres
def test_fy_live_007_an_alert_raised_on_one_server_reaches_a_stream_on_another(monkeypatch, tmp_path):
    """FY-LIVE-007: two servers share one PostgreSQL database (an extension says they may; the second one does no
    leader work). The first works an alert out (the evaluator); a stream open on the second gets it, then the first
    one's acknowledgement. A stop of the second ends its stream with bye, and the process exits."""
    from importlib.metadata import EntryPoint

    monkeypatch.setattr(extensions, "discover", lambda: [EntryPoint("share", SHARE_EXT, extensions.GROUP)])
    port = held_port()
    with make_client() as first:
        r = first.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "username": OWNER[0], "password": OWNER[1]})
        assert r.status_code == 200, r.text
        env = {**os.environ, "DATABASE_URL": PG_URL, "PORT": str(port), "HOST": "127.0.0.1", "TLS": "off",
               "FORGEYARD_NOTIFY": "off", "FY_SHARE_FOLLOWER": "1", "PYTHONPATH": str(ROOT)}
        log = open(tmp_path / "second.log", "w")
        release(port)   # the second server binds it itself (without SO_REUSEPORT)
        second = subprocess.Popen([sys.executable, "-c", BOOT], env=env, cwd=tmp_path, stdout=log,
                                  stderr=subprocess.STDOUT, start_new_session=True)
        s = None
        try:
            base = f"http://127.0.0.1:{port}"

            def up():
                assert second.poll() is None, (tmp_path / "second.log").read_text()[-3000:]
                try:
                    return httpx.get(f"{base}/api/auth/state", timeout=2).status_code == 200
                except httpx.HTTPError:
                    return False

            wait_until(up, "the second server", timeout=60)   # timing: a cold start runs the migrations check
            r = httpx.post(f"{base}/api/auth/login", json={"username": OWNER[0], "password": OWNER[1]},
                           headers={"X-Forgeyard": "1"})
            assert r.status_code == 200, r.text
            s = Stream(base, r.cookies.get(sessions.COOKIE))
            assert s.next() == ("snapshot", {"v": 1, "alerts": []})
            events.server_started(utcnow() - timedelta(hours=1))
            node = make_node("gpu-01")
            db = new_session()
            try:
                from forgeyard.db import Node

                n = db.get(Node, node)
                n.status, n.last_heartbeat_at = "offline", utcnow() - timedelta(minutes=5)
                db.commit()
            finally:
                db.close()
            events.evaluate()
            event, data = s.until(lambda e, d: e == "alert" and d["alert"]["kind"] == "machine.offline",
                                  "the alert from the first server", timeout=30)
            assert data["op"] == "upsert" and data["alert"]["key"] == f"machine.offline@machine:{node}"
            assert data["alert"]["state"] == "firing"
            assert first.post(f"/api/notify/alerts/{data['alert']['id']}/ack").status_code == 200
            event, data = s.until(lambda e, d: e == "alert" and d["alert"]["acked_by"] is not None,
                                  "the acknowledgement", timeout=30)
            assert data["alert"]["acked_by"] == "owner"
            second.send_signal(signal.SIGTERM)
            event, data = s.until(lambda e, d: e == "bye", "bye from the second server")
            assert data == {"reason": "server_stopping"} and s.ended()
            # timing: a stop with a stream open ends, not hangs. uvicorn raises the signal again once it has stopped.
            assert second.wait(timeout=30) == -signal.SIGTERM
            assert "Application shutdown complete" in (tmp_path / "second.log").read_text()
        finally:
            if s is not None:
                s.close()
            if second.poll() is None:
                os.killpg(second.pid, signal.SIGKILL)
                second.wait(timeout=10)
            log.close()
