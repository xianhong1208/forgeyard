"""The notify group of scripts/accept_all.py (1.6.4, #191): notifications end to end, against local stand-ins.

No real service is called. The group starts, on this computer (`--notify-host`, default 127.0.0.1: run the script on
the server's computer, or give an address of this one the server reaches):

- one small HTTP receiver that answers like Discord, Slack, Telegram, LINE, Microsoft Teams, ntfy, PagerDuty and a
  signed webhook, and takes the heartbeat ping;
- an SMTP sink (asyncio streams, no TLS: the channel is marked inside your network).

Then it makes ten channels on the server, all "inside your network", each taking only the kinds it checks
(machine.offline, deployment.failing, budget.80, budget.100), half in English and half in Traditional Chinese: one of
each kind and a second webhook with a daily quiet window around now. And it checks:

1. secrets are write-only: no answer of the channel list and no audit event holds a token;
2. a test message to each channel arrives with the service's shape, in the channel's language (PagerDuty: a trigger
   and its resolve; the webhook: the signature verifies with the guide's recipe: HMAC-SHA256 over "<timestamp>.<body>");
3. with --cpu-machine: a CPU deployment of the models group's Qwen3-1.7B GGUF whose catalog entry passes llama-server
   an argument it does not know, so it crash-loops: deployment.failing reaches every channel in its language, and once
   the deployment is deleted the resolved message follows (its kind waits 5 minutes);
4. with --cloud-provider (an outside, priced one): a throwaway key makes one request to the provider (CLOUD_PROMPT),
   gets a budget just above what it spent, and the next request is refused: budget.80 and budget.100 fire;
5. with --stoppable-agent and its --agent-stop / --agent-start commands (as the scale group): the machine's agent is
   stopped; its machine.offline alert is muted while it is pending (POST /api/notify/alerts/<id>/mute, audited) and
   nothing is sent when it fires; unmuted, the firing message goes out; the agent is started again and the resolved
   message follows, each in the channel's language;
6. quiet hours: errors reach the quiet channel at once; warnings wait there as a digest row due at the window's end;
7. the sent log (GET /api/notify/deliveries) has a sent row for every message that arrived, and nothing failed;
8. the heartbeat ping (when the server has none set): a GET reaches its stand-in every 60 seconds;
9. the server's own channels (an admin's Discord, say) are as they were: never turned off, changed or deleted.

The server's own channels get the alerts this group causes too (the machine offline, the failing deployment, the
budget): that is expected, and the how-to says so. Everything the group made is removed at the end: its channels
(with their sent log), the deployment and its catalog entry, the key and its route, the heartbeat URL; the agent is
started again if it is still stopped. A kind the server has turned off is not turned on (that would alert its own
channels about everything of that kind): the parts that need it are skipped, saying so.
"""

from __future__ import annotations

import asyncio
import email
import email.policy
import hashlib
import hmac
import http.server
import json
import re
import secrets
import socket
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import accept_all as A  # noqa: E402

WANTED = ("machine.offline", "deployment.failing", "budget.80", "budget.100")
# label, channel kind, language
CHANNELS = (("discord", "discord", "en"), ("slack", "slack", "zh-TW"), ("telegram", "telegram", "en"),
            ("line", "line", "zh-TW"), ("teams", "teams", "en"), ("email", "email", "zh-TW"),
            ("webhook", "webhook", "en"), ("ntfy", "ntfy", "zh-TW"), ("pagerduty", "pagerduty", "en"),
            ("quiet", "webhook", "zh-TW"))
QUIET = "quiet"
# A firing alert reaches the channels within the evaluator's round (15 s), the 30-second grouping wait and the
# sender's round (2 s); this leaves 3 rounds of margin on a busy server.
SETTLE = 90.0
SIGNATURE_AGE = 300           # the guide's receiver refuses a timestamp further off than this (a replay)
HEARTBEAT_EVERY = 60.0
HEARTBEAT_SLACK = 10.0        # the ping's period may move by this much (an event loop busy for a moment)
CRASH_ARG = "--accept-no-such-flag"
FAILING_CLEAR = 300.0         # deployment.failing resolves after its condition has been gone this long (its clear_wait)
CJK = re.compile(r"[　-〿一-鿿＀-￯]")
EVENTS = (("repeat", ("STILL FIRING", "仍在發生")), ("fire", ("FIRING", "警示")), ("resolve", ("RESOLVED", "已解除")),
          ("flapping", ("FLAPPING", "狀態反覆變動")), ("test", ("Test message", "測試訊息")),
          ("digest", ("Quiet hours summary", "勿擾時段摘要")))


# ------------------------------------------------------------------ the stand-ins
@dataclass
class Hit:
    """One request a stand-in got (an e-mail is one too: route "email", its envelope in `headers`)."""
    at: float
    route: str
    slot: str
    method: str
    path: str
    headers: dict
    body: bytes

    @property
    def json(self):
        try:
            return json.loads(self.body or b"null")
        except ValueError:
            return None


# What each service answers a message it took (Discord and Teams send no body; Slack a plain "ok").
ANSWERS = {
    "discord": (204, None), "slack": (200, b"ok"), "telegram": (200, {"ok": True, "result": {"message_id": 1}}),
    "line": (200, {"sentMessages": [{"id": "1"}]}), "teams": (202, None), "ntfy": (200, {"id": "x", "event": "message"}),
    "pagerduty": (202, {"status": "success", "message": "Event processed"}), "webhook": (200, {"ok": True}),
    "heartbeat": (200, b"OK"),
}


class StandIns:
    """The HTTP receiver and the SMTP sink, each on a free port of `host`, in threads of this process. Paths are
    /<route>/<slot>/…: the route says which service to answer as, the slot which channel it is."""

    def __init__(self, host: str = "127.0.0.1"):
        self.host = host
        self.hits: list[Hit] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _answer(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size) if size else b""
                parts = self.path.split("?", 1)[0].split("/")
                route, slot = (parts[1], parts[2]) if len(parts) > 2 else ("", "")
                if route not in ANSWERS:
                    status, answer = 404, {"message": "Unknown"}
                else:
                    outer.record(Hit(time.time(), route, slot, self.command, self.path,
                                     {k.lower(): v for k, v in self.headers.items()}, body))
                    status, answer = ANSWERS[route]
                    if route == "pagerduty" and isinstance(answer, dict):
                        try:
                            answer = {**answer, "dedup_key": json.loads(body).get("dedup_key")}
                        except (ValueError, AttributeError):
                            pass
                data = answer if isinstance(answer, bytes) else json.dumps(answer).encode() if answer is not None else b""
                self.send_response(status)
                if data:
                    self.send_header("Content-Type", "text/plain" if isinstance(answer, bytes) else "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if data:
                    self.wfile.write(data)

            do_GET = do_POST = _answer

            def log_message(self, *args) -> None:   # quiet: the run prints its own lines
                pass

        family = socket.AF_INET6 if ":" in host else socket.AF_INET

        class Server(http.server.ThreadingHTTPServer):
            address_family = family
            daemon_threads = True

        self.http = Server((host, 0), Handler)
        threading.Thread(target=self.http.serve_forever, name="notify-stand-in", daemon=True).start()
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()
        self.smtp_port = 0

        def smtp_thread() -> None:
            asyncio.set_event_loop(self.loop)

            async def start() -> None:
                self._smtp = await asyncio.start_server(self._smtp_client, host, 0)
                self.smtp_port = self._smtp.sockets[0].getsockname()[1]
                ready.set()

            self.loop.run_until_complete(start())
            self.loop.run_forever()

        threading.Thread(target=smtp_thread, name="notify-smtp-sink", daemon=True).start()
        ready.wait(10)

    # -- what came in
    def record(self, hit: Hit) -> None:
        with self.lock:
            self.hits.append(hit)

    def got(self, route: Optional[str] = None, slot: Optional[str] = None, since: float = 0.0) -> list[Hit]:
        with self.lock:
            return [h for h in self.hits if (route is None or h.route == route) and (slot is None or h.slot == slot)
                    and h.at >= since]

    @property
    def base(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.http.server_address[1]}"

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()

        async def stop() -> None:
            self._smtp.close()
            await self._smtp.wait_closed()

        try:
            asyncio.run_coroutine_threadsafe(stop(), self.loop).result(10)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)

    # -- the SMTP sink: EHLO/HELO, MAIL, RCPT, DATA, RSET, NOOP, QUIT; no TLS, no AUTH
    async def _smtp_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        def say(line: str) -> None:
            writer.write(line.encode() + b"\r\n")

        sender, rcpts = "", []
        say("220 accept-sink ESMTP")
        try:
            while True:
                line = await asyncio.wait_for(reader.readline(), 60)
                if not line:
                    break
                cmd = line.decode("utf-8", "replace").strip()
                verb = cmd.split(" ", 1)[0].upper()
                if verb == "EHLO":
                    say("250-accept-sink")
                    say("250 8BITMIME")
                elif verb in ("HELO", "NOOP"):
                    say("250 OK")
                elif verb == "MAIL":
                    sender, rcpts = _angle(cmd), []
                    say("250 OK")
                elif verb == "RCPT":
                    rcpts.append(_angle(cmd))
                    say("250 OK")
                elif verb == "RSET":
                    sender, rcpts = "", []
                    say("250 OK")
                elif verb == "DATA":
                    say("354 End data with <CR><LF>.<CR><LF>")
                    await writer.drain()
                    data = bytearray()
                    while True:
                        row = await asyncio.wait_for(reader.readline(), 60)
                        if not row or row in (b".\r\n", b".\n"):
                            break
                        data += row[1:] if row.startswith(b"..") else row
                    slot = next((m.group(1) for r in rcpts for m in [re.search(r"\+([0-9a-f]+)@", r)] if m), "")
                    self.record(Hit(time.time(), "email", slot, "SMTP", "", {"from": sender, "to": list(rcpts)},
                                    bytes(data)))
                    sender, rcpts = "", []
                    say("250 OK: queued")
                elif verb == "QUIT":
                    say("221 Bye")
                    await writer.drain()
                    break
                else:
                    say("502 Command not implemented")
                await writer.drain()
        except (asyncio.TimeoutError, ConnectionError):
            pass
        finally:
            writer.close()


def _angle(cmd: str) -> str:
    m = re.search(r"<([^>]*)>", cmd)
    return m.group(1) if m else cmd.split(":", 1)[-1].strip()


# ------------------------------------------------------------------ the channels
@dataclass
class Chan:
    label: str
    kind: str
    language: str
    slot: str                                 # in the paths (and the e-mail address) of this channel only
    config: dict
    secret: dict
    tokens: list                              # every secret string: never in an answer or the audit log
    id: int = 0
    name: str = ""


def make_chan(label: str, kind: str, language: str, base: str, smtp_host: str, smtp_port: int) -> Chan:
    slot = secrets.token_hex(12)
    token = secrets.token_hex(16)
    config: dict = {}
    secret: dict = {}
    if kind == "discord":
        secret["url"] = f"{base}/discord/{slot}/api/webhooks/1234567890/{token}"
    elif kind == "slack":
        secret["url"] = f"{base}/slack/{slot}/services/T0/B0/{token}"
    elif kind == "teams":
        secret["url"] = f"{base}/teams/{slot}/workflows/{token}/triggers/manual/paths/invoke"
    elif kind == "telegram":
        secret["bot_token"] = f"123456789:{token}"
        config.update(chat_id="-1001234567890", api_url=f"{base}/telegram/{slot}")
    elif kind == "line":
        secret["access_token"] = token
        config.update(to=["U" + secrets.token_hex(16)], api_url=f"{base}/line/{slot}")
    elif kind == "email":
        config.update(host=smtp_host, port=smtp_port, security="none", sender="forgeyard@example.org",
                      to=[f"ops+{slot}@example.org"])
    elif kind == "webhook":
        secret.update(signing_secret=token, headers={"X-Accept-Check": secrets.token_hex(16)})
        config["url"] = f"{base}/webhook/{slot}"
    elif kind == "ntfy":
        secret["token"] = token
        config.update(server=f"{base}/ntfy/{slot}", topic=f"accept-{slot[:8]}")
    elif kind == "pagerduty":
        secret["routing_key"] = token
        config["api_url"] = f"{base}/pagerduty/{slot}/v2/enqueue"
    tokens = [v for v in secret.values() if isinstance(v, str)] + [v for h in secret.values() if isinstance(h, dict)
                                                                    for v in h.values()]
    return Chan(label, kind, language, slot, config, secret, tokens)


def route_of(chan: Chan) -> str:
    return "email" if chan.kind == "email" else chan.kind


# ------------------------------------------------------------------ what a channel got
@dataclass
class Got:
    """One message as its channel got it: the title and text in it, what it is, and anything wrong with its shape."""
    hit: Hit
    title: str = ""
    text: str = ""
    event: str = "unknown"            # test | fire | resolve | repeat | flapping | digest
    key: str = ""                     # PagerDuty's dedup_key, the webhook's id
    problems: list = field(default_factory=list)

    @property
    def language(self) -> str:
        return "zh-TW" if CJK.search(self.title) else "en"


def event_of(title: str) -> str:
    t = title.removeprefix("[Forgeyard] ")
    for event, words in EVENTS:
        if any(t.startswith(w) for w in words):
            return event
    return "unknown"


def _plain(text: str) -> tuple[str, str]:
    lines = (text or "").split("\n")
    return lines[0], "\n".join(lines[1:])


def signature_problem(secret: str, headers: dict, body: bytes, now: Optional[float] = None) -> Optional[str]:
    """The guide's check of a webhook's signature: HMAC-SHA256 with the shared secret over "<timestamp>." and the raw
    body, compared in constant time, the timestamp within 5 minutes. None when it holds."""
    stamp, got = headers.get("x-forgeyard-timestamp"), headers.get("x-forgeyard-signature")
    if not stamp or not got:
        return "no X-Forgeyard-Timestamp / X-Forgeyard-Signature header"
    want = "sha256=" + hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, got):
        return "the signature does not verify"
    try:
        if abs((time.time() if now is None else now) - int(stamp)) > SIGNATURE_AGE:
            return f"the timestamp {stamp} is more than {SIGNATURE_AGE} s off"
    except ValueError:
        return f"the timestamp {stamp!r} is not a number"
    return None


def read(chan: Chan, hit: Hit) -> Got:
    """A request (or an e-mail) the stand-ins got for `chan`, read the way the service reads it."""
    g = Got(hit)
    p = g.problems
    body = hit.json
    if chan.kind != "email" and (hit.method != "POST" or not isinstance(body, dict)):
        p.append(f"{hit.method} with {'a JSON object' if isinstance(body, dict) else 'no JSON object'}")
        return g
    if chan.kind == "discord":
        content = body.get("content")
        if not isinstance(content, str) or not 0 < len(content) <= 2000:
            p.append("content: not 1 to 2,000 characters")
        if body.get("allowed_mentions") != {"parse": []}:
            p.append(f"allowed_mentions {body.get('allowed_mentions')!r}: a message could ping people")
        g.title, g.text = _plain(content if isinstance(content, str) else "")
    elif chan.kind == "slack":
        title, g.text = _plain(body.get("text") if isinstance(body.get("text"), str) else "")
        if not (title.startswith("*") and title.endswith("*")):
            p.append("the first line is not bold (*…*)")
        g.title = title.strip("*").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    elif chan.kind == "telegram":
        if not hit.path.endswith(f"/bot{chan.secret['bot_token']}/sendMessage"):
            p.append("not POST …/bot<token>/sendMessage")
        if body.get("chat_id") != chan.config["chat_id"]:
            p.append(f"chat_id {body.get('chat_id')!r}")
        if "parse_mode" in body:
            p.append("a parse_mode: names would need escaping")
        g.title, g.text = _plain(body.get("text") if isinstance(body.get("text"), str) else "")
    elif chan.kind == "line":
        if not hit.path.endswith("/v2/bot/message/multicast"):
            p.append("not POST /v2/bot/message/multicast")
        if hit.headers.get("authorization") != f"Bearer {chan.secret['access_token']}":
            p.append("no Bearer access token")
        try:
            uuid.UUID(hit.headers.get("x-line-retry-key") or "")
        except ValueError:
            p.append("no X-Line-Retry-Key")
        msgs = body.get("messages")
        if body.get("to") != chan.config["to"] or not (isinstance(msgs, list) and len(msgs) == 1
                                                         and msgs[0].get("type") == "text"):
            p.append("not one text message to the user ids")
        g.title, g.text = _plain(msgs[0].get("text", "") if isinstance(msgs, list) and msgs else "")
    elif chan.kind == "teams":
        att = body.get("attachments") if isinstance(body.get("attachments"), list) else []
        card = att[0].get("content") if att and isinstance(att[0], dict) else None
        if body.get("type") != "message" or not att or att[0].get("contentType") != "application/vnd.microsoft.card.adaptive" \
                or not isinstance(card, dict) or card.get("type") != "AdaptiveCard":
            p.append("not a message with an Adaptive Card")
        blocks = card.get("body") if isinstance(card, dict) and isinstance(card.get("body"), list) else []
        g.title = str(blocks[0].get("text", "")) if blocks else ""
        g.text = str(blocks[1].get("text", "")) if len(blocks) > 1 else ""
    elif chan.kind == "ntfy":
        if hit.path != f"/ntfy/{chan.slot}/":
            p.append(f"not POST to the server's root ({hit.path})")
        if body.get("topic") != chan.config["topic"]:
            p.append(f"topic {body.get('topic')!r}")
        if hit.headers.get("authorization") != f"Bearer {chan.secret['token']}":
            p.append("no Bearer token")
        if not isinstance(body.get("priority"), int) or not 1 <= body["priority"] <= 5:
            p.append(f"priority {body.get('priority')!r}")
        g.title, g.text = str(body.get("title", "")), str(body.get("message", ""))
    elif chan.kind == "pagerduty":
        g.key = str(body.get("dedup_key") or "")
        if body.get("routing_key") != chan.secret["routing_key"] or not g.key:
            p.append("no routing_key or dedup_key")
        if body.get("event_action") == "resolve":
            g.event = "resolve"
            return g
        pl = body.get("payload") if isinstance(body.get("payload"), dict) else {}
        if body.get("event_action") != "trigger" or not pl.get("summary") or not pl.get("source") \
                or pl.get("severity") not in ("critical", "error", "warning", "info"):
            p.append("not a trigger with summary, source and severity")
        g.title, g.text = str(pl.get("summary", "")), str((pl.get("custom_details") or {}).get("text", ""))
    elif chan.kind == "webhook":
        why = signature_problem(chan.secret["signing_secret"], hit.headers, hit.body)
        if why:
            p.append(why)
        for name, value in chan.secret["headers"].items():
            if hit.headers.get(name.lower()) != value:
                p.append(f"the header {name} is missing")
        if body.get("schema") != 1 or not all(isinstance(body.get(k), str) for k in ("id", "kind", "state", "title", "at")):
            p.append("not schema 1 with id, kind, state, title and at")
        g.title, g.text, g.key = str(body.get("title", "")), str(body.get("text", "")), str(body.get("id", ""))
    elif chan.kind == "email":
        mail = email.message_from_bytes(hit.body, policy=email.policy.default)
        if hit.headers.get("from") != chan.config["sender"] or hit.headers.get("to") != chan.config["to"]:
            p.append(f"envelope {hit.headers.get('from')} -> {hit.headers.get('to')}")
        g.title = str(mail.get("Subject") or "")
        part = mail.get_body(("plain",))
        g.text = part.get_content() if part is not None else ""
        if not g.title:
            p.append("no Subject")
    if g.event == "unknown":
        g.event = event_of(g.title)
    return g


def received(s: StandIns, chan: Chan, since: float = 0.0) -> list[Got]:
    return [read(chan, h) for h in s.got(route_of(chan), chan.slot, since)]


def names(name: str) -> re.Pattern:
    """`name` as a whole word in a message (gpu-2, not gpu-20)."""
    return re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])")


def about(messages: list[Got], event: str, name: str, since: float = 0.0, also: str = "",
          besides: tuple = ()) -> Optional[Got]:
    """The first message of `event` that came at `since` or later and names `name` (in its title, or a line of a
    grouped message's text), and has `also` in it; a PagerDuty resolve has no text: it is the one whose dedup_key a
    matching trigger had (that trigger may have come before `since`). `besides`: messages already matched to another
    alert about the same name (a key's 80 % and 100 % alerts both name the key)."""
    pat = names(name)
    later = [m for m in messages if (m.hit is None or m.hit.at >= since) and all(m.hit is not b.hit for b in besides)
             and also in m.title + "\n" + m.text]
    if event == "resolve" and any(m.hit is not None and m.hit.route == "pagerduty" for m in messages):
        keys = {m.key for m in messages if m.event == "fire" and pat.search(m.title)}
        return next((m for m in later if m.event == "resolve" and m.key in keys), None)
    return next((m for m in later if m.event == event and pat.search(m.title + "\n" + m.text)), None)


def sent_messages(rows: list[dict]) -> int:
    """How many messages the sent log stands for: the rows one message carried (alerts grouped, a digest) were
    marked sent at the same moment."""
    return len({(r["event"], r["sent_at"]) for r in rows if r["status"] == "sent"})


def quiet_window(now: datetime) -> dict:
    """A daily window from an hour ago to 90 minutes from now (UTC), so it holds for the whole run."""
    start, end = now - timedelta(hours=1), now + timedelta(minutes=90)
    return {"start": start.strftime("%H:%M"), "end": end.strftime("%H:%M"), "tz": "UTC"}


def window_end(quiet: dict, now: datetime) -> datetime:
    h, m = (int(x) for x in quiet["end"].split(":"))
    end = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return end if end > now else end + timedelta(days=1)


def ping_gaps(times: list[float]) -> list[float]:
    return [round(b - a, 1) for a, b in zip(times, times[1:])]


# ------------------------------------------------------------------ the run
class Notify:
    def __init__(self, run):
        self.run = run
        self.a = run.args
        self.c = run.admin
        self.s: Optional[StandIns] = None
        self.chans: dict[str, Chan] = {}
        self.kinds: dict[str, dict] = {}
        self.fired: list[dict] = []          # our alerts that fired: {"alert", "expect": labels that got it}
        self.started = time.time()

    def check(self, name: str, ok, detail="") -> bool:
        return self.run.check(name, ok, detail)

    def skip(self, name: str, reason: str) -> None:
        self.run.skip(name, reason)

    # -- helpers
    def alerts(self, everything: bool = False) -> list[dict]:
        return self.c.ok("GET", "/api/notify/alerts" + ("?state=all" if everything else ""))["alerts"]

    def alert(self, key: str, everything: bool = True) -> Optional[dict]:
        return next((x for x in self.alerts(everything) if x["key"] == key), None)

    def kind_on(self, kind: str) -> Optional[str]:
        """None when the kind is on; else why the part that needs it is skipped."""
        k = self.kinds.get(kind)
        if k is None:
            return f"the server has no event kind {kind}"
        if not k["on"]:
            return (f"the server has {kind} turned off; the group does not turn it on (the server's own channels "
                    "would get every alert of that kind)")
        return None

    def ours(self) -> list[Chan]:
        return list(self.chans.values())

    def expected(self, severity: str) -> list[Chan]:
        """The channels a fire or resolve message reaches at once: all, but the quiet one holds what is not an error."""
        return [c for c in self.ours() if c.label != QUIET or severity == "error"]

    def wait_for(self, what: str, chans: list[Chan], event: str, name: str, timeout: float,
                 since: float, also: str = "", besides: Optional[dict] = None) -> dict[str, Optional[Got]]:
        found: dict[str, Optional[Got]] = {}

        def poll():
            for c in chans:
                if found.get(c.label) is None:
                    other = (besides or {}).get(c.label)
                    found[c.label] = about(received(self.s, c), event, name, since, also,
                                           (other,) if other is not None else ())
            left = [c.label for c in chans if found.get(c.label) is None]
            return not left, ("waiting for " + ", ".join(left)) if left else "all arrived"

        try:
            self.run.wait(what, poll, timeout, every=3)
        except A.Fail:
            pass
        return found

    def judge(self, name: str, chans: list[Chan], found: dict[str, Optional[Got]], language: bool = True) -> bool:
        """One check: every channel got its message, in its language (a PagerDuty resolve has no text), with its
        service's shape."""
        wrong = []
        for c in chans:
            g = found.get(c.label)
            if g is None:
                wrong.append(f"{c.label}: nothing")
                continue
            if g.problems:
                wrong.append(f"{c.label}: {'; '.join(g.problems)}")
            if language and not (c.kind == "pagerduty" and g.event == "resolve") and g.language != c.language:
                wrong.append(f"{c.label}: in {g.language}, not {c.language} ({g.title[:60]!r})")
        sample = next((g.title for c in chans for g in [found.get(c.label)] if g and c.language == "zh-TW"), "")
        return self.check(name, not wrong, "; ".join(wrong) if wrong else
                          f"{len(chans)} channels, each in its language, e.g. {sample[:80]!r}")

    # -- the parts
    def setup(self) -> bool:
        a, c = self.a, self.c
        self.kinds = {k["kind"]: k for k in c.ok("GET", "/api/notify/kinds")["kinds"]}
        self.theirs = {x["id"]: theirs_view(x) for x in c.ok("GET", "/api/notify/channels")["channels"]}
        self.s = StandIns(a.notify_host)
        self.run.cleanup.add("the notify group's stand-ins", self.s.close)
        log_note = f"stand-ins at {self.s.base} and smtp://{a.notify_host}:{self.s.smtp_port}"
        A.log(log_note)
        now = datetime.now(timezone.utc)
        self.quiet = quiet_window(now)
        for label, kind, language in CHANNELS:
            ch = make_chan(label, kind, language, self.s.base, a.notify_host, self.s.smtp_port)
            ch.name = self.run.name(f"notify-{label}")
            body = {"name": ch.name, "kind": kind, "language": language, "inside_network": True,
                    "config": ch.config, "secret": ch.secret, "kinds": list(WANTED)}
            if label == QUIET:
                body["quiet"] = self.quiet
            r = c.request("POST", "/api/notify/channels", body)
            if r.status != 201:
                self.check(f"channel {label} ({kind}) is made", False, f"{r.status} {r.code()}: {A.why(r)}")
                return False
            ch.id = r.data["channel"]["id"]
            self.run.cleanup.add(f"channel {ch.name}", A.delete, c, f"/api/notify/channels/{ch.id}")
            self.chans[label] = ch
        listed = c.request("GET", "/api/notify/channels").text
        events = c.ok("GET", "/api/audit?action=notify.channel_created&limit=50")["events"]
        shown = json.dumps([e for e in events if any(e.get("target") == x.name for x in self.ours())])
        leaked = [f"{x.label}" for x in self.ours() for t in x.tokens if t in listed or t in shown]
        self.check(f"{len(self.chans)} channels made (all nine kinds, a quiet one); their secrets are write-only: in no "
                   "answer and no audit event", not leaked and len(events) > 0,
                   f"secrets shown for: {', '.join(leaked)}" if leaked else
                   f"{sum(len(x.tokens) for x in self.ours())} secrets, hints only")
        return True

    def tests(self) -> None:
        since = time.time()
        bad, sig = [], []
        for ch in self.ours():
            r = self.c.request("POST", f"/api/notify/channels/{ch.id}/test", timeout=60)
            if r.status != 200 or not (r.data or {}).get("ok"):
                bad.append(f"{ch.label}: {r.status} {(r.data or {}).get('code')} {(r.data or {}).get('error') or ''}"[:160])
                continue
            msgs = received(self.s, ch, since)
            want = 2 if ch.kind == "pagerduty" else 1
            if len(msgs) != want:
                bad.append(f"{ch.label}: {len(msgs)} requests, not {want}")
                continue
            first = msgs[0]
            if first.problems:
                bad.append(f"{ch.label}: {'; '.join(first.problems)}")
            if first.event != "test" or first.language != ch.language:
                bad.append(f"{ch.label}: {first.event} in {first.language} ({first.title[:50]!r})")
            if ch.kind == "pagerduty" and not (msgs[1].event == "resolve" and msgs[1].key == first.key):
                bad.append("pagerduty: the test's trigger is not resolved with its dedup_key")
            if ch.kind == "webhook":
                sig.append(ch.label)
        self.check("a test message reaches each channel with its service's shape, in the channel's language "
                   "(PagerDuty: trigger then resolve; the webhooks' signatures verify)", not bad,
                   "; ".join(bad) if bad else f"{len(self.chans)} channels; signed: {', '.join(sig)}")

    def heartbeat_start(self) -> bool:
        hb = self.c.ok("GET", "/api/notify/heartbeat")["heartbeat"]
        if hb.get("set"):
            self.skip("the heartbeat ping reaches its stand-in every 60 s", "the server already has a heartbeat URL; the "
                      "group does not replace it (the URL is never shown, so it could not be put back)")
            return False
        self.hb_slot = secrets.token_hex(12)
        self.c.ok("PUT", "/api/notify/heartbeat", {"url": f"{self.s.base}/heartbeat/{self.hb_slot}/{secrets.token_hex(8)}",
                                                    "inside_network": True})
        self.run.cleanup.add("the heartbeat URL", self.c.ok, "DELETE", "/api/notify/heartbeat")
        return True

    def heartbeat_check(self) -> None:
        def pings():
            times = [h.at for h in self.s.got("heartbeat", self.hb_slot) if h.method == "GET"]
            return len(times) >= 3, f"{len(times)} pings"

        try:
            self.run.wait("three heartbeat pings", pings, 4 * HEARTBEAT_EVERY, every=5)
        except A.Fail:
            pass
        times = [h.at for h in self.s.got("heartbeat", self.hb_slot) if h.method == "GET"]
        gaps = ping_gaps(times)
        hb = self.c.ok("GET", "/api/notify/heartbeat")["heartbeat"]
        # timing: a ping a minute; 10 s either way tells "every 60 s" from "every 15 s" or "every 2 minutes".
        ok = len(times) >= 3 and all(abs(g - HEARTBEAT_EVERY) <= HEARTBEAT_SLACK for g in gaps) and hb.get("last_ok_at")
        self.check("the heartbeat ping reaches its stand-in every 60 s (a GET; the URL never shown)",
                   ok and self.hb_slot not in json.dumps(hb), f"{len(times)} pings, gaps {gaps} s; hint {hb.get('hint')}")

    def crash_loop(self) -> Optional[dict]:
        """Part 3, first half: a deployment that crash-loops fires deployment.failing. Returns what the second half
        needs, after the deployment is deleted."""
        name = "deployment.failing: a crash-looping CPU deployment reaches every channel, in its language"
        m = self.run.machine("cpu")
        why = (None if m else "no --cpu-machine given") or self.kind_on("deployment.failing")
        if why:
            self.skip(name, why)
            return None
        # The models group's GGUF (in the machine's cache after a regression), under a catalog entry of its own that
        # adds the argument. (The relay group's 26 MB GGUF cannot be deployed: it knows 128 tokens of context and the
        # llama-cpp recipe takes 256 at least.)
        cpu = A.MODELS[0]
        spec = {"model": self.run.name("crash-gguf"), "source": cpu["source"], "file": cpu["file"], "task": "chat",
                "engine_args": {"llama-cpp": [CRASH_ARG]}}
        A.ensure_model(self.run, spec)
        d = A.deploy(self.run, "crashloop", {**spec, "recipe": "llama-cpp", "device": "cpu",
                                             "params": {"gpus": 0, "context": 1024, "concurrency": 1, "threads": 2}}, m)
        if d is None:
            return None
        dep = d["deployment"]
        key = f"deployment.failing@deployment:{dep['id']}"
        since = time.time()

        def firing():
            al = self.alert(key, everything=False)
            if al and al["state"] == "firing":
                return True, "firing"
            reps = self.c.ok("GET", f"/api/deployments/{dep['id']}")["deployment"]["workload"]["replica_list"]
            return False, "; ".join(f"#{r['ordinal']} {r['state']}" + (f" ({r['reason'][:80]})" if r.get("reason") else "")
                                    for r in reps) or "no replica yet"

        try:
            self.run.wait(f"{dep['name']} crash-looping until deployment.failing fires", firing, self.a.timeout)
        except A.Fail as e:
            self.check(name, False, str(e))
            return None
        alert = self.alert(key)
        found = self.wait_for("deployment.failing at every channel", self.expected(alert["severity"]), "fire",
                              dep["name"], SETTLE, since)
        self.judge(name, self.expected(alert["severity"]), found)
        self.fired.append({"alert": alert, "name": dep["name"]})
        item = next(i for i in self.run.cleanup.items() if i.get("dep_id") == dep["id"])
        self.run.cleanup.now(item)
        try:
            self.run.wait(f"{dep['name']} deleted", lambda: (
                self.c.request("GET", f"/api/deployments/{dep['id']}").status == 404, "deleting"), 120)
        except A.Fail as e:
            self.check(f"{dep['name']} is deleted", False, str(e))
            return None
        return {"alert": alert, "name": dep["name"], "deleted": time.time()}

    def crash_resolved(self, part: Optional[dict]) -> None:
        name = "deployment.failing resolves once the deployment is deleted: the resolved message reaches every channel"
        if part is None:
            self.skip(name, "the crash-looping part did not run or did not get that far (see above)")
            return
        left = part["deleted"] + FAILING_CLEAR + SETTLE - time.time()
        found = self.wait_for("the resolved deployment.failing message", self.expected(part["alert"]["severity"]),
                              "resolve", part["name"], max(left, 30.0), part["deleted"])
        self.judge(name, self.expected(part["alert"]["severity"]), found)

    def budget(self) -> None:
        a, c, run = self.a, self.c, self.run
        name = "budget.80 and budget.100: a key past 80% of its budget reaches every channel, in its language"
        why = None if a.cloud_provider else "no --cloud-provider given"
        why = why or self.kind_on("budget.80") or self.kind_on("budget.100")
        if why:
            self.skip(name, why)
            return
        p = next(x for x in c.ok("GET", "/api/providers")["providers"] if x["name"] == a.cloud_provider)
        models = [m for m in p["models"] if m["api"] == "openai-chat"]
        pm = next((m for m in models if m["upstream_model"] == a.cloud_model), None) if a.cloud_model else \
            (models[0] if models else None)
        if pm is None or not p.get("external") or not p.get("enabled"):
            self.skip(name, f"{p['name']} has no chat model, is inside your network (no budget) or is turned off")
            return
        price_out = pm.get("price_output")
        if pm.get("price_input") is None or price_out is None:
            self.skip(name, f"{p['name']}/{pm['upstream_model']} has no price: nothing is spent, no budget is crossed")
            return
        served = run.name("notify-cloud")
        rt = c.ok("POST", "/api/routes", {"served_name": served, "api": "openai-chat",
                                          "targets": [{"tier": 0, "kind": "provider", "provider_model_id": pm["id"]}]})
        run.cleanup.add(f"route {served}", A.delete, c, f"/api/routes/{rt['route']['id']}")
        k = run.new_key("notify-budget", cloud="on")
        r = A.post_chat(run, k["key"], served, 64, A.CLOUD_PROMPT)
        run.cloud_calls += 1
        if r.status != 200:
            self.check(name, False, f"the one request to {p['name']}: {r.status} {r.code()}: {A.why(r)}")
            return
        spent = 0

        def charged():
            nonlocal spent
            spent = next((x.get("spent_micros") or 0 for x in c.ok("GET", "/api/budgets")["keys"]
                          if x["id"] == k["api_key"]["id"]), 0)
            return spent > 0, f"{spent} micro-USD"

        try:
            run.wait("the request's cost on the key", charged, 60)
        except A.Fail:
            pass
        budget = A.choose_budget(spent)
        if budget is None:
            self.skip(name, f"the request cost {spent} micro-USD, too little to place a budget between 80% and 100%")
            return
        c.ok("PATCH", f"/api/keys/{k['api_key']['id']}", {"budget_micros": budget})
        since = time.time()
        r1 = A.post_chat(run, k["key"], served, A.tokens_for(budget - spent, price_out) or 10_000_000, "x")
        keys = {}

        def both():
            for kind in ("budget.80", "budget.100"):
                if not keys.get(kind):
                    keys[kind] = next((x for x in self.alerts() if x["kind"] == kind and x["state"] == "firing"
                                       and (x.get("facts") or {}).get("name") == k["api_key"]["name"]), None)
            return all(keys.values()), ", ".join(kk for kk, v in keys.items() if v) or "none yet"

        try:
            run.wait("budget.80 and budget.100 firing", both, SETTLE)
        except A.Fail as e:
            self.check(name, False, f"spent {spent} of {budget} micro-USD; the next answer {r1.status} {r1.code()}; {e}")
            return
        ok = True
        first: dict = {}
        for kind in ("budget.80", "budget.100"):
            al = keys[kind]
            # Both name the key: the 80 % one says its percentage, the 100 % one is the other message.
            found = self.wait_for(f"{kind} at every channel", self.expected(al["severity"]), "fire",
                                  k["api_key"]["name"], SETTLE, since,
                                  also=f"{al['facts'].get('percent')}%" if kind == "budget.80" else "", besides=first)
            first = {label: g for label, g in found.items() if g is not None}
            ok = self.judge(f"{kind} ({al['severity']}): the key {k['api_key']['name']} at {al['facts'].get('percent')}% of "
                            "its budget reaches every channel, in its language", self.expected(al["severity"]), found) and ok
            self.fired.append({"alert": al, "name": k["api_key"]["name"]})

    def offline(self) -> None:
        a, c, run = self.a, self.c, self.run
        name = "machine.offline: the machine's agent stopped, the alert muted while pending, sent once unmuted"
        why = None
        if not (a.stoppable_agent and a.agent_stop and a.agent_start):
            why = "opt-in: give --stoppable-agent NAME with --agent-stop and --agent-start (as for the scale group)"
        why = why or self.kind_on("machine.offline")
        minutes = float(self.kinds.get("machine.offline", {}).get("threshold") or 2)
        if not why and minutes > 10:
            why = f"the server waits {minutes:g} minutes before machine.offline fires; the group waits 10 at most"
        m = None if why else next((x for x in c.ok("GET", "/api/machines")["machines"] if x["name"] == a.stoppable_agent), None)
        if not why and (m is None or m["status"] != "online"):
            self.check(f"{a.stoppable_agent} is a machine that is online", False, m["status"] if m else "no such machine")
            return
        key = f"machine.offline@machine:{m['id']}" if m else ""
        before = self.alert(key) if m else None
        if not why and before and (before.get("flapping") or sum(
                1 for t in (before.get("fired_at"), before.get("resolved_at"))
                if t and datetime.now(timezone.utc) - A.utc(t) < timedelta(hours=1)) >= 2):
            why = (f"{m['name']}'s offline alert fired and resolved within the last hour: two more changes would make it "
                   "flapping (4 in an hour), which holds its messages; run again an hour later")
        if why:
            self.skip(name, why)
            return
        import accept_scale

        ok, how = accept_scale.Scale.agent_cmd(None, a.agent_stop)
        self.check(f"--agent-stop stops {m['name']}'s agent", ok, how)

        def back() -> None:
            if (run.machine_by_id(m["id"]) or {}).get("status") != "online":
                done, text = accept_scale.Scale.agent_cmd(None, a.agent_start)
                if not done:
                    raise A.Fail(f"--agent-start: {text}")

        item = run.cleanup.add(f"{m['name']}'s agent started again", back)
        if not ok:
            return
        baseline = self.newest_delivery()
        since = time.time()
        seen: dict = {}

        def pending():
            al = self.alert(key, everything=False)
            if al:
                seen["alert"] = al
            return bool(al), al["state"] if al else (run.machine_by_id(m["id"]) or {}).get("status", "?")

        try:
            run.wait(f"{m['name']}'s machine.offline alert (pending)", pending, 180, every=2)
        except A.Fail as e:
            self.check(name, False, str(e))
            return
        al = seen["alert"]
        if al["state"] != "pending":
            self.check(name, False, f"the alert was {al['state']} when first seen; it could not be muted before it fired")
            return
        r = c.request("POST", f"/api/notify/alerts/{al['id']}/mute", {"hours": 1})
        until = ((r.data or {}).get("alert") or {}).get("muted_until")
        muted_ok = r.status == 200 and until and abs((A.utc(until) - datetime.now(timezone.utc)).total_seconds() - 3600) < 120
        audit = A.audited(run, "notify.alert_muted", key, hours=1)
        self.check("an alert is muted for an hour through the API (audited)", muted_ok and audit is not None,
                   f"{r.status} {r.code()}, until {until}, audited {audit is not None}")

        def fired():
            x = self.alert(key, everything=False)
            return bool(x and x["state"] == "firing"), x["state"] if x else "gone"

        try:
            run.wait(f"{m['name']}'s alert firing ({minutes:g} min after its last heartbeat)", fired,
                     minutes * 60 + 4 * 60, every=3)
        except A.Fail as e:
            self.check(name, False, str(e))
            return
        fired_at = time.time()
        time.sleep(SETTLE)
        rows = [d for d in self.deliveries_after(baseline) if d["alert_id"] == al["id"]]
        heard = [ch.label for ch in self.ours() if about(received(self.s, ch), "fire", m["name"], since)]
        self.check("muted: nothing is sent when it fires (no row in the sent log, nothing at any channel, "
                   f"{SETTLE:.0f} s after)", not rows and not heard,
                   f"{len(rows)} rows, reached {', '.join(heard) or 'none'}")
        r = c.request("POST", f"/api/notify/alerts/{al['id']}/mute", {"hours": 0})
        al = self.alert(key)
        self.check("unmuted through the API", r.status == 200 and not ((r.data or {}).get("alert") or {}).get("muted_until"),
                   f"{r.status} {r.code()}")
        found = self.wait_for("machine.offline at every channel once unmuted", self.expected(al["severity"]), "fire",
                              m["name"], SETTLE, fired_at)
        self.judge(f"machine.offline ({al['severity']}): once unmuted, the firing message reaches every channel, in its "
                   "language", self.expected(al["severity"]), found)
        self.fired.append({"alert": al, "name": m["name"]})
        back_at = time.time()
        run.cleanup.now(item)
        try:
            run.wait(f"{m['name']} online again", lambda: ((run.machine_by_id(m["id"]) or {}).get("status") == "online",
                                                           (run.machine_by_id(m["id"]) or {}).get("status")), 180)
        except A.Fail as e:
            self.check(f"{m['name']} is online again", False, str(e))
            return
        found = self.wait_for("the resolved machine.offline message", self.expected(al["severity"]), "resolve",
                              m["name"], SETTLE, back_at)
        self.judge("machine.offline: back online, the resolved message reaches every channel, in its language",
                   self.expected(al["severity"]), found)

    def newest_delivery(self) -> int:
        rows = self.c.ok("GET", "/api/notify/deliveries?limit=1")["deliveries"]
        return rows[0]["id"] if rows else 0

    def deliveries_after(self, baseline: int) -> list[dict]:
        ours = {ch.id for ch in self.ours()}
        out, before = [], None
        while True:
            q = "/api/notify/deliveries?limit=200" + (f"&before={before}" if before else "")
            page = self.c.ok("GET", q)
            rows = [d for d in page["deliveries"] if d["id"] > baseline]
            out += [d for d in rows if d["channel_id"] in ours]
            before = page.get("next_before")
            if not before or len(rows) < len(page["deliveries"]):
                return out

    def channel_rows(self, ch: Chan) -> list[dict]:
        out, before = [], None
        while True:
            page = self.c.ok("GET", f"/api/notify/deliveries?channel_id={ch.id}&limit=200" + (f"&before={before}" if before else ""))
            out += page["deliveries"]
            before = page.get("next_before")
            if not before:
                return out

    def quiet_hours(self) -> None:
        ch = self.chans[QUIET]
        rows = self.channel_rows(ch)
        end = window_end(self.quiet, datetime.now(timezone.utc))
        errors = [f for f in self.fired if f["alert"]["severity"] == "error"]
        held = [f for f in self.fired if f["alert"]["severity"] != "error"]
        wrong = []
        for f in errors:
            if not any(r["alert_id"] == f["alert"]["id"] and r["event"] == "fire" and r["status"] == "sent" for r in rows):
                wrong.append(f"{f['alert']['kind']} not sent at once")
        name = "quiet hours: an error reaches the quiet channel at once"
        if errors:
            self.check(name, not wrong, "; ".join(wrong) if wrong else ", ".join(f["alert"]["kind"] for f in errors))
        else:
            self.skip(name, "no error alert fired in this run")
        wrong = []
        for f in held:
            mine = [r for r in rows if r["alert_id"] == f["alert"]["id"]]
            due = [r for r in mine if r["event"] == "digest" and r["status"] == "pending" and r.get("next_at")
                   and abs((A.utc(r["next_at"]) - end).total_seconds()) < 61]
            if not due or any(r["status"] == "sent" for r in mine):
                wrong.append(f"{f['alert']['kind']}: {[(r['event'], r['status'], r.get('next_at')) for r in mine]}")
        name = (f"quiet hours ({self.quiet['start']}–{self.quiet['end']} UTC): a warning waits at the quiet channel as a "
                "digest due when the window ends")
        if held:
            self.check(name, not wrong, "; ".join(wrong) if wrong else ", ".join(f["alert"]["kind"] for f in held))
        else:
            self.skip(name, "no warning fired in this run (a machine without replicas, or a budget with "
                            "--cloud-provider, makes one)")

    def sent_log(self) -> None:
        def settled():
            busy = [d for d in self.deliveries_after(0) if d["status"] in ("pending", "failed") and d["event"] != "digest"]
            return not busy, f"{len(busy)} still to send"

        try:
            self.run.wait("the channels' messages sent", settled, SETTLE, every=3)
        except A.Fail:
            pass
        wrong, total = [], 0
        for ch in self.ours():
            rows = self.channel_rows(ch)
            msgs = received(self.s, ch)
            want = len(msgs) - sum(1 for m in msgs if ch.kind == "pagerduty" and m.event == "resolve"
                                   and any(t.event == "test" and t.key == m.key for t in msgs))
            have = sent_messages(rows)
            total += have
            bad = [r for r in rows if r["status"] in ("failed", "dropped")]
            if have != want or bad:
                wrong.append(f"{ch.label}: {have} sent in the log, {want} arrived" +
                             (f", {len(bad)} failed: {bad[0].get('error')}" if bad else ""))
        self.check("the sent log shows every message that arrived, and none failed", not wrong,
                   "; ".join(wrong) if wrong else f"{total} messages over {len(self.chans)} channels")

    def theirs_untouched(self) -> None:
        now = {x["id"]: theirs_view(x) for x in self.c.ok("GET", "/api/notify/channels")["channels"]}
        changed = [f"{v['name']}" for i, v in self.theirs.items() if now.get(i) != v]
        self.check(f"the server's own channels ({len(self.theirs)}) are as they were", not changed,
                   f"changed or gone: {', '.join(changed)}" if changed else
                   ", ".join(v["name"] for v in self.theirs.values()) or "none")


def theirs_view(x: dict) -> dict:
    """What the group must never change on a channel it did not make (its last sent times move with any alert)."""
    return {k: x.get(k) for k in ("id", "name", "kind", "language", "inside_network", "enabled", "config",
                                  "secret_hints", "kinds", "quiet", "updated_at")}


def exercise(run) -> None:
    n = Notify(run)
    if not n.setup():
        return

    def part(name: str, fn, *args):
        """One part; a call to the server that fails ends that part with a FAIL, not the group (the later parts and
        the checks of what was sent still run)."""
        try:
            return fn(*args)
        except A.Fail as e:
            run.check(f"{name}: the part stopped", False, str(e))
            return None

    part("test messages", n.tests)
    beating = part("heartbeat", n.heartbeat_start)
    crash = part("deployment.failing", n.crash_loop)
    part("budgets", n.budget)
    part("machine.offline", n.offline)
    part("deployment.failing resolved", n.crash_resolved, crash)
    part("quiet hours", n.quiet_hours)
    part("the sent log", n.sent_log)
    if beating:
        part("heartbeat", n.heartbeat_check)
    n.theirs_untouched()
