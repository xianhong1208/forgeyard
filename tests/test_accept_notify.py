"""scripts/accept_notify.py, accept_all.py's `notify` group (1.6.4, #191): its stand-ins and how it reads what they get
(FY-ANT-*). The run itself needs a server, a stoppable agent and a CPU machine; these send with the server's own
senders to the group's stand-ins and check that the group reads each service's message as the service would, and
counts, matches and times what it receives."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from forgeyard.gateway import egress
from forgeyard.notify import channels, messages, senders, templates
from forgeyard.security import signing

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"


@pytest.fixture(scope="module")
def nt():
    sys.path.insert(0, str(SCRIPTS))
    try:
        for name in ("accept_all", "accept_notify"):
            spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
        yield sys.modules["accept_notify"]
    finally:
        for name in ("accept_all", "accept_notify", "accept_scale"):
            sys.modules.pop(name, None)
        sys.path.remove(str(SCRIPTS))


@pytest.fixture
def stand_ins(nt):
    egress.reset()
    s = nt.StandIns("127.0.0.1")
    yield s
    s.close()
    egress.reset()


def alert(state: str = "firing", machine: str = "cpu-7"):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(id=41, kind="machine.offline", scope="machine:7", severity="error", state=state,
                           facts={"machine": machine, "deployments": ["chat-small"], "path": "/machines/7", "_": {}},
                           since_at=now - timedelta(minutes=3), fired_at=now - timedelta(minutes=1),
                           resolved_at=now if state == "resolved" else None)


def product_messages(language: str, machine: str = "cpu-7") -> list:
    """What the server sends a channel: a test, an alert firing and the same alert resolved, in `language`."""
    now = datetime.now(timezone.utc)
    return [messages.test(message_id="inst:notify:1", language=language, by="tony", channel="ops", at=now),
            templates.one(alert("firing", machine), "fire", language, message_id="inst:notify:2", install="inst", now=now),
            templates.one(alert("resolved", machine), "resolve", language, message_id="inst:notify:3", install="inst",
                          now=now)]


def chan_for(nt, label: str, kind: str, language: str, s):
    ch = nt.make_chan(label, kind, language, s.base, "127.0.0.1", s.smtp_port)
    config, secret = channels.clean(kind, ch.config, ch.secret, inside=True)   # as the server stores them
    ch.config, ch.secret = config, secret
    return ch


def send_all(ch, msgs) -> None:
    async def go():
        for m in msgs:
            await senders.send(ch.kind, ch.config, ch.secret, True, m)

    asyncio.run(go())
    egress.reset()


def test_fy_ant_001_every_kind_is_read_as_its_service_reads_it(nt, stand_ins):
    """FY-ANT-001: for each of the ten channels the group makes (nine kinds and the quiet webhook), what the server's
    own sender sends to the stand-ins (a test, a firing and a resolved alert) is read back with no shape problem, as
    the right event, in the channel's language; the alert is found by its machine's name (a PagerDuty resolve by its
    dedup_key), and a PagerDuty test is a trigger and its resolve."""
    for label, kind, language in nt.CHANNELS:
        ch = chan_for(nt, label, kind, language, stand_ins)
        send_all(ch, product_messages(language))
        got = nt.received(stand_ins, ch)
        assert [g.problems for g in got] == [[]] * len(got), label
        want = ["test", "resolve", "fire", "resolve"] if kind == "pagerduty" else ["test", "fire", "resolve"]
        assert [g.event for g in got] == want, label
        assert all(g.language == language for g in got if g.event != "resolve" or kind != "pagerduty"), label
        assert nt.about(got, "fire", "cpu-7") is got[-2] and nt.about(got, "resolve", "cpu-7") is got[-1], label
        if kind == "pagerduty":
            assert got[0].key == got[1].key != got[2].key == got[3].key
            later = got[-1].hit.at       # the resolve alone after a moment: still found by its trigger's key
            assert nt.about(got, "resolve", "cpu-7", since=later) is got[-1]
            assert nt.about(got, "fire", "cpu-7", since=later + 1) is None
        assert nt.about(got, "fire", "cpu-70") is None


def test_fy_ant_002_the_webhook_signature_as_the_guide_checks_it(nt):
    """FY-ANT-002: a request signed by the server verifies with the guide's recipe (HMAC-SHA256 over "<timestamp>."
    and the raw body); a changed body, another secret, a missing header and a timestamp more than 5 minutes off do
    not."""
    body = b'{"schema":1,"title":"x"}'
    good = {k.lower(): v for k, v in signing.headers("s" * 32, body).items()}
    assert nt.signature_problem("s" * 32, good, body) is None
    assert nt.signature_problem("s" * 32, good, body + b" ") is not None
    assert nt.signature_problem("t" * 32, good, body) is not None
    assert nt.signature_problem("s" * 32, {"x-forgeyard-timestamp": good["x-forgeyard-timestamp"]}, body) is not None
    old = {k.lower(): v for k, v in signing.headers("s" * 32, body, now=1_000_000).items()}
    assert nt.signature_problem("s" * 32, old, body, now=1_000_000 + 301) is not None
    assert nt.signature_problem("s" * 32, old, body, now=1_000_000 + 299) is None


def test_fy_ant_003_a_message_in_the_other_language_or_a_broken_shape_is_seen(nt, stand_ins):
    """FY-ANT-003: an English message to a Traditional Chinese channel reads as English; a Discord message that could
    ping people, a webhook signed with another secret and a mail to another address are shape problems."""
    ch = chan_for(nt, "slack", "slack", "zh-TW", stand_ins)
    send_all(ch, product_messages("en")[1:2])
    assert nt.received(stand_ins, ch)[0].language == "en"
    hook = chan_for(nt, "webhook", "webhook", "en", stand_ins)
    forged = dict(hook.secret, signing_secret="another-secret-0123456789")
    send_all(SimpleNamespace(**{**hook.__dict__, "secret": forged}), product_messages("en")[:1])
    assert any("signature" in p for p in nt.received(stand_ins, hook)[0].problems)
    d = chan_for(nt, "discord", "discord", "en", stand_ins)
    stand_ins.record(nt.Hit(0, "discord", d.slot, "POST", "/", {}, b'{"content": "[Forgeyard] FIRING: x"}'))
    assert nt.received(stand_ins, d)[0].problems
    mail = chan_for(nt, "email", "email", "en", stand_ins)
    send_all(SimpleNamespace(**{**mail.__dict__, "config": dict(mail.config, to=[f"other+{mail.slot}@example.org"])}),
             product_messages("en")[:1])
    assert any("envelope" in p for p in nt.received(stand_ins, mail)[0].problems)


def test_fy_ant_004_events_and_languages_from_the_server_s_titles(nt):
    """FY-ANT-004: every title prefix the server writes (fire, resolve, repeat, flapping, a test, a quiet-hours
    digest, a grouped message), in both languages, reads as its event; a name matches as a whole word only, in a
    grouped message's lines too."""
    for lang in templates.LANGUAGES:
        for event, prefix in templates.PREFIX[lang].items():
            colon = "：" if lang == "zh-TW" else ": "
            assert nt.event_of(f"[Forgeyard] {prefix}{colon}machine x") == event
            group = templates.GROUP[lang]["title"].format(prefix=prefix, n=2, label="L")
            assert nt.event_of(group) == event
        assert nt.event_of(templates.DIGEST[lang]["title"].format(n=3)) == "digest"
        t = messages.test(message_id="i", language=lang, by="a", channel="c", at=datetime.now(timezone.utc))
        assert nt.event_of(t.title) == "test"
        assert nt.Got(None, title=t.title).language == lang
    grouped = [nt.Got(None, title="[Forgeyard] FIRING (2): Machine offline", text="- machine gpu-2 is offline\n- machine "
                      "gpu-20 is offline", event="fire")]
    assert nt.about(grouped, "fire", "gpu-2") is grouped[0] and nt.about(grouped, "fire", "gpu-3") is None
    assert nt.about([nt.Got(None, title="machine gpu-20 is offline", event="fire")], "fire", "gpu-2") is None


def test_fy_ant_005_the_sent_log_counted_by_message(nt):
    """FY-ANT-005: rows marked sent at the same moment are one message (alerts grouped, a digest); rows still waiting
    (a quiet-hours digest) or dropped are not messages that arrived."""
    rows = [{"event": "fire", "sent_at": "t1", "status": "sent"}, {"event": "fire", "sent_at": "t1", "status": "sent"},
            {"event": "resolve", "sent_at": "t1", "status": "sent"}, {"event": "test", "sent_at": "t0", "status": "sent"},
            {"event": "digest", "sent_at": None, "status": "pending"}, {"event": "fire", "sent_at": None,
                                                                         "status": "dropped"}]
    assert nt.sent_messages(rows) == 3


def test_fy_ant_006_the_channels_it_makes(nt):
    """FY-ANT-006: one channel of every kind the server knows, and the quiet one, half in each language; every one
    passes the server's own checks inside the network; the secrets (tokens, signing secret, header values) are listed
    to look for in answers and never sit in a non-secret setting."""
    made = [nt.make_chan(label, kind, lang, "http://127.0.0.1:9", "127.0.0.1", 25) for label, kind, lang in nt.CHANNELS]
    assert sorted({c.kind for c in made}) == sorted(channels.KINDS)
    assert [c.language for c in made].count("zh-TW") == [c.language for c in made].count("en") == 5
    assert len({c.slot for c in made}) == len(made)
    for c in made:
        config, secret = channels.clean(c.kind, c.config, c.secret, inside=True)
        assert set(secret) == set(c.secret)
        assert c.kind == "email" or c.tokens
        assert not any(t in str(config) for t in c.tokens)


def test_fy_ant_007_quiet_window_and_heartbeat_gaps(nt):
    """FY-ANT-007: the quiet window holds from an hour ago to 90 minutes from now, across midnight too, and its end is
    the next time of day it names; the heartbeat's gaps are the times between pings."""
    for now in (datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc), datetime(2026, 11, 30, 23, 30, tzinfo=timezone.utc),
                datetime(2026, 12, 1, 0, 20, tzinfo=timezone.utc)):
        q = nt.quiet_window(now)
        end = nt.window_end(q, now)
        assert q["tz"] == "UTC" and end - now == timedelta(minutes=90)
        start = now - timedelta(hours=1)
        assert q["start"] == start.strftime("%H:%M")
    assert nt.ping_gaps([0.0, 60.2, 119.9]) == [60.2, 59.7]


def test_fy_ant_008_two_alerts_naming_one_key_are_told_apart(nt):
    """FY-ANT-008: a key's 80 % and 100 % budget messages both name the key: the 80 % one is the message with its
    percentage, the 100 % one the other message, whichever came first."""
    hit = lambda: nt.Hit(0, "slack", "s", "POST", "/", {}, b"")  # noqa: E731
    used = nt.Got(hit(), title="[Forgeyard] FIRING: the key k-1 used its whole cloud budget for 2026-11", event="fire")
    eighty = nt.Got(hit(), title="[Forgeyard] FIRING: the key k-1 used 80% of its cloud budget for 2026-11", event="fire")
    msgs = [used, eighty]
    assert nt.about(msgs, "fire", "k-1", also="80%") is eighty
    assert nt.about(msgs, "fire", "k-1", besides=(eighty,)) is used
    assert nt.about([eighty], "fire", "k-1", besides=(eighty,)) is None
