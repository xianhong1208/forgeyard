"""A sample extension (1.6.1, #190) that uses every hook of forgeyard/extensions.py, so the interface is checked in
public CI: tests/test_extensions.py loads it through a real entry point object and asserts what callers see.

What it refuses is driven by the module's sets below, which the tests fill: a deployment whose served name is in
REFUSE_PLACEMENT is refused (code `sample_quota`), one in REFUSE_ADDING only when the placement adds replicas (as a
quota would: running replicas placed again keep serving), machines named in HIDDEN are left out of placement, and a
request with an API key named in REFUSE_KEYS gets 402 `sample_quota_exhausted` (with the fields of EXTRA_FIELDS in its
error body, when set: the 4th element a gateway check may answer). ASKED and FILTERED record what the
placement check and the machine filter were given (1.6.2).

Its background job (1.6.3) is an exporter in miniature: every JOB_SECONDS it reads the request log and the audit log
after its cursors with the read helpers (while EXPORTING holds "on"), appends the events to EXPORTED, and stores a note in its own table (so a job's
session is committed). Its retention floor keeps the request log's rows from FLOOR["requests"] up, when set.

Notifications (1.6.4): notify_defaults makes its findings kinds of their own: "sample-licence" (a warning, found while
LICENCE_ENDS["date"] is set) with a label, a description and templates in both languages, and a repeat_hours that is
dropped (only errors repeat); "sample-licence-ended" (an error, found while LICENCE_ENDS["ended"] is set), sent again
weekly, named in English only; notify_route sends every alert to the channel named in
ROUTE_TO instead (when set); notify_hold holds every alert while HOLD_UNTIL is in the future (a maintenance window)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from sqlalchemy import text

from forgeyard import __version__, audit
from forgeyard.advisor import Finding
from forgeyard.gateway import requestlog

REFUSE_PLACEMENT: set[str] = set()
REFUSE_ADDING: set[str] = set()
HIDDEN: set[str] = set()
REFUSE_KEYS: set[str] = set()
EXTRA_FIELDS: dict = {}            # the gateway refusal's extra error fields (empty: it answers three elements)
RAISE: set[str] = set()            # hooks that raise, to check that a broken extension does not stop serving
OBSERVED: list[dict] = []          # what the usage observer was given
ASKED: list[dict] = []             # what each placement check was asked: the deployment's team and the Ask
FILTERED: list[dict] = []          # what the machine filter was given
JOB_SECONDS = 0.05
EXPORTED: list[dict] = []          # the events the background job read, in order
CURSORS: dict = {}                 # the job's cursors: "requests", "audit", and the audit ids to recheck
RUNS: list[int] = []               # one entry per run of the background job
EXPORTING: set[str] = set()        # "on": the job reads and writes (other tests leave the database to themselves)
FLOOR: dict[str, int] = {}         # the retention floor per stream (none when absent)
LICENCE_ENDS: dict[str, str] = {}  # "date" / "ended": the sample-licence / sample-licence-ended finding (1.6.4)
ROUTE_TO: dict[str, str] = {}      # "channel": every alert goes to the channel of that name (1.6.4)
HOLD_UNTIL: dict = {}              # "until": every alert is held until then (1.6.4)
NOTIFY_DEFAULTS = {
    # repeat_hours on a warning: dropped at registration with a log line (only errors are sent again).
    "sample-licence": {
        "on": True, "severity": "warning", "repeat_hours": 168,
        "label": {"en": "Sample licence ending", "zh-TW": "範例授權即將到期"},
        "description": {"en": "The sample licence ends within 30 days.", "zh-TW": "範例授權將在 30 天內到期。"},
        "templates": {"en": {"fire": "the sample licence ends on {ends}", "text": "Renew it.",
                             "resolve": "the sample licence was renewed", "resolve_text": ""},
                      "zh-TW": {"fire": "範例授權將於 {ends} 到期", "text": "請續約。", "resolve": "範例授權已續約",
                                "resolve_text": ""}}},
    # An error sent again weekly, named in English only (Traditional Chinese falls back to it), no templates.
    "sample-licence-ended": {"on": True, "severity": "error", "repeat_hours": 168,
                             "label": {"en": "Sample licence ended"}},
}

router = APIRouter(prefix="/api/ext/sample", tags=["sample extension"])


@router.get("/ping")
def ping():
    return {"ok": True, "from": "sample"}


def _served(ctx) -> str:
    return getattr(ctx.deployment, "served_name", "") or ""


def placement_check(db, ctx, ask):
    ASKED.append({"served": _served(ctx), "team_id": ctx.team_id, "replicas": ctx.replicas, "adding": ask.adding,
                  "release": sorted(ask.release), "replacing": ask.replacing})
    if "placement_check" in RAISE:
        raise RuntimeError("sample placement check is broken")
    if _served(ctx) in REFUSE_PLACEMENT or (_served(ctx) in REFUSE_ADDING and ask.adding > 0):
        return "sample_quota", f"The sample extension's quota allows no more replicas of {_served(ctx)}."
    return None


def placement_filter(db, ctx, nodes):
    FILTERED.append({"served": _served(ctx), "team_id": ctx.team_id})
    return [n for n in nodes if n.name not in HIDDEN]


def gateway_check(caller, route):
    if "gateway_check" in RAISE:
        raise RuntimeError("sample gateway check is broken")
    if caller.key_name in REFUSE_KEYS:
        why = 402, "sample_quota_exhausted", f"The sample extension's token quota for {caller.key_name} is used up."
        return (*why, dict(EXTRA_FIELDS)) if EXTRA_FIELDS else why
    return None


def usage_observer(rows):
    OBSERVED.extend(rows)


def findings(ctx):
    yield Finding("sample-extension", "info", "The sample extension is loaded",
                  "It refuses what the tests tell it to.", "/start", scope="server")
    if LICENCE_ENDS.get("date"):
        yield Finding("sample-licence", "warning", "The sample licence ends soon", "Renew it.", "/start",
                      scope="server", facts={"ends": LICENCE_ENDS["date"]})
    if LICENCE_ENDS.get("ended"):
        yield Finding("sample-licence-ended", "error", "The sample licence has ended", "Renew it.", "/start",
                      scope="server", facts={"ended": LICENCE_ENDS["ended"]})


def notify_route(db, alert, channels):
    if "notify_route" in RAISE:
        raise RuntimeError("sample notification route is broken")
    if not ROUTE_TO.get("channel"):
        return channels
    from sqlalchemy import select

    from forgeyard.db import NotifyChannel

    return list(db.scalars(select(NotifyChannel).where(NotifyChannel.name == ROUTE_TO["channel"])).all())


def notify_hold(db, alert, now):
    if "notify_hold" in RAISE:
        raise RuntimeError("sample notification hold is broken")
    until = HOLD_UNTIL.get("until")
    return "sample maintenance window" if until is not None and now < until else None


def switch_policy(db, deployment, recipe):
    if deployment.served_name in REFUSE_PLACEMENT:
        return "not_tried", f"{recipe.name} has not passed a trial."
    return None


def export_job(db):
    RUNS.append(len(RUNS))
    if "background" in RAISE and len(RUNS) == 1:
        raise RuntimeError("sample background job is broken")
    if "on" not in EXPORTING:
        return
    page = requestlog.rows_after(db, CURSORS.get("requests", 0), 100)
    EXPORTED.extend(page.rows)
    CURSORS["requests"] = page.cursor
    page = audit.rows_after(db, CURSORS.get("audit", 0), 100, horizon_s=0, recheck=CURSORS.get("recheck", ()))
    EXPORTED.extend(page.rows)
    CURSORS["audit"], CURSORS["recheck"] = page.cursor, page.missing
    db.execute(text("INSERT INTO ext_sample_notes (text) VALUES (:t)"), {"t": f"run {len(RUNS)}"})


def retention_floor(db, stream):
    if "retention_floor" in RAISE:
        raise RuntimeError("sample retention floor is broken")
    return FLOOR.get(stream)


class SampleExtension:
    name = "sample"
    version = "0.1.0"
    requires = __version__
    edition = "enterprise"

    def register(self, reg) -> None:
        reg.router(router)
        reg.migrations(Path(__file__).with_name("migrations"))
        reg.placement_filter(placement_filter)
        reg.placement_check(placement_check)
        reg.gateway_check(gateway_check)
        reg.usage_observer(usage_observer)
        reg.findings(findings)
        reg.features(["sample"])
        reg.audit_actions(["sample."])
        reg.switch_policy(switch_policy)
        reg.background(export_job, JOB_SECONDS)
        reg.retention_floor(retention_floor)
        reg.notify_defaults(NOTIFY_DEFAULTS)
        reg.notify_route(notify_route)
        reg.notify_hold(notify_hold)


def extension() -> SampleExtension:
    """The entry point's object (`tests.fixtures.ext_sample:extension`)."""
    return SampleExtension()


def reset() -> None:
    for s in (REFUSE_PLACEMENT, REFUSE_ADDING, HIDDEN, REFUSE_KEYS, RAISE, EXPORTING):
        s.clear()
    for x in (OBSERVED, ASKED, FILTERED, EXTRA_FIELDS, EXPORTED, CURSORS, RUNS, FLOOR, LICENCE_ENDS, ROUTE_TO, HOLD_UNTIL):
        x.clear()
