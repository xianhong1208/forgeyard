"""The heartbeat ping and the console's build id (1.6.4 PR 3, #191; FY-HB-*).

- The ping URL is an admin setting, write-only and encrypted; without one nothing goes out.
- A ping goes out only while every background loop of the server runs and the alert evaluator and the notifications'
  sender keep finishing rounds: a loop that ended or hung stops the pings (the outside service then alerts).
- `GET /api/info` answers the built console's id (`build`), read from the built index.html again when it changes.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from forgeyard.db import AuditEvent, ServerSetting, new_session
from forgeyard.gateway import egress
from forgeyard.notify import heartbeat, senders
from tests.conftest import add_user, make_client, sign_in
from tests.notify_helpers import FakeService

PW = "quiet-meadow-4821"
KEY = "f1a2b3c4-d5e6-4f70-8a9b-0c1d2e3f4a5b"      # a ping URL's key, like healthchecks.io's check UUID
T0 = datetime(2026, 11, 30, 2, 0, tzinfo=timezone.utc)


class _Task:
    """Stands in for an asyncio task in heartbeat.watch(): running until ended."""

    def __init__(self):
        self.ended = False

    def done(self) -> bool:
        return self.ended


@pytest.fixture()
def receiver():
    s = FakeService("ping")
    yield s
    s.close()


def ping_url(s: FakeService) -> str:
    return f"{s.base}/ping/{KEY}"


def set_url(c, url: str, *, inside: bool = True, status: int = 200) -> dict:
    r = c.put("/api/notify/heartbeat", json={"url": url, "inside_network": inside})
    assert r.status_code == status, r.text
    return r.json()


def alive(at: datetime) -> dict:
    """The server's loops, all running, with rounds just finished at `at`."""
    loops = {"liveness": _Task(), "alerts": _Task(), "notifications sender": _Task()}
    heartbeat.watch(loops, at=at)
    heartbeat.passed("alerts", at)
    heartbeat.passed("sender", at)
    return loops


def ping(now: datetime):
    return asyncio.run(heartbeat.ping(now))


# ------------------------------------------------------------------ the setting
def test_fy_hb_001_admins_only_write_only_and_encrypted(owner, receiver, caplog):
    """FY-HB-001: only admins see or change the heartbeat (403 forbidden otherwise); the URL never comes back (only
    scheme://host/…last4), is encrypted in the database, and is in no audit event or log line; DELETE removes it."""
    caplog.set_level(logging.DEBUG)
    add_user(owner, "ops", role="operator", password=PW)
    add_user(owner, "uma", password=PW)
    for name in ("ops", "uma"):
        c = sign_in(owner, name, PW)
        for method in ("get", "put", "delete"):
            r = getattr(c, method)("/api/notify/heartbeat", **({"json": {"url": ping_url(receiver)}}
                                                              if method == "put" else {}))
            assert r.status_code == 403 and r.json()["detail"]["code"] == "forbidden", (name, method)
    hb = owner.get("/api/notify/heartbeat").json()["heartbeat"]
    assert hb["set"] is False and hb["hint"] is None and hb["every_seconds"] == heartbeat.EVERY_SECONDS

    url = ping_url(receiver)
    out = set_url(owner, url)["heartbeat"]
    assert out["set"] is True and out["inside_network"] is True and out["updated_by"] == "owner"
    assert out["hint"] == f"http://127.0.0.1/…{KEY[-4:]}"
    assert KEY not in owner.get("/api/notify/heartbeat").text
    db = new_session()
    try:
        stored = db.get(ServerSetting, heartbeat.KEY).value
        assert KEY not in str(stored) and stored["url"].startswith("fy1:")
        events = db.scalars(select(AuditEvent).where(AuditEvent.action.like("notify.heartbeat%"))).all()
        assert [e.action for e in events] == ["notify.heartbeat_set"]
        assert all(KEY not in str(e.detail) for e in events)
    finally:
        db.close()
    # Sent again without a URL: the stored one stays, the rest changes.
    r = owner.put("/api/notify/heartbeat", json={"inside_network": True})
    assert r.status_code == 200 and r.json()["heartbeat"]["hint"] == out["hint"]
    db = new_session()
    try:
        assert heartbeat.get(db) == {"url": url, "inside": True}
    finally:
        db.close()
    assert owner.delete("/api/notify/heartbeat").json()["heartbeat"]["set"] is False
    assert owner.get("/api/notify/heartbeat").json()["heartbeat"]["set"] is False
    assert all(KEY not in m for m in caplog.messages)


def test_fy_hb_002_urls_the_egress_rules_refuse(owner, monkeypatch):
    """FY-HB-002: refused with 422 bad_setting: not http(s), plain http outside your network, a #fragment, user and
    password in the URL; no URL kept and none set: 422 too. Addresses are checked at each ping: a name that resolves
    to a private address outside your network, or the metadata address even inside, is refused then
    (egress_refused) and nothing is sent."""
    monkeypatch.delenv("PROVIDER_ALLOW_PRIVATE_HOSTS", raising=False)

    async def public(host, port):
        return ["93.184.216.34"]

    monkeypatch.setattr(egress, "resolver", public)
    for url, inside in (("ftp://hc.example.org/ping/x", False), ("http://hc.example.org/ping/x", False),
                        ("https://hc.example.org/ping/x#frag", False), ("https://u:p@hc.example.org/ping/x", False),
                        ("not a url", False)):
        r = owner.put("/api/notify/heartbeat", json={"url": url, "inside_network": inside})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_setting", (url, r.text)
    r = owner.put("/api/notify/heartbeat", json={"inside_network": False})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_setting"
    assert owner.get("/api/notify/heartbeat").json()["heartbeat"]["set"] is False
    set_url(owner, "https://hc.example.org/ping/x", inside=False)     # public https: fine
    # Addresses are checked at every ping (as for channels): a name that resolves to a private address, outside your
    # network, is refused then, and nothing is sent.
    async def private(host, port):
        return ["10.0.0.5"]

    monkeypatch.setattr(egress, "resolver", private)
    now = datetime.now(timezone.utc)
    alive(now)
    assert ping(now) == "failed"
    assert owner.get("/api/notify/heartbeat").json()["heartbeat"]["last_code"] == "egress_refused"
    # The metadata address: refused at the ping even for a URL inside your network.
    set_url(owner, "http://169.254.169.254/latest/meta-data", inside=True)
    assert ping(now) == "failed"
    assert owner.get("/api/notify/heartbeat").json()["heartbeat"]["last_code"] == "egress_refused"


# ------------------------------------------------------------------ the ping
def test_fy_hb_003_no_url_no_request(owner, monkeypatch):
    """FY-HB-003: without a URL a round sends nothing at all (rule 1: no outbound request), whatever the loops."""
    calls = []

    async def recorder(*a, **kw):
        calls.append(a)
        return 1.0

    monkeypatch.setattr(senders, "ping", recorder)
    alive(T0)
    assert ping(T0) is None
    heartbeat.reset()           # nothing registered either
    assert ping(T0) is None
    assert calls == []


def test_fy_hb_004_a_ping_while_all_is_well(owner, receiver, caplog):
    """FY-HB-004: with every loop running and fresh rounds, a round GETs the URL once; the console sees the last
    success. A failing answer is the last error (its code; never the URL's key), and a later success is shown too.
    No log line (httpx names every URL it requests) holds the URL's key."""
    caplog.set_level(logging.DEBUG)
    T0 = datetime.now(timezone.utc)      # the console's view of the heartbeat uses the real clock
    set_url(owner, ping_url(receiver))
    alive(T0)
    assert ping(T0) == "sent"
    assert [(e["method"], e["path"]) for e in receiver.seen] == [("GET", f"/ping/{KEY}")]
    hb = owner.get("/api/notify/heartbeat").json()["heartbeat"]
    assert hb["last_ok_at"] is not None and hb["last_code"] is None and hb["not_sending"] is None

    receiver.script.append((500, {"error": f"boom {KEY}"}, {}))
    heartbeat.passed("alerts", T0 + timedelta(seconds=60))
    heartbeat.passed("sender", T0 + timedelta(seconds=60))
    assert ping(T0 + timedelta(seconds=60)) == "failed"
    hb = owner.get("/api/notify/heartbeat").json()["heartbeat"]
    assert hb["last_code"] == "server_error" and KEY not in (hb["last_error"] or "")
    assert ping(T0 + timedelta(seconds=61)) == "sent"
    assert len(receiver.seen) == 3
    assert any("HTTP Request: GET" in m for m in caplog.messages)       # httpx did log the requests…
    assert all(KEY not in m for m in caplog.messages)                    # …without the key


def test_fy_hb_005_a_loop_that_ended_stops_the_pings(owner, receiver, caplog):
    """FY-HB-005: any watched background loop whose task ended stops the pings (nothing reaches the receiver); the
    console says why (last_code not_sent, not_sending); logged once, not every round; pings resume with the loop."""
    T0 = datetime.now(timezone.utc)      # the console's view of the heartbeat uses the real clock
    set_url(owner, ping_url(receiver))
    loops = alive(T0)
    assert ping(T0) == "sent"
    loops["liveness"].ended = True          # not a notifications loop: every loop counts
    caplog.set_level(logging.INFO, logger="forgeyard")
    for i in (1, 2, 3):
        assert ping(T0 + timedelta(seconds=i)) == "not_sent"
    assert len(receiver.seen) == 1
    hb = owner.get("/api/notify/heartbeat").json()["heartbeat"]
    assert hb["last_code"] == "not_sent" and "liveness" in hb["not_sending"]
    assert sum("Heartbeat ping not sent" in m for m in caplog.messages) == 1
    loops["liveness"].ended = False
    assert ping(T0 + timedelta(seconds=4)) == "sent"
    assert len(receiver.seen) == 2


def test_fy_hb_006_a_loop_without_rounds_stops_the_pings(owner, receiver):
    """FY-HB-006: the alert evaluator or the sender not finishing a round for more than 120 s (a hung database call,
    a blocked worker thread) stops the pings; so does nothing registered at all; 120 s exactly still pings."""
    set_url(owner, ping_url(receiver))
    for stale in ("alerts", "sender"):
        alive(T0)
        fresh = "sender" if stale == "alerts" else "alerts"
        heartbeat.passed(fresh, T0 + timedelta(seconds=121))
        assert ping(T0 + timedelta(seconds=120)) == "sent"
        assert ping(T0 + timedelta(seconds=121)) == "not_sent"
    assert len(receiver.seen) == 2
    # Rounds count from the loops' own last round, not from the start: started long ago, rounds just now: pings.
    alive(T0)
    heartbeat.passed("alerts", T0 + timedelta(seconds=300))
    heartbeat.passed("sender", T0 + timedelta(seconds=300))
    assert ping(T0 + timedelta(seconds=310)) == "sent"
    heartbeat.watch({}, at=T0 - timedelta(hours=1))         # registered long ago, no round since
    assert ping(T0) == "not_sent"
    heartbeat.reset()                                         # never registered
    assert ping(T0) == "not_sent"
    assert len(receiver.seen) == 3


def test_fy_hb_007_the_loops_record_their_rounds(monkeypatch):
    """FY-HB-007: the evaluator's and the sender's loops record a round only when it succeeded: a round that raised
    leaves the heartbeat's view of that loop as it was."""
    from forgeyard.notify import events, outbox

    for name, module, attr in (("alerts", events, "evaluate"), ("sender", outbox, "tick")):
        heartbeat.reset()
        seen: list = []        # the loop's last recorded round, as each round starts

        def one_round(name=name, seen=seen):
            seen.append(heartbeat.state.passes.get(name))
            if len(seen) == 2:
                raise RuntimeError("the database went away")

        async def async_round(one_round=one_round):
            one_round()
            return 0

        monkeypatch.setattr(module, attr, one_round if attr == "evaluate" else async_round)
        monkeypatch.setattr(module, "TICK_SECONDS", 0.0)

        async def run(module=module, seen=seen):
            task = asyncio.create_task(module.run_forever())
            deadline = time.monotonic() + 30
            while len(seen) < 3 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        asyncio.run(run())
        assert seen[0] is None, name                # nothing before the first round
        assert seen[1] is not None, name            # the round that succeeded was recorded
        assert seen[2] == seen[1], name             # the one that raised was not


def test_fy_hb_008_the_running_server_pings_and_stops_when_a_loop_dies(monkeypatch, receiver):
    """FY-HB-008: the real server (its lifespan, its loops): the receiver gets pings while it runs; once the alert
    evaluator's task is killed, the pings stop and the console says why."""
    from forgeyard.notify import events, outbox
    from tests.conftest import OWNER, SETUP_TOKEN

    monkeypatch.setattr(heartbeat, "EVERY_SECONDS", 0.2)
    monkeypatch.setattr(events, "TICK_SECONDS", 0.05)
    monkeypatch.setattr(outbox, "TICK_SECONDS", 0.05)
    with make_client() as c:
        r = c.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "username": OWNER[0], "password": OWNER[1]})
        assert r.status_code == 200, r.text
        set_url(c, ping_url(receiver))
        deadline = time.monotonic() + 30
        while len(receiver.seen) < 3 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(receiver.seen) >= 3
        task = heartbeat.state.loops["alerts"]
        task.get_loop().call_soon_threadsafe(task.cancel)
        while not task.done() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.5)                     # a ping already on its way may still land
        before = len(receiver.seen)
        # timing: a negative check: 2 s is ten ping periods (0.2 s) with no ping; a lower bound, not an upper one.
        time.sleep(2.0)
        assert len(receiver.seen) == before
        hb = c.get("/api/notify/heartbeat").json()["heartbeat"]
        assert hb["last_code"] == "not_sent" and "alerts" in hb["not_sending"]


# ------------------------------------------------------------------ the console's build id
def test_fy_hb_009_info_answers_the_built_consoles_id(owner, tmp_path, monkeypatch):
    """FY-HB-009: /api/info's `build` is the id in the built index.html's meta; a rebuilt file under the running
    server gives the new id at the next request; no file, or no (or a malformed) meta: null."""
    from forgeyard import app as app_mod

    static = tmp_path / "static"
    static.mkdir()
    monkeypatch.setattr(app_mod, "STATIC", static)
    assert owner.get("/api/info").json()["build"] is None
    index = static / "index.html"
    index.write_text('<!doctype html><html><head><meta name="forgeyard-build" content="0123456789ab">'
                     '<title>Forgeyard</title></head></html>')
    assert owner.get("/api/info").json()["build"] == "0123456789ab"
    index.write_text('<!doctype html><html><head><meta name="forgeyard-build" content="ba9876543210" />'
                     '<title>Forgeyard 2</title></head></html>')
    assert owner.get("/api/info").json()["build"] == "ba9876543210"
    for head in ('<meta name="forgeyard-build" content="0123">', '<meta name="forgeyard-build" content="<script>">',
                 "<title>no meta</title>"):
        index.write_text(f"<!doctype html><html><head>{head}</head><body>{'x' * len(head)}</body></html>")
        assert owner.get("/api/info").json()["build"] is None, head
