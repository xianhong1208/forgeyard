"""Several servers on one database, PR "e" of #196 (FY-HA-037 to FY-HA-046): the hooks through which an extension shares
budgets, rate limits, load, drains, deployment use, settings kept in memory and the batch-create lock, and the answer a
console action gets when the machine's agent is connected to another server.

Expected values come from the decisions on #196 (Tony, 2026-12-24): budgets exact across servers, rpm/tpm approximate
(each server counts its own and adds the others' last report), one server unchanged. The stores and views here are
stand-ins with the hooks' contracts (forgeyard/extensions.py); the enterprise package's own are tested in its repo."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from datetime import datetime, timedelta, timezone

import pytest

from forgeyard import extensions, serverlock
from forgeyard.db import new_session, utcnow
from forgeyard.gateway import balancer as balancer_module, budgets, pricing
from forgeyard.gateway.balancer import Balancer, Target
from forgeyard.gateway.budgets import Blocked, Hold, Ledger, Limit
from forgeyard.gateway.limits import KeyLimiter, Refusal
from forgeyard.workloads import autoscale, sleep
from sqlalchemy import func, select
from tests.test_batches import create as batch_create, fast, farm, line as batch_line, upload as batch_upload  # noqa: F401
from tests.workload_helpers import create_workload, make_node, service

P = pricing.PICOS_PER_MICRO
NOV = datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp()


class Store:
    """A budget store with the protocol's contract, in memory (what an extension keeps in a database)."""

    def __init__(self):
        self.spent: dict = {}
        self.held: dict = {}
        self.calls: list = []
        self.queue: list = []      # settlements written later, as the protocol allows

    def reserve(self, month, asks, picos):
        self.calls.append(("reserve", month, [a[:2] for a in asks], picos))
        seen = [(self.spent.get((month, s, i), 0), self.held.get((s, i), 0)) for s, i, _ in asks]
        for n, (_, _, budget) in enumerate(asks):
            if picos is None or seen[n][0] + seen[n][1] + picos > budget:
                return n, seen
        for s, i, _ in asks:
            self.held[(s, i)] = self.held.get((s, i), 0) + picos
        return None, seen

    def release(self, slots, picos):
        self.calls.append(("release", sorted(slots), picos))
        for s in slots:
            self.held[s] -= picos

    def settle(self, month, held, held_picos, spent, picos, done):
        self.calls.append(("settle", month, sorted(held), held_picos, sorted(spent), picos))
        self.queue.append((month, held, held_picos, spent, picos, done))

    def write(self):
        for month, held, held_picos, spent, picos, done in self.queue:
            for s in held:
                self.held[s] -= held_picos
            for s, i in spent:
                self.spent[(month, s, i)] = self.spent.get((month, s, i), 0) + picos
            done({(s, i): self.spent[(month, s, i)] for s, i in spent})
        self.queue.clear()

    def spend(self, month):
        return ({(s, i): v for (m, s, i), v in self.spent.items() if m == month},
                {k: v for k, v in self.held.items() if v})

    def flush(self):
        self.write()


class View(extensions.Peers):
    """A peers view with fixed numbers (what an extension reads from the other servers' reports)."""

    def __init__(self, keys=None, flight=None, drains=(), ok=(), lines=None, use=None):
        self.keys, self.flight, self.drains, self.ok = keys or {}, flight or {}, set(drains), set(ok)
        self.lines, self.use = lines or {}, use or {}

    def limits(self, key_id):
        return self.keys.get(key_id, (0, 0))

    def in_flight(self, uid):
        return self.flight.get(uid, (0, 0))[0]

    def live_in_flight(self, uid):
        return self.flight.get(uid, (0, 0))[1]

    def waiting(self):
        return dict(self.lines)

    def draining(self, uid):
        return uid in self.drains

    def drained(self, uid):
        return uid in self.ok

    def idle(self, dep_id):
        return self.use.get(dep_id, (0, None))


@pytest.fixture()
def store():
    s = Store()
    extensions.registry.budget_store(lambda: s)
    return s


@pytest.fixture()
def view():
    v = View()
    extensions.registry.peers(lambda: v)
    return v


def test_fy_ha_037_budgets_go_through_the_store_with_the_same_checks_and_alerts(store):
    """FY-HA-037: with a budget_store hook, a reservation is decided by the store on its numbers (the first budget that
    cannot cover it blocks, nothing is reserved), settling frees the reservation and adds the real cost to every scope
    of the request, release frees it once, alerts at 80 % and 100 % come from the spend the store answers (once each),
    a refusal past 80 % counts as reaching 100 %, and the console's reading is the store's. A hook that answers None
    leaves the ledger in this process."""
    lg = Ledger(clock=lambda: NOV)
    key, person = Limit("key", 1, 100, "k"), Limit("person", 7, 1000, "bob")
    h = lg.reserve([key, person], 60 * P)
    assert isinstance(h, Hold) and h.shared and store.held == {("key", 1): 60 * P, ("person", 7): 60 * P}
    b = lg.reserve([key, person], 50 * P)
    assert isinstance(b, Blocked) and b.limit == key and (b.spent_picos, b.held_picos) == (0, 60 * P)
    assert b.month == "2026-11" and store.held[("person", 7)] == 60 * P
    lg.settle(h, key_id=1, user_id=7, provider_id=3, picos=85 * P)
    assert store.calls[-1] == ("settle", "2026-11", [("key", 1), ("person", 7)], 60 * P,
                               [("key", 1), ("person", 7), ("provider", 3)], 85 * P)
    assert lg._pending == []                 # the alert comes with the written spend, not before
    store.write()
    assert store.held == {("key", 1): 0, ("person", 7): 0}
    assert [(a.limit.scope, a.threshold) for a in lg._pending] == [("key", 80)]
    calls = len(store.calls)
    lg.settle(h, key_id=1, user_id=7, provider_id=3, picos=0)    # settled twice, nothing spent: nothing to write
    assert len(store.calls) == calls
    b = lg.reserve([key], 20 * P)            # 85 spent + 20 > 100, past 80 %: counts as reaching 100 %
    assert isinstance(b, Blocked)
    assert [(a.limit.scope, a.threshold, a.refused) for a in lg._pending] == [("key", 80, False), ("key", 100, True)]
    h2 = lg.reserve([key], 10 * P)
    lg.release(h2)
    lg.release(h2)
    assert [c for c in store.calls if c[0] == "release"] == [("release", [("key", 1)], 10 * P)]
    assert isinstance(lg.reserve([person], None), Blocked)       # no price: blocked, nothing reserved
    snap = lg.snapshot()
    assert snap.month == "2026-11" and snap.spent[("key", 1)] == 85 and snap.held == {}
    extensions.registry.reset()
    extensions.registry.budget_store(lambda: None)
    assert budgets.shared() is None


def test_fy_ha_038_the_store_decides_reservations_off_the_event_loop_and_is_flushed_before_the_usage(store,
                                                                                                      monkeypatch):
    """FY-HA-038: with a store, Job.reserve (which waits on the store's database) runs in a worker thread, not on the
    event loop; without one it runs where it always did. flush_shared writes what the store holds."""
    from forgeyard.gateway import cloud

    where = []

    def reserve(self, c):
        where.append(threading.current_thread() is threading.main_thread())
        return cloud.Failed("budget", None)

    monkeypatch.setattr(cloud.CloudSending, "reserve", reserve)

    async def send():
        return await cloud.CloudSending.send_cloud(object.__new__(cloud.CloudSending), None)

    asyncio.run(send())
    extensions.registry.reset()
    asyncio.run(send())
    assert where == [False, True]
    s = Store()
    extensions.registry.budget_store(lambda: s)
    s.queue.append(("2026-11", [], 0, [("key", 1)], 5, lambda spent: None))
    budgets.flush_shared()
    assert s.spent == {("2026-11", "key", 1): 5} and s.queue == []


def test_fy_ha_039_rate_limits_add_the_other_servers_counts(view):
    """FY-HA-039: a key's rpm and tpm count this server's window plus the others' last report: refused once together
    they reach the limit, with Retry-After from this server's own requests when those leaving make room, else as if
    the others' left evenly over the minute; the keys page shows the sum; window_totals is this server's own. With
    nothing from elsewhere the answers are exactly those of a lone server."""
    t = {"now": 1000.0}
    lim = KeyLimiter(clock=lambda: t["now"])
    view.keys = {1: (8, 0)}
    for _ in range(2):
        assert not isinstance(lim.admit(1, 10, None), Refusal)
    r = lim.admit(1, 10, None)              # 2 here + 8 there: one must leave, and one of this server's will at 1060
    assert isinstance(r, Refusal) and r.which == "rpm" and r.retry_after == 60
    view.keys = {3: (10, 0)}
    r = lim.admit(3, 10, None)              # all 10 there: 1 of 10 leaving evenly over 60 s
    assert isinstance(r, Refusal) and r.retry_after == 6
    view.keys = {}
    t["now"] = 1010.0
    assert not isinstance(lim.admit(1, 3, None), Refusal)
    r = lim.admit(1, 3, None)               # alone: the oldest of the last 3 leaves at 1060
    assert isinstance(r, Refusal) and r.retry_after == 50
    view.keys = {1: (2, 0)}
    r = lim.admit(1, 4, None)               # 3 here + 2 there, limit 4: 2 must leave, the second of this server's at 1060
    assert isinstance(r, Refusal) and r.retry_after == 50
    view.keys = {2: (0, 900)}
    assert not isinstance(lim.admit(2, None, 1000, max_tokens=50), Refusal)
    r = lim.admit(2, None, 1000, max_tokens=100)    # 900 there + 50 here + 100 > 1000; this server's 50 leaving is enough
    assert isinstance(r, Refusal) and r.which == "tpm" and r.retry_after == 60
    assert lim.used(2) == (0, 950)
    view.keys = {4: (0, 950)}
    r = lim.admit(4, None, 1000, max_tokens=100)    # 50 of the others' 950 must leave: 60 x 50 / 950 = 3.2 s
    assert isinstance(r, Refusal) and r.retry_after == 4
    assert lim.used(9) == (0, 0)
    assert lim.window_totals() == {1: (3, 0), 2: (0, 50)}
    # Nothing from elsewhere: a lone server's answers.
    view.keys = {}
    alone = KeyLimiter(clock=lambda: t["now"])
    for _ in range(3):
        alone.admit(9, 3, None)
    assert alone.admit(9, 3, None).retry_after == 60 and lim.admit(1, 3, None).retry_after == 50


def test_fy_ha_040_least_load_and_drains_include_the_other_servers(view):
    """FY-HA-040: the order counts requests in flight on other servers; a replica another server drains takes nothing
    here (try_acquire refuses it, order puts it last); this server's own drain is done only once the view says every
    other server has seen it with nothing in flight there. report() is this server's own counts (replicas only) and
    drains."""
    b = Balancer()
    a1, a2 = Target("r1", 0, "http://x:1", None, None, False), Target("r2", 1, "http://x:2", None, None, False)
    b.acquire("r1")
    assert [t.uid for t in b.order("chat", [a1, a2])] == ["r2", "r1"]
    view.flight = {"r2": (3, 3)}
    assert [t.uid for t in b.order("chat", [a1, a2])] == ["r1", "r2"]
    view.drains = {"r1"}
    assert [t.uid for t in b.order("chat", [a1, a2])] == ["r2", "r1"]
    assert b.try_acquire("r1", None) is False and b.try_acquire("r2", None) is True
    b.release("r1")
    b.drain("r2")
    b.release("r2")
    assert b.drained("r2") is False          # nothing here, but the others have not confirmed
    view.ok = {"r2"}
    assert b.drained("r2") is True
    b.acquire("pm:4")
    b.try_acquire("r1", None)                # refused: drained elsewhere
    view.drains = set()
    b.try_acquire("r1", None, batch=True)
    assert b.report() == ({"r1": (1, 0)}, ["r2"])


def test_fy_ha_041_the_autoscaler_runs_on_the_leader_counts_every_server_and_steps_down(view, monkeypatch):
    """FY-HA-041: the autoscaler's load adds the other servers' live requests and lines; it ticks only while leading;
    a server that stops leading ends its drains (the replica takes requests again) and forgets its watches."""
    from forgeyard.gateway.balancer import balancer

    view.flight = {"u1": (5, 3)}
    view.lines = {"chat#0": 2}
    sig = autoscale.GatewaySignals()
    balancer.acquire("u1")
    assert sig.in_flight("u1") == 1 + 3
    assert sig.waiting()["chat#0"] == 2 and autoscale.local_waiting().get("chat#0", 0) == 0
    a = autoscale.Autoscaler()
    a._watch[1] = autoscale.Watch(since=0.0, changed=0.0, drain=autoscale.Drain("u1", 1, 0.0, utcnow()))
    a.signals.drain("u1")
    assert balancer.draining("u1")
    a.step_down()
    assert not balancer.draining("u1") and a._watch == {}
    ticks = []
    monkeypatch.setattr(autoscale.autoscaler, "tick", lambda: ticks.append(1))
    down = []
    monkeypatch.setattr(autoscale.autoscaler, "step_down", lambda: down.append(1))
    leading = {"on": False}
    extensions.registry.leader(lambda name: name != "autoscale" or leading["on"])

    async def run():
        task = asyncio.create_task(autoscale.run_forever(interval=0.01))
        while not down:
            await asyncio.sleep(0.01)
        leading["on"] = True
        while not ticks:
            await asyncio.sleep(0.01)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(run(), 10))   # timing: a few 10 ms ticks; 10 s is slack for CI
    assert ticks and down


def test_fy_ha_042_a_deployments_use_on_other_servers_keeps_it_awake(view):
    """FY-HA-042: the idle clock's last use is the latest of this server's and the others'; requests under way there
    count as active; a deployment's in-flight count includes the others' requests on its replicas; report() is this
    server's own. Without a view, this server's numbers alone."""
    clock = sleep.IdleClock()
    here = utcnow() - timedelta(minutes=10)
    clock.used([4], at=here)
    assert clock.last(4) == here and clock.active(4) == 0
    there = utcnow() - timedelta(minutes=1)
    view.use = {4: (2, there), 5: (0, there)}
    assert clock.last(4) == there and clock.active(4) == 2 and clock.last(5) == there
    view.use = {4: (0, here - timedelta(minutes=5))}
    assert clock.last(4) == here
    use = clock.begin([4])
    assert clock.report() == {4: (1, use.at)}
    clock.end(use)
    extensions.registry.reset()
    assert clock.active(4) == 0 and clock.last(5) is None


def test_fy_ha_043_the_idle_sweeper_runs_on_the_leader_only(monkeypatch):
    """FY-HA-043: the idle sweeper asks the leader hook "sleep" each round and sweeps only while leading."""
    swept, asked = [], []
    monkeypatch.setattr(sleep, "sweep_once", lambda: swept.append(1))
    leading = {"on": False}
    extensions.registry.leader(lambda name: asked.append(name) or leading["on"])

    async def run():
        task = asyncio.create_task(sleep.run_forever(interval=0.01))
        while asked.count("sleep") < 3:
            await asyncio.sleep(0.01)
        assert swept == []
        leading["on"] = True
        while not swept:
            await asyncio.sleep(0.01)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(run(), 10))   # timing: a few 10 ms rounds; 10 s is slack for CI
    assert swept


def test_fy_ha_044_settings_changed_here_are_told_and_read_again_when_changed_elsewhere(owner):
    """FY-HA-044: the request log's settings, the recorded image ids and a restored copy's hold run the
    settings_changed hooks after their change is committed (not when nothing changed); reload_setting reads each again
    from the database; an unknown name is refused; a hook that raises is logged and the change stays."""
    from forgeyard.backup import state as backup_state
    from forgeyard.db import ServerSetting
    from forgeyard.gateway import requestlog
    from forgeyard.workloads import images, pins

    told = []
    extensions.registry.settings_changed(told.append)
    assert owner.put("/api/requests/settings", json={"retention_days": 3}).status_code == 200
    assert owner.put("/api/requests/settings", json={"retention_days": 3}).status_code == 200   # no change
    assert told == ["request log"]
    db = new_session()
    try:
        pins.changed(db)
    finally:
        db.close()
    assert told == ["request log", "image pins"]
    # Another server changed them: this one reads them again.
    db = new_session()
    try:
        requestlog.save_settings(db, requestlog.LogSettings(enabled=False, retention_days=9, ip=True), "elsewhere")
        db.add(ServerSetting(key=backup_state.RESTORED_SETTING, value={"held": True}, updated_by="x",
                             updated_at=utcnow()))
        from forgeyard.db import ImagePin

        db.add(ImagePin(ref="ghcr.io/x/y:1", entry={"index": "sha256:" + "a" * 64}, recorded_by="x",
                        recorded_at=utcnow()))
        db.commit()
    finally:
        db.close()
    assert requestlog.current.value.enabled is True and backup_state.outbound_held() is False
    for name in extensions.SHARED_SETTINGS:
        extensions.reload_setting(name)
    assert requestlog.current.value == requestlog.LogSettings(enabled=False, retention_days=9, ip=True)
    assert backup_state.outbound_held() is True and "ghcr.io/x/y:1" in images._pinned
    with pytest.raises(ValueError):
        extensions.reload_setting("nothing")
    extensions.registry.reset()

    def broken(name):
        raise RuntimeError("down")

    extensions.registry.settings_changed(broken)
    r = owner.post("/api/backups/restored/release")
    assert r.status_code == 200 and r.json()["outbound_held"] is False


def test_fy_ha_045_a_new_batch_counts_and_adds_its_row_under_the_lock_hook(farm):  # noqa: F811
    """FY-HA-045: creating a batch enters every lock hook for "batch create" with the request's session, around the
    count of the key's active batches and the new row (committed inside it); a hook that raises refuses the batch and
    stores nothing."""
    from forgeyard.db import Batch

    entered = []

    @contextlib.contextmanager
    def lock(name, db):
        entered.append((name, db.scalar(select(func.count()).select_from(Batch))))
        yield
        entered.append(("left", db.in_transaction()))

    extensions.registry.lock(lock)
    fid = batch_upload(farm.api, [batch_line("a")])
    r = batch_create(farm.api, fid)
    assert r.status_code == 200, r.text
    assert entered == [("batch create", 0), ("left", False)]   # the new row was committed inside the lock
    extensions.registry.reset()

    @contextlib.contextmanager
    def refusing(name, db):
        raise RuntimeError("the lock is not to be had")
        yield

    extensions.registry.lock(refusing)
    with pytest.raises(RuntimeError):
        batch_create(farm.api, fid)
    db = new_session()
    try:
        assert db.scalar(select(func.count()).select_from(Batch)) == 1
    finally:
        db.close()


def test_fy_ha_046_console_actions_on_an_agent_held_by_another_server_say_so(owner, monkeypatch):
    """FY-HA-046: on a server that shares its database, a machine that is online but whose agent is not connected
    here (another server holds it) answers 409 agent_on_other_server to a cache removal, an engine image removal, an
    image list, an image copy from it and an upload to it, its removal notes say so, and a replica's log tail shows
    the kept lines with that reason. A lone server answers as before (machine_offline / source_offline)."""
    from forgeyard.db import Node, User
    from forgeyard.machines import cache, engineimages, imagecopy, upload
    from forgeyard.machines.hub import OTHER_SERVER

    from forgeyard.machines.protocol import FEATURE_CACHE_ADMIN, FEATURE_IMAGE_REMOVE, FEATURE_WORKLOADS

    nid = make_node("held-there", features=(FEATURE_WORKLOADS, FEATURE_CACHE_ADMIN, FEATURE_IMAGE_REMOVE))
    w = create_workload(owner, service("web"))["workload"]

    def node():
        db = new_session()
        try:
            return db.get(Node, nid), db.query(User).first()
        finally:
            db.close()

    def codes():
        n, user = node()
        out = []
        for call in (lambda: cache.ask(n, {"type": "cache_remove", "key": "x"}),
                     lambda: upload.precheck(n), lambda: imagecopy._source_conn(n)):
            try:
                call()
            except Exception as e:
                out.append(getattr(e, "code", None) or e.detail["code"])
        r = owner.post(f"/api/machines/{nid}/engine-images/remove", json={"image": "sha256:" + "b" * 64})
        out.append(r.json()["detail"]["code"])
        r = owner.get(f"/api/machines/{nid}/images")
        out.append(r.json()["detail"]["code"])
        notes = (cache.remove_note(n, user), engineimages.remove_note(n, user), engineimages.listing_note(n))
        logs = owner.get(f"/api/workloads/{w['id']}/replicas/0/logs").json()
        return out, notes, logs

    out, notes, logs = codes()
    assert out == ["machine_offline", "machine_offline", "source_offline", "machine_offline", "source_offline"]
    assert "not connected" in logs["note"] and "another server" not in logs["note"]
    monkeypatch.setattr(serverlock.lock, "shared", True)
    out, notes, logs = codes()
    assert out == [OTHER_SERVER] * 5
    assert all("another Forgeyard server" in n for n in notes), notes
    assert logs["source"] == "stored" and "another server behind the load balancer" in logs["note"]
    db = new_session()
    try:
        db.get(Node, nid).status = "offline"
        db.commit()
    finally:
        db.close()
    out, _, _ = codes()
    assert out[0] == "machine_offline"      # offline: not held anywhere, said as before


def test_fy_ha_047_without_hooks_nothing_from_elsewhere():
    """FY-HA-047: with no extension the registry answers no store, the empty view (zeros, no drains, every drain
    done), runs no settings hook and no lock, and the leader work includes the autoscaler and the idle sweeper."""
    reg = extensions.registry
    assert reg.shared_budgets() is None and reg.peer_view() is extensions.NO_PEERS
    v = reg.peer_view()
    assert (v.limits(1), v.in_flight("u"), v.live_in_flight("u"), v.waiting(), v.draining("u"), v.drained("u"),
            v.idle(1)) == ((0, 0), 0, 0, {}, False, True, (0, None))
    reg.setting_changed("request log")
    with reg.locked("batch create", None):
        pass
    assert {"autoscale", "sleep"} <= set(extensions.LEADER_WORK)
    assert balancer_module.extensions is extensions


def test_fy_ha_056_one_message_actions_go_through_the_agent_request_hook(owner, monkeypatch):
    """FY-HA-056 (#571): on a server that shares its database, with an agent_request hook, the console actions that
    are one message and one answer reach an agent another server holds through the hook: a cache removal, an engine
    image removal, an image list (also the copy page's source list) and a replica's live log tail, each asked once
    with the machine, the message and the caller's wait, and the agent's answer is the API's answer; the removal and
    listing notes are clear. An upload to it and an image copy from it still answer 409 agent_on_other_server. A hook
    that times out, or no hook answering, is the console's agent_no_answer. A message type outside AGENT_REQUESTS never reaches a hook. On a
    lone server the hook is never asked."""
    import asyncio

    from forgeyard.db import Node, User
    from forgeyard.machines import cache, engineimages, imagecopy, upload
    from forgeyard.machines.hub import OTHER_SERVER
    from forgeyard.machines.protocol import (FEATURE_CACHE_ADMIN, FEATURE_IMAGE_REMOVE, FEATURE_IMAGE_SAVE,
                                             FEATURE_WORKLOADS)

    nid = make_node("held-there", features=(FEATURE_WORKLOADS, FEATURE_CACHE_ADMIN, FEATURE_IMAGE_REMOVE,
                                            FEATURE_IMAGE_SAVE))
    w = create_workload(owner, service("web"))["workload"]
    asked = []
    answers = {"cache_remove": {"ok": True, "freed_bytes": 7}, "image_remove": {"ok": True, "freed_bytes": 9},
               "image_list": {"ok": True, "images": [{"id": "sha256:" + "c" * 64, "tags": ["x:1"]}]},
               "logs_request": {"ok": True, "text": "line from the agent", "truncated": False}}

    def hook(node_id, message, timeout):
        asked.append((node_id, message["type"], timeout))
        if message["type"] == "image_remove" and message["image"] == "slow":
            raise TimeoutError("the agent did not answer")
        return answers[message["type"]]

    extensions.registry.agent_request(hook)

    def node():
        db = new_session()
        try:
            return db.get(Node, nid), db.query(User).first()
        finally:
            db.close()

    n, user = node()
    r = owner.get(f"/api/workloads/{w['id']}/replicas/0/logs")
    assert r.json()["source"] == "stored" and asked == []        # a lone server: the hook is never asked
    monkeypatch.setattr(serverlock.lock, "shared", True)
    assert cache.ask(n, {"type": "cache_remove", "key": "x"})["freed_bytes"] == 7
    assert asyncio.run(engineimages.ask_remove(n, "sha256:" + "c" * 64))["freed_bytes"] == 9
    assert asyncio.run(imagecopy.list_answer(n))["images"][0]["tags"] == ["x:1"]
    r = owner.get(f"/api/machines/{nid}/images")
    assert r.status_code == 200 and r.json()["images"][0]["tags"] == ["x:1"], r.text
    logs = owner.get(f"/api/workloads/{w['id']}/replicas/0/logs").json()
    assert logs["source"] == "live" and logs["text"] == "line from the agent", logs
    assert asked == [(nid, "cache_remove", cache.TIMEOUT), (nid, "image_remove", engineimages.REMOVE_TIMEOUT),
                     (nid, "image_list", imagecopy.LIST_TIMEOUT), (nid, "image_list", imagecopy.LIST_TIMEOUT),
                     (nid, "logs_request", 5.0)]
    assert (cache.remove_note(n, user), engineimages.remove_note(n, user), engineimages.listing_note(n)) == \
        (None, None, None)
    for call in (lambda: upload.precheck(n), lambda: imagecopy._source_conn(n)):
        with pytest.raises(Exception) as e:
            call()
        assert getattr(e.value, "code", None) == OTHER_SERVER
    with pytest.raises(Exception) as e:
        asyncio.run(engineimages.ask_remove(n, "slow"))
    assert e.value.detail["code"] == "agent_no_answer"
    extensions.registry.agent_request_hooks[:] = [lambda node_id, message, timeout: None]   # nobody handles it
    with pytest.raises(Exception) as e:
        cache.ask(n, {"type": "cache_remove", "key": "x"})
    assert e.value.detail["code"] == "agent_no_answer"
    extensions.registry.agent_request_hooks[:] = [hook]
    asked.clear()
    with pytest.raises(ValueError):
        extensions.registry.agent_requested(nid, {"type": "image_save", "path": "/x"}, 5)
    assert asked == []
