"""FORGEYARD_NOTIFY=off (1.6.4, #191; FY-NOFF-*): a copy of a server's data (a restored backup, a test or staging
server) keeps the real server's channels and heartbeat URL. Started with FORGEYARD_NOTIFY=off it sends nothing: no
alert, no test message, no heartbeat ping, and the messages its outbox still holds are dropped instead of sent. Alerts
are still worked out for the console, which says that sending is off. Unset, nothing changes.

Every outbound request is counted on local stand-ins (tests/notify_helpers.py); every time is an injected clock."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from forgeyard import cli, notify
from forgeyard.config import Settings, get_settings
from forgeyard.db import AuditEvent, NotifyAlert, NotifyChannel, NotifyDelivery, new_session
from forgeyard.notify import events, heartbeat, outbox
from tests.conftest import make_client
from tests.notify_helpers import HOOK_TOKEN, FakeService, add_channel
from tests.workload_helpers import make_node

T0 = datetime(2026, 11, 30, 2, 0, tzinfo=timezone.utc)
KEY = "f1a2b3c4-d5e6-4f70-8a9b-0c1d2e3f4a5b"


class _Task:
    def done(self) -> bool:
        return False


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """The server's own sender loop stays asleep (tests call tick()), Setup health finds nothing for the evaluator,
    and stand-ins on 127.0.0.1 may be reached."""
    monkeypatch.setattr(outbox, "TICK_SECONDS", 3600.0)
    monkeypatch.setattr(outbox, "PRUNE_FIRST", 3600.0)
    monkeypatch.setattr(events, "_run_advisor", lambda db, now: None)
    monkeypatch.setenv("PROVIDER_ALLOW_PRIVATE_HOSTS", "true")
    get_settings.cache_clear()


def notify_setting(monkeypatch, value):
    """The server starts with FORGEYARD_NOTIFY=value (None: unset)."""
    if value is None:
        monkeypatch.delenv("FORGEYARD_NOTIFY", raising=False)
    else:
        monkeypatch.setenv("FORGEYARD_NOTIFY", value)
    get_settings.cache_clear()


@pytest.fixture()
def off(monkeypatch):
    notify_setting(monkeypatch, "off")


@pytest.fixture()
def slack():
    s = FakeService("slack")
    yield s
    s.close()


@pytest.fixture()
def receiver():
    s = FakeService("ping")
    yield s
    s.close()


def slack_channel(c, s: FakeService) -> dict:
    ch = add_channel(c, "slack", name="ops", secret={"url": f"{s.base}/services/T000/B000/{HOOK_TOKEN}"})
    db = new_session()
    try:
        db.get(NotifyChannel, ch["id"]).created_at = T0 - timedelta(days=1)
        db.commit()
    finally:
        db.close()
    return ch


def offline_machine(name: str = "gpu-01") -> int:
    from forgeyard.db import Node

    node = make_node(name)
    db = new_session()
    try:
        n = db.get(Node, node)
        n.status, n.last_heartbeat_at = "offline", T0
        db.commit()
    finally:
        db.close()
    return node


def rows(model) -> list:
    db = new_session()
    try:
        out = list(db.scalars(select(model).order_by(model.id)).all())
        for r in out:
            db.expunge(r)
        return out
    finally:
        db.close()


def send(now: datetime) -> int:
    return asyncio.run(outbox.tick(now))


def ping(now: datetime):
    heartbeat.watch({"liveness": _Task(), "alerts": _Task(), "notifications sender": _Task()}, at=now)
    heartbeat.passed("alerts", now)
    heartbeat.passed("sender", now)
    return asyncio.run(heartbeat.ping(now))


def scenario(c, slack: FakeService, receiver: FakeService) -> dict:
    """A firing alert, a heartbeat URL and a test send, through the real app; what came of each."""
    events.server_started(T0 - timedelta(hours=1))
    ch = slack_channel(c, slack)
    r = c.put("/api/notify/heartbeat", json={"url": f"{receiver.base}/ping/{KEY}", "inside_network": True})
    assert r.status_code == 200, r.text
    node = offline_machine()
    events.evaluate(T0 + timedelta(seconds=121))                 # past the 2-minute wait: firing
    send(T0 + timedelta(seconds=160))                             # past the 30 s grouping wait
    test = c.post(f"/api/notify/channels/{ch['id']}/test")
    pinged = ping(T0 + timedelta(seconds=170))
    alert = c.get("/api/notify/alerts").json()["alerts"]
    return {"node": node, "channel": ch, "test": test, "ping": pinged, "alerts": alert,
            "info": c.get("/api/info").json(), "heartbeat": c.get("/api/notify/heartbeat").json()["heartbeat"],
            "findings": {f["id"]: f for f in c.get("/api/advisor").json()["findings"]}}


# ------------------------------------------------------------------ the setting
@pytest.mark.parametrize("value,sending,unknown", [
    (None, True, False), ("on", True, False), ("", True, False), ("TRUE", True, False), ("yes", True, False),
    ("1", True, False), ("off", False, False), (" OFF ", False, False), ("false", False, False), ("no", False, False),
    ("0", False, False), ("disabled", True, True), ("of", True, True),
])
def test_fy_noff_001_the_values_off_turns_off_and_anything_else_sends(monkeypatch, value, sending, unknown):
    """FY-NOFF-001: FORGEYARD_NOTIFY off, false, no or 0 (any case, spaces around) turn sending off; unset, on, true,
    yes, 1 or empty send; any other value sends too (a typo never silences a real server), and is reported as
    neither on nor off."""
    notify_setting(monkeypatch, value)
    s = get_settings()
    assert s.notify_sending is sending and notify.sending() is sending
    assert s.notify_value_unknown is unknown
    assert Settings.model_fields["forgeyard_notify"].default == "on"


@pytest.mark.parametrize("value,line", [
    ("off", "FORGEYARD_NOTIFY=off: this server sends no notification, test message or heartbeat ping."),
    ("disabled", "FORGEYARD_NOTIFY=disabled is neither on nor off: notifications are sent."),
    (None, None),
])
def test_fy_noff_002_the_start_says_so(monkeypatch, caplog, value, line):
    """FY-NOFF-002: a server started with sending off logs a warning saying so; one with a value that is neither on nor
    off logs that it sends; unset, neither line."""
    notify_setting(monkeypatch, value)
    caplog.set_level(logging.WARNING, logger="forgeyard")
    with make_client():
        pass
    said = [m for m in caplog.messages if m.startswith("FORGEYARD_NOTIFY=")]
    assert said == ([] if line is None else [next(m for m in said if m.startswith(line))])


# ------------------------------------------------------------------ off: nothing goes out
def test_fy_noff_003_off_a_firing_alert_a_heartbeat_and_a_test_send_reach_nobody(off, owner, slack, receiver):
    """FY-NOFF-003: with FORGEYARD_NOTIFY=off, a machine offline fires for the console (listed under Events), but no
    message is queued or sent; Send a test answers 409 notify_off and records nothing; the heartbeat ping sends nothing
    (its page says why); zero requests reach either stand-in. /api/info answers notify_sending false and Setup health
    has the info finding notify-off."""
    out = scenario(owner, slack, receiver)
    assert [(a["kind"], a["state"]) for a in out["alerts"]] == [("machine.offline", "firing")]
    assert rows(NotifyDelivery) == []                               # nothing queued (not only nothing sent)
    assert out["test"].status_code == 409 and out["test"].json()["detail"]["code"] == "notify_off"
    assert out["ping"] == "off"
    assert out["heartbeat"]["not_sending"] == "sending is off on this server (FORGEYARD_NOTIFY=off)"
    assert out["heartbeat"]["last_code"] == "notify_off" and out["heartbeat"]["last_ok_at"] is None
    assert slack.seen == [] and receiver.seen == []
    assert out["info"]["notify_sending"] is False
    f = out["findings"]["notify-off"]
    assert f["severity"] == "info" and f["fix_url"] == "/guide/en/reference#notifications"
    db = new_session()
    try:
        assert db.scalars(select(AuditEvent).where(AuditEvent.action == "notify.channel_tested")).all() == []
    finally:
        db.close()


def test_fy_noff_004_unset_nothing_changes(owner, slack, receiver):
    """FY-NOFF-004: unset, the same steps send: the alert goes to the channel, the test message is accepted, the ping
    arrives; /api/info answers notify_sending true and Setup health has no notify-off."""
    out = scenario(owner, slack, receiver)
    assert out["test"].status_code == 200 and out["test"].json()["ok"] is True
    assert out["ping"] == "sent"
    texts = [e["json"]["text"] for e in slack.seen]
    assert len(texts) == 2 and texts[0].startswith("*[Forgeyard] FIRING: machine gpu-01 is offline*")
    assert len(receiver.seen) == 1 and receiver.seen[0]["method"] == "GET"
    assert {(d.event, d.status) for d in rows(NotifyDelivery)} == {("fire", "sent"), ("test", "sent")}
    assert out["info"]["notify_sending"] is True
    assert "FORGEYARD_NOTIFY" not in (out["heartbeat"]["not_sending"] or "")   # (the page's own clock: real time)
    assert "notify-off" not in out["findings"]


def test_fy_noff_005_rows_left_in_the_outbox_are_dropped_and_firing_alerts_go_out_once_on_again(
        monkeypatch, owner, slack):
    """FY-NOFF-005: a copy's outbox holds the messages its server had not sent yet: started with sending off, they are
    dropped with "Sending is off on this server" instead of sent, without counting as the channel's failure. An alert
    that fires while off is not queued; started again with sending on, the alert still firing then goes out once (as
    after a mute), and nothing held back while off goes out late."""
    events.server_started(T0 - timedelta(hours=1))
    ch = slack_channel(owner, slack)
    offline_machine("gpu-01")
    events.evaluate(T0 + timedelta(seconds=121))              # the original server: the message is queued, not sent yet
    assert [(d.event, d.status) for d in rows(NotifyDelivery)] == [("fire", "pending")]

    notify_setting(monkeypatch, "off")                        # the copy starts with sending off
    offline_machine("gpu-02")                                 # and a machine of its own goes offline
    events.evaluate(T0 + timedelta(seconds=150))
    assert {a.scope: a.state for a in rows(NotifyAlert)}.keys() == {"machine:1", "machine:2"}
    assert {a.state for a in rows(NotifyAlert)} == {"firing"}
    assert send(T0 + timedelta(seconds=160)) == 0
    [d] = rows(NotifyDelivery)
    assert (d.status, d.error) == ("dropped", notify.OFF_REASON)
    assert slack.seen == []
    [c] = rows(NotifyChannel)
    assert c.last_error is None and c.last_error_at is None   # not the channel's failure

    notify_setting(monkeypatch, None)                         # started again, sending on
    events.evaluate(T0 + timedelta(seconds=200))
    send(T0 + timedelta(seconds=240))
    events.evaluate(T0 + timedelta(seconds=260))
    send(T0 + timedelta(seconds=300))
    assert [e["json"]["text"].split("\n")[0] for e in slack.seen] == ["*[Forgeyard] FIRING: machine gpu-02 is offline*"]
    assert ch["id"] == c.id


def test_fy_noff_006_the_extension_interface_queues_nothing_while_off(monkeypatch, owner, slack):
    """FY-NOFF-006: notify.enqueue (what an enterprise escalation queues with) answers None and queues nothing while
    sending is off; on, it queues."""
    events.server_started(T0 - timedelta(hours=1))
    ch = slack_channel(owner, slack)
    offline_machine()
    events.evaluate(T0 + timedelta(seconds=121))
    db = new_session()
    try:
        alert = db.scalars(select(NotifyAlert)).one()
        before = len(rows(NotifyDelivery))
        notify_setting(monkeypatch, "off")
        assert notify.enqueue(db, alert.id, ch["id"], "repeat") is None
        db.commit()
        assert len(rows(NotifyDelivery)) == before
        notify_setting(monkeypatch, None)
        assert notify.enqueue(db, alert.id, ch["id"], "repeat") is not None
        db.commit()
        assert len(rows(NotifyDelivery)) == before + 1
    finally:
        db.close()


# ------------------------------------------------------------------ restore
def test_fy_noff_007_secrets_restore_says_a_copy_needs_it(owner, tmp_path, caplog):
    """FY-NOFF-007: `secrets restore` ends with a warning that the restored server sends the data's alerts and pings
    unless started with FORGEYARD_NOTIFY=off; a restore that fails writes nothing and says nothing of it."""
    from tests.test_key_backup import PASS, URL, body

    r = owner.post(URL, json=body())
    backup = tmp_path / "backup.fykey"
    backup.write_bytes(r.content)
    pf = tmp_path / "pass.txt"
    caplog.set_level(logging.INFO, logger="forgeyard")

    pf.write_text("not-the-passphrase-at-all\n")
    assert cli.main(["secrets", "restore", str(backup), "--data-dir", str(tmp_path / "a"),
                     "--passphrase-file", str(pf)]) == 2
    assert not any("FORGEYARD_NOTIFY=off" in m for m in caplog.messages)

    pf.write_text(PASS + "\n")
    assert cli.main(["secrets", "restore", str(backup), "--data-dir", str(tmp_path / "b"),
                     "--passphrase-file", str(pf)]) == 0
    warned = [rec for rec in caplog.records if "FORGEYARD_NOTIFY=off" in rec.getMessage()]
    assert len(warned) == 1 and warned[0].levelno == logging.WARNING
    assert "notifications.md#copies-of-a-server" in warned[0].getMessage()
