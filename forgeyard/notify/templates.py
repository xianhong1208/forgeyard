"""What an alert's message says (1.6.4, #191), in English or Traditional Chinese, the channel's language.

One template per kind and language: `fire` and `resolve` are titles (one line: a chat message's first line, an
e-mail's subject, PagerDuty's summary), `text` and `resolve_text` the lines below; a kind may have optional lines
(`text_<name>`) used when the facts they need are there. `{name}` is a fact of the alert, or a value worked out here:
`{away}` (how long since it began), `{who}` (a budget's owner in the channel's language), `{clear}`.

Setup health findings without a template of their own (`setup.error`, `setup.warning`, and an extension's findings
when the extension gives none) are sent with the finding's English title and detail in both languages: the console
translates findings, the server does not.

A message never carries a secret or a prompt: alerts' facts are names, counts and times.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Optional

from forgeyard.db import NotifyAlert, as_utc
from forgeyard.notify.messages import Message, console_url

LANGUAGES = ("en", "zh-TW")

PREFIX = {
    "en": {"fire": "FIRING", "resolve": "RESOLVED", "repeat": "STILL FIRING", "flapping": "FLAPPING"},
    "zh-TW": {"fire": "警示", "resolve": "已解除", "repeat": "仍在發生", "flapping": "狀態反覆變動"},
}

LABELS = {
    "en": {
        "machine.offline": "Machine offline", "machine.gpu_lost": "GPUs cannot be opened",
        "machine.gpus_changed": "GPUs changed", "machine.agent_outdated": "Agent out of date",
        "gpu.temperature": "GPU temperature", "gpu.ecc": "GPU memory errors", "gpu.xid": "GPU driver errors (Xid)",
        "deployment.failing": "Deployment failing",
        "deployment.cannot_place": "Deployment cannot be placed", "deployment.slow_wake": "Slow wake",
        "cache.full": "Model cache nearly full", "budget.80": "Cloud budget at 80%", "budget.100": "Cloud budget used up",
        "provider.errors": "Provider errors", "gateway.error_rate": "Gateway error rate",
        "setup.error": "Setup health error", "setup.warning": "Setup health warning",
        "notify.channel_failing": "Channel failing", "batch.expired": "Batch expired",
    },
    "zh-TW": {
        "machine.offline": "機器離線", "machine.gpu_lost": "GPU 無法開啟",
        "machine.gpus_changed": "GPU 有變動", "machine.agent_outdated": "agent 版本過舊",
        "gpu.temperature": "GPU 溫度", "gpu.ecc": "GPU 記憶體錯誤", "gpu.xid": "GPU 驅動程式錯誤（Xid）",
        "deployment.failing": "部署一直失敗",
        "deployment.cannot_place": "部署無法放置", "deployment.slow_wake": "喚醒太慢",
        "cache.full": "模型快取快滿了", "budget.80": "雲端預算已用 80%", "budget.100": "雲端預算已用完",
        "provider.errors": "供應商出錯", "gateway.error_rate": "閘道錯誤率",
        "setup.error": "設定健康檢查：錯誤", "setup.warning": "設定健康檢查：警告",
        "notify.channel_failing": "通知管道失敗", "batch.expired": "批次逾時結束",
    },
}

TEMPLATES: dict[str, dict[str, dict[str, str]]] = {
    "machine.offline": {
        "en": {"fire": "machine {machine} is offline", "text": "No heartbeat for {away}.",
               "text_deployments": "Replicas of {deployments} are placed there.",
               "resolve": "machine {machine} is back online", "resolve_text": "It was offline for {away}."},
        "zh-TW": {"fire": "機器 {machine} 已離線", "text": "已經 {away}沒有收到它的心跳。",
                  "text_deployments": "這些部署有副本放在上面：{deployments}。",
                  "resolve": "機器 {machine} 已恢復連線", "resolve_text": "它離線了 {away}。"},
    },
    "machine.gpu_lost": {
        "en": {"fire": "new processes on {machine} cannot open its GPUs",
               "text": "Restart the agent's container, then update it with the command on the machine's page, which "
                       "keeps the GPU access. What already runs keeps running.",
               "resolve": "the GPUs on {machine} can be opened again", "resolve_text": ""},
        "zh-TW": {"fire": "{machine} 上的新程式打不開 GPU",
                  "text": "請重新啟動 agent 的容器，再用機器頁面上的更新指令更新它，之後就不會再失去 GPU 的存取權。"
                          "已經在執行的程式不受影響。",
                  "resolve": "{machine} 上的 GPU 又能正常開啟了", "resolve_text": ""},
    },
    "machine.gpus_changed": {
        "en": {"fire": "the GPUs of {machine} changed",
               "text": "A GPU was added, removed, or is waiting to be allowed. See the machine's page.",
               "resolve": "the GPU change on {machine} is no longer reported", "resolve_text": ""},
        "zh-TW": {"fire": "{machine} 的 GPU 有變動",
                  "text": "有 GPU 新增、被移除，或正等著允許使用。請到機器頁面查看。",
                  "resolve": "{machine} 的 GPU 變動已不再列出", "resolve_text": ""},
    },
    "machine.agent_outdated": {
        "en": {"fire": "the agent on {machine} is out of date",
               "text": "Update it with the command on the machine's page.",
               "resolve": "the agent on {machine} is up to date", "resolve_text": ""},
        "zh-TW": {"fire": "{machine} 的 agent 版本過舊", "text": "請用機器頁面上的指令更新它。",
                  "resolve": "{machine} 的 agent 已是最新版", "resolve_text": ""},
    },
    "gpu.temperature": {
        "en": {"fire": "GPU #{gpu} on {machine} is at {celsius} °C",
               "text": "It has been at {threshold} °C or more for 5 minutes. Check its cooling and its load.",
               "resolve": "GPU #{gpu} on {machine} is below {clear} °C again",
               "resolve_text": "It stayed below {clear} °C for 5 minutes."},
        "zh-TW": {"fire": "{machine} 的 GPU #{gpu} 溫度達 {celsius} °C",
                  "text": "已經連續 5 分鐘在 {threshold} °C 以上，請檢查散熱和負載。",
                  "resolve": "{machine} 的 GPU #{gpu} 已降到 {clear} °C 以下",
                  "resolve_text": "已經連續 5 分鐘低於 {clear} °C。"},
    },
    "gpu.ecc": {
        "en": {"fire": "GPU #{gpu} on {machine} has memory errors",
               "text": "",
               "text_ecc": "{ecc} uncorrectable ECC errors since its driver loaded.",
               "text_rows_pending": "A memory row remap is pending: reset the GPU (or restart the machine) when no "
                                    "model runs on it.",
               "text_rows_failed": "A memory row could not be remapped: the card needs replacing.",
               "resolve": "GPU #{gpu} on {machine} reports no memory errors",
               "resolve_text": "The counter is back to 0 (the driver was reloaded or the machine restarted)."},
        "zh-TW": {"fire": "{machine} 的 GPU #{gpu} 出現記憶體錯誤",
                  "text": "",
                  "text_ecc": "驅動程式載入以來有 {ecc} 個無法修正的 ECC 錯誤。",
                  "text_rows_pending": "有記憶體列等待重新對應：請在這張卡沒有執行模型時重設 GPU（或重新開機）。",
                  "text_rows_failed": "有記憶體列無法重新對應：這張卡需要更換。",
                  "resolve": "{machine} 的 GPU #{gpu} 已沒有記憶體錯誤",
                  "resolve_text": "計數已歸零（驅動程式重新載入或機器重新開機）。"},
    },
    "gpu.xid": {
        "en": {"fire": "GPU #{gpu} on {machine} raised Xid {xids}",
               "text": "",
               "text_action": "NVIDIA's guidance for it: {action}. See NVIDIA's Xid catalog for the steps.",
               "text_unlisted": "Xid {unlisted} is not in NVIDIA's catalog: check the machine's kernel log.",
               "resolve": "GPU #{gpu} on {machine}: no driver error for an hour",
               "resolve_text": ""},
        "zh-TW": {"fire": "{machine} 的 GPU #{gpu} 發生 Xid {xids}",
                  "text": "",
                  "text_action": "NVIDIA 建議的處置：{action}。詳細步驟見 NVIDIA 的 Xid 目錄。",
                  "text_unlisted": "NVIDIA 的目錄沒有 Xid {unlisted}：請看這台機器的核心日誌。",
                  "resolve": "{machine} 的 GPU #{gpu} 已一小時沒有驅動程式錯誤",
                  "resolve_text": ""},
    },
    "deployment.failing": {
        "en": {"fire": "deployment {deployment} keeps failing",
               "text": "{restarts} restarts in the last 15 minutes.",
               "text_failed": "A replica failed and will not be started again.",
               "text_reason": "Last reason: {reason}",
               "resolve": "deployment {deployment} is running again",
               "resolve_text": "Its replicas have been healthy for 5 minutes."},
        "zh-TW": {"fire": "部署 {deployment} 一直失敗",
                  "text": "過去 15 分鐘重新啟動了 {restarts} 次。",
                  "text_failed": "有副本失敗了，不會再自動啟動。",
                  "text_reason": "最後的原因：{reason}",
                  "resolve": "部署 {deployment} 已恢復正常",
                  "resolve_text": "它的副本已正常運作 5 分鐘。"},
    },
    "deployment.cannot_place": {
        "en": {"fire": "deployment {deployment} is waiting for room",
               "text": "Its replicas have found no machine for over 15 minutes. Free memory, allow more GPUs, or "
                       "lower its context length or concurrency.",
               "resolve": "deployment {deployment} was placed", "resolve_text": ""},
        "zh-TW": {"fire": "部署 {deployment} 還在等空間",
                  "text": "它的副本超過 15 分鐘都找不到可以放置的機器。請釋出記憶體、允許使用更多 GPU，"
                          "或調低上下文長度或並行數。",
                  "resolve": "部署 {deployment} 已放置完成", "resolve_text": ""},
    },
    "deployment.slow_wake": {
        "en": {"fire": "deployment {deployment} took {seconds} s to wake",
               "text": "That is more than twice its last start ({usual} s).",
               "resolve": "deployment {deployment} wakes as usual", "resolve_text": ""},
        "zh-TW": {"fire": "部署 {deployment} 花了 {seconds} 秒才喚醒",
                  "text": "比它上一次的啟動時間（{usual} 秒）多了一倍以上。",
                  "resolve": "部署 {deployment} 的喚醒時間已恢復正常", "resolve_text": ""},
    },
    "cache.full": {
        "en": {"fire": "the model cache on {machine} is nearly full",
               "text": "{free} of {total} free. Remove models that are no longer deployed, or move the cache to a "
                       "larger disk.",
               "resolve": "the model cache on {machine} has room again", "resolve_text": ""},
        "zh-TW": {"fire": "{machine} 的模型快取快滿了",
                  "text": "只剩 {free}（共 {total}）。請移除不再部署的模型，或把快取移到更大的磁碟。",
                  "resolve": "{machine} 的模型快取又有空間了", "resolve_text": ""},
    },
    "batch.expired": {
        "en": {"fire": "batch {batch} expired with {left} of {total} lines not run",
               "text": "Model {model}, key {key}. Its completion window ended before every line ran: the spare slots "
                       "were too few, or the run window too short.",
               "resolve": "batch {batch} expired", "resolve_text": ""},
        "zh-TW": {"fire": "批次 {batch} 已逾時結束，{total} 行中有 {left} 行沒有執行",
                  "text": "模型 {model}，金鑰 {key}。完成期限到了還有行沒跑完：可能是空閒的位置太少，或執行時段太短。",
                  "resolve": "批次 {batch} 已逾時結束", "resolve_text": ""},
    },
    "budget.80": {
        "en": {"fire": "{who} used {percent}% of its cloud budget for {month}",
               "text": "US${spent} spent of US${budget}.",
               "resolve": "{who}'s cloud budget starts again", "resolve_text": ""},
        "zh-TW": {"fire": "{who}已用掉 {month} 雲端預算的 {percent}%",
                  "text": "已花費 US${spent}，雲端預算為 US${budget}。",
                  "resolve": "{who}的雲端預算已重新計算", "resolve_text": ""},
    },
    "budget.100": {
        "en": {"fire": "{who} used its whole cloud budget for {month}",
               "text": "US${spent} spent of US${budget}. Requests that would cost more are refused until the month "
                       "ends.",
               "resolve": "{who}'s cloud budget starts again", "resolve_text": ""},
        "zh-TW": {"fire": "{who}已用完 {month} 的雲端預算",
                  "text": "已花費 US${spent}，雲端預算為 US${budget}。這個月結束前，會再產生費用的請求都會被拒絕。",
                  "resolve": "{who}的雲端預算已重新計算", "resolve_text": ""},
    },
    "provider.errors": {
        "en": {"fire": "{percent}% of requests to {provider} failed",
               "text": "{errors} of {total} requests in the last 5 minutes ended in an error (5xx, a timeout or no "
                       "connection).",
               "resolve": "{provider} is answering again",
               "resolve_text": "Under {clear}% of requests failed for 10 minutes."},
        "zh-TW": {"fire": "送到 {provider} 的請求有 {percent}% 失敗",
                  "text": "過去 5 分鐘的 {total} 個請求中，有 {errors} 個出錯（5xx、逾時或連不上）。",
                  "resolve": "{provider} 已恢復正常回應",
                  "resolve_text": "連續 10 分鐘失敗的請求都低於 {clear}%。"},
    },
    "gateway.error_rate": {
        "en": {"fire": "{percent}% of /v1 requests failed",
               "text": "{errors} of {total} requests in the last 5 minutes were answered with a 5xx.",
               "resolve": "/v1 errors are back to normal",
               "resolve_text": "Under {clear}% of requests failed for 10 minutes."},
        "zh-TW": {"fire": "/v1 請求有 {percent}% 失敗",
                  "text": "過去 5 分鐘的 {total} 個請求中，有 {errors} 個回應 5xx。",
                  "resolve": "/v1 的錯誤率已恢復正常",
                  "resolve_text": "連續 10 分鐘失敗的請求都低於 {clear}%。"},
    },
    "setup.error": {
        "en": {"fire": "{title}", "text": "{detail}", "resolve": "fixed: {title}", "resolve_text": "",
               "item": "{title}", "resolve_item": "fixed: {title}"},
        "zh-TW": {"fire": "設定健康檢查：{title}", "text": "{detail}", "resolve": "已解決：{title}",
                  "resolve_text": "", "item": "{title}", "resolve_item": "已解決：{title}"},
    },
    "setup.warning": {
        "en": {"fire": "{title}", "text": "{detail}", "resolve": "fixed: {title}", "resolve_text": "",
               "item": "{title}", "resolve_item": "fixed: {title}"},
        "zh-TW": {"fire": "設定健康檢查：{title}", "text": "{detail}", "resolve": "已解決：{title}",
                  "resolve_text": "", "item": "{title}", "resolve_item": "已解決：{title}"},
    },
    "notify.channel_failing": {
        "en": {"fire": "the channel {channel} has failed for over an hour",
               "text": "Its messages are not getting through. Last error: {error}",
               "resolve": "the channel {channel} works again", "resolve_text": ""},
        "zh-TW": {"fire": "通知管道「{channel}」已經失敗超過一小時",
                  "text": "它的訊息一直送不出去。最後的錯誤：{error}",
                  "resolve": "通知管道「{channel}」已恢復正常", "resolve_text": ""},
    },
}

# An extension's finding without templates of its own: sent like a Setup health finding.
FALLBACK = TEMPLATES["setup.error"]

WHO = {
    "en": {"key": "the key {name}", "person": "{name}", "provider": "the provider {name}", "team": "the team {name}"},
    "zh-TW": {"key": "金鑰 {name} ", "person": "{name} ", "provider": "供應商 {name} ", "team": "團隊 {name} "},
}

DIGEST = {
    "en": {"title": "[Forgeyard] Quiet hours summary: {n} alerts",
           "intro": "Held during this channel's quiet hours. Where they stand now:",
           "firing": "still firing", "resolved": "resolved"},
    "zh-TW": {"title": "[Forgeyard] 勿擾時段摘要：{n} 則警示",
              "intro": "以下是這個通知管道在勿擾時段暫緩的警示，以及它們現在的狀態：",
              "firing": "仍在發生", "resolved": "已解除"},
}

GROUP = {
    "en": {"title": "[Forgeyard] {prefix} ({n}): {label}"},
    "zh-TW": {"title": "[Forgeyard] {prefix}（{n} 則）：{label}"},
}

FLAPPING = {
    "en": "It changed state {n} times in the last hour. Nothing more is sent about it until it has stayed the same "
          "for 15 minutes.",
    "zh-TW": "過去一小時內它的狀態變了 {n} 次。在狀態穩定 15 分鐘之前，不會再送出這則警示的訊息。",
}

REPEAT = {"en": "Still firing after {since}.", "zh-TW": "已經持續 {since}。"}


def duration(seconds: float, lang: str) -> str:
    s = max(0, int(seconds))
    days, hours, minutes = s // 86400, s % 86400 // 3600, s % 3600 // 60
    zh = lang == "zh-TW"
    if s < 60:
        return "不到 1 分鐘" if zh else "under a minute"
    if days:
        parts = [(days, "天" if zh else "d"), (hours, "小時" if zh else "h")]
    elif hours:
        parts = [(hours, "小時" if zh else "h"), (minutes, "分鐘" if zh else "min")]
    else:
        parts = [(minutes, "分鐘" if zh else "min")]
    return " ".join(f"{n} {unit}" for n, unit in parts if n)


def joined(items: Iterable[str], lang: str, most: int = 5) -> str:
    items = list(items)
    sep = "、" if lang == "zh-TW" else ", "
    shown = sep.join(items[:most])
    if len(items) > most:
        shown += f" 等 {len(items)} 個" if lang == "zh-TW" else f" and {len(items) - most} more"
    return shown


class _Facts(dict):
    def __missing__(self, key: str) -> str:
        return "?"


def public_facts(facts: Optional[dict]) -> dict:
    """An alert's facts without the evaluator's own bookkeeping (`_`)."""
    return {k: v for k, v in (facts or {}).items() if not k.startswith("_")}


def template(kind: str, lang: str, kinds: Optional[dict] = None) -> dict[str, str]:
    lang = lang if lang in LANGUAGES else "en"
    found = TEMPLATES.get(kind)
    if found is None and kinds and kind in kinds and kinds[kind].templates:
        found = kinds[kind].templates
    if not found:
        found = FALLBACK
    return found.get(lang) or found.get("en") or FALLBACK["en"]


def label(kind: str, lang: str, kinds: Optional[dict] = None) -> str:
    """A kind's name in `lang`: the built-in words, else an extension's `label` (its English when it gave no
    Traditional Chinese), else its id."""
    lang = lang if lang in LANGUAGES else "en"
    found = LABELS[lang].get(kind) or LABELS["en"].get(kind)
    if found:
        return found
    own = getattr((kinds or {}).get(kind), "label", None) or {}
    return own.get(lang) or own.get("en") or kind


def values(alert: NotifyAlert, lang: str, now: datetime) -> _Facts:
    f = _Facts({k: v for k, v in public_facts(alert.facts).items() if not isinstance(v, (dict, list))})
    facts = public_facts(alert.facts)
    end = as_utc(alert.resolved_at) if alert.state == "resolved" and alert.resolved_at else now
    f["away"] = duration((end - as_utc(alert.since_at)).total_seconds(), lang)
    if facts.get("deployments"):
        f["deployments"] = joined(facts["deployments"], lang)
    if alert.kind in ("budget.80", "budget.100"):
        f["who"] = WHO[lang if lang in WHO else "en"].get(facts.get("owner", "key"), "{name}").format(
            name=facts.get("name", "?"))
    if "clear" not in f and facts.get("clear") is not None:
        f["clear"] = facts["clear"]
    return f


def lines(alert: NotifyAlert, event: str, lang: str, now: datetime, kinds: Optional[dict] = None, *,
          item: bool = False) -> tuple[str, str]:
    """(title without the prefix, text) of one alert. `item`: as a line of a grouped message or a digest, whose own
    title already names the kind (a kind's `item` / `resolve_item`, when it has them)."""
    t = template(alert.kind, lang, kinds)
    v = values(alert, lang, now)
    resolved = event == "resolve"
    title = (t.get("resolve") if resolved else t.get("fire")) or t.get("fire") or "{title}"
    if item:
        title = t.get("resolve_item" if resolved else "item") or title
    parts = [t.get("resolve_text", "")] if resolved else [t.get("text", "")]
    facts = public_facts(alert.facts)
    if not resolved:
        if alert.kind == "deployment.failing" and facts.get("failed"):
            parts = [t.get("text_failed", "")]
        for optional in ("deployments", "reason", "ecc", "rows_pending", "rows_failed", "action", "unlisted"):
            if facts.get(optional) and t.get(f"text_{optional}"):
                parts.append(t[f"text_{optional}"])
    text = " ".join(p.format_map(v) for p in parts if p)
    return title.format_map(v), text


def _url(alert: NotifyAlert) -> Optional[str]:
    path = public_facts(alert.facts).get("path")
    return console_url(path) if isinstance(path, str) and path.startswith("/") else console_url("/notifications")


def one(alert: NotifyAlert, event: str, lang: str, *, message_id: str, install: str, now: datetime,
        kinds: Optional[dict] = None) -> Message:
    """The message of one alert's fire, resolve, repeat or flapping notice."""
    lang = lang if lang in LANGUAGES else "en"
    title, text = lines(alert, "resolve" if event == "resolve" else "fire", lang, now, kinds)
    prefix = PREFIX[lang].get(event, PREFIX[lang]["fire"])
    if event == "repeat":
        since = duration((now - as_utc(alert.fired_at or alert.since_at)).total_seconds(), lang)
        text = " ".join(p for p in (text, REPEAT[lang].format(since=since)) if p)
    elif event == "flapping":
        n = len((alert.facts or {}).get("_", {}).get("changes") or [])
        text = FLAPPING[lang].format(n=max(n, 4))
    state = "resolved" if event == "resolve" else "firing"
    colon = "：" if lang == "zh-TW" else ": "
    return Message(id=message_id, group=f"{install}:alert:{alert.id}", kind=alert.kind, state=state,
                   severity=alert.severity, title=f"[Forgeyard] {prefix}{colon}{title}", text=text, at=now,
                   url=_url(alert), scope=alert.scope, facts=public_facts(alert.facts), event=event)


def group(alerts: list[NotifyAlert], event: str, lang: str, *, message_id: str, now: datetime,
          kinds: Optional[dict] = None) -> Message:
    """Several alerts of one kind that came within 30 seconds of each other: one message."""
    lang = lang if lang in LANGUAGES else "en"
    kind = alerts[0].kind
    prefix = PREFIX[lang].get(event, PREFIX[lang]["fire"])
    title = GROUP[lang]["title"].format(prefix=prefix, n=len(alerts), label=label(kind, lang, kinds))
    rows = []
    for a in alerts:
        line, _ = lines(a, "resolve" if event == "resolve" else "fire", lang, now, kinds, item=True)
        rows.append(f"- {line}")
    worst = min((a.severity for a in alerts), key=("error", "warning", "info").index)
    return Message(id=message_id, group=message_id, kind=kind, state="resolved" if event == "resolve" else "firing",
                   severity=worst, title=title, text="\n".join(rows), at=now, url=console_url("/notifications"),
                   scope=None, facts={"alerts": [{"kind": a.kind, "scope": a.scope} for a in alerts]}, event=event)


def digest(alerts: list[NotifyAlert], lang: str, *, message_id: str, now: datetime,
           kinds: Optional[dict] = None) -> Message:
    """What a channel's quiet hours held, sent when they end: each alert once, where it stands now."""
    lang = lang if lang in LANGUAGES else "en"
    d = DIGEST[lang]
    rows = [d["intro"]]
    for a in alerts:
        firing = a.state != "resolved"
        line, _ = lines(a, "fire" if firing else "resolve", lang, now, kinds)
        rows.append(f"- {d['firing'] if firing else d['resolved']}{'：' if lang == 'zh-TW' else ': '}{line}")
    worst = min((a.severity for a in alerts), key=("error", "warning", "info").index)
    return Message(id=message_id, group=message_id, kind="digest", state="firing", severity=worst,
                   title=d["title"].format(n=len(alerts)), text="\n".join(rows), at=now,
                   url=console_url("/notifications?tab=events"), scope=None,
                   facts={"alerts": [{"kind": a.kind, "scope": a.scope, "state": a.state} for a in alerts]},
                   event="digest")


def sample_facts(kind: str) -> dict[str, Any]:
    """Facts of each kind's alerts, for the parity test and the docs."""
    return {
        "machine.offline": {"machine": "gpu-01", "deployments": ["chat-small", "embed-m3"]},
        "machine.gpu_lost": {"machine": "gpu-01"},
        "machine.gpus_changed": {"machine": "gpu-01"},
        "machine.agent_outdated": {"machine": "gpu-01"},
        "gpu.temperature": {"machine": "gpu-01", "gpu": 2, "celsius": 93, "threshold": 90, "clear": 85},
        "gpu.ecc": {"machine": "gpu-01", "gpu": 2, "ecc": 3, "rows_pending": True},
        "gpu.xid": {"machine": "gpu-01", "gpu": 2, "xids": "79 (ROBUST_CHANNEL_GPU_HAS_FALLEN_OFF_THE_BUS)",
                    "action": "CONTACT_SUPPORT"},
        "deployment.failing": {"deployment": "chat-small", "restarts": 4, "reason": "exited with code 1"},
        "deployment.cannot_place": {"deployment": "chat-small"},
        "deployment.slow_wake": {"deployment": "chat-small", "seconds": 240, "usual": 60},
        "cache.full": {"machine": "gpu-01", "free": "12.0 GiB", "total": "500.0 GiB"},
        "budget.80": {"owner": "key", "name": "ci-bot", "percent": 82, "month": "2026-11", "spent": "41.00",
                      "budget": "50.00"},
        "budget.100": {"owner": "team", "name": "ml", "percent": 100, "month": "2026-11", "spent": "50.20",
                       "budget": "50.00"},
        "provider.errors": {"provider": "OpenAI", "percent": 35, "errors": 14, "total": 40, "clear": 5},
        "gateway.error_rate": {"percent": 12, "errors": 9, "total": 75, "clear": 2},
        "setup.error": {"title": "Requests to OpenAI are blocked", "detail": "EGRESS_ALLOWED_HOSTS leaves it out."},
        "setup.warning": {"title": "PUBLIC_URL is not set", "detail": "Links in messages need it."},
        "notify.channel_failing": {"channel": "ops-slack", "error": "Slack answered 404: no_service."},
        "batch.expired": {"batch": "batch_6f0c2a", "model": "chat-small", "key": "nightly-evals", "left": 1200,
                          "total": 5000},
    }.get(kind, {"title": "A finding", "detail": "Its detail."})
