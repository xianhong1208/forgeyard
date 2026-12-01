"""The kinds of notification channel (1.6.4, #191) and how a channel's settings are checked.

A channel's settings come in two parts: `config` (shown to admins: a chat id, LINE user ids, the mail server, the
webhook's URL, the ntfy topic) and `secret` (never shown again: the webhook URLs of Discord, Slack and Teams, which
carry their token, bot and access tokens, the SMTP password, the webhook's signing secret and header values, the
PagerDuty routing key). Every address is checked with the egress rules: https, and private addresses or plain http
only for a channel marked as inside your network.

`cap` is how many messages a channel sends per minute at most, under each service's published limit (the research
of #191, §4.5): design numbers, not measurements.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlsplit

from forgeyard.gateway import egress
from forgeyard.security import destination

LANGUAGES = ("en", "zh-TW")
SECURITY = ("starttls", "tls", "none")
MAX_URL = 2048
MAX_RECIPIENTS = 20
MIN_SIGNING_SECRET = 16
MAX_HEADERS = 10
HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
# Headers a webhook's own headers may not set: the request's framing and its signature are the sender's.
RESERVED_HEADERS = {"host", "content-type", "content-length", "transfer-encoding", "connection", "user-agent",
                    "x-forgeyard-signature", "x-forgeyard-timestamp"}
EMAIL_RE = re.compile(r"^[^@\s<>\"',;]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$|^[^@\s<>\"',;]{1,64}@[A-Za-z0-9-]{1,63}$")
LINE_USER_RE = re.compile(r"^U[0-9a-f]{32}$")
TELEGRAM_TOKEN_RE = re.compile(r"^\d{3,20}:[A-Za-z0-9_-]{20,100}$")
TELEGRAM_CHAT_RE = re.compile(r"^-?\d{1,20}$|^@[A-Za-z][A-Za-z0-9_]{4,31}$")
NTFY_TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$|^\[[0-9A-Fa-f:.]+\]$|^[0-9A-Fa-f:]+$")


class ChannelError(Exception):
    """A setting is wrong; `field` names it, the message is safe to show (it never repeats a secret)."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


@dataclass(frozen=True)
class Kind:
    name: str
    label: str
    cap: int                                   # messages per minute at most
    secrets: tuple[str, ...]                   # the fields of `secret`
    required_secrets: tuple[str, ...]
    url_secrets: tuple[str, ...] = ()          # secrets that are URLs: shown as scheme://host/…last4
    hidden_secrets: tuple[str, ...] = ()       # shown only as set: a password, a signing secret
    defaults: dict = field(default_factory=dict)
    # 1.6.5: the settings (of `config`) that say where the secrets go. A change of origin there drops the stored
    # secrets the same change does not send again (forgeyard/security/destination.py). Empty: the secret is the
    # address itself (Discord, Slack, Teams).
    destination: tuple[str, ...] = ()


KINDS: dict[str, Kind] = {k.name: k for k in (
    Kind("discord", "Discord", 20, ("url",), ("url",), url_secrets=("url",)),
    Kind("slack", "Slack", 50, ("url",), ("url",), url_secrets=("url",)),
    Kind("telegram", "Telegram", 15, ("bot_token",), ("bot_token",),
         defaults={"api_url": "https://api.telegram.org"}, destination=("api_url",)),
    Kind("line", "LINE", 30, ("access_token",), ("access_token",), defaults={"api_url": "https://api.line.me"},
         destination=("api_url",)),
    Kind("teams", "Microsoft Teams", 60, ("url",), ("url",), url_secrets=("url",)),
    Kind("email", "E-mail (SMTP)", 20, ("password",), (), hidden_secrets=("password",),
         defaults={"security": "starttls", "port": 587}, destination=("host", "port", "security")),
    Kind("webhook", "Webhook", 120, ("signing_secret", "headers"), ("signing_secret",),
         hidden_secrets=("signing_secret", "headers"), destination=("url",)),
    Kind("ntfy", "ntfy", 10, ("token",), (), defaults={"server": "https://ntfy.sh"}, destination=("server",)),
    Kind("pagerduty", "PagerDuty", 60, ("routing_key",), ("routing_key",),
         defaults={"api_url": "https://events.pagerduty.com/v2/enqueue"}, destination=("api_url",)),
)}


# ------------------------------------------------------------------ small checks
def _text(value: Any, name: str, *, max_len: int, required: bool = True) -> Optional[str]:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ChannelError(name, f"{name} is required.")
        return None
    if not isinstance(value, str):
        raise ChannelError(name, f"{name} must be text.")
    value = value.strip()
    if len(value) > max_len or not value.isprintable():
        raise ChannelError(name, f"{name}: one line of at most {max_len} characters.")
    return value


def _word(value: Any, name: str, *, max_len: int = 512, required: bool = True) -> Optional[str]:
    value = _text(value, name, max_len=max_len, required=required)
    if value is not None and (any(c.isspace() for c in value) or not value.isascii()):
        raise ChannelError(name, f"{name} must be one word of printable characters.")
    return value


def check_url(url: str, name: str, *, inside: bool) -> str:
    """A full URL (a query allowed) that the egress rules let through. Never repeats the URL in an error: Discord,
    Slack and Teams URLs carry their token."""
    url = _word(url, name, max_len=MAX_URL)
    parts = urlsplit(url)
    if parts.fragment:
        raise ChannelError(name, f"{name} may not have a #fragment.")
    try:
        egress.check_url(f"{parts.scheme}://{parts.netloc}{parts.path}", external=not inside, allow_http=inside)
    except egress.EgressError as e:
        raise ChannelError(name, f"{name}: {e}.") from None
    except ValueError:
        raise ChannelError(name, f"{name} is not a URL.") from None
    return url


def _emails(value: Any, name: str) -> list[str]:
    items = value if isinstance(value, list) else [v for v in re.split(r"[,\s;]+", value or "") if v] \
        if isinstance(value, str) else None
    if not items:
        raise ChannelError(name, f"{name}: at least one address.")
    if len(items) > MAX_RECIPIENTS:
        raise ChannelError(name, f"{name}: at most {MAX_RECIPIENTS} addresses.")
    out = []
    for item in items:
        if not isinstance(item, str) or not EMAIL_RE.match(item.strip()):
            raise ChannelError(name, f"{name}: {str(item)[:80]!r} is not an e-mail address.")
        if item.strip() not in out:
            out.append(item.strip())
    return out


# ------------------------------------------------------------------ the settings of each kind
def clean(kind: str, config: dict, secret: dict, *, inside: bool) -> tuple[dict, dict]:
    """(config, secret) checked and normalised, or ChannelError. `secret` is the whole secret part (the stored values
    merged with the new ones by the caller)."""
    if kind not in KINDS:
        raise ChannelError("kind", f"kind: one of {', '.join(KINDS)}.")
    k = KINDS[kind]
    config = {key: v for key, v in (config or {}).items() if v not in (None, "", [])}
    secret = {key: v for key, v in (secret or {}).items() if v not in (None, "", {})}
    unknown = set(secret) - set(k.secrets)
    if unknown:
        raise ChannelError(sorted(unknown)[0], f"{k.label} has no secret named {sorted(unknown)[0]}.")
    for name in k.required_secrets:
        if name not in secret:
            raise ChannelError(name, f"{name} is required for {k.label}.")
    out: dict[str, Any] = {}
    sec: dict[str, Any] = {}
    if kind in ("discord", "slack", "teams"):
        sec["url"] = check_url(secret["url"], "url", inside=inside)
        _no_more(config, (), k)
    elif kind == "telegram":
        token = _word(secret["bot_token"], "bot_token", max_len=128)
        if not TELEGRAM_TOKEN_RE.match(token):
            raise ChannelError("bot_token", "bot_token: the token @BotFather gave, like 123456789:AA…")
        sec["bot_token"] = token
        chat = _word(str(config.get("chat_id", "")), "chat_id", max_len=40)
        if not TELEGRAM_CHAT_RE.match(chat):
            raise ChannelError("chat_id", "chat_id: a number (a group's starts with -) or @channelname.")
        out["chat_id"] = chat
        out["api_url"] = check_url(config.get("api_url") or k.defaults["api_url"], "api_url", inside=inside).rstrip("/")
        _no_more(config, ("chat_id", "api_url"), k)
    elif kind == "line":
        sec["access_token"] = _word(secret["access_token"], "access_token", max_len=1024)
        to = config.get("to")
        to = [v for v in re.split(r"[,\s;]+", to) if v] if isinstance(to, str) else to
        if not isinstance(to, list) or not to:
            raise ChannelError("to", "to: at least one LINE user id.")
        if len(to) > MAX_RECIPIENTS:
            raise ChannelError("to", f"to: at most {MAX_RECIPIENTS} user ids.")
        for uid in to:
            if not isinstance(uid, str) or not LINE_USER_RE.match(uid.strip()):
                raise ChannelError("to", f"to: {str(uid)[:40]!r} is not a LINE user id (U and 32 hex digits).")
        out["to"] = list(dict.fromkeys(u.strip() for u in to))
        out["api_url"] = check_url(config.get("api_url") or k.defaults["api_url"], "api_url", inside=inside).rstrip("/")
        _no_more(config, ("to", "api_url"), k)
    elif kind == "email":
        host = _word(config.get("host"), "host", max_len=253)
        if not HOST_RE.match(host):
            raise ChannelError("host", "host: the mail server's name or address.")
        out["host"] = host.strip("[]").lower()
        port = config.get("port", k.defaults["port"])
        if isinstance(port, str) and port.strip().isdigit():
            port = int(port)
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise ChannelError("port", "port: 1 to 65535 (587 for STARTTLS, 465 for TLS).")
        out["port"] = port
        security = config.get("security", k.defaults["security"])
        if security not in SECURITY:
            raise ChannelError("security", f"security: one of {', '.join(SECURITY)}.")
        if security == "none" and not inside:
            raise ChannelError("security", "security none (no encryption) only for a mail server inside your network.")
        out["security"] = security
        username = _text(config.get("username"), "username", max_len=256, required=False)
        if username:
            out["username"] = username
            sec["password"] = _text(secret.get("password"), "password", max_len=512)
        elif "password" in secret:
            raise ChannelError("password", "password: give the username too.")
        out["sender"] = _emails([config.get("sender")] if config.get("sender") else [], "sender")[0]
        out["to"] = _emails(config.get("to"), "to")
        try:
            egress.check_url(f"https://{host}", external=not inside, allow_http=False)
        except egress.EgressError as e:
            raise ChannelError("host", f"host: {e}.") from None
        _no_more(config, ("host", "port", "security", "username", "sender", "to"), k)
    elif kind == "webhook":
        out["url"] = check_url(config.get("url"), "url", inside=inside)
        signing = _word(secret["signing_secret"], "signing_secret", max_len=256)
        if len(signing) < MIN_SIGNING_SECRET:
            raise ChannelError("signing_secret", f"signing_secret: at least {MIN_SIGNING_SECRET} characters.")
        sec["signing_secret"] = signing
        headers = secret.get("headers") or {}
        if not isinstance(headers, dict) or len(headers) > MAX_HEADERS:
            raise ChannelError("headers", f"headers: at most {MAX_HEADERS} names and values.")
        clean_headers = {}
        for name, value in headers.items():
            if not isinstance(name, str) or not HEADER_NAME_RE.match(name.strip()):
                raise ChannelError("headers", f"headers: {str(name)[:64]!r} is not a header name.")
            if name.strip().lower() in RESERVED_HEADERS:
                raise ChannelError("headers", f"headers: {name.strip()} is set by Forgeyard.")
            value = str(value)
            if len(value) > 1024 or any(c in value for c in "\r\n\x00") or not value.isascii():
                raise ChannelError("headers", f"headers: the value of {name.strip()} must be one line of at most "
                                              "1024 ASCII characters.")
            clean_headers[name.strip()] = value.strip()
        if clean_headers:
            sec["headers"] = clean_headers
        _no_more(config, ("url", "header_names"), k)
        out["header_names"] = sorted(clean_headers)
    elif kind == "ntfy":
        out["server"] = check_url(config.get("server") or k.defaults["server"], "server", inside=inside).rstrip("/")
        topic = _word(config.get("topic"), "topic", max_len=64)
        if not NTFY_TOPIC_RE.match(topic):
            raise ChannelError("topic", "topic: letters, digits, - and _ (at most 64).")
        out["topic"] = topic
        if secret.get("token"):
            sec["token"] = _word(secret["token"], "token", max_len=256)
        _no_more(config, ("server", "topic"), k)
    elif kind == "pagerduty":
        key = _word(secret["routing_key"], "routing_key", max_len=64)
        if not re.match(r"^[A-Za-z0-9]{20,64}$", key):
            raise ChannelError("routing_key", "routing_key: the Events API v2 integration key (32 letters and digits).")
        sec["routing_key"] = key
        out["api_url"] = check_url(config.get("api_url") or k.defaults["api_url"], "api_url", inside=inside)
        _no_more(config, ("api_url",), k)
    return out, sec


def moved(kind: str, before: dict, after: dict) -> bool:
    """Whether a channel's secrets would now go somewhere else: an address setting on another origin (scheme, host,
    port), or another mail server, port or encryption. `before` and `after` are cleaned configs (defaults filled)."""
    for name in KINDS[kind].destination:
        old, new = (before or {}).get(name), (after or {}).get(name)
        if name in ("host", "port", "security"):
            if old != new:
                return True
        elif destination.moved(old, new):
            return True
    return False


def _no_more(config: dict, allowed: tuple[str, ...], k: Kind) -> None:
    extra = sorted(set(config) - set(allowed))
    if extra:
        raise ChannelError(extra[0], f"{k.label} has no setting named {extra[0]}.")


# ------------------------------------------------------------------ what admins see of a secret
def _last4(value: str) -> str:
    return "…" + value[-4:] if len(value) > 8 else "…"


def hints(kind: str, secret: dict) -> dict[str, str]:
    """For each secret that is set: a URL as scheme://host/…last4, a token as …last4, a password, a signing secret or
    header values only as "set"."""
    k = KINDS.get(kind)
    out = {}
    for name, value in (secret or {}).items():
        if k is None or not value:
            continue
        if name in k.hidden_secrets:
            out[name] = "set"
        elif name in k.url_secrets and isinstance(value, str):
            parts = urlsplit(value)
            out[name] = f"{parts.scheme}://{parts.hostname or ''}/{_last4(value)}"
        elif isinstance(value, str):
            out[name] = _last4(value)
    return out


def secret_values(secret: dict) -> list[str]:
    """Every secret string of a channel, and the parts of a secret URL that carry a token (path segments, query
    values), for redaction."""
    found: list[str] = []
    for value in (secret or {}).values():
        values = list(value.values()) if isinstance(value, dict) else [value]
        for v in values:
            if not isinstance(v, str) or not v:
                continue
            found.append(v)
            if "://" in v:
                parts = urlsplit(v)
                found.extend(seg for seg in parts.path.split("/") if len(seg) >= 8)
                found.extend(q.split("=", 1)[-1] for q in parts.query.split("&") if len(q.split("=", 1)[-1]) >= 8)
    return sorted(set(found), key=len, reverse=True)
