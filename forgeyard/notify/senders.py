"""One sender per kind of channel (1.6.4, #191). Each turns a message into the service's own request and sends it.

- HTTP goes through the egress client and rules (forgeyard/gateway/egress.py): TLS verified, EGRESS_PROXY,
  EGRESS_ALLOWED_HOSTS and EGRESS_CA_FILE honoured, no redirect followed (a token is never sent on to where a 3xx
  points), link-local and metadata addresses always refused, private addresses and plain http only for a channel
  inside your network. E-mail connects to the address the rules checked, with TLS verified against the mail server's
  name (EGRESS_PROXY is an HTTP proxy: SMTP does not go through it).
- A failure raises SendError with a code, a message that is safe to store and show, whether to try again, and how long
  the service asked to wait (429 Retry-After). The message never holds a secret: Discord, Slack and Teams URLs carry
  their token, Telegram's URL the bot token, so no exception text and no URL is kept, and what a service answers is
  cut short and stripped of every secret value of the channel (`redact`).
- What is not retried: an answer saying the request itself is wrong (4xx other than 408 and 429: a deleted webhook, a
  revoked token, an unknown chat), a redirect, a refused sign-in to the mail server. Everything else is: timeouts,
  connection errors, 5xx, 429.
"""

from __future__ import annotations

import asyncio
import email.utils
import json
import logging
import re
import smtplib
import ssl
import time
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any, Optional

import httpx

from forgeyard.gateway import egress
from forgeyard.notify import channels
from forgeyard.notify.messages import Message, server_name

TIMEOUT = 10.0              # seconds to connect, and to wait for an answer
MAX_RETRY_AFTER = 3600.0
USER_AGENT = "forgeyard-notify"
URL_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s\"'<>]+")


# httpx logs every request's URL ("HTTP Request: POST https://…"), and the URLs of Discord, Slack, Teams and Telegram
# hold their token: while a channel sends, its secrets are cut out of those lines (and any other line of that logger).
_sending: dict[str, int] = {}


class _HideSecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if _sending:
            message = record.getMessage()
            hidden = redact(message, list(_sending))
            if hidden != message:
                record.msg, record.args = hidden, ()
        return True


logging.getLogger("httpx").addFilter(_HideSecrets())


class SendError(Exception):
    def __init__(self, code: str, message: str, *, retry: bool, retry_after: Optional[float] = None):
        super().__init__(message)
        self.code = code
        self.message = message[:300]
        self.retry = retry
        self.retry_after = retry_after


def redact(text: str, secrets: list[str]) -> str:
    """`text` without any of `secrets` (longest first) and with every URL cut to its scheme and host."""
    for s in secrets:
        if len(s) >= 6:
            text = text.replace(s, "[secret]")
    text = URL_RE.sub(lambda m: _url_host(m.group(0)), text)
    return text


def _url_host(url: str) -> str:
    """scheme://host of a URL: no user, no path, no query (where tokens live)."""
    m = re.match(r"([A-Za-z][A-Za-z0-9+.-]*://)(?:[^/@?#\s]*@)?([^/?#\s]*)", url)
    return f"{m.group(1)}{m.group(2)}/…" if m else "[url]"


# ------------------------------------------------------------------ HTTP
def retry_after(value: Optional[str]) -> Optional[float]:
    """Seconds from a Retry-After header (seconds or an HTTP date), between 1 s and an hour; None if unreadable."""
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when is None:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    return min(MAX_RETRY_AFTER, max(1.0, seconds))


def _said(r: httpx.Response) -> str:
    """What the service said about a failure, short: a JSON answer's message, description or error, else its text."""
    raw = r.content[:4096]
    try:
        obj = json.loads(raw)
    except ValueError:
        return raw[:160].decode("utf-8", "replace").strip()
    if isinstance(obj, dict):
        for key in ("description", "message", "error", "error_description", "status"):
            value = obj.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:160]
            if isinstance(value, dict) and isinstance(value.get("message"), str):
                return value["message"].strip()[:160]
    return ""


async def _request(method: str, url: str, *, label: str, inside: bool, secrets: list[str],
                   headers: Optional[dict] = None, json_body: Any = None, content: Optional[bytes] = None) -> httpx.Response:
    try:
        target, host_headers, extensions = await egress.prepare_url(url, external=not inside, allow_http=inside)
    except egress.EgressError as e:
        raise SendError("egress_refused", redact(f"{label}: {e}.", secrets), retry=True) from None
    except ValueError:
        raise SendError("bad_url", f"{label}: the address is not a URL.", retry=False) from None
    all_headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {}), **host_headers}
    try:
        return await egress.client().request(method, target, headers=all_headers, json=json_body, content=content,
                                             extensions=extensions,
                                             timeout=httpx.Timeout(TIMEOUT, connect=TIMEOUT))
    except httpx.TimeoutException as e:
        raise SendError("timeout", f"{label} did not answer within {TIMEOUT:g} s ({type(e).__name__}).",
                        retry=True) from None
    except httpx.HTTPError as e:
        # Never str(e): httpx names the URL, and the URL may hold the token.
        raise SendError("unreachable", f"{label} could not be reached ({type(e).__name__}).", retry=True) from None


def _check(r: httpx.Response, label: str, secrets: list[str], *, wait: Optional[float] = None) -> None:
    """Raise SendError unless the answer is a success."""
    if 200 <= r.status_code < 300:
        return
    said = redact(_said(r), secrets)
    detail = f": {said}" if said else ""
    if 300 <= r.status_code < 400:
        raise SendError("redirect", f"{label} answered with a redirect (HTTP {r.status_code}); Forgeyard does not follow "
                                    "them. Check the address.", retry=False)
    if r.status_code == 429:
        raise SendError("rate_limited", f"{label} asked to slow down (HTTP 429){detail}.", retry=True,
                        retry_after=wait if wait is not None else retry_after(r.headers.get("Retry-After")))
    if r.status_code == 408 or r.status_code >= 500:
        raise SendError("server_error", f"{label} answered HTTP {r.status_code}{detail}.", retry=True)
    raise SendError("refused", f"{label} refused the message (HTTP {r.status_code}){detail}.", retry=False)


def _json_wait(r: httpx.Response, *path: str) -> Optional[float]:
    try:
        obj = json.loads(r.content[:4096])
        for p in path:
            obj = obj[p]
        return min(MAX_RETRY_AFTER, max(1.0, float(obj)))
    except (ValueError, KeyError, TypeError, IndexError):
        return None


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def plain(msg: Message) -> str:
    """Title, text and link, one per line."""
    return "\n".join(p for p in (msg.title, msg.text, msg.url) if p)


# ------------------------------------------------------------------ the services
async def _discord(config: dict, secret: dict, inside: bool, msg: Message, secrets: list[str]) -> None:
    # allowed_mentions: nothing in a message may ping @everyone, a role or a person.
    body = {"content": _cut(plain(msg), 2000), "allowed_mentions": {"parse": []}}
    r = await _request("POST", secret["url"], label="Discord", inside=inside, secrets=secrets, json_body=body)
    _check(r, "Discord", secrets, wait=_json_wait(r, "retry_after") if r.status_code == 429 else None)


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def _slack(config: dict, secret: dict, inside: bool, msg: Message, secrets: list[str]) -> None:
    # Escaped, so a name in a message can never become <!channel> or a link.
    text = "\n".join(p for p in (f"*{_slack_escape(msg.title)}*", _slack_escape(msg.text), msg.url) if p)
    r = await _request("POST", secret["url"], label="Slack", inside=inside, secrets=secrets,
                       json_body={"text": _cut(text, 4000)})
    _check(r, "Slack", secrets)


async def _telegram(config: dict, secret: dict, inside: bool, msg: Message, secrets: list[str]) -> None:
    url = f"{config['api_url']}/bot{secret['bot_token']}/sendMessage"
    # No parse_mode: plain text, so nothing in a name needs escaping.
    body = {"chat_id": config["chat_id"], "text": _cut(plain(msg), 4096), "disable_web_page_preview": True}
    r = await _request("POST", url, label="Telegram", inside=inside, secrets=secrets, json_body=body)
    _check(r, "Telegram", secrets, wait=_json_wait(r, "parameters", "retry_after") if r.status_code == 429 else None)


async def _line(config: dict, secret: dict, inside: bool, msg: Message, secrets: list[str]) -> None:
    body = {"to": config["to"], "messages": [{"type": "text", "text": _cut(plain(msg), 5000)}]}
    # The same retry key for every attempt of one message: LINE delivers it once (409 for a repeat).
    headers = {"Authorization": f"Bearer {secret['access_token']}",
               "X-Line-Retry-Key": str(uuid.uuid5(uuid.NAMESPACE_URL, msg.id))}
    r = await _request("POST", f"{config['api_url']}/v2/bot/message/multicast", label="LINE", inside=inside,
                       secrets=secrets, headers=headers, json_body=body)
    if r.status_code == 409 and r.headers.get("x-line-accepted-request-id"):
        return      # an earlier attempt of this message was accepted
    if r.status_code == 429 and "monthly limit" in _said(r).lower():
        raise SendError("line_monthly_limit", "LINE: this month's message quota is used up (HTTP 429). Messages wait "
                        "for the next month or a larger plan.", retry=False)
    _check(r, "LINE", secrets)


async def _teams(config: dict, secret: dict, inside: bool, msg: Message, secrets: list[str]) -> None:
    card: dict[str, Any] = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4",
        "body": [{"type": "TextBlock", "text": _cut(msg.title, 300), "weight": "Bolder", "size": "Medium", "wrap": True},
                 {"type": "TextBlock", "text": _cut(msg.text, 3000), "wrap": True}]}
    if msg.url:
        card["actions"] = [{"type": "Action.OpenUrl", "title": "Open in Forgeyard", "url": msg.url}]
    body = {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
                                                "contentUrl": None, "content": card}]}
    r = await _request("POST", secret["url"], label="Teams", inside=inside, secrets=secrets, json_body=body)
    _check(r, "Teams", secrets)


def webhook_body(msg: Message) -> bytes:
    return json.dumps({"schema": 1, "id": msg.id, "kind": msg.kind, "state": msg.state, "severity": msg.severity,
                       "scope": msg.scope, "title": msg.title, "text": msg.text, "facts": msg.facts, "url": msg.url,
                       "at": msg.at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")},
                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")


async def _webhook(config: dict, secret: dict, inside: bool, msg: Message, secrets: list[str]) -> None:
    from forgeyard.security import signing

    body = webhook_body(msg)
    headers = {**(secret.get("headers") or {}), "Content-Type": "application/json",
               **signing.headers(secret["signing_secret"], body)}
    r = await _request("POST", config["url"], label="The webhook", inside=inside, secrets=secrets, headers=headers,
                       content=body)
    _check(r, "The webhook", secrets)


NTFY_PRIORITY = {"error": 5, "warning": 3, "info": 2}
NTFY_TAGS = {"error": ["rotating_light"], "warning": ["warning"], "info": ["information_source"]}


async def _ntfy(config: dict, secret: dict, inside: bool, msg: Message, secrets: list[str]) -> None:
    # Published as JSON to the server's root: titles in any language, no header encoding.
    body: dict[str, Any] = {"topic": config["topic"], "title": _cut(msg.title, 250), "message": _cut(msg.text, 3500),
                            "priority": NTFY_PRIORITY.get(msg.severity, 3), "tags": NTFY_TAGS.get(msg.severity, [])}
    if msg.url:
        body["click"] = msg.url
    headers = {"Authorization": f"Bearer {secret['token']}"} if secret.get("token") else {}
    r = await _request("POST", config["server"] + "/", label="ntfy", inside=inside, secrets=secrets, headers=headers,
                       json_body=body)
    _check(r, "ntfy", secrets)


PD_SEVERITY = {"error": "critical", "warning": "warning", "info": "info"}


async def _pagerduty_event(config: dict, secret: dict, inside: bool, msg: Message, secrets: list[str],
                           action: str) -> None:
    body: dict[str, Any] = {"routing_key": secret["routing_key"], "event_action": action, "dedup_key": msg.group}
    if action == "trigger":
        body["payload"] = {"summary": _cut(msg.title, 1024), "source": server_name(),
                           "severity": PD_SEVERITY.get(msg.severity, "warning"),
                           "timestamp": msg.at.astimezone(timezone.utc).isoformat(), "component": msg.scope or None,
                           "custom_details": {"text": msg.text, "kind": msg.kind, **(msg.facts or {})}}
        if msg.url:
            body["links"] = [{"href": msg.url, "text": "Open in Forgeyard"}]
    r = await _request("POST", config["api_url"], label="PagerDuty", inside=inside, secrets=secrets, json_body=body)
    _check(r, "PagerDuty", secrets)


async def _pagerduty(config: dict, secret: dict, inside: bool, msg: Message, secrets: list[str]) -> None:
    if msg.state == "resolved":
        await _pagerduty_event(config, secret, inside, msg, secrets, "resolve")
        return
    await _pagerduty_event(config, secret, inside, msg, secrets, "trigger")
    if msg.state == "test":
        # A test opens an incident only for a moment: resolved at once, so nobody is left with it.
        await _pagerduty_event(config, secret, inside, msg, secrets, "resolve")


# ------------------------------------------------------------------ e-mail
def _ehlo_name() -> str:
    name = server_name()
    return name if "." in name else "localhost"


def _smtp_send(config: dict, secret: dict, address: str, msg: Message, mail: EmailMessage) -> None:
    security = config["security"]
    ctx = egress._ssl_context()
    if security == "tls":
        client: smtplib.SMTP = smtplib.SMTP_SSL(local_hostname=_ehlo_name(), timeout=TIMEOUT, context=ctx)
    else:
        client = smtplib.SMTP(local_hostname=_ehlo_name(), timeout=TIMEOUT)
    # Connect to the address the egress rules checked; TLS verifies the certificate against the server's name
    # (smtplib uses `_host` as the name for SMTP_SSL and for STARTTLS).
    client._host = config["host"]
    try:
        client.connect(address, config["port"])
        client.ehlo()
        if security == "starttls":
            client.starttls(context=ctx)
            client.ehlo()
        if config.get("username"):
            client.login(config["username"], secret.get("password") or "")
        client.send_message(mail)
    finally:
        try:
            client.quit()
        except Exception:  # noqa: BLE001 - the message went or not; closing is best effort
            client.close()


async def _email(config: dict, secret: dict, inside: bool, msg: Message, secrets: list[str]) -> None:
    label = f"The mail server {config['host']}"
    try:
        dest = egress.check_url(f"https://{config['host']}:{config['port']}", external=not inside, allow_http=False)
        address = await egress.checked_address(dest, external=not inside, allow_http=False)
    except egress.EgressError as e:
        raise SendError("egress_refused", redact(f"{label}: {e}.", secrets), retry=True) from None
    mail = EmailMessage()
    mail["Subject"] = _cut(msg.title, 200)
    mail["From"] = config["sender"]
    mail["To"] = ", ".join(config["to"])
    mail["Date"] = email.utils.format_datetime(msg.at.astimezone(timezone.utc))
    mail["Message-ID"] = email.utils.make_msgid(domain=_ehlo_name())
    mail.set_content("\n\n".join(p for p in (msg.text, msg.url) if p))
    try:
        await asyncio.to_thread(_smtp_send, config, secret, address, msg, mail)
    except smtplib.SMTPAuthenticationError as e:
        raise SendError("auth_failed", f"{label} refused the user name or password ({e.smtp_code}).",
                        retry=False) from None
    except smtplib.SMTPRecipientsRefused as e:
        codes = sorted({str(c) for c, _ in e.recipients.values()})
        raise SendError("recipients_refused", f"{label} refused the recipients ({', '.join(codes)}).",
                        retry=any(c.startswith("4") for c in codes)) from None
    except smtplib.SMTPNotSupportedError:
        raise SendError("no_starttls", f"{label} does not offer STARTTLS. Choose TLS (port 465), or a server that "
                                       "offers it.", retry=False) from None
    except smtplib.SMTPResponseException as e:
        said = redact(e.smtp_error.decode("utf-8", "replace") if isinstance(e.smtp_error, bytes) else str(e.smtp_error),
                      secrets)[:120]
        raise SendError("smtp_error", f"{label} answered {e.smtp_code}: {said}", retry=400 <= e.smtp_code < 500) from None
    except ssl.SSLCertVerificationError as e:
        raise SendError("tls_failed", f"{label}: its certificate could not be verified ({e.verify_message}).",
                        retry=False) from None
    except (smtplib.SMTPException, OSError) as e:
        raise SendError("unreachable", f"{label} could not be reached ({type(e).__name__}).", retry=True) from None


SENDERS = {"discord": _discord, "slack": _slack, "telegram": _telegram, "line": _line, "teams": _teams,
           "email": _email, "webhook": _webhook, "ntfy": _ntfy, "pagerduty": _pagerduty}


class _Hidden:
    """While inside: these secrets are cut out of httpx's log lines."""

    def __init__(self, secrets: list[str]):
        self.secrets = secrets

    def __enter__(self) -> None:
        for s in self.secrets:
            _sending[s] = _sending.get(s, 0) + 1

    def __exit__(self, *exc) -> None:
        for s in self.secrets:
            _sending[s] -= 1
            if not _sending[s]:
                del _sending[s]


async def send(kind: str, config: dict, secret: dict, inside: bool, msg: Message) -> float:
    """Send `msg`; the milliseconds it took. SendError when it did not go."""
    secrets = channels.secret_values(secret)
    started = time.monotonic()
    with _Hidden(secrets):
        await SENDERS[kind](config, secret, inside, msg, secrets)
    return (time.monotonic() - started) * 1000


async def ping(url: str, *, inside: bool, label: str = "The heartbeat URL") -> float:
    """GET `url` (the heartbeat ping, 1.6.4) through the same egress rules; the milliseconds it took. SendError when
    it did not answer with a success. The URL is a secret (a ping URL's path is its key): never in an error or a log."""
    secrets = channels.secret_values({"url": url})
    started = time.monotonic()
    with _Hidden(secrets):
        r = await _request("GET", url, label=label, inside=inside, secrets=secrets, headers={"Accept": "*/*"})
        _check(r, label, secrets)
    return (time.monotonic() - started) * 1000
