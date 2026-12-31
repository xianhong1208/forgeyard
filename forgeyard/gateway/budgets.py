"""Budgets (1.2): what cloud requests may cost per UTC calendar month, per API key, person and
provider, in micro-USD; and per team (1.6.1, #190: a team key's requests count to its team's budget, not to a person's).

- A budget applies to requests that go to a provider outside your network. Local replicas and
  providers inside your network cost nothing and are never limited by a budget.
- **Reserved before sending.** Before a request is sent to a cloud provider, its estimated cost (the
  prompt's size, about 3 bytes a token on the high side, plus `max_tokens` or
  BUDGET_DEFAULT_MAX_TOKENS, at the provider model's prices) is reserved against every budget that
  applies: the key's, its person's and the provider's. If any of them cannot cover it (spent +
  reserved + this request > budget), the request is not sent to that provider: another target, or a
  local tier, may still serve it. When nothing else can, it gets 402 `budget_exhausted`.
- **Settled at the end** with the request's real cost (forgeyard/gateway/pricing.py); a request that
  failed or was refused releases its reservation. A request whose real cost is unknown (it was
  answered but reported no tokens) counts at its reservation. That amount is in no usage row, so the
  ledger keeps this month's total of it in one `server_settings` row (ESTIMATED_SETTING), written with
  the alerts every few seconds and on shutdown, and read back with the month (1.4.5, #172; before, it
  was lost when the server restarted).
- **A model without a price** cannot be reserved: under any budget it is blocked (402
  `budget_unpriced`) until an admin sets its prices. Without a budget it is used as before.
- **Alerts** at 80% and 100% of a budget's spend: one audit event per scope, month and threshold
  (the table `budget_alerts` makes it once, also across restarts), checked when a request is settled
  or reserved (so a budget lowered below the month's spend alerts on its next request). A request
  refused by a budget whose spend and reservations are already past 80% counts as reaching 100%.
  A key revoked before its alert is written gets none (1.4): revoked keys leave the budget alerts.

The ledger lives in this one server process, under a lock, so concurrent requests cannot reserve
the same money twice. It is seeded once per month from `usage_daily.cost_micros` (after writing what
the usage recorder still holds), and settling a request and counting its usage happen under the
same lock, so a request is counted exactly once whether it finished before or after the seeding.

**Several servers on one database** (1.8.0, #196, enterprise): an extension's `budget_store` hook may answer a store
(the `BudgetStore` protocol below) that keeps the month's spend and the reservations in flight where every server
sees them; the ledger then asks it instead of its own dicts (`shared()`). A reservation is checked and taken in the
store at once (so two servers cannot reserve the same money); settling and releasing may be written a moment later
(the reservation counts until then, which only refuses sooner, never later). Alerts work as above, from the spend the
store answers. Without such a hook nothing here changes.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional, Protocol

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from forgeyard import audit, extensions
from forgeyard.db import ApiKey, BudgetAlert, ProviderModel, ServerSetting, UsageDaily, new_session, utcnow
from forgeyard.gateway import pricing
from forgeyard.gateway.errors import GatewayError
from forgeyard.gateway.quirks import Usage

log = logging.getLogger("forgeyard.gateway")

SCOPES = ("key", "person", "provider", "team")
THRESHOLDS = (80, 100)
PICOS = pricing.PICOS_PER_MICRO           # pico-USD per micro-USD
BYTES_PER_TOKEN = 3
HEADER = "X-Forgeyard-Budget-Exhausted"
STATUS = 402                              # Payment Required: not retried by OpenAI's SDKs, unlike 429
# server_settings row: {"month": "YYYY-MM", "picos": {"key:12": n, "person:3": n, "provider:2": n}}, the spend
# this month counted at a reservation because the provider reported no tokens (1.4.5, #172).
ESTIMATED_SETTING = "budget_estimated_spend"


# ------------------------------------------------------------------ months
def month_of(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m")


def next_month(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return f"{y + (m == 12):04d}-{m % 12 + 1:02d}"


def resets_at(month: str) -> datetime:
    """When a month's budgets start again: the first of the next month, 00:00 UTC."""
    return datetime.fromisoformat(next_month(month) + "-01T00:00:00+00:00")


def usd(micros: Optional[int]) -> str:
    if micros is None:
        return "unknown"
    if micros >= 10_000 or micros == 0:
        return f"${micros / 1_000_000:,.2f}"
    return f"${micros / 1_000_000:.6f}".rstrip("0")


# ------------------------------------------------------------------ what applies
@dataclass(frozen=True)
class Limit:
    scope: str                # key | person | provider | team (1.6.1)
    id: int
    micros: int               # the budget
    name: str                 # for messages, alerts and the header

    @property
    def slot(self) -> tuple[str, int]:
        return self.scope, self.id

    @property
    def token(self) -> str:
        """What X-Forgeyard-Budget-Exhausted says: key, person, team or provider:<name>."""
        return f"provider:{self.name}" if self.scope == "provider" else self.scope

    def what(self) -> str:
        return {"key": f"this API key ({self.name})", "person": f"the person {self.name}",
                "provider": f"the provider {self.name}", "team": f"the team {self.name}"}[self.scope]


def limits_for(caller: Any, provider_id: int, provider: str, provider_budget: Optional[int]) -> list[Limit]:
    """The budgets a request from `caller` to a cloud provider is reserved against."""
    out = []
    if getattr(caller, "source", "") == "api" and caller.key_id and caller.budget_micros is not None:
        out.append(Limit("key", caller.key_id, int(caller.budget_micros), caller.key_name or f"key #{caller.key_id}"))
    if caller.user_id and caller.user_budget_micros is not None:
        out.append(Limit("person", caller.user_id, int(caller.user_budget_micros), caller.username))
    # 1.6.1 (#190): a team key's team.
    if getattr(caller, "team_id", 0) and caller.team_budget_micros is not None:
        out.append(Limit("team", caller.team_id, int(caller.team_budget_micros), caller.team_name or f"team #{caller.team_id}"))
    if provider_budget is not None:
        out.append(Limit("provider", provider_id, int(provider_budget), provider))
    return out


def prompt_tokens(obj: Optional[dict]) -> int:
    """A prompt's size in tokens, on the high side: its messages (or prompt or input), tools and (1.6.7) the system
    prompt of a Messages request or the instructions of a Responses request."""
    obj = obj or {}
    parts = [obj.get(k) for k in ("messages", "prompt", "input", "tools", "functions", "system", "instructions")
             if obj.get(k) is not None]
    size = sum(len(json.dumps(p, ensure_ascii=False).encode("utf-8")) for p in parts)
    return max(1, -(-size // BYTES_PER_TOKEN))


def estimate(obj: Optional[dict], max_tokens: Optional[int], endpoint: str, prices: pricing.Prices,
             default_max_tokens: int) -> Optional[int]:
    """The most a request may cost, in pico-USD; None when the model has no price for it."""
    completion = 0
    if endpoint != "embeddings":
        n = (obj or {}).get("n")
        n = n if isinstance(n, int) and not isinstance(n, bool) and 1 < n <= 128 else 1
        completion = (max_tokens or default_max_tokens) * n
    cost = pricing.cost_of(Usage(prompt=prompt_tokens(obj), completion=completion), prices, cloud=True, served=True)
    return cost.picos


# ------------------------------------------------------------------ outcomes
@dataclass
class Hold:
    """Money reserved for one request against some budgets."""

    picos: int
    limits: list[Limit]
    done: bool = False
    shared: bool = False      # 1.8.0 (#196): reserved in the budget store


@dataclass
class Blocked:
    limit: Limit
    month: str
    spent_picos: int
    held_picos: int
    need_picos: Optional[int]         # None: the model has no price
    model: str = ""

    @property
    def unpriced(self) -> bool:
        return self.need_picos is None

    def error(self) -> GatewayError:
        lim = self.limit
        spent, held = pricing.micros_of(self.spent_picos), pricing.micros_of(self.held_picos)
        reset = resets_at(self.month)
        when = reset.strftime("%Y-%m-%d 00:00 UTC")
        if self.unpriced:
            code = "budget_unpriced"
            message = (f"{self.model or 'This model'} has no price, so its cost cannot be reserved against the monthly "
                       f"cloud budget of {lim.what()}. An admin needs to set its prices (Providers). Models served "
                       "locally still work.")
        else:
            code = "budget_exhausted"
            need = pricing.micros_of(self.need_picos or 0)
            message = (f"The monthly cloud budget of {lim.what()} is used up: {usd(spent)} spent"
                       f"{f' and {usd(held)} reserved' if held else ''} of {usd(lim.micros)}, and this request may "
                       f"cost up to {usd(need)}. It resets on {when}. Models served locally still work.")
        extra = {"budget": {"scope": lim.scope, "name": lim.name, "budget_micros": lim.micros, "spent_micros": spent,
                            "reserved_micros": held,
                            "request_micros": None if self.unpriced else pricing.micros_of(self.need_picos or 0),
                            "month": self.month, "resets_at": reset.isoformat().replace("+00:00", "Z")}}
        return GatewayError(STATUS, code, message, headers={HEADER: lim.token}, extra=extra)


# ------------------------------------------------------------------ several servers (1.8.0, #196)
Slot = tuple[str, int]


class BudgetStore(Protocol):
    """Where the month's spend and the reservations in flight live when several servers share the database (an
    extension's `budget_store` hook). Amounts are pico-USD; a slot is (scope, id); `month` is "YYYY-MM" (UTC)."""

    def reserve(self, month: str, asks: list[tuple[str, int, int]],
                picos: Optional[int]) -> tuple[Optional[int], list[tuple[int, int]]]:
        """`asks`: (scope, id, budget) per budget, in order. Reserve `picos` against every one, in one step, when
        spent + reserved + picos fits each budget. Returns (the index of the first that cannot cover it, None when it
        was reserved; [(spent, reserved)] per ask as read, before this reservation). `picos` None (no price):
        reserves nothing and answers index 0."""

    def release(self, slots: list[Slot], picos: int) -> None:
        """A reservation is free again (may be written a moment later)."""

    def settle(self, month: str, held: list[Slot], held_picos: int, spent: list[Slot], picos: int,
               done: Callable[[dict], None]) -> None:
        """Free `held_picos` on the slots `held`, add `picos` to the month's spend of the slots `spent`, in one step
        (may be written a moment later), then call `done({slot: spent this month})`."""

    def spend(self, month: str) -> tuple[dict, dict]:
        """({slot: spent this month}, {slot: reserved now})."""

    def flush(self) -> None:
        """Write what is waiting to be written (the server's shutdown, before the usage)."""


def seed_spend(db: DbSession, month: str) -> dict[Slot, int]:
    """This month's spend per slot as the database holds it: the usage rows plus what was counted at a reservation
    (ESTIMATED_SETTING). Where a budget store starts a month from."""
    spent = Ledger._read(db, month)
    for slot, picos in Ledger._read_estimated(db, month).items():
        spent[slot] = spent.get(slot, 0) + picos
    return spent


# ------------------------------------------------------------------ the ledger
@dataclass
class _Alert:
    limit: Limit
    month: str
    threshold: int
    spent_micros: int
    refused: bool = False


@dataclass
class Spend:
    month: str
    spent: dict = field(default_factory=dict)      # (scope, id) -> micro-USD
    held: dict = field(default_factory=dict)


class Ledger:
    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        self._lock = threading.Lock()
        self._month: Optional[str] = None
        self._spent: dict[tuple[str, int], int] = {}     # pico-USD settled this month
        self._held: dict[tuple[str, int], int] = {}      # pico-USD reserved by requests in flight
        self._alerted: set[tuple[str, int, str, int]] = set()
        self._pending: list[_Alert] = []
        # Of _spent, what was counted at a reservation (no usage row has it), and whether that changed since it
        # was last written to ESTIMATED_SETTING.
        self._estimated: dict[tuple[str, int], int] = {}
        self._estimated_month: Optional[str] = None
        self._estimated_dirty = False

    def reset(self) -> None:
        with self._lock:
            self._month = None
            self._spent.clear()
            self._held.clear()
            self._estimated.clear()
            self._estimated_month = None
            self._estimated_dirty = False
            self._alerted.clear()
            self._pending.clear()

    # -------------------------------------------------------------- seeding
    def ensure(self) -> None:
        """Read this month's spend if it was not read yet (a thread may block on the database). Nothing to read with
        a budget store: it reads the month itself."""
        if shared() is not None:
            return
        with self._lock:
            self._ensure()

    def _ensure(self) -> None:
        month = month_of(self.clock())
        if self._month == month:
            return
        from forgeyard.gateway.usage import recorder

        recorder.flush()          # what was counted before now is in the database, and only there
        db = new_session()
        try:
            spent = self._read(db, month)
            estimated = self._read_estimated(db, month)
            alerted = {(a.scope, a.scope_id, a.month, a.threshold) for a in
                       db.scalars(select(BudgetAlert).where(BudgetAlert.month == month)).all()}
        finally:
            db.close()
        for slot, picos in estimated.items():
            spent[slot] = spent.get(slot, 0) + picos
        self._spent = spent
        self._estimated = estimated
        self._estimated_month = month
        self._alerted = alerted
        self._month = month

    @staticmethod
    def _read_estimated(db: DbSession, month: str) -> dict[tuple[str, int], int]:
        row = db.get(ServerSetting, ESTIMATED_SETTING)
        value = row.value if row is not None and isinstance(row.value, dict) else {}
        if value.get("month") != month or not isinstance(value.get("picos"), dict):
            return {}
        out = {}
        for name, picos in value["picos"].items():
            scope, _, ident = str(name).partition(":")
            if scope in SCOPES and ident.isdigit() and type(picos) is int and picos > 0:
                out[(scope, int(ident))] = picos
        return out

    @staticmethod
    def _read(db: DbSession, month: str) -> dict[tuple[str, int], int]:
        rows = db.execute(select(UsageDaily.source, UsageDaily.key_id, UsageDaily.user_id, UsageDaily.team_id,
                                 UsageDaily.target, func.sum(UsageDaily.cost_micros))
                          .where(UsageDaily.day >= f"{month}-01", UsageDaily.day < f"{next_month(month)}-01",
                                 UsageDaily.cost_micros > 0)
                          .group_by(UsageDaily.source, UsageDaily.key_id, UsageDaily.user_id, UsageDaily.team_id,
                                    UsageDaily.target)).all()
        pm_ids = {int(t[3:]) for *_, t, _ in rows if t and t.startswith("pm:") and t[3:].isdigit()}
        provider_of = dict(db.execute(select(ProviderModel.id, ProviderModel.provider_id)
                                      .where(ProviderModel.id.in_(pm_ids))).all()) if pm_ids else {}
        out: dict[tuple[str, int], int] = {}
        for source, key_id, user_id, team_id, target, micros in rows:
            picos = int(micros or 0) * PICOS
            slots = []
            if source == "api" and key_id:
                slots.append(("key", int(key_id)))
            if user_id:
                slots.append(("person", int(user_id)))
            if team_id:
                slots.append(("team", int(team_id)))
            pid = provider_of.get(int(target[3:])) if target and target.startswith("pm:") and target[3:].isdigit() else None
            if pid is not None:
                slots.append(("provider", int(pid)))
            for s in slots:
                out[s] = out.get(s, 0) + picos
        return out

    # -------------------------------------------------------------- requests
    def reserve(self, limits: list[Limit], picos: Optional[int], model: str = ""):
        """A Hold, or Blocked by the first budget that cannot cover it."""
        store = shared()
        if store is not None:
            return self._reserve_shared(store, limits, picos, model)
        with self._lock:
            self._ensure()
            for lim in limits:
                self._check(lim)      # a budget lowered below this month's spend alerts on the next request
                spent, held = self._spent.get(lim.slot, 0), self._held.get(lim.slot, 0)
                if picos is None or spent + held + picos > lim.micros * PICOS:
                    if spent + held >= lim.micros * PICOS * 80 // 100:
                        self._check(lim, refused=True)
                    return Blocked(lim, self._month or "", spent, held, picos, model)
            for lim in limits:
                self._held[lim.slot] = self._held.get(lim.slot, 0) + picos
            return Hold(picos, list(limits))

    def _reserve_shared(self, store: BudgetStore, limits: list[Limit], picos: Optional[int], model: str):
        """reserve() through the budget store (several servers): the same checks and alerts, on the numbers it read."""
        month = month_of(self.clock())
        blocked, seen = store.reserve(month, [(lim.scope, lim.id, lim.micros * PICOS) for lim in limits], picos)
        with self._lock:
            for i, lim in enumerate(limits):
                spent, held = seen[i]
                self._check(lim, spent=spent, month=month)
                if i == blocked:
                    if spent + held >= lim.micros * PICOS * 80 // 100:
                        self._check(lim, refused=True, spent=spent, month=month)
                    return Blocked(lim, month, spent, held, picos, model)
        return Hold(picos or 0, list(limits), shared=True)

    def _free(self, hold: Optional[Hold]) -> None:
        if hold is None or hold.done:
            return
        hold.done = True
        for lim in hold.limits:
            left = self._held.get(lim.slot, 0) - hold.picos
            if left > 0:
                self._held[lim.slot] = left
            else:
                self._held.pop(lim.slot, None)

    def release(self, hold: Optional[Hold]) -> None:
        """The request was not sent, failed or was refused: its reservation is free again."""
        if hold is None:
            return
        if hold.shared:
            if not hold.done:
                hold.done = True
                shared().release([lim.slot for lim in hold.limits], hold.picos)
            return
        with self._lock:
            self._free(hold)

    def settle(self, hold: Optional[Hold], *, key_id: int, user_id: int, provider_id: Optional[int],
               picos: int, then: Optional[Callable[[], None]] = None, estimated: bool = False,
               team_id: int = 0) -> None:
        """A finished cloud request: free its reservation, add what it cost, and (under the same lock)
        count its usage with `then`, so seeding sees it exactly once. `estimated`: its cost is unknown and
        `picos` is its reservation, which no usage row holds; it is kept for ESTIMATED_SETTING."""
        store = shared()
        if store is not None:
            self._settle_shared(store, hold, key_id=key_id, user_id=user_id, provider_id=provider_id, picos=picos,
                                estimated=estimated, team_id=team_id)
            if then is not None:
                then()
            return
        with self._lock:
            self._free(hold)
            if picos > 0 and estimated and self._month is None:
                self._ensure()    # no usage row will have it: the reading cannot be left to find it
            # Not read yet: the reading will find this request in the usage counted below. (After the
            # turn of a month, the next reading starts the new month from the usage rows.)
            if picos > 0 and self._month is not None:
                for slot in (("key", key_id), ("person", user_id), ("provider", provider_id), ("team", team_id)):
                    if slot[1]:
                        self._spent[slot] = self._spent.get(slot, 0) + picos
                        if estimated:
                            self._estimated[slot] = self._estimated.get(slot, 0) + picos
                            self._estimated_dirty = True
                for lim in hold.limits if hold else []:
                    self._check(lim)
            if then is not None:
                then()

    def _settle_shared(self, store: BudgetStore, hold: Optional[Hold], *, key_id: int, user_id: int,
                       provider_id: Optional[int], picos: int, estimated: bool, team_id: int) -> None:
        """settle() through the budget store: the reservation freed and the cost added there (written a moment later),
        the alerts checked on the spend it answers. The usage is counted at once by the caller: the store's month
        reading only adds what no row of it holds yet, so a request counted in both is counted at most once more,
        never less (a budget refuses sooner, not later)."""
        month = month_of(self.clock())
        held: list[Slot] = []
        held_picos = 0
        if hold is not None and hold.shared and not hold.done:
            hold.done = True
            held, held_picos = [lim.slot for lim in hold.limits], hold.picos
        slots: list[Slot] = []
        if picos > 0:
            slots = [s for s in (("key", key_id), ("person", user_id), ("provider", provider_id), ("team", team_id))
                     if s[1]]
            if estimated:
                with self._lock:
                    if self._estimated_month != month:
                        self._estimated, self._estimated_month = {}, month
                    for slot in slots:
                        self._estimated[slot] = self._estimated.get(slot, 0) + picos
                    self._estimated_dirty = True
        limits = list(hold.limits) if hold is not None else []

        def done(spent: dict) -> None:
            with self._lock:
                for lim in limits:
                    self._check(lim, spent=spent.get(lim.slot, 0), month=month)

        if held or slots:
            store.settle(month, held, held_picos, slots, max(0, picos), done)

    def _check(self, lim: Limit, refused: bool = False, spent: Optional[int] = None,
               month: Optional[str] = None) -> None:
        """Note the alerts `lim` reached (the lock is held). `spent`, `month`: the budget store's (1.8.0), else this
        ledger's."""
        spent = self._spent.get(lim.slot, 0) if spent is None else spent
        month = (self._month or "") if month is None else month
        budget = lim.micros * PICOS
        for t in THRESHOLDS:
            reached = (spent > 0 and spent * 100 >= budget * t) or (refused and t == 100)
            mark = (lim.scope, lim.id, month, t)
            if reached and mark not in self._alerted:
                self._alerted.add(mark)
                self._pending.append(_Alert(lim, month, t, pricing.micros_of(spent), refused and spent < budget))

    # -------------------------------------------------------------- reading
    def snapshot(self) -> Spend:
        """This month's spend and reservations per (scope, id), in micro-USD."""
        store = shared()
        if store is not None:
            month = month_of(self.clock())
            spent, held = store.spend(month)
            return Spend(month, {k: pricing.micros_of(v) for k, v in spent.items()},
                         {k: pricing.micros_of(v) for k, v in held.items() if v > 0})
        with self._lock:
            self._ensure()
            return Spend(self._month or "", {k: pricing.micros_of(v) for k, v in self._spent.items()},
                         {k: pricing.micros_of(v) for k, v in self._held.items()})

    # -------------------------------------------------------------- spend counted at a reservation
    def write_estimated(self, db: Optional[DbSession] = None) -> bool:
        """Write this month's spend counted at a reservation to ESTIMATED_SETTING, when it changed. Returns
        whether it wrote."""
        with self._lock:
            if not self._estimated_dirty or self._estimated_month is None:
                return False
            month, picos = self._estimated_month, dict(self._estimated)
            self._estimated_dirty = False
        own = db is None
        db = db or new_session()
        try:
            value = {"month": month, "picos": {f"{scope}:{ident}": n for (scope, ident), n in sorted(picos.items())}}
            row = db.get(ServerSetting, ESTIMATED_SETTING)
            if row is None:
                db.add(ServerSetting(key=ESTIMATED_SETTING, value=value, updated_by="forgeyard", updated_at=utcnow()))
            else:
                row.value, row.updated_by, row.updated_at = value, "forgeyard", utcnow()
            db.commit()
        except Exception:
            db.rollback()
            with self._lock:
                self._estimated_dirty = True     # try again next time
            raise
        finally:
            if own:
                db.close()
        return True

    # -------------------------------------------------------------- alerts
    def write_alerts(self, db: Optional[DbSession] = None) -> int:
        """Write the alerts that were reached to the audit log, once each. Returns how many."""
        with self._lock:
            pending, self._pending = self._pending, []
        if not pending:
            return 0
        own = db is None
        db = db or new_session()
        written = 0
        try:
            for a in pending:
                if a.limit.scope == "key" and _revoked(db, a.limit.id):
                    continue          # 1.4: a key revoked since the request alerts no more
                try:
                    with db.begin_nested():
                        db.add(BudgetAlert(scope=a.limit.scope, scope_id=a.limit.id, month=a.month, threshold=a.threshold,
                                           spent_micros=a.spent_micros, budget_micros=a.limit.micros))
                        db.flush()
                        audit.record(db, "budget.exhausted" if a.threshold >= 100 else "budget.warning",
                                     actor_name="forgeyard", target=f"{a.limit.scope} {a.limit.name}"[:128],
                                     scope=a.limit.scope, scope_id=a.limit.id, name=a.limit.name, month=a.month,
                                     threshold=a.threshold, spent_micros=a.spent_micros, budget_micros=a.limit.micros,
                                     refused_request=a.refused or None)
                        db.flush()
                    written += 1
                except IntegrityError:
                    pass              # written before (another start of the server): once only
            db.commit()
        except Exception:
            db.rollback()
            with self._lock:
                self._pending[:0] = pending     # try again next time
            raise
        finally:
            if own:
                db.close()
        return written

    async def run_forever(self, interval: float) -> None:
        import asyncio

        while True:
            await asyncio.sleep(interval)
            try:
                await asyncio.to_thread(self.write_estimated)
            except Exception:
                log.exception("Writing the spend counted at reservations failed; trying again")
            try:
                await asyncio.to_thread(self.write_alerts)
            except Exception:
                log.exception("Writing budget alerts failed; trying again")


def shared() -> Optional[BudgetStore]:
    """1.8.0 (#196): the budget store several servers share (an extension's budget_store hook), or None."""
    return extensions.registry.shared_budgets()


def flush_shared() -> None:
    """Write what the budget store still holds to write (the server's shutdown, before the usage)."""
    store = shared()
    if store is not None:
        store.flush()


def _revoked(db: DbSession, key_id: int) -> bool:
    return db.scalar(select(ApiKey.revoked_at).where(ApiKey.id == key_id)) is not None


ledger = Ledger()
