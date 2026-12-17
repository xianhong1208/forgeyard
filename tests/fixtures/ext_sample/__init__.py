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
ROUTE_TO instead (when set); notify_hold holds every alert while HOLD_UNTIL is in the future (a maintenance window).

Batches (1.6.6): batch_admit refuses a batch of a key named in BATCH_REFUSE (402 `sample_batch_quota`), batch_order
serves the newest batch first while BATCH_ORDER holds "newest", and batch_hold holds every batch off the deployments
named in BATCH_HOLD. BATCH_SEEN records what each hook was given.

What leaves your network (1.7.1, #193): `cloud_body` does what CLOUD["body"] says: "mask" replaces every SECRET-<digits>
in the texts forgeyard.gateway.texts.walk names with [MASKED]; "raise", "slow" (sleeps past the timeout), "wrong" (answers a
list) and "refuse" (400 `sample_pii`) are the other answers; unset, it answers None. `cloud_tiers` keeps a request
local (422 `sample_keep_local`) when CLOUD["tiers"] is "keep" and the body holds a SECRET-, raises when it is "raise".
`answer_tap` (while CLOUD["tap"] is set; "raise" makes its tap raise) records each send in TAPPED: the provider, the
bytes sent, the answer bytes and how it ended. CLOUD_SEEN records what the two cloud hooks were asked."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from fastapi import APIRouter
from sqlalchemy import text

from forgeyard import __version__, audit
from forgeyard.advisor import Finding
from forgeyard.gateway import requestlog, texts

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
BATCH_REFUSE: set[str] = set()     # key names whose new batches batch_admit refuses (1.6.6)
BATCH_ORDER: set[str] = set()      # "newest": batch_order serves the newest batch first
BATCH_HOLD: set[str] = set()       # deployment names batch_hold holds every batch off
BATCH_SEEN: list[dict] = []        # what the batch hooks were given
CLOUD: dict[str, str] = {}         # "body", "tiers", "tap": what the cloud hooks do (1.7.1)
CLOUD_SEEN: list[dict] = []        # what cloud_body and cloud_tiers were asked
TAPPED: list[dict] = []            # each send the answer tap saw
SECRET = re.compile(r"SECRET-\d+")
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


def batch_admit(db, caller, batch):
    BATCH_SEEN.append({"hook": "admit", "key": caller.key_name, "model": batch.model, "total": batch.total})
    if caller.key_name in BATCH_REFUSE:
        return 402, "sample_batch_quota", f"The sample extension allows no more batches for {caller.key_name}."
    return None


def batch_order(candidates):
    BATCH_SEEN.append({"hook": "order", "ids": [c.public_id for c in candidates]})
    return sorted(candidates, key=lambda c: c.created_at, reverse=True) if "newest" in BATCH_ORDER else candidates


def batch_hold(db, batch, deployment, now):
    BATCH_SEEN.append({"hook": "hold", "batch": batch.public_id, "deployment": deployment.name})
    return "sample batch window" if deployment.name in BATCH_HOLD else None


def _seen(hook: str, ctx) -> None:
    CLOUD_SEEN.append({"hook": hook, "endpoint": ctx.endpoint, "route": ctx.route, "key": ctx.caller.key_name,
                       "request_id": ctx.request_id, "target": ctx.target, "obj": json.loads(json.dumps(ctx.obj))})


async def cloud_body(ctx):
    _seen("cloud_body", ctx)
    mode = CLOUD.get("body")
    if mode == "raise":
        raise RuntimeError("sample cloud body hook is broken")
    if mode == "slow":
        await asyncio.sleep(30)
    if mode == "wrong":
        return ["not", "a", "body"]
    if mode == "refuse":
        return 400, "sample_pii", "The sample extension refuses personal data on its way out."
    if mode == "mask":
        return await asyncio.to_thread(texts.walk, ctx.endpoint, ctx.obj, lambda t: SECRET.sub("[MASKED]", t))
    return None


async def cloud_tiers(ctx):
    _seen("cloud_tiers", ctx)
    mode = CLOUD.get("tiers")
    if mode == "raise":
        raise RuntimeError("sample cloud tiers hook is broken")
    if mode == "keep" and SECRET.search(json.dumps(ctx.obj)):
        return 422, "sample_keep_local", "The sample extension keeps personal data inside your network."
    return None


class _Tap:
    def __init__(self, ctx):
        self.entry = {"target": ctx.target, "sent": ctx.sent, "answer": b"", "end": None}
        TAPPED.append(self.entry)

    def feed(self, data: bytes) -> None:
        if CLOUD.get("tap") == "raise":
            raise RuntimeError("sample answer tap is broken")
        self.entry["answer"] += data

    def end(self, status: int, truncated: bool) -> None:
        self.entry["end"] = (status, truncated)


def answer_tap(ctx):
    return _Tap(ctx) if CLOUD.get("tap") else None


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
        reg.batch_admit(batch_admit)
        reg.batch_order(batch_order)
        reg.batch_hold(batch_hold)
        reg.cloud_body(cloud_body)
        reg.cloud_tiers(cloud_tiers)
        reg.answer_tap(answer_tap)


def extension() -> SampleExtension:
    """The entry point's object (`tests.fixtures.ext_sample:extension`)."""
    return SampleExtension()


def reset() -> None:
    for s in (REFUSE_PLACEMENT, REFUSE_ADDING, HIDDEN, REFUSE_KEYS, RAISE, EXPORTING, BATCH_REFUSE, BATCH_ORDER,
              BATCH_HOLD):
        s.clear()
    for x in (OBSERVED, ASKED, FILTERED, EXTRA_FIELDS, EXPORTED, CURSORS, RUNS, FLOOR, LICENCE_ENDS, ROUTE_TO, HOLD_UNTIL,
              BATCH_SEEN, CLOUD, CLOUD_SEEN, TAPPED):
        x.clear()
