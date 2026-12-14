"""The event kinds alerts are made of (1.6.4, #191), their defaults, and what an admin changed.

Defaults (decided on #191, 2026-11-30): on for what needs a person soon and is rare in a healthy setup; off for what
the console already shows and would fire after every release (outdated agents), for slow wakes and for Setup health
warnings. Nothing is sent while no channel exists.

Each kind has:

- `wait`: how long its condition holds before the alert fires (machine offline 2 minutes, temperature 5 minutes);
- `clear_wait`: how long the condition must be gone before it resolves (temperature 5 minutes, error rates 10);
- `repeat`: how often a firing *error* is sent again (24 hours); warnings and info are never repeated;
- `resolve`: whether a resolved message is sent (budgets resolve at the month's end, silently);
- `threshold`: the one number an admin may change, where the kind has one (`Threshold`);
- `findings`: the Setup health findings it is made of, for the kinds that come from there.

What an admin changes (on or off, the threshold) is one `server_settings` row, `notify.kinds`: {kind: {"on": bool,
"threshold": number}}, merged over these defaults, so a kind added in a later release needs no migration. Which
channels take a kind is on the channel (`notify_channels.kinds`; NULL: every kind that is on).

An extension adds kinds for its own findings through `notify_defaults` (forgeyard/extensions.py): its finding ids
become kinds with the defaults it gives, and message templates in both languages.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Optional

from sqlalchemy.orm import Session as DbSession

from forgeyard.db import ServerSetting, utcnow

SETTING = "notify.kinds"
SEVERITIES = ("error", "warning", "info")
MINUTE = 60.0
HOUR = 3600.0
DAY = 24 * HOUR

GROUPS = ("machines", "deployments", "budgets", "gateway", "setup", "notifications", "extensions")


@dataclass(frozen=True)
class Threshold:
    default: float
    low: float
    high: float
    unit: str             # minutes | celsius | restarts | percent


@dataclass(frozen=True)
class Kind:
    name: str
    group: str
    severity: str         # the default; some kinds decide per alert (machine.offline: error with replicas there)
    on: bool
    wait: float = 0.0
    clear_wait: float = 0.0
    repeat: Optional[float] = DAY
    resolve: bool = True
    threshold: Optional[Threshold] = None
    findings: tuple[str, ...] = ()
    extension: bool = False
    # An extension's kind: its templates, {"en": {"fire", "resolve", "text"}, "zh-TW": {…}}, and its name and one-line
    # description per language, {"en": str, "zh-TW": str} (empty: the console and the messages name it by its id).
    templates: dict = field(default_factory=dict, compare=False)
    label: dict = field(default_factory=dict, compare=False)
    description: dict = field(default_factory=dict, compare=False)

    def out(self, settings: "Settings") -> dict:
        s = settings.of(self.name)
        return {"kind": self.name, "group": self.group, "severity": self.severity, "on": s.on,
                "default_on": self.on, "threshold": s.threshold,
                "threshold_default": self.threshold.default if self.threshold else None,
                "threshold_range": [self.threshold.low, self.threshold.high] if self.threshold else None,
                "unit": self.threshold.unit if self.threshold else None, "wait_seconds": self.wait,
                "repeat_hours": self.repeat / HOUR if self.repeat else None, "resolve": self.resolve,
                "extension": self.extension, "label": dict(self.label) or None,
                "description": dict(self.description) or None}


BUILT_IN: tuple[Kind, ...] = (
    Kind("machine.offline", "machines", "error", True, wait=2 * MINUTE,
         threshold=Threshold(2, 1, 1440, "minutes")),
    Kind("machine.gpu_lost", "machines", "error", True, findings=("machine-gpu-access-lost",)),
    Kind("machine.gpus_changed", "machines", "warning", True,
         findings=("machine-gpu-removed", "machine-gpu-added", "machine-gpu-not-allowed")),
    Kind("machine.agent_outdated", "machines", "info", False, findings=("agent-outdated",)),
    Kind("gpu.temperature", "machines", "warning", True, wait=5 * MINUTE, clear_wait=5 * MINUTE,
         threshold=Threshold(90, 60, 120, "celsius")),
    # 1.6.9 (#191): uncorrectable ECC errors or a row remap pending or failed; Xid errors NVIDIA says need action
    # (forgeyard/notify/xid.py), resolved an hour after the last one.
    Kind("gpu.ecc", "machines", "error", True),
    Kind("gpu.xid", "machines", "error", True),
    Kind("deployment.failing", "deployments", "error", True, clear_wait=5 * MINUTE,
         threshold=Threshold(3, 1, 100, "restarts")),
    Kind("deployment.cannot_place", "deployments", "warning", True, findings=("deployment-waiting",)),
    Kind("deployment.slow_wake", "deployments", "info", False, resolve=False),
    Kind("cache.full", "machines", "warning", True, findings=("model-cache-full",)),
    Kind("budget.80", "budgets", "warning", True, repeat=None, resolve=False),
    Kind("budget.100", "budgets", "error", True, repeat=None, resolve=False),
    Kind("provider.errors", "gateway", "warning", True, clear_wait=10 * MINUTE,
         threshold=Threshold(20, 1, 100, "percent")),
    Kind("gateway.error_rate", "gateway", "warning", True, clear_wait=10 * MINUTE,
         threshold=Threshold(10, 1, 100, "percent")),
    Kind("setup.error", "setup", "error", True),
    Kind("setup.warning", "setup", "warning", False),
    Kind("notify.channel_failing", "notifications", "warning", True),
    # 1.6.6 (#192): a batch ended at its completion window with lines that never ran. Off by default: clients poll.
    Kind("batch.expired", "gateway", "warning", False, repeat=None, resolve=False),
)

# Findings that a kind above already covers: never also sent as setup.error / setup.warning. A machine offline with
# replicas is machine.offline's; a failing channel is notify.channel_failing's, which the evaluator works out itself.
COVERED = frozenset({f for k in BUILT_IN for f in k.findings}
                    | {"machine-offline-with-replicas", "notify-channel-failing"})


def catalog() -> dict[str, Kind]:
    """The built-in kinds, then an extension's (a name an extension repeats is ignored: built-in kinds stay)."""
    from forgeyard import extensions

    out = {k.name: k for k in BUILT_IN}
    for name, spec in extensions.registry.notify_kinds().items():
        if name in out:
            continue
        try:
            out[name] = extension_kind(name, spec)
        except (TypeError, ValueError):
            continue
    return out


def extension_kind(name: str, spec: dict) -> Kind:
    """An extension's kind from what it registered with notify_defaults: {"on", "severity", "repeat_hours",
    "resolve", "templates", "label", "description"}; `name` is its finding id. `repeat_hours` of a warning or info
    kind never reaches here (Registry.notify_defaults drops it: only errors repeat)."""
    severity = spec.get("severity", "warning")
    if severity not in SEVERITIES:
        raise ValueError(severity)
    repeat = spec.get("repeat_hours", 24 if severity == "error" else None)
    return Kind(name, "extensions", severity, bool(spec.get("on", True)),
                repeat=float(repeat) * HOUR if repeat else None, resolve=bool(spec.get("resolve", True)),
                findings=(name,), extension=True, templates=dict(spec.get("templates") or {}),
                label=per_language(spec.get("label")), description=per_language(spec.get("description")))


def per_language(value: Any) -> dict[str, str]:
    """{"en": …, "zh-TW": …} as an extension gave it: the languages messages are sent in, non-empty strings only
    (anything else is left out, so a kind with none is named by its id)."""
    from forgeyard.notify.templates import LANGUAGES

    if not isinstance(value, dict):
        return {}
    return {lang: value[lang].strip() for lang in LANGUAGES if isinstance(value.get(lang), str) and value[lang].strip()}


def finding_kinds(kinds: dict[str, Kind]) -> dict[str, str]:
    """finding id -> the kind made of it."""
    return {f: k.name for k in kinds.values() for f in k.findings}


@dataclass(frozen=True)
class KindSetting:
    on: bool
    threshold: Optional[float]


class Settings:
    """The kinds as this server has them: the defaults with what admins changed."""

    def __init__(self, kinds: dict[str, Kind], stored: dict):
        self.kinds = kinds
        self.stored = stored if isinstance(stored, dict) else {}

    def of(self, name: str) -> KindSetting:
        k = self.kinds[name]
        s = self.stored.get(name) if isinstance(self.stored.get(name), dict) else {}
        on = s.get("on") if isinstance(s.get("on"), bool) else k.on
        threshold = None
        if k.threshold is not None:
            v = s.get("threshold")
            threshold = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) \
                and k.threshold.low <= v <= k.threshold.high else k.threshold.default
        return KindSetting(on, threshold)

    def on(self, name: str) -> bool:
        return name in self.kinds and self.of(name).on

    def threshold(self, name: str) -> float:
        return self.of(name).threshold  # type: ignore[return-value]

    def kind(self, name: str) -> Kind:
        k = self.kinds[name]
        if name == "machine.offline":   # the threshold is its wait
            return replace(k, wait=self.threshold(name) * MINUTE)
        return k


def load(db: DbSession) -> Settings:
    row = db.get(ServerSetting, SETTING)
    return Settings(catalog(), dict(row.value or {}) if row is not None else {})


class SettingError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def change(db: DbSession, name: str, *, on: Optional[bool] = None, threshold: Any = None, by: str) -> dict:
    """Change one kind's setting (the caller audits and commits); {field: {before, after}} of what changed."""
    kinds = catalog()
    if name not in kinds:
        raise SettingError("kind", f"No event kind {name}.")
    k = kinds[name]
    row = db.get(ServerSetting, SETTING)
    if row is None:
        row = ServerSetting(key=SETTING, value={})
        db.add(row)
    current = Settings(kinds, dict(row.value or {})).of(name)
    value = {n: dict(v) for n, v in (row.value or {}).items() if isinstance(v, dict)}
    mine = value.setdefault(name, {})
    changes: dict[str, dict] = {}
    if on is not None and on != current.on:
        changes["on"] = {"before": current.on, "after": on}
        mine["on"] = on
    if threshold is not None:
        if k.threshold is None:
            raise SettingError("threshold", f"{name} has no threshold.")
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) \
                or not k.threshold.low <= threshold <= k.threshold.high:
            raise SettingError("threshold", f"threshold: {k.threshold.low:g} to {k.threshold.high:g}.")
        if float(threshold) != current.threshold:
            changes["threshold"] = {"before": current.threshold, "after": float(threshold)}
            mine["threshold"] = float(threshold)
    if changes:
        row.value = value
        row.updated_by = by
        row.updated_at = utcnow()
    return changes
