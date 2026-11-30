# Notifications

Forgeyard can send a message when something needs a person: to a Discord, Slack or Microsoft Teams
channel, a Telegram chat, LINE, e-mail, a webhook of your own, ntfy or PagerDuty. Admins set this up on
**Notifications** in the account menu. [繁體中文版](zh-TW/notifications.md)

## How it works

- A **channel** is one place messages go: one Discord channel, one Telegram chat, a list of e-mail
  addresses. Add as many as you need, of any kind; each one sends in English or Traditional Chinese.
- What a channel needs to send (a webhook URL, a bot token, a password, a signing secret) is stored
  encrypted with the server's secret key and never shown again: the console shows only its last four
  characters, or only that it is set. It is never written to a log, the audit log or the sent log.
- **Send a test** on a channel sends a test message right away and shows what the service answered.
  It works on a channel that is turned off too, so you can check it before turning it on.
- **Sent** lists every message for 30 days: when, to which channel, whether it went, and the
  service's answer when it did not.
- Nothing is sent while no channel exists.

### When a message does not go through

- A service that is down, slow, unreachable or that answers 5xx is tried again after 10 seconds, then
  after longer and longer waits, up to 15 minutes apart. A service that asks to slow down (HTTP 429)
  is tried again when it says. A message still failing 24 hours after it was made is given up.
- A service that refuses the message itself (a deleted webhook, a wrong token, an unknown chat: an
  HTTP 4xx) is not tried again. The channel shows the error until a message goes through.
- Forgeyard never follows a redirect: a webhook URL carries its token, and a redirect could send the
  token somewhere else.
- Each channel sends at most a fixed number of messages a minute, below the service's own limit (see
  [Limits and cost](#limits-and-cost)). More wait their turn.
- A message can arrive twice when a service answered too late the first time. PagerDuty, LINE and
  the webhook get the same id for both, so they drop the copy.

### Which addresses a channel may use

A channel follows the same rules as cloud providers: https only, and only public addresses. Tick
**Inside your network** for a self-hosted ntfy, a webhook receiver or a mail relay on your LAN: it
may then use a private address and plain http. Link-local and cloud metadata addresses are always
refused. `EGRESS_PROXY`, `EGRESS_ALLOWED_HOSTS` and `EGRESS_CA_FILE` apply to every channel
([Reference](reference.md#server-settings)); e-mail does not go through `EGRESS_PROXY`, which is an
HTTP proxy.

## Discord

1. In the Discord channel: **Edit channel** → **Integrations** → **Webhooks** → **New webhook**.
2. Name it (for example *Forgeyard*) and press **Copy webhook URL**.
3. In Forgeyard: **Add a channel** → **Discord**, paste the URL into **Webhook URL**.

Messages never mention anyone: `@everyone` and roles are not pinged. Discord takes 2,000 characters per
message; Forgeyard sends at most 20 messages a minute to one webhook. Free.

## Slack

1. Create a Slack app (**api.slack.com/apps** → **Create New App** → **From scratch**) in your workspace.
2. **Incoming Webhooks** → turn it on → **Add New Webhook to Workspace** → choose the channel.
3. Copy the URL (`https://hooks.slack.com/services/…`) into **Webhook URL**.

Slack allows about one message a second per webhook; Forgeyard sends at most 50 a minute. Free; Slack's
free plan limits how many apps a workspace may install.

## Microsoft Teams

Office 365 connectors in Teams were retired in May 2026: only **Workflows** webhooks work.

1. In the Teams channel: **…** → **Workflows** → the template **Send webhook alerts to a channel**.
2. Choose the team and the channel, save, and copy the URL it shows.
3. In Forgeyard: **Microsoft Teams**, paste it into **Workflow URL**. The URL is long and holds its
   signature: keep it secret.

The workflow belongs to the person who made it: add a co-owner, or it stops when that person leaves.
Messages are Adaptive Cards of at most 28 KB; Teams throttles more than 4 requests a second, and
Forgeyard sends at most 60 a minute. Included with Microsoft 365.

## Telegram

1. In Telegram, talk to **@BotFather**: `/newbot`, choose a name, and copy the token
   (`123456789:AA…`) into **Bot token**.
2. Add the bot to a group, or start a chat with it, and send it one message.
3. Find the chat id: open `https://api.telegram.org/bot<token>/getUpdates` in a browser and copy
   `chat.id`. A group's id starts with `-`. A public channel may be written as `@name`.

Messages are plain text of at most 4,096 characters. Telegram allows about one message a second per
chat and 20 a minute per group; Forgeyard sends at most 15 a minute. Free.

## LINE

LINE Notify ended on 31 March 2025. Forgeyard sends through the **Messaging API** of a LINE Official
Account you create.

1. Create a LINE Official Account, then in **LINE Developers** a **Messaging API** channel for it.
2. On the channel's **Messaging API** tab, issue a **Channel access token (long-lived)** and copy it.
3. Each person who should get messages adds the account as a friend. Your own user id is on the
   channel's **Basic settings** tab (`U` and 32 characters). Put one user id per line in **LINE user ids**.

Every message to every person counts against the account's monthly quota: three recipients use three
messages per alert. Groups are not supported yet (LINE gives a group's id only to a webhook). When the
quota is used up, LINE refuses messages until the next month, and Sent says so. Forgeyard sends at most
30 a minute. Prices in Taiwan from 1 November 2026 (tax excluded):

| Plan | Per month | Messages included | More messages |
|---|---|---|---|
| Light (輕用量) | NT$0 | 200 | not possible |
| Medium (中用量) | NT$1,000 | 3,000 | not possible |
| High (高用量) | NT$1,400 | 6,000 | NT$0.2 each |

## E-mail (SMTP)

Any mail server that takes a user name and password:

- **Encryption**: STARTTLS (usually port 587) or TLS from the first byte (usually port 465). The
  server's certificate is checked against its name. **None** is only for a relay inside your network.
- **User name** and **Password**: leave both empty for a relay that needs no sign-in.
- **From**, and **Recipients**: one address per line, at most 20.

The subject is the alert's first line. Forgeyard sends at most 20 messages a minute to one channel.

- **Gmail**: use `smtp.gmail.com`, port 587, STARTTLS, and an **app password** (it needs 2-Step
  Verification on the account). Google limits how much a personal account may send a day.
- **Microsoft 365**: Exchange Online turns off SMTP sign-in with a password (SMTP AUTH with Basic
  authentication) by default for existing tenants from the end of December 2026; an admin can turn it
  back on for one mailbox. A relay is the lasting answer: your company's mail relay (often without
  sign-in, inside your network), Microsoft's High Volume Email, or any SMTP sending service.
- Sign-in with OAuth (no password) is not supported yet.

## Webhook

Forgeyard sends a JSON `POST` to your own receiver for every message, signed with a secret you choose.

1. **Receiver URL**: your receiver's https address (plain http only inside your network).
2. **Signing secret**: at least 16 characters, also given to your receiver.
3. **Extra headers** (optional): one `Name: value` per line, for example an `Authorization` header
   your receiver wants. Their values are kept secret like the signing secret.

Every request carries `Content-Type: application/json` and the signature headers (see
[Check a webhook's signature](#check-a-webhooks-signature)). The body:

```json
{"schema": 1, "id": "3f9c…:notify:42", "kind": "test", "state": "test", "severity": "info",
 "scope": null, "title": "[Forgeyard] Test message: channel ops-hook",
 "text": "This is a test message from forgeyard.example.org: if you can read it, this channel works.",
 "facts": {}, "url": "https://forgeyard.example.org/notifications", "at": "2026-11-30T10:05:00.000000Z"}
```

- `id` stays the same when a message is sent again: drop a copy you already have.
- `state` is `firing`, `resolved` or `test`; `severity` is `error`, `warning` or `info`.
- Answer with any 2xx. A 4xx other than 408 and 429 means "do not send this again".

Forgeyard sends at most 120 messages a minute to one webhook.

## ntfy

1. Choose a topic on **ntfy.sh** or on your own ntfy server, and subscribe to it in the ntfy app.
2. **Server**: `https://ntfy.sh` or yours; **Topic**: its name.
3. **Access token**: only if the topic needs one.

On ntfy.sh anyone who knows a topic's name can read it: choose a name nobody will guess, or protect the
topic and use a token. Errors arrive with priority 5 (urgent), warnings with 3, information with 2.
ntfy.sh limits how many messages a visitor may send; Forgeyard sends at most 10 a minute. Free, with
paid ntfy.sh plans for more.

## PagerDuty

1. In PagerDuty: the service → **Integrations** → **Add an integration** → **Events API V2**.
2. Copy the **Integration Key** into **Integration key**.
3. For an account in the EU, set **API address** (under Advanced) to
   `https://events.eu.pagerduty.com/v2/enqueue`.

An alert opens an incident (errors as *critical*, warnings as *warning*); its resolved message closes
it. Every message of one alert carries the same `dedup_key`, so a repeat updates the incident instead of
opening another. A test opens an incident and resolves it at once. PagerDuty slows senders down when
they send too much; Forgeyard sends at most 60 a minute. Sending is free; PagerDuty's own plans apply.

## Limits and cost

| Channel | What Forgeyard stores as secret | Longest message | Forgeyard sends at most | Cost |
|---|---|---|---|---|
| Discord | webhook URL | 2,000 characters | 20 a minute | free |
| Slack | webhook URL | 4,000 characters | 50 a minute | free |
| Microsoft Teams | workflow URL | 28 KB | 60 a minute | included with Microsoft 365 |
| Telegram | bot token | 4,096 characters | 15 a minute | free |
| LINE | channel access token | 5,000 characters | 30 a minute | monthly quota, [prices](#line) |
| E-mail | password | — | 20 a minute | your mail service |
| Webhook | signing secret, header values | — | 120 a minute | free |
| ntfy | access token | 3,500 characters | 10 a minute | free, paid plans on ntfy.sh |
| PagerDuty | integration key | 1,024 characters (title) | 60 a minute | your PagerDuty plan |

The numbers a minute are Forgeyard's own, set under each service's published limits. A longer message
is cut and ends with "…".

## Check a webhook's signature

Every webhook request carries two headers:

- `X-Forgeyard-Timestamp`: when it was sent, in Unix seconds;
- `X-Forgeyard-Signature`: `sha256=` and the hex HMAC-SHA256, with your signing secret, of the
  timestamp, a dot and the raw body.

Check both before trusting a request: compute the HMAC over the bytes you received (before parsing the
JSON), compare in constant time, and refuse a timestamp more than 5 minutes away from your clock. The
enterprise edition's log export signs its webhooks the same way.

```python
import hashlib
import hmac
import time


def verified(secret: str, headers: dict, body: bytes, tolerance: int = 300) -> bool:
    stamp = headers.get("X-Forgeyard-Timestamp", "")
    sent = headers.get("X-Forgeyard-Signature", "")
    if not stamp.isdigit() or abs(time.time() - int(stamp)) > tolerance:
        return False
    mac = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(sent, "sha256=" + mac)
```

To test your receiver: with the secret `fy-test-secret-0123456789abcdef`, the timestamp `1764460800`
and the body `{"schema":1,"kind":"test"}`, the signature is

```text
sha256=926f0905b24f40364515db642c9f4091306f5fae3410aecc1b0048ebfdc46f57
```

## When the server itself is down

Notifications are sent by the server: if the server stops, nothing is sent. Watch it from outside with
any uptime monitor pointed at `GET /api/health` (no sign-in needed; it answers `{"ok": true, …}`).
