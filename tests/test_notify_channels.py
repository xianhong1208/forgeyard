"""Notification channels (1.6.4, #191; FY-NTF-*, FY-SIGN-*): admins only; secrets write-only, encrypted and never in
an answer, an audit event, a log line or the sent log; each of the nine senders against a stand-in that answers like
the real API (its errors and 429s too); the outbox's retries, backoff, caps and claims; the egress rules; the sent
log and its pruning; the migration up and down. No real service is called."""

from __future__ import annotations

import asyncio
import email
import email.policy
import hashlib
import hmac
import json
import logging
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update

from forgeyard.config import get_settings
from forgeyard.db import AuditEvent, NotifyDelivery, as_utc, get_engine, new_session, utcnow
from forgeyard.gateway import egress
from forgeyard.notify import outbox, senders
from forgeyard.security import signing
from tests.conftest import add_user, server_stopped, sign_in
from tests.notify_helpers import (HOOK_TOKEN, LINE_TOKEN, LINE_USER, NTFY_TOKEN, PD_KEY, TELEGRAM_TOKEN, FakeService,
                                  SmtpSink, add_channel, tls_material)

PW = "quiet-meadow-4821"
SMTP_PASSWORD = "mail-password-SECRET-42"
SIGNING_SECRET = "hook-signing-SECRET-0123456789"
SECRETS = (HOOK_TOKEN, LINE_TOKEN, PD_KEY, NTFY_TOKEN, TELEGRAM_TOKEN, SMTP_PASSWORD, SIGNING_SECRET,
           TELEGRAM_TOKEN.split(":")[1])


@pytest.fixture(autouse=True)
def quiet_loop(monkeypatch):
    """The server's own sending loop runs once at start (nothing is due then) and then sleeps: tests send with
    outbox.tick() themselves."""
    monkeypatch.setattr(outbox, "TICK_SECONDS", 3600.0)
    monkeypatch.setattr(outbox, "PRUNE_FIRST", 3600.0)
    egress.reset()
    yield
    egress.reset()


@pytest.fixture()
def private_ok(monkeypatch):
    """Stand-ins listen on 127.0.0.1 over http: allowed for channels outside the network too, as for providers."""
    monkeypatch.setenv("PROVIDER_ALLOW_PRIVATE_HOSTS", "true")
    get_settings.cache_clear()


@pytest.fixture()
def service(request):
    s = FakeService(request.param)
    yield s
    s.close()


def svc(style):
    s = FakeService(style)
    return s


def tick(now=None) -> int:
    return asyncio.run(outbox.tick(now))


def deliveries() -> list[NotifyDelivery]:
    db = new_session()
    try:
        return list(db.scalars(select(NotifyDelivery).order_by(NotifyDelivery.id)).all())
    finally:
        db.close()


def audit_rows() -> list[AuditEvent]:
    db = new_session()
    try:
        return list(db.scalars(select(AuditEvent).where(AuditEvent.action.like("notify.%"))).all())
    finally:
        db.close()


def body_for(kind: str, s: FakeService, **extra) -> dict:
    """A channel of `kind` pointed at the stand-in `s`, with the stand-in's right secrets."""
    hook = f"{s.base}/api/webhooks/123456/{HOOK_TOKEN}"
    out = {
        "discord": {"secret": {"url": hook}},
        "slack": {"secret": {"url": f"{s.base}/services/T000/B000/{HOOK_TOKEN}"}},
        "teams": {"secret": {"url": f"{s.base}/workflows/abc/triggers/manual/paths/invoke?api-version=2016-06-01"
                                    f"&sig={HOOK_TOKEN}"}},
        "telegram": {"config": {"chat_id": "-1001234567890", "api_url": s.base}, "secret": {"bot_token": TELEGRAM_TOKEN}},
        "line": {"config": {"to": [LINE_USER], "api_url": s.base}, "secret": {"access_token": LINE_TOKEN}},
        "webhook": {"config": {"url": f"{s.base}/hooks/forgeyard"},
                    "secret": {"signing_secret": SIGNING_SECRET, "headers": {"X-Team": "ops"}}},
        "ntfy": {"config": {"server": s.base, "topic": "fy-alerts"}, "secret": {"token": NTFY_TOKEN}},
        "pagerduty": {"config": {"api_url": f"{s.base}/v2/enqueue"}, "secret": {"routing_key": PD_KEY}},
    }[kind]
    return {**out, **extra}


HTTP_KINDS = ("discord", "slack", "teams", "telegram", "line", "webhook", "ntfy", "pagerduty")


def assert_no_secret(*texts):
    for t in texts:
        for s in SECRETS:
            assert s not in t, f"a secret leaked: …{s[-6:]}"


# ------------------------------------------------------------------ the API
def test_fy_ntf_001_admins_only(owner):
    """FY-NTF-001: every notification route answers 403 to an operator and a user, and works for an admin; with no
    channel the list is empty and nothing is due."""
    add_user(owner, "ops", role="operator", password=PW)
    add_user(owner, "uma", password=PW)
    for name in ("ops", "uma"):
        c = sign_in(owner, name, PW)
        for method, path in (("get", "/api/notify/channels"), ("post", "/api/notify/channels"),
                             ("patch", "/api/notify/channels/1"), ("delete", "/api/notify/channels/1"),
                             ("post", "/api/notify/channels/1/test"), ("get", "/api/notify/deliveries")):
            body = {"name": "x", "kind": "slack", "secret": {"url": "https://x.test/a"}}
            r = getattr(c, method)(path, **({"json": body} if method in ("post", "patch") else {}))
            assert r.status_code == 403 and r.json()["detail"]["code"] == "forbidden", (name, method, path)
    r = owner.get("/api/notify/channels")
    assert r.status_code == 200 and r.json()["channels"] == []
    assert {k["kind"] for k in r.json()["kinds"]} == {"discord", "slack", "telegram", "line", "teams", "email",
                                                       "webhook", "ntfy", "pagerduty"}
    assert owner.get("/api/notify/deliveries").json()["deliveries"] == []


def test_fy_ntf_002_secrets_are_write_only_and_encrypted(owner, private_ok, caplog):
    """FY-NTF-002: a channel's secrets never come back (a URL as scheme://host/…last4, a token as …last4, a signing
    secret only as set), are encrypted in the database, and appear in no answer, audit event, log line or sent-log
    row, also when sending fails."""
    caplog.set_level(logging.DEBUG)
    s = svc("discord")
    try:
        ch = add_channel(owner, "discord", **body_for("discord", s))
        assert ch["secret_hints"] == {"url": f"http://127.0.0.1/…{HOOK_TOKEN[-4:]}"}
        assert "secret" not in ch
        hook = add_channel(owner, "webhook", name="hook", **body_for("webhook", s))
        assert hook["secret_hints"] == {"signing_secret": "set", "headers": "set"}
        assert hook["config"]["header_names"] == ["X-Team"]
        with get_engine().connect() as conn:
            stored = [r[0] for r in conn.execute(text("SELECT secret FROM notify_channels"))]
        assert all(v.startswith("fy1:") for v in stored)
        assert_no_secret(*stored)
        # Failing sends: a revoked webhook (401 with the service's words) and an unreachable one.
        s.script = [(401, {"message": f"Invalid Webhook Token {HOOK_TOKEN}", "code": 50027}, {})]
        r = owner.post(f"/api/notify/channels/{ch['id']}/test")
        assert r.status_code == 200 and r.json()["ok"] is False and r.json()["code"] == "refused"
        owner.patch(f"/api/notify/channels/{ch['id']}",
                    json={"secret": {"url": f"http://127.0.0.1:1/api/webhooks/1/{HOOK_TOKEN}"}})
        r2 = owner.post(f"/api/notify/channels/{ch['id']}/test")
        assert r2.json()["code"] == "unreachable"
        everything = [r.text, r2.text, owner.get("/api/notify/channels").text, owner.get("/api/notify/deliveries").text,
                      json.dumps([a.detail for a in audit_rows()]), caplog.text,
                      json.dumps([d.error for d in deliveries()])]
        assert_no_secret(*everything)
        assert "Invalid Webhook Token [secret]" in r.json()["error"]
    finally:
        s.close()


@pytest.mark.parametrize("kind", HTTP_KINDS)
def test_fy_ntf_003_each_sender_sends_what_its_service_takes(owner, private_ok, kind):
    """FY-NTF-003: a test message to each HTTP kind reaches its stand-in in the service's own format, with its secret
    where the service wants it, and the answer says so; the channel records its last success."""
    s = svc(kind)
    try:
        ch = add_channel(owner, kind, **body_for(kind, s))
        r = owner.post(f"/api/notify/channels/{ch['id']}/test")
        assert r.status_code == 200 and r.json()["ok"] is True and r.json()["status"] == "sent", r.text
        e = s.seen[0]
        h = {k.lower(): v for k, v in e["headers"].items()}
        title = "[Forgeyard] Test message: channel alerts"
        if kind == "discord":
            assert e["json"]["allowed_mentions"] == {"parse": []} and e["json"]["content"].startswith(title)
            assert e["path"] == f"/api/webhooks/123456/{HOOK_TOKEN}"     # no slash added
        elif kind == "slack":
            assert e["json"]["text"].startswith(f"*{title}*")
        elif kind == "teams":
            assert e["path"].endswith(f"?api-version=2016-06-01&sig={HOOK_TOKEN}")   # the query kept as given
            card = e["json"]["attachments"][0]
            assert card["contentType"] == "application/vnd.microsoft.card.adaptive"
            assert card["content"]["body"][0]["text"] == title
        elif kind == "telegram":
            assert e["path"] == f"/bot{TELEGRAM_TOKEN}/sendMessage" and e["json"]["chat_id"] == "-1001234567890"
            assert "parse_mode" not in e["json"]
        elif kind == "line":
            assert e["path"] == "/v2/bot/message/multicast" and h["authorization"] == f"Bearer {LINE_TOKEN}"
            assert e["json"]["to"] == [LINE_USER] and e["json"]["messages"][0]["type"] == "text"
            assert len(h["x-line-retry-key"]) == 36
        elif kind == "webhook":
            body = e["raw"]
            want = "sha256=" + hmac.new(SIGNING_SECRET.encode(), h["x-forgeyard-timestamp"].encode() + b"." + body,
                                        hashlib.sha256).hexdigest()
            assert hmac.compare_digest(h["x-forgeyard-signature"], want)
            assert h["x-team"] == "ops" and e["json"]["kind"] == "test" and e["json"]["schema"] == 1
            assert e["json"]["id"].endswith(f":notify:{r.json()['delivery_id']}")
        elif kind == "ntfy":
            assert e["path"] == "/" and e["json"]["topic"] == "fy-alerts" and h["authorization"] == f"Bearer {NTFY_TOKEN}"
            assert e["json"]["title"] == title and e["json"]["priority"] == 2
        elif kind == "pagerduty":
            # A test triggers and resolves at once, under one dedup key: nobody is left with an open incident.
            assert [x["json"]["event_action"] for x in s.seen] == ["trigger", "resolve"]
            assert s.seen[0]["json"]["dedup_key"] == s.seen[1]["json"]["dedup_key"]
            assert s.seen[0]["json"]["payload"]["severity"] == "info"
        got = owner.get("/api/notify/channels").json()["channels"][0]
        assert got["last_ok_at"] and got["last_error"] is None
    finally:
        s.close()


@pytest.mark.parametrize("kind", HTTP_KINDS)
def test_fy_ntf_004_a_refusal_is_not_retried(owner, private_ok, kind):
    """FY-NTF-004: when the service refuses the message itself (a wrong token or key: 4xx), the delivery is dropped at
    once with the service's own words, redacted, and the channel shows the error; the outbox never tries it again."""
    s = svc(kind)
    try:
        b = body_for(kind, s)
        if kind in ("discord", "slack", "teams"):
            b["secret"]["url"] = b["secret"]["url"].replace(HOOK_TOKEN, "WrongToken-0123456789")
        elif kind == "telegram":
            b["secret"]["bot_token"] = "987654321:AAWrongToken0123456789abcdef"
        elif kind == "line":
            b["secret"]["access_token"] = "wrong-line-token"
        elif kind == "pagerduty":
            b["secret"]["routing_key"] = "WRONGKEY0123456789abcdefghijklmn"
        else:
            s.script = [(400, {"error": "bad topic", "message": "bad request"}, {})]
        ch = add_channel(owner, kind, **b)
        r = owner.post(f"/api/notify/channels/{ch['id']}/test").json()
        assert r["ok"] is False and r["code"] == "refused" and r["status"] == "dropped"
        assert "HTTP 4" in r["error"]
        seen = len(s.seen)
        db = new_session()
        db.execute(update(NotifyDelivery).values(next_at=utcnow() - timedelta(seconds=1)))
        db.commit()
        db.close()
        assert tick() == 0 and len(s.seen) == seen
        assert owner.get("/api/notify/channels").json()["channels"][0]["last_error"] == r["error"]
        # The same refusal from the outbox: dropped after one attempt, not put back for another.
        db = new_session()
        outbox.enqueue(db, ch["id"], "test")
        db.commit()
        db.close()
        if kind not in ("discord", "slack", "teams", "telegram", "line", "pagerduty"):
            s.script = [(400, {"error": "bad topic", "message": "bad request"}, {})]
        assert tick() == 1
        d = deliveries()[-1]
        assert d.status == "dropped" and d.attempts == 1 and "HTTP 4" in d.error
    finally:
        s.close()


def test_fy_ntf_005_a_429_waits_as_long_as_the_service_asks(owner, private_ok):
    """FY-NTF-005: Discord's 429 with `retry_after` (JSON), Telegram's `parameters.retry_after` and a plain Retry-After
    header put the delivery back for that long; it goes on the next tick after that, and not before."""
    cases = (("discord", (429, {"message": "You are being rate limited.", "retry_after": 7.5, "global": False}, {})),
             ("telegram", (429, {"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 31",
                                 "parameters": {"retry_after": 31}}, {})),
             ("slack", (429, "rate_limited", {"Retry-After": "12"})))
    for kind, answer in cases:
        s = svc(kind)
        try:
            ch = add_channel(owner, kind, name=f"c-{kind}", **body_for(kind, s))
            db = new_session()
            row = outbox.enqueue(db, ch["id"], "test")
            db.commit()
            db.close()
            s.script = [answer]
            before = utcnow()
            assert tick() == 1
            d = [x for x in deliveries() if x.id == row.id][0]
            wanted = {"discord": 7.5, "telegram": 31, "slack": 12}[kind]
            waited = (as_utc(d.next_at) - as_utc(before)).total_seconds()
            assert d.status == "failed" and wanted - 1 <= waited <= wanted + 5, (kind, waited)
            assert tick(before + timedelta(seconds=wanted - 2)) == 0          # not yet
            assert tick(before + timedelta(seconds=wanted + 6)) == 1
            assert [x for x in deliveries() if x.id == row.id][0].status == "sent" and len(s.seen) == 2
        finally:
            s.close()


def test_fy_ntf_006_failures_back_off_and_give_up_after_24_hours(owner, private_ok, monkeypatch):
    """FY-NTF-006: a 5xx, a timeout and an unreachable service are tried again after 10 s, then longer (doubling, with
    jitter, at most 15 minutes); a row still failing 24 hours after it was made is dropped, and says so."""
    assert [round(outbox.retry_delay(n, rng=lambda: 1.0)) for n in (1, 2, 3, 6, 7, 20)] == [10, 20, 40, 320, 640, 900]
    assert 5 <= outbox.retry_delay(1, rng=lambda: 0.0) <= 5.0001        # jitter: between half and all
    s = svc("slack")
    try:
        ch = add_channel(owner, "slack", **body_for("slack", s))
        db = new_session()
        outbox.enqueue(db, ch["id"], "test")
        db.commit()
        db.close()
        s.script = [(503, "service unavailable", {})]
        assert tick() == 1
        d = deliveries()[0]
        assert d.status == "failed" and d.attempts == 1 and "HTTP 503" in d.error
        db = new_session()
        db.execute(update(NotifyDelivery).values(created_at=utcnow() - timedelta(hours=25)))
        db.commit()
        db.close()
        assert tick(utcnow() + timedelta(minutes=20)) == 0
        d = deliveries()[0]
        assert d.status == "dropped" and d.error.startswith("Gave up after 24 hours.")
        monkeypatch.setattr(senders, "TIMEOUT", 0.3)
        s.script = []
        slow = FakeService("slack")
        import time as _t
        slow.answer = lambda e: (_t.sleep(1.0), (200, "ok", {}))[1]
        try:
            owner.patch(f"/api/notify/channels/{ch['id']}", json={"secret": {"url": f"{slow.base}/x/{HOOK_TOKEN}"}})
            r = owner.post(f"/api/notify/channels/{ch['id']}/test").json()
            assert r["ok"] is False and r["code"] == "timeout"
        finally:
            slow.close()
    finally:
        s.close()


def test_fy_ntf_007_redirects_are_not_followed(owner, private_ok):
    """FY-NTF-007: a 3xx is not followed (the token would go wherever it points): dropped with code `redirect`, and
    the redirect's target is never called."""
    s, target = svc("discord"), svc("discord")
    try:
        ch = add_channel(owner, "discord", **body_for("discord", s))
        s.script = [(302, None, {"Location": f"{target.base}/api/webhooks/123456/{HOOK_TOKEN}"})]
        r = owner.post(f"/api/notify/channels/{ch['id']}/test").json()
        assert r["code"] == "redirect" and r["status"] == "dropped" and target.seen == []
    finally:
        s.close()
        target.close()


def test_fy_ntf_008_line_quota_and_retry_key(owner, private_ok):
    """FY-NTF-008: LINE's monthly-limit 429 drops the message with its own code (retrying cannot help this month);
    a retried message carries the same retry key, and LINE's 409 for it counts as sent."""
    s = svc("line")
    try:
        ch = add_channel(owner, "line", **body_for("line", s))
        s.script = [(429, {"message": "You have reached your monthly limit."}, {})]
        r = owner.post(f"/api/notify/channels/{ch['id']}/test").json()
        assert r["code"] == "line_monthly_limit" and r["status"] == "dropped"
        db = new_session()
        row = outbox.enqueue(db, ch["id"], "test")
        db.commit()
        db.close()
        s.script = [(500, {"message": "oops"}, {})]
        assert tick() == 1
        db = new_session()
        db.execute(update(NotifyDelivery).where(NotifyDelivery.id == row.id).values(next_at=utcnow()))
        db.commit()
        db.close()
        s.retry_keys.add({k.lower(): v for k, v in s.seen[-1]["headers"].items()}["x-line-retry-key"])
        assert tick() == 1
        keys = [{k.lower(): v for k, v in e["headers"].items()}["x-line-retry-key"] for e in s.seen[-2:]]
        assert keys[0] == keys[1] and [d for d in deliveries() if d.id == row.id][0].status == "sent"
    finally:
        s.close()


def test_fy_ntf_009_each_channel_has_a_cap_per_minute(owner, private_ok):
    """FY-NTF-009: a channel sends at most its kind's cap per minute (Telegram 15); the rest wait for a free token
    without an attempt counted, and go when tokens come back; another channel is not held up by it."""
    s, other = svc("telegram"), svc("discord")
    try:
        ch = add_channel(owner, "telegram", **body_for("telegram", s))
        ch2 = add_channel(owner, "discord", name="other", **body_for("discord", other))
        db = new_session()
        for _ in range(20):
            outbox.enqueue(db, ch["id"], "test")
        outbox.enqueue(db, ch2["id"], "test")
        db.commit()
        db.close()
        assert tick() == 16
        waiting = [d for d in deliveries() if d.status == "pending"]
        assert len(s.seen) == 15 and len(other.seen) == 1 and len(waiting) == 5
        assert all(d.attempts == 0 and as_utc(d.next_at) > utcnow() for d in waiting)
        later = utcnow() + timedelta(seconds=30)
        outbox.buckets._state[ch["id"]] = (outbox.buckets._state[ch["id"]][0], outbox.buckets._state[ch["id"]][1] - 30)
        assert tick(later) == 5 and len(s.seen) == 20
    finally:
        s.close()
        other.close()


def test_fy_ntf_010_a_row_is_claimed_once(owner, private_ok):
    """FY-NTF-010: two senders that read the same due row (two servers): only one claim wins; the row is due again
    when the lease ends if its sender never reported back."""
    s = svc("slack")
    try:
        ch = add_channel(owner, "slack", **body_for("slack", s))
        db = new_session()
        outbox.enqueue(db, ch["id"], "test")
        db.commit()
        a, b = new_session(), new_session()
        row_a = a.scalars(select(NotifyDelivery)).one()
        row_b = b.scalars(select(NotifyDelivery)).one()
        now = utcnow()
        assert outbox._claim(a, row_a, now) is True
        assert outbox._claim(b, row_b, now) is False
        a.close()
        b.close()
        assert tick() == 0                                              # leased
        assert tick(now + timedelta(seconds=outbox.LEASE_SECONDS + 1)) == 1 and len(s.seen) == 1
        db.close()
    finally:
        s.close()


def test_fy_ntf_011_the_egress_rules_apply(owner, monkeypatch):
    """FY-NTF-011: outside the network a channel must use https to a public address; inside the network plain http to
    a private address is allowed; link-local and metadata addresses never; EGRESS_ALLOWED_HOSTS limits the hosts. The
    error names the field and never repeats the URL."""
    url = f"http://127.0.0.1:9/api/webhooks/1/{HOOK_TOKEN}"
    r = owner.post("/api/notify/channels", json={"name": "d", "kind": "discord", "secret": {"url": url}})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_setting" and r.json()["detail"]["field"] == "url"
    assert_no_secret(r.text)
    ch = add_channel(owner, "discord", name="lan", inside_network=True, secret={"url": url})
    assert ch["inside_network"] is True
    r = owner.post("/api/notify/channels", json={"name": "meta", "kind": "webhook", "inside_network": True,
                                                 "config": {"url": "http://169.254.169.254/latest"},
                                                 "secret": {"signing_secret": SIGNING_SECRET}})
    assert r.status_code == 201        # a literal address is checked when sending (as for providers)…
    sent = owner.post(f"/api/notify/channels/{r.json()['channel']['id']}/test").json()
    assert sent["ok"] is False and sent["code"] == "egress_refused" and "link-local" in sent["error"]
    monkeypatch.setenv("EGRESS_ALLOWED_HOSTS", "discord.com")
    get_settings.cache_clear()
    r = owner.post("/api/notify/channels", json={"name": "x", "kind": "slack",
                                                 "secret": {"url": f"https://hooks.slack.com/services/{HOOK_TOKEN}"}})
    assert r.status_code == 422 and "EGRESS_ALLOWED_HOSTS" in r.json()["detail"]["message"]


# ------------------------------------------------------------------ e-mail
@pytest.fixture()
def mail_host(monkeypatch, tmp_path):
    """mail.test resolves to 127.0.0.1; the stand-in's CA is trusted through EGRESS_CA_FILE."""
    ctx, ca = tls_material(tmp_path)

    async def resolver(host, port):
        return ["127.0.0.1"] if host == "mail.test" else ["203.0.113.9"]

    monkeypatch.setattr(egress, "resolver", resolver)
    monkeypatch.setenv("EGRESS_CA_FILE", str(ca))
    monkeypatch.setenv("PROVIDER_ALLOW_PRIVATE_HOSTS", "true")
    get_settings.cache_clear()
    return ctx


def email_body(port, security="starttls", **config):
    return {"config": {"host": "mail.test", "port": port, "security": security, "username": "alerts",
                       "sender": "forgeyard@example.org", "to": ["ops@example.org", "oncall@example.org"], **config},
            "secret": {"password": SMTP_PASSWORD}}


@pytest.mark.parametrize("security", ("starttls", "tls"))
def test_fy_ntf_012_email_over_starttls_and_tls(owner, mail_host, security, caplog):
    """FY-NTF-012: e-mail goes over STARTTLS or TLS from the first byte, the certificate verified against the mail
    server's name, signed in with the user and password; the subject is the title, the body in UTF-8 (zh-TW too).
    The password is in no answer, audit event or log line."""
    caplog.set_level(logging.DEBUG)
    sink = SmtpSink(mode=security, tls_ctx=mail_host)
    try:
        ch = add_channel(owner, "email", language="zh-TW", **email_body(sink.port, security))
        assert ch["secret_hints"] == {"password": "set"}
        r = owner.post(f"/api/notify/channels/{ch['id']}/test")
        assert r.json()["ok"] is True, r.text
        m = sink.messages[0]
        assert m["tls"] is True and m["user"] == "alerts" and m["to"] == ["ops@example.org", "oncall@example.org"]
        parsed = email.message_from_bytes(m["data"], policy=email.policy.default)
        assert parsed["Subject"] == "[Forgeyard] 測試訊息：通知管道「alerts」"
        assert "收到就代表這個通知管道可以正常使用" in parsed.get_content()
        assert_no_secret(r.text, owner.get("/api/notify/channels").text, caplog.text,
                         json.dumps([a.detail for a in audit_rows()]))
    finally:
        sink.close()


def test_fy_ntf_013_email_failures(owner, mail_host, tmp_path):
    """FY-NTF-013: a wrong password and a refused recipient are not retried; a 4xx at DATA is; a certificate for
    another name is refused (no message sent); a server without STARTTLS is not sent to in the clear; security none
    only inside the network."""
    sink = SmtpSink(tls_ctx=mail_host, users={"alerts": "another-password"})
    try:
        ch = add_channel(owner, "email", **email_body(sink.port))
        r = owner.post(f"/api/notify/channels/{ch['id']}/test").json()
        assert r["code"] == "auth_failed" and r["status"] == "dropped" and "535" in r["error"]
    finally:
        sink.close()
    sink = SmtpSink(tls_ctx=mail_host, refuse_rcpt=550)
    try:
        ch = add_channel(owner, "email", name="rcpt", **email_body(sink.port))
        r = owner.post(f"/api/notify/channels/{ch['id']}/test").json()
        assert r["code"] == "recipients_refused" and r["status"] == "dropped"
        sink.refuse_rcpt, sink.refuse_data = None, 451
        db = new_session()
        outbox.enqueue(db, ch["id"], "test")
        db.commit()
        db.close()
        assert tick() == 1 and deliveries()[-1].status == "failed" and "451" in deliveries()[-1].error
    finally:
        sink.close()
    other_ctx, _ = tls_material(tmp_path / "other", names=("elsewhere.test",), ips=())
    sink = SmtpSink(tls_ctx=other_ctx)
    try:
        ch = add_channel(owner, "email", name="name", **email_body(sink.port))
        r = owner.post(f"/api/notify/channels/{ch['id']}/test").json()
        assert r["code"] == "tls_failed" and sink.messages == []
    finally:
        sink.close()
    sink = SmtpSink(mode="none")
    try:
        ch = add_channel(owner, "email", name="plain", **email_body(sink.port))
        r = owner.post(f"/api/notify/channels/{ch['id']}/test").json()
        assert r["code"] == "no_starttls" and sink.messages == []
        r = owner.post("/api/notify/channels", json={"name": "open", "kind": "email", **email_body(sink.port, "none")})
        assert r.status_code == 422 and r.json()["detail"]["field"] == "security"
        ch = add_channel(owner, "email", name="relay", inside_network=True,
                         **email_body(sink.port, "none", username=None) | {"secret": {}})
        assert owner.post(f"/api/notify/channels/{ch['id']}/test").json()["ok"] is True
        assert sink.messages[0]["user"] is None
    finally:
        sink.close()


# ------------------------------------------------------------------ changing, deleting, the log
def test_fy_ntf_014_changing_a_channel(owner, private_ok):
    """FY-NTF-014: a change keeps the secrets not sent again, replaces one that is sent, removes an optional one sent
    empty, and refuses to remove a required one; the audit event names what changed, never a secret's value."""
    s = svc("ntfy")
    try:
        ch = add_channel(owner, "ntfy", **body_for("ntfy", s))
        cid = ch["id"]
        r = owner.patch(f"/api/notify/channels/{cid}", json={"language": "zh-TW", "config": {"server": s.base,
                                                                                             "topic": "other"}})
        assert r.status_code == 200 and r.json()["channel"]["secret_hints"] == {"token": "…" + NTFY_TOKEN[-4:]}
        assert r.json()["channel"]["config"]["topic"] == "other" and r.json()["channel"]["language"] == "zh-TW"
        r = owner.patch(f"/api/notify/channels/{cid}", json={"secret": {"token": ""}})
        assert r.json()["channel"]["secret_hints"] == {}
        r = owner.patch(f"/api/notify/channels/{cid}", json={"language": "fr"})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_language"
        pd = add_channel(owner, "pagerduty", name="pd", **body_for("pagerduty", s))
        r = owner.patch(f"/api/notify/channels/{pd['id']}", json={"secret": {"routing_key": ""}})
        assert r.status_code == 422 and r.json()["detail"]["field"] == "routing_key"
        r = owner.patch(f"/api/notify/channels/{pd['id']}", json={"secret": {"routing_key": "N3WKEY" + PD_KEY[6:]}})
        changed = [a for a in audit_rows() if a.action == "notify.channel_changed"]
        assert changed[0].detail["changes"]["config"] == ["topic"]
        assert changed[1].detail["changes"]["secrets"] == {"token": "removed"}
        assert changed[-1].detail["changes"]["secrets"] == {"routing_key": "replaced"}
        assert_no_secret(json.dumps([a.detail for a in audit_rows()]))
        assert owner.post("/api/notify/channels", json={"name": "pd", "kind": "slack",
                                                        "secret": {"url": "https://x.test/a"}}).status_code == 409
    finally:
        s.close()


def test_fy_ntf_015_settings_are_checked(owner):
    """FY-NTF-015: wrong settings are refused with the field: an unknown kind, a malformed Telegram token or chat, a
    LINE id that is not one, a short signing secret, a reserved webhook header, an e-mail address that is not one, an
    unknown setting."""
    cases = [
        ({"kind": "opsgenie"}, "kind"),
        ({"kind": "telegram", "config": {"chat_id": "1"}, "secret": {"bot_token": "nope"}}, "bot_token"),
        ({"kind": "telegram", "config": {"chat_id": "a b"}, "secret": {"bot_token": TELEGRAM_TOKEN}}, "chat_id"),
        ({"kind": "line", "config": {"to": ["Ubad"]}, "secret": {"access_token": "t"}}, "to"),
        ({"kind": "webhook", "config": {"url": "https://h.test/x"}, "secret": {"signing_secret": "short"}},
         "signing_secret"),
        ({"kind": "webhook", "config": {"url": "https://h.test/x"},
          "secret": {"signing_secret": SIGNING_SECRET, "headers": {"X-Forgeyard-Signature": "x"}}}, "headers"),
        ({"kind": "email", "config": {"host": "mail.test", "sender": "not-an-address", "to": ["a@b.org"]}}, "sender"),
        ({"kind": "discord", "config": {"colour": "red"}, "secret": {"url": "https://d.test/x"}}, "colour"),
        ({"kind": "slack", "secret": {"url": "https://d.test/x", "token": "t"}}, "token"),
    ]
    r = owner.post("/api/notify/channels", json={"name": "電子郵件（SMTP）", "kind": "slack",
                                                 "secret": {"url": "https://hooks.test/a"}})
    assert r.status_code == 201          # a name in any language
    for name in ("", " lead", "a\nb", "x" * 65):
        r = owner.post("/api/notify/channels", json={"name": name, "kind": "slack", "secret": {"url": "https://h.test/a"}})
        assert r.status_code == 422, repr(name)
    for body, field in cases:
        r = owner.post("/api/notify/channels", json={"name": "x", **body})
        assert r.status_code == 422 and r.json()["detail"]["field"] == field, (body, r.text)
        assert r.json()["detail"]["code"] == ("bad_kind" if field == "kind" else "bad_setting")


def test_fy_ntf_016_deleting_a_channel_takes_its_log(owner, private_ok):
    """FY-NTF-016: deleting a channel deletes its sent log (and nothing of another channel's), and is audited."""
    s = svc("slack")
    try:
        a = add_channel(owner, "slack", name="a", **body_for("slack", s))
        b = add_channel(owner, "slack", name="b", **body_for("slack", s))
        owner.post(f"/api/notify/channels/{a['id']}/test")
        owner.post(f"/api/notify/channels/{b['id']}/test")
        assert owner.delete(f"/api/notify/channels/{a['id']}").json() == {"ok": True}
        assert [d.channel_id for d in deliveries()] == [b["id"]]
        assert owner.delete(f"/api/notify/channels/{a['id']}").status_code == 404
        assert [x.action for x in audit_rows()].count("notify.channel_deleted") == 1
    finally:
        s.close()


def test_fy_ntf_017_the_sent_log_and_its_pruning(owner, private_ok):
    """FY-NTF-017: the sent log answers newest first with the channel's name, filters by channel and status, pages
    with `next_before`, counts by status; rows older than 30 days are deleted by the prune, newer ones kept."""
    s = svc("slack")
    try:
        a = add_channel(owner, "slack", name="a", **body_for("slack", s))
        b = add_channel(owner, "slack", name="b", **body_for("slack", s))
        for _ in range(3):
            owner.post(f"/api/notify/channels/{a['id']}/test")
        s.script = [(404, "no_service", {})]
        owner.post(f"/api/notify/channels/{b['id']}/test")
        page = owner.get("/api/notify/deliveries?limit=2").json()
        assert [d["channel"] for d in page["deliveries"]] == ["b", "a"] and page["next_before"]
        assert page["counts"] == {"pending": 0, "failed": 0, "sent": 3, "dropped": 1} and page["kept_days"] == 30
        rest = owner.get(f"/api/notify/deliveries?limit=2&before={page['next_before']}").json()
        assert len(rest["deliveries"]) == 2 and rest["next_before"] is None
        only = owner.get("/api/notify/deliveries?status=dropped").json()["deliveries"]
        assert len(only) == 1 and only[0]["error"].startswith("Slack refused the message (HTTP 404)")
        assert len(owner.get(f"/api/notify/deliveries?channel_id={a['id']}").json()["deliveries"]) == 3
        assert owner.get("/api/notify/deliveries?status=lost").status_code == 422
        db = new_session()
        first = db.scalars(select(NotifyDelivery).order_by(NotifyDelivery.id)).first()
        first.created_at = utcnow() - timedelta(days=31)
        db.commit()
        db.close()
        assert outbox.prune() == 1 and len(deliveries()) == 3
    finally:
        s.close()


def test_fy_ntf_018_a_channel_turned_off(owner, private_ok):
    """FY-NTF-018: a channel turned off sends nothing from the outbox (its due rows are dropped, saying why), while a
    test send still reaches it, to check it before turning it on."""
    s = svc("discord")
    try:
        ch = add_channel(owner, "discord", enabled=False, **body_for("discord", s))
        db = new_session()
        outbox.enqueue(db, ch["id"], "fire")
        db.commit()
        db.close()
        assert tick() == 0 and s.seen == []
        d = deliveries()[0]
        assert d.status == "dropped" and d.error == "The channel is turned off."
        assert owner.post(f"/api/notify/channels/{ch['id']}/test").json()["ok"] is True and len(s.seen) == 1
        assert [a.detail["ok"] for a in audit_rows() if a.action == "notify.channel_tested"] == [True]
    finally:
        s.close()


def test_fy_ntf_019_secrets_reset_turns_channels_off(owner, private_ok):
    """FY-NTF-019: `secrets reset` after a lost key drops the channels' secrets it cannot read and turns those channels
    off (they cannot send without them); the summary says how many."""
    from forgeyard.security import crypto, secrets_reset

    s = svc("slack")
    try:
        add_channel(owner, "slack", **body_for("slack", s))
        get_settings().secret_key_path.unlink()
        crypto.reset()
        out = secrets_reset.reset()
        assert out["notify_secrets"] == 1 and "1 notification channel(s)" in out["summary"]
        with get_engine().connect() as conn:
            row = conn.execute(text("SELECT secret, enabled FROM notify_channels")).one()
        assert row[0] is None and not row[1]
    finally:
        s.close()


def test_fy_ntf_020_nothing_is_sent_without_a_channel(owner, monkeypatch):
    """FY-NTF-020 (the safety fact of #191 PR 1): with no channel, the outbox sends nothing and writes nothing, and the
    gateway's code never reaches the notifications package (nothing on a request's path waits for it)."""
    calls = []
    monkeypatch.setattr(egress, "client", lambda: calls.append(1))
    assert tick() == 0 and calls == [] and deliveries() == []
    import ast
    from pathlib import Path

    import forgeyard.gateway as gw
    for path in Path(gw.__file__).parent.glob("*.py"):
        tree = ast.parse(path.read_text())
        names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names] + \
                [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        assert not any(m.startswith("forgeyard.notify") for m in names), path.name


def test_fy_ntf_021_test_messages_in_each_language(owner, private_ok):
    """FY-NTF-021: a channel's language decides its messages' language (English, Traditional Chinese)."""
    s = svc("slack")
    try:
        en = add_channel(owner, "slack", name="en", **body_for("slack", s))
        zh = add_channel(owner, "slack", name="zh", language="zh-TW", **body_for("slack", s))
        owner.post(f"/api/notify/channels/{en['id']}/test")
        owner.post(f"/api/notify/channels/{zh['id']}/test")
        assert "this channel works" in s.seen[0]["json"]["text"]
        assert "通知管道「zh」" in s.seen[1]["json"]["text"] and "測試訊息" in s.seen[1]["json"]["text"]
        assert owner.post("/api/notify/channels", json={"name": "fr", "kind": "slack", "language": "fr",
                                                        "secret": {"url": "https://x.test/a"}}).status_code == 422
    finally:
        s.close()


def test_fy_ntf_022_a_test_respects_the_cap(owner, private_ok):
    """FY-NTF-022: test sends count against the channel's cap: past it, the answer says when to try again and the
    service is not called."""
    s = svc("ntfy")
    try:
        ch = add_channel(owner, "ntfy", **body_for("ntfy", s))
        for _ in range(10):
            assert owner.post(f"/api/notify/channels/{ch['id']}/test").json()["ok"] is True
        r = owner.post(f"/api/notify/channels/{ch['id']}/test").json()
        assert r["ok"] is False and r["code"] == "rate_limited" and len(s.seen) == 10
        assert owner.post("/api/notify/channels/999/test").status_code == 404
    finally:
        s.close()


def test_fy_ntf_023_the_migration_adds_and_drops_three_tables(owner):
    """FY-NTF-023: 0026 adds notify_channels, notify_alerts and notify_deliveries; going down to 0025 drops them and
    the notify settings rows, and nothing else; up again brings them back empty."""
    from alembic import command

    from forgeyard.migrate import alembic_config, upgrade

    def tables():
        with get_engine().connect() as conn:
            return {r[0] for r in conn.execute(text(
                "SELECT name FROM sqlite_master WHERE type='table'" if conn.dialect.name == "sqlite" else
                "SELECT tablename FROM pg_tables WHERE schemaname='public'"))}

    before = tables()
    assert {"notify_channels", "notify_alerts", "notify_deliveries"} <= before
    db = new_session()
    db.execute(text("INSERT INTO server_settings (key, value, updated_at) VALUES ('notify.kinds', '{}', '2026-11-30')"))
    db.commit()
    db.close()
    with server_stopped(owner):
        cfg = alembic_config()
        with get_engine().begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "0025_request_log")
        # The batch tables (0027, 1.6.6) and the backup runs (0031, 1.7.0) come with later migrations.
        assert tables() == before - {"notify_channels", "notify_alerts", "notify_deliveries", "batch_files", "batches",
                                     "backup_runs", "node_teams", "datasets", "training_jobs", "training_events"}
        with get_engine().connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM server_settings WHERE key LIKE 'notify.%'")).scalar() == 0
        upgrade()
    assert tables() == before
    assert owner.get("/api/notify/channels").json()["channels"] == []


# ------------------------------------------------------------------ signing
def test_fy_sign_001_the_signature_test_vector():
    """FY-SIGN-001: the shared test vector (the same in the enterprise export's tests and in the guide): secret
    `fy-test-secret-0123456789abcdef`, timestamp `1764460800`, body `{"schema":1,"kind":"test"}`."""
    body = b'{"schema":1,"kind":"test"}'
    want = "sha256=926f0905b24f40364515db642c9f4091306f5fae3410aecc1b0048ebfdc46f57"
    assert signing.signature("fy-test-secret-0123456789abcdef", "1764460800", body) == want
    assert signing.headers("fy-test-secret-0123456789abcdef", body, now=1764460800.9) == {
        "X-Forgeyard-Timestamp": "1764460800", "X-Forgeyard-Signature": want}


def test_fy_sign_002_redaction():
    """FY-SIGN-002: what a service answers is stored without the channel's secrets and with every URL cut to its
    host."""
    out = senders.redact(f"bad token {TELEGRAM_TOKEN} at https://user:pw@api.example/bot{TELEGRAM_TOKEN}/x?k=1",
                         [TELEGRAM_TOKEN])
    assert out == "bad token [secret] at https://api.example/…"


def test_fy_ntf_024_each_kind_links_to_its_guide_section():
    """FY-NTF-024: the console's "How to get these values" link of every kind lands on a section of the guide's
    Notifications page that exists in both languages, and every kind the server knows has one."""
    import re
    from pathlib import Path

    from forgeyard import guide
    from forgeyard.notify import channels

    page = (Path(__file__).resolve().parent.parent / "web" / "src" / "pages" / "Notifications.tsx").read_text()
    block = re.search(r"GUIDE_ANCHOR: Record<ChannelKind, string> = \{(.*?)\};", page, re.S).group(1)
    anchors = dict(re.findall(r"(\w+): \"([a-z-]+)\"", block))
    assert set(anchors) == set(channels.KINDS)
    for lang in guide.LANGUAGES:
        ids = set(re.findall(r'<h[1-6] id="([^"]+)"', guide.page(lang, "notifications")["html"]))
        assert set(anchors.values()) <= ids, (lang, set(anchors.values()) - ids)


def test_fy_ntf_025_names_in_messages_cannot_ping_anyone(owner, private_ok):
    """FY-NTF-025: a name in a message cannot become a mention: Slack gets `<`, `>` and `&` escaped (no <!channel>),
    Discord is told to parse no mentions (no @everyone)."""
    s, d = svc("slack"), svc("discord")
    try:
        sl = add_channel(owner, "slack", name="<!channel> & co", **body_for("slack", s))
        dc = add_channel(owner, "discord", name="@everyone", **body_for("discord", d))
        owner.post(f"/api/notify/channels/{sl['id']}/test")
        owner.post(f"/api/notify/channels/{dc['id']}/test")
        text = s.seen[0]["json"]["text"]
        assert "&lt;!channel&gt; &amp; co" in text and "<!channel>" not in text
        assert d.seen[0]["json"]["allowed_mentions"] == {"parse": []}
    finally:
        s.close()
        d.close()
