"""Stand-ins for the services notifications go to (1.6.4, #191): no real Discord, Slack, Telegram, LINE, Teams,
ntfy, PagerDuty or mail server is ever called.

- `FakeService(style)`: an HTTP server that checks what the real API checks (the token in the path or a header, the
  routing key) and answers as it does, success and failure (Discord's 204 and its 429 with `retry_after`, Telegram's
  `{"ok": false, "description": …}`, LINE's 409 for a repeated retry key and its monthly-limit 429, PagerDuty's 202
  and 400). `script` lists answers to give first, one per request.
- `SmtpSink`: a small SMTP server on asyncio streams (no dependency): EHLO, STARTTLS or TLS from the first byte, AUTH
  PLAIN, MAIL, RCPT, DATA; it keeps each message it accepted.
"""

from __future__ import annotations

import asyncio
import base64
import json
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional

TELEGRAM_TOKEN = "123456789:AAFakeBotToken-0123456789abcdefSECRET"
LINE_TOKEN = "line-channel-access-token-SECRET-0123456789"
LINE_USER = "U" + "0123456789abcdef" * 2
PD_KEY = "R0UTINGKEYSECRET0123456789abcdef"
NTFY_TOKEN = "tk_ntfySECRETtoken0123456789"
HOOK_TOKEN = "DiscordWebhookTokenSECRET-0123456789"


class FakeService:
    def __init__(self, style: str, *, tls_ctx: Optional[ssl.SSLContext] = None):
        self.style = style
        self.seen: list[dict] = []
        self.script: list[tuple[int, Any, dict]] = []
        self.lock = threading.Lock()
        self.retry_keys: set[str] = set()
        service = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                entry = {"path": self.path, "method": self.command, "headers": dict(self.headers), "raw": raw}
                try:
                    entry["json"] = json.loads(raw) if raw else None
                except ValueError:
                    entry["json"] = None
                with service.lock:
                    service.seen.append(entry)
                    scripted = service.script.pop(0) if service.script else None
                status, body, headers = scripted if scripted else service.answer(entry)
                data = b"" if body is None else body if isinstance(body, bytes) else \
                    body.encode() if isinstance(body, str) else json.dumps(body).encode()
                self.send_response(status)
                if data:
                    self.send_header("Content-Type", "application/json" if not isinstance(body, (str, bytes))
                                     else "text/plain")
                self.send_header("Content-Length", str(len(data)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST     # the heartbeat ping (1.6.4 PR 3) is a GET

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.scheme = "http"
        if tls_ctx is not None:
            self.server.socket = tls_ctx.wrap_socket(self.server.socket, server_side=True)
            self.scheme = "https"
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def base(self) -> str:
        return f"{self.scheme}://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # what each real API answers
    def answer(self, e: dict) -> tuple[int, Any, dict]:
        h = {k.lower(): v for k, v in e["headers"].items()}
        s = self.style
        if s == "discord":
            if HOOK_TOKEN not in e["path"]:
                return 401, {"message": "Invalid Webhook Token", "code": 50027}, {}
            return 204, None, {}
        if s == "slack":
            return (200, "ok", {}) if HOOK_TOKEN in e["path"] else (403, "invalid_token", {})
        if s == "teams":
            return (202, None, {}) if HOOK_TOKEN in e["path"] else (401, {"error": {"message": "unauthorized"}}, {})
        if s == "telegram":
            if e["path"] != f"/bot{TELEGRAM_TOKEN}/sendMessage":
                return 401, {"ok": False, "error_code": 401, "description": "Unauthorized"}, {}
            return 200, {"ok": True, "result": {"message_id": len(self.seen)}}, {}
        if s == "line":
            if h.get("authorization") != f"Bearer {LINE_TOKEN}":
                return 401, {"message": "Authentication failed. Confirm that the access token in the authorization "
                                        "header is valid."}, {}
            key = h.get("x-line-retry-key", "")
            if key in self.retry_keys:
                return 409, {"message": "The retry key is already accepted"}, {"x-line-accepted-request-id": "abc"}
            self.retry_keys.add(key)
            return 200, {}, {}
        if s == "ntfy":
            return 200, {"id": "m1", "event": "message", "topic": (e["json"] or {}).get("topic")}, {}
        if s == "pagerduty":
            body = e["json"] or {}
            if body.get("routing_key") != PD_KEY:
                return 400, {"status": "invalid event", "message": "Event object is invalid",
                             "errors": ["Invalid routing key"]}, {}
            return 202, {"status": "success", "message": "Event processed", "dedup_key": body.get("dedup_key")}, {}
        return 200, {"ok": True}, {}     # webhook


class SmtpSink:
    """mode: "starttls" (port offers STARTTLS), "tls" (TLS from the first byte) or "none"."""

    def __init__(self, *, mode: str = "starttls", tls_ctx: Optional[ssl.SSLContext] = None,
                 users: Optional[dict] = None, refuse_rcpt: Optional[int] = None, refuse_data: Optional[int] = None):
        self.mode, self.tls_ctx = mode, tls_ctx
        self.users = users if users is not None else {"alerts": "mail-password-SECRET-42"}
        self.refuse_rcpt, self.refuse_data = refuse_rcpt, refuse_data
        self.messages: list[dict] = []
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.server = asyncio.run_coroutine_threadsafe(self._start(), self.loop).result(5)
        self.port = self.server.sockets[0].getsockname()[1]

    async def _start(self):
        return await asyncio.start_server(self._session, "127.0.0.1", 0,
                                          ssl=self.tls_ctx if self.mode == "tls" else None)

    def close(self) -> None:
        async def stop():
            self.server.close()
            await self.server.wait_closed()
        asyncio.run_coroutine_threadsafe(stop(), self.loop).result(5)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)

    async def _session(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        state = {"tls": self.mode == "tls", "user": None, "from": None, "to": []}

        async def say(line: str) -> None:
            writer.write((line + "\r\n").encode())
            await writer.drain()

        try:
            await say("220 sink.test ESMTP")
            while True:
                raw = await reader.readline()
                if not raw:
                    return
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                verb = line.split(" ", 1)[0].upper()
                if verb in ("EHLO", "HELO"):
                    caps = ["sink.test"]
                    if self.mode == "starttls" and not state["tls"]:
                        caps.append("STARTTLS")
                    caps += ["AUTH PLAIN", "8BITMIME", "SMTPUTF8"]
                    for i, c in enumerate(caps):
                        await say(("250 " if i == len(caps) - 1 else "250-") + c)
                elif verb == "STARTTLS":
                    await say("220 go ahead")
                    await writer.start_tls(self.tls_ctx)
                    state["tls"] = True
                elif verb == "AUTH":
                    parts = line.split(" ")
                    try:
                        _, user, password = base64.b64decode(parts[2]).decode().split("\0")
                    except Exception:  # noqa: BLE001
                        await say("501 bad auth")
                        continue
                    if self.users.get(user) == password:
                        state["user"] = user
                        await say("235 2.7.0 Authentication successful")
                    else:
                        await say("535 5.7.8 Authentication credentials invalid")
                elif verb == "MAIL":
                    state["from"], state["to"] = line[10:].strip("<> "), []
                    await say("250 ok")
                elif verb == "RCPT":
                    if self.refuse_rcpt:
                        await say(f"{self.refuse_rcpt} no such user here")
                    else:
                        state["to"].append(line[8:].strip("<> "))
                        await say("250 ok")
                elif verb == "DATA":
                    await say("354 end with .")
                    data = []
                    while True:
                        chunk = await reader.readline()
                        if chunk in (b".\r\n", b".\n", b""):
                            break
                        data.append(chunk)
                    if self.refuse_data:
                        await say(f"{self.refuse_data} try again later")
                        continue
                    self.messages.append({"from": state["from"], "to": list(state["to"]), "user": state["user"],
                                          "tls": state["tls"], "data": b"".join(data)})
                    await say("250 queued")
                elif verb == "QUIT":
                    await say("221 bye")
                    return
                else:
                    await say("250 ok")
        except (ConnectionError, ssl.SSLError, asyncio.IncompleteReadError):
            return
        finally:
            writer.close()


def tls_material(tmp_path, names=("mail.test", "hooks.test"), ips=("127.0.0.1",)):
    """(server context, CA file) of a throwaway CA whose server certificate names `names` and `ips`."""
    from forgeyard.security import tls

    d = tmp_path / "stand-in-tls"
    tls.make_ca(d)
    tls.make_server_cert(d, list(names), list(ips))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(d / "server.crt"), str(d / "server.key"))
    return ctx, d / "ca.crt"


def add_channel(c, kind: str, name: str = "alerts", status: int = 201, **body) -> dict:
    r = c.post("/api/notify/channels", json={"name": name, "kind": kind, **body})
    assert r.status_code == status, r.text
    return r.json().get("channel") or r.json()
