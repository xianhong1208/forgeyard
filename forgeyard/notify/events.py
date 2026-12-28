"""Alerts (1.6.4, #191): what is wrong now, worked out every 15 seconds, and the messages that go out about it.

**State, not calls.** Nothing in the code "raises" an alert. One evaluator looks at what the server already knows
(machines and their heartbeats, GPU temperatures, replicas and their events, this month's budget alerts, the
gateway's request counts, Setup health findings) and compares it with `notify_alerts`: a new condition is *pending*
until its kind's wait is over, then *firing*; a condition gone (for the kind's clear wait) is *resolved*. Nothing
depends on one event being seen, and a restart picks up from the table: an alert already sent is not sent again.

**What goes out** is decided per alert from what the channels last heard of it (`_.sent` in its facts): a firing
alert they have not heard of is sent; a resolved one they heard of firing gets a resolved message (if its kind sends
them); a firing *error* is sent again every 24 hours. Then, per channel:

- grouping: messages of one kind for one channel created within 30 seconds of each other go out as one (the first
  waits 30 seconds for the others, as Alertmanager's group_wait). PagerDuty and the webhook get one message per
  alert: they keep one incident per alert, by its id;
- quiet hours: a warning or info that comes in a channel's daily quiet window waits for the window's end and goes in
  one summary; errors go at once;
- an extension may route an alert to other channels (`notify_route`) or hold it (`notify_hold`, a maintenance
  window): held, nothing is sent; still firing when the hold ends, it is sent then.

**Noise.**
- Server start grace: no alert's wait counts from before 3 minutes after the server started (every machine is
  offline at start until its agent reconnects), so a restart sends nothing when the agents come back.
- Flapping: an alert that fired and resolved 4 times in an hour says so once, then nothing until it has stayed in one
  state for 15 minutes; then where it stands.
- Mute: an admin mutes one alert for 1, 8 or 24 hours. It stays in the console; nothing is sent about it then except
  a resolved message for a firing one the channels heard of (so a PagerDuty incident closes). Still firing when the
  mute ends, it is sent then if the channels never heard of it.
- Acknowledge (1.8.2, #479): an admin marks a firing alert as handled; everyone watching the console sees who and
  when. A firing error is then not sent again every 24 hours; everything else goes out as before. The mark is cleared
  when the alert resolves or fires again.

**Always worked out** (1.8.2, #479): alerts are worked out whether or not a channel is on, so the console shows them
live on every server; with no channel nothing is queued. Setup health runs in the background every ADVISOR_SECONDS (a
minute), the rest every 15 seconds, and the gateway's counters are on. The cost: the EVALUATE_COST note below.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session as DbSession, selectinload

from forgeyard import extensions
from forgeyard.config import get_settings
from forgeyard.db import (
    ApiKey, Batch, BudgetAlert, Deployment, Node, NotifyAlert, NotifyChannel, NotifyDelivery, Provider, ProviderModel,
    Team, User, Workload, WorkloadEvent, as_utc, new_session, utcnow,
)
from forgeyard import notify
from forgeyard.notify import heartbeat, kinds as kinds_mod, xid as xid_mod
from forgeyard.gateway.outcomes import counters

log = logging.getLogger("forgeyard")

TICK_SECONDS = 15.0
GRACE = timedelta(minutes=3)
GROUP_WAIT = timedelta(seconds=30)
FLAP_WINDOW = timedelta(hours=1)
FLAP_CHANGES = 4
FLAP_STABLE = timedelta(minutes=15)
FAILING_AFTER = timedelta(hours=1)
KEEP_RESOLVED = timedelta(days=30)
PRUNE_EVERY = timedelta(hours=1)
FAILING_WINDOW = timedelta(minutes=15)    # deployment.failing counts restarts in this window
SLOW_WAKE_WINDOW = timedelta(hours=1)
SLOW_WAKE_FACTOR = 2.0
BATCH_EXPIRED_WINDOW = timedelta(hours=1)  # batch.expired looks back this far (the evaluator runs every 15 s)
PROVIDER_MIN = 20                         # requests in 5 minutes before a provider's error rate counts
GATEWAY_MIN = 50
CLEAR_RATIO = {"provider.errors": 0.25, "gateway.error_rate": 0.2}   # 20 % fires, under 5 % resolves; 10 % / 2 %
TEMPERATURE_CLEAR = 5                     # °C under the threshold before a hot GPU resolves
MUTE_HOURS = (1, 8, 24)
# Setup health runs in the background this often (while a channel is on until 1.8.2; always since). Measured before choosing (PR 2 of #191): a
# copy of the lab server's data (3 machines, 12 deployments) 54 ms median (42-141, 10 runs), a scratch database with
# 50 machines 76 ms (73-112). Once a minute is the console's own poll while an admin has it open, and costs about
# 0.1 % of one core; the research's 2 minutes was a guess to confirm.
ADVISOR_SECONDS = 60.0
# EVALUATE_COST: worked out with no channel on (1.8.2, #479), measured for the change, 2 runs of 10 ticks each after
# one warm-up, SQLite on a shared host: a copy of the lab server's data (3 machines, 7 deployments) 25 ms a tick
# (24-28), 107 ms (95-134) for the tick that also runs Setup health; a scratch database with 50 machines 14 ms (14-15)
# and 104 ms (102-113). Before, the tick was one query (0.3-0.7 ms). About 180 ms a minute: 0.3 % of one core, on the
# leader only when several servers share a database.
# Channels that keep one item per alert: never grouped, never summed up in a quiet-hours digest.
SINGLE = ("pagerduty", "webhook")
ORDER = ("error", "warning", "info")
KEY_MAX = 160
SCOPE_MAX = 100


# ------------------------------------------------------------------ the server's start
_started: datetime = utcnow()


def server_started(at: Optional[datetime] = None) -> None:
    global _started
    _started = at or utcnow()


def grace_end() -> datetime:
    return as_utc(_started) + GRACE


# ------------------------------------------------------------------ Setup health, in the background
@dataclass
class _Findings:
    at: Optional[datetime] = None
    found: list = field(default_factory=list)
    ms: Optional[float] = None

    def reset(self) -> None:
        self.at, self.found, self.ms = None, [], None


findings = _Findings()


@dataclass
class _Status:
    evaluated_at: Optional[datetime] = None
    channels: int = 0
    last_prune: Optional[datetime] = None

    def reset(self) -> None:
        self.evaluated_at, self.channels, self.last_prune = None, 0, None


status = _Status()


def reset() -> None:
    findings.reset()
    status.reset()
    counters.reset()
    server_started()


def _run_advisor(db: DbSession, now: datetime) -> None:
    from forgeyard import advisor

    started = time.perf_counter()
    found = advisor.run(db, get_settings(), now=now)
    findings.ms = (time.perf_counter() - started) * 1000
    findings.at, findings.found = now, found
    log.debug("Notifications: Setup health ran in the background in %.0f ms (%s findings)", findings.ms, len(found))


# ------------------------------------------------------------------ conditions
@dataclass
class Cond:
    severity: str
    facts: dict
    since: Optional[datetime] = None


@dataclass
class Seen:
    """One kind's conditions now: scope -> Cond; `holding`: scopes not firing now but not clear either (a GPU between
    the clear and the fire temperature, a deployment whose replicas are not all healthy yet)."""
    conds: dict[str, Cond] = field(default_factory=dict)
    holding: set[str] = field(default_factory=set)


def _gib(n: Optional[int]) -> str:
    return f"{(n or 0) / 1024 ** 3:.1f} GiB"


def _machines(db: DbSession, on: kinds_mod.Settings, now: datetime) -> dict[str, Seen]:
    from forgeyard.workloads import placement

    out: dict[str, Seen] = {}
    nodes = db.scalars(select(Node).where(Node.status != "revoked", Node.revoked_at.is_(None))
                       .options(selectinload(Node.accelerators))).all()
    if on.on("machine.offline"):
        seen = out["machine.offline"] = Seen()
        for n in nodes:
            if n.status == "online":
                continue
            held = placement.holding(db, n.id)
            names = sorted({r.workload.name for r in held if r.workload is not None})
            since = as_utc(n.last_heartbeat_at) if n.last_heartbeat_at else as_utc(n.joined_at)
            seen.conds[f"machine:{n.id}"] = Cond("error" if held else "warning",
                                                 {"machine": n.name, "deployments": names,
                                                  "path": f"/machines/{n.id}"}, since)
    if on.on("gpu.temperature"):
        seen = out["gpu.temperature"] = Seen()
        limit = on.threshold("gpu.temperature")
        for n in nodes:
            for a in n.accelerators:
                if a.vendor == "cpu" or a.temperature is None:
                    continue
                scope = f"gpu:{n.id}:{a.index}"
                if n.status != "online":
                    seen.holding.add(scope)   # no new reading: neither hot nor cooled down
                elif a.temperature >= limit:
                    seen.conds[scope] = Cond("warning", {"machine": n.name, "gpu": a.index, "celsius": a.temperature,
                                                         "threshold": int(limit), "clear": int(limit) - TEMPERATURE_CLEAR,
                                                         "path": f"/machines/{n.id}"})
                elif a.temperature >= limit - TEMPERATURE_CLEAR:
                    seen.holding.add(scope)
    if on.on("gpu.ecc"):
        seen = out["gpu.ecc"] = Seen()
        for n in nodes:
            for a in n.accelerators:
                h = (a.detail or {}).get("health") or {}
                if a.vendor == "cpu" or not h:
                    continue
                scope = f"gpu:{n.id}:{a.index}"
                bad = (h.get("ecc_uncorrected") or 0) > 0 or h.get("rows_pending") or h.get("rows_failed")
                if bad:
                    seen.conds[scope] = Cond("error", {"machine": n.name, "gpu": a.index,
                                                       "ecc": int(h.get("ecc_uncorrected") or 0),
                                                       "rows_pending": bool(h.get("rows_pending")),
                                                       "rows_failed": bool(h.get("rows_failed")),
                                                       "path": f"/machines/{n.id}"})
                elif n.status != "online":
                    seen.holding.add(scope)   # no new reading
    if on.on("gpu.xid"):
        seen = out["gpu.xid"] = Seen()
        since = now - XID_WINDOW
        for n in nodes:
            for a in n.accelerators:
                recent = []
                for x in ((a.detail or {}).get("health") or {}).get("xid") or []:
                    at = _iso(x.get("at")) if isinstance(x, dict) else None
                    if at is not None and at >= since and isinstance(x.get("xid"), int):
                        recent.append(x["xid"])
                levels = {xid: xid_mod.severity(xid) for xid in dict.fromkeys(recent)}
                levels = {xid: lv for xid, lv in levels.items() if lv}
                if not levels:
                    continue
                worst = "error" if "error" in levels.values() else "warning"
                actions = sorted({xid_mod.CATALOG[x][1] for x in levels if x in xid_mod.CATALOG})
                unlisted = [str(x) for x in levels if x not in xid_mod.CATALOG]
                seen.conds[f"gpu:{n.id}:{a.index}"] = Cond(worst, {
                    "machine": n.name, "gpu": a.index, "xids": ", ".join(xid_mod.label(x) for x in levels),
                    "action": ", ".join(actions), "unlisted": ", ".join(unlisted), "path": f"/machines/{n.id}"})
    return out


XID_WINDOW = timedelta(hours=1)   # an Xid alert resolves an hour after the last Xid that needs action


def _iso(value) -> Optional[datetime]:
    try:
        return as_utc(datetime.fromisoformat(value))
    except (TypeError, ValueError):
        return None


def _deployments(db: DbSession, on: kinds_mod.Settings, now: datetime) -> dict[str, Seen]:
    from forgeyard.models import trials
    from forgeyard.workloads import starts

    out: dict[str, Seen] = {}
    if not (on.on("deployment.failing") or on.on("deployment.slow_wake")):
        return out
    deps = db.scalars(select(Deployment).where(trials.not_trial()).options(
        selectinload(Deployment.workload).selectinload(Workload.replicas))).all()
    if on.on("deployment.failing"):
        seen = out["deployment.failing"] = Seen()
        need = on.threshold("deployment.failing")
        restarts = dict(db.execute(
            select(WorkloadEvent.workload_id, func.count()).where(
                WorkloadEvent.kind == "state", WorkloadEvent.at >= now - FAILING_WINDOW,
                WorkloadEvent.message.like("%: backoff%")).group_by(WorkloadEvent.workload_id)).all())
        for d in deps:
            w = d.workload
            if w is None or w.desired_state != "running":
                continue
            current = [r for r in w.replicas if r.generation == w.generation]
            failed = [r for r in current if r.final and r.state == "failed"]
            backoff = [r for r in current if not r.final and r.state == "backoff"]
            n = int(restarts.get(w.id, 0))
            scope = f"deployment:{d.id}"
            if failed or (backoff and n >= need):
                last = (failed or backoff)[-1]
                seen.conds[scope] = Cond("error", {"deployment": d.name, "restarts": n, "failed": bool(failed),
                                                   "reason": (last.reason or "")[:200], "path": f"/serving/{d.id}"})
            elif any(r.state not in ("healthy", "running") for r in current if not r.final):
                seen.holding.add(scope)
    if on.on("deployment.slow_wake"):
        seen = out["deployment.slow_wake"] = Seen()
        by_workload = {d.workload_id: d for d in deps}
        woken = db.scalars(select(WorkloadEvent).where(WorkloadEvent.kind == "woken",
                                                       WorkloadEvent.at >= now - SLOW_WAKE_WINDOW)).all()
        for e in woken:
            d = by_workload.get(e.workload_id)
            if d is None:
                continue
            after = db.scalars(select(WorkloadEvent).where(WorkloadEvent.workload_id == e.workload_id,
                                                           WorkloadEvent.kind == starts.READY_KIND,
                                                           WorkloadEvent.id > e.id).order_by(WorkloadEvent.id)
                               .limit(1)).first()
            before = db.scalars(select(WorkloadEvent).where(WorkloadEvent.workload_id == e.workload_id,
                                                            WorkloadEvent.kind == starts.READY_KIND,
                                                            WorkloadEvent.id < e.id).order_by(WorkloadEvent.id.desc())
                                .limit(1)).first()
            a, b = (starts.parse(after.message) if after else None), (starts.parse(before.message) if before else None)
            if a and b and b["seconds"] > 0 and a["seconds"] > SLOW_WAKE_FACTOR * b["seconds"]:
                seen.conds[f"deployment:{d.id}"] = Cond("info", {
                    "deployment": d.name, "seconds": round(a["seconds"]), "usual": round(b["seconds"]),
                    "path": f"/serving/{d.id}"}, as_utc(after.at))
    return out


def usd(micros: int) -> str:
    """Micro-USD as dollars: 2 decimals from a dollar up, else as many as a small budget needs (0.0035)."""
    if abs(micros) >= 1_000_000 or micros == 0:
        return f"{micros / 1e6:,.2f}"
    return f"{micros / 1e6:.6f}".rstrip("0")


BUDGET_PATH = {"key": "/keys", "person": "/usage", "provider": "/cloud", "team": "/teams"}


def _budget_owner(db: DbSession, scope: str, scope_id: int) -> str:
    model = {"key": ApiKey, "provider": Provider, "team": Team}.get(scope)
    if model is not None:
        row = db.get(model, scope_id)
        return getattr(row, "name", None) or f"#{scope_id}"
    user = db.get(User, scope_id)
    return user.username if user is not None else f"#{scope_id}"


def _budgets(db: DbSession, on: kinds_mod.Settings, now: datetime) -> dict[str, Seen]:
    """This month's budget crossings (budget_alerts rows) that came after notifications were set up (the oldest
    channel that is on): adding the first channel mid-month does not announce crossings from weeks before. A revoked
    key's crossing is left out."""
    out: dict[str, Seen] = {}
    wanted = [k for k in ("budget.80", "budget.100") if on.on(k)]
    if not wanted:
        return out
    for k in wanted:
        out[k] = Seen()
    month = now.strftime("%Y-%m")
    since = db.scalar(select(func.min(NotifyChannel.created_at)).where(NotifyChannel.enabled.is_(True)))
    q = select(BudgetAlert).where(BudgetAlert.month == month)
    if since is not None:
        q = q.where(BudgetAlert.at >= as_utc(since))
    for row in db.scalars(q).all():
        k = f"budget.{row.threshold}"
        if k not in out:
            continue
        if row.scope == "key":
            key = db.get(ApiKey, row.scope_id)
            if key is None or key.revoked_at is not None:
                continue
        percent = round(row.spent_micros * 100 / row.budget_micros) if row.budget_micros else row.threshold
        out[k].conds[f"{row.scope}:{row.scope_id}"] = Cond(
            "error" if row.threshold >= 100 else "warning",
            {"owner": row.scope, "name": _budget_owner(db, row.scope, row.scope_id), "month": month,
             "percent": max(percent, row.threshold), "spent": usd(row.spent_micros), "budget": usd(row.budget_micros),
             "path": BUDGET_PATH.get(row.scope, "/usage")}, as_utc(row.at))
    return out


def _batches(db: DbSession, on: kinds_mod.Settings, now: datetime) -> dict[str, Seen]:
    """batch.expired (1.6.6, #192): batches that ended `expired` in the last BATCH_EXPIRED_WINDOW, after the oldest
    channel that is on was made (as budgets). Each fires once; it is never repeated and resolves silently."""
    out: dict[str, Seen] = {}
    if not on.on("batch.expired"):
        return out
    seen = out["batch.expired"] = Seen()
    since = now - BATCH_EXPIRED_WINDOW
    first = db.scalar(select(func.min(NotifyChannel.created_at)).where(NotifyChannel.enabled.is_(True)))
    if first is not None:
        since = max(since, as_utc(first))
    rows = db.scalars(select(Batch).where(Batch.status == "expired", Batch.expired_at >= since)).all()
    keys = {k.id: k for k in db.scalars(select(ApiKey).where(ApiKey.id.in_({b.key_id for b in rows})))} if rows else {}
    for b in rows:
        k = keys.get(b.key_id)
        seen.conds[f"batch:{b.public_id}"] = Cond("warning", {
            "batch": b.public_id, "model": b.model, "key": k.name if k else f"#{b.key_id}",
            "left": max(0, b.total - b.completed - b.failed), "total": b.total,
            "path": f"/batches/{b.public_id}"}, as_utc(b.expired_at))
    return out


def _rates(db: DbSession, on: kinds_mod.Settings, now: datetime) -> dict[str, Seen]:
    out: dict[str, Seen] = {}
    if not (on.on("provider.errors") or on.on("gateway.error_rate")):
        return out
    window = counters.window()
    if on.on("gateway.error_rate"):
        seen = out["gateway.error_rate"] = Seen()
        total = sum(v[0] for v in window.values())
        errors = sum(v[1] for v in window.values())
        _rate(seen, "server", total, errors, GATEWAY_MIN, on.threshold("gateway.error_rate"),
              CLEAR_RATIO["gateway.error_rate"], {"path": "/usage"})
    if on.on("provider.errors"):
        seen = out["provider.errors"] = Seen()
        per_pm: dict[int, tuple[int, int]] = {}
        for target, (total, errors) in window.items():
            if target.startswith("pm:") and target[3:].isdigit():
                per_pm[int(target[3:])] = (total, errors)
        per_provider: dict[int, list[int]] = {}
        names: dict[int, str] = {}
        if per_pm:
            for pm_id, prov_id, name in db.execute(
                    select(ProviderModel.id, Provider.id, Provider.name).join(Provider, Provider.id == ProviderModel.provider_id)
                    .where(ProviderModel.id.in_(list(per_pm)))).all():
                t = per_provider.setdefault(prov_id, [0, 0])
                t[0] += per_pm[pm_id][0]
                t[1] += per_pm[pm_id][1]
                names[prov_id] = name
        for prov_id, (total, errors) in per_provider.items():
            _rate(seen, f"provider:{prov_id}", total, errors, PROVIDER_MIN, on.threshold("provider.errors"),
                  CLEAR_RATIO["provider.errors"], {"provider": names[prov_id], "path": "/cloud"})
    return out


def _rate(seen: Seen, scope: str, total: int, errors: int, least: int, threshold: float, ratio: float,
          facts: dict) -> None:
    percent = errors * 100 / total if total else 0.0
    clear = round(threshold * ratio, 1)
    if total >= least and percent >= threshold:
        seen.conds[scope] = Cond("warning", {**facts, "percent": round(percent), "errors": errors, "total": total,
                                             "clear": f"{clear:g}"})
    elif percent >= clear:
        seen.holding.add(scope)


def failing_channels(db: DbSession, now: datetime) -> list[tuple[NotifyChannel, datetime]]:
    """Channels whose alert messages have failed for FAILING_AFTER or more and have not gone through since (a test
    message does not count either way, except that a test that goes through shows the channel works)."""
    out = []
    for c in db.scalars(select(NotifyChannel).where(NotifyChannel.enabled.is_(True),
                                                    NotifyChannel.last_error_at.is_not(None))).all():
        if c.last_ok_at is not None and as_utc(c.last_ok_at) >= as_utc(c.last_error_at):
            continue
        last_sent = db.scalar(select(func.max(NotifyDelivery.sent_at)).where(
            NotifyDelivery.channel_id == c.id, NotifyDelivery.status == "sent", NotifyDelivery.event != "test"))
        q = select(func.min(NotifyDelivery.created_at)).where(
            NotifyDelivery.channel_id == c.id, NotifyDelivery.status.in_(("failed", "dropped")),
            NotifyDelivery.attempts > 0, NotifyDelivery.event != "test")
        if last_sent is not None:
            q = q.where(NotifyDelivery.created_at > last_sent)
        first = db.scalar(q)
        if first is not None and now - as_utc(first) >= FAILING_AFTER:
            out.append((c, as_utc(first)))
    return out


def _channels_failing(db: DbSession, on: kinds_mod.Settings, now: datetime) -> dict[str, Seen]:
    if not on.on("notify.channel_failing"):
        return {}
    seen = Seen()
    for c, since in failing_channels(db, now):
        seen.conds[f"channel:{c.id}"] = Cond("warning", {"channel": c.name, "channel_id": c.id,
                                                         "error": (c.last_error or "")[:200],
                                                         "path": "/notifications"}, since)
    return {"notify.channel_failing": seen}


def _from_findings(db: DbSession, on: kinds_mod.Settings, now: datetime) -> dict[str, Seen]:
    """The kinds made of Setup health findings, from the last background run (none before the first)."""
    wanted = {k.name for k in on.kinds.values() if (k.findings or k.name.startswith("setup.")) and on.on(k.name)}
    if not wanted:
        return {}
    if findings.at is None or (now - findings.at).total_seconds() >= ADVISOR_SECONDS:
        _run_advisor(db, now)
    by_finding = kinds_mod.finding_kinds(on.kinds)
    out = {k: Seen() for k in wanted}
    nodes = {f"machine:{n.id}": n for n in db.scalars(select(Node)).all()}
    deps = {f"deployment:{d.id}": d for d in db.scalars(select(Deployment)).all()}
    for f in findings.found:
        kind = by_finding.get(f.id)
        if kind is None:
            if f.id in kinds_mod.COVERED or f.severity == "info":
                continue
            kind = "setup.error" if f.severity == "error" else "setup.warning"
        if kind not in out:
            continue
        k = on.kinds[kind]
        facts: dict[str, Any] = {"title": f.title[:300], "detail": f.detail[:1000], "finding": f.id}
        if f.facts:
            facts.update({key: v for key, v in f.facts.items() if not str(key).startswith("_")})
        node, dep = nodes.get(f.scope), deps.get(f.scope)
        if node is not None:
            facts.update({"machine": node.name})
            if kind == "cache.full":
                cache = node.model_cache or {}
                facts.update({"free": _gib(cache.get("free_bytes")), "total": _gib(cache.get("total_bytes"))})
        if dep is not None:
            facts.update({"deployment": dep.name})
        facts["path"] = f.fix_url if isinstance(f.fix_url, str) and f.fix_url.startswith("/") else "/start"
        scope = f.key if kind.startswith("setup.") or k.extension else f.scope
        severity = f.severity if kind.startswith("setup.") or k.extension else k.severity
        scope = scope[:SCOPE_MAX]
        prior = out[kind].conds.get(scope)
        if prior is None or ORDER.index(severity) < ORDER.index(prior.severity):
            out[kind].conds[scope] = Cond(severity, facts)
    return out


SOURCES = (_machines, _deployments, _budgets, _batches, _rates, _channels_failing, _from_findings)


def observe(db: DbSession, on: kinds_mod.Settings, now: datetime) -> dict[str, Seen]:
    """Every kind that is on, worked out now (a source that fails is logged; its kinds keep their state)."""
    out: dict[str, Seen] = {}
    for source in SOURCES:
        try:
            out.update(source(db, on, now))
        except Exception:
            log.exception("Notifications: working out %s failed; its alerts stay as they are", source.__name__)
    return out


# ------------------------------------------------------------------ quiet hours
def quiet_end(quiet: Optional[dict], now: datetime) -> Optional[datetime]:
    """The end of the channel's quiet window when `now` is in it, else None."""
    if not isinstance(quiet, dict) or not quiet.get("start") or not quiet.get("end"):
        return None
    try:
        tz = ZoneInfo(quiet.get("tz") or "UTC")
        sh, sm = (int(x) for x in quiet["start"].split(":"))
        eh, em = (int(x) for x in quiet["end"].split(":"))
    except (ValueError, ZoneInfoNotFoundError, AttributeError):
        return None
    local = now.astimezone(tz)
    start_m, end_m, cur = sh * 60 + sm, eh * 60 + em, local.hour * 60 + local.minute
    if start_m == end_m:
        return None
    inside = start_m <= cur < end_m if start_m < end_m else (cur >= start_m or cur < end_m)
    if not inside:
        return None
    end = local.replace(hour=eh, minute=em, second=0, microsecond=0)
    if end <= local:
        end += timedelta(days=1)
    return end.astimezone(now.tzinfo or ZoneInfo("UTC"))


# ------------------------------------------------------------------ queuing
def _book(alert: NotifyAlert) -> dict:
    facts = dict(alert.facts or {})
    book = dict(facts.get("_") or {})
    return book


def _set_book(alert: NotifyAlert, book: dict) -> None:
    """Keep the evaluator's notes on the alert; nothing is written when they did not change."""
    facts = dict(alert.facts or {})
    if facts.get("_") == book:
        return
    facts["_"] = book
    alert.facts = facts


def takes(channel: NotifyChannel, kind: str) -> bool:
    return channel.kinds is None or kind in (channel.kinds or [])


def queue(db: DbSession, alert: NotifyAlert, channel: NotifyChannel, event: str, now: datetime) -> NotifyDelivery:
    """One message about `alert` for `channel`, with quiet hours and grouping applied (the caller commits)."""
    from forgeyard.notify import outbox

    next_at = now
    if event in ("fire", "resolve", "flapping") and alert.severity != "error":
        end = quiet_end(channel.quiet, now)
        if end is not None:
            row = outbox.enqueue(db, channel.id, "digest", alert_id=alert.id, now=now)
            row.next_at = end
            return row
    if event in ("fire", "resolve", "repeat") and channel.kind not in SINGLE:
        sibling = db.scalar(select(NotifyDelivery.next_at).join(NotifyAlert, NotifyAlert.id == NotifyDelivery.alert_id)
                            .where(NotifyDelivery.channel_id == channel.id, NotifyDelivery.event == event,
                                   NotifyDelivery.status == "pending", NotifyDelivery.attempts == 0,
                                   NotifyDelivery.created_at >= now - GROUP_WAIT, NotifyAlert.kind == alert.kind)
                            .order_by(NotifyDelivery.id).limit(1))
        next_at = as_utc(sibling) if sibling is not None else now + GROUP_WAIT
    row = outbox.enqueue(db, channel.id, event, alert_id=alert.id, now=now)
    row.next_at = next_at
    return row


def _send(db: DbSession, alert: NotifyAlert, event: str, channels: list[NotifyChannel], now: datetime) -> int:
    """Queue a message about `alert` for the channels that take it; how many were queued. None with
    FORGEYARD_NOTIFY=off: the alert is then not marked as heard, so one still firing when sending is on again goes out then."""
    if not notify.sending():
        return 0
    targets = [c for c in channels if takes(c, alert.kind)]
    if alert.kind == "notify.channel_failing":
        own = (alert.facts or {}).get("channel_id")
        targets = [c for c in targets if c.id != own]
    targets = extensions.registry.notify_channels(db, alert, targets)
    for c in targets:
        queue(db, alert, c, event, now)
    return len(targets)


# ------------------------------------------------------------------ one evaluation
def _change(alert: NotifyAlert, book: dict, now: datetime) -> None:
    """The alert fired or resolved: counted for flapping."""
    changes = [c for c in book.get("changes", []) if now - datetime.fromisoformat(c) < FLAP_WINDOW]
    changes.append(now.isoformat())
    book["changes"] = changes
    book["last_change"] = now.isoformat()
    alert.flaps = len(changes)
    if len(changes) >= FLAP_CHANGES and not book.get("flapping"):
        book["flapping"] = True
        book["flap_new"] = True


def _deliver(db: DbSession, alert: NotifyAlert, kind: kinds_mod.Kind, channels: list[NotifyChannel],
             now: datetime) -> None:
    book = _book(alert)
    sent = book.get("sent")
    muted = alert.muted_until is not None and as_utc(alert.muted_until) > now
    held = extensions.registry.notify_held(db, alert, now)
    book["held"] = held
    if book.get("flapping"):
        last = datetime.fromisoformat(book["last_change"]) if book.get("last_change") else now
        if book.pop("flap_new", False) and not muted and not held:
            if _send(db, alert, "flapping", channels, now):
                book["sent"] = "flapping"
                alert.last_sent_at = now
            _set_book(alert, book)
            return
        if now - last < FLAP_STABLE:
            _set_book(alert, book)
            return
        book["flapping"] = False
        book["changes"] = []
    if alert.state == "firing":
        if sent != "fire" and not muted and not held:
            if _send(db, alert, "fire", channels, now):
                book["sent"] = "fire"
                alert.last_sent_at = now
        elif (sent == "fire" and alert.severity == "error" and kind.repeat and not muted and not held
              and alert.acked_at is None and alert.last_sent_at is not None and (now - as_utc(alert.last_sent_at)).total_seconds() >= kind.repeat):
            if _send(db, alert, "repeat", channels, now):
                alert.last_sent_at = now
    elif alert.state == "resolved" and sent in ("fire", "flapping") and not held:
        if kind.resolve:
            if _send(db, alert, "resolve", channels, now):
                alert.last_sent_at = now
        book["sent"] = "resolve"
    _set_book(alert, book)


def _unack(alert: NotifyAlert) -> None:
    """It resolved or fired again: an acknowledgement was about the time before."""
    alert.acked_at, alert.acker = None, None


def evaluate(now: Optional[datetime] = None) -> dict:
    """One evaluation (in a worker thread): conditions, alert states, the messages they need. What it did."""
    now = now or utcnow()
    db = new_session()
    try:
        channels = list(db.scalars(select(NotifyChannel).where(NotifyChannel.enabled.is_(True))
                                   .order_by(NotifyChannel.id)).all())
        counters.active = True
        status.channels = len(channels)
        on = kinds_mod.load(db)
        seen = observe(db, on, now)
        alerts = {a.key: a for a in db.scalars(select(NotifyAlert)).all()}
        gone: set[str] = set()
        fired = resolved = 0
        gend = grace_end()
        for name, s in seen.items():
            kind = on.kind(name)
            conds = {scope[:SCOPE_MAX]: c for scope, c in s.conds.items()}
            holding = {scope[:SCOPE_MAX] for scope in s.holding}
            for scope, cond in conds.items():
                key = f"{name}@{scope}"[:KEY_MAX]
                a = alerts.get(key)
                if a is None:
                    a = NotifyAlert(key=key, kind=name, scope=scope, severity=cond.severity, state="pending",
                                    facts={**cond.facts, "_": {}}, since_at=cond.since or now, flaps=0)
                    db.add(a)
                    alerts[key] = a
                elif a.state == "resolved":
                    a.state, a.since_at, a.resolved_at = "pending", cond.since or now, None
                book = _book(a)
                book.pop("clear_since", None)
                a.severity = cond.severity
                if a.state == "pending" and now >= max(as_utc(a.since_at), gend) + timedelta(seconds=kind.wait):
                    a.state, a.fired_at = "firing", now
                    _change(a, book, now)
                    fired += 1
                if a.facts != {**cond.facts, "_": book}:
                    a.facts = {**cond.facts, "_": book}
            for a in [a for a in alerts.values() if a.kind == name and a.state in ("pending", "firing")]:
                if a.scope in conds:
                    continue
                book = _book(a)
                if a.state == "pending":
                    if a.fired_at is None:      # it never fired: as if it had never been
                        db.delete(a)
                        gone.add(a.key)
                    else:                       # it fired before and came back for less than its wait: silently over
                        a.state, a.resolved_at = "resolved", now
                    continue
                if a.scope in holding:
                    book.pop("clear_since", None)
                    _set_book(a, book)
                    continue
                since = datetime.fromisoformat(book["clear_since"]) if book.get("clear_since") else now
                book["clear_since"] = since.isoformat()
                if (now - since).total_seconds() >= kind.clear_wait:
                    a.state, a.resolved_at = "resolved", now
                    _unack(a)
                    book.pop("clear_since", None)
                    _change(a, book, now)
                    resolved += 1
                _set_book(a, book)
        # A kind turned off: its alerts end, silently.
        for a in alerts.values():
            if a.key in gone or a.state not in ("pending", "firing") or a.kind not in on.kinds or on.on(a.kind):
                continue
            if a.fired_at is None:
                db.delete(a)
                gone.add(a.key)
                continue
            a.state, a.resolved_at = "resolved", now
            _unack(a)
            book = _book(a)
            book["sent"] = "resolve"
            _set_book(a, book)
        db.flush()
        for a in alerts.values():
            if a.key in gone or a.kind not in on.kinds or a.state == "pending":
                continue
            book = _book(a)
            if a.state == "resolved" and book.get("sent") not in ("fire", "flapping") and not book.get("flapping"):
                continue
            _deliver(db, a, on.kind(a.kind), channels, now)
        if status.last_prune is None or now - status.last_prune >= PRUNE_EVERY:
            db.execute(delete(NotifyAlert).where(NotifyAlert.state == "resolved",
                                                 NotifyAlert.resolved_at < now - KEEP_RESOLVED)
                       .execution_options(synchronize_session=False))
            status.last_prune = now
        db.commit()
        status.evaluated_at = now
        return {"channels": len(channels), "fired": fired, "resolved": resolved}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


async def run_forever() -> None:
    while True:
        await asyncio.sleep(TICK_SECONDS)
        if not extensions.registry.is_leader("alerts"):   # 1.8.0 (#196): one server of several works alerts out
            heartbeat.passed("alerts")   # this loop is well: it has nothing to do here
            continue
        try:
            await asyncio.to_thread(evaluate)
        except Exception:
            log.exception("Working out notifications failed; trying again shortly")
        else:
            heartbeat.passed("alerts")      # the heartbeat ping follows this loop's rounds (1.6.4 PR 3)


# ------------------------------------------------------------------ the console
def mute(db: DbSession, alert: NotifyAlert, hours: int, now: datetime) -> Optional[datetime]:
    alert.muted_until = now + timedelta(hours=hours) if hours else None
    return alert.muted_until


def ack(alert: NotifyAlert, user: User, now: datetime) -> bool:
    """An admin marks a firing alert as handled (1.8.2, #479). False when it was already: the first mark stays."""
    if alert.acked_at is not None:
        return False
    alert.acked_at, alert.acker = now, user
    return True


def alert_out(a: NotifyAlert, now: datetime) -> dict:
    from forgeyard.notify.templates import public_facts

    book = (a.facts or {}).get("_") or {}
    muted = a.muted_until is not None and as_utc(a.muted_until) > now
    return {"id": a.id, "key": a.key, "kind": a.kind, "scope": a.scope, "severity": a.severity, "state": a.state,
            "facts": public_facts(a.facts), "since_at": a.since_at, "fired_at": a.fired_at,
            "resolved_at": a.resolved_at, "last_sent_at": a.last_sent_at,
            "muted_until": a.muted_until if muted else None, "flapping": bool(book.get("flapping")),
            "held": book.get("held"), "sent": book.get("sent"),
            # 1.8.2 (#479): who marked it as handled, and when (null: nobody; an account deleted since: by null).
            "acked_at": a.acked_at, "acked_by": a.acker.username if a.acker is not None else None,
            "changed_at": a.changed_at}
