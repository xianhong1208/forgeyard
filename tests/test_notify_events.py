"""Alerts (1.6.4 PR 2, #191; FY-NTE-*): the event kinds and their decided defaults, the evaluator's states (pending,
firing, resolved), the server-start grace, grouping within 30 s, repeats (errors every 24 h, warnings never),
flapping, mute, quiet hours with a digest, messages in English and Traditional Chinese, the error-rate counters, the
background Setup health run, the failing-channel finding, the kinds and alerts API, and the extension hooks
(notify_defaults, notify_route, notify_hold, notify.enqueue). Every time is an injected clock: no test sleeps."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from forgeyard import extensions
from forgeyard.config import get_settings
from forgeyard.db import (AuditEvent, BudgetAlert, Node, NotifyAlert, NotifyChannel, NotifyDelivery,
                          Workload, WorkloadEvent, as_utc, new_session)
from forgeyard.gateway import outcomes as counters_mod
from forgeyard.notify import events, kinds, outbox, templates
from forgeyard.gateway.outcomes import counters
from tests.conftest import add_user, sign_in
from tests.test_extensions import no_extension, sample  # noqa: F401  (the fixtures)
from tests.notify_helpers import PD_KEY, FakeService, add_channel
from tests.workload_helpers import make_node

PW = "quiet-meadow-4821"
T0 = datetime(2026, 11, 30, 2, 0, tzinfo=timezone.utc)      # 10:00 in Taipei


REAL_ADVISOR = None


@pytest.fixture(autouse=True)
def quiet_loops(monkeypatch):
    """The server's own loops stay asleep (tests call evaluate() and tick()), and Setup health finds nothing unless a
    test says what it finds (a test server has findings of its own: no PUBLIC_URL, loopback addresses)."""
    from forgeyard import advisor

    global REAL_ADVISOR
    REAL_ADVISOR = REAL_ADVISOR or advisor.run
    monkeypatch.setattr(outbox, "TICK_SECONDS", 3600.0)
    monkeypatch.setattr(outbox, "PRUNE_FIRST", 3600.0)
    monkeypatch.setattr(advisor, "run", lambda db, settings, **kw: [])
    yield


@pytest.fixture()
def private_ok(monkeypatch):
    monkeypatch.setenv("PROVIDER_ALLOW_PRIVATE_HOSTS", "true")
    get_settings.cache_clear()


@pytest.fixture()
def slack(private_ok):
    s = FakeService("slack")
    yield s
    s.close()


@pytest.fixture()
def pd(private_ok):
    s = FakeService("pagerduty")
    yield s
    s.close()


def made_before_t0(channel: dict) -> dict:
    """The channel exists since the day before T0 (the tests' clock), whatever today's date."""
    db = new_session()
    try:
        db.get(NotifyChannel, channel["id"]).created_at = T0 - timedelta(days=1)
        db.commit()
    finally:
        db.close()
    return channel


def slack_channel(c, s: FakeService, name: str = "ops", **extra) -> dict:
    from tests.notify_helpers import HOOK_TOKEN

    return made_before_t0(add_channel(c, "slack", name=name, secret={"url": f"{s.base}/services/T000/B000/{HOOK_TOKEN}"},
                                      **extra))


def pd_channel(c, s: FakeService, name: str = "pager") -> dict:
    return made_before_t0(add_channel(c, "pagerduty", name=name, config={"api_url": f"{s.base}/v2/enqueue"},
                                      secret={"routing_key": PD_KEY}))


def started(at: datetime) -> None:
    """The server started at `at` (its grace ends 3 minutes later)."""
    events.server_started(at)


def ev(now: datetime) -> dict:
    return events.evaluate(now)


def send(now: datetime) -> int:
    return asyncio.run(outbox.tick(now))


def texts(s: FakeService) -> list[str]:
    return [e["json"]["text"] for e in s.seen if e.get("json")]


def alerts() -> dict[str, NotifyAlert]:
    db = new_session()
    try:
        out = {a.key: a for a in db.scalars(select(NotifyAlert)).all()}
        for a in out.values():
            db.expunge(a)
        return out
    finally:
        db.close()


def deliveries() -> list[NotifyDelivery]:
    db = new_session()
    try:
        out = list(db.scalars(select(NotifyDelivery).order_by(NotifyDelivery.id)).all())
        for d in out:
            db.expunge(d)
        return out
    finally:
        db.close()


def set_node(node_id: int, **fields) -> None:
    db = new_session()
    try:
        n = db.get(Node, node_id)
        for k, v in fields.items():
            setattr(n, k, v)
        db.commit()
    finally:
        db.close()


def offline(node_id: int, since: datetime) -> None:
    set_node(node_id, status="offline", last_heartbeat_at=since)


def online(node_id: int, at: datetime) -> None:
    set_node(node_id, status="online", last_heartbeat_at=at)


def set_temp(node_id: int, index: int, celsius: int) -> None:
    from forgeyard.db import Accelerator

    db = new_session()
    try:
        a = db.scalar(select(Accelerator).where(Accelerator.node_id == node_id, Accelerator.index == index,
                                                Accelerator.vendor != "cpu"))
        a.temperature = celsius
        db.commit()
    finally:
        db.close()


def audit_actions() -> list[str]:
    db = new_session()
    try:
        return [a.action for a in db.scalars(select(AuditEvent).where(AuditEvent.action.like("notify.%"))).all()]
    finally:
        db.close()


# ------------------------------------------------------------------ the catalog
def test_fy_nte_001_the_decided_defaults():
    """FY-NTE-001: the kinds and their defaults as decided on #191 (2026-11-30): on for machine offline (2 min), GPU
    lost or changed, temperature, GPU memory errors and Xid errors (#191, 1.6.9), failing deployments, cannot place, cache full, budgets at 80/100 %, provider errors,
    the gateway's error rate, Setup health errors and a failing channel; off for outdated agents, slow wakes and
    warnings. Errors repeat every 24 h; budgets never repeat and resolve silently."""
    k = kinds.catalog()
    on = {n for n, x in k.items() if x.on}
    assert on == {"machine.offline", "machine.gpu_lost", "machine.gpus_changed", "gpu.temperature",
                  "gpu.ecc", "gpu.xid", "deployment.failing", "deployment.cannot_place", "cache.full", "budget.80", "budget.100",
                  "provider.errors", "gateway.error_rate", "setup.error", "notify.channel_failing"}
    assert set(k) - on == {"machine.agent_outdated", "deployment.slow_wake", "setup.warning", "batch.expired"}
    assert k["machine.offline"].wait == 120 and k["gpu.temperature"].wait == 300
    assert k["gpu.temperature"].threshold.default == 90
    assert k["machine.offline"].repeat == 24 * 3600
    assert k["budget.80"].repeat is None and k["budget.100"].repeat is None
    assert not k["budget.80"].resolve and not k["budget.100"].resolve
    assert events.GROUP_WAIT == timedelta(seconds=30) and events.GRACE == timedelta(minutes=3)
    assert (events.FLAP_CHANGES, events.FLAP_WINDOW, events.FLAP_STABLE) == (4, timedelta(hours=1),
                                                                            timedelta(minutes=15))
    assert events.MUTE_HOURS == (1, 8, 24) and events.TICK_SECONDS == 3600.0  # (conftest; 15 s in the server)


def test_fy_nte_002_templates_in_both_languages():
    """FY-NTE-002: every built-in kind has the same template keys in English and Traditional Chinese, each renders a
    title and a resolved title in both with its sample facts and nothing left unfilled, and the Chinese uses Taiwan
    words (none of the mainland terms of the console's glossary)."""
    mainland = ("默認", "信息", "視頻", "網絡", "服務器", "數據", "內存", "軟件", "用戶", "支持", "運行", "配置", "登錄",
                "創建", "緩存", "加載", "日誌", "線程", "端口", "實時", "文本", "顯卡", "兼容", "並發", "批量", "隊列",
                "質量", "您")
    from types import SimpleNamespace

    for name in kinds.catalog():
        assert name in templates.TEMPLATES, name
        en, zh = templates.TEMPLATES[name]["en"], templates.TEMPLATES[name]["zh-TW"]
        assert set(en) == set(zh), name
        assert name in templates.LABELS["en"] and name in templates.LABELS["zh-TW"]
        for lang in ("en", "zh-TW"):
            for state in ("firing", "resolved"):
                a = SimpleNamespace(id=1, kind=name, scope="x", severity="warning", state=state,
                                    facts={**templates.sample_facts(name), "_": {"sent": "fire"}}, since_at=T0,
                                    fired_at=T0, resolved_at=T0 + timedelta(minutes=14))
                title, text = templates.lines(a, "resolve" if state == "resolved" else "fire", lang,
                                              T0 + timedelta(minutes=3))
                assert title and "{" not in title + text and "?" not in title, (name, lang, title, text)
                if lang == "zh-TW":
                    assert not any(w in title + text for w in mainland), (name, title, text)
    for lang in ("en", "zh-TW"):
        for table in (templates.PREFIX, templates.DIGEST, templates.GROUP, templates.FLAPPING, templates.REPEAT):
            assert lang in table


# ------------------------------------------------------------------ nothing without a channel
def test_fy_nte_003_alerts_are_worked_out_without_a_channel(owner, slack):
    """FY-NTE-003 (1.8.2, #479: was "nothing is worked out without a channel"): with no channel (or only one turned
    off) alerts are still worked out, so the console shows them live: an offline machine is pending, then fires;
    Setup health runs; the gateway's counters count. Nothing is queued. A channel added later hears of the alert
    that is still firing."""
    started(T0 - timedelta(hours=1))
    add_channel(owner, "slack", name="off", enabled=False, secret={"url": "https://hooks.slack.com/services/a/b/c"})
    node = make_node("gpu-01")
    offline(node, T0)
    assert ev(T0 + timedelta(seconds=30))["channels"] == 0
    assert alerts()["machine.offline@machine:%d" % node].state == "pending"
    assert events.findings.at is not None
    assert ev(T0 + timedelta(seconds=121)) == {"channels": 0, "fired": 1, "resolved": 0}
    assert alerts()["machine.offline@machine:%d" % node].state == "firing"
    assert deliveries() == []
    counters.note("local", 500)
    assert counters.window() == {"local": (1, 1)}
    slack_channel(owner, slack)
    ev(T0 + timedelta(seconds=150))
    assert [d.event for d in deliveries()] == ["fire"]


# ------------------------------------------------------------------ machine offline, grace, resolve, restart
def test_fy_nte_004_machine_offline_fires_resolves_and_survives_a_restart(owner, slack):
    """FY-NTE-004: a machine offline is pending for 2 minutes, then fires (one message after the 30 s grouping wait),
    resolves when it is back with how long it was away, and a server restart neither sends it again nor loses it."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    node = make_node("gpu-01")
    offline(node, T0)
    ev(T0 + timedelta(seconds=30))
    assert alerts()["machine.offline@machine:%d" % node].state == "pending"
    ev(T0 + timedelta(seconds=119))
    assert alerts()["machine.offline@machine:%d" % node].state == "pending"
    ev(T0 + timedelta(seconds=121))
    a = alerts()["machine.offline@machine:%d" % node]
    assert a.state == "firing" and a.severity == "warning"    # no replicas there
    assert send(T0 + timedelta(seconds=140)) == 0              # the grouping wait
    assert send(T0 + timedelta(seconds=152)) == 1
    assert texts(slack)[-1].startswith("*[Forgeyard] FIRING: machine gpu-01 is offline*\nNo heartbeat for 2 min.")
    # A restart: the state is in the table; nothing is sent again.
    started(T0 + timedelta(minutes=5))
    ev(T0 + timedelta(minutes=6))
    assert len([d for d in deliveries() if d.event == "fire"]) == 1
    online(node, T0 + timedelta(minutes=16))
    ev(T0 + timedelta(minutes=16))
    a = alerts()["machine.offline@machine:%d" % node]
    assert a.state == "resolved"
    send(T0 + timedelta(minutes=17))
    assert "*[Forgeyard] RESOLVED: machine gpu-01 is back online*\nIt was offline for 16 min." in texts(slack)[-1]


def test_fy_nte_005_server_start_grace(owner, slack):
    """FY-NTE-005: right after a server start every machine is offline until its agent reconnects: no machine's wait
    counts from before start + 3 minutes, so one that comes back in time sends nothing, and one that never does
    fires 5 minutes after the start."""
    start = T0
    started(start)
    slack_channel(owner, slack)
    back, gone = make_node("back-soon"), make_node("gone")
    for n in (back, gone):
        offline(n, start - timedelta(hours=2))      # its last heartbeat: before the server stopped
    ev(start + timedelta(minutes=1))
    assert {a.state for a in alerts().values()} == {"pending"}
    online(back, start + timedelta(minutes=1, seconds=30))
    ev(start + timedelta(minutes=4, seconds=59))
    assert alerts()[f"machine.offline@machine:{gone}"].state == "pending"
    assert f"machine.offline@machine:{back}" not in alerts()
    ev(start + timedelta(minutes=5, seconds=1))
    assert alerts()[f"machine.offline@machine:{gone}"].state == "firing"
    send(start + timedelta(minutes=6))
    assert len(texts(slack)) == 1 and "gone" in texts(slack)[0]


def test_fy_nte_006_grouping_within_30_seconds(owner, slack, pd):
    """FY-NTE-006: three machines that go offline together are one message on a chat channel ("FIRING (3)"), but
    three PagerDuty events (one incident per alert, each with its own dedup key); an alert of another kind at the
    same time is a message of its own."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    pd_channel(owner, pd)
    owner.patch("/api/notify/kinds/budget.80", json={"channels": [1]})     # the budget goes to Slack only
    ids = [make_node(n) for n in ("a-01", "a-02", "a-03")]
    for n in ids:
        offline(n, T0)
    db = new_session()
    try:
        db.add(BudgetAlert(scope="person", scope_id=1, month="2026-11", threshold=80, spent_micros=40_000_000,
                           budget_micros=50_000_000, at=T0 + timedelta(minutes=2)))
        db.commit()
    finally:
        db.close()
    ev(T0 + timedelta(minutes=2, seconds=5))
    assert send(T0 + timedelta(minutes=2, seconds=6)) == 3     # PagerDuty at once, each alone
    assert send(T0 + timedelta(minutes=2, seconds=36)) == 2    # Slack: one message for the three, one for the budget
    assert len(slack.seen) == 2
    text = next(t for t in texts(slack) if "Machine offline" in t)
    assert text.startswith("*[Forgeyard] FIRING (3): Machine offline*")
    assert all(f"- machine {n} is offline" in text for n in ("a-01", "a-02", "a-03"))
    keys = {e["json"]["dedup_key"] for e in pd.seen}
    assert len(pd.seen) == 3 and len(keys) == 3
    assert {r.status for r in deliveries()} == {"sent"}


def test_fy_nte_007_errors_repeat_every_24_hours_warnings_never(owner, slack, monkeypatch):
    """FY-NTE-007: a firing error (a machine offline with replicas) is sent again 24 hours after it was last sent; a
    warning (one without) never is."""
    from forgeyard.workloads import placement

    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    err, warn = make_node("busy"), make_node("idle")
    held = {err}
    real = placement.holding

    def holding(db, node_id):
        if node_id in held:
            return [type("R", (), {"workload": type("W", (), {"name": "chat-small"})()})()]
        return real(db, node_id)

    monkeypatch.setattr(placement, "holding", holding)
    offline(err, T0)
    ev(T0 + timedelta(minutes=3))
    offline(warn, T0 + timedelta(minutes=3))
    ev(T0 + timedelta(minutes=6))
    a = alerts()
    assert a[f"machine.offline@machine:{err}"].severity == "error"
    assert a[f"machine.offline@machine:{warn}"].severity == "warning"
    send(T0 + timedelta(minutes=4))
    assert "Replicas of chat-small are placed there." in texts(slack)[0]
    ev(T0 + timedelta(hours=24, minutes=2))
    assert not [d for d in deliveries() if d.event == "repeat"]
    ev(T0 + timedelta(hours=24, minutes=3, seconds=1))
    rep = [d for d in deliveries() if d.event == "repeat"]
    assert len(rep) == 1 and rep[0].alert_id == a[f"machine.offline@machine:{err}"].id
    send(T0 + timedelta(hours=24, minutes=4))
    assert texts(slack)[-1].startswith("*[Forgeyard] STILL FIRING: machine busy is offline*")
    assert "Still firing after 1 d." in texts(slack)[-1]
    ev(T0 + timedelta(hours=72))
    assert len([d for d in deliveries() if d.event == "repeat" and d.alert_id == a[f"machine.offline@machine:{warn}"].id]) == 0


def test_fy_nte_008_flapping_is_held_until_stable(owner, slack):
    """FY-NTE-008: an alert that fired and resolved 4 times in an hour sends one FLAPPING message, then nothing while
    it keeps changing, and where it stands once it has stayed the same for 15 minutes."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    node = make_node("flappy")
    t = T0
    for _ in range(2):
        offline(node, t)
        ev(t + timedelta(minutes=2, seconds=1))                 # fires
        online(node, t + timedelta(minutes=3))
        ev(t + timedelta(minutes=3))                            # resolves
        t += timedelta(minutes=4)
    events_sent = [d.event for d in deliveries()]
    assert events_sent.count("flapping") == 1 and events_sent[:3] == ["fire", "resolve", "fire"]
    assert alerts()[f"machine.offline@machine:{node}"].flaps == 4
    offline(node, t)
    ev(t + timedelta(minutes=2, seconds=1))                     # fires again: still flapping, nothing sent
    assert [d.event for d in deliveries()].count("fire") == 2
    ev(t + timedelta(minutes=10))
    assert len(deliveries()) == 4
    ev(t + timedelta(minutes=17, seconds=2))                    # stable (firing) for 15 minutes: sent where it stands
    assert [d.event for d in deliveries()][-1] == "fire" and len(deliveries()) == 5
    send(t + timedelta(minutes=18))
    assert any(x.startswith("*[Forgeyard] FLAPPING: machine flappy is offline*") for x in texts(slack))
    assert "changed state 4 times in the last hour" in "\n".join(texts(slack))


def test_fy_nte_009_mute(owner, slack):
    """FY-NTE-009: muting an alert (1, 8 or 24 h; admins only; audited) sends nothing about it while muted; a resolved
    message still goes for a fire the channels heard; one never heard of and still firing when the mute ends is sent
    then."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    a_node, b_node = make_node("m-a"), make_node("m-b")
    offline(a_node, T0)
    ev(T0 + timedelta(minutes=1))
    pending = alerts()[f"machine.offline@machine:{a_node}"]
    add_user(owner, "ops", role="operator", password=PW)
    op = sign_in(owner, "ops", PW)
    assert op.post(f"/api/notify/alerts/{pending.id}/mute", json={"hours": 1}).status_code == 403
    r = owner.post(f"/api/notify/alerts/{pending.id}/mute", json={"hours": 2})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_hours"
    assert owner.post("/api/notify/alerts/999/mute", json={"hours": 1}).status_code == 404
    db = new_session()
    try:
        a = db.get(NotifyAlert, pending.id)
        events.mute(db, a, 1, T0 + timedelta(minutes=1))        # as the API does, at the injected time
        db.commit()
    finally:
        db.close()
    r = owner.post(f"/api/notify/alerts/{pending.id}/mute", json={"hours": 8})
    assert r.status_code == 200 and "notify.alert_muted" in audit_actions()
    db = new_session()
    try:
        db.get(NotifyAlert, pending.id).muted_until = T0 + timedelta(hours=1, minutes=1)
        db.commit()
    finally:
        db.close()
    ev(T0 + timedelta(minutes=3))
    assert alerts()[f"machine.offline@machine:{a_node}"].state == "firing" and deliveries() == []
    ev(T0 + timedelta(hours=1, minutes=2))                     # the mute is over, still firing: sent now
    assert [d.event for d in deliveries()] == ["fire"]
    # b: heard firing, then muted, then resolved: the resolve still goes.
    offline(b_node, T0 + timedelta(hours=2))
    ev(T0 + timedelta(hours=2, minutes=3))
    b = alerts()[f"machine.offline@machine:{b_node}"]
    owner.post(f"/api/notify/alerts/{b.id}/mute", json={"hours": 24})
    online(b_node, T0 + timedelta(hours=2, minutes=5))
    ev(T0 + timedelta(hours=2, minutes=5))
    assert [d.event for d in deliveries() if d.alert_id == b.id] == ["fire", "resolve"]


def test_fy_nte_010_quiet_hours_hold_warnings_for_a_digest(owner, slack):
    """FY-NTE-010: in a channel's daily quiet window (its own time zone) a warning waits for the window's end and goes
    in one summary with where each alert stands then; an error goes at once."""
    started(T0 - timedelta(hours=1))
    # 10:00 Taipei is T0; quiet 09:00-11:00 there.
    slack_channel(owner, slack, quiet={"start": "09:00", "end": "11:00", "tz": "Asia/Taipei"})
    w1, w2 = make_node("w-01"), make_node("w-02")
    offline(w1, T0)
    offline(w2, T0 + timedelta(minutes=5))
    ev(T0 + timedelta(minutes=2, seconds=1))
    ev(T0 + timedelta(minutes=7, seconds=1))
    online(w1, T0 + timedelta(minutes=20))
    ev(T0 + timedelta(minutes=20))                             # w1 resolved during the quiet hours
    rows = deliveries()
    assert {r.event for r in rows} == {"digest"}
    assert {as_utc(r.next_at) for r in rows} == {T0 + timedelta(hours=1)}
    assert send(T0 + timedelta(minutes=59)) == 0
    assert send(T0 + timedelta(hours=1)) == 1
    text = texts(slack)[0]
    assert text.startswith("*[Forgeyard] Quiet hours summary: 2 alerts*")
    assert "- resolved: machine w-01 is back online" in text and "- still firing: machine w-02 is offline" in text
    # An error goes at once, quiet or not.
    db = new_session()
    try:
        db.add(BudgetAlert(scope="person", scope_id=1, month="2026-12", threshold=100, spent_micros=50_200_000,
                           budget_micros=50_000_000, at=T0 + timedelta(hours=24)))
        db.commit()
    finally:
        db.close()
    assert events.quiet_end({"start": "09:00", "end": "11:00", "tz": "Asia/Taipei"}, T0 + timedelta(hours=24))
    ev(T0 + timedelta(hours=24))       # 10:00 Taipei the next day: in the quiet window again
    assert [d.event for d in deliveries()][-1] == "fire"


def test_fy_nte_011_a_channel_in_traditional_chinese(owner, slack):
    """FY-NTE-011: a channel set to Traditional Chinese gets its messages in it, budgets included."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack, language="zh-TW")
    node = make_node("gpu-01")
    offline(node, T0)
    db = new_session()
    try:
        db.add(BudgetAlert(scope="team", scope_id=99, month=T0.strftime("%Y-%m"), threshold=80, spent_micros=41_000_000,
                           budget_micros=50_000_000, at=T0))
        db.commit()
    finally:
        db.close()
    ev(T0 + timedelta(minutes=2, seconds=1))
    send(T0 + timedelta(minutes=3))
    joined = "\n".join(texts(slack))
    assert "*[Forgeyard] 警示：機器 gpu-01 已離線*\n已經 3 分鐘沒有收到它的心跳。" in joined
    assert "[Forgeyard] 警示：團隊 #99 已用掉 2026-11 預算的 82%" in joined
    assert "已花費 US$41.00，預算為 US$50.00。" in joined


# ------------------------------------------------------------------ the other sources
def test_fy_nte_012_budgets_fire_once_and_end_with_the_month(owner, slack):
    """FY-NTE-012: a budget crossing 80 % (a budget_alerts row this month) fires budget.80 with its numbers; nothing
    repeats; when the month ends it resolves with no message. A crossing from before the first channel was added, or
    of a key since revoked, is not announced."""
    from forgeyard.db import ApiKey

    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    for name in ("ci-bot", "old-bot"):
        assert owner.post("/api/keys", json={"name": name}).status_code == 201
    db = new_session()
    try:
        key_id = db.scalar(select(ApiKey.id).where(ApiKey.name == "ci-bot"))
        old_id = db.scalar(select(ApiKey.id).where(ApiKey.name == "old-bot"))
        db.add(BudgetAlert(scope="key", scope_id=key_id, month="2026-11", threshold=80,
                           spent_micros=41_000_000, budget_micros=50_000_000, at=T0))
        db.add(BudgetAlert(scope="key", scope_id=key_id, month="2026-11", threshold=100,       # before the channel
                           spent_micros=50_000_000, budget_micros=50_000_000, at=T0 - timedelta(days=2)))
        db.add(BudgetAlert(scope="key", scope_id=old_id, month="2026-11", threshold=80,
                           spent_micros=41_000_000, budget_micros=50_000_000, at=T0))
        db.get(ApiKey, old_id).revoked_at = T0
        db.commit()
    finally:
        db.close()
    ev(T0)
    assert set(alerts()) == {f"budget.80@key:{key_id}"}
    send(T0 + timedelta(seconds=31))
    assert texts(slack)[0].startswith("*[Forgeyard] FIRING: the key ci-bot used 82% of its budget for 2026-11*\n"
                                      "US$41.00 spent of US$50.00.")
    ev(T0 + timedelta(days=2))
    ev(datetime(2026, 12, 1, 0, 1, tzinfo=timezone.utc))
    assert alerts()[f"budget.80@key:{key_id}"].state == "resolved"
    send(datetime(2026, 12, 1, 0, 2, tzinfo=timezone.utc))
    assert len(slack.seen) == 1


def test_fy_nte_013_gpu_temperature_with_a_gap(owner, slack):
    """FY-NTE-013: a GPU at 90 °C or more for 5 minutes fires; between 85 and 90 it neither fires (a pending alert
    ends) nor resolves (a firing one stays); below 85 for 5 minutes it resolves. The threshold can be changed."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    node = make_node("hot")
    key = f"gpu.temperature@gpu:{node}:2"
    set_temp(node, 2, 91)
    for m in (0, 1, 2, 3, 4):
        online(node, T0 + timedelta(minutes=m))
        ev(T0 + timedelta(minutes=m))
    assert alerts()[key].state == "pending"
    online(node, T0 + timedelta(minutes=5, seconds=1))
    ev(T0 + timedelta(minutes=5, seconds=1))
    assert alerts()[key].state == "firing"
    set_temp(node, 2, 87)
    for m in (20, 26):                       # between 85 and 90 for 6 minutes: still firing
        online(node, T0 + timedelta(minutes=m))
        ev(T0 + timedelta(minutes=m))
    assert alerts()[key].state == "firing"
    set_temp(node, 2, 80)
    online(node, T0 + timedelta(minutes=27))
    ev(T0 + timedelta(minutes=27))
    online(node, T0 + timedelta(minutes=32))
    ev(T0 + timedelta(minutes=32))
    assert alerts()[key].state == "resolved"
    send(T0 + timedelta(minutes=33))
    assert "GPU #2 on hot is at 91 °C" in texts(slack)[0] and "below 85 °C again" in texts(slack)[-1]
    r = owner.patch("/api/notify/kinds/gpu.temperature", json={"threshold": 200})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_threshold"
    r = owner.patch("/api/notify/kinds/gpu.temperature", json={"threshold": 80})
    assert r.status_code == 200
    online(node, T0 + timedelta(minutes=34))
    ev(T0 + timedelta(minutes=34))
    assert alerts()[key].state == "pending"


def _deployment(owner) -> tuple[int, str]:
    from tests.test_deploy_edit import CPU_BODY
    from tests.test_scheduler import deploy, seed_catalog

    from tests.test_scheduler import MODELS

    seed_catalog()
    make_node("cpu-box", features=MODELS)
    d = deploy(owner, "chat-small", **CPU_BODY)
    return d["deployment"]["id"], d["deployment"]["workload"]["name"] if "workload" in d["deployment"] else "chat-small"


def _replica(name: str, **fields) -> None:
    db = new_session()
    try:
        w = db.scalar(select(Workload).where(Workload.name == name))
        for r in w.replicas:
            for k, v in fields.items():
                setattr(r, k, v)
        db.commit()
    finally:
        db.close()


def _event(name: str, kind: str, message: str, at: datetime) -> None:
    db = new_session()
    try:
        w = db.scalar(select(Workload).where(Workload.name == name))
        db.add(WorkloadEvent(workload_id=w.id, kind=kind, message=message, at=at, replica=0))
        db.commit()
    finally:
        db.close()


def test_fy_nte_014_a_deployment_that_keeps_failing(owner, slack):
    """FY-NTE-014: a replica in back-off with 3 restarts in 15 minutes fires deployment.failing (an error, with the
    last reason); while its replicas are not all healthy it does not resolve; healthy for 5 minutes, it does."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    dep_id, wname = _deployment(owner)
    _replica(wname, state="backoff", reason="exited with code 1")
    for i in range(2):
        _event(wname, "state", f"Replica 0 on cpu-box: backoff — exited with code 1 ({i})", T0 - timedelta(minutes=5))
    ev(T0)
    assert f"deployment.failing@deployment:{dep_id}" not in alerts()
    _event(wname, "state", "Replica 0 on cpu-box: backoff — exited with code 1", T0)
    ev(T0 + timedelta(seconds=15))
    a = alerts()[f"deployment.failing@deployment:{dep_id}"]
    assert a.state == "firing" and a.severity == "error"
    _replica(wname, state="starting", reason=None)
    ev(T0 + timedelta(minutes=30))
    assert alerts()[f"deployment.failing@deployment:{dep_id}"].state == "firing"
    _replica(wname, state="healthy")
    ev(T0 + timedelta(minutes=31))
    ev(T0 + timedelta(minutes=36, seconds=1))
    assert alerts()[f"deployment.failing@deployment:{dep_id}"].state == "resolved"
    send(T0 + timedelta(minutes=37))
    joined = "\n".join(texts(slack))
    assert "deployment chat-small keeps failing" in joined and "3 restarts in the last 15 minutes." in joined
    assert "Last reason: exited with code 1" in joined and "deployment chat-small is running again" in joined


def test_fy_nte_015_error_rates_from_the_gateway_counters(owner, slack, monkeypatch):
    """FY-NTE-015: /v1 answers counted in memory while a channel is on: 50 or more in 5 minutes with 10 % or more
    5xx fires gateway.error_rate; a provider's 20 with 20 % fires provider.errors; fewer requests never do; under the
    clear rate for 10 minutes they resolve."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    ev(T0)
    assert counters.active
    clock = [1000.0]
    monkeypatch.setattr(counters_mod.time, "monotonic", lambda: clock[0])
    for i in range(45):
        counters.note("local", 503 if i < 10 else 200)
    ev(T0 + timedelta(seconds=15))
    assert "gateway.error_rate@server" not in alerts()           # 45 < 50
    for i in range(10):
        counters.note("local", 200)
    ev(T0 + timedelta(seconds=30))
    a = alerts()["gateway.error_rate@server"]
    assert a.state == "firing" and a.facts["percent"] == 18 and a.facts["total"] == 55
    clock[0] += 400                                              # the window moved on: no request is an error
    ev(T0 + timedelta(minutes=1))
    ev(T0 + timedelta(minutes=11, seconds=1))
    assert alerts()["gateway.error_rate@server"].state == "resolved"
    send(T0 + timedelta(minutes=12))
    assert "18% of /v1 requests failed" in texts(slack)[0] and "/v1 errors are back to normal" in texts(slack)[-1]


def test_fy_nte_016_setup_health_findings_in_the_background(owner, slack, monkeypatch):
    """FY-NTE-016: Setup health runs in the background while a channel is on, at most every ADVISOR_SECONDS; an error
    finding no kind covers is setup.error (one alert per finding); a warning is setup.warning, off by default; a
    finding a kind covers (a full model cache) is that kind, not also setup.*."""
    from forgeyard import advisor

    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    node = make_node("disk")
    runs = []
    F = advisor.Finding

    def fake_run(db, settings, *, now=None, **kw):
        runs.append(now)
        return [F("provider-no-key", "error", "OpenAI has no API key", "Add one.", "/cloud", scope="provider:1"),
                F("public-url-unset", "warning", "PUBLIC_URL is not set", "Set it.", "/start"),
                F("machine-offline-with-replicas", "warning", "disk is offline with replicas", "…", "/machines",
                  scope=f"machine:{node}"),
                F("model-cache-full", "warning", "The model cache on disk is nearly full", "…", "/machines",
                  scope=f"machine:{node}")]

    monkeypatch.setattr(advisor, "run", fake_run)
    set_node(node, model_cache={"free_bytes": 5 * 1024**3, "total_bytes": 100 * 1024**3})
    ev(T0)
    ev(T0 + timedelta(seconds=events.ADVISOR_SECONDS - 1))
    assert len(runs) == 1
    ev(T0 + timedelta(seconds=events.ADVISOR_SECONDS))
    assert len(runs) == 2
    keys = set(alerts())
    assert keys == {"setup.error@provider-no-key@provider:1", f"cache.full@machine:{node}"}
    send(T0 + timedelta(seconds=events.ADVISOR_SECONDS + 31))
    joined = "\n".join(texts(slack))
    assert "OpenAI has no API key" in joined and "5.0 GiB of 100.0 GiB free" in joined
    # Setup health warnings on: a warning no kind covers is one; one machine.offline covers is not.
    owner.patch("/api/notify/kinds/setup.warning", json={"on": True})
    ev(T0 + timedelta(seconds=2 * events.ADVISOR_SECONDS))
    assert set(alerts()) - keys == {"setup.warning@public-url-unset@server"}


def test_fy_nte_017_a_failing_channel(owner, slack, pd):
    """FY-NTE-017: a channel whose alert messages have failed for an hour is a Setup health warning (with a link to
    Notifications) and a notify.channel_failing alert sent to the other channels only; it resolves when a message
    goes through."""
    from forgeyard import advisor

    started(T0 - timedelta(hours=1))
    s = slack_channel(owner, slack)
    pd_channel(owner, pd)
    node = make_node("x-01")
    offline(node, T0)
    ev(T0 + timedelta(minutes=2, seconds=1))
    slack.script = [(500, "boom", {})] * 20
    send(T0 + timedelta(minutes=3))
    assert [d.status for d in deliveries() if d.channel_id == s["id"]] == ["failed"]
    ev(T0 + timedelta(minutes=50))
    assert "notify.channel_failing@channel:%d" % s["id"] not in alerts()
    db = new_session()
    try:
        ctx = advisor.Context(db, get_settings(), now=T0 + timedelta(hours=1, minutes=3))
        found = list(advisor.notify_channel_failing(ctx))
    finally:
        db.close()
    assert len(found) == 1 and found[0].fix_url == "/notifications" and found[0].scope == f"channel:{s['id']}"
    ev(T0 + timedelta(hours=1, minutes=3))
    a = alerts()["notify.channel_failing@channel:%d" % s["id"]]
    assert a.state == "firing"
    to = {d.channel_id for d in deliveries() if d.alert_id == a.id}
    assert s["id"] not in to and len(to) == 1
    slack.script = []
    assert owner.post(f"/api/notify/channels/{s['id']}/test").json()["ok"] is True   # a test that goes through
    ev(T0 + timedelta(hours=2, minutes=1))
    assert alerts()["notify.channel_failing@channel:%d" % s["id"]].state == "resolved"


# ------------------------------------------------------------------ the API
def test_fy_nte_018_the_kinds_api(owner, slack):
    """FY-NTE-018: admins see every kind with its setting and channels; changing on/off, the threshold or the
    channels is audited; a kind turned off ends its alerts silently; operators get 403; unknown kinds 404."""
    started(T0 - timedelta(hours=1))
    a = slack_channel(owner, slack)
    b = slack_channel(owner, slack, name="second", kinds=["budget.80"])
    r = owner.get("/api/notify/kinds")
    assert r.status_code == 200
    by = {k["kind"]: k for k in r.json()["kinds"]}
    assert by["machine.offline"]["channels"] == [a["id"]] and by["budget.80"]["channels"] == sorted([a["id"], b["id"]])
    assert by["gpu.temperature"]["threshold"] == 90 and by["setup.warning"]["on"] is False
    add_user(owner, "ops", role="operator", password=PW)
    op = sign_in(owner, "ops", PW)
    assert op.get("/api/notify/kinds").status_code == 403
    assert op.patch("/api/notify/kinds/machine.offline", json={"on": False}).status_code == 403
    assert owner.patch("/api/notify/kinds/nope", json={"on": False}).status_code == 404
    r = owner.patch("/api/notify/kinds/machine.offline", json={"channels": [b["id"]]})
    by = {k["kind"]: k for k in r.json()["kinds"]}
    assert by["machine.offline"]["channels"] == [b["id"]]
    assert by["budget.80"]["channels"] == sorted([a["id"], b["id"]])
    r = owner.patch("/api/notify/kinds/machine.offline", json={"channels": [123]})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_channel"
    node = make_node("gone")
    offline(node, T0)
    ev(T0 + timedelta(minutes=3))
    assert alerts()[f"machine.offline@machine:{node}"].state == "firing"
    owner.patch("/api/notify/kinds/machine.offline", json={"on": False})
    n = len(deliveries())
    ev(T0 + timedelta(minutes=4))
    assert alerts()[f"machine.offline@machine:{node}"].state == "resolved" and len(deliveries()) == n
    assert audit_actions().count("notify.kinds_changed") == 2
    r = owner.get("/api/notify/alerts?state=all")
    assert r.status_code == 200 and r.json()["alerts"][0]["kind"] == "machine.offline"
    assert "_" not in r.json()["alerts"][0]["facts"]
    assert owner.get("/api/notify/alerts?state=x").status_code == 422


def test_fy_nte_019_a_channels_kinds_and_quiet_window_are_checked(owner):
    """FY-NTE-019: a channel's kinds must exist; its quiet window needs HH:MM start and end that differ and a real
    time zone; both are kept and shown."""
    hook = {"url": "https://hooks.slack.com/services/a/b/c"}
    bad = [({"kinds": ["machine.nope"]}, "bad_kind"), ({"quiet": {"start": "25:00", "end": "07:00"}}, "bad_quiet"),
           ({"quiet": {"start": "22:00", "end": "22:00"}}, "bad_quiet"),
           ({"quiet": {"start": "22:00", "end": "07:00", "tz": "Mars/Base"}}, "bad_quiet")]
    for extra, code in bad:
        r = owner.post("/api/notify/channels", json={"name": "x", "kind": "slack", "secret": hook, **extra})
        assert r.status_code == 422 and r.json()["detail"]["code"] == code, extra
    c = add_channel(owner, "slack", name="q", secret=hook, kinds=["budget.80", "budget.80"],
                    quiet={"start": "22:00", "end": "07:00", "tz": "Asia/Taipei"})
    assert c["kinds"] == ["budget.80"] and c["quiet"] == {"start": "22:00", "end": "07:00", "tz": "Asia/Taipei"}
    r = owner.patch(f"/api/notify/channels/{c['id']}", json={"quiet": None, "kinds": None})
    assert r.json()["channel"]["quiet"] is None and r.json()["channel"]["kinds"] is None


def test_fy_nte_020_quiet_window_edges():
    """FY-NTE-020: a quiet window over midnight holds from its start to its end the next morning; outside it nothing is
    held; the end is given in UTC."""
    q = {"start": "22:00", "end": "07:00", "tz": "Asia/Taipei"}
    taipei_23 = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)
    assert events.quiet_end(q, taipei_23) == datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc)
    assert events.quiet_end(q, datetime(2026, 11, 30, 22, 59, tzinfo=timezone.utc)) == \
        datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc)
    assert events.quiet_end(q, datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc)) is None     # 07:00 Taipei
    assert events.quiet_end(q, datetime(2026, 11, 30, 13, 59, tzinfo=timezone.utc)) is None    # 21:59
    assert events.quiet_end({"start": "09:00", "end": "11:00", "tz": "UTC"}, T0) is None
    assert events.quiet_end(None, T0) is None


def test_fy_nte_021_the_webhook_gets_one_event_per_alert(owner, private_ok):
    """FY-NTE-021: the signed webhook gets one JSON event per alert, firing and resolved, with its kind, scope and
    facts (never the evaluator's own bookkeeping)."""
    from tests.test_notify_channels import SIGNING_SECRET

    s = FakeService("webhook")
    try:
        started(T0 - timedelta(hours=1))
        add_channel(owner, "webhook", name="hook", config={"url": f"{s.base}/hooks/fy"},
                    secret={"signing_secret": SIGNING_SECRET})
        node = make_node("w-01")
        offline(node, T0)
        ev(T0 + timedelta(minutes=2, seconds=1))
        send(T0 + timedelta(minutes=2, seconds=2))
        online(node, T0 + timedelta(minutes=5))
        ev(T0 + timedelta(minutes=5))
        send(T0 + timedelta(minutes=5, seconds=1))
        fire, resolve = (e["json"] for e in s.seen)
        assert (fire["kind"], fire["state"], fire["scope"]) == ("machine.offline", "firing", f"machine:{node}")
        assert resolve["state"] == "resolved" and fire["facts"]["machine"] == "w-01" and "_" not in fire["facts"]
    finally:
        s.close()


# ------------------------------------------------------------------ extensions
def test_fy_nte_022_extension_hooks(sample, owner, slack, monkeypatch):  # noqa: F811
    """FY-NTE-022: the sample extension, loaded from its entry point: notify_defaults makes its finding a kind of its
    own with its templates (in both languages); notify_route sends an alert to the channel it names; notify_hold holds
    every message until the hold ends, when a still-firing alert is sent; notify.enqueue queues a message (an
    escalation); a hook that raises is ignored (the alert goes to its kind's channels, unheld)."""
    from forgeyard import advisor, notify

    started(T0 - timedelta(hours=1))
    first = slack_channel(owner, slack)
    second = slack_channel(owner, slack, name="escalation", language="zh-TW")
    assert kinds.catalog()["sample-licence"].repeat is None       # a warning's repeat_hours is dropped (FY-NTE-028)
    monkeypatch.setattr(advisor, "run", REAL_ADVISOR)
    sample.LICENCE_ENDS["date"] = "2026-12-20"
    sample.ROUTE_TO["channel"] = "escalation"
    sample.HOLD_UNTIL["until"] = T0 + timedelta(minutes=10)
    ev(T0)
    a = alerts()["sample-licence@sample-licence@server"]
    assert a.state == "firing" and deliveries() == []              # held
    assert owner.get("/api/notify/alerts").json()["alerts"][0]["held"] == "sample maintenance window"
    ev(T0 + timedelta(minutes=11))
    rows = deliveries()
    assert [r.channel_id for r in rows] == [second["id"]]          # routed
    send(T0 + timedelta(minutes=12))
    assert texts(slack)[0].startswith("*[Forgeyard] 警示：範例授權將於 2026-12-20 到期*\n請續約。")
    db = new_session()
    try:
        row = notify.enqueue(db, a.id, first["id"], "repeat")
        db.commit()
        assert row is not None and row.event == "repeat"
        with pytest.raises(ValueError):
            notify.enqueue(db, a.id, first["id"], "explode")
        assert notify.enqueue(db, 9999, first["id"], "fire") is None
    finally:
        db.close()
    sample.RAISE.update({"notify_route", "notify_hold"})
    node = make_node("n-01")
    offline(node, T0)
    ev(T0 + timedelta(minutes=13))
    fired = alerts()[f"machine.offline@machine:{node}"]
    assert {d.channel_id for d in deliveries() if d.alert_id == fired.id} == {first["id"], second["id"]}


def test_fy_nte_023_without_an_extension_nothing_changes(no_extension, owner, slack):  # noqa: F811
    """FY-NTE-023: with no extension the route hook answers the channels it was given and nothing is held; an
    extension finding without notify_defaults follows setup.error / setup.warning."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    db = new_session()
    try:
        chans = list(db.scalars(select(NotifyChannel)).all())
        assert extensions.registry.notify_channels(db, None, chans) == chans
        assert extensions.registry.notify_held(db, None, T0) is None
    finally:
        db.close()
    assert set(kinds.catalog()) == {k.name for k in kinds.BUILT_IN}


def test_fy_nte_024_the_alerts_list(owner, slack):
    """FY-NTE-024: GET /api/notify/alerts lists open alerts (firing first, errors first), with when the evaluator
    last ran and how long Setup health took; muted and flapping are shown."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    node = make_node("one")
    offline(node, T0)
    ev(T0 + timedelta(minutes=3))
    r = owner.get("/api/notify/alerts").json()
    assert [a["kind"] for a in r["alerts"]] == ["machine.offline"]
    assert r["alerts"][0]["facts"]["machine"] == "one" and r["alerts"][0]["muted_until"] is None
    assert r["channels_on"] == 1 and r["mute_hours"] == [1, 8, 24] and r["evaluated_at"]


def test_fy_nte_025_slow_wake(owner, slack):
    """FY-NTE-025: deployment.slow_wake (off by default) fires when a wake took more than twice the start before it."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    owner.patch("/api/notify/kinds/deployment.slow_wake", json={"on": True})
    dep_id, wname = _deployment(owner)
    _event(wname, "ready", "Replica 0 on cpu-box: ready in 60.0 s", T0 - timedelta(minutes=30))
    _event(wname, "woken", "Woken by a request (generation 2).", T0 - timedelta(minutes=10))
    _event(wname, "ready", "Replica 0 on cpu-box: ready in 130.0 s", T0 - timedelta(minutes=8))
    ev(T0)
    a = alerts()[f"deployment.slow_wake@deployment:{dep_id}"]
    assert a.state == "firing" and a.facts["seconds"] == 130 and a.facts["usual"] == 60
    send(T0 + timedelta(seconds=31))
    assert "deployment chat-small took 130 s to wake" in texts(slack)[0]


def test_fy_nte_026_small_budgets_and_grouped_findings_read_well():
    """FY-NTE-026: a budget under a dollar keeps the digits that matter (US$0.0035, not US$0.00); a grouped message
    of Setup health findings names the kind once, in its title, and each finding once per line."""
    from types import SimpleNamespace

    assert (events.usd(3500), events.usd(41_000_000), events.usd(0), events.usd(1_234_560_000)) == \
        ("0.0035", "41.00", "0.00", "1,234.56")
    found = [SimpleNamespace(id=i, kind="setup.error", scope=f"f{i}@server", severity="error", state="firing",
                             facts={"title": f"Finding {i}", "detail": "…"}, since_at=T0, fired_at=T0, resolved_at=None)
             for i in (1, 2)]
    zh = templates.group(found, "fire", "zh-TW", message_id="m", now=T0)
    assert zh.title == "[Forgeyard] 警示（2 則）：設定健康檢查：錯誤"
    assert zh.text == "- Finding 1\n- Finding 2"
    en = templates.group(found, "resolve", "en", message_id="m", now=T0)
    assert en.title == "[Forgeyard] RESOLVED (2): Setup health error" and en.text == "- fixed: Finding 1\n- fixed: Finding 2"


# ------------------------------------------------------------------ an extension's kind: names and repeats (1.6.4)
@pytest.fixture()
def registry_after():
    """The tests below register kinds of their own: the registry is emptied afterwards, as a server without them."""
    yield
    extensions.registry.reset()


def test_fy_nte_027_an_extension_kind_has_its_own_name(sample, owner, registry_after):  # noqa: F811
    """FY-NTE-027: notify_defaults' per-language `label` and `description` reach GET /api/notify/kinds as given (only
    English and Traditional Chinese, non-empty strings); a kind that gives none, or gives something else, answers
    null (the console names it by its id); built-in kinds answer null (the console has their words)."""
    extensions.registry.notify_defaults({"other-finding": {"severity": "info", "label": "not per language",
                                                           "description": {"en": 3, "zh-TW": "  ", "fr": "Bonjour"}}})
    got = {k["kind"]: k for k in owner.get("/api/notify/kinds").json()["kinds"]}
    licence = got["sample-licence"]
    assert licence["label"] == {"en": "Sample licence ending", "zh-TW": "範例授權即將到期"}
    assert licence["description"] == {"en": "The sample licence ends within 30 days.", "zh-TW": "範例授權將在 30 天內到期。"}
    assert got["sample-licence-ended"]["label"] == {"en": "Sample licence ended"}
    assert got["sample-licence-ended"]["description"] is None
    assert got["other-finding"]["label"] is None and got["other-finding"]["description"] is None
    assert got["machine.offline"]["label"] is None and got["machine.offline"]["description"] is None


def test_fy_nte_028_only_an_errors_repeat_hours_counts(sample, caplog, registry_after):  # noqa: F811
    """FY-NTE-028: a warning kind's `repeat_hours` (warnings are never sent again) is dropped when the extension
    registers it, with one log line naming the kind, so the kinds API never shows a repeat that cannot happen; an
    error kind keeps its own (168 h)."""
    import logging

    with caplog.at_level(logging.WARNING, logger="forgeyard"):
        extensions.load()
    dropped = [r for r in caplog.records if r.levelno == logging.WARNING and r.args and r.args[0] == "sample-licence"]
    assert len(dropped) == 1
    assert not [r for r in caplog.records if r.args and r.args[0] == "sample-licence-ended"]
    catalog = kinds.catalog()
    assert catalog["sample-licence"].repeat is None
    assert catalog["sample-licence-ended"].repeat == 168 * 3600
    out = {n: k.out(kinds.Settings(catalog, {})) for n, k in catalog.items()}
    assert out["sample-licence"]["repeat_hours"] is None and out["sample-licence-ended"]["repeat_hours"] == 168


def test_fy_nte_029_grouped_messages_name_an_extension_kind_by_its_label(sample, registry_after):  # noqa: F811
    """FY-NTE-029: a grouped message of an extension's kind puts its label in the title, in the channel's language;
    English when the kind has no Traditional Chinese label; the finding id only when it has no label at all."""
    from types import SimpleNamespace

    extensions.load()
    extensions.registry.notify_defaults({"nameless-finding": {"severity": "warning"}})
    catalog = kinds.catalog()

    def two(kind: str) -> list:
        return [SimpleNamespace(id=i, kind=kind, scope=f"{kind}@s{i}", severity="warning", state="firing",
                                facts={"finding": kind, "title": f"Finding {i}", "ends": "2026-12-20"}, since_at=T0,
                                fired_at=T0, resolved_at=None) for i in (1, 2)]

    def title(kind: str, lang: str) -> str:
        return templates.group(two(kind), "fire", lang, message_id="m", now=T0, kinds=catalog).title

    assert title("sample-licence", "en") == "[Forgeyard] FIRING (2): Sample licence ending"
    assert title("sample-licence", "zh-TW") == "[Forgeyard] 警示（2 則）：範例授權即將到期"
    assert title("sample-licence-ended", "zh-TW") == "[Forgeyard] 警示（2 則）：Sample licence ended"
    assert title("nameless-finding", "en") == "[Forgeyard] FIRING (2): nameless-finding"


# ------------------------------------------------------------------ batch.expired (1.6.6, #192)
def _batch(key_id: int, public_id: str, status: str, at: datetime, total: int = 10, completed: int = 4) -> None:
    from forgeyard.db import Batch, BatchFile

    db = new_session()
    try:
        f = BatchFile(public_id=f"file-{public_id}", owner_key_id=key_id, purpose="batch", filename="in.jsonl", bytes=1,
                      lines=total, sha256="0" * 64, path=f"batches/{public_id}.jsonl", created_at=at - timedelta(days=1),
                      expires_at=at + timedelta(days=7))
        db.add(f)
        db.flush()
        db.add(Batch(public_id=public_id, key_id=key_id, endpoint="/v1/chat/completions", model="chat-small",
                     input_file_id=f.id, completion_window="24h", status=status, created_at=at - timedelta(days=1),
                     expires_at=at, expired_at=at if status == "expired" else None,
                     completed_at=at if status == "completed" else None, total=total, completed=completed, failed=1))
        db.commit()
    finally:
        db.close()


def test_fy_batch_033_batch_expired(owner, slack):
    """FY-BATCH-033: batch.expired (a warning, off by default: clients poll) fires once for a batch that ended at its
    completion window, naming the batch, its model, its key and the lines that never ran, with a link to the batch;
    a completed batch and one that expired before the window it looks back over do not fire it; it never repeats."""
    from tests.gateway_helpers import new_key

    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    key = new_key(owner, "nightly-evals")["api_key"]
    db = new_session()
    try:
        from forgeyard.db import ApiKey
        key_id = db.scalar(select(ApiKey.id).where(ApiKey.public_id == key["id"]))
    finally:
        db.close()
    _batch(key_id, "batch_late", "expired", T0 - timedelta(minutes=5))
    _batch(key_id, "batch_done", "completed", T0 - timedelta(minutes=5))
    _batch(key_id, "batch_old", "expired", T0 - timedelta(hours=2))
    ev(T0)
    assert not [k for k in alerts() if k.startswith("batch.")]       # off by default
    assert owner.patch("/api/notify/kinds/batch.expired", json={"on": True}).status_code == 200
    ev(T0)
    assert [k for k in alerts() if k.startswith("batch.")] == ["batch.expired@batch:batch_late"]
    a = alerts()["batch.expired@batch:batch_late"]
    assert a.state == "firing" and a.severity == "warning"
    assert {k: a.facts[k] for k in ("batch", "model", "key", "left", "total", "path")} == {
        "batch": "batch_late", "model": "chat-small", "key": "nightly-evals", "left": 5, "total": 10,
        "path": "/batches/batch_late"}
    send(T0 + timedelta(seconds=31))
    assert len(texts(slack)) == 1 and "batch batch_late expired with 5 of 10 lines not run" in texts(slack)[0]
    for minutes in (30, 24 * 60 + 1):
        ev(T0 + timedelta(minutes=minutes))
        send(T0 + timedelta(minutes=minutes, seconds=31))
    assert len(texts(slack)) == 1                                     # never repeated, resolved silently


def set_health(node_id: int, index: int, health: dict) -> None:
    from forgeyard.db import Accelerator

    db = new_session()
    try:
        a = db.scalar(select(Accelerator).where(Accelerator.node_id == node_id, Accelerator.index == index,
                                                Accelerator.vendor != "cpu"))
        a.detail = {**(a.detail or {}), "health": health}
        db.commit()
    finally:
        db.close()


def test_fy_nte_030_gpu_memory_errors(owner, slack):
    """FY-NTE-030 (#191): uncorrectable ECC errors, a pending row remap or a failed one fire at once as an error that
    says what to do; a machine gone offline holds it (no new reading); a reading with none of them resolves it."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    node = make_node("ecc")
    key = f"gpu.ecc@gpu:{node}:1"
    set_health(node, 0, {"ecc_uncorrected": 0, "rows_pending": False, "rows_failed": False})
    set_health(node, 1, {"ecc_uncorrected": 3, "rows_pending": True, "rows_failed": False})
    online(node, T0)
    ev(T0)
    a = alerts()
    assert a[key].state == "firing" and a[key].severity == "error" and not any(k.endswith(":0") for k in a)
    offline(node, T0 + timedelta(minutes=1))
    set_health(node, 1, {"ecc_uncorrected": 0, "rows_pending": False, "rows_failed": False})
    ev(T0 + timedelta(minutes=2))
    assert alerts()[key].state == "firing"
    online(node, T0 + timedelta(minutes=3))
    ev(T0 + timedelta(minutes=3))
    assert alerts()[key].state == "resolved"
    send(T0 + timedelta(minutes=4))
    first = texts(slack)[0]
    assert "GPU #1 on ecc has memory errors" in first and "3 uncorrectable ECC errors" in first
    assert "remap is pending" in first and "could not be remapped" not in first
    assert "reports no memory errors" in texts(slack)[-1]
    set_health(node, 0, {"rows_failed": True})
    ev(T0 + timedelta(minutes=5))
    assert alerts()[f"gpu.ecc@gpu:{node}:0"].state == "firing"


def test_fy_nte_031_gpu_xid_errors_by_nvidias_guidance(owner, slack):
    """FY-NTE-031 (#191): an Xid NVIDIA says needs a reset or support fires as an error, one it does not list as a
    warning, one it says only the program has to handle (13, 31, 43, 45) not at all; the alert resolves an hour after
    the last Xid that counts."""
    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    node = make_node("xid")
    at = lambda m: (T0 + timedelta(minutes=m)).isoformat()   # noqa: E731
    set_health(node, 0, {"xid": [{"xid": 13, "at": at(0)}, {"xid": 31, "at": at(0)}, {"xid": 43, "at": at(0)},
                                 {"xid": 45, "at": at(0)}]})
    set_health(node, 1, {"xid": [{"xid": 13, "at": at(0)}, {"xid": 79, "at": at(0)}]})
    set_health(node, 2, {"xid": [{"xid": 99999, "at": at(0)}]})
    set_health(node, 3, {"xid": [{"xid": 79, "at": (T0 - timedelta(minutes=61)).isoformat()}]})
    online(node, T0)
    ev(T0)
    a = {k: v for k, v in alerts().items() if k.startswith("gpu.xid")}
    assert set(a) == {f"gpu.xid@gpu:{node}:1", f"gpu.xid@gpu:{node}:2"}
    assert a[f"gpu.xid@gpu:{node}:1"].severity == "error" and a[f"gpu.xid@gpu:{node}:2"].severity == "warning"
    assert a[f"gpu.xid@gpu:{node}:1"].state == "firing"
    online(node, T0 + timedelta(minutes=59))
    ev(T0 + timedelta(minutes=59))
    assert alerts()[f"gpu.xid@gpu:{node}:1"].state == "firing"
    online(node, T0 + timedelta(minutes=61))
    ev(T0 + timedelta(minutes=61))
    assert alerts()[f"gpu.xid@gpu:{node}:1"].state == "resolved"
    send(T0 + timedelta(minutes=62))
    assert texts(slack)[0].splitlines()[1:] == [
        "- GPU #1 on xid raised Xid 79 (ROBUST_CHANNEL_GPU_HAS_FALLEN_OFF_THE_BUS)", "- GPU #2 on xid raised Xid 99999"]
    title, text = templates.lines(alerts()[f"gpu.xid@gpu:{node}:1"], "fire", "en", T0)
    assert text.startswith("NVIDIA's guidance for it: CONTACT_SUPPORT.")
    title, text = templates.lines(alerts()[f"gpu.xid@gpu:{node}:2"], "fire", "zh-TW", T0)
    assert (title, text) == ("xid 的 GPU #2 發生 Xid 99999", "NVIDIA 的目錄沒有 Xid 99999：請看這台機器的核心日誌。")


# ------------------------------------------------------------------ acknowledge (1.8.2, #479)
def test_fy_nte_032_an_admin_acknowledges_a_firing_alert(owner, slack, monkeypatch):
    """FY-NTE-032: an admin acknowledges a firing alert: who and when are in the answer and in GET /alerts, audited
    once (a second admin's acknowledgement changes nothing); operators and plain users are refused, a pending or
    resolved alert answers 409 not_firing. While acknowledged the 24-hour repeat of an error stops; the mark is cleared
    when the alert resolves, and its resolved message still goes out."""
    from forgeyard.workloads import placement

    started(T0 - timedelta(hours=1))
    slack_channel(owner, slack)
    node = make_node("busy")
    monkeypatch.setattr(placement, "holding", lambda db, node_id: [
        type("R", (), {"workload": type("W", (), {"name": "chat-small"})()})()])
    offline(node, T0)
    ev(T0 + timedelta(seconds=30))
    key = f"machine.offline@machine:{node}"
    aid = alerts()[key].id
    assert owner.post(f"/api/notify/alerts/{aid}/ack").json()["detail"]["code"] == "not_firing"   # pending
    assert owner.post("/api/notify/alerts/999999/ack").status_code == 404
    ev(T0 + timedelta(minutes=3))
    send(T0 + timedelta(minutes=4))
    assert [d.event for d in deliveries()] == ["fire"]
    add_user(owner, "ops", role="operator")
    add_user(owner, "ann")
    add_user(owner, "second", role="admin")
    for name in ("ops", "ann"):
        r = sign_in(owner, name, PW).post(f"/api/notify/alerts/{aid}/ack")
        assert r.status_code == 403, (name, r.text)
    r = owner.post(f"/api/notify/alerts/{aid}/ack")
    assert r.status_code == 200, r.text
    acked = r.json()["alert"]
    assert acked["acked_by"] == "owner" and acked["acked_at"] is not None
    r = sign_in(owner, "second", PW).post(f"/api/notify/alerts/{aid}/ack")
    assert r.status_code == 200 and r.json()["alert"]["acked_by"] == "owner"
    same = lambda x: datetime.fromisoformat(x).replace(tzinfo=timezone.utc)   # noqa: E731 (SQLite keeps no zone)
    assert same(r.json()["alert"]["acked_at"]) == same(acked["acked_at"])
    listed = {a["key"]: a for a in owner.get("/api/notify/alerts").json()["alerts"]}
    assert listed[key]["acked_by"] == "owner"
    assert audit_actions().count("notify.alert_acked") == 1
    # No repeat while acknowledged (FY-NTE-007: one is sent 24 h after the last send otherwise).
    ev(T0 + timedelta(hours=25))
    assert [d.event for d in deliveries()] == ["fire"]
    # It resolves: the mark is cleared, the resolved message goes out; resolved, it cannot be acknowledged.
    online(node, T0 + timedelta(hours=26))
    ev(T0 + timedelta(hours=26))
    a = alerts()[key]
    assert a.state == "resolved" and a.acked_at is None and a.acked_by is None
    assert [d.event for d in deliveries()] == ["fire", "resolve"]
    assert owner.post(f"/api/notify/alerts/{aid}/ack").json()["detail"]["code"] == "not_firing"
    # Firing again: not acknowledged, and the repeat counts again.
    offline(node, T0 + timedelta(hours=27))
    ev(T0 + timedelta(hours=27, minutes=3))
    assert alerts()[key].state == "firing" and alerts()[key].acked_at is None
    ev(T0 + timedelta(hours=51, minutes=4))
    assert [d.event for d in deliveries()] == ["fire", "resolve", "fire", "repeat"]


def test_fy_nte_033_turning_a_kind_off_clears_its_acknowledgements(owner):
    """FY-NTE-033: a firing alert of a kind that is turned off resolves silently, and its acknowledgement goes with
    it."""
    started(T0 - timedelta(hours=1))
    node = make_node("gpu-01")
    offline(node, T0)
    ev(T0 + timedelta(minutes=3))
    key = f"machine.offline@machine:{node}"
    assert owner.post(f"/api/notify/alerts/{alerts()[key].id}/ack").status_code == 200
    assert owner.patch("/api/notify/kinds/machine.offline", json={"on": False}).status_code == 200
    ev(T0 + timedelta(minutes=4))
    a = alerts()[key]
    assert a.state == "resolved" and a.acked_at is None and a.acked_by is None


def test_fy_nte_034_deleting_an_account_keeps_its_acknowledgements(owner):
    """FY-NTE-034: an account that acknowledged alerts can be deleted; the alerts stay acknowledged, by nobody."""
    started(T0 - timedelta(hours=1))
    node = make_node("gpu-01")
    offline(node, T0)
    ev(T0 + timedelta(minutes=3))
    key = f"machine.offline@machine:{node}"
    add_user(owner, "second", role="admin")
    uid = next(u["id"] for u in owner.get("/api/users").json()["users"] if u["username"] == "second")
    assert sign_in(owner, "second", PW).post(f"/api/notify/alerts/{alerts()[key].id}/ack").status_code == 200
    r = owner.delete(f"/api/users/{uid}")
    assert r.status_code == 200, r.text
    listed = {a["key"]: a for a in owner.get("/api/notify/alerts").json()["alerts"]}
    assert listed[key]["acked_at"] is not None and listed[key]["acked_by"] is None
