"""Usage statistics: requests, errors, limit refusals, prompt and completion tokens and latency, per
UTC day, source (an API key, or the console's playground), key, user, model and target (1.2: "local",
or "pm:<id>" for a provider's model, so cloud traffic can be priced; plus cached and reasoning tokens
and the requests that spilled from the first tier).

Requests are counted in memory and written to `usage_daily` every few seconds (and when the
server stops, and before the Usage page reads), so a busy gateway does not write the database
once per request. Latency is kept as a histogram per row (`BUCKETS_MS`), so p50 and p95 can be read
for any selection of rows; they are interpolated within a bucket.

Tokens come from the engine's own `usage` (prompt_tokens, completion_tokens; embeddings and rerank
report only input tokens; providers' usage is read by forgeyard/gateway/quirks.py). Each request's
cost (forgeyard/gateway/pricing.py) is added to its row when it finishes: micro-USD, 0 for local
targets, and requests whose cost is unknown are counted as unpriced instead.

1.3 adds one counter per unit of the new model kinds (UNITS, migration 0012): media items sent in
chat (filled since multimodal chat), characters, images, kilopixels, media milliseconds, bytes in
and out, and busy milliseconds (filled by the PRs that add those kinds). Every one is 0 on rows
from before.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from forgeyard import extensions
from forgeyard.db import ApiKey, Provider, ProviderModel, Team, UsageDaily, new_session
from forgeyard.gateway import pricing
from forgeyard.workloads import gpu_hours

log = logging.getLogger("forgeyard")

# The sources whose rows belong to an API key, and so to its team (1.6.1); 1.6.6 (#192): a batch line ("batch") is one.
KEY_SOURCES = ("api", "batch")
# Upper bounds (ms) of the latency buckets; one more bucket holds everything slower.
FLUSH_SECONDS = 5.0   # usage counted in memory is written to the database this often (and on shutdown)
BUCKETS_MS = (50, 100, 200, 400, 800, 1600, 3200, 6400, 12800, 25600, 51200, 102400, 204800, 409600)


def bucket_of(ms: float) -> int:
    for i, bound in enumerate(BUCKETS_MS):
        if ms <= bound:
            return i
    return len(BUCKETS_MS)


def percentile(buckets: list[int], q: float) -> Optional[float]:
    """The q-quantile (0..1) in ms from bucket counts, interpolated within its bucket."""
    total = sum(buckets)
    if total == 0:
        return None
    rank = q * total
    seen = 0
    for i, n in enumerate(buckets):
        if n and seen + n >= rank:
            lo = BUCKETS_MS[i - 1] if i > 0 else 0
            hi = BUCKETS_MS[i] if i < len(BUCKETS_MS) else BUCKETS_MS[-1] * 2
            return round(lo + (hi - lo) * max(0.0, rank - seen) / n, 1)
        seen += n
    return float(BUCKETS_MS[-1])


@dataclass
class _Count:
    deployment_id: Optional[int] = None
    requests: int = 0
    errors: int = 0
    limited: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    spilled: int = 0
    cost_picos: int = 0
    unpriced: int = 0
    cost_reported: int = 0
    cost_estimated: int = 0
    media_items: int = 0
    characters: int = 0
    images: int = 0
    kilopixels: int = 0
    media_ms: int = 0
    bytes_in: int = 0
    bytes_out: int = 0
    busy_ms: int = 0
    latency_ms_sum: int = 0
    buckets: list[int] = field(default_factory=lambda: [0] * (len(BUCKETS_MS) + 1))

    def add_cost(self, picos: Optional[int], method: str) -> None:
        if picos is None or method == pricing.UNPRICED:
            self.unpriced += 1
            return
        self.cost_picos += max(0, int(picos))
        self.cost_reported += 1 if method == pricing.REPORTED else 0
        self.cost_estimated += 1 if method == pricing.ESTIMATED else 0

    def merge(self, c: "_Count") -> None:
        for name in COUNTS:
            setattr(self, name, getattr(self, name) + getattr(c, name))
        self.buckets = [a + b for a, b in zip(self.buckets, c.buckets)]
        self.deployment_id = self.deployment_id or c.deployment_id


# The units added in 1.3 (migration 0012): one column each in usage_daily, 0 when a request has none.
UNITS = ("media_items", "characters", "images", "kilopixels", "media_ms", "bytes_in", "bytes_out", "busy_ms")
COUNTS = ("requests", "errors", "limited", "prompt_tokens", "completion_tokens", "cached_tokens", "reasoning_tokens",
          "spilled", "cost_picos", "unpriced", "cost_reported", "cost_estimated", "latency_ms_sum") + UNITS


def day_of(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()


def _written(slot: tuple, c: _Count, team_id: int = 0) -> dict:
    """One row's increment as an extension's usage observer gets it: where it was counted and what was added (cost in
    pico-USD, as counted)."""
    day, source, key_id, user_id, username, model, target, _deployment = slot
    return {"day": day, "source": source, "key_id": key_id, "user_id": user_id, "username": username, "model": model,
            "target": target, "deployment_id": c.deployment_id, "team_id": team_id,
            **{name: getattr(c, name) for name in COUNTS}}


def teams_of_keys(db: DbSession, key_ids: set) -> dict[int, int]:
    """key id -> its team's id, for team keys (1.6.1, #190). A key's team is fixed when it is made, so the key decides
    the team of its usage rows; keys without a team (and keys that are gone) are not in the answer."""
    if not key_ids:
        return {}
    return {k: t for k, t in db.execute(select(ApiKey.id, ApiKey.team_id).where(
        ApiKey.id.in_(key_ids), ApiKey.team_id.is_not(None))).all()}


class Recorder:
    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        # 1.6.1 (#190): GPU hours, counted on each write (forgeyard/workloads/gpu_hours.py).
        self.gpu = gpu_hours.Meter(clock)
        self._lock = threading.Lock()
        self._flush_lock = threading.Lock()
        self._pending: dict[tuple, _Count] = {}
        # Per slot, what the written micro-dollars were rounded by (within half a micro-dollar either
        # way), taken into the next write so cheap requests add up exactly.
        self._carry: dict[tuple, int] = {}

    def reset(self) -> None:
        with self._lock:
            self._pending.clear()
            self._carry.clear()
        self.gpu.reset()

    def record(self, *, source: str, key_id: int, user_id: int, username: str, model: str,
               deployment_id: Optional[int], status: int, latency_ms: float, prompt_tokens: int = 0,
               completion_tokens: int = 0, limited: bool = False, target: str = "local", cached_tokens: int = 0,
               reasoning_tokens: int = 0, spilled: bool = False, cost_picos: Optional[int] = 0,
               cost_method: str = pricing.LOCAL, units: Optional[dict] = None, request: bool = True) -> None:
        """One finished request. cost_picos None (or cost_method "unpriced"): its cost is unknown.
        `units`: the request's counts of UNITS ({"media_items": 2}); unknown names are ignored. `request` False (1.5.5):
        only the units are added, to the request counted on its own when it ends (a video job's start image, counted
        when the job is accepted)."""
        # 1.7.0 (#458): the deployment is part of the slot, so two local deployments under one served name keep
        # their own counts.
        slot = (day_of(self.clock()), source, int(key_id or 0), int(user_id or 0), username or "", (model or "")[:128],
                (target or "local")[:32], deployment_id)
        with self._lock:
            c = self._pending.get(slot)
            if c is None:
                c = self._pending[slot] = _Count(deployment_id=deployment_id)
            for name, n in (units or {}).items():
                if name in UNITS:
                    setattr(c, name, getattr(c, name) + max(0, int(n or 0)))
            if not request:
                return
            c.requests += 1
            c.errors += 1 if status >= 400 and status != 499 else 0  # 499: the client went away
            c.limited += 1 if limited else 0
            c.prompt_tokens += max(0, int(prompt_tokens or 0))
            c.completion_tokens += max(0, int(completion_tokens or 0))
            c.cached_tokens += max(0, int(cached_tokens or 0))
            c.reasoning_tokens += max(0, int(reasoning_tokens or 0))
            c.spilled += 1 if spilled else 0
            c.add_cost(cost_picos, cost_method)
            c.latency_ms_sum += int(latency_ms)
            c.buckets[bucket_of(latency_ms)] += 1

    def flush(self, db: Optional[DbSession] = None) -> int:
        """Write what was counted, and (1.6.1, #190) the GPU time the replicas held since the last write; returns the
        number of usage rows touched."""
        with self._flush_lock:
            with self._lock:
                pending, self._pending = self._pending, {}
            own = db is None
            db = db or new_session()
            carry: dict[tuple, int] = {}
            try:
                # 1.6.1 (#190): an API key's requests count to its team (none for the Playground and personal keys).
                teams = teams_of_keys(db, {slot[2] for slot in pending if slot[1] in KEY_SOURCES and slot[2]})
                for slot, c in pending.items():
                    day, source, key_id, user_id, username, model, target, deployment_id = slot
                    picos = c.cost_picos + self._carry.get(slot, 0)
                    micros = pricing.micros_of(picos)
                    if picos != micros * pricing.PICOS_PER_MICRO:
                        carry[slot] = picos - micros * pricing.PICOS_PER_MICRO
                    row = db.scalar(select(UsageDaily).where(
                        UsageDaily.day == day, UsageDaily.source == source, UsageDaily.key_id == key_id,
                        UsageDaily.user_id == user_id, UsageDaily.model == model, UsageDaily.target == target,
                        func.coalesce(UsageDaily.deployment_id, 0) == (deployment_id or 0)))
                    if row is None:
                        row = UsageDaily(day=day, source=source, key_id=key_id, user_id=user_id, username=username,
                                         model=model, target=target, deployment_id=deployment_id,
                                         team_id=teams.get(key_id, 0) if source in KEY_SOURCES else 0, requests=0, errors=0, limited=0, prompt_tokens=0,
                                         completion_tokens=0, cached_tokens=0, reasoning_tokens=0, spilled=0,
                                         cost_micros=0, unpriced=0, cost_reported=0, cost_estimated=0,
                                         **{name: 0 for name in UNITS}, latency_ms_sum=0,
                                         latency_buckets=[0] * (len(BUCKETS_MS) + 1))
                        db.add(row)
                    row.username = username or row.username
                    row.requests += c.requests
                    row.errors += c.errors
                    row.limited += c.limited
                    row.prompt_tokens += c.prompt_tokens
                    row.completion_tokens += c.completion_tokens
                    row.cached_tokens = (row.cached_tokens or 0) + c.cached_tokens
                    row.reasoning_tokens = (row.reasoning_tokens or 0) + c.reasoning_tokens
                    row.spilled = (row.spilled or 0) + c.spilled
                    row.cost_micros = (row.cost_micros or 0) + micros
                    row.unpriced = (row.unpriced or 0) + c.unpriced
                    row.cost_reported = (row.cost_reported or 0) + c.cost_reported
                    row.cost_estimated = (row.cost_estimated or 0) + c.cost_estimated
                    for name in UNITS:
                        setattr(row, name, (getattr(row, name) or 0) + getattr(c, name))
                    row.latency_ms_sum += c.latency_ms_sum
                    merged = list(row.latency_buckets or [])
                    merged += [0] * (len(c.buckets) - len(merged))
                    row.latency_buckets = [a + b for a, b in zip(merged, c.buckets)]
                self.gpu.collect(db, self.clock())
                db.commit()
                self.gpu.committed()
                with self._lock:
                    for slot in pending:
                        self._carry.pop(slot, None)
                    self._carry.update(carry)
                    today = day_of(self.clock())
                    self._carry = {k: v for k, v in self._carry.items() if k[0] >= today}
                if pending and extensions.registry.usage_observers:   # 1.6.1 (#190): what this write added, to an extension
                    extensions.registry.usage_written([
                        _written(slot, c, teams.get(slot[2], 0) if slot[1] in KEY_SOURCES else 0) for slot, c in pending.items()])
            except Exception:
                db.rollback()
                self.gpu.failed()
                with self._lock:  # keep the counts for the next try
                    for slot, c in pending.items():
                        self._pending.setdefault(slot, _Count()).merge(c)
                raise
            finally:
                if own:
                    db.close()
            return len(pending)

    async def run_forever(self, interval: float) -> None:
        from forgeyard.gateway import requestlog

        while True:
            await asyncio.sleep(interval)
            try:
                await asyncio.to_thread(self.flush)
            except Exception:  # a locked database now and then must not stop the counting
                log.exception("Writing gateway usage failed; trying again")
            # 1.6.3 (#40): the request log after the usage rows, in its own transactions (its failure never loses usage).
            try:
                await asyncio.to_thread(requestlog.write_and_refresh)
            except Exception:
                log.exception("Writing the request log failed; its rows wait in memory for the next try")


recorder = Recorder()


# ------------------------------------------------------------------ reading
GROUPS = ("day", "model", "key", "user", "source", "target", "provider", "team")


@dataclass
class TargetInfo:
    name: str                 # "Local replicas", "<provider>/<model>"
    provider_id: str          # "local", "p:<id>", "deleted"
    provider: str             # "Local replicas", the provider's name
    cloud: bool               # a provider outside your network


def summary(db: DbSession, *, days: int = 7, user_id: Optional[int] = None, deployment_id: Optional[int] = None,
            group_by: str = "model", today: Optional[str] = None, team_id: Optional[int] = None) -> dict:
    """Totals and one row per group over the last `days` days (today included), with cost; the
    totals also split local (replicas and providers inside your network) from cloud."""
    end = datetime.fromisoformat(today).date() if today else datetime.now(timezone.utc).date()
    first = (end - timedelta(days=max(1, days) - 1)).isoformat()
    q = select(UsageDaily).where(UsageDaily.day >= first, UsageDaily.day <= end.isoformat())
    if user_id is not None:
        q = q.where(UsageDaily.user_id == user_id)
    if deployment_id is not None:
        q = q.where(UsageDaily.deployment_id == deployment_id)
    if team_id is not None:
        q = q.where(UsageDaily.team_id == team_id)
    rows = db.scalars(q).all()
    label, targets = labeler(db, rows, group_by)

    groups: dict[str, dict] = {}
    total = _empty("total", "Total")
    split = {"local": _empty("local", "Local"), "cloud": _empty("cloud", "Cloud")}
    for r in rows:
        gid, name = label(r)
        g = groups.setdefault(gid, _empty(gid, name))
        if group_by in ("target", "provider"):
            g["cloud"] = targets[r.target or "local"].cloud
        where = split["cloud" if targets[r.target or "local"].cloud else "local"]
        for target in (g, total, where):
            _add(target, r)
    out = [_finish(g) for g in groups.values()]
    if group_by == "day":
        out.sort(key=lambda g: g["id"])
    else:
        out.sort(key=lambda g: (-g["requests"], g["name"]))
    totals = _finish(total)
    totals["split"] = {k: _finish(v) for k, v in split.items()}
    return {"from": first, "to": end.isoformat(), "days": days, "group_by": group_by, "total": totals, "rows": out}


# ------------------------------------------------------------------ over time (1.4)
STEPS = ("day", "week", "month")
SPLITS = ("none", "key", "model", "provider", "user", "team", "source")   # 1.6.6: source (live or batch)
SERIES_METRICS = ("requests", "errors", "prompt_tokens", "completion_tokens", "tokens", "cost_micros") + UNITS
# How far back each view may reach: a year of days, two years of weeks, three years of months.
MAX_PERIODS = {"day": 366, "week": 104, "month": 36}
SERIES_TOP = 5   # lines drawn by name; the rest are summed into one "Other" line


def period_start(d: date, step: str) -> date:
    """The first day of the period `d` is in: the day itself, its week's Monday, or its month's first day."""
    if step == "week":
        return d - timedelta(days=d.weekday())
    if step == "month":
        return d.replace(day=1)
    return d


def _months_back(d: date, n: int) -> date:
    m = d.year * 12 + d.month - 1 - n
    return date(m // 12, m % 12 + 1, 1)


def _next_start(start: date, step: str) -> date:
    if step == "week":
        return start + timedelta(days=7)
    if step == "month":
        return _months_back(start, -1)
    return start + timedelta(days=1)


def period_list(end: date, step: str, count: int) -> list[tuple[date, date]]:
    """The last `count` periods up to and including the one `end` is in, oldest first, as (first day,
    last day); the last one ends at `end` (it is still going on)."""
    current = period_start(end, step)
    if step == "month":
        first = _months_back(current, count - 1)
    else:
        first = current - timedelta(days=(7 if step == "week" else 1) * (count - 1))
    out = []
    start = first
    while start <= current:
        nxt = _next_start(start, step)
        out.append((start, min(nxt - timedelta(days=1), end)))
        start = nxt
    return out


def _metric(r: UsageDaily, metric: str) -> int:
    if metric == "tokens":
        return (r.prompt_tokens or 0) + (r.completion_tokens or 0)
    return getattr(r, metric) or 0


def series(db: DbSession, *, step: str = "day", periods: int = 30, split: str = "none", metric: str = "requests",
           user_id: Optional[int] = None, today: Optional[str] = None, top: int = SERIES_TOP,
           team_id: Optional[int] = None) -> dict:
    """One value of `metric` per period (day, week or month, UTC) over the last `periods` periods, for
    the total or per key, model, provider or person: the Usage page's charts. Summed from the daily
    rows, so every view comes from the same numbers as the tables. Groups whose metric is 0 over the
    whole range are left out (`omitted`); past the `top` largest, the rest add up to one "Other"
    line. `totals` has every metric over the range, so the page offers only the ones in use."""
    end = datetime.fromisoformat(today).date() if today else datetime.now(timezone.utc).date()
    spans = period_list(end, step, max(1, periods))
    first = spans[0][0]
    q = select(UsageDaily).where(UsageDaily.day >= first.isoformat(), UsageDaily.day <= end.isoformat())
    if user_id is not None:
        q = q.where(UsageDaily.user_id == user_id)
    if team_id is not None:
        q = q.where(UsageDaily.team_id == team_id)
    rows = db.scalars(q).all()
    label, targets = labeler(db, rows, split)
    index = {s.isoformat(): i for i, (s, _) in enumerate(spans)}
    n = len(spans)

    groups: dict[str, dict] = {}
    total = [0] * n
    totals = {m: 0 for m in SERIES_METRICS}
    for r in rows:
        i = index[period_start(date.fromisoformat(r.day), step).isoformat()]
        for m in SERIES_METRICS:
            totals[m] += _metric(r, m)
        gid, name = label(r)
        g = groups.setdefault(gid, {"id": gid, "name": name, "values": [0] * n, "total": 0})
        if split == "provider":
            g["cloud"] = targets[r.target or "local"].cloud
        v = _metric(r, metric)
        g["values"][i] += v
        g["total"] += v
        total[i] += v

    used = sorted((g for g in groups.values() if g["total"] > 0), key=lambda g: (-g["total"], g["name"]))
    lines = used[:max(1, top)]
    rest = used[len(lines):]
    if rest:
        other = {"id": "other", "name": f"Other ({len(rest)})", "values": [0] * n, "total": 0, "other": True}
        for g in rest:
            other["values"] = [a + b for a, b in zip(other["values"], g["values"])]
            other["total"] += g["total"]
        lines.append(other)
    return {"step": step, "split": split, "metric": metric, "from": first.isoformat(), "to": end.isoformat(),
            "periods": [{"start": s.isoformat(), "end": e.isoformat(), "partial": e == end} for s, e in spans],
            "series": lines, "total": total, "totals": totals, "omitted": len(groups) - len(used)}


def labeler(db: DbSession, rows, group_by: str) -> tuple[Callable[[UsageDaily], tuple[str, str]], dict[str, TargetInfo]]:
    """(id, name) of a row's group (GROUPS, or "none": one group for everything), and what each row's
    target is."""
    keys = {k.id: k for k in db.scalars(select(ApiKey).where(ApiKey.id.in_({r.key_id for r in rows if r.key_id}))).all()}
    targets = target_info(db, {r.target or "local" for r in rows})
    teams = {t.id: t for t in db.scalars(select(Team).where(Team.id.in_({r.team_id for r in rows if r.team_id}))).all()} \
        if group_by in ("team", "user") else {}

    def label(r: UsageDaily) -> tuple[str, str]:
        if group_by == "none":
            return "total", "Total"
        if group_by == "day":
            return r.day, r.day
        if group_by == "key":
            if not r.key_id:
                return "console", "Console playground"
            k = keys.get(r.key_id)
            return str(r.key_id), f"{k.name} ({k.prefix}…)" if k else f"deleted key #{r.key_id}"
        if group_by == "user":
            if not r.user_id and r.team_id:   # 1.6.1: a team key's requests are no person's
                return f"team:{r.team_id}", f"team key ({teams[r.team_id].title})" if r.team_id in teams \
                    else f"team key (deleted team #{r.team_id})"
            return str(r.user_id), r.username or f"user #{r.user_id}"
        if group_by == "team":   # 1.6.1 (#190): the team of the key; personal keys and the Playground: none
            if not r.team_id:
                return "none", "No team"
            t = teams.get(r.team_id)
            return str(r.team_id), t.title if t else f"deleted team #{r.team_id}"
        if group_by == "source":
            return r.source, {"api": "API keys", "batch": "Batches"}.get(r.source, "Console playground")
        if group_by == "target":
            t = r.target or "local"
            return t, targets[t].name
        if group_by == "provider":
            t = targets[r.target or "local"]
            return t.provider_id, t.provider
        return r.model, r.model

    return label, targets


def _empty(gid: str, name: str) -> dict:
    return {"id": gid, "name": name, "requests": 0, "errors": 0, "limited": 0, "prompt_tokens": 0,
            "completion_tokens": 0, "cached_tokens": 0, "reasoning_tokens": 0, "spilled": 0, "cost_micros": 0,
            "unpriced": 0, "cost_reported": 0, "cost_estimated": 0, **{name: 0 for name in UNITS}, "latency_ms_sum": 0,
            "buckets": [0] * (len(BUCKETS_MS) + 1)}


def _add(g: dict, r: UsageDaily) -> None:
    g["requests"] += r.requests
    g["errors"] += r.errors
    g["limited"] += r.limited
    g["prompt_tokens"] += r.prompt_tokens
    g["completion_tokens"] += r.completion_tokens
    for name in ("cached_tokens", "reasoning_tokens", "spilled", "cost_micros", "unpriced", "cost_reported",
                 "cost_estimated") + UNITS:
        g[name] += getattr(r, name) or 0
    g["latency_ms_sum"] += r.latency_ms_sum
    b = list(r.latency_buckets or [])
    b += [0] * (len(g["buckets"]) - len(b))
    g["buckets"] = [x + y for x, y in zip(g["buckets"], b)]


def _finish(g: dict) -> dict:
    buckets = g.pop("buckets")
    total_ms = g.pop("latency_ms_sum")
    g["tokens"] = g["prompt_tokens"] + g["completion_tokens"]
    g["latency_avg_ms"] = round(total_ms / g["requests"], 1) if g["requests"] else None
    g["latency_p50_ms"] = percentile(buckets, 0.50)
    g["latency_p95_ms"] = percentile(buckets, 0.95)
    return g


def target_info(db: DbSession, targets: set) -> dict[str, TargetInfo]:
    """"local" -> Local replicas; "pm:<id>" -> "<provider>/<model>", its provider and whether that is
    outside your network (a provider model deleted since: "deleted provider model #id", counted as
    cloud)."""
    ids = {int(t[3:]) for t in targets if isinstance(t, str) and t.startswith("pm:") and t[3:].isdigit()}
    rows = db.execute(select(ProviderModel.id, ProviderModel.upstream_model, Provider.id, Provider.name,
                             Provider.external)
                      .join(Provider, Provider.id == ProviderModel.provider_id).where(ProviderModel.id.in_(ids))).all() \
        if ids else []
    out = {t: TargetInfo(f"unknown target {t}", "deleted", "Deleted providers", True) for t in targets}
    out["local"] = TargetInfo("Local replicas", "local", "Local replicas", False)
    out.update({f"pm:{i}": TargetInfo(f"{p}/{m}", f"p:{pid}", p, bool(ext)) for i, m, pid, p, ext in rows})
    out.update({f"pm:{i}": TargetInfo(f"deleted provider model #{i}", "deleted", "Deleted providers", True)
                for i in ids if f"pm:{i}" not in {f"pm:{r[0]}" for r in rows}})
    return out

