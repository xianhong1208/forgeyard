# Notifications

Forgeyard can send a message when something needs a person: to a Discord, Slack or Microsoft Teams
channel, a Telegram chat, LINE, e-mail, a webhook of your own, ntfy or PagerDuty. Admins set this up on
**Notifications** in the account menu. [繁體中文版](zh-TW/notifications.md)

## How it works

- A **channel** is one place messages go: one Discord channel, one Telegram chat, a list of e-mail
  addresses. Add as many as you need, of any kind; each one sends in English or Traditional Chinese.
- What a channel needs to send (a webhook URL, a bot token, a password, a signing secret) is stored
  encrypted with the server's secret key and never shown again: the console shows only its last four
  characters, or only that it is set. It is never written to a log, the audit log or the sent log. It goes only
  to the address it was entered for (1.6.5): change a channel's address to another server and enter it again in the
  same change, or it is removed.
- **Send a test** on a channel sends a test message right away and shows what the service answered.
  It works on a channel that is turned off too, so you can check it before turning it on.
- **Sent** lists every message for 30 days: when, to which channel, whether it went, and the
  service's answer when it did not.
- Nothing is sent while no channel exists. Alerts are still worked out and shown in the console (1.8.2).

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

## Alerts

The server checks every 15 seconds what is wrong now, and sends a message when something starts
(**firing**) and when it is over (**resolved**). **Notifications** → **Events** lists the alerts now and
the kinds of event, each with its setting.

- An alert has a wait before it fires (a machine offline 2 minutes, a hot GPU 5 minutes), so a short
  blip sends nothing. The server's own start counts too: every machine is offline until its agent
  reconnects, so no wait counts from before 3 minutes after the start, and a restart sends nothing
  when the agents come back.
- A firing **error** is sent again every 24 hours while it lasts; warnings and notes are not.
- Alerts are kept in the database: after a restart nothing is sent twice and nothing is lost.
- Setup health runs in the background every minute, so its errors arrive without anyone opening the
  console.
- 1.8.2: alerts are worked out whether or not a channel is on. With no channel they show only in the
  console (the bell and **Events**); nothing is sent.

### Event kinds

| Kind | Fires when | Default |
|---|---|---|
| Machine offline | no heartbeat for 2 minutes (the threshold); an error when replicas are placed there | on |
| GPUs cannot be opened | new processes on a machine cannot open its GPUs | on |
| GPUs changed | a machine's GPUs were added, removed, or wait to be allowed | on |
| Agent out of date | an agent is older than the server (fires after every update) | off |
| GPU temperature | 90 °C or more for 5 minutes (the threshold); resolves under 85 °C for 5 minutes | on |
| GPU memory errors | 1.6.9: a GPU reports uncorrectable ECC errors since its driver loaded, a pending row remap (reset the GPU when nothing runs on it) or a failed one (replace the card); an error, sent at once; resolves when a reading shows none. NVIDIA through NVML, AMD through the amdgpu RAS counter; needs agent 1.6.9 | on |
| GPU driver errors (Xid) | 1.6.9, NVIDIA: the driver raised an Xid that [NVIDIA's Xid catalog](https://docs.nvidia.com/deploy/xid-errors/analyzing-xid-catalog.html) says needs a GPU reset, a restart, support or a new driver (an error, with NVIDIA's guidance in the message), or an Xid not in the catalog (a warning). Xids the catalog leaves to the program (13, 31, 43, 45) send nothing. Resolves an hour after the last one; the machine page keeps a week of them. Needs agent 1.6.9 | on |
| Deployment keeps failing | a replica in back-off with 3 restarts in 15 minutes (the threshold), or one that failed for good; resolves when every replica is healthy for 5 minutes | on |
| Deployment cannot be placed | replicas found no machine for 15 minutes | on |
| Slow wake | a wake took more than twice the start before it | off |
| Model cache nearly full | under 10 % of a machine's model cache disk is free | on |
| Budget at 80 % / used up | a key, a person, a team or a provider passed 80 % / 100 % of this month's budget; once a month, no resolved message | on |
| Provider errors | 20 or more requests to a provider in 5 minutes and 20 % (the threshold) failed; resolves under 5 % for 10 minutes | on |
| /v1 error rate | 50 or more `/v1` requests in 5 minutes and 10 % (the threshold) answered 5xx; resolves under 2 % for 10 minutes | on |
| Setup health errors | any other Setup health error, one alert per finding | on |
| Setup health warnings | any other Setup health warning | off |
| A channel failing | a channel's messages failed for an hour; sent to the other channels | on |
| Batch expired | 1.6.6: a batch's completion window ended before every line ran; once per batch, names the batch, its model, its key and the lines that never ran, never repeated (programs that send batches see it when they poll) | off |

Each kind can be turned on or off, its threshold changed where it has one, and sent to the channels
you tick (several channels may take one kind; a new channel takes every kind that is on).

### Grouping, quiet hours and mute

- **Grouping**: messages of one kind for one channel within 30 seconds of each other go out as one
  ("FIRING (3): Machine offline"): a network outage that drops eight machines is one message. The
  first waits 30 seconds for the others. PagerDuty and the webhook get one message per alert.
- **Flapping**: an alert that fired and resolved 4 times in an hour sends one message saying so, then
  nothing until it has stayed the same for 15 minutes, then where it stands.
- **Mute**: in the alerts list, mute one alert for 1 hour, 8 hours or 1 day. It stays in the list; nothing is
  sent about it meanwhile, except a resolved message when the channels heard it fire (so a PagerDuty
  incident closes). Still firing when the mute ends, it is sent then.
- **Quiet hours**: each channel can have one daily window (for example 22:00 to 07:00, in the time zone of
  the browser that set it). Warnings and notes that come in it wait for its end and go as one summary
  of where each stands then; errors still go at once.

### Alerts in the console, live

1.8.2: the bell in the top bar of every page shows the alerts as they happen, without a reload. Its
count is the firing alerts nobody acknowledged; click it for the open alerts.

- **Who sees what**: admins see every alert. Operators see the alerts about the machines they see and
  the deployments they manage (a team's, and the shared pool's), without the names of other teams'
  machines. Other people see no alerts.
- **Acknowledge**: an admin marks a firing alert as handled, from the bell or from **Events**. Everyone
  watching sees who did it and when, within about 2 seconds. While an error is acknowledged it is not
  sent again every 24 hours; everything else goes out as before. The mark is cleared when the alert
  resolves, so an alert that fires again starts unacknowledged.
- **Browser notifications**: **Show browser notifications** in the bell's panel asks the browser for
  permission (never before you click). Then each alert that starts firing (errors and warnings) shows a
  notification while a console tab is open. Nothing is sent through the browser vendors' push
  services: with every tab closed, nothing shows.
- **How it stays live**: the console keeps one connection per browser (the tab that opened first;
  another tab takes over when it closes) to `GET /api/notify/alerts/stream`, a Server-Sent Events
  stream. When it drops or goes quiet for 45 seconds, the console reads the list every 30 seconds and
  tries the stream again. Programs can read the stream too ([Reference](reference.md#notifications-through-the-api)).
- **Several servers on one database**: each server reads the alerts that changed every 2 seconds while
  someone has the stream open on it, so a stream on any server shows alerts worked out on another.

#### Behind a reverse proxy

The stream is a long-lived HTTP answer. The server sends `X-Accel-Buffering: no` and
`Cache-Control: no-cache`, and an event at least every 15 seconds, so most proxies pass it as it is.
If the bell says **Updated every 30 s** instead of **Live**, check the proxy:

- **nginx**: the `X-Accel-Buffering: no` header turns buffering off for this answer. Keep
  `proxy_read_timeout` above 15 s (the default 60 s is fine), and with HTTP/1.1 to the server set
  `proxy_http_version 1.1;` and `proxy_set_header Connection "";`.
- **Caddy**: `reverse_proxy` passes the stream at once (it flushes `text/event-stream` answers).
- **Traefik**: passes the stream; do not add a buffering middleware to the console's routes.
- A proxy that compresses answers must leave `text/event-stream` alone, or it holds the events back.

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
- An alert's message has its `kind` (for example `machine.offline`), its `scope` (`machine:3`) and its
  `facts` (names, counts, times). Each alert is its own message: the webhook gets no grouped messages
  and no quiet-hours summaries.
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

Notifications are sent by the server: if the server stops, nothing is sent. Two ways to notice it from
outside, both free to self-host. Use the heartbeat ping if you can: it also catches a server that still
answers HTTP while its background work has stopped.

### A heartbeat ping

Under **Notifications → Channels → Heartbeat ping**, paste the ping URL of an outside check. Forgeyard
sends a `GET` to it every 60 seconds, and the outside service alerts you, through its own channels, when
the pings stop. A ping goes out only while:

- every background loop of the server is running (machine liveness, usage, alerts, the sender of these
  messages, sleep and autoscaling, and an extension's jobs), and
- the alert evaluator and the sender have each finished a round, database included, within the last
  2 minutes.

So a server that stopped, hangs on its database, or lost a loop stops pinging, even if its web pages
still load. The page shows the last ping and, when pings are not going out, why. The URL is stored
encrypted and never shown again (it is the check's key); only its host and last four characters are.
It goes through the same address rules as channels: https and public addresses, unless you tick
**Inside your network** for a monitor on your LAN. A failed ping is not retried before the next minute.
Without a URL nothing is sent.

Services that take such a ping:

- **Healthchecks** ([healthchecks.io](https://healthchecks.io), free for 20 checks; or
  [self-hosted](https://github.com/healthchecks/healthchecks), BSD-3): add a check with a period of
  1 minute and a grace time of 2 to 3 minutes, and paste its ping URL (`https://hc-ping.com/<uuid>`).
- **Uptime Kuma** ([self-hosted](https://github.com/louislam/uptime-kuma), MIT): add a monitor of type
  **Push** with a heartbeat interval of 60 seconds and 2 or 3 retries, and paste its push URL
  (`https://kuma.example.org/api/push/<token>?status=up&msg=OK&ping=`). On your LAN over http, tick
  **Inside your network**.
- **Better Stack** and other heartbeat monitors work the same way: a URL that expects a request at a fixed
  period.

Run the outside service on another machine than Forgeyard: a check on the same host stops with it.

### Outside checks of /api/health

Any uptime monitor can poll `GET /api/health`. It needs no sign-in and answers `{"ok": true, "version": …}`
while the server answers HTTP. It does not catch a server whose background loops stopped (the heartbeat
does), so use it next to the heartbeat, or where the monitor cannot be reached from the server.

## Copies of a server

A copy of a server's data with its secret key (a restored backup, a test or staging server, a check
that the backup opens) has the same channels and heartbeat URL as the server it came from. Started as it
is, it posts that server's alerts and its own to the real channels, and pings the real monitor: the
monitor then hears that all is well while the real server may be down.

Start every such copy with `FORGEYARD_NOTIFY=off` (in `.env` or the environment; 1.6.4):

- no alert, test message or heartbeat ping goes out. **Send a test** answers 409 `notify_off`;
- alerts are still worked out and listed under **Events**, so the copy can be checked;
- messages the original server had not sent yet are dropped from the outbox, with "Sending is off on
  this server", instead of being sent;
- **Notifications** shows a banner, and Setup health a note (`notify-off`).

`off`, `false`, `no` and `0` turn sending off; anything else (or nothing) leaves it on, and a value
that is neither on nor off is logged at start. Started again without it, the server sends the alerts
still firing then, as after a mute; nothing held back while it was off goes out late.

If the copy is to replace the original for good, start it normally once the original is stopped. To
keep a copy that never sends, you can also delete its channels and clear its heartbeat URL, but with
`FORGEYARD_NOTIFY=off` the copy sends nothing from its first second, before anyone can open the console.
